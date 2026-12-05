# Franchise Auction

## Access rules

| Role | Allowed actions |
| --- | --- |
| Auction Manager | Bot admins and users appointed with `/aadminadd <id \| @user \| reply>` manage auction setup, start/pause/resume, players, squads, purses, retention, drafts, trades and publication. |
| Team user | Assigned owners and co-owners bid for their own franchise, answer its live RTM questions, and view squads, purses, upcoming players, rules and bid history. |
| Spectator | Watch live bidding and results, team squads and remaining purses. |

Team ownership and Telegram group-admin status do not grant auction management
rights. Maintenance-bypass users keep their normal auction role; bot-admin
authority comes from explicitly configured administrator/owner IDs.
All commands, callbacks and Mini App actions check the actor on every
request. Only bot admins appoint or remove Auction Managers. Removing a manager
revokes their management access on the next request.

Purse left is the committed balance after signings, refunds, trade cash and
manager corrections. A standing bid is shown separately with the balance after
winning; the bid is charged when the sale settles. Net purse use includes cash
and corrections, while current contract value totals squad prices. Purse edits
must cover any standing bid and the minimum squad reserve. Paused Telegram
boards and Mini App purse views refresh when balances change.

The Tournament Draft answers "how does a Challenge League get its squads?" one
way: an admin uploads a pick order and the owners take turns.
[`docs/player-draft.md`](player-draft.md) ends with what it could not do —

> **Auction mode** — purse, bids, RTM cards. The pool and team tables would
> carry it; the bidding loop is the new part.

This is that. Franchises start with a purse, every player has a base price, and
the room decides what each one is worth. It ends the same way a draft does, by
writing real `ChallengeTeam` / `ChallengePlayer` rows, so everything downstream
— the `/cipl` match, the XI picker, the points table, the playoff bracket — is
code that already existed and neither knows nor cares that an auction produced
the squads.

---

## Money is a value, not coins

Every amount is an **integer count of lakh**, and every such column is suffixed
`_lakh`. ₹1.5 Cr is `150`; ₹100 Cr is `10_000`. There is no float in any
column, comparison or sum — the only decimal in the whole feature lives inside
`parse_amount` for as long as it takes to turn what somebody typed into lakh.

It is a **unit of its own with no relationship to the coin economy**. A
franchise purse cannot buy a card in `/playermarket`, and a player's coins are
worth nothing at an auction. Nothing in `config.BUY_VALUES` is consulted.

**A bare number is crore**, because that is how the room talks and how the
proposal writes it: `/bid 15` is ₹15 Cr against a ₹100 Cr purse. Lakh has to be
said out loud — `/bid 75L`, `/bid 75 lakh`. Every prompt prints the next
minimum in the same form, so the commonest action is typing back the number the
bot just showed, and `tests/test_auction_bidding.py` pins that
`parse(render(n)) == n` for every lakh up to ₹20 Cr — a display rule and an
input rule that drifted apart would charge somebody a hundred times what the
board said.

---

## Running one

### Live squad warnings

The live board shows urgent slot restrictions. `/apurse` shows each team's next
priority; `/asquad` and `/ateamsummary` show every unmet minimum and reached or
exceeded maximum. The admin console refreshes these warnings and shows whether
each team can bid on the current player, including the reason for a blocked bid.
Warnings update from signed players, including retentions, RTM and trades.

For a maximum squad of **20** and a requirement for **4 players below 84**, set
the rating rule to **83 / 4** in **Squad rules** or use `/aratingrule 83 4`.
The rating cutoff is inclusive: **≤83** means below 84.
If a team has 16 players and none qualify, it sees
**“4 slots left — all must be rated ≤83.”** A bid for a player rated 84 or above
is refused. Each qualifying signing uses one reserved slot.

The same slot protection applies to the combined role minimums (BAT, BOWL, ALR,
WK and any custom role rules) and the overseas minimum. Role and overseas
maximums, including zero, block additional signings immediately. A low-rated
bowler can satisfy both a rating rule and a role rule; those needs are not added
together. Nested rating rules also share qualifying players.

**Min overseas** and **Max overseas** are saved with squad rules. The minimum
defaults to zero, including for existing seasons through the startup migration,
and carries into the next auction season. These are auction squad limits;
Playing XI rules are configured separately on the league.

If rules change after a squad was built, impossible requirements and exceeded
limits ask for an admin review. Low purse warnings explain when the minimum
squad cannot be afforded. RTM and free top-ups respect signing restrictions;
trades cannot worsen an overseas shortfall or exceed a zero overseas cap.

Useful next additions:

- A shortlist filtered to players who meet the team's remaining requirements.
- A pool check before starting, to flag too few qualifying players across teams.
- An optional automatic bid ceiling per shortlisted player, within all squad rules.

### Setting it up (the website)

**Admin → Tournament Panel → 🔨 Franchise Auctions → Create an auction**, then
open it.

