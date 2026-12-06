# Tournament Studio

Choose **Tournament Studio** in the Challenge League tournament creation form to start with a selected field and a draft stage. For a new Lets Play tournament, add participants and open **Manage → Stage plan** before generating fixtures. The Studio uses those tournament team IDs through every stage, including the final.

## Create and publish a tournament

1. Open **Manage → Stage plan**. Load **Three-Pot Championship — Super 8 + IPL Playoffs** or add stages to the plan.
2. Enter each stage’s name, field size, fixture format and standings rules. Use the stage list to change the order. The configuration editor supports options that are shared across formats.
3. For a pot-based stage, set the pot sizes, repeat matrix, seed and optional matchup constraints. Use **Assign scheduling pots** to drag teams between pots or choose each team’s pot in its menu. Apply the assignments to the plan before saving.
4. Save the draft, select the first stage and choose **Preview schedule** to review the fixture list, opponent matrix and fairness report. Publishing creates the fixtures and initializes the stage’s release controls. Activate or start the tournament from the existing Manage page when players should be able to play.
5. The final result of a standings stage freezes its table and creates a qualification preview for the next stage. Select that stage to review the projected qualifiers and starting points. **Confirm and save fixtures** approves the transition. Enter a comma-separated list of team IDs in seed order and preview the override before publishing. The Studio logs the actor, participants, starting points and preview revision. Set `"automatic": true` on a receiving stage to publish it automatically after a valid transition.
6. Use **Open more rounds now**, **Set deadline length** and **Extend current deadline** on the active stage. Existing Telegram release and deadline commands use the same controls. Use the stage filter on **Overview** or **Schedule** and the export links to download published fixtures or standings as CSV and the fairness report as JSON.

Published competition formats and team membership are locked. To withdraw a stage, use **Withdraw unplayed stage** on **Schedule**. It checks every fixture and retires the stage’s pending publication records. To correct a result, use the existing confirmed match-result reset, then enter the replacement result. The Studio invalidates the previous qualification preview and requires a fresh approval. When downstream fixtures have started, the result reset is blocked. Use **Record a disputed result decision** to retain the official result and qualification with an audit note. A final with settled awards also requires prize reconciliation.

## Configuration examples

A league with four teams and a two-team final:

```json
[
  {
    "name": "Opening League",
    "teams": 4,
    "format": "double",
    "qualification": {"overall": 2},
    "release_mode": "manual",
    "batch_size": 2,
    "deadline_hours": 48
  },
  {"name": "Grand Final", "teams": 2, "format": "elimination"}
]
```

Group winners and runners-up advancing to a four-team championship:

```json
[
  {
    "name": "Group Stage",
    "teams": 8,
    "groups": 2,
    "format": "single",
    "group_schedule": "intra",
    "qualification": {"per_group": 1, "best_runners_up": 2},
    "tiebreak_order": ["points_percentage", "nrr", "wins", "priority"]
  },
  {
    "name": "Championship",
    "teams": 4,
    "format": "single",
    "neutral": true,
    "carry": {"mode": "rank", "bonuses": [2, 1, 0, 0]},
    "qualification": {"overall": 2}
  },
  {"name": "Final", "teams": 2, "format": "elimination"}
]
```

- Fixture formats are `single`, `double`, `partial`, `two_group_partial`, `pbrr`, `manual`, `ipl`, `elimination` and `custom`. Use `target` for custom partial round-robin match counts. `manual` uses `rounds`, an array containing one list of pairs of tournament team IDs per round. `custom` accepts the existing knockout `bracket.matches` schema with seed numbers and winner or loser references.
- Use `groups` to count standings groups and `group_assignments` to set them by team ID. The default assigns them in seed order. Set `group_schedule` to `intra`, `cross` or `all` for single or double round robins. Set `standings_mode` to `combined` for a combined MiniApp table when multiple groups are assigned. Pot numbers come from separate memberships.
- The PBRR repeat matrix’s cell at row A, column B is the number of additional meetings per team in A against B. For unequal pots, multiply each quota by its source pot size. The totals on opposite sides of the diagonal must agree. Internal repeat slots must have even parity. In `quota_only` mode, the matrix supplies all fixtures and each allocated pair meets once. With full coverage, every pair meets once and allocated pairs meet twice, with reversed home and away. Supply `min_meetings`, `max_meetings`, `target`, `min_spacing` and optional protected pairs in `protected`. Impossible quota totals are rejected before generating fixtures.
- `seeding` can be `random`, `qualification`, `previous_standings`, `squad_strength` or `ratings`. An explicit `pots` array takes precedence. Previous standings seeding requires a completed `source_tournament_id` and matches franchises or Lets Play identities. Squad strength is the mean overall rating of the available top 11 squad cards. Existing ratings can be supplied as a `strengths` map indexed by tournament team ID. Saved draft scores and published assignments are snapshots.
- Qualification supports `overall`, `per_group` (one count or an object keyed by group number), `best_runners_up`, `best_remaining` and explicit `wildcards`. Use `tiebreak_order` to choose among `points`, `nrr`, `wins`, `head_to_head`, `points_percentage` and `priority`. Points percentage compares current match-earned points with the maximum available for matches played.
- Carry modes are `reset`, `full`, `percentage` with `percent`, `selected_results` with optional `opponents`, `rank` with `bonuses`, and `manual` with a `points` map. They credit starting points without copying match or player records.
- Release modes are `rolling`, `batch`, `manual`, `scheduled` and `all`. Match play times remain flexible. Set `neutral` for neutral fixtures. `pitch_mode` can be `host`, `fixture`, `home` or `round`. A fixed `pitch` or canonical Stadium Data `venue` can be specified per stage.

