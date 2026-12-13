"""Probability Engine — balanced simulation for ball-by-ball outcomes.

Design targets:
  - Average 1st innings score: 170-240 runs in 20 overs (8.5-12 RPO)
  - Equal-rating teams converge near 195 (median)
  - Higher-rated team consistently wins (rating diff dominates)
  - Absolute rating level shapes the cricket: 40-vs-40 is a scrappy,
    low-boundary affair; 90-vs-90 is an elite contest with more sixes
    AND tighter bowling (see _apply_rating_diff's absolute layer)
  - Batters settle in: vulnerable in their first few balls, more
    dangerous once set (see _apply_batter_context)
  - All outcomes possible from any combination, with sensible weights

Outcome types: dot, 1, 2, 3, 4, 6, W, wide, noball, legbye

Pipeline:
  base → bowler-type mod → variation/delivery mod → explicit length mod
  → pitch mod → phase mod → shot mod → rating mod (diff + absolute)
  → batter context → traits → dynamic mods → normalize → roll
"""

import random
import logging

from engine import pitch_registry

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# BASE PROBABILITIES (percent points — must sum near 100)
# ═══════════════════════════════════════════════════════════════════════
# Tuned so equal-rated (75) teams average ~9.5-10 RPO over 20 overs.
# Threes are kept genuinely rare (~1 per innings), matching real T20 cricket.

BASE = {
    "dot":    20.0,   # fewer dots keeps /wpm and /cm moving
    "1":      34.7,   # more singles for constant strike rotation
    "2":      11.3,   # extra twos make running between wickets matter
    "3":       1.0,   # threes are genuinely rare in real cricket (~1-2/innings)
    "4":      16.8,   # slight boundary lift for excitement
    "6":      10.0,   # slight six-hitting lift without turning arcade-only
    "W":       4.0,   # wicket
    "wide":    1.3,
    "noball":  0.4,
    "legbye":  1.5,
}


# ═══════════════════════════════════════════════════════════════════════
# BOWLER TYPE MODIFIERS
# ═══════════════════════════════════════════════════════════════════════
# How each bowler type shifts base probabilities (additive % points).

BOWLER_MODS = {
    "Fast Pacer": {
        # Threatening — more wickets, more dots, more extras, fewer easy 1s
        "W": +1.5, "dot": +3, "1": -3, "wide": +0.5, "noball": +0.5,
    },
    "Medium Pacer": {
        # Predictable — slightly easier to score
        "1": +2, "2": +1, "4": +0.5, "wide": -0.3,
    },
    "Off Spinner": {
        # Tight, more dots, lower wide chance
        "dot": +2, "W": +0.8, "6": -1, "wide": -0.8,
    },
    "Leg Spinner": {
        # Wicket-taking, leaks 4s sometimes
        "dot": +1.5, "W": +1.2, "4": +0.5, "wide": -0.5,
    },
}


# ═══════════════════════════════════════════════════════════════════════
# PACER VARIATION MODIFIERS
# ═══════════════════════════════════════════════════════════════════════

VARIATION_MODS = {
    # ── Fast pacer variations
    "Outswing":     {"W": +0.8, "4": +0.5, "dot": +1, "1": -1},
    "Inswing":      {"W": +1.0, "dot": +0.5, "1": -0.5},
    "Reverse Swing": {"W": +1.5, "dot": +1, "6": -0.5, "1": -1},
    "Seam Up":      {"W": +0.8, "dot": +1.5, "1": -1.5},
    "Slower":       {"W": +0.8, "dot": +2, "6": -1, "1": -0.5, "4": -0.5},

    # ── Medium pacer variations
    "Leg Cutter":   {"W": +0.7, "dot": +1.5, "4": -0.5, "1": -0.5},
    "Off Cutter":   {"W": +0.7, "dot": +1.5, "4": -0.5, "1": -0.5},
    "Knuckle":      {"W": +0.5, "dot": +2, "1": -1, "4": -0.5},
    "Cross Seam":   {"dot": +1, "1": +0.5, "4": -0.5},

    # ── Off spinner variations
    "Off Break":    {"dot": +2, "W": +0.5, "6": -0.5, "1": -1},
    "Doosra":       {"W": +1.5, "dot": +1, "1": -1, "4": +0.5},
    "Arm Ball":     {"W": +1.0, "dot": +1.5, "1": -1, "6": -0.5},
    "Top Spinner":  {"W": +0.8, "dot": +1.5, "6": -0.5, "1": -0.5},
    "Carrom Ball":  {"W": +1.2, "dot": +1, "4": +0.5, "1": -1.5},

    # ── Leg spinner variations
    "Leg Break":    {"dot": +2, "W": +0.6, "1": -1, "6": -0.5},
    "Googly":       {"W": +1.8, "dot": +1, "4": +0.5, "1": -1.5},
    "Flipper":      {"W": +1.5, "dot": +1.5, "1": -1, "6": -0.5},
    "Slider":       {"W": +1.0, "dot": +1.5, "1": -1, "4": -0.3},

    # ── Left-arm off spin (orthodox)
    "Orthodox":     {"dot": +2, "W": +0.5, "1": -1, "6": -0.3},
    "Backspinner":  {"W": +1.0, "dot": +1.5, "1": -1.5, "4": -0.3},

    # ── Left-arm leg spin (Chinaman)
    "Chinaman":     {"dot": +2, "W": +0.6, "6": -0.5, "1": -0.5},
    "Wrong'un":     {"W": +1.8, "dot": +1, "4": +0.5, "1": -1.5},
    "Teesra":       {"W": +1.5, "dot": +1, "1": -1, "4": +0.3},

    # default - no special effect
    "Stock Ball":   {},
}


# ═══════════════════════════════════════════════════════════════════════
# LENGTH MODIFIERS (pacers only)
# ═══════════════════════════════════════════════════════════════════════

LENGTH_MODS = {
    # Fast pacer lengths
    "Hard":         {"W": +0.5, "4": -0.5, "dot": +1, "1": -0.5},
    "Good":         {"dot": +1.5, "W": +0.3, "4": -0.5, "6": -0.3},
    "Full":         {"4": +1.5, "6": +0.5, "W": +0.5, "dot": -1, "1": -1},
    "Hit the Deck": {"W": +0.5, "dot": +1, "6": -0.3, "1": -0.5},
    "Yorker":       {"W": +1.5, "dot": +2, "1": -1, "6": -1, "4": -1},
    "Bouncer":      {"W": +1.0, "dot": +1, "wide": +0.5, "noball": +0.3},

    # Medium pacer lengths
    "Good Length":     {"dot": +2, "W": +0.5, "4": -0.5, "1": -0.5},
    "Full Length":     {"4": +1.5, "6": +0.5, "W": +0.4, "dot": -1, "1": -0.5},
    "Short of Length": {"dot": +1, "W": +0.4, "1": -0.5},
    "Back of Length":  {"dot": +1.5, "W": +0.5, "6": -0.3},
}