The page is a dozen rule-sets deep and a visit touches one or two of them, so
each is a **closed `<details>` with its live numbers in the summary** — the
status, the purse, how many franchises, what the role rule says — and a strip
at the top reads the whole auction back without opening anything. See
[The setup page, folded](#the-setup-page-folded) for why native `<details>`
rather than a tab strip, and what the page's script adds to it.

**Settings** — the group chat id, seconds per lot, the opening purse, and the
three anti-snipe numbers.

**🧩 Squad rules** — the squad minimum and maximum, the home country and the
overseas cap, and **a minimum and a maximum for each of the four roles**:
Batsman, Bowler, All-rounder, Wicket Keeper. See
[Role minimums and maximums](#role-minimums-and-maximums).

**Base prices by rating** — a list of rating **ranges**, one price each, with
**➕ Add range** to put another rung in. A row is read top first, the way the
room says it: *96 down to 92 → ₹2 Cr*. The highest band's top is left blank,
which means "and up".

> Leaving a top blank on any other row is not a mistake either: the band then
> runs up to just under the band above it, which is exactly what the ladder
> meant before ranges existed. `base_price_rules()` fills those tops in when it
> reads the column, so **a season saved the old way prices every rating exactly
> as it did**, `DEFAULT_BASE_PRICE_RULES` needed no rewriting, and neither
> caller has to know which shape a row came from. Re-saving the page turns the
> derived tops into typed ones, at the same cuts.

Why explicit tops at all: under the old shape a band's ceiling was whatever the
row above started at, so **adding a rung in the middle silently re-cut its
neighbours**. Now 96-92 stays 96-92 whatever is inserted under it.

`base_price_for()` stays forgiving at read time — the first band a rating fits
wins, so two overlapping bands are settled by the dearer one rather than
raising — because a season **saved before** this was validated must keep
pricing exactly as it did. But **saving a new ladder is now checked**:
`validate_base_price_rules()` refuses overlaps, duplicate bands, ratings outside
1–100 and zero/negative prices, naming the **exact** ratings affected, and the
page shows a green **✅ All ratings covered** when the ladder is whole. A range
typed back to front is read as the slip it is — swapped, not refused. A gap is
still only a **warning**, because it is harmless-by-design — those cards are
built at the floor — but silent otherwise, so `base_price_gaps()` is asked on
every save and the page names the uncovered ratings.

> The price is **stamped onto each lot when the lot is built**, not looked up
> when it opens. Editing the ladder afterwards cannot move a price that a lot
> already went on the block at, and cannot move one mid-auction. A single
> player is overridden from the pool table, while the lot is still queued.

**Recalculate queued base prices** is the explicit escape hatch for the one
thing stamping-at-build cannot do: re-price a pool that was built under an older
ladder. Under *Base prices by rating* → **Preview price changes** shows a
before/after table (scanned / to-update / already-correct / protected /
overrides / uncovered counts, all from the database) with **Confirm & Apply**,
and **Save & recalculate** does both in one step. It only ever moves **queued**
auction lots: sold, unsold, on-the-block, bid-on, retained and drafted players
are never touched, ids / sets / lot numbers / versions / order are preserved,
and a hand-set override (`AuctionLot.base_price_overridden`) is kept unless the
admin ticks **Include manually overridden base prices**. It runs only in setup
or paused — never with a lot live — re-stamps the cheapest-price floor, and is
**refused whole** if the new floor would leave any franchise unable to complete
its minimum squad. Every run is written as a `base_prices_recalculated` audit
event (`base_price_recalc_history()`), shown on the page. Because every
surface — board, console, pool, sets, the bot, the Mini App, previews, searches
and exports — reads `base_price_lakh` off the lot live, the new prices appear
everywhere at once with no cache to clear.

`/arules` prints the same ladder to the room, band by band.

> Two PDFs sit beside this file and are meant to be handed out rather than
> read here: **`docs/Franchise-Auction-Guide-Users.pdf`** for owners and
> co-owners, **`docs/Franchise-Auction-Guide-Admins.pdf`** for whoever runs
> one. `tools/make_auction_guides.py` rebuilds both; re-run it when a command
> or a rule moves.

**Franchises** — name, city, logo, owner and co-owners, and a purse that
defaults to the season's. The owner is a **Telegram id, not an account here**,
for the reason `DraftTeam` and `TournamentTeam` both use one: an admin builds
the field from a list, and some of those people have never messaged the bot.
Owner and co-owners are equals for every check `/bid` makes.

A franchise's own row is a fold too, closed, with its purse, squad, max bid and
any role it still owes on the row itself. Opening it is what shows the form.
**Delete asks for the name back** — see
[Removing a franchise](#removing-a-franchise).

**📦 The field, as a file** — `⬇️ Download franchises (JSON)` and an upload
beside it. See [The field, as a file](#the-field-as-a-file).

**📋 Auction pool** — one card holding the 🗂 set queue, the two set builders
and the catalogue filter. Filter by name, rating band, country, role, batting
hand, bowling style and card edition; preview; then add the ticked players or
everything the filter matches. Career cards and inactive rows are excluded
before you see them.

> Adding is **idempotent per player**. A unique `(season_id, player_id)` means
> re-running the builder with a corrected filter adds what is new and leaves
> what is already there exactly as it is, including anything already sold. A
> pool builder you cannot safely run twice is one nobody dares run once.

#### One card for the pool

Sets and the pool builder were two cards, and they were the same subject read at
two altitudes: a set **is** a slice of the pool, adding to the pool creates or
grows one, and the "In the pool" table's Set column already had to borrow the
other card's numbering to be readable at all. Split, every pool edit meant
scrolling between them to see what it had done — add a set, scroll up to check
where it landed in the queue, scroll back down to price one of its players.
Together, the order, the builders and the players are one card and one mental
model, and the set numbering has one home.

### Running it (the group)

```text
/anew Season 2          ← in the group the auction should live in
/atimer 60 40 20 10 5   ← the staged clock (already the default for a new auction)
/astart
```

| Command | Who | What |
| --- | --- | --- |
| `/bid [amount]` (`/bd`) | owner + co-owners | Bid on the lot on the block. **Bare `/bid` bids the next minimum** — the commonest action, and the one form that cannot be fat-fingered with ten seconds on the clock |
| `/aboard` | anyone | A personal copy of the live board, with quick-bid buttons |
| `/apurse [franchise]` | anyone | Every purse, max bid and squad count (and RTM cards left) — or one franchise's squad |
| `/artm yes\|no` | the holder's owner + co-owners | Answer an open Right To Match. One verb for both questions it asks |
| `/ainfo` | anyone | Where the auction stands, and one button per view below |
| `/arules` (`/asettings`) | anyone | Every number the auction will run by — purse, caps, base prices, bid steps, the clock, retention, RTM, picks |
| `/asets` · `/anextset` · `/anextplayer` | anyone | Every set and its state, the next set's players, who is up next |
| `/asquad [franchise]` | anyone | Your own squad (or any franchise's) as a table, with purse and max bid |
| `/aretlock` · `/apicks` | anyone | Who has kept whom; the expansion pick order and whose turn it is. Their **switches** (`/aretlock on`, `/apickset`) stay the admin's |
| `/asoldlist` · `/aunsoldlist` | anyone | Everyone sold, set by set; the ⚡ Unsold / Accelerated set |
| `/asearch <player>` | anyone | Search by full or partial name for the sale price, team, status and set. For example, `/asearch Bumrah` |
| `/aleaderboard` (`/alb`) | anyone | 🏆 Franchises ranked by spend — players, purse left, top buy |
| `/amybids [franchise]` | anyone | 📊 Every player your franchise bid on: top bid, bids, 🟢 won / 🔴 lost / 🔨 live |
| `.bid` `.purse` `.squad` `.board` `.lb` `.mybids` … | as the command | **Dot shortcuts** — plain text, so quick on a phone; only in a group with an auction bound |

Every one of those reads answers **before the auction starts**, and every one
of them answers **in a DM** — see [Before it starts](#before-it-starts).

**The staged clock — `/atimer 60 40 20 10 5`.** A lot's clock has four
parts, so nobody is ever sold without warning:

| Part | Default | What happens |
| --- | --- | --- |
| Open | 60s | The lot opens with 60 seconds |
| Reset | 40s | A bid with **less than 40s** left puts the clock back to **40s** — as often as it takes (this replaces anti-snipe). A bid with more time left keeps the clock |
| 1st warning | 20s | "⚠️ **1st warning** — Selling *player* to *team* for *price*", with the bid buttons on it (or "…is going UNSOLD — no bids yet") |
| 2nd warning | 10s | "⚠️⚠️ **2nd warning**", the same, with buttons |
| Final count | 5 | **One** message, edited in place: ⏳ 5 → 4 → 3 → 2 → 1, then SOLD / UNSOLD |

Because the reset point is always above the 1st warning, a bid always sends
the lot back through both warnings. Each bid line says "🔄 Clock back to 40s"
when it reset the clock, and a bid during the final count turns the count
message into "🔄 New bid — *team* *price* · clock back to 40s" (its buttons come
off) so a stale "3" is never left in the chat. The count is edited rather than
sent as five messages to stay well inside Telegram's ~20 messages a minute per
group. A warning is said once per stage; a bid re-arms both.

`/atimer 60 40 20 10 off` drops the final count; bare `/atimer` reads the
clock back; `/atimer 45` is the **classic** one-number clock (with `/asnipe`'s
anti-snipe and the board's "going once / twice"), and `/atimer classic`
switches back to it. `/acountdown` still changes just the final count. New
auctions (`/anew`, or Create on the website) start on the staged clock;
auctions that existed before it keep the classic clock until `/atimer` says
otherwise (`reset_seconds = 0`). The website's Settings card has the same
numbers: *Bid under N s resets to N*, *1st warning at*, *2nd warning at*.

**The hammer countdown (classic clock).** Before a lot is sold or passed, the
group gets "⏳ Selling *player* to *team* for *price*" with the count edited in
place, then SOLD (or UNSOLD). It runs in the last seconds of the lot's own
clock, so a bid during it still counts — a bid that moves the deadline ends the
count and a fresh one starts, a bid that does not re-announces the new leader.
`/acountdown 5` changes the length (1–10), `/acountdown off` turns it off, bare
`/acountdown` reads it back; default 3.

**Many teams can bid together.** There is no room-wide pause after a bid any
more: two franchises going for the same player at the same moment is the whole
point, and both bids land in order. A bare `/bid` (or `.bid`) that loses a race
by a hair — the minimum moved while it was in flight — tries once more at the
fresh minimum, because "the next step" is what it meant. A typed amount or a
priced button is never raised for anyone; it is answered with "💨 Beaten to it
— *team* now lead at *price*. Next bid: *price*".

**Anti-spam is per person** (`services/auction_antispam.py`), never per room:

* duplicate attempts on the same lot/price/stage are limited to one per second,
  with a visible wait message (or button toast). A new opportunity after being
  outbid, a new lot or the RTM final-offer stage is allowed immediately;
* more than five of those dropped taps in ten seconds (a stuck key, a macro)
  pauses *that person's* bidding for 15 seconds, with one warning — everybody
  else, co-owners included, carries on. Landed bids never count, so an owner
  re-bidding every time they are outbid never trips it, even below one second;
* the same refusal to the same person on the same lot is said once per six
  seconds, and a refused typed bid tidies itself out of the group after ~8s.

Auction admins are exempt. It is all in memory; a restart just forgets who was
typing fast.

Bid transactions run in worker threads with their own database sessions, so a
slow database cannot freeze the bot's event loop. Sessions close before Telegram
acknowledgements. If reactions are unavailable or a successful button response
expires, a short accepted-bid receipt confirms the committed price instead.

**The old gap, if you want it.** `/abidgap 3` still turns on the room-wide
quiet gap (after every bid no *other* team may bid for that long; a bid inside
it is answered with the current holder). It is **off by default**, and seasons
still on the old untouched default of 3 were moved to off once, at boot.

**Starting again.** `/arestart confirm` restarts the whole auction from the
first player: every sale, Right To Match, auto-fill, unsold player and bid is
wiped, each franchise gets back its money, squad count and RTM cards (as one
`refund` ledger row), the pool goes back to the order it had at the first
`/astart` (sets included), and the first player goes straight on the block.
Retained players, expansion picks and withdrawn players stay as they are.
Bare `/arestart` only explains this; refused once squads are published.

Admin: `/adminhelp` (the reference card, also `/auction`), `/anew`, `/abind`, `/astart`,
`/apause`, `/aresume`, `/anext`, `/aextend`, `/asold`, `/aunsold`,
`/aundobid`, `/awithdraw`, `/areinstate`, `/aforce`, `/aunsold <list>`,
`/aincrement`, `/atimer`, `/acountdown`, `/arestart`, `/abidgap`, `/asnipe`, `/afocus`, `/adirect`,
`/agrant`, `/afine`, `/aco`, `/aaddplayer`, `/aremoveplayer`,
`/apublish`, `/aunpublish`, `/acancel`, plus retention's `/aretlock on`, `/aretain`,
`/aunretain`, RTM's `/artmset`, `/artmcards`, `/artmforce`, `/artmundo`, the
accelerated round's `/aaccel`, `/aclone` for the next season, and the
expansion picks' `/apick`, `/apickset`, `/apickskip` and
`/apickundo`, and the room features below: `/apool`, `/anextset <set>`,
`/asetorder`, `/aaccelmode`, `/aretainforce`, `/aoffers`, `/aretcancel`,
`/acall`, `/aremoveteam`, and — for bot admins only — `/aadminadd`,
`/aadminremove`, `/aadmins`.

`/bid`, `/artm`, `/aboard`, `/apurse`, `/arules` and the team views are **not** in the group slash menu. Both
player scopes sit exactly at Telegram's 100-command ceiling and `_clamped`
drops the tail rather than letting `setMyCommands` reject the whole call, so
publishing them would cost that many existing player commands their entry. It
is the same call `/dtrade` and `/dtrades` already made, and the room is told
about them where it matters instead: the `/auction` card, the board's own
footer, `/help`, and — for `/artm` — the prompt that asks the question, which
names the owner and carries buttons. The admin commands are in
`ADMIN_MENU_COMMANDS`, which is exempt from the clamp and published only into
admin DMs, so they cost nobody anything.

### Running it (the website)

**🔨 Console** is the same auction, driven with buttons: start, pause, next
player, extend, mark sold, mark unsold, undo the last bid, withdraw, and a
**bid-for-a-franchise** form for an owner whose phone has died. That last one
is stamped `by_admin` and announced in the room as an admin's bid — a bid that
reads as the owner's own choice when it was not is how a result gets disputed.

The console polls an HTML fragment every two seconds and ticks the countdown
client-side off a `data-deadline` attribute, so the number moves smoothly
without a request per second. It renders *the same partial* the full page
includes, so there is one copy of the markup; and it stops auto-refreshing when
a response comes back redirected, because an expired admin session answers with
the login page and painting that into the console would look exactly like the
auction having vanished. All three are `admin_live_matches`'s calls, made again.

### Finishing

`/apublish` (or the button) writes one `ChallengeTeam` per franchise and one
`ChallengePlayer` per bought lot. Publishing again re-syncs the same league
rather than creating a second one, so a correction can simply be republished.

**The squads belong to the people who bought them.** A `ChallengeTeam` has no
owner column, so the owner used to be lost at publish: a tournament built on
the league needed every owner re-typed, and with *enforce team owner* the
franchise that bought the players could not even pick its own team. Now
`tournament_service.league_owner_for_team` follows the league back to the
auction (after the Tournament Draft, which it always checked) and returns the
`AuctionFranchise`'s owner and co-owners by team name. Adding a team to a
tournament — or the tournament page's owner sync — inherits them, and
`publish_to_league` fills in the unclaimed teams of any tournament that already
exists on the league. An admin's own assignment always wins. The "published"
announcement lists every franchise with its owner tagged.

**Tags.** The room is told *who* as a clickable `tg://user` mention, so the
person gets the notification even in a fast group (`A.owner_tag`,
`A.person_tag`):

* the SOLD card — `🏆 Mumbai (👤 @alice · bid by @carol)` when a co-owner placed
  the winning bid; RETAINED the same;
* the 1st / 2nd warnings and the countdown — "Selling X to Mumbai (👤 @alice)";
* the bid line — `⬆️ Outbids Chennai (👤 @bob)`, which is the outbid
  notification (the bidder themselves is not tagged, to keep pings down);
* every reply to a command in the group starts by tagging the person answered
  (`<a href="tg://user?id=…">Name</a>, …`) — refused bids, `/artm`, admin
  answers. DMs are not tagged.

---

## Before it starts

An auction is decided before it opens. A franchise works out what it can afford
to chase and what it has to hold back, and every number that decision is made
against — the purse, the squad and overseas caps, the reserve the reachability
rule keeps, the base prices, the bid ladder, how long a lot stays on the block,
what the rest of the room kept — lived either on the admin's setup page or
behind an admin-only command. For the people who actually have to bid against
those numbers, that is the same as them not existing.

So the whole read-only surface answers while the season is still in `setup`,
and three things changed to make that worth doing.

**`/arules` is all of it on one card.** Not seven commands, because somebody
reading it has not bid yet and does not know *which* number they are missing:
the opening purse, `min_squad_size`–`max_squad_size`, the overseas cap and the
home country, the role minimums, the base-price ladder band by band, the bid
increment ladder, `bid_seconds` and the anti-snipe rule, and — only when the
auction uses them — retention, Right To Match, the expansion picks and the
automatic ⚡ Accelerated round. It names `min_base_price_lakh` out loud as
"held back for every slot you still have to fill", because that is the one
rule a franchise otherwise only meets by being refused by it (see
[Reachability, in money](#reachability-in-money)).

**Two admin readouts became the room's.** `/aretlock` with no arguments and
`/apicks` are readouts, not switches, and the people they matter most to are
not the admin: retention spends a *franchise's* purse and everybody else is
about to bid against what it kept, and the expansion pick order is the new
side's own turn coming up. `/aretlock on` still takes an admin, and so does
every `/apickset`, `/apickskip` and `/apickundo` — the switch is the admin's,
the readout is not.

**`/ainfo` says where setup has got to.** Before the first lot, "0/120 lots
resolved" is true and useless. In `setup` it prints whether the pool is built
and into how many sets, how many franchises are in, whether the retention
window is open and how long is left on it, whose expansion pick it is, and —
for the reader's own franchise — the purse *and* what it started with, because
a purse reading ₹73 Cr against an opening ₹100 Cr is retention's bill and
nobody should have to work that out from two cards. Its button menu asks the
season what it has: an auction with no retention and no expansion sides is
offered neither button, rather than two whose only answer is "not a thing
here".

### A DM answers; a bid still does not

Bidding is bound to the group, for the reason `AuctionSeason.chat_id` gives: a
bid nobody in the room saw is how a price gets disputed. Reading carries none
of that, and before the auction it is the other way round — working out what
your purse can reach, what the sets hold and what retention cost you is
homework, done the night before, and making somebody do it in the group means
either not doing it or doing it in front of the people they are about to bid
against.

So `handlers.auction._read_season` resolves a **read-only** view this way:

```text
this chat has an auction bound to it   → that one
this chat is a group, and does not     → nothing (never another room's)
otherwise (a DM)                       → the auction this user has a team in
```

`season_for_actor` looks only at `STATUS_ACTIVE` seasons — `setup`, `live`,
`paused` — because a completed auction is history and answering a question
about this season with last season's purse is worse than not answering. Two
live auctions is ambiguous rather than wrong, so it **names them** instead of
picking one, the same call `_find_franchise` makes for a name that could be
either of two franchises. Co-ownership lives in a JSON column, so the match is
made in Python; what keeps that honest is the status filter, which is the
handful of auctions actually running and not every auction the bot has ever
run.

A group with no auction bound to it gets nothing, deliberately: answering it
with the auction the asker owns *somewhere else* would put one room's numbers
in another room.

`/bid` and `/artm` never come through this path — they keep their own group
check, and the auction's entry in `GROUP_ONLY_COMMANDS` is now just those two. `/aboard` does
answer in a DM, without its quick-bid buttons: a bid is refused outside the
bound group, so a button offered anywhere else is one that can only ever
answer "not here".

---

## Retention

Before the auction opens, a franchise keeps some of the players it already has,
at a price, and that spend comes off the top of its purse. All of it happens
while the season is still in **setup**.

```text
/aretlock                              the state of it, and every franchise's keeps
/aretain Mumbai | Virat Kohli          at the ladder's next slab
/aretain Mumbai | Virat Kohli | 12     at a price you choose
/aunretain Virat Kohli                 back into the pool, purse refunded
/aretlock on                           close the window early
```

…or the **🔒 Retention** card on the auction's setup page, which is where the
player search and the purse table live.

### The franchise accepts

`/aretain` does not sign anybody. It posts an **offer** — player, franchise,
price, which slab it is — with ✅ Accept / ❌ Decline buttons, and only that
franchise's **owner or a co-owner** can press them. Not another owner, and
deliberately not a bot admin, for the reason `may_bid_for` gives: this spends
the franchise's money, and the button exists so that they chose to.

Accepting runs the ordinary `retain()` at the offered price, so every cap
below still refuses — and says why in the button's alert — at the moment of
acceptance, against the purse as it is then. An offer with no price takes the
ladder's slab **when it is accepted**. One offer waits per player — held by a partial unique index on pending
offers, not just a check, so two admins on the same tick cannot both create
one — and an offer whose card fails to post is withdrawn at once; `/aoffers`
lists them and `/aretcancel` withdraws one. They live in
`auction_retention_offers`, and nothing is announced until one is accepted —
the `retained` event is the announcement.

`/aretainforce` is an instant path for the named team's owner or co-owner only.
Admins may propose retentions with `/aretain` or the setup page, but cannot
accept on a team's behalf. Owners can open their pending offers with `/retain`.
Every signing checks that the player belonged to that team's previous squad.
Unconfigured ownership is recovered from its linked previous team; explicit
current owners and co-owner lists, including removed co-owners, take precedence.

### A retained player is an ordinary sold lot

`status = sold`, `acquisition = retained`. Not a status of its own — because
`squad`, `overseas_count`, `role_counts` and `publish_to_league` all key on
`sold` and then need *no change at all*. A retained player is in the squad,
counts against the overseas and squad caps, and reaches the published league
(carrying `acquisition` on its `details_json`), for free.

**Retention creates the lot from the catalogue**, so it does not need the pool
built first — which is the order the proposal asks for. Because the pool
builder skips any player who already has a lot, building the pool afterwards
leaves retained players out automatically. Build it the other way round and a
player already sitting in the queue is converted in place rather than refused:
an admin who did it backwards should not hit a wall.

Two places had to be taught the difference, because "sold" alone is no longer
the whole story:

* **`pool_counts`** reports `retained` separately, and its `sold` and `total`
  are *auction* figures. Otherwise the board would announce "3/20 lots
  resolved" before the first lot ever opened.
* **`undo_sale` refuses a retention** and names `/aunretain`. Undoing one there
  would refund through the wrong ledger kind, leave `retained_count` standing,
  and put somebody nobody bid for on the block.

### The ladder pre-fills; the caps refuse

The slab ladder — 1st retention ₹18 Cr, 2nd ₹14 Cr, 3rd ₹11 Cr — decides what
the form and the command **default to** for a franchise's next keep, and past
its end the last slab repeats. It is not binding: any price can be typed over
it. Making the slab binding would only invite juggling the retention order to
dodge the expensive rungs, and an admin who sees the number before committing
does not need protecting from it.

What actually refuses, each naming the number that would have worked: the
window, the **count** (`max_retentions`), the **budget**
(`retention_max_spend_lakh`), the purse, the squad and overseas caps, the
optional **rating band and role restriction**, and **reachability**.

That last one is the same rule bidding uses, and the same call —
`max_bid_now`. A franchise cannot retain its way into being unable to fill its
minimum squad at base price, and the rule stops applying the moment the minimum
is met. Because retention moves the purse and the squad through the same path a
purchase does, the bidding rule picks up exactly where retention left off.

> One wrinkle worth knowing: `min_base_price_lakh` is stamped when the *pool*
> is built, so a retention computes its reserve against the default floor and
> the pool build re-stamps it afterwards. Not a correctness problem — the
> bidding rule re-reads the column — but the ceiling shown during retention can
> move once the pool lands.

`min_retentions` is enforced **at `start()`**, by name, not at retention time:
nothing a retention *does* can fix a franchise being under the minimum, so
refusing earlier would be a complaint nobody could act on.

### The window

There is no `retention` season status. Retention happens while the season is in
`setup`, and `retention_locked_at` says whether the window is shut — a status
would have to be threaded through the pool guard, the sweeper's filter, every
status pill and `start()`'s resume path for nothing a timestamp does not
already give. There is no `retention_enabled` boolean either: `max_retentions >
0` carries the same fact, and a non-nullable boolean added to a populated table
reads back NULL-as-falsy on every existing row.

The **deadline is enforced lazily** — `retain()` refuses once it has passed.
Nothing sweeps during retention (the clock job only looks at live seasons), so
there is nothing to close the window with and nothing that needs one. What that
costs is visibility, so the setup page and `/aretlock` both carry a live
"closes in 3h 20m" / "closed 2 days ago" line. A deadline nobody can see until
it refuses them is the failure mode here.

**Starting the auction closes retention**, quietly — the "under way"
announcement already says the squads are what they are.

### Who held whom last season

`AuctionSeason.previous_league_id` remembers the league this season follows, and
`previous_squad_map` turns it into `{player_id: franchise}` — matched by
`source_player_id`, never by name, because two cricketers sharing a name would
be quietly mis-assigned and that is the one mistake retention (and later RTM)
must not make.

The retention picker uses it to sort each franchise's own former players to the
top and badge them ⭐, and **warns rather than refuses** when somebody retains a
player they did not hold. An admin untangling a mess has to be able to put a
player anywhere; the warning is the brake, not a gate. The same map is what
`link_previous_season` stamps onto lots once the pool exists, so the picker and
the stamper can never disagree.

### The purse, read from both ends

`purse_total_lakh` is where a franchise started, `retention_spent` is the sum of
what it kept, and `purse_remaining_lakh` is what it takes into the auction. That
is the proposal's Starting Purse / Retention Spent / Auction Purse table, and
the tests assert the identity holds after every retention and every release.
Retention spend is **derived, not cached** — the purse column is a cache for a
reason that does not apply here, and a second cache is only a second thing to
drift.

### Retention is from last season's squad only

A franchise retains its **own** players, so every retention path —
`/aretain`, `/aretainforce`, `/retain`, the tap-to-pick buttons and the setup
page — resolves the player inside the squad that franchise had in the league
the auction follows, and nowhere else (`find_retention_player`,
`check_previous_holder` in `services/retention_negotiation.py`). The card is
`ChallengePlayer.source_player_id`, the one actually held, which is why a
cricketer with two editions in the catalogue is never an edition question.
Inside the squad a name matches exactly, then word by word ("gill"), then as a
substring; two hits ask for more and list both. A season following no league
refuses with a pointer to `/aprevious`.

`/aretain Kochi` (or `/aretainforce Kochi`, or a bare `/retain` for an owner)
lists the squad as buttons — 🔒 kept, 🤝 in talks and 🔨 in the auction are
shown without one — and a tap does what the command would have done.

**Which team each franchise was** (`previous_team_links`) is resolved by, in
order: the stored `AuctionFranchise.previous_team_id`; the carried link of a
cloned season; and a name match that ignores case, punctuation and filler words
(FC, XI, Team, Club…) and counts `short_name`, accepted only when unique both
ways. Linking a league pins every match by id (`pin_previous_teams`), so a
later rename on either side changes nothing. A side renamed *between* the
seasons matches nothing: `/aprevious` marks it ❓ with a button per unclaimed
old team, `/aprevteam Kochi | Kochi Tuskers` does it by typing, and the 🔗
Seasons fold has a select per franchise. A team is never linked to two
franchises. The same links feed Right To Match.

### Dynamic retention: the player decides

Classic retention prices a player by the **order** he is kept in, so a 96 costs
what an 83 does. `/aretmode dynamic` (or the switch at the top of the
🔒 Retention fold) prices him by his **rating** and lets him say no. Only one
system runs per season. Switching is refused once anybody is retained, or while
an offer or a negotiation is waiting, because a season kept half under one rule
and half under the other has no single rule to hold a franchise to.

**Slots.** This is an ordered table (`retention_slots_json`). Every row can be
edited, added, removed and reordered, from the website's slot table or with
`/aretslot`:

| Preset | Slot | Rating | Starts at |
|---|---|---|---|
| 3 | 🥇 Elite | 92–96 | ₹23 Cr |
| | 🥈 Premium | 87–91 | ₹18 Cr |
| | 🥉 Core | 83–86 | ₹12 Cr |
| 2 | 🥇 Elite | 92–96 | ₹23 Cr |
| | 🥈 Flexible | any | ₹18 Cr |

- A player fills the first open slot whose range holds his rating. Failing
  that, he fills an open slot entirely below it: a 94 may take Premium once
  Elite is gone, and his price still follows his rating.
- No offer goes under a slot's starting price.
- The retention budget (`retention_max_spend_lakh`, ₹53 Cr when dynamic is
  switched on) caps the total. So 29 + 12 + 12 is fine, and 15 in the Elite
  slot is refused however the rest adds up.
- `max_retentions` follows the number of slots.
- A slot that a signed player or an open negotiation is using keeps its range
  and price. It can still be renamed, but it can't be removed.

**Demand.** Every rating has a public expected range, the **Demand Meter**. The
ranges are interpolated from `demand_curve`, which defaults to 83 → 13–17,
86 → 16–20, 89 → 20–24, 92 → 24–28 and 96 → 28–32 Cr. Each player also has a
hidden **Minimum Acceptable Price**, worked out from:

- the middle of his range,
- × his hidden personality factor: 🦁 Demanding 1.12, ⚖️ Balanced 1.00,
  🤝 Loyal 0.92, 💰 Money-Minded 1.06, ⭐ Superstar 1.15 (93+ only),
- × a loyalty discount for Loyal players: −3% per consecutive season with this
  franchise, up to −12%. Seasons are followed through `previous_season_id` /
  `carried_from_id`, falling back to last season's league,
- × ±4% jitter,
- never below the slot's starting price.

All of it is seeded from `(season, player)`, so walking away and coming back
can't reroll the price.

**Negotiation.** The owner or a co-owner types `/retain <player>` to open talks,
then `/retain <player> | <price>` for each offer. Both also accept an explicit
team: `/retain <team> | <player>` and `/retain <team> | <player> | <price>`.
Only that team's owner or co-owner may act. There is one open negotiation
per franchise and one per player. The player replies in one of three ways:

- **✅ ACCEPT** if the offer is at or above his price. He is signed through the
  ordinary `retain()`.
- **💰 COUNTER** if the offer is within `counter_pct` (90%) of his price. He
  names his ask, and the card's button takes it without spending a chance.
  Money-Minded players never counter.
- **❌ REJECT** otherwise. An offer below `lowball_pct` (75%) of his price also
  raises that price by `lowball_penalty_pct` (5%). A Superstar rejects any
  first offer below the top of his Demand range.

Every counter or rejection spends one of `chances` (3). When the last one is
spent, the card shows **🔴 RETENTION FAILED**: he goes into the pool under
"🔨 Walked out", with `previous_franchise_id` set so Right To Match still
applies. Nobody can approach him again, and the slot stays open.

Walking away before the first offer is free. Walking away after it is final,
because otherwise a franchise could probe his price and come back with a clean
slate. `/aretcancel <player>` and the website's Cancel are an admin's clean undo.

Every signing, including `/aretainforce` and acceptance of a website proposal,
still goes through `retain()`. The count, budget, purse, squad, overseas, role and
reachability rules and the ledger are therefore the same ones classic uses, and
in dynamic mode `retain()` also enforces the slot. The hidden price and
personality appear only on the website's 🤝 Talks table unless
`reveal_personality` is on.

```text
/aretmode dynamic                         switch systems (classic switches back)
/aretslot                                 the slot table
/aretslot add Uncapped | 70-82 | 4 | 🧢    add a slot (| position optional)
/aretslot edit Elite | range 92-99 | price 25
/aretslot remove Core · /aretslot move Core 1 · /aretslot preset 2
/aretrule                                 every negotiation rule
/aretrule budget 53 · chances 3 · counter 90 · lowball 75 5 · jitter 4
/aretrule superstar 93 · loyal 3 12 · reveal on · reset
/aretrule personality demanding 1.12 25 · /aretrule personality money off
/aretdemand 83=13-17 | 89=20-24 | 96=28-32
/retain Virat Kohli                       (owner) open talks
/retain Virat Kohli | 26                  (owner) make an offer
```

---

## Right To Match

The franchise that held a player last season gets one chance to keep him at
whatever the room decides he is worth. **The rule is IPL 2025's, in full** —
not a straight match, but *intent → one final offer → decision*:

> Ashwin is on the block and RCB have bid ₹6 Cr. Rajasthan Royals, who held him
> last season, are asked first: do you want to use an RTM? If they say yes, RCB
> get **one more bid**. If RCB raise to ₹9 Cr, RR may then match at ₹9 Cr — the
> *final* number, not the one that triggered the window.

```text
/artmset on                 RTM on, 30s a window, no premium
/artmset on 45 2            …a 45s window, and ₹2 Cr on top of the final bid
/artmcards Mumbai 3         override one franchise's count
/artm yes | /artm no        the holder answers — both questions, one verb
/artmforce yes|no           an admin answers for them
/artmundo Ashwin            money and card both back, lot on the block
```

…or the **🪪 Right To Match** card on the setup page and the console's stage
buttons. Off by default: `rtm_enabled` is `False` and `rtm_per_team` is 0, so
an auction nobody configured never offers one.

**The card count is automatic.** Each franchise gets
`RTM = max_retentions − retained_count`: the retention spots it did not use
come back as Right To Match cards (`auction_service.rtm_auto_cards`). The
count is re-dealt (`sync_rtm_cards`) whenever a retention is made or released,
the window closes, the rules are saved, or the auction starts; once the
auction is live it stops, so `/artmcards` remains a real override, and a card
already spent is never taken back. A season with retention off
(`max_retentions == 0`) has no spots to count and falls back to the flat
`rtm_per_team`.

### Rating rule

`/aratingrule 83 4` (or the setup page's squad rules) — every squad must end
with at least 4 players rated 83 or lower. Stored as
`auction_seasons.rating_rules_json`; several rules may stand at once and each
is checked on its own. It is enforced like the role minimums, as
**reachability**: a bid, retention, RTM or auto-fill is refused once a squad
would owe a rule more players than it has slots left.

### Three windows on one clock

```text
on_block ──(clock expires, a bid stands, RTM is available)──▶ rtm_offered
    stage = intent      the holder: exercise it at all?
        ├─ no / times out ──────────────────────────▶ sold to the bidder at ₹6 Cr
        └─ yes ─▶ stage = final_offer
                     the top bidder: one raise, or stand
                        └────────────▶ stage = decision
                     the holder: match the final number?
                        ├─ yes ─────────────────────▶ sold to the holder (`rtm`, a card spent)
                        └─ no / times out ──────────▶ sold to the bidder at the final number
```

**Every stage times out to the safe default** — decline, stand, decline — the
one that changes nothing about who was winning. An owner whose phone is in
their pocket cannot wedge an auction; that is the same call `pass_lot` makes
for a lot nobody bid on. `rtm_stage` says which window is open and
`deadline_at` carries whichever it is, so the sweeper reads the two together
or not at all.

**Anti-snipe does not apply.** Sniping is a contest between bidders; an RTM
window is one franchise answering one question, and extending it only lets
somebody stall. The lot's `extensions_used` budget is untouched.

### `rtm_offered` is a status, where `retained` was not

Retention rides on `sold` because every reader of `sold` wanted it. A lot under
RTM is the opposite: it is neither on the block nor sold, and the difference
matters to nearly every reader. So it gets a status — and then **one line does
almost all of the work**:

```python
def current_lot(session, season):
    ... AuctionLot.status.in_(LOT_LIVE)   # (on_block, rtm_offered)
```

Widening `current_lot` makes six functions that already guard on
`status != LOT_ON_BLOCK` refuse during an RTM window *for free*, each with a
message that was already right: `extend_timer`, `validate_bid`, `sell_lot`,
`pass_lot`, `undo_last_bid`, `resolve_expired`. Two more follow without being
told — `open_lot` will not open the next lot over an open window, and
`complete_if_done` will not finish the auction mid-RTM. Of the 33 places that
read `LOT_ON_BLOCK` or `current_lot()`, that left four needing code.

### The one rule that is deliberately suspended

`validate_bid` refuses the franchise that already holds the top bid — bidding
against yourself is not a tactic. A final offer is exactly that, so the guard
lifts, gated on **both** `rtm_stage == 'final_offer'` **and** the bidder being
the standing top bidder. A third franchise is refused for the ordinary reason.
The minimum increment still applies: a raise that is not a raise is not a
final offer.

This is also the one place the deadline stops being the whole story. Advancing
to `decision` writes a *new, later* `deadline_at`, so a final offer arriving a
moment late would still satisfy `deadline_at > now` and land as a raise against
a question already being answered. The claim carries the stage as well:

```python
.filter(AuctionLot.id == lot.id,
        AuctionLot.deadline_at > now,
        *([AuctionLot.rtm_stage == RTM_FINAL_OFFER] if final_offer else []))
```

The buttons carry it too — `au_rtm_{lot_id}_{stage}_{yes|no}` — so a stale
prompt still on somebody's screen cannot answer the *next* question.

### The card, the money and the price

The price is the **final** bid plus `rtm_extra_lakh`, which is 0 by default, so
what ships is the pure IPL rule. A match spends a card, sells the lot with
`acquisition = rtm`, sets `rtm_matched_by_id`, and writes a **`LEDGER_RTM`**
row rather than `LEDGER_PURCHASE` — so the ledger still says how a squad was
assembled, and `/apurse` shows cards left beside the purse.

The card and the debit move in the same statement-pair as the sale: a debit
that cannot go through takes the card back with it. **A holder who can afford
the ₹6 Cr but not the raised ₹9 Cr is told so at the decision prompt**, before
they can tap into a refusal, and the card is not spent — they never got to use
it. `undo_rtm` returns the card as well as the money, which is the whole point
of it being a separate operation: an undone match that quietly ate one leaves a
franchise silently poorer for an admin's slip.

Eligibility is checked once, at the moment the clock expires — a card in hand, a
previous franchise that is not already the top bidder, the purse, the same
reachability rule bidding and retention use, and the squad and overseas caps.
Fail any of it and the lot simply sells. The room hears *why* only when a card
existed and something else blocked it; otherwise it is noise.

---

## The accelerated round

At the end of a long auction a pile of players has gone unsold and the room
wants another go at them. `/aaccel` puts **every** unsold player back into the
queue at once, in the order they were first offered.

```text
/aaccel        who would come back, and what it would cost nobody
/aaccel go     do it
```

…or the console's ⚡ card, whose tick-boxes bring back a chosen few. Same
service call either way, so the two surfaces cannot drift.

**It also happens on its own.** When the queue runs dry with players unsold,
`complete_if_done` re-lists them once as the **⚡ Accelerated** set and the
auction carries on live, rather than finishing. `accelerated_done` makes it
once only — a manual `/aaccel go` counts as the round — and whoever the room
passes on twice is what the auto-fill below hands out. `/aaccelmode off` turns
the automatic round off for an auction (it is carried into a cloned season).

**They come back at the same base price.** A second chance at the same player
is not a discount: dropping the floor would quietly re-price every lot the room
had already judged, and an admin who actually wants that has the lot's own base
price on the setup page.

**A completed auction re-opens `paused`, never live.** The last lot resolving
is what finishes an auction, so "who is left?" is only answerable once it has —
which makes a completed season the normal place to call this from. Coming back
paused means nothing goes on the block until an admin presses Start: a clock
running in a room that has already drifted off sells a player to whoever still
has their phone out.

**One announcement, not forty.** The event log is the announcement queue, so a
row per player would be forty messages for the sweeper to post one at a time
into a room that just wants to get on with it.

A re-listed lot comes back clean — and `extensions_used` is the one that
matters. A standing bid cannot survive (`pass_lot` refuses while one stands),
but a lot bid up into the snipe window *spends* extensions, and if that bid is
then undone and the lot passed, the spend outlives it. Left alone, the second
outing would quietly run to a shorter clock than the first.

---

## Sets

A lot's `set_name` groups the pool — "Marquee", "85-90 OVR", "⚡ Accelerated".
The queue is still plain ascending `lot_no`; choosing which set comes next is a
**renumbering**. `bring_forward` gives the chosen lots the next numbers after
every number the season has used, in their own order, and the rest of the queue
follows them — so no two rows can meet on the `(season_id, lot_no)` unique
index mid-flush, and `next_queued` never has to learn what a set is.

```text
/apool 85-90 | Marquee      every base card rated 85–90, best first, as one set
/apool 70-79                the set is named "70-79 OVR"
/anextset Marquee           that set comes next (the lot on the block finishes first)
/anextset 88-92             every queued player rated 88–92 comes next
/asetorder Marquee, Bowlers the whole queue, set by set; unnamed sets keep their place
```

`list_sets` reads every set's state back — ✅ done, 🔨 live, ⏭ next, ⏳ queued —
for `/asets`, `/ainfo`, the 🗂 Sets card and the lot card, which names the set its
player came from. `/apool` takes base cards only unless told `| all`: two editions
of one cricketer in a pool is a squad with the same man twice.

### Auto-building sets (IPL-style)

```text
/aautosets                    Marquee of 10, then role sets of 10
/aautosets 8 12 75 replace    sets of 8, Marquee of 12, rated 75+, drop the rest of the queue
/aautosets 10 10 all          include special editions
/aautosets 10 10 | Base, Icon build from exactly these card versions
```

…or **⚡ Auto-build sets** on the pool card (Marquee size, players per set, min
rating, pool size, editions or a pick of versions, replace). Picked versions
override the editions switch. Whenever more than base cards are allowed, only
each cricketer's best card (grouped by `parent_player_id`) goes in, so the pool
never holds the same man twice. `services/auction_auto_sets.py` lays the
whole pool out the way the IPL auction runs:

- **Marquee** — the best *N* cards, whatever their role.
- **Role sets** — everyone else split by role, best first, in tiers of the set
  size, rotating `Batsmen 1 → Bowlers 1 → All-rounders 1 → Wicket-keepers 1 →
  Batsmen 2 …` so every role comes round before the second tier opens. Roles are
  read loosely ("All Rounder", "All-rounder", "WK"); anything unrecognised is
  filed with the batsmen rather than dropped.

`plan_auto_sets` writes nothing; `auto_build_sets` hands the plan to
`auction_sets_io.import_sets`, so it follows the import's rules exactly: setup or
paused only, queued players are re-filed, anyone sold, retained or drafted is
left alone (and never takes a Marquee place), `replace` drops queued players the
builder did not pick, and the queue is renumbered in the planned order. Running
it twice with the same numbers gives the same pool.

### The pool, as a file

`/asetsexport [json|csv]` (or **⬇️ Download sets** on the pool card) produces
the whole pool, set by set in running order. JSON has the shape
`{"format": "franchise-auction/sets", "sets": [{"name", "set_no", "players":
[…]}]}`. CSV has one row per player
(`set, set_no, player_id, name, version, rating, category, base_price_lakh,
status`), which is easy to rearrange in a spreadsheet.

To load a file, reply to it with `/asetsimport` (add `replace` to drop queued
players the file leaves out), or use **📥 Upload sets** on the page. It works in
setup or while paused:

- Players are matched by `player_id` when the name agrees, and otherwise by
  exact name and edition. The importer never guesses. Anything it can't match
  is listed back by name.
- Only **queued** players move. A player already sold, retained or drafted stays
  where he is.
- New players are added under the file's set, and players already queued are
  re-filed into it.
- A `base_price_lakh` in the file overrides the price.
- The queue is renumbered in the file's order.

The same file therefore rebuilds a pool in a fresh season, or rearranges this
one.

### Set No

A set's **Set No** is the order it runs in: 1 goes to the block first, then 2.
It is `list_sets`'s 1-based position and **nothing stores it**. The queue's order
already lives in `lot_no`, so a column would be a second copy of the same fact,
free to drift from it — and read back this way two sets can never hold one
number, a reorder renumbers for free, and a set the website never created (the
⚡ Accelerated relist, a 🔁 Released set, `/apool`) is numbered with nothing to
backfill. Anything that wants the number asks `list_sets`; nothing counts sets
for itself.

```text
set_positions(session, season, [(name, no), …])   the numbers typed on a page
move_set(session, season, name, ±1)               one place earlier or later
```

Both refuse before moving anything: a number given twice, or one belonging to a
set that has already run, is named back with the set that holds it. The typed
number is a **rank**, so 1, 5, 9 orders the same as 1, 2, 3 — they are sorted and
the queue renumbered, then `list_sets` reads the real number back. Both resolve a
name **exactly** (`_set_exact`, not `_match_set`): a page echoes back names it
rendered, and a set that finished while it sat open must be refused rather than
matched on a substring to a different set.

`_requeue` numbers above the season's high-water mark so no two rows meet on the
`(season_id, lot_no)` unique index mid-flush — which costs a range per reorder,
and `lot_no` is on screen as the lot's `#`. So when **no lot has left the queue
yet** it compacts back to `1..N` in a second pass. The test is per-lot, not
`season.status`: retention sells lots while the season is still in setup.

Every event is announced to the room (`auction_scheduler.SILENT_KINDS` is empty,
and `start` does not skip what queued up before it), so the reorder calls take
`quiet=`. The **setup page is quiet** — it is where an admin nudges the order half
a dozen times, and those nudges would otherwise save themselves up and land in
the group the moment the auction starts. The **live console is not**: the room is
watching, and the order the remaining sets run in is news.

One wart, left alone deliberately: a set whose lots are *all* sold before the
auction starts (retention, expansion picks) has `queued == 0`, so `order()` files
it with the done sets and it is numbered ahead of the queue — a "Retained" set
reading as Set 1 before a ball is bowled.

### Deleting a set, and emptying the pool

```text
delete_set(session, season, name)    every player in that set who is still waiting
clear_pool(session, season)          every player still waiting, whatever set
```

**Only queued lots go.** A set whose players have been sold, passed on or
withdrawn is a record of what happened, and this is a pool edit, not an undo —
`undo_sale` is what puts a sold player back. So a half-run set loses what is
still waiting, keeps what already happened, and stays in `list_sets` as a
finished set. `clear_pool` follows the same rule, which is why a season still in
setup comes out genuinely empty and one mid-auction comes out with its history
intact and its queue gone.

Both take the pool guard `add_players_to_pool` takes rather than the looser
reordering one: a delete moves `min_base_price_lakh` through
`_restamp_price_floor`, and that number is what the reachability rule holds
still once bidding starts.

Neither is a bare click. The row's own panel asks for the set's name back —
`EMPTY`, for the whole pool — and **the server checks it again**, because a
confirmation that lives only in the browser is one a stale page, a double submit
or a resent POST walks straight past. The typed box is a parallel list read at
the same row index as `set_name`, so three confirm boxes on one form cannot be
mistaken for one another.

### The two surfaces

`templates/_auction_sets_card.html` is one card rendered by **both** the setup
page and the live console, so a fix to either is a fix to both. It is one form
around the whole table — a `<form>` is not valid inside `<table>`/`<tr>`, and a
per-row form nested in an outer one is dropped by the browser, which would make ↑
silently submit "Save order" — and its row buttons name themselves and carry
their row's index as the value, the only way one click can say both *what* and
*which set*. Done and live rows render their number as plain text with no hidden
input, so they cannot be submitted at all. On the console it sits **outside
`#au-panel`**: that fragment is re-fetched every couple of seconds and would wipe
a half-typed Set No.

> That index is counted over the rows that **render a `set_name`**, not over
> `sets`. They are not the same list — a done or live row renders no hidden
> input, and `list_sets` sorts done sets *first* — so `loop.index0` pointed one
> row further down the queue for every set that had already run, and a button
> moved the set below the one it sat in. Harmless enough on ↑; not on 🗑.

On the setup page the card renders **bare**, folded into that page's one
📋 Auction pool card (see [One card for the pool](#one-card-for-the-pool)); on
the console it renders as a card of its own, among the console's own controls.
The route passes `sets_bare`, rather than the template setting it before the
`include`, because whether a `{% raw %}{% set %}{% endraw %}` reaches an
`{% raw %}{% include %}{% endraw %}` has changed between Jinja versions and this
cannot be allowed to depend on that.

`/asets` is paged. A pool is routinely dozens of sets of dozens of players, so
the card never tries to print all of it: every set on the page is a `details`
collapsible (an expandable blockquote in the HTML twin) holding its first few
players, a button per set opens that set in full — itself paged — by **editing**
the message rather than posting another one, and the page buttons walk the sets.
Sets are addressed in callback data by `set_no`, never by name: names carry emoji,
spaces and commas, Telegram caps callback data at 64 bytes, and `list_sets` maps
the number back. A number that no longer exists is refused, because opening
whichever set now holds it is the one failure nobody can notice. `AR.edit` takes
`html_text` for this card — without it a chat where rich text is off gets no edit
at all, which is a button that does nothing.

---

## What the room sees

* **Every player is a new message** — his card, captioned with the lot, the
  set, the base price and the bid to type — and a **fresh board**, which is the
  message that gets **pinned**. `AuctionSeason.board_lot_id` is how the sweeper
  tells a board whose lot has moved on; it is replaced, not edited.
* Inside a lot the board is **edited** as before, and now carries the
  quick-bid buttons itself.
* **Bids are announced** TeleAuction-style: every bid inside one sweep is one
  "💥 New Bid" message — `💥 Mumbai bids ₹2.2 Cr · Kohli` / `⬆️ Outbids Chennai
  (₹2 Cr)` (or `🎯 Opening bid!`) / `⏳ 18s left · next /bid 2.4` — and a burst
  keeps the trail (`💥 Mumbai ₹2.2 Cr → Chennai ₹2.4 Cr leads · Kohli`).
  Consecutive bid lines are at least `BID_MESSAGE_GAP` (4s) apart — a bid that
  lands inside the gap waits for the next tick instead of being dropped, and
  never holds up anything queued behind it.
* **The buttons are always at the bottom of the chat.** The newest bid line,
  the lot card and the countdown header each carry the quick-bid keyboard, and
  when a newer one is sent the previous message's buttons are taken off
  (`auction_scheduler.hand_buttons` / `strip_buttons`), so the room is never
  offered a column of stale prices. Any sale, pause or Right To Match strips
  them too; the next bid line brings them back at the right price. The pinned
  board keeps its own set.
* **The keyboard** is `🎯 Open ₹X` / `💰 Bid ₹X` and `➕ Bid ₹X+step` (the step
  from the bid ladder), plus a row of **💼 My Purse** and **📊 Status** —
  private popups (`au_me_`), so any number of owners can check their purse,
  max bid, squad, overseas count and RTM cards mid-lot without adding a single
  message. In a Right To Match final offer the top bidder gets a
  `⬆️ Final raise ₹X` button.
* SOLD, UNSOLD and RETAINED are announced in richer HTML — the SOLD card
  quotes the player (flag, rating, role, country), the price and how many
  times base it went for, the buyer and the bid count, then the buyer's purse
  left, max bid, players n/max and total spent; everything else still reads its stored
  `headline`.

## Focus mode: one room, one feature

While an auction bound to a group is **live or paused**, that group answers
**auction commands and nothing else**. A `/claim`, a `/vsbot`, somebody's
`/pxi` — each is refused with one line naming where it still works, which is a
DM with the bot:

> 🔨 **Season 2** is on the block.
> Only auction commands work in this group while it runs — `/bid`, `/ainfo`,
> `/aboard`, `/apurse` and the rest of the a-commands.
> *Everything else still works in a DM with me.*

The reason is the board. An auction group is the loudest chat the bot has — a
thirty-second clock, a pinned message edited every tick, forty bids inside one
lot — and anything else typed into it lands on top of that at exactly the
moment the room needs to read it. A bid that scrolls past unseen is how a price
gets disputed, which is the same reason `AuctionSeason.chat_id` exists at all.

Four limits, because a gate that swallows more than it was asked to is worse
than no gate:

* **Per group, never per person.** The lock is bound to the auction's own chat.
  A franchise owner's DMs, and every other group the bot is in, carry on exactly
  as before — nobody loses the bot because an auction is running somewhere they
  are not.
* **Commands and buttons only.** Plain chatter is never touched. A room that
  cannot talk during its own auction is not a room, and the shouting is half of
  what an auction is.
* **Only while it runs.** `setup` is exempt, the same call `STATUS_ACTIVE`
  makes elsewhere: retention, the expansion picks and the pool all happen before
  a lot ever opens, and an auction can sit in setup for weeks.
* **Admins are never locked out.** Bot admins and auction admins run the room,
  and the thing they need in the middle of a disputed lot is as likely to be
  `/grant` as `/aundobid`.

A non-auction **button** tapped in a locked group is refused the same way, with
an alert rather than a message. Every auction callback shares the `au_` prefix,
so one entry in `AUCTION_CALLBACK_PREFIXES` covers the board, `/ainfo`, the sets
pages, the RTM answers and the retention offers — and covers a prefix added
later for free.

`AuctionSeason.focus_mode` is the switch, **on** by default, flipped with
`/afocus on|off` in the group or the checkbox in ⚙️ Settings on the setup page.
Bare `/afocus` reads it back, the way bare `/atimer` does: an admin working out
whether the lock is why somebody's `/claim` was refused should not have to
change it to find out. It is an integer, not a boolean, for the reason
`database._migrate_add_columns` gives — a non-nullable boolean added to a table
with rows reads back NULL-as-falsy — and NULL is read as ON, so an auction
already running when this shipped picks the lock up rather than losing it.
`/arules` prints the rule to the room while it is on, and only while it is on.
It is in `SEASON_RULE_FIELDS`, so a room that turned it off keeps it off next
season: that was a decision about the room, not about the season.

### Where it sits, and what it costs

`services/auction_focus.py` holds the rules and `bot.py` registers one more
middleware, `_auction_focus_check`, at **group=-5** — after maintenance, the ban
guard and the Rookie gate, so "the bot is down", "you are banned" and "you need
a membership" all still win over it. It is the narrowest of the five and the
only one that answers for one chat rather than for the whole bot.

Two answers are given before the gate looks anything up, and they are what keep
it free: a **private chat** is never locked, and a **non-command message** is
never blocked. So the database is consulted only for a command or a button
press, in a group — and that lookup ("is this chat locked, and what is the
auction called?") is cached per chat for ten seconds. `auction_service` drops
the entry the moment an auction is started, paused, cancelled, completed,
rebound or unlocked, so `/astart` and `/afocus off` land in the room at once
instead of at the end of a window. The auction-admin bypass is a query too, and
it is asked **only about an update the gate is otherwise about to refuse** —
never on a `/bid`.

Both the lookup and the bypass run in one worker thread, the way `_ban_check`
does its own, so a slow round trip can't stall the update queue. And the whole
gate is wrapped: anything but `ApplicationHandlerStop` is logged and swallowed,
because a broken gate must never cost a group its commands. `locked_season_for_chat`
**fails open** for the same reason — the state the group was in before this
existed.

## Four rules the room meets at the bid

### The opening purse is the field's, not the next franchise's

`opening_purse_lakh` used to be read once, by `create_franchise`, and never
again: editing it on the setup page moved a number only the *next* franchise
would ever see. An admin who built a twelve-side field at ₹100 Cr and then
decided on ₹120 Cr had twelve purses to re-type by hand — and nothing said so
until somebody was refused mid-lot.

`set_opening_purse` carries the field with it. Each franchise is brought to
**exactly** the new purse: its total is set, its remaining moves by the same
delta, and the move is written as a `correction` ledger row — which is what
keeps `SUM(ledger) == purse_remaining_lakh` true and leaves the reason on the
record. **Spending is untouched**: a side that has bought ₹30 Cr of players out
of ₹100 Cr lands on ₹90 Cr of a ₹120 Cr purse, not on ₹120 Cr.

Saving the **same** number again does nothing at all, and that is what protects
a franchise deliberately given a purse of its own on its row: the field follows
this number when this number *moves*, not every time somebody saves the
anti-snipe values on the same page.

A cut that would overdraw somebody is refused **by name**, before anything is
written — "₹40 Cr, but Mumbai has already spent ₹55 Cr" is a decision for the
admin (sell somebody, or pick another number), and a silent clamp to zero would
leave one franchise on a different purse from the rest with nothing saying so.
A half-applied purse change is the one outcome worse than a refused one, so
every franchise is checked before any is moved.

### Direct bids, or the ladder only

`/adirect off` (or the ⚙️ Settings checkbox) refuses a **typed** amount:

```text
/bid 12   → 🪜 Direct bids are off in this auction — every raise is one step.
             Send /bid on its own (or tap the board) to bid ₹2.4 Cr.
```

Bare `/bid`, the board's quick-bid buttons and an admin's console bid all keep
working, so the room can still bid — one step at a time. The refusal names the
number the bid *would* have been, because on a thirty-second clock a refusal
that only says no costs somebody the lot. `direct_bids` is ON by default and is
carried into a cloned season; `/arules` says so in the increments section, and
only when it is off.

Why a switch rather than a rule: a jump bid is half of what an auction is, and
a ladder-only room is the other half. Neither is wrong, and the room that has
to live with it is the one that should choose.

### One pair of hands per franchise per lot

Two co-owners bidding the same player is not two tactics — it is one franchise
racing itself up its own price, and the loser of that race is always the
franchise. So **the first person from a franchise to bid on a lot holds it**:
another owner or co-owner of the same side is refused, by the holder's name,
until the next lot.

The claim is read off `auction_bids` rather than stored on a column, which
gives two properties for free: it **resets by itself** when the next lot opens,
and `/aundobid` — which voids a bid rather than deleting it — releases the claim
when the last of that franchise's bids on the lot goes. An admin's console bid
is exempt: it is the admin acting *for* the franchise, and the room is told it
was an admin's.

### Every card belongs to whoever asked for it

Two kinds of message carry buttons in an auction group, and they are not the
same kind of thing:

* **The pinned board** is the room's. Its quick-bid and RTM buttons stay
  shared — a board only one person may press is not an auction — and each press
  is authorised against the franchise the presser actually owns, with the exact
  price baked into the callback data. It has **no** ❌ Close: a board any passer
  by could delete is a board the auction loses mid-lot.
* **A command's reply** is one person's. `/ainfo`'s menu and the 🗂 Sets card
  are now owner-locked (`OWNER_RULES` in `services/button_access.py`, so the id
  rides in the callback data and survives a restart — mid-auction is exactly
  when a restart happens), and **every** card a command posts carries a
  ❌ Close button that only its owner can press.

**Admin answers are cards too.** `⏱ A lot now runs for 45s` is one more message
on top of the board once it has been read, and the admin who typed the command
is the one who should be able to take it away. So the Close rides on those as
well — every command through `_with_auction` (which is all thirty-odd of them),
`/anew`, `/abind`, `/acall`, the `/adminhelp` card and the auction-admin
commands.

Two things deliberately do **not** get one. A **refusal** ("⛔ Only auction
admins…") is a one-line correction, not a card, and a button under every error
in a busy room is the clutter this feature exists to reduce. A **retention
offer** already carries the two answers that resolve it, and `/aretcancel`
withdraws it: a Close there would delete the message while the offer stayed
open in the database, which is a worse state than the card being in the way.

Close is attached in two places — `handlers.auction._view` for every read-only
view, and `_reply_card` for every answer a command writes itself — so neither a
view nor an admin command added later can quietly ship with no way out. It
deletes the message, and falls back to editing the card down to one line where
Telegram refuses a delete (older than 48 hours, or a group whose permissions
forbid it), because a button that looks dead is worse than a card that stays.

## Removing a franchise

`/aremoveteam Delhi` previews; `/aremoveteam Delhi | confirm` (or the setup
page's Remove button, whatever the squad) does it:

* every player the side holds — bought, retained, matched, picked — goes back
  into the pool at the tail, as the set **🔁 Released – Delhi**, with no Right
  To Match attached (the side that held him is gone);
* its **whole opening purse** is shared equally among the franchises left, the
  odd lakh one each to the first few by sort order, as a `correction` row on
  each ledger — so every purse still equals its ledger;
* its bids, ledger, open retention offers and the franchise row are deleted
  **explicitly**, because SQLite only honours `ON DELETE CASCADE` with a pragma
  this project does not set.

The bids from the round that sold those players are **voided** and their bid
counts reset, so an undo in the new round cannot fall back to an old-round bid.
If the auction had already finished, releasing players re-opens it **paused**,
as `relist_all` does — left completed, they could never be sold, and a publish
would quietly leave them out of the league.

Refused while it holds the standing bid (undo it first, so the room sees who
dropped out), while a Right To Match is being asked of it, once published, and
for the last franchise standing.

On the website it is **not a bare click**. The panel says exactly what happens
to the players and to the purse, and asks for the franchise's name typed back —
checked on the server, not only in the browser, for the reason deleting a whole
auction already was: a confirmation that lives only in a `confirm()` is one a
resent POST or a stale page walks straight past, and this one hands a squad back
to the pool and redistributes a purse.

---

## The field, as a file

A franchise field is the one part of an auction that is typed by hand, is the
same across seasons and leagues, and is worth having somewhere other than in
this database. Twelve sides with owners, co-owners, cities and purses is twenty
minutes of form-filling to reproduce, and every minute of it is a chance to
mistype a Telegram id.

```text
GET  /auctions/<id>/franchises.json      the field, as an attachment
POST action=franchise_import             a file, or JSON pasted into the box
```

```json
{
  "format": "franchise-auction/franchises",
  "version": 1,
  "season": "Season 2",
  "franchises": [
    {"name": "Mumbai", "short_name": "MI", "city": "Mumbai",
     "owner_name": "Aarav", "owner_tg_id": 111, "co_owner_tg_ids": [222],
     "purse_total_lakh": 10000, "rtm_cards_total": 2,
     "draft_picks_total": 0, "sort_order": 1,
     "squad": [{"name": "…", "rating": 97, "role": "Batsman",
                "price_lakh": 1225, "acquisition": "auction"}]}
  ]
}
```

**What is exported is what an admin typed, never what the auction did.** The
purse *remaining*, the squad size, the retained count, the RTM cards used and
every lot are results — importing them would write a franchise whose caches
disagree with its own ledger, which is precisely the drift `reconcile_purses`
exists to catch. `purse_total_lakh` is in, because it is a rule;
`purse_remaining_lakh` is out, because it is a score. The file carries each
squad under `"squad"` so it reads as a record of a season, and
`import_franchises` ignores that key entirely.

**Matched by name, case aside**, which is what makes the same file safe to
upload twice: the second upload edits the field the first one created rather
than refusing it or doubling it. Only keys the file actually carries are
written, so a hand-trimmed file listing names and purses alone does not blank
out the cities and owners already recorded.

**A changed `purse_total_lakh` on an existing franchise goes through
`correct_purse`**, as a real `correction` row for the difference, rather than
being written over the column. Changing a total after the franchise has spent
anything would leave the total and the ledger describing different auctions; a
franchise that has spent nothing therefore ends where a fresh one would, and one
mid-auction gets an audited adjustment instead of a silent one.

`replace=True` (the page's *Remove franchises the file leaves out*) takes the
missing sides the way `/aremoveteam` does — players back into the pool, purse
shared among the rest. It is **off by default**: an import is far more often
"here is the field" than "and nobody else", and a flag that deletes is a flag
that has to be asked for.

A file with no `franchises` list, an empty one, an entry with no name, or the
same name twice is refused **by name** before anything is written. A bare JSON
list is accepted as readily as the whole file — refusing it would only teach an
admin to edit the file before uploading it.

---

## The setup page, folded

Every rule-set on the setup page is a `<details class="au-fold">`, closed, with
its live numbers in the summary. Native `<details>` rather than a tab strip or a
JavaScript accordion, because native survives a form POST landing back on an
anchor, works with the browser's own find-in-page, and opens with no script at
all — which matters on a page whose entire job is forms.

The page's script adds the two things native folds do not do:

* **Open the fold an anchor points into.** Every form here redirects back to a
  fragment, and a browser scrolling to an element inside a closed `<details>`
  scrolls to nothing — the save would read as having done nothing at all. It
  walks *every* ancestor `<details>`, because a franchise's own fold sits inside
  the Franchises fold and opening one without the other shows nothing.
* **Remember what was open**, per auction, in `sessionStorage`. Every save is a
  POST-redirect-GET, so without it an admin editing retention rules is dropped
  back at a page where retention is shut again, three saves in a row. Every read
  and write is guarded: a private window or blocked site data must cost nothing
  worse than the folds being closed.

One `⤢ Expand all` button does both directions — expand while anything is shut,
collapse once everything is open — rather than two buttons, one of which is
wrong half the time.

## Short squads at the end

When the queue is done for good — and only once an accelerated round has run,
automatic or `/aaccel go`, so with `/aaccelmode off` and no manual round the
admin's choice to leave players unsold stands — `autofill_short_squads` runs
just before the auction is marked complete: round-robin, the smallest squad first, each
franchise under `min_squad_size` takes the best-rated unsold player that fits —
the squad cap, the overseas cap, owed roles first when role minimums are set,
and never a second card of a cricketer it already has (a published league keys
its players by name, so two Kohlis on one squad would collapse into one row).
It is **free**: `acquisition = autofill`, `sold_price_lakh = 0`, and a
zero-amount `autofill` ledger row records the signing without moving the purse.
One `autofill` event lists who went where. `undo_sale` refuses an auto-filled
player — there was no sale.

## Auction admins

A bot admin appoints them — `/aadminadd` with a Telegram id, an `@username`
the bot knows, or as a reply — into `auction_admins`. `is_auction_admin` is
`is_admin` **or** a row there, and the auction handlers' `_require_admin` is
the only gate that reads it: an auction admin runs every auction admin command
and nothing else in the bot, because every other admin check still reads
`services.admin_ids.is_admin`. They cannot appoint each other, and the website
console stays behind the web login. `/adminhelp` shows each of them the card;
only bot admins see the appointing section.

`/acall [message]` tags every owner and co-owner, grouped by franchise, as
HTML mentions (the form Telegram notifies from), split under the 4096-character
limit.

---

## The next season

A finished season **is** the saved configuration — so there is no template
table, just `/aclone`:

```text
/aclone Season 3     every rule, every franchise, every owner
```

…or **🌱 Next season** on the setup page, which lands you on the new auction
rather than the one you just left.

What carries: the whole clock, the purse, both price ladders, the squad and
overseas caps, every retention rule, every RTM rule — and the field, with its
owners and co-owners, which is the tedious part. Purses go back to the opening
purse (with their opening ledger row, so `ledger_total == purse_remaining_lakh`
from the first moment), squads and cards start again.

**The one thing it wires up by itself** is `previous_league_id`, pointed at the
league the source published. That is the most forgettable step in setting a
season up and it does not fail loudly when missed — retention and Right To
Match simply find nobody. An unpublished source has nothing to point at, and
both surfaces say so rather than leaving it quiet.

`SEASON_RULE_FIELDS` names the rules explicitly rather than copying every
column, because the interesting question is which columns are *not* there —
status, the bound chat, the published league and the board cursors are state
from a **run**, and a clone is not a run. A test checks that list against the
model, so a rule column added later fails rather than being silently left on
its default.

**What is not carried**, and why:

* **The pool.** §14's flow is RETAIN, then BUILD POOL. By the end of a season
  its players are on squads and the catalogue has moved on, so the next season
  builds fresh — and the pool builder already skips retained players.
* **The group.** A *running* auction keeps its chat: its pinned board is in
  there and the room is bidding into it. A **finished** one hands it over on
  the next `/abind`, releasing its own binding as it goes, because
  `season_for_chat` resolves one chat to one auction and two would make every
  command in the group ambiguous. (That used to be refused outright, with a
  message reading "cancel or finish it first" when finishing it was exactly
  what had happened — so the group was blocked forever.)

### Renaming a franchise between seasons

`previous_squad_map` matched last season's **team name** to this season's
**franchise name**, and its own docstring called that "the only link there is".
It was: rebrand a side between seasons and every Right To Match and every
retention candidate vanished, with no error — just an empty map.

A cloned franchise carries `carried_from_id`, which is a real link. The lookup
now resolves last season's team name to last season's *franchise* (safe, because
`publish_to_league` names teams after franchises in that same season) and then
hops to this season's through the stored id. The name match stays as the
fallback, because a season linked to a league by hand has nothing else.

---

## Expansion teams

A side joining a league that already exists has no previous squad, so it
retains nobody — and would walk into the auction with an empty list while
everyone else arrives holding three players. The IPL solved this in 2022:
Gujarat and Lucknow each took three players out of the pool **nobody had
retained**, before the mega auction opened.

### Getting there from a finished tournament

`clone_season` needs a previous *auction*. What actually finishes is a
**tournament**, and the league it played on may never have come from an
auction at all. So a completed Challenge League tournament's admin page offers
**🏆 Next season**, which calls `season_from_league`: a franchise per team, and
`previous_league_id` wired to that league — the step that decides who holds a
Right To Match on whom, and the one easiest to forget by hand.

Only a **Challenge League** tournament, and only a **completed** one. A Lets
Play tournament's teams are Telegram users playing their own rosters, so there
is no league of squads to auction. A second press links to the season that
already follows that league rather than quietly building a rival field.

The new franchises arrive **ownerless** — a `ChallengeTeam` has no owner to
carry. That is not a hole: `start()` already refuses an ownerless franchise by
name, so it cannot be missed quietly.

### The picks

```text
/apickset 3                       three picks to every new side
/apickset Lucknow | 2             one side's own number
/apick Gujarat | Hardik Pandya    at the ladder price
/apick Gujarat | Hardik | 15      at yours
/apicks                           the order, whose turn, what is taken
/apickskip                        pass — the turn is spent either way
/apickundo Hardik Pandya          money and pick both back
```

…or the **🆕 Expansion picks** card on the setup page, which shares the
retention search box — one resolver, so a pick and a retention can never
disagree about which card they mean.

**Who is new is derived, not ticked.** A side is an expansion side exactly
when the league this season follows records nobody as theirs — the same
question `previous_squad_map` already answers for retention and RTM. One source
of truth beats a checkbox somebody has to remember, and a first season (where
every side is new) correctly gets none.

**The order snakes** — 1, 2, 2, 1, 1, 2 — so no seat takes the best player
available every round. It is derived from `draft_picks_used` and `sort_order`,
not stored in a cursor: a cursor is one more thing to fall out of step with the
picks it describes. A skip spends the turn, which is the point — a side that
does not want its pick must not be able to stall the order by never taking it.

**Retention closes first.** A pick comes out of the players nobody kept, so a
season that allows retentions refuses picks until retention is locked, naming
`/aretlock on`. One switch, not a second window with its own deadline.

### A pick is a retention with a different eligibility rule

That is the whole design. Both acquire a player before the auction, at a price,
out of the purse. They differ in three places:

| | retention | expansion pick |
|---|---|---|
| who is eligible | anyone (yours is *warned*, not required) | anyone **not already signed** this season |
| counts against | `retained_count` / `max_retentions` | `draft_picks_used` / `draft_picks_total` |
| called | `ACQ_RETAINED`, `LEDGER_RETENTION` | `ACQ_DRAFTED`, `LEDGER_DRAFT` |

Everything else — the squad cap, the lot claim, the overseas cap, the purse,
the reachability rule, the conditional debit, the ledger row and the
announcement — is identical, and lives once in `_sign_before_auction`. `retain`
is a thin caller over it with its signature unchanged.

One reader had to be told about the new kind, and it is the one that bit this
feature before: **`pool_counts`** keeps picks out of the auction figures and
counts them apart from retentions. Nobody bid and no clock ran, so folding them
in would have the board announce lots resolved before the first one opened —
exactly the bug retention shipped in phase 2a. A pick also does **not** rewrite
`previous_franchise_id`: a retention records the holder because it *is* one,
but a pick takes somebody nobody kept, so the real record survives.

### The pool builder stamps who held whom

`link_previous_season` can only stamp lots that already exist, and the natural
order — the one `/aclone` and both pages tell an admin to work in — is to
follow a league first and build the pool after. Every lot came out unstamped
and Right To Match found nobody, in silence. `add_players_to_pool` now stamps
as it creates, so the order cannot matter.

### Mini and mega auctions (🏟 League Seasons)

The website's **🏟 League Seasons** section ([`docs/league-seasons.md`](league-seasons.md))
starts the next season of a competition as an IPL **mega** or **mini** auction.
Neither is a mode of its own — each is `clone_season` (or `season_from_league`,
with owners filled in from last season's tournament) plus a preset of the rule
columns above:

* **🔨 Mega** — `max_retentions` = the keep count (default 6), classic
  retention, RTM on (the cards are the spots a franchise did not use), every
  purse reset with `set_opening_purse`.
* **🔁 Mini** — `max_retentions` = the squad size, no spend / rating / category
  caps, RTM off, purse = the cap; then `carry_previous_squads` keeps every
  franchise's last-season squad at **what each player cost** (the
  `auction_price_lakh` `publish_to_league` stamps, or the base-price ladder for a
  hand-made league or a free auto-fill), dearest first, each `retain` in a
  savepoint, quiet per player with one `squads_carried` line per franchise.
  Anything a cap refuses goes into the pool under 🔁 Released.

**Owners release their own.** `/arelease` (the same command as `/aunretain`) is
now owner-aware: an owner or co-owner releases one of their own kept players —
by name, or bare for buttons that ask before they act — while the retention
window is open, in the group or in a DM (`release_by_owner`, which checks the
deadline `unretain` does not). During an auction, an admin first uses `/apause`,
the owner/co-owner uses `/arelease Player Name` (or opens the picker with
`/arelease`), then the admin resumes with `/astart`. An auction admin can also
use `/aunretain Player Name` while paused. Arena shows **Release & refund** on
the owner's retained players in Squads during a pause. The player returns to
the pool and the original contract is refunded, with an event and ledger entry.
RTM allocations and used cards remain unchanged. Active RTM decisions must
finish first, a release cannot invalidate the team's standing winning bid,
and completed/published auctions cannot use this release path. Preseason
finalization/deadline rules still apply before the auction first opens.

---

## How the website talks to the group

**The Flask admin panel never touches Telegram.** It runs in a thread of the
bot's process, and reaching across that boundary is the bug this design exists
to avoid.

Instead every mutating call — from a command or from a web form — writes its
rows plus exactly one **`AuctionEvent`**, and commits. The bot's sweeper drains
everything past `AuctionSeason.announced_event_id` and says it out loud, in id
order. Nothing but the database crosses over, the room's message order is the
id order of one table whichever surface produced it, and "Mark Sold" in the
browser and `/asold` in the group are literally the same function call.

Shared Telegram auction administration, views and trade transactions run in
bounded database workers. Sessions open and close within one worker; Telegram
replies happen afterwards on the bot loop. Heavy commands such as `/arecall`,
queue changes, pool imports and `/afinish go` therefore leave other updates
responsive. Saturated workers refuse new management work promptly instead of
queuing unlimited writes; bids use their separate executor. Recall claims the
sale before its refund, voids bids in bulk, and skips queue renumbering when
the recalled player is already first.

The event log had to exist anyway — the proposal asks for a permanent one — so
this costs nothing.

---

## The clock

`services/auction_scheduler.py` sweeps every **two** seconds, not the draft's
fifteen. A pick clock runs for fifteen minutes, so landing fifteen seconds late
costs nothing; a lot runs for thirty seconds, and at the draft's interval an
auction would sell up to half a lot-length late and refuse bids by a rule the
room cannot see. The cost is one indexed statement that returns nothing at all
while no auction is live.

**The deadline is authoritative; the sweeper only announces.** `place_bid`
carries `deadline_at > now` inside its own conditional `UPDATE`, so a bid
arriving after the true deadline is refused *by the command*, before the job has
run. The sweeper never decides whether a bid was in time — only when the room is
told. One consequence falls out for free: a process that was down for ten
minutes resolves correctly on its first tick back, because every bid in the
table is still valid and the lot simply sells to the standing top bid.

**The clock lives on the lot, not the season** — `AuctionLot.deadline_at`,
`.going_stage`, `.extensions_used`. That is what lets the anti-snipe extension
be applied *in the same statement as the bid that earned it*. Applied
separately, two bidders on the same tick both read the deadline, both decide
they are inside the window, and the clock goes out twice for one bid.

### What reaches Telegram, and when

**No per-second countdown, and no reply to a successful bid.** The bidder's
own acknowledgement is still a **reaction on their message**, and a *refused*
bid always answers, saying what would have worked instead.

* **New messages** go out for discrete events — a lot opening (the player's
  card, then a fresh pinned board), a sale, a pass, a pause — and **one short
  line per burst of bids**, at most one every `BID_MESSAGE_GAP` seconds (see
  *What the room sees*). Roughly five messages a lot.
* **Everything else is an edit of the lot's pinned board.** `/bid` does not
  edit it; the sweeper notices `lot.bid_count != season.board_rendered_bid_count`
  and performs **at most one edit per two-second tick**, so ten bids inside one
  tick cost one edit.

Every edit goes through a hardened helper modelled on
`services.match_broadcast.reveal_toss_result`: `RetryAfter` is honoured, and a
`BadRequest` reading "not modified" is treated as **success** — two bids in one
tick can render byte-identical text. It is caught before the `NetworkError`
clause, because PTB's `BadRequest` subclasses it. A failed edit never rolls
anything back; the bid is already committed.

---

## Two people typing at once

Two co-owners bidding on the same tick, and an admin pressing **Mark Sold**
while a bid lands, are the same problem: two writers, two sessions, two threads,
sharing nothing but the database. The draft's answer is a conditional `UPDATE`
so exactly one of two simultaneous `/pick`s wins. The auction's is the same
device, three times over.

**The bid claim** carries every precondition in its own `WHERE` — the lot is
still on the block, the deadline has not passed, the amount beats the standing
bid, and the bidder is not already top — and applies the anti-snipe extension in
the same statement with a `CASE`. One row changed means this bid won; zero means
something moved underneath it, and only then is the row re-read, to say *which*
thing moved. The `AuctionBid` row is inserted after the claim succeeds, so a bid
that did not take leaves no trace and `MAX(id)` for a lot is always the standing
bid — which is what "undo the last bid" restores from.

**The sale** reads `current_bidder_id` and `current_bid_lakh` *inside* the same
`UPDATE` that closes the lot, so both orderings are correct with no lost update:
bid-then-sell sells at the higher price, sell-then-bid refuses the bid by
`status = 'on_block'`.

**The debit** is `WHERE purse_remaining_lakh >= :price AND squad_size < :max`.
Zero rows means a purse moved under a validation from a few milliseconds ago,
and the whole transaction rolls back *including the sale* — the lot is still on
the block. It cannot half-happen.

All three are single statements, so they behave identically on SQLite (dev) and
Postgres (prod). There is no `SELECT … FOR UPDATE`, which SQLite does not have.

> **A dev-only caveat.** `database.py` sets no busy timeout for SQLite, so under
> Flask-thread/PTB-loop write contention a dev database can raise
> `database is locked`. Production is Postgres, where the row lock serialises
> correctly.

---

## The purse: a ledger, and a cache that answers to it

The proposal asks for a transaction-based purse ledger, and `auction_ledger` is
it: every `opening`, `purchase`, `refund` and `correction` is a signed row
carrying the balance at the moment it was written. The opening purse is itself a
row, which is what makes

```text
SUM(auction_ledger.amount_lakh) == auction_franchises.purse_remaining_lakh
```

true from the very first moment rather than only after the first sale. The test
suites assert it **after every single mutation**, not once at the end — a cache
that is only right at the end is a cache that was wrong in the middle of
somebody's auction.

**Why there is a cached column at all**, given the ledger is the truth: not for
speed. A season has ten franchises and a few hundred rows; `SUM()` costs
nothing. It is for **atomicity** — you cannot write a safe conditional `UPDATE`
against an aggregate on both backends, and the read-then-write alternative has a
window in it, which is precisely where the website's "Mark Sold" lives. So the
column is written only ever in the same transaction as its ledger row, and
`reconcile_purses` re-sums and reports any drift. Repairing writes a
`correction` row rather than overwriting either side: the cache is what the
auction actually charged people and the ledger is the record of why, and
silently rewriting either destroys the evidence of whichever went wrong. The
setup page shows the drift and the button, and
`migrate_auction_purse_reconcile.py` runs the same function from the shell.

**A bid is deliberately not a ledger row.** Nothing moves when you bid — you are
outbid twenty seconds later and nothing happened. The purse is debited exactly
once, when a lot sells. A ledger that recorded bids would need a matching
reversal for almost every row and would turn "undo the last bid" into a money
operation. The losing bids are kept in `auction_bids`, which is the stronger
audit anyway: it is the only place the *price's* history lives.

---

## What refuses a bid, and why it says so

In order, each with its own message naming the number that would have worked:

1. the auction is live (a paused auction says so), a lot is on the block, and
   the clock has not run out;
2. the bidder is not already the top bidder;
3. the amount clears the base price, or the standing bid plus the increment;
4. the squad cap;
5. the purse;
6. **reachability**;
7. the overseas cap;
8. the **role rule**, both ends of it.

### Role minimums and maximums

`role_minimums_json` and `role_maximums_json` are two sparse maps of role → a
count, edited together on **🧩 Squad rules** and saved by one call,
`set_role_rules`, because they constrain each other. Both are empty until an
admin sets them, and then `check_role_rules` is the only place a bid meets
either.

```text
role_minimums(season)   {"Wicket Keeper": 1, "Bowler": 4}
role_maximums(season)   {"Bowler": 8}
role_rule_line(season)  "Bowler 4-8, Wicket Keeper 1+"
role_shortfall(…)       ({"Wicket Keeper": 1}, {})   what a squad owes, and overruns
```

**The two ends are enforced differently, and they have to be.** A *maximum* is a
fact about the squad in front of you — an eighth bowler in a seven-bowler squad
is over the line the moment it is bought — so the bid is refused on a plain
count. A *minimum* is a promise about a squad that does not exist yet, so it is
enforced as **reachability**, the same shape as the draft's rule: refused while
there is still a slot to fix the problem with, never afterwards. A minimum
enforced as a plain count would only ever fire on a finished squad, which is a
complaint nobody can act on.

**The maps are sparse, and that is the whole design.** A role missing from
`role_maximums` has no ceiling; a role mapped to `0` has a ceiling of
none-at-all, which is a real rule a pool may want ("no specialist keepers
here"). A dense map — one entry per role, blank meaning "no rule" — cannot hold
both answers, so the form reads a blank box as *no key at all* and a typed `0`
as a key. The refusal at `0` gets its own sentence, because "already has 0,
which is the limit of 0" reads as a bug rather than as a rule.

**A ceiling is checked at every way into a squad, not only at a bid.** A
franchise that could *retain* its way past one would take an illegal squad into
an auction that then refuses every bid which might fix it, so
`_sign_before_auction` calls `check_role_ceiling` — the ceiling alone, since
before the auction opens every slot is empty and a minimum is trivially
reachable. `autofill_short_squads` honours it too: a free player is still a
player, and handing a squad its ninth bowler under an eight-bowler cap would
build a squad the auction itself would have refused to sell.

`set_role_rules` refuses two configurations outright, at the one moment an admin
can still fix them: a minimum above its own maximum, and minimums adding up past
`max_squad_size`. It also refuses maximums that, with **every** role capped, add
up to less than `min_squad_size` — only then, because one uncapped role can
always take up the slack. All three describe a squad nobody could ever legally
finish; surfacing them as a bid refusal in the middle of a live lot would be too
late for anybody.

`/arules` prints both ends to the room, as it already printed the minimums.

### Reachability, in money

The draft refuses a pick "while there is still a slot left to fix the problem
with, never afterwards". The money version:

```text
slots_after = max(0, min_squad - (squad_size + 1))
reserve     = slots_after * min_base_price_lakh
max_bid     = purse_remaining - reserve
```

Two properties are load-bearing.

**Once the minimum is met the rule stops applying**, and a franchise may spend
its last rupee. That is the auction's endgame, and blocking it with a rule about
slots that no longer exist would be a bug rather than a safeguard.

**`min_base_price_lakh` is the pool's cheapest base price, stamped when the pool
is built** — not "the cheapest lot still available". The tighter version is
marginally more correct and much worse to play against: the ceiling would move
every time some *other* franchise bought a cheap player, for reasons invisible
to the person steering by it.

`max_bid_now()` is printed on the board, in `/apurse`, on the console and beside
every franchise on the setup page, for the reason `/dsquad` prints every squad
rule whether or not it is being broken: *a rule you only see once you have
broken it is one you cannot plan around.*

---

## Undo, and what it refuses to reach through

| | |
| --- | --- |
| **Undo the last bid** | A price operation. The bid is marked `is_void` — never deleted, because it is part of why the price moved and the room watched it happen, and voiding is idempotent where a delete-and-retry is not. The clock is floored at one full extension afterwards: the undone bid may well be the one that bought the last extension, and without the floor an undo with two seconds left hands the lot to the previous bidder before anybody can react. |
| **Undo a sale** | A money operation, and a separate one. The purse is credited back with a `refund` row so the ledger still adds up, the winning bid is voided so the lot does not instantly re-sell at the same number to the same franchise, and the lot goes back on the block with a fresh clock. **Refused once the auction has been published** — making the league agree again needs a republish, and doing that silently is how a squad people are already playing with changes underneath them. |
| **Mark unsold** | **Refused while a bid stands.** Passing a lot somebody has bid for would void a franchise's winning bid with nothing on the record; undoing the bid first leaves a row with the admin's name on it. That is the difference between a correction and a disappearance. |
| **Re-list** | An unsold player goes back to the tail of the queue **on the same row**, with `times_unsold` incremented. One row per player per auction is what keeps the unique index that makes `/bid`'s name lookup unambiguous. |

---

## Who may bid

Only a franchise's **owner and its co-owners**, and only in the bound group.

**Bot admins deliberately cannot bid**, exactly as they cannot `/pick` in a
draft. An admin who has to act for an owner who is not in the room uses the
console's bid-for-a-franchise form, which records and announces it as an
admin's bid. Everything else in the feature widens to admins; this one narrows,
because it is the only one where acting for somebody else could be mistaken for
them acting.

`/bid` in a DM is refused. An auction is a public event the room has to be able
to see and argue with, and a bid made quietly is how a price gets disputed.

### The quick-bid buttons

`au_bid_` is a **shared** callback prefix, not an owner-locked one — it rides on
the one pinned board every franchise is watching, and a board the second
franchise cannot press is not an auction. It is the same call `dt_` makes for
`/dtrade`. Every press is authorised against the franchise the presser actually
owns, and the exact price is baked into the callback data, so a button pressed
after the price has moved is refused with "the price has moved" rather than
quietly bidding a number nobody meant.

---

## Trades

IPL-style trades between franchises, in every window the IPL has — and one it
does not. `services/auction_trade_service.py` is the rules,
`handlers/auction_trade.py` the commands and buttons.

### The money rule

**The contract price travels with the player.** The franchise that takes a
player pays his `sold_price_lakh`; the franchise that lets him go is paid it
back. In a swap, only the difference moves. On top of that, either side may add
**cash** (`cash_lakh`, signed: positive means A pays B). So three shapes are
all ordinary trades:

| Shape | Example |
| --- | --- |
| Swap | Mumbai's ₹12 Cr Kohli for Chennai's ₹9 Cr Bumrah — Mumbai's purse +₹3 Cr, Chennai's −₹3 Cr |
| All-cash | Chennai take Rinku outright — they pay his price, Mumbai bank it |
| Player + cash | The swap above, with Mumbai adding ₹1 Cr |

Every movement is a ledger row (`trade` for a price, `trade_cash` for the fee),
written with running `balance_after`, so `reconcile_purses` holds after every
trade exactly as it does after every sale. The debit is one conditional
`UPDATE … WHERE purse_remaining_lakh >= :debit`, the same device `sell_lot`
uses, so a purse can never overdraw.

Packages are **N-for-M**, up to `max_players_per_side` (3) each way; either
side may be empty, never both.

### The four windows

`trade_phase()` derives the window from the season; nothing stores it.

| Window | When | Extra rule |
| --- | --- | --- |
| Pre-auction | `setup` | Retained/picked players, plus unretained previous-squad rights while retention is open |
| Mid-auction | `live` / `paused` | Refused while either side holds the **standing bid** or is answering a **Right To Match** on the lot on the block; offers expire in 5 minutes; the board's purses and max bids redraw the moment it goes through |
| Post-auction | `completed`, before the season's first match | — |
| Mid-season | published, and a tournament on the league has started | Closes at `trade_deadline_at`, or after `trade_deadline_matches` completed league matches, and **always** when the playoffs start (any non-league match played). Refused while either team is mid-match |

`/atradewindow off` shuts every window at once; `/atraderules mid off` (and
`pre`, `post`, `season`) shuts one.

The pre-auction picker includes the rest of each team's previous squad, marked
as **retention rights**. Trading those rights does not sign the player, consume
a retention slot, or move his old contract price. Any agreed cash fee still
moves normally. The receiving owner/co-owner can then use `/retain` with the
normal range price, quota, budget and squad checks, or negotiate in dynamic mode.
Pending retention offers or negotiations must be resolved before trading rights.
Unretained rights cannot be traded once retention closes; those players remain
queued for the draft/auction pool.

Trades update current retention eligibility without rewriting the historical
league squads. Releasing a traded player surrenders those rights to the open
pool: neither his former team nor the releasing team gets him back in its
retention picker. A paid retention refunds the current holder once; releasing
unretained rights has no retention charge to refund. Reversing unused rights
restores ownership and cash; rights already retained or released cannot be
reversed as if they were still unused. Original team/expansion classification
continues to use the historical squads.

### What a trade must not break

The list every signing already obeys, re-checked on the squad the trade would
produce — and, like `/dtrade`, **relative**: a squad already on the wrong side
of a rule may trade, it may not get worse.

* the squad maximum (and, after the auction, the squad minimum);
* the overseas cap;
* both ends of the role rule — before and during the auction a minimum is
  reachability over the slots still open, afterwards it is a count;
* the rating rules;
* the purse, and before and during the auction the **reachability reserve**
  `max_bid_now` prints: a franchise must still be able to fill its minimum
  squad at the base-price floor.

And two limits of its own: **a player moves once per window**, and
`max_trades_per_team` (0 = no limit) per franchise per window.

### Who does what

| Step | Who |
| --- | --- |
| Build the offer, send it, withdraw it | team A's owner and co-owners |
| Accept, reject, 🔁 counter | team B's owner and co-owners |
| Approve, veto, undo | **the bot owner / a bot admin only** |

**Approval is on by default**, and only a bot admin may turn it off
(`/atraderules approval off`). Auction admins run the room but do not sign off
squads: a trade is permanent in a way a bid is not. An agreed trade is
`pending_admin`; the sweeper posts the card to the group and DMs every bot
admin with ✅ Approve / 🚫 Veto. The website's 🔁 Trades fold lists it too — the
website login is the bot owner's, so its buttons are the bot admin's.

A counter-offer is a new `AuctionTrade` with the sides swapped and
`parent_trade_id` pointing back, so the chain stays readable.

**Undo** (`/atradeundo`, or the fold) reverses a completed trade exactly —
players back, prices back, cash back — and is refused once any player in it
has moved again.

### The published league

A trade after publishing **moves** the `ChallengePlayer` row to its new team
rather than re-creating it there, so `TournamentPlayerStats.roster_id` still
points at it and a traded batter keeps his runs. Saved "last XI"s for both
teams are cleared. `publish_to_league` marks a traded player
`"acquisition": "trade"`, and drops a row left on the wrong team by name **and
card** (two editions of one player can share a name).

### What the room is told

* **Sending an offer tags the other side.** An edited message notifies
  nobody, so ✅ Send posts the offer as a *new* message in the auction group
  tagging the receiving franchise's owner and co-owners, with the answer
  buttons on it; the builder turns into a pointer to it. A rejection tags the
  side that offered.
* **The mid-season window speaks for itself.** The sweeper (once a minute)
  says 🔓 when it opens, ⏰ a day and an hour before a dated deadline and one
  league match before a match-count one, and 🔒 when it closes on its own —
  with any agreed trade still waiting for the bot admin. Each is said once
  (an `AuctionEvent` keyed by the league and the deadline, so moving the
  deadline makes a fresh window with its own notices). Nothing is said when
  an admin switched mid-season trading off.
* **An agreed trade outlives the window.** Closing the window (or passing
  the deadline) cancels offers still being made, but a trade both owners
  already accepted stays with the bot admin, who can still approve it. Only
  the season moving on — the playoffs, the end of the league — refuses it.
* **🔁 on squads.** `/asquad`, `/apurse <team>` and the sold list mark a
  player who moved by trade, and the squad card adds the net purse movement
  from trades. Read from the trade log, never stamped on the lot, because
  `acquisition` (retained, bought, matched) is what retention and RTM read.
* **The live console** has a 🔁 Trades card with ✅ Approve / 🚫 Veto for
  every trade waiting on the bot admin — a mid-auction trade is agreed while
  the admin is watching that page.

### The trade block and the fairness line

Every card shows each franchise's **📤 Trade out** (players leaving) and
**📥 Trade in** (players arriving); the builder's two tabs and the ticks on
its buttons use the same two marks.

`/atradeblock add <player> | note` lists a player as open to offers; a trade
takes him off it. Every offer card prints both purses before → after and a
verdict — "⚖️ An even trade on talent" or "📈 Favours Mumbai on talent ·
Chennai bank ₹3 Cr" — which refuses nothing. A lopsided trade is allowed; it is
just never quiet.

### Commands

| Command | Who | What |
| --- | --- | --- |
| `/atrade <team>` (`.trade`) | owner + co-owners | Open a trade card — tick your 📤 Trade out and their 📥 Trade in, ± cash, ✅ Send |
| `/atrades` (`/atradelog`) | anyone | The log and the open offers |
| `/atradehelp` (`/tradehelp`, `.tradehelp`) | anyone | The full guide and every trade command, with this auction's own numbers |
| `/atradecash <amount>` | owner | Cash on your offer; negative = they pay |
| `/atradecancel` | owner | Call off your offer, or reject one made to you |
| `/atradeblock [add\|remove …]` | anyone / owner | The trade block |
| `/atraderules [rule value]` | anyone / admin | Read or set the rules |
| `/atradewindow on\|off` | admin | The master switch |
| `/atradedeadline <12 \| 48h \| date \| off>` | admin | The mid-season deadline |
| `/atradeapprove` · `/atradeveto` · `/atradeundo <id>` | bot admin | Sign off, stop, reverse |

None is in the slash menu, for the reason `/bid` and `/dtrade` are not: every
scope is at Telegram's 100-command ceiling. They are on the `/auction` card,
`/ainfo` and the guides. All are in `AUCTION_COMMANDS`, so focus mode never
locks them out.

---

## Data model

```text
AuctionSeason       the auction: status, bound chat, the lot timer, anti-snipe,
                    the purse default, squad rules, the base-price ladder, the
                    retention rules and ladder, the RTM rules, the league and
                    the season it follows, the pinned board and the
                    announcement cursor
AuctionFranchise    a franchise: name, city, logo, owner + co-owners, purse,
                    its Right To Match cards (total and used), and the
                    franchise it continues from last season
AuctionLot          one player — the lot that goes on the block AND its result,
                    retained and matched players included (``acquisition``
                    tells the three apart), plus the open RTM stage
AuctionBid          every bid, losing and voided ones included
AuctionLedgerEntry  every movement of a purse, signed, with the balance after
AuctionEvent        the permanent log, and the queue the group is announced from
AuctionRetentionOffer  a retention waiting on the franchise's Accept
AuctionAdmin        someone a bot admin trusted to run auctions
AuctionTrade        a trade: both sides' lots, the cash, the window, who
                    agreed and who approved, and a snapshot of what moved
AuctionTradeBlock   a player his franchise will listen to offers for
```

Six new tables, so `create_all` builds them. Everything the first release
shipped needed **no `_try_add` lines**; retention and Right To Match were added
afterwards and theirs sit beside each other in `_migrate_add_columns`, all
nullable or defaulted. All six tables are in `database.init_db`'s explicit
import list.

**`AuctionLot` is one table, not two.** The pool and the result log are the same
rows on purpose, the call `DraftPick` already makes: *"Bumrah is lot 4 at a base
of ₹2 Cr"* and *"lot 4 went to Mumbai for ₹12.25 Cr"* are the same fact at two
points in time. Two tables would need an unenforceable "exactly one result per
lot" invariant and a `LEFT JOIN` on every dashboard query.

**The player columns are a snapshot, not a view** over `players`, the same
reason `DraftPlayer` is its own table: the catalogue moves — a card is re-rated,
retired, deactivated — and a finished season has to stay readable afterwards.
`player_id` keeps the link, for the card image and for publishing.

**`AuctionEvent` is separate from `AuctionBid`** for the reason `DraftSquadEdit`
is separate from `DraftTrade`: a bid has a franchise, an amount and a lot,
always, and each of them means something. An event has a kind and a headline and
its other columns are meaningful only for some kinds. One table would leave
`amount_lakh` NULL on two thirds of the rows and turn "the bid history for this
lot" into a filtered scan over the room's whole narrative.

**Base prices are a JSON column, not a seventh table** — the call
`PlayerDraft.tier_order_json` makes. A handful of bands, edited as a whole,
never queried by. What is load-bearing is not where they live but that the
answer is *stamped onto the lot*.

### One `details_json`, one filter

Two things were on their way to a third copy each, and both fail silently.
`services/player_query.py` now holds both:

* **`master_player_query`** — the union of `admin._challenge_filters` (which
  matched ratings by exact equality and could not filter by edition) and
  `admin.players_list`'s range and version filters, with `not_career()` and
  `is_active` applied once.
* **`challenge_details_json`** — the key set
  `services.cipl_match.cp_to_player_dict` reads. The match engine takes every
  rating and handedness from that blob, *not* from the master `players` row, so
  a drifted copy means a squad plays with the wrong numbers and nothing says so.
  `admin._challenge_player_details_from_source` now delegates to it, and
  `tests/test_franchise_auction.py` runs a published row back through
  `cp_to_player_dict` as the belt to that brace.

---

## Files

| File | Role |
| --- | --- |
| `services/auction_service.py` | The rules: the pool, base prices, the ledger, validation, the bidding claim, the lot lifecycle, publishing, the renderers. Session-first, **commits nothing**, raises `AuctionError` in plain text; only `render_*` emits HTML. Every clock decision is a pure function taking an injected `now` |
| `services/auction_scheduler.py` | The two-second sweeper, the pinned board (fresh per lot), the lot card, the bid-line coalescing, the hardened edit, and the event drain |
| `services/auction_rich.py` | Every auction surface as a Bot API 10.1 rich message beside its HTML twin — board, squad, purses, sets, sold/unsold, `/ainfo`, `/adminhelp` — plus the richer announcements and the shared keyboards |
| `services/player_query.py` | The one master-player filter, and the one `details_json` |
| `services/button_access.py` | Which auction buttons belong to one person and which to the room: the `au_info_`/`au_sets_`/`au_x_` owner rules, and the `au_bid_`/`au_rtm_`/`au_ret_` prefixes the pinned board keeps shared |
| `services/auction_focus.py` | Focus mode: which commands and buttons a locked group still answers, the cached "is this chat locked?" lookup, and the two refusals. Pure apart from that one lookup |
| `services/league_season_service.py` | 🏟 League Seasons: the mini / mega presets and the season around them — see `docs/league-seasons.md` |
| `services/retention_negotiation.py` | Dynamic retention: the mode switch, the editable slots and rules, the Demand Meter, the hidden price and personality, and the negotiation itself. Every signing goes through `retain()` |
| `services/auction_sets_io.py` | The pool as a file: every set out as JSON or CSV, and back in — matched by id then exact name, queued players only |
| `handlers/auction.py` | `/bid`, `/artm` and every other command, plus the `au_bid_` and `au_rtm_` buttons |
| `services/auction_trade_service.py` | Trades: the windows, the money rule, every squad check, approval, undo, the league sync, the trade block, the renderers |
| `handlers/auction_trade.py` | `/atrade` and the trade commands, plus the shared `au_tr_` buttons |
| `tests/test_auction_trade.py` | The money in every shape, every window and its closing rules, the squad rules, bot-admin-only approval, counter/expiry/veto/undo, the league sync, the sweeper, and the buttons |
| `tests/test_auction_trade_page.py` | The 🔁 Trades fold over HTTP: rules, approval, a forced trade and its undo |
| `models.py` | The six tables |
| `admin.py` | `/auctions`, `/auctions/<id>`, `/auctions/<id>/console` and its polled panel |
| `templates/admin_auctions.html`, `admin_auction_detail.html`, `admin_auction_console.html`, `_auction_console_panel.html` | The pages. The setup page is folded — every rule-set a closed `<details>` with its numbers in the summary |
| `templates/_auction_sets_card.html` | The 🗂 Sets card, rendered bare inside the setup page's one 📋 Auction pool card and as a card of its own on the console |
| `static/css/admin_auction.css` | Their stylesheet, via `{% block head_extra %}` |
| `docs/Franchise-Auction-Guide-Users.pdf` | The owner's guide: money, bidding, the max-bid rule, every refusal, retention and RTM, focus mode, and the command list |
| `docs/Franchise-Auction-Guide-Admins.pdf` | The admin's guide: the running order, the setup page fold by fold, running the room, focus mode, retention/RTM/picks, publishing, and troubleshooting |
| `tools/make_auction_guides.py` | Builds both PDFs. Re-run it when the commands or the rules move — it is the only thing that keeps the files honest |
| `migrate_auction_purse_reconcile.py` | Re-sums every ledger, `--dry-run` first; the work is the service's, shared with the admin button |
| `tests/test_franchise_auction.py` | The pool, base prices, the ledger, reachability, the overseas cap, both ends of the role rule, deleting a set and emptying the pool, the franchise file, and publishing |
| `tests/test_auction_bidding.py` | The lifecycle, bidding, two-session concurrency, the clock, anti-snipe, undo, permissions, the commands, the board, and the accelerated round |
| `tests/test_auction_retention.py` | The ladder, the money, every cap, the window, what retention does to the pool and the board, publishing a retained player, and the commands |
| `tests/test_auction_rtm.py` | The proposal's own Ashwin example end to end, every eligibility gate, all three timeouts, the self-raise suspension from both sides, the card, `undo_rtm`, the two-session races, and the autoflush shapes |
| `tests/test_auction_expansion.py` | Starting a season from a league, who counts as an expansion side, the snake order as a sequence, every cap a pick obeys, and the rule that a player somebody kept cannot be picked |
| `tests/test_auction_features.py` | Sets and the queue order, removing a franchise and its purse split, the automatic accelerated round, the free auto-fill and its caps, retention offers and who may answer them, auction admins, `/acall`, every team view, the rich builders, and what the sweeper sends per lot and per burst of bids |
| `tests/test_auction_pool_page.py` | The setup page over HTTP: the pool builder's preview, the Sets card's numbering and its deletes, the squad-rules form, the franchise file both ways, and the typed confirmations |
| `tests/test_auction_focus.py` | Focus mode: what a locked group refuses and what it never touches, that every auction command survives its own lock (pinned against `bot.py` both ways), the admin bypass and when it is asked, the cache and its invalidation, and where the middleware sits |
| `tests/test_retention_previous_squad.py` | Retention from last season's squad: the strict, edition-free name lookup, renamed sides and the stored team link, the tap-to-pick list, `/aprevious` and `/aprevteam` |
| `tests/test_retention_negotiation.py` | Dynamic retention: the toggle, slot editing, floors and the budget, the demand curve, accept / counter / reject / walk-out, the lowball, the personalities, and the commands |
| `tests/test_auction_sets_io.py` | The sets file: JSON and CSV round trips, re-filing and reordering, replace, signed players left alone, and what is refused or reported |
| `tests/test_auction_season.py` | Cloning: every rule carried (and a guard against the rule list falling behind the model), the field and its owners, the purses and their ledger, what is deliberately left behind, the group handover, and the rename that used to lose every holder |

---

## Not built (yet)

* **A Mini App auction board.** The board is a Telegram message today; the
  `/webapp` plumbing would serve a live web view of the same data.

## The auctioneer's player controls

Four controls for steering individual players, each available as a command in
the group **and** on the website (the setup page's pool table and the
console's 🎯 Player controls card) — both call the same service function.

| Command | Website | What it does |
|---|---|---|
| `/aforce Tilak Varma` · `/aforce 67` | ⏩ Next / Force next | Moves the player to the front of the queue. If the auction is live and nothing is on the block he opens **now**; otherwise he opens as soon as the current lot resolves (or first, when the auction starts). A withdrawn or unsold player is reinstated on the way; a sold one is refused. |
| `/aunsold 67, 88, 89, 53` | ❌ Unsold / Mark unsold | Marks each listed player unsold. A queued player goes without ever opening; the lot on the block is passed if nobody has bid. Anyone already on a squad, with a standing bid, mid-RTM, withdrawn or already unsold is skipped **by name, with the reason** — one bad entry never throws the batch away. Bare `/aunsold` still passes the lot on the block. |
| `/areinstate <player>, …` | ↩️ Reinstate | `/awithdraw`'s opposite. The player goes to the end of the queue with no trace of his last time on the block. A completed auction re-opens **paused**. |
| `/aincrement 2:10L, 5:20L, 10:25L, 50L` | 📈 Bid increments | The bid ladder. Each band is `<under>:<step>`; one bare amount is the catch-all ("everything above"). A bare number is crore, lakh needs `L` — the same as `/bid`. `reset` restores the default. Applies from the next raise; once the auction is running the group is told. |

Lists take **lot numbers** (the `#` the board, console and `/anextset` show),
names, or a mix. Players marked unsold before going under the hammer are part
of the unsold pile like any other, so the automatic ⚡ Accelerated round
offers them once more unless `/aaccelmode off`.


### Rating-range retention and expansion draft

Classic and dynamic formats remain available. Use `ranges` to configure inclusive,
non-overlapping rating bands with minimum/maximum counts and a fixed cost per player.
The auction admin page has **Add range** controls for retention and draft tables.

```
/aretranges 91-96 | 1 | 2 | 15; 85-90 | 0 | 3 | 8
/aretmode ranges
/apickranges 91-96 | 1 | 2 | 12; 85-90 | 0 | 1 | 6
/apickorder Gujarat | Lucknow
```

Prices in these commands are in Cr. Configure before signings/finalization. Draft
ranges are independent and deal each new team the sum of their maximum counts.
The configured seats follow snake order and cannot change after the first pick.

Owners/co-owners use `/retain Player Name` or `/retain Team Name | Player Name`
for their own previous squad's players,
then `/retainlock` to finalize. Teams retaining players must meet their range minimums. A team may instead
finalize with zero retentions; pending offers/negotiations must still be resolved. Finalized teams cannot retain or release.
Retention closes automatically after all existing teams finalize. Admins can also
use `/aretlock on`; range minimums still apply.

Admins can use `/aretlock on all` / `/aretlock off all` to lock or reopen all
teams, or `/aretlock on Team Name` / `/aretlock off Team Name` for one team.
The setup page offers the same controls. Reopening one team keeps all other
teams locked, stops the draft timer and blocks draft picks until retention
closes again. Reopening is available before expansion picks begin and before
the auction starts. An expired retention deadline is cleared when reopening;
a future deadline stays in effect. Existing retained players and purse balances
are preserved.

`/acall Your message` posts the announcement with team names and owner/co-owner
tags in the bound group and sends it to each unique owner/co-owner by DM.
Reply to an image with the command, or send an image with `/acall Your message`
as its caption, to include the image in the group and DMs. Image documents are
supported too. Long text is split to fit Telegram's limits. A blocked DM does
not stop other deliveries; the result reports delivered and unavailable DMs.

New-team owners use `/pick Player Name` from the remaining pool. Early attempts
name the teams yet to finish retention. Fixed range prices, quota limits, draft
turns, purse and squad restrictions apply. A pick/skip cannot leave too few turns
to satisfy draft minimums, which must also be met before starting the auction.
Existing `/apick` admin tools remain available. An active independent Tournament
Draft retains its own `/pick` behavior.

### Readiness, previews, eligible players and the draft clock

The auction admin page now opens with a readiness board that refreshes every
five seconds while the tab is visible. It shows each team's retention status,
range counts, retention spend, remaining purse, picks left and the next draft
turn. `/aready` shows the same information in the auction group.

`/retainlock` now **previews** the owner's retained players, range counts, total
spend and remaining purse. Press **Make retention final** to confirm. The button
checks ownership again and refuses stale previews after a roster, price, purse
or rule change. Admins have the same preview/confirm flow on the auction page.
Teams retaining players must meet their minimums. Keeping nobody is allowed
regardless of retention minimums; open offers/negotiations must still be resolved.

Browse **Eligible draft players and team shortlist** on the admin page, or use:

```
/aeligible Gujarat | 91-96 | Bowler | India | 15 | 1
```

Fields are team, rating range, role, country, maximum cost in Cr and page.
Leave a field blank for no filter. Eligible results exclude unavailable players
and respect the actual fixed price, range quotas, purse, squad/role/rating rules,
overseas limit and the money needed to fill the minimum squad. Browsing can be
done before retention closes; eligibility is checked again when a pick is made.
The live board does not repeatedly scan eligible players while that panel is closed.

The expansion draft clock is **off by default**. Admin controls:

```
/apickclock 60 | pause
/apickclock 60 | skip
/apickclock 60 | shortlist
/apickclock pause
/apickclock resume
/apickclock off
```

Use 10–86400 seconds per pick, or 0/off to disable. The timer starts once retention
closes and a draft turn exists. Saving a configuration or resuming gives the current
team its full configured time. Pausing stops the timer; manual picks remain allowed.
Turning it off does not consume a turn. Deadlines survive restarts.

On timeout, `pause` pauses for an admin; `skip` spends a turn if range minimums
remain reachable; `shortlist` takes the first currently eligible player from that
team's priority list. It never picks a random player as a fallback. A missing or
ineligible shortlist, or a skip that would prevent a range minimum, pauses the
clock without spending a turn. Owners/co-owners manage their own list:

```
/ashortlist
/ashortlist add Player Name
/ashortlist remove Player Name
/ashortlist clear
```

The admin page also supports shortlist editing. Lists are ordered by addition;
remove and add a player again to move them to the end. Taken or ineligible players
stay listed but are skipped during automatic selection. Manual and automatic picks
claim the same database turn so concurrent workers cannot spend it twice. Clock
announcements are sent by the existing scheduler after the transaction commits.

### Entering the auction without retaining anyone

Retention is optional in every format. A team can use `/retainlock` with an empty
retained squad and confirm **Enter auction without retentions**. This makes its
choice final, keeps its purse unchanged, and counts the team as finished so new
teams can draft once all existing teams have finalized. Admin previews offer the
same choice. The auction can also start with teams holding zero retained players.

Retention minimums (overall and per range) apply only to teams retaining one or
more players. Draft range minimums for new-team picks are unchanged.

### Overall limits and comma-separated range text

Range retention has **overall minimum/maximum counts**, separate from each row's
limits. For example, an overall maximum of five means five retained players
across all ranges combined, even if individual row maxima add up to eight.
The overall minimum applies when retaining players; keeping zero remains allowed.
New-team draft range minimums and allowances are independent.

Configure the totals in the range editor or with `/aretlimits 1 5`. Use
`/aretlimits 0 auto` to follow the sum of the range maxima again. An explicitly
set maximum survives range edits, format switches and season cloning. Contradictory
minimums/caps are refused, and a retention cannot consume the spots needed for
other range minimums. Configure before signings or finalization.

Both range editors have a **Paste ranges as text** form. One row is:

```
94-96, 0, 2, 17
```

This means rating 94–96 inclusive, minimum zero players, maximum two, **17 Cr each**.
Add one row per line, or separate rows with semicolons. Saving replaces the table;
the existing rows are filled in so new lines can be appended before saving.
Pipe-separated rows remain accepted. Bot examples:

```
/aretranges 94-96, 0, 2, 17; 90-93, 0, 3, 10; 80-89, 0, 3, 5
/aretmode ranges
/aretlimits 1 5
/apickranges 94-96, 0, 2, 17; 90-93, 0, 3, 10
```

Telegram messages can also put rows on separate lines. Retention and draft tables
store their own prices. Whole player counts, non-overlapping ranges, and valid
non-negative costs are required; decimal costs such as `8.05` Cr are supported.

### Add individual player editions to existing sets

Auction admins can use `/aaddpl Mitchell Starc | Base, KL Rahul | Icon,` in the
bound group during setup or while the auction is paused. Each entry requires
the exact catalogue name and version; matching ignores case. A trailing comma
is allowed. Only active, non-career master cards are eligible.

The command reuses existing rating-range sets, choosing the narrower range
when ranges overlap. It also recognizes the Marquee and role tiers generated
by `/aautosets`; a player's rating selects the matching existing role tier.
Custom names can match their existing players' observed rating band and role
when there is one clear destination. Missing or equally suitable sets are
reported for correction before the batch is added. Create the sets first with
`/apool` or `/aautosets`.

All names, versions and destinations are checked before adding any player.
Existing cards are skipped, including sold, retained and drafted cards. New
cards join their set in the waiting queue, preserving the existing set order
and every live or resolved lot. The reply lists the set name and Set No for
each player. No players are bought and no purses change.

### Full squads and all-team summaries

`/asquad` shows the owner's full signed squad; `/asquad Team Name` shows any
team. Players are grouped as batsmen, wicket-keepers, all-rounders and bowlers,
with other configured categories preserved. Every player includes category, edition,
overall (OVR), batting (BAT), bowling (BOWL), price and acquisition/trade marks.
Both rich cards and plain Telegram replies carry the same complete roster;
long replies are split across messages without dropping players.

`/ateamsummary` (alias `/asummary`, also `/asquad all`) begins with an overview
of every team's player count, net purse used, purse left and maximum bid, then
shows each full squad. `/ateamsummary Team Name` narrows it to one team. These
read-only reports are public in the auction group and work in an owner's DM
for their auction.

Additional information includes minimum/maximum squad size, players still
needed, free slots, overseas count/cap, category limits and shortages, average
OVR/BAT/BOWL ratings under **Squad rating**, retention status, draft picks, RTM
cards and rating rules. Squad ratings average the recorded values across all
signed players; unretained rights are excluded.
Net purse used is total purse minus remaining purse, including cash trades and
adjustments. Current signed contract value is shown separately so those figures
remain understandable after trades.

While retention is open, unretained previous-squad rights appear in a separate
section. Those players are not counted as signed or charged to the purse, and
viewing a report does not materialize auction lots or change ownership.
