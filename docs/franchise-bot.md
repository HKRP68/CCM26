# Dedicated Franchise Auction bot

For a full fixed-price season draft, use **New draft** or **Existing leagues →
Draft** in `/auction`. See [Franchise season draft](franchise-draft.md) for
rating prices, custom prices, rotating rounds, owner confirmations and purses.
Draft organisers use their own **Draft Admin** role. Bot Owners/Admins appoint
one with `/dadminadd ID`; `/dadmin` opens its panel and `/draftcommands` shows
the complete command reference together.

`python franchise_bot.py` starts **Franchise Auction HQ**, a separate Telegram
bot using your **existing database** and a new BotFather token. It
registers auction, retention, draft, RTM and trade handlers, the guided control
menus and the restart-safe auction scheduler. Its public HTTP page shows service
status and links to Telegram. No browser auction workspace, login widget,
collecting-game account, `/debut` or coin economy is part of this bot.

The application uses the existing auction rules engine so native commands,
button actions, budgets, roster limits and deadlines stay consistent. The
original application's `Procfile`, Docker command and bot service are not the
entry point for this deployment.

## What is better in this bot

- `/auction` is a role-aware workspace with a setup checklist and clear next
  steps, rather than requiring the organiser to remember every command.
- Native buttons open the live room, squads, purses, player pool, retention,
  draft, trades, complete settings and season controls.
- `/commands` (or `/cmds`) searches every command and alias, with short usage
  examples and pages that fit Telegram. Try `/commands retention`,
  `/commands trade` or an old alias such as `/commands apickpass`.
- All **142 original command names/aliases and 12 callback handlers** are
  preserved in the dedicated bot. `/auction` opens the native workspace;
  `/adminhelp` retains the detailed organiser reference. Dot shortcuts and
  captioned `/acall` images continue to work.
- Common settings accept short replies. Role limits, price bands, rating
  requirements and ranges accept readable table formats; custom negotiation
  tables also accept JSON. Every guided money field uses **integer lakh**:
  `100` means ₹1 Cr. The traditional `/bid` command keeps its existing format:
  `/bid 1.5` is ₹1.5 Cr and `/bid 75L` is ₹75 lakh.
- Sensitive manager controls and unfinished forms stay in private chats.
  Bidding buttons stay shared in the auction group. Menus, selected auction
  IDs, roles and pending actions are rechecked against current authority.
- A person can be Bot Owner, Bot Admin, appointed Auction Manager, Draft Admin, Team Owner,
  Co-owner and Team Manager at the same time. Team roles apply only to their
  assigned franchises. Only Bot Owners/Admins appoint global Auction Managers.
- Existing auctions, players, franchise assignments, previous squads, retention
  rights and published leagues are available directly, without copying rows.
- **Existing leagues → Next season** carries the league's franchises and
  previous-squad rights into a new auction. **Link previous league** and
  **Previous team** handle existing auctions and renamed franchises.
- CSV import adds to the shared player catalogue and auction pool together.
  Conflicting rows are rejected; repeat imports do not duplicate players.
- Confirmations bind live manager actions to the displayed lot and bid state.
  Concurrent wizard replies cannot submit the same purse change twice.
- Auctions resume from persisted deadlines after a restart. Telegram responses
  do not undo committed bids; existing message throttles protect the group
  against flooding. Exact delivery speed still depends on Telegram and hosting.

## Connect the new bot to the existing database

1. In **@BotFather**, use `/newbot` and choose a new name and username. Store
   that new token directly in the new Render service's environment.
2. Copy the existing bot's PostgreSQL connection URL into `DATABASE_URL` on the
   new Render service. Both services connect to the same database. No export,
   reset or new database is required. An explicit `FRANCHISE_DATABASE_URL`
   overrides `DATABASE_URL` if you already configured it; replace or clear an
   old override so it does not keep pointing at another database.
3. Configure the owner IDs before startup. The owner does not need an existing
   game account. Your Telegram ID can be obtained from your current bot's ID
   command or a Telegram user-ID utility. `/id` in the new bot also shows the
   current user and group IDs after it starts.

| Environment variable | Purpose |
| --- | --- |
| `FRANCHISE_BOT_TOKEN` | New BotFather bot token; required |
| `DATABASE_URL` | Existing bot's database connection URL; required unless overridden |
| `FRANCHISE_DATABASE_URL` | Optional database URL override; blank uses `DATABASE_URL` |
| `FRANCHISE_OWNER_IDS` | Explicit owner Telegram IDs; required |
| `FRANCHISE_ADMIN_IDS` | Optional global administrator IDs |
| `FRANCHISE_BOT_USERNAME` | Optional username; Telegram supplies it at startup |
| `PORT` | Render web-service port for the public status page and monitoring |
| `FRANCHISE_HEALTH_PORT` | Optional explicit health port; blank falls back to `PORT`; leave both unset for worker mode |
| `FRANCHISE_SOLO_LEAGUE` | Keep `false` for the focused group auction bot |

