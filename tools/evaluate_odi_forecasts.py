"""Compare ODI forecast candidates using chronological, match-level cohorts.

XGBoost is an optional offline dependency. Install xgboost-cpu and numpy into
an analysis environment and pass --xgboost to include the boosted models.
"""

import argparse
from collections import defaultdict
from math import log
from pathlib import Path
from statistics import mean
import json
import struct
from time import perf_counter

from engine.realism import odi, odi_forecast, odi_v2
from engine.realism.context import BallContext, chase_bucket, wickets_bucket
from engine.sim.rng import SimRng
from tools.odi_reference import quantiles


def context(row):
    _, innings, balls, score, wickets, recent, target, gap, _, _ = row
    return BallContext(format_name="ODI", innings=innings, innings_balls=300, balls_bowled=balls,
                       over=balls // 6, runs=score, wickets=wickets, target=target, pitch="Hard",
                       bat_rating=66 + gap / 4, bowl_rating=75 - gap / 4,
                       extra={"recent_rate": recent / 5, "bat_depth": 66 + gap / 5})


def features(ctx, cfg):
    return odi_forecast.features(ctx, cfg)


def statistical(rows, cfg):
    return [odi_forecast.resource_range(ctx, cfg) if ctx.target is None else odi_forecast.resource_win(ctx, cfg)
            for ctx in rows]


def monte_carlo(rows, cfg, n):
    """Simulate a neutral continuation from the fitted window counts."""
    results = []
    for i, ctx in enumerate(rows):
        samples, wins = [], 0
        for trial in range(n):
            rng = SimRng(f"odi-projection/{i}/{trial}")
            runs, wickets = ctx.runs, ctx.wickets
            for start in range(ctx.balls_bowled, ctx.innings_balls, 6):
                unit = odi_v2.window(start, ctx.innings_balls)
                remaining = ctx.innings_balls - start
                req = (ctx.target - runs) * 6 / remaining if ctx.target else None
                dist, _, _ = odi_v2.observed(cfg["reference_version"], cfg["reference_sha256"], unit, ctx.innings,
                                             wickets_bucket(wickets), chase_bucket(req, "ODI"), cfg["ball_rules"])
                for bucket in rng.choices(range(len(dist)), dist, k=min(6, remaining)):
                    if bucket == 6:
                        wickets += 1
                    runs += 1 if bucket == 7 else odi_v2.RUNS[bucket]
                    if wickets == 10 or ctx.target and runs >= ctx.target:
                        break
                if wickets == 10 or ctx.target and runs >= ctx.target:
                    break
            wins += bool(ctx.target and runs >= ctx.target)
            samples.append(runs)
        if ctx.target is not None:
            results.append((wins + 0.5) / (n + 1))
        else:
            q = quantiles(samples)
            results.append((mean(samples), q["p10"], q["p90"]))
    return results


def _portable(model, logistic=False):
    learner = json.loads(model.save_raw(raw_format="json"))["learner"]
    base_score = float(learner["learner_model_param"]["base_score"].strip("[]"))
    if logistic:
        base_score = log(base_score / (1 - base_score))
    trees = learner["gradient_booster"]["model"]["trees"]
    exported = []
    for tree in trees:
        cuts = tree["split_conditions"]
        exact = struct.unpack(f"{len(cuts)}f", struct.pack(f"{len(cuts)}f", *cuts))
        exported.append([tree["left_children"], tree["right_children"], tree["split_indices"], exact])
    return [base_score, exported]


