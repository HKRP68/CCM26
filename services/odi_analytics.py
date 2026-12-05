"""Public analytics from completed ODI overs and the advisory projection."""
from collections import defaultdict

from engine.approach_modifiers import BATTING_APPROACHES, BOWLING_APPROACHES
from services import odi_approach


_PLAN_LABELS = {
    "bat": {key: label for key, _, label in BATTING_APPROACHES},
    "bowl": {key: label for key, _, label in BOWLING_APPROACHES},
}


def public_payload(state, my_role=None, *, completed=False):
    if not odi_approach.is_v2(state):
        return None
    innings_no = state.get("innings", 1)
    bot_match = bool(state.get("is_bot_match") or state.get("is_vsbot"))
    private = not completed if bot_match else state.get("play_mode") == "app"
    my_side = {"batting": "bat", "bowling": "bowl"}.get(my_role)
    plan_scope = ("own" if my_side else "hidden") if private else "both"
    first = state.get("inn1_approach_log") if innings_no == 2 else state.get("approach_log")
    second = state.get("approach_log") if innings_no == 2 else []
    current_stands = list(state.get("partnership_history") or [])
    if state.get("partnership_balls") or state.get("partnership_runs"):
        order = state.get("batting_order") or []
        indices = (state.get("striker_idx", 0), state.get("non_striker_idx", 1))
        names = [order[i].get("name") if isinstance(i, int) and 0 <= i < len(order) else None
                 for i in indices]
        current_stands.append({"batsman1": names[0], "batsman2": names[1],
                               "runs": state.get("partnership_runs", 0),
                               "balls": state.get("partnership_balls", 0)})
    standings = [state.get("inn1_partnership_history") if innings_no == 2 else current_stands,
                 current_stands if innings_no == 2 else []]
    result = []
    for number, (rows, partnerships) in enumerate(zip((first, second), standings), 1):
        sides = ("bat", "bowl")
        if private:
            if my_side is None:
                sides = ()
            elif number == innings_no:
                sides = (my_side,)
            else:
                sides = ("bowl" if my_side == "bat" else "bat",)
        runs = legal = 0
        series = []
        phases, plans = defaultdict(lambda: [0, 0, 0]), {}
        spells, previous = [], {}
        for row in rows or ():
            runs += row["runs"]
            legal += row["balls"]
            target, limit = row.get("target"), row.get("overs_limit")
            remain = limit * 6 - legal if limit else 0
            series.append({"over": row["over"], "runs": row["runs"], "total": runs,
                           "rate": round(6 * runs / legal, 2) if legal else None,
                           "required": round(6 * max(0, target - runs) / remain, 2)
                           if target and remain > 0 else None, "wickets": row["wickets"]})
            name = row["bowler"]
            spell = previous.get(name)
            if spell is None or row["over"] - spell[2] > 2:
                spell = [name, row["over"], row["over"], [0, 0, 0]]
                previous[name] = spell
                spells.append(spell)
            spell[2] = row["over"]
            groups = [phases[row["phase"]], spell[3]]
            if sides:
                plan = " / ".join(_PLAN_LABELS[side].get(row.get(side), "Balanced") for side in sides)
                groups.append(plans.setdefault(plan, [0, 0, 0]))
            for group in groups:
                group[0] += row["balls"]
                group[1] += row["runs"]
                group[2] += row["wickets"]
        order = ("powerplay", "middle", "death")
        result.append({"number": number, "overs": series,
                       "phases": [[p, *phases[p]] for p in order if p in phases],
                       "bowlingSpells": [[f"{name} · {first}–{last}", *record]
                                         for name, first, last, record in spells],
                       "approaches": [[name, *record] for name, record in sorted(plans.items())],
                       "partnerships": [[p.get("batsman1"), p.get("batsman2"), p["runs"], p["balls"]]
                                        for p in (partnerships or ())]})
    return {"innings": result, "currentInnings": innings_no, "scheduledOvers": state["overs"],
            "approachScope": plan_scope,
            "projection": odi_approach.projection(state),
            "envelope": odi_approach.scoring_envelope(state),
            "chance": [{"over": row["over"], "chance": row["chasing"]}
                       for row in (state.get("chase_history") or ())]}
