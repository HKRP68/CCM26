"""AI captain decisions for the ISPL special overs.

Pure heuristics over a match-state dict, shared by three callers so they never
disagree:

* the AI captain in a bot match (``/isplbot``),
* the instant sim (``/sim ISPL``), where the AI makes every call,
* the live over-by-over handler's **timeout defaults** — a captain who does not
  answer "tape ball?" in time should not forfeit a match, so the clock applies
  the same choice the AI would have made.

Every function takes the live state and returns the value the matching
``services.cipl_picks`` pick kind expects, so a bot choice and a human tap go
through exactly the same validation.

The choices are weighted by the match situation and then drawn, not fixed. A
captain who always bowls the tape ball in overs 1 and 2 and always calls the
50-50 in over 6 is one the opponent only has to play once.
"""

import math
import random

from services import ispl_rules as R

#: How far above the weakest eligible bowler the AI will still challenge.
CHALLENGE_SPREAD = 4.0


def _bowling_rating(player) -> float:
    for key in ("bowl_rating", "bowling_rating", "rating"):
        try:
            value = (player or {}).get(key)
            if value is not None:
                return float(value)
        except (TypeError, ValueError):
            continue
    return 50.0


def _is_pace(player) -> bool:
    return R.bowling_family(player) == "pace"


def _wickets_lost(state) -> int:
    try:
        return int((state or {}).get("total_wickets") or 0)
    except (TypeError, ValueError):
        return 0


# ── Shared reads ──────────────────────────────────────────────────────────

def _draws(state, kind, rng=None):
    """Where this decision's randomness comes from.

    ``/sim`` passes its own stream. A live match derives one from the match,
    innings and over, so a decision asked for again (a restart, a timeout that
    races a tap) comes out the same, while no two matches follow one script.
    """
    if rng is not None:
        return rng
    state = state or {}
    if state.get("match_id") is None:
        return random
    return random.Random("ispl:%s:%s:%s:%s" % (
        state["match_id"], state.get("innings", 1), R.current_over(state), kind))


def _attack_average(state) -> float:
    ratings = [_bowling_rating(p) for p in ((state or {}).get("bowl_xi") or [])
               if R._can_bowl(p)]
    return sum(ratings) / len(ratings) if ratings else 50.0


def _balls_faced(state):
    """Balls faced by the two batters at the crease (either engine's state)."""
    state = state or {}
    if state.get("batters_balls") is not None:
        return list(state["batters_balls"])
    order, stats = state.get("batting_order") or [], state.get("bat_stats") or {}
    out = []
    for key in ("striker_idx", "non_striker_idx"):
        index = state.get(key)
        if isinstance(index, int) and 0 <= index < len(order):
            entry = stats.get(str(order[index].get("roster_id"))) or {}
            out.append(int(entry.get("balls") or 0))
    return out


def _settled(state) -> float:
    """0 for two new batters, 1 for a pair that has had a good look."""
    faced = _balls_faced(state)
    if not faced:
        return 0.5
    return min(1.0, sum(min(b, 12) for b in faced) / (12.0 * len(faced)))


def _innings_nearly_done(state) -> bool:
    """Could this innings plausibly end before many more overs are bowled?"""
    state = state or {}
    if _wickets_lost(state) >= 6:
        return True
    target = state.get("target")
    return bool(target) and int(target) - int(state.get("total_runs") or 0) <= 24


# ── 50-50 over ────────────────────────────────────────────────────────────

def choose_fifty50_bowler(state, rng=None):
    """The bowler to challenge: one of the weakest eligible ones (§59b).

    Usually the weakest, but anybody within ``CHALLENGE_SPREAD`` points is a
    live option, so the bowling side cannot simply hide one man. Returns a
    player dict, or None when nobody is eligible.
    """
    eligible = R.fifty50_eligible_bowlers(state)
    if not eligible:
        return None
    weakest = min(_bowling_rating(p) for p in eligible)
    options = [p for p in eligible
               if _bowling_rating(p) <= weakest + CHALLENGE_SPREAD]
    weights = [math.exp((weakest - _bowling_rating(p)) / 2.0) for p in options]
    return _draws(state, "f50_bowler", rng).choices(options, weights)[0]


