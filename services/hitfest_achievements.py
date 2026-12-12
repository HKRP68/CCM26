"""HitFest 2.0 — achievements & career titles (Topic 30).

Pure, DB-free. A declarative registry of permanent cosmetic achievements, each
with a predicate over a context the service builds from committed career
evidence (the fact table) plus a few derived signals (win streak, rival
dominance, weekly titles, prediction record). ``evaluate(context)`` returns the
keys whose evidence is met — the service inserts any newly-met ones exactly once
(unique ``(manager_id, key)``).

Titles are purely cosmetic: they are equippable and shown on the career profile
and records, and grant **no gameplay advantage**. Nothing here is fabricated —
an achievement unlocks only when the committed evidence supports it, so an
achievement that depends on a system not yet populated (weekly championships,
predictions) simply stays locked until that evidence exists.
"""

# Milestone thresholds (named so they are tunable and auditable).
POWER_HITTER_SIXES = 100
SIX_MACHINE_SIXES = 500
BOUNDARY_EMPEROR_BOUNDARIES = 1000
GOAT_WINS = 100
ICE_COLD_FINAL_BALL_WINS = 10
UNSTOPPABLE_STREAK = 5
VETERAN_BATTLES = 500
PODIUM_KING_PODIUMS = 100
NINE_MACHINE_NINES = 50
RIVAL_SLAYER_ABOVE = 10
SEASONAL_WEEKLY_TITLES = 4
MASTER_PREDICTOR_MIN = 20
MASTER_PREDICTOR_ACCURACY = 70.0
CROWD_FAVOURITE_VOTES = 50


def _g(ctx, key):
    return ctx.get(key, 0) or 0


