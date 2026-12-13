"""HitFest 2.0 random battle conditions (Topic 34).

Optional, shared, per-battle conditions that tilt how a round plays — a flat
road, short boundaries, dew, a pace/spin/death-bowling challenge, hittable
lengths, or a brutal over. Everything here is **data**: each condition declares
only *bounded* levers that already exist in the ball path —

  * a ``pitch`` surface from :mod:`engine.pitch_registry` (reuses the bounded
    ``probability_engine.PITCH_MODS`` shifts),
  * an optional ``bowler_bias`` (``pace`` / ``spin`` / ``death``) that steers the
    92+ bowler pick (never below 92 — see ``hitfest_players.pick_bowlers``),
  * an optional ``lengths`` bias (preferred pace lengths) applied when the
    round's shared schedule is prepared, and
  * a bounded ``boundary_reference`` (clamped to ``[BOUNDARY_MIN, BOUNDARY_MAX]``
    around the arcade default of 70) handed to the per-ball resolver.

**Fairness:** the chosen condition is persisted on the battle and the round's
bowling schedule is built once and shared by every manager, so all managers face
the *equivalent* challenge; the condition is never re-rolled once committed.

**Ranked is controlled and versioned:** ``CONDITIONS_VERSION`` stamps the record;
Ranked draws deterministically (seeded by the battle id) from ``RANKED_SAFE`` —
the symmetric subset that **excludes** ``nightmare_over`` and
``full_toss_festival`` (too asymmetric for a rating ladder). Casual supports all
eight (an explicit menu pick, or a seeded random draw).

Pure: no Telegram, no database, no state mutation — safe to unit test.
"""

CONDITIONS_VERSION = 1

# The per-ball boundary reference is clamped to this safe band (the arcade
# default is 70.0). A condition can only nudge boundaries within these bounds, so
# no condition can make a six a certainty or an impossibility.
BOUNDARY_MIN, BOUNDARY_MAX = 60.0, 80.0
BOUNDARY_DEFAULT = 70.0

# Pace lengths that count as a "hard" (difficult-to-score) bowling challenge, and
# the fuller, more hittable lengths. Names match
# ``bowling_service.get_delivery_options(...)['lengths']``.
_HARD_LENGTHS = ("Hit the Deck", "Bouncer", "Yorker", "Hard")
_HITTABLE_LENGTHS = ("Full",)


def _c(label, blurb, *, pitch, boundary_reference, bowler_bias=None,
       lengths=None, length_p=0.0, dew=False, ranked_safe=True):
    return dict(label=label, blurb=blurb, pitch=pitch,
                boundary_reference=boundary_reference, bowler_bias=bowler_bias,
                lengths=tuple(lengths) if lengths else None,
                length_p=float(length_p), dew=bool(dew),
                ranked_safe=bool(ranked_safe))


# key → declaration. Every modifier is bounded; the effect is cosmetic-leaning
# and symmetric across all managers in the battle.
CONDITIONS = {
    "highway":          _c("🛣 Highway", "Flat batting pitch — the ball flies.",
                           pitch="Flat", boundary_reference=72.0),
    "pocket_stadium":   _c("🏟 Pocket Stadium", "Short boundaries — everything carries.",
                           pitch="Hard", boundary_reference=76.0),
    "under_the_lights": _c("💡 Under the Lights", "Dew on the ball — it skids on.",
                           pitch="Flat", boundary_reference=73.0, dew=True),
    "pace_assault":     _c("🔥 Pace Assault", "Elite fast bowlers steam in.",
                           pitch="Green", boundary_reference=67.0, bowler_bias="pace"),
    "spin_attack":      _c("🌀 Spin Attack", "Elite spinners weave a web.",
                           pitch="Dusty", boundary_reference=67.0, bowler_bias="spin"),
    "yorker_challenge": _c("🎯 Yorker Challenge", "Death specialists nail the blockhole.",
                           pitch="Hard", boundary_reference=66.0, bowler_bias="death",
                           lengths=("Yorker",), length_p=0.6),
    # Excluded from Ranked (asymmetric — too batting-friendly).
    "full_toss_festival": _c("🎉 Full Toss Festival", "Hittable lengths served up.",
                           pitch="Flat", boundary_reference=78.0,
                           lengths=_HITTABLE_LENGTHS, length_p=0.6, ranked_safe=False),
    # Excluded from Ranked (asymmetric — too bowling-friendly).
    "nightmare_over":   _c("😱 Nightmare Over", "A brutal, unrelenting bowling challenge.",
                           pitch="Green", boundary_reference=62.0, bowler_bias="pace",
                           lengths=_HARD_LENGTHS, length_p=0.6, ranked_safe=False),
}

# Menu / display order.
ORDER = ("highway", "pocket_stadium", "under_the_lights", "pace_assault",
         "spin_attack", "yorker_challenge", "full_toss_festival", "nightmare_over")

# The controlled, versioned subset Ranked draws from (symmetric conditions only).
RANKED_SAFE = tuple(k for k in ORDER if CONDITIONS[k]["ranked_safe"])


def get(key):
    """The condition declaration for ``key``, or ``None``."""
    return CONDITIONS.get(key)


def is_valid(key):
    return key in CONDITIONS


def ranked_safe(key):
    """Whether ``key`` may appear in a Ranked battle."""
    return key in RANKED_SAFE


def label(key):
    d = CONDITIONS.get(key)
    return d["label"] if d else ""


def blurb(key):
    d = CONDITIONS.get(key)
    return d["blurb"] if d else ""


def _clamp_reference(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return BOUNDARY_DEFAULT
    return min(max(v, BOUNDARY_MIN), BOUNDARY_MAX)


def boundary_reference(key):
    """The bounded per-ball boundary reference for ``key`` (arcade default when
    ``key`` is unknown/None)."""
    d = CONDITIONS.get(key)
    return _clamp_reference(d["boundary_reference"]) if d else BOUNDARY_DEFAULT


def effects(key):
    """The bounded modifier bundle for ``key`` (an empty-effect bundle when
    ``key`` is unknown/None, so standard play is unaffected)."""
    d = CONDITIONS.get(key)
    if not d:
        return dict(pitch=None, bowler_bias=None, lengths=None, length_p=0.0,
                    dew=False, boundary_reference=BOUNDARY_DEFAULT)
    return dict(pitch=d["pitch"], bowler_bias=d["bowler_bias"],
                lengths=d["lengths"], length_p=d["length_p"], dew=d["dew"],
                boundary_reference=_clamp_reference(d["boundary_reference"]))


def choose(chosen, *, ranked, seed):
    """Resolve the condition for a battle.

    * **Ranked** is *controlled*: a deterministic, reproducible draw from
      ``RANKED_SAFE`` seeded by the battle id — a hand-picked menu value is
      ignored, so no one can select a favourable ranked condition.
    * **Casual** honours an explicit valid menu pick; ``None``/``"random"`` draws
      randomly over all eight, seeded by the battle id (deterministic for
      recovery/re-render).
    """
    import random
    rng = random.Random(f"hitfest:cond:{seed}")
    if ranked:
        return rng.choice(sorted(RANKED_SAFE))
    if chosen and chosen in CONDITIONS and chosen != "random":
        return chosen
    return rng.choice(sorted(CONDITIONS))


def menu():
    """``(key, label, blurb)`` for every condition, in display order — for the
    Casual condition picker."""
    return [(k, CONDITIONS[k]["label"], CONDITIONS[k]["blurb"]) for k in ORDER]
