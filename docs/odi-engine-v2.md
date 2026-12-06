# ODI Engine V2

V2 is the default for new 21–50-over ODI matches, including `/sim ODI` and the command-line simulator. `CMU_ODI_V2_ENABLED=0` selects the previous engine for new matches. An unset flag or a value of `1` selects V2. `CMU_ODI_APPROACH_ENABLED=0` pauses new interactive ODI matches. Live and saved matches keep their pinned engine, config, reference, intelligence version and seed. Keep both reference directories available while matches still use them. Local `/sim` reports include the seed and the V2 version metadata.

## Model and gameplay

The deterministic delivery model starts with observed physical-delivery counts. Hierarchical smoothing supplies the prior for the innings, phase, wickets and chase state. The ten scoring windows adjust the within-phase distribution. Player ability, pitch, conditions, ball age, batter state and tactical intent adjust that distribution before a separate draw. The same probabilities feed the existing captain solver and the advisory options. Win forecasts are read by the interface and the captaincy evaluator. They never alter the probability of a delivery.

V2 defines eight pitches and five-over scoring windows. The pitch envelope uses the 10th, 25th, 75th and 90th percentiles from 64 seeded, ratings-matched, Balanced matches per pitch. The fifth value marks extreme scores for monitoring. New matches pin the envelope alongside the delivery config. The display scales the reference with available overs and conditions. [Surface calibration](odi-v2-validation/surfaces.json) The laws and existing innings state determine maximum legal balls, successful chases and dismissals. A well-set batter and a long stand can improve execution within bounds. Hitting a milestone has no simulation effect. Optional features for weather, tactical modifiers, historical head-to-head and historical form are pinned in `config/odi_v2.json`. Both historical player effects start off. The pinned ball rule supports one ball, two balls, or two until the end of over 34 and one retained thereafter.

The existing interactive scorecard and rain paths still own legal balls, extras, free hits, bowler allocation, substitutions and results. The standalone `/sim ODI` adapter uses the same V2 probabilities with the existing standalone fixture and scorecard types. Standalone reports suppress synthetic wagon coordinates in V2. Player data and career-stat schemas require no migration. The existing Dead-pitch selectability rule still applies.

Recommendations evaluate public information across all five opponent intentions. The Mini App supplies pitch, weather, phase, ratings, options, runs per over and wicket risk. Its Analysis tab uses locally served Apache ECharts to display recorded innings progression, rates, overs, partnerships, wickets, chase probability and over-derived bowler, phase and approach summaries.

The captain prompt names the current ODI scoring window. Repetition warnings apply to plans whose execution can be read. In private Mini App play, the Analysis tab shows each captain their own plans across both innings. Bot plans stay hidden during play and become available for post-match review.

An undecided V2 chase entering the final over reveals deliveries one at a time, as in T20 Approach. Each delivery is saved before the live reveal. The chosen plans stay locked through wides, no-balls, and incoming-batter picks. This also applies to eligible Live Event broadcasts.

## Historical data

The offline builder consumes Bouncer's Cricsheet Parquet release. The snapshot contains 554 qualifying men's training games and 197 women's training games from 2015–2021. Reference tables and reports also include a separate earlier-era summary. 2022–2024 is development, and 2025 onward is the independent holdout. The held-out populations contain 189 men's and 119 women's matches. Match-level dates and exact input SHA-256 digests are recorded in the manifest. Production V2 uses the men's reference. The women's reference is provided for independent analysis.

The builder excludes reduced and unverified outcomes, first innings that finish early without ten dismissals, over-length innings and ambiguous free-hit attribution. Bowler-credited wickets and run-outs are tracked separately where the input permits. Training-only player aggregates and a unique-name crosswalk are optional side data. Recent form is a shrunken phase residual from 2019–2021 relative to the 2015–2021 player baseline. Unknown, ambiguous and sparse player identities fall back to the population model. Pitch identities, weather, field choices and CCM26 approaches are engineering assumptions where the data has no corresponding labels. [Bouncer data release](https://github.com/peteowen1/bouncerdata/releases/tag/cricsheet) · [Manifest](../data/simulation_reference/odi-international-v2/manifest.json) · [Cricsheet data license](../data/simulation_reference/odi-international-v2/CRICSHEET-LICENSE.txt)

## Development reference audit

| Reference | Revision | Source reviewed |
| --- | --- | --- |
| SimCricketX | `9bf6461` | List A conditions, captaincy scoring, ball-outcome engine and captaincy tests |
| CrickX | `c393014` | MatchEngine, delivery/shot matchup definitions and smoke tests |
| CricAtlas API | `6d9248e` | Cricsheet JSON parser, matchup routes and fixture verification |
| Bouncer | `1d7686b` | Parquet release builder, Cricsheet loader, residual player skill and calibration tests |
| Cricket Intelligence Lab | `f84dfb1` | Cricsheet ETL, player analytics and forecast pipeline |
| CRIC-LAB | `0988cc4` | Expected-runs feature design, model validation and sample data |
| Apache ECharts | `18c5058` | Line/bar series and update APIs. The application serves the pinned 6.0.0 distribution |
| Hypothesis | `9563f0f` | Generated input, rule-based state machines and invariants |

The four MIT references and CrickX's mechanics informed the design, with separate Apache 2.0 references for SimCricketX and ECharts and MPL 2.0 for Hypothesis. Runtime gameplay uses Python's existing simulator dependencies. DuckDB and Hypothesis are development dependencies. The ECharts distribution retains its Apache license and NOTICE.

Recorded checks and the release gate are in the [validation report](odi-v2-validation.md).

## Reproduce

~~~sh
python -m pip install -r requirements-odi-dev.txt
python -m tools.build_odi_v2_reference --parquet /path/to/odi-release-assets
python -m tools.validate_odi_v2 --out /tmp/odi-v2-tactics.json
python -m tools.validate_odi_v2 --holdout --out /tmp/odi-v2-holdout-tactics.json
python -m tools.calibrate_odi_approach --n 10000 --arm mixed --jobs 2 \
  --version odi-approach-1 --out /tmp/odi-v1-mixed.json
python -m tools.calibrate_odi_approach --n 10000 --arm mixed --jobs 2 \
  --version odi-approach-2 --out /tmp/odi-v2-mixed.json
python -m tools.calibrate_odi_approach --n 160 --arm neutral --holdout \
  --version odi-approach-2 --out /tmp/odi-v2-neutral-holdout.json
python -m pytest --asyncio-mode=auto -q tests/test_odi_engine_v2.py \
  tests/test_odi_approach.py tests/test_sim_long.py tests/test_rain_interruption.py
~~~

The simulation reports include the configuration and comparison hashes, fixture count, errors, innings and delivery summaries, pitch splits, win margins, run and wicket frequencies and latency. Each checkpoint is written atomically. Use a fresh historical holdout for future tuning after this release's final holdout has been examined.
