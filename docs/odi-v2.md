# ODI Realism Engine V2

V2 is opt-in. Set `CMU_ODI_ENGINE_V2=1` to try it in staging. It applies to newly created ODI Approach matches and `/sim` ODIs, including custom 21–50-over games, tournaments, and newly published Live Event configurations. Set the flag back to `0` to route new games to V1. `CMU_ODI_APPROACH_ENABLED` still controls access to the interactive ODI format.

## Delivery model

The reference contains observed physical-delivery counts. Its hierarchy starts with an ODI population prior, then conditions on the five-over window, innings, wickets down, and the required rate when chasing. The ten windows map to fractions of the legal-ball allocation for a reduced game. Actual elapsed overs determine the ball's age. V2 uses two balls for the first 34 overs, then uses a ball aged from the end of over 34. Games scheduled for 25 overs or less start with one ball. The choice of end at over 34 has no separate captain input. [ICC men's ODI playing conditions](https://images.icc-cricket.com/image/upload/prd/bxkzkcyvfn6tvi70zh0w.pdf)

The contextual adjustment owns rating differences, batter settling, partnership chemistry and time together, recent dots and wickets, opposition pressure, style and handedness, conditions, spell recovery, and fatigue. The conditions adapter uses the existing Conditions Engine and centres new-ball effects against the reference era. Different ground, pitch, and weather inputs modify scoring opportunities and dismissal risk. The batting and bowling approaches then add their own trade-offs. The evaluator bounds both stages and normalizes once. Career milestones result from the sampled deliveries.

The sampler selects a primary event, then uses observed conditional extras, running and dismissal variants where available. The existing Approach scorekeeper applies the outcome and updates the innings. Both interactive and instant V2 games share this path, including free hits, scorecard attribution, legal-ball counts, bowler allocation, and rain target revisions. V2 permits a rain-reduced allocation of 20 overs and retains the original scheduled length. Live Event and tournament metadata can shape tactics but cannot schedule results. The engine has no score floors, finish steering, or post-sample drama override.

Captaincy prices wicket preservation against scoring pace, considers matchups and the depth of the remaining lineup, and preserves legal bowling capacity for future overs. Difficulty changes the length of the continuation estimate and the spread of choices. The advisory predictor is separate. Its exported XGBoost trees run at display checkpoints using Python's standard library. The resource forecast covers custom lengths, early innings, terminal states, and the closing overs where extrapolation would be unreliable. It uses the same feature definitions without requiring XGBoost in production.

## Data and reproduction

The initial artifact uses a mirror of the Cricsheet men's ODI archive which reaches June 2025. It contains 795 eligible training matches from 2016–2024 and 50 available validation matches from 2025. A December 3 CricStats export supplied the 2026 test cohort and a fuller 2025 development comparison. The adapter read only Cricsheet-derived records, reconciled each innings, and retained three innings that ended at nine wickets because a batter was verified unavailable. The manifest contains the archive hash, exclusions, dates, and split fingerprints. The 2019 and 2023 World Cup results informed the audit. The 2023 World Cup is part of development data for V2. [Source mirror](https://github.com/DewduSendanayake/ODI-Cricket-Analytics/blob/main/odis_male_json.zip) · [Cricsheet data definitions](https://cricsheet.org/format/json/) · [Data licence](../data/simulation_reference/odi_modern_1/CRICSHEET-LICENSE.txt) · [CricStats export](https://github.com/patilamay/cricstats/releases/tag/data)

Acquire the official `odis_male_json.zip` and record where it came from. For a new release, use a new version and retain the prior artifacts for saved games. The `--test` run opens the independent split after the delivery and forecast artifacts have been frozen.

```sh
python -m tools.odi_v2_reference \
  --zip "$ODI_CRICSHEET_ZIP" --source https://cricsheet.org/downloads/odis_male_json.zip \
  --out /tmp/odi-training --evaluation-dir /tmp/odi-evaluation

python -m tools.evaluate_odi_forecasts \
  --train /tmp/odi-evaluation/train.json --validation /tmp/odi-evaluation/validation.json \
  --xgboost --mc-trials 64 --out /tmp/odi-forecast-comparison.json

python -m tools.benchmark_odi_v2 --version 1 --n 10020 \
  --samples /tmp/odi-v1.jsonl --report /tmp/odi-v1.json
python -m tools.benchmark_odi_v2 --version 2 --n 10020 \
  --samples /tmp/odi-v2.jsonl --report /tmp/odi-v2.json

python -m tools.odi_v2_reference --test \
  --zip "$ODI_CRICSHEET_ZIP" --source https://cricsheet.org/downloads/odis_male_json.zip \
  --out data/simulation_reference/odi_modern_1 --evaluation-dir /tmp/odi-evaluation

python -m tools.report_odi_v2 \
  --before /tmp/odi-v1.json --after /tmp/odi-v2.json \
  --before-samples /tmp/odi-v1.jsonl --after-samples /tmp/odi-v2.jsonl \
  --development /tmp/odi-evaluation/validation.json --test /tmp/odi-evaluation/test.json \
  --test-forecast /tmp/odi-test-forecast.json --captain-audit /tmp/odi-captain-audit.json \
  --out /tmp/odi-release-report.json
```

Generate the captain audit with `python -m tools.odi_v2_audit captain --n 240 --out /tmp/odi-captain-audit.json`. For short formats, use `tools.odi_v2_audit short-formats` in each checkout and compare the signatures with the V2 flag enabled on the candidate.

To reproduce the alternate test intake, install DuckDB in an analysis environment and run the verified completion adapter. Then run the forecast evaluator with `--validation /tmp/odi-evaluation/test.json`. The December export can change in place, so verify its checksum against the release report.

```sh
python -m tools.odi_v2_cricstats \
  --archive "$ODI_CRICSTATS_ZIP" --reference data/simulation_reference/odi_modern_1/reference.json \
  --completions data/simulation_reference/odi_modern_1/holdout_completion.json \
  --split test --out /tmp/odi-evaluation/test.json
```

Install `xgboost-cpu==3.2.0` and NumPy in an offline-analysis environment to reproduce the boosted comparison. Pass `--artifact` to export the portable trees after model selection. Keep raw archives and delivery-level samples outside Git. The forecast comparison uses pre-delivery features and a pre-match team strength proxy. Conditions and card attributes are only available reliably in simulated games, so the historical comparison uses a neutral pitch and reports the limits of the proxy.

Score and chase forecasts use the ICC prediction project's feature ideas and model families. The notebooks randomly split delivery rows and use different rolling-window definitions. V2 uses chronological match groups and 30 legal balls for its recent scoring feature. SimCricketX informed the bowling eligibility, innings rebuilding and spell-management audit. V2 retains CCM26's quota feasibility check through the end of an innings. [ICC prediction notebooks](https://github.com/muskankhare/ICC_World_Cup_2023_Prediction-T12) · [SimCricketX mechanics](https://github.com/Manishrdy/SimCricketX/tree/9bf6461ad2a98cb6ec54d80b8cc6b7dede1f570b/engine)

## Version pins and deployment

Each ODI match carries the engine version and its tuning snapshot. V2 adds configuration, measured reference, and forecast digests. The saved version selects the behavior on resume. A missing or mismatched artifact causes a recoverable ODI error. Restore the matching artifact to resume. Keep `config/odi_approach.json` and the World Cup experiment directory available while V1 matches still exist.

The release report records legality and seeded completion, the paired differences and uncertainty, the tactical grid, historical tolerance checks, and per-runner CPU time. Explicitly supply the independent test and its forecast report before assessing a release. The recorded p95 performance includes captain decisions and innings accounting. Live transport, database latency, and production load need separate measurements. Run the broader regression suite against the same base before a default change.

The paired simulation results, independent historical comparison, and release status are available in the validation summary. [ODI V2 validation results](odi-v2-results.md)