# Each entry: key → (label, title, description, predicate).
# ``title`` is the equippable cosmetic name; ``label`` is the unlock headline.
ACHIEVEMENTS = {
    # ── Firsts (entry milestones) ──────────────────────────────────────────
    "first_battle":  ("🎬 First Battle", "Debutant",
                      "Play your first HitFest battle.",
                      lambda c: _g(c, "played") >= 1),
    "first_victory": ("🏅 First Victory", "First Blood",
                      "Win a HitFest battle outright.",
                      lambda c: _g(c, "wins") >= 1),
    "first_six":     ("💥 First Six", "Big Hitter",
                      "Clear the rope for the first time.",
                      lambda c: _g(c, "sixes") >= 1),
    "first_30over":  ("📈 First 30+ Over", "Accelerator",
                      "Score 30 or more in a single over.",
                      lambda c: _g(c, "over30") >= 1),
    # ── Power hitting ──────────────────────────────────────────────────────
    "power_hitter":  ("💪 Power Hitter", "Power Hitter",
                      f"Hit {POWER_HITTER_SIXES} career sixes.",
                      lambda c: _g(c, "sixes") >= POWER_HITTER_SIXES),
    "six_machine":   ("🚀 Six Machine", "Six Machine",
                      f"Hit {SIX_MACHINE_SIXES} career sixes.",
                      lambda c: _g(c, "sixes") >= SIX_MACHINE_SIXES),
    "boundary_emperor": ("👑 Boundary Emperor", "Boundary Emperor",
                      f"Hit {BOUNDARY_EMPEROR_BOUNDARIES} career boundaries.",
                      lambda c: _g(c, "boundaries") >= BOUNDARY_EMPEROR_BOUNDARIES),
    "nine_machine":  ("9️⃣ Nine Machine", "Nine Machine",
                      f"Hit {NINE_MACHINE_NINES} career nines (Street).",
                      lambda c: _g(c, "nines") >= NINE_MACHINE_NINES),
    # ── Single-over feats ──────────────────────────────────────────────────
    "perfect_36":    ("🎯 Perfect 36", "Perfect 36",
                      "Score a 36-run over.",
                      lambda c: _g(c, "over36") >= 1),
    "total_destruction": ("☄️ Total Destruction", "Total Destruction",
                      "Hit six sixes in a single over.",
                      lambda c: _g(c, "six_sixes_overs") >= 1),
    # ── Competitive ────────────────────────────────────────────────────────
    "hitfest_goat":  ("🐐 HitFest GOAT", "HitFest GOAT",
                      f"Win {GOAT_WINS} HitFest battles.",
                      lambda c: _g(c, "wins") >= GOAT_WINS),
    "ice_cold":      ("🧊 Ice Cold", "Ice Cold",
                      f"Win {ICE_COLD_FINAL_BALL_WINS} battles sealed on the final ball.",
                      lambda c: _g(c, "final_ball_wins") >= ICE_COLD_FINAL_BALL_WINS),
    "unstoppable":   ("🔥 Unstoppable", "Unstoppable",
                      f"Win {UNSTOPPABLE_STREAK} battles in a row.",
                      lambda c: _g(c, "win_streak") >= UNSTOPPABLE_STREAK),
    "veteran":       ("🎖 Veteran", "Veteran",
                      f"Play {VETERAN_BATTLES} HitFest battles.",
                      lambda c: _g(c, "played") >= VETERAN_BATTLES),
    "podium_king":   ("🏆 Podium King", "Podium King",
                      f"Finish on the podium {PODIUM_KING_PODIUMS} times.",
                      lambda c: _g(c, "podiums") >= PODIUM_KING_PODIUMS),
    "rival_slayer":  ("⚔️ Rival Slayer", "Rival Slayer",
                      f"Finish above one rival in {RIVAL_SLAYER_ABOVE} shared battles.",
                      lambda c: _g(c, "rival_above_max") >= RIVAL_SLAYER_ABOVE),
    # ── Championships (from Topic 32) ──────────────────────────────────────
    "weekly_champion": ("📅 Weekly Champion", "Weekly Champion",
                      "Win a weekly championship.",
                      lambda c: _g(c, "weekly_titles") >= 1),
    "seasonal_champion": ("🌟 Seasonal Champion", "Seasonal Champion",
                      f"Win {SEASONAL_WEEKLY_TITLES} weekly championships.",
                      lambda c: _g(c, "weekly_titles") >= SEASONAL_WEEKLY_TITLES),
    # ── Prediction (from Topic 33) ─────────────────────────────────────────
    "master_predictor": ("🔮 Master Predictor", "Master Predictor",
                      f"{MASTER_PREDICTOR_ACCURACY:.0f}%+ accuracy over "
                      f"{MASTER_PREDICTOR_MIN}+ predictions.",
                      lambda c: (_g(c, "predict_eligible") >= MASTER_PREDICTOR_MIN
                                 and _g(c, "predict_accuracy") >= MASTER_PREDICTOR_ACCURACY)),
    "crowd_favourite": ("🎉 Crowd Favourite", "Crowd Favourite",
                      f"Be the crowd's pick {CROWD_FAVOURITE_VOTES} times.",
                      lambda c: _g(c, "crowd_votes") >= CROWD_FAVOURITE_VOTES),
}

# Stable display order (entry → elite), used by the titles screen.
ORDER = [
    "first_battle", "first_six", "first_victory", "first_30over",
    "perfect_36", "total_destruction",
    "power_hitter", "boundary_emperor", "nine_machine", "six_machine",
    "unstoppable", "ice_cold", "rival_slayer", "podium_king", "veteran",
    "hitfest_goat", "weekly_champion", "seasonal_champion",
    "master_predictor", "crowd_favourite",
]


def label(key):
    row = ACHIEVEMENTS.get(key)
    return row[0] if row else key


def title(key):
    row = ACHIEVEMENTS.get(key)
    return row[1] if row else key


def description(key):
    row = ACHIEVEMENTS.get(key)
    return row[2] if row else ""


def evaluate(context):
    """Keys whose achievement evidence is met by ``context`` (a dict of career
    aggregates + derived signals). Pure and deterministic."""
    met = set()
    for key, (_label, _title, _desc, fn) in ACHIEVEMENTS.items():
        try:
            if fn(context or {}):
                met.add(key)
        except Exception:
            continue
    return met
