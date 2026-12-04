"""Summarize paired ODI results and evaluate frozen release gates."""

import argparse
from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import random
from statistics import mean, stdev
from math import sqrt

from engine.realism import odi, odi_v2
from services import cipl_match as cm, odi_approach, odi_captain
from tools.calibrate_odi_approach import team
from tools.odi_reference import quantiles

SCORE_RELATIVE = {"mean": 0.10, "median": 0.10, "sd": 0.15}
ABSOLUTE = {"rpo": 0.50, "bucket": 0.03, "wickets": 0.005, "extras": 0.01,
            "all_out": 0.05, "chase": 0.05}


def load(path):
    return json.loads(path.read_bytes())


def compare_history(after, historical):
    played = after["cohorts"]["historical"]
    details = []

    def check(label, actual, target, tolerance):
        details.append({"metric": label, "simulation": actual, "historical": target,
                        "difference": actual - target, "tolerance": tolerance,
                        "pass": abs(actual - target) <= tolerance})

    for number, (sim, hist) in enumerate(zip(played["innings"], historical["innings"]), 1):
        for k, tol in SCORE_RELATIVE.items():
            value = hist["quantiles"]["p50"] if k == "median" else hist[k]
            observed = sim["quantiles"]["p50"] if k == "median" else sim[k]
            check(f"innings/{number}/{k}", observed, value, abs(value) * tol)
        check(f"innings/{number}/all_out", sim["all_out_rate"], hist["all_out"], ABSOLUTE["all_out"])
    check("chase/win_rate", played["chase_win_rate"], historical["chase_wins"] / historical["n"], ABSOLUTE["chase"])
    for number in range(10):
        key = f"window/{number}"
        sim, hist = played["metrics"][key], historical["metrics"][key]
        label = f"overs/{5 * number + 1}-{5 * number + 5}"
        check(f"{label}/rpo", sim["runs"] * 6 / sim["balls"], hist["runs"] * 6 / hist["legal"], ABSOLUTE["rpo"])
        for bucket in odi_v2.OUTCOMES:
            check(f"{label}/{bucket}", sim.get(bucket, 0) / sim["deliveries"],
                  hist.get(bucket, 0) / hist["deliveries"], ABSOLUTE["extras" if bucket == "Extras" else "bucket"])
        check(f"{label}/all_wickets", sim["wickets"] / sim["deliveries"],
              hist["wickets"] / hist["deliveries"], ABSOLUTE["wickets"])
    return {"matches": historical["n"], "passing": sum(row["pass"] for row in details),
            "total": len(details), "pass": all(row["pass"] for row in details), "checks": details}


def describe_history(history):
    matches = history["matches"]
    results = []
    for i in range(2):
        rows = [match["innings"][i] for match in matches]
        batting = [line for row in rows for line in row["batting"]]
        bowling = [line for row in rows for line in row["bowling"]]
        totals = [row["score"] for row in rows]
        bat_runs = sum(line[0] for line in batting)
        bowl_runs = sum(line[0] for line in bowling)
        balls = sum(row["balls"] for row in rows)
        results.append({"n": len(rows), "mean_se": stdev(totals) / sqrt(len(rows)) if len(rows) > 1 else None,
                        "fifties": sum(50 <= line[0] < 100 for line in batting),
                        "centuries": sum(line[0] >= 100 for line in batting),
                        "double_centuries": sum(line[0] >= 200 for line in batting),
                        "strike_rate": 100 * bat_runs / max(1, sum(line[1] for line in batting)),
                        "batting_average": bat_runs / max(1, sum(line[2] for line in batting)),
                        "bowling_average": bowl_runs / max(1, sum(line[1] for line in bowling)),
                        "economy": 6 * bowl_runs / max(1, balls),
                        "five_fors": sum(line[1] >= 5 for line in bowling),
                        "350_plus": sum(score >= 350 for score in totals), "400_plus": sum(score >= 400 for score in totals),
                        "partnership_runs": quantiles([stand for row in rows for stand in row["stands"]]),
                        "collapses": sum(any(b[0] - a[0] <= 18 for a, b in zip(row["falls"], row["falls"][2:]))
                                         for row in rows)})
    compared = [(m["innings"][0], m["innings"][1], m["strength_gap"]) for m in matches]
    non_equal = [(a, b, gap) for a, b, gap in compared if abs(gap) >= 5 and a["score"] != b["score"]]
    return {"innings": results, "teams": len({team for match in matches for team in match["teams"]}),
            "venues": len({match["venue"] for match in matches}),
            "comparable_strength_results": len(non_equal),
            "upset_rate": mean((a["score"] > b["score"]) != (gap > 0) for a, b, gap in non_equal) if non_equal else None,
            "ties": sum(a["score"] == b["score"] for a, b, _ in compared),
            "high_chases_won": sum(a["score"] >= 349 and b["score"] > a["score"] for a, b, _ in compared),
            "low_totals_defended": sum(a["score"] < 200 and a["score"] > b["score"] for a, b, _ in compared),
            "close_finishes": sum(0 <= a["score"] - b["score"] <= 10 or
                                  (b["score"] > a["score"] and (b["balls"] >= 294 or b["wickets"] >= 8))
                                  for a, b, _ in compared)}