# ═══════════════════════════════════════════════════════════════════════
# PITCH MODIFIERS
# ═══════════════════════════════════════════════════════════════════════

# Additive percentage-point shifts on BASE, one entry per surface in
# engine.pitch_registry. Bouncy used to be missing from this table, and the
# lookup below fell back to "Flat" — so a captain who picked the bounciest deck
# in the game got the flattest road in the table. The fallback is now the
# registry's neutral surface and every surface has a row.
#
# The cricket is the same story config/ground_conditions.yaml tells the /cipl
# engine, at this engine's louder scale: the turner strangles, the green top is
# boom-or-bust, the bouncy deck trades dots for sixes, the road gives
# everything. WHO takes the wickets is PITCH_BOWLER_SYNERGY's job, below.
PITCH_MODS = {
    # Raging turner: a single is always on, a boundary never is.
    "Dusty":  {"dot": +2.0, "W": +0.9, "1": +1.0, "4": -2.5, "6": -2.0,
               "wide": +0.2},
    # Green top: you cannot rotate against the moving ball, so the runs that do
    # come are boundaries — off the edge as often as the middle.
    "Green":  {"dot": +2.5, "W": +0.85, "1": -2.0, "4": +0.5, "6": -1.8,
               "wide": +0.6, "noball": +0.3, "legbye": +0.4},
    # Slow, low turner: nudge and work; the big shot is a mug's game.
    "Dry":    {"dot": +1.2, "W": +0.55, "1": +1.2, "4": -1.2, "6": -1.5},
    # Steep bounce: awkward to get off strike, but a mistimed pull still carries.
    "Bouncy": {"dot": +1.0, "W": +0.6, "1": -1.0, "4": +0.3, "6": +0.5,
               "noball": +0.3},
    # Neutral surface — the baseline everything else is measured against.
    "Even":   {},
    # True bounce and carry: the ball comes on, the drive and the pull pay.
    "Hard":   {"dot": -0.8, "W": -0.4, "1": -0.3, "4": +1.0, "6": +0.8},
    # Road: even bounce, no movement, fast outfield.
    "Flat":   {"dot": -1.5, "W": -0.9, "1": -0.5, "4": +1.8, "6": +1.4,
               "wide": -0.2},
    # Shirtfront: boundary hitting is the default scoring shot.
    "Dead":   {"dot": -3.0, "W": -1.6, "2": +0.5, "4": +3.2, "6": +2.6,
               "wide": -0.3},
}


# ═══════════════════════════════════════════════════════════════════════
# PITCH WEAR — deterioration over the course of the match
# ═══════════════════════════════════════════════════════════════════════

# As the pitch wears: more spin grip, lower bounce, slower scoring.
# wear=0 (fresh) to wear=100 (very worn — typical 2nd innings end).
# We apply a graduated modifier on top of the base PITCH_MODS.

def _pitch_wear_mods(pitch_type, wear):
    """Returns a dict of probability modifiers for the current wear level.

    Logic:
    - As wear increases, dots & wickets go up slightly, fours/sixes go down.
    - How much depends on the surface, and the multipliers below are the same
      innings-2 story ``engine.pitch_state.INNINGS2_EVOLUTION`` tells the /cipl
      engine: a turner's footmarks deepen, a dry track cracks, a green top
      *flattens out* as the grass burns off (so its multiplier is negative —
      wear makes a green top easier, not harder), and a road barely changes.
    - All wear effects are subtle — typical ±0.5 to ±1.0 at peak wear.
    """
    if wear <= 5:
        return {}
    factor = (wear / 100.0)
    base = {
        "dot": +1.5 * factor,
        "W":   +0.8 * factor,
        "4":   -1.0 * factor,
        "6":   -1.2 * factor,
        "1":   +0.5 * factor,
    }
    # Pitch-specific multipliers — one per surface in engine.pitch_registry.
    multiplier = {
        # The four bowling surfaces are kept close to 1.0 either way: a big
        # multiplier here decides the match for whoever bats first (turners)
        # or second (green top, bouncy deck) before a ball is bowled.
        "Dusty":  1.0,   # footmarks deepen; the spinners get a little more
        "Dry":    0.9,   # cracks open and the death overs get harder
        "Bouncy": 0.4,   # the vicious bounce settles out of it
        "Even":   0.9,   # moderate, honest wear
        "Hard":   0.5,   # pace carry drops a little, nothing more
        "Flat":   0.3,   # a road stays a road
        "Dead":   0.2,   # nothing to wear out
        "Green": -0.4,   # grass burns off: the surface eases as it wears
    }.get(pitch_type, 0.9)
    return {k: v * multiplier for k, v in base.items()}


def calc_pitch_wear(innings, current_over, total_overs):
    """Compute current pitch wear (0-100) given innings + over.

    1st innings: wear builds 0 → ~30 over the innings
    2nd innings: starts at ~30, builds to ~75 by end
    """
    if innings == 1:
        progress = current_over / max(1, total_overs)
        return int(progress * 30)
    else:  # innings 2
        progress = current_over / max(1, total_overs)
        return int(30 + progress * 45)




# WHO the surface pays, by bowler type. The signs mirror the wicket_factors in
# config/ground_conditions.yaml so the two engines field the same cricket: a
# green top is the seamer's, a turner is the spinners', a road is nobody's — and
# on a road the spinner is the one who still buys a wicket, which is why Flat
# and Dead cost the pacer more than the spinner.
PITCH_BOWLER_SYNERGY = {
    # Green top — seam and swing; spin is decoration.
    ("Green",  "Fast Pacer"):    {"W": +1.2, "dot": +1.0},
    ("Green",  "Medium Pacer"):  {"W": +1.4, "dot": +1.0},   # the swing bowler's day
    ("Green",  "Off Spinner"):   {"W": -0.8, "4": +0.5},
    ("Green",  "Leg Spinner"):   {"W": -0.7, "4": +0.5},
    # Raging turner — every spinner is a threat, the quicks bowl cutters.
    ("Dusty",  "Off Spinner"):   {"W": +1.0, "dot": +1.2},
    ("Dusty",  "Leg Spinner"):   {"W": +1.2, "dot": +1.0},
    ("Dusty",  "Fast Pacer"):    {"W": -0.8, "1": +0.5},
    ("Dusty",  "Medium Pacer"):  {"W": -0.4, "dot": +0.3},   # cutters do a job
    # Slow turner — the same shape with the volume down.
    ("Dry",    "Off Spinner"):   {"W": +0.9, "dot": +0.8},
    ("Dry",    "Leg Spinner"):   {"W": +1.0, "dot": +0.6},
    ("Dry",    "Fast Pacer"):    {"W": -0.5, "1": +0.4},
    ("Dry",    "Medium Pacer"):  {"W": -0.2, "dot": +0.3},
    # Bouncy — express pace is worth more here than anywhere.
    ("Bouncy", "Fast Pacer"):    {"W": +1.5, "dot": +0.8, "6": +0.3},
    ("Bouncy", "Medium Pacer"):  {"W": +0.4},
    ("Bouncy", "Off Spinner"):   {"W": -0.6, "6": +0.5},
    ("Bouncy", "Leg Spinner"):   {"W": -0.2, "6": +0.4},     # bounce beats turn
    # Even — nobody is shut out and nobody is handed anything.
    ("Even",   "Fast Pacer"):    {"W": +0.2},
    ("Even",   "Leg Spinner"):   {"W": +0.2},
    # Hard — pace is rewarded for hitting the deck, spin has to earn it.
    ("Hard",   "Fast Pacer"):    {"W": +0.5, "6": +0.3},
    ("Hard",   "Off Spinner"):   {"W": -0.4, "4": +0.4},
    ("Hard",   "Leg Spinner"):   {"W": -0.2, "4": +0.3},
    # Flat — change of pace is the only currency left.
    ("Flat",   "Fast Pacer"):    {"W": -0.5, "4": +0.5},
    ("Flat",   "Medium Pacer"):  {"W": -0.3, "4": +0.5},
    ("Flat",   "Off Spinner"):   {"4": +0.5, "6": +0.3, "dot": -0.5},
    ("Flat",   "Leg Spinner"):   {"W": +0.2, "6": +0.3, "dot": -0.3},
    # Dead — nothing works; wrist spin least badly.
    ("Dead",   "Fast Pacer"):    {"W": -0.8, "4": +0.8},
    ("Dead",   "Medium Pacer"):  {"W": -0.7, "4": +0.8},
    ("Dead",   "Off Spinner"):   {"W": -0.6, "6": +0.5},
    ("Dead",   "Leg Spinner"):   {"W": -0.3, "6": +0.4},
}