def choose_fifty50_over(state, rng=None) -> int:
    """Which over carries the challenge, or ``0`` to decline.

    A settled pair goes straight away; a side that has lost wickets or has new
    batters in waits. Each over is also worth more the weaker the bowler who
    could be challenged for it: whoever bowled the last over cannot bowl the
    next. Declining only gives up the choice of bowler, so the AI does it only
    when there is nobody to challenge.
    """
    average, settled = _attack_average(state), _settled(state)
    trouble = min(1.0, _wickets_lost(state) / 5.0)
    overs, weights = [], []
    for over in R.fifty50_selectable_overs(state):
        eligible = R.fifty50_eligible_bowlers(state, over)
        if not eligible:
            continue
        edge = average - min(_bowling_rating(p) for p in eligible)
        ready = {6: 0.4 + 1.6 * settled * (1 - trouble),
                 7: 0.9,
                 8: 0.4 + 0.8 * trouble + 0.4 * (1 - settled)}.get(over, 1.0)
        overs.append(over)
        weights.append(ready * math.exp(max(-10.0, min(10.0, edge)) / 6.0))
    if not overs:
        return 0
    return _draws(state, "f50_over", rng).choices(overs, weights)[0]


# ── Tape-ball over ────────────────────────────────────────────────────────

def choose_tape_over(state, rng=None) -> int:
    """``1`` to bowl this over with the tape ball, else ``0`` (§59a).

    Compulsory when the quota forces it. Otherwise it goes to a pace bowler,
    since the extra pace off the pitch suits them. It is likelier with a good
    one on, against a settled pair that needs breaking, and as the overs left
    to use it run out. An innings about to finish early gets it whoever is on.
    """
    due = R.tape_due(state)
    if due is None:
        return 0
    if due == "forced":
        return 1
    used = R.tape_overs_used(state)
    if used < R.TAPE_MIN and _innings_nearly_done(state):
        return 1            # compulsory, and there may be no later over
    bowler = (state or {}).get("current_bowler") or {}
    if not _is_pace(bowler):
        return 0
    chance = 0.30 if used < R.TAPE_MIN else 0.18
    edge = _bowling_rating(bowler) - _attack_average(state)
    chance *= 1.0 + max(-0.5, min(0.5, edge / 12.0))
    chance *= 0.8 + 0.6 * _settled(state)
    left = R.total_overs(state) - R.current_over(state)
    if used < R.TAPE_MIN and left <= 5:
        chance = max(chance, 0.95 - 0.1 * left)
    return 1 if _draws(state, "tape", rng).random() < chance else 0


# ── Batting powerplay ─────────────────────────────────────────────────────

def choose_batting_pp(state, rng=None) -> int:
    """``1`` to take the batting powerplay this over, else ``0`` (§55).

    Compulsory on the last over of the window. Otherwise it is likelier with
    settled batters, against a weaker bowler, and on top of the 50-50 over,
    where every run counts one and a half times. A side three or more down
    holds it until late in the window.
    """
    due = R.batting_pp_due(state)
    if due is None:
        return 0
    if due == "forced":
        return 1
    over = R.current_over(state)
    if _wickets_lost(state) >= 3 and over < 7:
        return 0            # rebuilding; hold it for later in the window
    chance = {3: 0.10, 4: 0.16, 5: 0.22, 6: 0.28, 7: 0.36, 8: 0.45}.get(over, 0.25)
    chance *= 0.5 + _settled(state)
    bowler = (state or {}).get("current_bowler")
    if bowler:
        edge = _attack_average(state) - _bowling_rating(bowler)
        chance *= 1.0 + max(-0.4, min(0.6, edge / 10.0))
    fifty50_over = R.fifty50_over_of(state)
    if fifty50_over == over:
        chance *= 2.0
    elif fifty50_over and fifty50_over > over:
        chance *= 0.5       # worth more there; keep it
    return 1 if _draws(state, "batting_pp", rng).random() < min(0.9, chance) else 0
