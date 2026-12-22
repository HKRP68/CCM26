"""ISPL (Indian Street Premier League) T10 special rules.

Single source of truth for every ISPL-specific tunable and the small pieces of
pure arithmetic the format needs, so nothing downstream hardcodes a rulebook
number.  Imported by the engine over-wrapper (``services.cipl_match`` /
``services.sim_match``), the over-by-over handlers and the AI captain.

Dependency-free and side-effect-free: every public function is pure so it can be
unit-tested in isolation.

Rulebook reference — *ISPL T10 Cricketing Rulebook 2024*, §55 (Power Play) and
§59 (ISPL Special Rules Overs):

* **50-50 Over** (§59b).  At the strategic timeout (after over 5) the batting
  captain names a target of **at least 16** and challenges an eligible
  opposition bowler to bowl over **6, 7 or 8**.  If no challenge is made, over
  **8** is a forced 50-50 (no bowler pick).  Achieve the target → the batting
  side gains **+50%** of that over's runs as *team extras*; miss → **-50%**.
  A ``.5`` **rounds down**; a one-run over or a maiden counts as **0**.  The
  adjustment never touches the batter's or bowler's personal figures.  An
  eligible bowler is not a U19 player and has bowled **at most one** over.
* **Tape-Ball Over** (§59a).  The bowling side must bowl **1** (and may bowl up
  to **2**) tape-ball over(s), any of overs 1-10, but **never** a 50-50 over.
* **Nine Street Runs** (§59c).  A six hit clean over the fence into the crowd is
  worth **9 runs**, added to the **batter's** personal score.  A rare outcome.
* **Power Play** (§55).  Overs **1-2** are a mandatory bowling powerplay; the
  batting side takes **one** batting powerplay from overs **3-9**; if untaken
  before over 9, over **9** is a forced batting powerplay.
"""

import math
import random as _random

# The format key this module governs (see services.match_formats.FORMATS).
FORMAT_KEY = "ISPL"

# ── 50-50 over ────────────────────────────────────────────────────────────
FIFTY50_MIN_TARGET = 16            # the challenge is for "at least 16 runs"
FIFTY50_OVERS = (6, 7, 8)          # 1-based overs the challenge may be set for
FIFTY50_FORCED_OVER = 8            # if the batting captain declines, over 8 is it
FIFTY50_ADJUST_RATIO = 0.5         # ±50% of the over's runs
# A one-run over (50% = 0.5 → 0) or a maiden counts as zero runs for the
# adjustment, so only overs of 2+ runs produce any ± swing.
FIFTY50_MIN_CREDIT_RUNS = 2
# An eligible bowler must have bowled at most this many overs by the timeout.
FIFTY50_MAX_PRIOR_OVERS = 1

# ── Tape-ball over ────────────────────────────────────────────────────────
TAPE_MIN = 1                       # the bowling side MUST bowl this many
TAPE_MAX = 2                       # and may bowl up to this many
# The tape ball comes off the pitch quicker (§59a): harder to time, so more
# carry on the mishit (boundaries + wickets up, comfortable rotation down).
# Multipliers on the engine's per-ball outcome weights; modest and symmetric
# enough not to move the format's overall par by much.
TAPE_WEIGHT_TILT = {
    "Six": 1.12, "Four": 1.10, "Wicket": 1.15,
    "Dot": 1.08, "Single": 0.90, "Double": 0.88,
}

# ── Nine street runs ──────────────────────────────────────────────────────
NINE_RUNS = 9
# Baseline chance that a six is struck clean into the crowd for nine, before the
# batter-power and intent modifiers below.  Deliberately small — a rare thrill.
NINE_BASE_P = 0.035
NINE_P_CAP = 0.14                  # hard ceiling on the per-six upgrade chance
# Batting ratings at/above this get the full power bonus; a linear ramp below.
NINE_POWER_PIVOT = 80.0
NINE_POWER_BONUS = 0.06            # added at/above the pivot
# Aggressive batting intents that add intent bonus on top.
NINE_AGGRESSIVE_APPROACHES = frozenset({"Aggressive", "Ultra Attack", "Ultra"})
NINE_INTENT_BONUS = 0.03

