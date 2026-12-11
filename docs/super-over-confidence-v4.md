# Super Over V4 — match-local form, rhythm and confidence

New default so-tactics-v4 inherits V3 + Drama, including conditional 60% boundary
reference and manual captain choices. Existing snapshots remain pinned.

- Actual regulation scorecard stats for each side/role, scoped by roster ID.
  /sim uses its own adapted player object IDs only to extract stats, then
  roster ID (or unique name within team if unavailable). DNB/DNBowl or missing
  evidence = 60 neutral. Standalone starts neutral.
- Batting: runs, strike rate versus actual innings rate, boundary contribution,
  short dismissal penalty. Bowling: economy versus actual innings rate,
  credited wickets, recorded dots and latest spell wickets when available.
  Evidence shrinks by balls/(balls+8). Bounded 20–100.
- Positive batting confidence reduces V2 half settling penalty, down to zero
  at 100; struggling batters can have up to .75 of original settling penalty.
  Read and execute odds move up to 12 percentage points from individual form.
  Recorded same-match matchup with >=6 legal balls can add up to 3 points to
  read odds, shrunk by sample size. No inference from missing matchup logs.
  Permanent card ratings and rating-gap modifiers remain unchanged; no
  direct forced boundary/wicket. Original two duel RNG draws retained.
- Rebuild effective confidence from committed deliveries, capped live delta
  +/-12, regulation decay .85 per replay, event decay .8 per replay.
  Per-role identity and team separation. No permanent database writes.
- Nominations show match score/spell and confidence; active card shows both
  striker and bowler confidence. Tactical evidence stores effective profiles,
  read/execute shifts, matchup and settling scale.
- All shared interactive/automatic Super Over paths use V4. Auto nomination
  policy unchanged; the chosen players use actual form. Missing records are
  neutral. Official Live Events' separate seeded approach engine excluded.
  No rule, reward, stats or normal-innings behavior change.

Test: pytest tests/test_super_over_confidence.py tests/test_super_over_all_modes.py
tests/test_super_over_tactics.py tests/test_manual_super_over_calibration.py.
Confidence values are design priors, not empirically calibrated. Full
integration and paired match simulation required before deployment.

Calibration with synthetic, explicitly labeled regulation performance inputs:
`python -m tools.calibrate_manual_super_overs --pitch Even --n 100 --form neutral hot-bat hot-bowl both-hot cold-bat cold-bowl`.
Only the V4 arms vary the confidence inputs; other models are controls.
The first nominated batter and selected bowler carry the synthetic form;
other batters begin neutral. Compare first-ball scoring/wickets as well as
full innings distributions. These fixtures are synthetic, not historical
evidence. Death-over economy by phase and quality-of-opposition-adjusted
form are not derived when the necessary telemetry is absent. No fabricated
recent-ball sequence or historical matchup is inferred.
