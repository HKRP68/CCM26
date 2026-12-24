"""Measure the field settings: is any field simply the best one?

    python tools/field_balance.py

Two views, both from the solver the bot captain uses (``services.bot_tactics``):

* by situation: what the over is worth to the batting side under each field,
  once both captains play it well. The lowest is the field to set.
* by intent: the same against a batter who always plays one intent.

Run it after changing ``engine/field_settings.py``.
"""

import os
import sys
from collections import Counter
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine import field_settings as F                               # noqa: E402
from services import bot_tactics as T, cipl_match as cm              # noqa: E402

PITCHES = ("Flat", "Even", "Green", "Dusty")
#: (over, runs, wickets) of a first innings, from a flying start to a collapse.
SITUATIONS = {
    "powerplay": ((1, 0, 0), (2, 12, 0), (3, 28, 0), (4, 14, 3), (5, 30, 2), (6, 52, 0), (6, 38, 1)),
    "middle": ((7, 62, 0), (8, 55, 2), (8, 40, 5), (10, 90, 1), (12, 100, 2), (12, 70, 6),
               (14, 95, 6), (15, 130, 3), (16, 150, 2)),
    "death": ((17, 140, 4), (17, 165, 2), (18, 150, 7), (18, 160, 4), (19, 150, 3), (19, 175, 6),
              (20, 170, 8), (20, 190, 4)),
}


def _player(rid, category, bat, bowl, style):
    return {"roster_id": rid, "player_id": rid, "name": f"P{rid}", "rating": max(bat, bowl),
            "category": category, "bat_rating": bat, "bowl_rating": bowl,
            "bowl_style": style, "bowl_hand": "Right", "bat_hand": "Right"}


def _xi(base):
    bats = [_player(base + i, "Batsman", 86 - i, 30, "Fast") for i in range(1, 7)]
    return bats + [_player(base + i, "Bowler" if i > 8 else "All-rounder", 35 if i > 8 else 70, 82,
                           "Off spin" if i % 2 else "Fast") for i in range(7, 12)]


def situation(over, runs, wickets, pitch="Even", balls=0, scored=0):
    """A first innings at the start of ``over``, bowler already chosen."""
    state = F.enable(cm.build_cipl_state(1, 20, 1, 2, 3, 4, _xi(0), _xi(100), "A", "B", -1, pitch,
                                         False, ball_format="T20"))
    state.update(current_over=over, total_runs=runs, total_wickets=wickets, striker_idx=wickets,
                 non_striker_idx=wickets + 1, next_batsman_idx=wickets + 2)
    state["bat_stats"][str(state["batting_order"][wickets]["roster_id"])].update(
        balls=balls, runs=scored)
    state["current_bowler"] = cm.eligible_bowlers(state)[0]
    return state


def by_situation(phase, pitches=PITCHES):
    """``[(name, {field: value})]``. Each score is met by a new batter and a set one."""
    return [(f"{pitch} {runs}/{down} over {over}{' set' if balls else ''}",
             T.field_values(situation(over, runs, down, pitch, balls, scored)))
            for pitch in pitches for over, runs, down in SITUATIONS[phase]
            for balls, scored in ((0, 0), (24, 38))]


def by_intent(phase, pitches=PITCHES):
    """``{field: {intent: value}}`` with the bowling plan at its solved mix."""
    rows = {key: dict.fromkeys(T.BAT_KEYS, 0.0) for key in F.PHASE_FIELDS[phase]}
    states = [situation(*spot, pitch) for pitch in pitches for spot in SITUATIONS[phase]]
    for state in states:
        for key in rows:
            matrix, _bat, plan, _value = T.solved_over({**state, "field_setting": key})
            for i, intent in enumerate(T.BAT_KEYS):
                rows[key][intent] += sum(
                    v * (plan[b] if isinstance(plan, dict) else plan[j])
                    for j, (b, v) in enumerate(zip(T.BOWL_KEYS, matrix[i]))) / len(states)
    return rows


def report(phase):
    rows = by_situation(phase)
    best = Counter(min(v, key=v.get) for _n, v in rows)
    out = [f"\n{phase}: value to the batting side, lowest is the field to set"]
    for key in F.PHASE_FIELDS[phase]:
        gap = [v[key] - v[F.STANDARD] for _n, v in rows]
        out.append(f"  {key:16s} best in {best[key]:2d}/{len(rows)}   against standard: "
                   f"mean {sum(gap) / len(gap):+.2f}  from {min(gap):+.2f} to {max(gap):+.2f}")
    for key, row in by_intent(phase).items():
        out.append(f"  {key:16s} " + "  ".join(f"{i} {v:6.2f}" for i, v in row.items()))
    return "\n".join(out)


if __name__ == "__main__":
    with Pool(len(F.PHASE_FIELDS)) as pool:
        print("\n".join(pool.map(report, F.PHASE_FIELDS)))
