## 2027-01-02: Event Studio, Real Series (on the branch, not merged)

The owner wants live events as in cricket games, "very simple": enter two or more teams, a real schedule by date in JSON with stadiums, and players join solo or ask friends to take the other teams. "Something better interesting".

**Completed**
- Real Series form on the events page: league, pasted schedule, check, create. `services/event_studio_series.py`, `static/js/event_series.js`, route `admin_event_series` (`teams`, `check`, `create`). It makes an ordinary tournament draft (`schedule.preset` `json`, playoffs as `custom_playoffs`).
- Friends can join until the first match opens (`competition.registration_minutes` now 60 to 10080; `_registration_until` in `event_studio_competition.py`). At 60 everything works as before.
- "Change history": new config key `real_results` (default empty), edited after publishing through `StudioAdminState.presentation`, compared in `series.history`. Display only.
- Players see the schedule before joining, in the Mini App and Telegram. "Solo / Team Multiplayer" reads "Play solo / Play with friends". The invitation names the free team.
- The Matches panel field and query `matches` is now `show`: a form field with that name hides the browser's `form.matches()`.

**Decisions to keep**
- Rounds are match days over the whole schedule, not per team: `_round_open` needs every match of an earlier round to be settled, so each round has to close before the next opens.
- Group tables (Group A, Group B) are not supported in this form. "1st" means the one table of the event.

**Pending, offered to the owner**: joining or taking an AI team after the series has started; results posts to the Official GC; festival tokens and shop.

**Tests**: `tests/test_event_studio_series.py` (29). See the entry below for how to run the rest and for the four old failures.

**Settings on the website** (owner: "I could configure from website"): `services/event_studio_switches.py`, table `studio_switches` (made by the normal bootstrap), route `admin_event_studio_settings`. `studio.flag(key)` reads it with a 5 second cache; a switch never saved follows `EVENT_STUDIO_<KEY>`. Tests: `tests/test_event_studio_switches.py` (5).

**Next step**: Test matches in Event Studio (owner asked). Plan: `services/mtest_match.py` (four innings, same Approach picks) inside the existing event state: the innings in progress stays the ordinary flat state, the match around it goes in `state["event_test"]`. Then draws in tables and playoffs, objectives over both innings, scorecards with four innings.

## 2027-01-01: Event Studio, ten improvements

The owner asked what would make CMU Event Studio better, got a list of ten, and said: start with the player cap, the checklist and the launch announcement, then "fix all".

**Status**
1. Player cap: DONE
2. Checklist of every problem before publishing: DONE
3. Launch announcement: DONE
4. Reminders (claims expire soon, on by default): DONE
5. Run it again with new dates: DONE
6. Better events list: DONE
7. Buttons on each match: DONE
8. Less code-like text: blackout dates, venue countries, reminder hours and published fixtures DONE
9. Event report: DONE
10. Player preview: DONE

**Decisions to keep**
- The cap is strict for new events, with an "Unlimited players" box. A revision published before this has no `unlimited_players` key and keeps its old rule, so no running event closes when this is deployed.
- The limit of a published event is kept in `studio_admin_state.presentation` (no new column), never in the pinned revision. `event_studio_seats.current()` applies it.
- Unlimited players and packs or cards without a stock are refused together: their event-wide caps would not hold.
- `validate_publish(..., problems=[])` is the one place for publish rules: without the list the first broken rule raises, with it every rule is written down with the wizard step that fixes it. Do not write a second copy of the rules for the checklist.
- `operations.step_problems` finds the steps whose fields can not be saved, trying a step again when it depends on a later one.
- Launch post: new table `studio_announcements` (made by `create_all`), one row per event, `services/event_studio_announce.py`. The website only queues; the worker sends it to the Official GC. An unconfirmed delivery is never repeated by itself. It is offered, never on by default.
- Reward reminder: new table `studio_claim_notices`, `services/event_studio_claim_notices.py`, one private message per player and event, `notifications.claim_hours` (24, 0 is off). `notifications.enabled` is on for a draft made with New Event or Quick Tour; `defaults()` stays off, so old drafts and imports keep their choice.
- Short lists in the editor use `data-value-type` `numbers`, `dates` or `names` (commas), with an optional picker `data-list-add="<path>"`.
- Run it again: `services/event_studio_rerun.py`. Dates move on the event's own clock, so a match keeps its time of day over a daylight saving change. `competition_operations._config` (weekly rotation) still moves by UTC and was left alone.
- Matches, events list numbers and the report: `services/event_studio_report.py`. The forms that asked for a match ID are gone; the POST actions are the same, plus `retry_match` for one personal match (`play.retry_game`). The report is made only when asked (`?report=1`).
- Player preview: `services/event_studio_preview.py` publishes the draft inside the request's transaction, reads the Mini App views and always rolls back. SQLite keeps a savepoint that is the first write of a transaction, so the event ID is written normally first; `tests/test_event_studio_preview.py` reads every `studio_` table back through a second connection to prove nothing is saved.
- Tournament awards were never part of the budget check. Review now says what they can add; the check itself is unchanged, so old drafts still publish.

**Modified files**
- New `services/event_studio_seats.py` (limit, places left, check, change). `event_studio.py`, `_play.py`, `_competition.py`, `_operations.py`, `_awards.py` (`liability`), `_admin.py`, `competition_universe.py`, `handlers/event_competitions.py`, `static/js/events_hub.js`, `static/js/event_studio_admin.js`, `templates/admin_event_studio.html`, `docs/events-studio.md`, test files. New `services/event_studio_announce.py`, `tests/test_event_studio_announce.py`; `models_events.py`, `event_studio_worker.py` (launch posts and reminders; a failure in one does not stop the other jobs), `event_studio_deletion.py`. New `event_studio_claim_notices.py`, `event_studio_rerun.py`, `event_studio_report.py`, `event_studio_preview.py`, `templates/event_studio_preview.html` and a test file for each; `event_studio_commands.py` (`free_ids`).

**Tests** (`python -m pytest -q --asyncio-mode=auto tests/<file>`, each file alone): all 32 files `test_event*`, `test_live_event*`, `test_competition*`, `test_cricket_portal_competitions`, `test_match_card_event_identity`, `test_button_access`, `test_bot_menu_commands` pass but for the old failures below. Twelve browser tests skip unless `chromium` is on the PATH (`PATH=$PATH:/opt/pw-browsers` here, and the launch needs `--no-sandbox`); run that way, all twelve pass.

**Known bugs, not ours** (the same four fail in a clean worktree of `7adbd33`): `test_event_studio_entry::test_a_membership_requirement_admits_only_that_tier_and_above`, `test_bot_menu_commands::test_every_registered_command_is_published_somewhere`, `test_event_studio::test_tied_odi_and_t20_use_competition_points`, `test_live_event_gameplay_registration::test_official_over_card_matches_ordinary_cipl_and_survives_innings_and_restart`.

**PostgreSQL check** (throwaway PostgreSQL 16, UTF-8, each test in its own schema): announce, claim notices, rerun, report, preview, wizard, deletion, awards, star shop, competitions and `test_event_studio` pass there, except the known `test_tied_odi_and_t20_use_competition_points`. Use a UTF-8 database: with the C locale two deletion tests fail on an emoji.

**Next step**: nothing is left from the ten. Not merged and no pull request: the owner decides. After a deploy, check one real post of a launch announcement; only a stand-in for Telegram was used here.

## 2026-12-31 (7): World Tour, stronger opponents (COMPLETE on the branch, not on `main`)

Pull request #735 is merged. The owner then asked: "Make world tour little hard. Increase Opponent Team / Players Rating".

**Completed**: every one of the 25 sides is 2 to 5 levels stronger, which lifts all its players. More at the start of a ladder than at its end. T20 77, 80, 82, 84, 86, 87, 89, 91, 92, 95; ODI 78, 81, 85, 87, 90, 92, 94, 96; Test 75, 79, 84, 88, 91, 93, 95.

**Modified files**: `services/world_tour/teams.py` (only `Stage.level`), `docs/world-tour.md`.

**Measured** (coach with an XI of 88, old against new levels, same seeds): T20 61% to 52% (103 matches each), ODI 54% to 44% (480 each), Test 46% to 34% (420 each). A first try with two more levels at the top of the T20 ladder gave 40% and was too much for "a little".

**Left alone on purpose**: weekly bosses (a change in the middle of a week would make that week's board unfair, and they are won 21 to 46% of the time), the daily chase, great moments, and the CMU champions, whose ratings are those of the real finals.

**Known limit**: a challenge between friends (`duels.py`) uses the same 25 sides. If one of the two played before the deploy and the other plays after it, the second one meets the stronger side. It is over after seven days at most.

**Tests** (`python -m pytest -q --asyncio-mode=auto <file>`): `test_world_tour_champions` 16, `test_world_tour_game` 34, `test_world_tour_heritage`, `_store` and `test_tournament_only_guard` 71, `test_world_tour_telegram` and `test_button_access` 59, all pass. Not tried on a live Telegram chat.

**Next step**: a pull request when the owner says yes, then deploy the main bot.

## 2026-12-31 (6): approach boards, one way to count overs (COMPLETE, not merged)

The owner found the overs on the approach pictures confusing: the header said `OVER 17/20` (the over about to start) while the table under it said `16.0/20`, and "LAST OVER" could mean the previous over or the final one.

**Completed**, on all four boards (Season 7, league, ISPL, 3TC)
- The header shows overs bowled, as the table does: `OVERS 16.0/20` (new view field `ov`, from `cm.format_overs`).
- The previous over goes by its number (`OVER 16`, 13 runs). The final one is `FINAL OVER`. "Death overs" is now "DEATH", for room.
- On the Season 7 and league boards every pick names the over it is for: `PICK YOUR BOWLING PLAN FOR OVER 17`.
- `VERSION` went up on each board, so pictures named before this deploy are not drawn again.

**Modified files**: `services/cipl_card_image.py`, `services/s7/board.py`, `services/s7/preview.py` (sample view), `services/ispl_card_image.py`, `services/threetc_card_image.py`, and their four test files. The World Tour board already counted overs bowled and is unchanged.

**Tests** (`python -m pytest -q --asyncio-mode=auto <file>`): `test_s7_graphics` 63 (62 before), `test_cipl_card_image` 40 (39), `test_ispl_card_image` 28 (28), `test_threetc_card_image` 22 (22); `test_cipl_card_rich`, `test_cipl_approach` and `test_threetc_play` 185; `test_world_tour_telegram` and `test_world_tour_game` 61. All pass. Boards were also drawn and looked at.

**Known bugs**: none new. On the league board a long line under the bowler's name can be cut (`ECO...`); it was like that before. Not tried on a live Telegram chat.

**Next step**: merge when the owner says so, then deploy the main bot.

## 2026-12-31 (5): World Tour, CMU Heritage (COMPLETE, pull request #735 open)

The owner sent a file with the champions of CMU Cup seasons 1 to 6 (elevens of the finals, ratings, results, stars, managers). They are now six sides to beat: `/worldtour heritage`. Guide: `docs/world-tour.md`, "CMU Heritage".

**Completed**: chapters that open one after the other, 20 overs, three stars each, coins, a pack and 20 gems for all six, three badges (27 now), pages, both pictures with season badges, history and My tour.

**Decisions to keep**
- Every name, result, figure and rating is from the owner's file; a script compared them all. Never add a "fact" that is not in it. `Stage.heritage` stops `build_xi` from moving the ratings.
- Not in the file, so chosen here: each side's captaincy style, one trait for the star of the final, the star goals, the colour of Pir Panchal (pine green), an Even pitch (as in all six finals), and batting/bowling details of Shafali Verma, Renuka Singh and Shamar Joseph, who are not in `data/players.json`. An all-rounder's overall is a point above their better skill, as on the bot's cards.
- The Impact Players of seasons 5 and 6 are in the story and do not play.
- Heritage stars are not world table stars.

**Modified files**: new `services/world_tour/heritage.py`, `tests/test_world_tour_heritage.py`; `teams.py` (`Stage.heritage`, colours, badge), `game.py` (`stage_of`), `rewards.py` (`settle_heritage`), `store.py` (slot `heritage`), `views.py`, `handlers/world_tour.py`, `badges.py`, `cabinet.py` (nine badges a row), `look.py`, `board.py`, `picture.py`, `tools/calibrate_world_tour.py` (`--heritage`), docs. No new table.

**Tests** (`python -m pytest -q --asyncio-mode=auto <file>`): `test_world_tour_heritage` 13, `test_world_tour_champions` 13, `test_world_tour_store` 24, `test_world_tour_game` 34, `test_world_tour_telegram` 27, `test_button_access` 32, `test_tournament_only_guard` 34 pass.
- Balance, coach with an XI of 88, 39 matches each: S1 53%, S2 58%, S3 46%, S4 33%, S5 38%, S6 35% won. One S4 star goal was made easier after this run.

**Known bugs**: none new; the old failures are listed below. Not tried on a live Telegram chat.

**Review of #735, all five points fixed before the merge** (`champions.py`, `store.py`, `habits.py`, `game.py`, `views.py`, handler; three new tests, `test_world_tour_champions` is now 16)
- A saved match against a champion who has left the throne: "Continue your match" is on the Champion XIs page.
- An old Continue button after giving up shows "Match given up" and no error (`names` stays in the row).
- An old match can not write into an attempt whose number was given out again after a reset.
- Giving up locks the match before the throne, as the end of a match does, so two taps can not block each other. Reviewed in the code, not tried on PostgreSQL.
- Only bowlers the captain picked are learned, not the coach's.

**Film**: an 86 second announcement film and a playable page of it were made for the owner. Neither is in the repository; nothing in the bot depends on them.

**Next step**: the owner asked for pull request #735 (entries 4 and 5) to be merged. Then deploy the main bot, and post the film after that. Next idea: International Tours. Season 7's champion is one more entry in `heritage.CHAPTERS`.

## 2026-12-31 (4): World Tour, champion XIs ("Become the Boss") (COMPLETE, pull request #735 open)

Pull request #733 (World Tour itself) is **merged** into `main` as `67297a5`. The owner then sent a list of ten ideas for "World Tour 2.0". The first one, Become the Boss, is built. Guide: `docs/world-tour.md`, "Champion XIs".

**Completed**
- A captain with any cup puts their XI on a throne (`/worldtour throne`), with a home pitch. Others challenge it (`/worldtour champions`): ten overs, own XI, bat first, one attempt a day against each champion. A tie or giving up is a defence.
- The side plays the way its captain plays: `habits.py` counts the plans a captain taps in each phase and who bowls when. Ratings are never changed.
- A private message to a beaten champion, at most one a day, with "Challenge back" when the winner has a throne. Three new badges (24 now). Both pictures wear both captains' colours.

**Decisions to keep**
- The owner of a throne earns no coins, and a challenger is paid for one win a day (1,500): second accounts would farm anything more.
- An attempt is a row (`world_tour_sieges`) written before the first ball. Leaving a match unfinished keeps the slot busy; giving up is a defence.
- A captain is only put on a throne when they ask.
- `habits.TRUST` is how closely the side follows its captain. Copying the bowling plan 80% of the time made a side that always attacks lose 81% of level matches (150 played), so bowling is .4 and batting .75. Now the coach wins 40 to 65% against five one-sided styles (100 each; 41% against a captain nobody knows).

**Modified files**
- New: `services/world_tour/champions.py`, `habits.py`, `tests/test_world_tour_champions.py`. Two new tables in `models_world_tour.py`: `world_tour_thrones`, `world_tour_sieges` (made at start).
- `game.py` (habits), `store.py` (slot `throne`, settle, give up), `views.py`, `handlers/world_tour.py`, `badges.py`, `cabinet.py` (eight badges a row), `look.py`, `board.py`, `picture.py`, `rewards.py`, `user_reset_service.py`, `tools/calibrate_world_tour.py` (`--throne`), docs, `BOT_COMMANDS.md`, `command_catalog.py`.

**Tests** (`python -m pytest -q --asyncio-mode=auto <file>`): `test_world_tour_champions` 13, `test_world_tour_store` 24, `test_world_tour_game` 34, `test_world_tour_telegram` 27, `test_button_access` 32, `test_tournament_only_guard` 34, `test_ispl_card_image` 28, `test_fixture_delete_and_user_reset` 8 pass. The champions (11 of 13, the two without a database left out) and store tests also pass on a real PostgreSQL 16, with 14 matches against two champions finished at the same moment and every one counted.

**Known bugs**: none new. `test_admin_fixture_delete_and_reset` 1 and `test_bot_menu_commands` 1 fail as before (see the entries below). Not tried on a live Telegram chat.

**Pending ideas from the list**: International Tours, Rewrite your history, a rival that adapts, tour events, exclusive cards, a tour story, a community World Cup, a map.

**Next step**: see the entry above.

## 31 Dec 2026 (3): owners use their own picture for a player

The user asked that each team owner can add an own photo by replying to a PNG with a command and the player's name, and said "Ok do" to:
preview first, admin approval before it goes live, a button in Stats HQ too, and the picture belongs to that team only.

**Decisions to keep**
- A drawing gets the team's jersey; a real photo is shown as it is and **never** gets a jersey. The owner says which it is, the admin can correct it ("It is a real photo: approve without jersey").
- Nothing is on a card before an admin approves it. No credit line for an owner's picture.

**Completed**
- Stats HQ bot: `/playerphoto <name>` (reply to a PNG file, or as its caption), `... remove`; Mini App: My club > Shirts and pictures.
- Main bot: a job sends new pictures to the approval reviewers (same people as for team logos); buttons Approve, Approve without jersey, Reject with a reason. Website: Players and jerseys > Pictures from team owners. Stats HQ tells the owner.
- `kit.measure_any` finds the neck of a drawing of any make and cuts off shoulders.

**Modified files**
- New: `services/own_pictures.py`, `handlers/stats_pictures.py`, `handlers/own_pictures.py`, `tests/test_own_pictures.py`. New table `team_player_pictures` (`models.py`, made by `create_all`; Stats HQ works without it until the main bot has started once).
- `services/player_art.py` (the index knows the live pictures), `services/s7/kit.py`, `link.py`, `players.py` (preview card), `services/shirts.py`, `services/stats_hub/media.py`, `graphics.py`, `web.py`; `bot.py`, `stats_bot.py`, `handlers/stats_bot.py`, `services/button_access.py`; `admin.py`, `templates/admin_tournament_players.html`; Stats HQ `shirts.js`, `app.js`, `club.js`, `style.css`.

**Known bugs**: none new. Old failures seen in this run, same as in earlier entries: `test_admin_fixture_delete_and_reset` 1, `test_bot_menu_commands` 1 (commands of the main bot, none of ours), `test_card_identity` 1, `test_franchise_command_migration` 1, `test_match_summary_delivery` 4, `test_stats_fairness` 1.

**Tests** (each file alone, `python -m pytest -q --asyncio-mode=auto <file>`): `test_own_pictures` 19 (new), `test_player_jerseys` 17 (its Node screen test now covers the picture too), 63 files in all with only the old failures. The Mini App page (390 and 340 px) and the website section were used in a browser on a local copy; the Telegram side was tested with stand-ins, not with a live bot.

**Pending**: a pull request, when the user asks for one. Deploy the main bot and website first (it makes the table), then Stats HQ.

**Next step**: ask the user whether to open and merge the pull request.

## 31 Dec 2026 (2): World Tour, the 13 improvements

The user asked for ideas to make `/worldtour` better, then for all 13 of them. Order: the picture (1 to 4), the match screen (5 to 7), scenarios, weekly boss and daily streak (8, 10, 11), challenge a friend (9), trophy cabinet and badges (12, 13).

**Completed: the picture and the match screen**
- Picture: a badge for each historic side (country and year) in its own colours; the captain's crest, colours and the player's portrait; a band with stars, coins, side number and the Super Over; gold for a cup; the daily chase has a picture too.
- Match screen: score and target first, then batters, the last over, stars so far; older overs fold away; ball by ball as a fourth speed; partnership, projected score, needed rate; the turning point after the match.

**Decisions to keep**
- `game._chase` gives the chance of a chase with an *average* bowler. The model of the engine reads the bowler in hand as the one for every over left, so the number jumped from 97% to 16% between two overs.
- `_so_far` skips the open innings of a Test while the follow-on is asked: there is none then, and the screen crashed.
- `test_summary_card.generate_test_summary` takes `header_left`, `tagline` and `timeline_tab`; the old values are the defaults, so a `/test` card is unchanged.

**Modified files**: `services/world_tour/game.py`, `teams.py`, `views.py`, `picture.py`, `store.py` (`uid`), `handlers/world_tour.py`, `services/test_summary_card.py`, two test files.

**Known bugs**: none new. One more old failure: `test_match_streak_stats` 3 (the same in a clean copy of `1ce17b9`).

**Tests**: `test_world_tour_game` 34, `test_world_tour_store` 11, `test_world_tour_telegram` 13, `test_scorecard_themes` 61, `test_sim_long` 46, all pass. 140 whole Tests played by a script without an error.

**Completed: great moments, weekly boss, daily streak**
- `/worldtour moments`: ten last-overs scenarios (six from real matches), both sides lent, 1,000 coins for the first win of each. `/worldtour boss`: six sides in turn, a new one every Monday (India time), ten overs, own XI bats first, three attempts, best one on the board, 3,000 coins for the first win of the week. Streak: day 3 1,000 coins, every 7th day 3,000, every 30th a Silver Pack. Evening message for captains who ask for it (19:00 to 23:00 India time, `CMU_WORLD_TOUR_REMINDERS_ENABLED=0` stops it).
- The score and target of a real moment are the real ones; the other side is the nearest one on the tour and the card says so. Keep it honest.
- The boss (`fair=True`) has no hidden luck roll and no weather change, in both innings. An attempt is used before the first ball.
- `store._settle` calls one function for each kind of match (`_SETTLE`). New: `boss.py`, `moments.py`, `reminders.py`, table `world_tour_reminders`, columns `week` and `tries` in `world_tour_results`.
- Measured with `tools/calibrate_world_tour.py --moments` and `--boss --own 88`: moments 10 to 70% (the grade on the card), bosses 21 to 46% an attempt.

**Completed: challenge a friend** (`/worldtour duel`)
- Both captains play the same ten overs (`game.new_short`, same seed for the conditions, no luck roll) against one of the ten T20 sides, with their own XI or with the same lent XI. `services/world_tour/duels.py`, table `world_tour_duels`, slot `duel`.
- In a group the bot posts an invitation with a shared button `wtd:<token>` (`SHARED_CALLBACK_PREFIXES`); elsewhere a share link, `/start wtd_<token>` (`bot.py`). The token is random, so nobody can take a challenge by guessing.
- **No coins on purpose**: a second account would farm them.
- The first to finish is told nothing about the other, and the other only that they have played. Closed lazily after 7 days (`duels._judge`); no job.
- A reset deletes the challenges of the account; a friend who is still playing one can finish it (tested).

**Completed: badges and trophy cabinet**
- 21 badges (`badges.py`), looked at in `store._settle`, kept in `progress["badges"]`; they pay nothing. `/worldtour cabinet` sends a 1080 x 1350 picture (`cabinet.py`).
- Docs: `docs/world-tour.md`, `BOT_COMMANDS.md`, `services/command_catalog.py`. The private bot menu has 99 of 100 lines, so no new menu line.

**Tests of all 13 together**: `test_world_tour_game` 34, `test_world_tour_store` 24, `test_world_tour_telegram` 19. The last two also pass on a real PostgreSQL 16 (a temporary server). 66 related files: only old failures, the ones listed here and below plus `test_card_identity` 1 (the same in a clean copy of `1ce17b9`).

**Pending**: a pull request, when the user asks for one; then a deploy of the main bot (it makes the five new tables itself). Not tried on a live Telegram chat.

**Next step**: see the entry above.

## 2026-12-31 (3) — World Tour: new scorecard and an approach picture (COMPLETE on the branch, not on `main`)

**Asked for:** "I didn't like scorecard. Also have Approach card - Image". Read as: the World Tour scorecard, and a picture on its match card like CIPL, ISPL and Season 7 have.

**Completed**
- The scorecard is redrawn in the flat Season 7 style the owner settled on, with World Tour's own gold and badges, no season mark. The stadium card is gone from World Tour.
- The match card leads with an approach picture in every mode and format. The words fold under it; the HTML fallback is unchanged. Picking a bowler or a pace does not change the picture, so those taps upload nothing.
- One picture an over, never one a ball (asked for after a look at how prime-pitch does it: its smallest step is an over, one picture a tap, choices change only the words). During an over the card is in words. The picture is saved lighter (`brand.jpeg(light=True)`).
- "Your chance" stays between 1 and 99 until the match is over.

**Files**
- `services/world_tour/look.py` (new, shared pieces), `board.py` (new, the approach picture; bump `VERSION` when the drawing changes), `picture.py` (rewritten).
- `views.py` (`MatchCard.lead`), `game.py` (`my_chance`), `handlers/world_tour.py` (the match card is built in a thread), `services/ispl_card_image.py` (`jpeg_for` hands `"m": "wt"` over).
- `services/test_summary_card.py`: back to what `main` has; nothing uses the extra arguments now.

**Tests** (`python -m pytest -q --asyncio-mode=auto <file>`): `test_world_tour_telegram` 27, `test_world_tour_store` 24, `test_world_tour_game` 34, `test_ispl_card_image` 28, `test_cipl_card_image` 39, `test_threetc_card_image` 22, `test_s7_graphics` 62, `test_button_access` 32, `test_scorecard_themes` 61, `test_sim_long` 46, `test_rewind_telegram` 12, `test_tournament_only_guard` 34 pass. `test_bot_menu_commands` 1 failed, 16 passed: the same old failure as in the baseline.
- 133 whole matches in all modes, a picture link checked at every step and 307 pictures drawn: no error; the longest link is 824 of 1,800 characters. Drawing takes under 0.1 s, about 130 to 190 KB.

**Known limits:** not tried in a real Telegram chat. A team name in a script the fonts lack shows as "My XI". The trophy cabinet keeps its own look.

**Pull request:** #733, opened when the owner said yes.

**Next step:** the owner merges #733 and deploys the main bot, then plays one T20 in a private chat, one over and ball by ball, to see how fast the pictures arrive.

## 31 Dec 2026: World Tour, a solo campaign (`/worldtour`)

The user likes `/clubtour` of another bot (iccprime/prime-pitch) and wants something better here. That repository has **no licence**, so only the idea is used: every side, text, number and line of code here is our own.

**Completed** (guide: `docs/world-tour.md`)
- `/worldtour` (also `/wtour`, `/clubtour`): 25 historic sides on a T20, an ODI and a Test ladder, three stars each, cups, five title defences, Triple Crown, one saved match in each format, a daily chase with a board, world table, records, own stats, match history, a drawn scorecard at the end.
- Tables `world_tour_captains`, `world_tour_games`, `world_tour_results` (new only; `init_db` makes them). An admin reset empties them.
- In the slash menu and `/commands`; a tournament-only account can look but not play.

**Decisions to keep**
- A match uses the engines of `/letsplay`, `/odi` and `/test`; nothing about the cricket is decided in `services/world_tour`. World Tour never writes a `Match`.
- `store.act` reads, plays with no database open, then saves only if the revision is the same. The coins are paid in that last transaction, after the user row is locked.
- `new_chase` sets `innings_variance` to 1 and removes weather changes: the engine's hidden luck roll would make the daily board unfair. The luck of the balls stays a captain's own, so taps can not be copied.
- The daily attempt is a row written before the first ball, so leaving can not buy a second one.
- `game._one_over` empties `record_deliveries` and `highlight_log` of the saved state. Checked: the same seed gives the same scorecard with and without this.
- Difficulty is `Stage.level` only. At equal strength the coach wins a T20 or ODI about 40 to 60% of the time (`tools/calibrate_world_tour.py`).
- A pack is given only when exactly one active pack has the name; otherwise it waits in `progress["owed"]`.

**Modified files**
- New: `services/world_tour/` (7 files), `models_world_tour.py`, `handlers/world_tour.py`, `tools/calibrate_world_tour.py`, `docs/world-tour.md`, `tests/test_world_tour_game.py`, `test_world_tour_store.py`, `test_world_tour_telegram.py`, `_world_tour_world.py`.
- `database.py` (registers the tables), `bot.py` (menu line, `register`), `services/command_catalog.py`, `services/tournament_only_guard.py` (`wtr:`), `services/user_reset_service.py`, `BOT_COMMANDS.md`; the two reset tests register the new tables, the two menu tests know the command.

**Known bugs**: none new. Old failures, the same without this work (checked in a clean copy of `1ce17b9`, or in a run before the first change): `test_admin_fixture_delete_and_reset` 1, `test_auction_focus` 1, `test_bot_menu_commands` 1, `test_concussion_substitute` 2, `test_franchise_command_migration` 1, `test_live_event_gameplay_registration` 1, `test_night_outage_fixes` 2.

**Tests** (each file alone, `python -m pytest -q --asyncio-mode=auto <file>`): new: `test_world_tour_game` 29, `test_world_tour_store` 11, `test_world_tour_telegram` 12. All 59 files that read the bot menu, command list, database start, guard, reset or Rewind: only the old failures above.

**Balance** (the coach plays both sides): T20 30 to 60% at +1 strength; daily chases 40 to 70%; Tests are even in a mirror match (40 won, 40 lost, 20 drawn), and strength counts for less there: +8 is about 50% won.

**Pending**: a pull request, when the user asks for one; then a deploy of the main bot. Not tried on a live Telegram chat.

**Next step**: see the entry above.

## 30 Dec 2026 (2): players in their team's jersey

The user asked for jerseys on the players, then sent a ZIP with 299 drawn heads by CREX (transparent background, all 15 squads) and
confirmed that CREX's permission covers the bot, website and channel, and adding jerseys. Guide: `docs/player-jerseys.md`.

**Decisions to keep**
- This repository is **public**, so the CREX pictures are never committed. The admin uploads the ZIP on the website; they live in `stored_assets` only (`data/player_art/...`, also in `.gitignore`). Our own jerseys are in the repository.
- No jersey is ever put on a real photo. Uploaded photos are shown as they are.
- "Artwork by CREX" is under every picture with a drawn head (`brand.credited`), and on Stats HQ pages with faces.

**Completed**
- 15 jerseys (front, collar, back) in `assets/cmu_s7/kits`; head and jersey are put together when a card is drawn, so a player who moves changes jersey by himself.
- On all Season 7 cards with players, the Playing XI (now a face for everybody), Stats HQ tables and Stats HQ faces. A player without artwork: photo, else the back of the shirt with name and number.
- Shirt numbers: filled in, owners change them in Stats HQ (My club > Shirt numbers).
- Website: tournament > Players and jerseys (upload, artist line, squads, post captains / squad / signing). A new captain named by an owner is posted by itself, once for each captain.

**Modified files**
- New: `services/player_art.py`, `services/shirts.py`, `services/s7/kit.py`, `services/s7/players.py`, `static/statshub/shirts.js`, `templates/admin_tournament_players.html`, `tools/build_s7_kits.cjs`, both tests, the guide.
- `services/s7/link.py` (`portrait` takes `who`, `tournament_id`, `close`; `packed`), `brand.py` (credit line), and the callers `award, caps, day, eleven, lineups, moments, rivalry, season, table`, `card_identity.py`, `stats_hub/draft_posts.py`.
- `stats_hub/media.py` (`face` takes the team), `book.py`, `records.py`, `seasons.py`, `views.py`, `graphics.py`, `club.py`, `web.py`; `team_captain.py` (announces); `asset_store.py` (heads are not written to disk); `admin.py`; Stats HQ `app.js, club.js, core.js, style.css`.

**No database change**: numbers are in `challenge_teams.broadcast_branding_json` under `shirts`.

**Known bugs**: none new. Old failures in this run: `test_card_identity` 1, `test_league_seasons_command` 4, `test_match_summary_delivery` 4, `test_stats_fairness` 1, `test_tournament_injuries` 1, `test_tournament_summary_card` 2, `test_tournament_studio` 2, and `test_player_gender` 2 (checked in a clean copy of `origin/main`: the same two fail there).

**Tests** (each file alone, `python -m pytest -q --asyncio-mode=auto <file>`): `test_player_jerseys` 17 (new, runs the number screen in Node too); 184 files in all, only the old failures above. The real ZIP was tried on a local copy of the 15 squads: 299 of 299 saved in a second, every kind of card and page looked at.

**Pending**: pull request #732 is merged into `main`; the owner deploys (main bot and website, then Stats HQ) and uploads the ZIP.

**Next step**: nothing is open. After the deploy the owner uploads the ZIP on Players and jerseys.

## 30 Dec 2026: the next day opens as soon as the day before is finished

The user asked: when Day 1 ends, open Day 2 immediately; the deadlines stay the same.

**Completed**
- `match_days.open_early`, called by the watch (every two minutes): when every match up to the open day is completed, the next day opens. No `closes_at` moves, also not that of the finished day. Only the new day's `opens_at` changes; its old value is kept in `planned_at`.
- It waits when: a match of the open day or an earlier one is unplayed or live; the next day (or this one) is a rest day; a playoff of the next day has no known teams yet. Then the day opens at its normal time. The first playoff day follows the last league day by the same rule.
- Strict mode: the day's duty is named after its planned date (`_window`), so a day that opened early on another's date still has its own duty and its own deadline. The manual *Open Day N now* button is unchanged (no second duty).
- The channel gets the results card, Team of the Day and then the new day's card with "Day 1 is finished, so this day opened early. Its deadline has not changed." The lock message says "or earlier if every match before that day is played". Match Ready messages of a day that opens after 23:00 IST wait until 08:00.
- Setting on the website: Match days > "Open the next day early" (on by default, also for a tournament that already has a calendar).

**Modified files**
- `models.py`, `database.py`: `tournaments.match_day_early` (default true), `tournament_match_days.planned_at`; tried on a copy of an older database. `services/league_season_service.py`: the setting is copied to a new season.
- `services/match_days.py`; `services/match_ready.py` (`times`); `services/tournament_service.py` and `services/league_schedule_service.py` (lock message); `admin.py`, `templates/admin_tournament_match_days.html`; `docs/match-days.md`.
- `match_days.sync`: a playoff day that opened early and lost its matches (bracket made again) is used again, so the calendar does not grow.

**Known bugs**: none new. Old failures, recorded in earlier entries: `test_league_seasons_command` 4, `test_tournament_studio` 2, `test_tournament_summary_card` 2, `test_tournament_injuries` 1.

**Tests** (each file alone, `python -m pytest -q --asyncio-mode=auto <file>`): `test_match_days` 45 (6 new in `EarlyTests`), `test_match_days_website` 14, `test_match_ready` 23, and every schedule, strict, watch, today, warm-up, rivals, home ground, season and Stats HQ club file pass but for the old ones above. Two older tests that expect waiting now switch the setting off.

**Pending**: pull request #731 is merged into `main`; the deploy (main bot and website) is the owner's, before Day 1 starts (1 Jan 2027, 00:00 IST).

**Next step**: nothing is open. If wanted, one of the offered extras: emergency signing, booking a match time, "remind teams that are not ready".

## 29 Dec 2026 (6): players compared on what they do, and the missing records

The user asked for: in head to head, two bowlers show bowling figures only, two batters batting only, all-rounders both; and the
highest partnership and other missing records in tournaments and seasons.

**Completed**
- **Head to head by role.** `feats.craft` (bat, bowl, both) and `feats.compared`: two of a kind are compared on that, a mixed pair or an all-rounder on both. The role is the card's category; without one clear card, all cards of that name if they agree; else balls faced v bowled over the career. Keepers count as batters. Used on All seasons > Head to head, a tournament's Compare, "Compare any two" (`versus.py`) and `/compare`. More figures than before (best bowling, average, balls for each wicket, dot balls, hauls, fifties, hundreds, fours); a figure neither player has is left out.
- **Records.** The highest partnership existed already, but only deep in the lists. `services/stats_hub/feats.py` (new) adds 17 lists: highest strike rate, most fours, most sixes in an innings; most economical spell, most runs conceded; highest partnership for each wicket, most runs as a pair (3 times together or more), most and fastest fifty and hundred partnerships; lowest all-out total, lowest total defended, most runs in a match, biggest wins by runs and by wickets, closest wins, most sixes by a team. The same code serves the record book of a league and the Records page of a tournament.
- **Easier to find.** "All-time records" / "Season records" on a league's and a season's front page (`archive.firsts`, `/records?key=first`); Records of a tournament in four groups; Partnerships and Teams on the Leaders page; the highest partnership in "The story so far"; `/leaders partnership`, `/alltime partnership`; most ducks.

**Modified files**
- `services/stats_hub/feats.py` (new), `archive.py` (`versus` sends `on`, `_record_book`, `GROUPS`, `FIRST`), `views.py` (`innings_boards` with `group`, `craft` for each player, a story), `versus.py`, `handlers/stats_bot.py`.
- `static/statshub/{archive,stats,league}.js`, `style.css`; `docs/stats-bot.md`.
- `tests/test_stats_feats.py`, `tests/statshub_versus_ui_test.cjs` (new; run by the former, it needs answers piped in).
- On purpose NOT in `league_records.CATEGORIES`: those also make the "NEW RECORD" posts, the website and the old portal.

**Known bugs**: none new. `test_stats_fairness` 1 failure is an old one, recorded in earlier entries.

**Tests** (each file alone, `python -m pytest -q --asyncio-mode=auto <file>`): `test_stats_feats` 8; every `test_stats_*`, `test_cricket_portal_*`, `test_league_records`, `test_rivals`, `test_s7_graphics` and the files that run the other `statshub_*_ui_test.cjs` pass, but for the old one above. Pages looked at in Chromium at 340 and 390 px, no script errors, nothing wider than the screen.

**Pending**: pull request #730 is merged into `main`; the deploy (main bot and Stats HQ) is the owner's.

**Next step**: nothing is open. If wanted, one of the offered extras: emergency signing, booking a match time, "remind teams that are not ready".

## 29 Dec 2026 (5): rivalry matches, players to watch, Team of the Day

**Completed**
- **Rivalry matches.** `services/rivals.py` finds the pairs from every season of the league (how often they met, how even, close finishes, playoffs), at least one rival for each team, at most two. It does it by itself once, on the clock, before the first result (`tend`); the admin can find them again, add, remove or switch off on the website's Match days page. `Tournament.rivals_json` holds the pairs (NULL = not looked yet, `[]` = none), `TournamentMatch.rivalry` marks their fixtures (playoffs too). Played matches keep their mark.
- **What they do.** Home crowd +12 % of the seats (`club_coaches.crowd`), winner +25 fan points, about 4,400 fans at the start and 3,400 later in the season (`rivalry_pts` in `tournament_dynamics_config`); 3,000 more where dynamics is off (`club_business.guess`). The loser loses no more than usual.
- **Players to watch, batter v user.** `rivals.watch`: first what a player did against the *person* who runs the other team, in any season and for any team; then against that team; then in all matches. Injured players and simulated results are left out. Also batter v bowler from ball-by-ball duels (`battles`). Shown on the rivalry card, every unplayed match page and in Match Ready ("Watch out for ... against you").
- **Where to see it.** A post with an S7 card in the channel when the day opens (`services/s7/rivalry.py`), a fire mark in the morning post, day card, match card, result caption and match lists, and Stats HQ > Matches > Rivals (`static/statshub/rivals.js`, `/api/t/<tid>/rivals[/a/b]`).
- **Team of the Day.** `services/team_of_day.py` picks 1 keeper, 4 batters, 2 all-rounders, 4 bowlers from the day's matches by impact points; the captain is the Player of the Day of the results card. Posted right after the results picture (`match_days.tick`), drawn by `services/s7/eleven.py`, or by the plain eleven card without the S7 look. The website can show it and send it now.

**Modified files**
- `models.py`, `database.py`: the two columns and their migration. `services/league_season_service.py`: `rivals_json` is run state, a new season looks again.
- `services/match_days.py`: `_extra` (a failing extra never holds the results back), the posts, the fire mark. `services/tournament_recap.py`: `impact` split from `best_player`. `services/team_of_tournament.py`: `choose` split from `pick_xi`, a title for the picture.
- `services/match_ready.py`, `services/stats_hub/ready_news.py`, `static/statshub/{club,core,detail,pages,app}.js`, `style.css`, `services/stats_hub/web.py`, `services/tournament_webapp.py`, `services/tournament_channels.py`, `services/s7/{day,matchday,preview}.py`, `admin.py`, `templates/admin_tournament_match_days.html`.

**Known bugs**: none new. Old failures as listed below; in this run `test_bot_menu_commands` 1, `test_stats_fairness` 1, `test_admin_fixture_delete_and_reset` 1, `test_league_seasons_command` 4, `test_webapp_tournament` 1, `test_tournament_studio` 2: the same files and counts as recorded before this work.

**Tests** (each file alone, `python -m pytest -q --asyncio-mode=auto <file>`): `tests/test_rivals.py` 16, `test_match_days_website.py` 13, `test_s7_graphics.py` 62, `test_league_seasons.py` 31, and the 120 or so files that use fixtures, recaps or Stats HQ: all pass but those above. The migration was run on a copy of an older database. Pages looked at in Chromium at 340 and 390 px: no errors, nothing too wide.

**Pending**: pull request #729 (everything since #728) is merged into `main`; the deploy is the owner's. After deploying: the bot finds the rivals within two minutes, if no match has been played.

**Next step**: nothing is open. If wanted, one of the offered extras: emergency signing, booking a match time, "remind teams that are not ready".

## 29 Dec 2026 (4): results in the channel, a better last review, 40,000 fans, more ways to earn

The user asked for: match results with the summary in the channel; a "Last review" that is not always
"death-overs bowling 100/100"; every team starts with 40,000 fans; merchandise, about 20 physios to hire, more
ways to earn; ideas.

### Done
1. **Last review from the real match** (`services/match_review.py`, new). The old score was only the share of
   overs by "frontline" bowlers, so nearly always 100 and always the same line. Now about 15 kinds of findings
   (each part of the innings with bat and ball, key spell, use of bowlers, bowling changes, one bad over, pace against
   spin, stands, collapse, dot balls, sixes, dropped catches, run-outs, wides, chase, defended total, Impact Player,
   the calls themselves), each worth runs against normal. Names and figures, a tip for each weak point, "again" when it
   happens twice, another best line when two are close. `captain_review._from_the_match` uses it; without ball-by-ball figures
   the old rules still judge the calls. Only sides where a person made calls get one, as before. Old saved
   reviews keep their old words; the next match writes a new one.
   Shown in Stats HQ (`club._review`, `club.js`: What worked / Work on) and one line on the result card.
2. **40,000 fans at the start of every season** (`tournament_dynamics_config` fans base 40,000, floor 20,000).
   `club_fans(session, team)` = 40,000 + what this season's `ClubLedger` rows moved, so older seasons don't count and
   no stored row has to be changed. `recompute_club` folds each tournament by itself (Lets Play clubs keep
   one total); losing costs less each time. A full home crowd (rating bonus) now needs 120,000 fans, not 40,000.

3. **Results with the summary card in the channel** (`services/tournament_channels.py`). `result_channels(tour, played_in)`
   = the old channel list plus the news channel (`news_chat_id`), never the chat the match was played in, and not twice when a
   channel is known by @name and by id (`news_place.use` now keeps the username). Played, warm-up (`_played`), admin-typed
   and simulated results all use it. Notes on the website say so. The ceremony still uses only the old list.

4. **More ways to earn, fans that pay, 20 physios** (`services/club_business.py` rules, `services/club_coaches.py` fold and actions).
   New deal kinds in `TournamentClubDeal`, no new column: `shop` (`note` = item) and `physio` (`note` = name, empty = let go).
   - Club shop, for one season: flags, caps, shirts, signed bats (after a win only), Club TV (80,000 fans). Stadium, stays for the next
     seasons and counts in the club's value: food court, tours, VIP boxes, stadium name (free, 60,000 fans).
     Paid once, earns after every counted match from the fans the club had BEFORE it.
   - Bonus once a season at 50,000 / 75,000 / 100,000 / 150,000 fans. New targets: five in a row, four away wins.
   - More fans fill a little more of the ground (`crowd(fans=)`, nothing changes at 40,000).
   - Fans come from `ClubLedger` (`_fans`), so a result taken back takes them back. With Team Management off: +5,000 a win, -2,000 a defeat.
   - 20 real physios, one a club, first come first served, 1 to 3 stars: 15% fewer injuries a star, from 2 stars a layoff of two matches or
     more is a match shorter (`injury_service._care`, `treated`). Fee after a home match; one who can't be paid leaves. Hidden where injuries are off.
   - All of it opens only when the coach draft is `done`: the season's purse replaces what was there before.
   - Stats HQ "Club and coaches": buttons Club / Earn more / Physio (`coaches.js`). Lines in the message after a match and in `/coaches`.

### Pending
Nothing open here. The user is asked about the pull request.

### Tests (each file alone, `python -m pytest -q --asyncio-mode=auto tests/<file>`)
`test_match_review` 12 (new), `test_captain_review` 15, `test_dressing_room` 17, all `test_dynamics_*`,
`test_tournament_dynamics_core` 43, `test_stats_club`, `test_stats_after_match`, `test_club_coaches*`, `test_match_ready`,
`test_pitch_draft` pass. Old failures: `test_match_dynamics` 2 (same with `git stash`), `test_webapp_tournament` 1.

`test_tournament_channels` 24, `test_warmups` 30, `test_news_place` 17 pass; `test_match_summary_delivery` 4 and
`test_super_over_latency` 1 are old failures.

`test_club_shop` 16 (new), `test_club_coaches` 69, `test_club_coaches_hq` 26 (runs `statshub_coaches_ui_test.cjs`), `test_tournament_injury_links` 17 pass.
41 more related files: only `test_bot_menu_commands` 1 fails (old). `test_concussion_substitute` 2 fail the same way on the commit before
this one (own worktree), `test_tournament_injuries` 1 is an old failure too. Pages looked at in Chromium at 390 and 340 px.

### Next step
If the user says yes: pull request from `claude/confident-galileo-cdwhfd` to `main`. Ideas offered, not built: rivalry matches, Team of the Day
picture, season check page, emergency signing, match time booking.

## 2026-12-29: Match Ready, a checklist before every match (pull request #728, merged into `main` as `dd3ca0f`)

**The user asked**: a match-day or match checklist for each team, by text and in the Mini App, or something better. They approved this plan: the bot ticks the list itself, a card in My club, a morning message and a later one only where something is missing, `/ready`, two lines about the opponent, and a list for the admin. No penalty, no names in public.

**Completed**
- `services/match_ready.py` (new): `board(session, tour, team)` is the one answer for all four places. Matches: what the open match day still holds for the team, else its next day, else (without match days) the next match. Lines: nobody injured but still picked, Bat First XI, Bowl First XI, captain (fit, in both elevens), pitch of each home match, coaches (paid, a Head Coach, a sponsor). While the coach or pitch draft is on those lines are left out: their own panels say it. `scouting` gives public figures of the opponent only. `times`/`stage`: the hours of the two messages. `overview`: the website's list.
- `services/stats_hub/ready_news.py` (new): the letters and `ReadyDesk`, a `Letters` that looks at the clock. First message at 08:00 IST (or when the day opens, if later), last one six hours before the day closes (never 23:00 to 8:00), checked again every five minutes, so a player hurt in the evening is still told. One note a person, day and team in `tournament_channel_posts` (`ready:<day>:<opens>:<first|last>:<team>`, kind `hq_owner`); same switches as the messages after a match.
- `handlers/stats_club.py`, `handlers/stats_bot.py`: `/ready`, private only, and `?start=ready`. `stats_bot.py` starts the desk with the owner news.
- `services/stats_hub/web.py`: `GET /api/me/ready/<tournament>/<team>`, owners only. `static/statshub/club.js`, `style.css`: the card on top of My club; it replaces the separate panels about the Playing XI, captain, pitch types and coaches, so nothing is said twice.
- `admin.py`, `templates/admin_tournament_match_days.html`: section "Match Ready: 11 of 15 teams" on Match days, with what each team misses and whom to remind.

**One change from the plan, on purpose**: without a Bowl First XI the Bat First XI plays both ways, and the Mini App has a button that says exactly that. So this is shown with a neutral dot and does not count as missing.

**Tests** (each file alone, `python -m pytest --asyncio-mode=auto -q <file>`): new `tests/test_match_ready.py` (22, with `statshub_ready_ui_test.cjs`); more in `test_stats_club.py`, `test_match_days_website.py`, `statshub_club_ui_test.cjs`. 44 files that touch these parts: all pass but `test_bot_menu_commands` 1, which fails the same way without this change (`git stash`). Looked at in Chromium at 390 and 340 px, and the website at 1280 and 390.

**Offered, not built**: a button on the website that reminds the teams that aren't ready right now.

**Next step**: nothing open here. The user deploys the main bot with the website, then Stats HQ, before Day 1 opens (01 Jan 2027 00:00 IST).

## 2026-12-29: home and away take turns (pull request #727, merged into `main` as `2eef3ce`)

**The user asked**: home and away matches are scattered, a team plays its first home match after seven away matches; fix it and make something better.

**What was wrong**: every team had 14 home and 14 away matches in Season 7, but with an odd number of teams the generator put them in blocks: up to 14 in a row on one side (Bihar Babuaans), first home match as match 8 (Los Reyes Jaipur). The old button only made the *number* even.

**Completed**
- `services/home_order.py` (new, pure Python): `arrange` decides the home sides of a whole league in playing order: two teams that meet twice are home once each, then home and away take turns, also inside a match day; fixed matches stay. `spread` does it for rounds of pairs. Same answer every time.
- `services/league_schedule_service.py`: `round_robin_rounds` keeps the free slot of an odd league fixed (so turns can be perfect) and uses `spread`; `balance_homes` rewritten on top of `arrange`, works for Tournament Studio leagues too, and puts the home team first in the fixture; new `home_games` (what may change: not played, live, told, or on an opened day) and `home_plan` (for the website).
- `services/tournament_studio.py`, `partial_round_robin.py`, `cross_group_schedule.py`, `auction_league_service.py`: new schedules go through `spread`. Studio's `manual` rounds stay as written.
- `admin.py`, `templates/admin_tournament_match_days.html`, `static/css/admin_tournament.css`: section "Home and away" on Match days with every team's row of home and away; first on the page while somebody has more than two in a row. The button says how many matches change and how many picked pitches are cleared.
- Tried on the real Season 7 fixtures (from the user's info file): longest row 14 -> 2, latest first home match is a team's 3rd, 14 home and 14 away for everybody, 114 of 210 matches change sides, opponents and days unchanged.

- Leagues above 24 teams skip the slow last polish (`BIG`), so 60 teams take about a second; the number of home matches is exact at every size (`even_out`).

**The user must do**: deploy, then Match days -> "Take turns: change 114 matches" before Day 1 opens (01 Jan 2027 00:00 IST), and before owners pick pitches: a picked pitch of a match that changes sides is cleared.

**Tests** (`python -m pytest --asyncio-mode=auto -q <file>`, each file alone, 53 files that touch schedules, baseline from a worktree of `c893835`): only the same 6 failures as the baseline (test_admin_fixture_delete_and_reset 1, test_event_studio 1, test_tournament_injuries 1, test_webapp_tournament 1, test_tournament_studio 2). New: `tests/test_home_order.py` 11 passed; `tests/test_match_days_website.py` 11 passed.

**Next step**: nothing open here. Ask whether the button was pressed on the live tournament before Day 1.

## 2026-12-28: Bat First XI and Bowl First XI in the Stats HQ Mini App (pull request #726, merged into `main` as `95c31ed`)

**The user asked**: a Bat First XI and a Bowl First XI in the Mini App, to manage both. Two teams could be saved before (`main` and `bowl`), but as "Main team" and "When bowling first", with the second behind a text and a button, so nobody found it.

**Completed**
- My club, "Playing XI: bat first, bowl first": two tabs, each with its state (Saved, Not saved, Changes not saved, Needs a change, Same as Bat First XI).
- The Bowl First tab opens the editor at once with the Bat First XI in it. Changing and saving it makes a separate team; "Same as Bat First XI" removes it. A line says who comes in for whom.
- `/teamsheet` and the website use the same two names. The toss works as before: the bot takes the right one, and without a Bowl First XI the Bat First XI plays both ways.

**Modified files**
- `static/statshub/sheet.js` (`standing`, `different`, the tabs), the Stats HQ style sheet, `static/statshub/club.js` (name of the button).
- `services/team_sheet.py` (`PLANS`, one refusal), `handlers/stats_club.py`, `templates/admin_tournament_detail.html` (words). The stored plans are still `main` and `bowl`: no migration.
- `tests/statshub_sheet_ui_test.cjs`, `tests/test_team_sheet.py`, `tests/test_team_sheet_hq.py`.

**Test results** (each file alone, `python -m pytest -q --asyncio-mode=auto tests/<file>.py`): `test_team_sheet` 44, `test_team_sheet_hq` 13, `test_club_coaches_hq` 26, `test_club_coaches` 69, `test_stats_hub` 18, `test_stats_platform` 61, `test_home_ground` 33, `test_home_ground_hq` 19: all passed. The page was used in a browser at 390 and 340 pixels: both teams saved, switched and removed, no page errors.

**Known bugs**: none new.

**Pending**: the user deploys the main bot with the website, then Stats HQ.

**Exact next step**: none in the code.

## 2026-12-28: both teams in the caption of the Playing XI picture (pull request #726, merged into `main` as `95c31ed`)

**The user asked**: whether the Playing XI picture changes when an owner changes the XI during a match, and to show both teams in its caption, as rich text, hidden.

**Completed**
- Under the picture each team has a folded quote (`<blockquote expandable>`): the eleven in batting order and the Impact options. The folded part shows the first lines, a tap opens it.
- Telegram takes 1,024 characters under a picture. If a caption would be too long, the options are left out first, then both teams, so the picture is always sent.
- When there is no picture, the message in words is as before, open and not folded.

**How it works today (answered, not changed)**: the teams are read once, when the toss winner chooses, and the picture is made then. A team saved in Stats HQ after that is for the next match, and `/change` is refused. Only the Impact Player swap changes the team in a match; it is told in the chat and at the end of overs, and the Playing XI picture stays as posted.

**Modified files**
- `handlers/named_teams.py`: `_shown`, `_under`, used by `_words`.
- `tests/test_team_sheet.py`: the caption in the match test, and one new test for long captions.

**Test results** (each file alone, `python -m pytest -q --asyncio-mode=auto tests/<file>.py`): `test_team_sheet` 44, `test_warmups` 29, `test_home_ground` 33, `test_s7_graphics` 62, `test_dressing_room` 17, `test_challenge_squad` 15: all passed. `test_challenge_league_commands` 70 passed, 1 failed (`test_picker_blocks_tick_the_rules_the_text_ticks`, on the list of older failures).

**Known bugs**: none new.

**Pending**: an updated picture after an Impact Player swap was offered, not approved.

**Exact next step**: none in the code.

## 2026-12-28: a warm-up ends with the pictures of its tournament (pull request #725, merged into `main` as `6246e4b`)

**The user reported**: when a warm-up ends, the match summary has the seasonal Christmas theme and not the Season 7 graphics.

**Cause**: a warm-up is in no tournament on purpose (`tournament_id` is empty, so nothing counts), and the end cards only looked there for the design.

**Completed**
- The match summary, the Player of the Match card, both innings' scorecards and the Super Over card now wear the design of the tournament the warm-up is for (`warmups.look`, or `broadcast_tournament_id` in a stored card). `/lastscorecard` draws them the same way.
- The Season 7 summary says "WARM-UP 3" in place of the match number, and the award card says it at the bottom.
- The warm-up still belongs to no tournament: the stored cards carry no `tournament_id`.

**Modified files**
- `services/warmups.py`: `label(state)`, the words "Warm-up 3".
- `services/scorecard_delivery.py`: `_event_context` and `render_card` use `broadcast_tournament_id` when there is no `tournament_id`.
- `services/s7/scorecard.py`, `services/s7/award.py`: ask `board.look(state)` for the tournament.
- `services/s7/summary.py`, `services/match_summary_card.py`: `match_label` in place of the number.
- `handlers/cipl_play.py`: passes the label. `handlers/super_over.py`: the design, the season and the award card for a warm-up decided by a Super Over.
- `tests/test_warmups.py`: three new tests.

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`): `test_warmups` 29, `test_s7_graphics` 62, `test_scorecard_delivery` 92, `test_scorecard_themes` 61, `test_match_summary_card_light` 49, `test_super_over` 48, `test_lastscorecard_command` 25, `test_ispl_summary_card` 13, `test_captain_broadcast` 11 and the other super over and scorecard files: all passed. Two of the new tests fail without the fix. The pictures were looked at.

**Known bugs**: older failures only, the same with `git stash` of this change: `test_match_summary_delivery` 4, `test_super_over_latency` 1, `test_card_identity` 1, `test_tournament_summary_card` 2 (no headless browser of that version here).

**Pending**: deploy of the main bot by the user. A warm-up that ended before keeps the picture that was already sent.

**Exact next step**: none in the code.

## 2026-12-28: "Download all info" names the captain again; the Season 7 movie (pull request #724, merged into `main` as `f5be539`)

**The user asked** for a 16:10 movie intro of Season 7 (action, drama, a twist, every team with its own story), made from the info file of the live website and a list of the captains.

**Completed**
- Bug in this session's own work, found with the live file: every team said "no captain". `services/tournament_info.py` gave the `TournamentTeam` to `designated_captain`, which needs the `ChallengeTeam`. It now looks up `team.challenge_team_id`.
- New test `test_the_captain_is_the_one_the_owner_named` in `tests/test_tournament_info.py`.
- The movie itself is a scratch job. Nothing of it is in the repo.

**Modified files**: `services/tournament_info.py`, `tests/test_tournament_info.py`, this file.

**Test results**: `python -m pytest -q --asyncio-mode=auto tests/test_tournament_info.py`: 4 passed (the new one fails without the fix).

**Known bugs**: none new. The older failures are listed in the entry for #723.

**Seen in the live file, for the admin to check**: Hyderabad Lions has no owner name; Rajasthan Obsidian has no head coach.

**Pending**: deploy by the user: main bot with the website, then Stats HQ.

**Exact next step**: none in the code. If the user sends the owner name of Hyderabad Lions, it goes into the movie credits (a scratch job, not in the repo).

## 2026-12-28: Top 8 Double Chance Playoffs, and one file with all tournament info (pull request #723, merged into `main` as `022d617`)

**The user asked** for the playoff format `top8_double_chance` for CMU Season 7 (JSON with 9 matches, higher seed at home, neutral final, no reseeding) and for a file with everything about the tournament, to make an opening video from it.

**Completed**
- `services/double_chance.py` (new): the nine matches, who goes where, who is at home, the drawing order. `services/knockout_service.py` builds the bracket and puts each winner and loser on their exact side; taking a result back also reopens home, pitch and stadium.
- The higher seed's own pitch and stadium: `home_ground.py`, `league_schedule_service.py`, `tournament_match_settings.py`, `tournament_stadiums.py`, `tournament_controlled_sim.py`. The playoff lists on the website are for the final only.
- Labels, race, elimination news, guide and pictures know the format: `qualification.py`, `qualification_race.py`, `tournament_dynamics.py`, `statstour_advanced.py`, `stats_hub/owner_news.py`, `stats_hub/views.py`, `s7/playoffs.py`, `bracket_image.py`, `lp_tournament_service.py`, `tournament_webapp.py`, `match_reminder_service.py`, `cl_tournament_view.py`.
- Website: Knockout type, the create form and the records filter (`admin.py`, three templates).
- `services/tournament_info.py` (new) and the menu entry *Download all info* (`/tournaments/<id>/info.json`): teams, owners' names, captains, players with auction prices, coaches, stadiums, pitches, club money, matches, past winners, and what is still missing. No Telegram ids.
- Docs: `docs/match-days.md`.

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`), all passed: `test_double_chance` 9 (new, with a full 15-team season: 210 league matches and 9 playoffs), `test_tournament_info` 3 (new), `test_match_days_website` 11 (1 new), `test_knockout` 6, `test_bracket_image` 5, `test_home_ground` 33, `test_match_days` 39, `test_match_days_stages` 2, `test_s7_graphics` 62, `test_tournament_rounds_and_sim` 58, `test_stats_platform` 61, `test_stats_hub` 18, `test_stats_club` 21, `test_stats_bot` 16, `test_stats_two_bots` 18, `test_stats_after_match` 21, `test_tournament_intelligence` 20, `test_league_seasons` 31, `test_qualification` 6, `test_qualification_race` 11, `test_qualification_race_rich` 4, `test_qualification_forecast` 12, `test_qualification_history` 1, `test_tournament_stadiums` 8, `test_league_records` 50, `test_club_coaches` 69, `test_club_coaches_hq` 26, `test_dynamics_*` and `test_tournament_dynamics_core`, `test_t20_championship` 34, `test_warmups` 26, `test_pitch_draft` 28, `test_lp_tournament` 72, `test_league_schedule` 6, `test_cross_group_schedule` 7, `test_tournament_team_schedule` 26. The bracket pictures were looked at empty, half played and finished.

**Known bugs**: older failures only, all on the list from before: `test_webapp_tournament` 1, `test_tournament_studio` 2, `test_admin_fixture_delete_and_reset` 1, `test_league_seasons_command` 4.

**Pending**: deploy: main bot with the website, then Stats HQ. The admin then chooses the playoff type. The opening film (40 s) and the countdown (15 s), 1080x1920, are not part of the repo.

The first version of both films was made without live data and sent to the user (a scratch job, nothing of it is in the repo).

**Exact next step**: when the info file from the live website comes, put real stadiums, captains and coaches into the films.

## 2026-12-28: full warm-ups played against a stand-in for Telegram; one fix (pull request #723, merged into `main` as `022d617`)

**Completed**
- The real `bot.main()` with all its guards was run against a local stand-in for the Telegram API, and two scripted owners played warm-ups from `/<command> warmup` to the result: once with the elevens picked by hand, twice with saved team sheets. Results were stored on the warm-up. A comparison of every table before and after showed no change in points, player stats, coins, injuries or club money.
- Found and fixed in `handlers/warmups.py` (`_between`): in a tournament without the owner lock, two owners whose own match was played were offered the matches of other teams. Now they are told that none is left.

**Test results** (`python -m pytest -q --asyncio-mode=auto tests/<file>.py`): `test_warmups` 26 passed (the new one fails without the fix), `test_button_access` 32 passed, `test_challenge_league_commands` 70 passed and 1 older failure.

**Known bugs**: none new. The stand-in accepts any text and picture, so it does not show how Telegram draws them.

**Pending**: deploy of the main bot. The stand-in is not in the repo (it was a scratch script).

**Exact next step**: none. The user wants the stand-in left out of the repo.

## 2026-12-28: warm-ups start with the tournament command (pull request #722, merged into `main` as `20889d7`)

**The user reported**: "This button is not for you. Please use your own command" on a warm-up button, and asked to start warm-ups like tournament matches, with `warmup` added to the command.

**Cause**: `services/button_access.py` ties the buttons of a message to the person whose command or press made the bot send it. The prefix `wu:` was not in `SHARED_CALLBACK_PREFIXES`, so the second owner could never press Start. The tests called the handler directly and went past that guard.

**Completed**
- `services/button_access.py`: `wu:` is shared; `handlers/warmups.py` checks who owns which team.
- `/<tournament command> warmup` as a reply to the other owner (also with @username), and `/warmup` as a reply: `play_handler` in `handlers/warmups.py`, called from `challenge_league_handler`. It finds the drawn match of these two people (`_between`), asks which one when there are more (`wu:pick`), and starts at once; the home team's person is the host. The other owner has the Deny button (`handlers/challenge.py`).
- Texts name the command (`services/warmups.how`): posts, private messages, `/warmup`, website, help, docs, Stats HQ.

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`), all passed: `test_warmups` 25 (7 new; the one for the guard fails without the fix), `test_button_access` 32, `test_match_days_website` 10, `test_stats_hub` 18, `test_stats_platform` 61, `test_stats_club` 21, `test_tournament_only_guard` 34, `test_tournament_only_launch` 7, `test_t20_championship` 34, `test_team_sheet` 43, `test_league_commands_menu` 6, `test_tournament_help` 6, `test_cross_group_schedule` 7, `test_tournament_match_delivery` 2, `test_stats_commands` 39, `test_compact_command_text` 4, `test_pitch_draft` 28, `test_home_ground` 33, `test_ciplbot_command_routing` 4, `test_tournament_watch` 15.

**Known bugs**: `test_challenge_league_commands` 1 and `test_bot_menu_commands` 1, both on the list of older failures.

**Pending**: deploy of the main bot (Stats HQ only for a changed sentence).

**Exact next step**: nothing to build until the user asks.

## 2026-12-28: a channel for the tournament's pictures and news (pull request #721, merged into `main` as `4031115`)

**The user reported** the note "No tournament group is set. The daily pictures have nowhere to go" and said "It should be channel". Until now only `/tsetchat` inside a group could set the place, and a bot gets no commands in a channel.

**Completed**
- `models.py`, `database.py`: `Tournament.news_chat_id` (new column, added at start) and the property `news_chat` (the channel, else `announce_chat_id`). The group stays in `announce_chat_id`, because `/cttoday`, availability and the tournament commands compare the chat they run in with it.
- `services/news_place.py`: `read` (@name, t.me link, link of a private post, -100 ID), `found` (asks Telegram and posts a hello; nothing is saved when that fails), `use`, `name`.
- Website: section "Where pictures and news go" on Match days (`admin.py` action `news_place`). Bot: `/tsetchat @channel` (`handlers/tournament_admin.py`).
- Every post reads `news_chat` now: `tournament_watch.py`, `match_days.py`, `warmups.py`, `tournament_daily_notices.py`, `team_of_tournament.py`, `tournament_channels.simulation_destinations`, Stats HQ (`after_match.py`, `coach_desk.py`). The drafts of the Draft-auction bot stay in the group. A new season takes the channel over.
- Docs: `docs/match-days.md`, `docs/stats-bot.md`, `BOT_COMMANDS.md`.

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`), all passed: `test_news_place` 17 (new), `test_match_days_website` 10 (1 new), `test_stats_after_match` 21 (1 new), `test_warmups` 18, `test_match_days` 39, `test_match_days_stages` 2, `test_match_day_stats` 15, `test_tournament_watch` 15, `test_tournament_daily_notices` 3, `test_tournament_today` 3, `test_tournament_strict_panel` 4, `test_tournament_intelligence` 20, `test_cmu_gpt_evidence` 6, `test_club_coaches_hq` 26, `test_franchise_club_drafts` 17, `test_pitch_draft` 28, `test_dynamics_admin_web` 13, `test_league_seasons` 31, `test_database_startup` 4, `test_s7_graphics` 62, `test_stats_bot` 16, `test_stats_two_bots` 18, `test_stats_platform` 61, `test_tournament_match_delivery` 2, `test_tournament_rounds_and_sim` 58, `test_tournament_channels` and `test_team_of_tournament`. The section was looked at in a browser.

**Known bugs**: `test_bot_menu_commands` 1, the older one. Never tried with a real channel.

**Pending**: deploy the main bot with the website first (it adds the column), then Stats HQ and the Draft-auction bot. The user adds the bots to the channel as admins and types its name.

**Exact next step**: nothing to build until the user asks.

## 2026-12-28: warm-ups at the top of Match days, and two menu links (pull request #720, merged into `main` as `54a31d4`)

**The user reported**: "I can't see warmup".

**Cause**: the section was below the calendar on the website's Match days page, so under every day of a 15-team season, and no menu pointed to it. Stats HQ and `/warmup` show nothing until the matches are drawn there. The live Stats HQ already serves the warm-up code; whether the website is deployed is not known.

**Completed**
- `templates/admin_tournament_match_days.html`: the section comes first until a real match is live or completed, then it goes back below the calendar (`begun` in `services/warmups.website`).
- `templates/_tournament_studio_nav.html`: links "Warm-up matches" and "Clubs & coaches" (that one had no link either).

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`): `test_match_days_website` 9, `test_warmups` 18, `test_match_days_stages` 2, `test_dynamics_admin_web` 13, `test_tournament_studio_v2_templates` 4, `test_partial_round_robin_admin` 20, `test_league_schedule` 6, all passed. The page was looked at in a browser.

**Known bugs**: `test_tournament_studio` 2 fail, on the list of older failures.

**Pending**: deploy of the website.

**Exact next step**: nothing to build until the user asks.

## 2026-12-28: coaches let go by mistake can be given back (pull request #719, merged into `main` as `efb7c0d`)

**The user reported**: a team let go of all its coaches by mistake, and another team signed one of them. There was no way to undo that; "Take back the last pick" is refused after such deals.

**Completed**
- `services/club_coaches.py`: `let_gone` (goodbyes after the draft, first one of each club and coach), `_follows` (later deals about that coach, and who the club signed in that place), `give_back(tour, team_id, coach_id=None)`: deletes those deals in one locked transaction, so contract and purses are what they were. Refused when one of the clubs concerned has played since or is playing. `from_website` does `give_back`; `website` has `gone`.
- Website: list "Coaches let go: undo a mistake" in Clubs and coaches (`templates/admin_tournament_detail.html`), one coach or all of a club. The answer names the club that lost a coach; no message is sent to that owner.
- Docs: `docs/stats-bot.md`.

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`), all passed: `test_club_coaches` 69 (3 new), `test_dynamics_admin_web` 13 (more in one), `test_club_coaches_hq` 26, `test_coach_ai` 21, `test_franchise_club_drafts` 17, `test_coach_stats` 7, `test_pitch_draft` 28, `test_warmups` 18. Tried on a copy of the demo data; the list was looked at in a browser.

**Known bugs**: none new; the older ones are in the entries below.

**Pending**: deploy of the website (only the website is needed), then the user presses *Give all back* for that team, before it plays a real match.

**Exact next step**: nothing to build until the user asks.

## 2026-12-28: warm-up matches (pull request #718, merged into `main` as `4dccf0c`)

**The user asked**: before the tournament "8 warm-up matches (7x2) and one team plays another team. Pure warm-up", so that the new features get tried in real Telegram.

**Completed**
- Table `tournament_warmups` (`models.TournamentWarmup`), made at start by `create_all`. Not a stage of `tournament_matches`, because too many places add that table up. `Match.tournament_id` stays empty.
- `services/warmups.py`: `draw` (everybody plays; the odd team out meets a team that then plays twice, once home and once away), `again`, `clear`, `tag_for`, `bind`, `release`, `record`, `heal` (a match that ended without a result gives its warm-up back; hourly job, `/warmup`, website), `unrank`, `look`, `posts`, `listing`, `website`.
- How it counts for nothing: the setup runs as a tournament setup with `draft["warmup"]` (XI rules, saved teams, captain, coaches, home pitch), and `unrank` takes the tournament off the match state at the start (`stats_disabled`, `unranked`, no injuries). The S7 look stays through `state["broadcast_event"]`.
- `handlers/warmups.py`: `/warmup`, `/warmups`, buttons `wu:ask` and `wu:go`. The home team's owner is always the host.
- Hooks: `handlers/challenge.py` (`launch_cl_tour_match(warmup=)`), `handlers/cipl_play.py` (bind, unrank, record, no fine for an idle owner), `handlers/super_over.py`, `handlers/named_teams.py`, `services/saved_match_service.py`, `services/tournament_only_service.py` (restricted owners may play), `services/pitch_stats.py` (not recorded), `services/tournament_watch.py` (posts), `services/s7/` (`day.warmups`, `matchday`, `pitch`, `board`), `bot.py`.
- Website: section on the Match days page (`admin.py` `_match_day_action`, `templates/admin_tournament_match_days.html`). Stats HQ: `views.py`, `core.js`, `pages.js`, `club.js`.
- Docs and lists: `docs/match-days.md`, `BOT_COMMANDS.md`, `tournament_help.py`, `command_catalog.py`, slash menu.

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`), all passed: `test_warmups` 18 (new; plays one from the buttons to the result), `test_match_days_website` 9 (1 new), `test_match_days` 39, `test_saved_matches` 31, `test_super_over` 48, `test_super_over_all_modes` 2, `test_t20_championship` 34, `test_cipl_launch_recovery` 12, `test_bot_match_flow` 7, `test_rcpl_multiplayer_flow` 6, `test_over_limit_resume` 17, `test_tournament_only_launch` 7, `test_tournament_only_guard` 34, `test_tournament_only_service` 7, `test_tournament_only_webapp` 11, `test_tournament_only_rounds` 11, `test_tournament_watch` 15, `test_tournament_match_delivery` 2, `test_tournament_rounds_and_sim` 58, `test_home_ground` 33, `test_home_ground_hq` 19, `test_team_sheet` 43, `test_team_sheet_hq` 13, `test_s7_graphics` 62, `test_pitch_draft` 28, `test_pitch_stats` 21, `test_club_coaches` 66, `test_club_coaches_hq` 26, `test_dressing_room` 17, `test_dynamics_admin_web` 13, `test_stats_hub` 18, `test_stats_club` 21, `test_stats_bot` 16, `test_stats_two_bots` 18, `test_stats_platform` 61, `test_league_seasons` 31, `test_database_startup` 4, `test_cipl_card_image` 39. The pictures, the website section and the Stats HQ pages were looked at on a copy of the demo data (8 teams).

**Known bugs**: `test_match_summary_delivery` 4 fail; the same 4 fail in a clean worktree of the commit before. `test_bot_menu_commands` 1 (older commands without a menu; `/warmup` is in it). The rest is in the entries below.

**Pending**: the user deploys the main bot, the website, Stats HQ and the Draft-auction bot before the first match, then draws the warm-ups. Not tried in real Telegram yet.

**Exact next step**: nothing to build until the user asks.

## 2026-12-28: same purse for every club, home and away marks, fixtures seen before they open (pull request #718, merged into `main` as `4dccf0c`)

**The user asked**: in Your club, teams shouldn't start with what the auction left them but all with 50 lakh; the morning day picture should mark home and away teams with symbols; users should see their fixtures although they aren't open. After the trial numbers below the user chose **3 crore** in place of 50 lakh.

**Completed**
- *Purse*. The cheapest six coaches cost 4 Cr, so the season's purse can't be the money of the draft. Clubs draft with leftover + extra as before; when the draft is over every purse becomes `TournamentCoachDraft.season_purse` (`START`, 3 crore; 0 = off; the website field is in crore) at `season_at`.
  - `services/club_coaches.py`: event `season` in `fold`, stamped in `_Change.set` whenever the status becomes `done` (cleared when the draft goes on; left alone once matches were played), `settings(start=)`, `open_for(start=)`, `board["start"]`. `services/coach_ai.py`: run after the draft it uses the draft money again, and plans match fees from the season money.
  - `models.py`, `database.py` (`_same_purse_for_every_club`: drafts already over get it once at the next start, unless a match is live or completed). Website field in `templates/admin_tournament_detail.html`. Texts: `coach_desk.py`, `coaches.js`; the picture of all staffs shows FEES in place of LEFT (`services/s7/coach.py`); `season_report.py` leaves the event out of earned and spent.
- *Morning picture*. `services/s7/brand.py` (`house`, `plane`, `ground_mark`; the plane moved here from `lineups.py`), `services/s7/day.py` (mark on each side, legend at the bottom, fixtures only), `services/match_day_card.py` (plain card), `match_days._versus` (🏠 ✈️ in every text list of a day).
- *Fixtures*. `league_schedule_service.with_locked` and `opening_words`; used by `/ctfixtures`, `/clsd` (`cl_tournament_view.py`, `cl_tournament_rich.py`) and the Lets Play lists. `tournament_webapp.tournament_payload` lists every fixture with `locked` and `opens_at` (the pitch stays out until it opens). Stats HQ: `core.js` (`toPlay`, `opening`), `club.js`, `detail.js`, `pages.js`, `views.match`, `/fixtures`. What may be *played* is unchanged (`fixture_in_open_round`).
- Docs: `docs/stats-bot.md`, `docs/match-days.md`.

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`), all passed: `test_club_coaches` 66 (6 new; its fixture switches the season purse off, the new tests switch it on), `test_coach_ai` 21 (2 new), `test_match_days` 39 (2 new), `test_club_coaches_hq` 26, `test_franchise_club_drafts` 17, `test_dynamics_admin_web` 13, `test_pitch_draft` 28, `test_coach_stats` 7, `test_stats_club` 21, `test_stats_bot` 16, `test_stats_two_bots` 18, `test_stats_hub` 18, `test_stats_platform` 61, `test_match_days_website` 8, `test_match_days_stages` 2, `test_tournament_rounds_and_sim` 58, `test_rich_text_surfaces` 40, `test_lp_tournament` 72, `test_team_sheet` 43, `test_team_sheet_hq` 13, `test_s7_graphics` 62, `test_tournament_team_schedule` 26, `test_partial_round_robin_admin` 20, `test_league_seasons` 31, `test_tournament_intelligence` 20, `test_database_startup` 4, `test_competition_universe` 13. The pages and pictures were looked at on a copy of the demo data with Day 1 still to open.

**Known bugs**: `test_webapp_tournament` 1 (`el.querySelector is not a function`) and `test_tournament_studio` 2 fail; the first fails the same on a clean checkout of the commit before, the other two were on the list of older failures. The rest is in the entries below.

**Why 3 crore**: in a trial (15 clubs, 28 matches, 14 at home, half won, "Safe" sponsor, cheapest upkeep not chosen on purpose) with staffs drafted before this 88% of clubs miss a fee at some point with 50 lakh, 41% with 2 Cr and 4% with 3 Cr; when the AI knows the amount 54%, 10% and 2%.

**Pending**: the user deploys the main bot, the website, Stats HQ and the Draft-auction bot, before the first match so that finished drafts still get the 3 crore. Not tried in real Telegram yet.

**Exact next step**: nothing to build until the user asks.

## 2026-12-28: My club without drafts that are over (pull request #717, merged into `main` as `69791f8`)

**The user asked**: after the coach draft and the pitch draft are done, don't show them in My club, and no extra things.

**Completed** (Mini App of Stats HQ only, `static/statshub/`)
- `club.js` `shortcuts`: one line of buttons (Playing XI, Captain when there is no Captain section, Coaches and money, Home ground) in place of the panels that asked for nothing.
- The `reminder` of `sheet.js`, `captain.js`, `coaches.js` and `ground.js` gives a panel only when something needs a decision. The pitch for the next match is a button now, because the freshest one is used without a choice.
- `coaches.js`: after the draft no Last picks and no market. A club that misses a kind sees those coaches; the others press "See free coaches". `ground.js`: no link to the finished pitch draft.
- Docs: `docs/stats-bot.md`. Tests: `statshub_club_ui_test.cjs`, `statshub_coaches_ui_test.cjs`, `statshub_captain_ui_test.cjs`, `statshub_ground_ui_test.cjs`.

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`), all passed: `test_club_coaches_hq` 26, `test_home_ground_hq` 19, `test_team_sheet_hq` 13, `test_team_captain` 9, `test_stats_hub` 18, `test_coach_stats` 7, `test_stats_platform` 61, `test_stats_club` 21. The pages were opened in a browser on a copy of the demo data with both drafts over.

**Known bugs**: none new; the older ones are in the entries below.

**Pending**: the user deploys Stats HQ. Not tried in real Telegram yet.

**Exact next step**: nothing to build until the user asks.

## 2026-12-28: no daily duty before Day 1 (pull request #716, merged into `main` as `7cd7a31`)

**The user reported** (picture of `/cttoday`): a daily deadline tonight and "obligation 0/1", while Day 1 opens on 1 January.

**Cause**: strict mode had written today's duties while rounds were open. Then the match-day calendar was made, which locks every match until Day 1. `match_days._duties` returned early when no day was open, so the duties stayed, and at midnight every team would have gone to the admins' review as missed.

**Completed**
- `services/match_days.py`: `waiting` (the words "Day 1 opens …" while a calendar waits), `drop_early_duties` (deletes undecided duties before the first day; keeps a duty that was fulfilled, and past reviews once any match of the tournament was live or completed). Called from `_duties`, `restart`, and by the watch through `tournament_strict_days.tick`, so rows already in the live database go too, also when the deploy comes after midnight.
- Texts before Day 1: `/cttoday` (`services/tournament_today.py`, `handlers/tournament_today.py`: "Not started yet" and the team's Day 1 matches), `/ctschedule`, `/ctactivity`, `services/tournament_daily_notices.py`.

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`), all passed: `test_match_days` 37 (3 new; 34 before the change), `test_match_days_stages` 2, `test_match_days_website` 8, `test_tournament_today` 3, `test_tournament_daily_notices` 3, `test_tournament_strict_panel` 4, `test_match_day_stats` 15, `test_league_seasons` 31.

**Known bugs**: none new; the older ones are in the entries below.

**Pending**: the user deploys the main bot and the website. Not tried in real Telegram yet.

**Exact next step**: nothing to build until the user asks.

## 2026-12-28: the AI finishes the coach draft (pull request #715, merged into `main` as `8caaa5b`)

**The user asked**: "Coaches draft can we sim to the end. And everyone will get the all type of coaches as their need and according to the purse left (AI draft)."

**Completed**
- New `services/coach_ai.py`. `run(tour)`: one locked transaction, from setup, live, paused or done. It settles the coach on the table, adds the extra coaches when the list has too few of a kind, then `plan` gives every club the cheapest of each kind it misses (`_afford` lets clubs change with each other when one can't pay), and after that the clubs take turns to take the better coach that gives them most for the money. Need = `worth` (stars times how many batters, fast bowlers and spinners the likely XI has, with the figures of a match) and the owner's own list; a better coach is only taken while the purse and the expected income pay the season's fees.
- The run is one entry of the draft's log: `w="ai"`, `ds` the turns of its deals (below zero), `k` the coaches, `a` when. `club_coaches.undo` takes all of it back; signings before the run don't stop that, later ones do.
- `services/club_coaches.py`: `needs_team_management` and `set_order` split from `start`; `from_website` do `ai`; `website` has `missing` and `ai`.
- Draft-auction bot: button in `/coachdraft` and `/aicoach` (`handlers/franchise_club_drafts.py`), both ask first, Draft Admins only. Command list and guide: `handlers/franchise_bot.py`, `services/franchise_bot_registry.py`.
- `services/stats_hub/coach_desk.py`: one post with the picture of every club's coaches, and a private message for each owner (`_letters`). `pitch_desk.py` sends none.
- Website button (`templates/admin_tournament_detail.html`), one line in Last picks of the Mini App (`static/statshub/coaches.js`).
- Docs: `docs/franchise-bot.md`, `BOT_COMMANDS.md`.

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`): `test_coach_ai` (new) 19, `test_club_coaches` 60, `test_club_coaches_hq` 26, `test_franchise_club_drafts` 17, `test_dynamics_admin_web` 13, `test_pitch_draft` 28, `test_coach_stats` 7, `test_stats_bot` 16, `test_stats_club` 21, `test_stats_two_bots` 18, `test_auction_bot_handoff` 13, `test_franchise_bot_runtime` 24, `test_franchise_bot_ui` 34, `test_ban_access` 34, `test_team_sheet_hq` 13, `test_home_ground_hq` 19, all passed. One failure each in `test_franchise_command_migration` (`abestXI`) and `test_bot_menu_commands` (commands without a menu), the same ones as before this work (see the older entries).
With 15 clubs and random purses that together are 20% above the cheapest 90 coaches, every club got six kinds in 60 of 60 tries. Tried on a copy of the demo data, with the page opened in a browser.

**Known bugs**: none new. A run made after the draft was already over and then taken back isn't told in the group.

**Pending**: the user deploys the main bot, the website, Stats HQ and the Draft-auction bot. Not tried in real Telegram yet.

**Exact next step**: nothing to build until the user asks.

## 2026-12-28: owners name their captain, and coach stats (pull request #715, merged into `main` as `8caaa5b`)

**The user asked**: "Team can name their captain itself. Also have coaches stats too."

**Completed**
- **Captain**, new `services/team_captain.py`: `board` (squad, what each kind gives, what a change costs in unity), `words` (none set, injured, not in the saved Playing XI), `choose` (checks the owner in the writing transaction, locks the franchise row, keeps the rest of its branding JSON). It is the same captain as on the website's Challenge Data page, so the admin's control still works. A running match keeps the captain it started with (snapshot).
  - Mini App: `static/statshub/captain.js` (page `/t/<id>/captain/<team>`, and a reminder on My club when something is wrong), a button in the Captain section of My club (`club.js`), a "C" and a warning in the Playing XI editor (`sheet.js`, `team_sheet.board` has `captain`). Address `/api/me/captain/<tid>/<team>` in `services/stats_hub/web.py`; `/api/me` has `captain` for each team.
  - Bot: `/skipper` and `/skipper Kohli` with buttons `cap:` (`handlers/stats_club.py`). Not `/captain`: that is the main bot's.
- **Coach stats**, new `services/stats_hub/coach_stats.py`: nothing is stored. `club_coaches.fold` now keeps `club.work` (each coach's matches, price, fees, how it ended) and `world` keeps `club.played`. Kinds are judged by their own work from the scorecards. `one` adds the club without the coach, every club and match, and the league's other seasons.
  - Mini App: Stats → Coaches and `/t/<id>/coachstats/<coach>` (`static/statshub/coachstats.js`); coaches on a team's page show won and lost and lead there. Addresses `/api/t/<tid>/coachstats[/<id>]`.
  - Bot: `/coachstats` and `/coachstats Fleming` (`handlers/stats_coaches.py`).
- Docs: `docs/stats-bot.md`, `BOT_COMMANDS.md`. New tests: `tests/test_team_captain.py`, `tests/test_coach_stats.py` with two `.cjs` files.

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`), all passed: `test_team_captain` 9, `test_coach_stats` 7, `test_team_sheet` 43, `test_team_sheet_hq` 13, `test_club_coaches` 60, `test_club_coaches_hq` 26, `test_stats_club` 21, `test_stats_bot` 16, `test_stats_two_bots` 18, `test_stats_hub` 18, `test_stats_hub_evidence` 6, `test_stats_memory` 18, `test_stats_platform` 61, `test_home_ground_hq` 19, `test_pitch_draft` 28, `test_franchise_club_drafts` 17, `test_dynamics_admin_web` 13, `test_captain_review` 15. The screens were also opened in a browser on a copy of the demo data and a captain was changed there.

**Known bugs**: none new; the older ones are in the entries below.
**To know**: a franchise has one captain. If it plays two unfinished tournaments with different owners, both can change it.

**Pending**: the user deploys (this needs only Stats HQ). Not tried in real Telegram yet.

**Exact next step**: see the entry above.

## 2026-12-28: every coach can be countered, and a coach is sold before the counter time is up (pull request #714, merged into `main` as `7ea93ba`)

**The user asked**: with a counter time of 1 hour, how to sell a coach nobody wants to counter; and counters for all kinds of coaches, not only Head Coaches.

**Completed**
- `services/club_coaches.py`: `contested` is true for every coach while there is a counter time (before: Head Coaches and three stars). `waiting` lists the clubs that can still offer more and haven't said no. `decline` ("Not for us"): when no such club is left the coach is sold at once. `sell`: an admin sells to the highest offer now. `counter` also sells at once when nobody could answer. Who said no is in `bid_json["out"]`; a club can change its mind while he is on the table.
- Buttons "Not for us" and "Sold now (admin)" under the coach on the table: `handlers/stats_coaches.py` (`co:o:` and `co:z:`, the second checked with `is_draft_admin`). `/coachdraft` lists the clubs that are still waited for (`handlers/franchise_club_drafts.py`).
- `/sold` in the Draft-auction bot (`handlers/franchise_club_drafts.py::_sell`), for Draft Admins: the same as the button. In a group it is about that group's tournament. `/asold` stays the player auction's.
- Website: "Sold to <club>" and who can still offer more (`templates/admin_tournament_detail.html`). Mini App: "Not for us" (`static/statshub/coaches.js`, `services/stats_hub/web.py`, `do: "decline"`).
- Unchanged: a club can go after two picks of others in a draft (`COUNTERS`).

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`): `test_club_coaches` 56, `test_club_coaches_hq` 26, `test_franchise_club_drafts` 17, `test_dynamics_admin_web` 13, `test_pitch_draft` 28, `test_stats_bot` 16, `test_stats_club` 21, `test_stats_two_bots` 18, `test_auction_bot_handoff` 13, `test_franchise_bot_runtime` 24, `test_franchise_bot_ui` 34, `test_ban_access` 34, all passed. The Mini App button was also pressed in a browser on a copy of the demo data.

**Known bugs**: none new; the older ones are in the entry below.

**With pull request #713** (29 more coaches, merged just before): the files above were run again on the merged `main`, all passed (`test_club_coaches` is 60 now).

**Pending**: the user deploys the main bot, the website, Stats HQ and the Draft-auction bot. Not tried in real Telegram yet. Equal home matches need no work: see **Balance home matches** in the entry below.

**Exact next step**: nothing to build until the user asks.

## 2026-12-28: the coach draft and the pitch draft are in the Draft-auction bot, with times in hours (pull request #712, merged into `main` as `e417b32`)

**The user asked**: both drafts belong in the Draft-auction bot, easy to find, with a counter there, and the time for a pick in hours.

**Completed**
- The Draft-auction bot (`franchise_bot.py`) now runs both drafts: the clock, the posts in the group, the private messages, `/coachdraft`, `/pitchdraft`, `/sign`, `/counter`, two buttons in the `/auction` menu, `?start=coachdraft` / `?start=pitchdraft` links. Draft Admins start, pause, go on, take back, end and set the times with buttons in private.
- Times: 20 seconds to 24 hours for a pick, 0 to 24 hours to counter. The website takes a number and a unit; the bot has presets. A change counts from the next pick on. With a pick of 30 minutes or more the owner gets a second message shortly before the end.
- Stats HQ keeps what comes after the draft (signings, season reports, `/coaches`) and points to the Draft-auction bot during it. Its Mini App still shows everything and owners can pick there. Buttons of old posts still work.
- A draft can't start in a tournament that isn't activated: no bot shows it, so nobody would hear of it.

**Modified files**
- `services/draft_bot.py` (new): the bot notes every minute that it runs; links to it; which group a draft is told in (the tournament's, else the player auction's); the website's warnings.
- `handlers/franchise_club_drafts.py` (new): the page, the admin's buttons (`cd:` callbacks, checked with `is_draft_admin` on every press), the commands, `start_clock`.
- `services/club_coaches.py`, `services/pitch_draft.py`: `span`, `until`, `last_call`, `read_time`, `times`, `longest`, `_is_live`.
- `services/stats_hub/coach_desk.py`: `CoachDesk` is the draft (Draft-auction bot), `ClubDesk` what comes after (Stats HQ). `pitch_desk.py` follows. Posts are claimed in the database under the same keys as before, so an old and a new version running together don't post twice.
- `stats_bot.py`, `handlers/stats_bot.py`, `handlers/stats_coaches.py`: the draft jobs and commands are gone from Stats HQ, `moved` answers in private.
- `franchise_bot.py`, `handlers/franchise_bot.py`, `services/franchise_bot_registry.py`, `services/button_access.py`, `services/auction_bot_handoff.py`, `services/stats_hub/shared_commands.py`, `admin.py`, `templates/admin_tournament_detail.html`, `docs/stats-bot.md`, `docs/franchise-bot.md`.

**Test results** (each file alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`)
- New `test_franchise_club_drafts` 15 passed. `test_club_coaches` 53, `test_club_coaches_hq` 25, `test_pitch_draft` 28, `test_stats_bot` 16, `test_dynamics_admin_web` 13, `test_franchise_bot_runtime` 24, `test_franchise_bot_ui` 34, `test_auction_bot_handoff` 13 passed, and every other `stats_`, `franchise`, `auction`, `button`, `club_`, `command` test file too, except the ones below.

**Known bugs, not from this work** (the same failures in a `git worktree` of `6522a45`, or in the baseline taken before the edits)
- `test_franchise_command_migration` 1, `test_auction_focus` 1 (`abestXI` has a capital, so Telegram commands can't match it), `test_bot_menu_commands` 1, `test_challenge_league_commands` 1, `test_franchise_auction` 1 (`gender` in the details), `test_league_seasons_command` 4, `test_stats_fairness` 1.

**Pending**
- The user deploys the main bot, the website, Stats HQ and the Draft-auction bot. Not tried in real Telegram yet.
- Nothing to build for equal home matches: the button **Balance home matches** on the Match days page (`league_schedule_service.balance_homes`) already gives 11 home and 11 away. Tried with 15 teams and a target of 22: 8 to 14 home matches before, 11 for every team after.

**Exact next step**: nothing to build until the user asks.

## Save Team Management asked to log in again (pull request 711, merged into `main`)

**Completed:** the form "Save Team Management" on the tournament page had no `csrf_token`, so the website refused every save, ended the login and showed the login page. Token added in `templates/admin_tournament_detail.html`. It was the only POST form of all templates without one.

**Tests:** `tests/test_dynamics_admin_web.py`: 13 passed. Two are new: the save with the form check on, and a look through every template for a POST form without its token. Both fail without the fix. The other tests of the website switch the check off, which is why nobody saw it. Until this is deployed, `/dynamics on` and `/dynamics tour on #id` in the main bot do the same.

**Known failures, not from this change:** of the 12 test files that touch the tournament page, each run alone, three tests fail: `test_admin_fixture_delete_and_reset` (`test_the_schedule_page_forms_post_to_the_manage_handler`, 15 != 13) and `test_tournament_studio` (`test_studio_admin_preview_and_exports`, `test_miniapp_stage_navigation_uses_dynamic_names`). The same three fail with the same errors in a worktree of `c4500fa`, the commit before.

**Guide:** a picture of how to run both drafts was made for the owner (not in the repo).

**Pending:** the owner deploys the website. Asked and not answered: equal home matches in the 1.5 round-robin (`services/partial_round_robin.py`; with 15 teams and 22 games each, home matches now go from 8 to 14, 11 each is possible).

**Exact next step:** nothing to build until the owner answers about the home matches.

## 2026-12-27 — Counters in the coach draft, a pitch draft, bigger stadiums (pull request #710, merged into `main` as `8ca3f87`)

**Asked for:** a pitch draft (7 types x 7 = 49 pitches, three for each of 15 teams; "Dead" is out), changing pitches during the season for club money, more seats for club money, and `/counter 21` on a coach another club picks. A club can also name its own price when it picks. The owner saw and answered this proposal: counters for Head Coaches and 3-star coaches, 20 seconds, 25 lakh a step, two picks of others in a draft; pitch picks are free, a first change costs 50 lakh, the second 1 crore, two at most; 5,000 seats for 40 lakh, up to 60,000.

**Completed**
- **Counters and own price:** `services/club_coaches.py` (`_offer`, `counter`, `_award`, `no_counter`, `contested`, `rupees`): a contested pick goes on the table (`tournament_coach_drafts.bid_json`), `ends_at` is then the time to counter, `tick` awards it. When nobody could counter, the coach is signed at once. A coach taken from the club that picked him is logged as `counter`, its deal gets a turn below zero, and the same turn goes on. `counter_seconds` is a setting on the website (0 = no counters). Group posts and private messages in `coach_desk.py`, `/counter`, `/sign` and buttons in `handlers/stats_coaches.py`, the app in `coaches.js`.
- **Pitch draft:** `services/pitch_draft.py` (new; table `tournament_pitch_drafts`), posts `services/stats_hub/pitch_desk.py` (a `CoachDesk` with other rules), buttons `handlers/stats_pitches.py`, page `static/statshub/pitches.js`, picture `services/s7/pitch_draft.py`, website section under Home grounds (`admin.py` action `pitch_draft`). The order is the coach draft's the other way round. Teams get their pitches when the draft ends. While a draft exists, owners can't set types for free; an admin can once it is over.
- **A new pitch:** `pitch_draft.relay`, a deal `pitch` with `note` "2:Green". `home_ground._laid/_state` start that slot fresh at the deal's time; a groundstaff job done before it no longer counts. Spare pitches are counted from what the teams have.
- **More seats:** `club_coaches.add_seats`, a deal `seats` (`fee` = how many), counted in the club's value at cost and carried to the next season.
- **"Dead"** is no longer offered (`home_ground.every_type`). A team that has it keeps it until it changes.
- New columns by `_try_add` in `database.py`: `counter_seconds`, `bid_json`, `tournament_club_deals.note`. Docs: `docs/stats-bot.md`, `BOT_COMMANDS.md`.

**Tests:** `tests/test_pitch_draft.py` (new) 16, `test_club_coaches.py` 52, `test_club_coaches_hq.py` 24, `test_dynamics_admin_web.py` 11 passed. 102 related files, each alone: 2157 passed, 14 failed. 13 of them fail on `origin/main` too, checked in a separate worktree: `test_admin_fixture_delete_and_reset` 1, `test_bot_menu_commands` 1, `test_challenge_league_commands` 1, `test_concussion_substitute` 2, `test_league_seasons_command` 4, `test_tournament_injuries` 1, `test_webapp_tournament` 1, `test_tournament_studio` 2. The 14th was `test_stats_bot`: `/sign` and `/counter` answer in words, so they joined that test's list of exceptions, and it passes. PostgreSQL 16: eight clubs countering at once, eight wanting the last spare pitch, double taps on seats: one wins each time. App looked at in Chromium at 390 px.

**Review fixes** (Codex 3 comments, CodeRabbit 12, two of them the same; all were right):
- A home match can't be announced, played or typed in while a pitch draft is on or paused (`home_ground.closed`, asked by `take`, `challenge._fixture_block_reason` and `cipl_play` before the fixture is reserved). Starting a draft holds the home matches it checks.
- A pick is named by draft and turn (`pitch_draft.token`), so a button of an earlier draft does nothing.
- `pitch_draft.options` looks ahead (`_enough`): no type is ever given out more often than there are copies, and everybody can still get three.
- `set_types` checks the draft behind the tournament's lock. `put` writes matches before the team, the order `choose` locks in.
- Wear counts the type a match was really played on (`pitch_type` of the match). Before, a type changed by an admin during the season also changed the wear of earlier matches.
- The least counter is rounded up to a whole lakh. `/counter` and `/sign` use the tournament the chat has chosen. Every beaten offer has its own message key. The pitch posts notice a pick that replaced another.
- App: prices that can't be read aren't sent, "sure?" is cleared at the next pick, late answers are dropped, the public pages load when the sign-in fails.
- Second look (Codex found nothing, CodeRabbit two smaller cases): when a pitch draft starts while two teams are being picked, the setup is called off with "wait" and the host isn't asked for a pitch (`challenge._resolve_fixture_venue` lets `Refused` through, `_call_off`). When it starts before the toss is over, the launch is rolled back, so the fixture stays open (`cipl_play`). `/counter` and `/sign` refuse when the chat's tournament has a draft on in which the person has no club.
- Tests after the second look: `test_pitch_draft` 28, `test_club_coaches` 53, `test_club_coaches_hq` 25, `test_stats_bot` 16 passed. 186 files that touch matches or this change, each alone: 4063 passed, 34 failed, every one of them an old failure that is on `main` too.
- Tests after the first look: `test_pitch_draft` 26, `test_club_coaches` 53, `test_club_coaches_hq` 25 passed. The same 102 files: 2169 passed, 14 failed: the 13 below, and `test_realism_approaches::test_pitches_shift_totals_without_fixing_them` once (12 random innings; 10 of 10 runs pass here and on `main`). 203 files that touch matches, before the CodeRabbit fixes: 35 failed, 34 of them on `main` too; the other, `test_live_event_gameplay_registration::test_telegram_keeps_completed_overs_beside_a_fresh_picker[T20-solo-bat]`, fails when a random dropped catch is the last message (1 of 13 whole runs here, 0 of 12 on `main`).

**Known limits:** turning Clubs and coaches off deletes its deals, so a paid pitch is worn from the season's start again. The guide video doesn't show these features.

**Pending:** nothing to build. Deploy the main bot and the website first, then Stats HQ.

**Exact next step:** the owner deploys and tries a pitch draft and a coach draft with counters. Then build what they ask for next, on this branch, which starts from `main` again.

## 2026-12-27 — Coaches and sponsors carry over to the next season (pull request #709 merged)

**Asked for:** "Carry over", the owner's answer to whether coaches and sponsors stay for the next season or every season starts fresh.

**How it works:** when a season's tournament is made (`league_season_service.create_season_tournament`) or an admin turns clubs on in it (`club_coaches.open_for`), `last_season` finds the tournament of the season before. If its clubs had coaches, `_carry` copies its list of coaches and stores for each club that is back what it ended with, as deals: `keep` (a coach, at the same fee, no price paid), `owe` (what it still owes him, so he stays angry) and `sponsor` with `fee` = the number of the sponsor's name (names depend on the team id, which is new). `fold` reads them like the others. New again: purse (auction leftover + the same grant), ticket price, targets, crowds, wins.
Deals made before the draft get a turn below zero, so `undo` still works after the draft. `_same_clubs` matches teams by league side, then the franchise link of the player auction (`previous_team_id`), then the name.

**Modified files:**
- `services/club_coaches.py`: the above; `pay` and `let_go` also work before the draft; `website` gets `before` and `kept`; "on" with `fresh` starts without last season.
- `services/club_business.py`: `sponsor(..., name)`, `may_sign` (a sponsor that stayed can be changed until the club's first match).
- `services/league_season_service.py`: turns it on in the new tournament and says so in the message.
- `services/stats_hub/coach_desk.py`, `handlers/stats_coaches.py`, `static/statshub/coaches.js`, `templates/admin_tournament_detail.html`: show it. `models.py`: comments only, **no new column or table**.
- `docs/stats-bot.md`, `docs/league-seasons.md`; tests in `test_club_coaches.py` (+8), `test_club_coaches_hq.py` (+1), `test_league_seasons.py` (+2), `statshub_coaches_ui_test.cjs`.

**Tests:** `python -m pytest -q --asyncio-mode=auto tests/<file>.py`, each file alone, all 46 files that touch clubs, dynamics, seasons, Stats HQ or the tournament page: 906 passed, 5 failed (`test_bot_menu_commands` 1, `test_league_seasons_command` 4), all in the known list below, which fails on `main` too. Before the change the four closest files passed (89). On PostgreSQL 16: a season with a draft and sponsors, the next one, letting go, its draft, switching off. Stats HQ looked at in Chromium at 390 px and the website section at 1000 px, with a made-up season.
**Not tried:** real Telegram, the production database.

**Review of #709:** Codex found nothing. CodeRabbit: "Start fresh" on the website now says everything it resets; `open_for` locks last season's tournament before it reads it (one moment for deals and results); a sponsor that stayed can't be changed while the club's first match is live (`club.on_now`). Two more tests, both fail on the code before; the ten closest files pass (233) and the PostgreSQL run was repeated.

**Known, by design:** if last season's tournament was deleted, nothing carries over. A club that keeps all six coaches has nothing to draft and keeps its 10 crore; lower "Extra for every club" on the website if that is too much. If every club is full, the draft ends at once without a post. The guide video doesn't show this.

**Pending:** nothing here: pull request #709 is merged (`787d707`). Not approved, not built: match time booking, tired players, Team of the Day picture, replacement signing.

**Exact next step:** the owner deploys the main bot and website first, then Stats HQ. New work starts on this branch from `main`.

## 2026-12-27 — Guide video for team owners (no code changed)

**Asked for:** a guide video from a team owner's point of view about every new or upgraded tournament feature.

**Completed:** a 3:27 vertical video (1080 x 1920) made outside the repo and sent to the owner in the chat. It shows the real Stats HQ screens of a made-up season and the Season 7 pictures: Start in Stats HQ, match days, My club, coach draft, club money, home ground, Playing XI with five Impact options, team talk, messages after a match, playoffs, season report, commands.

**Modified files:** only this one. The video is not in the repo because of its size.

**Pending:** the owner has not said yet whether coaches and sponsors carry over to the next season or start fresh. Nothing is built for that.

**Known bugs:** none new; the earlier list below still stands.

**Tests:** none needed, no code changed.

**Exact next step:** wait for the owner's answer on carry-over. If a feature shown in the video changes, the video is out of date.

## 2026-12-27 — Clubs with money and a coach draft (with sponsors, targets and season reports; pull request #708 merged)

**Asked for:** "merge it then build the coach draft". Pull request #707 (home grounds) is merged (`93a7b41`); this is new work on the restarted branch.

**How it works:** `services/club_coaches.py` holds every rule. An admin turns it on per tournament on the website (a row in `tournament_coach_drafts`). Purse = what the player auction left (`tournament_teams.club_purse`, rupees) + a grant (10 crore). Only what clubs *do* is stored (`tournament_club_deals`: sign, go, pay, ticket); purse, unpaid fees and who left are folded from that and the completed matches (`fold`), so taking a result back takes its money back. Every change locks the draft row and reads again behind the lock (`_Change`).

**Done:**
- `models.py`, `database.py`: three tables (made by `create_all`), `tournament_teams.club_purse` and `coach_wishes_json`.
- `services/tournament_dynamics.py`, `tournament_dynamics_config.py`: coaches in the match snapshot (`coach_deltas`, inside `combined_cap`; `fielding`; the captaincy lean), and in the morale fold (`coach_moods`). `coaches` is a new strength key (light 0.5, normal 1, strong 1.5).
- Stats HQ: `services/stats_hub/coach_desk.py` (a job every 3 s: the clock of a pick, posts, the owner whose turn it is), `handlers/stats_coaches.py` (`/coaches`, `co:` buttons), `static/statshub/coaches.js`, addresses `/api/t/T/coaches` and `/api/me/coaches/T/TEAM` in `web.py`, a line on My club and team pages, money lines in `owner_news.after`.
- Website: section "Clubs and coaches" on the tournament page, action `club_coaches` in `admin.py` (`club_coaches.from_website`).
- Sponsors, targets, value: `services/club_business.py` (rules, applied in `club_coaches.fold`; a sponsor is a deal with `what = "sponsor"` and `price` = which offer). Pictures `services/s7/club_report.py`, figures `services/stats_hub/season_report.py`, address `/media/report/T/TEAM.jpg` (team 0: all clubs). After the final `after_match.due` posts the values and `coach_desk.reports` sends each owner the report.
- Cards: `services/s7/coach.py` (one signing, all staffs); the start uses `draft.start_card`.
- `tools/dynamics_impact.py`: cases head, bat, pace, spin, field, mental, staff, unpaid, shaken.
- Docs: `docs/stats-bot.md`, `BOT_COMMANDS.md`.

**Measured** (2,500 matches each, equal teams, +/- 2 points): three-star Head Coach 53.5%, Batting 53.0, Pace 52.3, Spin 50.5; all six with three stars 66.4% (costs 14 crore). Fielding 51.2, Mental 50.1; an unpaid Head Coach 45.8, the match after one left 43.9.
Money: 25 single and 12 double round robins with 15 clubs and playoffs (a script, not in the repo; results come from a simple win chance, not the match engine): clubs that buy stars lose a coach in 8% (single) and 28% (double) of seasons, careful ones never. A sponsor brings 71 to 79 lakh in a single round robin, targets 64 lakh a club. TV money went from 5 to 3 lakh a match when the sponsors came.

**Checked on PostgreSQL 16:** 11 threads for 38 seconds (owners picking, letting go, prices, two clocks, an admin undoing and pausing): no deadlock, no coach in two clubs, no purse below zero, every turn logged once, slowest 0.27 s. A read outside the lock can see the draft and the deals of two moments (READ COMMITTED); the screens put that right at the next look, changes are not affected.

**Tests:** `python -m pytest -q --asyncio-mode=auto`, each file alone: `test_club_coaches.py` 28 passed, `test_club_coaches_hq.py` 13, `test_dynamics_admin_web.py` 10. Wide run, each file alone, compared with the 21 known failures: 190 files on `43cbde5` (one new failure, `test_stats_club`: its stand-in page didn't load `coaches.js`, fixed), then the 80 files that touch Stats HQ, the website, cards or dynamics on `7d2de2f` with sponsors and reports: no new failure.

**Known, not from this work:** the 21 failures in 12 files listed in the entry below fail on `main` too.

**Review of #708 (Codex), all four real and fixed:** a result taken back could bring back a coach beside his own later signing or his replacement (`fold`); an owner couldn't read their club once the tournament was over (`owned(after=True)`, `standing` says `over`, and owners can't change anything then); a post another copy was sending counted as sent (`coach_desk`); a team removed while on the clock stopped the draft (`_place` / `on_turn`, `tick` moves on at once). Each has a test that fails on the old code: `test_club_coaches.py` 30 passed, `test_club_coaches_hq.py` 16.

**Second review (CodeRabbit and Codex on `cb7efe1`), fixed:** "Pay" buttons after an early end of the draft and for a second angry coach; no letting go on credit; a removed coach leaves the owners' lists; a new draft after off and on isn't taken for the old one; a pick that replaces an undone one is told; morale is folded again after a result is deleted and after an admin changes purses, undoes a pick or switches clubs off (`tournament_dynamics.refresh_morale`); a match abandoned after some play brings and costs nothing; three small things in `coaches.js` (redraw for guests, saved list, report button). Not changed: the Fielding Coach's points stay outside `combined_cap` on purpose (another scale, measured at 51.2%); the notes said otherwise and are corrected. `test_club_coaches.py` 34 passed, `test_club_coaches_hq.py` 19.

**Third look (CodeRabbit), fixed:** an open club page wasn't drawn again when the first match was abandoned, or for a new sponsor or target. `sum` in `static/statshub/coaches.js` now compares everything the server says but the clock. Covered in `tests/statshub_coaches_ui_test.cjs` (fails on the old code). After it: `test_club_coaches_hq.py` 19 passed, `test_stats_club.py` 21, `test_stats_hub.py` 18, `test_home_ground_hq.py` 19.

**Wide run on `1d2e862`:** 96 files, each alone: no failure that `main` doesn't have. Four are not among the 21 below but fail the same way on `main` (`93a7b41`, run in a `git worktree`): `test_bot_menu_commands` (1), `test_match_coaching` (1), `test_match_dynamics` (2). So 25 known failures in 15 files.

**Fourth look (CodeRabbit's answers), fixed:** posts to the group and to the owner on the clock carry the draft's own mark (`coach_desk._born`, from `created_at`) and `rev` starts at 0 again (`first_rev` is gone). Morale is folded again inside the same transaction as undo, settings and off (`_Change.moods`), so both are saved or neither.

**Deadlock found and fixed:** on PostgreSQL an owner's action and a result saved at the same moment could wait for each other (one held the team and wanted the tournament, the other the reverse), and one was thrown out, sometimes the result. `_Change` now locks the tournament first, then the draft, then teams: keep that order. Checked on PostgreSQL 16 with 8 threads for 35 seconds (three saving and deleting results, three clubs, two admins): 34 deadlocks in 25 seconds before, none after in about 1,250 actions, stored morale right for every team, slowest 0.34 s. The earlier race (owners, clocks, admin) again: nothing wrong. SQLite can't show this. `services/home_ground.py` never locks the tournament, so it isn't affected.
Each file alone: `test_club_coaches.py` 35 passed, `test_club_coaches_hq.py` 20, and ten related files, all passed.

**Next step:** #708 is merged (`aa3c22a`), Codex found nothing in its last look. Deploy the main bot first, then the website and Stats HQ, and only then switch "Clubs and coaches" on for a tournament. Nothing else is started. Open question for the owner: should coaches and sponsors go on to the next season? They don't yet (`league_season_service.TEAM_CARRY_FIELDS`).

## 2026-12-27 — Home grounds: three pitches a team, worn by the matches (pull request open)

**Asked for:** "Team Stadium where they can manage pitches … as tournament goes ahead pitch gets worn". Agreed: home stadiums and pitch wear now. The coach system is only a suggestion and NOT approved yet.

**How it works:** a tournament whose Pitch setting is "Home grounds" (`Tournament.pitch_mode = "ground"`, off everywhere until an admin picks it). Each team has three pitches. The owner chooses their types before the first home match, picks one per home match, and has one groundstaff job (roll, water, rest) after each match. Wear is never stored: `services/home_ground.fold` works it out from completed matches and jobs, so undoing a result undoes its wear. `home_ground.take` settles a match's pitch when both captains are told (locks it for three hours) and freezes wear on the fixture. Playoffs, neutral matches and pitches an admin fixed on the schedule page are fresh and never wear.

**Done, step 1 (core and match):**
- `services/home_ground.py` (new): all the rules. `models.py`, `database.py`: `tournament_ground_jobs` table, `tournament_teams.ground_pitches_json`, `tournament_matches.ground_slot/ground_wear/ground_damp/pitch_shown_at`.
- `services/league_schedule_service.py`, `tournament_studio.py`, `league_season_service.py`: the new mode in the schedule; the types go to the next season.
- `handlers/challenge.py`, `cipl_play.py`, `services/cipl_match.py` (`_make_ground_hook`), `pitch_report.py` (`ground=`), `challenge_rich.py`: told before the toss, frozen into `state["home_ground"]`, one small multiplier a ball, the same for both sides.
- `services/tournament_controlled_sim.py`, `tournament_service.py`: simulated matches wear pitches too; reset and undo.
- `services/stats_hub/dbcache.py` (`wrote`, `_tell`): what Stats HQ itself writes counts at once. Before, an owner who saved a team could be shown the old one for some seconds on PostgreSQL.

**Done, step 2 (screens, website, picture, docs):**
- Stats HQ bot: `/ground` and its buttons (`handlers/stats_club.py`; `gr:` callbacks edit the same message), `/start ground`. Mini App: `static/statshub/ground.js`, `/api/me/ground/T/TEAM` in `services/stats_hub/web.py` (shares `owned()` with the Playing XI editor), a reminder on My club, public pitches on a team's page.
- `services/stats_hub/owner_news.py` (`_ground`): the owner is told when a pitch became worn or crumbling and what there is to do.
- Website: Pitch setting "Home grounds" (`templates/admin_tournaments.html`, `admin_tournament_detail.html`), section "Home grounds" with each team's types, action `set_home_pitches` in `admin.py`.
- Picture: `services/s7/pitch.py`, sent in the background by `handlers/named_teams.pitch_report` after the pitch is told, before the toss. The match never waits for it.
- Docs: `docs/stats-bot.md`, `BOT_COMMANDS.md`, `docs/tournament-team-ownership-and-fixtures.md`.
- Tests: `tests/test_home_ground_hq.py`, `tests/statshub_ground_ui_test.cjs`, one in `tests/test_dynamics_admin_web.py`; `test_s7_graphics.py` counts one more preview picture.

**Measured** (700 full matches each, same seeds, `tools/pitch_calibration` with the hook): wear 95% lowers a first innings by about 8 to 10 runs (4-6%: Even 165.5 to 156.2, Dry 155.5 to 145.5, Flat 204.1 to 195.6). The chase win rate moved by -2.4 (Even), +1.2 (Dry) and -3.5 points (Flat); one standard error is 1.9. A watered Green pitch: no change in totals.

**Tests:** `python -m pytest -q --asyncio-mode=auto tests/test_home_ground.py`: 22 passed; `tests/test_home_ground_hq.py`: 18 passed; `tests/test_dynamics_admin_web.py`: 9 passed. The 173 test files that touch tournaments, schedules, pitches, simulation, leagues, challenges and Stats HQ, each file alone: 21 failures in 12 files, and the same 21 on `main` (each of the 12 run in a worktree of `144cd52`): `test_admin_fixture_delete_and_reset` 1, `test_approach_miniapp_play` 4, `test_challenge_league_commands` 1, `test_chase_model` 1, `test_concussion_substitute` 2, `test_event_studio` 1, `test_league_seasons_command` 4, `test_stats_fairness` 1, `test_tournament_injuries` 1, `test_tournament_studio` 2, `test_tournament_summary_card` 2, `test_webapp_tournament` 1. `test_odi_engine_v2` is skipped on both.

**Review of pull request #707 (Codex, five findings, all real, all fixed):**
- `services/home_ground.py`: `take` gives back what the captains were told while it stands (`ground_wear` on the fixture), also when an admin changes the types meanwhile. `settle` wears the pitch for results that are typed in (`tournament_service.record_manual_result`) or imported (`scorecard_import.record_import`); a walkover wears nothing. `every_type` gives the website's editor all types, "Dead" too.
- `models.TournamentGroundJob`: key is now `after_match_id`, not a count, so taking back another result doesn't move a job. `reopen` removes the jobs that followed the match. The table is not in production yet, so there is nothing to migrate.
- `services/odi_approach.delivery_model`, and the street branch in `services/cipl_match.py`: wear reaches 50-over and ISPL balls too. Measured on 800 first innings each, wear 95% against fresh: 50 overs 280.6 to 257.3 (standard error 2.0), ISPL 106.1 to 100.4 (0.6).
- Tests: `test_home_ground.py` 25 passed, `test_home_ground_hq.py` 18, `test_odi_approach.py` 65, `test_dynamics_admin_web.py` 9. `test_ispl_street_engine.py::LiveMatchTests::test_ai_captain_weighs_the_street_engine` fails now and then; with these fixes stashed it also failed once in three runs, so it is not from them. The wide run was repeated after the fixes; see the pull request for its result.

**Second review (CodeRabbit, 12 inline notes and 5 broader ones):** all inline notes were real and are fixed.
- `services/home_ground.py`: whoever writes locks the match first and the team second (`_lock`, `HOLD`; a lock that lets other rows refer to it, also in `team_sheet._still_theirs`), and checks again inside the transaction. `work(after=)` ties a job to the match the owner was looking at. `turned(fixtures)` looks at every result of a message. `condition` and the board say what was announced.
- `handlers/cipl_play.py`: a match only starts when the open fixture is the one whose pitch the captains were told (`draft["told_fixture_id"]`).
- `league_schedule_service.set_fixture_home` refuses a match that is being played on a home pitch. Score-only simulations feel the wear. `owner_news` says a worn pitch also after the last match. `/ground` finds the tournament that has a ground.
- `services/stats_hub/dbcache.py`: tells the memory again when the connection is given back, because SQLAlchemy announces a commit before the database has kept it.
- Not changed, on purpose: a match whose pitch was already announced keeps it when an older result is taken back. Old and new versions side by side: switch the setting on only when all three programs are deployed (`docs/stats-bot.md`).
- **Checked on PostgreSQL 16** (ten writers at once for 35 seconds: choose, types, jobs, setup, simulation): no deadlock, no pitch different from the one told, slowest 0.4 s. The first version did deadlock there; SQLite can't show that.
- Tests: `test_home_ground.py` 32 passed, `test_home_ground_hq.py` 19, `test_stats_speed.py` 31, `test_stats_memory.py` 18, `test_team_sheet.py` 43, `test_team_sheet_hq.py` 13, `test_odi_approach.py` 65.

**Third review (Codex, one finding, real, fixed):** `home_ground.work` reads the played matches again inside its transaction, so a job can't be counted for the match before one that ended at that very moment. `test_home_ground.py` now has 33 tests.

**Decided by the user, to build after the merge: a club system with coaches ("pure IPL owner vibes").** Stats HQ and the website only (never the main bot's Mini App), S7 look, owners get messages, an admin switches it on per tournament.
- Purse for each team (proposed 10,000,000), stadium income (user's numbers: 40,000 seats, 25,000 fans, ticket 100 = 2,500,000; Head Coach 2,100,000 a match), equal TV money.
- Live coach auction in the group: sets (Head Coach first, then Batting, Pace, Spin, Fielding, Mental), base price plus a fixed fee per home match, one of each coach. Coaches have names from real life (names only, no photos). There are 15 teams: about 81 coaches, 20 of them Head Coaches.
- A missed fee makes the coach angry: bonus off, team slightly worse, morale down. Paid before the next home match he calms down; a second miss in a row and he leaves.
- Then shirt sponsors, owner targets, season report picture and club value table (all three approved).

**Next step:** the pull request is open; answer its reviewers. Merge only when the user says so. Deploy the main bot first (it makes the columns), then Stats HQ.

## 2026-12-27 — Stats HQ Mini App: "Something went wrong" on every tab (COMPLETE on the branch, not merged)

**Asked for:** the Stats HQ Mini App says "Something went wrong. The figures couldn't be loaded. Try again shortly." each time a tab is opened.

**Cause:** the live site answered with an empty 503 from Render (not from the app) right after a few big screens. Render's free plan has 512 MB. On a PostgreSQL copy as big as the live league (12 tournaments, 871 matches, 164 MB of scorecards) the old code used 463 MB after its start, 634 MB after one person opened every screen, and 1,248 MB with six people at once. The Render log itself could not be seen from here; "Ran out of memory" in the service's Events would confirm it.

**Done, step 1 (server):**
- `services/scorecard_lines.py`: `texts()` reads deferred scorecards 25 at a time; `shared()` keeps repeated words once; `MOST` 800 -> 2000 (a league with more matches than that missed every time).
- `services/tournament_service.match_scorecards`, `league_records.evidence` (new `each=`), `player_stat_splits.live_matches`, `cricket_portal_statistics._games` (new `each=`): use it. The main bot shares these; its answers are unchanged.
- `services/stats_hub/book.py`, `archive.py`: deliveries go as soon as a match is added up. `facts.py`: at most two tournaments with every ball as a row.
- `services/stats_hub/dbcache.py`: texts kept compressed (28 MB holds thousands; before, 64 MB held about 300 and the rest were downloaded again).
- `services/stats_hub/web.py`: ready answers kept once, compressed. `graphics.py`, `media.py`: fewer artwork parts and pictures kept.
- `services/stats_hub/room.py` (new): one heavy read at a time, and a guard that lets go of kept figures from 66% of the limit; started in `stats_bot.main`. `STATS_MEMORY_MB` overrides the limit.

**Measured:** 279 MB after the start, 331 MB peak for one person opening everything, 461 MB for six at once.

**Tests:** 582 answers (all Mini App pages, reports, league pages, bot cards) compared between `1e80eb6` and this tree on that copy: identical except the "updated" clock. `pytest --asyncio-mode=auto`, each file alone: `test_stats_memory.py` (new) 17 passed; the 14 Stats HQ files 269 passed.

**Done, step 2 (Mini App):** `static/statshub/core.js`: an answer of 429, 502, 503 or 504, or one that isn't JSON, is asked for again for about a minute (honouring `Retry-After`), with "Stats HQ is starting" at the bottom (`HQ.starting` in `app.js`); figures already held stay on the screen; what is only fetched ahead is asked once; leaving the screen stops it. The app's own 400, 404 and 500 are shown at once, as before. Tests: `tests/statshub_busy_ui_test.cjs`, run by `test_stats_memory.py` (18 passed). In a browser with three empty 503s: the old page shows the reported error, the new one opens by itself.

**Shared-helper tests:** 28 more files, each alone. 6 tests fail, and the same 6 fail on `1e80eb6` (separate worktree): `test_stats_fairness` 1, `test_concussion_substitute` 2, `test_super_over_latency` 1, `test_webapp_tournament` 1, `test_live_event_gameplay_registration` 1.

**Not proven:** Render's own log wasn't readable from here. If "Something went wrong" still shows after the deploy, look at the service's Events and logs: "Ran out of memory" means the limit is still passed (the log's `Memory was ... MB of 512` lines tell what was held); 429 from Cloudflare means too many requests.

**Exact next step:** the owner approves a pull request into `main`, then Stats HQ is deployed. No database change; the main bot shares the readers in `services/`, so it takes the same code on its next deploy.

## 2026-12-27 — Review of pull request #705 worked through (branch `claude/confident-galileo-cdwhfd`)

**Asked for:** fix what CodeRabbit finds, then merge.

**Completed:** all 26 inline findings and the ones listed in the review itself. The larger ones: both captains can press the team talk (`cl_talk_` is a shared button); a full simulation uses the bowling-first team; phased release drops the calendar; the last day's carry-over has strict windows; strict duties follow a changed calendar (`match_days._duties`); playoffs get their days as the bracket is made; messages to owners are claimed whole, asked again before sending, and due again after Start; a team that changed hands can't be overwritten by its former owner; removing two results gives the same injuries in any order (`"owed"` in `served_json`); home balancing turns chains of matches round.

**Not changed as suggested:** opening the next day early keeps the old deadline of the day before (teams keep the time they were promised). An older bot version doesn't know the opening times: turn match days off before going back (`docs/match-days.md`).

**Modified files:** `admin.py`, `handlers/` (`named_teams.py`, `stats_club.py`, `tournament_daily_schedule.py`, `tournament_today.py`), `services/` (`button_access.py`, `dressing_room.py`, `injury_service.py`, `knockout_service.py`, `league_schedule_service.py`, `match_days.py`, `s7/brand.py`, `s7/lineups.py`, `scorecard_import.py`, `stats_hub/club.py`, `owner_news.py`, `web.py`, `team_sheet.py`, `tournament_controlled_sim.py`, `tournament_dynamics.py`, `tournament_service.py`, `tournament_today.py`), `static/statshub/` (`app.js`, `club.js`, `sheet.js`), `templates/admin_tournament_schedule.html`, and the test files of each.

**Tests:** `pip install "pytest-asyncio<1"`, then 205 related files, each alone: `python -m pytest -q --asyncio-mode=auto tests/<file>.py`. 3846 pass. 18 fail, the same 18 as on `main` (checked in a separate worktree of `origin/main`): `test_challenge_league_commands`, `test_cipl_death_benchmark`, `test_concussion_substitute`, `test_impact_player`, `test_league_seasons_command`, `test_match_dynamics`, `test_stats_fairness`, `test_tournament_injuries`, `test_tournament_presentation`, `test_tournament_studio`, `test_tournament_summary_card`, `test_webapp_tournament`. `test_cdraft` (the abandoned lobby test) also fails on any machine that has been up for less than 10 minutes, with or without this change: it compares `time.monotonic()` with 600 s. The calendar, injury, import, dressing room, saved team and owner message tests were also run against a local PostgreSQL 16; the only failures there were foreign keys to invented match ids in the test data.

**Known bugs (pre-existing):** as in the sections below.

**Exact next step:** #705 is merged on the owner's word. Deploy the main bot first, then Stats HQ, and play one test match in Telegram.

## 2026-12-27 — Playing XI saved before the match, five Impact options, Playing XI picture (branch `claude/confident-galileo-cdwhfd`)

**Asked for:** a team sets its Playing XI any time before the match with five Impact Player options; the Impact Player can only be one of the five; after the toss a Playing XI graphic and no selection.

**Completed**
1. `services/team_sheet.py`: storage, rules, stand-ins for the injured, best XI. Table `tournament_team_sheets`, switch `Tournament.team_sheets_enabled` (on for every tournament, also existing ones).
2. The match (`handlers/named_teams.py`): the toss message says whose team is saved, with a button to Stats HQ; after the toss both teams go on by themselves, the picture is posted, then Match Ready. Impact Player only from the five, also after a restart and on a new injury. A concussion may still bring on anyone of the squad.
3. The picture `services/s7/lineups.py`, in the Graphics page preview.

4. Stats HQ: `GET`/`POST /api/me/team/<tournament>/<team>` (signed by Telegram, owner and co-owners only), Mini App page `/t/ID/xi/TEAM` (`static/statshub/sheet.js`), a block on My club, `/teamsheet` and `?start=teamsheet`, a line in the owners' messages.
5. Website: switch, every team's state and a form, section `team-sheets` in the Teams panel.
6. Docs.

**Pending:** nothing of this request.

**Modified files:** `models.py`, `database.py`, `league_season_service.py` (switch carried to the next season), `handlers/challenge.py` (`_send_toss_prompt`, `_after_toss_decided`, `_send_match_ready` split out, `/change` closed), `handlers/cipl_play.py` (`build_bench_from_draft`, `keep_impact_options`, toss wording), `services/injury_service.py` (`filter_impact_benches` keeps the five), `services/concussion_substitute.py` (`_squad`), `services/tournament_controlled_sim.py` (simulated matches use the saved team), `services/s7/preview.py`, `tests/test_team_sheet.py` (new), `tests/test_s7_graphics.py` (one more preview picture). Second step: `services/team_sheet.py` (`set_right`, `website`, `from_form`), `services/stats_hub/web.py`, `club.py` (`run_by`, `sheet`), `owner_news.py` (`_sheet`), `handlers/stats_club.py`, `handlers/stats_bot.py`, `static/statshub/` (`sheet.js` new, `app.js` `HQ.private`, `club.js`, `style.css`), `admin.py` (four `*_team_sheet*` actions), `templates/admin_tournament_detail.html`, `tests/test_team_sheet_hq.py` and `statshub_sheet_ui_test.cjs` (new), `statshub_club_ui_test.cjs`, `test_dynamics_admin_web.py`.

**Traps:** the picker after the toss stays for friendlies, bot matches, drafts and super overs, and in a tournament when Stats HQ is not running and a side has saved nothing. `state["impact_options"]` and `state["squad_reserves"]` are keyed by user id.

**Tests:** each file alone (setup in `CLAUDE.md`). Pass: `test_team_sheet` 35, `test_team_sheet_hq` 11, `test_dynamics_admin_web` 8, `test_stats_club` 15, `test_stats_bot` 16, `test_stats_hub` 18, `test_stats_after_match` 20, `test_stats_commands` 39, `test_stats_two_bots` 18, `test_tournament_rounds_and_sim` 58, `test_tournament_planned_winner` 52, `test_captain_review` 15, `test_match_handover` 14, `test_impact_xi_rules` 19, `test_no_overseas_rule` 25. A baseline of 18 match, Impact, injury and graphics files was taken first; the same failures after, none new. The editor was used in Chromium at 390 and 1200 px (swap, save, reload, second eleven, remove) and the website form at 390 and 1200 px. **Not tried:** real Telegram, the production database.

**Known bugs (pre-existing):** `test_bot_menu_commands` 1 (commands of the main bot without a menu entry; none of them new), and the failures listed in the sections below.

**Exact next step:** pull request #705 to `main` is open, for this and the sections below made on the same branch; the owner merges it. Then deploy the main bot first (it adds the table and the column), then Stats HQ, and play one test match in Telegram.

## 2026-12-27 — Stats HQ as the tournament management bot (branch `claude/confident-galileo-cdwhfd`)

**Asked for:** nothing of the dressing room in the main bot's Mini App; put it in Stats HQ; Stats HQ Mini App in the CMU Season 7 look; team owners get told about their progress in the tournament and about morale, unity, fans and captains. Not merged, no pull request yet.

**Completed**
1. The block is out of the main bot's Mini App (`templates/webapp.html`, `services/tournament_webapp.py` are as before the feature).
2. Stats HQ commands `/myclub`, `/spirit`, `/teamnews`.
3. Private messages to owners after each match, on by default. Switches: `STATS_OWNER_NEWS`, one per tournament on the website, one per person.
4. Mini App: My club tab, Dressing room on each team page, Dressing rooms under Table, message switch.
5. The whole Mini App in the Season 7 look; night by default, light in the guide under Display.

**Modified files**
- `services/tournament_dynamics.py`: `fold_team` returns every step, so the reasons and the chart come from the same sum as the stored figures.
- New `services/stats_hub/club.py` (figures), `owner_news.py` (messages, who wants them, `website()` for the admin page), `handlers/stats_club.py` (commands).
- `services/stats_hub/after_match.py`, `views.py` (`rooms`, `room`, `stands`), `web.py` (`POST /api/me/news`, the only address that writes, signed by Telegram), `book.py` and `media.py` (Season 7 colour and logo when none is set), `handlers/stats_bot.py`, `stats_bot.py`.
- `admin.py` (`set_owner_news`), `templates/admin_tournament_detail.html` (section `owner-news`).
- `static/statshub/`: new `club.js`, `facets.svg` (drawn by script), `mark.webp` (small copy of `assets/cmu_s7/logo.webp`); `style.css` has the theme at the top; Big Shoulders removed, `static/fonts/sairaextracondensed-extrabold.woff2` added (from `assets/fonts`, Latin only). Two older faults fixed: the big story card without a picture collapsed, and the team page failed when no match had ball-by-ball data.
- Tests: new `test_stats_club.py` (15) with `statshub_club_ui_test.cjs`; one more in `test_dynamics_admin_web.py`; `test_stats_bot.py`.
- Docs: `docs/stats-bot.md`, `docs/tournament-dynamics.md`, `BOT_COMMANDS.md`, `render.stats-bot.yaml`.

**Traps:** no new table or column; choices are rows in `stats_hub_notes` (`dm:<telegram id>`, `owners:<tournament id>`), sent messages are rows in `tournament_channel_posts` with kind `hq_owner`. A bot can write only to people who pressed Start in it. The addresses `/t/ID/club/TEAM` and `/t/ID/table/spirit` are linked from messages: keep them. `style.css` may use `{{v}}`, which `web.py` fills in.

**Tests:** each file alone, `python -m pytest -q --asyncio-mode=auto tests/<file>.py` (setup in `CLAUDE.md`). Pass: `test_stats_club` 15, `test_stats_bot` 16, `test_stats_hub` 18, `test_stats_after_match` 20, `test_stats_commands` 39, `test_stats_speed` 29, `test_stats_platform` 61, `test_stats_archive` 12, `test_stats_two_bots` 18, `test_stats_reports_bot` 10, `test_stats_hub_evidence` 6, `test_stats_hub_investment` 4, `test_stats_hub_fixture_id` 2, `test_stats_website_command` 2, `test_statstour_fielding` 3, `test_dressing_room` 15, `test_dynamics_admin_web` 7, and the other dynamics files. Screens looked at in Chromium at 360, 390 and 1200 px with a made-up tournament: no script error, nothing wider than the screen. **Not tried:** real Telegram, the production database.

**Known bugs (pre-existing):** `test_stats_fairness` 1 (same on a clean `main`), `test_match_dynamics` 2 (same on a clean worktree), `test_webapp_tournament` 1, `test_live_payload_renders_in_miniapp` (same on the commit before the feature).

**Exact next step:** the owner says whether to open a pull request to `main`. Deploy the main bot first (it adds columns), then Stats HQ, then send the owners the `?start=teamnews` link.

## 2026-12-27 — Morale, unity, captain, reputation and fans that are felt (branch `claude/confident-galileo-cdwhfd`)

**Asked for:** these existed but had no effect and users did not care. Not merged, no pull request yet.

**Found:** a happy team beat an equal unhappy one 48% of the time (1,500 engine matches, +/- 2.5), so nothing was felt. The Mini App was sent the figures but never drew them. Leaving out an injured player cost unity. Good runs, poor runs and comebacks were in the settings but never set. A title was squeezed to the same reputation as a playoff win. A team without a designated captain got no bonus and nobody was told. Captains had nothing to choose.

**Completed**
1. `Tournament.dynamics_strength` (light, normal, strong), chosen on the website. Existing tournaments stay light, new ones are normal. Values in `tournament_dynamics_config.STRENGTHS`, measured by `tools/dynamics_impact.py`.
2. `services/dressing_room.py`: message before the toss with a secret team talk (`cl_talk_` buttons), and what moved and why after the match.
3. Home crowd from fans; reputation speeds up fan growth; the faults above fixed.
4. Season 7 match-day picture has a Team spirit row; the website panel shows every team. (The main Mini App showed it too; removed at the owner's request, see the Stats HQ section above.)

**Modified files:** `models.py`, `database.py` (new column), `services/tournament_dynamics.py` (`FOLD_VERSION 2`), `tournament_dynamics_config.py`, `ctour_management.py`, `league_season_service.py`, `tournament_webapp.py`, `s7/matchday.py`, `s7/preview.py`, `handlers/challenge.py` (message and button), `handlers/cipl_play.py` (talk into the snapshot, news on the result), `bot.py`, `admin.py`, `templates/admin_tournament_detail.html`, `templates/webapp.html`, `docs/tournament-dynamics.md`, new `tests/test_dressing_room.py`, `tests/test_dynamics_admin_web.py`.

**Traps:** rows recorded as version 1 must keep folding the old way. The captain bonus is fixed on purpose: +1 batsman, +1 bowler, +0.5 all-rounder. Let's Play tournaments get the strength and the news, but not the message before the toss.

**Tests:** `test_dressing_room.py` (15) and the nine dynamics and captain review files pass, each file alone (setup in `CLAUDE.md`). `test_match_dynamics.py` has 2 failures, the same on a clean worktree. 182 related files on the first commit: 42 failures, every one also on a clean worktree of the commit before. After it only the team talk numbers changed (1.0 batting for 0.7 bowling; Attack against Stay calm wins 50.4% +/- 1.4 over 5,000 matches), and `test_dressing_room.py` was run again. The top against the bottom of the scale on Strong wins 81%, so Normal is the one to start with. Mini App and website panel looked at in Chromium at 390 px. **Not tried:** real Telegram, the production database, the new column on PostgreSQL.

**Exact next step:** the owner tries one tournament on Normal, with a captain set for every team. Ideas not built: captains choosing their own on-field captain in chat, agreed match times, tired players playing weaker.

## 2026-12-27 — Match days, daily pictures, injuries and home games (branch `claude/confident-galileo-cdwhfd`)

**Asked for:** a tournament system that fits together: matches day by day, two a day for each team, rounds kept, graphics used, everything from the website. Not merged, no pull request yet.

**Completed**
1. *Injuries count in matches.* Simulated, hand-entered and imported results now serve a match for the injured; removing a result gives it back. A player hurt mid-match joins the injury list. The timed 1/2/4-hour healing of tired-bowler tournaments is now the option "Gentle" (`injury_gentle`, off). Ladder 1 / 2 / serious 4 where `injury_max_matches` allows (3 below that).
2. *Fair home games.* Every team hosts within one match of every other; `league_schedule_service.balance_homes` repairs an existing schedule (button on the Match days page; not for Studio tournaments).
3. *Match days* (`services/match_days.py`, release mode `matchday`, see `docs/match-days.md`): calendar over the rounds, rest days, carry-over, playoffs on their own days, works across Studio stages. Nothing is simulated by itself.
4. *Website*: `/tournaments/<id>/match-days` (`admin_tournament_match_days`, `_match_day_action`), linked from the studio navigation and the schedule page.
5. *Pictures* (`services/match_day_card.py`): morning and results card, previewed and sent from the website, posted by the tournament watch. They replace the text recap of each round while they are on.
6. *Season 7 look* (asked for next): `services/s7/day.py` draws both day pictures for a tournament with the CMU Season 7 graphics; `match_day_card.facts` gathers the figures for either design, and the plain card is the fallback. Both are in the Graphics page preview (`services/s7/preview.py`) and `tools/s7_samples.py`.

**Modified files**
- `models.py`, `database.py`: `Tournament.injury_gentle`, `match_rounds_per_day`, `match_rest_every`, `match_carry_days`, `match_playoffs_per_day`, `match_day_cards`; `TournamentInjury.served_json`; `TournamentMatch.match_day`, `opens_at`; `TournamentStrictDay.target`; new table `tournament_match_days`.
- `services/league_schedule_service.py`: `is_round_locked` and `_open_round_filter` read `opens_at`; leaving the mode clears the calendar. `services/tournament_watch.py`: ticks match days instead of round deadlines, `sim_buttons` shared.
- `services/tournament_strict_days.py`, `tournament_today.py`, `tournament_daily_notices.py`, `tournament_strict_panel.py`: with match days on, a strict day is the match day (`window_for`) and a team owes every match on its last day.
- `services/tournament_studio.py`: a new stage continues the calendar. `services/league_season_service.py`: the next season goes back to rolling, with a note asking for a start date.
- `services/injury_service.py`, `tournament_workload.py`, `tournament_service.py`, `scorecard_import.py`: injuries. `services/tournament_recap.py`: `best_player` split out.
- `handlers/tournament_admin.py`, `tournament_daily_schedule.py`, `tournament_professionalism.py`, `admin.py`, templates, `static/css/admin_tournament.css`, `BOT_COMMANDS.md`.
- Season 7 look: new `services/s7/day.py`; `services/match_day_card.py` split into `facts` and `render`; `admin.py` serves the picture as PNG or JPEG by its first bytes.
- Tests: new `test_match_days.py` (26), `test_match_days_website.py` (7), `test_match_days_stages.py` (2), `test_tournament_injury_links.py` (15); `test_workload_fast_recovery.py` now sets `injury_gentle`; `test_s7_graphics.py` counts two more preview pictures (62 pass).

**Traps:** `opens_at` on a match is a copy of its day's time: change days only through `match_days` (`_restamp`). Pausing a tournament does not stop its calendar.

**Tests:** `DATABASE_URL=sqlite:///:memory: python -m pytest -q --asyncio-mode=auto tests/<file>.py`, each file alone, with `pip install "pytest-asyncio<1"`. Baseline first: 217 tournament-related files on a clean worktree, 25 failures. Same files with steps 1 to 3: no failure that is not in that baseline. The 120 affected files run again with the page and the plain cards in: nothing new either. After the Season 7 look: `test_match_days.py`, `test_match_days_website.py` and `test_s7_graphics.py` pass (the 120 were not repeated for it), and playoffs with undecided teams, a team without a logo and a long carry-over list were looked at. Page and cards looked at in Chromium at 390 and 1280 px. On PostgreSQL 16 a database made by the old version was upgraded and a tournament run through opening, results, overdue, reset and delete. **Not tried:** real Telegram, the production database.

**Known bugs (pre-existing, same on the clean worktree):** `test_league_seasons_command` 4, `test_match_summary_delivery` 4, `test_tournament_studio` 2, `test_concussion_substitute` 2, `test_tournament_summary_card` 2, and one each in `test_admin_fixture_delete_and_reset`, `test_bot_menu_commands`, `test_card_identity`, `test_challenge_league_commands`, `test_event_studio`, `test_hitfest`, `test_live_event_gameplay_registration`, `test_super_over_latency`, `test_tournament_injuries`, `test_webapp_tournament`.

**Exact next step:** the owner looks at the branch and asks for a pull request. Deploy the main bot first: it adds the columns that the website and Stats HQ read. Then try one small tournament. Ideas not built: rating penalty for tired players, temporary replacement signings, physio uses.

## 2026-12-26 — Stats HQ pages with a team chosen (follow-up to #702)

**Asked for:** fix the four findings of the last review of #702, which finished after the merge, in a new pull request. #702 and #703 are merged; #624 is closed (its commits came in with #703).

**Completed**
- The four findings: `guru._finish` counts a team's total once in "% of team runs"; the knockout timeline keeps matches the chosen team chased in; `money(c)` ranks a signing among the whole season's and then narrows to the team; final-over runs conceded and economy leave out byes.
- Every report was then compared with no team and with each team. Also wrong and fixed in `reports_people.py` / `reports_play.py`: the expected-points line used only the chosen team's players; a team without match days was given a Fair Play score (`fairplay` now returns only teams that can be judged); punctuality, qualification chances, budgets and costly drops listed other teams.
- `reports.Ctx.whole` (same filters, every team) and `Ctx.mine(name)` are the way to do this in new reports. `test_choosing_a_team_only_narrows_a_report` checks every report; `WHOLE` lists the tables that are meant to stay whole (champions, awards given, rivalries' other side).

**Tests:** `python -m pytest -q --asyncio-mode=auto tests/test_stats_platform.py` 61 passed; its five new tests fail on `main` before this. The other 14 Stats HQ and tournament stats files pass, each run alone.

**Known bugs (pre-existing, same on a clean `main`):** `test_stats_fairness.py` (1), `test_league_seasons_command.py` (4: the command now asks for an auction admin first), and those listed further down.

**Pending / exact next step:** the owner reviews and merges, then deploys Stats HQ only (the main bot does not use these files). Not tried in real Telegram or on the production database.

## 2026-12-26 — Statistics platform for every tournament (pull request #702, merged)

**Asked for:** a 24-section brief written for S7, to work for **all future tournaments**. Nothing may name a season (a test checks). Stats commands stay in Stats HQ, not the main bot. No merge, deploy or production data change without the owner.

**Completed:** read `docs/stats-platform.md` first: pages, commands, rules, estimates, audit, roadmap, what isn't recorded. The branch also holds PR #701's branch (merged in, because this builds on it) and the "Stats HQ always replies" work below.

**Files:**
- `services/stats_hub/`: `facts.py` (one row per team, player and ball, kept with the Book), `chances.py` (win estimate), `guru.py` (Statsguru), `reports.py` + `reports_play/teams/people/awards.py` (106 reports; `told` = own code, `asked` = saved questions), `whatif.py`, `versus.py` (comparison, manager page), `investment.py` split into `contracts/held/deals`, `seasons.like`, `web.py` (`/api/t/<id>/reports`, `/report/<key>`, `/guru`, `/guru/options`, `/whatif`, `/versus`, `/manager/<name>`, `/sheet/<id>/<name>.csv`), `views.py` (`chance` on a match, `slug` on a player).
- `static/statshub/`: new `platform.js`; `charts.js` `lines`; `detail.js` game ID, win chance, links; `app.js` longer share links, `HQ.copy`.
- `handlers/stats_reports.py` (18 commands), `stats_bot.py` (game IDs on fixtures, results, live; `/compare` for teams and managers), `stats_commands.py` (menu capped at Telegram's 100: some second names are no longer listed but still work).
- `admin.py` + `templates/admin_tournament_intelligence.html` + studio nav: Fair Play points and approval, saved in the existing `TournamentIntelligenceSettings.options_json["fair_play"]`.
- Tests: `tests/_stats_platform_world.py`, `test_stats_platform.py`, `test_stats_reports_bot.py`; changed `test_stats_bot.py` (menu), `test_tournament_intelligence.py` (Fair Play form).

**Traps:** ids in saved deliveries are text; a Statsguru question in an address is `name_value_name_value` with letters and digits only (`pack` in `platform.js` and `stats_reports.py` must agree); `/stats` and `/records` belong to the main bot too, so Stats HQ answers them only in private or when addressed; Player of the Match totals must use the fielding figures, which count every appearance.

**Tests:** `python -m pytest -q --asyncio-mode=auto tests/<file>.py`, each file on its own (needs `pytest-asyncio<1`). 127 related files: 2,748 passed, 20 failed; the same 20 fail on a clean worktree of `main`, so they are pre-existing. New: `test_stats_platform.py` (39), `test_stats_reports_bot.py` (10).
Phone-size Chromium (360 and 390 px, light and dark): all 106 reports drawn, no script errors, nothing wider than the screen; Statsguru, conditions, comparison, copy ID and Back clicked through. Seed data only. **Not tried:** real Telegram, the production database, Render.

**After the first review of #702 (all confirmed, fixed, tests in `ReviewedTests`, which fail on the code before):** a chosen team is followed by name into earlier seasons (`Ctx.squads`); a page's stage filter no longer replaces a report's own stage; cost for each run, wicket and award follows the stage filter (`_ratios`); Player of the Match awards count without fielding records; a win counts once however many of its players are in a group; an innings recorded only in part gives no dot %, first six balls or win % added. Memory: `book.Balls` keeps deliveries packed and the raw copy in the scorecard lines is dropped after the build. Six seasons of 93 matches: 586 MB before, 404 MB after (3 to 24 MB for each further season, was 52). After this: 10 Stats HQ suites plus `test_tournament_intelligence.py` and the studio templates, 230 passed.

**After the second and third review (nine comments, all confirmed and fixed; ten more tests in `ReviewedTests`):** with a team chosen, exchanges and rivalries no longer lose the matches where it batted second or its name sorts later (`exchanges`, `_pairs`); Best Budget Player covers every kind of signing; caught behind and caught & bowled count under pressure; a Super Over win has no margin and is not a chase or a defended total (`reports_teams.level`); an unseen powerplay is unknown in *What happens when* (`covered`); final-over economy uses the balls bowled; run-outs don't count against a bowler or bowling type (`facing` in `guru.py`); places gained use the real pick number among every team's picks. Found on the way: the auction and Impact Player awards only looked at the top 15 of another list. `test_stats_platform.py` 56 passed; the other 14 Stats HQ and tournament stats files pass; `test_stats_fairness.py` has one failure that a clean `main` has too. Both open pull requests are being watched for new comments.

**Known bugs, all older than this branch. Pull request #703 fixes the season settings, the T20 stats, the POTM totals and the Super Over tests:**
- `league_season_service.TOURNAMENT_RULE_FIELDS` misses 13 `Tournament` columns, so a new season silently starts with defaults: `special_graphics_enabled/type`, `season_number`, `workload_injuries_enabled`, `strict_daily_enabled`, `mid_match_injury_chance`, `dynamics_enabled`, `league_match_target`, `fixture_release_mode`, `fixture_batch_hours` are rules; the other three look like run state. `test_the_rule_list_covers_the_model` says so.
- `t20_championship_stats.aggregate` calls `_apply_line` without `hattricks`: a `TypeError` once a championship has a scorecard, on its stats commands and admin Stats tab. `event_studio_stats.py` shows the right call.
- `CareerStats.add` turns the all-season POTM count into "—" when one season's is unknown. `handlers/tournament.py` can already print `5+` from `recorded_counts`, but nothing fills it. PR #624 does.
- `test_player_gender`: only the test's data is at fault: its card is named "Player", which `_read_player_csv_rows` takes for a heading row. `test_super_over`: its fake database lacks methods the code now calls, so recording a Super Over result is currently not covered by a working test.

**Exact next step:** owner reviews the pull request and tries it against real data. After merging deploy the main bot, then Stats HQ. Then, if wanted: a *Champion* figure in saved forecasts, fitness on the scorecard, questions in other languages through CMU GPT.

## 2026-12-26 — Stats HQ always replies, and tournament stats leave the main bot (in pull request #702)

**Asked for:** Stats HQ sometimes gives no reply to `/statstour`; the main bot should not answer tournament stats commands when Stats HQ exists.

**Why it was silent (from the code; the Render log was not available):** `drop_pending_updates=True` threw away everything sent while the bot slept, restarted or was deployed; `_error_handler` only logged; one polling `Conflict` (normal while a deploy overlaps) stopped the process; slow answers showed nothing.

**Completed:**
1. *Never silent* — `stats_bot.py`: pending messages are kept, older than 15 minutes get "send it again" (`_skip_stale`); `_apologise` answers every failed update; a conflict is tolerated for 5 minutes (`_conflict`); `STATS_KEEP_AWAKE=on` visits the own address every 10 minutes (off by default: it uses about 744 free Render hours a month). `handlers/stats_bot.py` `patiently`: typing, a note after 8 s, gives up after 120 s. `services/stats_hub/delivery.py` `HubBot._out`: one retry after a flood wait of up to 30 s or a failed connection, never for a message that may have arrived.
2. *One bot answers* — new `services/stats_hub/shared_commands.py`: `COMMANDS`, `VIEWS` (a league's own stats/player/MVP commands), `claim` (first note of a supergroup message number answers it), `beat`/`running` (alive note, 3-minute lease), `leave_to_stats_hq` for the main bot. New table `stats_hq_notes` (`models.StatsHubNote`), created by the main bot. Main bot: guard in group -20 (`bot.py`) and a check in `handlers/challenge.py`. Stats HQ: `_mine`, `ask`, `_by_name` in `handlers/stats_commands.py`; `/start cmd_…` links in `handlers/stats_bot.py`.

**Behaviour:** group with both bots: Stats HQ answers. Stats HQ missing or deaf (privacy mode, not an admin), or the main bot's private chat: main bot sends a link that opens the answer. Stats HQ down, or no reaction in 3 s: main bot answers in full. Tables, fixtures, squads, brackets, Test Championship tables and the `/thub` family stay in the main bot.

**Other files:** `services/dm_only.py` (`parse_start_payload(allowed=)`), `handlers/tournament_help.py` (section title), four entries removed from the main bot's slash menu, `docs/stats-bot.md`, `BOT_COMMANDS.md`, `stats-bot.env.example`, `render.stats-bot.yaml`.

**Tests:** new `tests/test_stats_two_bots.py` (18). `python -m pytest -q --asyncio-mode=auto tests/<file>.py`. Also run by hand: the real `stats_bot.main()` and a second process with the main bot's guard, on PostgreSQL 16 with a fake Telegram: one answer per message, waiting messages answered, main bot took over after Stats HQ stopped. Not tried in real Telegram.

**Regression:** 238 test files that touch the bot, the league commands, Stats HQ or the schema, each run alone, four at a time. 26 tests fail; the same 26 fail on a clean worktree of `main` (2b3029b), so they are pre-existing: in `test_admin_fixture_delete_and_reset`, `test_auction_focus`, `test_bot_menu_commands`, `test_card_identity`, `test_challenge_league_commands`, `test_event_studio`, `test_franchise_auction`, `test_franchise_command_migration`, `test_league_seasons`, `test_league_seasons_command`, `test_live_event_gameplay_registration`, `test_night_outage_fixes`, `test_player_gender`, `test_t20_championship`, `test_tournament_injuries`, `test_webapp_tournament`. `test_league_commands_menu::test_live_seasons_fit_in_the_group_menu` failed before and passes now: the freed menu slots made room.

**Exact next step:** pull request when the user asks. Deploy the main bot first (creates the table), then Stats HQ. Make Stats HQ an admin in each group. Decide on `STATS_KEEP_AWAKE`, an uptime monitor or a paid plan.

## 2026-12-26 — Auction/draft investment and actual gameplay IDs (implemented; development branch)

**Asked for:** show the actual running Match ID (e.g. #124373) on the tournament fixture, and extend Stats HQ investment intelligence to both auctions and drafts.

**Completed first step:** scheduled Challenge and Lets Play launches already bind the real Match.id into TournamentMatch.match_id in the same transaction. The missing public presentation is now implemented: `services/tournament_webapp.py` exposes match_id separately from fixture id and match_no; Stats HQ list/detail/live cards, main Mini App fixture cards, admin dashboard/schedule (including search), Challenge/Lets Play HTML and rich fixtures show Game #ID. Existing scorecard links still use fixture PK. A release/reset clears the ID as before; no invented IDs for unplayed/manual fixtures. A simulated replay retains its simulated result and original ID semantics until completed; this change does not add a separate replay-attempt field or alter launch/scoring.

**Tests:** installed requirements via `python -m pip install --ignore-installed blinker -r requirements.txt pytest 'pytest-asyncio<1' socksio`. Baseline on main 2b3029b: `DATABASE_URL=sqlite:///:memory: python -m pytest -q --asyncio-mode=auto tests/test_webapp_tournament.py tests/test_tournament_table_admin.py tests/test_lp_tournament.py tests/test_stats_hub.py tests/test_stats_hub_evidence.py tests/test_tournament_professionalism_rich.py --disable-warnings`: 124 passed, 1 pre-existing fail (WebappTournamentTests.test_live_payload_renders_in_miniapp; fake DOM lacks querySelector). Same plus `tests/test_stats_hub_fixture_id.py`: 126 passed and same identical failure. New tests exercise real reservation/launch binding, bot/web presentation, release, completed ID, and Node fixture card preserving fixture link. No production operations.

**Completed second step:** Stats HQ Stats → Advanced → Investment & player value and `/tourevidence [#ID] investment [all/auction/draft/retained/other]` read actual final sold contract prices for auctions/RTM, full and expansion drafts, retentions and other acquisitions. The explicit LeagueSeason link is preferred; only an unambiguous single published legacy source is accepted. Exact card + unique team match on eligible real completed scorecards. Best/highest cost per run, wicket and POTM; costly zero output; signings without linked appearances; franchise totals separated by source. Minimum 3 recorded appearances, 30 bat balls, 18 legal bowling balls; POTM requires complete recorded award coverage. Transferred/inconsistent contracts excluded from value ranks; price zero is distinct from unknown, sums are signed contracts, not net purse costs. No invented historical prices or trade cash allocation. Shared read-only backend for bot and Mini App, source-filter deep links and docs.

**Files:** `services/stats_hub/investment.py`, `evidence.py`, `web.py`, `handlers/tournament_evidence.py`, `handlers/stats_commands.py`, `static/statshub/evidence.js`, docs and tests.

**Final focused regression:** `DATABASE_URL=sqlite:///:memory: python -m pytest -q --asyncio-mode=auto tests/test_stats_hub_investment.py tests/test_stats_hub_evidence.py tests/test_stats_hub_fixture_id.py tests/test_stats_commands.py tests/test_stats_hub.py tests/test_stats_archive.py --disable-warnings --tb=short` — 81 passed. `git diff --check` clean. Synthetic SQLite and Node tests only; no live Telegram, production Neon or real browser verification. Existing fake DOM failure remains as described above.

**Next step:** review development PR, then owner-approved merge/deploy main bot/site and dedicated Stats HQ; verify linked season contracts against real source records and a live scheduled fixture. No schema migration needed for these additions. No production changes.

## 2026-12-26 — Force start with countdown, `/dco` from any chat (pull request #700, open)

**Asked for:** a button and command that closes Trade & Retain, counts down 5/10 minutes, tags every owner and messages them from the main bot, then starts the draft; Stats HQ posts retention graphics meanwhile; `/dco` works in any group and adds/removes by @username or ID.

**Completed:** all of it, plus: `/dco` and `/downer` by reply or tapped name and while the draft is live; `/dco` in the main bot too; a second DM attempt by the franchise bot; turn alerts passed on by the main bot to people the franchise bot cannot reach; countdown in the Draft Room and on the website; per-team retention cards.

**Files:** new `services/franchise_draft_launch.py` (countdown stored in `draft.settings_json['force_start']`, `begin/stop/settle`, private calls, `main_bot_job`), new `services/franchise_draft_people.py` (`/dco`, `/downer`: parsing, people, choice of draft, `first_to_answer` so only one bot acts in a supergroup). Hooks: `services/franchise_draft.py` (`resolve_timeout`, `start`, `update_team_roles` now allowed while live), `franchise_draft_preseason.py` (`close(quiet=)`, `set_deadline`), `franchise_draft_admin.py` (`forcestart`, `forcestop`, `ANY_REVISION`), `franchise_draft_rich.py` (preview, board line), `franchise_draft_web.py` (`starts_at`), `franchise_draft_delivery.py` (calls), `bot.py` (job `franchise_draft_calls`, every 10 s), `handlers/franchise_draft.py`, `franchise_draft_v2.py`, `franchise_commands.py`, `handlers/draft.py` (main bot `/dco`), `services/franchise_bot_registry.py`, `services/stats_hub/draft_posts.py` (`_kept_card`), `static/js/franchise_draft.js` (v9), `static/js/draft_room.js` (v=9).

**Behaviour change:** `/dco Team | ids` now adds; it used to replace the list.

**Review round 1 (CodeRabbit, 10 comments; 9 fixed):** `/dco` in a group with an unfinished tournament draft belongs to that draft in both bots (`people.tournament_draft_here`); both bots share one claim per private call and give it back when it was not delivered or Telegram asks for a break (`launch.calls/_release`); last-minute call also with a 2-minute countdown; tapped names removed by position (`Seen.tapped`); two admins editing one team cannot overwrite each other (`update_team_roles(draft=)`); retention captions no longer list names; website countdown follows the server clock and ends on form pages too (`watch()` in `static/js/franchise_draft.js`, `now` in the payload). Not changed: a legacy `retained` note is not migrated (see the thread).

**Pending:** the user merges #700. Not tried in real Telegram. Website, Draft Room (320, 390 px) and one retention card were looked at in Chromium on a demo draft.

**Tests:** `python -m pytest -q --asyncio-mode=auto tests/test_draft_force_start.py tests/test_draft_people.py` — 26 passed; plus a browser test in `tests/test_franchise_draft_browser.py`.

**Regression:** after the review fixes the 99 auction, draft, franchise and Mini App files ran again, plus the main bot draft and Stats HQ files: only the pre-existing failures below. Before that: 168 file runs, each file alone, in two parts (`f2`: auction/draft/franchise/webapp; `f3`: the rest plus every draft and Stats HQ file again after the last edit). Only the pre-existing failures below; `test_draft_channel_graphics::test_a_whole_draft_in_the_channel` was updated for the new team cards and passes.

**Known limits:** in a basic group (not a supergroup) both bots answer `/dco`. A @username is only known if the person used the main bot or is seen in the message.

**Known bugs (pre-existing):** four in `tests/test_approach_miniapp_play.py`, `test_auction_focus::test_every_dedicated_auction_command_is_allowed`, `test_bot_menu_commands::test_every_registered_command_is_published_somewhere`, `test_franchise_auction::test_the_shared_helper_writes_exactly_what_admin_used_to`, `test_franchise_command_migration::test_actual_new_bot_preserves_all_historical_handlers_and_guides_every_command`, `test_cdraft::test_the_backstop_still_frees_an_abandoned_lobby` (needs uptime > 600 s), three in `tests/test_trade_fee.py`, `test_stats_fairness::test_enabled_match_is_unaffected_by_the_gate`, `test_webapp_tournament::test_live_payload_renders_in_miniapp` (all confirmed earlier on a clean `main`).

**Exact next step:** after the merge, deploy the main site, the franchise website, the franchise bot, the main bot and the Stats HQ bot together; no new tables. Possible follow-ups: owners managing their own co-owners; Stats channel posting in-draft trades.

## 2026-12-26 — Four older faults: next season's settings, T20 stats, POTM totals, Super Over tests

**Asked for:** fix all four in a pull request separate from #702 (Stats HQ). Pull request #703, branch `claude/season-settings-and-stats-fixes`, from `main`.

**Completed**
- **Next season's settings** (`services/league_season_service.py`): 13 `Tournament` columns were in neither list, so a new season silently started on defaults. Nine are rules and are copied. `season_number` is the season's own; `fixture_open_through`, `fixture_next_release_at` and `registration_closes_at` were last season's dates. `_next_season_settings` turns phased release into batches (without its first range a phased tournament can't be activated) and leaves the Season 7 design behind (its name is drawn into the cards). The admin's message says so. Tournaments that already exist are not changed.
- **T20 Championship stats** (`services/t20_championship_stats.py`): `aggregate` called `_apply_line` without the hat-trick count and crashed once a match had a scorecard. Hat-tricks are now saved with each new scorecard; older ones with three or more wickets count as not known ("—").
- **All-season Player of the Match count**: the three commits of PR #624, cherry-picked with their author. "5+" when an old season has no record.
- **Super Over tests** (`tests/test_super_over.py`): the fake session lacked calls the code now makes, so each step failed quietly. The two tournament tests now use a real in-memory database and check the fixture, the table and the match. No fault was found in the Super Over code. Two other tests expected old commentary wording.

**Tests:** `python -m pytest -q --asyncio-mode=auto tests/<file>.py`, one file at a time: `test_league_seasons.py` 29, `test_t20_championship.py` 34, `test_season_archive.py` 17, `test_super_over.py` 48, all passed. 165 related files, each alone: 3,501 passed, 26 failed; the same 26 fail on a clean worktree of `main` (among them `test_approach_miniapp_play`, `test_concussion_substitute`, `test_chase_model`, `test_player_gender`). Nine tests that failed on `main` now pass.

**Known limits:** the draft page's *Continue season* button creates the tournament too, but doesn't show the message. Not tried in real Telegram or against the production database.

**Known bugs (pre-existing):** see the regression line.

**Exact next step:** the owner reviews and merges. Close #624 afterwards. For a tournament already created on default settings, check them by hand on its Manage page.

## 2026-12-26 — Draft trades work like /atrade (DONE on the branch, no pull request yet)

**Asked for:** every trade other than the pre-draft swap works fully like `/atrade`: cash either way, more players per side, rejection.

**Completed:** from a draft's first turn `/atrade` uses the auction trade engine (cash ±, up to 3 players a side, reject, counter, withdraw, trade block, rules, window, Draft Admin approval, veto, undo). Before the first turn the 1-for-1 previous-squad swap stays as it was. Draft Room server side (`services/draft_room_trades.py`).

**Files:** `services/auction_trade_service.py` (draft phases, `drafting`, owners/Draft Admins, wording), `services/franchise_draft.py` (`check_trade`, `check_one_version`, `after_trade`, `_owe_turns`, `_follow`, `_after_undo`), `handlers/auction_trade.py`, `handlers/franchise_draft_trade.py` (`handles`: only before the start), `services/draft_room*.py`, `services/franchise_draft_delivery.py` (buttons under offers sent from the page), `services/auction_scheduler.py` (approval DMs reach Draft Admins).

**Also done:** the Draft Room Trade tab (`static/js/draft_room.js` `signedTrades`, `builder`, `sums`, `choosePack`; styles in `static/css/draft_room.css`; assets `v=8`), docs (`docs/franchise-draft.md` "Trading signed players"). Offer, counter, accept, approve looked at in Chromium at 320, 360 and 900 px against a live demo draft.

**Pending:** a pull request, only if the user asks. Not tried in real Telegram.

**Tests:** `python -m pytest -q --asyncio-mode=auto tests/test_draft_signed_trades.py` 15 passed (one is a phone browser test), `tests/test_draft_atrade_chat.py` 5 passed.

**Regression:** after the review fixes the 99 auction, draft, franchise and Mini App files ran again, plus the main bot draft and Stats HQ files: only the pre-existing failures below. Before that: 128 test files, each run alone. After the last edit (`_require_manager`) the 97 auction, draft, franchise and webapp files ran again: 2116 passed, 4 failed, all pre-existing.

**Known bugs (pre-existing):** four in `tests/test_approach_miniapp_play.py`, `test_auction_focus::test_every_dedicated_auction_command_is_allowed`, `test_bot_menu_commands::test_every_registered_command_is_published_somewhere`, `test_franchise_auction::test_the_shared_helper_writes_exactly_what_admin_used_to`, `test_franchise_command_migration::test_actual_new_bot_preserves_all_historical_handlers_and_guides_every_command`, `test_stats_fairness::test_enabled_match_is_unaffected_by_the_gate`, `test_webapp_tournament::test_live_payload_renders_in_miniapp` (earlier baseline), and three in `tests/test_trade_fee.py` (`FakeUser` lacks `vice_captain_roster_id`; checked on a clean worktree of `main`).

**Exact next step:** open the pull request when asked. Deploy the main site, the franchise website and the franchise bot; no new tables. Possible follow-up: the Stats channel does not post these trades (`services/stats_hub/draft_posts.py` `_trade` only knows the pre-draft swap).

## 2026-12-26 — Advanced Stats in the dedicated Stats HQ bot and Mini App (implemented; PR #697)

**Asked for:** put the newly recorded tournament statistics in the separate Stats HQ bot and its Mini App. Not a new bot/site: use the existing Stats HQ frontend and read-only database service.

**Completed:** all 15 `/tourevidence` categories and the existing fielding leaderboards (16 reports) have a Stats → Advanced view; the league Stats view has a link for the selected tournament/latest surviving season. Interactive rating ceiling, neutral/strength and saved-fixture selectors, and team/player multi-select dependency threshold (including the Los Reyes Jaipur example). Each board is explicitly scoped to one visible tournament; unknown data remains unknown, no historical reconstruction. Public manager rows use recorded display names or an unnamed-manager label, never a numeric Telegram ID. No raw scorecards, Telegram identifiers, forecast inputs or discipline notes returned. The Stats HQ command includes a matching Mini App button, in private and group chats. Main bot remains the recorder.

**Files:** `services/stats_hub/evidence.py` shares eligible scorecard selection, fair-play rows, qualification snapshot selection with `handlers/tournament_evidence.py`, and presents structured tables via existing evidence/fielding/qualification aggregators. `services/stats_hub/web.py` adds read-only GET endpoint with validation and existing cache; `static/statshub/evidence.js`, `stats.js`, `league.js`, `style.css` add the view, entry points and controls. `handlers/stats_commands.py`, `services/stats_hub/delivery.py` add a plain-text report link. `services/tournament_stats_evidence.py` masks numeric manager labels. Docs: `docs/tournament-evidence.md`, `docs/stats-bot.md`. Regression tests: `tests/test_stats_hub_evidence.py`, `tests/statshub_evidence_ui_test.cjs`, `tests/test_stats_commands.py`.

**Tests:** baseline on the prior PR branch: `DATABASE_URL=sqlite:///:memory: python -m pytest -q --asyncio-mode=auto tests/test_stats_hub.py tests/test_stats_commands.py tests/test_stats_archive.py` — 69 passed (bare pytest script failed import discovery, use python -m pytest). After implementation, same plus `tests/test_stats_hub_evidence.py tests/test_tournament_stats_evidence.py tests/test_qualification_history.py tests/test_statstour_fielding.py --disable-warnings` — 84 passed; final focused new API, command links, and JS interaction suite — 7 passed. Node UI harness exercises all categories, rating, fixture/model controls, dependency selection and team change. `git diff --check` clean. Attempted Chromium/Playwright on 390px mobile viewport, but system executable symlink target /opt/codex/browsers/chromium is absent, so no real-browser visual/mobile or live Telegram test. Tests use synthetic SQLite evidence only.

**Branch sync:** main advanced to 6b5b5b0 (#698, unrelated franchise draft). Merged it into the development branch, resolving only the handover prepend by retaining both sections. Post-sync focused evidence/command/JS and franchise retention tests: 15 passed.

**Pending / next step:** review PR #697, then with owner approval merge and deploy main bot/site (normal schema initialization creates qualification snapshot table) before redeploying dedicated Stats HQ. Verify Stats → Advanced from a league and direct tournament, report-specific private/group deep links, mobile layout and new S7 evidence after a real match. Historical gaps, archive-only tournaments and Fair Play award rubric remain limitations of the previous evidence implementation. No production DB changes, merge or deployment performed.

## 2026-12-26 — S7 statistics evidence (COMPLETE on development branch; not deployed)

**Completed:** named catch/drop leaderboards were already present on main. Added match-time card ratings and hands, first batting entry positions (no guessed partial-resume positions), legal delivery/over counters and first legal ball of a six-ball bowling spell, actual engine-generated verbal fights, Impact Player usage, manager and venue context including handovers, saved toss, and POTM roster ID to existing scorecard evidence. The new `/tourevidence [#ID] category` works in both main bot and read-only Stats HQ: positions/rotation by position, impact, fights, rating, gender, hands, overs, firstball, toss, manager, qual, qualmin, fairplay evidence, dependency, and coverage. Explicit catalogue gender is snapshotted at Challenge League launch, including benches. No scoring/RNG changes.

**Qualification:** new `TournamentQualificationSnapshot` captures the official qualification-race input revision after supported league results (bot or admin), before bracket advancement. Main-bot job computes neutral/strength /ctqual estimates from committed inputs, outside result recording; pending rows survive restart. Qualmin uses actual published receiving-stage membership, not projected imagined results. Corrections retain the as-observed snapshots. No S6 backfill.

**Files:** `services/record_telemetry.py`, `services/live_batting.py`, `services/cipl_match.py`, `services/tournament_service.py`, `services/tournament_stats_evidence.py`, new `services/qualification_history.py`, `models.py`, `handlers/cipl_play.py`, new `handlers/tournament_evidence.py`, `handlers/stats_commands.py`, `handlers/tournament_help.py`, `bot.py`, command and deployment docs, tests.

**Tests:** installed requirements with `python -m pip install --ignore-installed blinker -r requirements.txt pytest 'pytest-asyncio<1'`; also `pip install socksio` for the executor's SOCKS proxy (required by the Telegram test client here, not by normal production). With `DATABASE_URL=sqlite:///:memory:`, ran suites individually using `python -m pytest -q --asyncio-mode=auto tests/<file>.py`: record telemetry 9, CIPL drama 37, CIPL impact 37, fielding 3, qualification forecast 12, qualification race 11, tournament rounds/simulation 58, live batting 34, CIPL approach 85, tournament intelligence 20, tournament evidence 6, qualification history 1 — all passed. Stats HQ focused integration tests `-k 'tournament_evidence_is_available or nothing_is_ever_saved or every_view_command_answers'` 3 passed. Bot menu 16 pass / 1 pre-existing fail on both this branch and clean baseline (same pre-existing unpublished commands list); private menu remains at 100, new command appears in group menu and works from DM. Baseline for Stats HQ initially failed due to missing socksio; after installing it, the two selected existing integration tests pass on baseline. All touched core suites compared against clean base 568bbb0 or the earlier baseline captured before changes. No real Telegram or Neon calls made.

**Pending / owner decision:** Fair Play is a documented verified-discipline board, not an automatic award; approve a rubric before declaring an official winner. S6 cannot recover unknown drop fielder, fights, or historic qualification estimates. Later-spell evidence for The Hundred is intentionally unavailable. Qualification history is attached to existing tournaments; archive/deletion integration is not included. No production changes were made.

**Exact next step:** review and merge PR, deploy main bot/site (normal create_all creates the new table), then Stats HQ; test one S7 fixture and `/tourevidence coverage`, `/tourevidence qual` after the worker runs. See `docs/tournament-evidence.md`.

## 2026-12-26 — Empty paid retention places move all the way down (COMPLETE on the branch, not on `main`)

**Asked for:** 86–89 players may also use an unused 90–96 place, and "something better". The branch was restarted from `main` after #696 was merged.

**Completed:** `services/franchise_draft_preseason.py` `places()`: the paid bands share places downwards (at most 2 for 93–96, 4 for 90–96, 6 for 86–96); the free place is separate. Same switch as before (`spare_top`, admin action `retentionswap`, now called "Empty retention places"). `static/js/draft_room.js`: `placesIn` repeats the sum, new `placeStrip` shows all seven places with the rating in each, on Retain and Previous squad; price moved under the name so names fit on small phones. `static/js/franchise_draft.js` `roomIn`; `static/css/draft_room.css`; assets `draft_room` `v=7`, `draft-controls-v8`. Docs: `docs/franchise-draft-preseason.md`.

**Pending:** nothing. Not tried in real Telegram.

**Tests:** `tests/test_draft_retention_swap.py`: 8 passed; it compares the rule with every squad of up to 3/5/7 players and with both pages. 50 draft, franchise and auction Mini App files, each alone: only the pre-existing `test_franchise_auction` and `test_franchise_command_migration` failures, plus `test_cdraft::…backstop…`, which needs a machine that has been up for ten minutes (see the full-squads section). Looked at in Chromium at 360, 320 and 900 px.

**Known bugs:** the pre-existing failures listed in the next section.

**Exact next step:** owner merges and deploys the main site, the franchise website and the franchise bot.

## 2026-12-26 — Less waiting, channel graphics, retention places that move down (COMPLETE on the branch, not on `main`)

**Asked for:** an "I'm done" button, a limit on skips, a shorter timer in later rounds; Stats HQ posts draft graphics (round summary, team summary, other important moments) in the main channel; a team without 93–96 retentions may keep an extra 90–92 player. One pull request with everything.

**Completed:**
1. *Less waiting* — `services/franchise_draft.py`: `leave_draft`/`return_to_draft`, `is_away`, `turn_seconds`, `round_timers`; undo covers leaving. Settings live in the draft's `settings_json` (`left`, `round_timers`, `away_after`). `/ddone`, admin action `teamdone`, more fields in the clock form, Draft Room cards. A returning team's missed turns go to the skipped-pick queue.
2. *Channel graphics* — `services/stats_hub/draft_posts.py` (what is due, notes, sending) and `services/s7/draft.py` (drawings only, no database). `stats_bot.py`: `STATS_DRAFT_CHAT`, default `@cricmasterultra`, job `draft_posts` every 15 s. New table `franchise_draft_posts` (`models.FranchiseDraftPost`), created by `create_all` in the main site and the franchise bot, not by Stats HQ. Posts are derived from `auction_events` and the pick journal, so the draft bots do not call Stats HQ. Website switch per draft: admin action `channelgraphics` (`settings_json.channel_graphics`). `fd_rights_trade` events now carry `trade` in their details; older trades are not posted.
3. *Retention places* — `services/franchise_draft_preseason.py`: `places(cfg, ratings)` is the one rule; `spare_top` in the preset, on unless switched off (admin action `retentionswap`). `static/js/draft_room.js` (`placesIn`) and `static/js/franchise_draft.js` (`roomIn`) repeat the sum; a test compares all three.

Assets: `draft_room` `v=6`, `draft-controls-v7`. Docs: `docs/franchise-draft-preseason.md`, `docs/stats-bot.md`, blueprint and env example of Stats HQ.

**Pending:** nothing asked for. Nothing was tried in real Telegram.

**Tests:** new `tests/test_draft_less_waiting.py`, `tests/test_draft_channel_graphics.py` (10), `tests/test_draft_retention_swap.py` (5). Regression: 122 auction, draft, franchise, Mini App, Stats HQ and S7 files, each alone with `python -m pytest -q --asyncio-mode=auto <file>`: only the pre-existing failures below. Pictures looked at with a 15-team demo draft; pages looked at in Chromium at 360 and 900 px.

**Known bugs (all pre-existing):** the three listed in the Draft Room section below, plus four in `tests/test_approach_miniapp_play.py` and `test_bot_menu_commands::test_every_registered_command_is_published_somewhere`, `test_stats_fairness::test_enabled_match_is_unaffected_by_the_gate` and `test_webapp_tournament::…test_live_payload_renders_in_miniapp`, which fail the same in a clean `origin/main` worktree.

**Exact next step:** owner merges; deploys the main site and the franchise bot first (new table), then the franchise website and Stats HQ; makes the Stats HQ bot an admin of the main channel. Before a test draft, switch Main Channel Graphics off for it.

## 2026-12-26 — Full squads leave the draft visibly (COMPLETE on the branch, not on `main`)

**Asked for:** a team that retained 5 and is full after round 15 of 20 must be out of the later rounds.

**Completed:** the engine already passed over full squads (`_pass_full_teams`), but the lists still showed them. New `coming_turns` and `full_teams` in `services/franchise_draft.py`; used by `services/draft_room.py` (`upcoming`, now with the real next pick number) and `services/franchise_draft_rich.py` (`/dorder`, website order page). The signing message says "squad is complete". `static/js/draft_room.js`: "Your squad is complete" replaces the alerts hint and pick list (assets `v=4`). Docs: `docs/franchise-draft-preseason.md`. The branch was restarted from `main` after #695 was merged.

**Pending:** ideas offered to the owner, none started: an "I'm done" button for teams above the minimum squad size, a limit on repeated skips, a shorter timer in later rounds.

**Tests:** new `tests/test_draft_full_squads.py`: 3 passed (plays a whole 20-round draft). All `*draft*`/`*auction_webapp*`/`*preseason*` files, each alone with `python -m pytest --asyncio-mode=auto`: 36 files, one failure, `test_cdraft::test_the_backstop_still_frees_an_abandoned_lobby`. It fails the same on a clean `origin/main` worktree: it compares `monotonic()` with 0, so it needs a machine that has been up longer than `CHALLENGE_DRAFT_EXPIRE`.

**Known bugs:** the three pre-existing failures listed in the Draft Room section below.

**Exact next step:** owner merges and deploys the main site, the franchise website and the franchise bot; then build whichever idea they choose.

## 2026-12-26 — S6 unsold players, closing time, turn alerts, pick list (COMPLETE on the branch, not on `main`)

**Asked for:** add S6 unsold players from the main website; a closing time for Trade & Retain (set on the main website, countdown in the app, reminders to teams without a retention, automatic close); private turn alerts ("you're next", "your turn", "2 minutes left"); pick queue.

**Completed:**
1. S6 unsold: `services/franchise_draft_unsold.py` (new), admin action `poolunsold`, web part `unsold`, tab "Unsold From Last Season" in `static/js/franchise_draft.js`. `services/franchise_draft_preseason.py`: pricing split into `_quotes`, `price_cards`, `card_prices`, so cards added later (also through `pooladd`) get the performance price at once.
2. Closing time: `closes_at` and `reminders` in the preset; `set_deadline`, `settle`, `without_retentions`; admin action `preseason_deadline` (IST). `D.resolve_timeout` settles it during setup, so the bot tick, the website and the Draft Room all close it. `D.next_up` (new) replaces the same sum in the board. Countdown in `static/js/draft_room.js` (assets `v=3`) and `static/js/franchise_draft.js` (`draft-controls-v6`).

3. Private turn alerts: `services/franchise_draft_alerts.py` (new), called at the end of `services/franchise_draft_delivery.py::tick` and never able to stop it. New tables `franchise_draft_alerts` (one row per alert, claimed before sending) and `franchise_bot_reach` (who has started the bot; checked quietly with a "typing" action), created by `create_all`. Owners without the bot see a note in the Draft Room; the website lists the teams under Franchises & Owners and Readiness Check. `draft_room.version()` now also takes the person.

4. Pick list: table `franchise_draft_queue`, `services/franchise_draft_queue.py` (new). `D.resolve_timeout` signs the first legal listed player before the `skip`/`auto` policy; the legality loop moved to `_first_legal`; a refused automatic pick now skips instead of raising on every tick. Draft Room action `queue` (`services/draft_room.py`, `draft_room_routes.py`), "My pick list" on the Draft tab, one-tap pick on your turn.

**Tests:** new `tests/test_draft_closing_and_unsold.py`: 14 passed; new `tests/test_draft_turn_alerts.py`: 9 passed; new `tests/test_draft_pick_list.py`: 8 passed. Full regression: 92 auction, draft, franchise, Mini App and Stats HQ files plus the new ones, each alone: only the three known failures, identical to the baseline. Nothing was tried in real Telegram. All 33 `*draft*`/`*auction_webapp*`/`*preseason*` test files, each alone with `python -m pytest -q --asyncio-mode=auto <file>`: all passed. Pages checked in Chromium (1200, 390, 320 px). Not tried in real Telegram.

**Known bugs:** the three pre-existing failures listed in the Draft Room section below.

**Exact next step:** owner merges and deploys the main site, the franchise website and the franchise bot (the bot sends the reminders and alerts; three new tables are created at startup). Set `FRANCHISE_AUCTION_BOT_USERNAME` on the main site and the website. Then on the main site: add S6 unsold players, set the closing time, and check Readiness Check for owners who have not started the bot.

## 2026-12-26 — Draft Room: retention planner and league stats (COMPLETE on the branch, not on `main`)

**Asked for:** owners retain from the Mini App under the rules, and league stats for a season and season by season.

**Completed:**
- `services/franchise_draft_preseason.py` `keep_plan()`: retains a list together through the existing `retain()`; one failure stops all. `services/franchise_draft_web.py`: `draft_preseason_plan` (rehearses the retentions, rolls back, stores the quote) and `draft_preseason_plan_answer` (same owner, 10 minutes, same draft revision, same prices). `services/draft_room_routes.py` allows both, serves `/api/draft-room/stats` and gzips large answers.
- `services/draft_room_stats.py` (new): picks the draft's competition (auction link, then league, then the preset's recent tournament), packs `stats_hub.seasons.index` and `people`, and ties lots to players by name, then card id.
- `static/js/draft_room.js`, `static/css/draft_room.css`, `templates/draft_room.html` (assets `v=2`): My team → Retain (opens first for owners while the window is open), Stats tab, season charts and table on a player's page, last season on pool cards, two new sorts, stats in Compare.
- The branch was restarted from `main` after #694 was merged; the blueprint link commit was not in that merge and was carried over.

**Tests:** `python -m pytest -q --asyncio-mode=auto tests/test_draft_room.py`: 17 passed (one drives the page in Chromium at 320 and 360 px). 92 auction, draft, franchise, Mini App and Stats HQ files, each alone: only the three failures below, identical to the earlier baseline. Not tried in real Telegram.

**Known bugs:** the three pre-existing failures listed in the Draft Room section below. Two different players with one name share a line in the stats, as in Stats HQ.

**Exact next step:** owner merges and deploys the main site and the franchise website. Trade & Retain must be prepared and open for the Retain view; seasons must be added under League Seasons for the Stats tab. Then try both in Telegram.

## 2026-12-26 — Draft Room link in the franchise bot blueprint (COMPLETE on the branch, not on `main`)

**Completed:** `render.franchise-bot.yaml` now sets `FRANCHISE_MINIAPP_URL` to the main bot's Mini App with `startapp=franchisedraft` (names given by the owner; not opened in Telegram yet). It was blank, and a blueprint sync would have replaced a value set by hand in Render.

**Dropped at the owner's request:** picture cards for draft commands. Nothing of it was committed; draft commands stay text. Do not add them again unless asked.

**Tests:** `python -m pytest -q --asyncio-mode=auto tests/test_franchise_bot_runtime.py`: 24 passed. Known bugs: unchanged, see the next section.

**Exact next step:** owner merges, deploys the main site and syncs the franchise bot blueprint, then opens the link in Telegram. "App not found" means the Mini App short name in the URL is wrong (check @BotFather `/myapps`). The other deployment steps are in the next section.

## 2026-12-26 — Draft Room Mini App and pre-draft `/atrade` (COMPLETE on the branch, not on `main`)

**Asked for:** a Mini App for the franchise draft (player pool with filters, own team, other teams, previous squads with prices for trades, graphics), and a fix for `/atrade Prayagraj` giving no answer although the window is open. Trades are pre-draft, from the previous squads.

**Cause:** `/atrade` only knew the auction trade engine. In a draft it told owners "Only Auction Managers can manage the auction" and never looked at Trade & Retain. Complete silence comes from Telegram: a bot that is not a group admin does not get every plain command, and the main bot stays silent for auction commands in groups on purpose.

**Completed:**
- `handlers/franchise_draft_trade.py` (new): `/atrade`, `/atrades`, `/atradecancel` in an unpublished draft: picker of both previous squads with prices, send, accept, decline. `handlers/auction_trade.py` routes there. `handlers/auction.py`: part of a team name (3+ letters) is enough.
- `services/franchise_draft_preseason.py`: offers announced in the group, conflicting offers withdrawn, duplicates refused. `services/franchise_draft_delivery.py`: answer buttons on offers, one notice per season if the bot is not a group admin. `services/franchise_draft_pricing.py`: `swing()` split out of `adjustment()`, same numbers. `services/auction_trade_service.py`: `/atradewindow` names the draft window.
- Draft Room: `services/draft_room.py` (one snapshot), `services/draft_room_routes.py` (page, API, portraits; launches signed by `BOT_TOKEN` or `FRANCHISE_BOT_TOKEN`, or the website session with CSRF), `templates/draft_room.html`, `static/js/draft_room.js`, `static/css/draft_room.css`, `static/images/draft_room/`, two subset fonts. Registered in `admin.py` and `website.py`.
- Entry points: `templates/webapp.html` menu and deep links `franchisedraft` / `draft_<id>`, `static/js/franchise_draft.js`, `/draftroom` and menu buttons (`handlers/franchise_draft.py`, `franchise_draft_v2.py`, `services/miniapp_buttons.py`, `services/franchise_bot_registry.py`, `handlers/franchise_commands.py`) when `FRANCHISE_MINIAPP_URL` is set.
- Docs, `BOT_COMMANDS.md`, `franchise-bot.env.example`, `render.franchise-bot.yaml`.

**Not changed on purpose:** in ordinary auctions only Auction Managers can use `/atrade` unless the auction is paused (`tests/test_auction_permissions.py`).

**Tests:** new `tests/test_draft_room.py` (13, one drives the page in Chromium) and `tests/test_franchise_draft_trade_chat.py` (11): all pass. 91 auction, draft, franchise and Mini App test files, each file alone, with `python -m pytest -q --asyncio-mode=auto <file>`: the three failures below, the same as the baseline, plus `test_franchise_draft_browser::test_draft_browser_navigation_pagination_and_stale_responses`, which expected one link on the page; it now names both links and passes. Not tried in real Telegram.

**Known bugs (pre-existing, same on a clean checkout of a11018d):** `test_auction_focus::test_every_dedicated_auction_command_is_allowed`, `test_franchise_command_migration::test_actual_new_bot_preserves_all_historical_handlers_and_guides_every_command` (`abestXI` spelling), `test_franchise_auction::DetailsJsonContractTests::test_the_shared_helper_writes_exactly_what_admin_used_to` (`gender` key).

**Exact next step:** owner merges and deploys all services, makes the franchise bot a group admin, sets `FRANCHISE_MINIAPP_URL`, runs Trade & Retain → Prepare performance-priced draft on the real S7 draft, then tries `/atrade Prayagraj` and `/draftroom` in the group.

## 2026-12-26 — S7 correction: contracted S6 squad pool only and 120 Cr calibration

Owner requested 289 previous squad players plus the earlier approved 12 special stars, not 132 S6 unsold cards. Neon review only: moved those 132 non-rights old auction cards to existing unsold status, leaving 301 queued distinct names and card IDs, 289 rights, 12 stars, 15 untouched ₹120 Cr purses, zero signed cards. Original pricing made cheapest 300 cost ₹2,022 Cr vs ₹1,800 Cr total; theoretical max free savings ₹69.5 Cr still left an impossible draft. Recalibrated the lower base ladder (96 remains ₹23 Cr) and kept November performance formula exactly; total for all 301 now ₹1,636.5 Cr, revision 7. A mock balanced 15 x 20 assignment met role and <=83 requirements at ₹108–109.5 Cr per team without free discounts. Only one player spare, so budget/role guards matter. Production unchanged.

Changed services/franchise_draft_preseason.py (only linked contracted squad IDs plus explicit additions; collective budget data), franchise_draft_pricing.py (recalibrated base ladder), franchise_draft.py (aggregate minimum-affordability launch/live guard for opt-in preset), static/js/franchise_draft.js (show budget), tests/test_franchise_draft_pricing.py (updated anchors), tests/test_franchise_draft_preseason.py (collective guard test), docs/franchise-draft-preseason.md and this handover. Pure unit tests 6 pass; py_compile changed Python files and integration test, node --check JS pass. Full integration suite still pending (connector-only environment, previous note). Review branch SQL write and verification pass; no production writes. Next: review PR, execute integration tests and deploy before applying live setup; retain only 289 prior cards + 12 Star IDs. Proposed parity ordering still not implemented.

## 2026-12-26 — S7 correction: Special Star additions only / reverse Stage 1 draft order

Owner clarified only Special Star Players should be new entrants. Review branch now has 433 queued cards (421 original S6 auction cards plus 12 Star / Star Card additions), 289 unsigned S6 squad rights, 28 non-Star suggestions marked unsold/withdrawn, zero signed cards. Set initial rotating order to reverse frozen Stage 1 final table: Kochi → Hastinapur → Kolkata → Guwahati → Trichy → Hyderabad → Vindhya → Los Reyes Jaipur → Tamil Nadu → Rajasthan → Dehradun → Prayagraj → Lucknow → Gujarati → Bihar. Revision 5. Production unchanged. Updated operator guide and PR description; no engine code change. Optional squad-size checkpoint draft is a recommendation, pending owner decision. SQL transaction succeeded with verified counts; a fresh 433-card mock allocation filled 15 x 20 with all role/low-rating minima, each within ₹120 Cr (₹50.5–60 Cr in this low-cost example). Prior code tests unchanged. Next step: owner decides order mode, review/deploy PR, then configure the live S7 draft using the revised 12 IDs and order.

## 2026-12-26 — S7 performance draft / one preseason window (DEVELOPMENT BRANCH; not deployed)

**Completed:** opt-in performance pricing (retrieved November formula), previous-squad rights, 2/2/2 paid retention bands plus one free <=85 slot, owner-proposed and recipient-approved unsigned 1-for-1 rights swaps, close-window gate, audited confirmation flows, website/miniapp Trade & Retain screen. Prior auction and other draft modes remain unchanged. No catalogue modifications.

**Modified files:** services/franchise_draft_pricing.py (pure role scoring and quote), services/franchise_draft_preseason.py (policy, rights, trade/retention, pricing snapshots), services/franchise_draft.py (launch guard), services/franchise_draft_admin.py (preview/apply, source guards), services/franchise_draft_web.py (authenticated owner/admin API), services/franchise_draft_rich.py (preview text), static/js/franchise_draft.js (workspace), tests/test_franchise_draft_pricing.py and tests/test_franchise_draft_preseason.py, docs/franchise-draft-preseason.md (operator instructions, IDs).

**Neon review:** isolated branch cmu-s7-draft-review created from production; existing season 30 configured on that branch only (461 cards, 289 previous squad rights, 40 recommended additions, 15 untouched 120 Cr purses, 20 slots, S6 role minima and <=83 rule). Production season 30 still has 0 lots, config revision 3; no production writes. Original 421 S6 auction cards plus 40 exact active catalogue cards. A mock allocation of 15 squads of 20 satisfied role and low-rating minima and individual 120 Cr ceilings. No actual selections made.

**Tests:** baseline on fetched unchanged source: python -m py_compile services/franchise_draft{,_admin,_web,_rich}.py and node --check static/js/franchise_draft.js passed. After: python -m unittest discover -s tests -p test_franchise_draft_pricing.py (6 passed); py_compile modified Python files and integration test, node --check modified JS passed. SQL seed transaction on isolated branch passed. Full pytest/SQLAlchemy integration and browser runtime tests could not run in this connector-only workspace (pytest and SQLAlchemy absent, direct GitHub clone blocked by TLS, partial source only). New integration tests are included for CI; no claim of full regression coverage.

**Pending / exact next step:** review CI and run new integration tests plus existing franchise draft/site/auction tests in a full checkout; test the actual website on a review deployment. Owner approves merge/deploy. In production S7 workspace use Trade & Retain → Prepare performance-priced draft, recent tournament 18, main tournament IDs 8,10,13,15,16,18 and the 40 catalogue IDs in docs; confirm the preview; bind the correct Telegram group. Keep the preseason open until owners finish, close with explicit confirmation, then start. Never apply the review branch to production wholesale.

## 2026-12-25 — PR #692: review findings fixed (COMPLETE on the branch, not on `main`)

**Asked for:** watch the pull request and fix what reviewers find. Codex and CodeRabbit left 15 comments on d258a71 (13 different points). All were valid and all are fixed.

- `services/stats_hub/after_match.py`: Stats HQ keeps one note per tournament (`event_key="hq:alive"`: `claimed_at` last heartbeat, every 2 min; `sent_at` last success; `last_error`; `caption` the places it posts to). `handled()` reads that instead of an old post, so the main bot takes over within 5 minutes of Stats HQ stopping. `from_main_bot()` notes the main bot's own bracket, milestones and champions in the same list (`kind="main_bot"`), so neither bot repeats the other in one chat. A post another copy is sending, or a tournament without a group, is looked at again. Captions over 1,024 characters lose whole lines.
- `services/tournament_watch.py` (`Post.key`, bracket stays due until Stats HQ has really posted it), `handlers/tournament_admin.py`, `services/s7/season.py`, `playoffs.py`: use the above.
- `services/event_media_service.py`, `rich_media.py` (`strict_transport`): a milestone card that may have arrived is not followed by a second one.
- `services/milestones.py`, `s7/moments.py`, `s7/link.py`: portraits by player id; by name only if one player of that name has a photo.
- `handlers/challenge.py`, `s7/matchday.py`: no match-day card after the match is called off (`draft["called_off"]`).
- `services/cipl_match.py` (`inn1_batting_order`, `inn1_next_batsman_idx`), `s7/scorecard.py`: batters out or not out without facing a ball are on the card.
- `services/scorecard_delivery.py`, `admin.py`: changing to or from Season 7 also redraws batting and bowling cards.

**Tests:** `test_stats_after_match` 20 and `test_s7_graphics` 62 passed. 129 related files, each alone: 26 failures, the same tests fail on plain `main` (3b5eacc). PostgreSQL 16 with two copies: each post once, new figures. Not tried in real Telegram.

**Exact next step:** answer new review comments on #692; then the owner merges and deploys.

## 2026-12-25 — Stats HQ posts the table and the caps after each match (COMPLETE on the branch, not on `main`)

**Asked for:** after each match the Stats HQ bot sends the points table and the current Orange and Purple Cap holders, the main bot is not disturbed, and most graphics that are not about a match come from Stats HQ. "CMUmedia" is only a name (the owner confirmed), not a channel: never post to @CMUmedia. The posts go to each tournament's own group, `Tournament.announce_chat_id`.

**Completed**
- `services/stats_hub/after_match.py` (new), a job in the Stats HQ process: every 20 s it looks for tournament matches completed in the last six hours, lets a result rest 25 s, then posts table (or, in the playoffs, the bracket) and caps; in Season 7 tournaments also season milestones and the champions. No code of the main bot calls it.
- Each post is noted in `tournament_channel_posts` (`kind="stats_hq"`, `status` `hq_sending`/`hq_sent`/`hq_failed`, `event_key` `hq:...`). It is the only thing Stats HQ writes. The states are its own because the main bot's `tournament_channels.dispatch` picks up `pending` and old `sending` rows.
- `after_match.handled(session, tournament_id)`: the main bot asks it before posting the bracket and champions (`tournament_watch._bracket_posts`), milestones (`s7/season._cards`) and champions (`s7/playoffs._after`), and leaves them out while Stats HQ is posting. If Stats HQ is off or failing, the main bot does them as before.
- `services/s7/caps.py` (new): a card for each cap, sent as one album. The owner sent two samples (Golden Bat, Golden Bowl) and asked for them "in my ways", which replaced a first version with both caps on one card: title, leader with team and big figure, matches / best / average / strike rate (bowlers: economy, average), then numbers 2 to 5. Other tournaments get the same list in their own Stats HQ look. The order is the one the season's awards use.
- Points table pictures, in every look and for `/table` and `/cttable` too: dashes with "TOP N QUALIFY" (`qualification.spots_for`; none without playoffs, or where so many of each group go through but the groups share a table) and "After Match N", the last league match finished. `graphics._standings` fills `Section.through` and `Board.match`.
- Season 7 pictures from Stats HQ end in "CMU MEDIA / OFFICIAL MEDIA PARTNER" (`brand.media_foot`), after the samples.

**Still the main bot's:** everything about one match in its own chat (match day, approach board, milestones of the match, summary, Player of the Match, scorecards), round recaps, deadlines and the awards ceremony.

**Files:** also `stats_bot.py` (`STATS_POST_CHAT`, default `group` = the tournament's own group, resolved in `Desk._places`; `off` stops it), `render.stats-bot.yaml`, `docs/stats-bot.md`, `services/s7/preview.py` and `tools/s7_samples.py` (the new card), `tests/test_stats_after_match.py` (new).

**Tests:** `python3 -m pytest -q --asyncio-mode=auto tests/test_stats_after_match.py`: 16 passed. `test_s7_graphics` 57, `test_stats_bot` 16, `test_stats_commands` 38, `test_stats_hub` 18, `test_stats_speed` 13, `test_stats_archive` 12, `test_tournament_watch` 15, `test_tournament_channels` 20, `test_tournament_match_delivery` 2 and `test_bracket_image` 5 passed. `test_super_over` has the same 4 failures as before this work (baseline taken first). On a real PostgreSQL 16, with two copies running side by side and the memory filled before the match: each post once, with the new figures. With `SETTLE` at 5 s the table was an old one, because PostgreSQL reports writes late; keep it well over 10.

**`main` (3b5eacc, up to #691) is merged into this branch.** Conflicts were only in this file and `docs/stats-bot.md`. 89 related test files, each alone: 23 failures, the same 23 as on plain `main` (run in a `git worktree`). The PostgreSQL run was repeated with `main`'s new `dbcache`: new figures, each post once.

**Known limits:** not tried in real Telegram or on Render. The Stats HQ bot must be in the group. A bracket changed by hand, without a new result, is posted with the next result.

**Exact next step:** none asked for. The owner adds the Stats HQ bot to the tournament group, merges, and both services redeploy.

## 2026-12-24 — CMU Season 7 graphics, part 2: award, scorecards, match day, playoffs, two 7s, portraits (COMPLETE on the branch, not on `main`)

**Asked for:** all six suggestions: Player of the Match card, batting and bowling scorecards, a match-day card before the toss (logos, positions, last five, head-to-head), playoff bracket and champions cards with a special card for the final, two 7s on the match summary, and player portraits. All in the frozen look of the board (section below), only for tournaments with the Season 7 design (`services/s7/link.py`).

**Completed**
1. Player of the Match: `services/s7/award.py`. In a Season 7 match it replaces the player's collectible card, also when "inline" is on in the settings; the "POTM card" switch still turns it off. If it fails, the old card is used as before.
2. Batting and bowling scorecards: `services/s7/scorecard.py`. `scorecard_delivery.render_card` asks it first, so /lastscorecard and simulated matches use it too. Matches played with approaches never had these pictures: all four are now posted as one album after the match, and kept for /lastscorecard.
- Both go out from `award.after_match`, called by `tournament_match_delivery.py` ("extras"), `handlers/cipl_play.py` and `handlers/super_over.py`.
3. Match-day card: `services/s7/matchday.py`, posted by `handlers/challenge.py` (`_after_pitch_selected`) above the toss. The toss waits at most 4 seconds for it. It is removed again if the match is called off (`draft["matchday_msg_id"]`). The final has its own drawing with a frozen cup.
- New ice pieces from `tools/s7_winter_art.py` (`words`, `trophy`): `final`, `champions`, `versus`, `trophy.webp`. The existing pieces came out byte for byte the same.
4. Bracket and champions: `services/s7/playoffs.py`. `bracket_image.render` asks it first (the group post after each result, `/tbracket`, stage posts); more than 4 rounds or 8 matches in a round keeps the plain picture. The champions card goes out in the chat where the final was played (`award.after_match`), or in the announcement group when the final was simulated or entered by hand (`tournament_watch._champions_post`). The award ceremony's own photos are unchanged.

5. Match summary: `services/s7/summary.py` redrawn in the winter look with both innings as a 7 cut into their overs (brighter = more runs, snowflake = wicket). The overs travel in the summary payload as `over_by_over` (`cipl_summary_payload`, `tournament_simulation_cards.build`, an accepted keyword of `generate_match_summary`). Older matches, The Hundred and Super Overs have none and get a whole 7. It is now a JPEG, 2048 px wide.
6. Portraits: the tournament page > Graphics lists the leading batters and bowlers without a photo, each linked to Players > Edit (`link.stars_without_photo`). The photos themselves are the owner's to upload.
Also: the admin preview page shows nine cards at half size, and `python3 -m tools.s7_samples OUT` draws all of them.

**Pending:** nothing asked for. Not tried in real Telegram, on Render or on the live database. The milestone cards and the Stats HQ boards still wear the first, flatter ice look.

**Tests:** `python3 -m pytest -q --asyncio-mode=auto tests/test_s7_graphics.py`: 57 passed. Wide run, 172 files, each alone with its own sqlite database: 155 pass. The other 17 have failures that are the same tests on `main` (b357905) and on 490a612, checked in a `git worktree`: `test_admin_fixture_delete_and_reset`, `test_card_identity`, `test_challenge_league_commands`, `test_cipl_death_benchmark`, `test_concussion_substitute`, `test_event_studio`, `test_league_seasons`, `test_league_seasons_command`, `test_live_event_gameplay_registration`, `test_match_summary_delivery`, `test_super_over`, `test_super_over_latency`, `test_t20_championship`, `test_tournament_injuries`, `test_tournament_studio`, `test_tournament_summary_card`, `test_webapp_tournament`.

**Everything is flat now; the frozen winter look is gone.** The owner sent the first approach board (`git show 5eac723:services/s7/board.py`), said to stick to that look, and then asked for the other cards in it too. `services/s7/flat.py` holds what the cards share: the header with both sides in their own ice, the players' lines, the runs-each-over bars, the banner, the totals strip and the cup. On it: `board.py` (drawing version 4; batters name, overall, runs, balls, sixes, fours, strike rate; bowlers name, arm and style, overall, overs, maidens, runs, wickets, dots, economy), `scorecard.py`, `award.py`, `matchday.py`, `summary.py` (the two 7s are gone: the owner found them weird and too big; both sides now stand in the header with logo and score, and the overs are a bar chart, two bars an over) and `playoffs.py`. All are 1280 px wide JPEGs. Only the drawings changed: what is posted, when, and from which data is as described above. Removed, all added on this branch: `winter.py`, `frozen.py`, `tools/s7_winter_art.py`, `assets/cmu_s7/winter/` (last in e2e321e). Mentions of glass, ice figures and winter pieces above and below describe those earlier drawings.

**Tests after this:** `test_s7_graphics.py` 57 passed; `test_cipl_card_image.py` with the ISPL card tests 83 passed; 37 files around the changed cards run each on its own: 33 pass, and `test_challenge_league_commands` (1), `test_match_summary_delivery` (4), `test_super_over` (4) and `test_tournament_summary_card` (2) fail in the same tests as on `main`. The 172-file run above was before this redraw.

**Exact next step:** none asked for. The owner plays one test match in Telegram before the season; then merge to `main` when they say so.

## 2026-12-24 — CMU Season 7 "The New Era" graphics (COMPLETE on the branch, not on `main`)

**Asked for:** a CMU S7 graphics package: match summary, milestone, tournament milestone, Match Approach card (like ISPL and CIPL), points table and the rest of the tournament stats bot. The owner sent the season logo and a PDF with 15 team logos.

**Switch:** tournament page on the website > Graphics > "CMU Season 7 — The New Era (all graphics)". It is `Tournament.special_graphics_type = 4`, for Challenge League tournaments only. Off everywhere until chosen. No database change.

**Completed**
- Match summary, Super Over summary, and the previews on the tournament page.
- Milestones in a match: 50, 100, 3 and 5 wickets, hat-trick, stands of 50 and 100, team 100, 150 and 200. The card replaces the configured GIF in these tournaments only. If it can't be drawn, the GIF goes out as before.
- Tournament milestones after a match: 250 to 1,500 runs, 10 to 50 wickets, 25 to 100 sixes by a player; every 100 sixes and 5,000 runs by the whole tournament. At most 4 cards a match. Worked out from the stored match figures, so nothing new is saved.
- The Match Approach board and the innings-break card, then the third design (since replaced: see part 2). The owner had turned down the first (too crowded; `git show 5eac723:services/s7/board.py`), then gave a written brief that replaced the second (the 7 as the innings; `git show ed6671d:services/s7/board.py`): winter broadcast look, frozen score in the middle, logos in glowing ice borders in the top corners, glass stat cards, snowflakes on the bar chart, frosted pitch. Each batter: name, overall, runs, balls, sixes, fours, strike rate. Each bowler: name, arm and style, overall, overs, maidens, runs, wickets, dots, economy.
- The board is 2048 px wide. Telegram makes photos smaller itself, so real 4K would only be slower to send. Drawing takes about 0.17 s here and adds about 33 MB more at its peak than the league card.
- Every Stats HQ picture, with all 15 teams in the points table.
- The 15 franchises are recognised by full name and always wear the season's logos. Other teams keep the logo and colour set on the website.

**Files**
- `services/s7/winter.py`, `assets/cmu_s7/winter/` (new): the ice pieces the board pastes. `python3 -m tools.s7_winter_art` makes them again (20 s); run it after changing `winter.W`, `H` or `S`.
- `services/s7/` (new): `brand` (colours, lettering, logos), `link` (which tournaments, sides, portraits), `summary`, `milestone`, `moments`, `season`, `board`, `table`, `preview`. `assets/cmu_s7/` (new). Bump `board.VERSION` when the board's drawing changes.
- `tools/s7_samples.py` (new): `python3 -m tools.s7_samples OUT` draws samples.
- `services/match_summary_card.py`, `card_identity.py` (`summary_visuals`), `ispl_card_image.py` (`jpeg_for`), `event_media_service.py` (`fire_event_media(picture=)`, `_send_drawn`), `tournament_match_delivery.py` ("extras" posts the tournament milestones).
- `services/stats_hub/graphics.py` (look "s7", `Cast.tour`), `boards.py` (`read(table_rows=)`).
- `handlers/cipl_play.py` (`_cipl_board`, `_fire_milestones_async(tournament_id=)`), `handlers/super_over.py`.
- `admin.py`, `templates/admin_tournament_detail.html`, `static/js/admin-captain-broadcast.js`: the choice and its preview.
- `tests/test_s7_graphics.py` (new), `docs/stats-bot.md`.

**Tests**
- `python3 -m pytest -q --asyncio-mode=auto tests/test_s7_graphics.py`: 42 passed. After the board was redrawn, the CIPL and ISPL card, `test_cipl_drama`, `test_cipl_no_rewind` and Captain Broadcast suites were run again: all pass.
- 167 related test files, each run by itself with its own SQLite file: the same failures as on the untouched code (checked in a `git worktree` of the commit before this work), nothing new. Already failing there: one test each in `test_card_identity`, `test_event_studio`, `test_live_event_gameplay_registration`, `test_admin_fixture_delete_and_reset`, `test_challenge_league_commands`, `test_cipl_death_benchmark`, `test_league_seasons`, `test_super_over_latency`, `test_tournament_injuries`, `test_webapp_tournament`; two in `test_tournament_studio`; four each in `test_league_seasons_command` and `test_super_over`.
- Real stats bot commands (`/cttable`, `/leaders runs`, `/mvp`, `/form`, `/results`, `/ctfixtures` and others) through the test harness of `test_stats_commands.py`; the pictures were looked at, and so were all samples and the preview page.
- Setup: `pip install -r requirements.txt --ignore-installed blinker`, `pip install "pytest-asyncio<1"`.

**Known limits**
- Not tried in real Telegram, on Render or against the live database.
- The board is for tournament matches played in the chat, six-ball overs, up to 20 overs. ODI, The Hundred, Lets Play and Mini App matches keep their cards.
- Batting and bowling innings scorecards and the Player of the Match artwork are unchanged.
- A player shows on a card only with a portrait of their own; otherwise the team's logo is there.

**Exact next step:** the owner merges and Render redeploys. Then choose the design on the Season 7 tournament's page, check the 15 team names match, and play one match in a test group.

## 2026-12-25 — Fixes for review findings on the last 20 merged PRs (COMPLETE, merged with #691)

**Asked for:** "Watch last 20 merged PRs and fix all the bugs they mentioned". Read: #665, #666, #669, #672-#688. Only #665, #666, #669, #684 and #685 have review findings; on the others the review bots did not run or found nothing.

**Already fixed before this session:** all of #684 and #685 (the last two in #687), and from #666 the team-specific goals, mission rewards and first preview fix.

**Completed**
- #666 Quick Tour (`services/event_quick_tour.py`, `services/event_studio_admin.py`, `static/js/event_quick_tour.js`): fully dated schedules get their rounds by date; partly dated ones out of order are refused; a year-9999 date is an error message, not a 500; team order is only locked by JSON in JSON mode; the preview counts only lists; sending the same form twice opens the first draft (the slug comes from the form and a per-page token).
- #666 missions (`event_studio_missions.py`, `event_studio_play.py`): `undefeated` waits until no playoff is undecided, and is paid when the playoffs go ahead without the team.
- #666 `record_telemetry.phase`: personal campaigns (`official_event`) use the engine's phases, so an ODI powerplay is 10 overs. T20 death overs there are now the engine's 4, not 5. Matches in progress keep the phases already recorded.
- #666 `handlers/event_onboarding.py` (welcome shows the team's own goal), `static/js/events_hub.js` (a mission without a reward no longer breaks the page).
- #669 (`services/rewind/prizes.py`, `views.py`, `services/user_reset_service.py`, `docs/CMU_REWIND_2026.md`): the freeze closes unfinished games, so a late turn is either ranked or refused; packs and winners are locked while granting; Reset User locks the account first; pending prizes are no longer called awarded; the rule for winners banned after the freeze is documented.
- #665 `handlers/cipl_play.py`: a settled match gets its missing final scorecard before its live state is cleared. If saving fails, the state is kept.

**Not changed, on purpose**
- #666: a ball picked before a fixture's hard end still counts if it finishes just after. Older behaviour, and fairer to the player.
- #666: an older build cannot score new missions. Do not roll back while a mission campaign is live.
- #669: `/notifications off` in the instant between the last check and the send. The check already runs right before sending.
- #669: a restart between reserving and sending loses that one reminder. The reviewer called fixing it a poor tradeoff.

**Tests**
- 116 related files, one process each, 4 at a time (`python -m pytest -q --asyncio-mode=auto <file>`): the same 31 failures on `b357905` and on this branch; 2,558 passed before, 2,569 now (11 new tests). The new tests fail on the old code.
- PostgreSQL 16, real concurrent transactions: late turn (two ways), reset against grant and pack rename against grant all go wrong on `b357905` and right here.
- Browser: the Quick Tour form, old against new.
- After merging `main` (#689, #690): 203 files, 4,786 passed; the 43 failures are the same ones plain `main` (`f4b8817a`) has.
- Not run: the other test files, real Telegram, the live database.
- Setup: `pip install -r requirements.txt --ignore-installed blinker`, `pip install "pytest-asyncio<1"`.

**Known bugs:** the 31 failures above are older than this work (among them `test_innings_break_messages` 5, `test_approach_miniapp_play` 4, `test_match_summary_delivery` 4, `test_super_over` 4). They were not investigated.

**Exact next step:** deploy before 00:05 IST on 1 January 2027, when the Rewind prizes freeze. Then go through the 31 older failures, starting with `tests/test_super_over.py`.
## 2026-12-25 — Stats HQ: fast /statstour and /seasons, working Records buttons (COMPLETE, merged with #689)

**Asked for:** `/statstour` and `/seasons` take too long; fix the root cause, and drop the stats card pictures if they are part of it. Then: "Clicking records in /seasons also didn't work".

**Root causes**
- `/seasons <player>` opened every scorecard (over 100 KB each) about five times per question: `player_profile` ran `boards` once per season plus once for all time, and `boards` read each season twice.
- Opening `/seasons` read every scorecard to find two cap holders (`stat_leaders`).
- `league_records.config()` loaded a deleted season's whole match archive (6.5 MB for 29 matches) to read two small settings, many times.
- Stats HQ forgot everything after ten minutes, and one new result meant downloading all scorecards of the tournament again.
- Drawing pictures: 0.1 to 0.4 s of processor time, so 1 to 4 s on Render's free plan (0.1 CPU).
- Records: `ls_` buttons were split on `_` from the left, so `powerplay_runs`, `death_wkts` and the like were refused as "from an older card". The other categories were only slow. A failure after a tap said nothing.

**Done**
- `services/scorecard_lines.py` (new): each scorecard once, without deliveries, packed; also archives and fielding.
- `league_records.short_evidence`, `boards` reads a season once, `player_profile` shares its matches.
- `tournament_service.cap_holders`, `match_scorecards(short=True)`; `league_season_service.preload`; `player_stat_splits.live_matches(totals_only=)`, which also skips matches the player wasn't in.
- `models.py`: `LeagueRecordConfig.archive_json` and `StatsSeason.player_match_stats_json` are `deferred`: loaded when used. No database change.
- `handlers/tournament.py`: `/statstour` works in a thread (`_player_cards`), so it no longer blocks the bot.
- `handlers/league_seasons.py`: button parsing, a message when a tap fails.
- `services/stats_hub/dbcache.py`: long texts are fetched once per row version (`xmin`), kept up to 64 MB; answers are kept six hours instead of ten minutes, still only while their tables are unchanged.
- `handlers/stats_commands.py`: `PLAIN` (no picture for these two), `warm()`; `stats_bot.py` calls it at the start; `services/stats_hub/delivery.py`: `pictures(draw=False)`.
- The main bot uses the shared parts too, so its `/seasons` and `/statstour` get faster as well.

**Measured** on 0.1 CPU with 100 ms per database trip, while another program writes every second:

| | Before | Now |
|---|---|---|
| `/seasons` | 1.9 to 2.8 s | 0.01 s |
| `/seasons <player>` | 9.4 to 13.7 s | 0.6 to 0.8 s |
| `/statstour <player>` | 1.3 to 6.2 s | 0.7 s |
| Records button | 4.4 to 5.0 s | 0.3 s |
| Fielding button | 3.1 to 6.7 s | 0.4 s |

Preparing at the start takes about 13 s there. Peak memory 170 MB of 512.

**Tests**
- 141 answers and buttons (players, filters, seasons, records, files) compared with `b3579055` on a PostgreSQL copy with one archived season: all identical, except that the broken buttons now work.
- `pytest --asyncio-mode=auto`: `test_stats_speed.py` 29, `test_stats_bot/hub/archive.py` 46, `test_stats_commands.py` 38 passed.
- Portal, league and record tests: 5 failed, 188 passed, the same five on `b3579055`. The wide run: the same 30 failures and 30 errors. 20 more files using the changed helpers: the same 9 failures.
- Mini App browser checks: no failures.

**After the review of #689**
- `stats_bot.read_only`: bringing a season up to date (`sync_series`) no longer sends an UPDATE. It locked the row against the main bot until the answer was ready, and sent the rest of that session past the memory. `attached_tournament_ids` therefore also counts seasons linked in the session.
- `dbcache._with_texts`: a row written between the two reads is read again whole, so a new scorecard never stands beside an old result.
- `scorecard_lines`: damaged deliveries no longer hide the match's good lines.
- `league_seasons`: a card closed during an edit is not sent again.
- `tests/test_stats_commands.py`: the picture tests wait for the drawing. With four test runs at once it could take longer than the bot's 0.6 s, and one test failed.

**Known limits:** not tried on the live database, on Render or in real Telegram. The first question about a filter like `| Death` still opens the player's own matches, about 1 s.

**Merged with `main` at `253f84e9` (#690):** only this file conflicted, both notes kept. After it: Stats HQ tests 113 passed; portal, league and record tests 179 passed and the same 5 failures as before. `test_mtest_arena_api.py` passes alone (24) but has 18 failures when run after the other ISPL/Test files; `main` alone does exactly the same (checked in a worktree), so that is test pollution, not this work.

**Exact next step:** #689 is merged; `cmu-stats-hq` redeploys. Wait for `Player and season figures ready.` in the log, then try `/seasons`, a player, and Records → Death overs. Still stopped, only with a yes: the main bot handoff (section below).

## 2026-12-25 — ISPL and Tests: pause, resume, Impact and Mini App scorecards (COMPLETE on the branch, not on `main`)

**Asked for:** `/rcl`, `/pause` and Resume must work in ISPL and in `/mtest`, `/test`, `/ctest`; Impact in ISPL only ("not in test"); both need the Mini App scorecard Lets Play and CIPL have.

**Completed**
- Tests can be paused and continued: `/pause`, `/saved`, `/continue`, the ✅ Ready card, `/clearmatches` (saved too) and `/undoclear`. Same rules and cost as other matches. The captain gets a full clock and an open draw offer lapses. Any group can host the rest.
- The monthly Grand Final can't be paused: its deadline keeps running and an unplayed final goes to the table leader.
- `/resume` with nothing live continues a match paused in this chat; `/resume <MatchId>` continues that saved match. This applies to all over-by-over matches.
- `/impact` in a Test says Test cricket has no Impact Player. `/playapp` in a Test says it is played in the chat.

- ISPL: `/rcl`, `/resume`, `/pause`, `/continue` and `/impact` already worked. `tests/test_ispl_pause.py` now proves it at each of its seven questions, 50-50, tape ball and batting powerplay included.
- ISPL's Mini App scorecard: a 9s column, a chip and badge for nines, extras that include the 50-50 swing in both innings, and a line with the innings' 50-50, tape overs and batting powerplay. The first innings' extras of every over-by-over match used to read "unavailable" during the chase; fixed.

- Tests have a Mini App scorecard: both sides' two innings, day and session, situation, win/draw/loss bar, the pair and bowlers, recent overs, conditions, days, full cards for each innings, commentary, squads, result and Player of the Match. Live it is read from the state; afterwards from the stored cards, so it also works for Tests finished before this change.
- 📊 View Match is a button on the launch, resumed, Stumps/session and result messages, and sits in "⚙️ Manage match" on every prompt and over card.
- The Mini App can only read a Test: every play, abandon, autoplay and settle route refuses it, and a captain's secret plan is never sent.
- The last column of the ordinary scorecard was too narrow: "215.4" and "10.50" ran into the column before. Fixed for all formats.

- After CodeRabbit's review of PR #690:
  - `/api/webapp/match/init` could start a paused or finished match over from ball one, as a playable Mini App match. Lets Play had this on `main` already. `init_match_for_webapp` now refuses every Test and every paused, completed, abandoned, expired or cancelled match.
  - A conceded Test keeps the batting and bowling cards of the innings it cut short.
  - A finished Classic's page shows its sessions. The poster now stores them (`log`, `note` on each day); older posters show who won each.
  - `/resume` and `/continue` find this chat's paused match behind ten newer ones elsewhere (`list_saved(chat_id=)`), and `/resume` looks for it before a Live Event fixture.
  - The ISPL scorecard test plays a fixed match (`begin(seed=7)`).

**Pending:** nothing.

**Files**
- `services/saved_match_service.py`: `is_test`, `is_saveable`, `participants`, `describe`, `clean_state` handle a Test (sides in `teams`, innings in `view`).
- `handlers/cipl_pause.py`: `_playable`, `_captain_uid`, `is_waiting`, `has_waiting`; Tests hand over to `mtest_play.put_away` and `mtest_play.reopen`.
- `handlers/mtest_play.py`, `handlers/fiveday_play.py` (`HELP_LINE`), `handlers/match.py` (`resume_handler`), `handlers/match_control.py`, `handlers/cipl_play.py` (`impact_handler`), help texts.
- `services/ispl_rules.py` (`street_calls`), `services/crickidex_arena.py`, `services/cipl_match.py` (`inn1_extras` always kept), `static/cricket/app.js`, `approach.js`, `index.html`, `style.css`.
- `services/mtest_arena.py` (new: the payload, `log_spell` for a Classic's commentary in `state["spells"]`), `static/cricket/test-match.js` and `test-match.css` (new: the page; `app.js` hands over when a payload has `testMatch`).
- `services/match_webapp_service.py` (`is_test_match` and its guards), `admin.py` (poll, raw state, autoplay status), `services/mtest_scorecard.py` (`fow_names`), `handlers/mtest_play.py` (`view_row`).
- `tests/test_mtest_pause.py`, `test_ispl_pause.py`, `test_ispl_arena.py`, `test_mtest_arena.py`, `test_mtest_arena_api.py` (new).

**Tests** (each file alone, `python3 -m pytest -q --asyncio-mode=auto <file>`)
- `test_mtest_arena` 8, `test_mtest_arena_api` 24, `test_mtest_pause` 18, `test_saved_matches` 31, `test_mtest_play` 39, `test_fiveday_play` 48, `test_match_controls` 17, `test_impact_command` 16, `test_threetc_play` 69, `test_match_resolver` 54: all pass.
- Fail the same way in a clean checkout of `b357905`: `test_impact_player::test_persist_stats_lookup_includes_inactive_impact_player`, `test_bot_menu_commands::test_every_registered_command_is_published_somewhere`, `test_tournament_injuries::...restores_the_bench_before_rendering_the_impact_button`, `test_live_event_gameplay_registration::test_official_over_card_matches_ordinary_cipl_and_survives_innings_and_restart`.
- All 612 test files, each run alone, after the review fixes: 78 tests fail, and the same 78 fail on a clean checkout of `main` (`b357905`). No new failures. `test_ai_captain_weighs_the_street_engine` can also fail by chance: 1 run in 24 on each side. The new checks fail without the fixes.
- Browser (Chromium, 320 and 390 px, light and dark) with payloads from real matches: no page errors, nothing too wide.
- Setup: `pip install -r requirements.txt --ignore-installed blinker`, `pip install "pytest-asyncio<1"`.

**Known limits:** a Test's ball-by-ball commentary goes when its innings closes; the page then shows the wickets. Not tried in the live bot. Seen, not touched: on the ordinary arena's light theme the "Need … from …" bar is hard to read.

**Exact next step:** the owner merges and Render redeploys, then tries 📊 View Match in a real `/mtest`.

## 2026-12-24 — Stats HQ: the /cricinfo website's features (COMPLETE on the branch, not on `main`)

**Asked for:** "take features from current /cricinfo (main bot) into the new stats bot".

**Completed**
- League pages (`/l/<scope>/<ref>/...`): `matches`, `explore`, `records`, `versus`, `grounds`, `ground/<name>`, `trades`, `download`. A league player's page has last matches, form, splits and phases. Choices are in the address as `name.value`.
- Excel and CSV: `/download/<scope>/<ref>.<xlsx|csv>`; `/download/t/<tournament id>.xlsx` for a tournament outside a league. In Telegram the file goes through `WebApp.downloadFile` (8.0 or newer), else the browser.
- Chat commands `/grounds`, `/trades`, `/download`. The slash menu now has 98 of Telegram's 100 commands.
- Already there before: live scores, news, tables, playoffs, squads, captains, season comparison.

**Files**
- `services/stats_hub/archive.py` (new): reads through the website's own `cricket_portal_*` and `league_records`, with `Shown` as the competition. It lists only public seasons and keeps parsed scorecards without their ball-by-ball rows.
- Hooks for it in shared code, no change for other callers: `league_season_service.seasons` (`shown_seasons`), `cricket_portal_statistics._games` (`held_games`), `league_records.boards(source=)`, `cricket_portal_export._prepare_games` (skips prepared games).
- `services/stats_hub/web.py`: `/api/seasons/<scope>/<ref>/<kind>`, `/download/...`.
- `static/statshub/archive.js` (new), `league.js`, `app.js`, `stats.js`, `style.css`; `handlers/stats_bot.py`; `docs/stats-bot.md`.

**Tests**
- `python -m pytest -q --asyncio-mode=auto tests/test_stats_archive.py tests/test_stats_bot.py tests/test_stats_hub.py`: 46 passed. `test_stats_archive.py` checks that a draft season leaks nothing and that figures equal the website's.
- `tests/test_cricket_portal_*.py`, `test_league_records.py`, `test_league_schedule.py`, `test_live_records.py`, `test_record_telemetry.py`, `test_league_history.py`: 139 passed, the same on `15ce2390`.
- The wide run from the section below: the same 30 failures and 30 errors as the baseline, nothing new.
- Browser: 23 new screens at 320 and 390 px, none broken or too wide.

**Known limits:** saving a file inside Telegram was not tried on a real phone. A season kept only as totals has no matches, grounds or splits. Not tried against the live database.

**Exact next step:** the owner merges and Render redeploys. Then check `/download` in Telegram and the Download page inside the Mini App. Offer once to finish the stopped work (section below).

## 2026-12-24 — Stats HQ: speed (COMPLETE on the branch, not on `main`)

**Asked for:** "New stats bot is too slow (both Mini App and command mode)", and "take features from current /cricinfo (main bot) into the new stats bot". Speed is done; the `/cricinfo` features are next.

**Cause:** the database is about 100 ms away and each screen asked it 20 to 125 questions, every time.

**Completed**
- `services/stats_hub/dbcache.py` (new): answers to plain SELECTs are kept in memory until the write counts (`pg_stat_user_tables`) of their tables change. One look-up every 4 s while in use, none after 90 s without a reader. Changed answers are read again in the background. Anything else than a SELECT gets a real transaction, and that session then reads from it. `Kept` does the same for worked-out results. PostgreSQL only.
- Ready-to-send API answers are kept too, the main pages are prepared at the start, and the scripts go out as one compressed file (`/assets/all.js`).
- The Mini App shows what it has at once (also from the last visit, in `localStorage`) and redraws quietly if newer figures arrive, never over a filter in use.
- The bot sends the text first when a picture takes over 0.6 s, then edits the picture in, unless the message changed meanwhile.
- Fewer repeated look-ups in the shared helpers.

**Measured** with 100 ms added to every database trip (not on Render): home 4.4 s, then 2.1 s every time -> 4.2 s once, then 1 ms. Tournament page 5.4/2.7 s -> 2.7 s/1 ms. `/table` 10.7/3.5 s -> 3.3 s/18 ms. `/tteam` 14.3/12.4 s -> 2.0/0.35 s.

**Files**
- `services/stats_hub/dbcache.py`, `tests/test_stats_speed.py` (new). `stats_bot.py`: `remember_reads`, `_get_ready`.
- `services/stats_hub/web.py` (kept answers, `app.warm`, `all.js`), `delivery.py` (`PATIENCE`, late pictures), `records.py`, `book.py`, `graphics.py`, `media.py`, `views.py`.
- `services/cl_tournament_view.py` (`team_forms`), `services/tournament_webapp.py`, `services/team_of_tournament.py`: one query instead of one per team or player. The main bot uses these too; results are the same.
- `static/statshub/core.js`, `app.js`, `index.html`. A new script must be added to `web.SCRIPTS`.

**Tests**
- `python -m pytest -q --asyncio-mode=auto tests/test_stats_speed.py tests/test_stats_hub.py tests/test_stats_commands.py tests/test_stats_bot.py`: all pass.
- About 1,800 related tests against a baseline taken on `15ce2390`: the same 30 failures before and after (among them `test_bot_menu_commands::test_every_registered_command_is_published_somewhere`, `test_webapp_tournament::test_live_payload_renders_in_miniapp`), and the same 30 errors, all `test_t20_championship.py` in a combined run.
- Browser: 67 pages at 320 px, the click-through, a changed name and a hidden tournament, against a local PostgreSQL 16.
- Setup: `pip install -r requirements.txt --ignore-installed blinker`, `pip install "pytest-asyncio<1"`.

**Known limits:** not tried against the live database, real Telegram or on Render. The first visit after a sleep is still slow on the free plan.

**Stopped by the owner:** moving the tournament commands off the main bot. Unfinished, only in a local git stash. Ask before continuing.

**Exact next step:** done, see the section above.

## 2026-12-24 — CIPL picture scoreboard connected to league matches (COMPLETE on the branch, not on `main`; switch is OFF)

**Asked for:** a picture scoreboard on CIPL's over-by-over card, as ISPL and 3TC have, but dark, without commentary, and unique. The owner saw the "ground" samples and said "yes, connect it to cipl": league matches up to 20 overs first, tried in one test group.

**Completed**
- The bowler, bowling plan and batting approach cards of a league match lead with the live board; the bar at its foot asks the side whose pick it is. The text figures fold under it; buttons and captain mentions are unchanged. The innings break leads with the finished innings' card.
- `cipl_card_image.applies` decides which matches: `/cipl`, `/ciplbot`, `/cmulti` and other league commands, six-ball T20, up to 20 overs, played in the chat. Not: tournaments, official events, ISPL, 3TC, Tests, ODI, The Hundred, Lets Play, drafted squads, super-over-only matches, Mini App matches.
- Website, Settings > Scorecard > "League Match Scoreboard": a tick box (off by default) and "Only in these groups" (group name, @username or chat ID, one a line; empty means every group). A name that matches no group or several is refused, so a test cannot reach everyone by a typing mistake.

**Files**
- `services/cipl_card_image.py`: `applies`, `wanted`, `prepare` (reads team colours and logos off the event loop, kept 10 minutes), `picture_url`, `break_url`, `jpeg`; extras drawn without emoji, a last batter alone, Impact Player names.
- `services/ispl_card_image.py`: `jpeg_for` hands `"m": "cipl"` views over. Bump `cipl_card_image.VERSION` when the drawing changes.
- `handlers/cipl_play.py`: `_cipl_picture_url`, `_ready_cipl_picture`, `_cipl_break_picture`; `turn` passed from the prompt builders to `_build_approach_card_blocks`.
- `models.py`, `database.py`, `services/config_service.py`, `admin.py`, `templates/admin_scorecard_settings.html`: `cipl_graphic_card`, `cipl_graphic_chats`.
- `services/score_projection.py`: `pitch_par`. `tools/cipl_card_samples.py`: draws samples. `assets/fonts/Saira*.ttf`.
- `tests/test_cipl_card_image.py` (new).

**Tests**
- `DATABASE_URL=sqlite:////tmp/x.db python3 -m pytest --asyncio-mode=auto -q tests/test_cipl_card_image.py`: 39 passed; `test_ispl_card_image.py`, `test_threetc_card_image.py`, `test_scorecard_themes.py` and `test_match_stall_recovery.py` also pass after the review fixes.
- 164 related test files, each run alone, on untouched code and on this change (4713 passed on this change). No new failures: 16 files fail both times for older reasons (among them `test_innings_break_messages.py`, whose fake context has no `bot_data`; the new tests cover the break).
- Three tests depend on chance and differed between the runs: `test_ispl_street_engine.py::...test_ai_captain_weighs_the_street_engine` (repeated alone: failed 1 of 12 on untouched code, 3 of 12 here; nothing it uses was changed), `test_cdraft.py::...test_the_backstop_still_frees_an_abandoned_lobby` and `test_match_streak_stats.py::test_second_match_same_day_does_not_double_count` (failed only on the untouched code).
- A whole 20-over match through the real prompts with a stand-in Telegram: 120 cards, 120 pictures of about 246 KB, 0.14 s each.
- Setup: `pip install -r requirements.txt --ignore-installed blinker` and `pip install "pytest-asyncio<1"`.

**After review (PR #685, CodeRabbit):** a chase that outlasts an all-out first innings is compared with that innings' total, not its last full over; a batter never needed after a last-ball wicket is under "did not bat"; the sample tool skips the chase picture once the chase is over. Its fourth comment (batting order after the break) was about code already removed. Second pass: only `prepare`, in a worker thread, reads the switch (`get_cipl_graphic_card(chat, read=True)`); building a card uses the last reading, so a slow database cannot hold up the bot.

**Known limits:** not tried in a real Telegram chat or against the live database; real team logos have not been seen on the board. The bar changes with each pick, so a match uploads about three pictures an over (ISPL and 3TC: one). A bot match's bot-bowler card and the batting pick share one. If that is slow, pass `turn=None` and rely on the text mention. The end-of-match scorecards are unchanged. Names in scripts the fonts lack show as "Batter" / "Bowler".

**Pending (only if the owner asks):** tournaments, then ODI, The Hundred and Lets Play. `_overs`, `innings_view` and the economy count six balls an over, so The Hundred needs work first.

**Exact next step:** the owner merges and deploys, ticks the box with only the test group entered, and plays one `/ciplbot` match. Check speed between picks and the logos.

## 2026-12-23 — Stats HQ: open a league, see all its stats, then pick a season (COMPLETE on the branch, not on `main`)

**Asked for:** "when we open IPL it show all stats, then we go specific season". This replaces the League Seasons tab described in the next section.

**Completed**
- The Mini App opens on a list of leagues (`LeagueSeries`). `/l/<scope>` is a league over all seasons, `/l/<scope>/<ref>` one season; both have Overview, Stats, Players, Teams, Seasons. Changing season keeps the page. With no `LeagueSeries` set up, it still opens on the running tournament.
- `ref` names a season in an address: its number in a competition, else `t<tournament id>` or `v<saved season id>` (`seasons.ref_of`).

**Files**
- `static/statshub/league.js` (new): the opening screen, league, season and career pages, and `HQ.seasonStrip` on tournament home pages. `app.js`: `/l/` addresses, `l-` start links, league tabs, picker. `stats.js`: the old seasons screens removed; `stats/seasons` forwards to the league. `pages.js`, `core.js`, `style.css`, `index.html`: small parts of the same.
- `services/stats_hub/seasons.py`: `leagues()`, `ref_of()`, `home_scope()`; `people()` adds id, face and more figures. `views.py`: `/api/home` has `leagues`.
- `handlers/stats_bot.py`: League Seasons and `/alltime` buttons open the league; `l-...` start links.

**Tests:** `python -m pytest -q --asyncio-mode=auto tests/test_stats_commands.py` 35 passed; `tests/test_stats_bot.py tests/test_stats_hub.py` 34 passed. In a browser: 67 screens at 320 px, none broken or too wide; click-through passes with no page errors; also opened with a database that has no competition.

**After review (PR #684):** a season on a draft or cancelled tournament no longer shows the name the website copied from it (`records.members`), and its captains are not counted (`league_history.captains(only=)`, a new optional argument; the main bot's calls are unchanged). `/hub` works when a league has only hand-recorded or saved seasons. The league screens re-read `/api/home`, the opening screen notices a match starting, a season not worked out yet says so, and tile names wrap. Tests now: `test_stats_commands.py` 37 passed, `test_stats_bot.py test_stats_hub.py` 34 passed, `test_league_history.py test_season_history_fallback.py` 11 passed.

**Second review pass:** a hidden season gives no awards or end date either (`members()` returns `hidden` and `honours`; use that, not `LS.honours`, for anything public). `records._cached` keys include which tournaments may be shown and how seasons are linked, so cancelling one takes effect at once. The app ignores a slow screen the reader has left. Players lists everybody, those without a place last. Now `test_stats_commands.py` 38 passed; the other four files together 45 passed. The bot's `/seasons` runs the main bot's own handler, so it still names a season as the main bot does.

**Known limits:** all-time rates need 100 balls. The bot's `/seasons` has fielding and owners that the league page doesn't. Not tried against the live database. No new failures known; the pre-existing ones are listed in the sections below.

**Exact next step:** the owner merges PR #684, then let Render redeploy `cmu-stats-hq`, then open a league and compare one season's champion with the website.

## 2026-12-23 — Stats HQ: League Seasons in the Mini App (COMPLETE on the branch, not on `main`)

**Asked for:** the owner deployed Stats HQ, it works, and asked where League Seasons is.

**Cause:** the Mini App grouped seasons by `Tournament.league_id`. The website's League Seasons are `LeagueSeries`, and each season usually has its own `ChallengeLeague`, so real competitions never appeared. The first demo database used one league for every season, which hid it.

**Completed**
- `services/stats_hub/records.py`: competitions (`s<series id>`) come first in `scopes()`; `members()`, `scope_for()`, `scoped_rows()`. Over a competition, players match by name, as `league_season_service` does, because each card edition has its own player id. `career()` does the same for other tournaments.
- `services/stats_hub/seasons.py`: every season of a competition is listed, including hand-recorded, saved and not-yet-started ones; `people()` and `history()` (teams and captains, from `league_history`). "All seasons" in Filters follows the competition. A season on a draft tournament shows only its number and "Starting soon".
- `services/stats_hub/web.py`: `/api/seasons/<scope>/players`, `/api/seasons/<scope>/history`.
- `static/statshub/{stats,pages}.js`, `style.css`: League Seasons tab with Seasons, Players, Teams, Captains, Compare; a section on the home page.
- `handlers/stats_bot.py`: a League Seasons button under `/start` and `/hub`; `/alltime` uses the competition.

**Tests:** `python -m pytest -q --asyncio-mode=auto tests/test_stats_commands.py` 33 passed; `tests/test_stats_bot.py tests/test_stats_hub.py` 34 passed, including a new check for a function defined twice in one page script (that broke the All players page during this work). No main-bot file changed. Clicked through in a browser at 320, 390 and 1280 px.

**Known limits:** the bot's `/seasons` has fielding, owners and record boards that the Mini App page doesn't. Captains need scorecards that name the captain. Not tried against the live database.

**Exact next step:** get this onto `main` and let Render redeploy, then open Stats > League Seasons and compare one season's champion with the website.

## 2026-12-23 — Stats HQ: every tournament command, in pictures, with seasons and filters (COMPLETE on the branch, not on `main`)

**Asked for:** all tournament commands in the stats bot, answered with the main graphics or the tournament's own; every `/statstour` type; season and all-seasons stats; plus suggestions.

**Completed**
- Every main-bot tournament *stats* command answers in Stats HQ by running the main bot's own handler. Playing, drafting and admin commands answer with a pointer to the main bot.
- Answers with figures carry a picture: the tournament's own special graphics (spacial, type 2, captain) if set, else its scorecard theme. If Telegram refuses the picture, the original text answer is sent.
- Slash menu: every command name Stats HQ answers is published, 95 of Telegram's 100 (`stats_commands.slash_menu()`). Names an admin gives a league (such as `/cmupltable`) work but are not listed: there is no room for a set per league.
- New commands: `/form`, `/poster`, `/alltime`, `/phases`, `/scout`.
- Mini App: Stats > Seasons (each season, side by side, titles), Stats > Filters (`/statstour` choices for all players at once), Media > Posters (the bot's graphics, to save or share).

**Files**
- `services/tournament_service.py`: `viewing()` / `followable()` let a handler answer for a chosen, possibly finished tournament. Off by default; `handlers/tournament.py`, `tournament_mvp.py`, `cl_tournament.py` use `followable()` in place of `is_active`.
- `handlers/stats_commands.py` (new): command table, aliases, buttons, group rules. `handlers/stats_bot.py`: new cards. `stats_bot.py`: `HubBot`, commits only flush, `STATS_MAIN_BOT_USERNAME`, `STATS_GROUP_COMMANDS`.
- `services/stats_hub/delivery.py`, `boards.py`, `graphics.py` (new): intercept a send, read its blocks, draw them.
- `services/stats_hub/seasons.py` (new): `/api/seasons`, `/api/t/<id>/explore`. `media.py`, `web.py`: `/media/board/<id>/<name>.jpg`. `book.py`: `finder()` split out, no behaviour change.
- `static/statshub/{stats,pages,app}.js`, `style.css`: the three screens.

**Tests** (setup as in CLAUDE.md)
- `python -m pytest -q --asyncio-mode=auto tests/test_stats_commands.py` : 28 passed.
- `python -m pytest -q --asyncio-mode=auto tests/test_stats_bot.py tests/test_stats_hub.py` : 33 passed.
- 97 tournament, MVP, season and squad test files, run in three parts here and on a clean worktree at the previous commit: 23 failed / 1386 passed in both, and the failing tests are the same ones. They are pre-existing.
- `test_bot_menu_commands::test_every_registered_command_is_published_somewhere` also fails on a clean checkout.

- After merging `main` (f9f1dc0): 76 tournament, MVP and season test files in four parallel parts, 17 failed / 1111 passed, every failure also in the baseline list. The test files `main` brought in: 102 passed. Only `AI_HANDOVER.md` conflicted; both sides' sections are kept.

**Known limits**
- Phase and pace/spin filters count only matches with a ball-by-ball record; the page says how many.
- "All seasons" in Filters covers the same league and tournament kind, newest 12. Saved seasons of deleted tournaments have totals only, so they appear in Seasons but not in Filters.
- Not tested: a real bot token, live Telegram accepting photo blocks, PostgreSQL, a real phone.

**End-to-end check:** the real `stats_bot.main()` was run against a stand-in Telegram server: slash menu, menu button, seven answers with a real picture upload (private and group), silence for unaddressed shared names in a group, clean stop. The Mini App click-through passes with no page errors.

**Docs:** `docs/stats-bot.md`, `BOT_COMMANDS.md`, `render.stats-bot.yaml` and `stats-bot.env.example` cover the new commands and the optional `STATS_MAIN_BOT_USERNAME` and `STATS_GROUP_COMMANDS`.

- The main bot's own slash menu is separate: 27 of its commands are in no menu (`test_every_registered_command_is_published_somewhere` lists them). Its private menu is full at 100; its group menu has 8 free places.

**Exact next step:** none in code. After the owner deploys, send `/table` and `/statstour <player>` to the live bot. If answers arrive as text without a picture, look in the service log for the refused `sendRichMessage` and adjust `HubBot._post` in `services/stats_hub/delivery.py`.

## 2026-12-23 — Stats HQ: a separate stats bot with its own Mini App (COMPLETE on the branch, not on `main`)
- Branch `claude/eloquent-cori-gy3c2g`. Not on `main`, no pull request.
- **Why.** The owner wants a different bot, with a Mini App, for tournament stats, help, points table, teams, every stat type and media, "better than /cricinfo" with "better UI". Example given: github.com/HalcyonVector/Cricket-Intelligence-Lab (inspiration only, nothing copied).
- **Plan.** (1) data and web layer [DONE]; (2) the Mini App in `static/statshub/` [DONE]; (3) `stats_bot.py` + `handlers/stats_bot.py` [DONE] (token `STATS_BOT_TOKEN`, like `franchise_bot.py`; never writes to the database, never runs `init_db`); (4) deployment files and guide [DONE]; (5) tests [DONE]; (6) baseline re-run [DONE].
- **Done, step 1.** New package `services/stats_hub/`, read-only:
  - `book.py`: one tournament's figures from its scorecards and ball-by-ball record, cached. `METRICS` lists every stat. `views.py`: the JSON for each screen. `records.py`: records across tournaments. `media.py`: crests, faces, cards, scorecards, posts, drawn two at a time. `web.py`: the Flask app (GET only) and a background server; needs `static/statshub/index.html`.
  - `services/live_records.py`: `live_tournament_matches` split out of `live_snapshot`, so other pages can use it; behaviour of `/cricinfo` unchanged.
- **Checks.** Each file alone with its own SQLite file, `python3 -m pytest --asyncio-mode=auto -q <file>`. `test_live_records` 9, `test_cricket_portal_routes` 4, `test_cricket_portal_statistics` 17 pass; `test_webapp_tournament` 10 pass, 1 fail. On two seeded tournaments every board figure (1,323) equals `tournament_service.stat_leaders`.
- **Failing before this work** (seen on a clean checkout): `test_webapp_tournament::test_live_payload_renders_in_miniapp`, `test_bot_menu_commands::test_every_registered_command_is_published_somewhere`.
- **Done, step 2.** `static/statshub/` (plain JavaScript, no build step): `core.js` elements, data, scoreboard, shared rows; `charts.js` SVG charts; `pages.js` home, table, matches, media, guide; `stats.js` leaders, all players, compare, teams, records, grounds, lab; `detail.js` player, team, match; `app.js` addresses, search, live polling, Telegram. Address is `?p=/t/12/p/r55`; the same page as a Telegram start parameter is `t12-p-r55`. Fonts: Geist from `static/fonts`, Big Shoulders (OFL, licence beside it). Chart colours pass the palette validator on both themes.
  - Bug found and fixed on the way: a cached book kept database rows from a closed session and broke the second request (`book._plain`).
  - Checked in Chromium on seeded data: 30 screens at 390 px, several at 1280 px, both themes, no sideways overflow or page errors; 25 tap-through checks pass. `telegram.org` is blocked here, so `telegram-web-app.js` itself is untested; the launch data it reads was simulated.
- **Done, step 3 (the bot).**
  - `handlers/stats_bot.py` (new): `/hub /table /live /fixtures /results /leaders /player /team /compare /media /tournaments /rules /help` and `/start` with a page in it. Every answer has a button to the same screen: a Mini App button in private, a `t.me` link in groups, where Telegram refuses Mini App buttons. `/start` and `/help` answer in groups only when addressed. The tournament picked with `/tournaments` is remembered per chat in memory only.
  - `stats_bot.py` (new): settings, polling and the web server in one process. Refuses the main and auction bots' tokens. Doesn't call `init_db`. Copies uploaded artwork from the database to its own disk in the background (`media.warm`).
  - `services/stats_hub/media.py`: cached pictures last 30 minutes, so a changed badge appears.
  - `render.stats-bot.yaml`, `stats-bot.env.example`, `docs/stats-bot.md` (new); `.gitignore`, `BOT_COMMANDS.md` mention it.
- **Checks, step 3.** New `tests/test_stats_hub.py` 17, `tests/test_stats_bot.py` 16 (world built by `tests/_stats_hub_world.py`). Also `test_live_records` 9, `test_cricket_portal_routes` 4, `test_cricket_portal_statistics` 17, `test_franchise_bot_runtime` 24, `test_franchise_bot_ui` 34, `test_match_guide` 9, `test_intelligence_lab` 6, `test_tournament_miniapp_ui` 2 pass. `test_webapp_tournament` and `test_bot_menu_commands` have the one failure each named above. The full suite was not run; nothing shared changed except `services/live_records.py`.
  - `stats_bot.py` was run against a fake Telegram server: menu, menu button, answers, health and a clean stop all work. Not tried with a real token or PostgreSQL.
- **Next step.** The owner creates the bot in BotFather and deploys `render.stats-bot.yaml` (see `docs/stats-bot.md`). Then check on a phone: the menu button, theme, Back button and a group link.

## 2026-12-23 — Classic Test: the captains' cards as rich messages (DONE on the branch, not on `main`; live Telegram untested)
- Branch `claude/youthful-wright-ckemfj`, on top of `main` at d984bbd.
- **Why.** The owner said the approach card in `/test` and `/ctest` "looks very scattered" and asked for one "filled with Rich Text". It was a loose stack of lines: the question sat furthest from the buttons, one 🏏 did four jobs, and the spell's card repeated the scoreboard of the card under it.
- **Done.**
  - `services/fiveday_rich.py` (new): every Classic Test card except the Stumps picture, as blocks. A captain's card reads the same way every time: clock, both sides' two innings, the situation, the win/draw/loss row with ten squares, then batters, bowlers and ball on one grid. The guide and the full figures are folded; the question is last, right above the buttons. The guide is open for a captain's first go. `plain(blocks)` renders the same blocks as ordinary HTML for a chat without rich messages.
  - `handlers/fiveday_play.py`: its text helpers are gone. `_card` builds a card and falls back to one plain sentence if a builder raises, so a bad card can't stop a match. `_ask` posts a question with its buttons. Bowler buttons are `⚡ N Ashdown 85` (✅ replaces the mark when ticked), which no phone cuts off.
  - `handlers/mtest_play.py`: `_say(..., blocks=)` can send rich. `_bar` and `_moved` moved to `services/mtest_form.py` as `bar` and `moved`. `services/fiveday_story.py`: `biggest`, `highlights`.
  - No game rule, number or button action changed.
  - **A question that never reached the chat is asked again** (`handlers/mtest_play.py` `ASK_AGAIN`, both kinds of Test). Before, a send that timed out or hit a flood limit left only old buttons, which answered "Use the newest buttons", until someone typed `/rcl`; T20 had its own recovery, the Tests did not. `_deliver` counts the misses in `state["unshown"]`, and the turn clock comes back after 3, 10, 30, then every 60 seconds. The captain's time starts when the question arrives. After ten minutes without reaching the chat the old clock rules apply, so no match hangs for ever.
  - Docs: `docs/rich-text-messages.md`, section 31 of `docs/Match-Types-Guide.md` and its PDF.
- **Width.** No visible table needs more than 263 px, against 240 to 305 px for the live T20 card's, so nothing wraps on a 320 px phone.
- **Tests.** New `tests/test_fiveday_rich.py` (15); `tests/test_fiveday_play.py` has a new class `RichCards` (rich delivery, refusal by Telegram, a card that can't be drawn). Baseline on the untouched code, each file alone with `python3 -m pytest -q --asyncio-mode=auto <file>`, all passing: `test_mtest_match` 32, `test_mtest_form` 18, `test_fiveday_match` 84, `test_mtc_service` 22, `test_mtest_play` 36, `test_mtest_graphics` 22, `test_rich_text_surfaces` 40, `test_cipl_card_rich` 31, `test_match_heartbeat` 1, `test_button_access` 32, `test_matchhelp` 22, `test_match_guide` 9, `test_rich_message_api_10_4` 13, `test_rich_message_latency` 3, `test_telegram_rich_http` 7, `test_fiveday_play` 45, `test_rich_message_defaults` 19, `test_event_rich_ui` 9, `test_threetc_play` 69.
- **After the change** the same list passes with the same counts, plus the new tests: `test_fiveday_rich` 15, `test_fiveday_play` 48, `test_mtest_play` 39 (three on lost questions, two of which fail on the code before them).
- **Limits.** Telegram allows 500 blocks (table rows count), 16 levels, 20 columns and 32,768 characters in a rich message (read from the published type definitions of grammY and aiogram, which copy the official text; core.telegram.org can't be reached from the session). The biggest card uses 53 blocks, 5 levels, 6 columns and about 1,300 characters.
- **Rehearsed** through the real bot code against a stand-in for Telegram that checks every block, field and limit: whole matches of `/test` 30, 40 and 60 and `/ctest` 30, 40 and 50, with double taps, stale buttons, `/rcl`, `/matchinfo` and the wrong captain. Also with an older server that has no rich messages, one that refuses every block tree, and one that loses or delays one rich message in six. No problems; each lost question came back in about three seconds.
  The first of these was played again on the last code change (c22dfb5, the fielding question worded like the batting one): no problems. 142 cards built with names full of `<`, `&`, quotes and other scripts gave valid text every time.
- **Shown to the owner:** two before-and-after pictures, the batting captain's card and the fielding captain's. They are drawn to look like Telegram, not taken from it.
- **Full regression** (every file in `tests/`, each alone, `python3 -m pytest --asyncio-mode=auto -q <file>`) on 4a5761f: still running when this was written.
- **Noticed, not changed.** `services/rich_message.py` `blockquote(expandable=True)` and `normalize_blocks` send the content of an expandable quote as `text`. Bot API 10.5 (22 November 2026) moved it to `blocks` and marks `text` as deprecated, according to aiogram 3.34.0 and grammY types 5.2.0. If Telegram ever stops taking `text`, those messages fall back to HTML. The Classic Test's cards don't use this block.
- **Pending.** Nothing in the code. Live Telegram is untested.
- **Next step:** after merging, restart the bot and play the first day of one `/test 30` with two accounts. Check on a phone that the tables don't wrap, the two folds open, and the buttons sit under the question. If plain text cards appear instead, look in the logs for "falling back to HTML", which quotes Telegram's reason.

## 2026-12-23 — Classic Test: a five-day engine, `/sim Test 30|40|50|60`, then a playable match (COMPLETE, on `main`)
- Branch `claude/youthful-wright-ckemfj`, merged into `main` as PR #681 (d984bbd). `main` is identical to 072f3c5, the commit the results below were taken on.
- **Why.** The owner asked for "a classic test too", 30, 40, 50 or 60 overs a day, "proper Test match vibes" and a "proper Test match simulation engine".
- **Plan.** (1) one new five-day engine behind `/sim Test` [DONE]; (2) `/test [30|40|50|60] @user` and `/ctest`, played spell by spell with the Mini Test's clock, `/rcl`, `/endmatch`, championship and cards [DONE]; (3) win/draw/loss bar for the new lengths [DONE]; (4) Stumps card, poster, naming (the five-day game is "Classic Test", so the 10-over `/mtest 10` is now "Major Test"; its key stays `classic`) [DONE]; (5) menus and guide [DONE], full regression [DONE].
- **Done, step 1.**
  - `services/fiveday_rules.py` (new): clock, breaks, pace per day length, pitches, tempos, plans. Every number is here.
  - `services/fiveday_match.py` (new): the match. Same state and archive as `mtest_match`, own ball loop on the Conditions Engine. `set_field` (fielding captain) then `play_spell` (batting captain) bowls until a break, two wickets, the new ball, rain or the end of the innings, and returns a report. Reviews, drops, nightwatchman, declarations, follow-on, bad light, shaking hands. Running out of time is always a draw.
  - `services/fiveday_story.py` (new): the words. `services/fiveday_captain.py` (new): AI captains. `services/fiveday_sim.py` (new): plays a `/sim Test` and returns the result shape the old engine did, plus `overs_a_day` and `sessions`.
  - `services/mtest_form.py`: meters for `day*` formats, a second stage of tiredness for them, `rest_side`. `services/mtest_match.py`: `_close_innings` and `_result` are now `close_innings` and `finish`; `services/mtest_rules.py`: `spec`, `known`, `side_overs` read both kinds.
  - `engine/sim/match.py`: the old Test path is gone, with its config (`formats.Test`, `situation.saveMatch`, Test rain). `handlers/sim.py`, `services/sim_long.py`, `tools/sim_match.py`: overs a day, session winners.
  - `tools/calibrate_fiveday.py` (new): whole matches with real cards; `--tempos`, `--plans`.
- **Balance** (220 matches a length): first innings 167 / 212 / 260 / 291 / 367 at 30 / 40 / 50 / 60 / 90 overs a day, draws 15 / 15 / 16 / 15 / 11%, batting first wins 47 to 54%. No fixed tempo or plan beats a captain who reads the match.
- **Checks.** `python3 -m pytest --asyncio-mode=auto -q <file>`, each file alone: `test_fiveday_match` 57, `test_sim_engine` 66, `test_sim_long` 46, `test_mtest_match` 30, `test_mtest_form` 18, `test_mtest_play` 30, `test_mtest_graphics` 14, `test_match_guide` 9: all pass. Seeded T20, ODI, Hundred, ISPL, 3TC and `/sim` T20/ODI output is identical before and after; so are 75 seeded Mini, 10-over and Grand Tests.
- **Done, step 2.**
  - `handlers/fiveday_play.py` (new): the spell loop. The captain in the field ticks two bowlers, may take the new ball, and taps a secret plan; the batting captain sees the bowlers and answers with a tempo, a nightwatchman, a declaration or a draw offer (last session only, two taps to accept). One message turns from prompt into spell card and the next spell deletes it. Lunch, Tea, Stumps, the last spell of an innings and the scorecards stay.
  - `handlers/mtest_play.py` is now the shared shell: `_loop(state)` picks the module that plays this format, and each has `STEPS`, `ACTIONS`, `WAITING`, `EITHER`, `announce`, `conditions_line`, `declare`. Launch, clock, `/rcl`, `/declare`, `/endmatch`, `/matchinfo` and settlement are the same code for both.
  - `handlers/mtest.py`: `test_handler`, `ctest_handler`, `parse_day`, `usage(fmt)`. `handlers/letsplay.py`, `services/letsplay_rich.py`, `handlers/cipl_play.py`, `handlers/challenge.py`: names and overs through `mtest_rules.describe` / `side_overs`; the pitch report of `/ctest` is the weather of day one (`fiveday_match.opening_day`), Day-Night 15% of the time.
  - `services/fiveday_match.py`: card traits work, `movement`, best of the day. `services/fiveday_captain.py`: quicks are suggested with a new ball even on a dry pitch.
  - `services/mtest_rules.py`: `wicket_worth` per format (Player of the Match), `labels`, `describe`. `services/mtest_forecast.py` returns no forecast for `day*` until step 3.
  - Wiring: `bot.py`, `services/command_catalog.py`, `services/tournament_only_guard.py`, `handlers/matchhelp.py`. `/test` is in the private menu's reserve and in `/commands`; the group menu names it in the `/mtest` line, because its last free slots belong to live leagues.
- **Checks, step 2.** New `tests/test_fiveday_play.py` 37 pass. `test_fiveday_match` 57, `test_mtest_play` 30, `test_mtest_match` 30, `test_mtest_form` 18, `test_mtest_graphics` 14, `test_mtc_service` 21, `test_sim_long` 46, `test_sim_match` 13, all `test_letsplay*` files pass. `test_bot_menu_commands` and `test_challenge_league_commands` have one failure each, both also on clean `main`.
- **Done, step 3 (the bar).** `services/mtest_forecast.py` `_fiveday`: one model an innings for all four lengths, 28 inputs, in `config/mtest_forecast.json` as `day/1` to `day/4`. Fitted on 6,000 matches (`python3 -m tools.fit_mtest_forecast --mini 0 --classic 0 --grand 0 --day 1500`, under 4 minutes); checked on matches left out of each fit, no band is more than 6 points off (target 7). `_holding_out` is there for the last pair blocking out the final overs. If the inputs change without a refit, the bar disappears instead of lying. Display only; the older models are byte-identical.
- **Done, step 4 (cards).**
  - `services/mtest_graphics.py` `stumps`, `services/mtest_scorecard.py` `stumps_payload` / `render_stumps`: the board at Stumps (scores, situation, three session tiles, not-out pair, best of the day, the bar, tomorrow's weather). `handlers/fiveday_play.py` `_post_break` sends it as a photo with a short caption, and sends the full words if drawing or sending fails. Lunch and Tea stay text, and the last day has the result poster instead.
  - The poster gets a line on how close it was (`fiveday_story.finish_line`), a dot for each session, and a pink ball in Day-Night Tests. The result card says the same line. Two sides whose colours can't be told apart get orange and blue on every Test card (checked for colour-blind readers on both boards).
  - `services/mtest_rules.py`, `handlers/mtest.py`: `/mtest 10` is called "Major Test". `/mtest major` and the old `/mtest classic` both work.
- **Balance after step 2's captain change** (1,500 matches a length): first innings 170 / 217 / 255 / 290 at 30 / 40 / 50 / 60 overs a day; draws 15 to 16%; batting first wins 46 to 50% of decided matches; the better side 73 to 75%; follow-on offered in 17 to 19%.
- **Checks, steps 3 and 4.** Each alone: `test_fiveday_match` 73, `test_fiveday_play` 39, `test_mtest_graphics` 21, `test_mtest_match` 30, `test_mtest_form` 18, `test_mtest_play` 30, `test_mtc_service` 21: all pass. `test_fiveday_play` takes 90 s in one go; one process per class takes 30 s.
- **Done, step 5 (docs).** `docs/Match-Types-Guide.md` has a new section 31, Classic Test (topic `test`, moved there from `/sim`), and the PDF is rebuilt with `python3 tools/make_match_guide.py`. `BOT_COMMANDS.md` and `handlers/howto.py` name `/test` and `/ctest`. `test_match_guide` 9 pass, `test_matchhelp` 22 pass.
- **Done, step 6 (hardening and wording).**
  - `handlers/fiveday_play.py` `_after`: the state is saved before any card is built, so a card or picture that fails can't replay or lose a spell. `_board` returns nothing instead of raising.
  - `services/fiveday_story.py`: the ball's movement fits the dismissal (an outswinger finds the edge, an inswinger the pads or stumps). `headline(state, view, report)` takes turns through several lines a situation and names the hundred, five-for or big wicket; one line used to head 23% of spells, now none is above 8%. The lists kept their lengths, so 100 seeded matches are ball for ball the same as before.
  - `handlers/mtest_play.py` (both kinds of Test): `/rcl` takes the old prompt down and posts it again at the bottom of the chat (`_lift_prompt`; too old to delete, it is edited in place). The three-minute reminder answers the prompt, so a tap jumps to the buttons, and it is cleared away with the next over or spell. `_final_cards`: a scorecard that can't be built no longer stops the result being saved.
  - `services/mtest_match.py` `forfeit` keeps the innings it cuts short (`cut_short`, read through `innings_played`), so the result card and the poster show the score instead of "yet to bat" and "did not bat". It counts for no stats, points or coins. Conceding or running out of time also takes the dead buttons down.
  - **League lobby in Test words.** It called a Test pitch a "balanced T20 track", a Classic Test a "20-over match", and its Pitch Report gave T20 advice ("heavy night dew, chasing is much easier") and an afternoon start.
    - `pitch_hints(fmt)` in `services/mtest_rules.py`: what each pitch does, one list for the Mini Test and one for five days (`services/fiveday_rules.py` `PITCH_HINTS`). Shown by both lobbies (`handlers/challenge.py` `_pitch_desc`, `handlers/letsplay.py` `_prompt_pitch`, `services/letsplay_rich.py`).
    - `services/pitch_report.py` `build_pitch_report(..., test=True)` for a five-day Test: its start time and ball, a fresh pitch, no dew or outfield (the engine doesn't use the report's), and `fiveday_rules.TOSS`: the call that won more of 2,800 simulated Tests between equal sides (bat first on Dusty 54% and Dry 54%; bowl first on Even 59%, Green 58%, Bouncy 57%, Flat 55%, Hard 54%). `/sim Test` captains still bat first except on Green and Bouncy, as flavour.
    - `_draft_length_label`: "Classic Test · 5 days, 40 overs a day". Other modes read exactly as before.
  - **Final cards count as delivered** (`handlers/mtest_play.py` `_send_card`): the last innings and the poster went out without their match number, so `/lsc` drew them again and said the chat "never received" them. Both kinds of Test.
  - `/mtchonours` names the Classic Test's marks (100 runs, 5 wickets) with the Grand's.
  - **Hardly anyone is run out while digging in** (`fiveday_rules.NO_QUICK_SINGLE`, 0.85): that share of such run outs are bowled instead. Same number of wickets, balance unchanged over 2,500 matches.
  - **No declaring the third innings while behind** (`services/mtest_match.py` `still_behind`, `why_no_declaration`). One `/declare` typed too soon lost the match by an innings; now it is refused with the reason, and the button is hidden. Both kinds of Test. Behind in the second innings stays allowed, as a real tactic.
- **Checks, step 6.** Each alone: `test_fiveday_match` 79, `test_fiveday_play` 45, `test_pitch_report` 11, `test_mtest_play` 35, `test_mtest_match` 32, `test_mtest_graphics` 22, `test_mtest_form` 18, `test_mtc_service` 22, `test_sim_engine` 66, `test_sim_long` 46: all pass. The new tests fail on the code before them.
- **Done, step 7 (merge with `main`).** `main` at 737b606 (PR #679, the ISPL engine) is merged in. Only this file and the guide's PDF conflicted. ISPL uses its own engine, Tests their own rules, and nothing of one reaches the other.
- **Done, step 8 (spinners need rest).**
  - **What was wrong.** With `mtest_form.SPIN_COST` (0.65, made for a five-over innings) a spinner hardly tired over five days. On dusty and dry pitches one man had an end to himself all match (42 to 44% of the overs; 49% in a side with only two spinners) and took ten wickets in two Tests of three.
  - **Changed.** `fiveday_rules.SPIN_LEGS` (0.95, new, used in `fiveday_match._over`), `fiveday_captain.KEEP_LEGS` 0.55 to 0.45 (captains rest tired bowlers sooner), and `SURFACE` for Dry and Dusty a little up, so tired attacks don't mean more draws there. The Mini Test keeps its own number.
  - **Now** (300 matches a pitch): the busiest bowler has 36 to 37% of the overs on Dry and Dusty and 27 to 31% elsewhere; ten in a match in 35% of Tests on those two and 17% over all pitches (real Tests: about one in five).
  - The bar is refitted, five-day models only (`python3 -m tools.fit_mtest_forecast --mini 0 --classic 0 --grand 0 --day 1500`). Worst band with 100 or more matches is 6.4 points off.
  - The bar's last innings has a new input, `mtest_forecast._getting_there`: the chance these wickets make these runs, from what each wicket usually adds (the last three add 0.68, 0.44 and 0.33 of an average stand). Without it, 5 to win with three wickets left said 73%; now 92%, and played out it is 95 to 99%. The average miss close to the target went from 4.1 points to 2.0.
  - The toss calls and pitch hints were measured again and still hold.
- **Done, step 9 (Tests in the match lists).**
  - `services/mtest_scorecard.py` `saved_scores(session, match)`: each side's innings ("151 & 236"), read from the saved poster. Used by the `/lsc` heading, `/lastmatch`, `/recentmatches` (`handlers/match.py`) and `/h2h` (`handlers/h2h.py`), which showed a Test's sum as "387/20".
  - `/lsc` heading, **all formats**: the scores were in batting order and the names in challenge order, so half the headings gave a captain the other one's score. `_batting_order` puts the names in batting order too.
  - `/recentmatches` points a Test to `/lsc`, as it does for 3TC: the Mini App has no page for it, so its button led nowhere.
  - A drawn Test was "No result" in `/profile`, "Completed" in the Mini App's match list and blank in admin; now "Draw" or "Drawn". An innings win says by how much. `match_outcome`: a Test's type label is "Test Match" (was "Mini Test" for all of them), and `margin_phrase` says "by 1 wicket" (**all formats**, was "1 wickets").
  - Tests in `test_lastscorecard_command`, `test_mtest_play`, `test_miniapp_clubhouse`, `test_match_outcome`, `test_profile_tabs_messages`; each fails on the code before it.
- **Done, step 10 (second merge with `main`).** `main` at 69c7b50 (PR #680, 3TC's night-arena graphics) is merged in as db34ad7. Again only this file and the guide's PDF conflicted. In `handlers/cipl_play.py` the new picture is drawn only for states with `threetc_board`, which Tests never have. The guide now says about one Classic Test in six is drawn (it said seven; measured 15 to 17%).
- **Balance now** (1,500 matches a length): first innings 173 / 220 / 259 / 296 at 30 / 40 / 50 / 60 overs a day; draws 15 to 17%; batting first wins 46 to 49% of decided matches; the better side 72 to 75%; follow-on offered in 17 to 19%.
- **Full regression** on db34ad7, a clean clone: 600 files, each alone with its own SQLite file (`python3 -m pytest --asyncio-mode=auto -q <file>`). The same 78 failing tests as on `main` before this branch, none new. Only the guide's one line and this file changed after it; `test_match_guide` 9 and `test_matchhelp` 22 pass.
- **Snapshots against `main` 69c7b50:** T20, ODI, Hundred, ISPL and 3TC live overs and `/sim` T20, ODI and Hundred are identical, and the Mini Test is ball for ball what it was before the Classic Test.
- **Rehearsed** through the real bot code against a stand-in for Telegram: whole matches of `/test`, `/ctest` 30, 40 and 60, `/mtest` 5, 10 and 20, `/cmtest`, `/sim Test`, with double taps, stale buttons, a restart, the reminder, draw offers, conceding and a clock forfeit. Six of them again on db34ad7 (`/test` 30 and 40, `/ctest` 30, 40 and 60, `/mtest` 5), no problems. Live Telegram itself is untested.
- **Announcement video (not in the repo).** A new 50-second vertical video leads with the Classic Test and replaces the Mini Test one. It follows one real `/sim Test 40` match (seed 4000338, Flat pitch) between made-up teams, with an original score written in code. Sent to the owner with and without music. Its sources were only in that session's scratchpad. The four announcement posters still cover the Mini Test only.
- **Pending:** nothing in the code.
- **Next step:** restart the bot on the merged `main`, then play one Mini Test and one Classic Test between two real accounts before announcing. Live Telegram is untested.

## 2026-12-23 — Mini Test: confidence, rhythm and stamina meters (COMPLETE, on `main`)
- Branch `claude/youthful-wright-ckemfj`, restarted from `main` at a85bbbe after PR #677 merged. Merged with the entry above as PR #681.
- **Why.** The owner asked for a different Test simulation with a confidence meter and bowler fatigue like Real Cricket 20, "but better". Tests only; no other format changes.
- `services/mtest_form.py` (new): the model and all its tunables. Batter **confidence** (approach decides what a dot costs), bowler **rhythm**, bowler **stamina** (style and plan decide the cost). Stamina returns with overs off, overnight (days now matter) and an innings off; an enforced follow-on gives no such rest. Kept in `view["mtest"]` during an innings and `state["form"]` between them; matches saved before this read as fresh and neutral.
- `services/cipl_match.py`: gated on `_test`. `mtest_form.after_ball` runs after each legal ball. For Tests the generic spell fatigue, bowler momentum and `batter_confidence` nudges stand down so nothing counts twice.
- `services/mtest_rules.py`, `services/mtest_match.py`: old `BOWL_FATIGUE` / `bowl_before` replaced; `wicket` and `draw_wicket` retuned. `handlers/mtest_play.py`: meters on every over card, stamina and 🔥/❄️ on bowler buttons, tired attack shown on the follow-on choice. `handlers/cipl_play.py`: `bowler_prompt(tag_for=...)`.
- `tools/calibrate_mtest.py --meters`: a captain who reads the meters wins about 55 to 60% against an equal one who ignores them.
- Tests: new `tests/test_mtest_form.py`; `test_mtest_match.py` updated. With `--asyncio-mode=auto`: form + match 48 pass, `test_mtest_play.py` 30 pass. Seeded T20, ODI, Hundred, ISPL and 3TC output is byte-identical to `main`.
- **Earlier full regression of the #677 code:** 594 files. One new failure, `test_cdraft` `test_the_backstop_still_frees_an_abandoned_lobby`: not from Tests. It fails on older `main` too whenever the machine has been up for less than the draft expiry, because `_expire_challenge_draft` compares `monotonic()` with a default of 0. Not fixed.
- **Balance after retuning** (4000 Mini, 2000 Classic, 1800 Grand): draws 10 / 15 / 17%, ties at most 1%, side batting first wins 45 / 46 / 48% of decisive matches, draw calls saved 43 / 53 / 53%, follow-on available 19 / 21 / 17%. Honours per match 0.21 bat / 0.08 bowl in Mini, 0.26 / 0.29 in Classic, 0.73 / 0.17 in Grand (batting a little more common than before; marks unchanged). Forecast refitted: worst band 4.1 points in Mini, 2.8 or less in Classic and Grand (target 7).
- **Regression:** the 98 test files mentioning mtest, mtc_, simulate_over, bowler_prompt, cipl_play or the guide, each run alone with its own SQLite file. Every failing test is in the earlier `main` list; no new ones. The whole suite was not rerun for this change.
- **Next:** see the entry above.

## 2026-12-23 — 3TC graphics of its own: the night arena
- Branch `claude/busy-heisenberg-7jyrf2`, from `main` at 737b606 (PR #679 merged). No pull request yet.
- **Request.** 3TC should have graphics like `/cispl` has. A first version reused the ISPL street wall; the owner then asked for a **different theme, not the same as ISPL**. That version was dropped. Keep the three looks apart: ISPL is a painted street wall, Tests an old ground's board, 3TC a floodlit arena at night.
- **What.**
  - Live board on every over-by-over card: a run ring per side with the batting score in LED dots, a white mark at the score to beat, three side panels, what is needed, batters, bowlers, last over, and who bowls next (Classic: who is in the dugout). Strips for powerplay, last over, new leaders and the gold Super Over.
  - A picture at every break, with the text and Start button under it.
  - Innings cards and the final podium redrawn in the same look. These replace the old navy cards always, also on `/lastscorecard`; they do not depend on the switch.
- **Switch.** Website → Scorecard settings → "3-Team Cricket Scoreboard" (`GameConfig.threetc_graphic_card`), **on by default**. Column added in `models.py`, `database.py`, `services/config_service.py`, `admin.py`, `templates/admin_scorecard_settings.html`.
- **Files.** `services/threetc_theme.py` (new: colours, fonts, `Arena` drawing pieces). `services/threetc_card_image.py` (new: state to drawn values, live and break boards; bump `VERSION` when the drawing changes). `services/threetc_graphics.py` (rewritten: innings card, podium). `services/threetc_scorecard.py` (payload also carries `color`, `bats`, `bowls`, `fours`, `sixes`, `idx`; older archives draw without them). `handlers/threetc_play.py` (`_sync_view` puts `threetc_board` on the innings view; `_break_blocks`). `handlers/cipl_play.py` (`_threetc_picture_url`). `services/ispl_card_image.py`: `link`, `batter_rows` and `bowler_rows` split out so 3TC can use them, and `jpeg_for` hands views marked `"m": "threetc"` to 3TC. ISPL pictures are byte-identical (12 views compared). 3TC pictures travel by the ISPL signed link and sender, so a refused picture falls back to the text card in the same way.
- **Tests.** New `tests/test_threetc_card_image.py` (22 pass). `python -m pytest --asyncio-mode=auto -q <file>` on 160 related files, each alone: 15 files have failures; those 15 were rerun on a clean `main` worktree and the same tests fail there. No new failures. `test_odi_engine_v2` is skipped in this container on both versions, so it checked nothing.
- **Known limits.** Names in scripts the fonts lack (Hindi, Kannada) show as "Team 2" on the pictures; the text keeps the real name. Not checked in live Telegram.
- **Next:** deploy, play one `/3tc` and one `/3tcclassic` in a test group, and check the picture stays through the picks and at each break. If plain cards appear, look in the logs for "ISPL picture refused" (shared sender) or "3TC card picture skipped".

## 2026-12-23 — ISPL has its own simulation engine
- Branch `claude/ispl-competitive-179801960019355`, from `main` at a85bbbe (PR #678 merged). No pull request yet.
- **Request.** Make the simulation better and matches more competitive; then: "ISPL should have own simulation engine".
- **What was wrong.** ISPL was bowled by the shared T20 engine. AI against AI, equal teams, 120 matches: 3.0 wickets an innings, 23% of innings lost 0-1 wickets, nobody bowled out, 50-50 passed 23%, 29% of matches reached the last over, 29% one-sided. A side 8 rating points better won about 90%.
- **New file `services/ispl_engine.py`.** One pure ball model (`Ball`, `weights`, `bowl`): phase and pitch, batter against bowler, the 5x5 approaches with a `MATCHUP` table, being read when repeating a plan (3rd over on), new/settled/tired batters, tape ball (pace gains, spin loses), power play, 50-50, risk from the match situation, and a field that answers the last 12 balls (`heat`/`FIELD`). All effects apply to whichever side is batting; nothing looks at who should win. `payoffs`, `chase_win_probability` and `expected_runs` are solved from the same model.
- **Connected in** `services/cipl_match.py` (`simulate_over`, `chase_chance_now`, no approach carry-over for ISPL), `services/sim_match.py` (`/sim ISPL`, AI captains now pick approaches), `services/bot_tactics.py` (`payoff_matrix`, cache key). Still shared: player traits, weather, tournament captaincy, sledges, dismissal types.
- **Saved matches.** New ISPL matches carry `street_engine`. One started before the update has no such key and finishes on the old engine. Official events (`official_event`) also keep the shared engine.
- **Now** (300-400 fresh matches a row, real game code, AI both sides): equal 82-rated sides 109 a first innings, 5.7 wickets, 14% all out, 44% reach the last over, 16% one-sided, 50-50 passed 41%, batting first wins 44%. 90 v 82: the better side wins 63% batting first and 79% chasing; 31% / 16% one-sided. The displayed win chance matches results (said 50% won 53%, said 70% won 70%). One-sided means 35+ runs, or 3+ overs to spare.
- **Traps.** Small samples mislead here: 220 matches said 41% for a version that 500 matches put at 32%. Measure 400+ before believing a retune. `_UNSEEN` (forecast) has to be refitted if scoring changes. The numbers are game balance, not fitted to real ISPL data. Teams used were made up; human captains will differ.
- Tests: new `tests/test_ispl_street_engine.py`; `test_ispl_engine.py`, `test_ispl_settlement.py`, `test_ispl_cards.py` now force balls through `ispl_engine.bowl`. 147 related files run with `--asyncio-mode=auto`; files with failures were rerun on a clean `main` worktree and the same tests fail there, apart from `test_live_event_gameplay_registration` `fresh_picker`, whose failing cases change every run (random on `main` too).
- Not checked in live Telegram.
- **Next:** deploy, play some `/ispl` matches between people and see whether scores (about 80-135) and wickets feel right. Tuning constants are at the top of `services/ispl_engine.py`.

## 2026-12-23 — ISPL picture dropping out, and an ISPL match summary of its own
- Branch `claude/ispl-picture-summary-179801708030568`, from `main` at b711ac6 (PR #676 merged). No pull request yet.
- **Report.** With the street scoreboard live, "sometimes" the plain card came back. No production logs were available; these causes were found in the code and each is now covered by a test.
  1. Telegram had to download each picture from the website. One refusal or slow download paused pictures for 10 minutes in every match.
  2. The rich-message cooldown is shared by the whole bot, so a limit or timeout in one chat turned another chat's picture into text.
  3. A failed settings read counted as "switch off".
- **Fix.** `services/ispl_card_sender.py` (new) uploads the picture, then reuses the returned `file_id` for later edits; the link is a backup only, so `WEBAPP_URL` is no longer needed. A refused picture is left off alone, for 60 s. Edits that time out are repeated once; sends never are. `services/rich_message.py` `_can_send` lets picture cards past the shared cooldown. `services/config_service.py` keeps the last known switch.
- **Match summary.** `services/ispl_summary_card.py` (new, 1280x2000). `ispl_rules.street_summary` puts per-innings street calls in the payload as `street`; `generate_match_summary(street=...)` draws the poster, for live matches, `/lastscorecard` and `/sim ISPL`. Any drawing error falls back to the broadcast card. Matches stored before this keep the old card. Tournament designs chosen by an admin (special graphics, Captain Broadcast) still win. A Super Over's own card is unchanged. It does not depend on the picture-scoreboard switch.
- Tests: `tests/test_ispl_card_image.py`, new `tests/test_ispl_summary_card.py`. Also checked with the real python-telegram-bot client against a local fake server: file uploaded once, `file_id` reused on the edit. 210 related files run one by one with `--asyncio-mode=auto`; the failures not in the earlier `main` list were rerun on both versions. No new failures (`test_live_event_gameplay_registration` `fresh_picker` cases are random on `main` too).
- Not checked in live Telegram.
- **Next:** deploy, play one `/ispl` to the end and check the picture stays on every over. If plain cards still appear, look in the logs for "ISPL picture refused" or "ISPL picture edit failed".

## 2026-12-23 — Mini Test Championship (MERGED in PR #677; live Telegram untested)
- Branch `claude/youthful-wright-ckemfj`, from `main` at 9bdae1d. No pull request. **One release:** nothing goes to `main` until all seven phases are done.
- **Approved design.** Two innings a side, over by over with the Approach game. `/mtest` (5 overs, 5 wickets), `/mtest 10` (7 wickets), `/mtest 20` (10 wickets), and `/cmtest` with league teams. The last innings gets every match over left. Declarations, follow-on, and a draw only by calling "Play for the draw" and surviving; falling short otherwise loses. Monthly championship (win 12, tie 6, draw 4; ranked by percentage), separate Elo, top-2 Grand Final, Honours Board by ground. Extras chosen: win/draw/loss bar, Honours Board. Not wanted now: bot opponent, rivalry trophies, Mini App screens, Quad Cricket.
- **Done, Phase 1 (engine).**
  - `services/mtest_rules.py` (new): formats and every tunable number.
  - `services/mtest_match.py` (new): four-innings super-state, `mode: "mtest"`, wrapping one CIPL view per innings like `threetc_match`.
  - `services/cipl_match.py`: branches gated on `mtest_rules.is_test(view)`: phase always "middle", own bowler quota, match-long wear, T20 props off (floor, no-collapse, chase model, last-over drama, finisher), new `_make_test_hook`.
  - `engine/ball_outcome.py`: the 12% wicket cap can be raised by `match_context["wicket_share_cap"]`; only Tests pass it.
  - `tests/test_mtest_match.py`.
- **Done, Phase 2 (balance).** `tools/calibrate_mtest.py` plays whole matches; `tools/fit_mtest_forecast.py` writes `config/mtest_forecast.json`, read by `services/mtest_forecast.py`. The fit is checked three ways (each third forecast by the other two); a format given 0 matches keeps its models (`--mini 0 --classic 0` refits only Grand). Draws: Mini 11%, Classic 15%, Grand 18% (`draw_wicket` 0.65). Ties at most 1%. Side batting first wins 45 to 46% of decisive matches. Draw calls saved 45 / 49 / 51%. Follow-on available 17 / 19 / 13%. Worst forecast band: about 5 points in Mini and Classic, 2.2 in Grand (target 7). Honours per match: Mini 0.15 bat / 0.08 bowl, Grand 0.49 / 0.14.
- **Done, Phases 3 to 6 with tests.**
  - `handlers/mtest.py`: `/mtest`, `/cmtest`. `handlers/mtest_play.py`: over loop, `mtx_` buttons, turn clock (remind 3 min, forfeit 10), resume, concede, result.
  - `handlers/letsplay.py` (`test=` option, `_launch_test`), `services/letsplay_rich.py`, `handlers/challenge.py` (`mtest=` on the team picker, `is_street_draft` false for Tests), `handlers/cipl_play.py` (`_begin_test`, `_delete_setup_messages`, `/rcl` routing, T20-only card lines hidden for Test views).
  - Cards: `services/mtest_scorecard.py` builds the archived payloads and `services/mtest_graphics.py` draws them (own look, see below). `services/scorecard_delivery.py` routes Test cards there and never sums up two archived Test innings as a result. `services/test_summary_card.py` (the `/sim Test` poster) is identical to `main`.
  - `models.py`: `MtcSeason, MtcLadder, MtcMatch, MtcPlayerStat, MtcHonour` (new tables only). `services/mtc_service.py` (settle, table, Elo, stats, Grand Final), `services/mtc_honours.py`, `handlers/mtc.py` (boards, hourly job). `services/post_match.py` settles Tests in the match-end transaction; `services/match_outcome.py` has `TYPE_MTEST`.
  - Wiring: `bot.py`, `services/match_heartbeat.py`, `services/button_access.py`, `services/tournament_only_guard.py`, `handlers/match.py`, `services/command_catalog.py`, `handlers/matchhelp.py`.
- **Done, Phase 7.** Menus (only `/mtest` in the group menu and `/mtctable` in the private one, because live leagues need the other slots; the rest are in `/commands`), `BOT_COMMANDS.md`, guide section and PDF (`python3 tools/make_match_guide.py`). Match history and `/h2h` word drawn and innings results through `match_outcome.margin_phrase`. A result that fails to save retries quietly with growing waits (1 min doubling, 6 tries); `MtcSeason.notified` makes sure finalists are told once.
- **Done, own graphics (owner asked for different ones after seeing the first set).** Cards are an old hand-operated ground scoreboard: green painted boards, tin number plates, a two-by-two score board, a ball per day that wears; black and gold with the Mace for a Grand Final. Bowling cards show a ball per wicket. Unsupported letters fall back to DejaVu. A poster takes about 0.3 s. `tests/test_mtest_graphics.py` (14 pass) covers every result, hard names, broken images and that T20 cards are untouched. After this change the 27 test files touching cards were rerun: no new failures against the `main` baseline.
- **Checks.** `pip install "pytest-asyncio<1"`, then `python -m pytest --asyncio-mode=auto -q <file>`: `tests/test_mtest_match.py` 30, `tests/test_mtest_play.py` 30, `tests/test_mtc_service.py` 21, `tests/test_league_commands_menu.py`, `tests/test_match_guide.py`: all pass. Seeded T20, ODI, Hundred, ISPL and 3TC innings are byte-identical before and after the engine edits. Posters, innings cards and the `/lsc` replay were rendered and checked.
- **Full regression.** Every test file run alone with its own SQLite file (592 files on this branch, 589 on clean `main` at 9bdae1d): no new failures. The same 78 tests fail on both; 37 files exit non-zero here. `test_handedness_matchup` timed out on `main` under load and passed here.
- **Merged `main` (b711ac6, ISPL picture card) into this branch.** Only `AI_HANDOVER.md` conflicted; both entries kept. The guide PDF was rebuilt. Engine output equals the new `main`; the 35 closest test files show only the known menu failure.
- **Known bugs.** None known in the new code. `tests/test_bot_menu_commands.py` has one failure that is also on clean `main` (unpublished `ct*`, `match*`, `recover*` commands); none of the Test commands are in its list.
- **Next:** on a staging bot, two real accounts play one full `/mtest`, including a declaration, `/rcl` and `/lsc`, and check real crests and player cards on the new graphics. Live Telegram has not been tested. After that the owner decides on merging to `main`; no pull request has been opened.

## 2026-12-23 — ISPL street scoreboard picture on the over-by-over card
- Branch `claude/ispl-graphic-card-179801413323567`, from `main` at 9bdae1d. No pull request yet.
- **What.** ISPL over-by-over cards can lead with a drawn scoreboard (brick wall in the batting side's colour, asphalt, chalk, torn tape). The tape-ball over, the 50-50 over and the power-plays each have a banner, both when the captain is asked and in the over itself. Text, mention, tap-to-open sections and buttons stay. The tables it replaces are folded into "Full scoreboard".
- **50-50 result.** The first card after the 50-50 over leads with a PASS or FAIL stamp and the sum (scored, bonus or penalty, total). If the next over is asked about or played as tape-ball or power-play, that call takes the banner and the result becomes a strip beside "Last over". A 50-50 over that ends the innings has no next card, so only the end-of-over message reports it. That message now says "50-50 PASSED / FAILED" (was "OVER HIT / MISSED"). No rule changed.
- **Off by default.** Switch: website → Scorecard settings → "ISPL Street Scoreboard" (`GameConfig.ispl_graphic_card`; column added in `models.py`, `database.py`, `services/config_service.py`, `admin.py`, `templates/admin_scorecard_settings.html`).
- `services/ispl_card_image.py` (new): state to drawn values, signed link (HMAC with `BOT_TOKEN`), Pillow drawing. `admin.py` serves `/ispl-card/<token>.jpg`; Telegram fetches it from the `WEBAPP_URL` host. Nothing is stored. Bump `VERSION` when the drawing changes. Textures in `assets/ispl_card/`.
- `handlers/cipl_play.py`: `_ispl_picture_url`, `_picture_card_blocks`, `_ispl_ask_blocks`. A picture card that Telegram will not turn into plain text is replaced. The bowler just picked is left off the picture so it does not change during the picks.
- `services/rich_message.py`: a refused or timed-out picture pauses pictures for 10 minutes; the full text card is sent instead.
- Tests: new `tests/test_ispl_card_image.py`. `python -m pytest --asyncio-mode=auto -q` on 191 related files in 4 groups; the 22 files with a failure were rerun alone on `main` and here. No new failures. `test_telegram_keeps_completed_overs_beside_a_fresh_picker[T20-…]` is random (a milestone alert on a four): 12 runs each gave 9 failures on `main`, 10 here.
- Not checked in live Telegram: whether it fetches the picture quickly and whether it blinks when buttons change. Mini App screens are unchanged.
- **Next:** deploy, tick the switch, play one `/ispl` in a test group through a tape-ball, 50-50 and power-play over. If good, extend to `/cipl` and `/letsplay`.

## 2026-12-23 — Every live game mode in /commands and the slash menu (complete)
- Branch `claude/determined-thompson-guy09c`, from `main` at f2a2c37. No pull request yet.
- **Why.** `/commands` lacked 11 working modes, and the slash menu lacked the same number. Both player menus held 103 entries, so Telegram's limit of 100 was already dropping `/mole`, `/cartel` and `/fantasy` in groups.
- `services/league_commands.py` (new): live league commands (`/cipl27`, `/csa20`, …) read from Challenge Data; falls back to the built-ins if the read fails.
- `bot.py`: 11 modes added. Retired from the menu only, still working: `/playmatch /vsbot /wpmbot /botvsbot /botmatch /ipl160 /ju /su /eu /cu /endchase /lptable /lptfixtures /lptteams /lptstats`. `/coins2gems /botstatus /traitlist /report` are now private-menu only. Static sizes: group 91, private 97. Leagues fill the free group slots (9).
- `services/command_catalog.py`, `services/onboarding_rich.py`, `handlers/onboarding.py`: missing modes, a Mini & sim games section and a live League matches section in `/commands`. `BOT_COMMANDS.md` updated.
- Tests: new `tests/test_league_commands_menu.py`; `tests/test_bot_menu_commands.py` and `tests/test_threetc_registration.py` updated for the new menu (the latter used to require `/3tc` to be unpublished).
- Ran with `python -m pytest --asyncio-mode=auto -q` on every test file that mentions bot.py, onboarding, the catalogue or BOT_COMMANDS. Three failures remain, all also failing on a clean `main` worktree: `test_every_registered_command_is_published_somewhere` (27 older commands), `test_actual_new_bot_preserves_all_historical_handlers_and_guides_every_command`, `test_auction_focus` `test_every_dedicated_auction_command_is_allowed`. Two menu-overflow failures on `main` are fixed.
- Not checked in live Telegram or against the production Challenge Data. A new league reaches the slash menu only after a restart (`/commands` at once).
- **Next:** open a pull request when asked, deploy, then type `/` in a group and check the season commands appear.

## 2026-12-23 — ISPL turn buttons blocked for one captain, and resume losing the turn
- Branch `claude/ispl-buttons-resume-17980092335034`, from `main` after PR #673 merged. No pull request yet.
- **Bug 1.** `services/button_access.py`: `cipl_f50ov_`, `cipl_f50bw_`, `cipl_tape_` and `cipl_bpp_` were never added to `SHARED_CALLBACK_PREFIXES`, so whichever captain had not triggered the card got "This button is not for you". Added, with `cipl_newbat_`. `submit_pick` still checks the captain.
- **Bug 2.** `handlers/cipl_play.py` `_resume_locked` did not know the four ISPL turns and fell through to the bowler pick. New `_ispl_resume_prompt` re-asks the right question as a new card (`fresh=True`), keeps the bowler, plan and 50-50 over, and skips a question already answered.
- **Same cause, also fixed.** An ISPL match in Mini App mode refused the chat answers although these turns are only asked in chat. Impact Player and `/managebatting` were refused during these turns (`services/impact_player.py`, `services/live_batting.py`). `services/blackbox_restore.py` refused a match stopped on one.
- Tests: `tests/test_ispl_flow.py` (resume at each turn), `tests/test_button_access.py` (every `cipl_*` button in `bot.py` must be shared or owner-tagged), `tests/test_blackbox_restore.py`. The flow and button tests fail on the old code.
- `python -m pytest --asyncio-mode=auto -q` on 225 related files in 4 groups. Each of the 33 files with a failure was then run alone on `main` and on this branch: the same 43 tests fail on both, so they are pre-existing. No new failures.
- Not checked in a live Telegram chat. The Mini App still has no screen for the ISPL turns.
- **Next:** open a pull request when asked, deploy, then in a real group have both captains press the tape-ball, 50-50 and powerplay buttons and try /rcl on each.

## 2026-12-22 — Quick Tour missions (complete for review)
- services/event_quick_tour.py resolves player names within imported squads, maps home/away goals, accepts flat schedules or matches/event_missions wrapper, generates Easy/Medium/Hard default objectives and reserves explicit repeat-safe event mission wallet rewards.
- services/event_studio_missions.py computes all requested match and campaign targets, validates published squad and team scope, previews catalog and aggregates official results. services/event_studio_play.py uses correct participant objectives and awards one entitlement per mission through existing claim ledger. services/event_studio_operations.py retains mission config. Quick Tour/admin/hub UI and docs explain and display missions, targets and reward progress. Updated review summary for fixture stars.
- Baseline six Quick Tour tests passed on prior PR. python -m unittest discover -s tests -p test_event_quick_tour.py passed 6; python -m unittest discover -s tests -p test_event_studio_missions.py passed 6; python -m compileall -q services tests, node --check for all three changed JS files, Jinja parse passed. Added integration regression tests/test_event_studio_mission_integration.py for wallet idempotency; could not execute because pytest/Flask/SQLAlchemy and full clone unavailable in this sandbox. No known new failures; no live DB access.
- Next: CI/staging run full Events Studio suite including mission wallet integration, open the authenticated Quick Tour editor and play/claim a real fixture. No schema migration, merge, deploy or production writes.

## 2026-12-22 — Quick Tour missions (implementation checkpoint)
- Added pure mission validation and match/campaign evaluators in services/event_studio_missions.py, extended rules and fixture-specific team selection, integrated official match scoring and publish squad checks.
- Baseline six Quick Tour unittest tests, Python compile, Jinja parse and JS syntax passed on fetched PR branch. After checkpoint python -m compileall -q services and python -m unittest discover -s tests -p test_event_quick_tour.py passed 6. Flask and SQLAlchemy unavailable here. No live DB writes.
- Next: wire Quick Tour JSON and difficulty, event reward entitlements, progress UI and focused tests. No production merge/deploy. No known new failures.

## 2026-12-21 Quick Tour match dates
- services/event_quick_tour.py reads optional start/end pairs (IST or explicit offset), computes tour bounds and sets zero grace for fixed deadlines. Existing automatic fixtures retain their grace. templates/admin_event_studio.html and static/js/event_quick_tour.js explain the fields and generate dated examples. tests/test_event_quick_tour.py covers invalid times, overlap, mixed timing and contiguous matches.
- python -m unittest discover -s tests -p test_event_quick_tour.py passed 6. node --check static/js/event_quick_tour.js && node /tmp/check.cjs passed with mocked DOM. /usr/bin/python3 -c 'import jinja2;jinja2.Environment().parse(open("templates/admin_event_studio.html").read())' passed.
- Next verify uploaded times in the authenticated staging review screen. No known new bugs. Full browser and Flask checks still unavailable as above.

## 2026-12-21 Quick Tour review
- templates/admin_event_studio.html and static/js/event_quick_tour.js add league preview, reorder, example download, schedule upload and review. tests/test_event_quick_tour.py checks scheduling, errors and scoring.
- python -m unittest discover -s tests -p test_event_quick_tour.py passed 3. node --check static/js/event_quick_tour.js and /usr/bin/python3 -c 'import jinja2;jinja2.Environment().parse(open("templates/admin_event_studio.html").read())' passed. node /tmp/check.cjs used local mocked DOM and fetch. python /tmp/ui.py blocked by missing Chromium executable. No live database writes.
- Next verify in staging with authenticated Flask, choose a real league, submit schedule and validate draft. No known new failures. No changes to shared multiplayer or reward settlement.

## 2026-12-21 Quick Tour draft creation
- services/event_quick_tour.py validates team order, schedules and three goals per match. services/event_studio_admin.py previews the league and saves a fixture-scored draft only after checking the snapshot.
- Baseline python -m compileall -q services && node --check static/js/event_studio_admin.js passed on GitHub-fetched modules. After changes compileall passed. PYTHONPATH=/tmp python inline smoke using extracted studio.defaults and actual schedule.generate produced 6/12/1 fixtures for four teams single/double/custom. No known new bugs. Flask, SQLAlchemy and pytest unavailable for integration here.
- Next add the creation panel, JS and regression tests.

## 2026-12-21 — Classic edge cases and review handoff

- services/cipl_match.py counts a partial first-half over towards a Classic
  bowler's three-over cap so the second opponent cannot take the bowler past
  18 legal balls. tests/test_threetc_engine.py checks this and skips the
  innings of an already dismissed eight. tests/test_tournament_only_guard.py
  checks the Classic command and typed selection for both squad sources.
- Same local SQLite and Telegram mock setup as below.
  python -m pytest -q --asyncio-mode=auto --disable-warnings tests/test_threetc_engine.py tests/test_tournament_only_guard.py tests/test_cipl_approach.py
  passed 155 tests. python -P ../eightcheck.py was a temporary smoke test
  using the lobby fixture trimmed to eight players per franchise, including
  an overseas minimum and maximum. All three captains confirmed.
  python -m pytest -q --asyncio-mode=auto --disable-warnings tests/test_threetc*.py tests/test_cipl_no_rewind.py tests/test_match_stall_recovery.py tests/test_over_limit_resume.py tests/test_tournament_only_guard.py tests/test_rcl_terminal_transition.py tests/test_match_resolver.py tests/test_live_event_gameplay_registration.py tests/test_cipl_approach.py tests/test_lastscorecard_command.py tests/test_scorecard_delivery.py tests/test_match_guide.py tests/test_saved_matches.py tests/test_match_controls.py tests/test_match_tools_menu.py -k 'not test_official_over_card_matches_ordinary_cipl_and_survives_innings_and_restart and not test_miniapp_renders_saved_cipl_over_on_mobile_and_desktop'
  passed 647 tests, 2 deselected. git diff --check passed.
  Known menu and Live Event issues are unchanged as documented below.
- Implementation complete. Next review the development PR. Test on a staging
  bot with three accounts using /3tcclassic, League teams, /rcl at halftime,
  /mi and /lsc from the third account. Live Telegram has not been exercised.
  No production database changes, merge or deployment.

## 2026-12-21 — Player guide and full match regression run

- BOT_COMMANDS.md, handlers/matchhelp.py and docs/Match-Types-Guide.md
  explain /3tcclassic, the alternate /3tc classic spelling, the existing
  /3tc mode and common recovery and score commands. Rebuilt the tracked
  docs/Match-Types-Guide.pdf with python tools/make_match_guide.py and checked
  the Classic section with pdftotext -layout docs/Match-Types-Guide.pdf ../pdfclassic.txt.
  tests/test_match_guide.py checks the new topic.
- Same local SQLite setup. python -m pytest -q --asyncio-mode=auto --disable-warnings tests/test_threetc*.py tests/test_cipl_no_rewind.py tests/test_match_stall_recovery.py tests/test_over_limit_resume.py tests/test_tournament_only_guard.py tests/test_rcl_terminal_transition.py tests/test_match_resolver.py tests/test_live_event_gameplay_registration.py tests/test_cipl_approach.py tests/test_lastscorecard_command.py tests/test_scorecard_delivery.py tests/test_match_guide.py tests/test_saved_matches.py tests/test_match_controls.py tests/test_match_tools_menu.py -k 'not test_official_over_card_matches_ordinary_cipl_and_survives_innings_and_restart and not test_miniapp_renders_saved_cipl_over_on_mobile_and_desktop'
  gave 645 passed, 2 deselected. python -m pytest -q --asyncio-mode=auto --disable-warnings tests/test_matchhelp.py tests/test_bot_menu_commands.py
  gave 35 passed and the same three failures as the untouched pre-change
  checkout (101 slash commands in each scope and existing unpublished commands).
  The Classic alias is registered but intentionally omitted from both menus.
  No new failures. git diff --check passed.
- Next cover a first-half all-out with an incomplete bowling over and verify
  the typed-eight access guard. Then open the branch for GitHub review.

## 2026-12-21 — Three-captain match commands and Classic cards

- handlers/threetc_play.py reads a captain's durable live state for /mi,
  and keeps normal stale-write protection on nonterminal breaks. handlers/match.py
  handles all three slots in /matchinfo, /lastmatch and /recentmatches.
  handlers/cipl_play.py shows one remaining batter and labels the current attack.
  services/threetc_{scorecard,graphics}.py label Classic, show halftime totals
  and keep the regulation totals when a Super Over settles gold.
- tests/test_threetc_play.py now drives /mi during a break and after resuming,
  third-captain DM history and image replay, and a 144–144 tie followed by a
  captain-controlled gold chase. Same SQLite setup as below. Ran
  python -m pytest -q --asyncio-mode=auto --disable-warnings tests/test_threetc*.py tests/test_cipl_no_rewind.py tests/test_match_stall_recovery.py tests/test_over_limit_resume.py tests/test_tournament_only_guard.py tests/test_rcl_terminal_transition.py tests/test_match_resolver.py tests/test_live_event_gameplay_registration.py tests/test_cipl_approach.py tests/test_lastscorecard_command.py tests/test_scorecard_delivery.py tests/test_match_guide.py tests/test_saved_matches.py tests/test_match_controls.py tests/test_match_tools_menu.py -k 'not test_official_over_card_matches_ordinary_cipl_and_survives_innings_and_restart and not test_miniapp_renders_saved_cipl_over_on_mobile_and_desktop'
  with 644 passed and 2 deselected (known independent Live Event issues).
  Then python -m pytest -q --asyncio-mode=auto --disable-warnings tests/test_threetc_play.py -k classic
  passed both tests with the added gold decider and the guarded break save.
  Verified the generated scorecard and summary visually from the scratch
  League teams simulation (python -P ../classicimg.py). git diff --check passed.
- Next document both modes in /matchhelp and /matchguide, rebuild the tracked
  PDF, and run final regression checks before opening the review PR.

## 2026-12-21 — Play 3TC Classic from a Telegram group

- bot.py and handlers/threetc.py accept /3tcclassic and /3tc classic.
  handlers/challenge.py supports an eight-player confirm button. The Classic
  picker validates each franchise or roster and keeps separate XI memory.
  services/tournament_only_guard.py gates both the command and typed eight.
  handlers/threetc_play.py launches the draw, renders the six periods, checks
  stale break buttons and saves and delivers four final cards.
- tests/test_threetc_{lobby,play,registration}.py cover both squad sources,
  aliases, selection order and a restart at halftime via /rcl by captain three.
  tests/test_bot_menu_commands.py keeps the alias out of the full menu.
  Same local SQLite setup. python -m pytest -q --asyncio-mode=auto --disable-warnings tests/test_threetc_lobby.py tests/test_threetc_play.py tests/test_threetc_registration.py tests/test_tournament_only_guard.py
  gave 185 passed after correcting the test to expect over seven on resumption.
  A separate scratch callback simulation (python -P ../classiccheck.py) also
  passed from League teams through a ranked 36-over finish and four images.
  No live Telegram or production data used. Known unrelated issues below.
- Next add the Classic halftime scores to cards and make /matchinfo,
  /lastmatch and /recentmatches use all three captain slots.

## 2026-12-21 — 3TC Classic engine

- services/threetc_match.py adds opt-in Classic play. It preserves team IDs
  through the draw and half-time sort, carries batting state into the second
  half, tracks each attack's quota, handles shared medals and schedules
  interactive gold Super Overs. services/cipl_match.py applies the quota and
  last-batter rules to Classic. Existing games retain their sequential format.
- tests/test_threetc_engine.py covers a JSON round trip across every period,
  the opposite attacks, 72 balls per team, three overs per bowler, seventh and
  eighth wickets, extras, shared medals and a tied Super Over replay.
  Same SQLite setup. python -m pytest -q --asyncio-mode=auto --disable-warnings tests/test_threetc_engine.py tests/test_cipl_approach.py tests/test_over_limit_resume.py
  gave 135 passed. git diff --check passed.
- Next wire /3tcclassic and /3tc classic to eight-player selection, the new
  engine, period breaks and scorecards. Known unrelated issues as below.

## 2026-12-21 — Reliable match controls on top of merged #664

- Based on main 1c399649. handlers/threetc_play.py reuses the saved picker or
  break, replaces deleted messages, checks captain and lifecycle under a
  bounded lock, reports failures and shares the /rcl cooldown. handlers/match.py
  and services/match_heartbeat.py keep 3TC out of the classic renderer and
  auto-play. services/tournament_only_guard.py checks the actual 3TC row.
  handlers/cipl_play.py retains the cooldown and safely clears a finished
  second innings with a stale pointer without paying twice.
- tests/test_threetc_play.py and tests/test_tournament_only_guard.py check
  restart, break, cross-chat, failure, stale state, cooldown and permissions.
  tests/test_cipl_no_rewind.py, tests/test_match_stall_recovery.py and
  tests/test_over_limit_resume.py now supply live status to their fake
  databases and model the current heartbeat query. Explicit missing or
  paused status still blocks a resume.
- Same local SQLite and PYTHONPATH setup as the league switch entry, plus
  python -m pip install -q --target ../testdeps socksio --retries 1
  python -m pytest -q --asyncio-mode=auto --disable-warnings tests/test_threetc*.py tests/test_cipl_no_rewind.py tests/test_match_stall_recovery.py tests/test_over_limit_resume.py tests/test_tournament_only_guard.py tests/test_rcl_terminal_transition.py tests/test_match_resolver.py tests/test_live_event_gameplay_registration.py -k 'not test_official_over_card_matches_ordinary_cipl_and_survives_innings_and_restart and not test_miniapp_renders_saved_cipl_over_on_mobile_and_desktop'
  gave 345 passed and 16 failed on untouched main, 368 passed after changes.
  The two unrelated Live Event media and browser tests were deselected in both
  runs after failing in the earlier checkout (media assertion and missing
  Chromium). No live Telegram or production data used.
- Next implement the supplied Solidarity Cup format and add three-captain
  live info and history. Retain the old format for existing saved games.

## 2026-12-20 — 3TC decision card heading: real innings number

**Completed.** The decision-card heading read "Innings 1 · Powerplay" in every
3TC innings, because the card renders the two-team view and 3TC builds a fresh
view per team (its `innings` is always 1). It now reads "Innings 2 of 3", etc.
The phase suffix ("Powerplay"/"Death") was already correct (derived from the
over within the innings) and is kept.

**Modified files**
- `handlers/cipl_play.py` — `_approach_innings_label` now honours an optional
  `state["innings_label"]`: `label = state.get("innings_label") or f"Innings
  {innings}"`. Generic and no-op for CIPL (its states never set the key), so
  both heading paths (HTML `_card_heading`, the blocks heading) show the caller's
  label when provided and are otherwise unchanged.
- `handlers/threetc_play.py` — `_sync_view` sets
  `view["innings_label"] = f"Innings {current_innings + 1} of {N}"`. Note
  `current_innings` is 0-based (see `services.threetc_match`; `innings_break_card_data`
  uses the same `+ 1`), and `N = len(bat_order)` (3).
- `tests/test_threetc_play.py` — `DecisionCardContextTests` now assert
  "Innings 1 of 3" on the opening card and "Innings 2 of 3" (and not
  "Innings 1 of 3") after crossing into the second innings.

**Test results.** `python -m pytest tests/test_threetc_play.py tests/test_threetc_lobby.py tests/test_threetc_registration.py tests/test_threetc_engine.py tests/test_cipl_approach.py tests/test_ciplbot_team_pick.py --asyncio-mode=auto -q` → 261 passed. The earlier "Innings 1 · Powerplay" limitation noted below is now resolved.

## 2026-12-20 — 3TC decision cards: standings strip + 3TC-aware goal

**Completed.** Every 3TC decision card (bowler pick, bowling approach, batting
approach) now leads with a three-team standings strip and a 3TC-aware goal line.
The cards are borrowed from the two-team CIPL renderers, whose body shows only
the batting side and the one team bowling *this* over — so a captain was
choosing an approach blind to the other two teams and to whether they led or
trailed. The three-team scoreboard previously appeared only on the *recap* card
after the over, never at the decision.

Rendered example (own-squad match, innings 2):
```
📊 🥇 Ana's XI 18/0 · 🥈 Bo's XI 0/0 (0.0) ⏳ · ⚪ Cal's XI — yet to bat
🎯 Most runs wins · Bo's XI trail Ana's XI by 18 (2.0 ov left).
```
Innings 1 (no finished total yet): `🎯 Most runs wins · Ana's XI batting first — post a total (2.0 ov left).`

**Modified files**
- `handlers/cipl_play.py` — `bowler_prompt` and `approach_prompt` gained a
  generic `extra_prompt=None` kwarg: caller-supplied prompt lines are prepended
  to the prompt block, so they flow into BOTH the HTML `text` and the native
  `blocks` (both consume `prompt` via `_approach_card_renderings`). Default None,
  so CIPL/Lets Play behaviour is unchanged.
- `handlers/threetc_play.py` — new `_decision_lines(state)` (with `_goal_line`
  and `_overs_left_text`) builds the two lines from the super-state via
  `T.team_lines`: a standings strip ranked by runs (medals, ⏳ for the team
  batting, "yet to bat" last, tiebreak fewer wickets then fewer balls) and a
  goal line phrased by team name (not "you" — the card is group-visible and
  seen by the bowling side too). A benchmark is a team with a *finished* total;
  a team yet to bat is not one. Best-effort: any failure yields no lines rather
  than breaking the card. Wired into `_prompt_bowler`, `_prompt_bowl_approach`,
  `_prompt_bat_approach` via `extra_prompt=`.
- `tests/test_threetc_play.py` — new `DecisionCardContextTests` (3 tests):
  the first bowler card shows the strip + "batting first" goal + two "yet to
  bat"; the batting-approach card carries the strip; a later innings frames the
  gap ("trail"/"lead"/"level") against the finished team, ranks with 🥇, and
  drops "batting first".

**Known cosmetic limitation (not addressed, out of scope).** The borrowed
two-team card *body* still prints "Innings 1 · Powerplay" and a single "vs <one
opponent> — Yet to bat" line, because each team's innings is a fresh CIPL view.
The new strip now supplies the correct three-team context above it; fully
reskinning the body would mean a bespoke 3TC card (the thing the reuse design
set out to avoid). Flag for a future pass if desired.

**Test results.** `python -m pytest tests/test_threetc_play.py::DecisionCardContextTests --asyncio-mode=auto -q` → 3 passed. Broader run across 3TC + CIPL card + resolver + menu suites below.

## 2026-12-20 — /rcl and /resume reach a 3TC match

**Completed.** The shared resume commands now recover a 3-Team Cricket match.
Before this, 3TC kept its state out of the CIPL resume machinery (mode
`"threetc"`, which `cipl_play.is_cipl_state` rejects), so `/rcl`, `/resumecl`,
`/resume` and `/r` all reported "no active match" while a 3TC game was live —
breaking the documented "buttons vanished → /rcl" promise. Only `/3tcresume`
reached it. (`/endmatch` already routed to 3TC via `handlers/match.py`.)

**Modified files**
- `handlers/threetc_play.py` — `threetc_resume_handler(update, context, mid=None)`
  gained the optional `mid`, mirroring `threetc_end_handler`, so the shared
  commands can resolve the match (by typed id or in-chat) and hand it over.
  Added a cross-chat note: when `/rcl <MatchId>` is run from a different chat,
  the caller is told the picker was re-sent in the match's own chat (every
  prompt already posts to `state["chat_id"]`).
- `handlers/cipl_play.py` — `rcl_handler` now, after the Live Event bridge
  check, detects a 3TC match (a typed id whose `_gs` state is a 3TC super-state,
  or `threetc_play._match_in_chat(cid)` for the no-arg case, probed only once the
  CIPL in-chat lookup is empty so a normal match pays nothing) and delegates to
  `threetc_resume_handler`. Deferred import (threetc_play imports cipl_play at
  load).
- `handlers/match.py` — `resume_handler` probes for an in-chat 3TC match when no
  CIPL match is found and routes through `rcl_handler` (which now handles 3TC),
  so `/resume` and `/r` work uniformly for both modes.
- `bot.py`, `BOT_COMMANDS.md`, `docs/Match-Types-Guide.md` — `/rcl` menu text and
  docs now name 3TC; §9 table notes `/rcl`·`/resume` resume a stuck 3TC game.
- `tests/test_threetc_play.py` — new `SharedResumeCommandTests` (5 tests):
  `/rcl` no-arg in-chat resume, `/rcl <id>` resume, `/rcl <id>` cross-chat note,
  `/resume` in-chat resume, and the non-captain rejection. The Live Event bridge
  is patched to an AsyncMock returning False to pin the tests to 3TC routing.

**Not changed (deliberate).** `/matchinfo` and `/clearmatches` operate on the
two-sided `ms_*` state shape and would need separate 3TC-specific rendering /
teardown; clearing 3TC state is also dangerous (the row must be settled first —
see the forfeit-write notes below), so they were left out of scope.

**Known bugs / baseline.** Pre-existing, NOT from this change: the two
`tests/test_bot_menu_commands.py` failures (`test_every_scope_fits_telegrams_limit`
— private menu already 101/100 commands; `test_every_registered_command_is_published_somewhere`).
Verified pre-existing: both failed on the untouched tree before any edit. This
change adds no new published command (only `/rcl`'s description text changed),
so the count is unchanged.

**Test results.** `pip install "pytest-asyncio<1"` and
`pip install -r requirements.txt --ignore-installed blinker` first.
`python -m pytest tests/test_threetc_play.py::SharedResumeCommandTests tests/test_threetc_play.py::CommandTests --asyncio-mode=auto -q` → 10 passed.
Broader run: `python -m pytest tests/test_threetc_play.py tests/test_threetc_registration.py tests/test_threetc_lobby.py tests/test_threetc_engine.py tests/test_match_resolver.py tests/test_bot_menu_commands.py tests/test_cipl_no_rewind.py --asyncio-mode=auto -q` → see below, only the two pre-existing menu failures.

**Exact next step if continuing.** If `/matchinfo` for 3TC is wanted, add a 3TC
branch in `handlers/match.py::info_handler` that reads the super-state's `view`
(the live CIPL view) plus `T.team_lines(state)` for the three-team board, rather
than the two-sided `ms_*` fields it uses today.

## 2026-12-20 — 3TC league switch regression on PR #663

- Reproduced a delayed franchise button choosing a different team after Back
  and switching leagues. handlers/threetc.py now validates both the league ID
  and team ID before claiming a franchise or advancing the turn. Old index
  buttons expire. tests/test_threetc_lobby.py covers switching between two
  leagues with identical team names and checks the new pick still works.
  tests/test_threetc_registration.py uses the updated keyboard fixture and IDs.
- Local test dependencies in ../deps plus python -m pip install -q --target ../testdeps 'SQLAlchemy>=2.0.40,<2.1' 'pytest-asyncio<1' 'pytest<9' flask flask-wtf bcrypt psycopg2-binary 'apscheduler<3.12' requests --retries 1
  with export PYTHONPATH=$PWD:$PWD/../testdeps:$PWD/../deps DATABASE_URL=sqlite:///$PWD/../leaguetest.db BOT_TOKEN=1234:test
- python -m pytest -q --asyncio-mode=auto tests/test_threetc_lobby.py tests/test_threetc_registration.py tests/test_tournament_only_guard.py
  passed 112 tests before changes. python -m pytest -q --asyncio-mode=auto tests/test_threetc_lobby.py::LeaguePickerTests::test_old_franchise_button_cannot_pick_after_switching_leagues --disable-warnings
  failed on the stale click before the fix. After adding the IDs missing from
  the registration fixture, the same three files passed all 113 tests.
  git diff --check passed. python ../leaguecheck.py (temporary harness from
  the preceding check) simulated a complete three-franchise match with
  mocked Telegram, verified four cards and a ranked result.
- No new known failures. The unrelated menu failures documented below were
  outside this run. Next, on a test bot, open /3tc with three captains, switch
  leagues before the first pick and verify the chosen franchises and XIs.
  Live Telegram is unverified. No merge, deployment or production DB changes.

## 2026-12-20 — Challenge League playthrough and final 3TC checks

- Local six-over simulation with the lobby and play test fixtures used a host
  picker, three ChallengeTeam IDs, XI confirmation, pitch, Start and 18 real
  over callbacks. All four PNGs and a rated MatchPostResult were recorded.
  The first run exposed doubled @ signs. handlers/threetc_play.py now normalises
  usernames. The second run showed one prefix for each captain.
- services/scorecard_import.py rejects three-team archives as input to the
  two-team fixture importer. tests/test_threetc_play.py verifies both fixes.
- Same SQLite setup as below. python -m pytest -q --asyncio-mode=auto tests/test_threetc*.py tests/test_challenge_side_generic.py tests/test_cipl_multi_league.py tests/test_ranked*.py tests/test_tournament_only_guard.py tests/test_match_guide.py tests/test_bot_menu_commands.py tests/test_lastscorecard_command.py tests/test_scorecard_delivery.py tests/test_bot_match_unranked.py
  gave 441 passes and the same two menu failures.
  python -m pytest -q --asyncio-mode=auto tests/test_matchhelp.py tests/test_cipl_approach.py tests/test_ciplbot_team_pick.py tests/test_season_activity_points.py tests/test_scorecard_import.py tests/test_scorecard_base.py tests/test_scorecard_archive_worker.py tests/test_scorecard_fidelity.py
  gave 207 passes and the same group-menu failure. 648 passed overall.
  git diff --check and python -m compileall -q handlers/threetc*.py services/threetc*.py services/ranked_service.py services/referral_service.py services/post_match.py services/scorecard_import.py services/scorecard_delivery.py bot.py passed.
- Next review the development PR and smoke-test /3tc and /lsc in a staging
  Telegram group if available. No live database changes, merge or deployment.

## 2026-12-20 — Rank 3TC once for all three captains

- services/ranked_service.py averages the two pre-match Elo comparisons, applies
  pair limits across all seats and awards one win, draw or loss per captain.
  services/post_match.py uses the existing unique MatchPostResult and season
  award flow, skipping rivalry for 3TC. services/referral_service.py recognises
  the third player and excludes the inviter even in that seat.
- handlers/threetc.py and handlers/threetc_play.py show eligibility, record a
  tie correctly, and commit ranking and scorecards together. The summary in
  services/threetc_scorecard.py and services/threetc_graphics.py carries rating
  changes. handlers/match.py and models.py comments reflect new eligibility.
- tests/test_ranked_rivalry_predictions.py and tests/test_threetc_play.py cover
  seat three, repeat caps, ties, legacy, abandoned, mismatch and invalid games,
  referral checks and an archive failure followed by a once-only ranked retry.
- Updated BOT_COMMANDS.md, handlers/matchhelp.py and docs/Match-Types-Guide.md.
  python tools/make_match_guide.py rebuilt docs/Match-Types-Guide.pdf. Inspected
  section 9 via pdftotext and ran a 6-over local match with the third seat winning.
- Same temporary test environment. python -m pytest -q --asyncio-mode=auto tests/test_threetc*.py tests/test_challenge_side_generic.py tests/test_cipl_multi_league.py tests/test_ranked*.py tests/test_tournament_only_guard.py tests/test_match_guide.py tests/test_bot_menu_commands.py tests/test_lastscorecard_command.py tests/test_scorecard_delivery.py tests/test_bot_match_unranked.py
  gave 439 passes and the same two menu failures. python -m pytest -q --asyncio-mode=auto tests/test_matchhelp.py tests/test_cipl_approach.py tests/test_ciplbot_team_pick.py tests/test_season_activity_points.py tests/test_scorecard_import.py tests/test_scorecard_base.py tests/test_scorecard_archive_worker.py tests/test_scorecard_fidelity.py
  gave 207 passes and one menu failure. Confirmed all three on the untouched
  main snapshot using python -m pytest -q --asyncio-mode=auto tests/test_matchhelp.py tests/test_bot_menu_commands.py
  (35 passes, 3 failures). No new failures. No live Telegram or PostgreSQL test.
- Next check the final GitHub diff and validate the full Challenge League path.
  Keep classic eight-a-side, split innings as a future format decision.

## 2026-12-20 — 3TC innings scorecards and Match Summary

- services/threetc_scorecard.py and services/threetc_graphics.py build one
  combined PNG per innings from both bowling pools and one three-team summary.
  services/threetc_match.py exposes shared places for exact ties.
- handlers/threetc_play.py archives the innings during breaks and stages all
  missing cards with the final result transaction. A recovered result uses the
  same finish path. services/scorecard_delivery.py stages writes in the caller's
  transaction, renders 3TC images and falls back to one text message per card.
  handlers/match.py recognises captain three and labels all participants on replay.
- tests/test_threetc_play.py and tests/test_lastscorecard_command.py exercise PNG
  output, cached IDs, text fallback, rebuilding and third-captain access.
- Same temporary setup as the league change. python -m pytest -q --asyncio-mode=auto tests/test_threetc*.py tests/test_lastscorecard_command.py tests/test_scorecard_delivery.py
  passed 287 tests after fixing compatibility with older two-user match doubles
  and asserting shared silver in the seeded tie. Visually inspected a locally
  simulated 6-over innings and final PNG. No live Telegram or PostgreSQL test.
- Next add a single ranked result per captain based on both opponents, with
  repeat caps including the third captain. The two baseline menu failures remain unrelated.

## 2026-12-20 — 3TC Challenge League selection

- handlers/threetc.py and bot.py now offer a paginated host picker for active
  Challenge Leagues with three or more active teams of XI size. An explicit
  command or key can skip it. The picker rechecks availability, pins team and
  league IDs, and allows changing leagues before the first pick.
- tests/test_threetc_lobby.py and tests/test_threetc_registration.py exercise
  the default path, shortcut, disabled league, back, permissions and routing.
- Local mirror of GitHub main 7751bccb (checked against GitHub blob IDs), Python 3.12, PYTHONPATH=$PWD:/workspace/scratch/fb100f4e4dde/rdeps (cached requirements including pytest 8.4.2 + pytest-asyncio 0.26), BOT_TOKEN=1234:test, DATABASE_URL=sqlite:///$PWD/../test.db. No production connections.
- Before changes, python -m pytest -q --asyncio-mode=auto tests/test_threetc*.py tests/test_challenge_side_generic.py tests/test_cipl_multi_league.py tests/test_ranked*.py tests/test_tournament_only_guard.py tests/test_match_guide.py tests/test_bot_menu_commands.py tests/test_lastscorecard_command.py tests/test_scorecard_delivery.py tests/test_bot_match_unranked.py
  gave 426 passed and two existing tests/test_bot_menu_commands.py failures
  (101 private commands and unlisted commands). No menu changes in this branch.
- python -m pytest -q --asyncio-mode=auto tests/test_threetc_lobby.py tests/test_threetc_registration.py tests/test_challenge_side_generic.py tests/test_tournament_only_guard.py
  passed all 120.
- Next implement a 3TC-specific scoreboard using the two bowling pools of each
  archived innings, persist it for /lastscorecard, then rate three captains
  together. Keep the existing sequential CIPL format for now.

## 2026-12-20 — 3TC: CodeRabbit verification pass, the three remaining points

CodeRabbit re-reviewed the ten fixes, confirmed most of them, and raised three
points it explicitly refused to mark addressed. All three were real; all three
are fixed here, and each fix was reverted and re-run to confirm its new tests
fail without it.

### Completed work

**1. `tc_start_callback` could strand a draft in `PHASE_DONE` (a regression I
introduced).** The reservation added in the double-tap fix sets
`draft["phase"] = PHASE_DONE` before the awaited checks, but `_launch_blocker`
and `query.answer("Starting…")` sat *outside* the `try`. If either raised, the
draft stayed `PHASE_DONE` for good: Start could not be retried, Cancel was
rejected, and expiry skips a done draft — three captains stuck with a dead card.
Everything from the claim to a successful launch is now inside one `try`, with a
`launched` flag and a `finally` that hands the draft back to `PHASE_READY` on
every failure path. `_release` still runs only after a real launch.

**2. The launch lock did not actually cover the first picker.** CodeRabbit
corrected my own comment: the lock was released before `_prompt_bowler` posted
the opening card, so between the save and the picker the match was live in the
store with no captain told whose turn it is — a `/3tcresume` or a stray tap in
that window would act on a half-launched match. The lock now spans
`_clear_setup`, `_announce` and `_prompt_bowler`, matching `/cipl`'s own launch.
Verified `_deliver` → `cp._ss` does not re-acquire it (`get_match_lock` is not
reentrant). The `_abandon_unstarted` compensation is scoped to the save alone,
so a later failure no longer abandons a match that is already live.

**3. A typed XI could still bypass the tournament-only gate.** Every 3TC button
is classified, but `tc_quickselect` accepts eleven typed squad numbers, and
`_text_action` did not recognise them. A captain who became restricted *during*
setup — a grace period expiring between the lobby and the XI step — could still
confirm an XI by typing it. `_text_action` now classifies that input against the
`tc_draft_*` record, mirroring `tc_quickselect`'s own conditions exactly: XI
phase, league source, the sender is one of the three captains, and that captain
has a franchise. A stray row of numbers in a busy chat is still not gameplay.

The guard deliberately does not import handler modules, so it carries `"xi"` and
`"league"` as literals; `TypedXiGateTests::test_the_literals_match_the_handler`
fails loudly if `PHASE_XI`, `SRC_LEAGUE`, `SIDES`, `_chat_key` or `_draft_key`
are ever renamed.

### Modified files

- `handlers/threetc.py` — `tc_start_callback`: single `try`, `launched` flag,
  `finally` restoring `PHASE_READY`.
- `handlers/threetc_play.py` — `begin_threetc_match`: lock extended over the
  announcement and the first picker; compensation narrowed to the save.
- `services/tournament_only_guard.py` — `_text_action` gained the 3TC typed-XI
  branch, before the wordchase block.
- `tests/test_threetc_lobby.py` — `LaunchFailureTests` (4): a failed
  `query.answer`, a failed `_launch_blocker`, a failed launch, and a successful
  launch keeping `PHASE_DONE`.
- `tests/test_threetc_play.py` — `LaunchSaveTests` gained
  `test_the_match_lock_is_still_held_when_the_first_picker_goes_out`, which
  patches `_prompt_bowler` and reads `get_match_lock(mid).locked()`.
- `tests/test_threetc_registration.py` — `TypedXiGateTests` (8): the literal
  drift guard plus the captain, stranger, wrong-phase, own-squad, no-franchise,
  wrong-length and no-draft cases.

### Test results

`. .venv/bin/activate && python -m pytest --asyncio-mode=auto -q -p no:cacheprovider …`

| Target | Result |
|---|---|
| five 3TC suites + `test_challenge_side_generic.py` | **174 passed** |
| `tournament_only_{guard,command,launch}` + `button_access` | **85 passed** |
| protected CIPL baseline (`cipl_approach`, `match_state_cache`, `cipl_duplicate_picker`, `cipl_no_rewind`, `realism_approaches`) | **9 failed, 201 passed** — identical to `origin/main` |

Revert checks, each with `git stash push -q <file>`:

- guard reverted → `TypedXiGateTests::test_a_captains_typed_xi_is_gameplay` fails
  (1 failed, 28 passed).
- `handlers/threetc.py` reverted → both strand tests fail (2 failed, 46 passed).
- `handlers/threetc_play.py` reverted → the lock-span test fails
  (1 failed, 47 passed).

### Known bugs — pre-existing, not this session's

The 9 failures in `tests/test_cipl_no_rewind.py` are environmental and were
confirmed byte-for-byte identical on `origin/main` in a throwaway
`git worktree`. Also still failing on main: `test_event_studio::
test_tied_odi_and_t20_use_competition_points`, `test_challenge_league_commands::
CiplXiHybridTests::test_picker_blocks_tick_the_rules_the_text_ticks`,
`test_tournament_injuries::ImpactBenchTests::
test_resume_restores_the_bench_before_rendering_the_impact_button`, two in
`test_night_outage_fixes`, and the three menu-ceiling failures.

### Next step

Reply on PR #662 threads `4992383056` (typed XI) and `4992383073` (launch
strand) — the two CodeRabbit left open — with the required footer, then resolve
both. Two items still need the user's call: whether to retitle PR #662 (it still
reads "3TC stage 1: engine core"), and whether to retire a `BOT_MENU_COMMANDS`
entry so `/3tc` can take a published slash-menu slot.

## 2026-12-20 — 3TC: CodeRabbit architecture review (the Major + the Rewind one)

Branch `claude/adoring-mccarthy-c2uuk6`, PR #662. Separately from the ten inline
comments, CodeRabbit posted an **architecture review** (review 6429520664) with
six findings. Two are real defects and are fixed here; the other four are design
observations, answered on the review rather than coded — see *Deliberately not
changed* below.

### Completed

**Major — the terminal decision was not durable.** Every terminal path commits
the `Match` row and *then* clears the state. The previous round put the clear in
`finally`, which covers "the reply raised" — but not "`cleanup_state` itself
failed" or "the process stopped between the two". In those cases a live-looking
checkpoint survives over a settled row, and the state's own `status` is no help:
it is precisely what was not saved. The consequences were real:

- the next pick resumed from the stale checkpoint, so a captain's `/3tcend`
  could be undone by whoever tapped next;
- `_write_result` then **overwrote the forfeit** — its `margin_type`,
  `end_reason` and winner — with a played-out result;
- and neither `/3tcresume` nor `/3tcend` could reach the match to put it right,
  because `_match_in_chat` only matches a *live* row.

Fixed with the row as the authority, in three places:

- `LIVE_STATUSES` named once at module level, and used by `_match_in_chat`.
- `_settled_elsewhere(context, mid)` — one primary-key read of `Match.status`;
  when the row is settled (or gone) it clears the stale checkpoint and says so.
  Consulted by `submit_pick` and by the innings-break Continue button, both of
  which are about to write the state anyway.
- `_write_result` refuses to overwrite a row that is no longer live, logs it,
  and reports settled — so the recorded outcome stays the one that ended the
  match.

**Minor (security) — Rewind counted a 3TC game as a duel.** `services/rewind/
store.rival` reads `case((Match.user1_id == uid, Match.user2_id), …)` as "the
other player". 3TC is correctly `pvp` in `MATCH_TYPE_FAMILY` (it *is* three
humans), so the family filter does not exclude it — and the query would then
credit p1 and p2 with a meeting they never played, while p3 is invisible.
`two_sided_only(Match)` added, same treatment as `/h2h`, the rivalry history,
`/myprofile` and the clubhouse.

### Deliberately not changed (answered on the review)

- **Reservation before a recoverable game** — now largely covered:
  `_abandon_unstarted` releases the row when the opening save fails, and
  `_settled_elsewhere` clears a checkpoint stranded the other way. A process
  killed between the commit and the first save still leaves a `playing` row with
  no state; that is the shared `/cipl` launch shape, and changing it means a
  single transaction across two stores — a repo-wide change, not a 3TC one.
- **Availability is checked but not reserved through launch** — true, and the
  same for every mode here. `_launch_blocker` re-checks at Start, and the row is
  the reservation; a true reservation needs a shared lock table.
- **Binary rollback against the same database** — inherent to adding a column
  and a type, not specific to this PR. `user3_id` is nullable and `match_type`
  identifies the rows.
- **Three participants in an ops dashboard** — cosmetic; the dashboard shows two
  of three names for a 3TC row. Noted for whoever extends it.

### Modified files

- `handlers/threetc_play.py` — `LIVE_STATUSES`, `_row_status`,
  `_settled_elsewhere`, the two callback guards, the `_write_result` guard.
- `services/rewind/store.py` — `two_sided_only` in `rival`.
- `tests/test_threetc_play.py` — new `DurableEndTests` (4).
- `tests/test_threetc_unranked_isolation.py` — `services.rewind.store` added to
  the module swap; new `RewindRivalTests` (2).

### Test results

```
. .venv/bin/activate
python -m pytest --asyncio-mode=auto -q -p no:cacheprovider \
  tests/test_threetc_play.py                    # 47 passed (was 43)
python -m pytest --asyncio-mode=auto -q -p no:cacheprovider \
  tests/test_threetc_unranked_isolation.py      # 11 passed (was 9)
python -m pytest --asyncio-mode=auto -q -p no:cacheprovider \
  tests/test_rewind_store.py tests/test_rewind_game.py \
  tests/test_rewind_telegram.py                 # 40 passed
# the five 3TC suites + three rewind suites + cipl_no_rewind
                                                # 9 failed, 218 passed
```

The 9 are the known pre-existing `test_cipl_no_rewind.py` environmental
failures, unchanged in count and identity.

Each fix was reverted to check its tests bite: without the row guards the pick
and the Continue button are both accepted on an ended match; without the
`_write_result` guard the forfeit's margin and end reason are overwritten;
without `two_sided_only` Rewind reports a rival from a 3TC row. The forfeit test
needed strengthening first — on a mid-match state the writer never sets
`margin_type`, so the original assertion passed either way (the same vacuous
shape CodeRabbit caught in the RNG test); it now plays the match out under
`_db_failing` and checks `end_reason` too.

### Pending

Unchanged from the previous entry: the `/3tc` slash-menu slot and the PR title
are the repo owner's calls, and the mode has never run against live Telegram.

### Exact next implementation step

None outstanding. Both review rounds are closed.

---

## 2026-12-20 — 3TC: CodeRabbit fixes 7-10 of 10 (all ten closed)

Branch `claude/adoring-mccarthy-c2uuk6`, PR #662. **All ten CodeRabbit findings
are now fixed and guarded**, on top of the eight from Codex. Every one was
verified real against the code before being changed, and every fix was confirmed
to fail its new tests when reverted.

### Completed

**Two more two-player history views read a 3TC row as a duel.** The earlier
round fixed `/h2h` and the rivalry history; `handlers/profile._format_results`
(the `/myprofile` results page) and `services.miniapp_clubhouse.matches` (the
Mini App clubhouse) select the same way and derive the opponent as "whichever of
user1/user2 is not me". A 3TC game therefore showed p1 a result *against p2* —
and since the winner can be p3, a loss to someone who did not win it — while p3,
in neither column, never saw the match at all.

- `two_sided_only(Match)` added to both queries, with the reason in the code.

**"0 runs clear of Bravo".** `compute_standings` ranks on (most runs, fewest
wickets, fewest balls), so two of the three orderings are decided *below* the run
total — where the margin is 0 and the sentence explains nothing.

- The result line now names the tiebreak: "level with Bravo on 80, ahead on
  wickets lost (2 to 4)", or "…ahead on balls used (30 to 36)". A win on runs
  and the genuine tie (identical runs, wickets and balls) read as before.

**One of my own tests was vacuous.** `RngIsolationTests::
test_two_matches_interleaved_do_not_disturb_each_other` compared
`o.get("runs")` over-by-over, but `simulate_over`'s summary names that key
`over_runs` — so it collected `[None, None, None, None]` on both sides and the
score comparison was silently disabled. The scorecards it built were never
compared either.

- Reads `o["over_runs"]` (subscript, so a renamed key fails loudly instead of
  quietly), compares the team lines as well, and asserts the totals were
  actually collected.

### Modified files

- `handlers/profile.py` — `two_sided_only` on the results query.
- `services/miniapp_clubhouse.py` — `two_sided_only` on the clubhouse query.
- `services/threetc_match.py` — the tiebreak wording in `_complete_match`.
- `tests/test_threetc_engine.py` — the interleaving test fixed and strengthened;
  new `ResultWordingTests` (5).
- `tests/test_threetc_unranked_isolation.py` — `handlers.profile` and
  `services.miniapp_clubhouse` added to the module swap; new
  `RecentResultsTests` (3).

### Test results

All commands under `. .venv/bin/activate`, with
`python -m pytest --asyncio-mode=auto -q -p no:cacheprovider`:

| Suites | Result |
|---|---|
| the five 3TC suites + side-generic + guide + matchhelp + bot_menu | **3 failed, 199 passed** |
| `button_access`, `tournament_only_{guard,command,launch}`, `miniapp_clubhouse`, `profile_tabs_messages`, `impact_button_ownership` | **128 passed** |
| protected CIPL baseline (`cipl_approach`, `match_state_cache`, `cipl_duplicate_picker`, `cipl_no_rewind`, `realism_approaches`) | **9 failed, 201 passed** |
| broad sweep (`match_controls`, `match_completion_logic`, `ranked_rivalry_predictions`, `cipl_drama`, `event_studio`, `challenge_league_commands`, `tournament_injuries`, `letsplay_stuck_chat`, `database_startup`, `night_outage_fixes`, `bot_startup`) | **5 failed, 354 passed** |

Every failure above is **pre-existing**, unchanged in count and identity from the
baselines taken for this branch:

- the 9 `test_cipl_no_rewind.py` environmental failures (baseline re-run on
  `origin/main` in a throwaway `git worktree`: 9 failed, 201 passed, identical);
- `test_event_studio::test_tied_odi_and_t20_use_competition_points`,
  `test_challenge_league_commands::CiplXiHybridTests::test_picker_blocks_tick_the_rules_the_text_ticks`,
  `test_tournament_injuries::ImpactBenchTests::test_resume_restores_the_bench_before_rendering_the_impact_button`,
  `test_night_outage_fixes::MigrationRoundTripTests::test_warm_start_issues_no_add_column_statements`
  and `::TelegramIdWidthTests::test_every_telegram_id_column_is_bigint`
  (all five verified pre-existing with `git stash` on this tree);
- the 3 menu failures (`test_every_scope_fits_telegrams_limit`,
  `test_every_registered_command_is_published_somewhere`,
  `test_matchhelp::MenuRegistrationTests::test_neither_menu_overflows`), which
  are **byte-for-byte main's**: both player menus are one command over
  Telegram's ceiling on `main` itself.

### Pending

- Reply on the ten PR threads and resolve them.
- **For the repo owner:** `/3tc` still has no slash-menu slot (both menus are
  already one over the ceiling). Name an entry in `BOT_MENU_COMMANDS` to retire
  and it can be swapped in.
- PR #662 is still titled "3TC stage 1: engine core…" and its description is
  stage-1 scoped, though the branch now carries the whole mode. Say the word and
  I will retitle and rewrite it.
- The mode has still **never run against live Telegram** — there is no bot token
  in this environment. Everything is verified by the suites and a headless
  end-to-end driver. Whether Telegram delivers `/3tc` as a `bot_command` entity
  (a digit-leading name) is also unverified; `/threetc` is registered as an alias
  either way.

### Exact next implementation step

Nothing is outstanding in the code. If the live test shows `/3tc` is not
delivered as a command, drop it from the `CommandHandler` list and lead with
`/threetc` in the docs.

---

## 2026-12-20 — 3TC: CodeRabbit fixes 4-6 of 10 (launch save, cleanup, races)

Branch `claude/adoring-mccarthy-c2uuk6`, PR #662. Three more of the ten, all
verified real first and all confirmed to fail their new tests when reverted.

### Completed

**The opening state save was allowed to fail.** `begin_threetc_match` saved with
`force=True`, which permits the insert but *tolerates* a failed write: `cp._ss`
schedules a retry and returns, so three captains would be shown a bowler picker
for a match whose state never reached the database — and the next save would
come back `SAVE_GONE` and drop the in-memory copy with it. `initial=True` is the
flag that demands the write succeed (that is what /cipl's own launch passes).

- `initial=True`, inside `get_match_lock(match_id)` as /cipl does, so recovery
  jobs and captain callbacks cannot see the match before its first picker is up.
- New `_abandon_unstarted(mid)`: `_build_match` has already committed the row,
  so a failed save has to release it. Left `playing` it would block all three
  captains out of every other match, and `_launch_blocker` would refuse the
  retry `tc_start_callback` offers. Best effort by design — the caller is
  already handling a failure and must not have its message replaced by a
  traceback.

**A settled row could still leave its live state behind.** `cp._gs` reconciles
against `MatchState`, not `Match.status`, so a state that outlives a completed
row is a match every handler still believes is live. If the abandonment reply
(or the result card) raised *after* a successful write, `cleanup_state` was
skipped.

- `_finish`, `threetc_end_handler` and `/3tcresume`'s completed branch now post
  their card inside `try:` with `cleanup_state` in `finally` — and only on the
  path where the write **succeeded**. A failed write still keeps the state, as
  `WriteFailureTests` requires.
- `/3tcend` from elsewhere now also announces in the match's own chat: ended
  from a DM, a reply alone left the other two captains watching a finished game.

**`/endmatch` lost the match id on the way to the 3TC handler.** `/endmatch`
resolves the match by *user*, so in a DM it holds the group's match — but
`threetc_end_handler` started by re-resolving from the chat it was called in and
answered "No 3-Team Cricket match is running here".

- `threetc_end_handler(update, context, mid=None)`; `handlers/match.py` passes
  the id it already resolved. The captain check (`side_for_user`) is unchanged
  and still the thing that authorises the end.

**Two taps, two turns.** Telegram delivers a double tap as two updates and PTB
runs them concurrently, so any mutation that decides *whose turn it is* must
land before the handler's first await.

- `tc_team_callback` wrote the franchise, awaited `query.answer`, and only then
  advanced the turn — so a second tap still read the turn as that captain's: it
  could overwrite the franchise just picked, and each tap advanced the turn
  once, skipping the next captain entirely. The write and the advance are now
  one synchronous step before any await.
- `tc_start_callback` left the phase at `READY` across two awaits (the answer and
  the threaded availability check) and set `PHASE_DONE` only afterwards, so two
  Start taps could both pass and launch two matches for the same three captains.
  It now claims the draft (`PHASE_DONE`) immediately and hands it back to
  `READY` on every path that does not launch.

### Modified files

- `handlers/threetc_play.py` — `initial=True` under the match lock,
  `_abandon_unstarted`, `finally` cleanup in all three terminal paths, the
  `mid=` parameter, the match-chat announcement.
- `handlers/threetc.py` — mutation-before-await in `tc_team_callback` and
  `tc_start_callback`.
- `handlers/match.py` — passes the resolved `mid` to `threetc_end_handler`.
- `tests/test_threetc_play.py` — `_Bot` records the chat of each send; new
  `LaunchSaveTests` (1) and `TerminalCleanupTests` (3).
- `tests/test_threetc_lobby.py` — `_both` (concurrent handlers on one loop),
  `_slow_query` (an `answer` that actually yields), new `DoubleTapTests` (3).

### Test results

```
. .venv/bin/activate
python -m pytest --asyncio-mode=auto -q -p no:cacheprovider \
  tests/test_threetc_play.py        # 43 passed (was 39)
python -m pytest --asyncio-mode=auto -q -p no:cacheprovider \
  tests/test_threetc_lobby.py       # 44 passed (was 41)
```

Reverted each fix in turn: `LaunchSaveTests` and
`TerminalCleanupTests::test_a_failed_reply_still_clears_an_abandoned_match` fail
with `force=True` / the cleanup outside `finally`; both `DoubleTapTests` races
fail with the old mutation order (one tap launched twice, one skipped a
captain). `AsyncMock` does not suspend, which is why `_slow_query` exists — with
a plain `AsyncMock` the race cannot be reproduced in a test at all.

### Pending

Four CodeRabbit findings remain: the two other two-player history views
(`handlers/profile.py`, `services/miniapp_clubhouse.py` — already fixed in the
working tree, tests pending), the "0 runs clear" wording on a win decided by
wickets or balls (fixed, tests pending), and the weak interleaving test (fixed).

### Exact next implementation step

Add the tests for those three, then run the protected CIPL baseline and the
broad sweep again before replying on the ten threads.

---

## 2026-12-20 — 3TC: CodeRabbit review on PR #662, fixes 1-3 of 10 (access + menu)

Branch `claude/adoring-mccarthy-c2uuk6`, PR #662. CodeRabbit raised **10 new
findings** after the Codex round. All ten were read and verified against the
code before anything was changed; **all ten are real**. This entry covers the
first three — the ones that affect who can press a button at all. The remaining
seven (state/row integrity, the two lobby races, the other two-player history
views, the tie wording, and a weak test of my own) are in the next entry.

### Completed

**P0 — every 3TC button was owner-locked to the host.** `services/button_access.py`
patches the Bot send methods so any keyboard sent while handling an update is
registered to that update's user, and `button_access_guard` raises
`ApplicationHandlerStop` for anyone else — *before* the handler runs. Neither
`tc_` nor `tcp_` was in `SHARED_CALLBACK_PREFIXES`, so the lobby card posted by
the host's `/3tc` answered the second and third captains' **Join** with "this
button is not for you". The mode was unplayable in a real chat and no test saw
it, because every existing 3TC test calls the handlers and the keyboard
factories directly, which is downstream of the middleware.

- `"tc_"` and `"tcp_"` added to `SHARED_CALLBACK_PREFIXES`, with the reasoning
  written out as the neighbouring entries do. Safe because both handler modules
  authorise every press themselves (`handlers/threetc.py` against the draft's
  turn and the pressing captain's telegram id; `handlers/threetc_play.py`
  against the side the presser captains and the action the match is waiting on)
  — the stronger, restart-proof check, exactly as for `cl_`/`cdj_`.
- Checked for prefix collisions: every `tc_*` callback in the bot is 3TC's, and
  `tcfrm_`/`tcancel_` (the /trade buttons) do not start with `tc_`.

**A tournament-only account could run /3tc.** `services/tournament_only_guard.py`
returns early for any command outside `START_COMMANDS | CONTINUE_COMMANDS`, and
the 3TC commands were in neither, so a restricted account could open a casual
unranked match the guard exists to prevent.

- `3tc threetc` → `START_COMMANDS`; `3tcresume r3tc` → `CONTINUE_COMMANDS`.
  (`3tcend`/`end3tc` stay out deliberately: ending is always permitted, which is
  why `/endmatch` and the `endmatch_` callbacks are exempt too.)
- `tc_`/`tcp_` → `GAME_CALLBACK_PREFIXES`, with a `_callback_action` branch that
  resolves `tc_<verb>_<draft id>` to the draft record in `bot_data` and
  `tcp_<action>_<match id>_<value>` to the match id. Without the branch the
  prefixes would fall through to a bare `Action()` and deny the captains their
  own match.
- `_participants` now reads `user3_id` and the `p1`/`p2`/`p3` captain dicts, and
  the `Match` lookup includes `match.user3_id`. Without these the third captain
  is not recognised as being in their own match.

**The /3tc menu entry cost two existing commands their slot.** Both player menus
were **already one command over** Telegram's 100-per-scope ceiling on `main`
(private 101, group 101), and `bot._clamped` drops the tail rather than letting
`setMyCommands` reject the whole call. Adding `("3tc", …)` took both to 102, so
the clamp dropped `/fantasystats` (private) and `/cartel` (group) as well as the
entries already falling off.

- The entry is **removed** from `BOT_MENU_COMMANDS`, following the rule written
  twice in that file for `/dtrade` and `/pitchstats`: "give it a menu slot by
  retiring another entry from this list, not by growing it". Which entry to
  retire is a product call, so it is left to the repo owner — see *Pending*.
- `3tc threetc 3tcresume r3tc 3tcend end3tc` added to
  `UNPUBLISHED_ON_PURPOSE` in `tests/test_bot_menu_commands.py` with the reason.
- `/matchhelp`'s "Choose a mode" page now lists `/3tc`, so the mode is
  advertised where a player looks for it even without a slash-menu slot.

### Modified files

- `services/button_access.py` — `tc_`, `tcp_` in `SHARED_CALLBACK_PREFIXES`.
- `services/tournament_only_guard.py` — command classification, the
  `tc_`/`tcp_` callback branch, `user3_id` and `p1`/`p2`/`p3` participants.
- `bot.py` — the `("3tc", …)` menu entry removed, with the reason in its place.
- `handlers/matchhelp.py` — `/3tc` on the modes page.
- `tests/test_bot_menu_commands.py` — the six command names allowlisted.
- `tests/test_threetc_registration.py` — new `MiddlewareAccessTests` (7 tests)
  covering the middleware the other suites cannot see; the old
  `test_3tc_is_in_the_command_description_list` replaced by
  `test_3tc_is_left_out_of_the_published_slash_menu_on_purpose` and
  `test_3tc_is_advertised_where_the_modes_are_listed`.

### Test results

```
. .venv/bin/activate
python -m pytest --asyncio-mode=auto -q -p no:cacheprovider \
  tests/test_threetc_registration.py            # 21 passed
python -m pytest --asyncio-mode=auto -q -p no:cacheprovider \
  tests/test_threetc_play.py tests/test_threetc_lobby.py \
  tests/test_threetc_engine.py tests/test_threetc_registration.py \
  tests/test_threetc_unranked_isolation.py      # 132 passed
```

Reverted each fix in turn: 6 of the 7 new `MiddlewareAccessTests` fail without
them (the seventh asserts the menu decision, which is not a code path).

**Menu suites are back to main's exact baseline**, verified in a throwaway
`git worktree` on `origin/main`:

| | `origin/main` | this branch |
|---|---|---|
| private menu | 101, drops `fantasyguide` | 101, drops `fantasyguide` |
| group menu | 101, drops `fantasy` | 101, drops `fantasy` |
| `test_bot_menu_commands` | 2 failed, 14 passed | 2 failed, 14 passed |
| `test_matchhelp` | 1 failed, 21 passed | 1 failed, 30 passed |

Those three failures are **pre-existing** (`test_every_scope_fits_telegrams_limit`,
`test_every_registered_command_is_published_somewhere`,
`test_matchhelp::MenuRegistrationTests::test_neither_menu_overflows`) and the
unpublished-command list they report is byte-for-byte main's 25 admin commands.

### Pending

- The other seven CodeRabbit findings (next entry).
- **For the repo owner:** `/3tc` has no slash-menu slot. Both menus are one over
  the ceiling already; to give it one, name an entry in `BOT_MENU_COMMANDS` to
  retire and it can be swapped in.

### Exact next implementation step

`handlers/threetc_play.begin_threetc_match` saves the opening state with
`force=True`, which tolerates a failed write; it must use `initial=True` and
release the already-committed `Match` row when that raises.

---

## 2026-12-20 — 3TC: Codex review on PR #662, fixes 5-8 of 8 (all closed)

Branch `claude/adoring-mccarthy-c2uuk6`, PR #662. **All eight Codex findings are
now fixed and guarded.** Each verified real against the code first; each fix
confirmed to fail its new tests when reverted.

### Completed

**A failed outcome write stranded the match.** `_write_result` logged its
exception and returned nothing while `_finish` cleared the state regardless, so
a transient failure left the row `playing` with nothing behind it: the
active-match guards kept all three captains out of every other match, and
neither `/3tcresume` nor `/3tcend` could reach this one to close it.

- `_write_result` and `_write_forfeit` now return whether the row is settled. A
  row that has gone missing counts as settled — there is nothing left to write,
  and holding the state would block the captains for nobody.
- `_finish` keeps the state on a failure and says so, naming `/3tcresume`.
- `/3tcresume` is the retry: on a completed state whose row never landed it
  writes again, and clears the state only once that lands.
- `threetc_end_handler` **writes before it marks**. Marking the state completed
  first was the trap that made the forfeit path unrecoverable — the row says
  "playing" and blocks everyone while the state says the match is over and every
  handler bows out. Failing now changes nothing, so the captain just runs
  `/3tcend` again.

**`/3tc @ana @bo` could never open a lobby.** The mentions went into
`_parse_args`, which read `@ana` as a league key and rejected `@bo` with "Name
one league" — and adding a real league argument failed the same way. The
reservation loop also handled only `text_mention` (someone with no username),
not the ordinary `@username`, which Telegram delivers as plain text.
`_split_mention_args` now separates them before parsing, and
`_resolve_mentions` looks each username up case-insensitively, dropping the host
(they already hold p1). An unknown username is reported rather than swallowed,
with the lobby opened unreserved.

**Start Match did not recheck availability.** Picking three XIs takes as long as
three people take, and nothing is reserved meanwhile — the busy guards read the
`matches` table and a `tc_draft_*` is not in it. A captain who joined a /cipl
game during setup was handed a second active match, each blocking the other's
commands. `_launch_blocker(draft)` now re-runs the chat guard and all three
captain guards on a worker thread immediately before the row is created, names
who is busy, and leaves the draft at the ready step so Start can be tapped again.

### Test results

`. .venv/bin/activate` then
`python -m pytest --asyncio-mode=auto -q -p no:cacheprovider`:

- All seven 3TC/challenge/guide suites together → **142 passed**.
  `tests/test_threetc_play.py` 39, `tests/test_threetc_lobby.py` 41,
  `tests/test_threetc_engine.py` 25, `tests/test_threetc_registration.py` 14,
  `tests/test_threetc_unranked_isolation.py` 6.
- Each new group confirmed to fail with its fix reverted: 3 `WriteFailureTests`,
  5 mention tests, 3 `LaunchGuardTests`.
- Protected CIPL baseline → **9 failed, 201 passed** — byte-identical to plain
  `origin/main` for the same five suites (checked in a throwaway worktree
  earlier today); all nine are the environmental `test_cipl_no_rewind` failures.
- Broad sweep (`match_controls`, `match_completion_logic`,
  `ranked_rivalry_predictions`, `cipl_drama`, `event_studio`,
  `challenge_league_commands`, `tournament_injuries`, `letsplay_stuck_chat`,
  `database_startup`, `night_outage_fixes`, `bot_startup`) → **5 failed, 354
  passed**. All five were re-verified pre-existing by `git stash` on this tree:
  `event_studio::test_tied_odi_and_t20_use_competition_points`,
  `challenge_league_commands::CiplXiHybridTests::test_picker_blocks_tick_the_rules_the_text_ticks`,
  `tournament_injuries::ImpactBenchTests::test_resume_restores_the_bench_before_rendering_the_impact_button`,
  and the two `night_outage_fixes` ones.

### Pending

Nothing outstanding on the review. Still unexercised against live Telegram:
there is no bot token in this environment, so whether Telegram delivers `/3tc`
as a `bot_command` entity (the name leads with a digit) remains unverified —
`/threetc`, `/r3tc` and `/end3tc` are registered as aliases either way.

---

## 2026-12-20 — 3TC: Codex review on PR #662, fixes 3-4 of 8

Branch `claude/adoring-mccarthy-c2uuk6`, PR #662. **Four of eight done**; four
remain (see Pending).

### Completed

**The two bowling captains shared one approach-repeat penalty.**
`cipl_match.approach_context` prices a repeated bowling approach through
`bowl_repeat`/`last_bowl_approach`, which live on the view — and in 3TC the two
bowling captains take turns owning the view. `_snapshot_bowling_team` /
`_load_bowling_team` carried figures, bench and spell state but not those two,
so one captain's pick reset the other's run and a captain inherited repetitions
they never chose. Both fields are now pooled (`_fresh_bowl_pool` seeds them, the
loader `.get`s them so a state saved by the previous build still loads).

Traced live before and after: with each captain sticking to their own approach,
captain 1 now sees runs 0 → 1 → 2 and captain 2 sees 0 → 1, each shown only
their own last pick. Guarded by `BowlingPoolTests` in
`tests/test_threetc_engine.py`, confirmed to fail with the pooling stripped.

**3TC rows were being read as two-player history.** `handlers/h2h.py` (~L97)
and `services/rivalry_service.py::_history` select completed matches by
`user1_id`/`user2_id` with no match-type filter. A 3TC row names three captains,
so `/h2h` counted it as a duel between p1 and p2 — and when p3 won, `winner_id`
is in neither column, so it scored as a tie; rivalry backfilling also counted
them toward its threshold.

Added `services/match_outcome.py::two_sided_only(Match)` (plus
`MULTI_CAPTAIN_TYPES`) and applied it in both queries. **NULL-safe on purpose**:
`match_type` is nullable with no default, so a bare `match_type != 'threetc'` is
NULL for every row written before the column existed — not-true in SQL — which
would have silently dropped the whole back catalogue.

**`/endmatch` charged gems on an unranked 3TC match.** Its DB fallback (which
every 3TC match reaches, since the in-memory scan looks for a top-level
`bat_user_tg` and the 3TC super-state nests its view) found the `playing` row
and ran the ordinary forfeiture: coins plus five gems, and a two-sided result
over a three-sided match. The same query also never found the third captain,
whose id is only in `user3_id`, so p3 was told they had no active match while
one was blocking them. `handlers/match.py::endmatch_handler` now adds
`user3_id` to that lookup and hands a 3TC match to `threetc_end_handler`, which
abandons it with no fine. Checked on the live state first, then the row, so it
holds whether or not the state is in memory.

### Test results

- `tests/test_threetc_engine.py` → **25 passed** (was 23).
- `tests/test_threetc_unranked_isolation.py` (NEW, 6 tests) → **6 passed**; all
  six fail with the filter removed.
- `tests/test_threetc_play.py` → **35 passed** (was 32); the three new
  `GenericEndMatchTests` all fail without the dispatch.
- Six 3TC/challenge suites together → **121 passed**.
- `test_ranked_rivalry_predictions + test_match_controls +
  test_match_completion_logic` → **62 passed**, nothing disturbed by the new
  filter or the `/endmatch` branch.

### Pending — four Codex findings still open

1. `tc_start_callback` does not recheck chat/captain availability before
   creating the row, and the `tc_draft_*` draft is invisible to the existing
   guards, so a captain who joins another game during setup lands in two.
2. `_write_result` swallows its exception while `_finish` cleans up
   unconditionally: a transient failure leaves the row `playing` with no state,
   blocking all three captains beyond the reach of `/3tcresume` and `/3tcend`.
   `_write_forfeit` has the same shape.
3. `/3tc @ana @bo` feeds the mentions to `_parse_args`, which reads `@ana` as a
   league key and rejects `@bo`; the reservation loop also handles only
   `text_mention`, not ordinary `@username` entities.
4. (then) re-run the full guard set and reply on the Codex threads.

---

## 2026-12-20 — 3TC: Codex review on PR #662, fixes 1-2 of 8

Branch `claude/adoring-mccarthy-c2uuk6`, PR #662. Codex left 8 findings (1 P1,
7 P2) on the 3TC work; all 8 were verified real against the code. This entry
covers the first two. **Six remain** — see Pending.

### Completed

**P1 — every 3TC lobby died at squad-source selection.**
`handlers/threetc.py::source_keyboard` emitted `tc_src_{did}_{src}` while
`bot.py` registers `tc_source_callback` on `^tc_source_`, so neither button
reached a handler. Buttons now use the registered prefix.

The deeper problem was the test: `tests/test_threetc_registration.py` routed a
hand-written tuple of sample callback strings, including a
`"tc_source_123456_league"` that the code never emitted, so it passed while the
product was broken. Added `GeneratedKeyboardTests`, which walks every lobby
keyboard factory (`lobby`, `source`, `team`, `xi_stage`, `pitch`, `ready`,
`_postselect_keyboard`, plus a lobby with a free slot), harvests the
`callback_data` those really build, and asserts each is matched by exactly one
registered pattern and parses back through `_parse_cb`. Confirmed to fail (2
tests) on the pre-fix source.

**P2 — seeded simulation reseeded the process-wide RNG.**
`services/threetc_match.py::seeded` used to `random.seed(key)` and restore the
stdlib generator, because two modules drew from it directly rather than through
`engine.match_random`. `play_over` runs in a worker thread, so with two matches
live each could consume the other's stream and either restore could clobber the
other's progress — breaking seed replay and disturbing concurrent two-sided
games.

Traced the actual consumers with a stdlib-RNG spy over a real 3TC over rather
than guessing: `engine/pressure_engine.py` (wicket-cluster rolls, lines
181/207) and `services/sledging.py` (`maybe_sledge`'s `rng=random` default,
reached from `cipl_match` without an explicit rng). Both now
`from engine import match_random as random`. **Behaviour-preserving for every
two-sided mode**: `match_random` falls through to the process-wide `random`
when no RNG is bound, and only 3TC and Event Studio bind one. `seeded()` no
longer touches global state at all, and the spy now reports zero global draws
in a 3TC over.

Guarded by `RngIsolationTests` in `tests/test_threetc_engine.py`: an over must
leave `random.getstate()` untouched; consuming 977 global draws beforehand must
not change the match; and two matches played over-for-over must read exactly as
they do alone (the concurrency case in miniature). Confirmed to fail with the
two module changes reverted.

### Test results

`. .venv/bin/activate` then
`python -m pytest --asyncio-mode=auto -q -p no:cacheprovider`:

- `tests/test_threetc_registration.py` → **14 passed** (was 11).
- `tests/test_threetc_engine.py` → **23 passed** (was 20), six consecutive runs,
  after the determinism test had started failing ~1 run in 3 mid-fix.
- `test_cipl_approach + test_match_state_cache + test_cipl_duplicate_picker +
  test_cipl_no_rewind + test_realism_approaches + test_cipl_drama +
  test_event_studio` → **10 failed, 329 passed**. Nine are the environmental
  `test_cipl_no_rewind` failures; the tenth,
  `test_event_studio::test_tied_odi_and_t20_use_competition_points`, was
  verified pre-existing by `git stash` on this exact tree. So the RNG change
  moved nothing in CIPL, drama or Event Studio.

### Pending — six Codex findings still open

1. `tc_start_callback` does not recheck chat/captain availability before
   creating the row, and the `tc_draft_*` draft is invisible to the existing
   guards, so a captain who joins another game during setup lands in two.
2. `handlers/h2h.py` (~L97) and `services/rivalry_service.py::_history` select
   completed matches by `user1_id`/`user2_id` with no `match_type` filter, so a
   completed 3TC row is read as a p1-vs-p2 head-to-head. Needs a **NULL-safe**
   exclusion: `match_type` is nullable with no default.
3. `handlers/match.py::endmatch_handler`'s DB fallback finds the 3TC `playing`
   row for p1/p2 and runs the ordinary forfeiture (coins + 5 gems) on an
   unranked mode; p3 is not found at all (`user3_id` missing from the query).
4. `_snapshot_bowling_team`/`_load_bowling_team` omit `bowl_repeat` and
   `last_bowl_approach`, so the two bowling captains share one approach-repeat
   penalty.
5. `_write_result` swallows its exception while `_finish` cleans up
   unconditionally: a transient failure leaves the row `playing` with no state,
   blocking all three captains beyond the reach of `/3tcresume` and `/3tcend`.
   `_write_forfeit` has the same shape.
6. `/3tc @ana @bo` feeds the mentions to `_parse_args`, which reads `@ana` as a
   league key and rejects `@bo`; the reservation loop also handles only
   `text_mention`, not ordinary `@username` entities.

---

## 2026-12-20 — 3TC follow-up: closing-over recap, Impact Player, and the slow combined run

Branch `claude/adoring-mccarthy-c2uuk6`. Three late fixes on top of stages 5-7,
plus the test-harness bug that was making combined runs look like a deadlock.

### Completed

- **The innings-closing over had no recap** (`handlers/threetc_play.py`) — see
  the stage 5-7 entry below for the detail. Guarded by
  `test_the_innings_closing_over_still_gets_its_recap`.
- **The over card advertised an Impact Player 3TC does not have** — stripped in
  3TC's own `_post_over_card`. Guarded by
  `test_the_over_card_does_not_offer_an_impact_player`.
- **One event loop per test module** (`tests/test_threetc_play.py`) — replaced
  `asyncio.run()` per tap. `match_state_store` keeps a process-global
  `asyncio.Lock` per match and the play loop takes it on every pick; a lock
  touched from one loop and then awaited from a fresh one waits on a future
  nothing resolves. The real bot runs every handler on one loop, so the tests
  do too.

### Known bugs — fixed here

**A combined run of the 3TC suites took minutes and looked like a deadlock.**
`tests/test_threetc_play.py` + `tests/test_threetc_engine.py` took **68 s** for
28 tests (either order) where each suite alone takes seconds, and the 4-suite
run exceeded a 100 s timeout. It was *not* a deadlock: `PYTHONFAULTHANDLER=1`
plus `kill -ABRT` showed the main thread parked in `selectors.select` under
`run_until_complete` with both executor threads idle — a backoff sleep, not a
stuck future — and instrumenting `_run` with a 20 s `wait_for` let the run
finish in 68 s rather than trip the guard.

Cause: **`services/match_state_store.py` binds `get_session` and `MatchState`
at import time** (lines 39-40). `tests/test_threetc_engine.py` imports
`services.threetc_match` at collection time, which pulls
`services.match_state_store` in **before** the play suite's `setUpModule` swaps
modules — and the swap list did not name it. The store was therefore left
pointed at the pre-swap engine, so every state save in the play suite failed,
`cp._ss` marked the match dirty, and `cipl_play._schedule_cipl_flush` retried
on a 2 → 60 s backoff for the rest of the run (visible as `cipl_flush_1` …
`cipl_flush_8` tasks destroyed while pending).

Fix: `services.match_state_store`, `services.cipl_match`, `services.cipl_picks`
and `services.threetc_match` added to `_MODULE_NAMES` in **both**
`tests/test_threetc_play.py` and `tests/test_threetc_lobby.py`, so the whole
graph is reloaded against the fresh `database`/`models` whatever another suite
imported first — the same reasoning as the `services.rich_message` entry
already there. **Test-only**: the live bot imports each module once and runs
one loop for the process, so it was never affected.

### Test results

`. .venv/bin/activate` then
`python -m pytest --asyncio-mode=auto -q -p no:cacheprovider`:

- `tests/test_threetc_play.py tests/test_threetc_engine.py` → **52 passed in
  3.4 s** (was 68 s).
- All four 3TC suites (`play + lobby + engine + registration`) → **96 passed in
  ~6.3 s**, three consecutive runs identical (was: exceeded a 100 s timeout).
- `tests/test_threetc_lobby.py` alone → **33 passed**.
- `test_cipl_duplicate_picker + the four 3TC suites + test_match_guide +
  test_challenge_side_generic` → **1 failed, 116 passed in 7.3 s** (was 7 m
  39 s). The one failure is the pre-existing
  `test_cipl_duplicate_picker::EditActionMessageTests::test_edit_failure_falls_back_without_duplicate`,
  verified pre-existing earlier in this work with `git stash`.
- Protected CIPL baseline (`test_cipl_approach + test_match_state_cache +
  test_cipl_duplicate_picker + test_cipl_no_rewind + test_realism_approaches`)
  → **10 failed, 195 passed** — unchanged from the baseline taken before any
  3TC work.
- `tests/test_match_guide.py` → **9 passed**, unchanged.

### Merged `main` in (2026-12-20)

`origin/main` had moved on (through PR #660), so it was merged into the branch
to clear a conflict GitHub flagged. **The only conflict was this file** — both
sides had prepended a newest entry — resolved by keeping both streams whole and
contiguous (3TC first, then the Rewind/PR-660 entries), losing nothing.
`BOT_COMMANDS.md`, `bot.py`, `database.py` and `models.py` auto-merged; checked
afterwards that the 3TC wiring survived (`user3_id` in `models.py`,
`database.py`'s `new_match_cols` and both `handlers/match.py` busy guards; the
`tc_quickselect` text handler still alone in PTB group 12) and that every
touched module compiles.

Post-merge tests: the four 3TC suites plus `test_challenge_side_generic` and
`test_match_guide` → **113 passed**. Protected CIPL baseline → **9 failed, 201
passed**, which is *exactly* what plain `origin/main` gives for the same five
suites (verified in a throwaway `git worktree` on `origin/main`): all nine are
`tests/test_cipl_no_rewind.py` environmental failures, so the merge adds none.
`test_database_startup + test_night_outage_fixes + test_bot_startup` → 2
failed, 27 passed, both failures the documented pre-existing ones.

### Pending

Nothing outstanding in the code. **`/3tc` has never run against live Telegram**:
this environment has no bot token, so everything is verified by the four suites
and the headless engine driver. In particular, whether Telegram delivers `/3tc`
as a `bot_command` entity (the name leads with a digit) is **unverified** — a
web search was inconclusive — which is why `/threetc`, `/r3tc` and `/end3tc`
are registered as aliases. The first live check should be plain `/3tc` in a
group, to settle it.

## 2026-12-14 — 3TC stages 5-7: the play loop, the result, wiring and docs

Branch `claude/adoring-mccarthy-c2uuk6`. Finishes the approved full-mode plan:
`/3tc` is now playable end to end.

### Completed

- **`handlers/threetc_play.py` (NEW, ~740 lines)** — the over-by-over loop.
  - `begin_threetc_match(context, draft, message)` writes the `Match` row
    (`user1_id`/`user2_id`/`user3_id`, `match_type=TYPE_THREETC`, the chat and
    the over count), builds the engine state, opens innings 1 and posts the
    announcement, then asks for the first bowler. Squad building runs off the
    event loop in `asyncio.to_thread` and goes through
    `cipl_play.build_xi_from_draft` / `build_bench_from_draft` for league mode
    and the draft's `roster_xi` snapshot for own-squad mode.
  - **Per over**: `threetc_match.set_bowling_team_for_current_over(state)` →
    the captain of the team bowling *this* over picks the bowler
    (`tcp_bowler_`) and the bowling approach (`tcp_bowlapp_`) → the batting
    captain picks the batting approach (`tcp_batapp_`) →
    `threetc_match.play_over(...)` in a worker thread. Every pick goes through
    `services/cipl_picks.py` `validate()` / `apply()` **unchanged** — that is
    what stage 1's action-constant alignment bought.
  - **Actor routing** compares against the engine's own
    `bowling_captain_tg(state)` / `batting_captain_tg(state)`, so the handler
    never has to work out the rotation itself, and a refusal *names whose turn
    it is* (three captains is easy to lose track of).
  - **Renderers reused verbatim** from `cipl_play`: `bowler_prompt`,
    `approach_prompt`, `new_batsman_prompt`, `completed_over_card`,
    `_edit_action_message` (with `extras=False`, so CIPL's management controls —
    whose callbacks 3TC does not register — stay off a 3TC card), `_post_tracked`
    and `_delete_prev_over`. Persistence is `cipl_play`'s `_gs` / `_ss`, giving
    guarded saves, revision protection and dirty-flag recovery for free, under
    `match_state_store.get_match_lock(mid)`.
  - **Innings break**: a card with every team's line, who bats next, and which
    two share the bowling with how many overs each; the next batting captain
    taps *Start innings* (`tcp_next_`).
  - **Result**: a medal-ranked three-team card, the `Match` row completed
    (`winner_id` resolved from the winning captain's Telegram id,
    `margin_type="runs"`, `end_reason=END_COMPLETED`), then
    `cleanup_state`. **No** ranked, rivalry, stats, POTM, quest or reward calls
    — v1 is unranked, which is also what keeps the two-player-only systems out
    of a three-captain match.
  - **`/3tcresume`** re-prompts from the saved `next_action` (CIPL's automatic
    recovery gates on `mode == "cipl_approach"`, so 3TC needs its own), and
    **`/3tcend`** lets any captain abandon (`END_ENDED_BY_USER`,
    `margin_type="forfeit"`).
  - A draft may pin `rng_seed` to replay a reported match exactly; normally the
    engine draws its own.

- **`bot.py`** — `/3tc` + `/threetc`, `/3tcresume` + `/r3tc`, `/3tcend` +
  `/end3tc`; all twelve `tc_*` setup callbacks and the `tcp_*` gameplay ones,
  registered next to the `cipl_*` block; `("3tc", …)` in the command
  description list. The typed eleven-number quick-select is a `MessageHandler`
  in **group 12** (its own, like `challenge_xi_quickselect`'s group 6 — PTB runs
  one handler per group) and filtered to groups, since 3TC is group-only.

- **Docs** — `docs/Match-Types-Guide.md` gains **§9 "3-Team Cricket (3TC)"**
  (topic key `threetc`, with `3tc`, `three-team` and `solidarity` as aliases, so
  `/matchguide 3tc` resolves), a row in the "Which match should I play?" table
  and a contents row. §9-27 are renumbered to §10-28 with **every in-page anchor
  and every `§N` prose cross-reference** moved to match (`§9–11` → `§10–12`,
  Super Over `§15` → `§16`, the tournament `§19` → `§20`), and `/3tc` is added
  to the list of modes that use the over-by-over Approach game.
  `docs/Match-Types-Guide.pdf` was rebuilt with `tools/make_match_guide.py`.
  That needs `pip install reportlab` **and** `apt-get install fonts-dejavu-extra`
  — neither is declared, and without the latter the host has no
  `DejaVuSans-Oblique.ttf`, so the build silently drops the italic face to
  Helvetica-Oblique and the PDF comes out *smaller* than the one it replaces.
  Check the rebuilt file embeds `DejaVuSans-Oblique` before committing it
  (`grep -c BaseFont` / the `/BaseFont` names), because the build does not say.
  `BOT_COMMANDS.md` gains the three commands, a usage-example row and the
  `/threetc` alias row.
  **`tests/test_match_guide.py` needed two updates**, both genuine consequences
  rather than workarounds: the contents table's topic-key column is pinned to
  `` `[a-z]+` ``, so the primary key had to be `threetc` rather than `3tc`; and
  `find("12") == "sim"` became `find("13")`, because Instant Sim moved from §12
  to §13. That suite was **9 passed before and after**.

### 🐛 Fixed while testing

**Every prompt would have said "Player".** The renderers borrowed from
`cipl_play` read their captain mentions from `state["user_names"]` **on the
view**, and the engine rebuilds the view at each innings, so the name table
never reached it. With three captains a nameless prompt is the one thing a 3TC
card cannot afford. Fixed with `_sync_view(state)`, called before every prompt.
Guarded by `test_every_prompt_names_the_captain_it_is_waiting_on`, which was
confirmed to fail when `_sync_view`'s body is removed.

**The innings-closing over had no recap.** When the last over of an innings
ended it, `play_over` archived the view and cleared `state["view"]`, so
`_after_over` went straight to the break card — losing the card for the most
interesting over of the innings. Now read back out of `innings_archive` and
posted. Guarded by `test_the_innings_closing_over_still_gets_its_recap`, which
counts exactly one recap per over bowled and was confirmed to fail (1 != 2)
with the fix removed.

**The over card offered an Impact Player 3TC does not have.** The borrowed
Challenge League card appends "Impact Player still available: …" (and named the
*third* team, which is not even in the over). 3TC has no Impact Player — no
engine support for a third side, and the `cipl_imp*` callbacks are not
registered for this mode — so the lines are stripped in 3TC's own
`_post_over_card`, rather than by marking the swaps "used" on the view, which
would be telling the engine something untrue. Guarded by
`test_the_over_card_does_not_offer_an_impact_player`.

**`pause_on_wicket` was wrong.** The first draft passed
`pause_on_wicket=True` to `play_over`, which stopped mid-over for the batting
captain to choose the incoming batter — and then the next tap was refused
because `next_action` had moved, so the match could wedge. `cipl_play` only
passes it when a human bats against the **AI** (`cipl_picks.human_picks_batsman`
→ `is_bot_match`); a human-vs-human Challenge League over does not stop. 3TC is
three humans, so it must not either: the next player in the batting order walks
in, and since **pick order is the batting order** that is the order the captain
chose. `_after_over` still handles a pause defensively, and `tcp_newbat_` stays
registered, so `/3tcresume` can land on that step. Caught by a flaky
`test_the_two_bowling_teams_alternate…` — it reproduced about 1 run in 4 before
the fix and 0 in 6 after.

### Test results

`. .venv/bin/activate` then
`python -m pytest --asyncio-mode=auto -q -p no:cacheprovider`:

- **`tests/test_threetc_play.py` (NEW, 32 tests)** → **32 passed**, confirmed
  stable over 5 consecutive runs. Drives real callbacks from all three captains:
  the match row carrying three captains, the opening pointer, pick order being
  batting order, `is_threetc_state` vs `is_cipl_state`, the announcement;
  the bowler/bowling-approach belonging to the team bowling *this* over, the
  batting approach to the batting captain, the third captain being idle,
  out-of-sequence and ineligible picks, malformed buttons; one over advancing
  the chain, the alternation invariant across a three-over match, the innings
  break and who may cross it, picks during a break; a **full three-innings match
  to a result** (every team batting once, the standings, the winner, the result
  card, the `Match` row, nothing tappable afterwards); and `/3tcresume` and
  `/3tcend` with their permission checks.
- **`tests/test_threetc_registration.py` (NEW, 11 tests)** → **11 passed**.
  Parses `bot.py` with `ast` (no token or database needed) and checks every
  callback string the two modules actually build matches **exactly one**
  registered pattern, that no `tc_` pattern can swallow a `tcp_` button or vice
  versa, that no other mode's pattern claims a 3TC button, and that the button
  factories and parsers agree with those strings.
- `tests/test_threetc_lobby.py` → **33 passed**; `tests/test_threetc_engine.py`
  → **20 passed**.
- `tests/test_match_guide.py` → **9 passed** (and 9 passed stashed, i.e.
  unchanged).
- Protected CIPL baseline (`test_cipl_approach + test_match_state_cache +
  test_cipl_duplicate_picker + test_cipl_no_rewind + test_realism_approaches`)
  → **10 failed, 195 passed**, unchanged from the recorded baseline.
- Broader sweep (`test_challenge_league_commands + test_challenge_squad +
  test_cipl_launch_recovery + test_match_completion_logic + test_match_controls
  + test_letsplay_stuck_chat + test_tournament_injuries`) → **2 failed, 186
  passed**; both failures are on the pre-existing list recorded in the stage-2
  entry below.
- Cross-suite check (`test_cipl_duplicate_picker + test_threetc_play +
  test_threetc_lobby + test_threetc_engine + test_threetc_registration +
  test_match_guide + test_challenge_side_generic`) → **1 failed, 96 passed**;
  the single failure is the pre-existing
  `test_cipl_duplicate_picker::EditActionMessageTests::test_edit_failure_falls_back_without_duplicate`.

### Known bugs (pre-existing, NOT this session)

- The 10 protected-baseline failures (`test_cipl_no_rewind` hits
  `sqlite3.OperationalError: no such table: matches`; one telegram
  edit-fallback assertion in `test_cipl_duplicate_picker`).
- The 11 failures across the 23 `handlers.challenge` suites, diffed name by
  name against a stashed baseline in the stage-2 entry below.
- `tests/test_match_handover.py` passes 14/14 alone and fails 3 combined — the
  documented `tests/_module_swap.py` pollution.
- `tests/test_night_outage_fixes.py` → 2 failed, 22 passed alone, identical
  stashed.
- **Ordinary `/cipl` and `/letsplay` matches are still not reproducible from
  their seed** (the `engine/pressure_engine.py` stdlib-`random` issue from stage
  1b). 3TC pins both RNG sources itself; fixing it globally would change the
  ball-by-ball results the two-sided modes already produce, so that stays the
  user's call.

### Testing notes for the next session

- Both new suites set **`RICH_TEXT=0`** before `config` is reloaded, and list
  **`services.rich_message`** in `_MODULE_NAMES`: that module holds a *module
  reference* to `config`, so without the reload it keeps the earlier suite's
  value and the handlers take the rich path, which the fake bot cannot serve.
  This was a real cross-suite failure (`test_resume_reprompts_the_pending_pick`
  passed alone and failed combined) — not a flake.
- The fake bot sets `defaults = None`, because PTB reads `bot.defaults` when
  parsing a `Message` and a catch-all `__getattr__` would hand it a function.
- `tests/test_threetc_play.py` pins `rng_seed` in its draft so a full-match
  drive scores the same every run.
- A finished match clears its saved state, so `cp._gs` returns None afterwards;
  the test driver keeps the last live snapshot (`last_state`) to read the final
  figures.
- `python-telegram-bot` accepts a command name starting with a digit (`3tc`,
  `3tcresume`, `3tcend` all construct a `CommandHandler` and a `BotCommand`
  cleanly), and Telegram's `BotCommand` spec allows digits anywhere. `/threetc`,
  `/r3tc` and `/end3tc` are registered as aliases regardless. This has not been
  confirmed against live Telegram — see "Pending".

### Pending / not done

- **No live `/3tc` run.** There is no bot token in this environment, so the
  mode has never been exercised against real Telegram. In particular, that
  `/3tc` (a command name starting with a digit) is linkified and delivered as a
  `bot_command` entity is **unverified** — it is accepted by PTB and by the
  `BotCommand` spec, and bots like `/8ball` suggest it works, but if the short
  form turns out to be dead in a client, `/threetc` is already registered and
  the docs would need the primary spelling swapped. Everything above is the
  headless suites plus the callback-routing check.
- v1 is deliberately unranked: no career stats, rewards, rivalry, POTM, quests,
  Impact Player, concussion subs, Mini App view, heartbeat recovery or
  spectator/Watch Match card for 3TC.
- `/pause`, `/endmatch` and `/rcl` remain CIPL-only, by design.

### Exact next step

Nothing is half-finished. If the user wants more: the natural follow-ups are a
heartbeat/auto-resume for 3TC (today only the manual `/3tcresume` exists), a
`/3tcbot` practice mode, and deciding whether to make the two-sided modes
reproducible from their seed by routing `engine/pressure_engine.py`'s two
`random.random()` calls through `engine.match_random` — which would change the
ball-by-ball results `/cipl` and `/letsplay` currently produce.

## 2026-12-14 — 3TC stages 3-4: `/3tc` lobby, squad source and XI picker

Branch `claude/adoring-mccarthy-c2uuk6`. Stages 3 and 4 of the approved
full-mode plan. The whole pre-match layer is now in place; nothing plays yet.

### Completed

- **`handlers/threetc.py` (NEW, ~1190 lines)** — the entire 3TC setup flow:
  - **`/3tc [overs] [league]`**, group-only. Arguments parse in any order (a
    bare number is the per-innings over count, anything else a league key).
    Default **6 overs** each (an 18-over match), range 1-20. Guards reuse the
    existing helpers: one 3TC draft per chat, plus `_active_match_in_chat`,
    `_active_cric_match_in_chat` and `_active_match_for_user` (which now counts
    a third captain, from stage 1).
  - **Lobby** — the host is `p1`; the other two slots fill by tapping *Join*.
    Mentioning players with `text_mention` reserves the open slots for them.
    **Join order is pick order is batting order** — there is no toss, exactly as
    the user asked for ("Picking order become the Batting order (like cipl)").
  - **Squad source**, host's choice: `League` franchises or `Own squads`.
    Own-squad mode has no picker — it snapshots each captain's current Playing
    XI through `handlers.lineup._get_ordered_roster` + `validate_xi`, converted
    by `handlers.letsplay._xi_to_engine` so traits ride along as in `/letsplay`,
    and marks all three sides confirmed.
  - **Franchise pick**, turn-based `p1 → p2 → p3`. Teams are encoded by index
    (the 64-byte callback limit), a franchise already taken is filtered out of
    the next captain's keyboard *and* refused if a stale button is tapped, and
    the `ChallengeTeam` id is pinned with `ch._pin_team_identity` exactly as
    `/cipl` does.
  - **Manual eleven-player picker**, reusing `/cipl`'s renderers verbatim via
    the stage-2 side-generic helpers: `ch._challenge_xi_text`,
    `ch._challenge_xi_player_keyboard` (with a `button=` factory emitting `tc_*`
    data), `ch._query_team_players`, `ch._league_xi_config`, and
    `xi_rules.validate_challenge_xi` on confirm. Picking **appends**, so
    selection order is batting order. Typed quick-select ("1 4 5 …", eleven
    numbers) is supported.
  - **Pitch** step (`services.pitch_report.generate_conditions`), then a
    three-team **ready card** naming the batting order, then host-only
    *Start Match*, which hands the draft to `handlers.threetc_play`.
  - Draft expiry (`THREETC_DRAFT_EXPIRE_SECONDS`, default 900s) and *Cancel*,
    which any participating captain may use.

- **`tests/test_threetc_lobby.py` (NEW, 33 tests)** — the full setup flow
  against a real throwaway sqlite database (the
  `tests/test_ciplbot_team_pick.py` pattern) with fake callbacks (the
  `tests/test_cipl_multi_league.py` pattern). Covers: argument parsing;
  private-chat refusal; the host taking `p1`; **join order fixing the batting
  order**; exactly three slots; duplicate joins; mention reservations; a second
  lobby in the same chat; cancel and who may cancel; host-only squad source;
  out-of-turn picks; the `p1→p2→p3` rotation opening the XI stage; a franchise
  being usable once; the pinned team id; per-side squad loading; a captain not
  being able to touch another's XI; append order; a twelfth pick; a short XI;
  **an illegal eleven refused by the same league rulebook `/cipl` uses**;
  three confirms opening the pitch step; host-only pitch; own-squad mode
  (blocked when a captain is short, skipping the picker, and each captain
  bringing their own ordered eleven); and the ready card.

### Test results

`. .venv/bin/activate` then
`python -m pytest --asyncio-mode=auto -q -p no:cacheprovider`:

- `tests/test_threetc_lobby.py` → **33 passed**.
- `test_ciplbot_team_pick + test_cipl_multi_league + test_cipl_approach +
  test_no_overseas_rule + test_challenge_side_generic + test_threetc_lobby +
  test_threetc_engine` → **204 passed, 0 failed** (no cross-suite pollution
  from the new module swap list, which adds `models_events`).
- Protected CIPL baseline re-run → **10 failed, 195 passed**, unchanged.

### Notes for the next session

- The fixture must pass the league key explicitly (`/3tc 6 tst`): with no
  league argument the handler takes the first configured league, and
  `BUILT_IN_CHALLENGE_LEAGUES` sorts ahead of a database one.
- `_MODULE_NAMES` in the lobby test includes **`models_events`** — the per-user
  busy guard reaches into the Event Studio fixture tables, so they must exist
  on the throwaway database even though 3TC never writes them.
- Fake `from_user` objects need **real strings** for `username` /
  `first_name`: the handlers pass them to `sync_telegram_user`, which writes
  them to the database, and a `MagicMock` fails the sqlite bind.

### Pending

Stages 5-7: `handlers/threetc_play.py` (the over-by-over loop, innings break,
three-team result card, `/3tcresume`, `/3tcend`) plus `tests/test_threetc_play.py`;
then `bot.py` wiring and the docs.

### Exact next step

Write `handlers/threetc_play.py`. Reuse `handlers.cipl_play`'s `_gs` / `_ss`
for guarded persistence and its `bowler_prompt` / `approach_prompt` /
`new_batsman_prompt` / `completed_over_card` renderers with **`tcp_*`** callback
data (deliberately not `tc_*`, so the lobby's prefixes cannot collide).
Per over: `threetc_match.set_bowling_team_for_current_over(state)` →
bowler + bowling approach from the current *bowling* captain → batting approach
from the batting captain → `threetc_match.play_over(...)` in
`asyncio.to_thread`. Validate every pick through `services/cipl_picks.py`
against the view's `bat_user_tg` / `bowl_user_tg`. On completion write the
`Match` row (`winner_id`, `status="completed"`, `end_reason=END_COMPLETED`,
`match_type=TYPE_THREETC`, `user3_id`) with **no** ranked / rivalry / stats /
quest calls — v1 is unranked.

## 2026-12-14 — 3TC stage 2: side-generic XI helpers in `handlers/challenge.py`

Branch `claude/adoring-mccarthy-c2uuk6`. Stage 2 of the approved full-mode plan.

### Why

The Challenge League XI picker is *almost* side-generic: its draft keys are
literally `{side}_team`, `{side}_team_id`, `{side}_league_key`. But six call
sites hardcoded `side in ("host", "target")`, so the picker could not be reused
for 3TC's three sides (`p1` / `p2` / `p3`). Rather than fork 600 lines of picker
code, the guards were widened to any truthy side — **behaviour for host/target
is bit-for-bit unchanged**, because for those two the generic read resolves to
exactly the same keys.

### Completed

- **`handlers/challenge.py`** — 7 behaviour-preserving edits:
  - `_side_league_key`: `if side in ("host","target") and draft.get(...)` →
    `if side and draft.get(f"{side}_league_key")`. A `None` side still falls
    through to the draft-wide `league_key`.
  - `_resolve_draft_league`: `if side in ("host","target"):` → `if side:`.
  - `_side_team_id`: dropped the `if side not in ("host","target"): return None`
    early return in favour of `if not side: return None`.
  - **NEW `_side_team_name(draft, side)`** — reads the team NAME a side picked
    by its own draft key. Replaces the three
    `draft.get("host_team") if side == "host" else draft.get("target_team")`
    ternaries in `_resolve_team_id`, `_pin_team_identity` and
    `_query_team_players`.
  - The 8 remaining host/target ternaries inside the `cl_*` XI callbacks
    (~L3947+) were **deliberately left alone**: 3TC drives its own `tc_*`
    callbacks, so widening those would add blast radius for no gain.
  - Everything else that hardcodes host/target is two-team *presentation*
    (`_team_selection_status`, `_challenge_match_ready_text`,
    `_challenge_xi_keyboard`, the toss). 3TC ships its own 3-team renderers and
    does not touch those.

- **`tests/test_challenge_side_generic.py` (NEW, 8 tests)** — the regression
  guard. Asserts host/target resolution is unchanged *and* that `p1/p2/p3`
  resolve: `_side_team_name` per side, `_side_team_id` int coercion plus
  blank/unparseable → `None`, `_side_league_key` per-side key winning over the
  draft-wide one, draft-wide fallback, and a `None` side still answering.

### Test results

All with `. .venv/bin/activate` and
`python -m pytest --asyncio-mode=auto -q -p no:cacheprovider`.

- `tests/test_challenge_side_generic.py` → **8 passed**.
- `test_ciplbot_team_pick + test_cipl_multi_league + test_cipl_approach +
  test_no_overseas_rule + test_challenge_side_generic` → **151 passed, 0 failed**.
- **Full 23-suite sweep of everything importing `handlers.challenge`**, run
  twice to produce a name-by-name diff:
  - stashed baseline (`git stash`, my test excluded) → **11 failed, 551 passed,
    1 skipped**;
  - with the changes restored (plus my 8 new tests) → **11 failed, 559 passed,
    1 skipped**;
  - `diff` of the two sorted `FAILED` lists → **empty**. Every one of the 11 is
    pre-existing, not this session's fault:
    `test_challenge_league_commands::CiplXiHybridTests::test_picker_blocks_tick_the_rules_the_text_ticks`,
    `test_event_studio::test_tied_odi_and_t20_use_competition_points`,
    `test_live_event_gameplay_registration::test_official_over_card_matches_ordinary_cipl_and_survives_innings_and_restart`,
    `test_rcpl_multiplayer_flow` (3), `test_t20_championship` (4),
    `test_tournament_injuries::ImpactBenchTests::test_resume_restores_the_bench_before_rendering_the_impact_button`.
- Protected CIPL baseline unchanged at **10 failed, 195 passed**
  (`test_cipl_approach + test_match_state_cache + test_cipl_duplicate_picker +
  test_cipl_no_rewind + test_realism_approaches`).

### Known bugs (pre-existing, NOT this session)

- The 11 above, verified pre-existing by the stashed-baseline diff.
- `tests/test_match_handover.py` passes **14/14 alone** and fails 3 in a combined
  run — the documented `tests/_module_swap.py` cross-suite pollution. Identical
  with changes stashed.
- `tests/test_night_outage_fixes.py` → 2 failed, 22 passed alone
  (`test_warm_start_issues_no_add_column_statements`,
  `test_every_telegram_id_column_is_bigint`); identical when stashed.
- **Ordinary `/cipl` and `/letsplay` matches are still not reproducible from
  their seed** (the `pressure_engine` stdlib-`random` issue from stage 1b). 3TC
  pins both RNG sources itself; fixing it globally would change the ball-by-ball
  results the two-sided modes already produce, so that is left as the user's
  call.

### Pending

Stages 3-7: `handlers/threetc.py` (lobby + squad source + manual XI picker —
**written, 1189 lines, imports cleanly, NOT yet tested or committed**),
`handlers/threetc_play.py` (over-by-over loop, innings break, result,
`/3tcresume`, `/3tcend`), `bot.py` wiring and docs.

### Exact next step

Write `tests/test_threetc_lobby.py` against the already-written
`handlers/threetc.py`: `/3tc` fills exactly three slots (`p1`/`p2`/`p3`) and a
duplicate join is refused; pick order is recorded as the batting order; a
franchise already taken is filtered out of another captain's team keyboard;
league XI validation rejects an illegal 11; own-roster mode reads the captain's
ordered XI through `handlers.lineup._get_ordered_roster`. Then commit stage 3-4
and move to `handlers/threetc_play.py`.

## 2026-12-14 — 3TC stage 1b: engine alignment, determinism FIX, `user3_id`

Branch `claude/adoring-mccarthy-c2uuk6`. Implements stage 1 of the approved
full-mode plan (`/root/.claude/plans/yes-full-iterative-bubble-*.md`).

**Confirmed scope for the full mode** (user decisions): simplified sequential
format · 3 human captains · squads selectable (league *or* own roster) ·
**manual 11-player XI picker** · **pick order = batting order** (like CIPL) ·
**unranked, no career stats in v1** · default 6 overs per innings.

### Completed

- **`services/threetc_match.py` — action constants now REUSE the Challenge
  League pointers** (`A_PICK_CIPL_BOWLER`, `A_PICK_BOWL_APPROACH`,
  `A_PICK_BAT_APPROACH`, `A_PICK_CIPL_NEW_BATSMAN`, `A_COMPLETED` from
  `services/match_state_store.py`) instead of bespoke `PICK_3TC_*` strings.
  This is what lets `services/cipl_picks.py` `validate()` / `apply()` drive a
  3TC over **unchanged** (it dispatches on `next_action`). `A_INNINGS_BREAK`
  stays 3TC's own, because two more innings may follow.
  *Safety:* `mode`, not `next_action`, is the discriminator — every CL entry
  point gates on `cipl_play.is_cipl_state` (`mode == "cipl_approach"`), so a
  3TC row (`mode == "threetc"`) is still skipped by CIPL resume / heartbeat /
  pause. Covered by `PickIntegrationTests`.
- **`team_lines(state)` + `innings_break_card_data(state)`** — one renderer feeds
  both the innings break and the final result; a team mid-innings reports its
  live score, a team yet to bat reports zeros.
- **🐛 FIXED: the engine was NOT reproducible from its seed.** Stage 1 claimed
  determinism and its test passed *by luck* (~40% flake once other suites ran
  first). Root cause: **`engine/pressure_engine.py` (lines ~181 and ~207) calls
  stdlib `random.random()` directly**, not through `engine.match_random`, so
  those wicket-cluster rolls answer only to the process-wide RNG. An identical
  state replayed to a different score purely because of how much entropy the
  process had already consumed. Verified by replaying a byte-identical
  pre-over-5 state (states diffed equal; outcomes 73 vs 62).
  **Fix:** new `threetc_match.seeded(state, label, *parts)` context manager
  pins *both* sources — `match_random.use(SimRng(key))` **and**
  `random.seed(key)` — then **restores the process RNG** (`getstate` /
  `setstate`) so a 3TC over never repositions the stream the rest of the bot
  shares. Used around the innings build and every over, keyed per
  innings/over so a paused over resumes on the same stream.
  *Deliberately scoped to 3TC:* `pressure_engine` is shared with every
  two-sided mode, and re-seeding it globally would change the ball-by-ball
  results those modes already produce. **Known consequence: ordinary
  `/cipl` and `/letsplay` matches remain NOT fully reproducible from their
  seed.** That is pre-existing, not introduced here — flagged for the user as a
  separate decision, since fixing it changes existing match outcomes.
- **`models.py`** — `Match.user3_id` (nullable, no FK: SQLite cannot add a
  REFERENCES column to a populated table). Third captain for 3TC only; NULL on
  every two-sided row.
- **`database.py`** — `"user3_id": "INTEGER"` added to `new_match_cols` in
  `_migrate_add_columns`. `_try_add` skips existing columns, so a warm start
  still issues no DDL.
- **`handlers/match.py`** — both user-based busy guards
  (`_active_match_for_user`, `_active_cric_match_for_user`) now also match
  `Match.user3_id`, so the third captain cannot start a second match.
  Chat-based guards filter on `chat_id` and already covered 3TC.
  **Deliberately NOT touched:** the ~92 other `Match.user1_id` sites (ranked,
  rivalry, h2h, career stats) — v1 3TC is unranked and must stay invisible to
  them.

### Test results

```
. .venv/bin/activate
python -m pytest --asyncio-mode=auto -q -p no:cacheprovider tests/test_threetc_engine.py
  → 20 passed   (was 10; +10 for determinism, picks, card data)
```
- Determinism re-verified **12/12** consecutive pytest runs and across **4
  separate processes** (same seed → identical scores and winner). Confirmed the
  new `DeterminismTests::test_full_match_is_reproducible` genuinely catches the
  bug: it FAILS when the stdlib pinning is removed.
- Protected baseline **unchanged at 10 failed / 195 passed**
  (`test_cipl_approach`, `test_match_state_cache`, `test_cipl_duplicate_picker`,
  `test_cipl_no_rewind`, `test_realism_approaches`).
- Schema/guard suites: `test_night_outage_fixes`, `test_database_startup`,
  `test_ciplbot_team_pick`, `test_cipl_multi_league`, `test_no_overseas_rule`,
  `test_threetc_engine` → **2 failed / 104 passed**; both failures
  (`test_warm_start_issues_no_add_column_statements`,
  `test_every_telegram_id_column_is_bigint`) **verified pre-existing** by
  `git stash` (identical with changes stashed).
- Match-guard suites: `test_match_completion_logic`, `test_match_controls`,
  `test_match_heartbeat`, `test_match_handover`, `test_letsplay_stuck_chat`
  → 3 failed / 52 passed; the 3 are `test_match_handover`'s **documented
  cross-suite pollution** (it passes 14/14 alone) and are **identical with my
  changes stashed**.
- `user3_id` round-trip proven on a fresh SQLite DB: the column is created by
  `init_db`, a 3-captain row persists, and the busy-guard query finds the third
  captain.

### EXACT next step — stage 2

`handlers/challenge.py` side generalization. Six helpers hardcode host/target
and block reuse of the XI picker for sides `p1`/`p2`/`p3`. Replace the
`side in ("host", "target")` guards and the
`draft.get("host_team") if side == "host" else ...` lookups with plain
`draft.get(f"{side}_team")` / `{side}_*` reads — **behaviour-identical for
host/target**, since the keys literally are `host_team` / `target_team`:
`_side_league_key` (~L551), `_resolve_draft_league` (~L566), `_side_team_id`
(~L1327), `_resolve_team_id` (~L1346), `_pin_team_identity` (~L1377/1381),
`_query_team_players` (~L1486). Then add a regression test asserting
host/target resolution is unchanged, and re-run
`tests/test_ciplbot_team_pick.py tests/test_cipl_multi_league.py
tests/test_cipl_approach.py`.

## 2026-12-14 — 3-Team Cricket (3TC): engine core (stage 1)

Branch `claude/adoring-mccarthy-c2uuk6`. New feature: a **3-Team Cricket (3TC)**
mode played in the CIPL over-by-over "approach" style.

**Format decided with the user (simplified sequential):**
- Three teams, three innings. Each team bats ONE innings of `overs` overs (or
  until all out) while the OTHER TWO teams share the bowling.
- The two bowling teams alternate overs within an innings (odd over count → the
  first-named bowling team bowls the extra over).
- Winner = most runs; tiebreak = fewest wickets, then fewest balls faced.
- Players: **3 human captains** (PvP). Squads: **selectable** — league franchise
  teams (like `/cipl`) or players' own rosters (like `/letsplay`).

**Completed this stage (engine core, isolated — no change to existing modes):**
- `services/threetc_match.py` (NEW) — pure, headless, JSON-serialisable
  orchestration over the existing `services.cipl_match` engine:
  - `build_team`, `build_threetc_state` — super-state: 3 teams, bat order,
    per-innings CIPL "view" state, innings archive, result fields.
  - Rotation helpers: `bowl_pair_for`, `bowling_team_for_over`,
    `overs_for_bowling_teams`.
  - Innings lifecycle: `start_innings` builds a CIPL view (batting team = bat
    side, first bowling team = bowl side); `set_bowling_team_for_current_over`
    swaps the bowl side at over boundaries, preserving each bowling team's
    figures / consecutive-over rule via per-team "pools"; `play_over` wraps
    `cipl_match.simulate_over`; `bring_in_batsman` delegates; `_finalize_innings`
    records each team's batting line and advances.
  - Result: `compute_standings`, `_complete_match` (winner + tie handling).
  - Determinism: build and each over run inside `match_random.use(SimRng(...))`
    keyed per innings/over, so a match is reproducible from `rng_seed` (the raw
    `simulate_over` already seeds per-ball outcomes from `state["rng_seed"]`; the
    wraps pin the engine's stray global-fallback draws — innings variance etc.).
- `services/match_outcome.py` — registered `TYPE_THREETC = "threetc"` with label
  "3-Team Cricket" and family "pvp".
- `tests/test_threetc_engine.py` (NEW, 10 tests) — headless full-match sim:
  rotation math, all three teams bat once, winner/standings, tiebreak order,
  bowling alternation invariant, JSON round-trip, seed determinism, bat-order.

**Test results (venv `.venv`, Python 3.13; `pip install "pytest-asyncio<1"`,
`--ignore-installed blinker`):**
- `python -m pytest --asyncio-mode=auto tests/test_threetc_engine.py` → **10
  passed**.
- Baseline suites (unchanged by this work):
  `tests/test_cipl_approach.py test_match_state_cache.py
  test_cipl_duplicate_picker.py test_cipl_no_rewind.py test_realism_approaches.py`
  → **10 failed, 195 passed** BEFORE and AFTER (so with the 3TC suite added:
  10 failed, 205 passed). The 10 failures are **pre-existing** and environmental:
  `test_cipl_no_rewind` ones raise `sqlite3.OperationalError: no such table:
  matches` (the test harness's DB isn't created in this environment); the
  `duplicate_picker` one is a telegram edit-fallback assertion. Verified
  pre-existing against a clean tree before any edit.

**Known bugs / limitations (this stage):**
- Bowler quota in a 3TC innings uses the engine's `ceil(overs/5)` cap computed
  from the full innings length, not each bowling team's half-share. Harmless for
  short innings; revisit if long-form 3TC is wanted.
- Innings are independent (no chase target carried for the 2nd/3rd batting team).
  A "needs N to lead" chase context is a deliberate future enhancement.

**EXACT next step (stage 2 — handlers/lobby, Task #4):** build
`handlers/threetc_play.py`: a 3-player invite/accept lobby, squad selection
(league vs own roster), bat order/toss, then over-by-over prompts that reuse the
CIPL approach keyboards. Turn routing: each over, the BATTING captain picks the
batting approach and the CURRENT bowling captain (from
`threetc_match.bowling_captain_tg`) picks bowler + bowling approach; call
`set_bowling_team_for_current_over` before prompting the bowler, then `play_over`.
Persist the super-state via `services.match_state_store` (it is already
JSON-safe). Register `/3tc` in `bot.py`. Model the lobby/toss/announce flow on
`handlers/cipl_play.py` (`cipl_coin_callback`, `_launch_after_toss`,
`begin_cipl_match`). Study `handlers/cipl_play.py:_prompt_bowler` /
`bowler_prompt` for the keyboards to reuse.

---

## 2026-12-20 — PR #660 review fixes / role allocation and Rewind guard

- Addressed the two CodeRabbit findings on PR #660 (Codex review had none).
- **services/rewind/game.py** (Minor, correctness): `draw().team().take()` was greedy over `pool`, so a card whose category is in both `BAT_CATEGORIES` and `BOWL_CATEGORIES` (All-rounder) could be consumed for the first role and starve the second, failing admission for a catalogue that is actually feasible. Added `FLEX_CATEGORIES = frozenset(BAT_CATEGORIES) & frozenset(BOWL_CATEGORIES)` and made `take` run two passes — specialists first, then the flexible All-rounders. This reserves All-rounders for whichever role lacks specialists and covers both orders (Day 2 bats-then-bowls; regular chapters bowl-then-bat). Behaviour is unchanged when the catalogue has no All-rounders (the existing test catalogue), so prior tests are unaffected.
- **services/tournament_only_guard.py** (Major, security/privacy): every `rw26:g:` tap (join, move, idle cover) fell through to a bare `Action()`, so `_check_action` only checked the tapping user. A restricted host could not block an unrestricted guest's join or moves. Added `Action.rewind_id`; `_callback_action` now parses the game id from `rw26:g:{id}:{rev}:{move}` (no DB on the event loop), and `_check_action` loads `RewindGame` on the worker thread and adds both participants' Telegram ids and internal uids (AI `tg<=0` skipped) to the restriction query. `rw26:invite:`/`rw26:play:` are left as bare `Action()` because they only act on the tapping user's own calendar.
- Tests: tests/test_rewind_game.py adds `test_all_rounders_are_reserved_for_the_role_that_lacks_specialists` and `test_day_two_keeps_a_bowler_when_the_only_bowler_is_an_all_rounder`; tests/test_tournament_only_guard.py adds join/move/allowed cases (imports `models_rewind` so the table registers for `create_all`). All four fail on the pre-fix source and pass after. `python3 -m pytest -q --asyncio-mode=auto -W ignore::DeprecationWarning tests/test_rewind_game.py tests/test_rewind_store.py tests/test_rewind_telegram.py tests/test_tournament_only_guard.py` → 72 passed. A broader run (bot_startup, dm_only, bot_menu, hitfest, hitfest_lifecycle, cipl_approach) → 285 passed, 3 failed, and those 3 are the documented pre-existing failures (`test_turn_timing_constants` 40≠20, `test_every_scope_fits_telegrams_limit`, `test_every_registered_command_is_published_somewhere`). `git diff --check` and `py_compile` clean.
- Env for tests: `pip install -r requirements.txt --ignore-installed blinker` then `pip install "pytest-asyncio<1"`, run with `--asyncio-mode=auto`.
- Next: staging smoke test of the Rewind callback edits, protected note delivery and scheduled updates still pending before any separately approved release.

---

## 2026-12-20 — CMU Rewind 2026 / player and operator guide

- Added docs/CMU_REWIND_2026.md with the calendar, scoring, private capsule, eligibility, partner recovery, archive, schema and runtime switches. Linked from BOT_COMMANDS.md. All implementation steps and targeted tests are complete.
- `git diff 1a99fb1 --check` and `python3 -m compileall -q handlers/rewind.py services/rewind models_rewind.py` succeeded. The failure-name diff of the clean 588-pass baseline and final 626-pass run was empty. Remaining caveats are the three existing test failures, incomplete repository-wide suite and no live Telegram transport test.
- Next review the PR against main, then smoke-test the Telegram presentation in a staging bot before any separately approved release. No merge, production data changes or deployment in this session.

---

## 2026-12-20 — CMU Rewind 2026 / ten-ball chase and race testing

- services/rewind/game.py uses the existing five-ball set format twice on Day 6, so both the simulation's required rate and the visible countdown use exactly ten balls. Also handle cards without a batting rating. handlers/rewind.py avoids rounding a fractional second down to midnight. tests/test_rewind_game.py adds checks for chase pressure, last-ball results and the two-innings aggregate target.
- SQLite setup below. `python3 -m pytest -q --asyncio-mode=auto -W ignore::DeprecationWarning tests/test_rewind*.py --tb=short` passed 38. `python3 -m pytest -q --asyncio-mode=auto --tb=short -W ignore::DeprecationWarning tests/test_cipl_approach.py tests/test_cipl_card_rich.py tests/test_hitfest*.py tests/test_hitsix*.py tests/test_button_access.py tests/test_bot_menu_commands.py tests/test_bot_startup.py tests/test_ranked_rivalry_predictions.py tests/test_tournament_only_guard.py tests/test_dm_only_commands.py tests/test_compact_command_text.py tests/test_rich_message*.py tests/test_telegram_rich_http.py tests/test_rewind*.py` yielded 626 passed and 3 failed. The same command without the new tests in a clean archive of 1a99fb1 yielded 588 passed, same three failures (HitFest timing and two bot-menu assertions). Broad full-suite runs never completed, the initial process stopped at 58% and the comparison stopped during an environment restart.
- Disposable PostgreSQL 16.2 from `python3 -m pip install --target ../pgdeps pgserver`, local scratch harness `bash ../pglocal.sh` (schema created with Base.metadata.create_all, no production access). Unix sockets unavailable, used a password-protected loopback-only process. Six concurrent starts converged on one reservation and six concurrent taps committed once per opening turn. The two-player join race, all ten chapters, private capsule, rival, records and clock queries passed. Local instance shut down.
- Next document operation, verify final branch and open an unmerged PR.

---

## 2026-12-20 — CMU Rewind 2026 / personal graphics and squad checks

- services/rewind/artwork.py uses the existing fonts and Pillow to draw Wrapped, the 10/10 Legacy Edition, and the community tree. handlers/rewind.py and services/rewind/views.py expose them, automatically send Wrapped after the final and keep a text fallback. Added tests in tests/test_rewind_telegram.py.
- Seeded a disposable database with `DATABASE_URL=sqlite:///$PWD/../seeded.db python3 seed_players.py` (1,329 cards). Real catalogue inspection exposed identical opposing XIs. Updated services/rewind/game.py and tests/test_rewind_game.py to draw 22 distinct identities, prefer a keeper and stronger players, and still enforce Day 8's cap. An ad hoc SQLite exercise (`PYTHONPATH=$PWD/../rdeps:$PWD DATABASE_URL=sqlite:///$PWD/../seeded.db python3 ../season_exercise.py`, scratch-only script) completed all ten real-engine chapters, 68 inputs, 10 entries, 10 lights and no Match writes. The committed reproducible equivalent is test_ten_chapters_no_economy_or_standard_results with a fixture catalogue.
- `python3 -m pytest -q --asyncio-mode=auto -W ignore::DeprecationWarning tests/test_rewind*.py --tb=short` passed 35 tests. Inspected sample PNGs for both cards and the tree. Broad related tests are running. Next review score and concurrency edge cases, document operation and open the unmerged PR.

---

## 2026-12-20 — CMU Rewind 2026 / Telegram play and countdown

- handlers/rewind.py, services/rewind/views.py, bot.py and services/command_catalog.py register /rewind, private time-capsule deep link, chat-bound invitations and turn controls, rich scorecards with HTML fallback, progress, records and opt-in countdown edits. services/button_access.py makes only game controls and the new-dashboard action shared. services/tournament_only_guard.py classifies all Rewind play/invite/game mutations as casual gameplay.
- Added tests/test_rewind_telegram.py. Fixed an initial pitch key mismatch found by rendering every screen. `python3 -m pytest -q --asyncio-mode=auto tests/test_rewind*.py tests/test_bot_startup.py tests/test_tournament_only_guard.py tests/test_dm_only_commands.py --tb=short` passed 89 tests with the SQLite setup below. Mock transport only. Full main baseline process was killed at 58%, so it cannot establish a full-suite comparison. An isolated comparison run is still in progress.
- Next implement services/rewind/artwork.py for the Wrapped and Legacy image path (currently falls back to text), verify both renders and event rules, document rollout and run related regressions.

---

## 2026-12-20 — CMU Rewind 2026 / saved matches and records

- Added models_rewind.py and a single registration import in database.py for games, per-captain entries, private notes and opt-in countdowns. services/rewind/store.py handles reservation, day and identity checks, year-specific rivalry, AI fallback, revision checks, private reveal and recovery. services/rewind/records.py derives the daily and all-time boards, tree lights and individual event totals. No official Match, roster, currency or activity writes.
- tests/test_rewind_store.py covers real local SQLite transactions, shared scoring, notes and concurrent writers. Using the local environment below, `python3 -m pytest --asyncio-mode=auto -q tests/test_rewind*.py --tb=short` passed 23 tests. The initial race assertion compared engine tuples to reloaded JSON lists. It now compares the serialized state and proves the stale transaction was rejected. Full main baseline in progress, no additional known blockers.
- Next implement /rewind Telegram cards, registration, midnight clock, personal graphics, guard coverage and docs.

---

## 2026-12-20 — CMU Rewind 2026 / cricket and calendar

Branch `codex/cmu-rewind-2026`, from `1a99fb1`. No production changes.
- Added services/rewind/__init__.py and game.py. IST calendar, ten chapters, real-card snapshots, HitFest V4 shots, CIPL approach play, two innings per side, relay, AI and final chase against saved overs. Added tests/test_rewind_game.py.
- Local setup uses Python 3.12.16 and `python3 -m pip install --target ../rdeps -r requirements.txt "pytest-asyncio<1" "pytest<9"`. For tests `export PYTHONPATH=$PWD/../rdeps DATABASE_URL=sqlite:///$PWD/../check.db; unset ALL_PROXY all_proxy` (the workspace SOCKS proxy otherwise breaks PTB startup).
- Before edits, `python3 -m pytest --asyncio-mode=auto -q tests/test_cipl_approach.py tests/test_hitfest.py tests/test_hitfest_lifecycle.py tests/test_button_access.py tests/test_bot_menu_commands.py tests/test_bot_startup.py tests/test_ranked_rivalry_predictions.py` had 330 passes and three failures on main (HitFest prep timing expects 20 vs 40, private menu has 101 entries, commands missing from menus). Full baseline also started before edits with `DATABASE_URL=sqlite:///$PWD/../baseline.db python3 -m pytest -q --asyncio-mode=auto --continue-on-collection-errors`, proxy still set, in progress.
- `python3 -m pytest --asyncio-mode=auto -q tests/test_rewind_game.py --tb=short` passed 15 tests, including reloading between actions.
- Next add Rewind-only tables and atomic admission/turn handling, private notes and record queries. Then wire Telegram, countdown, Wrapped/Legacy graphics, documentation and regression checks. No known engine blocker.

---

## 2026-12-13 — HitFest 2.0 (topics 46–47): final delivery — phasing, docs, command guide, PR

Branch `ccr-a2dc84c0-w782o7`. Documentation + delivery only; no code change.

- **Phasing report (topic 46)** added to `docs/HITFEST.md` top matter: the five
  phases (core engine/lifecycle 1–13; live presentation 14–24; stats/records
  25–28; progression 29–33; advanced/operational 34–45), all shipped and
  independently reviewable. **Still DISABLED and explicitly named:** Arcade power
  cards (topic 35, `hitfest.power_cards_enabled` default False, force-off in
  Ranked, `modified=1` records quarantined) and the ten experimental modes
  (topic 6, `enabled=False`): last_man_standing, knockout, king_of_the_hill, duo,
  target_crusher, rivalry, six_or_nothing, mega, solo_practice, surprise. Only
  the four built-ins are selectable.
- **`docs/HITFEST.md` rewritten preamble (topic 47)** — replaced the stale
  "preview" header (which still described synthetic players / three wickets / a
  separate control message) with a comprehensive 2.0 overview: design contract,
  phasing, command surface, deployment & configuration, rollback pointer, and
  known limitations/risks. The detailed per-topic sections below are kept as the
  reference (and flagged as superseded where they describe preview behaviour).
- **Separate user-facing command guide (topic 47):** `docs/HITFEST_GUIDE.md`
  (new) — player-facing quick start, formats, per-ball guidance, the full command
  table, spectator actions, the final-screen buttons and "good to know". Verified
  against the code (final keyboard rows and the spectator reaction line match
  `handlers/hitfest.py`).
- **No undocumented env vars (topic 47):** confirmed the ONLY env var HitFest
  reads is `HITFEST_ENABLED` (grep of `handlers/hitfest.py` + `services/hitfest_*`
  + `admin_hitfest.py`); `official_group_id()` reads bot config, not an env var.
  Documented explicitly, with the `allowed()` gate and the `hitfest.*` config
  block (admin-editable; 92+ read-only).
- **Calibration results** cross-linked to `docs/HITFEST_CALIBRATION.md`.
- **PR:** opened from `ccr-a2dc84c0-w782o7` (see the PR body for the full
  implementation summary, files, migrations, commands, calibration, protection
  coverage, test results, deployment, rollback, limitations). **Not merged, not
  deployed** — awaiting approval, per the contract.

**Files:** `docs/HITFEST.md` (preamble rewrite + phasing/deployment/env/rollback/
limitations), `docs/HITFEST_GUIDE.md` (new).

**Status:** Topics 44–47 complete. Nothing is merged or deployed. The only open
decision for the user is whether to merge the PR and enable in production.

---

## 2026-12-13 — HitFest 2.0 (topic 45): comprehensive testing + simulation calibration

Branch `ccr-a2dc84c0-w782o7` (on top of topic 44). No production code changed —
this step adds the calibration harness, a smoke test, the measured report, and
records the full regression run. Shared ball engine still byte-unchanged.

- **Calibration harness (new, `tools/hitfest_calibration.py`).** Pure, large,
  deterministic sims (seed 20260420) driving `services.hitfest_ball.resolve`
  (Arcade preset → shared Super Over V4 engine) — no DB, no probability-code
  change, only measurement. Run: `python -m tools.hitfest_calibration`
  (`--fast` for a quick look). Measures, across pitches × {pace, spin} ×
  {suitable, unsuitable} shots × {92v92, 92v100, 100v92} × {neutral, in-form}:
  boundary/four/six/wicket/dot/extra rates (per delivery and per legal ball),
  average runs, full outcome distribution; over-level (6 legal / 2-wkt cap):
  perfect-over %, two-wkt-collapse %, avg over runs; the 70% conditional
  reference at a 16k final sampling; and a first/last fairness symmetry check.
- **Measured results (recorded in `docs/HITFEST_CALIBRATION.md`).** ACTUAL, from
  the full run — a few highlights (per legal ball unless stated):
  - Suitable attack, favourable deck, ≈equal ratings (n=16000): per-delivery
    **65.5%**, per-legal **66.8%** boundary (conditional ~70% target — reported,
    not forced). Distribution sums to 1.000, six-share 0.37 → **no forced six**.
  - Suitable vs unsuitable shot (Flat): **67.7% → 28.8%** (pace), **69.2% →
    26.6%** (spin); dots ~5% → ~26% — wrong shots carry real risk.
  - Rating swing 92→100: boundary moves ~2 pts (68.2% / 69.0% / 70.2%) — a 92
    beats a 100; ratings matter very little.
  - Over-level: perfect overs ~6–11%, two-wkt collapses ~3–8% — both happen,
    neither scripted; avg over ~20–23.
  - Fairness: two managers on the same prepared ball differ by |Δavg| ≈ 0.10
    runs; per-round rotation unit-tested (Topic 23).
- **Smoke test** added to `tests/test_hitfest_arcade.py`
  (`test_calibration_harness_runs`) so the harness functions can't bitrot
  (tiny n; the full report comes from running the module).

**Test commands & ACTUAL results (this step):**
- `pytest <8 HitFest suites> --asyncio-mode=auto` → **239 passed** (238 + the
  new calibration smoke), 0 failed.
- `pytest tests/test_super_over*.py tests/test_roster_lock.py` → **5 failed /
  144 passed**. The 5 `test_super_over.py`/`test_super_over_latency.py` failures
  are **pre-existing** (same on base `a017604`, verified earlier this session via
  a worktree; the shared Super Over path is byte-unchanged this work), roster_lock
  (match-protection consumer) 26/26 green → **0 new**.
- `pytest tests/test_match_outcome.py tests/test_match_completion_logic.py
  tests/test_bot_match_flow.py tests/test_match_resolver.py` → **80 passed**,
  0 failed — normal CMU match gameplay unaffected.
- `python -m tools.hitfest_calibration` → produced the measured report above.

**Skipped / not run here (honest):** the full `tests/` tree was not run end to
end (it carries documented pre-existing failures + cross-suite pollution via
`tests/_module_swap.py`); a representative CMU-match + Super-Over + match-
protection subset was run instead. No **live** Telegram client / MiniApp / admin
browser is available in this environment, so poll/pin/button/web and live
cross-client visuals are proven by FakeBot/unit/route tests and labelled as such,
not live-client screenshots.

**Unresolved risks:** the 5 pre-existing Super Over failures are unrelated to
HitFest (tournament-result recording / finalization latency) and predate this
work. 70% is a conditional reference, measured ~66–70% on the favourable cell and
lower on bowler-friendly decks (by design). Determined alt-account collusion in
Ranked cannot be fully defeated without identity signals the bot lacks
(documented limitation, Topic 29).

**Files:** `tools/hitfest_calibration.py` (new), `docs/HITFEST_CALIBRATION.md`
(new), `tests/test_hitfest_arcade.py` (+1 smoke).

**Next step:** Topic 46/47 — phasing report (phases 1–5 shipped; advanced modes
not fully tested stay DISABLED and are named), comprehensive `docs/HITFEST.md`
rewrite + a SEPARATE user-facing command guide, document the `HITFEST_ENABLED`
env var (no undocumented env vars), deployment config + rollback, known
limitations/risks, then open the PR (no merge/deploy without approval).

---

## 2026-12-13 — HitFest 2.0 (topic 44): migration & backward compatibility

Branch `ccr-a2dc84c0-w782o7` (on top of topics 40–43). Baseline before this
step: **229 passed** across the eight HitFest suites; after: **238 passed**
(2 new pure + 7 new DB-backed). No change to the shared ball engine
(`hitfest_ball`/`hitfest_arcade`/`probability_engine`/`super_over_boundaries`),
`handlers/match.py` or `hitfest_lock.py` (confirmed byte-unchanged via
`git diff --stat HEAD`), so the ~70% arcade calibration is unaffected. Super
Over consumer glob still **5 failed / 118 passed** (pre-existing, 0 new).

**The migration problem.** HitFest shipped a *preview* before 2.0. The preview
modelled each manager as a single-aggregate batter (no per-batsman `innings`)
and ran a THREE-wicket round; 2.0 uses a three-batsman innings with strike
rotation and a TWO-wicket round. The models are structurally incompatible — a
preview battle cannot be "continued" under the 2.0 engine without
reinterpreting its ruleset, which the contract forbids. The persistent
discriminator is the schema version pinned in `state_json`: **`v` missing or
`v < 2` = LEGACY (preview); `v >= 2` = 2.0** (`create` sets v=2, `engine.start`
sets v=SCHEMA_VERSION=4).

- **Self-documenting ruleset pin (`services/hitfest_engine.py`).** `start()` now
  stamps `state["wicket_limit"] = WICKET_LIMIT`, `state["legal_balls"] =
  LEGAL_BALLS`, `state["ruleset_v"] = SCHEMA_VERSION`, so a 2.0 record carries
  the exact ruleset it ran under. `over_done(state)` honours an explicit
  `state.get("wicket_limit")`/`legal_balls` when present and **keeps the 2.0
  default (2 wickets / 6 balls) unchanged** for a bare/pre-pin state — so
  `tests/test_hitfest.py::test_two_wickets_per_round_and_six_legal_balls`
  (a bare no-`v` state) still asserts 2-wicket behaviour. New constant
  `LEGACY_WICKET_LIMIT = 3` documents the preview round for migration code.
  **Never reinterprets** a three-wicket round as two-wicket: a pinned legacy
  ruleset is read back exactly, and legacy in-flight battles are never driven
  at all (they are cancelled).
- **Migration policy = cancel legacy in-flight battles.** `handlers/hitfest._sweep_one`
  gains a FIRST guard (ahead of the disabled-chat branch): a battle whose status
  is a live-play status (`_LIVE`) and whose `state["v"] < 2` is safely
  `S.save(b,"cancelled",0)` (frees the match slot + schedules pin cleanup) and a
  `cancelled_stale` `HitFestRecoveryEvent` is recorded. Completed legacy records
  are terminal (not in `_LIVE`) and are left untouched. All current battles are
  v≥2, so no existing test battle is affected.
- **`services/hitfest_migration.py` (new).** The same policy as an explicit,
  dry-runnable operation for an operator / the admin dashboard:
  - `is_legacy(state)` — `v < 2` (unparseable → legacy, never driven).
  - `legacy_inflight(chat=None)` — snapshots of v<2 battles still in live play.
  - `cancel_legacy_inflight(chat=None, dry_run=False)` — safe-cancels each with a
    `cancelled_stale` audit row; `dry_run` lists candidates only. Returns
    `{dry_run, candidates, cancelled, failed}`.
  - `import_completed(chat)` — wraps `hitfest_service.backfill` (imports
    trustworthy totals for completed battles; idempotent).
  - `classify(chat=None)` — Classic / Street / experimental(`modified`) / legacy
    (`has_rounds=0`) record counts.
  - `report(chat=None)` — read-only overview (`legacy_inflight` ids + `classify`).
  - It only READS evidence or performs the lifecycle-safe terminal cancel;
    writes no battle state and fabricates nothing.
- **Import trustworthy totals; mark advanced stats unavailable (never estimate).**
  New fact column `has_rounds` (`models_hitfest.HitFestManagerStat`), set in
  `hitfest_stats._manager_row` to `int(bool(rounds))` — 1 for a 2.0 battle (per-
  round/ball evidence present), 0 for a legacy completed record (aggregate totals
  only). `hitfest_stats.SCHEMA` bumped **3 → 4** so `backfill` re-materialises
  existing rows with the new column. A legacy completed record imports its
  trustworthy aggregates (credited runs, sixes/fours/nines, boundaries, wins,
  podiums, best over), while the three ball-evidence metrics (`raw_runs`,
  `strike_rate`, `boundary_pct`, and `average` which reads `raw_runs`) carry a
  new `requires_rounds=True` flag and **exclude `has_rounds = 0` rows** at the
  query layer (`hitfest_service._apply_filters` gains a `requires_rounds` filter;
  `leaderboard` passes it from the metric spec) — so a legacy manager is ranked
  on its real sixes but never on a fabricated raw-runs 0. Missing shots, player
  identities and deliveries are never invented.
- **Existing-DB migration (`database.py`).** HitFest tables are otherwise created
  only by `create_all` (fresh DBs), so a production DB predating these columns
  never got them. `_migrate_add_columns()` now ALTER-adds
  `hitfest_manager_stats.modified` (the Topic-35 column, latent gap) and
  `hitfest_manager_stats.has_rounds` (both additive, safe defaults). The fact
  table is re-materialised from committed evidence regardless.
- **Classic / Street / experimental distinction** already lives in the fact
  table (`mode`, `modified`); `migration.classify` surfaces the split for
  verification, with legacy (`has_rounds=0`) called out separately.

**Rollback (safe).** Legacy completed `state_json` is never modified and the
fact table is DERIVED and rebuildable, so rollback is low-risk: (1) to revert
the code, check out the pre-Topic-44 commit — the extra `has_rounds`/`modified`
columns are harmless to older code (defaulted, additive) and can be left in
place; (2) the fact table can be fully rebuilt from committed battle evidence at
any time by deleting its rows and calling `hitfest_service.backfill(chat)` (or
`migration.import_completed(chat)`), which is idempotent; (3) a battle wrongly
cancelled by the migration leaves an auditable `cancelled_stale`
`HitFestRecoveryEvent` row and its committed `state_json` intact. No destructive
or irreversible step is taken. (Documented in full in `docs/HITFEST.md`.)

**Files:** `services/hitfest_engine.py` (ruleset pin + `over_done` honours it +
`LEGACY_WICKET_LIMIT`), `handlers/hitfest.py` (legacy-cancel sweeper guard),
`services/hitfest_migration.py` (new), `models_hitfest.py` (`has_rounds`),
`database.py` (ALTER `modified`+`has_rounds`), `services/hitfest_stats.py`
(`SCHEMA=4`, `has_rounds` row, `requires_rounds` metrics),
`services/hitfest_service.py` (`requires_rounds` query filter),
`tests/test_hitfest.py` (+2 pure), `tests/test_hitfest_lifecycle.py`
(+`MigrationTests`, 7 DB-backed; isolated on `CHAT - 313`).

**Tests run:** `python -m pytest <8 HitFest suites> --asyncio-mode=auto` →
**238 passed**. `tests/test_super_over*.py` → **5 failed / 118 passed**
(pre-existing baseline, 0 new). Import smoke of `handlers.hitfest`,
`services.hitfest_migration`, `admin` → OK.

**Next step:** Topic 45 — comprehensive testing + simulation calibration
(run the arcade calibration and report ACTUAL measured boundary/four/six/
wicket/dot rates + extras + averages + two-wicket-collapse + 92-vs-100 + first/
last fairness at the final sampling, validating the 70% conditional reference;
do not claim measured results without running). Then Topic 46/47 (phasing
report, docs/HITFEST.md rewrite + separate user command guide, document
`HITFEST_ENABLED`, deployment/rollback, open the PR — no merge/deploy).

---

## 2026-12-13 — HitFest 2.0 (topics 40–43): ownership, persistence, restart/recovery, CMU-bot isolation

Branch `ccr-a2dc84c0-w782o7` (on top of topics 34–38 `a017604`). Baseline before
the batch: **198 passed** across the eight HitFest suites. Hardening/verification
batch — no change to the lifecycle semantics, the shared ball engine, the ~70%
arcade calibration, scoring, rewards or existing records.

- **Topic 42 — Restart & recovery (DONE; committed)** — the one real code change
  of the batch so far.
  - **Verified-downtime grace, deduplicated per incident.** `handlers/hitfest.py`
    gains a module boot marker `_BOOT_AT = int(time.time())` (the incident id for
    this process lifetime) and a pure helper `_downtime_grace(b)`: returns True
    only when the battle's elapsed `deadline` **predates `_BOOT_AT`** (it lapsed
    while the bot was DOWN, not during live play) **and** the state has not already
    been graced this boot — it then stamps `state["recovered_for_boot"] = _BOOT_AT`
    (persistent per-incident dedup; re-granted only on a genuinely new boot).
  - **Wired into `_sweep_one`:**
    - `active` timeout branch: if `_downtime_grace(b)` → `S.save(b,"active",0)`
      (deadline 0 → a fresh FULL shot clock is re-stamped at the next `publish`,
      i.e. only once usable controls are restored) and record a `boot_grace`
      recovery event — **no timeout miss charged**; a returning manager keeps
      control. Otherwise the existing live-play path auto-plays exactly one missed
      ball (resume is always from the last committed delivery; nothing committed is
      replayed).
    - `ready_check`/`prediction`: a window that elapsed entirely during downtime
      gets ONE fresh full window (`now + E.PHASE_SECONDS[st]`) instead of being
      skipped; else it advances as before.
    - **Structural guard:** a new branch routes an `active`/`round_done` battle
      whose committed state fails `E.active_state_ok(state)` to `interrupted`
      (surfaced for admin recovery via the Topic-38 queue) instead of crashing or
      inventing a result — records an `interrupted` event. (`round_done →
      interrupted` added to `ALLOWED` in `hitfest_engine.py`.)
    - `recovery` → `active` (started) records `recovered`; `recovery` →
      `cancelled` (never started) records `cancelled_stale`.
  - `services/hitfest_engine.py`: `active_state_ok(state)` — cheap, tolerant
    structural check (players list, in-range index, non-negative int round, list
    over, `started` set); never raises; v1/v2-legacy tolerant.
  - **Recovery-evidence table (new, isolated):** `models_hitfest.HitFestRecoveryEvent`
    (`id, chat_id, battle_id, kind, detail, revision, created_at`; indexed on
    `battle_id`; `kind` ∈ boot_grace/interrupted/recovered/cancelled_stale/
    auto_timeout). Added to the `models.py` import line. `ActivityLog` (a user
    coins/gems ledger) and `HitFestAdminAction` (admin-initiated ops) were
    unsuitable, so a dedicated append-only table was justified.
  - `services/hitfest_recovery.py` (new): `record(kind, battle, detail="")` /
    `recent(battle_id)`. Best-effort — a DB error is logged and swallowed so
    recording evidence can never block the sweeper; unknown kinds rejected.
  - Tests: `tests/test_hitfest.py` +2 pure (`active_state_ok` guard; `_downtime_grace`
    dedup / live-play / new-boot re-grant); `tests/test_hitfest_lifecycle.py`
    `RecoveryTests` +7 DB (grace restores clock with NO miss; live-play timeout
    auto-plays exactly one ball; grace never replays a committed delivery;
    incomplete active → interrupted; recovery resumes started / cancels unstarted;
    record/recent queryable + unknown kind rejected). Full 8-suite run **207
    passed** (198 + 9). Shared engine/arcade byte-unchanged.
  - **Modified files:** `handlers/hitfest.py` (`_BOOT_AT`, `_downtime_grace`,
    `_sweep_one` grace+guard+events, RECV import), `services/hitfest_engine.py`
    (`active_state_ok`, `round_done→interrupted` in `ALLOWED`),
    `services/hitfest_recovery.py` (new), `models_hitfest.py`
    (`HitFestRecoveryEvent`), `models.py` (import line).

- **Topic 41 — Database & persistence / reservation gate (DONE; committed)**
  - **Audit finding (reuse, no new table).** CMU has no reservation table; global
    one-game protection is the inference-based shared gate
    `handlers.match._active_match_for_user(session, uid, *, include_events=True)`
    — **user-scoped** (so it spans DMs, other groups and every mode) and already
    HitFest-aware (`include_hitfest` defaults to `include_events`; folds in
    `hitfest_lock.busy_shim(active_battle_for_user(...))`). Every Telegram
    match-start gate passes `include_events=True` (match, challenge, vsbot,
    wpmbot, lpmulti/lpbot, cdraft, cipl_play, play_super_over, letsplay, tours,
    botmatch/botvsbot via `_active_match_in_chat`); `saved_match_service.restore`
    already blocks a HitFest-locked captain. So Option 2's "appropriate shared
    reservation service" **already exists** — reused, not duplicated (matches the
    user's "avoid redundant database architecture").
  - **One bypass patched (MiniApp).** `admin.webapp_match_init`
    (`/api/webapp/match/init`) is the only CMU match-start surface outside the
    Telegram command gates. Added a **minimal, fail-open** HitFest guard there:
    only on a genuine first start (`match_webapp_access.get_state(mid) is None`)
    and only against a live HitFest battle
    (`hitfest_lock.active_battle_for_user` — the full `_active_match_for_user`
    gate would match the match being inited, which is itself pre-play), refuse
    with a 409 `hitfest_busy`. No change to match mechanics/standings/records; a
    lookup error never blocks play. (A dual HitFest+CMU state is already prevented
    upstream by the creation gates; this is defence-in-depth on the MiniApp
    surface.)
  - **Recovery evidence**: the dedicated `HitFestRecoveryEvent` table + service
    landed in Topic 42 (append-only; `ActivityLog`/`HitFestAdminAction` were
    unsuitable).
  - Tests (`tests/test_hitfest_lifecycle.py`): existing `MatchProtectionTests`
    already prove reverse/forward/group protection, release-at-results and
    fail-open. New `PersistenceTests` (delivery_seq globally unique + per-manager
    monotonic + counter == high-water; a cosmetic `message_ids` write keeps the
    revision) and `WebappReservationTests` (real Flask test-client calls to
    `/api/webapp/match/init`: a HitFest-locked manager gets 409 `hitfest_busy`; a
    free manager is not blocked by the guard). Full 8-suite run **211 passed**
    (207 + 4); `test_roster_lock` 26 passed.
  - **Modified files:** `admin.py` (webapp_match_init HitFest guard),
    `tests/test_hitfest_lifecycle.py` (+2 test classes), docs.

- **Topic 40 — Callback ownership (DONE; tests-only, committed)**
  - **Audit: no genuine gaps.** `handlers.hitfest.callback` already enforces the
    full authority table against the real `q.from_user.id` (never usernames):
    parse guard → `allowed(chat)` → canonical-message `valid` check (covers wrong
    message id + cross-group `b["chat"] != chat`) → public reads
    (rules/records/replay/vote_format) → owner/admin `close` → active-batter gate
    for shot/`card_`/`double`/`auto` → host-only gate for setup/registration
    config → stale-`revision` gate → deadline gate → per-action eligibility
    (`order`/`ready` resolve the tapper's OWN player; join dedupe/full/busy; start
    host+2). The optimistic revision lock in `save` makes a duplicate/stale tap a
    no-op. `hfr:` screens are owner-locked by tg id (`records_callback`). No code
    change — only `round_done→interrupted` (Topic 42) and the MiniApp guard (Topic
    41) touched prod this batch.
  - Tests (`tests/test_hitfest_lifecycle.py` `OwnershipTests`, 14 new, FakeBot):
    host-only config rejects a non-host / host can configure; only the active
    batter can play (other manager + spectator rejected, exactly one delivery
    committed); batting order is individual (non-participant rejected; a manager
    rotates only their own trio, the other untouched); ready requires
    participation; spectators may use public reads; close requires host **or**
    admin (admin `_AdminBot` allowed); stale revision / invalid message id /
    cross-group / duplicate processing / disabled chat / malformed callback data
    all rejected as PRIVATE alerts with no public message; the `hfr:` records
    screen is owner-locked. Full 8-suite run **225 passed**.

- **Topic 43 — Protect the main CMU bot (DONE; tests-only, committed)**
  - **Audit.** HitFest is isolated behind the `allowed(chat)` feature flag
    (`HITFEST_ENABLED` env + official-group + `community_config_service.is_enabled`);
    `command` and `callback` both refuse when it is off, and `_sweep_one` cancels
    a live battle in a now-disabled chat (frees the global slot). The only
    cross-mode coupling is global match protection via the two **fail-open**
    `handlers/match.py` hooks + `hitfest_lock` (byte-unchanged this batch). The
    shared ball engine / arcade preset / probability engine are **byte-unchanged
    this batch** — `git diff --stat a017604..HEAD` touches none of
    `services/probability_engine.py`, `engine/super_over_boundaries.py`,
    `services/hitfest_arcade.py`, `services/hitfest_ball.py`, `handlers/match.py`,
    `services/hitfest_lock.py`.
  - Tests (`tests/test_hitfest_lifecycle.py` `IsolationTests`, 4 new): command
    refused when disabled (no lobby spawned); sweep cancels a live battle in a
    disabled chat and frees the slot; the match-protection hooks fail open when a
    HitFest read raises; the CMU Super Over boundary reference (60.0) is untouched
    while HitFest's ~70% reference stays isolated to its arcade preset.
  - **Regression / isolation confirmed:** full 8-suite HitFest run **229 passed**
    (0 new vs the 198 baseline). The Super Over shared-consumer glob
    (`tests/test_super_over*.py`) is **5 failed / 118 passed on BOTH this branch
    and the batch base `a017604`** — i.e. the 5 are pre-existing and this batch
    introduces **0 new** failures. `test_roster_lock` 26 passed.

**Batch 40–43 complete.** Commits on `ccr-a2dc84c0-w782o7`: Topic 42 `829edd5`,
Topic 41 `1d04065`, Topic 40 `5acae46`, Topic 43 (this). No PR/merge/deploy.

---

## 2026-12-13 — HitFest 2.0 (topics 34–38): conditions, power cards, highlights/replay, rematch, admin dashboard

Branch `ccr-a2dc84c0-w782o7` (on top of topics 29–33 `9e6f497`). Baseline before
the batch: **134 passed** across the five HitFest suites. Shared CMU engine
(`probability_engine.py`, `engine/super_over_boundaries.py`) and the arcade preset
(`services/hitfest_arcade.py`) stay **byte-unchanged**; `hitfest_ball`/`hitfest_engine`
gain only additive, default-preserving HitFest-local wiring.

- **Topic 34 — Random battle conditions (done)**
  - `services/hitfest_conditions.py` (new, pure): versioned registry
    (`CONDITIONS_VERSION=1`) of the eight conditions (highway, pocket_stadium,
    under_the_lights, pace_assault, spin_attack, yorker_challenge,
    full_toss_festival, nightmare_over). Each declares bounded levers only — a
    `pitch` surface (reuses `PITCH_MODS`), optional `bowler_bias`
    (pace/spin/death), optional pace-`lengths` bias, and a `boundary_reference`
    clamped to `[60,80]`. `RANKED_SAFE` excludes `nightmare_over` +
    `full_toss_festival`. `choose(chosen, *, ranked, seed)`: Ranked = deterministic
    seeded draw from `RANKED_SAFE` (ignores menu picks → controlled); Casual =
    explicit pick else seeded random over all 8. `effects()`/`boundary_reference()`.
  - `services/hitfest_players.py`: `pick_bowlers(n, seed, role_bias=None)` +
    `_bias_pool` — biases *which* 92+ bowlers are picked, never relaxes 92+, tops
    up from the full pool so a bias never blocks allocation.
  - `services/hitfest_engine.py`: `allocate` passes the condition's bowler bias;
    `start()` sets the effective pitch (one source of truth) + applies a bounded,
    deterministic pace-length bias to the shared schedule; `_resolve_v4` passes the
    condition's clamped `boundary_reference` into `hitfest_ball.resolve`.
  - `services/hitfest_ball.py`: `resolve(..., boundary_reference=None)` — additive,
    default = the arcade 70 (standard play byte-identical).
  - `services/hitfest_service.py`: at the `allocation` step, choose + persist the
    condition (`state["condition"]`, `state["cond_v"]`) and set `state["pitch"]`
    before `E.allocate`; guarded by `cond_v` so it is never re-rolled.
  - `handlers/hitfest.py`: condition line on the live card + lobby; Casual
    condition picker (`cond` action cycles 🎲 Random → the 8, owner-locked);
    Ranked shows "controlled".
  - Tests: `tests/test_hitfest_conditions.py` (new, 15 pure) + 3 DB lifecycle
    tests (persist/no-reroll, ranked-safe, 92+ preserved under bias + one shared
    schedule). Full HitFest run **152 passed** (134 + 18). Arcade calibration
    unaffected; shared engine/arcade byte-unchanged.

- **Topic 35 — Arcade power cards (done, disabled by default)**
  - `services/hitfest_powercards.py` (new, pure): six cards (Double Impact, Extra
    Life, Perfect Read, Power Surge, Wild Card, Ice Man), each bounded + one-shot.
    `new_state`/`activate` (equal `ALLOWANCE_DEFAULT=3`, one-shot ledger → no
    duplicate activation)/`apply(cs, oc, round_idx, rng)` applies effects to the
    ALREADY-sampled outcome (never re-samples the engine): Double Impact doubles
    runs capped at 12; Extra Life / Ice Man negate a wicket once (global-armed vs
    this-over); Perfect Read / Wild Card bump a scoring ball within bounds; Power
    Surge may lift a 1/2 to a four. `battle_used_any(state)` flags a modified
    battle.
  - `models_hitfest.HitFestManagerStat`: + `modified` column; `hitfest_stats`
    `SCHEMA=3` sets `modified=int(battle_used_any)` (backfill re-materialises old
    rows → modified=0).
  - **Records quarantine:** `_apply_filters` adds `modified==0` (leaderboards);
    `career()` adds `modified==0` to all five sub-queries; `apply_ranked` returns
    0 for a modified battle (defence in depth — cards are never ranked anyway).
  - `hitfest_engine`: `start()` inits `p["cards"]` when `state["power_cards"]`;
    `_resolve_v4` applies the pending card post-sample and records `card`/`raw_runs`
    on the delivery; `_apply_delivery` stores them. Standard play (flag off) is
    byte-identical.
  - `hitfest_service`: at allocation sets `state["power_cards"] = config
    hitfest.power_cards_enabled (default False) AND not ranked` — never in Ranked.
  - `handlers/hitfest.py`: card row in the active keyboard (active-batter-locked,
    revision-guarded → no double activation); `card_<key>` action arms a card for
    the next ball (does not play it).
  - Tests: `tests/test_hitfest_powercards.py` (13 pure) + 2 DB lifecycle
    (modified battle quarantined from leaderboard/career/RP in a dedicated chat;
    power cards never enabled in ranked even with the config flag on). Full
    HitFest run **167 passed** (152 + 15). Standard resolution byte-identical;
    arcade calibration unaffected; shared engine byte-unchanged.

- **Topic 36 — Highlights & replay (done)**
  - `services/hitfest_highlights.py` (new, pure): `highlights(state)` builds an
    ordered, evidence-gated reel from committed data only — consecutive-six bursts
    (`SIX_BURST_MIN=3`), both-wickets-lost overs (bowler named from the schedule),
    Perfect 36 / six-sixes overs, a decisive final-ball boundary + biggest over
    (via `hitfest_drama.match_awards`), and the champion + victory margin from
    `E.standings` — capped at `MAX_HIGHLIGHTS=8`, ties shown as "Honours shared".
    `replay_balls(state)` returns every committed delivery as ordered display rows
    (round/seq/batter/bowler/shot/variation/length/outcome/runs/raw_runs/source/
    card/conf); `ball_line(row)` renders one compact line. Nothing recomputed.
  - Replay evidence (additive, default-preserving): `hitfest_engine.start()` stamps
    `state["model"] = hitfest_arcade.TACTICAL_MODEL`; `_apply_delivery` stores
    `delivery["conf"]` (striker runs/balls before the ball); `_resolve_v4` passes
    `conf=f'{se["runs"]}/{se["balls"]}'`. Bowler identity recovered from
    `state["schedule"][round]`. Older records read fine (`.get`).
  - `services/hitfest_service.py`: `latest_completed(chat)` — one-row load of the
    chat's most recent completed battle (never a `history()` scan).
  - `handlers/hitfest.py`: `_replay_view(chat, owner_tg, bid, page)` + `hfr:` screen
    `rp` (page 0 = numbered highlights, later pages = ball-by-ball, `_REPLAY_PAGE=10`,
    owner-locked, stateless); the final card's `hf:` `replay` action opens it as a
    fresh owner-locked message (no per-ball flooding); `/hitreplay [id]` command.
    `_replay_text` kept (still used by one test).
  - Tests: `tests/test_hitfest_highlights.py` (new, 12 pure — bursts, Perfect 36,
    champion margin singular/plural, tie, cap, replay ordering/identity,
    **replay never re-simulates** via a `hitfest_ball.resolve` that raises) + 2 DB
    lifecycle (completed battle carries model+conf evidence, highlights end on the
    champion line, `latest_completed` loads it, `_replay_view` renders pages 0/1
    with the engine patched to explode; foreign/missing battle rejected). Full
    HitFest run **181 passed** (167 + 14). Shared engine/arcade byte-unchanged;
    standard resolution byte-identical.

- **Topic 37 — Rematch system (done)**
  - Final keyboard = the confirmed layout (`handlers/hitfest.keyboard`, completed
    branch): `[🔁 Rematch][🗳️ Vote Format]` / `[📊 Records][🎬 Replay]` /
    `[📤 Share][❌ Close]` (+ a Rules row) — every button functional, native inline
    markup, handled before the turn gates so they work on the deadline-0 message.
  - `services/hitfest_polls.py`: `format_vote_spec(battle_id, formats)` — the
    community "which format next?" poll; options map 1:1 to `option_keys` (falls
    back to None below MIN_OPTIONS).
  - `services/hitfest_service.py`: `rematch(old, owner_tg, *, deadline, format_key,
    mode, overs, condition, ranked)` — inserts ONE new battle in `registration`
    with **no players** and `active_slot=chat` (atomic single-lobby via the unique
    slot → IntegrityError = "busy"); sets `state["rematch_of"]` on the child and
    best-effort `state["rematch_child"]` on the parent (revision-guarded).
  - `handlers/hitfest.py`: `_open_format_vote` (one poll only, message_ids persist,
    no revision bump), `_resolve_format_vote` (stop_poll → winning key from
    aggregate counts, idempotent), `_do_rematch` (refuses when a live battle holds
    the slot or `protected`; seeds format from the resolved vote else the prior
    format; carries `ranked`; carries `condition` for Casual only; shows the new
    lobby). `vote_format`/`rematch` actions wired in `callback`. Nobody is
    auto-joined and no lock is auto-acquired — everyone re-registers via Join.
  - Tests: `tests/test_hitfest.py` (format_vote_spec option↔key mapping + too-few)
    + 5 DB FakeBot tests (confirmed keyboard layout; one fresh no-autojoin lobby +
    duplicate guard; blocked while protected; one poll only; a resolved vote seeds
    the format). Full HitFest run **187 passed** (181 + 6). Shared engine/arcade
    byte-unchanged.

- **Topic 38 — Admin dashboard + bot-executed action queue (done)**
  - `models_hitfest.HitFestAdminAction` (new isolated table; `models.py` import +1):
    chat/battle, action (cancel/recover/rebuild/close_poll/reconcile_lock), params,
    status (queued/claimed/done/failed), request-time `revision`, `attempts`/
    `max_attempts`, timestamps, `result`, `requested_by`.
  - `services/hitfest_admin.py` (new): `enqueue` (rejects unknown actions),
    `claim_next` (atomic queued→claimed conditional UPDATE → one executor only;
    exhausted rows auto-failed), `record`, `requeue` (bounded retries → failed),
    `pending`/`recent`, and `apply(action)` → DB-only mutation returning Telegram
    side-effects (stop_poll/unpin/reshow). Idempotent (end-state-already-holds =
    no-op done) and revision-validated (stale state-changing action = failed).
  - `services/hitfest_service.py`: `release_slot(battle_id)` — nulls `active_slot`
    ONLY for terminal/competitive-done battles (reconcile_lock never frees a live
    lock).
  - `handlers/hitfest.py`: `_drain_admin_actions` at the top of the 2s `sweep` —
    claims, applies under the per-chat lock, performs the Telegram side-effect,
    records status; transient failures re-queue within budget. `ADM` imported.
  - Web: `admin_hitfest.py` (`register_hitfest_admin`) wired in `admin.py` (try/
    except, next to Community Arena), nav link in `templates/base.html`, template
    `templates/admin_hitfest.html`. Config/Monitoring/Admin-actions; actions are
    **enqueue-only + login_required + audited (log_admin)**; 92+ shown read-only;
    config edits never touch a frozen live ruleset. Canonical `hitfest` defaults
    added to `community_config_service.DEFAULTS` (match the handler's per-key
    fallbacks — no behaviour change).
  - Tests: 11 DB tests (`AdminQueueTests` + `AdminRegistrationSmokeTests` in
    `tests/test_hitfest_lifecycle.py`): unknown-action reject, atomic single
    executor, bounded-retry→failed, cancel idempotent+frees slot, cancel stale-rev
    fails, reconcile refuses active / releases orphaned terminal slot, rebuild
    reshow, close_poll targets open poll, sweeper drains+records, route
    registration smoke. Full HitFest run **198 passed** (187 + 11). Community
    config suite green (31 passed). Shared `probability_engine`/
    `super_over_boundaries`/`hitfest_arcade` byte-unchanged this batch;
    `hitfest_ball` only the additive Topic-34 boundary_reference (default 70).

**Topics 34–38 complete.** No PR/merge/deploy (awaiting approval). Validation is
by unit/FakeBot/route tests — no live Telegram client or admin browser here, so
poll/pin/button/web behaviour is proven by those and labelled as such.

---

## 2026-12-12 — HitFest 2.0 (topics 29–33): ranked, achievements, challenges, weekly championship, prediction stats

Branch `ccr-a2dc84c0-w782o7` (on top of topics 25–28 `6fbc5fc`). The manager
**progression & competition** layer on the Topic-25 fact table. **No** change to
the battle lifecycle transitions, the shared ball engine, the ~70% arcade
calibration, scoring aggregation, reward amounts/caps, or CMU gameplay
(`hitfest_engine.py`, `hitfest_ball.py`, `hitfest_arcade.py`,
`super_over_boundaries.py`, `probability_engine.py` byte-unchanged this batch).
Confirmed decisions: (1) build the prediction prerequisite — non-anonymous
prediction poll + `poll_answer` in `allowed_updates` + scoped `PollAnswerHandler`
+ per-user `HitFestPrediction` resolved at battle completion; (2) ranked = Classic
formats only (`super_over`/`power_bash`/`boundary_blitz`); Street Mayhem +
experimental modes excluded from RP.

Baseline before the batch: **104 passed** across the four HitFest suites.

- **Foundation (done)** — `models_hitfest.py` + `models.py` import: six isolated
  tables — `HitFestManagerProfile` (RP + equipped title), `HitFestRankedEvent`
  (idempotent RP ledger), `HitFestAchievement`, `HitFestChallenge`,
  `HitFestPrediction`, `HitFestChampionship`. No CMU table touched; all derived
  from committed battles.

- **Topic 29 — Ranked HitFest (done)**
  - `services/hitfest_ranking.py` (new, pure): `DIVISIONS` (Bronze 0 … Immortal
    3000+), `division()`/`division_index()`/`next_division_floor()`, and
    `rank_deltas(entries)` — a multiplayer Elo (pairwise expected vs actual by
    finishing position; shared = half), larger K while provisional, mild bounded
    lobby-size scale, a `familiarity` damping factor, floor at 0.
  - `services/hitfest_modes.py`: `RANKED_FORMATS` + `ranked_eligible()`.
  - `services/hitfest_service.py`: `apply_ranked(battle)` at completion
    (eligibility = completed + ranked flag + Classic format + ≥2 distinct
    manual-qualified managers; idempotent on the `(battle,manager)` ledger; AFK /
    auto managers earn nothing and are not counted as opponents; `_ranked_familiarity`
    shrinks repeat-opponent gains). `ranked_profile()` + `ranked_leaderboard()`.
    `_post_complete(battle)` guarded dispatcher wired into the `awards→completed`
    hook (each step idempotent-by-battle; grows per topic via `globals().get`).
  - `handlers/hitfest.py`: `/hitranked` + the `hfr:` `rk` screen (self card +
    ladder, owner-locked, paginated).
  - Tests: `tests/test_hitfest_progression.py` — 10 passing (division bands,
    shared=half, solo/duplicate earns nothing, zero-sum, stronger converges
    higher long-term, provisional faster, far-weaker farming ≈0, familiarity
    damping; DB: `apply_ranked` rates + idempotent re-run, non-Classic/casual/
    one-manual-manager earn no RP). Full HitFest run **114 passed** (104 + 10).

- **Topic 30 — Achievements & titles (done)**
  - `services/hitfest_achievements.py` (new, pure): declarative `ACHIEVEMENTS`
    registry (key → label, equippable title, description, predicate), `ORDER`,
    `evaluate(context)`. Covers firsts, power-hitting milestones, single-over
    feats, competitive (GOAT/Ice Cold/Unstoppable/Veteran/Podium King/Rival
    Slayer), championships (weekly/seasonal from Topic 32) and prediction
    (Master Predictor/Crowd Favourite from Topic 33) — the last groups unlock
    once that evidence exists (honest, never fabricated).
  - `hitfest_stats.py`: `SCHEMA=2` + derived `final_ball_win` measure
    (`_final_ball_boundary` ∧ outright) for Ice Cold; `models_hitfest` fact table
    gains `final_ball_win`; `_pending_backfill_ids` now also re-materialises rows
    with `v < SCHEMA` (so the new measure fills history); `career()` returns
    `over30` + `final_ball_wins`.
  - `hitfest_service.py`: `unlock_achievements` (idempotent, once-only via unique
    `(manager_id,key)`) + `_achievement_context` (career + win streak + rival
    dominance + weekly titles + prediction signals), `unlocked_achievements`,
    `get_equipped_title`/`equip_title` (validates the title is unlocked; cosmetic
    only), `equipped_titles` (batched). Added to `_post_complete`.
  - `handlers/hitfest.py`: `/hittitles` + the `hfr:` `ti` screen (equip/unequip,
    owner-locked, with locked-goal hints); equipped title shown on `/hitstats`
    header + real unlocked list in the profile Achievements section; equipped
    titles decorate the `/hitrecords` leaderboard (one batched query).
  - Tests: +5 (registry thresholds, title round-trip, `final_ball_win`
    extraction, DB unlock idempotent + equip refusal for locked, Ice Cold needs
    10). Full HitFest run **119 passed** (104 + 15).

- **Topic 31 — Daily & weekly challenges (done)**
  - `services/hitfest_challenges.py` (new, pure): declarative `CHALLENGES`
    (daily + weekly: sixes, wins, 30+ over, 5-in-a-row, podiums, no-auto-play,
    etc.), `current_keys(kind, period_key)` (deterministic rotating subset per
    period), `measure(key, metrics)` and `metrics_from(fact_row, player)` —
    progress is driven ONLY by committed evidence.
  - `hitfest_service.py`: `challenge_period_key`/`active_challenge_keys`,
    `advance_challenges(battle)` (per-battle idempotent via each row's
    `applied_battles` guard; auto-credits the reward through `award_xp`
    `activity="hitfest_challenge"` keyed `hitfest-chal:{period}:{key}:{mgr}` with
    a per-activity daily cap + the overall daily CXP cap; leaves a capped reward
    unclaimed to retry). `challenge_board(manager_id, chat)` for display. Wired
    into `_post_complete`.
  - `handlers/hitfest.py`: `/hitchallenges` (read-only progress bars; rewards are
    automatic, so no claim-button write surface). 
  - Tests: +4 (rotating `current_keys` determinism, `measure`, fully-manual
    `metrics_from`; DB: committed-driven advance, progress == measure, completed
    challenge is claimed for an eligible user, idempotent re-run). Full HitFest
    run **123 passed** (104 + 19).

- **Topic 32 — Weekly championship (done)**
  - `services/hitfest_championship.py` (new, pure): `normalized_score(row)`
    (runs-per-ball rate + placement bonus, so a longer format can't dominate on
    total runs), `standings(rows, max_counted=10)` (each manager's best N),
    `category_awards(rows, best_predictor=, peoples_champion=)` (omit when no
    evidence).
  - `hitfest_service.py`: `_week_bounds` (configurable `hitfest.week_tz` IANA,
    default IST week), `finalize_week(chat)` (lazy; finalizes every finished,
    not-yet-finalized week from ranked fact rows; idempotent on
    `(chat,week_key,manager_id)`; reads only — career stats untouched; unlocks
    Weekly/Seasonal Champion for the champ via `_unlock_for_manager`),
    `current_week_standings`, `latest_championship`, `hall_of_fame`; weekly
    prediction awards (best predictor / People's Champion) from resolved
    predictions.
  - `handlers/hitfest.py`: `/hitchampions` (+`/hitweekly`) — lazy-finalizes, then
    shows the live week, last week's champion + category awards, and the Hall of
    Fame.
  - Tests: +5 (normalized score: blitz > grind; best-N cap; awards omitted with
    no evidence; DB finalize idempotent + Weekly Champion unlock; casual +
    current-week excluded from finalization, shown live). Full HitFest run
    **128 passed** (104 + 24).

- **Topic 33 — Spectator prediction statistics (done)**
  - **Prerequisite built.** `handlers/hitfest.py` `_sync_polls`: the winner-
    prediction poll is opened `is_anonymous=False` (the post-battle poll stays
    anonymous), so per-user votes arrive as `poll_answer` updates.
    `bot.py` `allowed_updates` (~L3189) gains `"poll_answer"` (additive).
  - `services/hitfest_service.py`: `find_prediction_battle(session, poll_id)`
    (scoped lookup — the 0–1 live battles whose `prediction_poll.poll_id` matches,
    ignores every non-HitFest poll), `record_prediction(...)` (upsert on unique
    `(poll_id,voter_tg)`; last vote before close wins; an empty retraction clears
    the row), `resolve_predictions(battle)` at completion (marks each vote
    correct/incorrect vs the ACTUAL champion = standings rank-1 tgs, `resolved`,
    `unpopular` when the winner wasn't the crowd favourite; cancelled/void battles
    never reach completion so their predictions stay unresolved and are excluded),
    `prediction_stats_for(manager_tg, chat)` + `_predictor_rank`. Wired into
    `_post_complete`.
  - `services/hitfest_stats.py`: `prediction_stats(rows)` (pure: total/correct/
    incorrect/accuracy/current & best streak/unpopular-correct/most-backed manager;
    ordered by `created_at,battle_id`).
  - `handlers/hitfest.py`: scoped `PollAnswerHandler(poll_answer)` registered in
    `register(app)` (records only the HitFest prediction poll); `/hitpredictstats`
    (self, `@username` or reply) with weekly/seasonal predictor rank. **No
    wagering / entry fees anywhere.**
  - Tests: `tests/test_hitfest_progression.py` +6 (prediction_stats math: final-
    vote-wins, streaks, unpopular-correct, cancelled excluded; DB:
    `find_prediction_battle` scoping, `record_prediction` last-vote-wins +
    retraction, `resolve_predictions` vs actual champion idempotent).
    `tests/test_hitfest_lifecycle.py` +2 end-to-end hook proofs
    (`test_ranked_battle_completion_runs_progression_pipeline`,
    `test_casual_battle_completion_applies_no_rp`). Full HitFest run
    **134 passed** (104 + 30).

- **Validation (final, this batch)**
  - HitFest suites: **134 passed** (`test_hitfest.py`, `test_hitfest_lifecycle.py`,
    `test_hitfest_arcade.py`, `test_hitfest_stats.py`, `test_hitfest_progression.py`);
    progression file alone = 28.
  - Engine/arcade/probability byte-unchanged: `git diff --stat 6fbc5fc` on
    `hitfest_ball.py`, `hitfest_arcade.py`, `probability_engine.py`,
    `super_over_boundaries.py`, `hitfest_engine.py` → empty.
  - Shared-consumer regression (`button_access` + `impact_button_ownership`):
    **44 passed** (the `hfr:` consumer unaffected). A broad
    `-k "super_over or button_access or probability or community_xp or season"`
    run → 13 failed / 591 passed, **all pre-existing**: the 5 `test_super_over*`
    failures are IDENTICAL with this batch `git stash`-ed at clean HEAD `9036080`,
    and the 8 `test_league_seasons*`/`test_tournament_*` failures are the
    documented `tests/_module_swap.py` cross-suite pollution (CLAUDE.md). **0 new.**
  - No live Telegram client here — poll/handler/command behaviour is proven by
    FakeBot/unit tests and labelled as such.

- **Known limitation (documented in the plan)**: RP is a real rating with an
  exploit surface; mitigated by eligibility gates + ledger idempotency +
  familiarity-damped repeat gains, but it cannot fully defeat determined
  alt-account collusion without identity signals the bot does not have.

- **Pending**: nothing in topics 29–33. Next batch = topics 34+.

---

## 2026-12-12 — HitFest 2.0 (topics 25–28): manager stats, records, profile, rivalry

Branch `ccr-a2dc84c0-w782o7` (on top of topics 21–24 `480335f`). The manager
statistics & records layer: a persistent INDEXED stats store + three read-only
query commands. **No** change to the battle lifecycle, the shared ball engine,
the ~70% arcade calibration, scoring aggregation, reward amounts, or CMU
gameplay (`hitfest_engine.py`, `hitfest_ball.py`, `hitfest_arcade.py`,
`super_over_boundaries.py`, `probability_engine.py` are byte-unchanged this
batch). User decisions: a new indexed fact table (not recompute-from-history);
derive only what stored evidence supports, show unsupported competitive records
as an honest "not yet tracked".

- **Completed work**
  - **`models_hitfest.py`** — new `HitFestManagerStat` table (one row per
    battle×manager, keyed by internal `User.id`), unique `(battle_id,
    manager_id)` + indexes on `manager_id`/`(chat_id,completed_at)`/
    `(manager_id,completed_at)`. Registered in `models.py` import line.
  - **`services/hitfest_stats.py`** (new, pure) — `extract(battle)` honouring
    every Topic-25 accuracy rule (completed-only; wides≠balls-faced; extras vs
    raw vs Street bonus separated; 36-run over vs six-sixes; outright vs shared
    top; zero-dismissal average; streaks/free-hit/final-ball from the delivery
    log). `METRICS` registry (agg + qualification thresholds). `tactical_splits`
    (shots / pace-vs-spin / per-bowler / manual-vs-auto).
  - **`services/hitfest_service.py`** — stamp `completed_at` + `materialise` at
    `awards→completed` (idempotent; never blocks the lifecycle); lazy
    `backfill(chat)`; indexed `leaderboard`/`career`/`format_breakdown`/
    `manager_battle_ids`/`_battle_rows`/`top_rivals`/`head_to_head`/
    `rivalry_preview`; time windows via community_xp IST helpers + season_service.
  - **`handlers/hitfest.py`** — `/hitrecords` (+`/hittop` alias), reworked
    `/hitstats` profile, `/hitvs` rivalry; the owner-locked `hfr:` callback
    dispatcher (records/filters/more/profile sections); rivalry-preview line on
    the live card. Old scan-based `stats()` removed.
  - **`services/button_access.py`** — `hfr:` added to `OWNER_RULES` so screens
    stay owner-locked across restarts.
  - **`docs/HITFEST.md`** — topics 25–28 section.

- **Tests** — `tests/test_hitfest_stats.py` (+9 pure extraction/accuracy-rule
  tests). `tests/test_hitfest_lifecycle.py` `ManagerStatsTests` (+6: materialise,
  indexed-leaderboard-never-scans-history, career, backfill, cancelled excluded,
  rivalry preview) and `RecordsScreenTests` (+5: owner-tagged indexed records,
  `hfr:` non-owner rejection, profile + honest "not yet tracked", unknown
  manager, `/hitvs` outright-vs-finish-above). **104 passed** across the four
  HitFest suites (baseline 84, +20).

- **Known limitations (honest)**: pre-Topic-25 completed battles have no stored
  `completed_at`, so time-window leaderboards use an approximate `joined_at`/id
  fallback for them (all-time, the default, is exact). Ranked points / career
  rank / championships / title defenses are shown as "not yet tracked" (need a
  ranked-points ledger — a later topic). No live Telegram client here: command /
  navigation behaviour is proven by FakeBot/unit tests.

- **Next step**: shared-consumer regression vs the measured baseline (0 new),
  then commit + push to `ccr-a2dc84c0-w782o7` (no PR/merge/deploy).

---

## 2026-12-12 — HitFest 2.0 (topics 21–24): commentary, live intel, fair order, final podium

Branch `ccr-a2dc84c0-w782o7` (on top of topics 16–20 `50dfe3c`). Presentation +
fairness around the one canonical pinned message — **no** probability, lifecycle,
scoring-aggregation or reward-amount change. User decisions this batch: final
buttons are **real** (Records/Replay/Share/Close) with **Rematch via the existing
post-battle poll** (no fake new-lobby button); event GIFs are **off by default**,
config-gated (`hitfest.event_gifs`), major events only, 8s cooldown.

- **Completed work**
  - **`services/hitfest_commentary.py`** (new, pure) — offline `COMMENTARY`
    library for every event kind; deterministic `line(kind, *, seq, **fields)`
    (`bank[seq % len]`, missing-key-safe format); no external AI. Unknown kind → "".
  - **`services/hitfest_intel.py`** (new, pure, display-only) — `intel_lines`
    (lead-to-overtake with final-ball phrasing only at `balls_left==1`;
    personal-best proximity; provisional top-three; career-six milestone;
    all-time record; an explicitly **conditional** ceiling, never "guaranteed",
    extras-aware) + `headline_intel`. Reads `state["career"]`; never fed to the
    engine.
  - **`services/hitfest_drama.py`** (modified) — added `match_awards(state)`
    (Six Machine / Best Strike Rate over a min-ball floor / Clutch = last-legal
    boundary / Best Over), `_strike_rate`, `_last_legal_boundary_round`. Ties
    list every winner; an award with no basis is omitted.
  - **`services/hitfest_engine.py`** (modified) — `SCHEMA_VERSION = 4`.
    `set_batting_order` shuffles round 1 from `alloc_seed`; `order_rotated(state)`
    gates per-round rotation on `v>=4`; `finish_turn` rotates the manager order
    each round; `next_delivery` indexes the prepared schedule by **legal-ball
    count** when `v>=4` (extras-fair), else legacy total-length.
  - **`services/hitfest_service.py`** (modified) — `_career_context(chat)`
    aggregates HitFest history into `{sixes, best, record}`; set into
    `state["career"]` at the `batting_order` transition.
  - **`handlers/hitfest.py`** (modified) — commentary flavour line + intel
    headline on the active card; full intel in the Battle-intelligence expandable;
    FINAL RESULTS layout (champion pullquote, medal/rank list, MATCH AWARDS,
    actually-credited CXP); real `records`/`replay`/`share`/`close` callbacks
    handled before the turn gates (work on the deadline-0 message); config-gated
    major-event + champion GIFs (`event_gifs_enabled`, `_fire_major_gif`, once via
    `state["champ_gif"]`); `podium_image_enabled` flag (default off, deferred);
    heading uses a `FINAL` phase word for results/rewarding/awards/completed.
  - **`docs/HITFEST.md`** — topics 21–24 section.

- **Tests** — `tests/test_hitfest.py` +8 pure (commentary determinism/coverage;
  conditional-never-guaranteed ceiling; PB/final-ball/career; provisional top-3;
  extras don't shift the legal pointer; per-round rotation; `match_awards`;
  credited-reward display). `tests/test_hitfest_lifecycle.py` +4 (`FinalScreenTests`:
  career context + FINAL card; final-screen helpers; records/share/close actions;
  config-gated major GIF). **84 passed** across the three HitFest suites
  (baseline 72, +12), arcade calibration 5/5 unchanged.

- **Known bugs / notes**: the lifecycle `test_career_context_and_final_card` no
  longer asserts a literal "CXP" string — in a combined run the shared users'
  daily CXP cap is consumed by earlier battles so `state["rewards"]` is
  legitimately empty; the credited-reward DISPLAY is proven by the DB-free pure
  test `test_final_card_displays_only_actually_credited_rewards` instead. The
  repo's pre-existing cross-suite pollution (via `tests/_module_swap.py`) is
  unchanged by this batch.

- **Next step**: run the shared-consumer regression and compare to the measured
  baseline (parent `50dfe3c`: 30 pre-existing cross-suite failures / 1545 passed)
  → expect 0 new; then commit + push to `ccr-a2dc84c0-w782o7` (no PR/merge/deploy).

---

## 2026-12-12 — HitFest 2.0 (topics 16–20): rich text, pinned centre, polls, spectators, drama

Branch `ccr-a2dc84c0-w782o7` (on top of topic 15 `a71d7e2`). Presentation +
engagement only — **no** probability, lifecycle, scoring or minimal-rating /
~70% arcade change. User decisions this batch: polls resolve from **aggregate
counts at close** (no bot-wide `allowed_updates` change; per-user vote tracking
deferred); spectator reactions are **native only** (bot does not tally them);
drama is **announcements + momentum badge only** (no confidence to the engine).

- **Completed work**
  - **`services/hitfest_polls.py`** (new, pure) — `prediction_spec(state, id)`
    (2..10 managers → option/tg map, else `None`), `resolve(option_tgs, counts)`
    (ties → all top, no votes → none), `post_battle_spec` (single rematch poll).
  - **`services/hitfest_drama.py`** (new, pure) — `over_achievements(over)`
    (On Fire / Six Hat-Trick / Total Destruction / Ice Cold), `momentum(over)`
    (bounded, neutral at start, display only), `round_achievements(state)`
    (Personal Best / Untouchable / Double Disaster / provisional New Leader).
    Comeback King / Giant Slayer / Record Breaker intentionally omitted (no
    unambiguous committed evidence). Nothing fed to the ball engine.
  - **`services/hitfest_service.py`** — `save()` schedules the pin cleanup on the
    first terminal transition by reusing the `deadline` column (retain from
    `state["pin"]["retain"]`; cancelled/expired → now+1); `due()` now also keeps
    `status in TERMINAL and deadline > 0` battles sweepable.
  - **`handlers/hitfest.py`** — new config helpers `pin_retain_seconds`,
    `post_poll_enabled`; `_sync_pins` (auto-pin once, re-pin on reconstruct,
    bounded retries, failure never blocks), `_sync_polls` (open prediction poll
    at `prediction`, stop before first delivery + resolve from aggregate counts,
    void→cancel, optional post-battle poll at `completed`), `_unpin`,
    `_stop_poll_safe`, `_pin_cleanup` (targeted unpin of ONLY the HitFest
    message after the retain window, persisted without a revision bump);
    `publish` calls the two sync helpers and persists state when they change;
    `sweep` runs `_pin_cleanup` for terminal battles. Renderer: drama
    achievements + momentum badge and a spectator native-reaction invite line in
    the active card (and on the final card), `_d_predictions` shows the poll
    status / crowd pick / drama highlights.
  - **`docs/HITFEST.md`** — topics 16–20 section.

- **Modified files / why**: see above. No shared engine / probability file was
  touched; `hitfest_ball`, `hitfest_arcade`, `probability_engine`,
  `super_over_*` are byte-unchanged.

- **Tests** (env per CLAUDE.md: `pip install "pytest-asyncio<1"`,
  `--asyncio-mode=auto`):
  - Baseline before changes: `tests/test_hitfest*.py` → **58 passed**.
  - After: `tests/test_hitfest.py tests/test_hitfest_lifecycle.py
    tests/test_hitfest_arcade.py` → **72 passed** (8 new pure tests in
    `test_hitfest.py`: drama over/momentum/round achievements, poll spec/resolve/
    skip, single compact fallback; 6 new FakeBot `PresentationTests` in
    `test_hitfest_lifecycle.py`: pin once + one representation, pin failure safe,
    prediction poll open+close+resolve, oversized skip, post-battle poll once,
    targeted pin cleanup after retain).
  - No live Telegram client here — pin/poll/reaction behaviour is proven by
    unit + FakeBot tests, not live-client screenshots.

- **Known bugs / pre-existing**: the repo's documented cross-suite pollution via
  `tests/_module_swap.py` is unrelated to this work; HitFest suites pass in a
  combined run. No new failures introduced.

- **Deferred prerequisites (reported, not done)**: per-user poll analytics and
  native-reaction tallies each need `poll_answer` / `message_reaction` added to
  `bot.py` `allowed_updates` (a bot-wide change) + handlers — out of scope by the
  confirmed decisions.

- **Next step**: topic 21 (next spec topic). Nothing in 16–20 is merged or
  deployed; no PR opened.

## 2026-12-12 — HitFest 2.0 (topics 1–4): lifecycle state machine + engine changes

Branch `ccr-a2dc84c0-w782o7`. Scope confirmed with the user: **lifecycle state
machine + four engine changes only**, new phases as **minimal safe
placeholders**; no new commands exposed (later topics own them); existing
HitFest records and the preview flow preserved.

- **Completed work**
  - **`engine/super_over_boundaries.py`** — `apply()` gains an optional
    `reference` kwarg (default `None` → shared 60.0). Additive; Super Over
    output unchanged when omitted. HitFest passes 70.
  - **`services/probability_engine.py`** — `calculate_outcome()` gains
    `boundary_reference=None`, forwarded to `super_over_boundaries.apply`.
    Default-preserving (regression: 37 boundary/tactics/confidence/drama tests
    still pass).
  - **`services/hitfest_players.py`** (new) — real 92+ OVR selection
    (`rating>=92, is_career==False, is_active==True`), `pick_batters`/
    `pick_bowlers` deterministic per seed, each returns `(players, shortfall)`;
    reports shortfall instead of raising.
  - **`services/hitfest_ball.py`** (new) — pure tactical **Super Over V4**
    per-ball resolver (`so-tactics-v4`, `boundary_reference=70`), ratings
    **compressed** toward a neutral band (`compress_rating`, 99→86.7, 92→85.8)
    for minimal influence. Reuses `services.sim_match._adapt_player/
    _normalize_outcome`, `super_over_engine`, `super_over_balance.pattern`,
    `super_over_drama.context`; `so_confidence=None` → neutral form.
  - **`services/hitfest_engine.py`** — `WICKET_LIMIT 3→2`; lifecycle
    `LIFECYCLE`/`ALLOWED`/`can_transition`; `allocate()` (superstars + AI
    bowlers, sets `engine=v4|legacy`); `set_batting_order`/`freeze`/
    `community_awards` placeholders; `PHASE_SECONDS`; `simulate()` dispatches
    v4 (`_resolve_v4`) vs legacy (`_simulate_legacy`) via shared
    `_apply_delivery`; `state["v"]=SCHEMA_VERSION=2`; `start()` keeps frozen
    order (no reshuffle) when the lifecycle set it.
  - **`services/hitfest_service.py`** — `transition()` (validated, idempotent,
    revision-locked); `save()` frees `active_slot` at `COMPETITIVE_DONE`;
    `due()` sweeps the async tail; `begin()`, `next_phase()` (drives
    reg_closed→…→active and results→rewarding→awards→completed); `advance()`
    → `results` at competitive completion; `award()` no longer writes the
    battle row (idempotent CXP + rewards into state, caller persists).
  - **`handlers/hitfest.py`** — "start" → `S.begin`; `_sweep_one` drives every
    phase incl. interrupted/recovery; `render` shows the new phases;
    `_PRE_PLAY`/`_PHASE_HEADLINE`/`_POST_HEADLINE`/`_STANDINGS_STATUSES`;
    `cancel` guard widened; `rules` text updated (two wickets, 92+, V4/70%).
    No new command handlers registered.

- **Tests added (done)**: `tests/test_hitfest.py` +6 pure tests (transition
  validity/idempotency, 2-wicket + 6-legal-ball limit, rating compression,
  boundary reference default-preserved vs 70, legacy v1 record renders);
  new `tests/test_hitfest_lifecycle.py` (DB `_module_swap` harness): player
  selection filter/split/shortfall, full phase progression freeing
  `active_slot` at `results` and reaching `completed`, invalid-transition
  rejection, idempotent double-award (ledger unchanged), V4 resolver legality.
  `docs/HITFEST.md` updated with the 2.0 lifecycle/engine section + deferrals.
  Fixed `hitfest_players` seed (tuple → `f"{seed}:bat"`; `random.Random` rejects
  tuples).

- **Validation (done)**: `tests/test_hitfest.py tests/test_hitfest_lifecycle.py`
  → 15 passed. Super Over regression (`-k "super_over or boundary or
  probability or tactic"`) → 315 passed, same 6 pre-existing failures as
  baseline, 0 new. `sim_match/cipl/community/probability` consumers →
  pre-existing failures only (verified identical at the parent commit:
  `test_cipl_no_rewind` + `test_match_stall_recovery` fail the same 13 with my
  source reverted), 0 new from this change.

- **Known bugs (pre-existing, NOT this session)** — baseline before any change:
  6 failures under `-k "super_over or boundary or probability or tactic"`:
  `test_super_over.py` (4: no-ball reprieve, turning-point recap, records
  result, frees fixture), `test_super_over_latency.py` (1), and
  `test_tournament_channels.py::...deciding_super_over_card_uses_the_last_round`
  (1). Boundary-math suites (`test_super_over_boundaries_v3`, `_tactics`,
  `_confidence`, `_drama`, `_balance_v2`) all pass at baseline and after.

- **Test results so far**: `pytest tests/test_hitfest.py --asyncio-mode=auto` →
  4 passed; the 37 boundary-math tests → 37 passed after the shared-code touch.
  Env: `pip install -r requirements.txt --ignore-installed blinker`,
  `pip install "pytest-asyncio<1"`, run with `--asyncio-mode=auto`.

- **Exact next step**: write lifecycle/engine tests (transition validity +
  idempotency; 2-wicket limit; player selection filter + shortfall; boundary
  reference default-preserved vs 70; v4 resolver determinism/free-hit;
  end-to-end phase progression freeing `active_slot` at results + idempotent
  double-award; legacy v1 record still renders) using the `_module_swap`
  temp-SQLite harness (see `tests/test_community_arena.py` setUpModule), then
  update `docs/HITFEST.md`, run baseline-vs-after, commit.

## 2026-12-11 — PR #626 History & Legacy Centre review fixes

Addressed the Codex + CodeRabbit review findings on PR #626 (branch
`enhance/seasons-history-legacy-centre`). Each finding was verified against the
live code before fixing; duplicates across the two bots were fixed once.

- **Completed work** (all findings valid on current head):
  - `services/league_history.py`
    - `manifests`: merge saved champion/runner-up honour names into the franchise
      list even when a fixture snapshot exists, without treating them as fixture
      evidence (CR #15).
    - `franchise_history`: new `in_snapshot` gate so an honour-only franchise is
      listed but carries no fabricated fixture results; count a recorded knockout
      appearance as positive playoff evidence before the champion is known, and
      leave non-qualification unknown until a champion+playoffs exist (CR #16);
      require real-final evidence — table-placement honours (`"top of the table"`,
      `"second in the table"`) are titles but not finals (Codex #3). New
      `_final_honour` helper.
    - `meetings`: return a `covered` flag (a snapshot listing both franchises);
      used to show `—` vs a confirmed `0` (CR #13).
    - `season_metrics`: classify the chase only after BOTH innings reconcile, so an
      unreconciled first innings no longer inflates the successful-chase
      denominator (CR #17).
    - `fielding`: count missing projections across the full selected season list,
      so an honours-only season with no source increments `missing_seasons` (CR #18).
  - `services/league_records.py` `boards`: filter the aggregate-only rows by team
    BEFORE grouping, so the joined `"A / B"` label no longer drops matching players
    from a team filter (CR #19).
  - `handlers/league_seasons.py`
    - `_history_response` franchise picker: dedupe names/tokens by the resolver's
      normalized key so case variants ("Mumbai"/"MUMBAI") make one button (Codex #4,
      CR #7).
    - `_history_response` fielding view: in-card Prev/More-ranks pagination that
      keeps the selected competition/season/board, replacing the `/fieldingstats`
      pointer (CR #8).
    - `_prepare_seasons`: new `_synced` helper runs `sync_series`+commit before
      building direct history/franchise views (Codex #1, CR #11); `records file`
      parsing now tries the full competition name first so `File League` survives
      (CR #10).
    - `_advanced_player_response`: scope player-identity candidates AND alias
      snapshots to the requested seasons (`extra.seasons`) (CR #9, CR #20).
    - `seasons_callback`: record closed cards in `_CLOSED_CARDS` and suppress a
      navigation that finishes after a successful Close from restoring the keyboard
      (CR #12).
    - `season_card`: empty-state note now also checks standings/playoffs/official XI
      (CR #6).
  - `handlers/season_history.py`: new `_quote_sections` packs long name lists into
    bounded, self-contained `<blockquote>`s; all cards join sections with blank
    lines so the HTML fallback (`rich_message.html_parts`) splits between whole
    sections and never cuts a blockquote open (Codex #2, CR #14, CR #2); H2H rows
    show `—` when coverage is unavailable (CR #13 display side).
  - `BOT_COMMANDS.md`: document that franchise comparison needs
    `/seasons <competition> | A | B` when several competitions are active (CR #5).
- **Modified files**: `services/league_history.py`, `services/league_records.py`,
  `handlers/league_seasons.py`, `handlers/season_history.py`, `BOT_COMMANDS.md`,
  `tests/test_league_history.py` (new finals/playoff/honour-only cases + chase
  denominator assertion), new `tests/test_season_history_fallback.py`.
- **Known bugs / pre-existing failures (NOT this session's fault)**:
  - `tests/test_league_seasons_command.py::OwnerReleaseTests` (4 tests) fail on the
    merge-base `3c01955` too — verified by checking out the merge-base and running
    them; unrelated to this work.
  - `tests/test_player_stat_splits.py` (5 tests) fail only in a combined run and
    pass in isolation (15/15); the same 5 fail identically on the merge-base in the
    same combined run — this is the documented `tests/_module_swap.py` cross-suite
    pollution, not a regression.
- **Test results** (`pip install "pytest-asyncio<1"`, run with `--asyncio-mode=auto`):
  - `tests/test_league_history.py tests/test_season_history_fallback.py` → 7 passed.
  - `tests/test_league_seasons_command.py tests/test_league_history.py tests/test_season_history_fallback.py`
    → 16 passed, 4 failed (the pre-existing OwnerReleaseTests only).
  - Related regression set (`test_league_records`, `test_franchise_rivalry`,
    `test_statstour_fielding`, `test_player_stat_splits`, `test_live_records`,
    `test_record_telemetry`, `test_cricket_portal_records`) → 95 passed, 5 failed;
    identical 5 on the merge-base (pollution). No new failures.
- **Follow-up (Codex re-review of 3a26da6)**: Codex flagged the same HTML-fallback
  section-boundary bug in `handlers/league_seasons.py::player_card`, which still
  joined its bounded grouped-detail blockquotes (`_group_details`, ~1800 chars each)
  with single newlines — `html_parts` could then split a blockquote. Fixed by
  joining the card's sections with blank lines; added a `player_card` regression
  case to `tests/test_season_history_fallback.py` (3 passed). CodeRabbit had marked
  all 16 of its findings addressed and resolved its threads; this was a Codex-only
  additional finding.
- **Follow-up 2 (Codex re-review of 91799a3)**: Codex found the same fallback
  section-boundary pattern once more in `season_card`. Audited every fallback
  text builder in `handlers/league_seasons.py`: fixed `season_card` and
  `overview_card` (both carry expandable blockquotes) to join sections with blank
  lines; `alltime_card` and `record_card` are plain text (no blockquotes) and were
  left as-is. Added a `season_card` regression case to
  `tests/test_season_history_fallback.py` (4 passed).
- **Follow-up 3 (Codex re-review of e0ab6e0)**: Codex flagged a NEW class (P2) —
  player identity carried one season's catalogue `player_id` across every
  selected source, so a cross-season compare (`/seasons <player> | S1 vs S2`)
  silently reported zero for a legacy name-only season, and match-filter
  selectors rejected its id-less scorecard entries as unknown identities. Fixed
  by resolving identity **per source** with a name fallback for legacy rows:
  - `services/statstour_advanced.py` `_aggregate_rows`: identity is now
    `player_id == pid OR (player_id IS NULL AND lower(name) == name)` — matches
    the id where a source recorded one, falls back to the name for legacy rows,
    and still excludes a different same-named player (who keeps a distinct id).
  - `services/statstour_advanced.py` `_player_matches`: a scorecard entry with
    no `player_id` and a matching name is now resolved as this player (`True`)
    instead of `None` (unknown), mirroring the aggregate fallback so the
    known/missing coverage accounting stays consistent.
  - `services/season_archive.py` `_player_filter` (used by `stat_rows_for`, the
    season-by-season walk): same OR-clause fix.
  - Added `tests/test_player_stat_splits.py::test_cross_season_comparison_credits_legacy_name_only_season`
    (sets a catalogue id on the live row, archives, then nulls the archived
    `StatsSeasonPlayer.player_id` to simulate a pre-identity season). Verified it
    fails without the fix (`[280, 0]`) and passes with it (`[280, 280]`), and that
    the match-filter split equals its identified twin instead of zero. The
    `_advanced_player_response` handler needed no change — the core fallback now
    resolves legacy sources even when `row` carries an id.
- **Test results for follow-up 3** (`--asyncio-mode=auto`):
  - `tests/test_player_stat_splits.py tests/test_statstour_fielding.py tests/test_season_archive.py tests/test_tournament_intelligence.py`
    → 51 passed (isolation).
  - `tests/test_league_seasons_command.py tests/test_league_history.py tests/test_season_history_fallback.py tests/test_player_stat_splits.py`
    → 34 passed, 4 failed (the pre-existing OwnerReleaseTests only; no new failures).
- **Follow-up 4 (CodeRabbit re-review, 3 minor findings)**:
  - *Identity per season* (`handlers/league_seasons.py:588`): the same issue as
    Codex follow-up 3 — already fixed by that commit (`_aggregate_rows` name
    fallback). CodeRabbit reviewed the pre-fix diff (`e0ab6e0`); no new action,
    covered by `test_cross_season_comparison_credits_legacy_name_only_season`.
  - *Championship leaderboard HTML fallback* (`handlers/league_seasons.py`
    `overview_card`, ~line 211): the title leaderboard spans every franchise
    (unbounded), but was emitted as one `HC.detail` blockquote, so a long list
    could make `html_parts` split a blockquote open. Added
    `handlers/season_history.py::detail_sections` (bounds rows into
    `_SECTION_BUDGET`-sized blockquotes, labelling continuations "(cont. N)",
    keeping every row) and switched `overview_card` to it. The adjacent "Season
    honours" detail is page-bounded to 8 rows and left as-is. New test
    `test_detail_sections_bound_a_long_leaderboard_fallback`.
  - *Honour provenance* (`services/league_history.py::_final_honour`,
    `services/league_season_service.py::set_manual_honours`): a no-op admin
    re-save of a league-only season's honours via `set_manual_honours` cleared
    `value` to `None`, so `_final_honour` then read the champion as a final
    appearance (a real final also carries `value=None`, so `value` cannot by
    itself prove a final — confirmed `tournament_awards.winners` emits
    champion/runner_up with `value=None`). Fixed by preserving the prior `value`
    when the same team is saved unchanged (CodeRabbit's recommended option);
    `_final_honour` itself is unchanged because requiring a non-null value would
    wrongly declassify real finals. New test
    `test_manual_honours_resave_preserves_table_placement_classification`.
- **Test results for follow-up 4** (`--asyncio-mode=auto`):
  - `tests/test_league_history.py tests/test_season_history_fallback.py` → 11 passed.
  - `tests/test_league_seasons_command.py tests/test_league_history.py tests/test_season_history_fallback.py tests/test_player_stat_splits.py tests/test_season_archive.py`
    → 48 passed, 4 failed (the pre-existing OwnerReleaseTests only; no new failures).
- **Exact next step**: none outstanding. If driving the PR further, re-run the
  broader tournament suites and do not merge without the owner's go-ahead.

## 2026-12-11 — PR #622 deferred-render review correction

- Verified the finding against the PR head: a simulation result removed/replaced during render could still send the stale card. Reuse the same fixture/attempt-key validation during claim and after rendering (including render failure/fallback), immediately before Telegram send. Cancel obsolete posts and clear media; an expired/reclaimed worker cannot cancel or finish a newer claim. No network calls while holding DB locks.
- Added tests/test_tournament_channels.py regression cases for removal and replacement during rendering, checking the old card is never sent and the replacement remains independently deliverable. Existing unchanged-attempt test remains.
- Limitation: Telegram delivery is not transactional with the database; a reset after the final check or during an already-started send cannot retract a message. The review's render-window race is addressed, not a distributed atomic-send guarantee.
- Verification: full repository checkout/baseline and pytest unavailable in this environment (previous DNS failure documented below); test results not claimed. Next: run python -m pytest --asyncio-mode=auto tests/test_tournament_channels.py tests/test_tournament_rounds_and_sim.py, inspect review/CI, then deploy after approval. No production DB writes or main push.

## 2026-12-11 — Tournament simulation HTTP 502 mitigation

- Read-only production CMU Neon check: tournament 18 (Season 6), fixture 1974 / Match 140 remains scheduled with no bound match or saved simulation; 142 completed scorecards total about 22.2 MB, contribution revision 142, and 125 sent season record summaries. No writes made. Render/Gunicorn logs unavailable, so exact 502 cause is not proven.
- Found two heavy synchronous operations in the result transaction: full historical record-publication reconciliation (verified record evidence excludes simulated fixtures) and channel summary rendering via Chromium/Pillow. Skip the former for new simulations; keep standings, scorecard, player aggregates, bracket, dynamics, and existing manual-result reconciliation. Queue simulated result with fallback graphic atomically and render normal styled summary via the existing durable channel dispatch worker after commit. Attempt-specific event key and claim check prevent removed/replayed simulated posts from publishing; failure keeps the fallback image.
- Admin: avoid invalidating fresh stats after successful simulation commit; dashboard lazy cache heal no longer reconciles unchanged evidence; defer large scorecard JSON in schedule/fairness/round summary/stage standings queries that only need fixture metadata.
- Regression tests: exact 35-run win with full player totals and no historical reconcile; simulated channel posting performs no render in transaction, renders after commit, and cancels removed attempts. Baseline/pytest blocked: git ls-remote https://github.com/HKRP68/CCM26.git refs/heads/main failed (exit 128: Could not resolve host: github.com). No claim of passing CI. Next: python -m pytest --asyncio-mode=auto tests/test_tournament_rounds_and_sim.py tests/test_tournament_channels.py tests/test_tournament_player_incremental.py tests/test_tournament_studio.py; verify simulated run/wicket results in staging and inspect web worker logs/latency. Do not merge until tested.

## 2026-12-11 — PR #613 conflict reconciliation and review fixes

- Merged current main (7d3dacd) into the development branch preserving current controlled simulation and Super Over tactics. Reapplied reset patches over main in admin.py, tournament_service.py and super_over.py; retained both handover histories.
- CIPL completion now checks reset evidence under the Match row lock, avoids official outbox for reset attempts, and reuses the already committed result in ordinary delivery without double finalization. Saved match revival locks the Match and does not reclaim a reset fixture; it detaches the resumed state after committing. Fixture release locks the row before checking reset evidence. Added paused-revival regression test.
- Verification: git ls-remote https://github.com/HKRP68/CCM26.git refs/heads/main failed with DNS error (exit 128). No checkout or pytest run. Next: run targeted reset/recovery/super-over tests and stage normal and reset completion, saved revival, stale release and replay. No production data changes or main push.

## 2026-12-10 — Admin return live fixture to Scheduled

- New services/tournament_live_reset.py and authenticated POST in admin.py, with explicit server confirmation and expected linked match ID. Keeps numbered schedule/stage/round/teams/pitch/venue, clears attempt fields, detaches the old Match from official tournament accounting without deleting evidence or stopping the separate Telegram game. Refuses completed fixtures, inactive Studio stages, changed attempts and finished linked results needing review.
- Schedule and Overview show Return to Scheduled for live numbered fixtures; null live scores no longer render None/None. Existing fixture delete remains distinct.
- Completion and release paths in tournament_service, league_schedule_service, CIPL, Lets Play, Super Over and result-only recovery consult reset evidence; older attempts are excluded. Audit markers are retained in AdminLog.
- Added regression cases in tests/test_admin_fixture_delete_and_reset.py: linked and unbound live reset, schedule metadata, stale callbacks and completed protection; adjusted Super Over release mock for the match identity keyword.
- Verification: git ls-remote https://github.com/HKRP68/CCM26.git refs/heads/main failed (Could not resolve host: github.com); no checkout/baseline or pytest run possible in this session. Next: run python -m pytest --asyncio-mode=auto tests/test_admin_fixture_delete_and_reset.py tests/test_tournament_table_admin.py tests/test_super_over.py tests/test_tournament_result_recovery.py tests/test_tournament_match_recovery.py on a checkout, then stage live and paused resets plus a new match and delayed callback. Inspect integration with any additional live match delivery paths before deployment.
- No production data changed. The previous Telegram game is not forcibly terminated and may need to be ended by participants before replay; its ordinary non-tournament stats can still be recorded.

## 2026-12-10 — PR #615 review corrections (round 2: CodeRabbit + remaining)

Addressed the review findings on `feature/tournament-controlled-simulation`. The
three Codex P2s (bowling predicate, Hundred guard, partnership numbering) were
already fixed by commit 44095fd and verified still-correct; no further change.
The eight CodeRabbit findings were fixed:

- **Completed work (this round):**
  - #4 `AI_HANDOVER.md` — clarified legacy `/tsim` no longer simulates The Hundred.
  - #9 `services/tournament_service.py` `simulate_fixture` — a missing over quota
    still defaults to 20, but an explicit `0` now reaches `score_plan` and is
    rejected; legacy auto score-only keeps `quota or 20`.
  - #10/#11 `templates/_tournament_macros.html` `simulate_form` — margin/mode
    controls now have labels tied by unique per-fixture `for`/`id`; Full scorecard
    is only offered (and only the default) when **both** teams have a Challenge
    League squad, otherwise Score only is shown and selected (Lets Play fixtures).
  - #8 (Major) `record_manual_result` — non-Studio path now takes the tournament
    `FOR UPDATE` lock and refreshes the fixture before the status check, closing
    the race where a manual submit and a full simulation both passed the gate and
    left orphaned simulated player aggregates.
  - #6 `services/record_telemetry.py` — `analyse()` reconciles evidence by roster
    id when every delivery and line carries one (falls back to name for older
    evidence); `capture()` now also stores `dismissed_rid`. Stops same-named
    opposing players being merged and the evidence being wrongly discarded.
  - #7 `models.py` / `database.py` / `tournament_service.py` — new
    `tournament_matches.sim_teams_swapped` flag records the wicket-win slot swap;
    `delete_tournament_match` swaps the slots back and clears it, and a real
    replay clears it. Schedule order is restored when a simulated result is removed.
  - #5 `services/bot_xi_builder.py` / `tournament_controlled_sim.py` — added
    `legal_challenge_xi()`, a bounded (≤18-player) exhaustive legal-XI search used
    as a fallback in `load_xi` when the greedy builder's single-swap repair can't
    reach a squad's only two-swap legal XI.

- **Modified files:** `AI_HANDOVER.md`, `services/tournament_service.py`,
  `services/record_telemetry.py`, `services/bot_xi_builder.py`,
  `services/tournament_controlled_sim.py`, `templates/_tournament_macros.html`,
  `models.py`, `database.py`, and tests `tests/test_tournament_rounds_and_sim.py`,
  `tests/test_bot_xi_builder.py`.

- **Tests:** `pip install "pytest-asyncio<1"`; run with `--asyncio-mode=auto`.
  Focused suites green: `tests/test_tournament_rounds_and_sim.py` (56),
  `tests/test_record_telemetry.py`, `tests/test_tournament_awards.py`,
  `tests/test_bot_xi_builder.py` (20), plus awards/editorial/evidence/context —
  141 passed together. New regression tests: wicket-win slot restore on removal,
  zero-over rejection, and the two-swap legal-XI fallback. Full-suite baseline
  comparison pending in this session.

- **Follow-up (CodeRabbit re-review of e958654):** two new findings on the fix
  commit. (a) `services/tournament_controlled_sim.py` `load_xi` now normalises
  each returned player's `category` via `xi_rules.challenge_player_category`, so
  a role alias like "All Round" that the validator accepts is also seen as a
  bowling option by the delivery model (regression test added). (b) The Major
  note about a failed `_try_add` of `sim_teams_swapped` breaking loads is a
  pre-existing property of the `_try_add` helper — the column is added exactly
  like `is_simulated`/`planned_super_overs` (non-null, mapped non-null); hardening
  `_try_add` globally is out of scope for this PR. Replied on the thread, no code
  change.

- **Follow-up 2 (CodeRabbit re-review, "outside diff" finding):** letting
  same-name opposing players' evidence through (the #6 fix) exposed that phase
  and fielding figures in `record_telemetry.analyse` — and the cross-game
  aggregation in `league_record_insights.advanced` — were keyed by name only, so
  two opposing players sharing a display name merged into one inflated, single-
  team row. Both now key on team as well (phases: `(side, name, team, phase)`;
  fielding: `(name, team)`). Distinct-name figures are unchanged. Regression test
  `test_same_name_opposing_players_keep_separate_phase_figures` added.

- **Known bugs:** none introduced. Pre-existing cross-suite pollution noted in
  the repo guidance (`tests/_module_swap.py`) still applies; baseline taken per
  suite, not whole-run. Two pre-existing failures confirmed on the base commit
  (`test_tournament_studio::test_miniapp_stage_navigation_uses_dynamic_names`,
  `test_tournament_injuries::...impact_button`).

## 2026-12-10 — PR #615 review corrections

- Addressed all three reported P2 findings on feature/tournament-controlled-simulation: use the same bowling-role predicate as the XI validator (including Bowl/ALR), use the matching keeper predicate for fielding evidence, reject The Hundred before any six-ball simulation is persisted, and number every delivery by the partnership active before the ball.
- Extended tests/test_tournament_rounds_and_sim.py: Hundred rejection in automatic/explicit, full/score-only modes without result mutation; actual alias-role squad simulation; partnership reconciliation, complete commentary replay and editorial phase/partnership facts.
- Decision: Hundred is rejected in score-only and legacy automatic simulation as well as full mode, since all use six-ball totals. No changes to interactive Hundred gameplay.
- Baseline blocked: git ls-remote https://github.com/HKRP68/CCM26.git refs/heads/feature/tournament-controlled-simulation failed (exit 128, Could not resolve host: github.com). No repository checkout or full pytest execution available. Review reproductions are from the existing PR review, not independently executed here.
- Next: run python -m pytest --asyncio-mode=auto tests/test_tournament_rounds_and_sim.py tests/test_tournament_player_incremental.py on a checkout; confirm review/CI before merge. No main-branch change.

## 2026-12-10 — Controlled tournament simulations with full scorecards

- Schedule simulation form now accepts automatic margin or a positive exact runs/wickets margin (wickets capped at ten). Full scorecard is the default web option; score-only is explicit. Legacy Telegram /tsim remains score-only for compatibility.
- New services/tournament_controlled_sim.py: conditional legal-delivery scorecard model, separate from interactive CIPL. Exact scoreline constraints, batting order, bounded run feasibility, rating-weighted deliveries, legal bowler rotation, batting/bowling lines, POTM and simulated delivery evidence. Uses registered franchise owner for existing stats FK, valid saved XI when available, otherwise legal fit squad XI. Missing/illegal squads fail full simulation rather than inventing players. Supports six-ball formats up to 50 overs; no wides/no-balls, human captaincy, injuries or user rewards generated. Run cap is format-specific (six runs per legal ball).
- services/tournament_service.py: records full scorecard and result text before standings, player aggregates, bracket, awards, record reconciliation and result publications; keeps existing simulated replay behavior. No actual Match row or career reward is manufactured. Score-only legacy behaviour is unchanged except (a) result text is available before publication and (b) The Hundred is now rejected up front — legacy automatic `/tsim` no longer simulates Hundred fixtures, because this simulator only produces six-ball totals (see the 2026-12-10 correction entry and the guard in `services/tournament_service.py`).
- admin.py and templates/_tournament_macros.html: validated form options, no arbitrary UI run cap, wicket min/max, clear mode selector and generated-stat disclosure.
- Added regression tests in tests/test_tournament_rounds_and_sim.py for either batting orientation, exact margins, invalid input, player/team totals, full stat rebuild and removal.
- Verification: git ls-remote https://github.com/HKRP68/CCM26.git refs/heads/main failed with Could not resolve host: github.com (exit 128). Cannot run checkout baseline/pytest here. Next: python -m pytest --asyncio-mode=auto tests/test_tournament_rounds_and_sim.py tests/test_tournament_table_admin.py tests/test_tournament_studio.py tests/test_tournament_player_incremental.py on checkout. Verify real replay replaces simulated stats once, no side effects on human records, admin UI for a full squad, and stage/qualification/record publications. Do not merge before CI/staging review.

## 2026-12-08 — Complete pinned Live Match Centre

- Added services/live_match_centre.py: public scorecard facts, nine native expandable sections, shared official ranking/Nrr projection and forecast data, scoped fixture IDs, cached target equations, coalesced edits to the exact existing pin.
- Tournament CIPL/Challenge League and Lets Play start, recorded over, innings-break, pause/resume, Super Over and final lifecycle hooks. Original match action permissions and regular gameplay/timers are untouched. No separate compact pin or second live centre.
- Optional opponent-only /livematch command opens or refreshes the same message. Existing cleanup/unpin at end preserved.
- NRR targets conditional on exact minimum chase winning score or full-quota defense; no arbitrary future score assumptions. Qualification estimates remain conditional outcomes, not live win odds. Final movement uses latest available same-stage live snapshot and may include other results.
- Tests: tests/test_live_match_centre.py added. git ls-remote failed with Could not resolve host: github.com; full tests not run. Verify on staging: start and pin, both captain buttons, overs/wides, innings break, simultaneous fixtures, pause/resume and Super Over final, no duplicate pin; run existing message-update, saved-match, qualification and Super Over regressions.

## 2026-12-08 — Forecast-first qualification race

- Added services/qualification_forecast.py: seeded 30k joint-outcome simulations, neutral and smoothed win/loss strength models, point-tie envelopes, exact-win conditional sampling, projected cutoff, rival swings and reconstructed latest-result trends. Capped NumPy and JSON caches. No changes to gameplay, results, Drama Engine, or official ranking logic.
- services/qualification_race.py adds forecast inputs from official stage rows and the latest reliably timestamped completed match. Shared public_payload includes the separate optional forecast. Unsupported formats fall back to mathematical race.
- services/qualification_forecast_rich.py and handlers/qualification_race.py add compact chance-first native Rich Text, external requester-owned buttons, and /ctqual team, team Nwins, team vs opponent, live, cutoff, trends, optional strength.
- Authenticated Mini App endpoint and JS render the same forecast with model selection; existing What If scorecards and NRR target calculations remain unchanged.
- Limitations: no calibrated future NRR margin model, use explicit tiebreak envelope. Latest-result trend is reconstructed rather than historically persisted. Live conditional outcomes are not live match-win forecasts.
- Added tests/test_qualification_forecast.py covering joint points, 165 fixtures / 22 per team, conditional rare wins, model switch, final proof override, and command parser.
- Verification: git ls-remote failed in this environment (Could not resolve host: github.com). NumPy 2.3.5 available locally but repo tests could not run here. On checkout run python -m pytest --asyncio-mode=auto tests/test_qualification_forecast.py tests/test_qualification_race.py tests/test_qualification_race_rich.py; node --check static/js/qualification-race.js; verify deployment dependency and Telegram Rich Text send/edit.

## 2026-12-08 — Qualification Race native Rich Text follow-up

- Added services/qualification_race_rich.py with explicit compact native tables, selected-team headline, bold cutoff status, static expandable standings/paths/own and rival results/fixtures, and live projection.
- handlers/qualification_race.py now passes explicit blocks on command replies, team pickers and same-message callbacks, preserving the external owner-scoped keyboard. Long HTML fallbacks are shortened to avoid multi-message callback delivery.
- Added tests/test_qualification_race_rich.py for native table structure, external keyboard, visible takeaway, AND/OR, live score and edit/close behavior. No ranking or gameplay logic changed.
- Verification: git ls-remote https://github.com/HKRP68/CCM26.git refs/heads/feature/live-qualification-race failed (Could not resolve host: github.com). Tests not executed here. Next: run python -m pytest --asyncio-mode=auto tests/test_qualification_race.py tests/test_qualification_race_rich.py on a checkout and verify native Telegram send/edit and HTML fallback on staging.

## 2026-12-08 — Live Qualification Race (feature/live-qualification-race)

- Added shared read-only race snapshot/proofs in services/qualification_race.py, and private scorecard scenarios/conditional NRR targets in services/qualification_race_scenarios.py. Official ranking, points, gameplay and Drama Engine remain unchanged.
- Added /ctqual and owner-bound same-message callbacks in handlers/qualification_race.py and registration/button in bot.py and handlers/cl_tournament.py.
- Added authenticated read endpoint in admin.py, tournament tab in templates/webapp.html and static/js/qualification-race.js, plus scoped CSS. Existing five-second polling reads live scorecards and refreshes the official race; scenario revisions reject stale submissions.
- Added tests/test_qualification_race.py and docs/qualification-race.md, including the actual 15-team preset and a synthetic cutoff/NRR demo.
- Remaining limitations: complex group/wildcard and non-points-first ranking proofs remain uncertain; ordinary equal-quota scorecards only, no shortened/DLS calculator; no per-delivery push; no verified live deployment.
- Baseline and regression execution blocked: git clone could not resolve github.com in the shell environment. GitHub connector was used to commit files directly to the feature branch. Tests authored, not executed. No CI pass claimed.
- Next: clone the branch in a network-enabled checkout, install requirements and pytest/pytest-asyncio<1, run python -m pytest --asyncio-mode=auto tests/test_qualification_race.py and node --check static/js/qualification-race.js; compare existing suite against main and exercise Telegram and Mini App on a staging bot. Resolve failures before merge.

# Follow-up: all four IPL 2020 finish indicators (2026-12-08)

Added offline tools/cipl_death_decision.py and tests/test_cipl_death_decision.py. Conservative decision gate requires all four paired finish indicators improve with positive approximate lower bounds, scoring no farther from 28.4%, independent holdout and identical settings. Closest passing coefficient to .40; no candidate switching on holdout. No gameplay or drama changes. Git checkout retry failed (DNS, exit 128); tests and simulations not run. Next: execute selection, holdout, descriptive fresh60 and inspect strata before any production change.

---

# CIPL death-over IPL 2020 calibration — research only (2026-12-08)

- Audited main b2f4883: #574 merged, #575 not merged. Existing 40% rotation is after calibrated chase hooks and is shared by other modes. No production or drama code changed.
- Added tools/cipl_death_benchmark.py, tests/test_cipl_death_benchmark.py, and docs/cipl-death-calibration.md. Paired stock/25/30/35% runs with a scoped offline CIPL trial wrapper; per-delivery telemetry and fixed-state sampler assertions; source/config hashes protect drama.
- Baseline/selection/holdout/fresh60 not run: git ls-remote could not resolve github.com (exit 128). GitHub API file reads/writes work; no executable checkout. Tests unexecuted. No candidate verified, keep existing 40%. No merge or deploy.
- Next: run exact documented commands, evaluate selection on 1,000 matches/arm, then holdout on disjoint 1,000 seeds, then 60 fresh matches. Only if measured improvement holds, create CIPL-specific production patch and rerun sampling/scope/identity tests. Do not change chase-controller settings.

---

# T20 death strike rotation — stronger follow-up (2026-12-08)

- Raised the relative dot-weight transfer from 25% to 40%; same 80:20
  singles/doubles split and same scope (full T20, overs 16–20).
- Research context: CricketTaken reports 28.4% scoreless legal deliveries
  (including scoreless wickets) in 1,243 IPL matches, 2008–2026, from Cricsheet:
  https://crickettaken.in/indian-premier-league/records/most-dot-balls
  A separate IPL model study reports 19.2% non-wicket dot labels in 2025
  and 21.8% in 2026: https://arjunnamburi.github.io/ml_death_overs_ipl/
  These are published benchmarks, not a local recalculation. 40% is an
  initial gameplay tuning decision, not a fitted coefficient.
- Added tools/audit_cricsheet_death.py for an exact reproducible latest-1000
  match count from the official IPL JSON ZIP. Raw ZIP download failed in the
  sandbox (DNS failure), so the real-data audit was not executed.
- Updated four focused unit tests: isolated helper/test copies run with
  `python -m unittest discover -s tests -v` in /tmp/rotation40: all 4 passed.
  Full repository baseline, integration and calibration remain pending.
  Next: run the audit against the Cricsheet ZIP, then compare actual simulated
  death-phase results before merging PR #574. No production deployment.

---

# T20 death strike rotation — development branch (2026-12-08)

- Implemented 25% relative dot-weight transfer (80% singles, 20% doubles)
  only in overs 16–20 of full 120-ball T20 innings. Existing phase
  definitions, boundary weights, wicket and extras weights remain unchanged.
- `engine/death_rotation.py`: shared guard and pure conserved-mass transfer.
- `engine/ball_outcome.py`: applies after wicket cap and all approach/trait
  hooks for CIPL, tournament and shared sim deliveries (legacy and realism).
- `services/probability_engine.py`: applies after normalization for interactive
  ball-by-ball matches; excludes Super Overs.
- `engine/sim/outcome.py`, `engine/sim/match.py`: standalone engine uses
  separate converted-dot buckets so outfield-four promotion and no-ball
  batting outcomes stay unchanged. `engine/sim/rng.py`: version marker bumped.
- `tests/test_death_rotation.py`: four focused tests for scope, weight
  conservation, unchanged boundary probability and both key schemes.
- Tests: isolated copy of the exact new helper and tests run via
  `python -m unittest discover -s tests -v` in /tmp/ccm26_rotation:
  four passed. Full repository baseline and integration tests not run:
  sandbox DNS could not resolve github.com for git checkout. No claims
  about pre-existing failures. Next step: run the repo test suite and T20
  calibration on this development branch before merging; verify both
  legacy and realism live match modes. No production deployment performed.

---

# Tournament Dynamics — Advanced Team Management & Captaincy System

### Post-merge follow-up — website activation control (DONE, this session)
Same activation the `/dynamics` command gives, now on the **admin website**
(tournament detail page). On `/tournaments/<id>` there is a new **"📊 Team
Management (Tournament Dynamics)"** card with two checkboxes — the global master
switch and this tournament's opt-in — plus a warning when the tournament is
opted in while the master is off. Both gates must be on for the system to act.
- `admin.py`: new `save_dynamics` POST action in `admin_tournament_detail`
  (upserts the single `TournamentDynamicsConfig` row's `enabled`, sets
  `t.dynamics_enabled`, `log_admin` **before** commit so the audit row persists,
  then `invalidate_cache()` and redirect back to the `#dynamics` anchor). Also
  passes `dynamics_master` into the render context.
- `templates/admin_tournament_detail.html`: the card (a self-contained form with
  `action=save_dynamics`), inserted after the Settings section.
- Tests: `tests/test_dynamics_admin_web.py` (5 tests — card renders, both gates
  on and `is_enabled` agrees, unchecked boxes turn each gate back off, opted-in
  without master warns + stays disabled, admin-log entry written). Mirrors the
  `test_tournament_preferred_pitch_admin.py` Flask harness (`_module_swap` of
  `admin`/`models`/etc.). Combined with the preferred-pitch and `/dynamics`
  suites → **39 passed**, no new failures.

### Post-merge follow-up — `/dynamics` admin command (DONE, this session)
PR #555 (the whole feature) merged to `main`. The one piece left out of scope
was an in-chat way to turn the system on, so this adds the **`/dynamics`** bot-admin
command (branch restarted from latest `main`). It flips the global master switch,
a tournament's opt-in, and the sub-flags — no DB access needed — and prints a
status read-out of both gates.
- `handlers/tournament_admin.py`: `dynamics_handler` + helpers (`_dyn_onoff`,
  `_dyn_get_or_create_row`, `_dyn_status_text`, `_DYN_SUBFLAGS`/`_DYN_SUB_LABEL`/`_DYN_USAGE`).
- `bot.py`: registered `CommandHandler(["dynamics","teamdynamics","tdynamics"])`
  and added it to `ADMIN_MENU_COMMANDS` (admin-only slash bucket).
- `handlers/tournament_help.py`: `/dynamics` line in the admin "Running tournament" section.
- `docs/tournament-dynamics.md`: "Turning it on" now documents `/dynamics` as the
  recommended path.
- Tests: `tests/test_dynamics_admin.py` (9 tests — master on/off creates/updates the
  row, per-tournament opt-in incl. master-off warning, sub-flag toggles, status both
  gates, non-admin blocked). Uses `_module_swap` to save/restore
  `handlers.tournament_admin` symmetrically (a bare pop polluted `test_season_archive`).
  Combined run with dynamics + bot + season_archive suites → **158 passed**, no new failures.

Building the 12-system Team Management feature (morale, unity, captain role bonus,
captain performance, CPI, captaincy factors, small-team factors, club reputation,
fans, campaign momentum, captain decision review). Plan:
`/root/.claude/plans/ccm26-advanced-tournament-linked-hippo.md`. Branch
`ccr-a1388484-gk532i`. Core principle: every system is an append-only fact log keyed
by `source_match_id` + a pure ordered fold into caches (like `recompute_standings`),
so idempotency / replay / reversal / restart are correct by construction. Off by
default (global master switch in `tournament_dynamics_config.enabled` AND per-tournament
`Tournament.dynamics_enabled`).

### PR #555 review follow-up — quick-win correctness fixes (DONE, this session)
After the 8 phases merged-forward (merge commit `f88ffe95`), two review bots
(chatgpt-codex = P2/optional, CodeRabbit = Major) left ~16 non-blocking findings.
CI is green and the PR is mergeable. The user chose to fix only the 5 confirmed
quick-win correctness bugs now and defer the medium / heavy-lift items (tracked
on their PR threads). All 5 verified against head before fixing; none change
flag-off behaviour.
1. **Captain evidence preserved when `match_power_enabled=False`.** `build_match_snapshot`
   now resolves `captain_role` unconditionally; both match-init handlers
   (`handlers/cipl_play.py`, `handlers/letsplay.py`) store `state["dynamics"]` whenever a
   snapshot is returned and apply rating deltas to the XI only when `enabled`. So
   CaptainMatchPerformance/CPI are recorded even with match power off; no rating/per-ball
   effect leaks in (`_make_dynamics_hook` already no-ops on a disabled snapshot).
2. **`CaptainMatchPerformance.captain_name` widened `String(120)`→`String(150)`** to match
   `ChallengePlayer.name` (prevents a long captain name overflowing on Postgres). No
   migration: the table is new in this PR, so `create_all` builds it at 150 on first deploy.
3. **Savepoint around the optional review writes.** `captain_review.persist_reviews` /
   `persist_reviews_unavailable` wrap each per-side `_upsert` in `session.begin_nested()`,
   so a DB error writing the review rolls back only the review and can't poison the
   post-match transaction that commits the match result.
4. **`settings_json` validated before `_deep_merge`.** `get_config` rejects a non-object
   root (e.g. `[1]`); `_deep_merge` refuses to let a scalar/null override wipe a required
   dict section (e.g. `{"fans": null}`). Valid partial overrides still apply.
5. **Reversal clears the cached captain when no performance survives.**
   `recompute_team_dynamics` now sets `captain_roster_id`/`captain_player_id` to `None`
   when the fold finds no CaptainMatchPerformance rows, so deleting the only
   captain-bearing fixture can't leave a stale captain for the next launch's fallback.
- Tests added (extend existing suites): `test_dynamics_realpost.py`
  (match-power-off evidence + reversal-clears-captain), `test_captain_review.py`
  (review-write-failure doesn't poison the transaction),
  `test_tournament_dynamics_core.py` (settings_json validation × 3).
- Results: dynamics + review + core suites → **87 passed** (80 + 7 new). Documented
  baseline combined command → **3 failed / 84 passed**, identical to the pre-feature
  baseline (the 3 are the known `test_match_handover` cross-suite pollution). Do NOT merge.

### PR #555 review follow-up — second small batch (DONE, this session)
After the first 5 fixes merged forward (`8c2b8a2e`), CodeRabbit's re-review of the
merge commit added more findings (advisory, non-blocking; CI check-suite completed
clean). Fixed the small, confident ones; the larger items (partial-reversal
atomicity, Lets Play team-name decision attribution, fan-streak reordering,
XI-continuity re-derivation, ODI band, chase-margin, etc.) remain tracked
follow-ups on their threads.
1. **Captain-review savepoint completed.** The `_resolve_manager` user lookup (and
   the `build_review` call) now run INSIDE the per-side `session.begin_nested()` in
   `persist_reviews`, not before it — so a DB error in the lookup (which on
   PostgreSQL could poison the outer transaction) rolls back only that side's work.
   Completes the earlier Fix 3.
2. **Fan-curve robustness** (`_fans_from_points`): guard `points_scale <= 0` (bad
   config would divide by zero) and short-circuit to the floor when the exponent
   would overflow `math.exp` (≈30 losses at `points_scale=1`), leaving cumulative
   points intact so later wins recover the club.
3. **Numeric-leaf config validation** (`_deep_merge` + `_is_number`): a numeric
   default is no longer overridden by a non-numeric (or bool) settings_json value;
   keep the default. Extends the earlier Fix 4.
4. **Reputation/CPI zero display** (`cl_tournament_view`): use the `or 50` fallback
   only when the value is `None`, so a genuine `0` reputation/CPI is shown, not 50.
- Tests added: `test_tournament_dynamics_core` (non-numeric leaf ignored; fan-curve
  floor/overflow/zero-scale), `test_captain_review` (manager-resolve failure doesn't
  poison the transaction). Dynamics+review+core+ui suites → **92 passed**. Baseline
  regression unchanged (3 failed / 84 passed). Do NOT merge.

### PR #555 review follow-up — third micro-batch (DONE, this session)
CodeRabbit's full review of `b8a13385` posted 2 new "quick win" findings, both
about code/tests the second batch itself added (CI check-suite completed clean,
PR still mergeable). Both fixed:
1. **Fan-curve `taper_ref=0` edge** (`_fans_from_points`): the overflow
   short-circuit from batch 2 returned `fc["min"]`, but with `taper_ref=0` the
   span is always 0 so the curve is constant at `base`. Now returns
   `max(fc["min"], fc["base"])` for any non-positive `taper_ref` *before* touching
   `math.exp` (so it can neither mis-floor nor overflow). Positive-taper overflow
   path unchanged.
2. **Manager-isolation test strengthened** (`test_captain_review`): the stub now
   triggers a real duplicate-key flush (as its sibling write-failure test does)
   instead of a plain `RuntimeError`, which does not poison a transaction — so the
   test genuinely fails if `_resolve_manager` moves back outside the savepoint.
- Test added: `test_zero_taper_ref_is_constant_base_even_when_exp_would_overflow`.
  Core+review+realpost+postmatch → 71 passed; integration+match_init+ui → 22 passed.
  Flag-off regression intact. Do NOT merge.

### PR #555 review follow-up — fourth micro-batch (DONE, this session)
CodeRabbit's reply thread on `8c10c3bb` surfaced a further divisor-guard gap
(it was rate-limited out of a full re-review, so no new inline findings landed).
Verified and fixed; this is the same bad-config family as the prior points_scale
/ taper_ref guards:
- **Reference-point divide-by-zero** (`normalize_captain_contribution`): the
  `captain_perf` reference points `bat_runs_ref`, `bat_sr_ref`, `bowl_wkt_ref`
  (and `bowl_econ_ref`) are divisors; a `settings_json` override of `0` passes
  `_deep_merge`'s numeric check but raised `ZeroDivisionError`. A new local
  `_ref(key)` helper returns the configured value only when it is numeric and
  **positive**, else falls back to the format default (`DEFAULTS["captain_perf"]`).
- Tests added (`ReferenceDivisorRobustnessTests`): a zeroed divisor set and a
  negative divisor both fall back to defaults (no raise; score == default-config
  score). Core+realpost+postmatch+review → 73 passed; match_init+integration+ui
  → 22 passed. Flag-off regression intact. Do NOT merge.
- **Follow-on (same commit series):** CodeRabbit noted the `points_scale<=0`
  guard fell back to `1.0`, which avoids the crash but massively inflates fan
  gains vs. the default `800.0`. Now falls back to `DEFAULTS["fans"]["points_scale"]`
  (and guards non-numeric). `test_non_positive_points_scale_falls_back_to_default_scale`
  asserts a 0 / negative scale yields the same result as the default scale.

### PR #555 review follow-up — captain-review transaction hardening (DONE, this session)
CodeRabbit flagged two remaining transaction-boundary gaps in the review
persistence (both PostgreSQL-specific poisoning risks):
1. **Pre-write queries unguarded.** `_review_enabled()` (Tournament + config
   SELECTs) and the per-team `session.get(TournamentTeam, …)` ran *before* the
   per-side savepoints, so a failed query there could poison the outer
   post-match transaction. Both `persist_reviews` and `persist_reviews_unavailable`
   now wrap their whole body in an **outer** `session.begin_nested()` (with the
   per-side savepoints nested inside), so any pre-write DB error rolls back to
   that savepoint and the match-result commit still succeeds.
2. **`_resolve_manager` swallowed DB errors.** Its internal `try/except` hid a
   poisoned transaction behind the later `_upsert` flush. Removed — a lookup
   error now propagates to the per-side savepoint, which rolls back cleanly.
- Tests added (`test_captain_review`): `test_pre_write_db_failure_is_contained_by_outer_savepoint`
  (a real duplicate-key flush in the pre-loop region → outer commit still
  succeeds, no rows left behind) and `test_resolve_manager_propagates_db_errors`
  (a `.query()` that raises propagates, not swallowed). captain_review + the four
  dynamics suites → green (76 passed across core/match_init/ui/captain_review).
  Flag-off regression intact. Do NOT merge.

### PR #555 review follow-up — Mini App zero-value parity (DONE, this session)
Codex's review of `88c1a38` flagged (P2) that the webapp payload builder still
had the `or 50` zero-bug I'd fixed in the Telegram renderer — so the two surfaces
disagreed on a genuine `0`. Fixed `services/tournament_webapp.py::_team_dynamics_payload`:
`cpi` and `reputation` now use an explicit `is not None` check (50 only when
None), matching `cl_tournament_view`. Added
`test_payload_preserves_zero_cpi_and_reputation`. UI + webapp suites → 19 passed.
- Codex's other P2 (rebuild XI-continuity `unity_input_json` of *subsequent*
  fixtures when an earlier result is retracted) is the already-tracked
  deferred reversal/correction item — a larger admin-flow change, left deferred.

Note (CI/reviewers): chatgpt-codex review is failing on the account's Codex
usage limit (infra/billing, not a code defect); CodeRabbit hit its free OSS
review rate limit (resets ~hourly). Third-party `check_suite.completed` is clean
on each head. PR mergeable; `main` was merged forward (merge commit `4b53ab38`,
AI_HANDOVER.md keep-both; code auto-merged).

### Baseline (taken before any change, on 58af3d1)
- `pip install -r requirements.txt --ignore-installed blinker`; `pip install pytest
  "pytest-asyncio<1"`; run with `--asyncio-mode=auto`.
- `pytest tests/test_tournament_rounds_and_sim.py tests/test_parallel_tournaments.py
  tests/test_knockout.py tests/test_match_handover.py tests/test_webapp_tournament.py`
  → 3 FAILED, 84 passed. The 3 failures are all `test_match_handover.py` and are the
  KNOWN cross-suite pollution (CLAUDE.md): `test_match_handover.py` passes 14/14 alone.
  So baseline = green modulo that documented pollution.

### Phase 1 — Schema + feature flags (DONE, committed)
- `models.py`: added to `TournamentTeam` the derived caches `morale`(50), `unity`(50),
  `campaign_momentum`(0), `cpi`(50), `captain_roster_id`, `captain_player_id`; added
  `Tournament.dynamics_enabled`(bool, default false). Added 5 fact tables
  (`TournamentTeamDynamicsEvent`, `CaptainMatchPerformance`, `CaptainDecisionReview`,
  `ClubProfile`, `ClubLedger`) each with a UNIQUE on (team/club, source_match_id) for
  idempotency, plus the single-row `TournamentDynamicsConfig` (master + sub switches +
  settings_json).
- `database.py`: registered the new models in `init_db`'s import list; added
  `_migrate_add_columns` entries for the `tournaments`/`tournament_teams` columns (new
  tables come from `create_all`). All columns defaulted so existing rows are unchanged.
- Verified: temp-SQLite `create_all` builds all 6 tables + columns; defaults round-trip
  (morale/unity 50, momentum 0, cpi 50, dynamics_enabled False, reputation 50, fans 1000).
  `pytest test_tournament_rounds_and_sim.py test_webapp_tournament.py` → 60 passed.
### Phase 2 — tournament_dynamics core service (DONE, committed)
- `services/tournament_dynamics_config.py`: single-row config mirroring
  `community_config_service` — `DEFAULTS` holds every tunable (match_power caps +
  captain bonus + small-team weights + captaincy band; morale/unity/momentum/cpi/
  captain_perf/reputation/fans curves), merged over `settings_json`; boolean
  columns are the master/sub switches; `get_config()` cached ~5s; `invalidate_cache()`.
- `services/tournament_dynamics.py`:
  - `is_enabled(session, tid)` = global master AND `Tournament.dynamics_enabled`.
  - `normalize_role`, club identity (`club_key_for[_tteam]`, `get_or_create_club`,
    `_tier_for`).
  - `normalize_captain_contribution(role, fmt, ...)` → 0..100, role-/format-fair
    (bowler on wkts+econ, batsman on runs+SR, all-rounder blend; 50 = par).
  - MATCH-INIT: `build_match_snapshot` (frozen, replay-safe) → per-side
    captain role bonus + small-team nudge + captaincy band; `cap_rating_deltas`
    = the SINGLE combined-cap enforcer (positive delta + band-equiv ≤ cap);
    `apply_snapshot_to_xi` (stamps is_captain, adds deltas, preserves card_*);
    `captaincy_multiplier(band, pressure)` for the per-ball hook.
  - FOLDS (pure, ordered, idempotent): `recompute_team_dynamics` (morale/unity/
    campaign_momentum/cpi from fact rows, with recovery-to-neutral + diminishing
    returns + never pinned at 0/100 + streak in-fold); `recompute_club`
    (reputation tier + fans via a diminishing points transform, streak/decay
    in-fold so reversal re-derives; refreshes each ledger row's cached deltas).
  - Momentum normalized by the FULL window so result COUNT matters (1 win mild,
    4 wins strong), distinct from ball-by-ball Match Momentum.
- Added `ClubLedger.facts_json` (new table this session, so no migration delta).
- Tests: `tests/test_tournament_dynamics_core.py` — 33 passed (categories 1,2,5,
  8,9,10,11): captain bonus by role, combined cap ≤ +2, morale (incl. recovery +
  never-pinned + upset), unity (continuity, captain churn, forced-change exemption,
  separate from Chemistry), momentum, CPI (role-fair, neutral start, recency,
  one-game-no-dominate), reputation (slow/tiers/persist/muted-sim), fans
  (diminishing/decline/no-farming).
### Phase 3 — abstract post-match wiring (DONE, committed)
- `tournament_dynamics.py`: added `record_match_dynamics_abstract` (fact rows from
  a settled TournamentMatch — no captain evidence, no XI continuity),
  `record_match_dynamics` (real path; `_state_side_facts` + `_captain_perf_from_state`
  / `_xi_continuity` are DEFENSIVE STUBS to be filled in Phases 4/5), shared
  `_apply_match` (idempotent via UNIQUE; writes event/perf/ledger + folds),
  `reverse_match_dynamics`, and helpers `_match_key` (real match id, else −tm.id
  sentinel), `_event_seq`, `team_strength` (reputation×win-ratio, frozen into facts).
- `tournament_service.py` wiring: `record_manual_result(simulated=False)` now sets
  `is_simulated` from the flag and calls `record_match_dynamics_abstract` (wrapped,
  never fails the result); `simulate_fixture` passes `simulated=True`;
  `_retract_simulated` and `delete_tournament_match` call `reverse_match_dynamics`
  BEFORE match_id is cleared.
- Tests: `tests/test_dynamics_postmatch.py` — 9 passed. Idempotency (double-record
  no-op, exactly one event/side), restart-safe re-fold is stable, delete reverses
  to pre-match state, delete-one-of-many re-folds remaining, tie/no-result
  policies, manual win grows fans but /tsim does not (muted rep), disabled
  tournament records nothing / no cross-tournament bleed.
- Regression: tournament_rounds_and_sim + parallel + knockout + qualification →
  68 passed (flag paths unchanged when off; abstract recording only fires when a
  TournamentDynamicsConfig row has enabled=True AND tour.dynamics_enabled).
### Phase 4 — match-init wiring (DONE, committed)
- `services/tournament_dynamics.py`: `prepare_match_snapshot(tournament_id, sides,
  ball_format, reserved_fixture_id, is_knockout)` — the handler bridge: owns its own
  session, resolves each side's TournamentTeam (by `challenge_team_id` OR `user_tg_id`),
  reads live morale/unity/cpi, resolves the captain (challenge → `_branding_captain`,
  which mirrors `captain_broadcast_card.match_captain`; then a fallback to the stored
  `TournamentTeam.captain_roster_id`, the ONLY captain a Lets Play side has), detects a
  knockout stage from the reserved fixture, and returns the frozen `build_match_snapshot`.
  Never raises out (returns None). `apply_snapshot_to_xi` already `setdefault`s `card_*`,
  so it is safe on Lets Play dicts that lack them.
- `services/cipl_match.py`: `_make_dynamics_hook(state)` (added earlier) reads the frozen
  band from `state["dynamics"]`, picks the BATTING side by innings (side[0] inn 1,
  side[1] inn 2), and returns a bounded `_mult_hook` (Four/Six/Double up, Dot down,
  Single half-weighted) via `captaincy_multiplier`; None when disabled. Composed into the
  per-ball `_compose_hooks(...)` list.
- `handlers/cipl_play.py` (~:2438, after `playing_captains`) and `handlers/letsplay.py`
  (~:2570, inside the `lpt and not _fixed_guest` branch): build the snapshot in a worker
  thread, `apply_snapshot_to_xi` both XIs in place, set `state["dynamics"]`. Applied
  AFTER `playing_captains` so the existing broadcast-captain behaviour is unchanged; the
  stamp then makes later `match_captain` reads `recorded=True`. Challenge resolves sides
  by `challenge_team_id`; Lets Play by `user_tg_id` (a Lets Play team is a user, no
  ChallengeTeam). Both wrapped try/except — a snapshot failure never blocks the match.
- Tests: `tests/test_dynamics_match_init.py` — 11 passed. Apply (deltas added, card_*
  preserved, is_captain stamped, JSON string keys, disabled no-op); axis partition
  (small-team nudge depends only on morale/unity, captaincy band only on cpi/knockout —
  proves no double-apply); the per-ball hook (None when off, innings→batting-side band,
  bounded within ±width, negative band suppresses scoring); and seeded-replay
  determinism through a REAL `build_cipl_state`+`simulate_over` loop (same rng_seed +
  same global seed + same snapshot → identical innings). NOTE: the T20 bot bowler pick
  and (realism-off) ball outcomes draw from the GLOBAL `random`, not SimRng, so a true
  replay must pin `random.seed` too — the test does.
- Regression (flag off): dynamics core+postmatch+match_init (53) + knockout (6) +
  parallel (7) + rounds_and_sim (49) + lp_tournament (72) + sim_match (13) +
  long_format (138) + tournament_only_service (7) → all passed.
### Phase 5 — real (ball-by-ball) post-match dynamics (DONE, committed)
- `services/tournament_dynamics.py`: filled the Phase-3 stubs.
  - `_captain_perf_from_state`: the captain identity comes from the FROZEN match-init
    snapshot (`state["dynamics"]` side whose `tournament_team_id` matches), i.e. exactly
    who the handover audit + broadcast card recorded — never re-derived. Its scorecard
    line (by `roster_id`) feeds `normalize_captain_contribution` → a CaptainMatchPerformance
    row with `evidence_available=True`. None when no snapshot captain (CPI holds neutral).
  - `_xi_continuity`: `xi_overlap` = fraction of the PREVIOUS fixture's XI retained
    (roster sets read from each match's scorecard, mapped to the team via team1/team2 +
    host/target user), `voluntary_changes` = players dropped, captain_retained/_changed vs
    the previous CaptainMatchPerformance row. None for a team's first match. All from
    recorded data → a replay/correction re-derives it exactly.
  - `_detect_collapse`: all-out (10 down) under 4.5 rpo, from the recorded innings.
  - helpers `_captain_from_snapshot`, `_line_for_roster`, `_user_for_tt_in_match`,
    `_roster_set`, `_previous_match_for_team`.
- `reverse_match_dynamics` now clears BOTH the abstract key (−tm.id) AND the real match_id
  for the fixture (via `source_match_id.in_({...})`). This closes a double-count hole: a
  /tsim fixture is logged under −id, but by replay time it may already be bound to its
  match_id, so the old single-key reverse would miss the abstract rows and the real record
  (under match_id) would double-count. Harmless when only one key has rows.
- `services/tournament_service.py`: `record_tournament_match` calls
  `tournament_dynamics.record_match_dynamics(session, state, tm, simulated=False)` in the
  hooks region (after injuries, before knockout advancement), wrapped try/except like the
  injury block — a dynamics failure never costs the match its result. Abstract (manual/sim)
  path unchanged; the two paths use disjoint keys and the replace flow reverses first
  (`_retract_simulated` → reverse, now both-key).
- Tests: `tests/test_dynamics_realpost.py` — 5 passed. Scorecard → captain perf + CPI up
  for the winner with a big knock; a bowler captain who never batted still scores well
  (role-fair, test category 4); no snapshot captain → no perf row, CPI stays 50; XI
  overlap 1.0 recorded in unity_input across two matches with the same XI; both-key
  reversal clears abstract rows even after a real match_id is bound.
- Regression: dynamics core+postmatch+match_init+realpost (58) + tournament_injuries (50)
  + table_admin (14) + super_over (48) + league_records (50) → all passed (flag off is a
  no-op on the record path).
### Phase 6 — Captain Decision Review (DONE, committed)
- `services/captain_review.py` (new): deterministic, rule-based, no LLM.
  - `capture_decision(state, kind, selected, actor_tg)` appends a compact situational
    fact (kind, phase, innings/over, wickets, chase rrr, bowler rating/category or the
    approach, and the team name) to `state["decision_log"]`. Called from the SINGLE human
    pick choke point `handlers/cipl_play.submit_pick` right after `apply_cipl_pick`, for
    PICK_BOWLER / PICK_BOWL_APPROACH / PICK_BAT_APPROACH. `actor_tg` is the validated
    controlling captain, so attribution follows an accepted handover automatically; bot
    picks never reach submit_pick, so they are excluded by construction.
  - `build_review(decisions, tm, cfg)` → 0..100 from four interpretable rules
    (frontline bowling at the death / in the powerplay, chase intent vs required rate,
    wicket preservation), each 0..100, weighted mean; plus best[]/improve[] and a
    templated summary. Pure — no DB, no RNG, no result mutation → replay-stable.
    `build_review_unavailable(reason)` for no-evidence results.
  - `persist_reviews(session, state, tm)` scores each side, resolves the DOMINANT
    controller (the telegram id that made the most of a side's calls) to a User for
    `manager_user_id`/`manager_name`, and UPSERTS one CaptainDecisionReview row per side
    (idempotent on the UNIQUE). A side with no human decisions → `ai_controlled`
    unavailable. Keyed on the same `match_id`/`-tm.id` sentinel, so
    `reverse_match_dynamics` (already deletes CaptainDecisionReview by key) clears it.
  - `persist_reviews_unavailable(session, tm, reason)` for the abstract path.
- Config: new `decision_review` block in `tournament_dynamics_config.DEFAULTS`
  (frontline_rating, per-rule weights, high_rrr, wickets_in_hand_max, score bands); gated
  by the existing `decision_review_enabled` sub-flag.
- Wiring (`services/tournament_service.py`): `record_tournament_match` calls
  `persist_reviews` right after `record_match_dynamics`; `record_manual_result` calls
  `persist_reviews_unavailable(..., "no_ball_by_ball")`. Both wrapped; neither can alter
  the result.
- Tests: `tests/test_captain_review.py` — 11 passed. Scorer rules (frontline death
  bowling high; part-timers flagged; chase-intent reward/penalty; wicket preservation;
  neutral-only = par-50-with-evidence; unavailable has no score), determinism, and the
  DB path (dominant-controller attribution with a handover stand-in, AI-controlled side
  marked unavailable, reversal clears the rows, idempotent upsert).
- Regression: review + all four dynamics suites + lp_tournament + rounds_and_sim +
  cipl_no_rewind + cipl_launch_recovery + super_over → all passed.
### Phase 7 — UI touchpoints (DONE, committed) — presentation only
- `services/cl_tournament_view.py`: `render_team_dynamics(session, tour, viewer_tg_id)`
  lists every team with a morale/unity meter + word, CPI, momentum, club reputation+tier
  and fans (from ClubProfile), and the previous match's Captain Decision Review line;
  helpers `_dyn_meter`/`_morale_word`/`_unity_word`/`_cpi_word`/`_momentum_text`/
  `_fans_text`. `"management"` added to `VIEWS`; `views_for(tour)` appends it only when
  `tour.dynamics_enabled`; `render()` dispatches it. The render itself re-checks
  `tournament_dynamics.is_enabled` (global master + per-tournament) and prints an "off"
  notice if the master is down, so the tab never lies.
- `handlers/cl_tournament.py`: `"management": "📊 Management"` label + `management` in the
  `_keyboard` tab list. No callback branch needed — `ct_view_callback` accepts any view in
  `ctv.VIEWS`, and `render_studio` returns None for `management`, so it falls through to
  `render()`.
- `services/cl_tournament_rich.py`: `render_blocks` returns None for `management` (HTML
  render only; no block twin to build).
- `services/tournament_webapp.py`: `tournament_payload` adds top-level `dynamics_enabled`
  and, per team (when enabled), a `dynamics` object via new `_team_dynamics_payload`
  (morale/unity/cpi/momentum, reputation/tier/fans, and `last_review`
  {score, summary, manager_name, evidence_available}).
- `handlers/cipl_play.py`: `_captain_review_card_line(session, tm)` builds a one-line
  "📝 Captain Review — <Team> NN/100 · …" teaser (only sides with human evidence; None
  otherwise), appended to the existing `injury_news` string in `_complete_match` so it
  rides onto the post-match card with no `_completion_text` signature change. Admin viewer:
  skipped (optional in the plan; the /ctour Management tab already serves it).
- Tests: `tests/test_dynamics_ui.py` — 7 passed (management tab gating on/off, view renders
  team stats when enabled and the "off" notice when the master is down, `render()` dispatch,
  `_team_dynamics_payload` shape with reputation/fans populated and `last_review` None
  without a review).
- Regression: dynamics_ui + webapp_tournament (11) + tournament_presentation (16) +
  miniapp_ui (2) + cipl_card_rich (28) + tournament_watch (15) + tournament_studio (12)
  → all passed. Flag-off leaves every surface exactly as before (tab hidden, no payload
  key, no card line).
### Phase 8 — integration, determinism, docs (DONE, committed) — FEATURE COMPLETE
- `tests/test_dynamics_integration.py` — 4 passed:
  - **Flag OFF is inert**: a full season writes zero rows in the 4 tournament-scoped
    dynamics tables + no ClubProfile for the tour's teams, and every TournamentTeam cache
    stays at (50,50,50,0). (Counts are tournament-scoped — the module DB is shared and
    committed across tests, so a whole-table count would see other tournaments' rows.)
  - **Flag ON is a pure fold at season scale**: caches move; re-folding every team + club
    reproduces identical values (cold-restart safety).
  - **Full reversal → pristine**: deleting every league fixture clears all fact rows and
    re-folds every team to defaults and every club to reputation=default / fans=base.
  - **Combined-cap invariant end to end**: an extreme enabled scenario (all-rounder
    captain + max morale/unity + captaincy band) never exceeds `combined_cap − band_equiv`
    on any player, any skill.
- Determinism note: the two-identical-seasons idea was dropped — the stock schedule
  generator produced an asymmetric (3-team) RR for a second ad-hoc tournament, which is a
  scheduling quirk unrelated to the fold. Feature determinism is proven by the re-fold
  test (here) and the seeded engine-replay test (`test_dynamics_match_init`). A
  reverse-then-re-record idea was also dropped: re-recording a fixture later legitimately
  captures different team-strength facts (the input changed), so it is not an identity —
  full-reversal-to-pristine is the correct end-to-end property and is asserted instead.
- `docs/tournament-dynamics.md` — documents the enable switches (master + per-tournament +
  sub-flags), the append-log/pure-fold architecture, the bounded (+2.0-capped) in-match
  effect, all 12 systems' mechanics with **every** configurable value in
  `tournament_dynamics_config.DEFAULTS`, the Decision Review rubric, the UI surfaces, and
  how to run the tests.
- **Regression (final)**: all 8 dynamics suites together → 80 passed. The plan's existing
  suites (rounds_and_sim 49, parallel 7, knockout 6, webapp 11, lp_tournament 72,
  long_format 138) → all passed. The documented baseline combined command
  (rounds_and_sim + parallel + knockout + match_handover + webapp) → 3 failed / 84 passed,
  **identical to the pre-feature baseline** (the 3 failures are the known
  `test_match_handover` cross-suite pollution, which passes alone). No new failures.

**All 8 phases complete, committed and pushed to `ccr-a1388484-gk532i`.** The feature is
off by default; enabling needs the global `tournament_dynamics_config.enabled` master
switch AND per-tournament `Tournament.dynamics_enabled`.

## Team logos & captain photos get a storage-channel copy — can no longer be wiped (COMPLETE)

**Goal:** stop an approved team crest and a Captain Broadcast photo ever
disappearing from the scorecard. The operator reported a team logo that "got
wiped — didn't come in the scorecard." Asked for them stored in the storage
channel as a file (PNG), and optionally the GitHub repo.

**Root cause:** both are written straight to `stored_assets` through the
caller's *own* session — `team_logo_service._store` and
`captain_broadcast_branding.store_upload` — on purpose (the "don't open a second
session mid-transaction" rule). But `asset_store.put` is the **only** code path
that mirrors bytes to the Telegram storage channel, and these bypass it. So a
crest/photo had just two copies: the on-disk cache (wiped every deploy) and the
`stored_assets.data` DB column. If that column is pruned/migrated the asset is
gone for good — `asset_store.ensure` falls back to Telegram, but there was no
`telegram_file_id` to fall back to. `mirror_missing_to_telegram` existed but had
**no caller anywhere**, so even the backfill never ran. The docs *claimed* a
third tier the code never produced for these two asset kinds.

**Completed:**
- `services/asset_store.py`: new `mirror_key(key)` — gives one already-stored
  asset its channel copy (reads bytes in one short session, records the
  `file_id` in another, never two at once), idempotent (skips if `file_id`
  already set), best-effort. `mirror_missing_to_telegram` now takes an optional
  `prefix=` to scope a backfill to one durable root.
- `handlers/team_logo.py`: `_approve` captures `approved_key` before the commit
  (so the row can't expire it), then `await _mirror_to_storage(approved_key)` —
  runs `asset_store.mirror_key` via `asyncio.to_thread` so the bounded upload
  never blocks the event loop. `import asyncio` added.
- `admin.py`: the Challenge-team detail handler, after `db.commit()` on any
  `*_broadcast_*` action, calls
  `asset_store.mirror_missing_to_telegram(prefix="data/captain_broadcast/{team.id}/")`
  (best-effort, scoped to that team). `admin_storage()` now passes
  asset-mirror counts; new route **`/storage/mirror`** (`admin_storage_mirror`)
  backfills existing assets, scope = logos / captain / all.
- `templates/admin_storage.html`: new "🛡 Protect uploaded artwork" card with the
  counts and the backfill button.
- `docs/team-logo-approval.md`: "Where the bytes live" now documents the three
  copies and the backfill accurately (it previously overclaimed).

**On the GitHub-repo request:** deliberately NOT done. `.gitignore` explicitly
excludes `data/team_logos/` and `data/captain_broadcast/` with a rationale —
"committing them would mean somebody's uploaded artwork landing in the repo."
The DB + storage-channel pair is the intended durable store. Left for the
operator to decide; flagged in the chat reply.

**Modified files:** `services/asset_store.py`, `handlers/team_logo.py`,
`admin.py`, `templates/admin_storage.html`, `tests/test_asset_store.py`,
`docs/team-logo-approval.md`.

**Tests:** `pip install "pytest-asyncio<1"`, deps via
`pip install -r requirements.txt --ignore-installed blinker`.
- Baseline (before changes): `python -m pytest tests/test_asset_store.py
  tests/test_team_logo_approval.py tests/test_captain_broadcast.py
  --asyncio-mode=auto -q` → **73 passed, 1 skipped**.
- After: **77 passed, 1 skipped** (4 new in `CallerSessionMirrorTests`:
  `mirror_key` sets the file_id, is idempotent, prefix-scoped backfill, unscoped
  backfill). No regressions.

**Known bugs:** none introduced. The mirror only runs when `STORAGE_CHAT_ID`
(and `BOT_TOKEN`) are set — without storage configured the behaviour is
unchanged (DB + disk only), which is the existing opt-in contract.

**Exact next step (if extending):** the on-approve mirror covers *new* crests;
existing ones need one click of `/storage` → 🛡 Protect uploaded artwork (or a
console call to `asset_store.mirror_missing_to_telegram()`). If an automatic
one-time backfill at boot is wanted, note `sync_on_boot` deliberately avoids
Telegram uploads — add a separate deferred/admin task, not a boot call.

---

## Cross-league team identity isolation (COMPLETE)

**Goal:** stop teams in different leagues that share a name / short name from
resolving to the same squad, branding or stats. Identity is now the immutable
`ChallengeTeam.id`, never a name.

**Root cause:** the challenge/match flow tracked teams by *name* and re-resolved
`(name, league_id)` on every read, where `league_id` came from re-resolving a
league *key* (short_code/command/name). When that league resolution returned
`None`, the code dropped the `league_id` filter and did an **unscoped, global**
`name == team_name` lookup — handing back a same-named team from another league
(its roster, logo, colour, short code). Found in `_query_team_players`,
`_team_short_code` (challenge.py), `_resolve_challenge_team_id`,
`_resolve_team_identity` (cipl_play.py) and `_challenge_team` (card_identity.py).

**Completed so far:**
- New `services/challenge_identity.py` — the single strict resolver. `resolve_team`
  prefers an authoritative `team_id` (validated against the expected league),
  else an exact league-scoped name lookup; **never** an unscoped cross-league
  scan. `team_in_league`, `resolve_league`, `resolve_team_id` helpers.
- `handlers/challenge.py`: `_pin_team_identity` stores `{side}_team_id` +
  `{side}_league_id` the moment a team is selected (interactive callback, vs-bot
  path, CL-Tour launch). `_side_team_id` accessor. `_resolve_team_id`,
  `_query_team_players`, `_team_short_code`, `_league_squad_sizes` now go through
  the strict resolver / prefer the pinned id, and no longer fall back to an
  unscoped name lookup. Multi "back" clears the pinned id too.
- `handlers/cipl_play.py`: `_resolve_challenge_team_id` / `_resolve_team_identity`
  are strict + accept a `team_id`; toss passes the pinned ids. Match state now
  carries `challenge_team_by_user` (user_id → ChallengeTeam.id) for *all* league
  matches, so scorecards/crests/colours/stats resolve by id after serialize +
  restore. `_cipl_challenge_team_id` falls back to it for casual matches.
- `services/card_identity.py`: `_challenge_team` is strict (id-first, else
  league-scoped only); `team_logo_png`/`team_colour` thread `challenge_team_id`.
- `services/bot_xi_builder.py`: `build_league_team_xi` (/lpmulti) resolves the
  team strictly via `challenge_identity` instead of an unscoped name lookup when
  no league id is present. Auction/draft/trade team→ChallengeTeam lookups were
  already league-scoped (verified, unchanged).
- `services/challenge_squad.py` was already FK-first + unambiguous-only; unchanged.
- Admin copy (`admin.py` ~17555) already creates independent team + player ids
  while sharing `source_player_id` (master card) — verified, unchanged.

**Modified files:** `services/challenge_identity.py` (new), `handlers/challenge.py`,
`handlers/cipl_play.py`, `services/card_identity.py`.

**Known bugs (pre-existing, not from this work):**
- `tests/test_challenge_league_commands.py::CiplXiHybridTests::test_picker_blocks_tick_the_rules_the_text_ticks`
  fails on a clean checkout of this branch (verified before any edit). Asserts a
  checkbox block count; unrelated to identity resolution.

**Test results:** baseline (pre-change) on the identity-relevant suite =
`1 failed, 184 passed` (the failure above). After all changes so far = identical
`1 failed, 184 passed`, i.e. no regressions. Command:
```sh
pip install "pytest-asyncio<1"; pip install -r requirements.txt --ignore-installed blinker
python -m pytest tests/test_cipl_multi_league.py tests/test_challenge_data_import.py \
  tests/test_challenge_squad.py tests/test_cipl_duplicate_picker.py \
  tests/test_ciplbot_team_pick.py tests/test_challenge_league_commands.py \
  tests/test_retention_previous_squad.py tests/test_live_event_cipl_parity.py \
  tests/test_cipl_launch_recovery.py --asyncio-mode=auto -q
```

**Also done since:**
- `templates/admin_challenge_data.html`: team-detail page shows league name /
  league id / team id + a scope note.
- `tools/audit_challenge_identity.py`: read-only audit (duplicate league keys,
  cross-league shared names, dangling players, contaminated saved XIs, legacy
  tournament entries → repairable vs needs-reselection). Repairs nothing.
- `docs/cross-league-team-identity.md`: full root-cause report, fix design,
  audit, requirement checklist, test results.
- Tests extended in both named files; audit smoke test added.

**Final test results:**
- Identity suite: `1 failed, 184 passed` → unchanged after the fix; the one
  failure (`test_picker_blocks_tick_the_rules_the_text_ticks`) is pre-existing.
- New tests: `tests/test_cipl_multi_league.py` 26 pass; `tests/test_challenge_data_import.py` 19 pass.
- Broader curated run (live-event parity, cipl card/impact/drama/rewind/rating/
  approach, lpmulti, super-over squad, rcpl, multi-auction, letsplay rich):
  346 passed.
- Two PRE-EXISTING failure sets, both confirmed independent of this work:
  1. `test_picker_blocks_tick_the_rules_the_text_ticks` (fails on clean branch).
  2. `tests/test_match_handover.py` 3 tests fail only in a *combined* run (the
     `_module_swap` cross-suite pollution CLAUDE.md documents); the file passes
     alone (14 passed), and the combined failure reproduces with only
     pre-existing test files, so it is not caused by these changes.

**No data migration:** `ChallengePlayer.team_id` and `UserTeamLastXI.team_id`
are already id-based FKs, so stored rows were never contaminated — only the
transient name→team resolution was. Nothing is reset/deleted/rebuilt.

**Canonical reference added (follow-up request):** a human-readable squad address
whose ids are the identity — `IPL#7/SRH#42`. `services/challenge_identity.py`
gains `canonical_ref`, `parse_ref`, `resolve_ref`, `looks_like_ref`. Admin team
search (`challenge_squad.matches`) and the squad import (`TEAM NAME` column)
accept it; the import resolves to the exact team in the current league and
rejects a reference to another league's team. The admin team-detail page shows
the reference. Rename-proof and collision-proof because only the `#<id>` tokens
resolve. Tests added to both named files.

**Next step:** none required for this task. If an operator wants to clean flagged
rows, run `python tools/audit_challenge_identity.py` against production and act
on its "need reselection" / "contaminated saved XIs" lists manually.

---

## Telegram bot startup hotfix

- Reproduced the reported silent bot on main at `8b5f4af`. The admin `/health` returned HTTP 200 while Telegram startup crashed before polling. Tournament Intelligence added a handler that referenced `filters` before a later function-local import assigned it.
- `bot.py` uses the existing module-level `MessageHandler` and `filters` imports for the affected handlers. Handler filters and groups are preserved. `tests/test_bot_startup.py` starts the bot against a disposable SQLite database and checks that handler registration reaches polling with the Tournament Intelligence text handler present.
- The new startup test failed on `8b5f4af` with `UnboundLocalError`. After the fix, `DATABASE_URL=sqlite:// ADMIN_SECRET=startup-test /workspace/CCM26/.venv/bin/python -m pytest -q --asyncio-mode=auto tests/test_bot_startup.py tests/test_bot_menu_commands.py tests/test_database_startup.py tests/test_forward_broadcast.py tests/test_tournament_intelligence.py` passed all 55 tests. A startup smoke test using a stubbed Telegram API also reached `getUpdates` and sent a reply to `/start`.
- Deploy the hotfix to the primary Render bot service, then confirm the live startup log reaches polling and that the Telegram bot answers `/start`.

## Handover follow-up on `2028ec7`

- Checked the pending auction entries against GitHub. Paused owner trading is on main in `0f2947e`. Auction Intelligence phases 3–5 shipped in PR #550.
- Updated the `/rcl` entry in `BOT_COMMANDS.md` for current Live Event routing. The repository has no generator for that reference.
- A fresh PostgreSQL 16.2 schema from `2028ec7` failed with `auction_intel_enabled is of type boolean but default expression is of type integer` in the Live Event integration suite. `models.py` now uses a Boolean SQL default, consistent with the existing startup migration in `database.py`.
- `services/event_studio_stats.py` now passes the archived hat-trick count to the shared player-stat accumulator. Older bowling lines with insufficient evidence retain an unknown count. This repairs event statistics and the Honour Board path that runs during fixture settlement.
- The SQLite baseline on `2028ec7` passed 123 cases and failed six across the resolver, parity, registration, competition and statistics suites. Three statistics cases raised a missing-argument error. Three resolver fixtures predated the global participation guard. `tests/test_match_resolver.py` now checks that guard and explicitly seeds the two legacy conflict scenarios. `tests/test_live_event_statistics.py` checks both recorded and unknown hat-trick counts.
- `DATABASE_URL=sqlite:// ADMIN_SECRET=handover-local-test /workspace/CCM26/.venv/bin/python -m pytest -q --asyncio-mode=auto --tb=short tests/test_match_resolver.py tests/test_live_event_statistics.py` passed all 59 tests after the fixes, including two headless Chromium cases.
- `config/odi_v2.json` and `engine/realism/odi_v2.py` pin lower-order wicket relief for new ODIs. The previous settings still apply to saved matches. `tools/calibrate_odi_approach.py` reports lower-order exposure and dismissals. `docs/odi-v2-validation.md` records the development data, commands and results.
- The matched 256-fixture runs reduced first-innings lower-order dismissals from 9.23% to 7.00% of balls faced and first-innings all-outs from 190 to 179. The independent 160-fixture neutral run passed every historical tolerance and recorded a 5.47% first-innings lower-order dismissal rate. All three simulations had zero legality or reconciliation errors.
- The ODI baseline on `2028ec7` passed 172 cases and failed `test_bot_difficulty_reentry_creates_a_real_odi_draft`. The test double could not accept the busy guard's `include_events` keyword. `tests/test_odi_approach.py` now verifies the keyword, and `tests/test_odi_engine_v2.py` verifies that the correction is pinned and preserves rating order.
- The full SQLite Live Event rerun passed 129 tests. The six headless Chromium cases also passed on the final code. The consolidated ODI, simulation, and Tournament Intelligence rerun passed 174 tests with Hypothesis available on `PYTHONPATH`.
- The disposable PostgreSQL 16.2 rerun passed 123 tests. It used the SQLite suite command below with `CCM26_EVENT_TEST_POSTGRES` pointed at a private PostgreSQL socket and `-k 'not miniapp and not mobile_and_desktop and not chromium'` appended. Initialize the disposable cluster with UTF-8 so PostgreSQL can read emoji from JSON columns.
- Staging deployment is the next operational step. Use a staging event to verify native Telegram rendering, the Tournament Intelligence rollout and its historical data coverage.

```sh
export DATABASE_URL=sqlite:// ADMIN_SECRET=handover-local-test
python -m pytest -q --asyncio-mode=auto --tb=short -o faulthandler_timeout=35 \
  tests/test_match_resolver.py tests/test_live_event_cipl_parity.py \
  tests/test_live_event_gameplay_registration.py tests/test_event_competitions.py \
  tests/test_live_event_statistics.py
python -m pytest --asyncio-mode=auto -q --tb=short tests/test_odi_engine_v2.py \
  tests/test_odi_approach.py tests/test_sim_long.py tests/test_final_over_drama.py \
  tests/test_tournament_intelligence.py
```

## Tournament Intelligence integration into main

- Transplanted the opt-in upgrade from `e325760` onto current main at `58af3d1` on the owner's request. Preserved the existing Mini App registration, stage navigation, and command menu behavior. All intelligence modules default to off.
- `admin.py`, `bot.py`, `models.py`, and the tournament templates wire the new settings, signed Mini App views, Telegram commands, and additive tables. The tournament intelligence, coordination, franchise, history, pulse, query, scenario, and spectator services and the Mini App script implement the opt-in features. The hub, coordination, and progress use published Tournament Studio stages. ODI analytics use the engine's phase boundaries and verified delivery order. The settings page and coverage limits are documented in `docs/tournament-intelligence.md`.
- On `58af3d1`, the qualification, season archive, schedule, Mini App tournament API, and bot menu baseline passed 51 tests. The Tournament Studio and long-format baseline passed 150 tests. The integrated tree passed 223 tests with `/workspace/CCM26/.venv/bin/python -m pytest --asyncio-mode=auto -q --tb=short tests/test_tournament_intelligence.py tests/test_qualification.py tests/test_season_archive.py tests/test_league_schedule.py tests/test_tournament_miniapp_ui.py tests/test_webapp_tournament.py tests/test_bot_menu_commands.py tests/test_tournament_studio.py tests/test_long_format_matches.py`. The tests used an isolated SQLite `DATABASE_URL`, a test-only `ADMIN_SECRET`, and normal asyncio socket access. JavaScript syntax, Python compilation, and Git whitespace checks passed.
- Tournament Studio forecasting displays uncertainty while its stage-specific ranking and qualification rules remain unmodeled. For staging rollout, run normal database startup and enable the desired modules on a staging tournament through Tournament Intelligence. Check Telegram delivery and historical source coverage there before enabling the same modules on a live tournament.

## ODI V2 integration into main

- Integrated ODI branch `1e5e99b` with main at `f972c5f` on the owner's request. The merge preserves the newer Tournament Studio and auction commits. ODI V2 remains the default code path for new ODI matches, and the settings snapshot stays pinned for existing games.
- The baseline command `/workspace/CCM26/.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_final_over_drama.py tests/test_live_event_cipl_parity.py tests/test_long_format_matches.py tests/test_tournament_studio.py` passed 201 tests on `f972c5f`. The merged tree passed 255 tests with `PYTHONPATH=/tmp/ccm26-odi-main-deps` and the same command plus `tests/test_odi_engine_v2.py tests/test_sim_long.py tests/test_event_studio.py::test_official_odi_pins_reference_and_finishes_fifty_over_state`. The temporary directory supplied Hypothesis. JavaScript syntax and Git whitespace checks passed.
- Lower-order survival was recalibrated in the handover follow-up above. The remaining mixed-sample all-out finding is tracked in `docs/odi-v2-validation.md`.

## ODI Approach match parity

- New and resumed V2 Approach matches use the same manual controls through their ODI scoring windows. `handlers/cipl_play.py` now uses the shared ball-by-ball final-over presentation for a live V2 chase. `services/cipl_picks.py` keeps plans locked between persisted deliveries. The final-over parity test verifies both the ordinary path and the Live Event broadcast path.
- `engine/realism/odi_v2.py` and `services/odi_approach.py` share the repetition rules with captain feedback. The Telegram and Mini App controls show the current one of ten ODI scoring windows. `services/odi_analytics.py`, `services/crickidex_arena.py`, and the Mini App renderers limit private in-play analyses to the viewer's own plans, with the appropriate side in each innings. Completed bot matches retain full post-match review.
- With `PYTHONPATH=/tmp/ccm26-odi-python`, the command `/workspace/CCM26/.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_odi_engine_v2.py tests/test_final_over_drama.py tests/test_live_event_cipl_parity.py tests/test_cipl_card_rich.py` passed 92 tests and 29 subtests. The sandboxed asyncio runner stalled waiting for a thread wake-up; the same command completed with normal wake-up sockets outside that sandbox. The same group on base `7694cf8` passed 86 tests and failed the stochastic `test_boundary_and_wicket_media_are_carried` when its over contained neither event. It also passed 29 subtests.
- Sixteen mixed and four adaptive seeded 50-over ODI match signatures matched base `7694cf8` exactly. A 390-pixel Chromium fixture verified the ODI stage, read-warning rule, private approach analysis and local chart switching. JavaScript syntax and Git whitespace checks passed.
- The development branch contains the new presentation and privacy behavior. The remaining scoring calibration finding and rollout notes are in `docs/odi-v2-validation.md`.

## ODI V2 default selection

- The owner requested V2 as the default after reviewing the opt-in rollout. `engine/realism/odi.py` and `.env.example` now default `CMU_ODI_V2_ENABLED` to `1`. Set it to `0` to select the previous engine for new matches. Interactive entry still uses `CMU_ODI_APPROACH_ENABLED`. Saved matches retain their pinned settings.
- `engine/sim/match.py` owns the standalone default for both `/sim ODI` and the CLI. `services/sim_long.py` relies on that selector. Updated the environment example, ODI and calibration docs, and tests for CLI, live state, tournament and league defaults.
- Baseline before this change was 320 passed and two failures. After the default switch the same group passed 321 tests and reproduced the same two failures, `test_bot_difficulty_reentry_creates_a_real_odi_draft` and `CiplXiHybridTests.test_picker_blocks_tick_the_rules_the_text_ticks`. Command, with `PYTHONPATH=/tmp/ccm26-odi-python`: `/workspace/CCM26/.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_odi_engine_v2.py tests/test_odi_approach.py tests/test_sim_long.py tests/test_long_format_matches.py tests/test_challenge_league_commands.py tests/test_event_studio.py::test_official_odi_pins_reference_and_finishes_fifty_over_state tests/test_event_studio.py::test_venue_countries_narrow_the_draw_and_odi_keeps_its_reference_pitches`.
- After moving selection to the standalone engine, `PYTHONPATH=/tmp/ccm26-odi-python /workspace/CCM26/.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_sim_long.py tests/test_sim_engine.py tests/test_rain_interruption.py tests/test_rain_dls.py tests/test_odi_engine_v2.py` passed all 161 tests.
- Verified CLI selection with `python -m tools.sim_match --format ODI --seed 7 --no-commentary --summary-only --json /tmp/ccm26-odi-default-result.json` with the flag unset, and the same match with the flag set to `0`. The output reported V2 in the first case and the previous standalone engine in the second.
- For rollout, use the development branch and check whether the target environment already pins the rollback flag to `0`. The existing mixed-sample all-out finding remains documented in `docs/odi-v2-validation.md`.

## ODI Engine V2 development checkout

- Base `f90dabb`. Work is on `codex/odi-engine-v2` inside `/workspace/CCM26-ODI-V2`.
- Implemented the opt-in deterministic probability model, eight pitch profiles, chronological reference builder, pinned settings, interactive and standalone adapters, captaincy integration, projections, Telegram advice and Mini App analytics. See `docs/odi-engine-v2.md` for locations and reproduction commands.
- Baseline before edits was 107 passed and 1 failed with `python -m pytest --asyncio-mode=auto -q tests/test_odi_approach.py tests/test_realism_reliability.py tests/test_realism_deterministic.py tests/test_realism_ai_parity.py tests/test_bot_tactics.py`. The same pre-existing `test_bot_difficulty_reentry_creates_a_real_odi_draft` failure remained on rerun.
- A focused Hypothesis run using `PYTHONPATH=/tmp/ccm26-odi-python` passed the first five V2 tests. The concurrency and DLS cases passed in the completed suite.
- Seven V2 property and integration tests passed. The independent standalone and rain group passed all 91 cases. A mobile Chromium fixture verified the local chart distribution and metric switching. The 160-match frozen V2 neutral simulation passed the provisional comparison against the 2025–2026 holdout.
- ECharts now adds a projection view and bowling-spell groupings. The calibration tool can compare all eight surfaces with matched XIs and Balanced intents.
- Official Live Events originally rejected the V2 engine ID. The adapter now validates either version against the pinned settings at start and delivery. The parameterized official fixture completed on V1 and V2, including replay after rollback. Eight V2 tests, 177 broad focused regressions and two subtests passed. The measured pitch envelopes and the holdout, tactics, and shortened reports are committed.
- The Approach Mini App module timed out after eight cases at both the base and development commits. The mobile browser fixture checked the V2 analytics separately. The calibration summary now includes rarity bands, averages and strike rates.
- Both large simulations finished. V1 completed 10,000 neutral fixtures and V2 completed 10,000 mixed fixtures, each with zero recorded legality or accounting errors. The full reports and the detailed paired 256-match samples are committed. The V2 mixed all-out frequency and known upstream regression gaps are recorded in the validation report.
- For release work, recalibrate all-out and lower-order survival with a fresh development split, then repeat the independent historical and matched simulation gates. The implementation and evidence are in `docs/odi-engine-v2.md` and `docs/odi-v2-validation.md`.

# AI handover

## `/aunpublish` + admin add/remove player (DONE, committed)

Branch `ccr-73560f8f-jq35fg`. User ask: undo a publish and reopen the auction;
add/remove any player for any team (adding takes a price); add new commands to
adminhelp.

**Completed work:**
- **`services/auction_service.py`**: new `unpublish(session, season, *, by_tg_id)`
  — mirror of `publish_to_league`. Clears `published_at`, sets status → `PAUSED`
  (the universal editable state — every roster/pool helper requires SETUP/PAUSED;
  COMPLETED is editable nowhere), leaves the Challenge League intact
  (non-destructive; publish is idempotent). Auction-mode only (`require_auction_mode`
  blocks drafts). Also **relaxed `publish_to_league`'s gate**: it now republishes a
  reopened auction (status PAUSED, non-draft, no lot on the block) in addition to
  COMPLETED, and sets status back to COMPLETED on success, so unpublish → correct →
  `/apublish` round-trips cleanly and lands on the normal completed+published
  invariant. Draft publishing stays guarded by its own branch.
- **`handlers/auction.py`**: `aunpublish_handler` (`/aunpublish [confirm]`, bare
  previews via `AUNPUBLISH_WARNING`); `aaddplayer_handler`
  (`/aaddplayer <team> | <player> | <price> [| reason]`, price parsed with
  `A.parse_amount` → lakh, delegates to `auction_management.assign_player`);
  `aremoveplayer_handler` (`/aremoveplayer <team> | <player> [| reason]`, delegates
  to `auction_management.remove_player`, auto-refunds). New `_find_squad_lot` helper
  (finds a signed lot on a team's squad, never guesses). `auction_management`
  imported as `M`.
- **Wiring:** registry rows `aunpublish`/`areopen`, `aaddplayer`/`asignplayer`,
  `aremoveplayer`/`aremplayer`; all six aliases added to `auction_focus.AUCTION_COMMANDS`.
- **adminhelp (`auction_rich.ADMIN_SECTIONS`):** `/aunpublish confirm` in `🏁 The end`;
  `/aaddplayer` and `/aremoveplayer` in `🏛 Teams`.
- Docs: `BOT_COMMANDS.md`, `docs/franchise-auction.md`.
- Tests: `tests/test_franchise_auction.py` — `PublishTests._complete_and_publish`
  helper + 3 unpublish tests (reopens to paused & non-destructive; edit-then-republish
  finalises to COMPLETED; refuses an unpublished auction).
  `tests/test_auction_permissions.py` — three new handlers added to both admin gates.

**Design note (reopen state):** chose PAUSED, not "live". A completed auction has no
lot on the block; LIVE would block the add/remove feature the user asked for in the
same breath (roster edits require SETUP/PAUSED), and resuming a finished auction would
re-run accelerated/autofill (handing out free players). PAUSED is this codebase's
editable state; `/aresume` or `/apublish` is the next step. If the user truly wants
hard-LIVE, it's a one-line change in `unpublish`.

**Test results (this session):**
- `test_franchise_auction.py test_auction_permissions.py test_auction_focus.py
  test_franchise_bot_runtime.py` → **140 passed, 2 failed**; both pre-existing on a
  clean tree (the `details_json` `gender` contract test, and the focus command-set
  test whose missing list is pre-existing draft/analytics commands — the new commands
  are NOT in it).
- Publish-dependent suites (`test_auction_trade`, `test_auction_expansion`,
  `test_franchise_draft_skips_clock`, `test_auction_webapp`) → **214 passed**.
- assign/remove coverage (`test_auction_pool_page`, `test_auction_arena_ui`,
  `test_auction_miniapp_ui`) → **79 passed**.

**Next step (if extending):** none required. Optional: a miniapp/webapp "unpublish"
button mirroring `/aunpublish` (not requested).

## `/afine` — fine a franchise's purse (DONE, committed)

Development branch `ccr-73560f8f-jq35fg`. User ask: the auction bot can grant
money to a team (`/agrant`); add the mirror — a **fine** command — and update the
adminhelp command list.

**Completed work:**
- **`services/auction_service.py`**: added `LEDGER_FINE = "fine"` ledger kind.
  Refactored the body of `correct_purse` into a shared private `_move_purse(...)`
  (same purse invariants, conditional UPDATE, ledger row, log event — behaviour of
  `correct_purse` is byte-identical, verified by the existing suite). Added
  `fine_franchise(session, season, franchise, amount_lakh, *, note, by_tg_id,
  expected_balance)`: takes a **positive** fine amount, writes a **negative**
  `LEDGER_FINE` row, logs `purse_fined`. Rejects ≤ 0 and obeys the same floors
  (never below zero / standing-bid + squad reserve).
- **`handlers/auction.py`**: `afine_handler` — `/afine <team> | <amount> [| reason]`.
  Admin-gated via `_with_auction(..., admin=True)`, reason stored as the ledger note
  (defaults to "Admin fine", capped 200 chars).
- **`services/franchise_bot_registry.py`**: registered `('auction', ('afine',),
  'afine_handler')` after `agrant`.
- **`services/auction_focus.py`**: added `"afine"` to `AUCTION_COMMANDS` (next to
  `agrant`) so focus mode never locks it out.
- **`services/auction_rich.py`**: added `/afine` to the `💰 Money` section of
  `ADMIN_SECTIONS` (the live `/adminhelp` card, also feeds `/commands` search).
- Docs/guides: `BOT_COMMANDS.md`, `docs/franchise-auction.md`,
  `tools/make_auction_guides.py` (Money code block, prose, and section-16 table).
- Tests: `tests/test_franchise_auction.py` — 3 new tests (dock + own ledger kind +
  signed row + note; must be positive; cannot go below zero).
  `tests/test_auction_permissions.py` — `afine_handler` added to both admin-gate
  lists.

**Test results (this session, `--asyncio-mode=auto`, `pytest-asyncio<1`):**
- `test_franchise_auction.py test_auction_permissions.py test_auction_focus.py
  test_franchise_bot_runtime.py test_auction_squad_report.py` → **145 passed, 2
  failed**. Both failures pre-existing on a clean tree (verified by `git stash`):
  `DetailsJsonContractTests::test_the_shared_helper_writes_exactly_what_admin_used_to`
  (a `gender` field in `details_json`, unrelated) and
  `test_auction_focus.py::...test_every_dedicated_auction_command_is_allowed` (a long
  list of pre-existing draft/analytics commands missing from `AUCTION_COMMANDS`;
  `agrant`/`afine` are NOT among them).
- Combined `correct_purse`-dependent run (trade, rtm, draft_autofill, webapp,
  expansion, features, draft_guards, team_import, draft_team_removal) → **462 passed,
  4 failed**. The 4 (`test_franchise_draft_guards.py::
  test_unpublished_draft_trades_cannot_move_players_or_money[*]`) are **pre-existing
  cross-suite pollution** (`tests/_module_swap.py`): identical 462/4 on a clean
  `git stash` tree, and that suite is **46/46 in isolation**.

**Known pre-existing bugs (not this session's):** the two + four failures above.

**Next step (if extending):** none required; `/afine` is complete and wired. A
natural follow-on, if the user wants it, is a miniapp/webapp "fine" action mirroring
the existing `purse` correction branch in `services/auction_webapp.py` (~line 816) —
not requested, so not done.

## Auction Intelligence — Phases 3–5 (ONE combined PR, in progress)

Development branch `ccr-bb2d2702-x4oytm`. Per user decisions: implement **all of
Phases 3–5**, **analytics Telegram-only**, **graphics skipped** this round (its
`graphics` flag stays inert — no admin row, no code). Each module is flag-gated, off
by default, additive; the board, `place_bid`/`validate_bid`/`max_bid_now` and the
timer are untouched. Plan: `/root/.claude/plans/ccm26-franchise-auction-swift-wilkes.md`
("Phases 3–5" section). Built module-by-module, committed + pushed per module; **one
combined PR** opens into `main` at the end.

> **Branch/PR note:** PR #550 (the display refinements) is open and tracks this same
> branch, so until it merges these new commits also appear in #550. At PR time, offer
> the user either (a) merge #550 first so Phases 3–5 form a distinct PR, or (b) accept
> one combined PR. Do not create a second branch without explicit permission.

**Baseline before 3–5:** 412 passed, 1 pre-existing fail (`DetailsJsonContractTests`).
Fixed a latent failure first (committed): `RuleCarryTests` required every new
`AuctionSeason` column to be classified — added `intel_flags_json` +
`featured_seasons_json` to `SEASON_RULE_FIELDS` (`auction_service.py:889`) so a cloned
season carries the intel config forward.

### Module 1 — Franchise dashboard (`dashboard`) — DONE (committed)
- **`services/auction_dashboard.py`** (new, read-only, pure composition): `overview`
  (purse via `purse_summary`, **max bid via `max_bid_now` — the one rule**, avg OVR =
  mean of `squad_ratings`, `overseas_count`), `role_rows` (have/min/max per role via
  `role_counts`/`role_minimums`/`role_maximums`), `best_xi` (top 11 of `squad` by
  rating). Formatters `dashboard_block`/`needs_block`/`bestxi_block` → `(blocks, html)`
  (rich tables + HTML fallback).
- **`handlers/auction.py`**: `import auction_dashboard as D`; `DASH_OFF`, `NO_FRANCHISE`;
  `_dash_command(update, context, builder)` resolves the actor's own franchise via
  `A.franchise_for_actor` (non-owner ⇒ `NO_FRANCHISE`), gates on
  `intel_enabled(season,"dashboard")`, posts through `_view` (which already resolves the
  season in group **or** DM via `_read_season`→`season_for_actor`). Handlers
  `myauction_handler`, `aneed_handler`, `abestxi_handler`.
- **Wiring:** 3 `COMMANDS` rows (`myauction`/`amyauction`, `aneed`/`aneeds`,
  `abestxi`); 3 `command_catalog` lines; `('dashboard','Franchise dashboard','bool',…)`
  in `franchise_bot_settings` intel group; `("dashboard","📋 Franchise dashboard")` in
  `admin.py` `intel_modules`. The admin `intel_flags` POST branch already writes any
  `INTEL_MODULES` key, so no admin-action change.
- **Tests:** `tests/test_auction_dashboard.py` (11 passing) — gate off by default /
  master-off / isolation, overview numbers (max_bid 480 = 500 − 2×10), needs reflect a
  configured role minimum, best XI top-11 by rating, empty squad.
- **NOTE for Module 2:** `/ashortlist` is **taken** (existing preseason auto-pick list,
  `ashortlist_handler` + `auction_preseason`). Strategy room will use **`/atarget`**
  (private notes + max-bid hint, purely informational, never drives picks). Also
  `/aleaderboard` is **taken** — spectator leaderboard (Module 6) needs another name.

### Module 2 — Strategy room (`strategy_room`) — DONE (committed)
- **`models.py`**: new `AuctionTarget` table (season_id, franchise_id, player_id
  nullable, player_name snapshot, note, max_bid_hint_lakh, created_at;
  `UniqueConstraint(season_id, franchise_id, player_id)`). Created by `create_all`
  (new table needs no `_try_add`). Added before the `models_community` import block.
- **`services/auction_strategy.py`** (new): `targets`/`add`/`set_note`/`set_max_hint`/
  `remove`/`clear` (all engine-invisible, idempotent add), `targets_block` → `(blocks,
  html)`. The max-bid hint is a note-to-self, never compared to `max_bid_now`.
- **`handlers/auction.py`**: `STRAT_OFF`, `NO_FRANCHISE_STRAT`, `TARGET_USAGE`;
  `_resolve_target` (AI.resolve → identity/err), `_apply_target_action` (parses
  add/remove/note/max/clear, grammar mirrors `/ashortlist`), `atarget_handler`. This one
  WRITES, so it uses `run_session(get_session, work, commit=True)` + `_reply_rich` rather
  than the read-only `_view`.
- **Wiring:** registry row `('atarget','atargets')`; catalog line; settings
  `('strategy_room',…)`; admin `intel_modules` `("strategy_room","🎯 Strategy room")`.
- **Tests:** `tests/test_auction_strategy.py` (10) — gate/isolation, add/list/remove,
  idempotent add, note+hint upsert, per-franchise privacy, hint sort, clear, block
  builders, and "nothing written to auction state" (no lots/bids, purse/squad untouched).
- **Name note confirmed:** `/atarget` (not `/ashortlist`, which is the existing preseason
  auto-pick list). `/aleaderboard` still taken → spectator (Module 6) will use another name.

### Module 3 — Smart chat (`smart_chat`) — DONE (committed)
- **`services/auction_smart_chat.py`** (new): `route(text)` — anchored regex table →
  `(kind, args)` or None (ignores commands, dot-commands, >80 chars, multiline);
  `answer(session, season, user_id, routed)` runs the matched read and returns
  `(blocks, html)`, an HTML str, or None. Kinds: stats (AI.career_card), compare
  (AI.compare_block), history (AI.history_block), next (current_lot/next_set), mypurse /
  mysquad (franchise_for_actor). Read-only — never writes, never bids.
- **`handlers/auction.py`**: `import auction_smart_chat as SC`; `smart_chat_handler` —
  routes, resolves season via `season_for_chat`, gates on `intel_enabled(…, "smart_chat")`,
  runs `answer` via `run_session` (no commit), replies rich/text/silent, swallows errors
  quietly (ambient).
- **`franchise_bot_registry.py`**: `MessageHandler(filters.TEXT & ~filters.COMMAND &
  filters.ChatType.GROUPS, smart_chat_handler)` at **group=21** (own group, blocks nothing;
  after dot-commands at 11).
- **Wiring:** settings `('smart_chat',…)`; admin `("smart_chat","💬 Smart chat")`.
- **Tests:** `tests/test_auction_smart_chat.py` (11) — router positive/negative, long/multiline
  ignored, gate off by default, stats rich card, silence on unknown, compare/history/purse/squad,
  owner vs stranger, and "answer never writes auction state".

### Module 4 — Analytics (`analytics`, Telegram-only) — DONE (committed)
- **`services/auction_analytics.py`** (new): read-only, all from existing records —
  `spend_leaderboard` (reads persisted purse `total − remaining`, the same figure
  `purse_summary` reports; biggest spender first), `most_expensive(n=5)`, `price_by_role`
  (count/total/avg, dearest avg first), `bargains(n=5)` (rating-per-lakh value; skips free
  buys), `most_contested(n=5)` (non-void bid counts via `func.count`, excludes `is_void`).
  Formatters `analytics_block` (`/aanalytics`) and `records_block` (`/arecords`) → `(blocks,
  html)` with an `_empty` fallback before anything sells.
- **`handlers/auction.py`**: `import auction_analytics as AN`; `ANALYTICS_OFF`;
  `_analytics_command(update, context, builder)` gates on `intel_enabled(…, "analytics")`
  then posts via `_view` (owner-tagged ❌ Close); `aanalytics_handler`/`arecords_handler`.
  Public auction info — no per-franchise authz.
- **Wiring:** registry rows `('aanalytics','aanalysis')`→`aanalytics_handler`,
  `('arecords',)`→`arecords_handler`; `command_catalog` two help lines; settings
  `('analytics','Auction analytics',…)`; admin `("analytics","📈 Analytics")`.
- **Tests:** `tests/test_auction_analytics.py` (13) — gate (off by default / one never
  enables another / master-off), spend leaderboard, most-expensive order, price-by-role,
  bargains + free-buy skip, most-contested excludes void, empty-state and blocks+html for
  both cards. Targeted intel-module run: **110 passed**. Core engine run (bidding + features
  + franchise + settings_ui): **303 passed, 1 pre-existing fail** (`DetailsJsonContractTests`).

### Module 5 — Drama commentary (`commentary`) — DONE (committed)
- **`services/auction_commentary.py`** (new): `classify(session, season, event)` — pure read
  over the auction's own sold rows + the buyer's purse, returns the single most newsworthy
  angle `(category, text)` or None in priority order record → bidding_war → big_sale → bargain
  → purse_low. `line(session, season, event, *, now=None)` adds a per-season cooldown
  (`COMMENTARY_GAP=6s`) + last-category dedup via module-global `_last`; `invalidate()` for
  tests. Thresholds: `MIN_SALES_FOR_CONTEXT=3`, `BIG_SALE_MULTIPLE=2.0`, `BARGAIN_FRACTION=0.5`,
  `BIDDING_WAR_BIDS=8`, `PURSE_LOW_FRACTION=0.1`. Fail-soft to None; never writes/bids.
- **`services/auction_scheduler.py`**: new `_speak_commentary(bot, session, season, event)`
  **gates on `intel_enabled(…, "commentary")` at the top → flag-off does nothing at all** (no
  send, no state); called in `drain_events` right after the `lot_sold` line is sent (one line
  added: `if event.kind == "lot_sold": await _speak_commentary(...)`). The only scheduler-path
  change; off-path is byte-identical (witnessed by the unchanged announcement suites).
- **Wiring:** settings `('commentary','Drama commentary',…)`; admin `("commentary","🎭 Drama
  commentary")`. **No command** (event-driven, admin flag only).
- **Tests:** `tests/test_auction_commentary.py` (16) — gate; each classify category + the
  silent/early/non-sale cases; cooldown + dedup; and the hook (flag-off ⇒ no send AND no
  cooldown state; flag-on ⇒ exactly one line for a newsworthy sale, none for an ordinary one).
  Byte-identical witness: `test_auction_features`/`test_auction_room_ux`/`simulate_finish`/
  `bidding` → **297 passed** with commentary off by default.

### Module 6 — Spectator predictions (`spectator`) — DONE (committed)
- **`models.py`**: new `AuctionPrediction` (table `auction_predictions`) after `AuctionTarget`
  — `id, season_id FK, lot_id FK, user_tg_id BigInteger, user_name, guess_lakh, scored, points,
  created_at`, `UniqueConstraint(lot_id, user_tg_id)`. Created by `create_all` (no `_try_add`
  needed — new table, like `AuctionTarget`). Identity is the guesser's **Telegram id** so a
  spectator needs no `users` row; points are aggregated by GROUP BY (no separate tally table).
- **`services/auction_spectator.py`** (new, isolated): `predict(session, season, lot,
  user_tg_id, guess_lakh, *, user_name)` upserts one guess per (lot, user), refuses once the lot
  is in `LOT_RESOLVED`; `score_pending(session, season)` is **pull, not push** — scores sold
  lots with unscored guesses (closest to `sold_price_lakh` wins, `CLOSEST_BONUS` for the single
  closest), idempotent, writes only this table; `leaderboard`/`leaderboard_block` tally by
  Telegram id. Never touches purse/bids/outcomes.
- **`handlers/auction.py`**: `import auction_spectator as SP`; `SPECTATOR_OFF`, `PREDICT_USAGE`;
  `_display_name(user)` helper; `apredict_handler` (parses amount via `A.parse_amount`, guesses
  on `A.current_lot`, `run_session` commit) and `apredictors_handler` (`score_pending` then
  `leaderboard_block`, `run_session` commit).
- **Wiring:** registry `('apredict',)`→`apredict_handler`, `('apredictors','aguessboard')`→
  `apredictors_handler` (**`/aleaderboard` left untouched** — it's the existing franchise board);
  `command_catalog` two lines; settings `('spectator',…)`; admin `("spectator","🔮 Spectator
  predictions")`.
- **Tests:** `tests/test_auction_spectator.py` (13) — gate; predict upsert + post-hammer refusal
  + **purse/bid untouched**; scoring (sold-only, closest wins, idempotent); leaderboard order +
  empty-state + table. Combined intel + franchise-auction run: **207 passed, 1 pre-existing
  fail** (`DetailsJsonContractTests`).

### Module 7 — Post-auction report & grades (`post_auction`) — DONE (committed)
- **`services/auction_postauction.py`** (new, read-only): `grade_franchise(session, season,
  team, *, field_avg)` composes `auction_squad_report.team_data` into a **labelled-analytical**
  A–F grade — `strength` (0..60, squad avg OVR vs the field) + `completeness` (0..40, minus
  danger warnings / role gaps / squad-size shortfall) → 0..100 score → letter via `_BANDS`
  (A≥85, B≥70, C≥55, D≥40, else F) — with avg OVR, spend, and `reasons`. `grade_all` grades
  every franchise against the shared field average, best first. `grades_block` (`/agrades`) and
  `recap_block` (`/arecap`, reuses `auction_analytics.spend_leaderboard`/`most_expensive`) →
  `(blocks, html)`. Both return a "still running" note unless `is_complete(season)`
  (`status == STATUS_COMPLETED`). The grade card states plainly it is analytical, "not a verdict
  on real quality".
- **`handlers/auction.py`**: `import auction_postauction as PA`; `POSTAUCTION_OFF`;
  `_postauction_command` gates on `intel_enabled(…, "post_auction")` then posts via `_view`;
  `agrades_handler`/`arecap_handler`. Public auction info.
- **Wiring:** registry `('agrades','agrade')`, `('arecap',)`; `command_catalog` two lines;
  settings `('post_auction',…)`; admin `("post_auction","🎓 Post-auction & grades")`.
- **Tests:** `tests/test_auction_postauction.py` (9) — gate; stronger squad grades higher;
  "still running" before completion (grades + recap); table + analytical label; squad short of
  the minimum marked down; recap totals + headline buys. Full sweep (all 9 intel suites +
  bidding/features/franchise/settings_ui/room_ux): **489 passed, 1 pre-existing fail**
  (`DetailsJsonContractTests`).

### Phases 3–5 — ALL SEVEN MODULES LANDED
Dashboard, strategy room, smart chat, analytics, drama commentary, spectator, post-auction are
all committed/pushed on `ccr-bb2d2702-x4oytm`, each flag-gated and off by default; `graphics`
stays an inert no-op this round. **New commands:** `/myauction`, `/aneed`, `/abestxi`,
`/atarget`, `/aanalytics`, `/arecords`, `/apredict`, `/apredictors` (`/aguessboard`),
`/agrades`, `/arecap`; plus the event-driven `commentary` (no command) and the `smart_chat`
group listener. Ten `intel_modules` now wired in settings + admin.

### PR — DONE (one combined PR, #550)
The user was offered the split (separate Phase 3–5 PR vs. one combined) and, after the
environment's safety classifier refused the force-push needed to narrow #550 to
refinements-only, chose **one combined PR**. **PR #550** (`ccr-bb2d2702-x4oytm` → `main`, 9
commits) now carries the whole upgrade — its title and body were rewritten to cover the
display refinements **and** all of Phases 3–5. Nothing is pending on the code side.

Housekeeping: a throwaway branch `claude/auction-intel-phases-3-5-179643803715283` (a snapshot
of the 7 Phase 3–5 commits, created while exploring the split) is still on origin — its content
is entirely within #550. It could not be deleted from here (`git push --delete` fails at the
proxy and the REST ref-delete returns 403); delete it from the GitHub UI if desired. No PR is
attached to it.

---

## Auction Intelligence — Phase 1/2 display refinements (PR #550)

Development branch `ccr-bb2d2702-x4oytm`. Additive, under the existing
`historical_stats` module (no new flag); the board, the bidding engine and the one
max-bid rule are untouched. Plan: `/root/.claude/plans/ccm26-franchise-auction-swift-wilkes.md`
("Phase 1/2 refinements" section).

Three refinements from user feedback, all display-only:

1. **Rich-text tables.** `auction_intel.career_card(session, identity, refs=None)` and
   `seasons_card(session, identity, refs=None, season_query=None)` return `(blocks, html)`
   using native `services/rich_message.py` tables — **SEASON STATS** (one row per
   competition) + **TOTAL CMU STATS**. Helpers: `_hrow`, `_row`, `_identity_heading`,
   `_season_tables`, `_total_tables`. HTML fallback kept (`career_block`/`seasons_block`).
   `handlers/auction.py::_stat_view` (renamed from `_stat_html`) returns `(blocks, html)`,
   fail-soft to `(None, html)`; `_stat_command.build` and `stat_callback` now pass `blocks`
   to `AR.send`/`_view` (both already accept `(blocks, html, *markup)`).
2. **Featured competitions.** `AuctionSeason.featured_seasons_json` (Text, nullable;
   `models.py` after `intel_flags_json`; `database.py` `_try_add` beside it). Service:
   `auction_service.featured_seasons(season)` + `set_featured_seasons(session, season, refs,
   *, by_tg_id, by_admin, quiet)` — normalizes via `season_archive._parse_ref`, drops
   deleted refs via `describe_ref(...)[2]`, one `log_event`. `_season_archive()` lazy-import
   helper added (avoids an import cycle). Reader: `auction_intel._grouped_seasons` tags each
   line `line["ref"] = "t:<id>"/"s:<id>"`; `seasons(session, card_ids, refs=None)` caches the
   full list then filters by ref. Admin: `admin.py::admin_auction_detail` adds
   `competition_choices` (new `season_archive.all_competition_choices(session, selected)`)
   and `featured_choices_on`; new `_auction_detail_action` branch `featured_seasons` reads
   `getlist("competition_ref")` behind a hidden `featured_sent` marker;
   `templates/admin_auction_detail.html` gains a `fold("featured-seasons", …)` panel cloning
   the season-link multiselect. Nothing ticked ⇒ show all (today's behaviour).
   **Not** added to the franchise-draft guard list — mirrors `intel_flags` (display config,
   allowed during drafts).
3. **Role-based stats.** `auction_intel._role_shows(role) -> (show_bat, show_bowl)`:
   Bowler→(F,T), Batsman/WK/unknown→(T,F), All-rounder→(T,T). Applied in `compact_line`
   (with a fall-back to whatever data exists so the line is never empty), `_career_body`,
   `_season_bullets`, `career_block`, `seasons_block`, and the two cards. `scout_block` has
   no per-discipline display split (its indices are already role-normalized), so unchanged.

**Modified files:** models.py, database.py, services/auction_service.py,
services/auction_intel.py, services/season_archive.py, handlers/auction.py, admin.py,
templates/admin_auction_detail.html, tests/test_auction_intel.py, docs/auction-intelligence.md,
BOT_COMMANDS.md. No new commands.

**Test results.** `tests/test_auction_intel.py` extended to **42 passed** (new classes:
`SeasonRefAndFeaturedTests`, `RoleGatingTests`, `FeaturedSeasonsServiceTests` — ref tagging,
featured filter + cache isolation, card builders return blocks+HTML, role gating by caption,
`set_featured_seasons`/`featured_seasons` round-trip + unknown-ref drop). Note:
`TournamentPlayerStats.user_id` is NOT NULL (seed a user). Targeted auction run
(intel + scouting + features + bidding + franchise + settings_ui): **368 passed, 1
pre-existing fail** (`DetailsJsonContractTests`, confirmed pre-existing via `git stash`).

**Flags-off invariant:** with `historical_stats` off nothing new appears; with it on and no
featured competitions set, SEASON STATS shows every competition (today's behaviour).

**Exact next step — deliver:** commit to `ccr-bb2d2702-x4oytm` and open **PR #1** into `main`
(not a direct push). After that: PR #2 = Phase 3 Dashboard (`services/auction_dashboard.py`,
`/myauction /aneed /abestxi`, flag `dashboard`) — see the plan's "Phase 3 — Dashboard" section.

---

## Batter roles in Franchise Auction

- `models.py` and `services/auction_roles.py` resolve Batter and Batsman to
  the same squad role in Python and SQL. The stored lot category stays
  available in the original snapshot column.
- `services/auction_service.py` applies the same role to squad limits
  and retention eligibility. `services/auction_preseason.py` and
  `services/auction_webapp.py` accept both labels in role filters.
- `tests/test_auction_squad_warnings.py` covers mixed-role totals and bid
  limits. `tests/test_auction_webapp.py` covers the pool filter.
- On the baseline at `0f2947e`, 144 tests passed with
  `/workspace/CCM26/.venv/bin/python -m pytest --asyncio-mode=auto -q
  -o faulthandler_timeout=35 tests/test_auction_squad_warnings.py
  tests/test_auction_trade.py tests/test_auction_retention.py
  tests/test_auction_simulate_finish.py`. The new squad test reproduced the
  split counts on the original code and passed with the fix.
- With the fix, the same auction suite passed 145 tests. The same command
  with `tests/test_auction_webapp.py tests/test_auction_preseason.py
  tests/test_franchise_draft.py tests/test_franchise_draft_autofill.py`
  passed 146 tests and 224 subtests. Both suites ran outside the sandbox
  to allow worker threads to wake the async test runner.
- Shipped on main in `1f2b7b4`.

## Telegram trades during a paused Franchise Auction

- `handlers/auction_trade.py` lets team owners and co-owners open and manage
  their own trade offers during a pause. Trade buttons check the paused state
  and current ownership of the two franchises on each press. Auction Managers
  still control trade settings and approvals.
- `tests/test_auction_trade.py` covers the owner and co-owner command and button
  flow, including a resumed auction, the wrong side, and manager approval.
  `tests/test_auction_permissions.py` keeps the legacy squad-button checks.
- The same command on the baseline at `500653a` with the new regression test
  reproduced the Auction Managers error in that test. The other 76 tests
  passed.
- From `origin/main` at `500653a`, the verified fix passed 77 tests and 63
  subtests using `/workspace/CCM26/.venv/bin/python -m pytest --asyncio-mode=auto
  -q -o faulthandler_timeout=35 tests/test_auction_trade.py
  tests/test_auction_trade_squad_rights.py tests/test_auction_permissions.py
  tests/test_franchise_command_migration.py`. The command ran outside the
  sandbox because Python worker threads could not wake the sandboxed async
  event loop.
- Shipped on main in `0f2947e`.

## Franchise Auction command reference

- **Completed in the worktree.** Expanded `/adminhelp` and `/ahelp` to cover the
  auction workspace, auction and trade commands, including registered aliases
  and dot shortcuts. The appointment commands are shown to bot admins.
- `services/auction_rich.py` builds the complete rich card and breaks the HTML
  fallback between sections. `services/franchise_bot_registry.py` shares the
  workspace command reference with `handlers/franchise_commands.py`.
  `handlers/auction.py` now names the registered help alias.
- `tests/test_franchise_command_migration.py` checks both renderings against the
  dedicated application's registrations and parses each HTML fallback message.
- **Baseline on `cc9b29e`.** Using `/workspace/CCM26/.venv/bin/python -m pytest
  --asyncio-mode=auto -q`, the help and rich builder tests in
  `tests/test_auction_features.py -k 'admin_help or every_builder_serialises'`
  passed (2). The run for `tests/test_franchise_command_migration.py
  tests/test_auction_focus.py` returned 45 passed and one existing failure.
  `TheCommandSetIsRealTests::test_every_dedicated_auction_command_is_allowed`
  reports missing draft and intelligence entries in `auction_focus.AUCTION_COMMANDS`.
  The combined run including every auction feature test stalled after 26 tests
  and was stopped.
- **Verified after the change.** The same targeted runs returned 2 passed and
  45 passed with the same baseline focus-mode failure. The coverage check
  verified 170 slash command names including aliases for bot admins, 168 for
  auction managers, and 31 dot shortcuts for both. Every HTML chunk parsed
  independently and fit Telegram's limit. `git diff --check` passed.
- **Delivery.** Commit the verified update and push it to `origin/main`, then
  verify the branch contains the commit.

## Auction Intelligence upgrade — Phase 2 (Scouting & Valuation)

Development branch `ccr-bb2d2702-x4oytm`. Additive, flag-gated (`scouting`, already in
`INTEL_MODULES`); the bidding engine, the board and the one max-bid rule are untouched.
Plan: `/root/.claude/plans/ccm26-franchise-auction-swift-wilkes.md` (Phase 2 section).

**Scope:** the **Core (reliable)** metric set — everything composed from already-wired data
(career / seasons / recent form / auction history / the rating base-price ladder). The heavier
per-scorecard "big-match / knockout" splits are deliberately deferred.

**Completed (committed).**
- `services/auction_scouting.py` (**new**): read-only service on top of `auction_intel`.
  Metrics (each returns its `samples` + an `estimate`/`verified` marker, fail-soft): `fair_value`
  (anchor = `auction_service.base_price_for`, blended with recency-weighted past `sold_price_lakh`
  from `AI.auction_history`), `rating_vs_performance` (net-new same-rating peer baseline via
  `master_player_query` + `global_stats_service.aggregate_stats`, cached 30 s), `value_index`
  (off rvp), `form_index` (reuses `form_service` per-innings scoring + `form_label` over
  cross-owner `AI.recent_form`), `consistency` (CV of innings scores), `risk` (composite),
  `hidden_gem` (outperforms peers on a sound sample), `alternatives` (similar by role±rating,
  dedup by base, available-first). Formatters: `scout_block`, `valuation_block`,
  `alternatives_block`. `MIN_INNINGS=5`, `MIN_FORM_GAMES=3`, `MIN_PEER_INNINGS=20`. `invalidate()`
  clears its cache **and** `AI`'s.
- `handlers/auction.py`: `import auction_scouting as S`; `SCOUT_OFF`; `_scout_command` + three
  handlers (`ascout_handler`, `avaluation_handler`, `aalternatives_handler`), mirroring the
  Phase-1 `_stat_command` shape — gate on `A.intel_enabled(season,"scouting")`, empty name ⇒
  player on the block, ambiguous ⇒ ask to disambiguate (text), post via `_view` with ❌ Close.
- Registry/catalog/settings/admin: three `COMMANDS` rows (no new `CALLBACKS`); three
  `command_catalog` help lines; `('scouting','Scouting & valuation','bool',…)` in the
  `franchise_bot_settings` intel group; `("scouting","🔭 Scouting & valuation")` appended to
  `admin.py`'s `intel_modules` display list (the `intel_flags` POST branch already iterates
  `INTEL_MODULES`, no change). No change to `auction_service.py`, `auction_rich.py`,
  `button_access.py`, `handlers/franchise_bot.py` (command-only; `scouting` already wired).

**Modified/new files:** services/auction_scouting.py (new), tests/test_auction_scouting.py (new),
handlers/auction.py, services/franchise_bot_registry.py, services/command_catalog.py,
services/franchise_bot_settings.py, admin.py, docs/auction-intelligence.md, BOT_COMMANDS.md.

**Commands:** `/ascout` (`/ascouting`), `/avaluation` (`/avalue`), `/aalternatives` (`/aalts`).

**Test results.** Baseline (engine + `test_auction_intel`): **420 passed, 1 pre-existing fail**
(`DetailsJsonContractTests`, unrelated). `tests/test_auction_scouting.py` (**new, 23 passed**):
fair value (rating-only / rating+sales — note `AuctionLot` UNIQUE (season_id, player_id), so
seed past sales in separate seasons), rating-vs-performance, value/form/consistency/risk,
hidden-gem (fires only on a sound sample), alternatives (excludes self, dedups versions,
available-first), the "limited sample · estimate" + `NO_RECORD` formatter paths, and the
`intel_enabled(season,"scouting")` gate. Combined run (scouting + intel + engine + stats):
**443 passed, 1 pre-existing fail.** No regressions, no cross-suite pollution (suite calls
`S.invalidate()` in setUp/cleanup — module-global caches keyed by repeating ids).

**Flags-off invariant:** scouting is **command-only** (no board/`auction_rich` change), so with
`scouting` off the board and all other commands are byte-identical to Phase 1.

**Exact next step — deliver:** committed to `ccr-bb2d2702-x4oytm`; per the user's choice, open a
**PR into `main`** (not a direct push). After that, Phase 3 (Franchise Intelligence Centre &
Strategy Room) is the next roadmap item.

---

## Auction Intelligence upgrade — Phase 1 (Foundation + Historical Player Intelligence)

Development branch `ccr-bb2d2702-x4oytm`. Do **not** push to `main`. Additive,
flag-gated upgrade; the existing auction engine is untouched. Plan file:
`/root/.claude/plans/ccm26-franchise-auction-swift-wilkes.md`.

**Design refinement vs the approved plan (flag defaults).** The master switch
`GameConfig.auction_intel_enabled` defaults **True** (framework available; it is
a global kill-switch), while every per-auction module in
`AuctionSeason.intel_flags_json` defaults **False**. A module is live only when
master is ON **and** its per-auction flag is True — so every existing auction
still has all modules OFF (spec's "disabled by default" holds), an admin enables
a module in one place (the per-auction panel), and flipping the master OFF
force-disables everything everywhere at once. The plan text said master default
False; this one-toggle workflow is the only deviation.

**Completed so far (foundation — committed).**
- `models.py`: `GameConfig.auction_intel_enabled` (Boolean, default True,
  server_default "1"); `AuctionSeason.intel_flags_json` (Text, nullable — NULL ⇒
  all modules off).
- `database.py`: `_try_add("auction_seasons","intel_flags_json","TEXT")` +
  `_try_add("game_config","auction_intel_enabled","BOOLEAN DEFAULT TRUE NOT NULL")`
  (after the `countdown_seconds` block). Verified: fresh `init_db` creates both.
- `services/config_service.py`: `auction_intel_enabled: True` in `DEFAULTS`.
- `services/auction_service.py`: `INTEL_MODULES` (10 keys), `intel_enabled(season,
  module)` (master AND per-auction flag; unknown module/None season ⇒ False;
  fails safe), `intel_flags(season)`, `set_intel_flags(session, season, updates,
  …)` (writes one `intel_flags` audit event). Placed after `set_direct_bids`.
- `services/auction_intel.py` (new): read-only façade. `Identity`/`Resolution`
  dataclasses; `resolve` (exact-over-substring, groups by base cricketer via
  `parent_player_id`, returns ambiguous candidates for a shared name), 
  `resolve_for_lot` (lot snapshot for display, master card for stats, name
  fallback when the card was deleted). Readers (plain dicts, 20s TTL cache,
  fail-soft): `career` (wraps `global_stats_service.aggregate_stats` — combined
  across versions or one), `per_version`, `seasons` (grouped sum over
  `TournamentPlayerStats` + `StatsSeasonPlayer`, joined to names), `recent_form`
  (`PlayerFormHistory` across owners), `auction_history` (`AuctionLot` sold rows).
  Formatters (Telegram HTML, `NO_RECORD` when absent): `compact_line`,
  `career_block`, `seasons_block`, `form_block`, `history_block`, `compare_block`.

**Modified files (foundation):** models.py, database.py,
services/config_service.py, services/auction_service.py, services/auction_intel.py
(new).

**Completed — Telegram wiring (committed).**
- `handlers/auction.py`: `AI` import; `/astats`, `/aform`, `/acompare`,
  `/ahistory` handlers; `stat_callback` for the `au_stat_<view>_<suffix>` board
  button/nav (suffix `L<lot_id>` or `P<base_id>`); helpers `_stat_command`,
  `_resolve_identity` (empty name ⇒ player on the block), `_ambiguous_markup`
  (chooser buttons on a shared name), `_ident_from_suffix`. All gated on
  `A.intel_enabled(season,"historical_stats")` → `INTEL_OFF` notice when off.
- `services/auction_rich.py`: `STAT_CB`, `stat_button`, `stat_nav`; a gated
  compact CMU line appended in `lot_caption`; a gated 📊 CMU Stats row in
  `bid_keyboard`. Both no-ops when the module is off (verified).
- `services/button_access.py`: `au_stat_` added to `SHARED_CALLBACK_PREFIXES`
  (read-only, shared like `au_bid_`; stops the extra button from registering the
  shared board card to a command's sender).
- `services/franchise_bot_registry.py`: COMMANDS rows for the four commands +
  `('auction','stat_callback','^au_stat_')`. `services/command_catalog.py`:
  four help lines under 🔨 Franchise Auction.

**Wiring modified files:** handlers/auction.py, services/auction_rich.py,
services/button_access.py, services/franchise_bot_registry.py,
services/command_catalog.py.

**Verified (scratch harnesses):** board OFF ⇒ no CMU line/button (byte-identical);
ON ⇒ line+button; master OFF ⇒ suppressed even with per-auction flag on. Registry
+ catalog + shared-prefix consistent.

**Completed — flag-editing surfaces (committed).**
- `admin.py`: `_auction_detail_action` gained an `intel_flags` branch (reads the
  `intel_sent` marker, builds `{module: _checked(f"intel_{module}", False)}` over
  `auction_svc.INTEL_MODULES`, calls `set_intel_flags(..., by_admin=True)`, logs
  `auction_intel_flags`). `admin_auction_detail` context: `intel_flags`,
  `intel_master_on` (via `auction_svc.intel_master_on()`), `intel_modules`
  (currently just `historical_stats`). `admin_economy`: `auction_intel_enabled`
  added to the `updates` dict with a **hidden-marker pattern**
  (`auction_intel_sent`) so a stale/partial economy save can't silently flip it.
- `templates/admin_auction_detail.html`: a `fold("intel", "🧠 Auction
  Intelligence", …)` panel (form `action=intel_flags`, hidden `intel_sent=1`,
  a checkbox per `intel_modules`, master-off warning).
- `templates/admin_economy.html`: a *🧠 Auction Intelligence* section inside the
  main economy form — hidden `auction_intel_sent=1` + an *Enable* checkbox bound
  to `cfg.auction_intel_enabled`.
- `services/franchise_bot_settings.py`: an `intel` SETTINGS group
  (`historical_stats` bool) + `GROUP_LABELS['intel']`. `handlers/franchise_bot.py`:
  `_setting_action` routes any `INTEL_MODULES` key to `A.set_intel_flags`.
- Both edited templates compile; `admin.py` parses.

**Surfaces modified files:** admin.py, templates/admin_auction_detail.html,
templates/admin_economy.html, services/franchise_bot_settings.py,
handlers/franchise_bot.py.

**Test results.**
- Baseline (pre-change, env per AGENTS.md): `test_auction_bidding.py
  test_auction_features.py test_auction_settings_ui.py
  test_auction_website_settings.py test_global_player_stats.py
  test_card_identity.py test_player_name_display.py` → **353 passed**.
  After foundation + wiring: **353 passed** (same) — no regressions.
- Broad sweep (button_access, permissions, room_ux, admin_controls,
  franchise_auction, rtm) → **224 passed, 1 failed**. The one failure,
  `test_franchise_auction.py::DetailsJsonContractTests::
  test_the_shared_helper_writes_exactly_what_admin_used_to`, is **pre-existing**:
  it fails identically at `HEAD~1` (before any of this work) and touches
  `services/player_query.challenge_details_json`, which this upgrade never
  modifies.
- **Formal suite `tests/test_auction_intel.py` (new): 29 passed.** Self-contained
  (own in-memory SQLite). Covers identity resolution (combined editions via
  `parent_player_id`; two same-name base cards ⇒ `ambiguous`, never merged;
  `not_found`; `identity_from_base` round-trip; `resolve_for_lot` snapshot-for-
  display / master-card-for-stats / name fallback / unknown ⇒ empty snapshot);
  career combined-vs-single + byte-equal to `global_stats_service.aggregate_stats`;
  `per_version`; `recent_form`; `auction_history`; every formatter's no-record
  path **and** populated path; the 20 s cache + `invalidate()`; and the
  `intel_enabled` gate (fresh auction = every module off; enabling one never
  enables another; disable turns off; master-off force-disables all; unknown
  module / None season off; junk keys ignored). NB: a façade-using suite must
  `AI.invalidate()` in setUp/tearDown — the cache is module-global, keyed by
  card-id tuples that repeat across in-memory engines.
- Combined run `test_auction_intel + test_auction_bidding + test_auction_features
  + test_franchise_auction + test_auction_settings_ui + test_global_player_stats
  + test_card_identity` → **421 passed, 1 failed** — the one failure is the
  pre-existing `DetailsJsonContractTests::test_the_shared_helper_writes_exactly_
  what_admin_used_to` (unrelated; touches `player_query.challenge_details_json`,
  never modified here). No regressions, no cross-suite pollution from the new
  suite.

**Known pre-existing:** `tests/_module_swap.py` cross-suite pollution (per
CLAUDE.md); ran suites directly. The `DetailsJsonContractTests` failure above.

**Docs:** `docs/auction-intelligence.md` (new — flag framework, façade, Phase 1
features, enabling, testing, rollback, Phases 2–5 roadmap); `BOT_COMMANDS.md`
(§13 *Auction Intelligence — historical stats* subsection with the four commands).

**Phase 1 status: complete** (foundation + wiring + admin/Telegram surfaces +
tests + docs). Everything off by default per auction; disabling all intel flags
(or the master) restores the original experience.

**Exact next step — Phase 2 (Scouting & Valuation).** New
`services/auction_scouting.py` built *on top of* `auction_intel` (no new stat
math): hidden-gem, rating-vs-performance, consistency, big-match, form/value/risk
indices, similar-player (reuse `player_query` filters), fair-value estimate.
Commands `/ascout`, `/avaluation`, `/aalternatives` in `handlers/auction.py` +
registry + catalog. Gate on `A.intel_enabled(season,"scouting")`; add `scouting`
to `services/franchise_bot_settings.py` intel group and the admin
`intel_modules` list. Enforce minimum sample sizes and label estimates vs.
verified. Own suite `tests/test_auction_scouting.py` + baseline; docs +
handover; commit per step.

## Base-price recalculation + rating-band validation

Development branch `ccr-858afff2-qgcdzg`. Do **not** push to `main`.

**Problem.** Base prices are stamped onto `AuctionLot.base_price_lakh` at pool-build
time (deliberate — editing the ladder must not move live lots). But a pool built under
an old ladder stayed wrong (e.g. 87 OVR at ₹20 L instead of ₹1 Cr). Needed: an explicit,
safe, admin-driven recalculation + proper band validation, without rebuilding the pool.

**Completed work (all tested).**
- `models.py` / `database.py`: new `AuctionLot.base_price_overridden` (Boolean, default
  False) + `_try_add` migration. `set_base_price` (per-player manual edit) now sets it True;
  the bulk recalc clears it on lots it re-prices. Legacy rows read False (nothing was ever
  overridden before the column existed).
- `services/auction_service.py`:
  - `validate_base_price_rules(rules)` → `{ok, covered, issues[], gaps, overlap_ratings}`.
    Blocks (ok=False) overlaps, duplicates, out-of-1..100 ratings, zero/negative prices —
    each issue names the **exact** ratings (`render_rating_runs`, `_rating_runs`). Gaps are
    non-blocking warnings; reversed ranges are swapped silently (matches existing behaviour,
    and `test_a_range_typed_backwards...`). `base_price_for` stays tolerant for already-saved
    configs (backward compat).
  - `recalculate_queued_base_prices(session, season, *, include_overrides=False, apply=False,
    by_tg_id=None)` → report (scanned/updates/updated/unchanged/protected/overrides/gaps).
    Dry-run by default. On apply: only queued `ACQ_AUCTION` lots with no bid and (by default)
    no override; mutates `base_price_lakh`, restamps the floor, **rejects whole** (raises →
    rollback) if the new floor strands any franchise's minimum squad, writes a
    `base_prices_recalculated` audit event. Requires setup/paused. `_recalc_skip_reason` is
    the one-place safety list. `base_price_recalc_history()` reads the audit trail.
- `admin.py`: `price_rules` save now validates (blocks overlap/dup/invalid/non-positive),
  warns if queued lots are now out of date, and supports `and_recalc` (Save & recalculate).
  New actions `preview_base_prices` (session-stashed, fingerprinted preview),
  `recalc_base_prices` (Confirm & Apply, recomputes fresh), `cancel_base_price_preview`.
  Helpers near `_auction_detail_action`. Context: `base_price_validation`,
  `base_price_preview`, `base_price_history`. New actions added to the franchise-draft guard.
- `templates/admin_auction_detail.html` + `static/css/admin_auction.css`: green "All ratings
  covered" / exact-rating warnings (server + live JS), Save / Save & recalculate / Preview /
  Confirm & Apply / Cancel, include-overrides checkbox, before/after comparison table,
  recalculation history.
- `docs/franchise-auction.md`: documented validation + recalc.

**Section 9 (sync):** no base-price cache exists — board, console, pool, sets, bot, Mini App,
previews, searches and exports all read `base_price_lakh` off the lot live; only
`min_base_price_lakh` is derived and it is restamped by the recalc. So no cache to clear.

**Modified files:** models.py, database.py, services/auction_service.py, admin.py,
templates/admin_auction_detail.html, static/css/admin_auction.css, docs/franchise-auction.md;
tests: tests/test_auction_base_price_recalc.py (new), tests/test_auction_pool_page.py (added
`BasePriceRecalcPageTests`).

**Test results** (env per CLAUDE.md: `pip install "pytest-asyncio<1"`; `pip install -r
requirements.txt --ignore-installed blinker`; `--asyncio-mode=auto`):
- New service suite `tests/test_auction_base_price_recalc.py` → **19 passed** (boundaries
  1–100, 86/87/88/90/91, update queued, protect sold/unsold/on-block/bid/retained/override,
  include-overrides, season isolation, reserve-integrity rollback, live-auction refusal,
  idempotent repeat, audit, validation gap/overlap/dup/invalid/non-positive).
- `tests/test_auction_pool_page.py` (incl. new `BasePriceRecalcPageTests`) + recalc suite →
  **95 passed**.
- Broad sweep (admin_controls, bidding, features, preseason, room_ux, retention, season,
  trade, button_access) → **498 passed**. No regressions.

**Known pre-existing:** `tests/_module_swap.py` cross-suite pollution noted in CLAUDE.md; ran
the auction suites directly, which is the relevant scope.

**Exact next step (if continued):** optional — surface the recalc in the Telegram admin
surface (`/arecalcprices`) for parity with the website; not requested (the spec scoped the
controls to the admin website). The service function is bot-ready (`by_tg_id` param).

## /awithdraw — confirmation + duplicate-name button chooser

Development branch `ccr-858afff2-qgcdzg`. Do **not** push to `main` (asked to "commit to
origin main"; refused per CLAUDE.md "Never push to main. No exceptions" — committed to the
development branch instead).

**Problem.** `/awithdraw Sophie Devine` gave no confirmation, and when two players shared a
name (an auction pool keys lots on `(season_id, player_id)`, not name — a base card and a
special "Icon" version share a name but not an id) the old `handlers/auction.py::_find_lot`
either silently withdrew whichever exact match came back first, or on a substring tie raised
"That could be X, Y — type more of the name." The user wanted a button chooser on duplicates
and an explicit confirmation.

**Completed work.**
- `services/auction_service.py`
  - `withdraw_lot`: new guard — withdrawing an already-withdrawn lot raises
    `"… is already withdrawn — /areinstate brings a withdrawn player back."` (was silently
    re-withdrawing + logging a duplicate event).
  - New `withdraw_candidates(session, season, text)`: returns **every** matching lot (exact
    case-folded name wins; else substring), ordered by lot_no. Never guesses between two.
- `handlers/auction.py`
  - `WD_CB = "au_wd_"` prefix. New helpers `_lot_tag` (rating ⭐ + version/category + state),
    `_withdraw_picker` (one owner-tagged 🚫 button per candidate + ❌ Close), `_withdraw_prompt`,
    `_withdrawn_card` (confirmation pointing at `/areinstate <lot_no>`).
  - `awithdraw_handler` rewritten: 0 → error; 1 → withdraw + confirm card; >1 → prompt + picker.
  - New `withdraw_pick_callback`: admin-gated, parses `au_wd_u<owner>_<lotid>`, re-checks the
    lot belongs to this chat's season, withdraws, answers + edits the card to the confirmation.
- `services/franchise_bot_registry.py`: registered `('auction','withdraw_pick_callback','^au_wd_')`.
- `services/button_access.py`: added `au_wd_` to `OWNER_RULES` so `button_access_guard` turns
  away non-owners automatically. (`au_` is already covered by `auction_focus` and NOT in
  `SHARED_CALLBACK_PREFIXES`, so owner enforcement applies.)
- Docs: `BOT_COMMANDS.md` awithdraw row; handler docstring.

**Modified files:** the five above + `BOT_COMMANDS.md`, plus tests.

**Tests added.**
- `tests/test_auction_admin_controls.py::WithdrawServiceTests` (5): candidates for duplicates,
  unique-substring resolve, exact-over-substring, unknown → empty, already-withdrawn refused.
- `tests/test_auction_features.py::WithdrawHandlerTests` (4): single match confirms; shared name
  gives 2 owner-tagged buttons + Close and withdraws nothing yet; pressing one button withdraws
  only that lot (rating-99 Icon) and leaves the 97 queued; unknown name refused.

**Test results** (env: `pip install "pytest-asyncio<1"`; `pip install -r requirements.txt
--ignore-installed blinker`; `--asyncio-mode=auto`):
- Baseline (git stash, pre-change): `test_auction_admin_controls.py test_auction_bidding.py` →
  **129 passed**.
- With changes: `test_auction_features.py test_auction_admin_controls.py test_auction_bidding.py
  test_auction_room_ux.py test_button_access.py test_auction_permissions.py` → **336 passed**.
  New tests alone → **9 passed**.

**Known bugs / pre-existing:** none introduced. Running a whole-tests directory in one process
has cross-suite pollution via `tests/_module_swap.py` (per CLAUDE.md) — ran the auction suites
directly, which is the relevant scope here.

**Exact next step (if continued):** optionally extend the same chooser to the other three
`_find_lot` callers (`handlers/auction.py` ~2338/2971/3283 — e.g. `/arecall`, `/aforce`) which
still raise the "could be X, Y" text on a tie; out of scope for this request, which was
`/awithdraw` only.

## Live Event live-match delivery — group leak + missing milestones (Round 2)

Development branch `ccr-9a872061-wywix2`. Do **not** push to `main`.

Two bugs reported while play-testing a group-hosted tournament fixture played in the bot DM:
(1) the live match — over cards and the interactive batsman/bowler picker — was **mirrored
into the registration group** even though the manager played in their DM; (2) **milestone
messages** (fifty/century/hat-trick/team-100/…) didn't appear, only a boundary "six GIF".

**Bug 1 — group leak. Fix: one line in `services/event_studio_competition.py:fixture_chats`.**
All live-match delivery to a chat flows through `fixture_chats(db, row, room, accounts)`, whose
two callers are the read-only broadcast (`_queue_cards → broadcast.enqueue`) and the
interactive prompt (`handlers/event_competitions.py` `send_timeout_prompt → present_picker`).
For a group-hosted room it returned `{room.chat_id, *subscribed}` — it **force-added the
registration group** on top of the real play surfaces. `subscribed` is the set of setup-picker
receipts (`StudioMatchPicker` with `match_kind in SETUP_PICKERS`), written by `_watch_setup` at
the chat where each captain did setup: their **DM** when they open the fixture in DM
(`chat_id = telegram_id`), the **group** when setup runs in the group. So `subscribed` already
encodes the true play surface(s); the group leak was purely the force-add. Changed to:
```python
if room.chat_id:
    return set(subscribed) or {room.chat_id}   # was: {room.chat_id, *subscribed}
```
DM-played → only the captains' DMs; group-played → the group; no receipts (shouldn't happen at
match time) → falls back to `{room.chat_id}`. Both callers (cards + picker) inherit it. The
private/solo branch (`room.chat_id is None`) is unchanged. Backward-compatible: the gameplay
suite drives setup with `chat_id=None` → group receipts → `subscribed = {group}`, so group-play
keeps broadcasting.

**Bug 2 — missing milestones. Primary cause: stale deploy.** The milestone pipeline is correct
on this branch — `broadcast.over` captures every `milestones.detect(...)` event as a
`milestone:` payload and the media-only pass delivers it via `send_due → fire_event_media`
(which posts `default_milestone_message` text when no clip is configured, `messages_enabled`
defaulting True). The user's bot predates that media-only pass; before it, milestone/boundary
media was only drained by the slow ~20s background sweep and swallowed by the anti-spam window
— exactly "only a six GIF trickles through". **The deployed code needs to be updated to this
branch.** **Latent fragility hardened (real fix):** a `milestone:` payload carried only
`{media, fields}` (no text), so if `fire_event_media` ever returned falsy (transient error) the
milestone was silently dropped. `broadcast.over` now attaches the built-in text under a
**side key `fallback_text`** (NOT `text` — `_reserve` buckets by `payload["text"]` presence, so
`text` would move milestones into the cards_only pass and break the media/cards split), and
`send_due`'s media branch reads `payload.get("text") or payload.get("fallback_text")` and sends
`{**payload, "text": fallback}` only when nothing was sent. A successful or deliberately
suppressed send keeps `fire_event_media` truthy → no double-post.

**Modified files (Round 2):**
- `services/event_studio_competition.py` — `fixture_chats` group-leak one-liner (Bug 1).
- `services/event_studio_broadcast.py` — `over()` attaches `fallback_text=default_milestone_message(...)`;
  `send_due()` media branch reads `text or fallback_text` and promotes it to `text` only for the send (Bug 2).
- `tests/test_event_competitions.py` — `test_dm_played_fixture_broadcasts_only_to_dms_not_the_group`
  (verified to **fail without the fix**: returns `{group, 1000, 1001}`), and
  `test_group_played_fixture_still_broadcasts_to_the_group` (group-play preserved).
- `tests/test_live_event_gameplay_registration.py` —
  `test_milestone_media_falls_back_to_text_when_no_clip_is_sent` (verified to **fail without the
  fix**: nothing delivered), and `test_milestone_media_does_not_double_post_when_the_clip_is_sent`
  (fallback stays silent when the clip/text was sent).

**Test results** (`pytest-asyncio` 0.26.0, Python 3.13):
```sh
python3 -m pytest -q --asyncio-mode=auto tests/test_event_competitions.py \
    tests/test_live_event_cipl_parity.py tests/test_live_event_gameplay_registration.py
```
- **Baseline (HEAD, changes stashed):** `61 passed, 4 skipped`.
- **After Round 1 + Round 2 changes:** `65 passed, 4 skipped` (+4 new tests; no regressions).

**ACTION FOR THE USER: redeploy the `ccr-9a872061-wywix2` branch** — Bug 2's visible symptom
(milestones not arriving) is most likely the stale deploy, which this branch already fixes.

**Next step:** none required. Optional: a MiniApp-vs-Telegram cross-surface delivery test.

## Live Event fixture setup — stale-version Start/toss no-op fix

Development branch `ccr-9a872061-wywix2`. Do **not** push to `main`.

**Problem.** Managers tapping a Live-Event setup button — especially **Start Match**, but
also the toss call/elect — were bounced back to a reopened setup screen ("the fixture
changed, open its latest setup") on **Telegram chat buttons**, in every config (Multiplayer
H-v-H, H-v-AI, Solo). Root cause: every setup button embeds the fixture version at render
time (`handlers/event_competitions.py` `_setup_panel.control()`, ~:419-421 → callback
`ec:setup:<id>:<version>:<verb>:<value>`). In `services/event_studio_competition.py:setup()`
the non-lineup gate (old line 623) required **exact** `version == row.version` for
`coin`/`elect`/`start`, so any legitimate independent opponent action (mark ready, confirm
XI, pick captain) bumped the shared version and made the already-rendered button silently
`return view()` — a dead tap. Lineup actions already tolerated drift via `xi_since`/
`xi_versions`; these three verbs were left on the strict gate even though each already has
its own authoritative guard.

**Fix (three localized edits in `setup()`, no schema/handler/MiniApp change):**
- **A.** Exempted `coin`, `elect`, `start` from the exact-version gate (joined them to the
  `("open","ready")` exemption at the `elif action not in (...)` line). They now rely on
  their own state guards. The MiniApp (`services/event_studio_admin.py:826-831`) and the 3s
  sync worker call the same `setup()`, so they inherit the fix.
- **B.** Made `elect` idempotent: dropped the `toss["decision"] not in (None, value)` clause
  from the raise so an already-decided toss falls through to `view()` instead of raising
  once the version gate no longer swallows it. (Required — proven by existing
  `test_event_competitions.py:70`.)
- **C.** Added a graceful precondition recheck at the top of the `start` branch: if the toss
  isn't decided or not all human XIs are confirmed (e.g. the opponent just re-opened their
  XI), `return view()` instead of letting `_launch` raise, so the captain sees the latest
  valid setup screen. `_launch`'s own "another active fixture" / engine-failure raises are
  kept.

Concurrency is unchanged where it must be strict: `_fixture(write=True)` row-lock serialises
concurrent setup calls; double-start/double-toss are prevented by the status/toss guards (a
second Start reads `status=in_progress` at the `setup()` status check and routes to the live
match); in-play `action()` keeps its strict `studio.Conflict` compare-and-swap. Step 7
recovery (`_open_fixture`: completed→scorecard, `model.state`→live match) is unchanged and
now reached cleanly.

**Modified files:**
- `services/event_studio_competition.py` — edits A/B/C in `setup()` (the version gate, the
  `elect` branch, the `start` branch). No other function touched.
- `tests/test_event_competitions.py` — added module-level `_setup()` helper and two tests:
  `test_stale_start_after_opponent_action_still_launches` (THE regression: a stale Start that
  is still fully confirmed must launch; verified to **fail without edit A/C** via
  `git stash`), and `test_ai_vs_ai_settlement_is_idempotent` (re-running a completed AI-vs-AI
  fixture duplicates no result/performance/contribution/reward/star-claim rows).

**Full re-audit of the 10 requested steps:** Steps 1 (match type by human-manager count via
`FIXTURE_TYPES[len(managers)]`), 2 (Challenge-League presentation reuse), 3 (AI auto-ready +
difficulty), 4 (reuse of existing match presentation / `event_studio_cricket`), 6 (3s
`_refresh_setups` worker over `StudioMatchPicker` receipts), 8 (gameplay via `action`/`_apply`),
and 9 (`_finish` settlement incl. AI-vs-AI stat capture, idempotent) were already satisfied by
existing code and are exercised by existing + the new assertion tests. Steps 5 and 7 are
completed by edits A–C.

**Test results** (Python 3.13; `pip install -r requirements.txt --ignore-installed blinker`
then `pip install "pytest-asyncio<1" pytest`):

```sh
python3 -m pytest -q --asyncio-mode=auto tests/test_event_competitions.py \
    tests/test_live_event_cipl_parity.py tests/test_live_event_gameplay_registration.py
```

- **Baseline (pre-change):** `1 failed, 58 passed, 4 skipped`.
- **After change:** `61 passed, 4 skipped` (58 + 2 new + the previously-flaky media test,
  which passed this run).

**Known pre-existing bug (not this change):** `tests/test_live_event_cipl_parity.py::
test_boundary_and_wicket_media_are_carried` is a seed-non-reproducible flake —
`services/match_drama.py` draws boundary/wicket media from the global `random`, so it fails or
passes run to run. It failed on the baseline run and passed after; untouched by this change.

**Next step:** none required for this fix. Optional follow-up if desired: make
`_launch`'s "a captain already has an active Event fixture" `ValueError` render gracefully as a
setup view too (currently a user-visible message), and add a MiniApp-vs-Telegram cross-surface
stale-button test. Not needed for the reported symptom.

## Community Arena mini-game updates

Development branch `codex/community-mini-game-updates` starts from `6494df4`.

- `services/community_config_service.py`, `services/community_admin_service.py`,
  and `services/community_game_service.py` enforce an inclusive overall rating
  floor of 80 for all six games, including when a legacy setting is lower.
  Higher minimums and the other eligibility filters still apply.
- `services/community_config_service.py` lowers the default Mystery Card blur
  radius from 30 to 24, then to 19 and 16 in the follow-ups. The 20% and 15%
  reductions use the previous radius and round to the nearest whole radius.
  `services/community_game_service.py` and
  `handlers/community_games.py` use that default throughout generation and
  delivery. A failed blur uses the existing text fallback.
- `services/community_game_service.py` and `services/community_rich.py` derive and
  announce the first and last letters of the chosen Wordle surname. The
  announcement shows the surname length and keeps the full answer private.
- `tests/test_community_arena.py` verifies the 79/80 boundary, additional rating
  filters, legacy settings, lighter blur default, and varying Wordle hints.

Verification used the existing virtual environment.

```sh
/workspace/CCM26/.venv/bin/python -m pytest -q --asyncio-mode=auto tests/test_community_arena.py
/workspace/CCM26/.venv/bin/python -m pytest -q --asyncio-mode=auto tests/test_community_arena.py tests/test_card_identity.py
```

The first command passed 28 tests on the pre-change baseline. The second
passed 72 tests and 4 subtests after the updates. An in-memory SQLite smoke
check exercised the Telegram launch handler with a mocked bot. It verified the
Wordle announcement, blurred PNG, and text fallback when blurring failed.
Generated preview cards retained their dimensions and obscured their names.

For the follow-up, the first command passed 30 tests and 2 subtests on
`2128cb1` before the radius change. The second passed 72 tests and 4 subtests
afterward. A mocked Telegram launch sent the radius-19 PNG at its original
dimensions. The comparison at 280 and 474 pixels wide showed the lighter
blur with the sample name still obscured.

For the radius-16 follow-up, the first command passed 30 tests and 2 subtests
on `b01de5c` before the change. The second passed 72 tests and 4 subtests
afterward. The mocked launch sent the radius-16 PNG at its original
dimensions. The sample name remained obscured at both comparison widths.

The remaining check after deployment is to launch Mystery Card and Wordle from
the official group's admin controls and verify the rendering in Telegram.

## Global Live Event participation and Telegram commands

- `services/event_studio_participation.py`, `event_studio_play.py`, and `event_studio_competition.py` use the permanent CMU account and the existing database lock before admitting a manager. The lifecycle reads the official lobby, fixture, and result records. It preserves conflicting historical entries for Event Studio review.
- `models_events.py`, `database.py`, and `services/event_studio_commands.py` add and backfill stable Event IDs, tournament instance codes, and human fixture commands. `bot.py`, the Event Studio Telegram panels, and `static/js/events_hub.js` route and show those commands through the existing tournament and scorecard flows.
- `services/event_studio_fixture_notices.py` and `event_studio_worker.py` send opening notices and optional reminders with durable attempt records. Fixtures already underway at the deadline continue from their official checkpoint. The admin screen shows live participation conflicts and uses the existing audited cancellation and fixture operations.
- Focused verification passed 6 tests in `tests/test_event_studio_global_participation.py` and `tests/test_live_event_statistics_dispatch.py`. The competition, gameplay, entry, deletion, CIPLBOT routing, and CIPL multi-league suites passed 97 tests and 12 subtests with `--asyncio-mode=auto`. The JavaScript syntax check and `git diff --check` passed.
- At deployment, the standard startup migration backfills published records. PostgreSQL and live Telegram delivery still need deployment verification. An accepted Telegram message can be retried if the worker loses its acknowledgment before recording completion.

## Captain Broadcast S6 match summaries

- Tournament Manage now offers Captain Broadcast for Challenge League fixtures.
  The renderer reads the existing tournament and match season numbers. Season 6
  uses the supplied Claim the Crown artwork. Replays use recorded seasons and
  preserve captured branding revisions.
- The Challenge League team editor saves primary and alternate artwork and
  captain portraits in the durable asset store. Portraits use the franchise and
  roster assignment IDs and fall back to a crest or silhouette when unavailable.
- The production template, renderer, and bundled assets live in
  `templates/graphics/captain_broadcast.html`, `static/js/captain-broadcast.js`,
  `services/captain_broadcast_*.py`, and `assets/captain_broadcast/s6/`.
  The existing scorecard delivery path exports 1536 × 864 PNGs and retains a
  supported renderer as a fallback.

The clean `2a6a45e` baseline passed 189 tests and 12 subtests. The final
integration passed 397 tests and 33 subtests using the existing virtual environment
and system Chromium. An authenticated Chromium smoke test exercised team
branding, live portrait framing, and the two-franchise HTML and PNG previews.

```sh
python -m pytest -q --asyncio-mode=auto tests/test_tournament_preferred_pitch_admin.py tests/test_tournament_summary_card.py tests/test_scorecard_delivery.py tests/test_card_identity.py tests/test_fast_summary_assets.py tests/test_tournament_channels.py
python -m pytest -q --asyncio-mode=auto tests/test_captain_broadcast.py tests/test_tournament_preferred_pitch_admin.py tests/test_tournament_summary_card.py tests/test_scorecard_delivery.py tests/test_card_identity.py tests/test_cipl_impact_player.py tests/test_fast_summary_assets.py tests/test_match_summary_delivery.py tests/test_tournament_channels.py tests/test_super_over.py tests/test_tournament_presentation.py tests/test_tournament_only_launch.py tests/test_match_summary_card_light.py tests/test_ciplbot_team_pick.py tests/test_ciplbot_command_routing.py tests/test_cipl_launch_recovery.py
```

For the first live use, set **Season Number** to 6 on the intended tournament,
choose Captain Broadcast, then confirm the franchise artwork and portraits in
the tournament preview.

## /cmulti opponent-turn league/cancel buttons blocked as "not for you"

Development branch: `claude/cmulti-opponent-turn-button-3w9pqw`. Based on local
branch head `3dae07c`.

**Reported bug:** In `/cmulti` (`/cipl multi`), when it was the opponent's turn
to pick, tapping a league button answered "This button is not for you. Please
use your own command."

**Root cause:** The cross-league picker is first sent while handling the HOST's
command, so `services/button_access.py` registers that message's owner as the
host. The multi-league picker buttons (`cl_mlg_`) and the Cancel button
(`cl_cancel_`) were absent from `SHARED_CALLBACK_PREFIXES`, so
`button_access_guard` blocked the guest before the handler ran — even though
`challenge_multi_league_callback` already checks the clicker against whose turn
it is, and `challenge_team_cancel_callback` checks both participants. (The team
picks `cl_team_` were already shared, which is why only league/cancel failed.)

**Fix (completed):**
- `services/button_access.py` — added `cl_mlg_` and `cl_cancel_` to
  `SHARED_CALLBACK_PREFIXES`, with a comment explaining the self-validating
  handlers (mirrors the existing `cl_team_`/`cl_pitch_`/`cl_denymatch_` entries).
- `tests/test_button_access.py` — extended
  `test_challenge_league_buttons_are_shared_for_host_and_guest_validation` to
  assert `cl_mlg_..._0`, `cl_mlg_..._back`, and `cl_cancel_...` are shared for a
  non-owner.

**Tests:** `python -m pytest tests/test_button_access.py -q` → 30 passed,
74 subtests passed, 1 failed. The single failure,
`JobOwnerTests::test_job_runs_with_no_button_owner`, is **pre-existing** and
environmental: it imports `telegram`, which is not installed in this container.
Verified pre-existing via `git stash` (still fails without this change). The
target test passes. No new failures introduced.

**Branch note:** The user asked to commit to `main`, but repo `CLAUDE.md`
forbids pushing to `main` ("No exceptions"), so the work was committed and
pushed to the development branch instead; a PR to `main` can follow if wanted.

## Event Studio deletion and restore

Development branch: `codex/event-studio-deletion`. Based on GitHub main at `c0d4099`.

- `services/event_studio_deletion.py` implements reviewed soft delete, restore, and permanent deletion. It serializes play and payout changes with the existing locks, settles earned claims, refunds eligible charges, stops background work, and purges edition-scoped rows in foreign-key order. An active event restores as Cancelled. The shared audit and wallet ledgers, master cards, and granted inventory survive a purge.
- `models_events.py` adds the Recently Deleted record and preserves SQLite IDs after physical deletion. Normal startup creates both tables. Studio workers, rotation and player APIs respect deletion. Historical statistics still resolve after soft delete.
- The Studio admin route and template expose both choices, require an up-to-date impact review and typed confirmation for permanent deletion, and show Recently Deleted with Restore. `docs/event-operations.md` describes settlement and recovery.
- The pre-change baseline at `3428036` ran the Studio, wizard, entry, competitions, gameplay/registration, Phase 2 and browser suites. It recorded 173 passes and one failure in `test_telegram_replaces_each_completed_over_with_a_fresh_picker[T20-solo-bowl]`, which saw a random dropped-catch card instead of the expected over recap.
- The focused SQLite run passed 29 tests, including both Chromium viewport cases. The full wizard browser suite passed 16 tests. A PostgreSQL 16 container passed all 21 deletion tests, including rollback when an earned reward would exceed wallet capacity.
- The expanded regression run against `a6393ab` passed 203 tests and found one stale Telegram over-card expectation. The card regression reproduced its expected output again on clean `c0d4099`, which restored the classic renderer. The deletion branch uses that newer base.

Verification used `/workspace/CCM26/.venv/bin/python`, system Chromium and a disposable PostgreSQL 16 container. Commands:

```sh
python -m pytest -q --asyncio-mode=auto tests/test_event_studio_deletion.py tests/test_event_studio_wizard.py tests/test_event_studio_wizard_browser.py -k 'not browser or delete_restore'
python -m pytest -q --asyncio-mode=auto tests/test_event_studio_wizard_browser.py
CCM26_EVENT_TEST_POSTGRES=<disposable-postgres-url> python -m pytest -q --asyncio-mode=auto tests/test_event_studio_deletion.py
python -m pytest -q --asyncio-mode=auto tests/test_event_studio_deletion.py tests/test_event_studio.py tests/test_event_studio_wizard.py tests/test_event_studio_entry.py tests/test_event_competitions.py tests/test_live_event_gameplay_registration.py tests/test_live_events_phase2.py tests/test_competition_universe.py tests/test_live_event_statistics.py tests/test_live_event_statistics_dispatch.py
```

The expanded run on `c0d4099` passed all 204 tests. Running `database.init_db()` with a fresh SQLite file created both deletion tables. A second process verified the table and column definitions in that file.

After deployment, the next environmental check is to verify the two tables created by startup and exercise deletion on a disposable staging edition through the authenticated admin panel.

## Restore the Approach layout from before `da213a7`

The shared card again uses the heading, bordered score and player tables,
team markers, and expandable sections from `193b408` (`da213a7^`). The current
phase remains beside the innings, and both win chances appear under the chase
line. `handlers/cipl_play.py` uses the existing collision-aware name formatter
for batting and bowling tables and the bowler picker. Commentary and the
legacy scorecard keep full names. The legacy separators are shorter so they fit
in narrow chat bubbles. The changed card tests cover those retained behaviors
and the restored layout. The Hundred shows ball counts for bowling workload.

The focused baseline passed 88 tests and 29 subtests. The restored layout
passed 418 tests and 29 subtests with the existing virtual environment:

```sh
python -m pytest -q --asyncio-mode=auto tests/test_cipl_card_rich.py tests/test_score_insight_card.py tests/test_player_name_display.py tests/test_live_event_cipl_parity.py tests/test_live_batting_buttons.py tests/test_bot_match_flow.py tests/test_cipl_approach.py tests/test_cipl_drama.py tests/test_match_stall_recovery.py tests/test_approach_miniapp_play.py tests/test_long_format_matches.py tests/test_custom_overs_and_roster_full.py
```

Chromium previews checked Rich HTML and legacy HTML at 320px and 390px in
both innings of T20, The Hundred and ODI, including long and compound names.
Next, check the restored card on a native Telegram client after deployment.

## Active phase in the Approach card header

Based on `a6393ab`, which merged the previous Approach layout. The shared
scoreboard in `handlers/cipl_play.py` adds the current phase beside the innings
number using the engine's `approach_phase` result. The Hundred uses sets in its
phase labels, and completed innings omit the phase. The card tests check the
phase transitions and completion in native blocks and legacy HTML.

The focused baseline passed 67 tests and nine subtests. The integrated run
passed 406 tests and 29 subtests in the existing virtual environment:

```sh
python -m pytest -q --asyncio-mode=auto tests/test_cipl_card_rich.py tests/test_score_insight_card.py tests/test_player_name_display.py tests/test_live_event_cipl_parity.py tests/test_live_batting_buttons.py tests/test_bot_match_flow.py tests/test_cipl_approach.py tests/test_cipl_drama.py tests/test_match_stall_recovery.py tests/test_approach_miniapp_play.py tests/test_long_format_matches.py
```

Chromium previews of both renderers fit at 320px and 390px. Next, check the
phase label at an over transition in a native Telegram chat after deployment.

## Approach card match heading and batting score order

Based on `7d38c5d`. The shared scoreboard now starts with the competition and
format, followed by pitch, match number and innings. The batting team sits above
the live score, with overs or balls and current run rate directly below. The
chase table retains the required rate and win probabilities. The existing
renderers still supply the player tables, expandable details and match controls.
Both the native card and HTML fallback use this order.

Before editing, the focused card, score insight, Live Event parity and live
batting suites passed 67 tests and nine subtests. The expanded suite passed
404 tests and nine subtests after the change:

```sh
python -m pytest -q --asyncio-mode=auto tests/test_cipl_card_rich.py tests/test_score_insight_card.py tests/test_player_name_display.py tests/test_live_event_cipl_parity.py tests/test_live_batting_buttons.py tests/test_bot_match_flow.py tests/test_cipl_approach.py tests/test_cipl_drama.py tests/test_match_stall_recovery.py tests/test_approach_miniapp_play.py tests/test_long_format_matches.py
```

Chromium checks covered the Rich HTML and legacy fallback at 320px and 390px
with long team names in T20, custom overs, The Hundred and ODI. Next, check
the native rendering in a Telegram chat after deployment.

## Compact Telegram Approach scoreboard and bowler selection

Based on `da213a7`. The shared card in `handlers/cipl_play.py` groups both
teams' innings in one native table and groups target, rates and the two win
probabilities under the chase equation. Player tables use striped rows and
short role markers. Score Insight and match metadata follow the player figures.
The legacy HTML renderer uses the same score and chase data. The shared
bowler picker uses `services/player_name_display.py` for compact labels and
keeps the roster IDs, ratings, workload notes and callback data. The updated
tests cover label collisions, alignment and parity with the legacy renderer.

The first six suites below passed 93 tests on the baseline. The integrated
command passed 404 tests and nine subtests with the existing virtualenv:

```sh
python -m pytest -q --asyncio-mode=auto tests/test_cipl_card_rich.py tests/test_score_insight_card.py tests/test_player_name_display.py tests/test_live_event_cipl_parity.py tests/test_live_batting_buttons.py tests/test_bot_match_flow.py tests/test_cipl_approach.py tests/test_cipl_drama.py tests/test_match_stall_recovery.py tests/test_approach_miniapp_play.py tests/test_long_format_matches.py
```

Chromium previews checked both renderers at 320px and 390px in T20, custom
overs, The Hundred and ODI. The seven 320px examples had a 46px median
reduction in card height. Next, verify the card and bowler buttons against a
Telegram client with native Rich Text enabled.

## Telegram Approach card redesign

Integrated on `origin/main` at `193b408`. `handlers/cipl_play.py` renders the
live score, chase and win probability above compact player tables. It uses the
existing projection, innings comparison, RRR trend and partnership bonus. The
Live Event prompt adapter uses the same card builder, including its HTML fallback.
`services/player_name_display.py` formats names for the statistical tables and
resolves collisions against both lineups. The card tests cover both renderers,
name overrides and collisions, and the full names on the bowler picker buttons.

Baseline on the clean `193b408` checkout with the local Python environment:

```sh
python -m pytest -q --asyncio-mode=auto tests/test_cipl_card_rich.py tests/test_score_insight_card.py tests/test_live_event_cipl_parity.py tests/test_event_rich_ui.py tests/test_odi_approach.py tests/test_long_format_matches.py tests/test_rain_interruption.py
```

The baseline passed 290 tests with one failure. The ODI draft reentry test
mocks `_active_match_for_user` without the `include_events` keyword accepted by
the real function. The integrated run passed 525 tests with the same failure:

```sh
python -m pytest -q --asyncio-mode=auto tests/test_cipl_card_rich.py tests/test_score_insight_card.py tests/test_live_event_cipl_parity.py tests/test_event_rich_ui.py tests/test_odi_approach.py tests/test_long_format_matches.py tests/test_rain_interruption.py tests/test_player_name_display.py tests/test_cipl_approach.py tests/test_cipl_drama.py tests/test_custom_overs_and_roster_full.py tests/test_match_stall_recovery.py tests/test_cipl_no_rewind.py tests/test_bot_match_flow.py tests/test_live_batting_buttons.py
```

Chromium previews of Rich HTML and the legacy fallback fit at 320px and 390px
in both innings of T20, The Hundred and ODI, including expanded Rich HTML
sections and long names. The next operational check is to confirm native delivery
in Telegram after deployment.

## Event Studio workflow and operations port

Base: `origin/main` at `30ab04e`. The earlier prototype is retained at `b186952`.
The port uses the current Studio event, revision, lobby, checkpoint and reward storage.

- `event_studio_admin.py`, `event_studio_operations.py`, the Studio template and its script implement step saves, resume position, independent schedule apply, management filters, published presentation edits, revision proposals, and validated unplayed fixture windows.
- `event_studio_schedule.py` and `event_studio.py` normalize team aliases, time simplified JSON fixtures, and combine either league source with automatic or custom JSON playoffs.
- `models_events.py` adds wizard state, wallet charge receipts, and lifecycle notices. The normal startup schema creation registers the new tables.
- `event_studio_entry.py`, `event_studio_play.py`, `event_studio_competition.py`, and `event_studio_worker.py` handle cancellation-policy refunds, pause and resume notices, lobby deadline shifts, and Telegram and Mini App presentation reads.
- `docs/events-studio.md` and `docs/event-operations.md` describe the controls and the treatment of pinned rules and legacy fees.

The unchanged base passed 116 tests covering Event Studio, its wizard, paid entry and competitions. The integrated checks used the local Python environment and system Chromium.

```sh
python -m pytest -q --asyncio-mode=auto tests/test_event_studio.py tests/test_event_studio_wizard.py tests/test_event_studio_entry.py tests/test_event_competitions.py tests/test_live_event_gameplay_registration.py tests/test_live_events_phase2.py
python -m pytest -q --asyncio-mode=auto tests/test_event_studio_wizard_browser.py
python -m pytest -q --asyncio-mode=auto tests/test_event_competitions.py -k paused_registration
python -m pytest -q --asyncio-mode=auto tests/test_event_studio_wizard.py -k unused_draft
```

The service run passed 158 tests and the browser run passed 14. The separately
added lobby recovery and audited deletion regressions passed. Node syntax and
Git whitespace checks passed. Production Telegram delivery remains a deployment
verification. The next operational check is to let startup create the new tables
on staging and verify a pause, resume and cancellation notice with a test entrant.

## Telegram Live Events onboarding

The onboarding was integrated with Event Studio on top of `37c6fe8`. The existing Event Studio enrollment, wallet, fixture, rewards, and lobby delivery services remain the authority for their data.

- `handlers/event_competitions.py` presents the featured browser, interactive tutorial, participation and team selection, signed enrollment reviews, and welcome cards. Shared lobby seat reviews open without replacing the registration message.
- `handlers/event_onboarding.py` builds the Rich Text screens and their HTML fallback through the existing Event Studio helpers.
- `handlers/event_studio.py` routes older campaign buttons through the same review. Own Roster continues to use the published campaign track.
- `models_events.py` records tutorial completion in an additive table created by `init_db()`.
- `services/event_studio_competition.py` exposes the event ID in public lobby discovery for event-specific browsing.
- Tests cover campaign fees, registration closure, host and guest confirmation, concurrent seat claims, and return navigation.

Baseline before editing: `DATABASE_URL=sqlite:// python -m pytest -q --asyncio-mode=auto tests/test_event_rich_ui.py tests/test_live_event_gameplay_registration.py tests/test_event_studio_entry.py -k 'not browser'` passed 37 tests with one deselected. The client tests use a recording Telegram transport.

The integrated run passed 110 tests using:
```sh
DATABASE_URL=sqlite:// python -m pytest -q --asyncio-mode=auto tests/test_event_rich_ui.py tests/test_event_competitions.py tests/test_live_event_gameplay_registration.py tests/test_event_studio_entry.py tests/test_live_event_cipl_parity.py tests/test_live_event_expansion.py tests/test_live_events_phase2.py tests/test_bot_menu_commands.py
```
The last lobby presentation change also passed the two focused enrollment tests. No new test failures were found. The normal deployment call to `database.init_db()` creates the tutorial table.

---

# AI handover — Live Events / CIPL gameplay integration

Branch: `ccr-a554f96d-ut5fop`. Base commit: `d03961c`.
Plan: `/root/.claude/plans/live-events-cipl-memoized-canyon.md` (approved).

## The problem being fixed

Live Events already run on the CIPL Approach engine, but the bot did not *treat*
a Live Event match as a Challenge League match, in two independent ways:

1. **Match resolution.** A Live Event match has no `models.Match` row and no
   `match_state` row — its state lives in `StudioGame.state` (legacy campaign) or
   `StudioFixture.state` (tournaments, Solo *and* Multiplayer). Every command
   resolved a match by `int(args[0])` against `Match` or by scanning
   `ctx.bot_data["ms_*"]`, so none could see a fixture. The only bridge,
   `handlers/event_studio.handle_match_command`, fired only when the player
   typed a literal `event-<id>` / `competition-<id>` argument.
2. **Presentation.** The renderers were shared, but the *post-over pipeline* was
   not. CIPL runs seven things after every over that the Live Event path never
   ran (`_announce_drama_async`, `_fire_milestones_async`,
   `league_records.announce`, `_between_overs_row`, `_delete_prev_over`,
   `_simulate_live_final_over`, `_maybe_rain` — verified by call-site counts in
   `handlers/cipl_play.py` vs the six Live Event modules).

---

## Completed

### 1. Universal match resolver — `services/match_resolver.py` (new)
`MatchRef` (namespace / id / token / version / event_id / chat_id / actor_tgs /
play_mode / paused / next_action / pvp / state) spanning all three containers,
plus `parse_token`, `resolve_token`, `event_fallback`,
`active_event_match_for_user_id` and the `a`-prefixed async wrappers.

- Read-only by design. Every mutation still goes through the existing
  version-checked services, so no duplicate state and no duplicate results.
- Never writes a Live Event id into `ms_*` / `match_state` (ids would collide
  with an unrelated ordinary match). Pinned by a test.
- Campaign state is read through `event_studio_play._checkpoint`, which
  back-fills checkpoints saved before `event_next_action` existed — this is what
  makes in-flight matches survive deployment with no migration.
- Probes select columns only (`state`/`seed` are large JSON) and accept a
  borrowed session (`db=`) so the busy guard does not open a second connection
  mid-transaction.
- **Fails open** on a database error, matching `services/roster_lock`'s
  documented policy.

### 2. Command routing
`handle_match_command(update, context, action, *, auto=False)`. A typed token
always wins; `auto=True` finds the caller's live fixture. Precedence lives at
each call site — handlers pass `auto=True` only *after* their own in-chat lookup
comes back empty, so an ordinary match in the chat always wins.

Hooked: `/rcl`, `/resume`, `/impact`, `/managebatting` (had no bridge at all);
`/pause`, `/continue`, `/playapp`, `/playchat` (had the bridge, needed the
fallback); `/app` now opens *on* the live match; `/concussion` and `/handover`
now explain themselves instead of denying the match or raising.

### 3. Two real bugs found and fixed
- **`/playapp` on a tournament fixture was impossible.** `match_command` never
  mapped `"app"` to a screen, and `action` took the new surface from `source`,
  which the Telegram path always sets to `"chat"`. The surface is now carried
  explicitly (`action(..., surface=)`), defaulting to `source` so the Mini App
  is unchanged. A third bug surfaced during testing: callback extras start at
  `parts[3]`, not `parts[4]`, so the surface was silently ignored.
- **Tournament-only accounts were locked out of their own Live Event match.**
  `tournament_only_guard._continuation_action` found nothing in `Match` for a
  fixture and fell through to the generic participant check. Now returns
  `Action(tournament=True)` for a fixture-holding caller and for a typed token.
  `ev:` / `ec:` were deliberately *not* added to `GAME_CALLBACK_PREFIXES` —
  they are absent today and the guard correctly exits without blocking.

### 4. Busy guard (scoped as agreed)
`_active_match_for_user(..., include_events=False)` plus `_event_busy_shim` and
a `_user_busy_message` branch that names the fixture and `/eventplay`.
`include_events=True` passed at all 19 start gates; `services/roster_lock` stays
on the default, so rosters, XI, batting order, traits and the market stay
editable during a fixture. The no-freeze pin landed *before* the call sites, and
a source-scanning test stops a future start gate from missing the flag.

### 5. Presentation parity
New `tests/test_live_event_cipl_parity.py` compares what each side emits for the
same over, class by class. It was red on three real gaps, now closed:
- **Drama cards.** `broadcast.over` now captures the dropped-catch card and the
  "made them pay" line (`_capture_drama`), with the same admin-clip-then-
  built-in-card fallback `_announce_drama_async` uses. Sledging needs nothing:
  `cipl_match` disables it for `official_event`.
- **Over card transport.** The recap is captured `legacy=True` and sent inside
  `R.legacy_delivery()`, keeping the pinned HTML layout `cipl_play._post_tracked`
  gives it instead of an automatic block conversion.
- **Media timing.** `present_picker` gained a `media_only` pass so boundary,
  wicket and milestone media land in the same turn as their over. They were
  captured but never reserved (both passes asked `cards_only=True`, and media
  rows carry no text), so they fell to a 20-second global sweep and were
  replayed as a burst that the anti-spam window swallowed.

One plan item was **deliberately not implemented**: putting `_between_overs_row`
on the Live Event recap. The recap is deleted two seconds after the next picker
appears, and `_match_panel` already carries Impact Player / Manage batting /
Pause in the picker's "⚙️ Manage match" section — the message that persists.
Version-stamped buttons on a card about to be deleted would be worse. The parity
test asserts the controls are *reachable* between overs instead.

### 6. Summary crests (done)
A Live Event side has no `ChallengeTeam` row and no owning manager, so the card
pipeline had nothing to look a crest up by and `cipl_play` skipped the lookup
entirely. `event_studio_cricket.build_state` now pins `event_crests` (team name →
published `logo_url`), `cipl_summary_payload` carries `inn1_logo_url` /
`inn2_logo_url`, they are registered as identity keys in
`scorecard_delivery._SUMMARY_EVENT_KEYS` (so they reach the style lookup and are
dropped before the generator), and `card_identity.summary_visuals` prefers a
directly supplied URL over the row lookup.

### 7. Docs and command text (done)
`docs/live-event-gameplay-registration.md` gained **Commands** and
**Presentation parity** sections; `/rcl`'s description updated in
`services/command_catalog.py` and the `bot.py` menu.

### 8. Final-over ball-by-ball reveal (done)
`event_studio_cricket.resolve_over` now steps the final over of a live chase one
delivery at a time — the engine already did this for Cricket Moments, so it
reuses `pause_after_delivery` — and `broadcast.final_ball` captures one card per
ball with the ordinary game's `FINAL_OVER_BALL_DELAY` carried as the card's own
`delay`. `send_due` honours that spacing, capped by `FINAL_BALL_MAX_DELAY` so a
replayed row cannot stall the outbox, and `before_break` now includes `ball:`
so the balls are delivered ahead of the recap rather than after it is retired.

The difference from `/cipl`: there, each ball is persisted before it is shown. A
Live Event over is one transaction, so the balls are captured and the whole over
rolls back together — but the seed makes a replay identical
(`rng_for(seed, f"delivery:{step}:{tick}")`), so nothing a spectator saw can
change underneath them.

## Follow-up verification

The handover follow-up above records the updated `BOT_COMMANDS.md` reference and the database and browser checks.

### Deliberately out of scope (decided, documented)

- **Weather stoppages.** `rain_interruption.applies` returns False for
  `is_bot_match`, which every Solo fixture is, and requires ODI. For a
  Multiplayer ODI it would change the innings length and therefore the result,
  NRR and objective measurement — which requirement 8 says to preserve. Not a
  presentation gap; a rules change. Documented in the gameplay doc.
- **`league_records.announce`.** Needs `league_key`, which fixtures do not set.
- **`_between_overs_row` on the event over card.** The recap is deleted two
  seconds after the next picker appears, and `_match_panel` already carries
  Impact Player / Manage batting / Pause in the picker's "⚙️ Manage match"
  section — the message that persists. Version-stamped buttons on a card about to
  be deleted would be worse. The parity test asserts the controls are
  *reachable* between overs instead.

## Staging check

On a connected staging bot, play through a Live Event chase and verify the
pinned HTML over recap and the spacing of the final-over cards in native
Telegram. The integration suite exercises the transport with a test bot.

## Modified files

| File | Change |
|---|---|
| `services/match_resolver.py` | **new** — the resolver |
| `handlers/event_studio.py` | `auto=` flag, `parse_token`, `_PANEL_ACTION`/`_PANEL_EXTRA` (impact/bat), `recover` action, `PAUSED_TEXT` |
| `handlers/event_competitions.py` | `match_command` verb/surface/extra maps, `recover`, surface read at `parts[3]` |
| `services/event_studio_competition.py` | `action(..., surface=)` |
| `services/event_studio_broadcast.py` | `_capture_drama`, `final_ball`, `legacy` transport, `_send_card`, `media_only` reserve + `present_picker` pass, per-card `delay` |
| `services/event_studio_cricket.py` | pins `event_crests`; steps the final over ball by ball |
| `services/scorecard_delivery.py` | crest URLs registered as summary identity keys |
| `services/card_identity.py` | `summary_visuals` prefers a supplied crest URL |
| `docs/live-event-gameplay-registration.md` | Commands + Presentation parity sections |
| `services/command_catalog.py`, `bot.py` | `/rcl` description |
| `CLAUDE.md`, `AGENTS.md` | **new** — the working agreements |
| `handlers/cipl_play.py` | `_parse_match_id` delegation; hooks in `rcl_handler` / `impact_handler` / `concussion_handler`; busy guard at the launch gate |
| `handlers/match.py` | `include_events=`, `_event_busy_shim`, `_user_busy_message` branch, `/resume` hooks |
| `handlers/cipl_pause.py` | `auto=True` fallbacks in `pause_handler`, `continue_handler`, `_switch_mode` |
| `handlers/live_batting.py` | `/managebatting` hooks |
| `handlers/app.py` | `_open_live_match` |
| `services/match_handover.py` | `official_event` message |
| `services/roster_lock.py` | docstring: records the deliberate `include_events` divergence |
| `services/tournament_only_guard.py` | `_EVENT_ACTION`, `_live_event_action`, `_holds_live_event` |
| `handlers/{challenge,cdraft,letsplay,lpbot,lpmulti,play_super_over,vsbot,wpmbot}.py` | `include_events=True` at the start gates |
| `tests/test_match_resolver.py` | **new** — 54 cases |
| `tests/test_live_event_cipl_parity.py` | **new** — the parity harness |
| `tests/test_live_event_gameplay_registration.py` | command tests, `bind_services` extended |
| `tests/test_roster_lock.py` | busy-guard and no-freeze pins, call-site scan |
| `tests/test_tournament_only_guard.py` | `LiveEventExemptionTests` |

## Known bugs and environment notes

**Pre-existing failures, not caused by this work** (verified with `git stash`):

- `tests/test_challenge_league_commands.py::CiplXiHybridTests::test_picker_blocks_tick_the_rules_the_text_ticks` — `0 != 1`, fails at `d03961c`.
- `tests/test_match_handover.py` — 3 failures **only in a combined run**; passes
  14/14 alone. Cross-suite pollution via `tests/_module_swap.py`.
- `tests/test_odi_approach.py::test_bot_difficulty_reentry_creates_a_real_odi_draft`
  — fails identically with this work stashed.

**Environment gaps in the repo itself:**

- `pytest-asyncio` is missing from `requirements.txt`; without it every async
  test errors with "async def functions are not natively supported".
- No `pytest.ini`, so `--asyncio-mode=auto` is required.
- `pip install -r requirements.txt` needs `--ignore-installed blinker`.

**Engine note worth knowing:** `services/match_drama.py` draws from the **global**
`random` module, not `engine.match_random`. Whether an over drops a catch or
yields a boundary is therefore *not* reproducible from a seed. Two tests were
rewritten to drive the presentation contract at its real boundary (a real drop
record built by `cipl_match._record_drop`; outbox rows enqueued directly) rather
than hope the engine cooperates. Do not write seed-dependent drama assertions.

## Test results

```sh
pip install --ignore-installed blinker -r requirements.txt
pip install "pytest-asyncio<1"
python3 -m pytest -q --asyncio-mode=auto <paths>
```

| Suite | Result |
|---|---|
| All five new/extended suites together, 3 consecutive runs | 138 passed, 1 skipped |
| `test_match_resolver.py` | 54 passed |
| `test_live_event_cipl_parity.py` | 13 passed (8 consecutive runs) |
| CIPL + guards + new suites (19 suites) | 518 passed, 1 pre-existing failure |
| Events suites (6) | 153 passed, 7 skipped |
| Card-pipeline regression (`scorecard_delivery`, `match_summary_delivery`, `cipl_card_rich`, `event_studio`, `event_competitions` + the new suites) | 321 passed, 3 skipped |
| `test_live_event_gameplay_registration.py` | 22 passed, 1 skipped |
| `test_roster_lock.py` | 26 passed |
| `test_tournament_only_guard.py` | 29 passed |
| Events suite (`event_competitions`, `event_studio`, `event_rich_ui`, `live_event_expansion`, `live_events_phase2`) | 141 passed, 7 skipped |
| CIPL + guards broad run (14 suites) | 406 passed, 6 skipped |
| `test_tournament_only_*` (5 suites) | 64 passed |

Both new behavioural fixes were verified to **fail without the change**: the
media-timing test fails when the `media_only` pass is removed, and the parity
harness was red on all three gaps before they were closed.

See the handover follow-up above for PostgreSQL and Chromium results.

**Three flaky assertions were caught and fixed before they shipped**, all the
same root cause — the engine's drama and wicket outcomes are not reproducible,
so an assertion must not depend on them. The final-over tests now tolerate an
over that a wicket parks (no recap yet) and assert only what is invariant.

**Flakiness caught and fixed during this session** — worth knowing before adding
drama assertions: `test_a_dropped_catch_reaches_the_chat` failed ~4 runs in 5
because `cipl_play._drop_card` ends on `match_drama.line("drop", ...)`, a
`random.choice` over the drama pack, so the expected and the actual card each
drew their own flavour line. Fixed with a `fixed_flavour` fixture that pins
`match_drama.line`. Two earlier drafts of other tests were rewritten for the
same root cause (global-RNG drama). All new suites now pass on repeat runs.

## 2026-11-29 · Live Event tournament statistics

The workspace started at `89e4e87`. It was fast-forwarded to `37c6fe8`, the first available checkout with the referenced Live Event and World T20 code. The development branch is `codex/live-event-rich-statistics`.

- `services/event_studio_stats.py`, the Live Event settlement paths and the shared CIPL scorecard code now archive both sides in the official result transaction. Historical reads recover from terminal checkpoints or verified team scorecard figures. Objective contributions remain the source for star progress.
- `handlers/event_statistics.py`, the Live Event handlers and the Events Hub expose the shared boards, scoped profiles, fixture scorecards and filters. The competition analytics and new Honour Board snapshots read the same player evidence.
- The baseline command was `.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_live_event_expansion.py tests/test_live_events_phase2.py tests/test_event_rich_ui.py tests/test_event_studio_awards.py tests/test_event_competitions.py tests/test_t20_championship.py tests/test_tournament_stat_boards.py tests/test_live_event_cipl_parity.py`. It passed all 115 tests.
- The consolidated command was `.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_live_event_statistics.py tests/test_live_event_expansion.py tests/test_live_events_phase2.py tests/test_event_rich_ui.py tests/test_event_studio_awards.py tests/test_event_competitions.py tests/test_t20_championship.py tests/test_tournament_stat_boards.py tests/test_live_event_cipl_parity.py tests/test_live_event_gameplay_registration.py tests/test_competition_universe.py tests/test_scorecard_fidelity.py tests/test_impact_scorecard_marking.py`. It passed 170 cases with three Telegram dependency deprecation warnings. The separate command `.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_event_studio.py` passed 86 cases.
- A repeated settlement test exposed SQLite writer contention when it simulated a full fixture in a single transaction. Fixture writes now acquire the SQLite lock before reading the fixture, and the race test uses the bounded transactions exercised by the production worker. The post-change controller and fixture tests passed 10 cases. The final `.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_live_event_statistics.py` passed five cases, and the AI settlement race passed once more on its own.
- Chromium at 390 px and 1280 px exercised ranks, sorting, filters, search, profile history and a non-personal AI fixture scorecard. Both viewport cases passed. The final mobile capture keeps the leading statistic visible before horizontal scrolling.
- Verification used test data. The next verification step for a PostgreSQL environment is to set `CCM26_EVENT_TEST_POSTGRES` and rerun `tests/test_live_event_statistics.py` with pytest.

## 2026-11-29 · Live Event statistics command routing

- The previous statistics commit `4574bd8` was present on `codex/live-event-rich-statistics`. GitHub's `main` still pointed to `37c6fe8`. The branch was also missing `/eventteamstats` and `/eventrecords`.
- `bot.py` now registers all six statistics commands through a startup function shared with the dispatcher tests. `handlers/event_competitions.py` routes them through the joined-tournament picker and preserves the player search across callbacks. `handlers/event_statistics.py` and `services/event_studio_stats.py` use official fixture results for team totals and reuse the existing ranked categories for the record holders.
- `services/command_catalog.py`, `handlers/howto.py` and `BOT_COMMANDS.md` document the commands. `tests/test_live_event_statistics_dispatch.py` passes actual Telegram command and callback updates through python-telegram-bot's dispatcher with a test Bot API transport and recorded fixtures. It covers all controller combinations, both player aliases, tournament selection and errors, callback ownership, and classic HTML fallback.
- Before changes, `.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_event_rich_ui.py tests/test_bot_menu_commands.py tests/test_live_event_statistics.py tests/test_live_event_gameplay_registration.py` passed 53 tests. The dispatcher suite alone passed 2 tests. The final run `.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_live_event_statistics_dispatch.py tests/test_live_event_statistics.py tests/test_event_rich_ui.py tests/test_event_competitions.py tests/test_live_event_gameplay_registration.py tests/test_bot_menu_commands.py tests/test_tournament_stat_boards.py tests/test_t20_championship.py` passed 118 tests with three Telegram dependency deprecation warnings.
- Release verification requires a deployment containing this branch. On a deployed bot, send `/eventhelp` and `/eventplayer corbin` from an account enrolled in a tournament that has recorded his appearance.

- While verification ran, GitHub `main` advanced to `d7c0cae` with interactive Telegram enrollment. Merged that commit into the development branch and resolved the overlap in `handlers/event_competitions.py` so statistics and enrollment share the same dispatcher. The merged regression command above with `tests/test_event_studio_entry.py` added passed 125 tests with the same three deprecation warnings.

## Live Event fixture launch and setup synchronization

- `services/event_studio_competition.py` resolves the assigned managers, serializes setup changes, and persists each captain's draft XI, captain, and revision in the existing fixture JSON. Legacy callbacks without captain revisions safely refresh. Current callbacks tolerate changes to the opponent's lineup and preserve strict toss, start, and live action checks.
- `handlers/event_competitions.py`, `handlers/event_competition_cards.py`, `services/event_studio_worker.py`, `models_events.py` and `services/event_studio_deletion.py` use existing Telegram picker receipts for invitations and updates in DMs and groups. The worker delivers Mini App changes and retries pending updates after restart. No database migration is needed.
- `services/event_studio_admin.py`, `static/js/events_hub.js` and `templates/webapp.html` synchronize Mini App setup and recover stale arena controls. `services/event_studio_broadcast.py` keeps completed Over Cards beside the interactive picker. `services/event_studio_cricket.py`, `handlers/event_studio.py`, `handlers/cipl_play.py`, `handlers/event_statistics.py`, `services/event_studio_stats.py`, `services/crickidex_arena.py` and the Cricket Mini App display and settle official Super Overs through the shared CIPL Approach controls. The regulation innings remain the inputs for NRR and player totals.
- The baseline on `0ec618c` passed all 71 tests in `test_event_competitions.py`, `test_live_event_cipl_parity.py`, `test_live_event_gameplay_registration.py`, and `test_competition_universe.py`. The launch-label and Over Card assertions now reflect the requested behavior. The new cases cover setup races, selected captains, stale Telegram and Mini App controls, shared and private chats, independent process restarts, AI personality, official AI scorecards, and a tied fixture.
- Final checks passed. The expanded suite passed 268 tests, the existing CIPL gameplay and summary suite passed 139, and eight integration tests passed on disposable PostgreSQL 16. The Chromium case ran against the actual Mini App controller with a simulated Telegram update. Production Telegram and deployment verification were outside this run.

```sh
node --check static/js/events_hub.js && node --check static/cricket/app.js
.venv/bin/python -m pytest --asyncio-mode=auto -q --tb=short tests/test_event_competitions.py tests/test_live_event_cipl_parity.py tests/test_live_event_gameplay_registration.py tests/test_competition_universe.py tests/test_event_studio_deletion.py tests/test_live_event_statistics.py tests/test_live_event_statistics_dispatch.py tests/test_event_studio.py tests/test_live_events_phase2.py tests/test_super_over.py tests/test_super_over_miniapp_js.py
.venv/bin/python -m pytest --asyncio-mode=auto -q --tb=short tests/test_match_summary_delivery.py tests/test_cipl_launch_recovery.py tests/test_cipl_no_rewind.py tests/test_cipl_impact_player.py tests/test_approach_miniapp_play.py
CCM26_EVENT_TEST_POSTGRES="$event_test_postgres_url" .venv/bin/python -m pytest --asyncio-mode=auto -q --tb=short tests/test_event_competitions.py tests/test_live_event_gameplay_registration.py tests/test_live_event_statistics.py -k 'concurrent_captains or assigned_managers or through_super_over or updates_both or no_show_and_ai or settles_once'
```

## Challenge League presentation for Live Event fixture commands

- `handlers/event_competitions.py` now renders fixture setup through the Challenge League's invitation, locked-pitch, toss, Playing XI and Match Ready builders. `handlers/challenge.py`, `handlers/cipl_play.py` and `services/challenge_rich.py` share the existing HTML and rich-message presentation with Event Studio. The setup message for each captain still updates in place.
- `services/event_studio_competition.py` records the initiating manager, the toss call and each captain's XI picker stage. The opponent accepts and calls the toss in PvP. CIPLBOT opens directly at the toss with its XI already assigned. Existing ready and toss checkpoints retain their original caller and continue at their current step. The fixture still controls its assigned teams, conditions, timing and result.
- `services/xi_rules.py` shares XI and bench slot numbering for `/change`. `services/event_studio_cricket.py` shares the conditions passed to the locked-pitch report and gameplay. `static/js/events_hub.js` adds the same Select XI step to the Mini App, and `templates/webapp.html` updates its script version. No migration is required.
- Baseline on `192d8d4` passed 124 tests with `.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_event_competitions.py tests/test_live_event_gameplay_registration.py tests/test_live_event_cipl_parity.py tests/test_cipl_launch_recovery.py tests/test_challenge_squad.py tests/test_letsplay_challenge_rich_text.py`. The updated transcript and fixture route tests exercise HTML, native block trees, guest acceptance, typed XI selection, and `/change`. Four focused cases passed before switching the transcript to start from the generated fixture command.
- The final run passed all 130 tests, including private and group transcripts that entered setup through the generated fixture command. `node --check static/js/events_hub.js` and `git diff --check` passed. The test transport covered the HTML fallback and native block trees. Production Telegram delivery remains unverified.

```sh
.venv/bin/python -m pytest --asyncio-mode=auto -q --tb=short tests/test_event_competitions.py tests/test_live_event_gameplay_registration.py tests/test_live_event_cipl_parity.py tests/test_cipl_launch_recovery.py tests/test_challenge_squad.py tests/test_letsplay_challenge_rich_text.py tests/test_event_studio_global_participation.py tests/test_live_event_statistics_dispatch.py
```

## Franchise managers on Live Event fixtures and standings

- `services/event_studio_competition.py` supplies the assigned manager's Telegram handle, with a display-name fallback, and sets `BOT` on AI-managed standings rows.
- `handlers/event_competition_cards.py` and `static/js/events_hub.js` show manager labels alongside fixture teams and add a Manager column to standings. Playoff slots show Qualifier until resolved. `templates/webapp.html` refreshes the cached MiniApp script.
- The baseline on `4d87502` passed 56 tests with `.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_event_competitions.py tests/test_live_event_statistics_dispatch.py tests/test_event_studio_global_participation.py tests/test_live_event_gameplay_registration.py`. The updated Telegram and Chromium cases in `tests/test_event_competitions.py` passed four tests with `.venv/bin/python -m pytest --asyncio-mode=auto -q --tb=short tests/test_event_competitions.py -k 'assigned_managers or mobile_and_desktop_join'`.
- Final verification passed 65 tests with three Telegram dependency deprecation warnings. `node --check static/js/events_hub.js` and `git diff --check` passed. No implementation work remains.

```sh
.venv/bin/python -m pytest --asyncio-mode=auto -q --tb=short tests/test_event_competitions.py tests/test_live_event_statistics_dispatch.py tests/test_event_studio_global_participation.py tests/test_live_event_gameplay_registration.py tests/test_event_rich_ui.py
```

## S6 Captain Broadcast — result band matches the winning team's header

- **Problem:** On the S6 Captain Broadcast match-summary graphic, the result
  band (the "WON BY…" strip at `y=638`) was filled with the global brand accent
  (`accent`: lime for normal S6 stages, gold for finals). That clashed with the
  team innings headers above it, which carry each franchise's own colour — the
  result header did not match the team header.
- **Fix:** `static/js/captain-broadcast.js` (the production renderer, rasterised
  server-side via headless Chromium) now resolves the winning side and fills the
  result band with that side's own header colour via the existing
  `palette(team, mode)` helper (`band.base`/`band.ink`). The brand accent is kept
  as the fallback for **finals** (championship gold, takes precedence) and for
  matches with **no decisive winner** (tie / no result), so those render exactly
  as before. Winner↔side is matched by team name (case-folded); no match falls
  back to the accent, so the change is safe for unexpected data.
- **Studio source kept in sync:** `templates/graphics/CMU_S6_Captain_Broadcast.html`
  (the standalone design-lab copy) already computed `resultBg`/`resultInk`
  (winner primary/ink, final → `#B99145`/`#18120A`, no winner → `#24385D`/white)
  but left them unused; its result band (line 45) now uses them.
- **Modified files:**
  - `static/js/captain-broadcast.js` — compute `winnerIndex` + `band`; result
    band rect fill and both result text inks now use `band.base`/`band.ink`.
  - `templates/graphics/CMU_S6_Captain_Broadcast.html` — line 45 result band now
    uses the pre-existing `resultBg`/`resultInk`.
- **Verification:**
  - `node --check static/js/captain-broadcast.js` → OK.
  - Rendered the production JS (real wrapper + sample payload) in headless
    Chromium, no console errors. Confirmed: winner A → maroon band + white ink
    (matches A header); winner B → blue band + white ink (matches B header); tie
    → lime accent band + dark ink (unchanged); THE FINAL → gold band (unchanged).
  - `python -m pytest tests/test_captain_broadcast.py -q --asyncio-mode=auto`
    → 10 passed, 1 skipped. No Python logic was changed, so the suite is a
    baseline confirmation rather than coverage of the JS change (the renderer is
    exercised in the browser).
- **Next step:** none required — change is complete. If desired later, the
  no-winner band could adopt the studio's navy (`#24385D`) instead of the lime
  accent for closer parity with the standalone studio file.

## S6 Captain Broadcast — branding preview showed the wrong header colour

- **Problem:** In the per-team branding editor ("Captain Broadcast branding" →
  "Season 6 artwork"), the live preview's header **bar** fill tracked the team's
  colour pickers, but the header **artwork** did not. The artwork was baked once
  in `_side_view` from the DB snapshot colours; the preview handler then
  overrode `side["primary"]/["secondary"]` from the form without re-rendering the
  artwork. Changing the **Season 6 artwork preset** was worse — the handler swapped
  in a *static bundled* `{code}-{mode}.webp` (a fixed legacy colourway) instead of
  the dynamic, recoloured `season_artwork(...)` the saved render actually uses. So
  the preview showed the wrong colour on a team/colour/preset change.
- **Fix:**
  - New helper `services/captain_broadcast_card.py::preview_header(side, mode,
    preset, *, remove=False)` → `(uri_or_None, is_custom)`. Keeps a saved custom
    upload as-is (uploads are never recoloured) unless removed; otherwise
    regenerates `branding.season_artwork(preset, mode, side.primary,
    side.secondary)` from the **live** colours. Returns `(None, False)` for
    "Team colours only" (no preset).
  - `admin.py::admin_challenge_broadcast_preview` POST now resolves the selected
    preset ("auto" → `resolve_preset` by franchise name; a code → itself; else
    None) and calls `preview_header` to set the active mode's artwork + custom
    flag, **unless** a new header file is being uploaded (handled just below).
    The old `branding.bundled(...)` override is gone.
- **Why it was subtle:** the view's `side["preset"]` is `None` whenever the team's
  colours are custom (it only drives the ink reference), yet the artwork is still
  rendered from the snapshot preset. So the handler must resolve the preset code
  itself (from the form / franchise name), not read `side["preset"]`.
- **Modified files:**
  - `services/captain_broadcast_card.py` — add `preview_header`.
  - `admin.py` — rewrite the preview POST header-artwork block.
  - `tests/test_captain_broadcast.py` — add
    `test_branding_preview_header_tracks_live_colours_and_preset`.
- **Verification:**
  - `python -c "import ast; ast.parse(open('admin.py').read())"` → OK.
  - Confirmed the bug first with a throwaway repro: after a colour edit the baked
    `side["home"]` stayed stale and `bundled != season_artwork`.
  - New regression test asserts the artwork follows the new colours, is not the
    bundled file, clears for no preset, and preserves/removes custom uploads.
  - Rendered the fixed preview HTML in headless Chromium: header bar and artwork
    motifs now render in the same (new) colourway; no console errors.
  - `python -m pytest tests/test_captain_broadcast.py -q --asyncio-mode=auto`
    → 11 passed, 1 skipped.
- **Next step:** none required. (Match-summary preview was checked and is already
  consistent for S6 franchise-vs-franchise: clash separation is skipped when both
  sides have presets.)

## 2026-12-06 · Shared tournament pages for multi-stage formats

- Tournament Studio now opens on the standard Manage page after creation. Its stage plan lives in a Manage section, qualification and fairness use the existing Schedule preview, and the same Schedule and Overview pages show saved fixtures and standings through a stage filter. The old URL redirects existing bookmarks. No database or scheduling changes are required.
- `admin.py`, the tournament templates and the stage plan and fairness partials route the existing forms, exports and release controls through the normal tournament workflow. `services/tournament_service.py` supplies the selected stage to the existing Overview points table. `templates/webapp.html` keeps the standard Table, Fixtures and Stats tabs with stage filters inside them. `docs/tournament-studio.md` and `tests/test_tournament_studio.py` cover that workflow.
- Baseline on `f972c5f` passed 43 tests and 6 subtests with `.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_tournament_studio.py tests/test_partial_round_robin_admin.py tests/test_webapp_tournament.py`. The expanded command with `tests/test_tournament_rounds_and_sim.py tests/test_lp_tournament.py tests/test_tournament_recap.py` added passed 173 tests and 6 subtests. The Schedule form-count assertion already documented in the Studio guide remains outside these passing suites.
- The next release check is to open Create Tournament, select Tournament Studio and confirm that the draft opens under Manage. Then load the preset, preview and save the first stage through Schedule, and switch between stages on Overview. The production branch was outside this change.

## 2026-12-06 · Tournament Studio schedule — full road incl. locked, native rich UI

- **Problem (reported):** After the multi-stage Tournament Studio landed, the
  Challenge League tournament commands (`/cttable`, `/ctfixtures`, the hub tabs)
  for a Studio tournament lost their native "rich text" rendering and fell back
  to plain `<code>`-padded HTML that misaligns on long team names. The schedule
  also hid everything not yet released: future **rounds** inside the active
  stage were dropped (not even counted), and locked future **stages** had no tab
  at all, so players could not see the road ahead.
- **Root cause:** `cl_tournament_rich.render_blocks` returns `None` for any
  Studio tournament (every view but injuries), so the handler fell back to
  `cl_tournament_view.render_studio`, which only emits plain HTML. `render_studio`
  fixtures ran `split_open_round(...)` and kept only the open round; the hub
  keyboard (`handlers/cl_tournament._keyboard`) only built stage tabs for stages
  in `{active, completed, archived}`.
- **Fix — Completed work:**
  - `services/cl_tournament_view.py`:
    - New `STUDIO_RELEASED_STATES`, `studio_stage_locked(stage)` and
      `studio_selection(session, tour, view, position)` (the `(plans, current,
      stage)` resolver, extracted from `render_studio`).
    - `render_studio` fixtures now renders **every** fixture; a round not yet
      open is kept and tagged `🔒` (via `league_schedule_service.open_round` +
      `is_round_locked`, suppressed for all-at-once release) instead of hidden,
      with a `🔒 marks a round…` legend. A locked stage (no fixtures yet) shows
      `🔒 This stage is locked — its fixtures open when <name> begins.`
    - `render_studio` table marks a locked stage header with `🔒` and gives a
      locked-stage standings message.
  - `services/cl_tournament_rich.py`:
    - New `studio_blocks(...)` — native-table twin of the Studio **table** and
      **fixtures** cards (returns `None` for other views → caller keeps plain
      HTML). Locked rounds get a `🔒` tag + "locked" state cell; locked stages
      get the lock message. Uses only existing `rich_message` primitives.
    - `render_blocks`: moved the `tournament_studio.is_enabled(...)` guard
      **inside** the `try`, so a `None`/failing session now falls back to HTML
      instead of raising `AttributeError` (fixes the pre-existing failure in
      `test_rich_text_surfaces.py::...returns_none_instead_of_raising`).
  - `handlers/cl_tournament.py`:
    - `_keyboard` now builds a tab for **every** stage, prefixing locked ones
      with `🔒`.
    - `_show` and `ct_view_callback` now also call `ctr.studio_blocks(...)` so
      Studio table/fixtures send native rich blocks (HTML stays the fallback).
- **Modified files:** `services/cl_tournament_view.py`,
  `services/cl_tournament_rich.py`, `handlers/cl_tournament.py`,
  `tests/test_tournament_studio.py`.
- **Known bugs:** none introduced. One pre-existing baseline failure
  (`test_rich_text_surfaces.py::ChallengeLeagueViewBlockTests::
  test_a_builder_that_blows_up_returns_none_instead_of_raising`) was fixed as
  part of this change (it was the Studio `is_enabled` guard being outside the
  try). Verified pre-existing by running the baseline before any edit.
- **Test results:**
  - Baseline (before edits), `pip install "pytest-asyncio<1"` then
    `pip install -r requirements.txt --ignore-installed blinker`:
    `python -m pytest tests/test_tournament_studio.py
    tests/test_rich_text_surfaces.py tests/test_tournament_team_schedule.py
    tests/test_league_schedule.py -q --asyncio-mode=auto`
    → **1 failed, 83 passed** (the guard failure above).
  - After the change, same four suites plus
    `tests/test_tournament_presentation.py tests/test_tournament_rounds_and_sim.py`
    → **150 passed**. One Studio test
    (`test_preview_release_and_legacy_opt_in`) was updated: it asserted the old
    "No released fixtures" hiding; it now asserts the locked round is shown with
    `🔒` and that the tag clears once the round opens.
  - Added `test_studio_rich_blocks_show_locked_schedule` covering native table
    output and the locked round/stage markers.
- **Next step:** none required for this fix. If wanted, give the Studio
  **teams/overview/journey** views native block twins too (today they still use
  plain HTML from `render_studio`, which is acceptable as they are simple lists,
  not columnar tables).

## 2026-12-06 · Studio schedule follow-up — /clsd full list, rich parity, 🔒🔐🔓

Follow-up to the section above, addressing two requests: the Studio tournament
cards should read as richly as the flat (non-Studio) ones, and `/clsd` should
list **every** match (not a per-stage summary), all with a clear lock vocabulary.

- **Three-lock vocabulary** (one meaning everywhere, in `cl_tournament_view`):
  `LOCK_OPEN="🔓"` a round open for play now · `LOCK_ROUND="🔒"` a later round in
  a released stage · `LOCK_STAGE="🔐"` a whole stage not released yet, plus
  `LOCK_LEGEND`. New `studio_fixture_lock(fx, open_rnd, at_once)` returns 🔓/🔒/""
  for a not-yet-played, round-gated league fixture (helper `_round_gated`).
- **`render_studio` (HTML):**
  - `fixtures`: pending fixtures now tagged 🔓/🔒 (completed ✅ struck, live 🔴);
    locked stage header/message uses 🔐; legend line printed when any lock shows.
  - `journey` (the `/clsd` answer for Studio): rewritten from a summary into the
    team's **full** match list grouped by stage, each line from the team's side
    (🏠/✈️, WON/LOST/TIED, 🔓/🔒), stage header marked 🔐 when still to come, with
    the per-stage rank/points line kept.
  - `table`: locked-stage marker switched to 🔐.
- **`cl_tournament_rich` (native blocks):**
  - `studio_blocks` fixtures enriched to match the flat twin: 🏠 home marker in
    the MATCH cell, 🌱 pitch, struck-through completed, a "👈 Your next matches"
    table for the viewer, 🔓/🔒 in the STATE cell, 🔐 for a locked stage, and a
    footer legend. Ordered by round then match.
  - New `_studio_team_schedule_blocks` — `team_schedule_blocks` now delegates to
    it for Studio tournaments (previously returned `None`), rendering the team's
    matches as one native table per stage with the lock vocabulary.
- **`handlers/cl_tournament`:** locked stage tabs now prefixed 🔐 (was 🔒).
- **Modified files:** `services/cl_tournament_view.py`,
  `services/cl_tournament_rich.py`, `handlers/cl_tournament.py`,
  `tests/test_tournament_studio.py`.
- **Tests:** updated `test_preview_release_and_legacy_opt_in` (checks the
  fixture line's glyph flips 🔒→🔓 when its round opens, rather than whole-view
  membership — the legend now naturally names all three glyphs) and
  `test_studio_rich_blocks_show_locked_schedule` (asserts 🔓+🔒 on the open
  stage, 🔐 + "still to come" for the unpublished stage, and that `/clsd`
  `team_schedule_blocks` returns a per-stage native table with locks).
  `python -m pytest tests/test_tournament_studio.py
  tests/test_rich_text_surfaces.py tests/test_tournament_team_schedule.py
  tests/test_league_schedule.py tests/test_tournament_presentation.py
  tests/test_tournament_rounds_and_sim.py -q --asyncio-mode=auto` → **150 passed**.
- **Next step:** none required. The Studio overview/teams views still use plain
  HTML (simple lists); give them block twins too if full parity is wanted.

---

## HitFest 2.0 — topics 5–8 (menu, modes, registration, global match protection)

**Status: complete, tested, ready to commit on `ccr-a2dc84c0-w782o7`.** Topics
1–4 shipped earlier (commits 76912af, 8fc8612).

### Completed work
- **Topic 5 (menu):** branded single `/hitfest` setup card — title/tagline, four
  native format buttons, Ranked/Casual toggle (a config flag on the one battle,
  not a second lobby), Rules/Cancel. Live battle ⇒ reopen, never duplicate.
- **Topic 6 (modes):** new `services/hitfest_modes.py` registry — 4 enabled
  built-ins + 10 declared-but-disabled experimental modes; `params()`/`is_enabled()`/
  `menu_modes()`/`get()`.
- **Topic 7 (registration):** host auto-enrolled at create; in-place lobby
  updates; config-driven window (`hitfest.registration_seconds`, 90s) and cap
  (`hitfest.max_participants`, 10); join dedupe + CMU-user validation;
  auto-start when full / host early start; ownership transfer when host leaves;
  last-leaver cancels; `joined_at` stored on each participant.
- **Topic 8 (global match protection):** reservation-free — lock implicit in the
  battle row (participant while `active_slot` non-null, freed at `results`).
  `services/hitfest_lock.py` (fail-open, sole coupling). Two fail-open hooks in
  `handlers/match.py` (`_active_match_for_user(include_hitfest)` reverse +
  gameplay gates; `_active_match_in_chat` group) + `hitfest` branches in
  `_user_busy_message`/`_chat_busy_message`. Forward checks in `handlers/hitfest.py`
  create/join. Saved-match revive bypass patched. Single-canonical-message
  presentation (rich card + native keyboard, edited in place; legacy control id
  tolerated).

### Modified / new files
- **NEW** `services/hitfest_lock.py` — busy lookups + `busy_shim` + diagnostics.
- **NEW** `services/hitfest_modes.py` — mode registry.
- `handlers/hitfest.py` — menu/render/publish (single message), callback
  (fmt_/ranked/casual/rules/join auto-start/leave transfer), forward checks,
  `_busy_text`, `RULES_SHORT`, config helpers.
- `handlers/match.py` — two fail-open hooks + two busy-message branches.
- `services/hitfest_service.py` — `create(chat, owner, creator=None)` auto-enrol.
- `services/hitfest_engine.py` — `participant(..., joined_at=None)`.
- `services/saved_match_service.py` — revive HitFest-lock check.
- `tests/test_hitfest.py` — mode-registry tests.
- `tests/test_hitfest_lifecycle.py` — MatchProtectionTests + RegistrationTests.
- `docs/HITFEST.md` — topics 5–8 section.

### Test results (env per CLAUDE.md: `pytest-asyncio<1`, `--asyncio-mode=auto`)
- `tests/test_hitfest.py tests/test_hitfest_lifecycle.py` → **26 passed**.
- Regression (shared consumers) — compared with the two shared-file edits
  (`handlers/match.py`, `services/saved_match_service.py`) stashed vs applied:
  `test_super_over test_play_super_over test_saved_matches test_match_outcome
  test_match_controls test_match_resolver test_match_completion_logic
  test_bot_match_flow` → **8 failed / 179 passed BOTH ways ⇒ 0 new failures.**
  The 8 are pre-existing (RNG-flaky super_over reprieve tests + known
  saved-match ODI pause + play-super-over expiry/cancel). One super_over RNG
  test flips between runs regardless of the change.

### Known / pre-existing
- Simultaneous-start race (no unique lock row) — documented, mitigated by
  chat/revision locks. Pre-existing infer-from-rows design property.
- Pre-existing failures above are NOT from this session (verified by stash).

### Next step
Commit topics 5–8 and push to `ccr-a2dc84c0-w782o7`. No PR/merge/deploy without
approval. Remaining HitFest topics (9+) are untouched.

---

## HitFest 2.0 — topics 9–13 (elite pool, minimal ratings, arcade engine, tactics, Super Over rules)

**Status: complete, tested, ready to commit on `ccr-a2dc84c0-w782o7`.**
This batch **rebuilt the HitFest batting/scoring core.**

### Completed work
- **Topic 9 (elite pool):** `hitfest_players.pick_trios` — per-manager trio of 3
  distinct real 92+ cricketers (deduped by `base_id = parent_player_id or id`);
  `_card` now carries base_id/gender/version/attrs. `allocate` builds trios +
  real bowlers and **blocks on shortfall** (`engine="blocked"` → service cancels
  with `shortfall_report`). Fictional `Batter N`/`AI Pace`/`AI Spin` removed from
  the live path; `start()` builds the prepared schedule from real bowler cards.
  Handler: `🔀 Batting Order` (reorder, not reroll) + `✅ Ready` in ready_check/
  prediction.
- **Topic 10 (ratings minimal):** `compress_rating` kept; added `_clamp_gap`
  (`MAX_RATING_GAP=2.0`) so the net bat–bowl tilt is bounded; no traits/confidence
  passed (no stacking); no DB rating writes. Validated by a 92-vs-99 simulation.
- **Topic 11 (Arcade preset):** new `services/hitfest_arcade.py` (reference table,
  `BOUNDARY_REFERENCE=70`, `RUN_TARGET`, `ALPHA=0.65`, `flags()`). `hitfest_ball`
  adds `_arcade_boost`: for a suitable attacking shot it mixes the engine run
  distribution toward the arcade target (never touches wickets/extras/free-hit,
  no forced six). Calibration test measures both denominators (~67–68% per legal
  ball).
- **Topic 12 (tactics):** new `services/hitfest_tactics.py` delivery→suitable-shot
  map; `Flick` added to `E.SHOTS`; keyboard pairing updated; suitability hint in
  the active render. Advisory only — wrong shots keep full engine risk.
- **Topic 13 (Super Over rules):** `hitfest_engine` innings rework — 3-batsman
  innings with strike rotation (odd runs rotate; wides/no-balls don't consume a
  legal ball), 2 wickets end the innings, reserve replacement, per-batsman
  scorecards (`_round_summary`/`batter_totals`), per-round AI bowling figures
  (`bowling_figures`), multi-over aggregation, nobody stopped for overtaking.
  Schema `v=3`; `total`/`standings`/`reward_plan` unchanged; v1/v2 still render.

### Modified / new files
- **NEW** `services/hitfest_arcade.py`, `services/hitfest_tactics.py`.
- `services/hitfest_players.py` — `_card` fields + `pick_trios`.
- `services/hitfest_engine.py` — trio allocate + block, innings model (strike
  rotation/scorecards/bowling figures), real-bowler schedule, `Flick`, schema v3.
- `services/hitfest_ball.py` — arcade preset import, gap clamp, arcade run-reshape.
- `services/hitfest_service.py` — allocation blocks → cancel with report.
- `handlers/hitfest.py` — trio reveal, striker line + suitability hint, individual
  scorecards + bowling figures, `🔀 Batting Order`/`✅ Ready`, blocked reason,
  keyboard/callback for order/ready.
- `tests/test_hitfest.py` (+strike rotation, extras, multi-over, tactics, clamp,
  arcade constants), `tests/test_hitfest_lifecycle.py` (+trio allocation, block,
  scorecards, multi-over aggregate), **NEW** `tests/test_hitfest_arcade.py`.
- `docs/HITFEST.md` — topics 9–13 section.

### Test results (env per CLAUDE.md)
- `tests/test_hitfest.py tests/test_hitfest_lifecycle.py tests/test_hitfest_arcade.py`
  → **43 passed**. Calibration prints per-delivery/per-legal boundary ≈67–68%
  (target ~70%, conditional) and 92-vs-99 parity.
- Regression (shared consumers) unchanged vs baseline: `test_super_over
  test_play_super_over test_saved_matches test_match_outcome test_match_controls
  test_match_resolver test_match_completion_logic test_bot_match_flow` →
  **8 failed / 179 passed = 0 new** (same pre-existing RNG-flaky super_over +
  known saved-match/play-super-over failures). This batch touched only
  HitFest-local modules + the handler, so the shared engine is byte-unchanged.

### Decisions / limitations
- **User-confirmed:** pool shortfall → block + report (synthetic fallback removed
  from live play). HitFest will not start on a DB without enough 92+ players.
- Bare Player cards carry **no owned traits** (traits are a roster concept), so
  HitFest uses real style/category/attribute specialization, not the trait
  inventory, and passes no traits to the engine (also prevents stacking).
- 70% boundary is a **conditional** target; measured ≈67–68% per legal ball,
  reported both ways, tuned via `ALPHA`, never forced.

### Next step
Commit topics 9–13 and push to `ccr-a2dc84c0-w782o7`. No PR/merge/deploy without
approval. Remaining HitFest topics (14+) untouched.

## HitFest 2.0 — Topic 14 (ball-by-ball turn system)

### Completed
Per-delivery turn system: timing, committed delivery tickets, single-miss
timeout auto-play, AFK handling, manual/auto distinction, ranked manual gate.

### Modified files
- `services/hitfest_engine.py` — `READY_SECONDS=30`/`PREP_SECONDS=20`/
  `SHOT_SECONDS=15`/`AFK_MISSES=3`; `PHASE_SECONDS["ready_check"]=30`;
  `participant()` adds `missed`/`timeouts`; `delivery_ticket()` + `is_afk()`;
  `_apply_delivery(source=...)` records `seq`/`source`/`auto` + miss streak;
  `simulate(source=...)`, `_simulate_legacy`/`_resolve_v4` thread it;
  `auto_delivery()` (one ball) + `_auto_shot()`; `auto_over()` marks source;
  `reward_plan(min_manual_fraction)` + `manual_ok()` (ranked manual gate).
- `handlers/hitfest.py` — `import json`; `afk_misses()`/`afk_seconds()`/
  `_delivery_deadline()`; `publish` stamps the per-delivery deadline AND commits
  `state["delivery"]` (the 7-field ticket) at publish; shot callback resets the
  clock to 0 so the next ball gets a fresh timer; sweeper timeout now
  `auto_delivery(source="timeout")` for ONE ball + AFK fast-forward (short
  clock) instead of auto-playing the whole over; recovery resume re-stamps;
  render shows auto-ball markers (`_ball_symbol`) + an AFK line.
- Tests: `tests/test_hitfest.py` (+7: timing constants, ticket fields, one-ball
  timeout, miss-streak reset/participation, auto-button-not-a-miss, unique
  sequence, ranked manual gate); `tests/test_hitfest_lifecycle.py` (+2:
  single-delivery timeout in a live V4 battle, auto-only battle completes with
  no rewards).
- `docs/HITFEST.md` — topic 14 section.

### Test results (env per CLAUDE.md)
- `tests/test_hitfest.py tests/test_hitfest_lifecycle.py tests/test_hitfest_arcade.py`
  → **52 passed** (was 43; +9 new).
- Shared-consumer regression (`test_super_over test_play_super_over
  test_saved_matches test_match_outcome test_match_controls test_match_resolver
  test_match_completion_logic test_bot_match_flow`) → **8 failed / 179 passed =
  0 new** (same pre-existing failures; this batch touched only HitFest-local
  modules + the isolated handler).
- App/handler import OK; render smoke across active/AFK/auto renders correctly;
  delivery ticket carries all 7 identity fields.

### Decisions
- Timeout = exactly ONE auto-played ball, then a fresh full shot clock — a single
  miss never auto-plays the over. AFK (≥ configurable consecutive misses) is the
  only path that fast-forwards, still one ball at a time, each marked auto.
- `manual`/`auto`/`timeout` source on every delivery; `missed` resets on any
  manual shot; the voluntary Auto-play button is neither a miss nor manual.
- Ranked rewards keep the existing ≥50% manual-participation gate (now explicit
  via `manual_ok`), so an all-auto / AFK innings earns nothing.
- Ownership guard already blocks spectators/admins from batting; admins keep only
  `/hitcancel`.

### Next step
Commit topic 14 to `ccr-a2dc84c0-w782o7` (no PR/merge/deploy without approval).

## HitFest 2.0 — Topic 15 (LIVE BATTLE CENTRE renderer)

### Completed
Broadcast-style live renderer rewrite. Presentation only — no engine, probability,
lifecycle or scoring change (verified: diff touches only the handler render path +
a new pure view-model module; shared engine byte-unchanged).

### New / modified files
- NEW `services/hitfest_arena.py` — pure, Telegram-free view-model: `ruleset`,
  `is_one_over_classic`, `over_notation`, `round_scores` (prev+round==total →
  62+24=86), `round_best`, `overall_leader`, `lead_intel`/`lead_line` (distinct
  round vs overall, "7 off 2 / 9 off 2", no win claim, no 36 cap), `timeline`
  (legend + extras-in-place + `○`), `round_progress`, `headline` (evidence-based
  boundary streaks / wicket / extra / free-hit / auto).
- `handlers/hitfest.py` — `render` rewritten to native blocks + compact HTML
  fallback (shared view-model); new `_render_lobby/_render_preplay/_render_active/
  _render_result` and five `_d_*` expandable `details` builders; keyboard reflow
  to two rows of four shots; final-state `[📖 Rules]` keyboard. Removed the
  superseded `_striker_card_line`/`_ball_symbol`/`_scorecard_line` line helpers.
  `publish`/transport/keyboard-below/lifecycle untouched; `render` keeps its
  `(blocks, fallback)` contract.
- `docs/HITFEST.md` — topic 15 section.

### Test results (env per CLAUDE.md; baseline 52)
- `tests/test_hitfest.py tests/test_hitfest_lifecycle.py tests/test_hitfest_arcade.py`
  → **58 passed** (+6: 5 pure arena view-model tests incl. 62+24=86, distinct
  7-off-2 / 9-off-2, timeline legend/extras/unplayed, evidence-based headline,
  1-over hides scaffolding; +1 DB-backed render smoke for 1- and 5-round at
  active and completed asserting ARENA heading, timeline, tables + details, and
  the compact fallback numbers).
- Shared-consumer regression unchanged: **8 failed / 179 passed = 0 new**.

### Decisions / limitations
- Final controls = `[📖 Rules]` only (user-confirmed: no fake rematch/replay
  buttons; records/replay live in expandable sections; rematch deferred).
- Keyboard stays as native inline markup BELOW the body (no `native_buttons`), so
  controls never enter the rich body.
- No live Telegram client here → rendered examples are unit/snapshot mockups, not
  screenshots; no cross-client parity claimed.

### Next step
Commit topic 15 to `ccr-a2dc84c0-w782o7` (no PR/merge/deploy without approval).

## PR 632 — Recover HitFest battles, Telegram cleanup and interrupted admin actions

Baseline 7af71aa3. DATABASE_URL=sqlite:////tmp/632-baseline.db .venv/bin/python -m pytest --asyncio-mode=auto -q tests/*hitfest* passed 239 tests outside sandbox (asyncio.to_thread stalled inside). DATABASE_URL=sqlite:////tmp/632-check.db .venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_hitfest_lifecycle.py passed 105 after changes.
handlers/hitfest.py and services/hitfest_{admin,service,migration}.py handle recovery, polls, claim expiry, AFK settings, controls and audit failures. Corrected defaults in community_config_service, admin_hitfest.py audit commit and template CSRF. Added lifecycle regressions. Next fix extra scoring in services/hitfest_engine.py, then records, progression retries and match protection. Live Telegram untested.

## PR 632 — Correct HitFest extras, boundary rates, power cards and round evidence

services/hitfest_engine.py accounts for penalties, strike and batting runs. Updated hitfest_stats, arena, commentary, drama, highlights, intel, players, powercards, handlers/hitfest.py and tools/hitfest_calibration.py to keep results consistent. Added test_hitfest.py coverage.
DATABASE_URL=sqlite:////tmp/632-check.db .venv/bin/python -m pytest --asyncio-mode=auto -q tests/*hitfest* returned 241 passed and one allowance test assuming pending cards can overwrite each other. Updated test_hitfest_powercards.py to play each card. .venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_hitfest_powercards.py tests/test_hitfest_stats.py passed 22. Next persist completion retries, check ranked and career eligibility and restore guards. Re-run all HitFest tests.

## PR 632 — Persist HitFest completion retries and evaluate spectator achievements

models_hitfest.py and database.py add progression_pending with an existing-table migration. services/hitfest_service.py commits this flag with results, retries idempotent work for the original period, checks voters after resolution and retries earned challenge rewards. handlers/hitfest.py drives retries. tests/test_hitfest_lifecycle.py and tests/test_hitfest_progression.py cover interrupted completion, rendered results and spectator titles.
DATABASE_URL=sqlite:////tmp/632-check.db .venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_hitfest_lifecycle.py tests/test_hitfest_progression.py passed 135. Next enforce ranked week eligibility and separate legacy batting evidence. Existing completed battles default to no pending work to avoid replaying historic awards.

## PR 632 — Use eligible ranked battles and recorded batting evidence in HitFest stats

services/hitfest_service.py applies standard records filters, excludes unrated accounts, preserves legacy rematch parents, separates legacy totals from rates and defers incomplete championship weeks. handlers/hitfest.py reads ranked profiles and limits ranked formats. Regression coverage in tests/test_hitfest_lifecycle.py and tests/test_hitfest_progression.py.
DATABASE_URL=sqlite:////tmp/632-check.db .venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_hitfest_lifecycle.py tests/test_hitfest_progression.py passed 135. Next serialize HitFest entry against saved match restore and test /continue and rollback.

## PR 632 — Serialize HitFest registration with match restoration and guard cross-chat resumes

services/hitfest_lock.py isolates optional PostgreSQL reads in savepoints. services/hitfest_service.py and services/saved_match_service.py lock the same captains through registration and restoration. handlers/cipl_pause.py checks other chats and handlers/hitfest.py checks all active match statuses. Added rollback and admission coverage in tests/test_hitfest_lifecycle.py and tests/test_saved_matches.py.
Initial combined HitFest and saved-match run had 3 failures. The new test needed its HitFest table on the swapped engine. The two ODI warnings also failed on 7af71aa3 in /tmp/632original with DATABASE_URL=sqlite:////tmp/632-original-saved.db /workspace/CCM26/.venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_saved_matches.py (29 passed). Bound the harness to its test session and Match mapping.
DATABASE_URL=sqlite:////tmp/632-check.db .venv/bin/python -m pytest --asyncio-mode=auto -q tests/*hitfest* tests/test_saved_matches.py tests/test_super_over_boundaries_v3.py tests/test_super_over_incidents.py tests/test_button_access.py tests/test_community_arena.py passed 353 tests plus 76 subtests. PYTHONPATH=. DATABASE_URL=sqlite:////tmp/admin632.db .venv/bin/python /tmp/admin632.py passed a temporary Flask-WTF test of both forms, queue and audits with a stub base template. .venv/bin/python /tmp/check632.py compiled changed Python sources per commit. Next check GitHub for new commits and reviews. Live Telegram and PostgreSQL concurrency remain unverified.

## PR 632 follow-up on 1b557bea

Confirmed four review findings. services/hitfest_service.py now evaluates registered spectators without a batting record. services/hitfest_challenges.py checks automatic deliveries including extras. services/hitfest_stats.py uses off-bat runs in tactical splits and requires the final boundary to change the outright leader, accounting for tie-breaks and Street adjustments. Extraction schema 6 triggers stats backfill. Older logs without sequence evidence cannot prove a final-ball win. Existing awards remain intact.
DATABASE_URL=sqlite:////tmp/632review.db .venv/bin/python -m pytest --asyncio-mode=auto -q tests/test_hitfest_{progression,stats}.py passed 38 baseline, then failed all four regressions, then passed 39 after fixes. DATABASE_URL=sqlite:////tmp/632review.db .venv/bin/python -m pytest --asyncio-mode=auto -q tests/*hitfest* passed 245 outside the sandbox. Added a Street threshold case and repeated the focused command, 40 passed. git diff --check passed.
Next check GitHub for new reviews on this commit. No live Telegram or PostgreSQL testing.

## Rewind 2026 automatic daily reminders (December 22)

Base main commit c704389. Implemented private automatic 09:00 and 20:00 IST DMs (21:00 on final day) for registered captains with any unfinished unlocked chapter. No event opt-in needed; /notifications off, bans, restrictions, reset accounts and blocked DMs remain respected. Added models_rewind.RewindReminder with a composite primary key (telegram captain, chapter date, slot), services/rewind/reminders.py (bounded worker, conditional claims, retry on explicit flood rejection, no retry after ambiguous send, calendar gate), job registration in handlers/rewind.py, opt-out copy in handlers/notifications.py, .env.example switch and operator guide updates. Table is additive via existing database.init_db() registration. No currency payout changes: previous gold 10/10 Legacy stays and wallet reward amounts remain for the owner to choose.

Baseline: env -u ALL_PROXY -u all_proxy PYTHONPATH=../rdeps DATABASE_URL=sqlite:///../rewind-before.db python -m pytest -q --asyncio-mode=auto tests/test_rewind*.py --tb=short — 40 passed. After implementation: env -u ALL_PROXY -u all_proxy PYTHONPATH=../rdeps DATABASE_URL=sqlite:///../rewind-after.db python -m pytest -q --asyncio-mode=auto -W ignore::DeprecationWarning tests/test_rewind*.py --tb=short — 55 passed (including 15 reminder cases). Tests cover time boundaries, mixed audience, opted-out users, completed users, pending catch-up, restart deduplication, 4 concurrent reservation attempts, explicit rate limit retry, blocked and ambiguous Telegram errors, pause. No failures in this focused baseline. No live Telegram, Neon, merge or deployment performed. Next: review PR, test on a separate staging bot with simulated time, approve reward design and deploy with owner authorization.

## Rewind 2026 top-ten pack prizes (PR 669 follow-up)

Owner selected ranks 1–3 Ultimate Legend Pack, 4–8 Legend Pack, 9–10 Mixed Pack. Added the /rewind prizes screen, a calendar button and reward copy in the automatic reminders. The standalone prize board qualifies 10/10 finishers only, sorted by wins, successful Day 10 target, earliest full completion and Telegram ID as exact tie fallback. The inclusive Hall of Memories stays unchanged. Two additive tables freeze ranks and record payouts, serialized with one settlement row. The main bot checks settlement every five minutes, starting after 00:05 IST on January 1, and removes that job once all rewards are paid. Existing pack_service.grant_pack adds unopened inventory with source rewind_2026; no balance deductions or repeat rewards if opened. Missing or ambiguous active pack names leave the affected ranks pending (Mixed Pack is not a default pack; verify live catalogue before release). Other eligible ranks still receive their exact packs. Currency rewards previously proposed are not added. No production DB access, Telegram send, merge or deployment.

Baseline 55 Rewind tests passed from reminder change. Command: env -u ALL_PROXY -u all_proxy PYTHONPATH=../rdeps DATABASE_URL=sqlite:///../rewind-prizes.db python -m pytest -q --asyncio-mode=auto -W ignore::DeprecationWarning tests/test_rewind*.py --tb=short — 61 passed, including rank, freeze, missing/duplicate catalogue name, concurrent payouts, re-run after opening, completion marker and command coverage. git diff --check passed. Next: review PR, verify exact active Mixed Pack exists and test January settlement on staging before authorized deployment.

## 2026-12-22 — ISPL T10 street-cricket format, Phase 1 foundation

Adding ISPL (Indian Street Premier League) T10 as a new format, per the user's
ISPL T10 Rulebook 2024. Plan: phased build, interactive over-by-over first,
faithful 50-50 challenge. Full plan in the session's plan file.

**Baseline (clean tree, before any ISPL change).** Deps installed per CLAUDE.md
(`pip install -r requirements.txt --ignore-installed blinker`, `pip install
"pytest-asyncio<1"`). `python -m pytest tests/test_sim_match.py
tests/test_sim_engine.py tests/test_match_dynamics.py tests/test_cipl_approach.py
tests/test_sim_handler.py --asyncio-mode=auto` → **190 passed, 2 failed**. Both
failures are pre-existing and unrelated to ISPL: `test_match_dynamics.py::
test_level_scores_go_to_sixes_before_fours` and `::test_a_replay_swaps_who_bats_
first_and_carries_the_restrictions` — the super-over `fake_innings` test helper
in those tests omits the `bat_form`/`bowl_form` kwargs that
`services/match_dynamics.py::simulate_super_over_innings` now passes
(`TypeError: ... unexpected keyword argument 'bat_form'`). Verified pre-existing
by running on the untouched tree. "No new failures" from here means against this
baseline.

**Completed this step (format foundation).**
- `services/match_formats.py` — new `FORMATS["ISPL"]` (overs 10, max 2/bowler,
  powerplay_end 2 = the mandatory bowling PP, death_start 8, `ispl: True`) and
  aliases ISPL / STREET / STREETCRICKET.
- `services/ispl_rules.py` — **new**, single source of truth for every ISPL
  tunable + pure helpers: `is_ispl`, `fifty50_adjustment`/`fifty50_credit_runs`/
  `fifty50_target_met`/`normalize_fifty50_target` (±50% team extras, .5 rounds
  down, 1-run/maiden→0), `fifty50_bowler_eligible`/`is_u19` (≤1 prior over, not
  U19), `nine_run_probability` (conditional upgrade of a six), power-play window
  helpers (bowling PP 1-2, batting PP 3-9 forced over 9), tape min 1/max 2.
- `tests/test_ispl_rules.py` — **new**, 17 tests incl. the rulebook's own 50-50
  worked examples (20→+10, 21→+10, 12→-6, 13→-6, 1/maiden→0). All pass.

Verify: `python -m pytest tests/test_ispl_rules.py --asyncio-mode=auto` → 17
passed.

**Next step (exact).** Engine hooks in the ISPL over wrapper: (1) tape-ball
`weight_hook` tilt and (2) post-outcome 6→9 upgrade, in `services/cipl_match.py`
(and `services/sim_match.py`). First grep `== 6`, `"Six"`, `sixes`, `fours` in
`services/cipl_match.py`, `services/sim_match.py` and the scorecard renderers to
confirm `runs=9` flows to batter+team totals and renders, then add the 9-run
branch. No handlers/commands wired yet; nothing is user-reachable so far.

### ISPL step 2 — special-over engine hooks in the interactive (over-by-over) engine

Added the two per-ball ISPL mechanics to the shared rules module and wired them
into `services/cipl_match.py` (the /cipl-style Approach engine). The instant
`/sim` engine (`services/sim_match.py`) is wired in the /sim ISPL step, reusing
the same helpers.

- `services/ispl_rules.py` — added `maybe_upgrade_six_to_nine(oc, rating,
  approach, rng)` (6→9 only on a clean legal six off the bat; returns a copy
  with `runs=9, nine_run=True`), `tape_ball_weight_hook()` (returns a
  weights→weights hook applying `TAPE_WEIGHT_TILT`), and `TAPE_WEIGHT_TILT`.
- `services/cipl_match.py`:
  - import `ispl_rules`; `_ispl = ispl_rules.is_ispl(state)` in `simulate_over`.
  - `_new_bat_stat()` gains a `"nines"` counter.
  - tape hook composed into `weight_hook` when `(over_idx+1) in state["tape_overs"]`.
  - 6→9 upgrade applied right after the drama mix-up (inside the outcome-compute
    block, using the seeded `_ball_rng` and `batter_adapted` rating).
  - normal-run branch counts `bs["nines"]` for a 9 (kept OUT of the six tally);
    strike does NOT swap on a 9 (crowd boundary, no running) — the only odd run
    value that doesn't rotate.
  - `_run_text` has a NINE STREET RUNS commentary line.

The six→nine upgrade is gated on `oc.type=="run"`, not an extra, so a six off a
no-ball/free-hit is never upgraded (keeps the no-ball branches untouched).
Nothing designates tape overs yet (that's the tape-ball-selection step), so
`state["tape_overs"]` is empty and the tape hook is dormant until then.

Verify: `python -m pytest tests/test_ispl_rules.py tests/test_cipl_approach.py
tests/test_cipl_drama.py --asyncio-mode=auto` → 142 passed.
Regression: `... tests/test_sim_match.py tests/test_sim_engine.py
tests/test_cipl_approach.py tests/test_match_dynamics.py` → 189 passed, 2 failed
(the same two pre-existing match_dynamics super-over helper failures from the
baseline; no new failures).

**Next step (exact).** 50-50 over faithful challenge: new `A_PICK_FIFTY50_
CHALLENGE` action in `services/match_state_store.py` + a `get_next_action` branch
that raises it after over 5 of each ISPL innings; handler UI in
`handlers/cipl_play.py`; store `state["fifty50"]`; resolve with
`ispl_rules.fifty50_adjustment(...)` as team extras after the chosen over, with
the challenged bowler forced and tape suppressed for that over.

### ISPL step 3 — 50-50 over engine resolution + ISPL match state

The faithful 50-50 resolution now runs in the interactive engine; the UI to
*capture* the challenge is the next step. `build_cipl_state(..., ispl=True)`
makes a 10-over Approach match an ISPL match.

- `services/cipl_match.py`:
  - `build_cipl_state` gains `ispl=False`; when true the state carries
    `ispl=True`, `match_format="ISPL"`, and the per-innings ISPL decision state
    `tape_overs=[]`, `fifty50=None`, `batting_pp=None` (ball_format stays "T20"
    for the ordinary 6-ball over structure).
  - After an over completes, if it was the designated 50-50 over
    (`state["fifty50"]["over"] == current_over`), apply
    `ispl_rules.fifty50_adjustment(over_runs, target)` to `total_runs` and
    `extras_total` (clamped ≥0), mark it resolved and record
    over_runs/adjustment/met. Personal batting/bowling figures are untouched.
  - Tape hook now also excludes the 50-50 over (§59a-iii).
  - Over summary carries `fifty50` / `tape_ball` / `nines` for the card.
- `tests/test_ispl_engine.py` — **new**, 7 integration tests driving
  `simulate_over`: 50-50 met (+10 extras, personal untouched), miss (-6),
  1-run→0, resolve only on the designated over, 6→9 upgrade (credits batter,
  nines tally, no strike change, not a six), tape over flagged, tape suppressed
  on the 50-50 over.

NOTE on the innings break: `tape_overs`/`fifty50`/`batting_pp` must be RESET for
innings 2 — not yet done (the innings-break reset lives in handlers/cipl_play.py
transition code, wired in the handler step). The engine reads these keys; a
fresh innings 2 needs them cleared.

Verify: `python -m pytest tests/test_ispl_rules.py tests/test_ispl_engine.py
tests/test_cipl_approach.py tests/test_cipl_drama.py
tests/test_batting_milestone_balls.py tests/test_sim_match.py
--asyncio-mode=auto` → 169 passed.

**Next step (exact).** Batting-powerplay phase effect (over scores as a
powerplay over when `batting_pp == current_over`), then the interactive handler
UI in handlers/cipl_play.py: the strategic-timeout 50-50 screen (target + bowler
+ over 6/7/8, forced over 8 if declined), the tape-over toggle on the bowler
screen (min1/max2, auto-force), and the batting-PP toggle on the batting screen
(overs 3-9, forced over 9). Reset the ISPL per-innings state at the innings
break. Then AI decisions, /ispl + /isplbot + /sim ISPL, and surfacing.

### ISPL step 4 — ISPL power-play phase + per-innings reset helper

- `services/cipl_match.py::approach_phase` now treats ISPL specially: overs 1-2
  (mandatory bowling PP) and the over the batting side takes its batting PP
  (`state["batting_pp"] == over`) both return "powerplay"; last ~20% is death;
  else middle. This is the one shared phase definition the engine AND the AI
  captain read, so a batting-PP over scores and is reasoned about as a PP over.
- `services/ispl_rules.py::reset_innings_state(state)` clears
  `tape_overs/fifty50/batting_pp` — call at the innings break and at each sim
  innings start.
- `tests/test_ispl_engine.py` +2 tests (phase, reset). Full file: 9 passed.

**Status / remaining Phase 1 work.** The ISPL *rules engine* is complete and
tested for the interactive (over-by-over) path: format, tape-ball physics, nine
street runs, the faithful 50-50 resolution, and the ISPL power play all work in
`services/cipl_match.py` and are covered by `tests/test_ispl_rules.py` (20) and
`tests/test_ispl_engine.py` (9). What remains is the *surfacing* layer, which is
large and forks by surface:
  1. Interactive handler UI in `handlers/cipl_play.py` (7.6k lines, shared with
     live ranked /cipl): three new decision screens (50-50 strategic timeout;
     tape-over toggle on the bowler screen; batting-PP toggle on the batting
     screen), their Mini App parity, resume/recovery and callback routing, plus
     the innings-break reset call. This is the bulk of the interactive work.
  2. AI ISPL decisions (shared by /isplbot and /sim).
  3. `/ispl` + `/isplbot` command entry points (model: letsplay.py / lpbot.py).
  4. `/sim ISPL` (port the per-ball hooks + 50-50 forced-bowler/resolution into
     the separate `services/sim_match.py` loop).
  5. Over-card / scorecard surfacing of the special-over results.

### ISPL step 5 — the special-over decision layer (pure, pre-UI)

The server-side rules for the three interactive ISPL decisions, ready for the
handler to drive. All pure (no Telegram/DB) and fully tested.

- `services/match_state_store.py` — four new actions: `A_PICK_F50_OVER`,
  `A_PICK_F50_BOWLER`, `A_PICK_TAPE_OVER`, `A_PICK_BATTING_PP`.
- `services/cipl_picks.py` — four new pick kinds with validation + apply:
  `PICK_F50_OVER` (0 = decline, else over 6/7/8), `PICK_F50_BOWLER` (roster id),
  `PICK_TAPE_OVER` (0/1), `PICK_BATTING_PP` (0/1), plus `ISPL_PICK_SIDE` saying
  which captain owns each. Declining the 50-50 writes the forced over-8
  challenge with no bowler choice; a forced tape over / forced over-9 batting PP
  cannot be declined.
- `services/ispl_rules.py` — flow helpers used by BOTH the handler and the AI so
  a bot and a human get identical choices: `fifty50_due` (offered once, at the
  start of over 6), `fifty50_eligible_bowlers` (can bowl, not U19, ≤1 over),
  `fifty50_selectable_overs`, `declined_fifty50`, `is_fifty50_over`, `tape_due`
  ("forced"/"optional"/None, never on the 50-50 over, forced on the last over
  that can still carry the mandatory tape), `batting_pp_due` ("forced" on over
  9), and decline memories so a resume does not re-prompt in the same over.

**Design note.** The 50-50 target is fixed at the rulebook minimum of 16. The
bonus/penalty is ±50% of the over's runs *regardless of the target*, so naming a
higher target is strictly worse for the batting side — it cannot pay more. The
engine still takes an arbitrary target, so a target picker can be added later
without touching the engine; fixing it keeps the challenge to two taps
(which over, which bowler).

- `tests/test_ispl_picks.py` — **new**, 16 tests over the flow helpers and
  pick validation/apply.

Verify: `python -m pytest tests/test_ispl_rules.py tests/test_ispl_engine.py
tests/test_ispl_picks.py tests/test_cipl_approach.py
tests/test_cipl_impact_player.py tests/test_captain_review.py
--asyncio-mode=auto` → 182 passed.

**Next step (exact).** Handler UI in `handlers/cipl_play.py`. The per-over
transitions are explicit in `submit_pick` (PICK_BOWLER → A_PICK_BOWL_APPROACH →
_prompt_bowl_approach, etc.), so add: (a) prompt builders `_prompt_f50_over`,
`_prompt_f50_bowler`, `_prompt_tape_over`, `_prompt_batting_pp`; (b) callbacks
`cipl_f50over_callback` etc. via the existing `_run_pick_callback` +
`_pick_from_callback` (`cipl_<x>_<mid>_<value>`); (c) `submit_pick` branches for
the four kinds; (d) `_pick_actor_error` must honour `ISPL_PICK_SIDE`; (e) the
over-start path (`_prompt_bowler`) must first offer the 50-50 timeout when
`ispl_rules.fifty50_due(state)`, and on the 50-50 over force the challenged
bowler instead of asking; (f) call `ispl_rules.reset_innings_state` at the
innings break. Then AI (bot_captain), /ispl + /isplbot, /sim ISPL, surfacing.

### ISPL step 6 — AI decisions for the special overs (also the timeout defaults)

`services/ispl_ai.py` — **new**, pure heuristics over the match state, returning
exactly the values `services/cipl_picks.validate` accepts, shared by three
callers so they can never disagree: the AI captain in `/isplbot`, the instant
sim, and the live handler's **timeout defaults** (a captain who doesn't answer
"tape ball?" must not forfeit a match — the clock applies the AI's choice, the
same no-fine treatment the new-batsman pick already gets).

- `choose_fifty50_bowler` — the weakest eligible bowler; None if nobody is.
- `choose_fifty50_over` — earliest selectable over, or 0 (decline) when there is
  nobody worth challenging; declining concedes the forced over-8 challenge.
- `choose_tape_over` — compulsory when forced, else spends it on a pace bowler
  in the powerplay.
- `choose_batting_pp` — compulsory on over 9, else takes it once set (holds it
  at 3+ down early).

`tests/test_ispl_picks.py` +5 tests, including one that walks overs 1-10 and
asserts every AI choice passes `validate()` — the property the timeout path
depends on. 21 passed.

### ISPL step 7 — interactive handler UI (the three special-over screens)

The decision layer from step 5 is now driven by the live Approach handler, so a
human captain actually sees and taps the ISPL choices in `/cipl`-style matches.

- `handlers/cipl_play.py` — new ISPL section (after `_prompt_bat_approach`):
  - Prompt builders `_prompt_f50_over`, `_prompt_f50_bowler`, `_prompt_tape_over`,
    `_prompt_batting_pp`, each following the house pattern — bot-owned turns are
    answered instantly with no keyboard and no timer, human turns render the
    rows, `_edit_action_message`, then `_mark_prompt_delivered` (which sets
    `next_action` and arms the inactivity clock). ISPL prompts always render in
    chat: the Mini App has no screens for them yet.
  - Flow glue `_ispl_before_over` / `_ispl_after_bowler` /
    `_ispl_after_bowl_approach` inserted at the three seams of the per-over
    chain, so the ISPL order is: over start → (50-50 strategic timeout before
    over 6) → (challenged bowler forced on the 50-50 over) → bowler pick →
    tape ball? → bowling plan → batting power-play? → batting plan → over.
  - `_ispl_advance` resumes exactly where the chain was interrupted, so answering
    a special-over prompt never re-asks an earlier one or skips a later one.
  - `_ispl_auto` applies `services/ispl_ai` on timeout — no fine, no forfeit,
    the same treatment the new-batsman pick gets.
  - `_idle_actor` / `_pick_actor_error` / `_APP_TURN_TEXT` extended so the right
    captain is named as on the clock and the wrong captain gets a clear refusal.
  - Four callbacks: `cipl_f50over_callback` (`cipl_f50ov_`),
    `cipl_f50bowler_callback` (`cipl_f50bw_`), `cipl_tape_callback`
    (`cipl_tape_`), `cipl_battingpp_callback` (`cipl_bpp_`).
- `bot.py` — registers those four `CallbackQueryHandler`s.
- `services/cipl_match.py` — calls `ispl_rules.reset_innings_state` at the
  innings break, so the second innings starts with its own 50-50 challenge, its
  own tape-ball quota and its own batting power-play.

Verify: `python -m pytest tests/test_ispl_rules.py tests/test_ispl_engine.py
tests/test_ispl_picks.py tests/test_cipl_approach.py
tests/test_cipl_impact_player.py tests/test_cipl_no_rewind.py
tests/test_match_stall_recovery.py tests/test_saved_matches.py
--asyncio-mode=auto` → **253 passed**, 0 failed.

**Next step (exact).** End-to-end interactive flow test modelled on
`tests/test_bot_match_flow.py` (fake state store + fake Telegram bot, real
`handlers.cipl_play` functions): assert the full ISPL chain stops at each human
prompt and never runs the over early, that the bot answers its own side with no
keyboard and no armed timer, and that the timeout path applies the AI default.
Then `/ispl` + `/isplbot` entry points, `/sim ISPL`, and card surfacing.

### ISPL step 8 — end-to-end flow test (and two bugs it caught)

`tests/test_ispl_flow.py` — **new**, 16 tests. Modelled on
`tests/test_bot_match_flow.py`: the real `handlers.cipl_play` functions run
against a fake state store and a fake Telegram bot, so the wiring under test is
the shipped code. It asserts the four properties the chain must have: it stops
at whichever link the human owns and never bowls the over early; AI-owned links
are answered instantly with no keyboard and no armed timer; answering a tactical
turn resumes exactly where the chain was interrupted; and an unanswered turn is
settled by the AI's choice rather than a fine or a forfeit. Also covers the
rulebook edges from the handler's side — the timeout is offered once and only at
over 6, declining forces over 8 with no bowler pick, the challenged bowler is put
on without asking, the 50-50 over is never a tape over, forced links cannot be
declined, and the wrong captain cannot answer.

**Two bugs found and fixed in `handlers/cipl_play.py`.** The bot's own bowling
path does not go through `submit_pick`, so it bypassed both ISPL seams:

- `_bot_take_the_ball` went straight to the bowling plan, so **no tape-ball over
  was ever designated when the AI was bowling** — the mandatory tape over of
  §59a simply never happened in a `/isplbot` innings.
- the `_bot_bowls` branch of `_prompt_bowl_approach` went straight to the
  batting plan, so **the human batting captain was never offered the batting
  powerplay** when the AI was bowling.

Both now call the same `_ispl_after_bowler` / `_ispl_after_bowl_approach` gates
the human path uses. Verified by `git stash` of the handler: with the fix
reverted, exactly the two tests covering those paths fail
(`test_the_bot_bowling_still_bowls_its_mandatory_tape_over`,
`test_the_bot_answers_its_own_tactical_turns_instantly`) and the other 14 pass.

*Test-harness note.* `cipl_match.balls_bowled` is derived from `current_over`,
so a test that fast-forwards the over counter must assert `current_ball == 0`,
not `balls_bowled == 0`, to mean "this over has not started".
`cipl_picks.validate(state, next_action, kind, value)` **raises** on a bad pick,
it does not return `(ok, msg)`.

Verify: `python -m pytest tests/test_ispl_rules.py tests/test_ispl_engine.py
tests/test_ispl_picks.py tests/test_ispl_flow.py tests/test_bot_match_flow.py
tests/test_cipl_approach.py tests/test_cipl_impact_player.py
tests/test_cipl_no_rewind.py tests/test_match_stall_recovery.py
tests/test_saved_matches.py --asyncio-mode=auto` → **276 passed**, 0 failed.

**Next step (exact).** `/ispl` and `/isplbot` entry points. Model `/ispl` on
`handlers/letsplay.py` (own squads, human vs human) and `/isplbot` on
`handlers/lpbot.py`, both launching `cipl_match.build_cipl_state(..., overs=10,
ispl=True)`. Then `/sim ISPL` (port the per-ball hooks and the 50-50 resolution
into `services/sim_match.py` — note its `_new_bat_stat` needs `nines` and its
`runs % 2 == 1` strike swap needs the same nine-run guard the Approach engine
got), then over-card/scorecard surfacing of `fifty50` / `tape_ball` / `nines`,
then docs and a final regression against the recorded baseline.

### ISPL step 9 — /ispl and /isplbot

Neither command is a new flow. Both open the existing Lets Play flows with one
switch set, so the invitation, roster checks, pitch, toss, lineup cards,
over-by-over board, Mini App bridge, saving and resuming all behave exactly as
they already do:

- `handlers/ispl.py` — **new**, the two entry points. `/ispl` (alias
  `/streetcricket`) → `letsplay_handler(street=True)`; `/isplbot` (alias
  `/isplb`) → `lpbot_handler(street=True)`. The module docstring is the short
  statement of the format for whoever reads it next.
- `handlers/letsplay.py` — `letsplay_handler` takes `street=False`; when set the
  length is the rulebook's ten overs and no format token is parsed off the
  command. New `is_ispl_draft(draft)` (a draft carries `ball_format == "ISPL"`),
  used by `draft_format_label`, the lineup and toss cards, and `_launch_match`,
  which passes `ispl=True` to `build_cipl_state`.
- `handlers/lpbot.py` — `lpbot_handler` takes `street=False`: same guards, ISPL
  draft, ISPL heading and a `STREET_RULES_LINE` so a first-time captain knows
  what they are about to be asked. Its rematch button routes `mode == "ispl"`.
- `handlers/botlevel.py` — the difficulty prompt's `"ispl"` mode restarts
  `/isplbot`, and `length_banner` names the format.
- `handlers/cipl_play.py` — `_rematch_row` returns `botmatch_again_ispl` for an
  ISPL state (checked before `is_letsplay`, which an /ispl match also is).
- `services/cipl_match.py` — `format_label` names ISPL rather than "10 Overs".
- `bot.py` — registers both commands and publishes them in the slash menu.
- `BOT_COMMANDS.md`, `docs/Match-Types-Guide.md` (new section 29 + Contents) and
  the rebuilt `docs/Match-Types-Guide.pdf` (`python tools/make_match_guide.py`,
  which `tests/test_match_guide.py` enforces).

**The Match row's `ball_format` is deliberately left at T20.** ISPL overs are
ordinary six-ball overs; the street rules live on the match state
(`ispl: True`), which is what every resume path reads. Nothing downstream has to
learn a new `ball_format` value.

- `tests/test_ispl_commands.py` — **new**, 10 tests pinning the whole chain:
  command → handler (with `street=True`) → draft (recognised, labelled, ten
  overs) → state (ISPL, six-ball overs, 2 overs a bowler, empty street slate) →
  rematch button. A break anywhere in it is silent — the match would simply play
  as an ordinary ten-over Lets Play — so it is worth pinning at every link.

Verify: `python -m pytest tests/test_ispl_rules.py tests/test_ispl_engine.py
tests/test_ispl_picks.py tests/test_ispl_flow.py tests/test_ispl_commands.py
tests/test_match_guide.py tests/test_letsplay_*.py tests/test_lpmulti.py
tests/test_bot_match_flow.py tests/test_cipl_approach.py --asyncio-mode=auto`
→ **284 passed**, 0 failed.

**Pre-existing failures confirmed around this step** (verified by
`git stash push -u`, i.e. with all of this work removed):

- `tests/test_match_summary_delivery.py` — 4 failures
  (`test_the_match_analysis_file_is_sent_too` and three siblings). Fail alone
  and with the tree clean.
- `tests/test_bot_menu_commands.py` — 2 failures, both pre-existing:
  `test_every_registered_command_is_published_somewhere` lists 26 unrelated
  admin commands, and `test_every_scope_fits_telegrams_limit` reports the
  private slash menu **already over Telegram's 100-command ceiling (101)**
  before this work. ⚠️ **Publishing `/ispl` and `/isplbot` takes it to 103**, so
  `bot._clamped` drops three entries off the tail of the DM menu instead of one
  (currently the `fantasy*` block). The commands themselves work everywhere —
  only their slash-menu listing is affected. Deciding what to unpublish is a
  product call, so it was left alone rather than quietly trimmed.

**Next step (exact).** `/sim ISPL`: add the token to the `/sim` resolver
(`handlers/sim.py`) and port the per-ball and per-over hooks into
`services/sim_match.py` — `nines` in its `_new_bat_stat` (~line 163), the
nine-run guard on its `runs % 2 == 1` strike swap (~line 843), the tape-ball
weight hook, and the 50-50 forced bowler + resolution, with
`services/ispl_ai.py` making all four decisions. Then surface `fifty50` /
`tape_ball` / `nines` on the over card and the scorecard.

### ISPL step 10 — /sim ISPL

`/sim ISPL` (and `/sim street`) now plays the street rules. The instant sim is a
**separate engine** from the Approach one, so the rules had to be ported into
`services/sim_match.py` rather than shared — but the *decisions* are shared:

- `simulate_innings` builds a small `street` dict per innings (the slice of
  state the shared helpers read: `bowl_xi`, `bowl_stats`, `current_bowler`,
  `current_over`, `total_wickets`, `tape_overs`, `fifty50`, `batting_pp`). Per
  innings **is** the reset the rulebook wants, so there is nothing to clear.
- The AI's four calls go through `services.ispl_ai` → **`cipl_picks.apply`**,
  the same application path a human tap takes in `/ispl`, so the two surfaces
  cannot drift. `_street_before_over` runs the strategic timeout and returns the
  challenged bowler; `_street_after_bowler` makes the tape-ball and batting
  power-play calls once the bowler is known.
- The challenged bowler is forced onto the 50-50 over **only if BowlerManager
  still has them eligible** — the quota and the no-consecutive-overs rule win,
  and the over is still a 50-50 with somebody else bowling it, exactly as the
  live handler behaves.
- The tape-ball tilt is composed onto the ball hook **before** the drama
  overlay, which must stay last.
- `maybe_upgrade_six_to_nine` is applied **after** `_normalize_outcome`, or the
  nine would be clamped back to a six. `nines` added to `_new_bat_stat`; a nine
  is not counted as a six; and the `runs % 2 == 1` strike swap is guarded, since
  a nine is odd but nobody ran it.
- The 50-50 resolves at the end of its over on **`total_runs - over_runs_before`**
  — the team total's movement, extras included (§59b) — not on the bowler's
  figures, which exclude byes and leg byes.

**The swing gets its own extras key.** `extras["fifty50"]` (signed), counted in
`extras_total` and rendered as `50-50 +8` / `50-50 -4` in the card's extras
detail. Folding it into `legbyes` would have been a lie; giving it a key keeps
the innings total reconciling (`batter runs + extras_total == runs`, asserted
over 50 innings) while naming what it is. The key is absent in every other
format, so those cards are byte-identical.

`render_innings_card` also shows `9s:` for a batter with nines, and
`simulate_innings` returns a `street` record (`fifty50`, `tape_overs`,
`batting_pp`) — ISPL only.

- `tests/test_ispl_sim.py` — **new**, 15 tests over 25 seeded matches (50
  innings): the tape quota (1-2, mandatory one bowled, never the 50-50 over),
  the 50-50 window/target/settlement arithmetic, the challenged bowler actually
  bowling it, the swing being extras and nobody's personal figures, the power
  play inside its window, nines occurring under the tuned ceiling and never
  counted as sixes, the innings total reconciling, **and that plain T20/T10 sims
  are untouched** (no `street`, no `fifty50` extras, no nines, same seeded
  result) — the hooks sit in the shared ball loop, so that last one matters.

Docs: `/sim ISPL` added to `handlers/sim.py`'s usage and docstring, to
`BOT_COMMANDS.md`, and to sections 13 and 29 of the match guide (PDF rebuilt).

Verify:
- `python -m pytest tests/test_ispl_*.py tests/test_sim_long.py
  tests/test_match_guide.py --asyncio-mode=auto` → **139 passed**, 0 failed.
- Baseline check: `python -m pytest tests/test_sim_match.py
  tests/test_sim_engine.py tests/test_sim_handler.py tests/test_match_dynamics.py
  tests/test_cipl_approach.py --asyncio-mode=auto` → **190 passed, 2 failed** —
  exactly the baseline recorded at the start of this work (the two
  `test_match_dynamics.py` failures, `fake_innings() got an unexpected keyword
  argument 'bat_form'`).

**Next step (exact).** Surfacing in the over-by-over game: `services/cipl_match.py`
already puts `fifty50` / `tape_ball` / `nines` on its over-summary dict, but
`handlers/cipl_play.py`'s over card does not render them yet, and neither does
the innings scorecard. Add: a tape-ball marker and a 50-50 line (target, runs,
the ± swing) to the over card, `9s` beside `4s`/`6s` on the batting scorecard,
and the street record to the end-of-match summary. After that, Phase 1 is done;
Phase 2 onwards (`/cispl` franchise squads, `/isplrank`, `/isplstats`,
`/ispltour`, graphics) is untouched by design.

### ISPL step 11 — surfacing the special overs (Phase 1 complete)

The rules were only half the feature: a 50-50 that moves the score, a tape-ball
over and a nine into the crowd all have to be *visible*, or ISPL plays like an
ordinary ten-over match with inexplicable numbers.

- `handlers/cipl_play.py` — new `_ispl_over_lines(state, summary)`, spliced into
  `_render_over_summary` right after the over's runs so the swing is read before
  the adjusted score below it. One line per thing that actually happened: the
  tape-ball over, `NINE STREET RUNS ×n`, and the 50-50 hit/miss with the bowler
  challenged, the over's runs, the target and the ± swing. A 1-run over or a
  maiden adds the line explaining why nothing changed. Nothing is printed in a
  non-ISPL match, and nothing for an over that had none. Player names are
  escaped (tested).
- `handlers/cipl_play.py::_bat_line` — `2×9` beside `2×4` and `1×6`, only for a
  batter who has hit one.
- `services/cipl_match.py` — `_SYM[9] = "9️⃣"` so a nine reads as a boundary in
  the over timeline instead of a bare `9`.
- `services/match_webapp_service.py` — `nines` on the Mini App scorecard row
  (only when non-zero), and a `9s` column in the saved text scorecard, added
  **only for an innings that had nines** so every other archived card keeps its
  existing fixed-width layout.

**One correctness fix found while doing this.** `state["over_runs"]` (the
per-over series) is recorded *before* the 50-50 resolves, so an ISPL innings'
series no longer summed to the team total — and both the power-play tally
(`cipl_match` ~line 1868) and the second-innings comparison read that series.
The swing now lands on that over's entry, while `summary["over_runs"]` and the
`fifty50` record keep the **raw** figure the challenge was judged on, which is
what the card must show.

- `tests/test_ispl_cards.py` — **new**, 16 tests. Unit tests for each card line
  (including HTML escaping and the non-ISPL silence), the batting line, the text
  scorecard's conditional column, and — the one that matters most —
  `EndToEndCardTests`, which bowls a real over through the real engine and
  renders it with the real card. The engine writes these facts under one set of
  names and the card reads them under another; a rename on either side breaks
  the feature silently, since the match still plays correctly and simply says
  nothing.

Verify:
- `python -m pytest tests/test_ispl_*.py tests/test_cipl_*.py
  tests/test_bot_match_flow.py tests/test_saved_matches.py
  tests/test_match_stall_recovery.py tests/test_match_guide.py
  tests/test_sim_match.py tests/test_sim_engine.py tests/test_sim_handler.py
  --asyncio-mode=auto` → **446 passed**, 0 failed.
- `python -m pytest tests/test_*scorecard*.py --asyncio-mode=auto` →
  **223 passed**, 0 failed.

## ISPL Phase 1 — done

A player can now play a complete, rules-faithful ISPL T10 three ways: `/ispl`
against another player, `/isplbot` against the AI, and `/sim ISPL` instantly.
The 50-50 over, the tape-ball over, the nine street runs and the tactical power
play all work end to end, in both engines, with the AI making every call it owns
and the clock never costing anyone a match over a tactical toggle.

**Deferred by design** (the plan's later phases, untouched): `/cispl` franchise
squads + tennis-ball ratings, `/isplrank`, `/isplstats` (nine-run leaderboard,
50-50 success %, tape-ball specialists), `/ispltour` + the Monthly Street
Cricket Championship, and ISPL-specific match-summary graphics.

**Known, pre-existing, not caused by this work** (all verified with
`git stash push -u`):
- `tests/test_match_dynamics.py` — 2 failures (`fake_innings() got an unexpected
  keyword argument 'bat_form'`, `services/match_dynamics.py:370`).
- `tests/test_match_summary_delivery.py` — 4 failures.
- `tests/test_bot_menu_commands.py` — 2 failures; one of them is that the
  private slash menu is over Telegram's 100-command ceiling. It was at 101
  before this work; publishing `/ispl` and `/isplbot` makes it 103, so
  `bot._clamped` drops three entries off the tail of the DM menu rather than
  one. **This needs a product decision about what to unpublish** — the commands
  all still work, it is only the DM slash-menu listing that is clamped.

---

## 2026-12-23 — ISPL Phase 2: the franchise league `/cispl` + tennis-ball ratings

### Completed

**Phase 2 (franchise league) and Phase 2b (tennis-ball ratings) are done.**
`/cispl` (alias `/challengeispl`) starts an ISPL franchise match: pick one of
six street franchises, pick an XI from its squad, play ten overs under the
Phase 1 street rules. The squads ship with the bot — **no admin seeding and no
DB migration**.

#### How the squads work (the one design decision worth knowing)

Every other Challenge League needs a `ChallengeLeague` row, `ChallengeTeam`
rows and a `ChallengePlayer` row per squad member, typed in on the website. ISPL
ships with the game, so that would mean `/cispl` answering "No players are
configured" on a fresh deployment. `/cdraft` already solved this: its drafted
cards wear a `ChallengePlayer`'s surface (`cdraft_service.DraftCard`) and the
whole league flow runs on them with no throwaway rows. ISPL franchises use the
same pattern — `services/ispl_league.SquadCard`.

The six squads are drawn **together** from `player_cache.get_all_active()`, each
with a seed derived from its own name:

- 14 per franchise (5 BAT · 2 WK · 3 AR · 4 BOWL) — always a legal street XI
  (a keeper, five bowling options for ten overs at two an over).
- **No player turns out for two franchises.**
- **Banded picking**: each role's eligible cards are rating-sorted and split
  into as many bands as there are slots, one drawn per band. So nobody takes the
  top eleven and nobody is left the dregs — measured spread between the best and
  worst squad average is under 6 rating points.
- Only the **highest-rated edition** of a cricketer is eligible, so a squad
  cannot field the same player three times.
- **Stable**: the same catalogue always draws the same squads, so a franchise
  means something. The catalogue growing is the only thing that moves them.
- Drawn once per draft and **cached on the draft** (`draft["ispl_squads"]`), so
  both captains, a re-render and the Impact Player bench all see the same
  fourteen names.

#### Tennis-ball ratings (Phase 2b)

A small, bounded adjustment applied in **every** ISPL match (`/ispl`,
`/isplbot`, `/cispl`, `/sim ISPL`), to what the engine reads only:

| | delta |
|---|---|
| Pace / seam / medium | `bowl_rating` **+5** |
| Spin (any) | `bowl_rating` **−4** |
| `bat_rating` ≥ 80 | `bat_rating` **+4** |
| `bat_rating` ≤ 60 | `bat_rating` **−3** |

Capped at `STREET_MAX_DELTA = 6.0`. **Printed card ratings are preserved** as
`card_bat_rating` / `card_bowl_rating`, exactly as
`tournament_dynamics.apply_snapshot_to_xi` does it. Idempotent (`street_rated`
flag), so a resumed match cannot be adjusted twice. The XI picker shows
`ispl_rules.street_profile(...)` per pick (🎾 Tape-ball specialist / 💥 Power
hitter / 🧊 Built for the hard ball).

**Gotcha found and fixed**: the two engines read two different names for the
same number — `cipl_match` reads `bat_rating`/`bowl_rating`, `sim_match` reads
`batting_rating`/`bowling_rating` that its own `_adapt_player` derives *before*
any hook runs. Applying only to the first pair left the sim completely
unaffected (verified: `bowl_rating` moved to 89, `bowling_rating` stayed 84).
`apply_street_ratings` now moves whichever of the two names a dict carries.

### Modified files

| File | What changed |
|---|---|
| `services/ispl_league.py` | **New.** Franchises, branding, the squad draw, `SquadCard`, `squad_cards(draft, side)`, `best_xi_ids`, `is_ispl_league`, `squads_for_draft`. |
| `services/ispl_rules.py` | **New section** at the end: the tennis-ball rating layer — `bowling_family`, `street_bat_delta`, `street_bowl_delta`, `street_profile`, `apply_street_ratings`, and the `STREET_*` tunables. |
| `handlers/challenge.py` | `ispl` in `BUILT_IN_CHALLENGE_LEAGUES` / `BUILT_IN_CHALLENGE_TEAMS`; new `is_street_draft(draft)`; ISPL branch in `inline_squad_cards` and `_inline_saved_order`; franchise branding in `_team_short_code` / `_team_emoji`; ISPL branch in `_league_squad_sizes` (**without it the AI opponent reads every franchise as empty and `/ciplbot ispl` reports a configuration problem that does not exist**); street profile on the XI picker's batting-order lines via new `_street_note`. |
| `handlers/cipl_play.py` | Imports `ispl_league`; new `_street_match(draft)`; an ISPL challenge is forced to **ten overs, T20 engine, no ODI settings** at the Match-row site; `build_cipl_state(..., ispl=_street_match(draft))`. |
| `services/cipl_match.py` | `build_cipl_state` now assigns `state = {...}` and, for ISPL, applies the tennis-ball ratings to both XIs **and both benches** before returning. |
| `services/sim_match.py` | Applies the tennis-ball ratings to `batting_order` and `bowling_adapted` in the ISPL branch. |
| `tests/test_ispl_league.py` | **New**, 34 tests. |
| `tests/test_match_guide.py` | `cispl` added to the `DYNAMIC` regex — like `/cipl` and `/cbbl` it is served by the Challenge League regex `MessageHandler`, not a literal `CommandHandler`. |
| `BOT_COMMANDS.md`, `docs/Match-Types-Guide.md` (+ rebuilt PDF) | `/cispl` rows, the franchise table, the tennis-ball rating table. |

### Franchise names — needs the user's decision, works either way

The rulebook PDF is a laws document and **does not name the franchises**. A web
search confirmed the six inaugural (2024) **cities** — Mumbai, Chennai,
Bengaluru, Kolkata, Hyderabad, Srinagar — and some names (*Chennai Singams*,
*Tiigers of Kolkata*, *Majhi Mumbai*) but no authoritative list of all six exact
names; the league has since grown to eight teams. Rather than ship half-guessed
third-party trademarks, the names are **CMU-original nicknames on the confirmed
cities**, in one constant list (`ispl_league.TEAM_NAMES` + `TEAM_META`) that can
be swapped for the real ones in one edit. Codes: MUG, CHS, BTB, KOA, HYS, SRC.

### Test results

```
pytest tests/test_ispl_league.py --asyncio-mode=auto          → 34 passed
pytest tests/test_ispl_*.py --asyncio-mode=auto               → 141 passed
pytest tests/test_match_guide.py --asyncio-mode=auto          → 9 passed
```

Squad-draw invariants checked directly against a 300-card synthetic catalogue:
six 14-player squads, role shape exact, zero shared players, draw stable across
runs, best-to-worst average spread 2.1 rating points.

### Known bugs (pre-existing, NOT this session's)

Unchanged from the Phase 1 entry, re-verified by `git stash push -u`:

- `tests/test_match_dynamics.py` — 2 failures,
  `fake_innings() got an unexpected keyword argument 'bat_form'` at
  `services/match_dynamics.py:370`.
- `tests/test_match_summary_delivery.py` — 4 failures.
- `tests/test_bot_menu_commands.py` — 2 failures. The private slash menu was
  **already at 101 entries**, over Telegram's 100 ceiling, before any ISPL work.
  Publishing `/ispl` + `/isplbot` takes it to 103, so `bot._clamped` drops three
  entries off the tail of the DM menu instead of one. `/cispl` is **not**
  published to the menu (it is a regex command like `/cipl`), so Phase 2 does
  not make this worse. **Still needs a product decision on what to drop.**

### The exact next implementation step

**Phase 3 — ranked ISPL (`/isplrank`).** Make completed ISPL matches feed the
ranked ladder and add the `/isplrank` view. Start by reading how `/cmrank` (or
whatever the existing ranked command is) decides a match is ranked — grep for
the ranked-ladder write in `services/` and find where a finished `/cipl` match
is recorded — then decide whether ISPL gets its own ladder or a format column on
the existing one. The ISPL match state already carries `ispl: True` and
`match_format: "ISPL"`, so the format is identifiable at completion without any
new plumbing.

---

## 2026-12-23 — ISPL Phase 3: the street ladder `/isplrank`

### Completed

**Phase 3 is done.** `/isplrank` (aliases `/streetrank`, `/isplladder`) is a
**second, format-specific ranked ladder** for street cricket, beside `/rank`'s
all-formats one.

#### The first thing to know

**ISPL matches already fed the main ranked ladder before this phase.** `/ispl`
is `TYPE_LETSPLAY` and `/cispl` is `TYPE_CIPL`, both already in
`post_match.py`'s allowed set, and ten overs clears
`ranked_service.MIN_RANKED_OVERS = 5`. So nothing had to be added for that, and
nothing about `/rank` changed. An ISPL match now rates on **both** ladders.

#### What was built

- `models.IsplLadder` (`ispl_ladder` table) — one row per captain, with its own
  monthly season, plus the three street columns the all-formats ladder cannot
  hold: `nines`, `fifty50_called`, `fifty50_won`. **No migration script
  needed**: `database._create_missing_tables()` creates any newly mapped table
  on start-up.
- `services/ispl_rank_service.py` — **the Elo maths is not duplicated.**
  `expected_score`, `k_factor`, `rating_delta`, `soft_reset`,
  `pair_gain_multiplier`, `PAIR_DAILY_CAP` and `_pair_games_recent` are all
  imported from `ranked_service`, so a change to the rating algorithm lands on
  both ladders and they cannot drift. What is local: the street divisions
  (same bands, street names), the eligibility rules, and the street figures.
- `handlers/isplrank.py` — `/isplrank`, `/isplrank board`, `/isplrank @user`.
- `post_match.py` — rates the street ladder beside the main one, and
  `render_card` gained a 🎾 Street ladder line (plus nines and 50-50 lines).

#### Two judgement calls worth keeping

1. **A forced over-8 50-50 is not counted as a call.** Over 8 is compulsory
   when the captain declines (§59b-iii), so counting it would credit a captain
   for a decision the rulebook made for them, and would make the success rate
   meaningless. `ispl_rules.declined_fifty50` already stamps `forced: True`, so
   `street_figures` filters on it.
2. **`street_figures` is keyed on a captain's user id, not on a side.** The
   engine *swaps* `bat_team_id` and `bowl_team_id` at the innings break, so in a
   finished state "the batting side" is whoever chased. `inn1_bat_team_id` is
   the one stable record of who batted first.

### Bug found and fixed in the Phase 1 engine

**The first innings' 50-50 record was destroyed at the innings break.**
`end_first_innings` archives `inn1_bat_stats`, `inn1_bowl_stats` and the rest,
but the ISPL per-innings reset (`ispl_rules.reset_innings_state`) ran straight
after and wiped `fifty50`, `tape_overs` and `batting_pp` with nothing archived.
So the first innings' 50-50 was unrecoverable once the chase began — which the
street ladder, the stat boards (Phase 4) and the match summary all need.
`end_first_innings` now writes `inn1_fifty50`, `inn1_tape_overs` and
`inn1_batting_pp` **before** the reset. Pinned by
`test_ispl_rank.py::StreetFigureTests::test_a_first_innings_record_survives_the_innings_break`.

### Modified files

| File | What changed |
|---|---|
| `models.py` | **New** `IsplLadder`. |
| `services/ispl_rank_service.py` | **New.** Divisions, eligibility, `street_figures`, `apply_result`, `get_row`, `leaderboard`, `rank_of`. |
| `handlers/isplrank.py` | **New.** The card and the board. |
| `services/cipl_match.py` | `end_first_innings` archives the first innings' ISPL record before the per-innings reset (**the bug above**). |
| `services/post_match.py` | Rates the street ladder; `render_card` shows it. |
| `bot.py` | `CommandHandler(["isplrank", "streetrank", "isplladder"], ...)`. **Deliberately NOT published to `BOT_MENU_COMMANDS`** — the DM slash menu is already over Telegram's 100-entry ceiling (see the known-bugs note), so adding to it would drop another entry off the tail. The command works; it is just not in the menu. |
| `tests/test_ispl_rank.py` | **New**, 40 tests. |
| `BOT_COMMANDS.md`, `docs/Match-Types-Guide.md` (+ rebuilt PDF) | `/isplrank` rows and a "The street ladder" section. |

### Test results

```
pytest tests/test_ispl_rank.py --asyncio-mode=auto                → 40 passed
pytest tests/test_ispl_*.py + ranked/post-match/season/guide suites → 300 passed
```

End-to-end on a throwaway sqlite DB (`DATABASE_URL=sqlite:///tmp...`,
`database.init_db()`): the `ispl_ladder` table was created with no migration,
three real matches rated, and the street figures landed on the right captains
across the innings swap — Ava 6 nines and 3/3 on her own calls, Ben 3 nines and
0/0 because his only 50-50 was the forced over 8.

### Known bugs (pre-existing, NOT this session's)

Re-verified this session by running the failures in a `git worktree` at
`a05be7b` (the commit before Phase 2) — **all five fail there identically**:

- `tests/test_match_dynamics.py` — 2 failures (`fake_innings() ... 'bat_form'`).
- `tests/test_challenge_league_commands.py::CiplXiHybridTests::test_picker_blocks_tick_the_rules_the_text_ticks`.
- `tests/test_cipl_death_benchmark.py::DramaIdentityTests::test_audited_drama_sources_and_configuration_unchanged`
  — a source-hash audit failing on `engine/pressure_engine.py`, which no ISPL
  work has touched.
- `tests/test_auction_focus.py::TheCommandSetIsRealTests::test_every_dedicated_auction_command_is_allowed`
  — about `handlers/auction.py`.
- Plus `tests/test_match_summary_delivery.py` (4) and
  `tests/test_bot_menu_commands.py` (2), as recorded in the Phase 1 entry.

Full combined run this session:
`tests/test_challenge*.py test_cipl*.py test_cdraft*.py test_auction*.py
test_bot_match_flow.py test_sim_match.py test_sim_engine.py test_sim_handler.py
test_match_dynamics.py` → **1909 passed, 5 failed**, every failure in that list.

### The exact next implementation step

**Phase 4 — ISPL stat boards (`/isplstats`).** The 9-run leaderboard, the 50-50
success board and the tape-ball specialist board. The per-**captain** figures
already persist in `ispl_ladder`, so a captain-level 9s/50-50 board can be built
from that table today. What is **not** yet persisted is the per-**player**
street line — which cricketer hit the nines, who was challenged and held, whose
overs were the tape-ball ones. `PlayerMatchStats` is the precedent
(`models.py:1892`: one row per player per match, written at match end) but has
no street columns. So the first decision of Phase 4 is: add street columns to
`PlayerMatchStats`, or add a sibling `IsplPlayerStat` table. **Recommend the
sibling table** — `PlayerMatchStats` is written for every match of every mode
and the street columns would be null in all but a handful. Write it from the
same place `ispl_rank_service.apply_result` is called in `post_match.py`,
reading `inn1_bat_stats` / `bat_stats` (nines are already on each batter's stat
as `nines`) and `inn1_fifty50` / `fifty50` (which name the challenged bowler as
`bowler_rid` / `bowler_name`) and `inn1_tape_overs` / `tape_overs`.

---

## 2026-12-23 — ISPL Phase 4: the street boards `/isplstats`

### Completed

**Phase 4 is done.** `/isplstats` (aliases `/streetstats`, `/ispl9`) gives three
leaderboards over the street figures no ordinary scorecard records, with
inline tabs to switch between them:

- **9️⃣ Street runs** — ranked on nines hit.
- **🎲 50-50 overs defended** — ranked on **how many** a bowler defended, *not*
  on a percentage. Defending your only 50-50 puts you on 100% and proves
  nothing; having done it repeatedly is the achievement.
- **🎾 Tape-ball specialists** — ranked on wickets, then on runs conceded, with
  runs per tape-ball over shown.

Plus `/isplstats mine` (your own squads only) and `/isplstats <player>` (one
cricketer's whole street record).

### The gap this phase had to close first

The street figures **cannot be recovered from a finished scorecard**:

- A nine is not a six and is counted separately (`bat_stats[...]["nines"]`), so
  it was already there.
- But `tape_overs` on the match state is a list of over **numbers** with no
  record of **whose** overs they were — so a tape-ball specialist board was
  impossible from stored data.
- And nothing anywhere recorded that a bowler was challenged into the 50-50
  over and held the batting side under the target, which is the hardest thing
  in the format.

So `_new_bowl_stat()` in **both** engines gained five keys —`tape_overs`,
`tape_runs`, `tape_wickets`, `fifty50_bowled`, `fifty50_defended` — accumulated
as the over is bowled, which is the only moment the bowler is known. They are 0
in every other format. `ispl_rules.is_tape_over(state, over)` was added for the
check.

Note: the 50-50 credit goes to **whoever actually bowled the over**, challenged
or not. On a forced over 8 the batting captain never named a bowler, so the
record has to come from who held the ball.

### Storage

`models.IsplPlayerStat` (`ispl_player_stats`) — one row per cricketer per
completed ISPL match, with a `UniqueConstraint(match_id, player_id)` so a
replayed completion updates rather than doubles. A **sibling** of
`PlayerMatchStats` rather than columns on it, because that table is written for
every match of every mode and these columns would be zero in all but the ISPL
handful. No migration script: `database._create_missing_tables()` creates it.

`ispl_stats_service.collect` reuses `player_stats_service._build_lookup` /
`_rid_key` / `valid_stat_lookups` — the same roster-id → `Player.id` mapping the
career-stats writer uses — so a street row always points at the real card. A
cricketer with **no** street figure is left out, so an ordinary ISPL match
writes a handful of rows rather than twenty-two, and every board's match count
means "matches with a street figure".

**Recorded for every completed ISPL match, practice included** — written
*outside* the human-vs-human ranked branch in `post_match.py` on purpose. The
ladder is about captains; these boards are about players, and a nine is a nine
whoever was in the other dugout.

### Modified files

| File | What changed |
|---|---|
| `models.py` | **New** `IsplPlayerStat`. |
| `services/ispl_stats_service.py` | **New.** `collect`, `record_match`, `board`, `player_card`, `tape_economy`, `fifty50_rate`. |
| `handlers/isplstats.py` | **New.** The three boards, the tabs, the player card. |
| `services/ispl_rules.py` | **New** `is_tape_over(state, over)`. |
| `services/cipl_match.py` | Five street keys on `_new_bowl_stat()`; the tape spell and the 50-50 credited at the end of the over. |
| `services/sim_match.py` | The same five keys and the same two credits, plus an `over_bowler_wkts_before` snapshot (the innings wicket count includes run-outs at the other end). |
| `services/post_match.py` | Calls `ispl_stats_service.record_match` for every completed ISPL match that counts for stats. |
| `bot.py` | `CommandHandler(["isplstats", "streetstats", "ispl9"], ...)` + `CallbackQueryHandler(pattern=r"^isplst_")`. Again **not** published to the slash menu (the ceiling problem). |
| `tests/test_ispl_stats.py` | **New**, 38 tests. |
| `BOT_COMMANDS.md`, `docs/Match-Types-Guide.md` (+ rebuilt PDF) | `/isplstats` rows and a "The street boards" section. |

### A note on the test fixture

`tests/test_ispl_stats.py` builds its own **in-memory** engine and sessionmaker
(`Base.metadata.create_all`, the pattern `tests/test_admin_bulk_rewards.py`
uses) rather than repointing `database`'s global engine. The first draft set
`DATABASE_URL` and reloaded `database` per class, which (a) broke every class
after the first, because the earlier sessions were bound to a database that no
longer existed, and (b) would have been one more source of the cross-suite
pollution CLAUDE.md warns about. Every service here takes a session as an
argument, so nothing needs patching.

### Test results

```
pytest tests/test_ispl_stats.py --asyncio-mode=auto                     → 38 passed
pytest tests/test_ispl_*.py + sim/cipl/bot-flow/saved/stall/guide/rank  → 495 passed
pytest the nine scorecard suites                                        → 223 passed
pytest tests/test_match_guide.py                                        → 9 passed
```

End-to-end on a throwaway sqlite DB: two captains, six cricketers, one
completed match with nines in innings 1, a tape spell in innings 1 and a 50-50
in innings 2 → 2 rows written (the cricketer with no street figure correctly
left out), a second `record_match` wrote 2 again rather than 4, all three boards
ordered correctly, `mine` filtered to one captain, and the player card summed
both innings.

### Known bugs (pre-existing, NOT this session's)

Unchanged — see the Phase 3 entry for the list of seven and how each was
verified at `a05be7b` in a `git worktree`.

### The exact next implementation step

**Phase 5 — ISPL tournaments (`/ispltour`) and the Monthly Street Cricket
Championship.** The repository already has a full tournament system; the
question is whether ISPL needs its own command or whether an existing
tournament can be *created as* an ISPL tournament. Start by reading
`handlers/tournament*.py` and `services/tournament_*.py` for how a tournament's
format is chosen at creation (the admin panel already offers T20, List A, T10
and a custom 1-50 — see the `tournament_overs` handling at
`handlers/cipl_play.py:2301`), and check whether adding `"ISPL"` there is enough
to make every fixture a street match. **If it is, `/ispltour` should be a thin
view over the existing system rather than a parallel one** — the street rules
already ride on the match state, and `handlers/cipl_play.py`'s
`_street_match(draft)` reads the draft, so a tournament draft carrying an ISPL
league key would already play street cricket today. Verify that before building
anything. The Monthly Street Cricket Championship then wants
`services/season_service.py` (the monthly season the street ladder already
uses) rather than a new scheduler.

---

## 2026-12-23 — ISPL Phase 5: tournaments `/ispltour` + the Monthly Championship

### Completed

**Phase 5 is done, and it was mostly a provisioning problem, not a building
one.** The finding that shaped it:

> `handlers/challenge.py::_tournament_command_map` builds
> `{command: ChallengeLeague}` from each active league row's own
> `tournament_command` column, and `bot.py:2105` routes **every** `/command`
> through `challenge_league_handler` with a catch-all regex. So the moment an
> ISPL `ChallengeLeague` row exists with `tournament_command = "ispltour"`,
> `/ispltour` works — along with `/ispltourtable`, `/ispltourstats` and
> `/isplfixtures`, which `tournament_service.league_view_commands` derives from
> it. **No new tournament code at all.**

And two things from earlier phases already made the fixtures correct:

- A tournament fixture's draft is built by the *same* code path as `/cispl` and
  carries `league_key`, so `handlers/cipl_play._street_match(draft)` is already
  True and every fixture plays ten overs of street cricket whatever length the
  tournament was created at.
- `TournamentTeam` stores participants **by name**, and `_league_teams` falls
  back to `BUILT_IN_CHALLENGE_TEAMS` for a league with no team rows — so the six
  franchises take part with **no `ChallengeTeam` rows**, keeping the Phase 2
  "squads need no database" property intact.

So ISPL gets **exactly one** database row, and no team rows:
`ispl_league.ensure_league(session)`, seeded idempotently on boot by
`database._seed_ispl_league()`. It sets `overseas_rule_mode="off"` (street
cricket is domestic) and does **not** overwrite an operator's own edits — if
somebody renames the command or deactivates the league, that is their call.

### The Monthly Street Cricket Championship

The championship **is** the monthly street ladder: whoever tops
`/isplrank board` when the month ends is that month's champion.

**This exposed a real data-loss bug in Phase 3.** `ispl_rank_service.get_row`
soft-reset a stale row straight into the new month — halving the rating and
zeroing played, wins, nines and the 50-50 record — with nothing archived. So a
month's champion was destroyed the first time *anybody* touched their row in the
next one. Now `get_row` calls `finalize_season(session, row.season_key)`
**before** the reset (the same lazy trigger the all-formats ladder uses for its
payout), which archives the whole month's top 10 to `IsplChampion` — including
captains who never play again and so never trigger their own reset.

New: `/isplrank champions` (also `champs`, `history`, `winners`) lists each
finished month's winner with the rating, record and nines they finished on.

### Modified files

| File | What changed |
|---|---|
| `models.py` | **New** `IsplChampion` (`ispl_champions`), one row per captain per finished month, `UniqueConstraint(season_key, user_id)`. |
| `services/ispl_league.py` | **New** `ensure_league`, `TOURNAMENT_COMMAND`, `FIXTURES_COMMAND`. |
| `services/ispl_rank_service.py` | `get_row` archives before resetting (**the bug above**); **new** `finalize_season`, `champions`, `season_podium`, `CHAMPIONSHIP_DEPTH`. |
| `handlers/isplrank.py` | **New** `render_champions`, `_champions`, `CHAMPION_WORDS`; the board now names the championship and points at the history. |
| `database.py` | **New** `_seed_ispl_league()`, called from `init_db`. Best-effort: a seeding problem must never stop the bot booting, because everything except ISPL tournaments works without the row. |
| `tests/test_ispl_tour.py` | **New**, 22 tests. |
| `tests/test_match_guide.py` | `ispltour\w*` and `isplfixtures` added to `DYNAMIC` — like `/tipl*` they reach the player through a league row, not a `CommandHandler`. |
| `BOT_COMMANDS.md`, `docs/Match-Types-Guide.md` (+ rebuilt PDF) | `/ispltour` rows and a "Tournaments and the monthly championship" section. |

### Test results

```
pytest tests/test_ispl_tour.py --asyncio-mode=auto    → 22 passed
pytest tests/test_match_guide.py --asyncio-mode=auto  → 9 passed
```

Verified end-to-end on a throwaway sqlite DB:

- `database.init_db()` alone provisions the row, and `is_tournament_command`
  then resolves `/ispltour`, `is_tournament_view_command` resolves
  `/ispltourtable` and `/ispltourstats`, and `_league_teams` returns the six
  franchises with no team rows.
- Three captains finished `2026-11` on the ladder; **one** of them touched their
  row in `2026-12`; all three were archived with their ratings, records and
  nines intact, and the toucher's live row came back soft-reset and clean. A
  second `finalize_season` for the same month wrote nothing.

### What an operator still has to do

`/ispltour` is wired, but a *tournament* is still created the normal way: on the
website, against the **ISPL** league, choosing which franchises take part. The
row this phase seeds is what makes that possible; it does not invent a
competition.

### Known bugs (pre-existing, NOT this session's)

The seven from the Phase 3 entry, plus — newly measured this phase — **13
failures across `tests/test_tour*.py`**:

| Suite | Failures |
|---|---|
| `test_tournament_only_guard.py` | 6 |
| `test_tournament_studio.py` | 2 |
| `test_tournament_summary_card.py` | 2 |
| `test_tournament_duels.py` | 1 |
| `test_tournament_injuries.py` | 1 |
| `test_tournament_preferred_pitch_admin.py` | 1 |

**Verified pre-existing**: `tests/test_tour*.py` was run at HEAD and in a
`git worktree` at `9e23f44` (the commit before Phase 5) — **13 failed, 840
passed in both, and `diff` of the two sorted FAILED lists is empty**. So the
ISPL league row seeded at boot changes nothing for them; they were already
failing.

### The exact next implementation step

**Phase 6 — ISPL match-summary graphics**, the last phase of the approved plan.
`match_summary_graphic-1.py` is the existing renderer; the ISPL-specific things
it has no field for are the nine-run count, the 50-50 swing and which overs
carried the tape ball. All three are already on the finished state
(`bat_stats[...]["nines"]`, `inn1_fifty50` / `fifty50` with their `adjustment`
and `met`, and `inn1_tape_overs` / `tape_overs`), so this is a rendering job
rather than a data one. Start by reading how the renderer receives an innings
and whether it is given the raw state or a prepared summary dict.

---

## 2026-12-23 — ISPL Phase 6: the street match card (final phase)

### Completed

**Phase 6 is done, and with it every phase of the approved ISPL plan.**

Street cricket produces three figures the scorecard has no column for — the
nines, the 50-50 swing and which overs carried the tape ball. The card's
**chip strip** turned out to be exactly the seam for them: `generate_match_summary`
already takes `conditions=[(kind, label, value), ...]` and grows by the strip's
height, and **no CIPL card was passing any**, so the strip was free real estate
that costs every other format nothing.

| Chip | Example |
|---|---|
| Street runs | `4 × 9` |
| 50-50 swing | `+13 / -8` |
| Tape overs | `3, 7 / 4` |

Two deliberate decisions in how the values read:

- **Tape overs are separated per innings with `/`, never merged.** Merged,
  `3, 7, 4` reads as one innings bowling three tape overs — which §59a does not
  allow and which is not what happened.
- **An unresolved 50-50 is not a swing.** A challenge for an over the innings
  never got to shows nothing. *(Corrected: this entry first cited a seed-11 sim
  won in 5.5 overs with the challenge standing for over 6, and said that over
  was "never bowled". It was: 5.5 overs is five balls into the sixth. The swing
  was being skipped, which was a bug. Fixed in the next entry.)*

A chip whose value is empty is dropped by the renderer, so a street match where
nothing happened shows **no strip at all** — identical to a non-ISPL card.

### Both engines, one builder

The two engines keep their street figures in different shapes, so each adapts
to the builder rather than the other way round:

- `ispl_rules.street_chips(innings)` — the shared builder, taking
  `[(batting_stats, fifty50, tape_overs), ...]` in bowling order.
- `street_summary_chips(state)` — the interactive state, reading `inn1_*` for
  the first innings (archived at the break) and the live keys for the second.
  Returns `[]` for anything that is not ISPL.
- `sim_street_chips(*innings)` — `/sim` innings dicts, which carry their
  figures under a `street` key that **only exists for ISPL**, so a non-ISPL sim
  yields no chips without the caller having to ask what format it was.

### Three new glyphs

The bundled faces carry no emoji (a tennis ball renders as tofu), so chip icons
are drawn from primitives the way the trophy is. `nine` is a ball above a
fence rail, `tape` a ball with a band round its middle, `fifty50` a circle split
down the centre. The first draft of `nine` had a trail and fence posts: at
r≈11px it rendered as an unreadable smudge, **confirmed by rendering the card
and looking at it**, and was cut to two shapes.

### Modified files

| File | What changed |
|---|---|
| `services/ispl_rules.py` | **New** `street_chips`, `street_summary_chips`, `sim_street_chips`, `_innings_pairs`, `_signed`. |
| `services/match_summary_card.py` | Three new `_draw_glyph` kinds: `nine`, `tape`, `fifty50`. Nothing else; the existing five are untouched. |
| `handlers/cipl_play.py` | `cipl_summary_payload` sets `conditions` for a street match only. |
| `services/sim_match.py` | `render_match_summary_image` passes `conditions=ispl_rules.sim_street_chips(i1, i2)`. |
| `tests/test_ispl_graphics.py` | **New**, 29 tests. |
| `docs/Match-Types-Guide.md` (+ rebuilt PDF) | "The match card" section. |

### Deliberately NOT changed

**The POTM performance showcase still shows FOURS / SIXES / S/R, with no
nines.** Adding a NINES column would mean threading `potm_nines` through a
payload that **does not currently carry `potm_runs`, `potm_fours` or
`potm_sixes` for CIPL at all** — `_potm_metrics` parses them back out of the
`potm_stats` display string, which is why those columns already render as
dashes on every CIPL card. Fixing that is a real improvement but it is a
*scorecard* change affecting every CIPL format, not an ISPL one, so it is left
for whoever takes it on deliberately.

Likewise the innings tables: their columns are BATTERS / RUNS / BALLS, with no
fours or sixes to sit a nines column beside. The strip was the only surface
that could carry these three figures without changing the card for everyone.

### Test results

```
pytest tests/test_ispl_graphics.py --asyncio-mode=auto   → 29 passed
pytest tests/test_match_guide.py --asyncio-mode=auto     → 9 passed
pytest tests/test_ispl_*.py tests/test_scorecard*.py \
       tests/test_match_summary*.py tests/test_fast_summary_assets.py \
       tests/test_cmus6_scorecard_regression.py tests/test_sim_match.py \
       tests/test_sim_long.py tests/test_cipl_approach.py \
       tests/test_bot_match_flow.py tests/test_match_guide.py
                                     → 4 failed, 750 passed
```

Also verified by **rendering real cards and looking at them**: a handcrafted
street card, and a genuine seeded `/sim ISPL` match end to end
(`render_match_summary_image`), which produced `3 × 9`, a `-2` swing and tape
overs `1, 2 / 1, 2` — a legal two-per-innings allocation.

### Known bugs (pre-existing, NOT this session's)

The seven from Phase 3 and the thirteen `test_tour*.py` from Phase 5, plus
**4 in `tests/test_match_summary_delivery.py`** (all in
`EndOfMatchDeliveryTests`, about the analysis file sent after the image).

**Verified pre-existing**: `git stash -u` → the same 4 failed, 19 passed →
`git stash pop`. They are about delivery ordering, which no ISPL work touches.

### Where ISPL now stands

All six phases of the approved plan are complete and pushed:

| Phase | What |
|---|---|
| 1 | Playable core — `/ispl`, `/isplbot`, `/sim ISPL`, the three special overs |
| 2 | Franchise squads `/cispl` + the tennis-ball rating layer |
| 3 | The street ladder `/isplrank` |
| 4 | The street boards `/isplstats` |
| 5 | Tournaments `/ispltour` + the Monthly Street Cricket Championship |
| 6 | The street match card |

### The exact next implementation step

*(Superseded by the next entry.)*

**There is no next step in the ISPL plan — it is finished.** Anyone picking
this up has three optional threads, none of them required:

1. **The slash-menu ceiling.** Reported at Phase 1 and still open: the private
   DM menu was **already at 101** entries before any ISPL work, over Telegram's
   100 ceiling, so `bot._clamped` silently drops the tail. `/ispl` and
   `/isplbot` were published (taking it to 103); `/cispl`, `/isplrank`,
   `/isplstats` and `/ispltour` deliberately were **not**, so they are typed
   rather than picked from the menu. Deciding what the menu should hold is a
   product call, not a code one.
2. **The POTM showcase**, as described above.
3. **The franchise names.** The 2024 rulebook names no franchises and no
   authoritative list of all six inaugural names could be confirmed, so the six
   are CMU-original nicknames on the confirmed cities (Mumbai, Chennai,
   Bengaluru, Kolkata, Hyderabad, Srinagar), in `ispl_league.TEAM_NAMES` +
   `TEAM_META`. Swapping them is **one edit in one file** if real names are
   ever wanted. Note the league has since grown past six teams.

---

## 2026-12-23 — ISPL fixes: 50-50 settlement, bowler cap, AI variety

### Completed

**1. A 50-50 over is settled however it ends** (both engines). The swing was
applied only to a *completed* over, so losing the last wicket or hitting the
winning run part-way through skipped it. The user chose the rule: settle
whenever the over ends, and a chase only counts if the total still reaches the
target after the swing. The rulebook (§59b) says only "on completion of that
over", so this is CMU's reading of a silent case.

- `ispl_rules.chase_runs_required` is the one definition of "runs still needed",
  with a live 50-50 priced in. `cipl_match.chase()` uses it, so
  `is_innings_over`, the per-ball check, the chase model and every "Need X"
  display agree. **Do not compare `total_runs >= target` directly in ISPL.**
- `fifty50["runs_before"]` is stamped when the over starts, so a state parked
  mid-over still knows. The +50% never ends an innings early: the side must pass
  the target with runs actually scored, or finish the over.

**2. Nobody bowls a third over in `/sim`** (ISPL, T10, T20, every format on
`BowlerManager`). It picked the best bowler each over with no look-ahead, so
five bowlers could be spent in an order that left a bowled-out one for the last.
`BowlerManager._can_finish` now offers only bowlers who leave a legal order.

**3. The AI captain varies.** It bowled the tape ball in overs 1-2 and called
over 6 in 300 of 300 simulated innings. Calls in `services/ispl_ai.py` are now
weighted by the situation and drawn at random. Live matches derive the draw from match
id + innings + over, so a repeated question gets the same answer.

**Also fixed, because 3 made it matter:** a challenged bowler could be bowled
out, or used the over before, and so dodge the challenge. They are now held back
(`fifty50_held_bowler`), and whoever bowled the last over cannot be challenged
for the very next one.

### Modified files

`services/ispl_rules.py`, `services/ispl_ai.py`, `services/cipl_match.py`,
`services/sim_match.py`, `engine/bowler_manager.py`,
`services/saved_match_service.py` ("need N"), the match guide (+ PDF),
`tests/test_ispl_settlement.py` (**new**, 21 tests), `tests/test_ispl_picks.py`
(asserted the old fixed calls), `tests/test_ispl_graphics.py` (wrong comment).

### Measured

| | Before | After |
|---|---|---|
| `/sim ISPL`, five bowlers: innings with a 3-over bowler | 37 of 200 | 0 of 200 |
| `/sim T10`, same | about half | 0 of 200 |
| 50-50 over called (6 / 7 / 8), 300 innings | 300 / 0 / 0 | 156 / 75 / 69 |
| 50-50 success | 38% | 32% |
| First-innings mean (ISPL) | 104 | 105 |

- 10,400 sim innings: every started 50-50 settled, bowled by the challenged
  bowler, and every total reconciled.
- 240 live-engine innings with AI captains, half with exactly five bowlers:
  cap held, no back-to-back overs, all 240 challenges honoured.

The sim is **not** reproducible from `seed` alone while the realism flag is off:
the legacy ball model draws from the global `random`. Tests seed both.

### Test results

```
pytest tests/test_ispl_*.py tests/test_match_guide.py --asyncio-mode=auto → 300 passed
```

Wide regression (challenge, draft, auction, ranked, cipl, bot, letsplay, saved,
sim, match, realism, impact, live, event, odi, rewind, black-box, chase and
tournament suites), run on this change and on `45cefe1` in separate worktrees:
**38 failed, 4468 passed in both, and the `diff` of the two failure lists is
empty.** The final AI tape-over tweak (`_innings_nearly_done`) came after that
snapshot; it is ISPL-only and covered by the 300 above.

### Known bugs

- The pre-existing failures listed in earlier entries.
- An innings that ends very early (2 of 240, chases won in 5.5 and 7.4 overs)
  can finish without its compulsory tape over. Left alone: there was no later
  over to bowl it in.
- A tournament using the Captain Broadcast card does not show the street chips;
  that design has no conditions strip.

### The exact next implementation step

Nothing is half-done. **The user decided the 50-50 reward follows the ISPL
rulebook and nothing else**: a flat +/-50%, no bigger bonus for a higher target.
Do not add one. The `/ispl` shortcut buttons were offered and not taken up.
Nobody has yet played
ISPL through Telegram itself; do that on a test bot before launch.

---

## 2026-12-23 — ISPL: 50-50 rewards confirmed against the rulebook

**Completed.** The user asked for the rulebook's reward and nothing else. All
four worked examples in §59b already matched (20 -> 30, 21 -> 31, 12 -> 6,
13 -> 7) and are now pinned in `RulebookRewardTests`. One mismatch fixed:
`cipl_match.simulate_over` floored `extras_total` at zero, so after a deduction
batters + extras did not equal the total. §59b-viii says deductions are extras,
so it may now go negative, as `/sim` already allowed.

**Files:** `services/cipl_match.py` (one line), `tests/test_ispl_settlement.py`.

**Left as is, both open to reading:** a 1-run 50-50 over is worth 1 (no swing);
§64f-ii could be read as wiping the single too. The target is always 16; the
rulebook lets a captain name more, but it pays no more.

**Tests:** `pytest tests/test_ispl_*.py tests/test_match_guide.py` → 302 passed.
The 31 files covering the live engine, black box and Mini App → 920 passed, 9
failed; the same 9 fail at `45cefe1` in a worktree (`test_approach_miniapp_play`
4, `test_concussion_substitute` 2, `test_match_coaching` 1, `test_event_studio`
1, `test_cipl_death_benchmark` 1).

**Next step:** none pending. Play ISPL on a Telegram test bot before launch.

---

## 2026-12-23 — `/cispl` runs on the Challenge Data league

**Completed.** The user asked for `/cispl` to be configured by the Challenge
Data league. The ISPL row was already on that page, but its teams were ignored:
`inline_squad_cards` always returned squads generated from the card catalogue,
so an admin's own team read as having no players.

- A team that exists in Challenge Data uses its Challenge Data squad (picker,
  XI, bench, bot, injuries, saved XIs, 3TC). The six built-in franchises are now
  only the fallback for an ISPL league with no active teams. The choice is
  remembered on the draft (`ispl_squad_source`), because the two sources use
  different player ids.
- A tournament already running on the built-in franchises stays playable
  (`_tournament_league_teams`).
- Saving the league in admin reset its format to T20, and changing its short
  code turned the street rules off. Both are now fixed for the ISPL row, and
  `ensure_league` also matches by short code so a rename does not create a
  second league at the next boot.

**Files:** `handlers/challenge.py`, `handlers/cipl_play.py`,
`handlers/tournament_intelligence.py`, `services/ispl_league.py`, `admin.py`,
`templates/admin_challenge_data.html`, guide (+ PDF), `BOT_COMMANDS.md`,
`tests/test_ispl_challenge_data.py` (**new**, 10), `tests/test_ispl_tour.py`.

**Tests:** 180 related files (ISPL, challenge, draft, auction, cipl, 3TC,
tournament, admin, bot), run on this change and on `77d8a83` in a worktree:
**3723 passed / 27 failed here, 3712 passed / 27 failed before; the failure
lists are identical**, and the 11 extra passes are the new tests.

*(This misread the request; the next entry corrects it.)*

---

## 2026-12-23 — `/cispl`: host picks the league, both pick teams from it

**Completed.** The previous entry tied `/cispl` to the one league called ISPL.
What the user wants: **the host picks a Challenge Data league, then a team; the
guest then picks a team** (from the same league). ISPL is only the rules.

- `challenge_league_handler` opens the `/cmulti` league picker for ISPL with
  `host_picks_league=True`; `challenge_multi_league_callback` then sets the
  host's league for both sides, and the guest has no league step.
- `_street_leagues` offers every active league with players ("Include in Multi"
  is not consulted).
- The draft stays keyed `ispl`, which is what `is_street_draft` reads, with
  `ball_format` locked to T20 and 10 overs, so a Hundred league works too.
- `/ispltour` and `/ciplbot ispl` are unchanged: they play the ISPL league's own
  teams, or the six built-in franchises.

**Files:** `handlers/challenge.py`, `services/ispl_league.py` (docs only),
`templates/admin_challenge_data.html` (note), guide (+ PDF), `BOT_COMMANDS.md`,
`tests/test_ispl_challenge_data.py` (`CisplPickerTests`, 9: the typed command,
every button, and the launched match).

**Tests:** the same 180 related files, in four parallel groups: no failure that
`77d8a83` / `54243c8` does not also have. One group shows 30 setup errors in
`test_t20_championship.py`; the old code gives the identical list for that group
(cross-suite pollution from the grouping), and the file on its own has only its
4 known failures. `tests/test_ispl_challenge_data.py` → 19 passed.

**Next step:** none pending. Play one `/cispl` match on a Telegram test bot.


---

## 2026-12-28 — Expanded men and women coach catalogue

**Completed:** added the 29 unique requested coaches with the agreed stars and
existing lakh-based price/fee tiers. The default pool is now 110: Head 22,
Batting 18, Pace 18, Spin 18, Fielding 18, Mental 16. The original 81 entries
remain intact; Mugdha Bavare and Rebecca Symes appear only once. The request to
add the women is additive, so no incumbent Head Coach was removed to enforce
an earlier suggested 20-coach cap.

New/fresh tournaments seed the full pool. Returning seasons append missing
extras after carrying contracts forward. Existing tournaments have an admin
**Add extra coaches** button under **Clubs and coaches → All coaches**. It uses
the tournament/draft lock, skips names case-insensitively with normalized
whitespace, preserves IDs, edited terms, signed contracts, purse, current bid
and draft clock, and does not restore unrelated defaults an admin removed.
No automatic production database backfill, merge or deployment was performed.

**Modified files:** `services/club_coaches.py` (catalogue and additive sync),
`templates/admin_tournament_detail.html` (admin import button),
`tests/test_club_coaches.py` (terms, duplicate-safe sync and season carry-over),
`tests/test_club_coaches_hq.py` (new catalogue/button counts),
`tests/test_dynamics_admin_web.py` (admin import flow), and this handover.

**Setup:** installed `pytest`, `pytest-asyncio<1` and
`python -m pip install -r requirements.txt --ignore-installed blinker`.
Local Git HTTPS required the environment's trusted CA bundle via
`http.sslCAInfo=/opt/codex/browser-runtime/acs-proxy-ca-bundle.pem`.

**Baseline at e417b327:**
- `python -m pytest --asyncio-mode=auto -q tests/test_club_coaches.py tests/test_club_coaches_hq.py` → 78 passed.
- `python -m pytest --asyncio-mode=auto -q tests/test_dynamics_admin_web.py` → 13 passed.

**Final validation:**
- `python -m pytest --asyncio-mode=auto -q --disable-warnings tests/test_club_coaches.py tests/test_club_coaches_hq.py` → 82 passed (4 added tests).
- `python -m pytest --asyncio-mode=auto -q --disable-warnings tests/test_dynamics_admin_web.py` → 13 passed.
- `git diff --check e417b327500634963c6bac7f4193b3aa9103a6d2..HEAD` → passed.

All 95 scoped tests pass. No pre-existing failures were observed in the scoped
baseline; existing datetime deprecation warnings remain. All implementation
and verification work is complete and pushed to `codex/expand-coach-catalogue`.
Draft PR: https://github.com/HKRP68/CCM26/pull/713.

**Next step:** review PR #713. Merge and deployment still need the owner's
approval. After deployment, an admin can press **Add extra coaches** in an
existing tournament; new seasons receive the additions automatically.
