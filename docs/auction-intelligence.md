# Auction Intelligence

A franchise-auction upgrade that layers historical CMU player intelligence —
and, in later phases, scouting, a private franchise dashboard, smart chat,
analytics, drama, graphics and spectator features — **around** the existing
auction engine.

> **This is an additive upgrade, not a redevelopment.** The existing auction
> engine (`services/auction_service.py`) stays the single source of truth for
> bidding, validation, the one max-bid rule and the server-authoritative timer.
> Nothing here touches `place_bid` / `validate_bid` / `max_bid_now` or the
> scheduler. Every new feature is read-only over existing data, gated behind a
> feature flag, and **off by default per auction** — with all flags off, the
> board, commands and callbacks are identical to before.

Phase 1 (**Foundation + Historical Player Intelligence**) ships now. Phases 2–5
are a sequenced roadmap built the same way (see the bottom of this page).

---

## The feature-flag framework

Two layers, both following existing repo conventions:

### 1. Global master switch — `GameConfig.auction_intel_enabled`

A single kill-switch for *every* intelligence module in *every* auction. Stored
on the single-row `GameConfig` via `services/config_service.py` (in `DEFAULTS`).
**Default: on** — the framework is available, but each module is still off per
auction until an admin enables it. Turning the master off force-disables every
module everywhere at once; the auction itself keeps running exactly as before.

Edited on the admin **Economy** page (`/economy`, `templates/admin_economy.html`
→ `admin.py::admin_economy`). Read in code via `auction_service.intel_master_on()`.

### 2. Per-auction module flags — `AuctionSeason.intel_flags_json`

One nullable JSON bundle on the season (the same "put it on the season as JSON"
convention as `base_price_rules_json` etc.), holding `{module: bool}`. NULL or a
missing key ⇒ **off**. Legacy rows read NULL ⇒ off, so existing auctions are
untouched. Added by a backward-compatible `_try_add` migration in `database.py`.

Module keys (`auction_service.INTEL_MODULES`), one per spec control:

```
historical_stats  scouting     dashboard   strategy_room  smart_chat
commentary        graphics     spectator   analytics      post_auction
```

Only `historical_stats` is implemented in Phase 1; the rest arrive with their
phases. A flag for an unshipped module is inert.

### The single gate — `auction_service.intel_enabled(season, module)`

```python
intel_enabled(season, module)  # master ON  AND  per-auction flag True
```

Returns `False` for a `None` season, an unknown module, when the master switch
is off, or when the per-auction flag is unset/false. **Every** intelligence
entry point (board line, board buttons, each command) calls this; when it
returns `False` the feature is invisible and inert. This one function is what
guarantees "disable everything → original experience".

`auction_service.set_intel_flags(session, season, {module: bool}, ...)` writes
the JSON and exactly one `log_event` audit entry (`kind="intel_flags"`), the way
every other setter here announces itself. Junk keys are ignored.

---

## The shared intelligence façade — `services/auction_intel.py`

The single read-only façade every intelligence feature reads through. It **never
writes auction state and never touches the bidding engine**; it resolves a
player's identity and reads existing stat stores, returning plain (cacheable)
dicts plus small Telegram-HTML formatters.

Design rules:

- **Reuse, don't re-derive.** Career totals come straight through
  `services/global_stats_service.py` (the same sums `/gstats` reports);
  identity/version handling comes from `services/player_query.py` and
  `services/player_name_display.py`. No second copy of any stat formula.
- **Never fabricate.** With no record, readers return `has_data=False` and every
  formatter prints `No CMU historical record available`. Nothing here invents
  numbers, and nothing here changes a rating or a simulation probability.
- **Fail soft.** A stats-store problem must never break a live auction, so the
  readers catch and degrade to "no record" rather than raising into a board
  render.
- **Short TTL cache** (20 s, bounded) keyed by card-id tuples — a player on the
  block is read on every board edit and button tap, so a burst of identical
  lookups becomes one query. `invalidate()` drops it.

### Identity resolution

An `Identity` carries the *display* fields (from the auction-lot snapshot when
resolved from a lot, else the master card) and `card_ids` — every card version
that shares one base cricketer (via `Player.parent_player_id`). So a **combined
career** reads across editions, while a single id reads one edition.

