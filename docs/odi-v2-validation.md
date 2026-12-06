# ODI V2 validation

V2 is the default for new ODIs. The original and recalibrated configurations both passed the independent historical comparison and legality checks. First-innings all-outs remain frequent in the mixed stress schedule.

## Full seeded simulations

Each engine completed 10,000 scheduled 50-over matches with zero legality or scorecard reconciliation errors. V1 used Hard and Balanced intents. V2 covered 1,250 matches per pitch with varying rating gaps, weather and phase-weighted intents. The matched 256-fixture runs below give a like-for-like comparison of the mixed schedule. [Full baseline](odi-v2-validation/baseline-10000.json) · [Full V2 simulation](odi-v2-validation/v2-mixed-10000.json)

| Measure | V1 neutral | V2 mixed |
| --- | ---: | ---: |
| Mean first innings | 278.1 | 237.7 |
| Median first innings | 288 | 235 |
| First-innings standard deviation | 53.1 | 87.0 |
| Approximate 95% sampling interval for the mean first innings | 277.0–279.1 | 236.0–239.4 |
| Mean chase | 249.5 | 189.4 |
| Median chase | 259 | 183 |
| Successful chases | 4,881 | 5,039 |
| Ties | 75 | 36 |
| First-innings totals of at least 400 | 5 | 305 |
| Per-over p95 wall time | 6.4 ms | 6.8 ms |

These are fixture distributions for their stated schedules. The V2 full run recorded 1,741 lower-rated wins in 8,000 rating-gap fixtures. The per-pitch first-innings means ranged from 165.8 on Dusty to 321.6 on Dead. The full baseline repeated the powerplay, death delivery-shape and average chase-score misses against the 2023 holdout.
## Independent historical holdout

The frozen V2 neutral simulation played 160 full-length Hard-pitch matches with balanced intents. The published holdout consists of 189 eligible international men's matches from January 2025 through December 2026. A phase passes within 0.5 runs per over and three percentage points for each delivery bucket. An innings mean passes within 10%. The reference report records population coverage and per-delivery Wilson intervals. [Neutral simulation](odi-v2-validation/neutral-holdout.json) · [Historical holdout](../data/simulation_reference/odi-international-v2/male_holdout.json)

| Check | Historical | V2 | Difference |
| --- | ---: | ---: | ---: |
| First-innings mean | 259.7 | 267.6 | +3.0% |
| Chase mean | 223.8 | 225.2 | +0.6% |
| Powerplay runs per over | 4.95 | 5.19 | +0.247 |
| Middle runs per over | 5.05 | 5.32 | +0.265 |
| Death runs per over | 7.47 | 7.75 | +0.277 |

The earlier V1 World Cup holdout reported failures in powerplay rate, death dots and singles, and mean second-innings total. That comparison used different historical years and matches. [Prior calibration](../data/simulation_reference/odi_wc_experiment/odi_calibration_report.json)

At saved historical chase checkpoints the new forecast's Brier score was **0.1538**. The previous resource model with the same phase rates scored **0.1590**. A constant 50% forecast scored **0.2500**. Forecast calibration remains limited to the information observable in the published data. [Forecast report](odi-v2-validation/tactics-and-forecast.json)

## Tactical balance and pitches

When scored against a public opponent mix, the captain's mean batting regret decreased from 0.854 on Easy to 0.589 on Hard. Bowling regret decreased from 0.326 to 0.214. Utility regret is the difference from the best available plan for the same public state. [Captaincy report](odi-v2-validation/tactics-and-forecast.json)

The sweep crossed all eight pitches, seven weather descriptions, ten scoring windows and two innings. It varied rating, pace and spin, fatigue, wickets, repetition, chase requirements and batter experience across 1,120 contexts. Each context compared all 25 approach pairs. Every approach led at least one payoff. Balanced batting led one payoff and still warrants tactical testing. The five batting best-response counts were Rotate Strike 2,626, Defensive 2,277, Ultra Attack 547, Aggressive 149 and Balanced 1. Earlier V1 testing found Ultra Attack best in 118 of 135 differently sampled payoffs. [Tactical report](odi-v2-validation/tactics-and-forecast.json)

The surface run paired ratings and Balanced intents across 64 fixtures per pitch. The resulting quantiles set the advisory envelopes. These figures characterize the simulator surfaces and game settings. Historical venues in the source do not carry CCM26 pitch identities. [Surface benchmark](odi-v2-validation/surfaces.json)

| Pitch | Median | Middle 50% |
| --- | ---: | ---: |
| Dusty | 181.5 | 142–209 |
| Green | 233.5 | 189–259 |
| Dry | 244.5 | 204–280 |
| Bouncy | 250.0 | 217–281 |
| Even | 238.5 | 194–292 |
| Hard | 294.0 | 243–329 |
| Flat | 327.0 | 265–357 |
| Dead | 329.5 | 272–371 |

Both shortened samples finished without legality or scorecard reconciliation errors. Each used 64 fixtures across the same range of pitch and weather inputs. [21 overs](odi-v2-validation/shortened-21.json) · [35 overs](odi-v2-validation/shortened-35.json)

## Matched stress comparison

