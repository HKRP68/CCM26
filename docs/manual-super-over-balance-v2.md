# Super Over V2 — match #25192 follow-up

Seven deliveries in #25192 carried so-tactics-v1 evidence. Six yorkers
against ATK (five risky strokes); 3/1 vs LNW 4/0. Previous exact-delivery
spam logic increased wicket weight and could be bypassed by alternating
variation. It also rewarded the bowler for predictability.

## Original V2 changes (scope expanded below)
- V2 fixed at start. V1 and unversioned snapshots remain on original paths.
- Pattern reads committed innings log; length families count across pace
  variation changes, spin counts named delivery, unknown Surprise neutral.
  Third consecutive / fourth of last six starts a bounded benefit. Reduce
  ordinary dot mass by up to 18% and wicket mass by up to 10% relative, move
  to singles/doubles. Mixed fit gets 65% benefit, poor fit 25%, defence zero.
  No boundary boost, no extra mass change, free-hit wicket mass untouched.
  Disable original exact-delivery spam multiplier only for V2.
- Original execution state draw retained. Non-extra state multipliers blended
  55% toward the original delta (e.g. beaten wicket 2.10 -> 1.605; punished six
  2.35 -> 1.7425). Existing rating gap, tiers, pitch, shots, traits and
  pressure unchanged. Early-batter context half strength, normal set-batter
  confidence unchanged. These are conservative **uncalibrated** candidates;
  no claim score distributions improve until full simulation.
- Deterministic factual shot-aware commentary; no fabricated direction/edge
  on a dot. Keep actual dismissal and extras, dropped catches and misfields.
- Archive final weights after pattern, pre-pattern weights, fit, version,
  execution state, strength and actual shifts. No historical mutation.
- No changes to normal /cipl innings or free-hit laws,
  manual ownership, selection, scoring, drama, rewards or fixture result.

Run pytest tests/test_super_over_balance_v2.py tests/test_super_over_tactics.py
tests/test_manual_super_over_calibration.py and
python -m tools.calibrate_manual_super_overs --n 100 --live-config.
The five-arm offline report isolates V1, V2, no tactical model and previous
settling candidates. Compare batting-first vs chase separately, low wicketless
vs one/two-wicket innings, boundaries, wickets and dot rates. No target score
or forced winner. Tests and calibration required before deployment.

## Expanded scope
All new interactive Super Overs (ranked, unranked, tournament, league shortcuts,
draft, personal roster, any regulation length) pin V2 at start. The shared
automatic resolver also uses V2 with its own legal score-aware selection policy
and per-batter context, not manual automation. Previous V1 and unversioned
interactive snapshots retain their pinned behavior. Official Live Events'
separate over-level Approach engine is not migrated by this patch; no change
to its published seeded competition behavior. Existing tie rules and explicit
admin settings are unchanged.

V3 inherits V2 and is the current default on both shared Super Over paths.
See docs/super-over-boundaries-v3.md for the extra conditional boundary layer.
