"""Paired ODI production-runner benchmarks with resumable JSONL samples."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean, pstdev
from time import perf_counter, thread_time_ns

from engine.realism import odi
from engine.sim.config import get_config
from engine.sim.match import MatchSetup, Team, _Match, simulate_match
from engine.sim.models import MatchTime, Weather
from engine.sim.rng import SimRng
from services import bot_captain, cipl_match as cm, rain_interruption
from tools.calibrate_odi_approach import INTENTS, PLANS, team
from tools.odi_reference import quantiles

PITCHES = ("Green", "Dry", "Hard", "Flat", "Dead")
WEATHER = ("Clear and Sunny", "Overcast", "Hot and Dry", "Humid", "Light Rain Earlier")
SKIES = ((12, 45, 28, 4), (84, 70, 24, 24), (6, 28, 38, 0), (46, 87, 30, 12), (75, 89, 24, 60))


def settings(version):
    if version == 1:
        return odi.new_settings()
    return odi.new_settings(version="odi-approach-2")


def spec(index):
    # The first three matches in ten form a comparable uninterrupted 50-over
    # arm. Other factors rotate independently across the coverage matrix.
    block, lane = divmod(index, 10)
    instant = lane in (2, 9)
    historical = lane < 3
    overs = 50 if historical else 21 + (block * 7 + lane * 11) % 30
    pitch = "Hard" if historical else PITCHES[(block + lane * 2) % 5]
    weather = 0 if historical else (block // 5 + lane * 3) % 5
    bias = (0, 0, 0, 8, 14, -8)[(block + lane) % 6]
    base = 0 if historical else (-8, 0, 5)[(block // 6 + lane) % 3]
    return instant, historical, overs, pitch, weather, base, bias


def snap_cipl(state):
    return {"runs": state["total_runs"], "legal_balls": cm.balls_bowled(state),
            "wickets": state["total_wickets"], "all_out": state["total_wickets"] == 10,
            "extras": state["extras_total"], "target": state.get("target"), "max_overs": state["overs"],
            "batting": [{"runs": v["runs"], "balls": v["balls"], "out": v.get("out", False),
                         "fours": v.get("fours", 0), "sixes": v.get("sixes", 0)} for v in state["bat_stats"].values()],
            "bowling": [{"balls": v["balls"], "runs": v["runs"], "wkts": v["wickets"]}
                        for v in state["bowl_stats"].values() if v["balls"]],
            "partnerships": [*state["partnership_history"], {"runs": state["partnership_runs"]}],
            "fow": [{"runs": row[0], "over": row[3]} for row in state["fow"]]}


def interactive(cfg, index, seed, overs, pitch, weather, a, b):
    first = 1 if index % 2 == 0 else 2
    side, other = (a, b) if first == 1 else (b, a)
    condition = {"weather": WEATHER[weather], "day_night": "Night" if index % 3 == 0 else "Day",
                 "dew": "Heavy" if weather in (3, 4) and index % 3 == 0 else None,
                 "temperature": SKIES[weather][2], "climate": {"rainChance": SKIES[weather][3]},
                 "humidity": "High" if weather in (3, 4) else "Medium"}
    from services import weather_drift
    import random
    condition = weather_drift.plan(condition, overs, random.Random(seed))
    s = cm.build_cipl_state(str(seed), overs, first, 3 - first, first, 3 - first, side, other,
                            f"Team {first}", f"Team {3-first}", 0, pitch_type=pitch,
                            conditions=condition, ball_format="ODI", odi_settings=cfg, rng_seed=seed)
    s["scheduled_overs"] = overs
    s["bot_difficulty"] = ("easy", "normal", "hard")[index % 3]
    innings, events, times, errors = [], [], [], []
    lane = index % 10
    for number in (1, 2):
        while not cm.is_innings_over(s):
            t0 = thread_time_ns()
            bowler = bot_captain.pick_bowler(s)
            if bowler is None:
                raise RuntimeError(f"No legal bowler at {number}:{s['current_over']}")
            if bowler["roster_id"] == s.get("prev_bowler_rid") or cm.overs_left(s, bowler) <= 0:
                errors.append("illegal bowler")
            s["current_bowler"] = bowler
            if lane in (1, 6, 8):
                s["batting_approach"] = bot_captain.pick_batting_approach(s)
                s["bowling_approach"] = bot_captain.pick_bowling_approach(s)
            elif lane > 2:
                s["batting_approach"], s["bowling_approach"] = INTENTS[(index // 10) % 5], PLANS[(index // 50) % 5]
            else:
                s["batting_approach"] = s["bowling_approach"] = "balanced"
            summary = cm.simulate_over(s)
            if summary.get("delivery_paused"):
                raise RuntimeError(f"Paused seeded match at {number}:{s['current_over']}")
            if lane in (1, 6, 8):
                bot_captain.observe_over(s, summary)
            times.append((thread_time_ns() - t0) // 1000)
            row = s["approach_log"][-1]
            events.append((number, row["over"] - 1, s["overs"], row["odi_outcomes"], row["runs"], row["balls"],
                           row["wickets"], row["bat"], row["bowl"]))
            if weather:
                rain_rng = SimRng(f"{seed}/rain/{number}/{s['current_over']}")
                rain_interruption.apply(s, rain_interruption.roll(s, rain_rng))
        innings.append(snap_cipl(s))
        if number == 1:
            cm.end_first_innings(s)
    winner = s["bat_team_id"] if s["total_runs"] >= s["target"] else s["bowl_team_id"]
    return innings, events, times, winner, errors, len(json.dumps(s)), len(s.get("rain") or [])


class InstrumentedV1(_Match):
    def __init__(self, setup, cfg):
        super().__init__(setup, cfg)
        self.observed = []
        self.times = []
        self.outcomes = Counter()

    def _apply_result(self, inn, batter, bowler, res, over_idx, rng):
        self.outcomes["Extras" if res.extra_type else res.bucket] += 1
        return super()._apply_result(inn, batter, bowler, res, over_idx, rng)

    def play_over(self, inn, over_idx, holder):
        self.outcomes = Counter()
        before = inn.legal_balls
        t0 = thread_time_ns()
        runs, wickets = super().play_over(inn, over_idx, holder)
        self.times.append((thread_time_ns() - t0) // 1000)
        self.observed.append((inn.number, over_idx, inn.max_overs, self.outcomes, runs,
                              inn.legal_balls - before, wickets, None, None))
        return runs, wickets


def instant(version, seed, overs, pitch, weather, index, a, b):
    cloud, humidity, temp, rain = SKIES[weather]
    setup = MatchSetup(fmt="ODI", team1=Team("Team 1", a), team2=Team("Team 2", b), pitch=pitch,
                       overs=overs, seed=seed, commentary=False, weather=Weather(cloud, humidity, rain, temp),
                       time=MatchTime(is_day_night=index % 3 == 0))
    if version == 1:
        m = InstrumentedV1(setup, get_config())
        result = m.run()
        innings = [i.summary() for i in m.innings]
        events, times, rain_events = m.observed, m.times, m.rain_events
    else:
        events, times = [], []
        setup.odi_settings = settings(version)
        setup.odi_observer = lambda row, time_us: (events.append(row), times.append(time_us))
        result = simulate_match(setup)
        innings, rain_events = result["innings"], result["rain"]
        result = result["result"]
    return innings, events, times, (1 if result["winner"] == "Team 1" else 2), [], None, len(rain_events)


def work(task):
    version, seed, index = task
    instant_match, historical, overs, pitch, weather, base, gap = spec(index)
    a, b = team(1, base + gap), team(2, base)
    start = perf_counter()
    try:
        if instant_match:
            rows, events, times, winner, errors, size, rain = instant(version, seed, overs, pitch, weather, index, a, b)
        else:
            rows, events, times, winner, errors, size, rain = interactive(settings(version), index, seed, overs, pitch, weather, a, b)
    except (ValueError, KeyError, RuntimeError) as exc:
        return {"index": index, "error": f"{type(exc).__name__}: {exc}"}
    phases, tactics = defaultdict(Counter), Counter()
    for number, over, length, counts, runs, balls, wickets, batting, bowling in events:
        counts = dict(counts)
        for key in (f"window/{min(9, over * 10 // length)}", f"innings/{number}"):
            phases[key].update({**counts, "runs": runs, "balls": balls, "wickets": wickets,
                                "deliveries": sum(counts.values())})
        if batting:
            tactics.update((f"bat/{batting}", f"bowl/{bowling}"))
    innings = []
    for row in rows:
        bat, bowl = row["batting"], row["bowling"]
        runs = row["runs"]
        if row["legal_balls"] != sum(p["balls"] for p in bowl):
            errors.append("legal ball mismatch")
        if runs != row["extras"] + sum(p["runs"] for p in bat):
            errors.append("scorecard runs mismatch")
        if row["legal_balls"] > overs * 6 or row["wickets"] > 10 or any(p["balls"] > 6 * -(-overs // 5) for p in bowl):
            errors.append("illegal innings")
        balls_at_fall = [6 * int(str(f["over"]).split(".")[0]) + int(str(f["over"]).partition(".")[2] or 0)
                         for f in row["fow"]]
        innings.append({"runs": runs, "balls": row["legal_balls"], "wickets": row["wickets"], "extras": row["extras"],
                        "all_out": row["all_out"], "target": row["target"],
                        "centuries": sum(p["runs"] >= 100 for p in bat),
                        "fifties": sum(50 <= p["runs"] < 100 for p in bat),
                        "double_centuries": sum(p["runs"] >= 200 for p in bat),
                        "dismissed": sum(bool(p["out"]) for p in bat), "bat_runs": sum(p["runs"] for p in bat),
                        "faced": sum(p["balls"] for p in bat), "fours": sum(p["fours"] for p in bat),
                        "sixes": sum(p["sixes"] for p in bat), "bowler_wickets": sum(p["wkts"] for p in bowl),
                        "bowler_runs": sum(p["runs"] for p in bowl), "five_fors": sum(p["wkts"] >= 5 for p in bowl),
                        "stands": [p["runs"] for p in row["partnerships"]],
                        "collapse": any(b - a <= 18 for a, b in zip(balls_at_fall, balls_at_fall[2:]))})
    chase = innings[-1]["runs"] >= innings[-1]["target"]
    tied = innings[-1]["runs"] == innings[-1]["target"] - 1
    return {"index": index, "seed": seed, "runner": "instant" if instant_match else "interactive",
            "overs": overs, "pitch": pitch, "weather": weather, "gap": gap, "historical": historical,
            "rain": rain, "innings": innings, "metrics": phases, "errors": errors, "tactics": tactics,
            "chase": chase, "tie": tied, "upset": bool(gap and not tied and winner != (1 if gap > 0 else 2)),
            "size": size, "over_us": times, "wall_s": perf_counter() - start}


def summary(rows):
    good = [row for row in rows if "error" not in row]
    output = {"n": len(rows), "completed": len(good), "errors": dict(Counter(
        error for row in rows for error in row.get("errors", [row.get("error")])))}
    if not good:
        return output
    output["p95_over_us"] = quantiles([v for row in good for v in row["over_us"]]).get("p95")
    output["chase_win_rate"] = mean(row["chase"] for row in good)
    output["tie_rate"] = mean(row["tie"] for row in good)
    output["rain_matches"] = sum(bool(row["rain"]) for row in good)
    output["high_chases_won"] = sum(row["chase"] and row["innings"][1]["target"] >= 350 for row in good)
    output["low_totals_defended"] = sum(not (row["chase"] or row["tie"]) and row["innings"][1]["target"] <= 200
                                        for row in good if row["overs"] == 50 and not row["rain"])
    output["close_finishes"] = sum(
        row["tie"] or (row["chase"] and (row["innings"][1]["wickets"] >= 8 or
                       row["overs"] * 6 - row["innings"][1]["balls"] <= 6))
        or (not row["chase"] and row["innings"][1]["target"] - row["innings"][1]["runs"] <= 11)
        for row in good if not row["rain"])
    sizes = [row["size"] / 1024 for row in good if row.get("size")]
    output["state_p95_kib"] = quantiles(sizes).get("p95")
    output["upset_rate"] = mean([row["upset"] for row in good if row["gap"]] or [0])
    totals = defaultdict(Counter)
    tactics = Counter()
    for row in good:
        tactics.update(row["tactics"])
        for key, counts in row["metrics"].items():
            totals[key].update(counts)
    output["tactics"] = tactics
    output["metrics"] = totals
    output["innings"] = []
    for n in range(2):
        inn = [row["innings"][n] for row in good]
        scores = [row["runs"] for row in inn]
        count = lambda k: sum(row[k] for row in inn)
        output["innings"].append({"mean": mean(scores), "sd": pstdev(scores), "quantiles": quantiles(scores),
                                  "350_plus": sum(s >= 350 for s in scores), "400_plus": sum(s >= 400 for s in scores),
                                  "all_out_rate": mean(row["all_out"] for row in inn), "collapses": count("collapse"),
                                  "strike_rate": 100 * count("bat_runs") / max(1, count("faced")),
                                  "batting_average": count("bat_runs") / max(1, count("dismissed")),
                                  "bowling_average": count("bowler_runs") / max(1, count("bowler_wickets")),
                                  "economy": 6 * count("bowler_runs") / max(1, count("balls")),
                                  "partnership_runs": quantiles([v for row in inn for v in row["stands"]]),
                                  **{k: count(k) for k in ("centuries", "double_centuries", "fifties", "five_fors", "extras", "wickets")}})
    model_only = [{k: v for k, v in row.items() if k not in {"over_us", "wall_s"}} for row in good]
    output["replay_sha256"] = sha256(json.dumps(model_only, sort_keys=True).encode()).hexdigest()
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", type=int, choices=(1, 2), required=True)
    parser.add_argument("--n", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=621_050)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--samples", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    args.samples.parent.mkdir(parents=True, exist_ok=True)
    metadata = {"version": args.version, "seed": args.seed, "settings": settings(args.version)}
    rows = {}
    if args.samples.exists():
        with args.samples.open() as stream:
            if json.loads(next(stream)) != metadata:
                parser.error("sample file was created with different settings")
            for line in stream:
                row = json.loads(line)
                rows[row["index"]] = row
    else:
        args.samples.write_text(json.dumps(metadata) + "\n")
    jobs = ((args.version, args.seed + i, i) for i in range(args.n) if i not in rows)
    with args.samples.open("a", buffering=1) as stream, ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for row in pool.map(work, jobs, chunksize=4):
            rows[row["index"]] = row
            stream.write(json.dumps(row, separators=(",", ":")) + "\n")
    values = [rows[i] for i in range(args.n)]
    result = {"setup": metadata, "all": summary(values), "cohorts": {}}
    groups = defaultdict(list)
    for row in values:
        if "runner" in row:
            for key in (row["runner"], f"pitch/{row['pitch']}", f"overs/{row['overs']}", f"weather/{row['weather']}"):
                groups[key].append(row)
            if row["historical"]:
                groups["historical"].append(row)
    result["cohorts"] = {key: summary(rows) for key, rows in groups.items()}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