Two different players who merely share a name are **never** merged: name
resolution landing on two distinct base cards returns `status="ambiguous"` with
the candidates for the caller to choose between.

| function | purpose |
|---|---|
| `resolve(session, text)` | typed name → `ok` / `ambiguous` / `not_found` |
| `resolve_for_lot(session, lot)` | the on-block lot → `Identity` (snapshot for display, master card for stats, name fallback if the card was deleted) |
| `identity_from_base(session, base_id)` | rebuild an identity from a base-card id (callback round-trip) |
| `career` / `per_version` | combined (or single-edition) career totals; per-edition breakdown |
| `seasons` | season-by-season lines (live tournaments + archived seasons) |
| `recent_form` | last N recorded performances, newest first |
| `auction_history` | past auction sales: season, price, franchise |

Formatters: `header`, `compact_line` (the one board line), `career_block`,
`seasons_block`, `form_block`, `history_block`, `compare_block`.

---

## Phase 1 — what players see

With `historical_stats` on for an auction:

- **Live board** gains one **compact CMU line** in the lot caption (runs @ avg /
  SR, wickets @ econ — only the halves with data), plus a **📊 Stats** button
  row (Career / Season / History) opened on demand so the board stays compact.
  With the flag off, neither appears — the caption and keyboard are byte-identical
  to before.
- **Commands** (read-only; each posts with the standard owner-tagged ❌ Close
  button; omitting the name uses the current on-block lot):

  | command | aliases | shows |
  |---|---|---|
  | `/astats [player] [season]` | `/aplayerstats` | career card, or a season's lines |
  | `/aform [player]` | | last few recorded performances |
  | `/acompare [player1], [player2]` | | side-by-side career comparison |
  | `/ahistory [player]` | `/aplayerhistory` | previous auction prices / franchises |

  An ambiguous name replies with the candidate list to pick from; a player with
  no record shows *No CMU historical record available* rather than zeros.

> Command names were chosen to avoid conflicts: `/aunsold` is an existing admin
> command and `/aupcoming` overlaps `/anextplayer`/`/anextset`; those belong to
> later phases under non-conflicting names.

---

## Enabling the features (admin)

- **Master switch:** admin **Economy** page → *🧠 Auction Intelligence* →
  *Enable Auction Intelligence* (default on).
- **Per auction (website):** the auction's detail page → *🧠 Auction
  Intelligence* panel → tick each module → Save.
- **Per auction (Telegram):** the dedicated franchise bot's settings, group
  *🧠 Auction Intelligence* (`services/franchise_bot_settings.py`), e.g. set
  `historical_stats` on/off.

All three write through `auction_service.set_intel_flags` /
`config_service.save_config`, so each change is audited and picked up without a
restart. The per-auction panels list one checkbox per shipped module
(`historical_stats`, `scouting`), so a flag never appears before its feature.

---

## Phase 2 — Scouting & Valuation (`scouting`)

Turns the same verified records into **decision support**, through
`services/auction_scouting.py` — a read-only service built on top of the Phase 1
façade (it composes `auction_intel.career/seasons/recent_form/auction_history`,
the rating → base-price ladder `auction_service.base_price_for`, and the form
scoring of `services/form_service.py`; the only net-new computation is the
same-rating **peer baseline**). It is **advisory only** — never fed into
`max_bid_now`/`validate_bid`, never presented as a bid target.

With `scouting` on for an auction (read-only; empty name ⇒ the player on the
block; owner-tagged ❌ Close):

| command | aliases | shows |
|---|---|---|
| `/ascout [player]` | `/ascouting` | fair value, value index, recent form, consistency, rating-vs-record, risk, and a 💎 hidden-gem flag |
| `/avaluation [player]` | `/avalue` | estimated fair value (rating anchor blended with realized past sale prices) + past auctions |
| `/aalternatives [player]` | `/aalts` | similar players by role and rating, players still available first |

**Never mislead on small samples.** Every metric reports its sample size and
whether it is *verified* or an *estimate*; below `MIN_INNINGS` / `MIN_FORM_GAMES`
/ `MIN_PEER_INNINGS` the composite reads degrade to "limited sample · estimate"
or "not enough data". A player with no record at all shows *No CMU historical
record available*. The hidden-gem flag requires a sound sample **and** a solid
peer baseline before it fires.

