"""Fit ``config/mtest_forecast.json`` from simulated Tests, then check it.

    python -m tools.fit_mtest_forecast --mini 4000 --classic 2000 --grand 3000 --day 1500

One small softmax model per format, innings and "draw called"; the four lengths
of a five-day Test share theirs, and ``--day`` is how many matches of each. The
matches are split in three, and each third is forecast by a fit of the other two,
so every line of the calibration table comes from matches that fit never saw. The
models written to the file use them all. Overs of one match share its result, so
a band is judged by its matches.
The balance report for the same matches is printed first. A format given 0
matches keeps the models it already has.
"""

import argparse
import json
from collections import defaultdict

import numpy as np

from services import fiveday_rules as D
from services import mtest_forecast as F
from tools import calibrate_fiveday
from tools.calibrate_mtest import report, run


def points(games, fmt):
    """Every over of every match as ``key -> [(inputs, outcome, match, format)]``."""
    out = defaultdict(list)
    for number, g in enumerate(games):
        for batting, (key, x) in g["points"]:
            result = 1 if g["winner"] is None else 0 if g["winner"] == batting else 2
            out[key].append((x, result, number, fmt))
    return out


def fit_one(rows, ridge=2.0, steps=60):
    """Multinomial logistic regression by damped Newton steps."""
    x = np.array([r[0] for r in rows])
    y = np.eye(3)[[r[1] for r in rows]]
    n, d = x.shape
    w = np.zeros((3, d))
    penalty = np.full(d, ridge)
    penalty[0] = 0.01
    for _ in range(steps):
        z = x @ w.T
        p = np.exp(z - z.max(1, keepdims=True))
        p /= p.sum(1, keepdims=True)
        moved = 0.0
        for k in range(3):
            grad = x.T @ (p[:, k] - y[:, k]) + penalty * w[k]
            curve = (x * (p[:, k] * (1 - p[:, k]))[:, None]).T @ x + np.diag(penalty + 1e-6)
            step = 0.5 * np.linalg.solve(curve, grad)
            w[k] -= step
            moved = max(moved, float(np.abs(step).max()))
        if moved < 1e-4:
            break
    return [[round(float(v), 4) for v in row] for row in w]


def fit(rows_by_key):
    return {key: fit_one(rows) for key, rows in sorted(rows_by_key.items()) if len(rows) >= 40}


def check(rows_by_key):
    """Three-fold calibration in five bands. Returns the worst gap, in points."""
    bands = defaultdict(lambda: [0, 0.0, 0, set()])
    for fold in range(3):
        models = fit({key: [r for r in rows if r[2] % 3 != fold]
                      for key, rows in rows_by_key.items()})
        for key, rows in rows_by_key.items():
            if key not in models:
                continue
            for x, result, number, fmt in rows:
                if number % 3 != fold:
                    continue
                for k, p in enumerate(F.softmax(models[key], x)):
                    if k == 0 and key.endswith("d"):
                        continue
                    b = bands[(fmt, ("win", "draw", "loss")[k], min(4, int(p * 5)))]
                    b[0] += 1
                    b[1] += p
                    b[2] += result == k
                    b[3].add(number)
    worst = 0.0
    for (fmt, what, band), (n, said, was, seen) in sorted(bands.items()):
        gap = 100 * (said - was) / n
        flag = ""
        if len(seen) >= 100:
            worst = max(worst, abs(gap))
            flag = "  <--" if abs(gap) > 7 else ""
        print(f"  {fmt:8}{what:5}{band * 20:3}-{band * 20 + 20:<4} matches={len(seen):<5} "
              f"said {said / n:.0%} was {was / n:.0%}{flag}")
    print(f"worst band with 100+ matches: {worst:.1f} points")
    return worst


def main():
    ap = argparse.ArgumentParser()
    for fmt, n in (("mini", 4000), ("classic", 2000), ("grand", 3000), ("day", 1500)):
        ap.add_argument(f"--{fmt}", type=int, default=n)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    data, kept = defaultdict(list), {}
    for fmt in ("mini", "classic", "grand", "day"):
        n = getattr(a, fmt)
        if not n:
            kept.update({k: v for k, v in F._table().items() if k.startswith(fmt + "/")})
        elif fmt != "day":
            games = run([(fmt, 50_000 + s, {"trace": True}) for s in range(n)], a.workers)
            report(fmt, games)
            data.update(points(games, fmt))
        else:
            for a_day in D.PER_DAY:
                games = calibrate_fiveday.run(a_day, n, a.workers, first=50_000, trace=True)
                calibrate_fiveday.report(a_day, games)
                for key, rows in points(games, D.key_for(a_day)).items():
                    data[key] += rows
    check(data)
    F.PATH.write_text(json.dumps({
        "_readme": "Written by python -m tools.fit_mtest_forecast. Do not edit by hand.",
        "models": {**kept, **fit(data)}}, separators=(",", ":")) + "\n")
    print("wrote", F.PATH, {k: len(v) for k, v in sorted(data.items())})


if __name__ == "__main__":
    main()