The dedicated runtime maps only its configured token, database and identities
into the shared services. It clears the former website/Mini App links and
legacy admin aliases. It accepts the shared database but refuses the old bot
token if present in `BOT_TOKEN`: each bot needs its own Telegram identity.
The new bot runs in its own process. Appointed Auction Managers and franchise
roles already stored in the database continue to apply; configure Bot Owner
and Bot Admin environment IDs explicitly for the new service.

## Hand auctions over from the original bot

Only one service should run the auction clock on this shared database:

1. If an auction is live, use `/apause` in its current bot before the handoff.
2. Redeploy the **original Render bot service** from the current `main` branch
   and wait for it to finish before starting the dedicated bot. Optionally set
   `FRANCHISE_AUCTION_BOT_USERNAME` to the new bot's username without `@` so old
   commands can link people to it.
3. The original bot no longer registers franchise auction commands, callback
   handlers, its scheduler, focus lock or slash-menu entries. Its old command
   guide also omits auctions. Historical auction commands and buttons redirect;
   they cannot change records. Private or explicitly addressed auction commands
   point to the new bot; bare group
   bids are ignored so the two bots do not both reply. Other games keep running.
4. Add the new bot to the same auction group, grant pin-message permission,
   and open `/auction` privately. Choose the existing auction and verify its
   squads, purse, retention and settings before resuming in **Control room**.
   The existing group binding is reused. The scheduler replaces the former
   bot's board when it cannot edit it; use the new bot's menus and bid buttons.

No `AUCTION_BOT_ENABLED` switch is needed: auction execution has been removed
from the original entry point, and an old `true` value cannot re-enable it.
The website's auction pages, API, settings, roles, retention, picks, trades,
publishing and shared database remain available. Website actions are announced
by the dedicated bot's scheduler. Keep the dedicated service running for live
auctions even when managing them from the website.

## Draft Room Mini App and group admin

Make this bot an **admin of the draft group**. A bot without admin rights does
not receive every plain command, so `/atrade` or `/dpick` can go unanswered.

