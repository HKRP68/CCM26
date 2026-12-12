"""HitFest 2.0 Arcade V4 preset (Topic 11).

A single, named definition of the HitFest "Arcade" delivery preset built on the
**reusable** Super Over V4 probability components — V3 boundary boosting, V4
confidence, tactical shot effectiveness, delivery/length matching, pitch
modifiers, execution quality, free-hit handling, momentum/pressure, real
batting/bowling traits and shot-aware commentary — all reached through
``services.probability_engine.calculate_outcome`` with these flags. HitFest keeps
its own pure resolver (``services.hitfest_ball.resolve``) and **never** calls the
official Super Over match handlers, so no official match record is ever written.

The preset is deliberately data, not behaviour: ``hitfest_ball`` reads these
constants when it calls the shared engine, so the arcade tuning lives in one
place and the calibration test can import and measure it.

Conditional reference (an *attacking* shot, favourable conditions, ≈equal
effective ratings) — a **design target, not a guaranteed per-ball rate**:

    | Outcome | Reference |
    |---------|-----------|
    | Six     | 40%       |
    | Four    | 30%       |
    | Single  | 10%       |
    | Double  | 6%        |
    | Dot     | 6%        |
    | Wicket  | 5%        |
    | Wide    | 2%        |
    | No Ball | 1%        |

Combined reference **boundary probability = 70%** (Six + Four).

Denominator — measured BOTH ways by the calibration harness, because they differ
once extras are in play:

  * ``per_delivery``  — boundaries ÷ every sampled delivery (extras included).
  * ``per_legal_ball`` — boundaries ÷ legal balls only (wides/no-balls excluded).

The 70% target describes the *per-legal-ball* conditional rate for a suitable
attacking shot; the per-delivery rate is naturally a little lower because wides
and no-balls are non-scoring-off-the-bat deliveries that still consume a sample.
No outcome is ever forced: the engine samples a normalised distribution with no
negative weights, no scripted winner and no guaranteed six.
"""

# The boundary anchor handed to the V3 boundary layer (vs the tournament default
# of 60.0). Higher ⇒ a suitable attacking shot in favourable conditions is
# boosted toward the ~70% combined-boundary reference.
BOUNDARY_REFERENCE = 70.0

# The shared-engine flags that define the Arcade preset. HitFest passes exactly
# these (plus the per-ball match context) to calculate_outcome.
TACTICAL_MODEL = "so-tactics-v4"
SUPER_OVER = True

# The conditional reference distribution (percentages) — documentation + the
# neighbourhood the calibration test checks. NOT applied as a hard override.
REFERENCE_DISTRIBUTION = {
    "6": 40.0, "4": 30.0, "1": 10.0, "2": 6.0,
    "dot": 6.0, "W": 5.0, "wide": 2.0, "noball": 1.0,
}
REFERENCE_BOUNDARY_PCT = REFERENCE_DISTRIBUTION["6"] + REFERENCE_DISTRIBUTION["4"]  # 70.0

# Favourable arcade conditions used by the calibration harness (a flat deck and a
# clearly attacking stroke) — the condition under which the 70% reference holds.
FAVOURABLE_PITCH = "Flat"
ATTACKING_SHOTS = ("Loft", "Slog", "Pull", "Drive")


# Run-only arcade shares — the reference table with the wicket/wide/no-ball mass
# removed and renormalised over the scoring outcomes. Used to lift boundaries for
# a *suitable attacking shot in favourable conditions* toward the 70% combined
# reference, by MIXING with the engine's own run distribution (see
# ``hitfest_ball``). It reshapes only which run a scoring ball is — it never
# creates or removes a wicket or an extra, never forces a six, and keeps every
# scoring outcome possible (a valid normalised distribution).
RUN_TARGET = {"dot": 6.0, "1": 10.0, "2": 6.0, "3": 1.0, "4": 30.0, "6": 40.0}

# How strongly a suitable attacking shot pulls the run distribution toward the
# arcade target (0 = pure engine, 1 = pure arcade target). A wrong or defensive
# shot uses 0.0 — full engine risk, Topic 12. Tuned so the conditional
# per-legal-ball boundary rate lands near the 70% reference.
ALPHA = 0.65

# Shots that count as an attacking stroke eligible for the arcade lift.
ATTACKING = ("Drive", "Cut", "Pull", "Flick", "Sweep", "Loft", "Slog")


def flags():
    """The engine flags for the Arcade preset, as a kwargs dict for
    ``calculate_outcome`` (boundary reference + V4 tactical model)."""
    return dict(super_over=SUPER_OVER, tactical_super_over=TACTICAL_MODEL,
                boundary_reference=BOUNDARY_REFERENCE)
