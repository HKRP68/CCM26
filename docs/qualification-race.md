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
