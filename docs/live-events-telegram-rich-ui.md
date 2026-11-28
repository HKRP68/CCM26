# Live Events Telegram Rich Text UI

## Screens and commands

| Command | Telegram view |
| --- | --- |
| `/event`, `/events`, `/liveevents`, `/hotevents` | One event per card, published banner, enrollment status, format and schedule, participation modes, stars and featured rewards. The primary action switches from Join to Continue Event for enrolled managers. |
| `/eventjoin`, `/eventlobby`, `/eventroom`, `/eventhelp` | Eligibility and franchise choice, public lobby and invitation access, and shared registration cards. Group cards keep the same Telegram message ID when a manager joins or the room changes status. |
| `/myevent`, `/eventplay` | Tournament dashboard and primary Play Next Match or Continue Match action. Includes position, wins and losses, NRR, form, progress and the next fixture deadline. |
| `/eventfixtures`, `/eventtable`, `/eventqualification` | Round cards with fixture filters, venue, pitch, deadline and outcome. Standings use the published tournament table. Playoff slots identify their scheduled feeder fixtures, and Qualification Centre uses recorded evidence when enabled. |
| `/eventstats` | Paginated batting and bowling leaders, team totals, record leaders and player detail with expandable batting and bowling tables. A dash marks an unavailable statistic or undefined denominator. |
| `/eventobjectives`, `/eventclaim`, `/eventrewards`, `/eventpass` | Official progress bars and claim expiry, included Free and Diamond rewards, individual and bulk claims, saved receipts and inventory guidance. Legacy campaigns show their individual match objectives. |
| `/eventdressing`, `/manager` | Morale, unity, recent form, weighted workload, captain performance, fan support and reputation. Manager Career separates XP rank progression from competitive Elo and distinguishes Solo, Multiplayer and formats. |
| `/eventnews`, `/eventawards`, `/eventhistory`, `/trophies` | Published news, official honours and cached award graphics. Includes champion, runner-up, caps, MVP, final award, winning captain and Tournament XI when recorded. |
| `/competitions`, `/worldrank`, `/collection`, `/ctanalytics`, `/eventanalytics` | Native cards across Live Events and Challenge League, with scope and format filters, Elo tables, recorded analytics and Collection Book trophy access. |
| `/myevents`, `/moments`, `/bossbattles` | Existing event and campaign choices remain available through the shared Rich Text delivery wrapper. |

Join Team in a shared event refers to Multiplayer. Published legacy campaigns continue to expose their configured Tournament Team and Own Roster tracks. Shared franchise replacement and official Live Event Super Overs have no supported workflow in this checkout. Events with Star Shop enabled expose `/eventshop` and `/starshop` in private chats. Purchases require confirmation and are redeemed through the existing Rewards screen.

## Rendering and compatibility

The cards use `services/rich_message.py` and the platform's structured native endpoint. Native rich messages are already enabled by default. The shared transport attempts native delivery, checks endpoint availability, and renders formatted HTML with inline keyboards where the endpoint is unavailable. Banners and crests reuse published assets. Classic fallback exposes their image links. Cached award graphics are opened on demand.

Lobby registration and committed match cards use the earlier durable delivery tables. Each completed over keeps its existing match, innings, over and destination identity. A typed card can also be rendered from an older queued HTML payload. Native delivery preserves approved CIPL toss, approach and scorecard rendering. Rich match cards use the captured result, never a new simulation. Rate limits use the existing worker retry and native capability cache. The durable sender avoids trying a second transport immediately when a native send outcome is uncertain.

The UI adds no independent schema or new rollout flags. Apply the existing Live Events gameplay and registration migrations if they are pending. The established Event Studio and Competition Universe flags still control feature availability. The existing `RICH_TEXT=0` compatibility switch forces classic HTML.

## Changed files

- Telegram command and card renderers in `handlers/event_competition_cards.py`, `handlers/event_competitions.py`, `handlers/event_studio.py`, `handlers/competition_universe.py`, `bot.py` and `services/command_catalog.py`.
- Shared render and transport changes in `services/event_rich.py`, `services/rich_message.py`, `services/event_studio_lobby_card.py` and `services/event_studio_broadcast.py`.
- Read model additions in `services/event_studio_competition.py`, `services/event_studio_progress.py` and `services/event_studio_manager.py`.
- Test coverage in `tests/test_event_rich_ui.py`, `tests/test_event_competitions.py`, `tests/test_event_studio.py`, `tests/test_live_event_gameplay_registration.py` and `tests/test_competition_universe.py`.

## Tests

```sh
python -m pytest -q tests/test_event_rich_ui.py
python -m pytest -q tests/test_event_rich_ui.py tests/test_event_studio.py \
  tests/test_event_competitions.py tests/test_live_event_gameplay_registration.py \
  tests/test_live_event_expansion.py tests/test_live_events_phase2.py \
  tests/test_competition_universe.py tests/test_rich_message_defaults.py \
  tests/test_rich_message_api_10_4.py tests/test_bot_menu_commands.py
CCM26_EVENT_TEST_POSTGRES="$TEST_POSTGRES_DSN" python -m pytest -q \
  tests/test_event_rich_ui.py tests/test_live_event_gameplay_registration.py \
  tests/test_event_competitions.py tests/test_competition_universe.py -k 'not miniapp'
python -m pytest -q tests/test_cipl*.py tests/test_odi_approach.py tests/test_rcpl_multiplayer_flow.py \
  tests/test_tournament_awards.py tests/test_tournament_prize_receipts.py tests/test_rich_message_latency.py
python -m pytest -q tests/test_event_rich_ui.py tests/test_live_event_gameplay_registration.py tests/test_bot_menu_commands.py
CCM26_EVENT_TEST_POSTGRES="$TEST_POSTGRES_DSN" python -m pytest -q tests/test_event_rich_ui.py
git diff --check
```

The Events, Rich Text and command regression run passed 185 tests. The broader PostgreSQL 16 run passed 41 tests with five browser cases deselected. The CIPL, ODI, RCPL, tournament and transport regression run passed 364 tests and 22 subtests. The final focused reruns passed 30 tests on SQLite and nine on PostgreSQL. The only reported warning was the SDK's upcoming change to the `RetryAfter` duration type.

The native transport tests use a recording bot. Live Telegram endpoint availability and client rendering require a staging check.
