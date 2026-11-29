# Live Events gameplay and registration

## Gameplay

Live Events use the Challenge League CIPL Approach match mode and its qualified ODI adapter. Both competitions share bowler, approach and incoming-batter selections, the match-start announcement, the Over Card, and the final text and graphic scorecards. The start card includes the toss and both confirmed XIs. In Solo chat play, the selected AI bowler is announced on the fresh card before that card becomes the batting picker, as in `/ciplbot`. Open Manage match to see the fixture deadline. The Arena reads the same saved recap when the innings changes or a player switches surfaces.

The engine captures the completed over while the innings still owns its score and commentary. The match checkpoint and broadcast rows commit together. Each destination gets one record identified by the official match namespace, match ID, and innings and over number. Telegram edits the bowler and approach selections in one picker. After play it posts the Over Card separately, gives players two seconds to read it, clears the old picker and recap, and sends the next picker as a new message. The innings break and final scorecard remain in chat. Match cards are delivered ahead of the background boundary, wicket and milestone media queue. Incoming-batter selection follows the ordinary CIPL rule for a human batting against AI. Human-versus-human fixtures bring in the next batter from the confirmed batting order.

## Commands

Live Events are Challenge League matches to the rest of the bot. `/rcl`,
`/resume`, `/impact`, `/managebatting`, `/pause`, `/continue`, `/playapp`,
`/playchat` and `/app` all find the caller's official fixture with no id typed.
A fixture can still be addressed explicitly as `event-<id>` or
`competition-<id>`.

Resolution order is fixed: the over-by-over match in the current chat answers
first, and only when there is none does a command fall back to the caller's live
fixture. `services/match_resolver.py` holds the one lookup, spanning the
ordinary `Match` row, a campaign `StudioGame` and a tournament `StudioFixture`;
it is read-only, so every write still goes through the existing version-checked
services. A paused fixture is resumed by `/continue`, not `/rcl`, matching the
ordinary game. `/concussion` reports that official fixtures apply medical
substitutions automatically, and `/handover` that a fixture is played by its
registered managers.

A live fixture counts as "already in a match" for the gates that stop a second
over-by-over match starting. It deliberately does **not** freeze the Playing XI,
batting order, traits or the squad market: the event pinned its own squad
snapshot, XI and bench when it launched. Tournament-only accounts are exempt for
these commands, because a Live Event *is* official tournament play.

## Presentation parity

An over is presented as `/cipl` and `/ciplbot` present one. The over card keeps
the pinned HTML layout rather than an automatic block conversion; dropped
catches and the "made them pay" line are delivered as their own cards, with the
admin clip when one is configured and the built-in card otherwise; and boundary,
wicket and milestone media are delivered in the same turn as their over instead
of being left to the background sweep. Between overs the Impact Player and
Manage batting entries sit in the picker's **Manage match** section, which is
the message that persists — the over recap is retired two seconds after the next
picker appears. The final scorecard graphic wears the crests the event's
published revision carries, since a fixture's franchise has no squad row to
resolve one from.

Sledging is off for official fixtures, in the engine. Weather stoppages are
deliberately not applied: they are gated off for bot matches, which every Solo
fixture is, and in a Multiplayer ODI they would change the innings length, and
so the result, NRR and objective measurement, which event settlement rules pin.
The ball-by-ball final-over reveal is not yet wired — a Live Event over is
resolved inside its transaction and delivered from the outbox, so each ball
would need its own captured payload.

Hosted fixtures send to the hosting group. Fixtures without a hosting group use the eligible captains' direct chats. AI-only fixtures have no Telegram captain destination. Existing Live Event checkpoints begin recording cards when they next complete an over. Cricket Moments and Boss Battles retain their current presentation and rules.

## Registration

`/event`, `/events`, `/liveevents` and `/hotevents` share the same browser. The controls are **Join**, **Next** and **Close**. Join opens Solo, Multiplayer and existing lobby choices and shows why a mode is unavailable. `/myevents`, `/eventplay`, `/moments` and `/bossbattles` still reach existing entries and matches.

Solo locks one franchise for the tournament, uses its published squad, assigns AI to the other franchises and opens the tournament dashboard. Multiplayer reserves the host's franchise and opens a one-hour window. The group card is posted from committed state and edits the same Telegram message as seats change, the host starts the competition or the window expires. Seat claims are open to eligible members, and the server serializes competing claims. Hosts confirm early starts and lobby closure. Registration fills vacant seats with AI at expiry only when enabled and enough human managers have joined. Private chat hosts receive an invitation. Public lobbies appear in discovery when the lobby uses public visibility.

## Event Studio and rollout

