"""Public analytics from completed ODI overs and the advisory projection."""
from collections import defaultdict

from engine.realism import odi_v2
from services import odi_approach


def public_payload(state):
    if not odi_v2.active(state.get("odi_settings") or {}):
        return None
    innings_no = state.get("innings", 1)
    first = state.get("inn1_approach_log") if innings_no == 2 else state.get("approach_log")
    second = state.get("approach_log") if innings_no == 2 else []
    standings = [state.get("inn1_partnership_history") if innings_no == 2 else state.get("partnership_history"),
                 state.get("partnership_history") if innings_no == 2 else []]
    result = []
    for number, (rows, partnerships) in enumerate(zip((first, second), standings), 1):
        runs = legal = 0
        series = []
        phases, spells, plans = defaultdict(lambda: [0, 0, 0]), defaultdict(lambda: [0, 0, 0]), {}
        for row in rows or ():
            runs += row["runs"]
            legal += row["balls"]
            target, limit = row.get("target"), row.get("overs_limit")
            remain = limit * 6 - legal if limit else 0
            series.append({"over": row["over"], "runs": row["runs"], "total": runs,
                           "rate": round(6 * runs / legal, 2) if legal else None,
                           "required": round(6 * max(0, target - runs) / remain, 2)
                           if target and remain > 0 else None, "wickets": row["wickets"]})
            for group in (phases[row["phase"]], spells[row["bowler"]],
                          plans.setdefault(f"{row.get('bat') or 'balanced'} / {row.get('bowl') or 'balanced'}",
                                           [0, 0, 0])):
                group[0] += row["balls"]
                group[1] += row["runs"]
                group[2] += row["wickets"]
        order = ("powerplay", "middle", "death")
        result.append({"number": number, "overs": series,
                       "phases": [[p, *phases[p]] for p in order if p in phases],
                       "bowlingOvers": [[name, *record] for name, record in spells.items()],
                       "approaches": [[name, *record] for name, record in sorted(plans.items())],
                       "partnerships": [[p.get("batsman1"), p.get("batsman2"), p["runs"], p["balls"]]
                                        for p in (partnerships or ())]})
    return {"innings": result, "projection": odi_approach.projection(state),
            "envelope": odi_approach.scoring_envelope(state),
            "chance": [{"over": row["over"], "chance": row["chasing"]}
                       for row in (state.get("chase_history") or ())]}