Command-only — no new board button or callback, so with `scouting` off the board
and all other commands are byte-identical to Phase 1.

---

## Display refinements (historical stats)

Three refinements to how the historical-stats card reads. All stay under the
`historical_stats` module (no new flag), read-only, and change only the display
— the board, the bidding engine and the one max-bid rule are untouched.

### Rich-text tables

`/astats` and the board's **📊 Stats** buttons render as native Telegram tables
(`services/rich_message.py`) instead of bullet lines: a **SEASON STATS** table
(one row per competition) and a **TOTAL CMU STATS** table (the full career).
`auction_intel.career_card` / `seasons_card` return `(blocks, html)`; the HTML is
the fallback for clients that do not render blocks, so nothing is lost. If a card
ever fails to build, the handler degrades to the plain-HTML block.

### Featured competitions

An admin can choose **which competition(s)** the SEASON STATS table highlights,
on the auction's website detail page → **📊 Featured season stats** (multi-select;
nothing ticked ⇒ every competition on record, today's behaviour). Stored as a JSON
list of source-tagged refs (`["t:12","s:3"]`, matching `services/season_archive.py`)
in `AuctionSeason.featured_seasons_json` (nullable, backward-compatible `_try_add`),
read via `auction_service.featured_seasons` / written via `set_featured_seasons`
(one audit event; unknown/deleted refs dropped). The TOTAL CMU STATS table always
covers the full career whatever is featured.

### Role-appropriate stats

A card shows the disciplines that matter for the player's role
(`auction_intel._role_shows`): **Bowler** → bowling only; **Batsman** /
**Wicket-Keeper** → batting only; **All-rounder** → both. Applied to the compact
board line and the career / season cards.

---

## Phase 3 — Franchise dashboard (`dashboard`)

A **private** "where do I stand" read for a franchise's owner/co-owners, through
`services/auction_dashboard.py` — read-only, composing existing `auction_service`
helpers with **no new bidding logic**. It reuses the one max-bid rule
(`auction_service.max_bid_now`) verbatim, so the dashboard shows the exact ceiling
the engine enforces. Each card is scoped to the actor's own franchise (resolved
via `franchise_for_actor`); an owner never sees a rival's, and a user who owns no
franchise gets a clear private-view note. Works in the auction group or in a DM
(a DM resolves the one auction the user has a team in).

With `dashboard` on for an auction (owner-tagged ❌ Close, like every intel card):

| command | aliases | shows |
|---|---|---|
| `/myauction` | `/amyauction` | purse left / spent / opening, **max legal bid now**, squad size, average OVR, overseas, and the single most urgent need |
| `/aneed` | `/aneeds` | every outstanding mandatory need (`squad_warnings`) and a role-shape table (have / min / max) |
| `/abestxi` | — | the top XI by OVR from the current squad — an **analytical** read, highest-rated first, not a team sheet the engine uses |

Advisory only: nothing here writes auction state, feeds a bid, or changes the
board. Command-only — with `dashboard` off the three commands return a short
"off" note and nothing else changes.

---

## Phase 3 — Strategy room (`strategy_room`)

A franchise's **private** target list, through `services/auction_strategy.py` and
the new `AuctionTarget` table (one row per season / franchise / player, a free
note and an optional personal max-bid *hint*). It is **engine-invisible**: nothing
here is read by the auto-pick shortlist (`/ashortlist`) or the bidding engine, and
the hint is never compared against `max_bid_now` — it confers no advantage, which
is what makes it fair to keep. Each read/write is scoped to the actor's own
franchise via `franchise_for_actor`.

With `strategy_room` on (owner-only):

| command | shows / does |
|---|---|
| `/atarget` | the franchise's private target list (player · hint · note) |
| `/atarget add <player>` | add a target (idempotent — a repeat updates, never duplicates) |
| `/atarget remove <player>` | drop a target |
| `/atarget note <player> \| <text>` | set a planning note |
| `/atarget max <player> \| <lakh>` | set a personal max-bid hint |
| `/atarget clear` | drop every target |

