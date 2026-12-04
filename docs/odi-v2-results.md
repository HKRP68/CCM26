# ODI V2 validation results

**V2 remains off by default.** It passed the simulation volume, legality, tactical diversity and difficulty gates. Historical fit, forecast coverage and instant-simulation performance missed their thresholds. The full regression gate remains unverified.

## Paired simulations

The harness attempted **10,020 matches per version** from seed 621050. V2 finished all 10,020 with zero observed legality or scorecard errors. V1 finished 10,011. Nine V1 games reproduced a pre-existing error after a rain reduction below 21 overs. The samples cover scheduled lengths of 21–50 overs, the five ODI pitches, weather, both innings, rating gaps, all approach pairs across fixed and adaptive play, and both interactive and instant engines.

| Full-length comparison arm | V1 | V2 | 2026 ODIs |
| --- | ---: | ---: | ---: |
| First innings mean | 304.1 | 277.6 | 254.6 |
| Second innings mean | 266.7 | 218.2 | 222.0 |
| First innings standard deviation | 73.3 | 94.2 | 71.5 |
| Second innings standard deviation | 71.6 | 78.4 | 67.2 |
| Second innings all-out share | 29.2% | 40.8% | 47.5% |

The independent set contains 101 regulation ODIs from January through November 2026, across 19 teams and 40 venues. Three games finished legally with nine dismissals and a verified unavailable batter. The intake excluded 15 reduced or adjusted games and three incomplete games. The December 3 CricStats archive supplies the Cricsheet-derived data. Its source hash and the verified completions are in the report. [CricStats export](https://github.com/patilamay/cricstats/releases/tag/data) · [Completion evidence](../data/simulation_reference/odi_modern_1/holdout_completion.json)

V2 passed **90 of 109** historical tolerances. V1 passed **70**. Both V2 innings means and medians met the tolerances. The remaining gaps include overly wide total distributions, insufficient chase all-outs and excessive scoring in multiple windows. The historical arm uses neutral conditions and a synthetic rating mix. Pitch, weather, player style, and tactical choices have limited or absent measurements in the archive.

## Captaincy, forecasts, and performance

Ultra Attack led **48.7%** of the 28,800 batting comparisons. All five batting and all five bowling choices ranked first in at least one context. Hard AI recorded 146 wins, 92 losses, and two ties in 240 equal-rating games with the difficulty assignments mirrored.

| Independent forecast | Score MAE | 80% interval observed coverage | Chase Brier score |
| --- | ---: | ---: | ---: |
| Resource model | 39.6 | 73.6% | 0.156 |
| Monte Carlo | 37.1 | 54.1% | 0.160 |
| XGBoost | 36.4 | 74.0% | 0.155 |

XGBoost led the development model comparison and remains the opt-in display forecast. The independent interval coverage missed the 75–85% acceptance band. Warm p95 CPU time was 76 microseconds for an advisory score range and 25 microseconds for an advisory chase probability. Neither forecast runs in the probability sampler.

| Engine CPU time per over, p95 | V1 | V2 | Gate |
| --- | ---: | ---: | --- |
| Interactive | 3.37 ms | 3.40 ms | Pass |
| Instant | 1.12 ms | 3.28 ms | Fail |

The performance target allowed a 25% increase. Instant V2 uses the shared match accounting and captaincy path and measured 2.92× the V1 instant time. The measurement covers engine and captaincy CPU time. Telegram, production databases and graphic rendering were outside this benchmark.

## Regression verification

- 341 focused tests passed. The one failure, `test_bot_difficulty_reentry_creates_a_real_odi_draft`, reproduced on the pinned base before implementation.
- 45 V2 tests, 104 Live Event tests, and 48 targeted MiniApp pause, rain, and scorecard tests passed. The broader combined suite stalled on both revisions, so the complete regression gate remains open.
- T10, T20, and The Hundred produced identical scorecard and delivery-log signatures across 40 paired seeds each.

The machine-readable reports contain the frozen thresholds, window errors, score distributions, partnerships, collapses, bowling and batting rates, outcome frequencies, and paired bootstrap intervals. [Release report](../data/simulation_reference/odi_modern_1/release_report.json) · [Test and forecast verification](../data/simulation_reference/odi_modern_1/verification.json) · [Technical documentation](odi-v2.md)

## Modified files

```text
.env.example
AI_HANDOVER.md
config/odi_v2.json
data/simulation_reference/odi_modern_1/CRICSHEET-LICENSE.txt
data/simulation_reference/odi_modern_1/forecast.json
data/simulation_reference/odi_modern_1/holdout_completion.json
data/simulation_reference/odi_modern_1/manifest.json
data/simulation_reference/odi_modern_1/reference.json
data/simulation_reference/odi_modern_1/release_report.json
data/simulation_reference/odi_modern_1/verification.json
docs/odi-v2-results.md
docs/odi-v2.md
engine/realism/odi.py
engine/realism/odi_forecast.py
engine/realism/odi_v2.py
engine/sim/hook.py
engine/sim/match.py
services/bot_captain.py
services/cipl_match.py
services/event_studio_cricket.py
services/event_studio_objectives.py
services/odi_approach.py
services/odi_captain.py
services/odi_instant.py
services/rain_interruption.py
services/score_projection.py
tests/test_odi_v2.py
tools/benchmark_odi_v2.py
tools/evaluate_odi_forecasts.py
tools/odi_v2_audit.py
tools/odi_v2_cricstats.py
tools/odi_v2_reference.py
tools/report_odi_v2.py
```