New draft Live Events start with tournament-wide objectives, Solo and Multiplayer, and public/private lobby support. The registration fieldset shows both participation switches, the one-hour window, human manager bounds, auto-start, AI filling, early start and default visibility. A maximum of zero uses the number of published franchises, subject to the event capacity. A hosted or private lobby uses the selected visibility default. In the default context-based setting, a hosting group makes the lobby public and a direct chat makes it private.

- Use `EVENT_STUDIO_PUBLISH=1`, `EVENT_STUDIO_LIVE=1` and `EVENT_STUDIO_T20=1` for T20.
- Add `EVENT_STUDIO_MULTIPLAYER=1` for shared registration.
- For ODI, set `EVENT_STUDIO_ODI=1` and leave the qualified adapter `CMU_ODI_APPROACH_ENABLED` enabled. Set `EVENT_STUDIO_MULTIPLAYER_ODI=1` for ODI Multiplayer.
- Set `BOT_USERNAME` to generate Telegram Invite Players links. The bot needs permission to send and edit its messages in the hosting group. Direct-chat delivery requires the captain to have started the bot.
- Run `python -c 'from database import init_db; init_db()'` before starting the updated bot and web processes. The additive SQLite/PostgreSQL schema creates `studio_match_broadcasts`, `studio_match_pickers` and `studio_lobby_cards`. Keep the existing Event Studio worker enabled for retries, restarts and expiry.

On a published legacy Live Event, **Create upgraded tournament draft** uses a new name and slug. It copies the authored squads and draft settings, clears old date and fixture assignments, and enables tournament registration for the new draft. Set the new dates, generate fixtures and objectives, validate, and publish. The original revision, active matches, enrollments and rewards stay with the original edition.

Set rollout flags to pause new publication or enrollment while leaving the additive tables and saved matches available. The published event's Operations section lists recent Telegram card and lobby delivery incidents. Telegram provides no send idempotency key. Confirmed receipts suppress repeat sends. Ambiguous network failures are recorded for review and an abrupt process stop between Telegram accepting a send and the receipt commit can cause a replay. Telegram media still follows existing configuration and cooldowns.

## Code and verification

- Match capture and delivery in `services/event_studio_broadcast.py`, `services/event_studio_cricket.py`, `services/event_studio_play.py`, `services/event_studio_competition.py`, `services/event_studio_worker.py` and `models_events.py`.
- Telegram presentation and routing in `handlers/cipl_play.py`, `handlers/event_studio.py`, `handlers/event_competitions.py`, `services/event_studio_lobby_card.py`, `services/command_catalog.py` and `bot.py`.
- Arena, admin and lobby UI in `services/crickidex_arena.py`, `services/event_studio.py`, `services/event_studio_admin.py`, `static/cricket/approach.js`, `static/cricket/index.html`, `static/js/event_studio_admin.js`, `static/js/events_hub.js`, `templates/admin_event_studio.html` and `templates/webapp.html`.
- Regression tests in `tests/test_live_event_gameplay_registration.py` and `tests/test_bot_menu_commands.py`. Transcript verification used the real engine and normal CIPL handler with a recording Telegram transport. An actual production chat was not used.

### Test commands and results

```sh
python -m pytest -q tests/test_live_event_gameplay_registration.py tests/test_bot_menu_commands.py \
  tests/test_event_competitions.py tests/test_event_studio.py tests/test_live_event_expansion.py \
  tests/test_live_events_phase2.py
CCM26_EVENT_TEST_POSTGRES="$TEST_POSTGRES_DSN" python -m pytest -q \
  tests/test_live_event_gameplay_registration.py tests/test_event_competitions.py \
  tests/test_event_objective_foundation.py tests/test_live_events_phase2.py -k 'not miniapp'
python -m pytest -q tests/test_cipl*.py tests/test_odi_approach.py tests/test_rcpl_multiplayer_flow.py \
  tests/test_tournament_awards.py tests/test_tournament_prize_receipts.py tests/test_bot_menu_commands.py
python -m pytest -q tests/test_live_event_gameplay_registration.py
```

- The SQLite Events and command regressions passed 130 tests at the release checkpoint. The signed Arena and admin checks passed in the targeted rerun. Chromium checked the Over Card and Solo registration at mobile and desktop widths.
- PostgreSQL 16 passed 41 tests in the Events and objective regression suite, with four browser cases deselected. The group registration test raced two managers for one franchise and verified that subsequent seat changes and expiry edited the same message.
- The existing CIPL, ODI, RCPL, tournament rewards and command regressions passed 377 tests and 22 subtests.
- The final focused run passed five tests on SQLite and four on PostgreSQL, with the browser test deselected on PostgreSQL. The transcript comparison checked both approach pickers, the first Over Card, the innings-break scorecard and the final scorecard. A separate process recovered the committed over, served it through signed MiniApp auth, then switched control back to Telegram.