## Preset verification

| Stage | Teams | Matches per team | Fixtures | Home and away |
| --- | ---: | ---: | ---: | --- |
| Initial League | 15 | 22 | 165 | 11 home, 11 away |
| Super 8 | 8 | 7 | 28 | 3 home and 4 away or 4 home and 3 away |
| IPL Playoffs | 4 | 1–3 | 4 | Bracket slots |
| Total | | | 197 | |

The seed-0 schedule with team IDs 1–15 generated 105 first meetings and 60 rematches across 30 nonempty rounds. Every team had 14 distinct opponents, eight repeat opponents, eight round byes, six meetings with its own pot, and eight meetings with each other pot. The closest rematch was 15 rounds after the first meeting. The report’s opponent-strength field is available when seeding scores or ratings are supplied. Equal quotas leave room for differences in actual opponent strength.

The integration simulation runs the three stages against isolated SQLite data at production session settings. It asserts 197 distinct matches, one champion, payout only after the actual final, stable original team IDs, no duplicated player statistics, frozen league results and independent Super 8 points. Additional tests cover unequal pots, feasibility, simultaneous results, restart persistence, scorecard import, rollback, migration, the admin route, Telegram renderers and the MiniApp.

The focused verification run passed 320 tests and 1,142 subtests. The full repository run did not complete. The existing Schedule regression that counts all form elements as mutation forms also fails on the starting revision. [Generated preset fairness report](tournament-studio-preset-fairness.json)

## Code map

- Stage persistence and migration are in `models.py` and `database.py`.
- Stage plans, standings, snapshots and transitions are in `services/tournament_studio.py`. The PBRR solver and fairness report are in `services/pot_round_robin.py`.
- Fixture launch, completion and standings changes are in the tournament, knockout, scorecard import and league scheduling services. Release and recap updates are in the existing watch and recap services.
- The stage workflow uses the existing tournament routes in `admin.py`. The stage plan and fairness report are shared template partials used by Manage, Schedule and Schedule preview. The MiniApp stage payload and navigation are in `services/tournament_webapp.py` and `templates/webapp.html`. Telegram uses the existing tournament views and handlers.
- The preset simulation, migration and integration tests are in `tests/test_tournament_studio.py`.

## Database and deployment

The schema adds `tournament_stages`, `tournament_stage_memberships` and `tournament_stage_transitions`. Stage configuration and frozen standings are persisted as JSON. Memberships map existing tournament teams to a stage, group and pot. Starting points and manual adjustments live on the membership. Transition records capture qualification and publication decisions. `tournament_matches.tournament_stage_id` is nullable and indexed. A partial unique index on tournament and match number applies to Studio fixtures. Legacy rows keep a null stage ID and remain on their current scheduling and standings paths.

Back up the deployment database and verify the upgrade against a copy first. Stop older workers before enabling Studio on shared production data. Start the new release through the existing database initialization entry point so it creates the new tables and indexes. Run the tournament tests, verify a completed legacy tournament, then validate the new competition in the Studio before publishing. Schedule and player aggregate generation use the existing database transaction and match recording paths.

Before any Studio stage has been published, application rollback can leave the additive schema in place. After Studio fixtures exist, keep a Studio-aware release for that tournament so legacy engines cannot operate on its multi-stage fixtures. Withdraw untouched stages in the Studio as needed. For a database-level rollback, restore only from a reviewed backup with a recovery plan for any results recorded since that backup.

## Current limits

PBRR supports up to two meetings per pair. Its deterministic construction prioritizes reciprocal quotas and home/away balance. It can leave partially filled rounds and does not search for a globally optimal strength of schedule or prove every protected or spacing combination infeasible. A candidate that misses a mandatory constraint is rejected. Manual pot assignment is available for the first stage’s known field. For future stages, use qualification-order seeding or automatic seeding, or enter explicit IDs through **Edit unpublished stage** once the field is known.

Studio announcements use the existing channel outbox. Match summaries, bracket graphics and the final ceremony use the existing publication systems. Competition format, pots and qualification use announcement text with the standard card fallback. Club branding specific to each of those new announcement types would require dedicated templates. The outbox deduplicates committed publication events. A worker interruption after Telegram accepts a message and before the worker records its receipt can still cause a delivery retry.
