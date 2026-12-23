"""The win / draw / loss bar on Test cards.

Read from ``config/mtest_forecast.json``, which ``tools.fit_mtest_forecast``
fits to simulated matches. **Display only**: nothing here feeds back into a
ball, so a wrong forecast can mislead a captain but never tilt a match.
"""

import functools
import json
import math
from pathlib import Path

from services import cipl_match as cm
from services import fiveday_match as T
from services import fiveday_rules as D
from services import mtest_form as form
from services import mtest_match as M
from services import mtest_rules as R

PATH = Path(__file__).resolve().parent.parent / "config" / "mtest_forecast.json"


def _strength(xi, key, n):
    """Mean of the best ``n`` ratings, which is who will bat or bowl most."""
    best = sorted((float(p.get(key) or 50) for p in xi), reverse=True)[:n]
    return sum(best) / max(1, len(best))


def _edge(state, idx):
    """How much stronger the batting side is, around -3 to 3."""
    bat, bowl = M.team(state, idx)["xi"], M.team(state, 1 - idx)["xi"]
    return ((_strength(bat, "bat_rating", 7) - _strength(bowl, "bat_rating", 7))
            + (_strength(bat, "bowl_rating", 5) - _strength(bowl, "bowl_rating", 5))) / 10


#: What a five-day forecast knows by name. An even pitch and 40 overs a day are
#: the plain case; a pitch that isn't listed counts as even.
_PITCHES = ("Hard", "Flat", "Green", "Dry", "Dusty", "Bouncy")
_LENGTHS = (30, 50, 60)


#: Runs the tenth, ninth and eighth wickets add, as shares of the average one, and
#: what each of the others adds. The same at every day length, over 1,200 matches.
_TAIL, _STAND = (0.33, 0.44, 0.68), 1.06


def _log_odds(p, edge):
    """Around -2 to 2, and never quite sure of anything."""
    p = min(1 - edge, max(edge, p))
    return math.log(p / (1 - p)) / 3


def _holding_out(overs, wickets, pace):
    """Log odds that this many wickets last this many overs, if they fall as often
    as they usually do."""
    falls = overs * pace["rate"] / pace["par"]
    return _log_odds(sum(math.exp(-falls) * falls ** i / math.factorial(i)
                         for i in range(wickets)), 0.005)


@functools.lru_cache(maxsize=None)
def _chances(par):
    """``chances[wickets][runs]``: that these wickets make these runs, given the time."""
    chances = [[0.0] * (25 * par + 1)]
    for left in range(1, 11):
        stand = par * (_TAIL[left - 1] if left <= len(_TAIL) else _STAND)
        run_first = stand / (1 + stand)            # the next run comes before a wicket
        row = [1.0]
        for runs in range(1, len(chances[0])):
            row.append(run_first * row[-1] + (1 - run_first) * chances[-1][runs])
        chances.append(row)
    return chances


def _getting_there(need, wickets, pace):
    """Log odds of making the runs before the wickets go, however long it takes."""
    row = _chances(pace["par"])[wickets]
    return _log_odds(row[min(need, len(row) - 1)], 0.002)


def _fiveday(state):
    """One model an innings for every day length.

    Runs are counted in innings (ten average wickets) and time in how long an
    innings lasts, so a day of 30 overs and one of 60 look alike.
    """
    view, n, idx = state["view"], state["innings_no"], M.batting_idx(state)
    a_day = D.per_day(state["fmt"])
    pace, left = D.PACE[a_day], T.overs_left(state)
    runs = 10 * pace["par"]
    time, hand = left * pace["rate"] / runs, (10 - view["total_wickets"]) / 10
    if n == R.INNINGS:
        need = max(0, M.target(state) - view["total_runs"])
        gap, rate = min(2.5, need / runs), min(4.0, need / max(1, left) / pace["rate"])
        hold = _holding_out(left, 10 - view["total_wickets"], pace)
        make = _getting_there(need, 10 - view["total_wickets"], pace)
    else:
        gap = max(-2.5, min(2.5, M.lead(state, idx) / runs))
        rate = hold = make = 0.0
    pair = [form.confidence(view, rid) for rid in T._pair_ids(view)]
    calm = (sum(pair) / len(pair) - 45) / 20
    wet = sum(sky["rain_chance"] for sky in state["sky"][state["clock"]["day"]:]) / 100
    x = [1.0, gap, hand, time, _edge(state, idx), gap * hand, gap * time, hand * time, gap * gap,
         time * time, rate, rate * rate, rate * hand, hand * hand, hold, hold * rate, make, calm, wet,
         *(float(state["pitch_type"] == p) for p in _PITCHES), *(float(a_day == d) for d in _LENGTHS)]
    return f"day/{n}", [round(v, 4) for v in x]


def features(state):
    """``(model key, inputs)`` from the batting side's point of view."""
    if D.is_fiveday(state["fmt"]):
        return _fiveday(state)
    view, f = state["view"], R.spec(state["fmt"])
    idx = M.batting_idx(state)
    edge = _edge(state, idx)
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

    ``None`` when no innings is in progress, or the table is missing or was fitted
    to other inputs, so a card leaves the bar out instead of inventing a number.
    """
    if state.get("view") is None or M.is_completed(state):
        return None
    key, x = features(state)
    weights = _table().get(key)
    if not weights or len(weights[0]) != len(x):
        return None
    win, draw, loss = softmax(weights, x)
    view, last = state["view"], state["innings_no"] == R.INNINGS
    if D.is_fiveday(state["fmt"]):
        if last and M.target(state) - view["total_runs"] > 36 * T.overs_left(state):
            win = 0.0
    elif view["mtest"]["draw"]:
        win = 0.0
    elif last and R.overs_left(view) < R.spec(state["fmt"])["draw_from"]:
        draw = 0.0                     # too late to call it
    whole = (win + draw + loss) or 1.0
    parts = [100 * v / whole for v in (win, draw, loss)]
    out = [int(v) for v in parts]
    for i in sorted(range(3), key=lambda i: out[i] - parts[i])[:100 - sum(out)]:
        out[i] += 1
    return dict(zip(("bat", "draw", "bowl"), out))
