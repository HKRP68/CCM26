# CMU S7: Performance Draft & Trade / Retain

Open the existing **Franchise Draft → Trade & Retain** tab. This is a new opt-in
preset, not a second draft engine. Ordinary Franchise Auctions and drafts keep
their existing behavior.

## S7 setup (current season ID 30)

- Source: completed CMU S6 auction 29 / league 24 / tournament 18.
- Current 15 franchise identities and owners are preserved. 20 slots per team,
  120 Cr starting purse. Each previous squad card is an unsigned exclusive
  retention right; no team is charged until it confirms a contract.
- Include only the 289 contracted S6 squad cards; do not import 132 old unsold auction cards. Add only these 12 existing Special Star catalogue cards. Enter them in the setup's optional
  additional catalogue IDs field:

```text
1465, 1466, 1462, 1581, 1457, 1587, 1482, 1478, 1490, 1491, 1499, 1497
```

- Prior completed CMU main tournaments: 8, 10, 13, 15, 16, 18. Do not select
  qualifier or demo events. Exact catalogue player ID is the performance join;
  do not merge different cards based on names or fill missing data.
- Suggested final roster minima: BAT 4, BOWL 4, AR 2, WK 2; 4 rated <=83.
  Existing explicit admin role/rating rules are preserved.

## Trade and retention

| Overall | Maximum retained | Price |
| --- | ---: | --- |
| 93–96 | 2 | Performance quote |
| 90–92 | 2 | Performance quote |
| 86–89 | 2 | Performance quote |
| 85 or lower | 1 | Free |
| 97+ | 0 | Draft only |

**Empty paid places move down.** A 93–96 place a team leaves empty can hold a
90–92 or an 86–89 player, and an empty 90–92 place an 86–89 player. So a team
always has six paid places: at most two of them for 93–96, at most four for
90–96 together. One 94 and one 91 leave four places for 86–89. Places never move
up, and the free place stays separate. Releasing a player frees the place again.
The Draft Room shows every place with the player in it. **Trade & Retain → Empty
retention places** on the website switches this off or on until the draft starts. It is on
by default, also for a window that is already open.

Owners/co-owners can choose an exact previous right, preview its price, retain,
or reverse/refund the contract while the window is open. They may offer a
1-for-1 swap of **unsigned** previous rights to another franchise; a verified
receiving owner/co-owner approves. Neither team pays trade cash; signing the
acquired right still deducts its quoted retention value and occupies the
appropriate band. Retained players must be released before their right can
move. No one can accept their own offer. Unanswered offers expire after two
days or when the single window closes. Rights never change historical squads.

After closing the window, all unsigned cards are available to all franchises.
The existing fixed-price rotating draft starts only then, with the remaining
purses/slots. Bind the real Telegram group before start. Existing readiness,
clock, pick/skip, queue, auto-fill, rules, ledger, publication and undo remain.

## Pricing

Use the recovered November formula: base + 70% last-season adjustment + 30%
overall CMU main-seasons adjustment. For each period:
C = clamp((matches - 3) / 12, 0, 1); metric scores use the agreed linear
normalizations and role-weighted 0–100 scores. Positive/negative caps per
tier (lakh): 93+ 450/300, 89–92 400/250, 85–88 300/200, <=84 200/150.
Prices are rounded to the nearest 50 lakh, with a 50 lakh minimum. Missing
stats or <=3 matches have zero adjustment for that period. Overall includes
S6. A zero-wicket bowling sample is not missing evidence.

96:23, 95:20, 94:18, 93:16, 92:13, 91:11, 90:9.5, 89:8, 88:6.5, 87:5.5, 86:4.5,
85:3.5, 84:2.5, 83:2, 82:1.5, 81:1, 80 and below:0.5 Cr.
97/98/99:25/27/29 Cr. This is a proposed base ladder, not the final quote.
Performance values are saved in existing per-lot custom prices; never
reprice a signed retained contract. Players added to the pool
later get their performance price at once. Use performance reprice after new
matches, or the pre-existing rating/custom price controls to make deliberate
admin corrections. The 12 Special Star IDs above all exist in the catalogue; other proposed additions are excluded.

