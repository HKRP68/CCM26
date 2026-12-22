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
"""

from services import ispl_rules as R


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
    style = str((player or {}).get("bowl_style") or "").lower()
    return "fast" in style or "pace" in style or "medium" in style


def _wickets_lost(state) -> int:
    try:
        return int((state or {}).get("total_wickets") or 0)
    except (TypeError, ValueError):
        return 0


# ── 50-50 over ────────────────────────────────────────────────────────────

def choose_fifty50_bowler(state):
    """The bowler to challenge: the weakest eligible one (§59b).

    Returns a player dict, or None when nobody is eligible.
    """
    eligible = R.fifty50_eligible_bowlers(state)
    if not eligible:
        return None
    return min(eligible, key=_bowling_rating)


def choose_fifty50_over(state) -> int:
    """Which over carries the challenge, or ``0`` to decline.

    Declining hands the rulebook's forced over-8 challenge to the opposition
    with no choice of bowler, so the AI declines only when it has nobody worth
    challenging. Otherwise it takes the earliest over still available, which
    keeps the weakest bowler's remaining over inside the window.
    """
    if not R.fifty50_selectable_overs(state):
        return 0
    if choose_fifty50_bowler(state) is None:
        return 0
    return R.fifty50_selectable_overs(state)[0]


# ── Tape-ball over ────────────────────────────────────────────────────────

def choose_tape_over(state) -> int:
    """``1`` to bowl this over with the tape ball, else ``0`` (§59a).

    Compulsory when the quota forces it. Otherwise the AI spends it on a pace
    bowler — the tape ball's extra pace off the pitch suits them — preferring
    the powerplay overs, where the field is up and the extra bounce bites most.
    """
    due = R.tape_due(state)
    if due is None:
        return 0
    if due == "forced":
        return 1
    bowler = (state or {}).get("current_bowler") or {}
    if not _is_pace(bowler):
        return 0
    return 1 if R.is_bowling_pp_over(R.current_over(state)) else 0


# ── Batting powerplay ─────────────────────────────────────────────────────

def choose_batting_pp(state) -> int:
    """``1`` to take the batting powerplay this over, else ``0`` (§55).

    Compulsory on the last over of the window. Otherwise the AI takes it once
    the innings is set — a standing partnership cashes a field restriction far
    better than new batters do — and never spends it while three or more are
    already out early.
    """
    due = R.batting_pp_due(state)
    if due is None:
        return 0
    if due == "forced":
        return 1
    if _wickets_lost(state) >= 3:
        return 0            # rebuilding; hold it for later in the window
    # Set batters, middle of the window: take it.
    return 1 if R.current_over(state) >= 5 else 0