# ── Power play (§55) ──────────────────────────────────────────────────────
BOWLING_PP_OVERS = (1, 2)          # 1-based mandatory bowling powerplay overs
BATTING_PP_WINDOW = (3, 9)         # 1-based inclusive range the batting PP may be taken
BATTING_PP_FORCED_OVER = 9         # forced here if untaken earlier


# ── Activation helpers ────────────────────────────────────────────────────

def is_ispl(obj) -> bool:
    """True if ``obj`` denotes an ISPL match.

    Accepts a match-state dict (``{"ispl": True}`` or a ``match_format``/
    ``ball_format`` of ``"ISPL"``), a format-config dict (``{"ispl": True}`` or
    ``label`` == ``"ISPL"``), or a plain format string.
    """
    if obj is None:
        return False
    if isinstance(obj, str):
        return obj.strip().upper() == FORMAT_KEY
    if isinstance(obj, dict):
        if obj.get("ispl") is True:
            return True
        for key in ("match_format", "ball_format", "format", "label", "name"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip().upper() == FORMAT_KEY:
                return True
    return False


# ── 50-50 arithmetic (§59b) ───────────────────────────────────────────────

def fifty50_credit_runs(over_runs: int) -> int:
    """The over's runs for adjustment purposes: a 1-run over or maiden → 0."""
    over_runs = int(over_runs or 0)
    return over_runs if over_runs >= FIFTY50_MIN_CREDIT_RUNS else 0


def fifty50_target_met(over_runs: int, target: int) -> bool:
    """True if the 50-50 challenge target was achieved."""
    return int(over_runs or 0) >= int(target or FIFTY50_MIN_TARGET)


def fifty50_adjustment(over_runs: int, target: int) -> int:
    """Signed team-extras adjustment for a resolved 50-50 over.

    ``+floor(runs * 0.5)`` when the target is met, ``-floor(runs * 0.5)`` when
    it is missed, with a one-run over or maiden counting as zero runs (so no
    swing).  The ``.5`` always rounds **down** (rulebook examples: 21 → +10,
    13 → -6).  Never touches personal batting/bowling figures.
    """
    magnitude = math.floor(fifty50_credit_runs(over_runs) * FIFTY50_ADJUST_RATIO)
    return magnitude if fifty50_target_met(over_runs, target) else -magnitude


def normalize_fifty50_target(value) -> int:
    """Clamp a requested 50-50 target up to the ``FIFTY50_MIN_TARGET`` floor."""
    try:
        value = int(value)
    except (TypeError, ValueError):
        return FIFTY50_MIN_TARGET
    return max(FIFTY50_MIN_TARGET, value)


# ── 50-50 bowler eligibility (§59b, §1/2 squad rules) ─────────────────────

def is_u19(player) -> bool:
    """Best-effort U19 detection from a player dict.

    Franchise-squad phases attach a real U19 flag; until then player dicts
    rarely carry age, so this defaults to False and the meaningful constraint
    is the ≤1-over rule below.
    """
    if not isinstance(player, dict):
        return False
    for key in ("is_u19", "u19", "under19", "is_under19"):
        if player.get(key):
            return True
    age = player.get("age")
    try:
        if age is not None and int(age) < 19:
            return True
    except (TypeError, ValueError):
        pass
    return False


def fifty50_bowler_eligible(player, overs_bowled: int) -> bool:
    """True if a bowler may be challenged for the 50-50 over.

    Not a U19 player, and has bowled at most ``FIFTY50_MAX_PRIOR_OVERS`` overs
    by the strategic timeout.
    """
    if is_u19(player):
        return False
    try:
        overs_bowled = int(overs_bowled or 0)
    except (TypeError, ValueError):
        overs_bowled = 0
    return overs_bowled <= FIFTY50_MAX_PRIOR_OVERS


# ── Nine street runs (§59c) ───────────────────────────────────────────────

def nine_run_probability(batting_rating=50.0, batting_approach=None) -> float:
    """Chance that a struck six is upgraded to nine, in ``[0, NINE_P_CAP]``.

    Scaled by the batter's power (batting rating) and an aggressive intent.
    Called only after the engine has already returned a six, so this is the
    conditional probability of a six becoming a nine — not a per-ball chance.
    """
    try:
        rating = float(batting_rating)
    except (TypeError, ValueError):
        rating = 50.0
    power_frac = max(0.0, min(1.0, rating / NINE_POWER_PIVOT))
    p = NINE_BASE_P + NINE_POWER_BONUS * power_frac
    if batting_approach in NINE_AGGRESSIVE_APPROACHES:
        p += NINE_INTENT_BONUS
    return max(0.0, min(NINE_P_CAP, p))


def maybe_upgrade_six_to_nine(oc, batting_rating=50.0, batting_approach=None, rng=None):
    """Possibly turn a clean six off the bat into a nine (§59c).

    ``oc`` is a ball-outcome dict from ``engine.ball_outcome.calculate_outcome``.
    Only a genuine six off the bat (``type == "run"``, ``runs == 6``, not an
    extra) is eligible.  On an upgrade a *copy* is returned with ``runs == 9``
    and ``nine_run == True``; otherwise ``oc`` is returned unchanged.  ``rng`` is
    an optional object exposing ``random()`` (e.g. the match's seeded stream);
    the global ``random`` module is used when it is None.
    """
    if not isinstance(oc, dict):
        return oc
    if oc.get("type") != "run" or oc.get("is_extra"):
        return oc
    if int(oc.get("runs") or 0) != 6:
        return oc
    draw = rng.random() if rng is not None else _random.random()
    if draw < nine_run_probability(batting_rating, batting_approach):
        upgraded = dict(oc)
        upgraded["runs"] = NINE_RUNS
        upgraded["nine_run"] = True
        return upgraded
    return oc


def tape_ball_weight_hook():
    """A weight hook (``weights -> weights``) applying the tape-ball tilt (§59a).

    Matches the engine's hook contract in ``services.cipl_match``: takes the raw
    per-ball outcome weights, returns a new dict with the tape multipliers
    applied to any keys present.
    """
    def _hook(raw_weights):
        rw = dict(raw_weights)
        for key, factor in TAPE_WEIGHT_TILT.items():
            if key in rw:
                rw[key] *= factor
        return rw
    return _hook


# ── Power play (§55) ──────────────────────────────────────────────────────

def is_bowling_pp_over(over_1based: int) -> bool:
    """True for the mandatory bowling-powerplay overs (1-2)."""
    return BOWLING_PP_OVERS[0] <= int(over_1based) <= BOWLING_PP_OVERS[1]


def batting_pp_selectable(over_1based: int) -> bool:
    """True if the batting powerplay may still be *chosen* for this over (3-9)."""
    lo, hi = BATTING_PP_WINDOW
    return lo <= int(over_1based) <= hi


def batting_pp_forced(over_1based: int, already_taken: bool) -> bool:
    """True if the batting powerplay must fall on this over because it is the
    last chance (over 9) and was not taken earlier."""
    return (not already_taken) and int(over_1based) == BATTING_PP_FORCED_OVER


def reset_innings_state(state) -> None:
    """Clear the per-innings ISPL decision state for a fresh innings.

    The 50-50 challenge, the tape-ball over designations and the chosen batting
    powerplay all belong to one innings; call this at the innings break (and at
    the start of each sim innings) so innings 2 starts clean.
    """
    if isinstance(state, dict):
        state["tape_overs"] = []
        state["fifty50"] = None
        state["batting_pp"] = None
