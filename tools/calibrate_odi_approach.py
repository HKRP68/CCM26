"""Simulate the interactive Approach engine using the live bot captain.

Run development arms against training before freezing settings. Pass
--holdout for the post-freeze comparison. The manifest pins the raw counts.
"""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import random
from statistics import mean, pstdev
from time import perf_counter

from engine.realism import odi, odi_v2
from engine.realism.context import chase_bucket
from services import bot_captain, cipl_match as cm
from tools.odi_reference import quantiles

ARMS = ("neutral", "adaptive", "rating_gap", "green", "dead", "tactics", "mixed", "surfaces", "t20", "hundred")
INTENTS = ("defensive", "rotate", "balanced", "aggressive", "ultra")
PLANS = ("defensive", "balanced", "mixed", "aggressive", "variation")
_SETTINGS = {}


def team(prefix, boost):
    ratings = ((82, 28), (78, 31), (80, 27), (76, 25), (74, 36), (71, 73),
               (69, 76), (54, 79), (47, 82), (38, 84), (30, 76))
    styles = ("Right arm Fast", "Off Spinner", "Leg Spinner", "Fast", "Medium-fast", "Fast")
    return [{
        "roster_id": 100 * prefix + i, "player_id": 100 * prefix + i, "name": f"{prefix}-{i + 1}",
        "bat_rating": min(99, a + boost), "bowl_rating": min(99, b + boost),
        "category": ("Wicket Keeper" if i == 1 else "Batsman" if i < 5 else
                     "All-rounder" if i < 7 else "Bowler"),
        "bat_hand": ("Left" if i in (1, 4, 7) else "Right"),
        "bowl_style": styles[max(0, i - 5)], "country": f"Country {i % 4}",
    } for i, (a, b) in enumerate(ratings)]


