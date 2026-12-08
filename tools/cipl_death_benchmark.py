"""Paired, offline /cipl death-rotation calibration. No production tuning.

Run from repository root with its normal dependencies installed.
python -m tools.cipl_death_benchmark --matches 1000 --seed 20261208 --shares .40 .25 .30 .35 --out selection.json
Use a distinct seed for holdout, and another for the 60-match comparison.
The harness does not choose a winner or modify any drama settings.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
import itertools
import json
import logging
import math
import os
from pathlib import Path
import random
from statistics import mean, stdev
from unittest.mock import patch

from engine import death_rotation, match_random
from engine.realism import integration as realism
from services import cipl_match as cm
from tools.pitch_calibration import make_xi, REAL_BAT_MIX, REAL_BOWL_MIX

PITCHES = ("Flat", "Hard", "Even", "Bouncy", "Dry", "Green", "Dusty", "Dead")
LINEUPS = (0, 10, -10)
STOCK = .40
CANDIDATES = (.40, .25, .30, .35)
FINISH_KEYS = ("chase_won", "tie", "reached_over20", "reached_ball120",
               "enter20_need_le18", "one_left_win_or_tie_le6")
# Supplied references; NOT results from running this harness.
IPL2020 = dict(matches=60, reached_over20=38, reached_ball120=26,
               enter20_need_le18=17, one_left_win_or_tie_le6=7)
IPL_SCORELESS_LEGAL_PCT = 28.4


def candidate_outcome(original, share):
    """Trial override confined to the CIPL caller, never the global engine API.

    For offline, single-threaded use only. Restore the original constant even
    if an engine call raises. Stock behavior elsewhere is not changed.
    """
    def call(*args, **kwargs):
        fmt = kwargs.get("format_config")
        ctx = kwargs.get("match_context") or {}
        if death_rotation.active(kwargs.get("over_number", -1),
                                 getattr(fmt, "name", None),
                                 ctx.get("innings_balls")):
            with patch.object(death_rotation, "DOT_SHARE", share):
                return original(*args, **kwargs)
        return original(*args, **kwargs)
    return call


@contextmanager
def seeded(seed):
    previous = random.getstate()
    random.seed(seed)
    try:
        # Some modules use task-local RNG, some the stdlib, and the engine
        # itself receives a per-match seed. Reset all of those for each arm.
        with match_random.use(random.Random(seed)):
            yield
    finally:
        random.setstate(previous)


def _rated_xi(tag, offset, delta):
    xi = make_xi(tag, offset)
    for p in xi:
        for key in ("bat_rating", "bowl_rating"):
            p[key] = max(1, min(100, p[key] + delta))
        p["rating"] = max(p["bat_rating"], p["bowl_rating"])
    return xi


def _plans(seed, mix):
    rng = random.Random(f"{seed}/tactics")
    def pick(values):
        keys, weights = zip(*values)
        return rng.choices(keys, weights=weights)[0]
    return {(inn, over): (pick(REAL_BAT_MIX), pick(REAL_BOWL_MIX))
            if mix == "real" else ("balanced", "balanced")
            for inn in (1, 2) for over in range(1, 21)}


def _play_innings(state, plans):
    for _ in range(20):
        if cm.is_innings_over(state):
            break
        over = state["current_over"]
        state["current_bowler"] = cm.eligible_bowlers(state)[0]
        bat, bowl = plans[state["innings"], over]
        state["batting_approach"] = bat
        state["bowling_approach"] = bowl
        cm.simulate_over(state)
    if not cm.is_innings_over(state):
        raise AssertionError("Innings did not finish in 20 overs")


def delivery_counts(events, target):
    """Count from actual scorebook telemetry, never rendered ball labels.

    Scoreless legal: zero TEAM runs, including wicket balls.
    Ordinary dot: scoreless legal AND no dismissal. Realized 1/2/3/4/6:
    batter runs on legal deliveries; wicket counts are independent.
    Also retain all-delivery boundary counts, including no-ball bat runs.
    """
    counters = defaultdict(Counter)
    legal, runs, wickets = Counter(), Counter(), Counter()
    finish = dict.fromkeys(FINISH_KEYS, False)
    first_119_seen = False
    for row in events:
        inn = int(row["innings"])
        before = legal[inn]
        over = before // 6 + 1
        if over > 20:
            raise AssertionError("Delivery after 120 legal balls")
        team_runs, bat_runs = int(row["team_runs"]), int(row["bat_runs"])
        is_legal, wicket = bool(row["legal"]), bool(row["wicket"])
        if inn == 2:
            need = target - runs[inn]
            if before == 114 and not finish["reached_over20"]:
                finish["reached_over20"] = True
                finish["enter20_need_le18"] = 1 <= need <= 18
            if before == 119 and not first_119_seen:
                first_119_seen = True
                # Six ties if seven are needed to win; no need to assume a
                # particular final outcome or count a wide as a legal ball.
                finish["one_left_win_or_tie_le6"] = 1 <= need <= 7
        c = counters[inn, over]
        c["deliveries"] += 1
        c["runs"] += team_runs
        c["wickets"] += wicket
        if bat_runs in (4, 6):
            c[f"all_bat_{bat_runs}"] += 1
        if is_legal:
            c["legal"] += 1
            c["scoreless_legal"] += team_runs == 0
            c["ordinary_dot"] += team_runs == 0 and not wicket
            if bat_runs in (1, 2, 3, 4, 6):
                c[f"bat_{bat_runs}"] += 1
            legal[inn] += 1
        runs[inn] += team_runs
        wickets[inn] += wicket
    finish["reached_ball120"] = legal[2] == 120
    return counters, legal, runs, wickets, finish


def play(seed, pitch, gap, mix, share):
    plans = _plans(seed, mix)
    with seeded(seed), patch.object(cm, "calculate_outcome",
                                    candidate_outcome(cm.calculate_outcome, share)):
        a, b = _rated_xi("A", 1, 0), _rated_xi("B", 101, gap)
        state = cm.build_cipl_state(1, 20, 10, 20, 111, 222, a, b,
                                    "A", "B", -1, pitch, False,
                                    ball_format="T20", rng_seed=seed)
        _play_innings(state, plans)
        first = (state["total_runs"], state["total_wickets"], cm.balls_bowled(state))
        cm.end_first_innings(state)
        _play_innings(state, plans)
        second = (state["total_runs"], state["total_wickets"], cm.balls_bowled(state))
        result = cm.compute_result(state)
        counts, legal, runs, wickets, finish = delivery_counts(
            state["record_deliveries"], state["target"])
        assert (runs[1], wickets[1], legal[1]) == first, "First innings telemetry mismatch"
        assert (runs[2], wickets[2], legal[2]) == second, "Chase telemetry mismatch"
        finish["chase_won"] = result["margin_type"] == "wickets"
        finish["tie"] = result["tie"]
        return counts, dict(seed=seed, pitch=pitch, gap=gap, tactics=mix,
                            first=first, second=second, **finish)


def rates(c):
    legal, delivered = c["legal"], c["deliveries"]
    keys = ("ordinary_dot", "scoreless_legal", "bat_1", "bat_2",
            "bat_3", "bat_4", "bat_6")
    # Keep zeros explicit and denominators visible even when an over is empty.
    return dict(deliveries=delivered, legal=legal, runs=c["runs"], wickets=c["wickets"],
                **{k: c[k] for k in keys},
                **{f"{k}_pct_legal": 100*c[k]/legal if legal else None for k in keys},
                all_bat_4=c["all_bat_4"], all_bat_6=c["all_bat_6"],
                all_bat_4_pct=100*c["all_bat_4"]/delivered if delivered else None,
                all_bat_6_pct=100*c["all_bat_6"]/delivered if delivered else None,
                runs_per_over=6*c["runs"]/legal if legal else None)


def aggregate(rows, counters):
    n = len(rows)
    total = sum((counters[inn, over] for inn in (1, 2)
                 for over in range(16, 21)), Counter())
    return dict(matches=n,
                finishes={key: dict(count=sum(r[key] for r in rows), denominator=n)
                          for key in FINISH_KEYS},
                death=rates(total),
                by_innings={str(inn): rates(sum((counters[inn, over]
                                                for over in range(16,21)), Counter()))
                            for inn in (1,2)},
                by_over={str(over): rates(counters[1,over]+counters[2,over])
                         for over in range(16,21)},
                by_innings_over={f"{inn}:{over}": rates(counters[inn,over])
                                 for inn in (1,2) for over in range(1,21)})


def paired(stock, trial):
    assert [r["seed"] for r in stock] == [r["seed"] for r in trial]
    out = {}
    for key in FINISH_KEYS:
        diffs = [int(b[key])-int(a[key]) for a,b in zip(stock,trial)]
        effect = mean(diffs)
        se = stdev(diffs)/math.sqrt(len(diffs)) if len(diffs)>1 else 0
        out[key] = dict(paired_n=len(diffs), gained=diffs.count(1),
                        lost=diffs.count(-1), delta_pp=100*effect,
                        approx_95ci_pp=[100*(effect-1.96*se),100*(effect+1.96*se)])
    return out


def benchmark(n, seed, shares):
    grid = list(itertools.product(PITCHES, LINEUPS, ("balanced", "real")))
    schedule_rng = random.Random(f"{seed}/schedule")
    cases = []
    while len(cases) < n:
        schedule_rng.shuffle(grid)
        cases.extend(grid)
    cases = cases[:n]
    outputs = {}
    raw = {}
    for share in shares:
        counters = defaultdict(Counter)
        strata = defaultdict(lambda: ([], defaultdict(Counter)))
        rows = []
        for i, (pitch, gap, mix) in enumerate(cases):
            match_seed = seed + i
            counts, row = play(match_seed, pitch, gap, mix, share)
            rows.append(row)
            for key, c in counts.items():
                counters[key].update(c)
            for label in (f"pitch:{pitch}", f"lineup:{gap}", f"tactics:{mix}"):
                group_rows, group_counts = strata[label]
                group_rows.append(row)
                for key, c in counts.items():
                    group_counts[key].update(c)
            if (i+1) % 100 == 0:
                print(f"share={share:.2f} {i+1}/{n}", flush=True)
        key = str(share)
        raw[key] = rows
        outputs[key] = aggregate(rows, counters)
        outputs[key]["strata"] = {label: aggregate(rr, cc)
                                  for label, (rr, cc) in strata.items()}
    for key in outputs:
        outputs[key]["paired_vs_40"] = paired(raw[str(STOCK)], raw[key])
    return dict(matches_per_arm=n, seed_start=seed, seed_end=seed+n-1,
                stock_share=STOCK, singles_share=death_rotation.SINGLE_SHARE,
                pitches=PITCHES, lineup_gaps=LINEUPS, tactics=["balanced","real"],
                chase_model_control=cm.CHASE_MODEL_CONTROL,
                chase_model_balls=cm.CHASE_MODEL_BALLS,
                env={k:os.environ.get(k) for k in
                     ("CC_CHASE_MODEL","SIM_REALISM_ENABLED","SIM_REALISM_FORMATS",
                      "SIM_REALISM_SHADOW_MODE","SIM_DRAMA_ENABLED","SIM_DRAMA_PRESET")},
                reference_ipl2020=IPL2020, reference_scoreless_legal_pct=IPL_SCORELESS_LEGAL_PCT,
                arms=outputs, paired_match_rows=raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matches", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=20261208)
    parser.add_argument("--shares", nargs="+", type=float, default=CANDIDATES)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.matches < 1 or STOCK not in args.shares or any(s not in CANDIDATES for s in args.shares):
        parser.error("Use positive matches and a stock .40 arm; choices .40 .25 .30 .35")
    if death_rotation.DOT_SHARE != STOCK or death_rotation.SINGLE_SHARE != .80:
        raise SystemExit("Stock rotation changed; re-audit the benchmark base")
    logging.disable(logging.CRITICAL)
    report = benchmark(args.matches, args.seed, list(dict.fromkeys(args.shares)))
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
