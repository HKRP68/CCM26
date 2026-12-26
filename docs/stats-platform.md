# The statistics platform

Stats HQ (its Telegram bot and its Mini App) answers questions about **every** tournament, past and future. Nothing here is tied to one season: teams, rules, points, stages and prices are read from each tournament's own records.

The main bot does not have these commands. See [Stats HQ](stats-bot.md) for running it and [Tournament evidence](tournament-evidence.md) for the match-evidence reports.

## Where to find things

| Mini App page | What it does |
| --- | --- |
| Stats → **Reports** | 106 named reports in 17 groups, searchable. Each has season, stage and team filters, a CSV download and a share link. |
| Stats → **Statsguru** | Your own question: group by one or two things, add any filters, sort, page, download, share. |
| Reports → **What happens when…** | A team's record when chosen things happen together, against its other matches. |
| Reports → **Compare any two** | Two players, teams or managers, with the matches between them. |
| A manager's name | Their record by season, team, opponent, toss and stage. |
| A match | Copyable **Game ID**, a share button for the scorecard, and under *Over by over* the win chance after each over. |

| Command (Stats HQ only) | Answer |
| --- | --- |
| `/stats [words]` | Every report, or the one named: `/stats costly drops` |
| `/statsguru words` | `/statsguru bowling economy death overs`, or `kind=bat by=bowling minb=12` |
| `/battingstats` `/bowlingstats` `/investment` `/auctionstats` `/draftstats` `/impactstats` `/awards` `/fairplay` `/injurystats` `/clutch` | The first report of that kind, or one named after the command |
| `/managerstats [name]` | All managers, or one |
| `/matchup A v B` | A batter against a bowler, both ways round, all seasons |
| `/compare A v B` | Two teams, managers or players |
| `/dependency Team \| condition \| condition` | `/dependency Mumbai \| Kohli under 30 \| chasing` |
| `/teamstats` `/playerstats` `/records` | Same as `/team`, `/player`, `/alltime` |

Add `knockouts`, `league stage`, `all seasons`, a team's name or a season such as `S5` to a report command. The button under the answer opens the same report with the same filters. `/stats` and `/records` are also names in the main bot, so in a group Stats HQ answers them only as `/stats@YourStatsBot`.

## How figures are worked out

There is one calculation of each figure, used by the bot, the Mini App and the CSV files.

- `facts.py` turns the scorecards already held in memory (`book.py`) into one row for each team, player and ball of each match. It is rebuilt only when a result is added, corrected or removed.
- `guru.py` adds those rows up for any question. Most reports are saved Statsguru questions; the rest are in `reports_*.py`.
- `investment.py` reads signed contracts, `whatif.py` checks conditions, `versus.py` compares.
- All of it is read-only. No new tables and no migration.

With 90 matches (22,000 balls) in a test database, reading everything once took about 0.8 seconds, a Statsguru question 10 to 60 ms and the slowest report 0.3 seconds.

Deliveries are kept packed in memory, and only the latest 100 matches read are unpacked. In the same test, the first season took about 100 MB and each further one 3 to 24 MB, on top of roughly 150 MB for the program itself.

### What counts

| Case | Rule |
| --- | --- |
| No result, abandoned, unplayed | Left out, and the page says how many matches are missing |
| Two fixtures that name the same game | Left out, because either could be wrong |
| Super over | Not part of anyone's figures. The winner is credited with the win, but it is not a chase, a defended total or a winning margin |
| Run-outs | A dismissal in the batter's own figures, but not when they are measured against a bowler or type of bowling |
| Simulated match | Counted for teams and players. Nobody is credited as its manager. Statsguru can leave these out or show only these |
| Did not bat, absent, 0 | Three different things. No average without a dismissal |
| Wides and no-balls | Runs to the bowler as scored; not a ball faced or a legal ball as the rules say |
| A player who changed team | Figures stay with the team played for |
| Not recorded | Shown as a dash, never as 0. A note says how many matches have the record |
| Lists of "most" | Stop where the noughts begin, and say how many people have none |
| Small samples | A minimum is shown under every average, rate and percentage list |

### Estimates

These are models, not records, and are labelled so on the page.

