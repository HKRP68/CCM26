"""Field settings for the over-by-over game: a different set for each phase.

The bowling captain sets a field on the bowling-plan card. It stays until they
change it or the phase ends, and unlike the plan it is shown to the batting
captain, who can then hit where the fielders are not.

A field is a table of outcome multipliers plus one per batting intent, applied
to a ball's weights as the last gameplay hook in ``cipl_match.simulate_over``.
``standard`` is neutral, so a captain who ignores fields plays the game as it
was. Each phase's fields have their own keys, which is all it takes for a field
to lapse when the phase changes (:func:`current_key`).

Only matches started by /cipl and /letsplay carry the ``field_settings`` flag
(:func:`enable`). ODI, Test, ISPL, 3TC and event matches have rules of their own.
"""

import os

STANDARD = "standard"
#: Off switch for a bad balance change, without a deploy.
ENABLED = os.getenv("CC_FIELD_SETTINGS", "1").lower() not in ("0", "false")

#: Everything a captain picks from: key -> how it reads.
FIELDS = {
    "standard": {"emoji": "⚖️", "label": "Standard", "best": "", "weak": "", "hint": "A fielder in every area."},
    # Powerplay: at most two outside the ring.
    "slip_cordon": {"emoji": "🎯", "label": "Slip Cordon", "best": "Defensive, Balanced",
                    "weak": "Ultra", "hint": "Catchers behind the bat, gaps in front."},
    "tight_ring": {"emoji": "🔒", "label": "Tight Ring", "best": "Rotate",
                   "weak": "Balanced, Aggressive", "hint": "No easy single. Nobody on the rope."},
    "two_sweepers": {"emoji": "🏃", "label": "Two Sweepers", "best": "Aggressive, Ultra",
                     "weak": "Defensive, Rotate", "hint": "Two men out for the big shot."},
    # Middle overs.
    "catching_trap": {"emoji": "🪤", "label": "Catching Trap", "best": "Defensive, Balanced",
                      "weak": "Ultra", "hint": "Close catchers wait for a mistake."},
    "choke_ring": {"emoji": "🕸", "label": "Choke Ring", "best": "Rotate",
                   "weak": "Aggressive, Ultra", "hint": "Dots build. Over the top is open."},
    "spread_field": {"emoji": "🌊", "label": "Spread Field", "best": "Aggressive, Ultra",
                     "weak": "Defensive, Rotate", "hint": "Five out. Ones and twos are easy."},
    # Death overs.
    "boundary_riders": {"emoji": "🛡", "label": "Boundary Riders", "best": "Ultra",
                        "weak": "Balanced, Rotate", "hint": "Five on the rope for the big hit."},
    "yorker_field": {"emoji": "🎳", "label": "Yorker Field", "best": "Aggressive, Balanced",
                     "weak": "", "hint": "Straight hits covered."},
    "ring_gamble": {"emoji": "🎲", "label": "Ring Gamble", "best": "Defensive, Rotate",
                    "weak": "Ultra", "hint": "Ring up. Dots, or it disappears."},
}

PHASE_FIELDS = {
    "powerplay": ("standard", "slip_cordon", "tight_ring", "two_sweepers"),
    "middle": ("standard", "catching_trap", "choke_ring", "spread_field"),
    "death": ("standard", "boundary_riders", "yorker_field", "ring_gamble"),
}
PHASE_LABELS = {"powerplay": ("⚡", "Powerplay"), "middle": ("🌀", "Middle overs"),
                "death": ("🔥", "Death overs")}
#: Button values. Append only: an index is inside buttons already in chats.
ORDER = tuple(FIELDS)

