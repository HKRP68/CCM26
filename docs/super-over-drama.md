# Super Over Drama Engine V1

Default new shared-engine model: so-tactics-v3-drama. Old V1, V2, V3 and
unversioned snapshots remain pinned. Regular T20 Drama Engine, scenario
settings, normal match scoring and tie rules untouched.

## Actual cricket
- State: opening, middle, last wicket, final two legal balls, final ball,
  complete. The presentation shows exact win/tie equation and free hits.
- Momentum: two consecutive legal boundaries from the same striker = batting
  flow; two consecutive legal quiet deliveries (dot/wicket) = bowling
  control. No inheritance of hot hand after a wicket/strike change.
- Bounded rotation shift on suitable scoring strokes after real batting
  momentum or good late execution; poor fit plus beaten execution may
  shift singles to dots. Cap total shift at 2 percentage points, additionally
  limited by donor mass. First and second innings use the same rule.
- Every 4, 6, W, 3, wide, no-ball and leg-bye sampling weight is preserved
  exactly relative to V3 for an identical state. V3's 60% conditional
  reference boundary intent remains unchanged.
- The chase equation is display-only for this layer. Existing shared
  chase-pressure mechanics are unchanged. No target score, preferred team,
  forced tie, last-ball balancing, injected incident, hidden outcome or
  extra random draw. A six-ball finish is not guaranteed.
- Post-delivery headlines based on committed records only: consecutive
  boundaries, breakthrough boundary, wicket, no ball, wide, tie, win.
- Shared manual and automatic paths record context, momentum, shift reason
  and before/after weights (postV3 and post). Manual captains retain choices.
  Existing explicit admin planned results remain separate legacy controls.
- Official Live Events use a different published seeded Approach engine
  and are excluded, as in V3.

## Validation
pytest tests/test_super_over_drama.py tests/test_super_over_boundaries_v3.py
tests/test_super_over_balance_v2.py tests/test_super_over_all_modes.py
tests/test_manual_super_over_calibration.py
Seven-arm calibration now compares the plain V3 model against V3 + drama.
Measure setting and chasing separately. The drama shifts are design priors,
not statistically validated; do not claim a higher close-finish rate.