# ═══════════════════════════════════════════════════════════════════════
# PHASE MODIFIERS — based on over within innings
# ═══════════════════════════════════════════════════════════════════════

# Powerplay 1-6, Middle 7-15, Death 16-20. For non-T20 (10/15 over) we scale.

PHASE_MODS = {
    "powerplay": {
        # Boundaries are easier (fielding restrictions); keep singles flowing.
        "4": +1.7, "6": +0.7, "W": +0.5, "dot": -2.0, "1": +0.5, "2": +0.5,
    },
    "middle": {
        # Middle overs should rotate strike instead of stalling on dots.
        "1": +3.0, "2": +1.0, "3": +0.4, "dot": -1.0, "4": -0.4, "6": -0.2, "W": -0.5,
    },
    "death": {
        # Big hits OR big wickets — high variance with fewer dead balls.
        "6": +3.8, "4": +2.3, "W": +1.0, "1": +0.5, "2": +0.5, "dot": -4.0,
    },
}


def _get_phase(over: int, total_overs: int) -> str:
    """Return powerplay/middle/death based on over and total length.
    Scales for non-T20 lengths."""
    if total_overs >= 20:
        if over <= 6: return "powerplay"
        if over <= 15: return "middle"
        return "death"
    # 10 or 15 over: scale phases proportionally
    pp_end = max(2, int(total_overs * 0.3))
    death_start = total_overs - max(2, int(total_overs * 0.2))
    if over <= pp_end: return "powerplay"
    if over <= death_start: return "middle"
    return "death"


# ═══════════════════════════════════════════════════════════════════════
# SHOT MODIFIERS — what the BATSMAN's shot does to the prob distribution
# ═══════════════════════════════════════════════════════════════════════

SHOT_MODS = {
    "Drive":       {"4": +2.5, "1": +1, "dot": -2, "W": +0.3, "6": +0.3},      # safe & productive
    "Cut":         {"4": +2, "1": +0.5, "dot": -1.5, "W": +0.3},
    "Pull":        {"4": +1.5, "6": +1.5, "W": +0.5, "dot": -1, "1": -0.5},    # high-risk reward
    "Leg Glance":  {"1": +3, "2": +0.5, "4": +0.5, "dot": -2, "W": -0.3},      # safest shot
    "Flick":       {"4": +1.5, "1": +1.5, "dot": -1.5, "W": +0.2},
    "Sweep":       {"4": +2, "1": +0.5, "W": +0.8, "dot": -1.5, "6": +0.3},    # spinner-killer, risky
    "Switch Hit":  {"4": +1.5, "6": +2, "W": +1.5, "dot": -1, "1": -1},        # all-or-nothing
    "Slog":        {"6": +4, "4": +1, "W": +2, "dot": -2.5, "1": -1.5},        # max boundaries, max risk
    "Loft":        {"4": +1, "6": +3, "W": +1.2, "dot": -1.5, "1": -1},        # aerial big hit
    "Defend":      {"dot": +20, "1": -2, "2": -1, "4": -3, "6": -1, "W": -0.5},  # block — burn balls, very safe
    "Leave":       {"dot": +35, "1": -5, "2": -1, "4": -4, "6": -2, "W": -1.5}, # let it pass — no runs, very low risk
    # ── Extended shot repertoire (UnderCover /cric parity) ──
    "On Drive":    {"4": +2.0, "1": +1, "dot": -1.5, "W": +0.3, "6": +0.3},     # elegant, productive
    "Off Drive":   {"4": +2.2, "1": +0.8, "dot": -1.5, "W": +0.4},
    "Hook":        {"4": +1.5, "6": +1.5, "W": +1.0, "dot": -1, "1": -0.5},     # vs short, aerial risk
    "Square Cut":  {"4": +2.0, "1": +0.5, "dot": -1.5, "W": +0.4},
    "Late Cut":    {"4": +1.5, "1": +1, "W": +0.6, "dot": -1},                   # fine and risky
    "Reverse Sweep":{"4": +1.8, "6": +0.5, "W": +1.3, "dot": -1, "1": -0.5},    # all-or-nothing vs spin
    "Slog Sweep":  {"6": +3, "4": +1, "W": +1.8, "dot": -2, "1": -1},           # max over cow corner
    "Glance":      {"1": +3, "2": +0.5, "4": +0.4, "dot": -2, "W": -0.2},        # safe rotation
    "Paddle":      {"1": +2, "4": +1, "W": +0.8, "dot": -1.5},                   # fine scoop
    "Upper Cut":   {"4": +1.5, "6": +1.5, "W": +1.2, "dot": -1, "1": -0.5},     # aerial over slips
}


# DB-backed shot mods cache. Refreshed when admin saves.
_SHOT_MODS_CACHE = {"data": None}


def invalidate_shot_mods_cache():
    """Called from admin after saving to force a re-read on next ball."""
    _SHOT_MODS_CACHE["data"] = None