> Not to be confused with `/ashortlist` (the preseason auto-pick priority list,
> `services/auction_preseason.py`) — that one *does* drive automatic picks.
> `/atarget` is planning notes only.

---

## Phase 4 — Smart chat (`smart_chat`)

A low-priority group listener (`services/auction_smart_chat.py`, registered in
`register_auction_handlers` in its own handler group so it blocks nothing) that
answers a few **strict, deterministic** informational questions by routing to the
existing read-only readers:

| you type (in an auction group) | it answers with |
|---|---|
| `stats <player>` / `<player> stats` | the player's CMU stat card |
| `compare <a> and <b>` (or `vs`) | a side-by-side career comparison |
| `who bought <player>` | the player's past auction sales |
| `who is next` / `next player` | the lot on the block and the next set |
| `my purse` | your purse left and max legal bid now |
| `my squad` | your squad size and overseas count |

`route()` is a small anchored regex table, not a language model: a message either
matches a known shape or is **left alone**, so ordinary chat is never disturbed.
The listener stays silent unless the chat has an auction bound **and**
`smart_chat` is on. **Bids stay explicit** — nothing here ever places a bid or
writes auction state; `/bid` and the inline buttons remain the only way to bid.

---

## Phase 5 — Analytics (`analytics`)

`services/auction_analytics.py` turns the auction's **own records** into two
read-only market views. Nothing is duplicated into a second store — every number
is read straight from the persisted purse columns, the sold `AuctionLot` rows and
the `AuctionBid` log:

| command | shows |
|---|---|
| `/aanalytics` | spend leaderboard (spent / left / squad), priciest buys, average price by role |
| `/arecords` | most-contested lots (live bid counts) and best-value buys (rating per lakh) |

Both are **public auction info** — no per-franchise authorisation, command-only,
Telegram only (no webapp page this round). Spend is read as `total − remaining`
(the same figure `purse_summary` reports), never reconstructed from squad prices;
"most contested" counts **non-void** bids only; "best value" skips free buys
(nothing to divide). Before anything sells, each card says so plainly rather than
inventing numbers. Gated by `intel_enabled(season, "analytics")` — invisible and
inert when off.

---

## Phase 5 — Drama commentary (`commentary`)

`services/auction_commentary.py` adds **one** short line of colour after a sale —
a record, a bidding war, a bargain, or a nearly-empty war chest — and nothing
when the sale is unremarkable. It is **event-driven, not a new timer**: the
scheduler's existing drain (`auction_scheduler.drain_events`) calls
`_speak_commentary` right after it has announced a `lot_sold` event, and that
helper gates on `intel_enabled(season, "commentary")` at the very top. **With the
flag off it does nothing — no message, no state — so the drain output is
byte-identical to today** (the existing announcement tests, which run every intel
flag off, are the witness).

`classify(session, season, event)` is a pure read over the auction's own sold
rows and the buyer's purse; it picks the single most newsworthy angle (record →
bidding war → big money → bargain → low purse) or returns `None`. `line(...)`
adds a light per-season cooldown (`COMMENTARY_GAP`) and a last-category dedup so a
tick that drains several sales never floods the room or repeats the same beat. It
never writes, bids, or extends the clock, and any error fails soft to silence.
Admin flag only — there is no command.

---

## Phase 5 — Spectator predictions (`spectator`)

`services/auction_spectator.py` adds a **free, non-redeemable** guessing game.
Anyone in the room plays `/apredict <amount>` to guess what the lot on the block
will sell for; `/apredictors` (alias `/aguessboard`) shows the leaderboard.
Points live only in the `auction_predictions` table and are **purely cosmetic —
they never touch a purse, a bid or a lot outcome**, so a spectator who never bids
can play and a bidding player gains no advantage. (`/aleaderboard` already exists
for franchise standings, so the spectator board uses a different name.)

- `predict(...)` records **one guess per person per lot** (a repeat before the
  hammer overwrites) and refuses a guess once the lot has resolved.
- `score_pending(...)` is **pull, not push** — it scores sold lots whose guesses
  are still unscored, run lazily when the leaderboard is viewed, so nothing hooks
  the hammer or the scheduler. Closest guess to `sold_price_lakh` scores highest,
  with a small bonus for the single closest.