def compare_paired(v1_path, v2_path, seed=1710, samples=400):
    if v1_path is None or v2_path is None:
        return None

    def rows(path):
        with path.open() as stream:
            next(stream)
            return {row["index"]: row for row in map(json.loads, stream) if "error" not in row}

    before, after = rows(v1_path), rows(v2_path)
    paired = [i for i in sorted(before.keys() & after.keys()) if before[i]["historical"]]
    vectors = [(after[i]["innings"][0]["runs"] - before[i]["innings"][0]["runs"],
                after[i]["innings"][1]["runs"] - before[i]["innings"][1]["runs"],
                int(after[i]["chase"]) - int(before[i]["chase"])) for i in paired]
    if not vectors:
        return None
    r = random.Random(seed)
    draws = [[], [], []]
    for _ in range(samples):
        boot = r.choices(vectors, k=len(vectors))
        for series, values in zip(draws, zip(*boot)):
            series.append(mean(values))
    result = {}
    for key, series, values in zip(("first_innings_runs", "second_innings_runs", "chase_win_rate"), draws, zip(*vectors)):
        ordered = sorted(series)
        result[key] = {"change": mean(values), "ci95": [ordered[int(samples * .025)], ordered[int(samples * .975)]]}
    return {"matches": len(vectors), "resamples": samples, "seed": seed, "deltas": result}