def _get_shot_mods(shot):
    """Get shot mods — DB if available (cached), fallback to SHOT_MODS."""
    if _SHOT_MODS_CACHE["data"] is not None:
        return _SHOT_MODS_CACHE["data"].get(shot, SHOT_MODS.get(shot, {}))

    try:
        from database import get_session
        from models import ShotProbability
        s = get_session()
        try:
            rows = s.query(ShotProbability).filter(
                ShotProbability.enabled == True).all()
            if not rows:
                _SHOT_MODS_CACHE["data"] = {}
                return SHOT_MODS.get(shot, {})
            cache = {}
            for r in rows:
                mods = {}
                if r.mod_dot: mods["dot"] = r.mod_dot
                if r.mod_1: mods["1"] = r.mod_1
                if r.mod_2: mods["2"] = r.mod_2
                if r.mod_3: mods["3"] = r.mod_3
                if r.mod_4: mods["4"] = r.mod_4
                if r.mod_6: mods["6"] = r.mod_6
                if r.mod_wicket: mods["W"] = r.mod_wicket
                if r.mod_extras: mods["extras"] = r.mod_extras
                cache[r.shot_name] = mods
            _SHOT_MODS_CACHE["data"] = cache
            return cache.get(shot, SHOT_MODS.get(shot, {}))
        finally:
            s.close()
    except Exception:
        import logging
        logging.getLogger(__name__).exception(
            "Couldn't load ShotProbability; using SHOT_MODS fallback")
        _SHOT_MODS_CACHE["data"] = {}
        return SHOT_MODS.get(shot, {})


# ═══════════════════════════════════════════════════════════════════════
# HANDEDNESS MATCHUP — left/right-hand batter vs bowling type & arm
# ═══════════════════════════════════════════════════════════════════════
# Mirrors engine/ball_outcome.py (the /cipl engine) so both engines field
# the left/right-hander contest alike. Spin turning AWAY from the bat (the
# edge threat) and the left-arm-pace angle across a right-hander lift the
# wicket chance and mildly suppress boundaries.
#
# This generalises ball_outcome.py's rule (which assumes a right arm) by
# using the bowling arm, so it is also correct for left-arm spinners:
#   • Finger spin (off-spin bucket) turns away from the OPPOSITE-hand batter
#       right-arm off-spin → away from LHB;  left-arm orthodox → away from RHB
#   • Wrist spin (leg-spin bucket) turns away from the SAME-hand batter
#       right-arm leg-spin → away from RHB;  left-arm wrist → away from LHB
#
# No-op unless BOTH hands are known, so every legacy caller is unaffected.

_HAND_SPIN_BOOST = 1.15   # spin turning away from the bat
_HAND_LEFTPACE_BOOST = 1.10   # left-arm pace angling across a right-hander
_HAND_LEFTPACE_GREEN = 1.08   # extra seam movement on a Green pitch


def _handedness_boost(bowler_key, bowl_hand, bat_hand, pitch) -> float:
    """Return a wicket multiplier (>=1.0) for the hand matchup. 1.0 = neutral."""
    if not bat_hand or not bowl_hand:
        return 1.0
    boost = 1.0
    if bowler_key == "Off Spinner":       # finger spin
        if bat_hand != bowl_hand:
            boost *= _HAND_SPIN_BOOST
    elif bowler_key == "Leg Spinner":     # wrist spin
        if bat_hand == bowl_hand:
            boost *= _HAND_SPIN_BOOST
    elif bowler_key in ("Fast Pacer", "Medium Pacer"):
        if bowl_hand == "Left" and bat_hand == "Right":
            boost *= _HAND_LEFTPACE_BOOST
            if pitch == "Green":
                boost *= _HAND_LEFTPACE_GREEN
    return boost


# ═══════════════════════════════════════════════════════════════════════
# RATING DIFFERENTIAL
# ═══════════════════════════════════════════════════════════════════════
# Higher-rated player dominates. Magnitude scales with diff.

def _apply_rating_diff(probs: dict, bat_rating: int, bowl_rating: int):
    """The hardcore rating-vs-rating layer: a steep continuous gap curve,
    discrete class tiers, and an absolute-quality layer.

    Gap curve (EXTREME dominance, tanh S-curve — every rating point counts,
    smooth saturation instead of a hard clamp). factor = 1.4 * tanh(diff/17),
    so the magnitude approaches a ~1.4 ceiling rather than growing unbounded:
      diff = +10  → batsman clearly on top (factor ~0.74)
      diff = +17  → batsman dominates      (factor ~1.07)
      diff = +30+ → near-saturated mismatch (factor → ~1.4 ceiling)
      (negative diffs mirror for the bowler)

    Class tiers (engine.rating_duel): crossing 80/85/90/95 (or falling
    below 65/50) stacks a small extra multiplier per step on BOTH
    disciplines, so an 89 → 90 upgrade is a felt jump.

    Absolute layer: two 40-rated players don't produce the same match as
    two 90-rated players. Batter class powers boundaries; bowler class
    powers dots/control; weak batters get themselves out while weak
    bowlers rarely strike and spray more extras. Anchored at rating 75 so
    a 75-vs-75 contest is pure parity.
    """
    from engine.rating_duel import gap_factor, batting_tier_mults, bowling_tier_mults
    bat = max(20.0, min(99.0, float(bat_rating or 50)))
    bowl = max(20.0, min(99.0, float(bowl_rating or 50)))
    diff = bat - bowl
    # Steep S-curve: 1.4 * tanh(diff / 17). Stronger than the old linear
    # diff/25 through the realistic range, saturating near ±1.4. (2.0 was
    # measured to make a +5 gap win ~95% of matches — past even the extreme
    # target once the duel layer stacks on top.)
    factor = 1.4 * gap_factor(bat, bowl)

    # Scaling
    boundary_shift = 7.0 * factor    # at factor=1.0 → +7% to boundaries
    wicket_shift = -3.5 * factor     # at factor=1.0 → -3.5% to wickets
    dot_shift = -5.0 * factor        # at factor=1.0 → -5% to dots
    one_shift = 1.5 * factor
    running_shift = 1.2 * factor

    probs["4"] = max(0.5, probs["4"] + boundary_shift * 0.6)
    probs["6"] = max(0.3, probs["6"] + boundary_shift * 0.4)
    probs["W"] = max(0.5, probs["W"] + wicket_shift)
    probs["dot"] = max(4.0, probs["dot"] + dot_shift)
    probs["1"] = max(5.0, probs["1"] + one_shift)
    probs["2"] = max(1.0, probs["2"] + running_shift * 0.8)
    probs["3"] = max(0.5, probs["3"] + running_shift * 0.2)

    # Extra wickets when bowler dominates a lot (capped like the main factor)
    if diff < -15:
        over = min(25.0, abs(diff + 15))
        probs["W"] += over * 0.15  # extra wickets for big-mismatch bowler dominance
        probs["dot"] += over * 0.2
    # Extra boundaries when batsman dominates a lot
    if diff > 15:
        over = min(25.0, diff - 15)
        probs["4"] += over * 0.15
        probs["6"] += over * 0.10

    # ── Absolute quality layer ──
    # Boundary power scales with the batter's own class: stars clear the rope
    # even against elite bowling, tail-enders rarely do even against pies.
    probs["6"] *= (bat / 75.0) ** 0.85
    probs["4"] *= (bat / 75.0) ** 0.55
    # Bowler class = control: good bowlers bowl more dots and fewer freebies.
    probs["dot"] *= (bowl / 75.0) ** 0.35
    probs["wide"] *= (75.0 / bowl) ** 0.5
    probs["noball"] *= (75.0 / bowl) ** 0.5
    # Wickets need a bowler good enough to take them AND a batter loose enough
    # to give them: near-neutral at parity, sharp in mismatches.
    probs["W"] *= (bowl / 75.0) ** 0.45 * (75.0 / bat) ** 0.35

    # ── Class tiers ──
    # Discrete ladder bonuses stacking per threshold crossed (80/85/90/95
    # up, 65/50 down) — see engine.rating_duel.tier_steps.
    bt = batting_tier_mults(bat)
    probs["4"] *= bt["four"]
    probs["6"] *= bt["six"]
    probs["W"] *= bt["wicket"]
    wt = bowling_tier_mults(bowl)
    probs["W"] *= wt["wicket"]
    probs["dot"] *= wt["dot"]
    probs["4"] *= wt["four"]
    probs["6"] *= wt["six"]
    probs["wide"] *= wt["extras"]
    probs["noball"] *= wt["extras"]


