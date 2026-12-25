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
# The strategic timeout falls after this over; the challenge is set then.
FIFTY50_TIMEOUT_AFTER_OVER = 5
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


def fifty50_over_runs_so_far(state):
    """Runs off the 50-50 over while it is still being bowled, else ``None``.

    ``runs_before`` is stamped on the challenge when its first ball is bowled,
    so a state saved mid-over still knows where the over started.
    """
    if not is_ispl(state):
        return None
    f50 = state.get("fifty50") or {}
    if (f50.get("resolved") or f50.get("runs_before") is None
            or not is_fifty50_over(state)):
        return None
    return max(0, int(state.get("total_runs") or 0) - int(f50["runs_before"]))


def chase_runs_required(total, chase_target, over_runs=None,
                        challenge_target=FIFTY50_MIN_TARGET) -> int:
    """Runs still needed to win, with an unfinished 50-50 over priced in.

    The swing lands whenever the over ends, including when it ends early. So a
    chase that passes its target inside a 50-50 over has only won if the total
    still gets there after the swing; otherwise the over carries on. Outside a
    live 50-50 over (``over_runs is None``) this is the ordinary subtraction.

    The +50% is never used to end an innings early: it is awarded when the over
    is over, so the side must also pass the target with runs actually scored.
    """
    needed = max(0, int(chase_target) - int(total))
    if over_runs is None:
        return needed
    # Terminates: scoring more never lowers the settled total, and it
    # eventually meets the challenge.
    while (total + needed + fifty50_adjustment(over_runs + needed, challenge_target)
           < chase_target):
        needed += 1
    return needed


def state_runs_required(state) -> int:
    """``chase_runs_required`` for a match-state dict with a ``target``."""
    f50 = (state or {}).get("fifty50") or {}
    return chase_runs_required(
        int(state.get("total_runs") or 0), int(state["target"]),
        fifty50_over_runs_so_far(state),
        normalize_fifty50_target(f50.get("target")))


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


# ── Live-match flow helpers (which ISPL decision is due) ──────────────────
#
# These drive the over-by-over handler and the AI captain from one definition,
# so a bot and a human are offered exactly the same choices.

#: Categories that may bowl, matching the rest of the codebase's convention.
_BOWLING_CATEGORIES = ("Bowler", "All-rounder")


def _can_bowl(player) -> bool:
    return isinstance(player, dict) and player.get("category") in _BOWLING_CATEGORIES


def _overs_bowled(state, player) -> int:
    stats = (state or {}).get("bowl_stats") or {}
    rid = str((player or {}).get("roster_id"))
    entry = stats.get(rid) or {}
    try:
        return int(entry.get("overs_done", 0) or 0)
    except (TypeError, ValueError):
        return 0


def total_overs(state) -> int:
    try:
        return max(1, int((state or {}).get("overs") or 10))
    except (TypeError, ValueError):
        return 10


def current_over(state) -> int:
    try:
        return max(1, int((state or {}).get("current_over") or 1))
    except (TypeError, ValueError):
        return 1


def fifty50_due(state) -> bool:
    """True when the 50-50 strategic timeout should be offered.

    Offered to the batting captain once per innings, at the start of the over
    right after the timeout over (§59b: "after the last ball of the 5th over").
    """
    return (is_ispl(state)
            and (state or {}).get("fifty50") is None
            and current_over(state) == FIFTY50_TIMEOUT_AFTER_OVER + 1)


def fifty50_eligible_bowlers(state, over=None):
    """Opposition bowlers the batting captain may challenge (§59b).

    Able to bowl, not a U19 player, and having bowled at most one over. For a
    challenge on the very next over, whoever bowled the last one is left out:
    nobody bowls two in a row, so that challenge could not be honoured.
    ``over`` defaults to the over the challenge has been set for, if any.
    """
    state = state or {}
    over = fifty50_over_of(state) if over is None else over
    previous = state.get("prev_bowler_rid") if over == current_over(state) else None
    out = []
    for player in (state.get("bowl_xi") or []):
        if not _can_bowl(player):
            continue
        if previous is not None and player.get("roster_id") == previous:
            continue
        if fifty50_bowler_eligible(player, _overs_bowled(state, player)):
            out.append(player)
    return out


def fifty50_held_bowler(state, max_overs):
    """Roster id of a challenged bowler who must sit this over out, or None.

    A challenged bowler *must* bowl the 50-50 over (§59b-i). Using them the
    over before, or using up their last over, would let the bowling side dodge
    the challenge, so they are held back until it comes.
    """
    f50 = (state or {}).get("fifty50") or {}
    rid, over = f50.get("bowler_rid"), f50.get("over")
    if not is_ispl(state) or rid is None or f50.get("resolved") or not over:
        return None
    now = current_over(state)
    if over <= now:
        return None
    if over == now + 1 or _overs_bowled(state, {"roster_id": rid}) >= max_overs - 1:
        return rid
    return None


