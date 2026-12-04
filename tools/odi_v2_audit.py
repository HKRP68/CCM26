"""Reproduce the short-format parity and ODI difficulty checks."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import random
from statistics import mean

from engine.realism import odi
from services import bot_captain, cipl_match as cm
from tools.calibrate_odi_approach import team


def short_format_signatures(n=40):
    signatures = {}
    for label, fmt, overs in (("T10", "T20", 10), ("T20", "T20", 20), ("The100", "The100", 20)):
        rows = []
        for seed in range(n):
            random.seed(seed)
            state = cm.build_cipl_state(f"parity-{seed}", overs, 1, 2, 1, 2, team(1, 0), team(2, 0),
                                        "A", "B", 0, ball_format=fmt, rng_seed=seed)
            for innings in (1, 2):
                while not cm.is_innings_over(state):
                    state["current_bowler"] = cm.eligible_bowlers(state)[0]
                    state["batting_approach"] = state["bowling_approach"] = "balanced"
                    cm.simulate_over(state)
                rows.append({key: state[key] for key in ("total_runs", "total_wickets", "extras_total", "bat_stats",
                                                         "bowl_stats", "timeline", "over_runs")})
                if innings == 1:
                    cm.end_first_innings(state)
        signatures[label] = sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    return {"matches_per_format": n, "signatures": signatures}


def captain_trial(task):
    seed, index = task
    pair, mirror = divmod(index, 2)
    hard = mirror + 1
    pitch = ("Green", "Dry", "Hard", "Flat", "Dead")[pair % 5]
    overs = (25, 40, 50)[pair % 3]
    config = odi.new_settings(version="odi-approach-2")
    s = cm.build_cipl_state(f"ai-audit-{pair}", overs, 1, 2, 1, 2, team(1, 0), team(2, 0),
                            "A", "B", 0, pitch_type=pitch, ball_format="ODI", odi_settings=config,
                            rng_seed=seed + pair)
    for number in (1, 2):
        while not cm.is_innings_over(s):
            s["bot_difficulty"] = "hard" if s["bowl_team_id"] == hard else "easy"
            s["current_bowler"] = bot_captain.pick_bowler(s)
            s["bowling_approach"] = bot_captain.pick_bowling_approach(s)
            s["bot_difficulty"] = "hard" if s["bat_team_id"] == hard else "easy"
            s["batting_approach"] = bot_captain.pick_batting_approach(s)
            cm.simulate_over(s)
        if number == 1:
            cm.end_first_innings(s)
    if s["total_runs"] == s["target"] - 1:
        return 0.5
    winner = s["bat_team_id"] if s["total_runs"] >= s["target"] else s["bowl_team_id"]
    return float(winner == hard)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("check", choices=("short-formats", "captain"))
    p.add_argument("--n", type=int)
    p.add_argument("--seed", type=int, default=499_268)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if args.check == "short-formats":
        result = short_format_signatures(args.n or 40)
    else:
        n = args.n or 240
        if n < 2 or n % 2:
            p.error("the captain audit needs an even number of matches")
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            scores = list(pool.map(captain_trial, ((args.seed, i) for i in range(n)), chunksize=4))
        result = {"matches": n, "seed": args.seed, "hard_wins": scores.count(1.0),
                  "easy_wins": scores.count(0.0), "ties": scores.count(0.5), "hard_points_share": mean(scores)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