- `leaderboard(...)` / `leaderboard_block(...)` tally points per Telegram id.

Gated by `intel_enabled(season, "spectator")` — the commands return a clear
"off" notice when the flag is down.

---

## Phase 5 — Post-auction report & grades (`post_auction`)

`services/auction_postauction.py` is the finished-auction wrap-up. It composes
the existing squad report (`auction_squad_report.team_data` / `summary_lines`)
and the analytics reads — no new squad or price maths — into two commands:

| command | shows |
|---|---|
| `/agrades` | an **analytical** A–F grade per franchise |
| `/arecap` | the season recap: total spend, headline buys, each squad |

The grade is **explicitly labelled analytical** — a reading of squad strength
against the field average plus how well the squad meets the auction's own rules
(role minimums, squad size, overseas), not a verdict on real quality, and the
card says so. `grade_franchise` returns the letter, a 0–100 score, the average
OVR and the reasons; `grade_all` grades every franchise against the shared field
average. Both commands are meaningful only once `season.status ==
STATUS_COMPLETED`; before that each returns a clear "still running" note. Gated
by `intel_enabled(season, "post_auction")`.

---

## Testing

`tests/test_auction_intel.py` and `tests/test_auction_scouting.py` are
self-contained (each with its own in-memory SQLite). They cover identity
resolution (combined editions vs. ambiguous same-name players),
career/season/form/auction-history reads, the fair-value / value / form /
consistency / risk / rating-vs-performance reads and the similar-player search,
the "no record" and "limited sample · estimate" fallbacks, the TTL cache +
`invalidate()`, and the `intel_enabled` gate (fresh auction = every module off;
enabling one never enables another; master-off force-disables all).

Run (per `CLAUDE.md`):

```bash
pip install "pytest-asyncio<1"
pip install -r requirements.txt --ignore-installed blinker
python -m pytest --asyncio-mode=auto tests/test_auction_intel.py tests/test_auction_scouting.py \
  tests/test_auction_dashboard.py tests/test_auction_strategy.py \
  tests/test_auction_smart_chat.py tests/test_auction_analytics.py \
  tests/test_auction_commentary.py tests/test_auction_spectator.py \
  tests/test_auction_postauction.py
```

> The cache is module-global and keyed by card-id tuples that repeat across
> in-memory engines, so a suite that uses the façade must call
> `auction_intel.invalidate()` in `setUp`/`tearDown` (as this one does) or one
> test reads another's numbers.

### Rollback

Per-feature: turn its flag off (per-auction `intel_flags_json`, or the global
`auction_intel_enabled` master) — inert immediately, no redeploy. The
`intel_flags_json` column is nullable and ignored by all existing code, so it
can stay harmlessly even if the feature code is reverted.

---

## Roadmap (Phases 3–5)

Each phase is flag-gated, off by default, reuse-first, with its own test suite,
admin toggle, docs and handover update. (Phase 1 — historical stats — and
Phase 2 — scouting & valuation — have shipped; see the sections above.)

- **Phase 3 — Franchise Intelligence Centre & Strategy Room** (`dashboard`,
  `strategy_room`): private owner DM dashboard (purse, spend, **max legal bid via
  `max_bid_now` — no new formula**, needs, best XI) and private shortlists/notes
  isolated from rivals and never read by the auction engine. `/myauction`,
  `/aneed`, `/ashortlist`, `/abestxi`.
- **Phase 4 — Smart chat** (`smart_chat`): a low-priority group handler, active
  only in auction-bound chats, routing strict-pattern **informational** queries to
  the readers above. **Bids stay explicit** — free text never places a bid.
- **Phase 5 — Analytics, Drama, Graphics, Spectator, Post-auction** (`analytics`,
  `commentary`, `graphics`, `spectator`, `post_auction`): all derived from the
  existing `AuctionBid`/`AuctionEvent`/`AuctionLot` logs; drama/graphics run off
  the event log / job queue so they never delay a bid or extend the timer.
  **Analytics, drama commentary, spectator predictions and the post-auction
  report & grades have shipped** (see the sections above); `graphics` is the one
  deferred piece and stays an inert no-op.