# ── What a field does ────────────────────────────────────────────────
# key -> (always, {batting intent: extra}). Tuned by simulation so that no field
# is the best answer to every intent; ``tools/field_balance.py`` re-measures it.
# A field that gives up singles must also lose dots. Raising Single alone takes
# its share from the boundaries, and the giveaway comes out free.
_EFFECTS = {
    "slip_cordon": ({"Wicket": 1.28, "Four": 1.08}, {
        "defensive": {"Wicket": 1.35, "Four": 0.80},
        "rotate": {"Four": 1.05},
        "balanced": {"Wicket": 1.18, "Four": 0.92},
        "aggressive": {"Four": 1.06, "Wicket": 0.96},
        "ultra": {"Four": 1.12, "Wicket": 0.88}}),
    "tight_ring": ({"Single": 0.80, "Dot": 1.13, "Four": 1.08, "Six": 1.06}, {
        "rotate": {"Single": 0.78, "Dot": 1.24, "Double": 0.80, "Four": 0.90, "Wicket": 1.08},
        "balanced": {"Four": 1.04},
        "aggressive": {"Four": 1.06, "Six": 1.10},
        "ultra": {"Four": 1.06, "Six": 1.12}}),
    "two_sweepers": ({"Four": 0.84, "Dot": 0.90, "Single": 1.10, "Double": 1.18}, {
        "defensive": {"Dot": 0.86, "Single": 1.12, "Double": 1.20, "Wicket": 0.86},
        "rotate": {"Dot": 0.80, "Single": 1.05, "Double": 1.25, "Wicket": 0.84},
        "balanced": {"Double": 1.10, "Wicket": 0.95},
        "aggressive": {"Wicket": 1.20, "Four": 0.88},
        "ultra": {"Wicket": 1.20, "Four": 0.86, "Six": 0.94}}),
    "choke_ring": ({"Single": 0.80, "Dot": 1.13, "Four": 1.07, "Six": 1.12}, {
        "rotate": {"Single": 0.78, "Dot": 1.24, "Double": 0.78, "Four": 0.90, "Wicket": 1.08},
        "aggressive": {"Six": 1.12, "Four": 1.06},
        "ultra": {"Six": 1.15, "Four": 1.08}}),
    "catching_trap": ({"Wicket": 1.28, "Four": 1.08}, {
        "defensive": {"Wicket": 1.35, "Four": 0.80},
        "balanced": {"Wicket": 1.18, "Four": 0.92},
        "rotate": {"Four": 1.05},
        "aggressive": {"Four": 1.06, "Wicket": 0.96},
        "ultra": {"Four": 1.12, "Wicket": 0.88}}),
    "spread_field": ({"Four": 0.80, "Six": 0.96, "Dot": 0.90, "Single": 1.10, "Double": 1.20}, {
        "defensive": {"Dot": 0.86, "Single": 1.12, "Double": 1.20, "Wicket": 0.86},
        "rotate": {"Dot": 0.80, "Single": 1.05, "Double": 1.25, "Wicket": 0.84},
        "balanced": {"Double": 1.10, "Wicket": 0.95},
        "aggressive": {"Wicket": 1.12, "Four": 0.94},
        "ultra": {"Wicket": 1.15, "Four": 0.92}}),
    "boundary_riders": ({"Four": 0.86, "Six": 0.95, "Dot": 0.80, "Single": 1.10, "Double": 1.35}, {
        "defensive": {"Dot": 0.84, "Double": 1.30, "Wicket": 0.84},
        "rotate": {"Dot": 0.74, "Double": 1.40, "Wicket": 0.80},
        "balanced": {"Dot": 0.84, "Double": 1.20, "Wicket": 0.88},
        "ultra": {"Wicket": 1.12, "Four": 0.95, "Six": 0.97}}),
    "yorker_field": ({"Six": 0.76, "Dot": 1.08, "Four": 0.98}, {
        "defensive": {"Dot": 0.96},
        "balanced": {"Four": 0.92, "Wicket": 1.12},
        "aggressive": {"Four": 0.90, "Wicket": 1.10},
        "rotate": {"Four": 1.06},
        "ultra": {"Four": 1.12}}),
    "ring_gamble": ({"Single": 0.76, "Dot": 1.20, "Double": 0.80}, {
        "defensive": {"Wicket": 1.30, "Four": 0.85},
        "rotate": {"Single": 0.76, "Dot": 1.26, "Four": 0.88, "Wicket": 1.16},
        "aggressive": {"Four": 1.12, "Six": 1.12},
        "ultra": {"Four": 1.12, "Six": 1.15}}),
}

# ── Where they stand ─────────────────────────────────────────────────
# Seen from behind the bowler, for a right-hander: the boundary is a circle of
# radius 1, the striker is just above the middle and off side is on the left.
RING = 0.52      # the 30-yard ring
_SPOTS = {
    "slip": (-0.11, -0.31), "second slip": (-0.21, -0.29), "gully": (-0.31, -0.22),
    "leg slip": (0.11, -0.31), "short cover": (-0.21, 0.08), "short midwicket": (0.21, 0.08),
    "short third": (-0.29, -0.39), "backward point": (-0.43, -0.21), "point": (-0.47, -0.08),
    "cover": (-0.45, 0.13), "extra cover": (-0.34, 0.30), "mid-off": (-0.16, 0.45),
    "mid-on": (0.16, 0.45), "midwicket": (0.44, 0.17), "square leg": (0.47, -0.08),
    "short fine leg": (0.28, -0.39),
    "deep third": (-0.52, -0.72), "deep point": (-0.88, -0.14), "deep cover": (-0.78, 0.40),
    "long-off": (-0.34, 0.82), "long-on": (0.34, 0.82), "deep midwicket": (0.78, 0.40),
    "deep square": (0.88, -0.14), "fine leg": (0.52, -0.72),
}
KEEPER, BOWLER = (0.0, -0.27), (0.0, 0.24)
_STANDARD_OUT = ("short third", "cover", "mid-off", "midwicket", "square leg",
                 "deep point", "long-on", "deep midwicket", "fine leg")
