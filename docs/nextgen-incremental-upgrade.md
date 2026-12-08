# Next Generation: incremental audit and reliability / analytics slice

This branch builds on the already deployed-in-code ODI V2 architecture, not a second engine. The prior [ODI V2 source audit](odi-engine-v2.md) records all eight approved references and their revisions. [Existing validation](odi-v2-validation.md) records 10,000 baseline and 10,000 V2 matches; these are prior reports, not a new experiment for this branch. Their full schedules differ; use paired fixtures for comparisons. Balanced batting's low best-response count and high mixed-schedule all-outs remain open calibration questions.

## Coverage
- CrickX / SimCricketX: existing ODI V2, pressure, ball-age, fatigue and tactics; no new delivery modifiers here.
- CricAtlas: existing reference builder, data snapshots and historical optional profiles; no additional importer here.
- CRIC-LAB: existing ODI captaincy and forecasts; no new rollout policy here.
- Apache ECharts: existing local ODI chart bundle and graphs retained.
- Bouncer / Cricket Intelligence Lab: new descriptive, competition-relative performance metrics in the existing Tournament Analytics view. Not a reproduction of their fitted models, nor an Elo rating or a causal opposition/venue adjustment.
- Hypothesis: extend existing ODI stateful tests with generated standings, extras and player-metric invariants. Auction, wallet, concurrency and recovery expansion remains pending.

## New indicators
For each format within the authorized and filtered competition query, count only observations with the numerator and denominator both recorded. Exclude the subject's own aggregate from peer totals. Require 30 batting or 24 bowling balls and at least 120 peer balls. The score is a signed per-100-ball residual, shrunk toward zero using a 60-ball prior. Runs scored, runs saved and wickets added are separate. Missing values are null, not zero; these indicators are not permanent skill ratings. Team, stage, date and participation filters change the population. Existing card/side separation and authorization stay intact. The UI displays the sample balls. No match outcomes, permanent ratings, player attributes, ownership, or saved-match schemas change. Existing COMPETITION_UNIVERSE_ANALYTICS authorization and feature flag cover the new display. Rollback: revert this branch or disable the existing analytics feature.

## Reproduce
```sh
python -m pip install -r requirements.txt -r requirements-odi-dev.txt pytest
python -m pytest -q tests/test_competition_player_intelligence.py tests/test_nextgen_properties.py tests/test_competition_universe.py tests/test_variable_delivery_extras.py tests/test_odi_engine_v2.py
```

No new 10,000-match simulation is claimed; delivery probabilities are unchanged. Before changing the engine, validate the remaining tactical balance and collapse issues against development data and a fresh independent holdout. Full player career skill trajectories, context-adjusted opponent/venue models, historical data expansion, advanced mechanics, further charting and complete system-wide state machines are outside this first slice.