def match(job):
    arm, seed, index, *options = job
    version, overs = options or (None, 50)
    rng = random.Random(seed)
    random.seed(seed)
    fmt = "T20" if arm == "t20" else "The100" if arm == "hundred" else "ODI"
    is_odi = fmt == "ODI"
    pitch = {"green": "Green", "dead": "Dead"}.get(arm, "Hard")
    first = 1 if index % 2 == 0 else 2
    if is_odi and version not in _SETTINGS:
        _SETTINGS[version] = odi.new_settings(version=version)
    conditions = None
    if arm in ("mixed", "surfaces"):
        pitches = ("Dusty", "Green", "Dry", "Bouncy", "Even", "Hard", "Flat", "Dead")
        pitch = pitches[index % len(pitches)]
        if arm == "mixed":
            from services.pitch_report import WEATHERS, generate_conditions
            weather = WEATHERS[index // len(pitches) % len(WEATHERS)]
            conditions = generate_conditions(pitch, rng, weather=weather)
    strong_boost = 14 if arm == "rating_gap" else (index % 5 - 2) * 5 if arm == "mixed" else 0
    boosts = {1: strong_boost, 2: 0}
    state = cm.build_cipl_state(
        f"{arm}-{seed}", overs if is_odi else 20, first, 3 - first, first, 3 - first,
        team(first, boosts[first]), team(3 - first, boosts[3 - first]),
        f"Team {first}", f"Team {3 - first}", -1234, pitch_type=pitch, ball_format=fmt,
        odi_settings=_SETTINGS.get(version), conditions=conditions, rng_seed=seed)
    state["rng_seed"] = seed
    state["bot_difficulty"] = "normal"
    if is_odi:
        state["is_bot_match"] = True
    phase_outcomes = {"0": "Dot", "1": "Single", "2": "Double", "3": "Three",
                      "4": "Four", "6": "Six", "W": "Wicket", "WD": "Extras",
                      "NB": "Extras", "LB": "Extras"}
    phases = defaultdict(Counter)
    tactics = Counter()
    chase_bands = set()
    innings, lower_order, over_times = [], [], []
    errors = []
    start = perf_counter()
    for number in (1, 2):
        for _ in range(state["overs"] + 1):
            if cm.is_innings_over(state):
                break
            if arm in ("mixed", "surfaces"):
                legal = cm.eligible_bowlers(state)
                choice = (max(legal, key=lambda p: p["bowl_rating"]
                              - 2 * state["bowl_stats"][str(p["roster_id"])]["balls"] / 6)
                          if legal else None)
            elif is_odi:
                choice = bot_captain.pick_bowler(state)
            else:
                choice = next(iter(cm.eligible_bowlers(state)), None)
            if choice is None:
                errors.append("quota exhaustion")
                break
            if is_odi and (choice["roster_id"] == state["prev_bowler_rid"]
                           or not cm.overs_left(state, choice)):
                errors.append("illegal bowler")
                break
            state["current_bowler"] = choice
            if arm == "tactics":
                state["batting_approach"] = INTENTS[(index + state["current_over"] - 1) % 5]
                state["bowling_approach"] = PLANS[(index // 5 + (state["current_over"] - 1) // 2) % 5]
            elif arm == "mixed":
                phase = cm.approach_phase(state)
                batting = {"powerplay": (1, 5, 12, 3, 0), "middle": (1, 6, 12, 3, 0),
                           "death": (0, 1, 4, 8, 3)}[phase]
                bowling = {"powerplay": (1, 10, 4, 4, 1), "middle": (2, 10, 5, 2, 3),
                           "death": (4, 7, 3, 2, 5)}[phase]
                state["batting_approach"] = rng.choices(INTENTS, batting)[0]
                state["bowling_approach"] = rng.choices(PLANS, bowling)[0]
            elif arm in ("neutral", "surfaces", "t20", "hundred"):
                state["batting_approach"] = state["bowling_approach"] = "balanced"
            else:
                state["bowling_approach"] = bot_captain.pick_bowling_approach(state)
                state["batting_approach"] = bot_captain.pick_batting_approach(state)
            tactics.update((f"bat_{state['batting_approach']}", f"bowl_{state['bowling_approach']}"))
            if number == 2 and is_odi:
                chase_bands.add(chase_bucket(cm.chase(state)["rrr"], "ODI"))
            t0 = perf_counter()
            summary = cm.simulate_over(state)
            while summary.get("delivery_paused"):
                summary = cm.simulate_over(state)
            over_times.append(perf_counter() - t0)
            if arm != "neutral":
                bot_captain.observe_over(state, summary)
        if not cm.is_innings_over(state):
            errors.append("innings unfinished")
        balls = cm.balls_bowled(state)
        if balls != sum(p["balls"] for p in state["bowl_stats"].values()):
            errors.append("legal ball mismatch")
        if state["total_runs"] != state["extras_total"] + sum(p["runs"] for p in state["bat_stats"].values()):
            errors.append("scorecard runs mismatch")
        if is_odi and (any(p["balls"] > 60 for p in state["bowl_stats"].values()) or
                       balls > overs * 6 or state["total_wickets"] > 10):
            errors.append("illegal innings")
        batting = [p["runs"] for p in state["bat_stats"].values()]
        batting_stats = list(state["bat_stats"].values())
        tail_stats = [state["bat_stats"][str(player["roster_id"])]
                      for player in state["batting_order"][7:]]
        lower_order.append({"balls": sum(p["balls"] for p in tail_stats),
                            "dismissals": sum(bool(p["out"]) for p in tail_stats)})
        bowling_stats = list(state["bowl_stats"].values())
        positions = [ball for ball in state.get("wkt_marks", [])]
        innings.append({"runs": state["total_runs"], "balls": balls, "wickets": state["total_wickets"],
                        "extras": state["extras_total"], "centuries": sum(r >= 100 for r in batting),
                        "double_centuries": sum(r >= 200 for r in batting),
                        "fifties": sum(50 <= r < 100 for r in batting),
                        "five_wicket_hauls": sum(b["wickets"] >= 5 for b in bowling_stats),
                        "batter_balls": sum(b["balls"] for b in batting_stats),
                        "batter_dismissals": sum(bool(b.get("out")) for b in batting_stats),
                        "batter_runs": sum(batting),
                        "bowler_runs": sum(b["runs"] for b in bowling_stats),
                        "bowler_wickets": sum(b["wickets"] for b in bowling_stats),
                        "collapse": any(b - a <= 18 for a, b in zip(positions, positions[2:])),
                        "best_stand": max([state.get("partnership_runs", 0)] +
                                          [p["runs"] for p in state.get("partnership_history", [])])})
        for row in state["approach_log"]:
            counted = (row["odi_outcomes"] if is_odi else Counter(
                phase_outcomes.get(str(mark), "Extras") for mark in row["timeline"]))
            deliveries = row["deliveries"] if is_odi else len(row["timeline"])
            for phase in (row["phase"], f"{row['phase']}/inn{number}"):
                phases[phase].update(counted)
                phases[phase].update(runs=row["runs"], balls=row["balls"], deliveries=deliveries,
                                     wickets=row["wickets"], overs=int(row["balls"] == cm.balls_per_unit(state)))
                if row["balls"] == cm.balls_per_unit(state):
                    phases[phase][f"over_{row['runs']}"] += 1
        if number == 1:
            cm.end_first_innings(state)
    won = state["total_runs"] >= state["target"]
    tied = state["total_runs"] == state["target"] - 1
    winner = state["bat_team_id"] if won else state["bowl_team_id"]
    return {
        "pitch": pitch, "overs": overs, "rating_gap": strong_boost,
        "margin": (max(0, 10 - innings[1]["wickets"]) if won else
                   max(0, state["target"] - 1 - innings[1]["runs"])),
        "winner": winner if not tied else None,
        "inn": innings, "lower_order": lower_order, "phases": dict(phases), "tactics": tactics,
        "chases": {b: "won" if won else "tie" if tied else "lost" for b in chase_bands | {"all"}},
        "strong_win": (not tied and winner == 1), "tie": tied, "errors": errors,
        "state_bytes": len(json.dumps(state, separators=(",", ":"))),
        "over_times": over_times, "duration": perf_counter() - start,
        "signature": [seed, innings, dict(tactics)],
    }


def summarize(matches):
    combined = defaultdict(Counter)
    bands = defaultdict(Counter)
    tactics = Counter()
    errors = Counter()
    by_pitch = defaultdict(list)
    for sample in matches:
        by_pitch[sample["pitch"]].append(sample["inn"][0]["runs"])
        for phase, row in sample["phases"].items():
            combined[phase].update(row)
        for band, result in sample["chases"].items():
            bands[band][result] += 1
        tactics.update(sample["tactics"])
        errors.update(sample["errors"])
    phases = {}
    for phase, row in combined.items():
        d, b = row["deliveries"], row["balls"]
        overs = [int(key[5:]) for key, n in row.items() if key.startswith("over_") for _ in range(n)]
        phases[phase] = {"counts": dict(row), "rpo": 6 * row["runs"] / b,
                         "wickets_per_delivery": row["wickets"] / d,
                         "over_run_sd": pstdev(overs) if overs else 0,
                         "shares": {key: row[key] / d for key in odi._OUTCOMES}}
    innings = {}
    for idx in range(2):
        rows = [s["inn"][idx] for s in matches]
        tail = [sample["lower_order"][idx] for sample in matches]
        tail_balls = sum(row["balls"] for row in tail)
        tail_dismissals = sum(row["dismissals"] for row in tail)
        scores = [r["runs"] for r in rows]
        batting_runs = sum(row["batter_runs"] for row in rows)
        bowler_runs = sum(row["bowler_runs"] for row in rows)
        bowler_wickets = sum(row["bowler_wickets"] for row in rows)
        legal_balls = sum(row["balls"] for row in rows)
        innings[f"inn{idx + 1}"] = {
            "n": len(rows), "mean": mean(scores), "sd": pstdev(scores), "quantiles": quantiles(scores),
            **{f"{n}_plus": sum(r >= n for r in scores) for n in (300, 350, 400, 450, 500)},
            **{f"below_{n}": sum(r < n for r in scores) for n in (100, 150)},
            "all_out": sum(r["wickets"] >= 10 for r in rows),
            "lower_order": {"balls": tail_balls, "dismissals": tail_dismissals,
                            "dismissals_per_ball": tail_dismissals / tail_balls if tail_balls else None},
            "collapses": sum(r["collapse"] for r in rows),
            "mean_best_partnership": mean(r["best_stand"] for r in rows),
            "batting_average": batting_runs / max(1, sum(r["batter_dismissals"] for r in rows)),
            "batting_strike_rate": 100 * batting_runs / max(1, sum(r["batter_balls"] for r in rows)),
            "bowling_average": bowler_runs / max(1, bowler_wickets),
            "bowling_economy": 6 * bowler_runs / max(1, legal_balls),
            "bowling_strike_rate": legal_balls / max(1, bowler_wickets),
            "wickets": mean(r["wickets"] for r in rows),
            "early_endings": sum(r["balls"] < sample["overs"] * 6 for r, sample in zip(rows, matches)),
            **{field: sum(r[field] for r in rows) for field in
               ("extras", "fifties", "centuries", "double_centuries", "five_wicket_hauls")},
        }
    return {"matches": len(matches), "errors": dict(errors), "phases": phases, "innings": innings,
            "first_innings_by_pitch": {key: {"n": len(scores), "mean": mean(scores),
                                             "se": pstdev(scores) / math.sqrt(len(scores)),
                                             "quantiles": quantiles(scores)} for key, scores in by_pitch.items()},
            "run_margins": quantiles([s["margin"] for s in matches if s["chases"]["all"] == "lost"]),
            "wicket_margins": quantiles([s["margin"] for s in matches if s["chases"]["all"] == "won"]),
            "upsets": sum(s["rating_gap"] != 0 and s["winner"] == (2 if s["rating_gap"] > 0 else 1)
                          for s in matches),
            "rated_games": sum(s["rating_gap"] != 0 for s in matches),
            "match_ms": quantiles([1000 * s["duration"] for s in matches]),
            "ties": sum(s["tie"] for s in matches), "chases": dict(bands), "tactics": dict(tactics),
            "team_one_win_rate": mean(s["strong_win"] for s in matches),
            "max_state_bytes": max(s["state_bytes"] for s in matches),
            "mean_over_ms": 1000 * mean(t for s in matches for t in s["over_times"]),
            "p95_over_ms": quantiles([1000 * t for s in matches for t in s["over_times"]])["p95"],
            "reproducibility_sha256": hashlib.sha256(json.dumps(
                [s["signature"] for s in matches], sort_keys=True).encode()).hexdigest()}


def compare(result, reference):
    def interval(p, n):
        centre = (p + 1.96 ** 2 / (2 * n)) / (1 + 1.96 ** 2 / n)
        margin = 1.96 * math.sqrt((p * (1 - p) + 1.96 ** 2 / (4 * n)) / n) / (1 + 1.96 ** 2 / n)
        return [max(0, centre - margin), min(1, centre + margin)]
    phase_results = {}
    for phase in ("powerplay", "middle", "death"):
        actual, real = result["phases"][phase], reference["metrics"][phase]
        delta = {k: actual["shares"][k] - real.get(k, 0) / real["deliveries"] for k in odi._OUTCOMES}
        phase_results[phase] = {
            "run_rate_error": actual["rpo"] - real["runs_per_over"],
            "share_errors": delta,
            "rare_share_binomial_ci": {
                key: {"simulated": interval(actual["shares"][key], actual["counts"]["deliveries"]),
                      "empirical": interval(real.get(key, 0) / real["deliveries"], real["deliveries"])}
                for key in ("Three", "Six", "Wicket", "Extras")},
            "within_tolerance": (abs(actual["rpo"] - real["runs_per_over"]) <= 0.5
                                 and all(abs(v) <= 0.03 for v in delta.values()))}
    means = {}
    for key, row in result["innings"].items():
        real = reference["innings"][key]
        error = (row["mean"] - real["mean"]) / real["mean"]
        means[key] = {"relative_error": error, "within_tolerance": abs(error) <= 0.10,
                      "empirical_mean_se": real["sd"] / math.sqrt(real["n"]),
                      "simulated_mean_se": row["sd"] / math.sqrt(row["n"])}
    return {"phases": phase_results, "innings": means,
            "passed": all(x["within_tolerance"] for x in [*phase_results.values(), *means.values()])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=261923)
    parser.add_argument("--legacy-n", type=int, default=120)
    parser.add_argument("--arm", action="append", choices=ARMS)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--holdout", action="store_true")
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--version", choices=("odi-approach-1", odi_v2.VERSION))
    parser.add_argument("--overs", type=int, default=50, choices=range(21, 51), metavar="21-50")
    parser.add_argument("--checkpoint", type=int, default=1000)
    args = parser.parse_args()
    cfg = odi.new_settings(version=args.version)
    folder = Path("data/simulation_reference") / cfg["reference_version"]
    split = "holdout" if args.holdout else "development" if args.development else "training"
    sample_file = folder / (f"male_{split}.json" if odi_v2.active(cfg) else f"odi_{split}_report.json")
    raw = sample_file.read_bytes()
    data = json.loads(raw)
    report = {
        "seed": args.seed, "n_requested_per_arm": args.n,
        "n_requested_per_short_format_arm": args.legacy_n,
        "engine_version": cfg["version"], "overs": args.overs,
        "config_sha256": cfg.get("config_sha256") or hashlib.sha256(odi._SETTINGS.read_bytes()).hexdigest(),
        "reference_sha256": cfg["reference_sha256"], "comparison_data_sha256": hashlib.sha256(raw).hexdigest(),
        "comparison": {"split": split, "dates": data.get("dates")},
        "processes": args.jobs, "arms": {},
    }
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for arm in args.arm or ARMS:
            started = perf_counter()
            n = args.legacy_n if arm in ("t20", "hundred") else args.n
            samples = []
            for start in range(0, n, max(1, args.checkpoint)):
                stop = min(n, start + max(1, args.checkpoint))
                jobs = ((arm, args.seed + i, i, cfg["version"], args.overs) for i in range(start, stop))
                samples.extend(pool.map(match, jobs, chunksize=4))
                result = summarize(samples)
                result["wall_seconds"] = perf_counter() - started
                if arm in ("neutral", "adaptive") and args.overs == 50:
                    result["comparison"] = compare(result, data)
                report["arms"][arm] = result
                args.out.parent.mkdir(parents=True, exist_ok=True)
                temp = args.out.with_suffix(".tmp")
                temp.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
                temp.replace(args.out)
                print(arm, stop, round(result["wall_seconds"], 1), result["errors"],
                      {k: round(x["mean"], 1) for k, x in result["innings"].items()}, flush=True)



if __name__ == "__main__":
    main()