Each engine played 256 full-length fixtures with the same seed schedule, varying team rating gaps, surfaces, weather and phase-weighted intents. V1 has five native pitch profiles. On surfaces outside that list it uses its fallback profile. The original V2 sample was all out in 190 first innings, up from 122 for V1, and its average chase score dropped by 50.7 runs. The mixed schedule combines harder surfaces with rating gaps. The neutral run provides the historical comparison. [V1 mixed report](odi-v2-validation/baseline-mixed-256.json) · [Original V2 mixed report](odi-v2-validation/v2-mixed-256.json)

| First-innings measure | V1 | V2 |
| --- | ---: | ---: |
| Mean score | 277.5 | 231.6 |
| Standard deviation | 78.0 | 82.5 |
| Scores below 100 | 1 | 8 |
| Scores 400 or above | 11 | 4 |
| All out | 122 | 190 |
| Batting strike rate | 94.9 | 83.0 |
| Bowling economy | 5.89 | 5.17 |

Sampled before the full runs finished, peak worker RSS reached approximately 70 MiB on V1 and 65 MiB on V2. The 256-match runs took place under other active workload. Their per-over 95th percentiles were approximately 7 ms on both versions. Those are local inference and state-update timings. [V1 timings](odi-v2-validation/baseline-mixed-256.json) · [V2 timings](odi-v2-validation/v2-mixed-256.json)

## Lower-order calibration

The 2022–2024 men's development split contains 370 matches. Batters at positions 8–11 were dismissed 721 times over 13,426 legal deliveries faced in first innings, a 5.37% rate. The analysis used the committed match IDs and ordered the public Cricsheet deliveries by match, innings, over and ball. Batting position comes from the first appearance of each striker or non-striker. [Development split](../data/simulation_reference/odi-international-v2/male_development.json) · [Cricsheet delivery data](https://github.com/peteowen1/bouncerdata/releases/tag/cricsheet)

Probability settings 2.1 reduce the extra wicket pressure on batting positions 8–11, where the model already accounts for wickets lost and the batter's rating. The reduction increases with batting position and leaves the rating advantage intact. Existing ODI matches continue to use their saved probability settings.

| First-innings measure | Original V2 mixed | Recalibrated V2 mixed | Recalibrated V2 neutral |
| --- | ---: | ---: | ---: |
| Matches | 256 | 256 | 160 |
| Lower-order dismissals per ball faced | 9.23% | 7.00% | 5.47% |
| All out | 190 | 179 | 67 |
| Mean runs | 231.6 | 238.4 | 274.8 |

All three runs passed legality and scorecard reconciliation. The paired mixed schedule still produced 179 first-innings all-outs in 256 matches. The neutral run passed the phase and innings-mean tolerances against the independent 2025–2026 holdout. Its first-innings all-out rate was 41.9%, compared with 42.9% in the holdout.

Run these commands to repeat the matched schedule and the independent neutral holdout. The original run used `config/odi_v2.json` from `2028ec7` with the same seed and fixture schedule.

```sh
python -m tools.calibrate_odi_approach --n 256 --arm mixed --seed 261923 --jobs 2 --out /tmp/odi-mixed.json
python -m tools.calibrate_odi_approach --n 160 --arm neutral --holdout --seed 261923 --jobs 2 --out /tmp/odi-neutral.json
```

## Software checks

- All eight focused V2 tests passed. The Hypothesis suite covered normalization, free-hit dismissals, all approaches, extreme ratings and conditions, serialized pause/recovery, concurrent seeds, rain and standalone scorecard reconciliation.
- Standalone simulation, Conditions Engine, rain and DLS passed 91 tests.
- A separate simulation, conditions, weather, projection and win-probability regression group passed 177 cases and two subtests.
- The baseline and repeat ODI/realism/AI group each passed 107 cases and failed `test_bot_difficulty_reentry_creates_a_real_odi_draft`. It failed on upstream `f90dabb` before any changes.
- The full Approach Mini App suite stopped making progress after eight cases on both V2 and upstream. Each bounded test run timed out at 85 seconds.
- Official Live Events passed an end-to-end fifty-over replay on both pinned engines after disabling new V2 matches.
- A 390-pixel Chromium fixture loaded the local Apache ECharts package and verified live metric switching. It used the real public analytics payload and bundled assets. Production Telegram and production database latency have not been measured.

## Change inventory

- `engine/realism/odi.py`, `engine/realism/odi_v2.py`, `config/odi_v2*.json` implement engine selection, deterministic probabilities and versioned settings and envelopes.
- `engine/sim/{commentary,match,odi,outcome}.py` and `services/sim_long.py` connect the standalone ODI entry point and retain its scorecard contract.
- `services/{bot_tactics,cipl_match,odi_approach,odi_analytics,score_projection,crickidex_arena,event_studio_cricket}.py`, `handlers/cipl_play.py` connect interactive play, captaincy and published analytics.
- `static/cricket/` contains the ECharts bundle, analysis renderers and approach advice.
- `tools/{build_odi_v2_reference,validate_odi_v2,calibrate_odi_approach}.py`, `tests/test_odi_engine_v2.py` and `requirements-odi-dev.txt` provide build and verification commands.
- `data/simulation_reference/odi-international-v2/` holds the measured reference, intelligence aggregates, split reports and provenance.
- `docs/odi-engine-v2.md`, `docs/odi-v2-validation.md`, `docs/odi-v2-validation/` and `AI_HANDOVER.md` document the rollout and results.

An exact change listing is available with `git diff --name-status f90dabb..HEAD`. The branch is `codex/odi-engine-v2`.
