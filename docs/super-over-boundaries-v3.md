# Super Over V3 — 60% boundary intent

The user requested a combined four/six rate of 60%. This implementation
interprets it as a normalized per-delivery reference target for a well-matched
attacking shot on an Even pitch with equal ratings and contained execution,
not a forced per-over quota or measured average across all shot choices.

- V3 inherits V2's rating/pitch/shot/duel layers, half settling penalty,
  length predictability and shot-aware commentary.
- A suitable Drive/Pull/Loft/Slog (fit >= .75) on Even at parity with contained
  execution aims at 60%; only available donor mass can be transferred.
  Cut/Sweep target 55%, Flick 50%, Defend receives no boost.
- Surface target shifts: Dusty -10, Green -9, Dry -8, Bouncy -4, Even 0,
  Hard +4, Flat +6, Dead +8 percentage points.
- Existing execution state: beaten -14, contained 0, punished +8, scrappy -7.
  Rating gap contributes .45 points per rating point (clamped +/-10).
  Free hit +5; conditional target bounded 30–80%. No hard floor or cap on
  existing boundary probability: if it already exceeds target, unchanged.
- Fit scales the requested increase from zero at <= -.75 to full at >= .75.
  Wrong shot or unknown inputs receive no increase.
- Transfer only from dots (max 85% of current mass), singles (78%) and
  doubles (65%), proportionally to their available mass. Wickets, triples,
  wides, no-balls, leg byes unchanged exactly. No RNG or second normalization.
  New four/six mass split by stroke and rating; preexisting weight untouched.
  No-ball play still uses the shared existing rule and may yield a boundary.
- Archive postV2, boundaryBoost (reference, target, fit factor, actual
  transfer and split, donor amounts, before/after) and final post weights.
- Every newly started interactive Super Over, including unranked and league
  shortcuts, and shared auto-resolver uses V3. V1/V2 and unversioned
  interactive snapshots stay pinned. Manual controls, rules, stats/rewards
  and ordinary innings untouched. Official Live Events' separate seeded
  approach-only resolver is outside this PR, as in previous V2 migration.

## Validation
pytest tests/test_super_over_boundaries_v3.py tests/test_super_over_balance_v2.py
tests/test_super_over_tactics.py tests/test_super_over_all_modes.py
tests/test_manual_super_over_calibration.py
Run python -m tools.calibrate_manual_super_overs --n 100 --live-config
for six arms (no tactical model, V1, settling candidates, V2, V3), per pitch,
rating, bowling style and plan. Measure observed combined boundary rate
separately for batting first and target-censored chase; legal-ball boundary
rate excludes wides/no-balls. Compare wicketless low scoring and two-wicket
collapses, not just average. The 60% reference is a game design prior,
not a claimed validated aggregate. Full suite and calibration before deploy.

## Drama extension (so-tactics-v3-drama)
The current model adds committed-momentum rotation and factual clutch
presentation without changing the V3 boundary, wicket or extra weights
for an identical ball state. See docs/super-over-drama.md.