# ═══════════════════════════════════════════════════════════════════════
# BATTER INNINGS CONTEXT — settling in, getting set
# ═══════════════════════════════════════════════════════════════════════
# Real batters are vulnerable early and dangerous once set. Callers that
# track per-batter stats (/wpm, /wpmbot via handlers.match._calc) pass
# balls_faced/batter_runs; legacy callers pass nothing and are unaffected.

def _apply_batter_context(probs: dict, balls_faced, batter_runs):
    """Multiplicative early-innings vulnerability + set-batter confidence."""
    if balls_faced is not None:
        if balls_faced <= 2:
            # Fresh at the crease: edges, playing the wrong line.
            probs["W"] *= 1.30
            probs["4"] *= 0.80
            probs["6"] *= 0.70
            probs["dot"] *= 1.25
        elif balls_faced <= 5:
            probs["W"] *= 1.12
            probs["6"] *= 0.85
            probs["dot"] *= 1.10
    if batter_runs is not None:
        if batter_runs >= 50:
            probs["4"] *= 1.12
            probs["6"] *= 1.12
            probs["W"] *= 0.90
        elif batter_runs >= 30:
            probs["4"] *= 1.08
            probs["6"] *= 1.08
            probs["W"] *= 0.93


# ═══════════════════════════════════════════════════════════════════════
# FIELDING — dropped catches and misfields
# ═══════════════════════════════════════════════════════════════════════
# Same curves as engine/ball_outcome (the /cipl engine) so both engines
# field alike: quality 90 → ~3% drops / ~1.5% misfields; quality 60 →
# ~10% / ~5%; quality 30 → ~19% / ~10%. Only active when the caller
# passes fielding_quality (None = old behaviour for legacy callers).

_CATCHABLE_HOWS = ("Caught", "Caught Behind", "Caught & Bowled", "Stumped")


def _drop_probability(fielding_quality: float) -> float:
    return max(0.02, 0.22 - (fielding_quality / 100.0) * 0.19)


def _misfield_probability(fielding_quality: float) -> float:
    return max(0.01, 0.115 - (fielding_quality / 100.0) * 0.105)


# ═══════════════════════════════════════════════════════════════════════
# HELPERS
# ═══════════════════════════════════════════════════════════════════════

def _apply_mods(probs: dict, mods: dict):
    """Add mods (percentage points) to probs in-place. Floor at small positive."""
    for key, delta in mods.items():
        if key in probs:
            probs[key] = max(0.1, probs[key] + delta)


def _normalize(probs: dict):
    """Ensure all probs are positive and they sum to 100."""
    for k in probs:
        if probs[k] < 0:
            probs[k] = 0.1
    total = sum(probs.values())
    if total <= 0:
        # Reset to base if everything got zeroed (shouldn't happen)
        for k, v in BASE.items():
            probs[k] = v
        return
    scale = 100.0 / total
    for k in probs:
        probs[k] *= scale


def _get_bowler_key(bowl_style: str) -> str:
    """Normalize bowl_style to one of the BOWLER_MODS keys."""
    if not bowl_style:
        return "Medium Pacer"
    s = bowl_style.lower()
    if "fast" in s: return "Fast Pacer"
    if "medium" in s: return "Medium Pacer"
    if "off spin" in s or "off-spin" in s or "off spinner" in s: return "Off Spinner"
    if "leg spin" in s or "leg-spin" in s or "leg spinner" in s: return "Leg Spinner"
    return "Medium Pacer"


# ═══════════════════════════════════════════════════════════════════════
# DYNAMIC IN-MATCH MECHANICS  (UnderCover /cric parity)
# ═══════════════════════════════════════════════════════════════════════
# Free hit, mystery ball, momentum and bowler-spam penalty. These are
# applied as multiplicative adjustments to the prob distribution just
# before normalization, so they layer cleanly on top of everything above.
# All are gated behind kwargs that default to no-op, so other callers
# (legacy /playmatch, AI autoplay, simulations) are unaffected.

MYSTERY_WICKET_MULT   = 1.35   # +35% wicket chance on a mystery ball
MYSTERY_SCORING_MULT  = 0.50   # -50% boundary scoring on a mystery ball

MOMENTUM_RUNS_WINDOW    = 12   # balls considered for the "recent runs" window
MOMENTUM_RUNS_THRESHOLD = 12   # runs in the window that trigger batting momentum
MOMENTUM_BOUNDARY_MULT  = 1.15 # +15% boundaries when the batters are flying
MOMENTUM_WICKET_MULT    = 1.25 # +25% wicket when the bowler is on a roll (>=2 in a row)

SPAM_REPEAT_THRESHOLD = 3      # same delivery id bowled 3+ times in a row
SPAM_WICKET_STEP      = 0.18   # +18% wicket per extra repeat beyond the threshold
SPAM_WICKET_CAP       = 1.70   # cap the spam wicket multiplier at +70%
SPAM_EXTRAS_MULT      = 1.20   # repeated deliveries leak slightly more extras

FREE_HIT_BOUNDARY_MULT = 1.35  # +35% boundaries on a free hit
FREE_HIT_WICKET_MULT   = 0.10  # only a run-out is possible on a free hit


# Partnership Bond — two batters who share a country (or bat with an Icon) run
# better together: more twos and singles, fewer dots. Deltas are percentage
# points on a ~100-point distribution, applied at full bond.
#
# Raised by half (1.6/1.0/2.6 → 2.4/1.5/3.9). At the old figures a bonded pair
# turned roughly one dot in forty into a run — real, but under the ball-to-ball
# noise of a 20-over innings, so the layer that was supposed to be the *visible*
# part of chemistry (it moves every time a wicket falls) was the one nobody could
# see. Still deliberately confined to running: a bond makes a pair harder to tie
# down, it never makes them better strikers of the ball.
BOND_TWO_BONUS = 2.4
BOND_ONE_BONUS = 1.5
BOND_DOT_PENALTY = 3.9