_NAMES = {
    ("powerplay", "standard"): ("slip", "point", "cover", "mid-off", "mid-on", "midwicket",
                                "square leg", "deep third", "fine leg"),
    ("middle", "standard"): _STANDARD_OUT,
    ("death", "standard"): _STANDARD_OUT,
    "slip_cordon": ("slip", "second slip", "gully", "point", "cover", "mid-off", "mid-on",
                    "midwicket", "fine leg"),
    "tight_ring": ("short third", "backward point", "cover", "extra cover", "mid-off", "mid-on",
                   "midwicket", "square leg", "short fine leg"),
    "two_sweepers": ("short third", "point", "extra cover", "mid-off", "mid-on", "square leg",
                     "short fine leg", "deep cover", "deep midwicket"),
    "catching_trap": ("slip", "leg slip", "gully", "short cover", "short midwicket", "mid-off",
                      "long-on", "deep midwicket", "fine leg"),
    "choke_ring": ("short third", "point", "cover", "extra cover", "mid-off", "midwicket",
                   "square leg", "long-on", "deep midwicket"),
    "spread_field": ("short third", "cover", "mid-off", "midwicket", "deep point", "deep cover",
                     "long-on", "deep midwicket", "deep square"),
    "boundary_riders": ("short third", "cover", "midwicket", "short fine leg", "deep point",
                        "long-off", "long-on", "deep midwicket", "deep square"),
    "yorker_field": ("point", "cover", "midwicket", "square leg", "deep third", "long-off",
                     "long-on", "deep midwicket", "fine leg"),
    "ring_gamble": ("point", "cover", "extra cover", "mid-off", "mid-on", "midwicket",
                    "square leg", "deep midwicket", "fine leg"),
}


def matchups(key):
    """What a field is good and weak against, as a sentence. Empty for standard."""
    best, weak = FIELDS[key]["best"], FIELDS[key]["weak"]
    if not best:
        return ""
    return f"Good against {best}. " + (f"Weak against {weak}." if weak else "No clear weakness.")


def positions(key, phase):
    """``[(name, x, y), ...]`` for the nine fielders (no keeper or bowler)."""
    names = _NAMES.get(key) or _NAMES[phase, STANDARD]
    return [(name, *_SPOTS[name]) for name in names]


def outside_ring(key, phase):
    """How many fielders stand outside the 30-yard ring."""
    return sum((x * x + y * y) ** 0.5 > RING for _n, x, y in positions(key, phase))


# ── The state ────────────────────────────────────────────────────────

def enable(state):
    """Turn fields on for a new match, unless its format has its own rules."""
    if (ENABLED and state.get("ball_format") in ("T20", "The100") and not state.get("ispl")
            and not state.get("mtest")):
        state["field_settings"] = True
    return state


def active(state):
    return ENABLED and bool((state or {}).get("field_settings"))


def current_key(state, phase):
    """The field now set. One from another phase has lapsed to standard."""
    key = (state or {}).get("field_setting")
    return key if key in PHASE_FIELDS[phase] else STANDARD


def multipliers(key, batting_approach):
    """Outcome multipliers of a field against a batting intent."""
    if key not in _EFFECTS:
        return {}
    always, extra = _EFFECTS[key]
    out = dict(always)
    for outcome, value in extra.get(batting_approach, {}).items():
        out[outcome] = out.get(outcome, 1.0) * value
    return out


def make_hook(state, phase, batting_approach):
    """A weight hook for one ball, or None when the field changes nothing."""
    mult = multipliers(current_key(state, phase), batting_approach) if active(state) else {}
    if not mult:
        return None
    return lambda weights: {k: v * mult.get(k, 1.0) for k, v in weights.items()}


def verdict(runs, wickets, legal_balls):
    """How the field did, from the score alone, so it gives no plan away."""
    if wickets:
        return "it brought a wicket" if wickets == 1 else f"it brought {wickets} wickets"
    if legal_balls and runs <= legal_balls:
        return "kept it tight"
    if legal_balls and runs >= legal_balls * 2:
        return "they found the gaps"
    return ""
