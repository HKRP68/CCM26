# Manual tournament Super Over tactical model (so-tactics-v1)

A captain still chooses the existing variation and length (pacers), or delivery
(spinners). The other captain chooses one of the eight registered shots.
Only then does the ball resolve. No automated selection or forced outcome.

## Model design
- Eight registered pitches, all current pace variations/lengths and spin
  variations; both handedness combinations. Spin length and pace line are
  **unknown**, never fabricated. Surprise has neutral fit.
- Length x shot is the primary interaction for pace. Variation modifies
  movement and timing modestly. Spin uses a named-delivery fit plus expected
  conventional turn for off/leg break, orthodox, Chinaman and wrong-way balls.
  A flipper, arm ball and slider are treated as skid risks; top spinner as dip
  and bounce. Conventional cutters have a small handedness-dependent fit. Carrom ball/Teesra/Surprise do not invent a direction.
- Pitch-specific residuals: seam on Green, grip on Dusty/Dry, steep bounce on
  Bouncy, true carry on Hard, little deviation on Flat, limited carry on Dead,
  neutral Even. Existing base pitch, bowler and shot modifiers remain.
- The model does not assert which line was bowled, exact movement, perfect
  execution, field placement, dew or a guaranteed shot. A cut needs room.
  On a bouncer, Pull can be suitable but still risky. Defence reduces wicket
  risk instead of earning boundary boosts.
- Fit is clamped to [-3,3]. For non-defensive strokes the weight multipliers
  range roughly .745–1.255 before in-play mass normalization. Extras are
  identical; on a free hit wicket weight is unchanged too. All existing
  dismissal protections, six-ball/two-wicket rules, pressure, ratings,
  fielding, and delivery repeat penalties remain. No score floor or winner
  steering. Fresh-batter penalty unchanged in actual gameplay.
- Frozen on new eligible manual tournament Super Over kickoff; old snapshots,
  ordinary innings, shortened games, bots, /sim, standalone and planned
  fixtures unchanged. No global setting or migration. The existing
  shot_matchup precision layer is not stacked with this layer.
- Feedback and accepted choices are archived, including pre/post normalized
  sampling weights (including unchanged extras) (not fielding-adjusted realized outcome rates).
  Feedback is after the choice, not a suggested shot or guaranteed result.

## Testing
`python -m pytest tests/test_super_over_tactics.py tests/test_manual_super_over_calibration.py`
`python -m tools.calibrate_manual_super_overs --n 100 --live-config`
The offline callback report compares tactics off/on at both original and
experimental half settling penalty. Current production config is read-only.
Compare by pitch, rating pair, bowling style, shot plan, innings role and
low-score category. No historical shot distribution can be inferred from old
scorecards. Do not tune from four Season 6 matches alone.

Numbers are cricket-informed design priors, not empirically fitted
probabilities. Verify balance and full manual callback tests before merging.