`FRANCHISE_MINIAPP_URL` adds an **Open Draft Room** button to the draft menus
and turns on `/draftroom`. See
[the pre-draft guide](franchise-draft-preseason.md#draft-room-mini-app).

## Coach draft and pitch draft

The two drafts of a tournament with **Clubs and coaches** or **Home grounds**
run in this bot. What they are about, prices and purses are in
[Stats HQ's guide](stats-bot.md#clubs-and-coaches); this is how to run them.

1. Turn on **Clubs and coaches** (and set Pitch to **Home grounds**) on the
   tournament's page of the website, and check the purses there.
2. Add this bot to the tournament's Telegram group. That is the group set with
   `/tsetchat` in the main bot; without one it is the group of the player auction
   the teams came from. The website warns when there is no group, when the last
   post didn't reach it, or when this bot isn't running.
3. Every owner opens this bot in private once and presses **Start**. Then it can
   tell them when it is their turn.
4. A Draft Admin sends `/coachdraft` to the bot in private and presses **Start**.
   When it is over, `/pitchdraft` in the same way.

| Command | What it does |
| --- | --- |
| `/coachdraft` · `/pitchdraft` | Whose turn it is, what your club has, and the buttons to pick. In private a Draft Admin also gets Start, Pause, Go on, Take back, End, and the times |
| `/sign Fleming 5.5` | On your turn: pick a coach at your own price, in crore |
| `/counter 5` | Offer 5 crore for the coach another club has just picked |
| `/sold` | Draft Admins: sell the coach on the table to the highest offer now. In the group it is about that group's tournament. `/asold` is the player auction's |
| `/aicoach` | Draft Admins: the AI picks every coach that is missing, and the draft is over. It asks first |

- **Times**: buttons from 60 seconds to 8 hours for a pick, and none to 4 hours
  to counter. The website takes any time up to 24 hours, in seconds, minutes or
  hours. A change counts from the next pick on.
- **Sold before the time is up**: every coach can be countered, so with a long
  counter time nobody has to wait for all of it. Clubs press **Not for us** under
  the coach; when no club is left that could offer more, he is sold at once. A
  Draft Admin can send `/sold`, or press **Sold now** there, on the bot's page or on the website.
- **The AI finishes the draft**: `/aicoach`, or **AI picks for every club** in
  `/coachdraft` and on the website. It works before the draft, in the middle of it,
  while it is paused, and after it for clubs that still miss someone.
  - Every club gets the kinds it misses, so that all have six. Coaches they have
    already stay. A coach on the table goes to the highest offer first.
  - It looks at what each squad needs (a club with many spinners gets a better
    Spin Coach), at the owner's own list, at the purse, and whether the money
    lasts for the match fees. Clubs take turns, in the order of the draft.
  - A tournament whose list is too short gets the extra coaches first. If a purse
    is too small for all six kinds, the bot says which club misses which coach.
  - Nobody can counter. The group gets one picture with every club, and each owner
    a private message with their coaches.
  - **Take back what the AI picked** takes all of it back at once.
- With a pick of 30 minutes or more, the owner gets a second private message
  shortly before it ends, and messages also give the time of day, in IST.
- A long time makes a long draft. 15 clubs make 90 coach picks and 45 pitch
  picks. The website shows how long the coach draft takes if everyone uses all their time.
- The clock goes on at night. Press **Pause** in the evening and **Go on** in the
  morning if you don't want that.
- Both are also buttons in the `/auction` menu. The website can do all of this too.
- Private messages stop when **messages to owners** are off for the tournament on
  the website. `/teamnews off` in Stats HQ is about its news, not about these.

## Private turn alerts

During a live draft this bot messages the owner and co-owners in private:
**You're next**, **Your turn to pick** and **2 minutes left** (only with a pick
timer of 3 minutes or more). Each alert is sent once per turn; resuming or
undoing calls the current team again. Before the draft, teams without a
retention also get the closing-time reminders in private.

Telegram only allows this after a person has opened the bot and pressed
**Start** once. The Draft Room shows owners a reminder until they have, and the
website lists the missing teams under **Franchises & Owners** and **Readiness
Check**. The bot looks again about every five minutes. Set
`FRANCHISE_AUCTION_BOT_USERNAME` on the main site and the website so both can
link to the bot.

## Render deployment

Deploy a **new service** from this repository with the **Python** runtime:

| Render setting | Value |
| --- | --- |
| Build command | `pip install -r requirements.txt` |
| Start command | `python franchise_bot.py` |
| Python version | `3.11.9` |
| Health check for a Web Service | `/healthz` |
| Environment | Shared `DATABASE_URL` and the dedicated `FRANCHISE_*` variables above |

The included [`render.franchise-bot.yaml`](../render.franchise-bot.yaml) can
create a new Python Web Service through **New → Blueprint**. Choose that file
as its Blueprint path. It creates no database. Redeploy the original service
first as described above. Its HTTP server starts before database preparation and
Telegram initialization. The status page stays responsive while these finish.
Readiness becomes successful after Telegram initialization and auction-clock
registration. Updating Telegram's slash-command menu runs in the background;
timeouts and rate limits retry without holding polling or readiness up.

### Status and UptimeRobot

| URL path | Meaning |
| --- | --- |
| `/`, `/status`, `/franchise` | Public status page with the startup stage and Telegram link; HTTP 200 while the server is running |
| `/healthz`, `/readyz`, `/health` | Bot readiness: HTTP 200 when ready, HTTP 503 while starting, stopping or missing its event-loop heartbeat for over 60 seconds |
| `/livez` | HTTP server liveness; always HTTP 200 while this server is responding |

Use an **HTTP(s)** UptimeRobot monitor with
`https://<dedicated-bot-service>.onrender.com/healthz`. Both **HEAD** and **GET**
work, including trailing slashes and query strings. Health responses are not
cached and never make database or Telegram requests. `/livez` monitors HTTP only;
`/healthz` also detects a stalled bot event loop. The landing page distinguishes
HTTP availability from bot readiness, so startup is visible without a raw 404.
Unknown routes and private API paths still return 404.

The browser auction workspace is a **separate** `website.py` service deployed
with `render.franchise.yaml`; its URL is not the dedicated bot service URL.
It also provides `/healthz` for fast HTTP monitoring. See
[website deployment](franchise-website.md).

For live competitions, an **always-on Background Worker or paid Web Service**
is recommended. A Render Free Web Service can spin down when it receives no
inbound HTTP traffic, even while the bot is polling Telegram. The Blueprint
uses Free so applying its source does not select a paid plan; choose the
appropriate always-on instance yourself before a live auction. With a
Background Worker, no HTTP port or health path is required.

Run exactly **one process for the new token**. Do not launch multiple workers,
Gunicorn processes or replicas of this long-polling bot. A Telegram polling
conflict stops the extra bot process. Startup ensures the existing application's
schema is current and starts only the auction scheduler, rather than the original
games and jobs. Startup inventories existing tables in one query rather than
checking every table individually. New tables and normal column/index migrations
still run; existing squads, prices and purses are preserved.

## From retention to published squads

1. Open the new bot privately and use `/start` or `/auction`.
2. Choose an **existing auction** to continue it. For a new season, choose
   **Existing leagues → Next season** to carry last season's franchises and
   squad rights over, or **New auction** to start with an empty field. You can
   also create one with `/anew Premier Season 1` in the competition group.
3. Add the bot to the auction group and grant administrator permission to pin
   its live board. Use `/id` there to obtain the negative chat ID. In private
   controls choose **Bind group**, or use `/bind auction_id` in the target group.
4. In **Teams & roles → Add multiple teams**, paste one franchise per line in
   the format `Team name - @owner, @co_owner`. You can also send the list with
   `/addauteam` in the bound group or in a private chat, using `|` to separate
   teams on one line. Use a private chat to add teams to an unbound auction.
   The command offers a choice when multiple auctions are in setup and your
   current selection is unavailable. Review the teams and owners before
   confirming. For an unknown handle, reply to the person's message with
   `/id` to find their numeric Telegram user ID. Use **Add franchise** for individual setup with
   separate Team Manager assignments.
5. Open **Retention**. If this auction is not yet linked, use **Link previous
   league** with an ID shown under **Existing leagues**. **Previous team** on
   each franchise handles renamed teams. Negotiate with `/retain`, review
   offers and finalize with `/retainlock` or the retention controls. Set and
   complete expansion picks before starting the auction.
6. In **Player pool → Build rating set**, use players already in the shared
   catalogue. Import is optional: `/sampleplayers` downloads an example CSV;
   replace its rows, use `/importplayers Main` in the group, and upload the CSV
   **as a reply to the import prompt** so Telegram privacy mode delivers it.
7. Open **All settings**. Review purse, squad/overseas/role/rating rules,
   opening/reset/countdown clocks, bid increments, anti-snipe and RTM.
8. Review the checklist, then choose **Start / resume** in the Control room.
   Team users bid in the group using shared buttons or `/bid`.
9. Manage trades in **Trades** before, during or after the auction as allowed
   by its rules. At completion, open **Next season & finish → Publish squads**.
   Squads publish into the same Challenge League tables used by the original
   bot for competitions. Re-publishing updates the same league. **Clone next
   season** carries rules, owners and published squad rights into the next cycle.

Private selection is navigation only: an old auction ID or forwarded menu never
grants access. Auction Managers can work on any selected franchise; team users
can read their assigned competitions, bid and answer RTM for their franchises.
Spectators use the bound group. `/adminhelp` and the existing `/a...` commands
remain available for detailed auction operations and imports/exports.

## Player CSV

The [example CSV](franchise-players-example.csv) contains fictional example
rows, not a ready-made player database. Required headers are:

```csv
name,rating,role,country
Example Batter,85,BAT,India
```

Optional headers: `version`, `base_lakh`, `bat_rating`, `bowl_rating`, `overseas`.
Roles accept `BAT`, `BOWL`, `AR`, `WK` and their full names. All monetary values
are integer lakh. Blank base prices follow the auction's price rules. Overseas
status follows the auction's home country. A matching catalogue entry is reused;
conflicting rating/role definitions are refused. Import is transactional, limited
to 2 MB and 2,000 rows, and available only to current Auction Managers during
setup or an allowed paused state.

## Local development and verification

Install `requirements.txt`. Copy
[`franchise-bot.env.example`](../franchise-bot.env.example) to a separate local
`franchise-bot.env`, fill its dedicated settings, and run:

```sh
FRANCHISE_ENV_FILE=franchise-bot.env python franchise_bot.py
```

Use a development bot and disposable database for testing. No Telegram or
production database credentials are needed for the automated checks:

```sh
python -m pytest -q tests/test_franchise_bot_runtime.py tests/test_franchise_bot_ui.py tests/test_franchise_player_import.py tests/test_franchise_command_migration.py
```

The earlier website source remains available in repository history and files;
this dedicated entry point never starts it. Switching from that website to the
new bot does not require copying old auction records: both bot services read
the same database, with the dedicated bot responsible for the auction clock.
