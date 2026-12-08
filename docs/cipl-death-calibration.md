# CIPL death-over calibration — not yet executed

Base: `b2f4883332071d0261b9f6dd68691c9e9ae79a8a` (main, PR #574 merged).
PR #575 is not merged and is deliberately not included in this branch.
No live code, coefficient, mode or drama setting changed.

## Source audit

- `services/cipl_match.py::simulate_over` calls the shared sampler
  `engine.ball_outcome.calculate_outcome` after assembling natural,
  pressure, scenario, final-over and chase hooks.
- The calibrated chase controller is active by default for the last 30 legal
  balls of non-official live chases, and owns its win/tie solve. The merged
  40% cut is **after** the composed hook chain and wicket cap, immediately
  before normalization. Changing that cut can change realized win/tie odds
  even if controller settings and same-state Four/Six odds are unchanged.
  This is an existing limitation; do not change the controller to fix it.
- `engine/death_rotation.py` has 40% relative dot mass transfer, 80% to
  singles and 20% to doubles. Same-state other buckets and total mass stay
  constant; realized boundary rates can move through strike and innings length.
- The merged baseline also uses this helper in `services/probability_engine.py`
  and the standalone conditions simulator. Changing the shared constant in
  production would therefore leak into unrelated modes. The offline trial
  wrapper patches it only for the eligible CIPL sampler call and restores it
  immediately. Any eventually selected production tuning must be CIPL-specific.
- Balanced Drama is not newly integrated into CIPL. No winner, finish or
  legal-ball count is forced by this benchmark.

## Reproduce

Install the repo dependencies according to AGENTS.md. Use the same environment
and settings as the stock CIPL comparison. From the repository root:

```bash
python -m pytest tests/test_death_rotation.py tests/test_cipl_death_benchmark.py -q --asyncio-mode=auto
python -m tools.cipl_death_benchmark --matches 1000 --seed 20261208 --shares .40 .25 .30 .35 --out selection.json
```

Select the smallest coefficient change supported by scoring and competitive
finish metrics across pitch/lineup strata, not by an IPL 2020 quota. If no
clear winner, retain .40. If selection supports a candidate, replace .30
in the following *example* commands with that candidate before running:

```bash
python -m tools.cipl_death_benchmark --matches 1000 --seed 20270201 --shares .40 .30 --out holdout.json
python -m tools.cipl_death_benchmark --matches 60 --seed 20271201 --shares .40 .30 --out fresh60.json
```

No seed range overlaps. Each arm uses the same eight-pitch, equal/uneven XI
and balanced/realistic tactic schedule, and the same match seeds. The 60-match
set uses synthetic XIs and the same four count definitions as the provided
IPL 2020 figures; it is not a replay of actual 2020 fixtures. Stock and trial
are run through the real services.cipl_match loop; the normal scenario and
chase controller remain enabled according to the existing settings. It is
single-threaded because the test-only coefficient patch is process-global.

Report includes counts, legal and all-delivery denominators, ordinary dots
and scoreless legal balls separately, runs, wickets, batting-run outcomes
by innings and over, realized boundary rates, finish counts and paired
differences with approximate intervals. Entering over 20 means a delivery
occurs with 114 legal balls used, not an innings ending at 114. At the first
live state with 119 legal balls used, 1–7 to win permits a win or tie from
six or fewer (7 to win means 6 ties). Illegal balls never advance the legal
counter. Actual totals and wicket counts are checked against telemetry.

IPL 2020 reference supplied: 38/60 reached over 20, 26/60 reached ball 120,
17/60 entered over 20 needing <=18, 7/60 had a win/tie within six runs at
one ball remaining. Larger IPL sample supplied: 28.4% scoreless legal
deliveries in 16–20. Do not equate this to non-wicket dot labels.

## Results / decision

**No new simulation results available.** The sandbox could not resolve
github.com (git ls-remote exit 128); only the GitHub file API was accessible.
No runnable checkout, and no existing GitHub Actions dispatch capability
was available. Regression tests and harness are added but not executed
against the full repo. No candidate can be selected on this evidence:
keep current 40%/80:20 production tuning. Do not merge as a verified
gameplay improvement. Next step is to run the above commands in a checkout
and retain raw JSON for review.

## Follow-up: improve all four finish indicators

The four finish counts are simultaneous improvement objectives, not forced
outcomes. The decision gate requires positive paired changes in all four,
positive approximate 95% paired lower bounds for each, and a scoreless legal
rate no farther from the supplied 28.4% benchmark. It proposes the closest
coefficient to stock among passing candidates, then checks the same candidate
on independent holdout seeds. No candidate switching on holdout. These are
conservative screening rules, not a guarantee of matching IPL 2020; also
review per-pitch/innings scoring and boundary results before production edits.

```bash
python -m tools.cipl_death_decision selection.json
python -m tools.cipl_death_decision selection.json --holdout holdout.json
```

The 60-match comparison is descriptive, not an outcome quota. No production
tuning is applied by the gate. Local checkout retry again failed with DNS;
full benchmarks and gate tests remain unexecuted in this session.
