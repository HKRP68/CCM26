"""HitFest 2.0 tactical cricket intelligence (Topic 12).

A small, pure mapping from a delivery (its length/variation and the bowler's
style) to the shots that are *cricketingly suitable* against it. It is used only
to (a) hint the manager which controls fit the delivery they can see, and (b)
drive the AI's observable shot choice. It **never forces an outcome** — a wrong
shot keeps its full engine risk (the shared ``probability_engine`` SHOT_MODS,
length mods, ``engine.shot_matchup`` and the rating duel's shot-risk classes
already penalise a mismatch). Every shot named here maps to a real supported
engine shot (``services.bowling_service.AVAILABLE_SHOTS`` /
``cricket_simulation_engine.ShotType``).

Topic 12 reference table (mapped to supported shots; "hook"→Pull, "straight
drive"/"well-timed drive"→Drive, "slog sweep"→Slog):

    Yorker          → Flick, Drive
    Bouncer         → Pull
    Full toss       → Loft, Slog
    Short and wide  → Cut
    Full length     → Drive, Loft
    Leg spin        → Sweep, Loft
    Off spin        → Sweep, Slog
    Slower ball     → Drive
    Good length     → Drive, Defend, Loft
"""
from services.bowling_service import is_spinner, get_bowler_profile_key

# Delivery-situation key → suitable supported shots (first = most natural).
SUITABLE = {
    "yorker": ("Flick", "Drive"),
    "bouncer": ("Pull",),
    "full_toss": ("Loft", "Slog"),
    "short_wide": ("Cut",),
    "short": ("Pull", "Cut"),
    "full": ("Drive", "Loft"),
    "good": ("Drive", "Defend", "Loft"),
    "slower": ("Drive",),
    "leg_spin": ("Sweep", "Loft"),
    "off_spin": ("Sweep", "Slog"),
}


def _text(x):
    return str(x or "").strip().lower()


def classify(variation, length, style=None):
    """Classify a delivery into a suitability key. Spin is read from the bowler's
    style; pace is read from the (prepared) length and variation."""
    v, l = _text(variation), _text(length)
    if style and is_spinner(style):
        key = get_bowler_profile_key(style)
        return "leg_spin" if key == "Leg Spinner" else "off_spin"
    if "slower" in v or "knuckle" in v or "off cutter" in v or "leg cutter" in v:
        return "slower"
    if "full toss" in l or "full toss" in v:
        return "full_toss"
    if "yorker" in l:
        return "yorker"
    if "bouncer" in l or "bounce" in l:
        return "bouncer"
    if "short" in l or "hard" in l or "hit the deck" in l or "back" in l:
        return "short"
    if "full" in l:
        return "full"
    if "good" in l:
        return "good"
    return "good"


def suitable_shots(variation, length, style=None):
    """The suitable supported shots for this delivery (possibly empty-safe)."""
    return SUITABLE.get(classify(variation, length, style), ("Drive",))


def is_suitable(shot, variation, length, style=None):
    """True when ``shot`` is a cricketingly suitable answer to the delivery.
    Advisory only — never a guarantee of a boundary."""
    return shot in suitable_shots(variation, length, style)


def hint(variation, length, style=None):
    """A compact one-line suitability hint for the controls (no outcome promise):
    e.g. ``"Suited: Flick, Drive"``."""
    shots = suitable_shots(variation, length, style)
    return "Suited: " + ", ".join(shots) if shots else ""