## Closing time

Main website: **Franchise Drafts → Manage Draft → Trade & Retain → Closing
time**. Pick a date and time (IST), check the preview and confirm. It can be
moved, removed, or, before the draft starts, set again to reopen the window.

* The Draft Room and the website count down to it.
* 24 hours, 6 hours and 1 hour before, the franchise bot tags the owners of
  teams that have not retained anyone. Each reminder is sent once, and one that
  would come within 30 minutes of the announcement itself is left out.
* At that time the window closes by itself: unsigned players go to the pool
  and waiting trade offers are withdrawn. Owners cannot retain or trade after it
  even if the bot is restarting. **Preview close window** still closes it early.

## Force start

`/dforcestart 5` (alias `/dforce`; 1 to 60 minutes, or `now`), **⚡ Force start**
under `/draft`, or the buttons on the main website. After the preview is confirmed:

1. Trade & Retain closes and waiting trade offers are cancelled.
2. The group is told the start time and the first three teams, and every owner
   and co-owner is tagged. The **main bot** messages each of them in private; the
   franchise bot tries 30 seconds later whoever was not reached.
3. The Draft Room and the website count down. Stats HQ posts the retained
   players and a card for each team that kept somebody.
4. With one minute left the first team is tagged; then the draft starts by itself.

A draft that fails the readiness check changes nothing and lists what is missing.
Choosing again moves the time, `/dforcestart cancel` stops the countdown (the
window stays closed; a new closing time opens it again), `/dstart` starts at once.

The main bot also passes on the private turn alerts of owners who have not
started the franchise bot.

## Adding last season's unsold players

Main website: **Manage Draft → Unsold From Last Season**. It lists every active
card that finished the linked previous season with no team, with its price in
this draft. Filter, tick players, check the preview and confirm. They become
normal pool players: nobody holds a right to them and they cannot be retained.
It works before the draft, with Trade & Retain open or closed, and during a
paused draft with a change note.

## Pick list

Each franchise can rank up to 40 players in the Draft Room (**Add to pick list**
on a player, then **Draft → My pick list**). Only its owner and co-owners see
it. When their pick time runs out, the draft signs the first listed player they
can still take under every normal rule. If there is none, the timeout setting
applies: skip, or the highest-rated eligible player. A draft set to pause on
expiry never signs from the list. On their turn, the first affordable player on
the list is also offered as one button.

## Full squads

A franchise with a full squad gets no further turns. With 20 rounds and five
retained players it leaves after its fifteenth signing. The signing message
says so, and **Coming up** and `/dorder` list only the franchises still picking.
Undoing the signing brings the franchise back.

## Less waiting

- **Finishing early.** A franchise that meets every squad minimum can stop with
  **I'm done** in the Draft Room or `/ddone`. It gets no more turns and can come
  back (`/ddone back`) while the draft runs. Turns it missed are added to the
  skipped picks. Draft Admins can do the same for a team in **Draft Settings →
  Finish a Team's Draft Early**.
- **Absent teams.** After three missed turns in a row a franchise gets 60-second
  turns, and the bot signs the best player it can afford when they end. Its pick
  list still comes first. Any pick or skip by the owner brings full turns back.
  The number is in **Draft Settings → Pick Timer** (0 = never). It does not apply
  when a timeout is set to pause.
- **Shorter turns later.** The same form takes up to two later rounds with their
  own seconds per pick. `/dtimer` sets one time for all rounds again.

## Graphics in the main channel