def tactical_grid():
    cfg = odi.new_settings(version=odi_v2.VERSION)
    state = cm.build_cipl_state("tactical-grid", 50, 1, 2, 1, 2, team(1, 0), team(2, 0), "A", "B", 0,
                                ball_format="ODI", odi_settings=cfg, rng_seed=1)
    baseline = odi_approach.context(state, cm.eligible_bowlers(state)[0])
    bat_best, bowl_best = Counter(), Counter()
    bat_others, bowl_others = Counter(), Counter()
    for pitch in cfg["pitch"]:
        for over in (2, 8, 17, 26, 34, 41, 46, 49):
            for lost in (2, 5, 8):
                for runs, faced in ((0, 0), (10, 25), (75, 80), (110, 95)):
                    for br in (63, 81, 93):
                        for ask in (None, 5.0, 8.0, 12.0):
                            score = 5 * over
                            target = None if ask is None else score + round(ask * (50 - over))
                            extra = dict(baseline.extra, stand_balls=min(faced, 55), bat_depth=max(38, 77 - lost * 4))
                            ctx = replace(baseline, pitch=pitch, over=over, balls_bowled=over * 6,
                                          innings=1 if target is None else 2, target=target, wickets=lost, runs=score,
                                          batter_runs=runs, balls_faced=faced, bowl_rating=br, extra=extra)
                            core, node, meta = odi.baseline(ctx, cfg)
                            model = (ctx, cfg, core, node, meta, None)
                            for bowl in odi_v2.BOWL:
                                plans, scores = odi_captain.tactic_scores(model, batting=True, difficulty="hard",
                                                                         opposition={bowl: 1.0})
                                winner = plans[max(range(len(plans)), key=scores.__getitem__)]
                                bat_best[winner] += 1
                                bat_others.update(k for k, score in zip(plans, scores) if score > scores[2] + 0.02 and k != "balanced")
                            for bat in odi_v2.BAT:
                                plans, scores = odi_captain.tactic_scores(model, batting=False, difficulty="hard",
                                                                         opposition={bat: 1.0})
                                winner = plans[max(range(len(plans)), key=scores.__getitem__)]
                                bowl_best[winner] += 1
                                bowl_others.update(k for k, score in zip(plans, scores) if score > scores[1] + 0.02 and k != "balanced")
    share = max(bat_best.values()) / bat_best.total()
    return {"bat_best": bat_best, "bowl_best": bowl_best, "bat_better_than_balanced": bat_others,
            "bowl_better_than_balanced": bowl_others, "max_bat_share": share,
            "pass": (share <= 0.60 and set(bat_others) == set(odi_v2.BAT) - {"balanced"}
                     and set(bowl_others) == set(odi_v2.BOWL) - {"balanced"})}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--before", type=Path, required=True)
    ap.add_argument("--after", type=Path, required=True)
    ap.add_argument("--before-samples", type=Path)
    ap.add_argument("--after-samples", type=Path)
    ap.add_argument("--development", type=Path)
    ap.add_argument("--test", type=Path)
    ap.add_argument("--test-forecast", type=Path)
    ap.add_argument("--captain-audit", type=Path)
    ap.add_argument("--regressions-verified", action="store_true", help="full baseline and candidate runs compared")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    before, after = load(args.before), load(args.after)
    before_version, after_version = [doc["setup"]["version"] for doc in (before, after)]
    if (before_version, after_version) != (1, 2) or before["setup"]["seed"] != after["setup"]["seed"]:
        ap.error("expected version 1 and version 2 reports from paired seeds")
    dev = load(args.development) if args.development else None
    test = load(args.test) if args.test else None
    dev_comparison = [compare_history(doc, dev) for doc in (before, after)] if dev and dev["n"] else None
    dates = ((test or {}).get("provenance", {}).get("splits", {}).get("test") or {}).get("dates", ())
    fresh_test = bool(test and test["n"] >= 100 and dates and "2026-01-01" <= dates[0] <= dates[-1] < "2026-12-01")
    holdout = compare_history(after, test) if test and test["n"] and dates else None
    performance = {}
    for runner in ("interactive", "instant"):
        lhs, rhs = [doc["cohorts"][runner]["p95_over_us"] for doc in (before, after)]
        performance[runner] = {"v1_p95_over_us": lhs, "v2_p95_over_us": rhs, "ratio": rhs / lhs,
                               "pass": rhs <= 1.25 * lhs}
    tactics = tactical_grid()
    forecast_test = load(args.test_forecast) if args.test_forecast else None
    xgb = (forecast_test or {}).get("candidates", {}).get("xgboost", {})
    simple = (forecast_test or {}).get("candidates", {}).get("resource", {})
    forecast_passed = (fresh_test and forecast_test and forecast_test["validation_matches"] >= 100
                       and 0.75 <= xgb.get("coverage", 0) <= 0.85 and xgb["brier"] <= simple["brier"]
                       and xgb["mae"] <= simple["mae"])
    captain_audit = load(args.captain_audit) if args.captain_audit else None
    gates = {"volume": all(doc["all"]["completed"] >= 10000 for doc in (before, after)),
             "legality": not after["all"]["errors"], "historical_fit": bool(fresh_test and holdout and holdout["pass"]),
             "historical_forecasts": bool(forecast_passed), "tactics": tactics["pass"],
             "difficulty": bool(captain_audit and captain_audit["hard_points_share"] > 0.5),
             "performance": all(x["pass"] for x in performance.values()),
             "regressions": args.regressions_verified}
    report = {"gates": gates, "passed": all(gates.values()), "performance": performance, "tactical_grid": tactics,
              "development_comparison": dev_comparison, "independent_test": holdout,
              "historical_provenance": (test or {}).get("provenance"),
              "historical_descriptive": describe_history(test) if test and test["n"] else None,
              "v1_independent_test": compare_history(before, test) if holdout else None,
              "captain_audit": captain_audit,
              "independent_forecast_comparison": forecast_test,
              "paired_intervals": compare_paired(args.before_samples, args.after_samples),
              "before": before, "after": after}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