def fifty50_selectable_overs(state):
    """Which of overs 6/7/8 are still ahead and so may carry the challenge."""
    now = current_over(state)
    return [o for o in FIFTY50_OVERS if o >= now]


def declined_fifty50(state):
    """The forced 50-50 the rulebook imposes when the captain declines (§59b-iii).

    Over 8, and the batting captain gets no say in the bowler.
    """
    return {"over": FIFTY50_FORCED_OVER, "target": FIFTY50_MIN_TARGET,
            "bowler_rid": None, "bowler_name": None,
            "forced": True, "resolved": False}


def fifty50_over_of(state):
    """The over carrying the 50-50 challenge, or None."""
    return ((state or {}).get("fifty50") or {}).get("over")


def is_fifty50_over(state, over_1based=None) -> bool:
    over = current_over(state) if over_1based is None else int(over_1based)
    return fifty50_over_of(state) == over


def is_tape_over(state, over_1based=None) -> bool:
    """True when ``over`` is bowled with the tape ball (§59a)."""
    over = current_over(state) if over_1based is None else int(over_1based)
    return over in ((state or {}).get("tape_overs") or [])


def tape_overs_used(state) -> int:
    return len((state or {}).get("tape_overs") or [])


def tape_due(state):
    """Whether the bowling captain must decide the tape ball for this over.

    Returns ``"forced"`` (the mandatory tape over has to be bowled now because
    this is the last over that can carry it), ``"optional"`` (they may take it),
    or ``None`` (quota full, or this is the 50-50 over, which may never be a
    tape over per §59a-iii).
    """
    if not is_ispl(state):
        return None
    now = current_over(state)
    if is_fifty50_over(state, now):
        return None
    used = tape_overs_used(state)
    if now in ((state or {}).get("tape_overs") or []):
        return None                      # already taken for this over
    if now in ((state or {}).get("tape_declined") or []):
        return None                      # already declined for this over
    if used >= TAPE_MAX:
        return None
    # Overs from this one to the end that could still carry a tape over.
    f50 = fifty50_over_of(state)
    remaining = [o for o in range(now, total_overs(state) + 1) if o != f50]
    if used < TAPE_MIN and len(remaining) <= 1:
        return "forced"
    return "optional"


def batting_pp_due(state):
    """Whether the batting captain must decide the batting powerplay this over.

    ``"forced"`` on over 9 when it is still untaken, ``"optional"`` in overs 3-9,
    else ``None`` (already taken, or outside the window).
    """
    if not is_ispl(state):
        return None
    if (state or {}).get("batting_pp") is not None:
        return None
    now = current_over(state)
    if batting_pp_forced(now, already_taken=False):
        return "forced"
    if now in ((state or {}).get("batting_pp_declined") or []):
        return None                      # already declined for this over
    if batting_pp_selectable(now):
        return "optional"
    return None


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
        state["tape_declined"] = []
        state["batting_pp_declined"] = []


# ── Tennis-ball ratings (the street game's own skills) ────────────────────
#
# A tape ball is light and skids off the surface. It rewards pace and power,
# and it takes something away from the skills built for a hard ball: a spinner
# gets less purchase, and a batter who relies on timing rather than strength
# has less of the ball's own weight to work with.
#
# The adjustment is deliberately SMALL and bounded. A street XI is the same
# eleven cricketers playing a different game, not a different set of players —
# so a card's printed rating is never changed (``card_*`` is preserved, exactly
# as services/tournament_dynamics.py does it) and nothing moves by more than
# ``STREET_MAX_DELTA``. The point is that a captain picks a *slightly*
# different XI for street cricket, not that the card catalogue is rewritten.

#: The most any one rating may move, in either direction.
STREET_MAX_DELTA = 6.0

#: Pace comes off a tape ball quicker than off a hard ball (§59a).
STREET_PACE_BONUS = 5.0
#: A light ball grips less, so a spinner has less to work with.
STREET_SPIN_PENALTY = -4.0

#: Batting rating above which a batter counts as a power hitter in the street
#: game, and the bonus it earns. Below ``STREET_TECHNIQUE_PIVOT`` a batter is
#: getting by on timing, which the lighter ball rewards less.
STREET_POWER_PIVOT = 80.0
STREET_POWER_BONUS = 4.0
STREET_TECHNIQUE_PIVOT = 60.0
STREET_TECHNIQUE_PENALTY = -3.0

_PACE_WORDS = ("fast", "pace", "medium", "seam", "swing")
_SPIN_WORDS = ("spin", "orthodox", "googly", "chinaman", "legbreak",
               "offbreak", "leg break", "off break")