Stats HQ posts trades, retained players, the start, every round, every finished
squad and the final squads. See [Stats HQ](stats-bot.md#franchise-draft-graphics).

## Trading before the draft

This is only for previous squads. Once the draft starts, signed players trade
with cash and approval, see "Trading signed players" in `docs/franchise-draft.md`.

The window opens when a Draft Admin confirms **Trade & Retain → Prepare
performance-priced draft**, and ends at its closing time or when the admin
closes it.
`/atradewindow` belongs to auctions and does not change it.

* Telegram: `/atrade <team>` (part of the name is enough) opens a picker of both
  previous squads with ratings and prices. `/atrade` alone shows your previous
  squad. `/atrades` lists waiting offers, `/atradecancel` withdraws yours.
* Draft Room: **Trade** tab, or **Ask for in a trade** on any player.

Only owners and co-owners trade. It is one player for one player; the draft
price stays with each player and no trade cash moves. The offer is posted in
the draft group with Accept and Decline buttons that only the other side can
use, and it expires after two days. When a player is traded or retained, every
other waiting offer for that player is withdrawn.

**The franchise bot must be an admin of the draft group.** Otherwise Telegram
does not pass it every plain command, and `/atrade` looks unanswered. Without
admin rights use `/atrade@BotName Team`. The bot says this once in the group.

## Draft Room Mini App

`/draft-room` is served by the main site and the franchise website. It shows
the clock and order, the whole pool with filters, every squad and purse, each
team's previous squad with prices, a price breakdown, compare, a private
shortlist, trades, retentions and picks. Administration stays on the website.

**My team → Retain** plans retentions. Each rating group shows its places and
the players from the previous squad that fit, with prices, last season's
figures and the purse that is left. **Review and retain** checks the whole plan
on the server and signs everybody together, or nobody if one rule fails. A
retained player can be released for a full refund until the window closes.

**Stats** shows the league that this draft belongs to: every season's champion
and awards, and fourteen leader boards for one season or all of them, for
everyone or only players still available. A player's page has each season's
figures. The numbers are the ones Stats HQ shows. A season appears once it is
added under League Seasons.

It opens from the Mini App menu (**Franchise Draft Room**) and from the
franchise website. For `/draftroom` and the draft menus, set
`FRANCHISE_MINIAPP_URL` on the franchise bot to one of:

* `https://t.me/<main bot>/<app>?startapp=franchisedraft`: no other setting.
* `https://<site>/draft-room`: also set `FRANCHISE_BOT_TOKEN` on that site's
  service, because Telegram signs the launch with the franchise bot's token.

## Review and deployment

The production Neon S7 draft was not modified. A separate Neon review branch
`cmu-s7-draft-review` seeded the preset (301 queued cards, 289 rights, 12 Special Star additions, 15 teams,
unchanged purse). This branch is not production and should not receive live
draft activity. After review and deployment, run the website setup action on
the actual S7 draft, review its price preview and confirm once. Set the initial order below in Draft Settings → Set Initial Rotating Order. No direct SQL
migration or catalogue changes are required.

## S7 opening order (reverse frozen S6 Stage 1 standings)

Kochi Tuskers Kerala | Hastinapur Yodha | Atlético Kolkata Thunderbolts | Guwahati Gladiators | Trichy Titans | Hyderabad Lions | Vindhya Imperials | Los Reyes Jaipur | Tamil Nadu Dragons | Rajasthan Obsidian | Dehradun Blaze | Prayagraj Archers | Lucknow Nawabs | Gujarati Sherrs | Bihar Babuaans

The existing rotating order is staged; an optional squad-size checkpoint / retention-compensation mode is a proposal, not enabled. The review branch withdrew 28 non-Star suggestions and 132 previously unsold S6 auction cards using the existing unsold pool status. No catalogue or production rows were changed.

## Tight pool budget calibration

The 301 unique cards leave one spare for 300 final squad slots. Original prices made the cheapest 300 cost 2,022 Cr against 1,800 Cr total budget, even maximum free retention savings could not bridge the gap. Recalibrated the base ladder above, preserving the 96 OVR 23 Cr anchor and exact performance formula. Review branch quote total of all 301 = 1,636.5 Cr. A constructive mock assignment filled 15 x 20 with role minima and <=83 requirements; each squad cost 108–109.5 Cr without relying on free retentions. This demonstrates feasibility, not a guarantee of any particular owner selections. The engine now checks aggregate mandatory-slot affordability on start and live picks, and the admin window displays the collective budget minimum. No extra reserves have been included.
