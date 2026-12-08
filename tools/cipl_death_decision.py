"""Conservative decision gate for the four IPL 2020 finish indicators.

This only evaluates completed paired benchmark JSON. It never sets an outcome,
changes a coefficient, or treats historical finish counts as quotas.
Usage:
    python -m tools.cipl_death_decision selection.json
    python -m tools.cipl_death_decision selection.json --holdout holdout.json
"""
import argparse
import json
from pathlib import Path

METRICS = ("reached_over20", "reached_ball120", "enter20_need_le18",
           "one_left_win_or_tie_le6")
STOCK = "0.4"
REFERENCE = 28.4


def evaluate(report, share):
    stock, trial = report["arms"][STOCK], report["arms"][share]
    n = report["matches_per_arm"]
    delta = {}
    for key in METRICS:
        a, b = stock["finishes"][key], trial["finishes"][key]
        if a["denominator"] != n or b["denominator"] != n:
            raise ValueError("Unexpected finish denominator")
        p = trial["paired_vs_40"][key]
        if p["paired_n"] != n:
            raise ValueError("Unexpected paired denominator")
        delta[key] = dict(stock=a["count"], trial=b["count"],
                          delta_pp=p["delta_pp"],
                          approx_95ci_pp=p["approx_95ci_pp"])
    a = stock["death"]["scoreless_legal_pct_legal"]
    b = trial["death"]["scoreless_legal_pct_legal"]
    closer = abs(b - REFERENCE) <= abs(a - REFERENCE)
    by_innings = {}
    for inn in ("1", "2"):
        old = stock["by_innings"][inn]["scoreless_legal_pct_legal"]
        new = trial["by_innings"][inn]["scoreless_legal_pct_legal"]
        by_innings[inn] = dict(stock=old, trial=new)
    # This is deliberately stricter than a point-estimate improvement.
    # All four must improve, with positive approximate paired lower bounds.
    # The intervals are screening evidence, not proof of a universal effect.
    passes = (all(d["delta_pp"] > 0 and d["approx_95ci_pp"][0] > 0
                  for d in delta.values()) and closer)
    return dict(passes=passes, finishes=delta, matches=n,
                scoreless_legal_pct=dict(stock=a, trial=b, reference=REFERENCE),
                scoreless_no_farther_from_reference=closer,
                scoreless_by_innings=by_innings)


def choose(selection, holdout=None):
    if selection["matches_per_arm"] < 1000:
        raise ValueError("Need at least 1000 selection matches per arm")
    assessments = {s: evaluate(selection, s) for s in selection["arms"]
                   if s != STOCK}
    eligible = sorted((s for s, d in assessments.items() if d["passes"]),
                      key=lambda s: abs(float(s) - float(STOCK)))
    proposed = eligible[0] if eligible else None
    if not proposed or holdout is None:
        return dict(selection=assessments, proposed=proposed,
                    confirmed=None, retain_stock=True)
    if holdout["matches_per_arm"] < 1000:
        raise ValueError("Need at least 1000 holdout matches per arm")
    if not (selection["seed_end"] < holdout["seed_start"] or
            holdout["seed_end"] < selection["seed_start"]):
        raise ValueError("Selection and holdout seeds overlap")
    for key in ("env", "chase_model_control", "chase_model_balls",
                "singles_share", "pitches", "lineup_gaps", "tactics"):
        if selection[key] != holdout[key]:
            raise ValueError(f"Different benchmark settings: {key}")
    confirmed = evaluate(holdout, proposed)
    # No switching to a different candidate using holdout data.
    return dict(selection=assessments, proposed=proposed, holdout=confirmed,
                confirmed=proposed if confirmed["passes"] else None,
                retain_stock=not confirmed["passes"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("selection", type=Path)
    parser.add_argument("--holdout", type=Path)
    args = parser.parse_args()
    selection = json.loads(args.selection.read_text())
    holdout = json.loads(args.holdout.read_text()) if args.holdout else None
    print(json.dumps(choose(selection, holdout), indent=2))


if __name__ == "__main__":
    main()
