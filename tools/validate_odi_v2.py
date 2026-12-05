"""Factorial tactical sweep and retrospective chase-forecast calibration."""
import argparse
from collections import Counter
import json
from itertools import product
from pathlib import Path
from statistics import mean

from engine.realism import odi, odi_v2
from engine.realism.context import BallContext
from services import bot_captain, bot_tactics, cipl_match as cm, odi_approach
from services.pitch_report import WEATHERS
from tools.calibrate_odi_approach import team


def tactics(cfg):
    batting, bowling = Counter(), Counter()
    regrets = {difficulty: {"bat": [], "bowl": []} for difficulty in ("easy", "normal", "hard")}
    seen = set()
    for i, (pitch, weather, window, innings) in enumerate(
            product(cfg["pitch"], WEATHERS, range(10), (1, 2))):
        state = cm.build_cipl_state(
            str(i), 50, 1, 2, 11, 22, team(1, i % 21 - 10), team(2, i % 17 - 8), "A", "B",
            -50, pitch_type=pitch, ball_format="ODI", odi_settings=cfg, rng_seed=i)
        over = 1 + window * 5 + i % 5
        wickets = (i // 3) % 10 if window > 1 else i % 4
        state.update(innings=innings, current_over=over, total_wickets=wickets,
                     total_runs=round((over - 1) * (4 + (i % 6) * 0.6)),
                     target=160 + i % 231 if innings == 2 else None,
                     next_batsman_idx=min(11, 2 + wickets))
        if state["target"] and state["total_runs"] >= state["target"]:
            state["target"] = state["total_runs"] + 1 + i % 36
        state["conditions"] = {"weather": weather, "humidity": ("Low", "Medium", "High")[i % 3],
                               "wind_strength": ("Calm", "Light", "Moderate", "Strong")[i % 4],
                               "dew": (None, "Light", "Moderate", "Heavy")[i % 4]}
        # Vary the striker, pace/spin matchup, batter age, reading and workload
        # without conditioning the sweep on either captain's unrevealed intent.
        striker = min(9, wickets)
        state["striker_idx"], state["non_striker_idx"] = striker, striker + 1
        batter = state["batting_order"][striker]
        state["bat_stats"][str(batter["roster_id"])]["balls"] = min(over * 4, (i % 9) * 11)
        state["current_bowler"] = state["bowl_xi"][5 + i % 6]
        state["last_bat_approach"] = ("ultra", "aggressive", "rotate")[i % 3]
        state["last_bowl_approach"] = ("aggressive", "mixed", "variation")[i % 3]
        state["bat_repeat"] = state["bowl_repeat"] = i % 12
        state["approach_log"] = [{"over": k, "innings": innings, "balls": 6,
                                   "bowler_rid": state["current_bowler"]["roster_id"]}
                                  for k in range(max(1, over - (i % 7) * 2), over, 2)]
        model = odi_approach.delivery_model(state)
        ctx, _, _, _, _, _ = model
        seen.add((pitch, weather, window, innings, ctx.bowling_family))
        matrix = bot_tactics.payoff_matrix(state, state["current_bowler"])
        for column in zip(*matrix):
            batting[bot_tactics.BAT_KEYS[max(range(5), key=column.__getitem__)]] += 1
        for row in matrix:
            bowling[bot_tactics.BOWL_KEYS[min(range(5), key=row.__getitem__)]] += 1
        bat_values = dict(zip(bot_tactics.BAT_KEYS, map(mean, matrix)))
        bowl_values = dict(zip(bot_tactics.BOWL_KEYS, map(mean, zip(*matrix))))
        for difficulty, values in regrets.items():
            state["bot_difficulty"] = difficulty
            bat_pick = bot_captain.pick_batting_approach(state)
            bowl_pick = bot_captain.pick_bowling_approach(state)
            values["bat"].append(max(bat_values.values()) - bat_values[bat_pick])
            values["bowl"].append(bowl_values[bowl_pick] - min(bowl_values.values()))
    return {"contexts": len(seen), "approach_pairs": 25 * len(seen),
            "batting_best_responses": dict(batting), "bowling_best_responses": dict(bowling),
            "mean_utility_regret_by_difficulty": {
                key: {side: mean(values) for side, values in sides.items()}
                for key, sides in regrets.items()}}


def calibration(cfg, folder, split):
    report = json.loads((folder / f"male_{split}.json").read_bytes())
    rows = report["prediction_rows"]
    actual = [r[-1] for r in rows]
    metrics = {}
    for model in ("context", "phase_only", "base_rate"):
        forecast = []
        for balls, runs, wickets, target, _ in rows:
            ctx = BallContext(format_name="ODI", over=balls // 6, innings=2, innings_balls=300,
                              balls_bowled=balls, runs=runs, wickets=wickets, target=target,
                              pitch="Even", pitch_wear=(300 + balls) / 600)
            if model == "context":
                chance = odi_approach.win_chance(target - runs, 300 - balls, 10 - wickets, ctx, cfg)
            elif model == "phase_only":
                chance = odi_approach.win_chance(target - runs, 300 - balls, 10 - wickets, ctx,
                                                phase_only_settings(cfg))
            else:
                chance = 0.5
            forecast.append(chance)
        bins = []
        for lo in range(0, 100, 10):
            eligible = [(q, y) for q, y in zip(forecast, actual)
                        if lo <= min(99.99, q * 100) < lo + 10]
            if eligible:
                bins.append({"from_percent": lo, "n": len(eligible),
                             "prediction": mean(p for p, _ in eligible),
                             "observed": mean(y for _, y in eligible)})
        metrics[model] = {"brier": mean((p - y) ** 2 for p, y in zip(forecast, actual)),
                          "calibration_bins": bins}
    return {"matches": len(report["match_ids"]), "checkpoints": len(rows),
            "dates": report["dates"], "models": metrics}


def phase_only_settings(cfg):
    """Reuse the previous resource curve with the same basic phase rates."""
    return {"version": "odi-approach-1", "phase_rates": cfg["phase_rates"], "pitch": cfg["pitch"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--holdout", action="store_true")
    args = parser.parse_args()
    cfg = odi.new_settings(version=odi_v2.VERSION)
    folder = Path("data/simulation_reference") / cfg["reference_version"]
    report = {"version": cfg["version"], "config_sha256": cfg["config_sha256"],
              "tactics": tactics(cfg),
              "projection": calibration(cfg, folder, "holdout" if args.holdout else "development")}
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(report["tactics"], {k: round(v["brier"], 4) for k, v in report["projection"]["models"].items()})


if __name__ == "__main__":
    main()