- **Win chance** compares the score, wickets and balls left with a par score. Par starts from the game engine's own expected range for the pitch and moves towards the first-innings totals of matches finished *earlier* in the same tournament. It never uses the result. Both sides start at 50%.
- **Win % added** is the change in win chance on each ball, given to the batter and bowler, or to the fielder for a run-out.
- **Pressure** is how much one ball could change the win chance. A ball is "under pressure" at 1.5 times an average ball.
- **Match impact score** is MVP points plus win % added.
- **Expected points for a rating** is the straight line that best fits rating against points a match, for players with at least three matches. It uses the rating on the day.
- **Value** of a signing is its place (0 to 100) by points a match minus its place by price.
- **Costliest drop** is the batter's final score minus the score when dropped. Each drop of the same batter is measured from its own moment, so two drops in one innings overlap and must not be added together.

### Fair Play Award

In the admin site: **Tournament → Fair play**. Set the points for match days completed, missed and excused and for recorded exchanges, then tick the approval. Until then the table says *Provisional* and nobody is shown as the winner. Only recorded match days, admin decisions and exchanges the match engine marked as escalated count. The exchanges are between simulated players, not real people.

## Audit: before and after

| Brief | Already there | Added |
| --- | --- | --- |
| 1 Batting, 2 Bowling | Leaderboards, phases, overs, positions, batting hand, first ball | Opponent, bowler, ground and pitch splits, finishers, consistency, streaks, defended totals, heat maps |
| 3 Fielding | `/fieldingstats`, drops and lives | Team fielding, keepers, catching under pressure |
| 4 Teams | Table, form, records | Collapses, comebacks, streaks, dependence, selection changes, line-ups, toss results |
| 5 Dependency | One condition (all named players under a limit) | 17 conditions, up to 8 together |
| 6 Auction and draft | Contract board (PR #701) | Steals, flops, draft round and place, trades, recruitment, value by role and rating |
| 7 Managers | Totals for managers | Records, decisions, opponents, players under each, manager page |
| 8 Rating, 9 Impact, 10 Gender | One board each | Brackets, expected points, rating history, impact use and results, rates by role, rating and phase |
| 11 Injuries | Current list and fitness | History, workload, before and after |
| 12 Fair play | Match days, exchanges | Points set and approved by an admin |
| 13 Qualification | Saved forecasts | History chart, biggest changes, table and run rate by round, unlikeliest wins |
| 14 Clutch | – | Win chance, win % added, pressure, impact score |
| 15 Awards, 21 Hall of Fame | Official awards, League Seasons | 20 leaders, 13 playful awards, movement and market records |
| 16 Head to head | Players, teams, captains | Managers, rivalries, one page for any two |
| 17 Statsguru | Stats filters | 32 things to group and filter by, 8 ranges |
| 18 Game IDs | Set when a match starts (existing), shown in lists (PR #701) | Copy, share, and the bot's fixtures, results and live answers |
| 19 Mini App, 20 Commands | Stats HQ | Pages and commands above |

## What still isn't recorded

These can't be shown for past matches. To show them in future, the game has to save:

| Missing | What to save |
| --- | --- |
| Chance of winning the title | Each saved forecast holds places such as *Playoffs*. Add a *Champion* figure to the same forecast after each result |
| Fatigue on a match day | Each player's fitness figure on the scorecard. The pages show overs, balls and matches played instead |
| Fielding mistakes other than drops | A fielder on each misfield and overthrow |
| Body part of an injury | Its own field. The injury type is grouped as it was written |
| A second attempt at a simulated match | The first game's ID beside the new one. A fixture holds one game ID, so after a replay it shows the new game |

Older seasons have fewer records: some have no ball-by-ball data, tosses, managers or drops. The reports use what there is and say how many matches that is.

## CMU GPT

It is deliberately not used here. Statsguru understands plain English words by matching them with names and values in the tournament, so its figures can't be made up and nothing is sent to an outside service. Questions in other languages need CMU GPT to translate a question into Statsguru filters. That is a sensible next step, but it sends the question to that service, so it is the owner's decision.

## Roadmap

1. Done: one set of rows, Statsguru, reports, conditions, comparisons, pages, commands, Fair Play approval, tests.
2. Next, if wanted: a *Champion* chance in each saved forecast, fitness on the scorecard, questions in other languages.
3. Later: a picture designed for each report. Today a bot answer is drawn with the tournament's own board style.

## Tests

`tests/test_stats_platform.py` recounts figures from the raw saved scorecards without using the platform's code, and checks every filter against its group. `tests/test_stats_reports_bot.py` covers the commands. Run them with `python -m pytest -q --asyncio-mode=auto tests/test_stats_platform.py tests/test_stats_reports_bot.py`.
