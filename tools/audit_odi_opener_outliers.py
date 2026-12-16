"""Measure ODI batting-rating sensitivity offline using the CIPL over engine.

Run: python -m tools.audit_odi_opener_outliers --samples 320 --seed 25719
This is a fixed Flat/cloudy scenario with synthetic XIs and scripted balanced
plans, not an archived-match reconstruction or a live occurrence estimate.
"""
import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import json
from statistics import mean

from engine.realism import odi
from services import cipl_match as cm
from tools.calibrate_odi_approach import team


def trial(seed, rating):
    bat, bowl = team(1, 0), team(2, 0)
    # Keep overall and bowling ratings fixed; only batting changes.
    bat[0].update(name="Test Opener", bat_rating=rating, rating=97,
                  bowl_rating=97, category="Bowler")
    for player, strength in zip(bowl[-6:], (95, 99, 98, 97, 96, 98)):
        player["bowl_rating"] = strength
    state = cm.build_cipl_state(
        800, 50, 1, 2, 11, 22, bat, bowl, "One", "Two", -1,
        pitch_type="Flat", ball_format="ODI", rng_seed=seed,
        odi_settings=odi.new_settings(), conditions={"weather": "Cloudy"},
    )
    opener = state["batting_order"][0]
    assert (opener["roster_id"], opener["bat_rating"]) == (bat[0]["roster_id"], rating)
    for _ in range(50):
        if cm.is_innings_over(state):
            break
        eligible = cm.eligible_bowlers(state)
        state["current_bowler"] = max(
            eligible,
            key=lambda p: (p.get("bowl_rating", 0),
                           -state["bowl_stats"][str(p["roster_id"])]["balls"]),
        )
        state["batting_approach"] = state["bowling_approach"] = "balanced"
        summary = cm.simulate_over(state)
        while summary.get("delivery_paused"):
            summary = cm.simulate_over(state)
    assert cm.is_innings_over(state)
    assert state["total_runs"] == state["extras_total"] + sum(
        p["runs"] for p in state["bat_stats"].values()
    )
    assert cm.balls_bowled(state) == sum(p["balls"] for p in state["bowl_stats"].values())
    stats = state["bat_stats"][str(opener["roster_id"])]
    return stats["runs"], stats["balls"], bool(stats.get("out"))


def _paired(seed):
    return [(rating, trial(seed, rating)) for rating in (55, 85)]


def summarize(innings):
    runs = [r for r, _, _ in innings]
    return {
        "innings": len(runs),
        "mean_runs": mean(runs),
        "mean_balls": mean(b for _, b, _ in innings),
        "dismissals": sum(w for _, _, w in innings),
        "max": max(runs),
        "50_to_99": sum(50 <= r < 100 for r in runs),
        "100_plus": sum(r >= 100 for r in runs),
    }


def audit(samples, seed, workers):
    groups = defaultdict(list)

    def collect(results):
        for pair in results:
            for rating, innings in pair:
                groups[rating].append(innings)

    seeds = range(seed, seed + samples)
    if workers == 1:
        collect(map(_paired, seeds))
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            collect(pool.map(_paired, seeds, chunksize=8))
    return {"scenario": "synthetic Flat/cloudy ODI, balanced plans",
            "seed_start": seed, "engine": odi.new_settings()["version"],
            "by_batting_rating": {rating: summarize(v) for rating, v in sorted(groups.items())}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=320)
    parser.add_argument("--seed", type=int, default=25719)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    if args.samples < 1 or args.workers < 1:
        parser.error("--samples and --workers must be positive")
    print(json.dumps(audit(args.samples, args.seed, args.workers), indent=2))


if __name__ == "__main__":
    main()