def xgboost(train, valid, train_contexts, val_contexts, cfg, artifact=None):
    import numpy as np
    import xgboost as xgb

    scores = [None] * len(valid)
    models = {}
    for innings in (1, 2):
        training = [(row, ctx) for row, ctx in zip(train, train_contexts) if ctx.innings == innings]
        holdout = [(i, ctx) for i, ctx in enumerate(val_contexts) if ctx.innings == innings]
        target = [row[8] - ctx.runs if innings == 1 else row[9] for row, ctx in training]
        tr = xgb.DMatrix(np.array([features(ctx, cfg) for _, ctx in training]), label=np.array(target))
        te = xgb.DMatrix(np.array([features(ctx, cfg) for _, ctx in holdout]))
        params = dict(max_depth=3, eta=0.07, nthread=1, seed=261, subsample=0.9)
        if innings == 1:
            predictions = []
            for name, quantile in (("centre", 0.50), ("low", 0.10), ("high", 0.90)):
                model = xgb.train(dict(params, objective="reg:quantileerror", quantile_alpha=quantile), tr, 90)
                predictions.append(model.predict(te))
                models[name] = _portable(model)
                check = [odi_forecast.tree_predict(models[name], features(ctx, cfg)) for _, ctx in holdout]
                if not np.allclose(check, predictions[-1], rtol=2e-6, atol=1e-4):
                    raise ValueError(f"Portable {name} tree output differs from XGBoost by {max(abs(np.array(check) - predictions[-1]))}")
            for (i, ctx), (p, lo, hi) in zip(holdout, zip(*predictions)):
                point = ctx.runs + max(0, float(p))
                scores[i] = (point, min(point, ctx.runs + max(0, float(lo))),
                             max(point, ctx.runs + max(0, float(hi))))
        else:
            model = xgb.train(dict(params, objective="binary:logistic"), tr, 90)
            models["win"] = _portable(model, logistic=True)
            check = [odi_forecast.logistic(odi_forecast.tree_predict(models["win"], features(ctx, cfg))) for _, ctx in holdout]
            predictions = model.predict(te)
            if not np.allclose(check, predictions, rtol=2e-6, atol=1e-5):
                raise ValueError("Portable chase tree output differs from XGBoost")
            for (i, _), p in zip(holdout, predictions):
                scores[i] = float(p)
    if artifact is not None:
        from tools.odi_v2_reference import write
        write(artifact, {"version": "odi-xgb-1", "reference_sha256": cfg["reference_sha256"],
                         "xgboost": xgb.__version__, "models": models})
    return scores


def evaluate(rows, values):
    # Average within each match before combining. Long chases otherwise get
    # more weight in the calibration metrics merely because they run longer.
    per_match = defaultdict(lambda: defaultdict(list))
    bins = defaultdict(list)
    for row, prediction in zip(rows, values):
        mid, innings, _, _, _, _, _, _, total, won = row
        match = per_match[mid]
        if innings == 1:
            point, low, high = prediction
            match["mae"].append(abs(total - point))
            match["coverage"].append(float(low <= total <= high))
            match["interval_score"].append(high - low + 10 * max(low - total, total - high, 0))
        else:
            p = min(1 - 1e-8, max(1e-8, prediction))
            match["brier"].append((p - won) ** 2)
            match["log_loss"].append(-(won * log(p) + (1 - won) * log(1 - p)))
            bins[min(9, int(p * 10))].append((p, won))
    keys = {key for match in per_match.values() for key in match}
    result = {key: mean(mean(match[key]) for match in per_match.values() if key in match) for key in keys}
    result["reliability"] = [{"bin": key, "n": len(v), "prediction": mean(p for p, _ in v),
                              "observed": mean(o for _, o in v)} for key, v in sorted(bins.items())]
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--train", type=Path, required=True)
    ap.add_argument("--validation", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--xgboost", action="store_true")
    ap.add_argument("--artifact", type=Path, help="export a pure-Python XGBoost model")
    ap.add_argument("--mc-trials", type=int, default=64)
    args = ap.parse_args()
    train, val = [json.loads(p.read_bytes())["snapshots"] for p in (args.train, args.validation)]
    if not val or {row[0] for row in train} & {row[0] for row in val}:
        ap.error("empty validation or match overlap")
    cfg = odi.new_settings(version=odi_v2.VERSION)
    tr, va = [[context(row) for row in rows] for rows in (train, val)]
    candidates = {"resource": lambda: statistical(va, cfg),
                  "monte_carlo": lambda: monte_carlo(va, cfg, args.mc_trials)}
    if args.xgboost:
        candidates["xgboost"] = lambda: xgboost(train, val, tr, va, cfg, args.artifact)
    results = {}
    for name, run in candidates.items():
        start = perf_counter()
        values = run()
        results[name] = dict(evaluate(val, values), end_to_end_seconds=perf_counter() - start)
    report = {"training_matches": len({row[0] for row in train}), "validation_matches": len({row[0] for row in val}),
              "fit_scope": "Historical states with neutral conditions and pre-match team strength proxies.",
              "reference_sha256": cfg["reference_sha256"], "candidates": results}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
