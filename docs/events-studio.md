# CMU Event Studio

For new Live Events with Solo and Multiplayer registration, tournament objectives, and a claimed-star reward road, see [Live Events 2.0 staging and migration](event-operations.md#live-events-20-staging-and-migration). The fixture-objective workflow below describes legacy campaigns and standalone challenges.

## Checkout and integration

The clean workspace initially checked out `89e4e87`. GitHub main had advanced by 81 commits to `f207918`. Events Studio was ported to and verified against that newer base. `admin.py` serves the authenticated Flask panel and Telegram MiniApp. The legacy `/events` screen in that panel configures economy multipliers. `website.py` serves the franchise site.

- The bot uses `bot.py` and the Telegram JobQueue. The MiniApp loads `templates/webapp.html` and authenticates API requests with `admin._webapp_auth`.
- The database uses SQLAlchemy sessions from `database.get_session` and additive table creation in `database.init_db`. The deployment path supports PostgreSQL and development supports SQLite.
- Core cricket runs through `services.cipl_match.simulate_over` and `engine.ball_outcome.calculate_outcome`. Shared XI rules and bot captain policies are in `services.xi_rules` and `services.bot_captain`.
- The ordinary Approach path includes dramatic scenario scripting, chase steering, scoring floors and ceilings, pressure-dependent finishing adjustments, and tournament result overrides. Official play needs an explicit opt-in execution path that excludes those controls.
- ODI uses the existing `services.odi_approach` adapter and the measured reference validated by `engine.realism.odi`. Published ODIs pin the tuning settings, engine version and reference hash.
- Ordinary match finishing grants standard rewards and activity through the existing handlers and `services.match_rewards`. Events settle their wallet rewards independently. Eligible Community XP uses the shared hooks and XP ledger.

## Implementation plan and risks

First register separate tables and a validated revisioned draft format. Build deterministic schedule, objective and reward generation before connecting publish. Freeze team snapshots and bound liability at publication. Then wire personal campaigns to a server-owned Approach state, with idempotent launches, versioned over commits and immutable results. Add bounded Moment continuations after full matches work. Expose the same service in Telegram and the MiniApp, then verify deadlines, wallet claims, recovery and ordinary game regressions.

The main risks are concurrent starts and finalization, randomness changes on restart, incomplete bowling quotas, stale generation, and wallet settlement during external activity. Serialize writes with PostgreSQL row locks or SQLite's writer lock, pin the match policy and private seed, version each committed over, validate fixture dependencies and legal bowler choices, and settle amounts and receipts in one database transaction.

## Author and publish

A draft is laid out as ten steps, and the nav along the top is also the progress
indicator: it marks the step you are on, the ones you have visited, and any step holding
a field the browser refused. Save Draft stores the current step. Save & Next stores it
and advances when that step is complete. The last completed step and the resume position
persist across devices. Nothing is published until the last step.

1. Open **Event Studio** in the authenticated admin navigation or visit `/events/studio`, and select **Create New Event** with a new slug. A draft can also start as a duplicate of an existing event or from a pasted JSON export.
2. **Event & league.** Choose the event type, match format, banner and description. Pick a Challenge League and select **Import teams and squads**: it fills the team table with each active team's name, short name, logo and colours and each squad's master card IDs, and takes the league's overseas rules with it. Edit any of it afterwards — this is the draft's own copy and never writes back to Challenge Data. Add a player by typing a name: the picker searches active master cards and stores the card ID, which remains the source of every rating. Challenge Data holds no ground for a team, so a home stadium is typed here rather than imported. Teams and squad CSV can still be imported, and both lists are editable as JSON under the same step.
3. **Dates.** Pick the start and end from the calendar and clock, with the timezone they are read in, and the reward claim expiry. The step reports how long the event runs. A local time that crosses a daylight-saving boundary needs an offset-aware ISO timestamp instead: enter it in the full configuration on the Advanced step and that field becomes a text box showing it. There is no registration cutoff to author — see below.
4. **Schedule.** Choose a schedule type — round robin, double round robin, 1.5 round robin, group stage, knockout, double elimination, bilateral series, survival ladder, Manual Fixture Builder or JSON Schedule — and only the settings that type reads are shown. Choose a playoff bracket: no playoffs, top 2 direct final, top 4 semi-finals, top 4 IPL style, top 6 knockout, top 8 quarter-finals, or custom, where you author the rows yourself. Set the round interval, match deadline duration, grace, minimum rest between matches, playing days, blackout dates and maximum fixtures per day.
5. Select **Generate Schedule**. It writes fixture keys, round numbers, opening times, deadlines, stadiums, pitches and weather, and shows the result in five views: an editable fixture table, a calendar, round by round, team by team, and the playoff bracket. The step says whether the whole schedule fits inside the event window. **Shuffle Fixtures** re-seeds which teams meet when. **Auto Fix Schedule** tightens the round interval and then the match window until the fixtures fit — it never changes the event's own dates, and says so plainly when no interval fits. **Lock** on a row pins it against the next generation. Use **Save Schedule** to apply the preview. Changes to saved fixtures require confirmation.
6. **Participation.** Three independent checkboxes — Solo, Team (multiplayer) and Own Roster — over the two lists the configuration stores. Set the maximum participants, registration window, minimum human managers and early start.
7. **Match rules, Objectives, Rewards, Features.** AI difficulty, Impact Player, AI manager personalities, the points table, the objective table with **Auto Generate Objectives**, the Free and Diamond reward tables with **Auto Generate Rewards**, Event Pass milestones, and the per-event feature toggles. For a Moment or standalone boss, enable just the `tournament_team` track and author two teams with the playable team first.
8. **Advanced** holds the whole configuration as JSON, the per-fixture overrides, and a collapsed example for every JSON field. It is the one source of truth: every control on every step reads and writes it, so an export is exactly what the steps produced. Select **Auto Build Event** at the top for schedule → objectives → rewards in one run; each records its generator version and digests, fields edited after generation are preserved by default, and fixture `locks`, reward `reward_locks` or `objectives_locked` keep them even when replacing unlocked edits.
9. **Review.** A checklist of everything that still stops the event from being published, each with a **Fix** button that opens the right step, then a summary of the event, teams, fixtures, duration, modes, objectives, maximum stars and maximum reward expenditure. The checklist reads the last saved draft; **Validate Event** checks what is on the screen; **Publish Event** publishes the last *saved* revision, so save first. Publication snapshots the legal XI, eligible squads, engine identifier, ground reference, objectives and reward policy. Draft copies omit the published snapshot and campaign records. **Launch announcement** shows the post for the Official GC (banner, dates, format, entry, top rewards, Join button) and can send it right after publishing or when the event opens; it is off unless chosen. After publishing, the same post can be sent, tried again or cancelled from the event's page. The bot sends it once; a delivery Telegram does not confirm is reported, not repeated. **Run it again** on a published event makes a new draft with a new start date; every match, the end and imported match times move by the same amount and keep their time of day. **Player Preview** opens the event in the Mini App's own screen, as a new player sees it right after it opens; nothing is saved or sent. A published event also has **Matches** (find a player's match or the stuck ones; Retry, No Result, Extend and Save Times sit beside each) and an **Event report** (joined, played, finished, earned, claimed, and what was paid).

### Settings

**Settings** on the events page turns Event Studio, each format and play with friends on and off. No server variables are needed.

### Real Series: a real schedule in one step

On the events page choose the league the squads come from, paste the real schedule and press **Check schedule**, then **Create event**. The teams are read from the schedule, two or as many as sixteen.

```json
[
  {"date": "2027-02-10", "time": "19:30", "home": "India", "away": "Australia", "stadium": "Wankhede Stadium"},
  {"date": "2027-02-12", "time": "19:30", "home": "Australia", "away": "India", "stadium": "Eden Gardens"},
  {"date": "2027-02-15", "name": "Final", "home": "1st", "away": "2nd"}
]
```

- `time`, `stadium`, `name`, `pitch`, `match_no` and `winner` are optional. Times are India time; without one a match opens at 10:00. `"match": "India v Australia"` works in place of `home` and `away`.
- For knockout matches write a place in the table (`1st`) or `winner of 5` / `loser of Semi-final 1`.
- A match opens at its real time and stays open until half an hour before the next match day, seven days at most, and two days for the last one. A match that is not played in that time is lost.
- A stadium that is not in Stadium Data is shown by name. A match without one gets a ground from Stadium Data.
- **Move the first match to** moves an old series to new dates with the same gaps.
- Players pick **Play solo** (AI plays the other teams) or **Play with friends**: they take one team and send an invitation. Friends can join until the first match opens, a week at most; AI takes any team that is left. Joining closes when the first match closes.
- **Real results** on the published event, or `"winner": "India"` in the schedule, says who won in real life. Players see it beside their own result, with "You changed history!" when it differs. It changes no match, table or reward.

### Schedule types and playoff brackets

A playoff slot is never a team: it is a reference the official final standings resolve
(`rank:1`, `group_rank:a:1`) or an earlier playoff fixture does (`winner:qualifier`,
`loser:qualifier`), so qualified teams advance from results rather than anyone
re-authoring the bracket. The brackets live in one table in
`services/event_studio_schedule.py`:

| Bracket | Teams | Fixtures |
| --- | --- | --- |
| Top 2 — direct final | 2 | Final |
| Top 4 — semifinals | 4 | Two semi-finals, final |
| Top 4 — IPL style | 4 | Qualifier 1, Eliminator, Qualifier 2, final |
| Top 6 — knockout | 6 | Two eliminators, two semi-finals, final |
| Top 8 — quarterfinals | 8 | Four quarter-finals, two semi-finals, final |
| Custom | — | None generated; your own rows stand |

The two halves combine either way round. An automatic league takes custom playoffs:
choose **Custom playoffs** and author the rows, and generating the league keeps them like
any other manual fixture. A custom league takes an automatic bracket: choose the
**Manual schedule** type with a bracket, and your authored league rows keep their own
keys, slots, timings and grounds while only the bracket is written and timed, from the
first date clear of the league.

JSON Schedule accepts a list of two-team pairs or fixture objects. Team keys, full
names and short names are resolved against the draft's Team Reference Table. Missing
timestamps use the event dates and scheduling rules. Choose Custom JSON Playoffs to
upload or paste a separate playoff list. A row can use standings or group ranks and
the winner or loser of an earlier playoff fixture. Each editor can validate, export,
or download a template.

A 1.5 round robin plays every pair once, then a balanced subset again with home and away
reversed, so team totals differ by at most one game. Leave **League games per team** empty
for the default halfway point between one and two round robins, or set it to the average
you want.

### Entry, awards and the Star Shop

**Entry** is free and open unless the Participation step says otherwise. A fee in coins,
gems or both is charged in the same transaction that reserves the seat, with a
conditional update per asset as the final affordability check, so an entrant who cannot
cover the whole fee pays none of it and gets no entry; switching franchises afterwards
never charges again. A membership requirement is checked against the *active* tier, so a
lapsed subscription does not admit anyone. One entry per user per event is a database
constraint on `studio_participants` and `studio_event_enrollments`, not a setting; a
repeating event gives one entry per edition.

**Tournament awards** are paid once when a tournament finishes, decided by the same
Honour Board snapshot players are shown, so a reward can never disagree with the
published record. They need the Honour Board enabled. Each award has its own reward
source, and settlement skips what a participant already holds, so finalizing twice
changes nothing.

| Award | Won by |
| --- | --- |
| Champion, Runner-up | The snapshot's champion and the side it beat |
| Playoff qualification | Reaching any playoff-stage fixture |
| Tournament completion | Still holding a seat when the tournament finished |
| MVP, Player of the Final, Winning Captain | The manager whose franchise fielded them |
| Orange Cap, Purple Cap, Most Sixes, Most Fours | The manager whose franchise fielded them |
| All objectives completed | Every objective's stars claimed |
| Fair Play | Played, and never recorded as the offender on a forfeit |

Awards are **cumulative** by default — a manager is paid every award they win — or
**exclusive**, paying only the most senior, in the order of the table above. Each award
has a Free and a Diamond track, and Diamond may never pay less than Free. Packs and cards
attach through the same `free_items`/`diamond_items` lists the Event Pass uses.

**The Star Shop** sells rewards for claimed stars. Spending never reduces
`claimed_stars`: that stays the historical total the Event Pass unlocks against and the
leaderboard ranks by, and what a player spends is recorded as purchases in
`studio_star_purchases`, so the balance they can spend is the difference. Buying can
therefore never cost someone a milestone they had already reached or a place on the
board.

Each entry has a name, a star cost, a type (coins, gems, Quest Points, a pack, a specific
card, or a random card filtered by rating range, version, country, category and gender), a
maximum per player, and a total stock across the event — `0` means unlimited. An entry
can be sold to everyone, to Free players only, or to Diamond members only. A random
card's pool is pinned at publication, so it draws from a fixed set however the catalogue
changes afterwards.

A purchase is bounded three ways under the event row lock: the player's own balance, the
per-player maximum, and the event-wide stock. What it hands over becomes an ordinary
competition reward, claimed through the usual path with its usual roster and pack
capacity checks. Packs and cards the shop can sell count against the event-wide pack and
card caps on the Rewards step, so publishing a shop that could exceed them is refused.

The Event Pass and the Star Shop are independent: enable either, both or neither.

Stadium Data (`/conditions`) groups its grounds into one collapsible per country, so an edit to a country's grounds does not mean scanning the whole list. The country is free text on a ground, with a list of the spellings already in use; spellings are folded when grouping, so `UAE` and `United Arab Emirates` stay one country.

Team JSON accepts the Challenge Data field names, for example:

```json
{"teams":[{"team_name":"Harbour XI","short_name":"HBR","primary_color":"#1d4ed8"}]}
```

A squad import replaces the listed teams' squads after preview. Its CSV headers and one illustrative row are:

```csv
TEAM NAME,PLAYER NAME,VERSION
Harbour XI,Example Player,Base
```

Minimum rest between matches (`schedule.min_rest_minutes`) applies to every schedule type, and defaults to 0 so a draft or published revision saved before it existed schedules and validates exactly as it did. The Weekend Championship template keeps its own `rest_minutes`, which packs rounds into a two- or three-day window; where both are set, the larger applies.

For a repeatable eight-team test cup select `round_robin` with two legs and `top4` playoffs. The generator produces 56 league fixtures and four playoff fixtures. Use a closing date that accommodates the final grace period. Group events use a mapping such as `{"a":["team-1","team-2"],"b":["team-3","team-4"]}` and `qualify_per_group` in the schedule settings. The survival ladder uses the first team as the playable side.

**Maximum participants** (`max_users`) is a hard limit: joining closes when that many players are in, so the maximum payout on Review holds. Tick **Unlimited players** (`unlimited_players`) to let anyone join while the event is open; the payout is then an estimate for that many players, and pack or card rewards without a stock are refused. An event published before this setting keeps its old rule: a shared tournament stops at `max_users`, a personal campaign, Moment or Boss Battle does not. On a published event the limit can be changed under **Operations**; it never goes below the players who already joined, and going over the budget needs a confirmation. The rules live in `services/event_studio_seats.py`. There is no enrollment deadline to author. Joining also closes on its own: a Live Event takes players until its first fixture deadline, because a campaign's fixtures are written when someone joins and carry the published deadlines, so a later joiner would be handed a fixture they could never play; a Moment or Boss Battle has no fixtures and takes players until it closes.

Conditions are per fixture, not per event. Generating a schedule draws each fixture's `pitch`, `venue` and `weather` — the pitch from the surfaces the format's pinned reference models, the venue from Stadium Data, narrowed by `schedule.venue_countries` when that is set, and the weather from the pitch report's list. The draw is reproducible from the draft itself, so regenerating an unchanged draft gives the identical grounds; changing `schedule.seed` re-rolls every one. A standalone Moment or Boss Battle has no fixtures, so its one ground is drawn onto the event. Editing a fixture's ground by hand keeps it on the next run, as with any other authored field, unless **Replace unlocked manual edits** is selected.

A manual fixture row contains `key`, `home`, `away`, `round`, `stage`, `opens_at`, `deadline`, `grace` and optional `source`, `locks`, `pitch`, `venue` and `weather`. With the `manual` preset a whole tournament can be authored this way, each fixture carrying its own ground. Fixture overrides use the fixture key. They can set `pitch`, `weather`, `venue`, `difficulty`, `objectives` or `rewards`, and an override beats the fixture row's own ground. A fixture may use different objectives with the same maximum stars. Bracket slots accept earlier `winner:<fixture>`, `loser:<fixture>`, `rank:<number>` and `group_rank:<group>:<number>` dependencies. JSON exports contain only versioned design inputs.


## CIPL match integration

An official match uses a durable `event-<id>` link. After toss and launch, the stored checkpoint contains the enrollment, fixture or attempt, published revision, squad keys, format, chosen difficulty, reward tier and deadline. Shared CIPL validation handles bowler, bowling approach, batting approach and incoming-batter choices. Teams alternate innings via the standard CIPL transition. CIPL Arena handles playback, delivery chips, match effects, chase comparison and the scorecard. The Events panel shows objectives, stars, points and reward eligibility.

Set **AI difficulty override** to Easy, Normal, Hard or Hard++. A fixture can override the event's setting. The result model is shared across difficulties. Hard++ changes the AI's choice of legal XI and its tactical planning. T20 uses the ordinary CIPL probability model selected at publication. A deployment using the measured T20 model pins its baseline and tuning in the event revision. ODI pins the existing 50-over model. Official play disables scenario scripting and result steering. Impact Player is opt-in for full T20 fixtures.

## Delivery status

- **Studio.** Drafts, Challenge Data copy and imports, generation previews, publishing, manual overrides, activity, deadline extensions and audit.
- **Official play.** Personal tournaments, T20 and ODI, resume across Telegram and the MiniApp, immutable terminal results, knockout and survival progression.
- **Challenges.** Bounded segments and chases from recorded or generated checkpoints, Boss Battles, attempt limits and daily or weekly editions.
- **Progression.** Objectives, standings, player statistics, track leaderboards, trophies, wallet claims, optional Community XP and fixture reminders.
- **Rollout.** All publishing switches default off. Own Roster requires a separate Hard++ evaluation switch. The operations runbook records measurements and known limits.

## Quick Tour missions

Quick Tour creates a personal campaign. Select a league and verify team numbering.
Choose Easy, Medium or Hard objective difficulty to set automatic win, batting
and six-hitting goals. A chase-adjusted batting goal is capped at the actual chase
target. Custom goals take precedence. Three independently met goals earn one
star each, even if the match is lost. For explicitly timed matches, the end is
a hard cutoff. Local times are IST unless an offset is provided.

Upload a match list, or include event missions in an object:

```json
{
  "matches": [
    {
      "match": 1,
      "home": 1,
      "away": 2,
      "start": "2027-01-01 10:00",
      "end": "2027-01-01 23:59",
      "objectives": {
        "home": ["beat:2", "player_runs:Rohit Sharma:50", "player_wickets:Jasprit Bumrah:2"],
        "away": ["win", "batter_runs:50", "bowler_wickets:3"]
      }
    }
  ],
  "event_missions": [
    {"goal": "beat:2", "team": 1, "reward": {"coins": 100}},
    {"goal": "player_runs:Rohit Sharma:500", "team": 1},
    "three_star_matches:1"
  ]
}
```

Team numbers refer to the displayed order. Generic match lists apply to both
teams; flat lists containing named players or `beat:N` apply to the home team.
Use an object with home/away arrays to specify each side explicitly. Resolve
unambiguous player names within the relevant squad, and freeze the card IDs
on publication. Player selection still matters: omitting the named player
from the XI means the mission cannot be completed.

Available match codes: `win`, `beat:N`, `runs:N`, `chase_runs:N`,
`boundaries:N`, `wickets:N`, `sixes:N`, `batter_runs:N`,
`bowler_wickets:N`, `player_runs:Name:N`, `player_wickets:Name:N`,
`powerplay_runs:N`, `death_runs:N`, `partnership:N`, `restrict:N`
(at most N opponent runs), `win_balls_left:N`, `economy:N` (full bowling
quota, at most N runs conceded), `dismiss_under:Name:N` (opposing
batter dismissed strictly below N), `allrounder:Runs:Wickets`,
`powerplay_no_wickets` and `finisher_runs:N` (No. 6 or lower).

Event mission codes: `beat:2,3`, `runs:N`, `player_runs:Name:N`,
`player_wickets:Name:N`, `single_batter_runs:N`,
`single_bowler_wickets:N`, `win_streak:N`, `sixes:N`, `centuries:N`,
`different_fifties:N` (50+ includes centuries), `beat_all`
(all scheduled opponents), `three_star_matches:N`, `undefeated`
(complete all personal matches with no losses, ties permitted).
Use a numbered `team` to scope event missions. Named player missions are
automatically scoped to the player's team. A specific opponent mission is
not shown to a participant playing as that opponent. For a team-scoped beat
mission all targets must be scheduled opponents.

Event missions are tracked separately from match stars and may award an
explicit coins, gems or quest_points bundle once per enrollment through the
existing claim ledger. Quick Tour reserves worst-case liability across the
maximum participants and shows it for review. Without a reward, progress is
still tracked. Existing multiplayer and tournament objective systems are
unchanged.