def bowling_family(player):
    """``"pace"``, ``"spin"`` or ``""`` for a player's bowling style."""
    style = str((player or {}).get("bowl_style")
                or (player or {}).get("bowling_type") or "").casefold()
    if not style:
        return ""
    if any(word in style for word in _SPIN_WORDS):
        return "spin"
    if any(word in style for word in _PACE_WORDS):
        return "pace"
    return ""


def _clamp_delta(value):
    return max(-STREET_MAX_DELTA, min(STREET_MAX_DELTA, float(value)))


def street_bowl_delta(player) -> float:
    """How much a bowler's rating moves in the street game."""
    family = bowling_family(player)
    if family == "pace":
        return _clamp_delta(STREET_PACE_BONUS)
    if family == "spin":
        return _clamp_delta(STREET_SPIN_PENALTY)
    return 0.0


def _rating_of(player, *keys):
    for key in keys:
        try:
            value = (player or {}).get(key)
            if value is not None:
                return float(value)
        except (TypeError, ValueError):
            continue
    return None


def street_bat_delta(player) -> float:
    """How much a batter's rating moves in the street game."""
    rating = _rating_of(player, "bat_rating", "batting_rating")
    if rating is None:
        return 0.0
    if rating >= STREET_POWER_PIVOT:
        return _clamp_delta(STREET_POWER_BONUS)
    if rating <= STREET_TECHNIQUE_PIVOT:
        return _clamp_delta(STREET_TECHNIQUE_PENALTY)
    return 0.0


def street_profile(player):
    """A one-phrase read on how a player suits street cricket, or ``""``.

    Shown on squad and XI cards so a captain can see *why* an XI that works in
    a T20 is not automatically the XI for a street T10.
    """
    bat, bowl = street_bat_delta(player), street_bowl_delta(player)
    if bowl > 0 and bat > 0:
        return "🎾 Made for the street game"
    if bowl > 0:
        return "🎾 Tape-ball specialist"
    if bat > 0:
        return "💥 Power hitter"
    if bowl < 0 and bat < 0:
        return "🧊 Built for the hard ball"
    if bowl < 0:
        return "🧊 Less bite on a tape ball"
    if bat < 0:
        return "🧊 Needs the ball to come on"
    return ""


#: The rating fields a delta is applied to, per discipline. Two engines read
#: two different names for the same number — the Approach engine reads
#: ``bat_rating``/``bowl_rating``, the instant sim reads the
#: ``*ing_rating`` forms its own adapter derives — so both are moved. Only the
#: first of each pair is a printed card rating, so only it is snapshotted.
_STREET_FIELDS = (("bat_rating", "batting_rating"),
                  ("bowl_rating", "bowling_rating"))


def apply_street_ratings(xi) -> int:
    """Apply the tennis-ball adjustment to an engine XI, in place.

    Returns how many players were adjusted. ``card_bat_rating`` /
    ``card_bowl_rating`` — the PRINTED ratings — are preserved untouched, so a
    squad card still shows the cricketer the player owns; only what the engine
    reads moves. Idempotent: a player already adjusted is left alone, so a
    resumed match cannot apply the adjustment twice.
    """
    changed = 0
    for player in (xi or []):
        if not isinstance(player, dict) or player.get("street_rated"):
            continue
        player["street_rated"] = True
        deltas = (street_bat_delta(player), street_bowl_delta(player))
        for fields, delta in zip(_STREET_FIELDS, deltas):
            if not delta:
                continue
            moved = False
            for index, field in enumerate(fields):
                original = player.get(field)
                if original is None:
                    continue
                if index == 0:
                    player.setdefault("card_" + field, original)
                player[field] = round(max(1.0, float(original) + delta), 2)
                moved = True
            if moved:
                changed += 1
    return changed


# ── What the match-summary card shows ─────────────────────────────────────

def _signed(value):
    try:
        value = int(value or 0)
    except (TypeError, ValueError):
        return "0"
    return f"+{value}" if value > 0 else str(value)


def _innings_pairs(state):
    """``[(bat_stats, fifty50, tape_overs)]`` for the innings that were played.

    The first innings is archived under ``inn1_*`` at the break (see
    ``cipl_match.end_first_innings``); the second is the live state's own keys.
    A match abandoned in innings 1 has only the live keys, so that is returned
    on its own rather than nothing.
    """
    state = state or {}
    out = []
    if state.get("inn1_bat_stats") is not None:
        out.append((state.get("inn1_bat_stats") or {},
                    state.get("inn1_fifty50") or {},
                    state.get("inn1_tape_overs") or []))
    if state.get("innings", 1) >= 2 or not out:
        out.append((state.get("bat_stats") or {},
                    state.get("fifty50") or {},
                    state.get("tape_overs") or []))
    return out