def _apply_dynamic_mods(probs, *, free_hit=False, mystery=False,
                        recent_runs=0, consec_wickets=0, delivery_repeat=0,
                        pressure=0.0, chem_bond=0.0, extras_mult=1.0):
    """Multiplicatively adjust the prob distribution for live-match mechanics.

    Runs after every additive layer and before _normalize, so the relative
    boosts/cuts described by UnderCover translate directly. No-op when every
    flag is at its default.

    pressure: 0.0..1.0 chase/scenario desperation. Models a batting side forced
    to take risks — boundaries AND wickets rise, dots/ones fall (slogging).

    chem_bond: 0.0..1.0 Team Chemistry partnership bond between the two batters
    at the crease (services.chemistry.partnership_bond). Countrymen who have run
    together for years turn dots into ones and ones into twos. Deliberately
    touches only running — a bond makes a pair harder to tie down, it does not
    make them better strikers of the ball.

    extras_mult: multiplier on the wide/no-ball weights. 1.0 (the default) is
    the ordinary match. A Super Over passes more than 1 — six balls with a match
    riding on them is the most nerve-shredding over a bowler ever bowls, and a
    wide or a no-ball (with the free hit that follows) is the moment that makes
    it. Only the extras move; the runs and wickets model is untouched.
    """
    # Partnership Bond — better running between the wickets.
    if chem_bond:
        bond = max(0.0, min(1.0, chem_bond))
        probs["2"] = probs.get("2", 0.0) + BOND_TWO_BONUS * bond
        probs["1"] = probs.get("1", 0.0) + BOND_ONE_BONUS * bond
        probs["dot"] = max(0.1, probs.get("dot", 0.0)
                           - BOND_DOT_PENALTY * bond)

    # Mystery ball — wicket spike, scoring slump (lost runs flow into dots).
    if mystery:
        probs["W"] *= MYSTERY_WICKET_MULT
        lost = 0.0
        for k in ("4", "6"):
            lost += probs[k] * (1.0 - MYSTERY_SCORING_MULT)
            probs[k] *= MYSTERY_SCORING_MULT
        probs["dot"] += lost * 0.5

    # Batting momentum — recent run glut makes boundaries flow.
    if recent_runs >= MOMENTUM_RUNS_THRESHOLD:
        probs["4"] *= MOMENTUM_BOUNDARY_MULT
        probs["6"] *= MOMENTUM_BOUNDARY_MULT

    # Bowling momentum — wickets in a row breed wickets.
    if consec_wickets >= 2:
        probs["W"] *= MOMENTUM_WICKET_MULT

    # Bowler-spam penalty — predictable lines get punished.
    if delivery_repeat >= SPAM_REPEAT_THRESHOLD:
        extra = delivery_repeat - SPAM_REPEAT_THRESHOLD + 1
        mult = min(SPAM_WICKET_CAP, 1.0 + SPAM_WICKET_STEP * extra)
        probs["W"] *= mult
        probs["wide"] *= SPAM_EXTRAS_MULT
        probs["noball"] *= SPAM_EXTRAS_MULT

    # Nerves — a bowler under Super Over pressure sprays a few more. Clamped
    # rather than tested for truthiness: extras_mult=0 means "no extras at all",
    # not "leave them alone", and a negative would put a negative weight into
    # _normalize, which cannot make sense of it.
    _extras = 1.0 if extras_mult is None else max(0.0, float(extras_mult))
    if _extras != 1.0:
        probs["wide"] *= _extras
        probs["noball"] *= _extras

    # Free hit — boundary bias up, dismissals (bar run-out) suppressed.
    if free_hit:
        probs["4"] *= FREE_HIT_BOUNDARY_MULT
        probs["6"] *= FREE_HIT_BOUNDARY_MULT
        probs["W"] *= FREE_HIT_WICKET_MULT

    # Chase / scenario pressure — desperate hitting: more boundaries, more
    # wickets, fewer dots and singles. Bounded so it never dominates the model.
    if pressure > 0:
        p = max(0.0, min(1.0, pressure))
        probs["6"] *= (1.0 + p * 0.60)
        probs["4"] *= (1.0 + p * 0.30)
        probs["W"] *= (1.0 + p * 0.50)
        probs["dot"] *= (1.0 - p * 0.20)
        probs["1"] *= (1.0 - p * 0.10)


# ═══════════════════════════════════════════════════════════════════════
# MAIN ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════

