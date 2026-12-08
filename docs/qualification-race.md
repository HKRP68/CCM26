# CMU Qualification Race

Open /ctqual or /ctqual <team name/code> in Telegram, or tap Qualification Race under /cttable. In the Mini App, use Tournament > Qualification Race and expand a team. Telegram buttons belong to the requester; refresh edits the same message. The overview uses a compact native Rich Text table. The selected team's cutoff status and NRR note remain visible above expandable standings, verified AND/OR paths, own results, rival results and remaining fixtures. Team and navigation buttons stay in the external inline keyboard. Older Telegram servers receive a single compact HTML fallback. The full What If calculator is in the Mini App.

## Demonstration (synthetic data, not official Season 6 results)

Assume top two advance and four teams stand at Leader 10, Trichy 6, Rajasthan 6, Gujarat 4. Trichy v Gujarat and Rajasthan v Leader remain. If Trichy wins AND Rajasthan loses, Trichy qualifies on points. If Rajasthan wins, both can finish on eight points, and the tiebreak is unresolved without scorecards.

For the conditional calculator test, both Trichy and Rajasthan have 480 eligible balls for and against. Trichy has 600 runs for and against; Rajasthan has 610 for and 600 against. With Rajasthan beating Leader 160–140 in 120 balls per innings, Rajasthan's aggregate NRR is +0.300. Assuming the configured NRR-first tiebreak and Rajasthan ahead if all preceding tiebreaks are equal:
- Trichy scores 180 in 120 balls: hold Gujarat to 149 or fewer in 120 balls.
- Gujarat scores 180 in 120 balls: chase 181 by legal ball 98 (16.2 overs), assuming no winning-score overshoot.

These are conditional synthetic targets, not a guarantee under different rival results, innings lengths or tiebreak rules.

For a live example, Rajasthan is 140/3 after 18 overs chasing 141. A wide advances its score to 141/3 with the same legal ball count. Until the official result posts, the race remains a live projection. After the result posts, Rajasthan has eight points and the remaining-branch calculation no longer includes that completed fixture.

## Boundaries

The proof solver uses joint fixture branches for up to seven outstanding fixtures and safe rank bounds for larger schedules. Unresolved NRR ties are not decided by rounded numbers. Complex group/wildcard qualification and non-points-first ranking policies fall back to uncertainty. Future unconfirmed stages are not forecast exactly. Scorecard What If supports ordinary equal-quota limited-overs matches and explicit Super Over winners; shortened/DLS cases, unusual winning-score overshoots and unsupported formats are not certified. Live readings use the existing five-second UI refresh, not per-delivery push. Official results and ranking rules are unchanged.

## Verification

Run from the repository root:

    python -m pytest --asyncio-mode=auto tests/test_qualification_race.py
    node --check static/js/qualification-race.js

Regression tests include the existing 15-team Studio preset, official standings parity, result correction and carry-over, fixture coupling, ambiguous names, callback ownership, live extras and conditional NRR calculations. They were authored but could not be executed in the implementation environment because GitHub cloning was unavailable. No deployment or production verification has been performed.


## Forecast-first qualification race

The default Telegram overview now shows official points, an estimated chance,
a forecast status and the latest reconstructed result's change in percentage
points. It keeps the exact mathematical solver and verified paths in a
collapsed section rather than leading with a broad 1–15 range.

| Command | View |
| --- | --- |
| /ctqual | All teams, projected cutoff, chance and trend |
| /ctqual TRC | Team forecast, target wins, rival swings and remaining fixtures |
| /ctqual TRC 2wins | Exactly two additional wins |
| /ctqual TRC vs RAJ | Each remaining direct meeting, conditional on its outcome |
| /ctqual live | Live scoreboard and conditional result impacts for the five most affected teams per fixture |
| /ctqual cutoff | Median and middle 80% of last qualifying points |
| /ctqual trends | Reconstructed before/after most recently completed fixture |
| /ctqual strength | Optional stage win/loss model |
| /ctqual TRC strength | Strength model for one team; append strength to other forms |

The requester-owned inline keyboard has Live, Cutoff, Trends and a model switch.
Native details are static expandable text, not callbacks. Older Telegram
servers receive a compact HTML twin. The authenticated Mini App uses the same
forecast read model, and retains exact scorecard What If and NRR target tools.

### Assumptions and limitations

- 30,000 seeded joint fixture simulations, respecting official starting points,
  fixture schedule, configured points awards and current-stage cutoffs.
  Future stage standings are not fabricated. A stage's existing carry-over
  points are already part of its official starting table.
- Neutral: equal chance for either winner in a decisive result. Strength:
  stage wins/losses with a five-win/five-loss prior, converted into opposing
  odds; this is not calibrated to ratings or actual match strength.
  Tie/no-result frequencies are estimated from current stage counts with 20
  prior decisive results. Rare outcome cases are withheld below 100 samples.
- Equal-point cutoff ties remain unresolved: the forecast shows equal-share
  estimates and the pessimistic/optimistic allocation interval. It does not
  pretend to predict NRR or use current NRR as a future scorecard. No validated
  scoring-margin calibration was available. Exact official tiebreakers still
  apply to completed/published standings and entered scorecards.
- Exact win-count tails are sampled conditional on that number of own wins
  using suffix probabilities and up to 5,000 supplemental samples. Both sides
  of each changed fixture receive the matching award. The suggested target is
  the first win count whose sampled pessimistic qualification rate is at
  least 80%; it is not a guarantee. A separate verified must-win statement
  appears only when all non-win branches are mathematically eliminated.
- Forecast statuses are estimates, not mathematical conclusions. Only
  Qualified and Eliminated come from the official table, published seeds or
  the existing proof solver. A rounded forecast of zero or 100% is not proof.
- Trends reconstruct the most recent completed fixture using its recorded
  completion timestamp and current points adjustments. They do not reconstruct
  historic adjustments, corrections or previous forecasts from a persisted
  history. Missing/ambiguous completion timestamps suppress the trend.
- Live impact is conditional on final fixture outcome; live runs, wickets and
  legal balls refresh independently. This is not a ball-by-ball chase win
  predictor. Predictions are read-only and never enter gameplay or standings.
- The interactive forecast is capped at 32 teams / 400 remaining fixtures.
  Unsupported ranking/cutoff rules and unavailable NumPy fall back to the
  existing mathematical view. Bounded process-local caches avoid repeating
  the same simulation for each polling request; no persistence or new DB
  writes. New official results and corrections invalidate the summary cache.