def street_calls(state):
    """The street calls of each innings so far, for the Mini App's scorecard.

    ``[{"tape": [3], "powerplay": 5 or None, "fifty50": {...} or None}]``, first
    innings first; ``None`` for a match that isn't ISPL. ``fifty50`` names its
    over, and once that over is bowled its runs and swing.
    """
    if not is_ispl(state):
        return None
    prefixes = ("inn1_", "") if state.get("innings", 1) >= 2 else ("",)
    rows = []
    for prefix in prefixes:
        f50 = state.get(prefix + "fifty50") or {}
        row = {"tape": [int(o) for o in state.get(prefix + "tape_overs") or ()],
               "powerplay": state.get(prefix + "batting_pp"), "fifty50": None}
        if f50.get("over"):
            row["fifty50"] = {"over": f50["over"], "resolved": bool(f50.get("resolved"))}
            if f50.get("resolved"):
                row["fifty50"].update(runs=int(f50.get("over_runs") or 0),
                                      swing=int(f50.get("adjustment") or 0))
        rows.append(row)
    return rows


def street_chips(innings):
    """``[(kind, label, value)]`` for the match-summary card's chip strip.

    ``innings`` is ``[(batting_stats, fifty50, tape_overs), ...]`` in the order
    the innings were played — the two engines keep their street figures in
    different shapes, so each adapts to this rather than this to them.

    The three things a street match produces that an ordinary scorecard has no
    column for. A chip whose value is empty is dropped by the renderer, so a
    match where nothing happened simply shows fewer chips — and one where
    nothing at all happened shows no strip, exactly as a non-ISPL match does.
    """
    nines = 0
    for stats, _f50, _tape in innings:
        # dict of stats (the engines) or a plain iterable of them (callers who
        # already have the batters in order).
        values = stats.values() if isinstance(stats, dict) else (stats or ())
        for stat in values:
            try:
                nines += int((stat or {}).get("nines") or 0)
            except (TypeError, ValueError):
                continue

    swings = [_signed(f50.get("adjustment")) for _s, f50, _t in innings
              if f50.get("resolved")]
    # Per innings, separated by "/" like the swing: merging them into one list
    # would read as a single innings bowling five tape overs, which is not legal
    # (§59a allows two) and is not what happened.
    tape = [", ".join(str(over) for over in overs)
            for _s, _f, overs in innings if overs]

    chips = []
    if nines:
        chips.append(("nine", "Street runs", f"{nines} × 9"))
    if swings:
        # Both innings' swings, in the order they were bowled, so the card
        # shows what the challenges actually cost or earned.
        chips.append(("fifty50", "50-50 swing", " / ".join(swings)))
    if tape:
        single = len(tape) == 1 and "," not in tape[0]
        chips.append(("tape", "Tape over" if single else "Tape overs",
                      " / ".join(tape)))
    return chips


def street_innings(innings):
    """Each innings' street calls on their own, for the ISPL summary card.

    Takes the same ``[(batting_stats, fifty50, tape_overs), ...]`` as
    ``street_chips``; JSON-safe, because the card is stored and redrawn later.
    """
    rows = []
    for stats, f50, tape in innings:
        values = stats.values() if isinstance(stats, dict) else (stats or ())
        row = {"nines": sum(int((stat or {}).get("nines") or 0) for stat in values),
               "tape": [int(over) for over in tape or ()]}
        if (f50 or {}).get("resolved"):
            row["fifty50"] = {"over": f50.get("over"), "met": bool(f50.get("met")),
                              "runs": int(f50.get("over_runs") or 0),
                              "swing": int(f50.get("adjustment") or 0)}
        rows.append(row)
    return rows


def street_summary(state):
    """``street_innings`` for a finished match state; ``None`` if not ISPL.

    At the end of a match the side batting second is the live batting side.
    """
    if not is_ispl(state):
        return None
    rows = street_innings(_innings_pairs(state))
    for row, side in zip(reversed(rows), ("bat", "bowl")):
        row["emoji"] = state.get(f"{side}_team_emoji") or ""
    return rows


def street_summary_chips(state):
    """``street_chips`` for an interactive (``cipl_match``) match state.

    Returns ``[]`` for anything that is not an ISPL match.
    """
    if not is_ispl(state):
        return []
    return street_chips(_innings_pairs(state))


def sim_street_chips(*innings):
    """``street_chips`` for ``/sim`` innings dicts.

    A sim innings carries its special overs under ``street`` and is absent for
    every other format, so a non-ISPL sim yields no chips without the caller
    having to ask what format it was.
    """
    return street_chips(sim_innings_pairs(*innings))


def sim_innings_pairs(*innings):
    """``/sim`` innings dicts as the pairs ``street_chips`` takes."""
    pairs = []
    for inn in innings:
        street = (inn or {}).get("street")
        if not street:
            continue
        pairs.append(((inn.get("bat_stats") or {}),
                      street.get("fifty50") or {},
                      street.get("tape_overs") or []))
    return pairs
