"""The win / draw / loss bar on Mini Test over cards.

Read from ``config/mtest_forecast.json``, which ``tools.fit_mtest_forecast``
fits to simulated matches. **Display only**: nothing here feeds back into a
ball, so a wrong forecast can mislead a captain but never tilt a match.
"""

import functools
import json
import math
from pathlib import Path

from services import cipl_match as cm
from services import mtest_match as M
from services import mtest_rules as R

PATH = Path(__file__).resolve().parent.parent / "config" / "mtest_forecast.json"


def _strength(xi, key, n):
    """Mean of the best ``n`` ratings, which is who will bat or bowl most."""
    best = sorted((float(p.get(key) or 50) for p in xi), reverse=True)[:n]
    return sum(best) / max(1, len(best))


def features(state):
    """``(model key, inputs)`` from the batting side's point of view."""
    view, f = state["view"], R.spec(state["fmt"])
    idx = M.batting_idx(state)
    bat, bowl = M.team(state, idx)["xi"], M.team(state, 1 - idx)["xi"]
    edge = ((_strength(bat, "bat_rating", 7) - _strength(bowl, "bat_rating", 7))
            + (_strength(bat, "bowl_rating", 5) - _strength(bowl, "bowl_rating", 5))) / 10
    left = max(0.0, view["overs"] - cm.balls_bowled(view) / 6) / f["overs"]
    hand = (view["wicket_limit"] - view["total_wickets"]) / view["wicket_limit"]
    par = f["overs"] * 7.0
    n = state["innings_no"]
    final = n == R.INNINGS
    draw = bool(view["mtest"]["draw"])
    if final:
        gap = (M.target(state) - view["total_runs"]) / par
        rate = max(-1.0, min(4.0, gap / max(left, 0.05)))
        spare = 0.0
    else:
        gap, rate = M.lead(state, idx) / par, 0.0
        # Overs this innings will not use are what the chase is given.
        spare = (R.match_overs(state["fmt"]) - M.match_overs_bowled(state)) / f["overs"] - left
    x = [1.0, gap, left, hand, edge, spare, rate, left * hand, gap * left, gap * hand,
         gap * gap, rate * rate, rate * hand]
    return f"{state['fmt']}/{n}{'d' if draw else ''}", [round(v, 4) for v in x]


@functools.lru_cache(maxsize=1)
def _table():
    try:
        return json.loads(PATH.read_text())["models"]
    except (OSError, ValueError, KeyError):
        return {}


def softmax(weights, x):
    raw = [sum(w * v for w, v in zip(row, x)) for row in weights]
    top = max(raw)
    out = [math.exp(max(-50.0, r - top)) for r in raw]
    return [v / sum(out) for v in out]


def forecast(state):
    """``{"bat", "draw", "bowl"}`` as whole percentages adding up to 100.

    ``None`` when no innings is in progress or the table is missing, so a card
    leaves the bar out instead of showing an invented number.
    """
    if (state.get("view") is None or M.is_completed(state)
            or "overs" not in R.spec(state["fmt"])):
        return None
    key, x = features(state)
    weights = _table().get(key)
    if not weights:
        return None
    win, draw, loss = softmax(weights, x)
    view = state["view"]
    if view["mtest"]["draw"]:
        win = 0.0
    elif (state["innings_no"] == R.INNINGS
          and R.overs_left(view) < R.spec(state["fmt"])["draw_from"]):
        draw = 0.0                     # too late to call it
    whole = (win + draw + loss) or 1.0
    parts = [100 * v / whole for v in (win, draw, loss)]
    out = [int(v) for v in parts]
    for i in sorted(range(3), key=lambda i: out[i] - parts[i])[:100 - sum(out)]:
        out[i] += 1
    return dict(zip(("bat", "draw", "bowl"), out))