def calculate_outcome(bowl_style, bowl_hand, variation, length, pitch_type,
                      over, total_overs, shot, bat_rating, bowl_rating,
                      striker_traits=None, bowler_traits=None, trait_ctx=None,
                      pitch_wear=0, free_hit=False, mystery=False,
                      recent_runs=0, consec_wickets=0, delivery_repeat=0,
                      pressure=0.0, balls_faced=None, batter_runs=None,
                      fielding_quality=None, bat_hand=None, chem_bond=0.0,
                      extras_mult=1.0, line=None, footwork=None,
                      stroke=None, intent=None, super_over=False, tactical_super_over=False,
                      so_pattern=None, so_drama_context=None, so_confidence=None,
                      boundary_reference=None):
    """Calculate one ball outcome.

    pitch_wear: 0-100 (deterioration). 0 fresh; 100 fully worn.

    Optional precision choices (None leaves the existing model unchanged):
      line — off/middle/leg; footwork — front/back/advance;
      stroke — ground/lofted; intent — defensive/balanced/attacking.
    The result includes shot_matchup feedback when choices are supplied.

    Live-match mechanics (UnderCover /cric parity), all default to no-op:
      free_hit        — this is a free-hit ball (no dismissal except run-out)
      mystery         — this is a "mystery ball" (wicket spike, scoring slump)
      recent_runs     — runs scored over the last ~12 balls (batting momentum)
      consec_wickets  — wickets in a row for the bowling side (bowling momentum)
      delivery_repeat — times this exact delivery was bowled in a row (spam)
      chem_bond       — Team Chemistry partnership bond (0..1) between the two
                        batters at the crease; improves running only
      extras_mult     — multiplier on the wide/no-ball weights (1.0 = normal;
                        a Super Over passes more, see _apply_dynamic_mods)
      super_over      — realistic no-ball play and free-hit reprieves, shared by
                        interactive and simulated Super Overs

    Batter innings context (None → no-op, so legacy callers are unchanged):
      balls_faced     — balls this batter has faced (early vulnerability)
      batter_runs     — runs this batter has scored (set-batter confidence)

    fielding_quality (None → no-op): the fielding side's quality (0-100).
      Catch/stumping dismissals can be DROPPED (converted to runs, flagged
      "dropped_catch"), and dots/singles can leak a misfield extra run
      (flagged "misfield").

    bat_hand (None → no-op): the striker's batting hand ("Left"/"Right").
      Combined with bowl_hand it drives the handedness matchup (Layer 7b):
      spin turning away from the bat and the left-arm pace angle across a
      right-hander lift the wicket chance and mildly suppress boundaries.

    Returns dict: {"type": "runs"|"wicket"|"wide"|"noball"|"legbye",
                   "runs": int, "how": str, "traits_activated": [..],
                   "free_hit": bool, "mystery": bool}
    """
    # V3 inherits every V2 balance layer; older pinned snapshots keep V2.
    v2 = (super_over and tactical_super_over in ("so-tactics-v2","so-tactics-v3","so-tactics-v3-drama","so-tactics-v4")
          and not any((line, footwork, stroke, intent)))
    v3 = v2 and tactical_super_over in ("so-tactics-v3","so-tactics-v3-drama","so-tactics-v4")
    so_drama = v3 and tactical_super_over in ("so-tactics-v3-drama","so-tactics-v4")
    v4 = so_drama and tactical_super_over=="so-tactics-v4"
    confidence=None
    if v4:
        from engine import super_over_confidence as form
        confidence=form.execution(so_confidence)
    if v2:
        from engine import super_over_balance as so_balance
    # Start with base
    probs = dict(BASE)

    # Identify bowler type and phase
    bowler_key = _get_bowler_key(bowl_style)
    phase = _get_phase(over, total_overs)

    # Layer 1: Bowler type
    _apply_mods(probs, BOWLER_MODS.get(bowler_key, {}))

    # Layer 2: Variation (strip "(Surprise)" suffix if present)
    clean_var = (variation or "").replace(" (Surprise)", "").strip()
    _apply_mods(probs, VARIATION_MODS.get(clean_var, {}))

    # Layer 3: Length (pacers, plus explicitly chosen spin lengths)
    if length and length not in (None, "N/A", ""):
        _apply_mods(probs, LENGTH_MODS.get(length, {}))

    # Layer 4: Pitch
    # An unrecognised surface resolves to the registry's neutral track, not to
    # whichever surface happens to sit first in the table.
    pitch = pitch_type if pitch_type in PITCH_MODS else pitch_registry.DEFAULT
    _apply_mods(probs, PITCH_MODS.get(pitch, {}))

    # Layer 4b: Pitch wear (deterioration over the match)
    if pitch_wear > 5:
        _apply_mods(probs, _pitch_wear_mods(pitch, pitch_wear))

    # Layer 5: Pitch × bowler synergy
    _apply_mods(probs, PITCH_BOWLER_SYNERGY.get((pitch, bowler_key), {}))

    # Layer 6: Phase
    _apply_mods(probs, PHASE_MODS.get(phase, {}))

    # Layer 7: Shot
    # Layer 7: Shot — use DB-backed mods if available, fallback to SHOT_MODS
    _apply_mods(probs, _get_shot_mods(shot))

    # Layer 7b: Handedness matchup — spin turning away from the bat and the
    # left-arm pace angle across a right-hander. No-op unless bat_hand AND
    # bowl_hand are both known, so legacy callers are unaffected.
    _mb = _handedness_boost(bowler_key, bowl_hand, bat_hand, pitch)
    if _mb > 1.0:
        probs["W"] *= _mb
        _supp = 1.0 / (_mb ** 0.5)   # mild inverse boundary suppression
        probs["4"] *= _supp
        probs["6"] *= _supp

    # Layer 8: Rating differential + absolute quality — the dominance modifier
    _apply_rating_diff(probs, bat_rating, bowl_rating)

    # Layer 8b: Batter innings context (new at crease / set batter)
    if v4:
        form.settling(probs,_apply_batter_context,balls_faced,batter_runs,confidence["settlingScale"])
    elif v2:
        so_balance.settling(probs, _apply_batter_context, balls_faced, batter_runs)
    else:
        _apply_batter_context(probs, balls_faced, batter_runs)

    # Layer 8c: Execution duel — this ball's explicit rating contest.
    # The bowler tries to execute, the batter tries to read; who wins the
    # exchange reshapes this delivery's outcome weights (engine.rating_duel).
    # State odds are pure functions of the two ratings, so a big rating edge
    # wins far more of these exchanges — that's the dominance engine.
    duel_state = None
    try:
        from engine.rating_duel import resolve_duel, shot_risk_class
        duel_state, _dm = resolve_duel(bat_rating, bowl_rating,
                                       shot_risk_class(shot),
                                       **({"read_shift":confidence["readShift"],
                                           "execute_shift":confidence["executeShift"]} if v4 else {}))
        if v2:
            _dm = so_balance.soften_duel(_dm)
        probs["dot"] *= _dm["dot"]
        probs["1"] *= _dm["one"]
        probs["2"] *= _dm["two"]
        probs["3"] *= _dm["three"]
        probs["4"] *= _dm["four"]
        probs["6"] *= _dm["six"]
        probs["W"] *= _dm["wicket"]
        probs["wide"] *= _dm["extras"]
        probs["noball"] *= _dm["extras"]
        probs["legbye"] *= _dm["extras"]
    except Exception:
        logger.exception("rating duel failed; ignoring this ball")

    # Layer 9: Traits (optional)
    traits_activated = []
    if striker_traits or bowler_traits:
        try:
            from services.trait_engine import apply_traits
            ctx_for_traits = trait_ctx or {}
            ctx_for_traits.setdefault("over", over)
            ctx_for_traits.setdefault("total_overs", total_overs)
            traits_activated = apply_traits(
                probs, striker_traits or [], bowler_traits or [],
                ctx_for_traits,
            )
        except Exception:
            logger.exception("Trait engine failed; ignoring traits this ball")

    # Layer 10: Admin-tuned global adjustments (cached, read once per ball)
    # These let the admin fix systemic biases without redeploying — e.g. if all
    # the per-layer dot bumps stack up too much, sim_dot_adjust=-8 brings it back.
    try:
        from services.config_service import get_config
        cfg = get_config()
        global_adj = {
            "dot": cfg.get("sim_dot_adjust", 0.0) or 0.0,
            "1":   cfg.get("sim_one_adjust", 0.0) or 0.0,
            "2":   cfg.get("sim_two_adjust", 0.0) or 0.0,
            "4":   cfg.get("sim_four_adjust", 0.0) or 0.0,
            "6":   cfg.get("sim_six_adjust", 0.0) or 0.0,
            "W":   cfg.get("sim_wicket_adjust", 0.0) or 0.0,
        }
        # Extras adjustment splits across wide/noball/legbye proportionally
        extras_adj = cfg.get("sim_extras_adjust", 0.0) or 0.0
        if extras_adj:
            global_adj["wide"] = extras_adj * 0.4
            global_adj["noball"] = extras_adj * 0.2
            global_adj["legbye"] = extras_adj * 0.4
        _apply_mods(probs, global_adj)
    except Exception:
        logger.exception("Failed to apply admin sim adjustments")

    # Layer 11: Dynamic in-match mechanics (free hit / mystery / momentum / spam)
    _apply_dynamic_mods(
        probs, free_hit=free_hit, mystery=mystery,
        recent_runs=recent_runs, consec_wickets=consec_wickets,
        delivery_repeat=0 if v2 else delivery_repeat, pressure=pressure,
        chem_bond=chem_bond, extras_mult=extras_mult,
    )

    # Optional precision choices, after existing layers so ratings, pitch and
    # settling are counted once. With no choices this is an exact no-op.
    from engine.shot_matchup import apply as apply_shot_matchup
    shot_matchup = apply_shot_matchup(
        probs, shot=shot, length=length,
        is_spin=bowler_key in ("Off Spinner", "Leg Spinner"),
        line=line, footwork=footwork, stroke=stroke, intent=intent,
    )

    # Final normalize
    _normalize(probs)

    # Explicit V2 Super Over paths only. Apply after normalization so this
    # conditional shot layer cannot alter wide/no-ball/leg-bye probability.
    # Do not stack with explicit precision controls.
    tactical = None
    if super_over and tactical_super_over and not any((line, footwork, stroke, intent)):
        from engine.super_over_tactics import apply as apply_so_tactics
        tactical = apply_so_tactics(
            probs, shot=shot, variation=variation, length=length, pitch=pitch,
            bowl_style=bowl_style, bowl_hand=bowl_hand, bat_hand=bat_hand,
            free_hit=free_hit)
        if v2 and tactical is not None:
            tactical["version"] = tactical_super_over
            tactical["duelState"] = duel_state
            tactical["duelStrength"] = so_balance.DUEL_STRENGTH
            tactical["settlingStrength"] = confidence["settlingScale"] if v4 else so_balance.SETTLING_STRENGTH
            if v4:
                tactical["confidence"]=confidence
            tactical["postTactics"] = dict(tactical["post"])
            tactical["predictability"] = so_balance.apply_predictability(
                probs, so_pattern or {}, shot, tactical["score"], free_hit=free_hit)
            tactical["post"] = {k:round(v,5) for k,v in probs.items()}
            if v3:
                from engine import super_over_boundaries
                tactical["postV2"] = dict(tactical["post"])
                tactical["boundaryBoost"] = super_over_boundaries.apply(
                    probs, shot=shot, pitch=pitch, tactical_score=tactical["score"],
                    bat_rating=bat_rating, bowl_rating=bowl_rating,
                    duel_state=duel_state, free_hit=free_hit,
                    reference=boundary_reference)
                tactical["post"] = {k:round(v,5) for k,v in probs.items()}
                if so_drama:
                    from engine import super_over_drama
                    tactical["postV3"] = dict(tactical["post"])
                    tactical["drama"] = super_over_drama.apply(
                        probs, so_drama_context, shot=shot,
                        tactical_score=tactical["score"], duel_state=duel_state)
                    tactical["post"] = {k:round(v,5) for k,v in probs.items()}
    # Shift dot mass only, after all probability floors and tactical layers.
    from engine import death_rotation
    if not super_over and death_rotation.active(over - 1, "T20", total_overs * 6):
        probs = death_rotation.redistribute(probs, dot="dot", single="1", double="2")

    # Roll the dice
    r = random.random() * 100.0
    cumul = 0.0

    def _ret(d):
        d["traits_activated"] = traits_activated
        if shot_matchup:
            d["shot_matchup"] = shot_matchup
        if tactical is not None:
            d["tactical_matchup"] = tactical
        if free_hit:
            d["free_hit"] = True
        if mystery:
            d["mystery"] = True
        if duel_state:
            d["duel"] = duel_state
        return d

    # Order: extras → wicket → runs (dot first since most common)
    cumul += probs["wide"]
    if r < cumul:
        from engine.delivery_extras import additional_runs
        return _ret({"type": "wide", "runs": additional_runs("Wide", random)})

    cumul += probs["noball"]
    if r < cumul:
        if super_over:
            from services.super_over_engine import no_ball_play
            return _ret(no_ball_play(probs, fielding_quality=fielding_quality, pressure=pressure))
        from engine.delivery_extras import additional_runs
        return _ret({"type": "noball", "runs": additional_runs("No Ball", random)})

    cumul += probs["legbye"]
    if r < cumul:
        return _ret({"type": "legbye", "runs": random.choice([1, 1, 1, 2])})

    cumul += probs["W"]
    if r < cumul:
        # Free hit: the only legal dismissal is a run-out.
        if free_hit:
            if super_over and random.random() >= 0.15:
                return _ret({'type': 'runs', 'runs': 0,
                             'disallowed_wicket': random.choice(('Bowled', 'Caught'))})
            return _ret({"type": "wicket", "runs": random.choice([0, 1]), "how": "Run Out"})
        # Wicket type weighted by shot + bowler context
        hows_pacer = ["Bowled", "Caught", "LBW", "Caught Behind", "Caught & Bowled"]
        hows_spin  = ["Bowled", "Caught", "LBW", "Stumped", "Caught & Bowled"]
        # Risky shots → more catches; defensive shots → more bowled/LBW
        if shot in ("Slog", "Loft", "Switch Hit", "Pull", "Hook",
                    "Upper Cut", "Slog Sweep"):
            base_hows = ["Caught", "Caught", "Caught", "Bowled", "LBW"]
        elif shot in ("Sweep", "Reverse Sweep", "Paddle"):
            base_hows = ["LBW", "Caught", "Bowled", "Caught"]
        else:
            base_hows = hows_spin if bowler_key in ("Off Spinner", "Leg Spinner") else hows_pacer
        # 5% chance of run-out on any wicket
        if random.random() < 0.05:
            return _ret({"type": "wicket", "runs": random.choice([0, 1]), "how": "Run Out"})
        how = random.choice(base_hows)
        # Fielding: a catch or stumping can go down — the batter gets a life
        # and steals some runs off the loose ball.
        if how in _CATCHABLE_HOWS and fielding_quality is not None:
            if random.random() < _drop_probability(fielding_quality):
                return _ret({"type": "runs",
                             "runs": random.choices([1, 2, 4], weights=[35, 35, 30])[0],
                             "dropped_catch": True})
        return _ret({"type": "wicket", "runs": 0, "how": how})

    def _maybe_misfield(runs):
        """Poor fielding sides leak an extra run on dots and singles."""
        if fielding_quality is not None and \
                random.random() < _misfield_probability(fielding_quality):
            return _ret({"type": "runs", "runs": runs + 1, "misfield": True})
        return _ret({"type": "runs", "runs": runs})

    cumul += probs["dot"]
    if r < cumul:
        return _maybe_misfield(0)

    cumul += probs["1"]
    if r < cumul:
        return _maybe_misfield(1)

    cumul += probs["2"]
    if r < cumul:
        return _ret({"type": "runs", "runs": 2})

    cumul += probs["3"]
    if r < cumul:
        return _ret({"type": "runs", "runs": 3})

    cumul += probs["4"]
    if r < cumul:
        return _ret({"type": "runs", "runs": 4})

    # 6 runs — anything left over
    return _ret({"type": "runs", "runs": 6})
