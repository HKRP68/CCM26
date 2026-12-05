# ODI V2 validation

V2 remains opt-in. The historical comparison and focused legality checks passed. The full seeded simulation series is tracked independently of the release flag.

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
