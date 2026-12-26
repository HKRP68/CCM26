# Tournament evidence — S7 onward

`/tourevidence [#tournament_id] <category>` works in the main bot and in the
read-only Stats HQ bot. Run it without a category for a guide. In the main
bot the group slash menu advertises it; it also works when typed in a DM.
The private slash menu was already full.

| Category | Meaning |
| --- | --- |
| `positions` | Highest aggregate runs per actual batting entry position; distinct batters tried by team at each position. |
| `impact` | Recorded incoming Impact substitutes only: runs, wickets, wins, POTM. |
| `fights` | Explicitly simulated escalated verbal exchanges, never real-life player behaviour. |
| `rating 85` | Runs and wickets by players at or below the selected match-time card rating. |
| `gender` | Runs, wickets, batting SR and player appearances using explicitly catalogued male/female data. |
| `hands` | Most bowling wickets against RHB and LHB, based on the recorded batter's hand. |
| `overs` | Most runs and wickets in each actual over. |
| `firstball` | Wickets on the first legal ball of a match, a bowler's innings, and each spell. A six-ball-format spell continues through the next normal bowling turn (within two overs); The Hundred spell evidence is unavailable. Wides and no-balls do not consume the first legal ball. |
| `toss` | Toss wins and losses by team, from the actual toss winner. |
| `manager` | Match wins / team runs / team wickets for a manager with 2+ covered matches; a side with accepted handovers is excluded. |
| `qual [fixture ID]` | Latest or selected post-result neutral qualification projection. |
| `qualmin neutral` / `qualmin strength` | Lowest saved primary-cutoff estimate per stage for teams that subsequently published into the receiving stage. |
| `dependency Team \| Player A, Player B \| 30` | Wins, losses and ties when every named player actually batted and scored 30 or less. Exact player names and team name/short code. |
| `fairplay` | Verified daily attendance breaches and recorded obligations only. An official award needs an owner-approved rubric. |
| `coverage` | How many eligible completed played matches have specific evidence. |

The already existing `/fieldingstats` boards cover named catches, drops, catch
percentage, luckiest batter/bowler and costliest drop. Stats HQ reuses those
calculations rather than implementing a second fielding engine.

## Dedicated Stats HQ Mini App

Open a tournament or a league's selected season, then **Stats → Advanced**
(league Stats has an **Advanced Stats** button). All 15 evidence categories
above plus the existing fielding boards are available. The read-only
`GET /api/t/<id>/evidence?category=...` uses the same evidence aggregators as
the bot and only serves visible tournaments. The displayed season is the
selected tournament, not an all-seasons aggregate. For deleted/archived
tournaments without scorecards there is no Advanced Stats link.

Use the report selector to change categories, select a maximum rating
(1–100), view neutral/strength forecasts at a recorded fixture, or choose a
team and up to 11 players and a runs threshold (0–999). Unknown data stays
unknown; a did-not-bat never matches a dependency filter. Private account IDs
and raw forecast inputs are not sent to browsers. If a manager's name was not
recorded, the board identifies the manager as unnamed, not by Telegram ID.
The dedicated bot's `/tourevidence` command links to the corresponding
Mini App report. The main bot still records the evidence.

## Evidence storage

The existing scorecard array remains compatible. Each line can record its
original card facts, batting position and Impact flag. The first line holds
`match_evidence` (versioned match context) with the actual usage, simulated
sledges, venue, pitch, managers, accepted handovers, toss and team map. The
existing `record_detail` holds additional per-delivery fields and positions.
No new outcome rolls or changes to match scoring were introduced. Older matches
with no evidence are not treated as zero events; partial resumed innings do not
get fabricated positions. Ratings are printed card ratings, not adjusted match
engine ratings. Gender is looked up only at launch, not inferred from names.
The boards exclude duplicate or simulated fixture records and no-results.  
The dependency category can also read old aggregate scorecards when available.

## Qualification history

After each supported completed league/group result, including an admin-entered
result, the main recorder freezes the existing qualification-race input version
in `tournament_qualification_snapshots`. The row's revision is unique within
the tournament—not recomputed from today's standings. An existing main-bot job
queue worker processes pending snapshots in batches, outside the match path,
using the existing neutral and strength 30,000-sample models. No user request or
AI call is needed, and Stats HQ never writes the table. The model version must
be bumped if its assumptions change. Unsupported schedules, old results and
unpublished stages are not assigned invented odds. Forecasts are estimates with
unresolved equal-points tie breaks; a sampled zero is not proof of elimination.
A result correction retains the original as-observed snapshot and records a new
revision when a corrected result is recorded. It does not rewrite history.

## Deployment

Deploy the main bot/site (normal database initialization creates the new table)
before updating Stats HQ. No production data migration or S6 backfill is required.
A season without the new evidence will have partial/empty boards.

