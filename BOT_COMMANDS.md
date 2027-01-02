# 🏏 Bot Command — Cricket Simulator (CMU)

The complete command reference for the Telegram bot in this repository.
Every command below is registered in [`bot.py`](bot.py); the short aliases are
the exact ones the bot answers to.

> **Want the step-by-step guide to every match type and tournament?** See
> [`docs/Match-Types-Guide.md`](docs/Match-Types-Guide.md) (also as a
> [PDF](docs/Match-Types-Guide.pdf)), or send `/matchguide` and the bot replies
> with the file.

> **New here?** Read [Start the bot](#-start-the-bot) first — you need to join
> the official **channel** and **group** before the bot is much use to you.

---

## World Tour

Send `/worldtour` (or `/wtour`, `/clubtour`) to take your own XI through 25
historic sides on a T20, an ODI and a Test ladder. Every side has three stars,
every match is saved, and there is a **daily chase** that is the same for
everybody, a **weekly boss**, the last overs of **great matches**, and a
**challenge** you can send to a friend. The **CMU Heritage** tour brings back
the champions of our own Seasons 1 to 6. Win a cup and your XI can become a
**champion XI**: others try to beat it while you are away. Straight to a page:
`/worldtour t20`, `odi`, `test`, `daily`, `boss`, `moments`, `duel`,
`heritage`, `champions`, `throne`, `top`, `records`, `me`, `cabinet`, `badges`, `history`
or `rewards`.
See [how it plays and what it pays](docs/world-tour.md).

## CMU Rewind 2026

Send `/rewind` for the **22–31 December** calendar or `/rewind 1` through
`/rewind 10` to open a chapter. After Day 1, send `/rewind note` **privately**
to leave yourself a message. The event also includes `/rewind top`,
`/rewind hall`, `/rewind tree`, `/rewind lights`, `/rewind wrapped`,
`/rewind legacy` and `/rewind midnight`.
See [the ten matches, keepsakes and deadlines](docs/CMU_REWIND_2026.md).

## Stats HQ (a separate bot)

Tournament tables, scorecards, every kind of stat, records and media have their
own bot with a Mini App: `/hub`, `/table`, `/live`, `/leaders`, `/player`,
`/team`, `/compare`, `/media` and more. Team owners have `/myclub`, `/ready` (what
the team still misses before its next matches), `/teamsheet`
(Playing XI and five Impact options before the match), `/skipper` (name the captain), `/ground` (home pitches,
where the tournament uses them), `/coaches` (the club's purse, its coaches and
crowds, where an admin turned it on; the coach draft and the pitch draft are in the
Draft-auction bot: `/coachdraft`, `/pitchdraft`, `/sign`, `/counter`, `/sold`, `/aicoach`), `/coachstats` (what every coach has done), `/spirit`
and private messages before and after their matches (`/teamnews on|off`). It also answers this bot's own
tournament stats commands (`/statstour`, `/mvp`, `/cttable`, `/seasons`…), with
a picture. In a group with both bots it answers tournament
stats and the main bot stays quiet; for the rest add its name: `/cttable@StatsBot`. See
[setup and commands](docs/stats-bot.md).

## Contents

| # | Section |
|---|---------|
| 0 | [Start the bot](#-start-the-bot) |
| 1 | [How to read this file](#1-how-to-read-this-file) |
| 2 | [Account & daily rewards](#2-account--daily-rewards) |
| 3 | [Squad & roster](#3-squad--roster) |
| 4 | [Playing XI & batting order](#4-playing-xi--batting-order) |
| 5 | [Market, shop & economy](#5-market-shop--economy) |
| 6 | [Traits](#6-traits) |
| 7 | [Stats, profile & leaderboards](#7-stats-profile--leaderboards) |
| 8 | [Play a match](#8-play-a-match) |
| 9 | [Challenge Leagues](#9-challenge-leagues) |
| 10 | [Lets Play Tournament](#10-lets-play-tournament) |
| 11 | [Challenge League Tournament](#11-challenge-league-tournament) |
| 12 | [Tournament Draft](#12-tournament-draft) |
| 13 | [Franchise Auction](#13-franchise-auction) |
| 13a | [RCPL Auction League](#13a-rcpl-auction-league) |
| 14 | [Fantasy league](#14-fantasy-league) |
| 15 | [Mini games & social games](#15-mini-games--social-games) |
| 16 | [Quests, achievements & referrals](#16-quests-achievements--referrals) |
| 17 | [Help & support](#17-help--support) |
| 18 | [Mini App](#18-mini-app) |
| — | [Appendix A — Usage examples, command by command](#appendix-a--usage-examples-command-by-command) |
| — | [Appendix B — Admin & owner commands](#appendix-b--admin--owner-commands) |
| — | [Appendix C — Where each command works](#appendix-c--where-each-command-works) |
| — | [Appendix D — Alias index (A→Z)](#appendix-d--alias-index-az) |
| — | [Appendix E — Cooldowns & limits](#appendix-e--cooldowns--limits) |

---

## 🚀 Start the bot

**You need to join the channel and the group.** The bot is built around a
community: matches, tournaments, drafts and auctions all happen in the official
group, and card drops, downtime notices and event announcements are posted in
the official channel. Both links are printed at the bottom of every `/start`
message (see `format_branding_html` in
[`services/referral_service.py`](services/referral_service.py)).

### First-time setup, in order

| Step | What you do | Where |
|------|-------------|-------|
| 1 | **Join the official channel** — announcements, events, downtime notices | Link at the bottom of `/start` |
| 2 | **Join the official group** — this is where matches, tournaments, drafts and auctions are played | Link at the bottom of `/start` |
| 3 | Open a **private chat (DM)** with the bot and send `/start` | Bot DM |
| 4 | Send `/debut` to create your account and receive your starting squad | Bot DM |
| 5 | Send `/claim`, `/daily` and `/gspin` to top up your first cards and coins | Bot DM |
| 6 | Set up your side: `/autobuild` → `/setcaptain` → `/setbo` → `/teamname` | Bot DM |
| 7 | Go to the group and play: `/letsplay @user`, `/cipl` (reply to someone), or `/lpbot` against the AI | Group |

```
/start        →  a short welcome card: the 3 steps to get going (or, later, what's ready to collect)
/debut        →  create your account, get your starter XI
/claim        →  first hourly player + coins
/autobuild    →  best available XI picked for you
/letsplay @friend   →  your first 20-over match (in the group)
```

**Tip:** add the bot to your own group and it works there too. `/ewm` turns on
welcome messages for that chat, `/dwm` turns them off (group admins only).

> **Members-only (Rookie) mode.** If the operator has turned Rookie mode on,
> `/start` says so and most commands need a membership — see `/membership`.

> **Official GC required.** If the operator has turned on *Force Official GC
> join*, every command except `/start`, `/debut`, `/help`, `/feedback` and
> `/commands` asks you to join the Official GC first. Tap **✅ I've joined**
> once you're in and everything unlocks.

> **New-player journey.** Right after `/debut` you get a checklist: join the
> Official GC, `/claim`, `/daily`, play a first match, open a pack, win a match.
> Each step pays coins/gems the first time, and finishing them all pays a bonus.
> `/start` shows your progress until you're done.

---

## 1. How to read this file

* **Aliases** — every alias is listed. `/myroster /mr /roster` all do the same thing.
* **`<required>`** — an argument you must supply. **`[optional]`** — you may leave it out.
* **`|`** — a literal pipe character the bot uses to separate fields, e.g. `/dadd Mumbai | Virat Kohli`.
* 💬 **DM only** — runs in a private chat with the bot. In a group it replies with a deep link instead of the answer.
* 👥 **Group only** — refuses to run in a private chat; it needs a second player or a group audience.
* 🔒 **Admin** — restricted to bot admins/owner. Full list in [Appendix B](#appendix-b--admin--owner-commands).
* **Reply/tag** — several match commands target an opponent by *replying to their message* or *tagging* them.

---

## 2. Account & daily rewards

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/start` | `/s` | Welcome card: next steps (new players), your journey, or what's ready to collect |
| `/commands` | `/cmds` | Every command, grouped by category (collapsible) |
| `/debut` | `/d` | Create your account and receive a starting squad |
| `/claim` | `/c` | Claim your hourly player + coin reward |
| `/daily` | `/dl` | Daily reward — grows with your login streak |
| `/gspin` | `/gs` | Lucky Card Pick — pick one of five cards, win a reward |
| `/cmumysterybox` | — | Open your subscriber Mystery Box 🎁 |
| `/cmuweekly` | — | Claim your weekly guaranteed 85+ card (Platinum/Diamond) 🏆 |
| `/cmuchest` | — | Open your recurring coin chests (Platinum/Diamond) 🪙 |
| `/membership` | `/member` `/mysub` `/subscription` `/plans` | Your membership, its perks, and the price list 💳 |
| `/redeem` | `/code` | Redeem a reward code |
| `/giveaway` | `/giveaways` `/gw` | Live giveaways: prize, entries, time left, and a Participate button 🎉 |
| `/notifications` | `/notify` `/notif` | Turn reminder notifications on or off |
| `/cmuundo` | — | Undo your latest eligible action |

## 3. Squad & roster

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/myroster` | `/mr` `/roster` | View your player roster |
| `/playerinfo` | `/pi` `/info` | Full details for one player |
| `/searchpl` | `/search` `/sp` | Search for a player by name |
| `/searchovr` | `/so` | Search players by overall rating |
| `/buypl` | `/buy` `/b` | Buy a player at market price |
| `/releasepl` | `/release` `/rel` | Release one player (by name or roster position) for coins |
| `/releasemultiple` | `/relm` `/rm` | Release a range of roster positions at once |
| `/trade` | `/tr` | Trade players with another user |
| `/owners` | `/ownedby` `/whoowns` | Who owns this player in this group 👥 |
| `/teamname` | `/tn` | Set your team name |
| `/setteamlogo` | `/teamlogo` | Set your team crest (DM; needs admin approval) |
| `/cmucareer` | `/career` | Create and train your own Career Player 🎖 |
| `/cmuchange` | `/careerchange` | Change your Career Player's name or country ✏️ |

## 4. Playing XI & batting order

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/playingxi` | `/pxi` `/xi` | View or manage your playing XI |
| `/ximage` | `/xiimg` `/xipic` | Your Playing XI rendered as an image |
| `/autobuild` | `/ab` `/best11` | Auto-pick your best legal XI and reorder the roster |
| `/swapplayers` | `/swappl` `/swap` | Preview chemistry and rating changes, then confirm a swap of two players' positions |
| `/setbo` 💬 | `/sbo` `/battingorder` `/bo` | View or change your batting order |
| `/setcaptain` | `/captain` `/cap` | Set your team captain |
| `/cmuchem` | `/cmuchemistry` `/chem` `/chemistry` | Check Team Chemistry, grouped special-edition counts and legal bench upgrades; tap an upgrade to preview the swap 🧪 |
| `/chemhelp` | `/chemguide` | How Team Chemistry works 📖 |
| `/change` | — | Change your XI / batting order during match setup (after the toss, before the match starts) |
| `/managebatting` | `/retire` `/retireout` `/liveorder` `/lbo` | During a live innings, retire either batter and choose the incoming player, or reorder the available batsmen. Retired players can resume from their saved score; no wicket is added. Changes apply only to this innings. |

In a live match, the current batting captain can use **Manage batting** in the
Mini App or `/managebatting` in chat (optionally followed by the match ID).
Choose a batter at the crease, then the replacement from the active Playing XI.
Retired batters appear with their saved runs and balls and can return through
this control or the normal next-batsman picker. Dismissed, injured, and replaced
players cannot be selected. Use ↑ / ↓ to change who bats next; the pair at the
crease stays in place. Changes are allowed between overs or before a new
delivery is chosen, and do not change the saved `/sbo` order for future matches.
An over already in progress must finish first. This is a custom temporary
retirement rule, displayed as **Retired — can return** on the scorecard.
Match-start cards include a short command guide at the bottom. Commands are
shown as code text for captains to type themselves; the guide has no command
buttons or command links. A match played in the Mini App also explains how to
switch to chat controls. Auto-simulated spectator matches omit this guide.
In chat matches, a separate **Manage batting** button appears on the pinned
start card and below the live over controls. Rich live scorecards also embed
the button beside the partnership line. The button opens a separate batting
menu and keeps the current match picker and turn timer intact. Only the
current batting captain can use it. The Mini App keeps its own batting control.

## 5. Market, shop & economy

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/purse` | `/p` | Check your balance |
| `/coins2gems` | `/c2g` | Convert coins into gems (1000 coins = 1 gem) |
| `/cmushop` | — | Browse the CMU shop 🛍️ |
| `/playermarket` | `/pmarket` `/market` | Browse the player market |
| `/buypack` | `/packs` `/shop` | Browse and buy card packs |
| `/openpack` | `/open` | Open a pack from your inventory (needs at least 3 free roster slots) |

## 6. Traits

All trait inventory commands answer in **DM**; `/traitlist` works anywhere.

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/traits` 💬 | `/tt` | Your traits and inventory |
| `/traitboost` 💬 | `/tboost` | What your equipped traits add to your XI's Team Overall ⚡ |
| `/traitlist` | `/tlist` `/traitcatalogue` | Browse every trait in the game, its effect and its price |
| `/traitshop` 💬 | `/tshop` | The daily trait shop |
| `/traitapply` 💬 | `/tapply` | Apply a trait to a player |
| `/traitupgrade` 💬 | `/tup` | Level up a trait |
| `/traitreplace` 💬 | `/trep` | Replace a trait on a player |
| `/removetrait` 💬 | `/rtrait` | Remove a trait (back to inventory) |
| `/selltrait` 💬 | `/tsell` `/straits` | Sell an inventory trait for gems |
| `/tradetrait` | `/ttrade` `/trtrade` | Swap a trait with another user, same level both ways |

## 7. Stats, profile & leaderboards

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/myprofile` | `/profile` `/me` | Your profile |
| `/stats` 💬 | `/st` | A player's game statistics — with a **🥇 ODI record** button that flips the same card to the long-format record |
| `/gstats` 💬 | `/globalstats` | Global stats — every owner, every match type 🌍. **🥇 ODI** flips to every owner's long-format record |
| `/odistats` | `/odistat` `/statsodi` | **ODI career** — every innings of 21 overs or more, kept apart from the short-format record. Add `global` for every owner's innings 🥇 |
| `/odirecords` | `/odilb` `/odileaderboard` | **ODI leaderboards** — most runs, most wickets, highest score, best bowling, batting average, economy and strike rate, on one row of buttons 🏅 |
| `/statscl` 💬 | — | Any Challenge League player's stats |
| `/statstour` | — | Player Career Centre: role-aware two-row statistics, current and career totals open, expandable season/franchise/opponent/form/record/milestone sections. External Batting/Bowling/Both/Close buttons are owner-only; Close preserves the message. `Bumrah \| Bat`, `Bumrah \| Vs Teams`, `Bumrah \| Vs ATK \| Bowl \| Death` supported. Historical coverage depends on recorded scorecards. Advanced: `S5`, `S5 vs S6`, `Form`, `Home`, `Away`, `Chase`, `Defend`, `Playoffs`, `Captain`, `Vs Pace`, `Vs Spin`, `For TEAM`. Pace/spin are batting-only delivery filters; historical evidence gaps are shown. |
| `/tvs [#ID] Batter \| Bowler` | — | Recorded batter–bowler encounters in one tournament: runs, balls, dismissals, dots, boundaries, strike rate and average. Use `Player @ Team` for duplicate names |
| `/svs [#ID] Batter \| Bowler` | — | The same comparison across the current tournament and its linked live/saved seasons, using the scope of Total Season Stats. Combines the same player across team changes; `Player @ Team` filters to one team. Shows season data coverage; historical deliveries are never invented |
| `/frivalry [#ID] Team A \| Team B` | `/frh2h` | Franchise rivalry across the current and linked seasons: wins, ties, no-results, recorded Super Over wins, highest totals, season breakdown and last five meetings. Accepts unique short names; use full names for ambiguous teams. Includes playoffs and marks simulated results. New keep-stats archives preserve fixture history; older archives without it are shown as unavailable |
| `/handover @manager` | `/transfermatch` | Playing tournament owner/co-owner offers temporary team control to another registered owner/co-owner of that team. Also accepts a Telegram ID or reply. Receiver taps Accept within 60 seconds; Decline/Cancel leave control unchanged. Score, XI, stats and remaining turn time are preserved. Use in the live match chat; finish an active Super Over first |
| `/cricinfo` | `/statsweb` `/recordsweb` | Open the cricket website: live scores, fixtures, news, team/player profiles, tables, records, Stats explorer and ground/pitch analysis |
| `/seasons [competition] [\| player]` | — | 🏟 **League Seasons**: every season of a competition — champions, runners-up, Orange & Purple Caps, the running season's stage — with a card per season (its top batters and bowlers), **all-time** boards (runs, wickets, sixes, highest score, best figures, average, titles), and `/seasons <player>` for one player season by season |
| `/tournamentstats` | — | Tournament stat leaderboards (top 25, ranks 11+ behind a tap), including current and all-season POTM |
| `/tpotm [#ID] [all or player name]` | — | POTM leaders for current or selected season; all linked seasons with `all`; individual season breakdown by name |
| `/fieldingstats` | — | Six fielding leaderboards: Golden Hands, Butter Fingers, Luckiest Batter, Unluckiest Bowler, Safe Hands and Costliest Drop. Current season default; `\| Career` or `\| S6` selects history. Owner-only navigation and Close. |
| `/tourevidence [#ID] category` | — | Recorded batting positions, Impact Player, simulated fights, ratings, hands, overs, first balls, managers, toss, qualification history and fair-play evidence. See [the evidence guide](docs/tournament-evidence.md). |
| `/cmuleaderboard` | `/leaderboard` `/lb` `/top` | The global leaderboard |
| `/h2h` | `/headtohead` | Head-to-head record vs another player |
| `/rank` | `/myrank` `/elo` | Your ranked rating, division and ladder position 📈 |
| `/ranked` | `/ladder` `/rladder` | This season's ranked ladder |
| `/rivalry` | `/rivalries` `/rival` | Your rivalries, or the series with one player ⚔️ |
| `/halloffame` | `/hof` `/records` | All-time records — top scores, best figures, streaks 🏛️ |
| `/lastmatch` | `/lm` | Your last completed match |
| `/lastscorecard` | `/lsc` `/scorecard` | Re-send this chat's last scorecard images |
| `/recentmatches` 💬 | `/recent` `/matches` | Your recent matches |
| `/pitchstats` | `/pstats` `/ps` | Bat or bowl first on each pitch, going by real results, and the totals that win there. Add a pitch, `approaches`, `lp`/`cl` or a length (`t10`, `odi`) |
| `/botstatus` | `/bstatus` `/ping` | Bot ping, uptime and live health |

Use commas to compare values within a filter and pipes to combine filters. Both player commands accept results (Win, Loss, Tie, No Result), pitch names, and phases (Powerplay, Middle, Death, All Phases). Phase stats use saved deliveries. The report flags missing match data.

- `/statstour Virat Kohli | Loss, Won` compares his numbers in losses and wins.
- `/statstour Virat | Loss | Green | Power Play` shows his powerplay numbers on Green pitches in matches his team lost.
- `/seasons IPL | Virat Kohli | Green | All Phases` shows the split across the IPL's seasons. Use `/seasons Virat Kohli | Green` when the player matches one competition.

## 8. Play a match

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/letsplay` | `/lp` | 20-over match with your own roster — reply or tag to invite. Add a length for anything from 1 to 50 overs (`/lp 50`, `/lp ODI`); 21 overs or more plays as an ODI |
| `/lpmulti` | `/lpm` `/letsplaymulti` | **Lets Play Multi** — your own roster vs a league team. `/lpmulti 30` sets the length (1–50 overs; 21+ is an ODI). `/lpmulti AI`: you pick League → Team and the AI captains it. `/lpmulti @user` (or reply): they accept, pick League → Team and captain it. The league team's best XI is auto-picked. Unranked |
| `/playmatch` | `/pm` `/match` | Challenge another user to a match |
| `/cm` | — | Two-wicket challenge match |
| `/cdraft` 👥 | `/challengedraft` | Challenge Draft — both captains build an XI pick by pick, then play |
| `/3tc` 👥 | `/threetc` | **3-Team Cricket** — three captains in one match. Each team bats one innings of 6 overs (1–20) while the other two share the bowling, alternating overs; most runs wins. Join order is batting order, so there is no toss. Choose a shared Challenge League or bring your own squads. Ranked from 5 overs each. Replay three innings cards and the Match Summary with `/lsc` |
| `/3tcclassic` 👥 | `/3tc classic` | **3TC Classic** — three captains select eight players each. Two halves of 18 overs, with six overs against each opponent. Ranked when eligible. A two-way tie for gold goes to a Super Over. See all three teams with `/mi` and replay the four cards with `/lsc` |
| `/3tcresume` | `/r3tc` | Restore the current 3TC picker or break (any captain). Also works with `/rcl` and `/resume` |
| `/3tcend` | `/end3tc` | Abandon the 3TC match running in this chat (any captain) |
| `/test [30\|40\|50\|60] @user` | — | **Classic Test** — five days of 30, 40 (the usual), 50 or 60 overs with your own XI, played a spell at a time: two bowlers and a secret plan against a batting tempo. New balls, weather, nightwatchman, declarations, follow-on, and a draw when time runs out. Counts for the monthly table. Like every Test, it has a live scorecard in the Mini App: 📊 View Match |
| `/ctest [30\|40\|50\|60] @user` | — | The same Classic Test with **league teams**: the host picks the league |
| `/mtest [5\|10\|20] @user` | — | **Mini Test Championship** — two innings each with your own XI: Mini (5 overs, 5 wickets), Major (10, 7) or Grand (20, 10). The last innings gets every over left. Declare, enforce the follow-on, or play for the draw. Counts for the monthly table |
| `/cmtest [5\|10\|20] @user` | — | The same short Test with **league teams**: the host picks the league |
| `/mtest final` | — | Play the month's **Grand Final** (the top two only, within 7 days) |
| `/declare` | — | Close your Test innings, between overs or spells |
| `/mtctable [champions]` | — | Test Championship table by share of points won, or past holders of the Mace |
| `/mtcrank` | — | The Test ladder and divisions, separate from `/rank` |
| `/mtcstats [player]` | — | Leading Test run scorers and wicket takers, or one player's Test career |
| `/mtchonours [ground]` | — | Honours Boards: the great Test innings and spells, by ground |
| `/sim` | `/simmatch` | Simulate a full match instantly — T10, ISPL street cricket, T20, any length from 1 to 50 overs (21+ plays as an ODI), ODI or a 5-day Test |
| `/wpm` | — | Match lobby up to 20 overs (Mini App) — tag/reply to invite |
| `/vsbot` | `/vsb` | Play a bot opponent in chat |
| `/wpmbot` | `/wpmb` | Play a bot opponent in the Mini App |
| `/lpbot` | `/lpb` `/letsplaybot` | Unranked Lets Play practice vs the bot — `/lpbot chat` plays it here, `/lpbot app` in the Mini App (remembered); pick your new batsman after a wicket |
| `/ispl` | `/streetcricket` | **ISPL street cricket T10** — 10 overs, 2 an over per bowler, with the 50-50 over, 1-2 tape-ball overs, 9 street runs and your own power-play. Challenge a player with your own roster |
| `/isplbot` | `/isplb` | Unranked ISPL street-cricket practice vs the bot — `/isplbot chat` plays it here, `/isplbot app` in the Mini App |
| `/isplrank` | `/streetrank` · `/isplladder` | **The ISPL street ladder** — your street rating, division, nines and 50-50 record. `/isplrank board` shows the season's table, `/isplrank @user` somebody else's card. A street T10 is a different game, so it has a ladder of its own; an ISPL match rates on this **and** on `/rank` |
| `/isplstats` | `/streetstats` · `/ispl9` | **The street leaderboards** — nines hit, 50-50 overs defended and tape-ball specialists. `/isplstats tape`, `/isplstats fifty50`, `/isplstats mine` for your own squads, or `/isplstats <player>` for one cricketer's street record |
| `/ispltour` | `/isplfixtures` | **ISPL tournaments** — the official street competition, with `/ispltourtable` and `/ispltourstats` for its standings. Admins create one on the website against the ISPL league; every fixture is a ten-over street match |
| `/ciplbot` | `/ciplb` `/challengeiplbot` | Unranked league practice vs the bot — add `chat` or `app` (e.g. `/ciplbot bbl app`) to choose where it is played; pick your new batsman after a wicket |
| `/botvsbot` | `/bvb` | Configure a bot-versus-bot match |
| `/botmatch` | `/spectate` | Spectate a bot-versus-bot match |
| `/pbo` | `/bowlout` | Start a standalone player bowl-out |
| `/superover` | `/pso` | Unranked Super Over against a friend: tag/reply to invite, choose 3 batters and 1 bowler from your Playing XI. No ranked points, regular rewards or career stats. `/superover cancel` ends it without a fine |
| `/impact` | `/ip` | Open the Impact Player picker mid-match (IPL rule: an overseas ✈️ sub only while your XI is under the overseas cap). ISPL has it too; Tests don't |
| `/concussion` | `/medicalsub` | Reopen a tournament medical pause; choose one legal like-for-like reserve per team per match, separate from Impact Player |
| `/resume` | `/r` | Resume your active match if the buttons disappear — works exactly like `/rcl` (incl. `/resume <MatchId>`). If the match was paused, it continues it |
| `/rcl` | `/resumecl` | Resume a stuck Challenge League, Lets Play, ISPL, Test, Live Event or 3-Team Cricket match. Use `/rcl <MatchId>` for a regular match or pass the Live Event match token. Regular matches have a five-second resume cooldown. |
| `/pause` | `/pausematch` | Pause a live Challenge League, Lets Play, ISPL or Test match (tournament fixtures too, but not the Test Grand Final) and save it exactly where it is — the chat is free and nobody is on the clock ⏸️ |
| `/continue` | `/unpause` | Carry on a saved match from the very ball it stopped on — `/continue <MatchId>`, in any group; the other captain taps ✅ Ready first (a bot match resumes at once) |
| `/saved` | `/savedmatches` | Your paused, cleared, timed-out and forfeited matches. ODI Approach pauses after three unanswered inactivity warnings. Forfeits are marked admin restore only. |
| `/restorematch #123` | — | Bot admins can continue a saved forfeit from its stopped position. Play resumes in the original chat or Mini App under a new unranked match ID. The original match holds the official result and any fines. |
| `/playapp` | `/appmode` | Move the live match to the Mini App: each captain picks privately, and neither side's plans are shown — not to the opponent, not in the chat 📱 |
| `/playchat` | `/chatmode` | Move the live match back to the chat buttons 💬 |
| `/endmatch` | `/em` | Request to end your active match (a fine applies) |
| `/matchinfo` | `/mi` | Live match info — striker, bowler, score, target |
| `/clearmatches` | `/clearmatch` | Group admins or bot admins only: preview the exact match/setup counts, then confirm within 2 minutes. Clears only this chat after backing it up; a Challenge League / Lets Play match can also use `/continue` |
| `/controlhistory [Telegram user ID]` | — | Your latest 10 pause/clear records, timestamps, chat IDs, outcomes and Elo deductions. Bot admins can inspect another user by ID |
| `/undoclear <action ID>` | — | Group/bot admins: restore an accidental clear within 10 minutes, provided the chat and fixtures have not been reused. Usage and Elo deductions remain |
| `/controlaccess <Telegram user ID> block\|unblock` | — | Bot admins: revoke or restore a user's pause/clear access |

`/pause` (including `/pausematch`) and `/clearmatches` (including `/clearmatch`) share **5 successful actions per user across all chats in a rolling 24-hour window**, including admins. Each successful command deducts **5 ranked/Elo points from the caller only**, even when it clears multiple matches. A **60-second cooldown** applies between these commands. Previews, cancellations, empty chats and failed actions do not consume allowance or deduct Elo. Pausing is limited to a match captain or bot admin in the match's current chat. A successful action has a permanent audit record; pending reservations count toward the limit while processing. Automatic timeout saves are excluded.
| `/cltour` | `/cltours` | Challenge League Tour — best-of series vs a friend |
| `/cmtours` | `/createtour` | Create a tournament |
| `/mytours` | `/tours` | View your tournaments |

### Ranked ladder, rivalries & highlights

* **Ranked ladder** — every completed match between two players (Lets Play,
  CIPL / Challenge League, `/playmatch`, `/wpm`, Super Over and bowl-out
  finishes) moves both captains' skill rating. Beating a stronger opponent pays
  more than beating a weaker one; a tie pulls the two ratings together. The
  first 10 matches are placement matches with bigger swings. Divisions:
  🥉 Bronze · 🥈 Silver 1050 · 🥇 Gold 1150 · 🔷 Platinum 1250 · 💎 Diamond 1350
  · 👑 Legend 1450. The ladder runs on the monthly season: at month end everyone
  with 5+ ranked matches is paid by division (Silver 1,000 coins → Legend
  20,000 coins + 10 💎), and ratings reset halfway back to 1000. The same pair
  can only move each other's rating 3 times a UTC day. Matches vs the bot and
  "won't count" mismatches are never rated.
* **Rivalries** — after 5 meetings, two players become a named rivalry. The
  result card then shows the series score after every match, each rivalry win
  pays +250 coins, and the series is played in rounds of 5: the side that wins
  more of a round gets +3,000 coins and +2 💎. Old matches count, so a pair with
  history is a rivalry straight away. Bonuses and rounds only count matches of
  5+ overs, up to 3 per pair per UTC day; the series score counts every match.
* **Match highlights** — after every Lets Play / Challenge League match, the
  chat gets a short reel of the 3–5 biggest moments (wickets of set batters,
  fifties and hundreds, bowling hauls, sixes, big overs, maidens and swings in
  the chase), plus the *moment of the match*.
* **Weather and dew during the match** — Lets Play and Challenge League matches
  now have conditions that change as the match goes on: cloud rolls in or
  clears, the wind can pick up, and on a night match the dew *builds* — it
  arrives late in the first innings or during the chase, up to the level the
  Pitch Report forecast. Each change is announced in the over summary; the
  approach card both captains pick from shows the pitch type. There is **no
  rain**: nothing stops play, shortens an innings or sets a DLS target.
* **Custom overs, 1–50** — `/letsplay 5 @user`, `/cipl 6` or `/cipl 50 @user`
  plays whatever length you ask for. **1–20 overs** is a T20-engine match,
  exactly as before. **21–50 overs is an ODI**: the match runs on the measured
  ODI engine, so the powerplay is the first fifth of the innings, the death the
  last fifth, each bowler gets a fifth of the overs (ten in a 50-over game, six
  in a 30), the part-time cap stays at two overs, Impact Player is unavailable
  and a tie finishes level. Tournament fixtures, CL Tour matches and The Hundred
  leagues always play their full length. Matches under 5 overs still pay rewards
  and count for rivalries, but are not ranked.
* **ODI stats are separate** — every innings of 21 overs or more is recorded in
  the ODI career table, never mixed into the short-format record, so a 50-over
  hundred never flatters a T20 strike rate. See `/odistats`, `/odirecords`, and
  the 🥇 ODI button on `/stats` and `/gstats`.
* **ODI tournaments** — a tournament now plays the length it was created at.
  The admin panel's **List A (50 overs)** option (and any custom 1–50) reaches
  the match at last: 21 overs or more plays under ODI rules, so a 50-over World
  Cup is a 50-over World Cup. The Hundred leagues keep their own format.
* **Rain and DLS** — an ODI-rules match (21+ overs) can now be interrupted.
  Rain in the first innings shortens both and the target is set by DLS at the
  break; rain in the chase shortens it and revises the target. Each side always
  keeps at least 20 overs, so rain never washes a match out — and it only falls
  under a damp sky, roughly one ODI in thirty.

## 9. Challenge Leagues

League commands are **dynamic**: every active league answers to both
`/c<league>` and `/challenge<league>`. **Reply to the person you want to play,
or tag them** — `/cipl @rahul` works without a reply, as does a numeric
Telegram id or a tapped no-username mention.

Add a number for the length: `/cipl 6` plays a 6-over friendly and
**`/cipl 50 @rahul` plays a 50-over ODI**. Anything from **21 to 50 overs** is
an ODI — the full ODI engine with its phases and per-bowler quota scaled to the
length — and earns ODI career stats rather than short-format ones. Tournament,
CL Tour and The Hundred matches always play their full length, and a league
with a fixed non-T20 format (The Hundred) does not take a custom length.

| Command | What it does |
|---------|--------------|
| `/cipl` · `/challengeIPL` | Start an IPL challenge |
| `/cbbl` · `/challengeBBL` | Start a BBL challenge |
| `/cint` · `/challengeINT` | Start an international challenge |
| `/cispl` · `/challengeISPL` | **ISPL street cricket with league teams** — the host picks any Challenge Data league and a team, then the guest picks a team from the same league. Always 10 overs under the ISPL rules (50-50 over, tape-ball overs, 9 street runs, your own power-play) |
| `/c<league>` | Any extra league an admin has added on the website answers the same way |
| `/cmulti [overs\|100B]` | **Multi League** — the host picks a league, then a team from it; the guest does the same (e.g. MI vs Sydney Sixers). `/cmulti 10` plays 10 overs, `/cmulti 50` a 50-over ODI (21+ overs always is), `/cmulti 100B` plays The Hundred (`/cipl multi` still works). Admins choose which leagues appear with the **Include in Multi** tick on the website |

In **Challenge Data → League → Add Team** and **Team Settings**, both Primary color
and Secondary color accept typed hex codes beside the colour picker. For example,
enter `#1d4ed8` and `#facc15`; `1d4ed8` and shorthand `#abc` also work. The preview
and picker update as you type. Invalid codes are rejected without saving the team.

## 10. Lets Play Tournament

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/tourhelp` | `/thelp` `/tournamenthelp` | **Every tournament command on one card** — play, follow, stats, draft (admins also see the admin commands) 📖 |
| `/lptour` | `/lptplay` | Play your tournament fixture (counts as the official result) 🏆 |
| `/lpt` | `/lptournament` | Tournament front page — table, fixtures, teams 🏆 |
| `/lptable` | `/lptpoints` | Points table (P W L T · Pts · NRR) |
| `/lptfixtures` | `/lptfix` | This round's fixtures and the results so far, with *your* next matches pulled out — later rounds open as each round finishes |
| `/lptteams` | — | Who is in the tournament |
| `/lptstats` | — | Leaderboards — runs, wickets, sixes, average, economy (top 25) |

Admin commands for running one: [Appendix B](#appendix-b--admin--owner-commands).

## 11. Challenge League Tournament

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/tourhelp` | `/thelp` `/tournamenthelp` | Every tournament command on one card 📖 |
| `/ctour` | `/ctournament` | Tournament front page |
| `/cttable` | `/ctpoints` | Points table |
| `/ctfixtures` | `/ctfix` | The schedule, one round at a time — played matches struck through |
| `/ctteams` | — | The participating teams and who owns them |
| `/clsquad [league \| team]` | `/csquad` `/ctsquad` | Challenge League squad: player name, category, Overall, Bat and Bowl, plus the squad's average ratings. With no arguments, shows your tournament team or a picker; otherwise browse leagues or search any team |
| `/warmup` | `/warmups` | Warm-up matches of the tournament. To play yours, reply to the other owner with the tournament command and the word `warmup`, or with `/warmup`. They count for nothing |
| `/ctinjuries` | `/ctinjury` | Who is ruled out injured, and for how many more matches 🚑 |
| `/clsd` | `/clschedule` `/ctsd` | One team's schedule: standing, form, next matches, results |
| `/teamowner` | `/teamowners` `/towner` | Who owns and co-owns each team (all teams, or one by name) — names shown, nobody tagged |
| `/tagteam [#ID] <team>` | — | Any group member can call one team by name or abbreviation. Tags its registered managers and shows an open fixture when available. Repeat calls to the same team in the same chat have a one-minute cooldown |
| `/teamtourstats` | `/teamstour` `/myteamstats` `/tts` | A team's tournament by the numbers |
| `/mvp` | `/tourmvp` `/ctmvp` | Most Valuable Player — batting + bowling + wins + POTM |
| `/tteam` | `/tott` `/teamoftournament` | Team of the Tournament — the best XI so far, as cards 🌟 |
| `/tbracket` | `/bracket` | The playoff bracket as a picture 🏆 |
| `/thome <team> \| <stadium>` | `/homeground` | Team owners: set your home ground (from Stadium Data) 🏟️ |

### Parallel tournaments — each has its own commands

Each league can run one tournament at the same time as other leagues' tournaments.
Each one is played with its league's **tournament command** (set on the Challenge
Data page, e.g. `/tipl`). It also gets its own read-only commands. You can name each
one in the league's **Tournament commands** fields on the Challenge Data page, when you
add the league or later when you edit it. Any field left blank uses an automatic name
made from the tournament command plus a suffix:

| Automatic name (league command `/tipl`) | What it does |
|---------|--------------|
| `/tipl` | Reply to your opponent to play your fixture |
| `/tiplinfo` | That tournament's front page |
| `/tipltable` | Points table |
| `/tiplfixtures` | Fixtures |
| `/tiplteams` | Teams and owners |
| `/tiplinjuries` | Injuries |
| `/tiplstats` | Stat leaderboards |
| `/tiplmvp` | MVP table |
| `/tiplplayer <name>` | One player's tournament stats |

The general commands (`/ctour`, `/cttable`, `/ctfixtures`, `/ctteams`, `/ctinjuries`,
`/tournamentstats`, `/statstour`, `/mvp`) open the tournament directly when only one is
running. When several are running, they list each tournament's own commands.

## World T20 Championship

In the admin site, open **World T20 Championships** and create a championship with
a name and an unused command prefix such as `/wt20c`. Add teams with their logo,
colours, owner, co-owners and home stadium from Stadium Data. In **Co-owners**,
enter Telegram IDs or registered @usernames separated by commas. On each team card,
**Select a player to add** picks one player from the Player Data dropdown
(players already in that squad are disabled), the same quick-add as Challenge
Data; **Add several players by name** still takes one name per line and selects
the highest-rated active version of each. Every squad member has a **Remove**
button. Squads stay editable during the championship, not only before it
starts — add or remove players mid-tournament from the same controls. A team
that is in a live match must finish it before its squad changes, and a side in
a started championship must keep at least 11 members. Whole teams can still only
be added or removed before kickoff. Participating teams need at least 11 squad
members to start.

Use **Teams → Bulk teams and squads** to download a CSV or JSON template, import
teams and their squads, or export the current setup. CSV uses one row per
player, with the team name repeated. A row with a blank player name can set up
team details alone. JSON uses a list of player names inside each team. Supply an
owner by Telegram ID or registered @username for each new team. Use a quoted,
comma-separated `co_owner` value in CSV or a `co_owners` list in JSON. Imports match
existing teams by name, preserve blank details and add missing players. Finish
imports before starting the championship. Exports are available throughout.

In **Schedule**, select the participating teams, opponent count, series length
range, dates and minimum rest. Enter a range such as 3–5 or 4–7 matches. The
generator randomly varies individual series lengths as the calendar allows,
keeps the largest and smallest team match totals within five, and schedules
one match per day in IST.
Use **Regenerate schedule** to rebuild a draft with the current form settings.
During the league stage, **Regenerate upcoming series** updates dates and
lengths for untouched series and keeps the existing home and away pairings.
It schedules around retained series and their rest windows.
With 10 teams and six opponents, each team hosts three series and tours three
opponents. When an odd number of teams each requests an odd number of opponents,
one team plays one fewer series. Admins can edit or reorder future series, add
series, reschedule individual fixtures, record results or cancel fixtures.

In **Settings & commands**, set the points and optional series-win bonus before
starting. The defaults are two points for a win, one for a tie or no result, and
zero for a loss, forfeit loss or series-win bonus. Each finished league series
with a recorded result adds the configured bonus to both teams' PCT denominators.
Only the series winner earns it. For a three-match series with two points per
win and a one-point bonus, a 2–1 winner earns 5 out of 7 points.

Top-four semifinals pair seeds 1 and 4, and seeds 2 and 3. The winners meet in
the final. Set the semifinal and final formats independently to a single T20,
best of three, best of five, or five matches with every fixture played. Best-of
series close when a team clinches. Use **Schedule → Add decider** if a
postseason series finishes level. With semifinals off, the top two go directly
to the final, or select **No Final** to award the title to the table leader.
Set the semifinal deadline and the final's deadline in **Settings & commands**.
An explicitly configured neutral final uses its selected stadium. Other
matches use the assigned home team's ground. Choose **Home team chooses** to
give the home captain the pitch picker, even when the touring captain starts
the fixture, or **Random per match** to give each fixture its own pitch draw.

Reply to an owner or co-owner of the opposing team in a group with `/wt20c`.
Both teams must have the same next fixture, and it must be inside its playing
window. An overdue unplayed fixture can be rescheduled or resolved by an admin.
Championship commands send rich Telegram replies with an HTML fallback.

| Example command | What it does |
|-----------------|--------------|
| `/wt20c` · `/wt20cplay [fixture ID]` | Play the next fixture as a reply. Accepts a numeric fixture ID or a reference like `S1M1`. The bare command opens the overview when sent on its own |
| `/wt20cinfo` · `/wt20chelp` | Overview and command reference |
| `/wt20ctable` | PCT table, series bonus points and home/away series records |
| `/wt20cfixtures [team=ID]` | Expand a series to see match IDs, playing windows, statuses and results. Use Previous and Next to browse a long schedule |
| `/wt20cteamfix [team]` | Your team's fixtures. Supply a team name, short name or ID to look up another team |
| `/wtctoday [championship prefix]` · `/wt20c today [team]` | See matches opening or due today in IST. Owners and co-owners see their team's fixtures by default |
| `/wt20c deadline S1M1 YYYY-MM-DD [HH:MM]` 🔒 | Extend one scheduled or postponed match by its displayed reference or numeric ID. Date only means end of day in IST |
| `/matchremind today [championship prefix]` 🔒 | Preview reminders for pending matches opening or due today in IST. Accepts `YYYY-MM-DD` for another date. Confirm to post in the group and DM both teams' owners and co-owners |
| `/wt20cteams` | Teams, squad versions, owners and team IDs |
| `/wt20cseries [series ID]` | Tour results and Player of the Series |
| `/wt20c playoffs` | Semifinal and final bracket, fixtures and results |
| `/wt20cfinal` | Final format, fixtures and champion |
| `/wt20cstats [team=ID] [series=ID]` · `/wt20ctournamentstats` | Championship leaderboards. Grouped Batting, Bowling, Fielding and Performance categories with buttons; each board ranks the top 25 with the first ten open and ranks 11–25 behind a tap. Only the person who opened it can switch categories |
| `/wt20cstatstour <name> [team=ID] [series=ID]` · `/wt20cplayer <name>` | One player's complete figures in independently collapsible sections: batting, bowling, fielding, awards & performance, additional batting/bowling records, series-by-series and recent form |
| `/wt20cawards` | Championship award leaders and final awards |
| `/wt20cscorecard <fixture ID>` | Archived innings and player figures. Accepts a numeric fixture ID or a reference like `S1M1` |

`/wt20cstats` opens the category **leaderboards** and `/wt20cstatstour NAME` shows
one **player's** full figures — the same split as the Challenge League Tournament's
`/tournamentstats` and `/statstour`. Space-separated commands such as
`/wt20c teamfixtures`, `/wt20c table`, `/wt20c stats`, `/wt20c statstour NAME` and
`/wt20c scorecard 42` work too.

### Schedule availability

Each championship has a **Schedule availability** mode in the admin **Schedule**
tab. **Calendar-based** (the default, and what every existing championship keeps)
makes each league fixture playable only inside its own scheduled window.
**Publish & open all league fixtures** switches to **open sequential** mode: every
league fixture is open at once, but each team still progresses series by series
and match by match — only its current series' next unplayed match is playable, and
only when both teams are ready. In open mode a shared league-stage deadline applies
to every league fixture (set explicitly, or inherited from the league end date);
the postseason keeps its own openings and deadlines. Fixtures that are not yet
playable show a precise reason — *Locked — Previous Match*, *Locked — Previous
Series*, *Waiting for Opponent*, *Scheduled — Opens Later* or *Postponed — Deadline
Passed* — with the blocking fixture or team. Publishing does not start the
championship and does not bypass squad or stadium checks; those still run when a
match is set up. Original fixture dates and IDs are kept for history, so the mode
can be switched back.

## 12. Tournament Draft

A draft is a group event; these run in the chat the draft is bound to.

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/pick` 👥 | `/pk` `/dpick` | Make your pick when you're on the clock 🎯 |
| `/dboard` 👥 | `/draftboard` | The live draft board |
| `/dsquad` 👥 | `/myteam` | A team's drafted squad |
| `/dqueue` 👥 | `/dq` | Your auto-pick wishlist — used if your clock runs out |
| `/dsearch` 👥 | `/dfind` `/dpool` | Browse the pool: who is still available |
| `/dtrade` 👥 | `/dswap` | Trade players with another franchise once the draft is done |
| `/dtrades` 👥 | `/dtradelog` | The trade log |
| `/dtradecancel` 👥 | `/dtradex` | Cancel a trade offer you made |

## 13. Franchise Auction

These commands now run in the **dedicated Franchise Auction bot**. The original
cricket bot redirects old auction commands; its other games continue as before.
The auction website keeps all its features and uses the same database.
Use `/commands` in the new bot to search every command and alias.
An auction is a group event; these run in the chat the auction is bound to.

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/bid` 👥 | `/bd` · `.bid` | Bid for the player on the block — bare `/bid` is the next minimum. Or tap the buttons under the newest bid message (💼 My Purse / 📊 Status are private popups) |
| `/aboard` 👥 | `/auctionboard` | The live auction board, with quick-bid buttons |
| `/aleaderboard` 👥 | `/alb` · `.lb` | Franchises ranked by spend, with each one's top buy |
| `/amybids` 👥 | `/amybidhistory` · `.mybids` | Your franchise's bid history — won, lost, live |
| `/apurse` 👥 | `/apurses` | Every purse, or one franchise's squad |
| `/artm` 👥 | `/rtm` | Answer a Right To Match on your former player |
| `/ainfo` 👥 | `/amenu` | Where the auction stands, with shortcuts to auction views |
| `/asets [page]` 👥 | — | Every set in running order, numbered — tap one for its first few players, or press its number for the whole set |
| `/anextset` 👥 | — | The next set's players |
| `/anextplayer` 👥 | `/anextplayers` | Who comes to the block next |
| `/asquad [team]` 👥 | `/amysquad` | Full squad by category, with explicit player categories, Overall/Bat/Bowl, squad average ratings, edition, price and purse |
| `/ateamsummary [team]` 👥 | `/asummary` · `/asquad all` | All-team purse overview and full categorized squads, limits, shortages and max bids |
| `/asearch <player>` 👥 | — | Find a player's sale price, team, status and set. Try `/asearch Bumrah` |
| `/asoldlist` 👥 | — | Every player sold, set by set |
| `/aunsoldlist` 👥 | — | The ⚡ Unsold / Accelerated set |
| `/aretained` 👥 | `/allretained` | Every franchise's retained players — one tap-to-expand list per team, with its retention count and RTM cards |
| `/atrade <team>` 👥 | `.trade` | IPL-style trade — tick your 📤 Trade out and their 📥 Trade in, add cash, send; the other side accepts, rejects or counters. Works before, during and after the auction, and mid-season |
| `/atrades` 👥 | `/atradelog` · `.trades` | The trade log and the open offers |
| `/atradehelp` 👥 | `/tradehelp` · `.tradehelp` | The full trade guide — the money rule, the four windows, step by step, approval — and every trade command |
| `/atradecash <amount>` 👥 | — | Cash on your open offer (`-2` = they pay you ₹2 Cr) |
| `/atradecancel` 👥 | — | Call off your offer, or turn down one made to you |
| `/atradeblock` 👥 | `/atblock` · `.tradeblock` | The trade block; `add <player> \| note` / `remove <player>` for your own |
| `/atraderules` · `/atradewindow` · `/atradedeadline` | — | Admin: the trade rules, the master switch, the mid-season deadline |
| `/atradeapprove` · `/atradeveto` · `/atradeundo` | — | **Bot owner / bot admin only**: sign off, stop, or reverse a trade |

**In a Franchise Draft**, before the draft starts, `/atrade <team>` swaps
players from the previous squads, one for one, while Trade & Retain is open.
Owners and co-owners use it; each button shows rating and price, and the other
side answers with the buttons in the group. `/atrade` alone lists your previous
squad with prices. `/draftroom` (`/droom`) opens the Draft Room Mini App.

Before retention closes, `/atrade` also lists unretained players from the rest
of each team's previous squad as **retention rights**. The buyer can retain
them at the configured price and limits; trading rights itself is not a signing.
Released traded players stay in the open pool and do not return to their old
team's retention list.

Every new player is announced with his **player card** and a fresh **pinned
board**; bids are announced as one short line per burst.

### Auction Intelligence — stats & scouting

Read-only CMU intelligence for the player on the block (or any player you name).
Each command is gated by an admin toggle on the auction: the stats commands and
the board's 📊 Stats button need **Historical CMU stats**; the scouting commands
need **Scouting & valuation**. With a module off, its commands do not appear.
See [`docs/auction-intelligence.md`](docs/auction-intelligence.md). Omitting the
name uses the current on-block player. A player with no record shows *No CMU
historical record available* — never invented numbers; scouting reads on a thin
record are clearly marked *estimate*, and nothing here is a bid instruction.

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/astats [player] [season]` 👥 | `/aplayerstats` | Stat card as rich tables — **SEASON STATS** (the admin's featured competitions, or all) + **TOTAL CMU STATS**; role-appropriate (batting for batsmen, bowling for bowlers, both for all-rounders). A named season shows that season's lines |
| `/aform [player]` 👥 | — | The player's most recent recorded performances |
| `/acompare <player1>, <player2>` 👥 | — | Side-by-side verified career comparison |
| `/ahistory [player]` 👥 | `/aplayerhistory` | Previous auction prices and franchises for the player |
| `/ascout [player]` 👥 | `/ascouting` | Scouting read: fair value, value index, recent form, consistency, rating-vs-record, risk, 💎 hidden-gem flag. Requires **Scouting & valuation** enabled; advisory only, never a bid target |
| `/avaluation [player]` 👥 | `/avalue` | Estimated fair value (rating anchor blended with past sale prices) and the player's past auctions |
| `/aalternatives [player]` 👥 | `/aalts` | Similar players by role and rating — those still available in this auction first |
| `/myauction` 👥 | `/amyauction` | Your **private** franchise dashboard: purse left/spent, max legal bid now, squad size, average OVR, overseas, and the top need. Requires **Franchise dashboard** enabled; owner/co-owner only |
| `/aneed` 👥 | `/aneeds` | What your franchise still has to buy to meet every rule, plus a role-shape table |
| `/abestxi` 👥 | — | Your best XI by OVR from the current squad (analytical read, not a team sheet) |
| `/atarget [add\|remove\|note\|max\|clear …]` 👥 | `/atargets` | Your **private** target list — planning notes + a personal max-bid hint. Requires **Strategy room** enabled; owner-only; never bids or feeds auto-picks (that's `/ashortlist`) |
| `/aanalytics` 👥 | `/aanalysis` | Auction analytics: spend leaderboard, priciest buys, average price by role. Requires **Analytics** enabled; public auction info |
| `/arecords` 👥 | — | Auction records: most-contested lots (live bid counts) and best-value buys (rating per lakh). Requires **Analytics** enabled |
| `/apredict <amount>` 👥 | — | Spectator game: guess the on-block lot's price. Requires **Spectator predictions** enabled; cosmetic points only — never affects the auction |
| `/apredictors` 👥 | `/aguessboard` | Spectator prediction leaderboard (closest guesses win). Requires **Spectator predictions** enabled |
| `/agrades` 👥 | `/agrade` | Post-auction analytical A–F grade per franchise (strength vs. field + rules met; not a real-quality verdict). Requires **Post-auction** enabled; after the auction finishes |
| `/arecap` 👥 | — | Post-auction recap: total spend, headline buys and each squad. Requires **Post-auction** enabled |

**Smart chat** (admin enables **Smart chat**): in an auction group you can just type
informational questions and the bot answers from the readers above — `stats <player>`,
`compare <a> and <b>`, `who bought <player>`, `who is next`, `my purse`, `my squad`. It
only answers these exact shapes and ignores everything else. **Bidding is always
explicit** — free text never places a bid; use `/bid` or the buttons.

## 13a. RCPL Auction League

**Group multiplayer.** Send `/rcpl`, select a Challenge League and let each
manager claim a franchise. The host starts a 45-second countdown and AI
managers take any open teams. Each franchise starts with ₹120 Cr.

- Send `/rcplbid` in the group or tap the quoted price. Each accepted bid resets
  the 30-second clock. The board shows the high bid and calls going once and
  going twice before the hammer.
- Use `/auction` to bring up the live board, purses and squads. The bot pins
  the board when it has permission and posts each sold or unsold result.
- The host can pause, resume or end the auction. Eligible unsold players can
  return for one accelerated round. Ending early honours the high bid and
  fills any gaps in the squads.
- During the season, reply to another manager with `/rcpl play` to open the
  scheduled fixture between your claimed franchises. Both managers must be
  ready before the toss and Playing XI selection.
- Send `/rcpl play` directly when your fixture is against AI. The bot controls
  the opposition using its auction squad. AI-only fixtures simulate automatically.

**Solo career.** Send `/rcpl` in a private chat with the bot to run one
franchise against the AI for a season.

1. **Pick your franchise** — `/rcpl IPL` (any league's name) goes straight to
   its teams; plain `/rcpl` lists the leagues. Choose whether the AI retains
   players and how hard its captaincy is (Easy / Normal / Hard). Starting a
   career costs a **100 💎 entry fee**, paid when you tap ✅ Start career. You
   can have one career at a time — finish or discard it before starting another.
2. **Retention** — keep up to 3 of your own players: slot 1 costs ₹18 Cr,
   slot 2 ₹14 Cr, slot 3 ₹10 Cr. With AI retentions on, each AI side keeps up
   to 3 of its stars (players in the league's top 20% by rating). A side that
   keeps 2 or fewer gets one 🔁 **Right To Match** card for its former players.
   RTM works as at IPL 2025: when the former side calls it, the buyer gets
   **one final raise**, then the former side matches that price or lets him go
   (with buttons whichever side of it you are on).
3. **Auction** — every purse starts at **₹120 Cr**. The players come in
   automatic sets: ⭐ Marquee (91+), then rating bands by role (Batsmen 90–87,
   All-rounders 90–87, Wicket-keepers 90–87, Bowlers 90–87, then 86–83, …),
   then 🌱 Emerging, then one ⚡ Accelerated round — as at the IPL, only the
   unsold players the franchises **nominate** come back (the AI nominates by
   need; you tick up to 8 from a list). Bidding goes
   **bid by bid**: after every AI raise it is your call — **Bid** (the next
   step), **🚀 Jump** (₹50 L higher, ₹1 Cr from ₹5 Cr up) or **Pass**, 20
   seconds each. Tap **⚡ Fast** to let the AI sides settle among themselves
   first, **⏭ Skip player** to have the player decided at once, or **⏸ Pause**
   to stop the clock until you resume. The card calls 🔔 "Going once…" and
   "Going twice…" as your clock runs down.
   **Prices follow rating**: every player has a fair price that rises with
   each OVR point (shown on the card as 💡 fair value), scaled so the league's
   money is spent — base prices climb the same ladder (₹30 L up to ₹2 Cr). An
   AI side pays that fair price moved only a little by its needs, personality
   and purse, so a better player goes for more: typically ₹20 Cr+ for 96+,
   ₹13 Cr for 90–92, ₹6 Cr for 84–86, under ₹3 Cr below 80. AI purses usually
   end the auction with ₹4 Cr or less. 📰 **Headlines** report records,
   bidding wars, steals, RTM calls, purses running dry and set wrap-ups (in the
   "Meanwhile…" updates, after a sim, and from the 📰 button). Each franchise has a personality (Aggressive,
   Balanced, Thrifty, Moneyball), chases the roles it still needs, always
   keeps enough to finish a legal squad, and never leaves another side short
   of a role it still has to fill. Nobody pays more than the IPL record, ₹27 Cr.
4. **Squad rules** — at least 4 BAT, 4 BOWL, 1 WK and 2 AR; at most 18
   players and 8 overseas. A squad still short when the auction ends is
   topped up from the unsold players at base price.
5. **Trade window** — opens after the auction and closes when your first
   match starts. The AI sides trade among themselves to even the league out
   (shown as trade news: the strongest and weakest XIs swap same-role players,
   at most three trades), and now and then an AI side approaches you with a fair
   swap — ✅ accept or ❌ reject. You may propose up to 2 one-for-one swaps of
   your own (`/altrade`); the AI only agrees to fair ones, and both squads must
   stay legal.
6. **Season** — everyone plays everyone once, then the IPL playoffs
   (Qualifier 1: 1 v 2, Eliminator: 3 v 4, Qualifier 2, Final). Every
   franchise has a home ground (the IPL's own grounds for an India league);
   each match is played at the hosts' ground on a **pitch drawn at random**
   when the season is scheduled — nobody picks it. Your matches are played
   ball by ball (20 overs, the /ciplbot flow — Playing XI, toss, Impact
   Player); the AI-vs-AI matches are simulated instantly. AI sides field
   **4 BAT · 1 WK · 3 AR · 3 BOWL**, batting order by batting rating. Points
   table with NRR, last-five form and ✅Q / ❌E marks; full tournament stats;
   a season awards ceremony (Orange Cap, Purple Cap, MVP, Most Sixes, Emerging
   Player, Team of the Tournament) and a 🖼 **season summary card** (image).
   The AI reads the pitch: on Dusty/Dry tracks its spinners get the bowling
   places, on Green/Bouncy ones its quicks (the fixture card gives a one-line
   pitch tip). **Form**: a player's last three matches against his role's
   average move him up to ±2 OVR (▲▲ ▲ ▼ ▼▼ in `/alsquad`). **Injuries**: now
   and then a player who took the field is out for one or two matches (team
   news on the fixture card); a side that can't field a legal XI signs an
   unsold replacement at base price.
7. **Career** — at season's end, **▶️ Start Season N+1** (100 💎 again). Every
   franchise's squad from last season becomes its own team for retentions and
   RTM, unsigned players return to the pool, ratings move by last season's
   performance (top MVPs +1/+2, flops −1, never more than ±2), and your career
   record (titles, finals, playoffs, wins) carries on. Finished seasons go into
   the 🏛 **Hall of Fame** (`/alhof`): most titles, most finals, best win %
   (3+ seasons) and biggest buys.

Matches are unranked practice. The **season** pays: champions 25,000 coins
+ 15 💎, runners-up 10,000 + 5 💎, playoffs 4,000 coins — once per career, at
most one paid season every 48 hours, and not if you conceded a match.

❓ Need help? Join @Cmugames or ask admin @lost_in_space14.

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/rcpl [league]` | `/auctionleague` `/al` | Open multiplayer in a group or your solo career in a DM. Use `/rcpl IPL` to select the league directly. |
| `/rcpl help` | `/alhelp` `/rcplhelp` | The full Auction League guide — rules, buttons, rewards and commands. Works in groups too, and from the ❓ Help button |
| `/skipplayer` 💬 | — | Decide the player on the block at once — your side bids on autopilot, and you see who bought him |
| `/alpause` 💬 | — | Pause the auction: no clock, nothing moves |
| `/alresume` 💬 | — | Carry on a paused auction |
| `/simset [n]` 💬 | — | Simulate the rest of the live set (your side bids on autopilot), or every set up to set *n* — you get who went where |
| `/simtolast` 💬 | `/alsim` | Simulate the whole rest of the auction — one list per team of who they bought and for how much |
| `/alsets` 💬 | — | The auction's sets in order, done / live / queued |
| `/alsquad` 💬 | — | Your squad, purse and what the rules still need |
| `/alpurse` 💬 | — | Every franchise's purse, squad size and RTM cards |
| `/alplay` 💬 | — | Simulate the other matches up to your next fixture, then play it (or concede) |
| `/altable` 💬 | — | Points table with NRR |
| `/alfixtures` 💬 | — | Your fixtures and results, and the playoffs |
| `/alstats` 💬 | — | Tournament stats: Orange & Purple Cap, MVP, most 6s, best strike rate, economy, top scores, best figures, team totals, your squad |
| `/altrade` 💬 | — | The pre-season trade window: AI offers to answer, and your own swap proposals |
| `/alcard` 💬 | — | Your last finished season's summary card (image) |
| `/alhof` | `/rcplhof` | The Auction League Hall of Fame — titles, finals, win %, biggest buys. Works in groups too |
| `/alquit` 💬 | `/aldiscard` | Discard your career (the entry fee is not refunded) — needed before starting a new one |

## 14. Fantasy league

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/fantasy` | `/fl` | Open the weekly fantasy cricket league |
| `/myfantasy` | `/mfl` | Your fantasy squad and points |
| `/fantasyleaderboard` | `/flb` | Fantasy league leaderboard |
| `/fantasystats` | `/fstats` | Top fantasy scorers this week |
| `/fantasyguide` | `/fguide` | Fantasy rules and commands |

## 15. Mini games & social games

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/catch` | — | Catch coins using your purse |
| `/bal` | — | Your catch-game balance |
| `/lucky7` | — | Bet on two dice summing below / above / exactly 7 |
| `/powerplay` | `/pp` | Crash game — cash out before the multiplier crashes |
| `/score21` | `/s21` | Blackjack against the dealer |
| `/unscramble` 👥 | `/u` | Create an Unscramble Player lobby |
| `/ju` 👥 | — | Join the Unscramble lobby |
| `/su` 👥 | — | Start the Unscramble game (host only) |
| `/eu` 👥 | — | Leave the Unscramble lobby |
| `/cu` 👥 | — | Cancel the Unscramble lobby (host only) |
| `/wordchase [cricket\|bot]` 👥 | `/wc` | Start Word Chase with mixed answers, or choose cricket or CCM26 Bot answers only |
| `/endchase` 👥 | `/ewc` | End Word Chase and show the top scores (current host only) |
| `/bluff` 👥 | — | Cricket trivia bluff duel — reply to your opponent |
| `/mole` 👥 | — | Mole Hunt social deduction game |
| `/cartel` 👥 | — | Cricket Cartel multi-role deduction game |

Word Chase sends the host a secret answer by DM and shows the category and word lengths in the group. Players reply to the round message with their guesses. The first player to guess correctly earns one point and becomes the next host. If the winner can't receive DMs, the current host stays on when possible.

## 16. Quests, achievements & referrals

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/myquest` | `/mq` `/quests` | View and claim daily + monthly quest rewards |
| `/achievements` | `/ach` `/badges` | Your achievements |
| `/invite` | `/ref` `/refer` `/share` | Invite friends and view referrals |

## 17. Help & support

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/howto` | `/help` `/guide` | The interactive help guide |
| `/matchhelp` | `/mhelp` `/howtoplay` | How to play Lets Play & CIPL — the Approach game |
| `/matchguide` | `/mguide` `/fullguide` `/matchtypes` | 📘 The complete match & tournament guide as a file — `/matchguide` sends Markdown, `/matchguide pdf` the PDF, `/matchguide <topic>` (e.g. `letsplay`, `sim`, `lptour`) shows one part in chat, `/matchguide topics` lists them all |
| `/chemhelp` | `/chemguide` | How Team Chemistry works |
| `/fantasyguide` | `/fguide` | How fantasy works |
| `/pitchstats` | `/pstats` `/ps` | What each pitch does to the numbers |
| `/report` | — | Send feedback or report an issue to the admins |
| `/feedback` | `/fb` | Send feedback or a bug report |
| `/ewm` 👥 | — | Enable welcome messages for this chat (group admins) |
| `/dwm` 👥 | — | Disable welcome messages for this chat (group admins) |

## 18. Mini App

| Command | Aliases | What it does |
|---------|---------|--------------|
| `/app` | — | Open the Cricket Simulator Mini App |
| `/ipl160` | `/16o` `/iplsim` | Open the 16-0 IPL season simulator (Mini App) |
| `/wpm` | — | Match lobby up to 20 overs in the Mini App |
| `/wpmbot` | `/wpmb` | Play a bot in the Mini App |

---

# Appendix A — Usage examples, command by command

Everything in `<angle brackets>` is yours to fill in. Everything in
`[square brackets]` is optional.

## A1 · Account & rewards

| Usage | Example |
|-------|---------|
| `/start` | `/start` |
| `/debut` | `/debut` |
| `/claim` | `/claim` |
| `/daily` | `/daily` |
| `/gspin` | `/gspin` |
| `/redeem <CODE>` | `/redeem WELCOME100` |
| `/coins2gems <coins>` | `/coins2gems 5000` |
| `/membership` | `/membership` |
| `/notifications` | `/notifications` |

## A2 · Squad & roster

| Usage | Example |
|-------|---------|
| `/myroster` | `/myroster` |
| `/playerinfo <player name>` | `/playerinfo Virat Kohli` |
| `/searchpl <player name>` | `/searchpl kohli` |
| `/searchovr <rating>` | `/searchovr 88` |
| `/buypl <player name>` — opens the card even with a full roster; the Buy button shows 🔒 until you release a player, then turns back into Buy when tapped | `/buypl Jasprit Bumrah` |
| `/releasepl <name>` · `/releasepl <position>` | `/releasepl 14` |
| `/releasemultiple <from> <to>` | `/releasemultiple 20 30` |
| `/trade @username` | `/trade @rahul` |
| `/owners <player name>` | `/owners Virat Kohli` |
| `/teamname <name>` | `/teamname Delhi Dynamos` |
| `/cmucareer` | `/cmucareer` |
| `/cmuchange` | `/cmuchange` |

## A3 · Playing XI

| Usage | Example |
|-------|---------|
| `/playingxi` | `/playingxi` |
| `/ximage` | `/ximage` |
| `/autobuild` | `/autobuild` |
| `/swap <pos1> <pos2>` | `/swap 3 7` |
| `/setbo <from> <to>` | `/sbo 2 11` |
| `/setcaptain <player name>` | `/setcaptain Rohit Sharma` |
| `/cmuchem` | `/cmuchem` |
| `/change <out> <in>` | `/change 2 13` |

## A4 · Traits

| Usage | Example |
|-------|---------|
| `/traits` | `/traits` |
| `/traitlist [category]` | `/traitlist batting` |
| `/traitshop` | `/traitshop` |
| `/traitapply` | `/traitapply` |
| `/traitupgrade` | `/traitupgrade` |
| `/traitreplace` | `/traitreplace` |
| `/removetrait` | `/removetrait` |
| `/selltrait` | `/selltrait` |
| `/tradetrait @username` | `/tradetrait @rahul` |

## A5 · Stats

| Usage | Example |
|-------|---------|
| `/stats <player name>` | `/stats Virat Kohli` |
| `/gstats <player name>` | `/gstats Virat Kohli` |
| `/odistats <player name> [global]` | `/odistats Virat Kohli` · `/odistats Kohli global` |
| `/odirecords [board]` | `/odirecords` · `/odilb wickets` · `/odirecords best_bowling` |
| `/statscl <player name>` | `/statscl Virat Kohli` |
| `/statstour <player name>` | `/statstour Virat Kohli` |
| `/h2h @username` | `/h2h @rahul` |
| `/rank [@username]` | `/rank` |
| `/ranked` | `/ranked` |
| `/rivalry [@username]` | `/rivalry @rahul` |
| `/halloffame [bat\|bowl\|team\|career]` | `/hof bowl` |
| `/pitchstats [pitch\|approaches] [lp\|cl]` | `/pitchstats green lp` |
| `/lastscorecard` | `/lastscorecard` |

## A6 · Matches

| Usage | Example |
|-------|---------|
| `/letsplay @username` *(or reply)* | `/letsplay @rahul` |
| `/letsplay <overs> @username` — any length from 1 to 50 overs; 21+ is an ODI (tournament fixtures are always 20) | `/lp 5 @rahul` · `/lp 50 @rahul` |
| `/letsplay ODI @username` — the full 50-over ODI | `/lp ODI @rahul` |
| `/playmatch @username` | `/playmatch @rahul` |
| `/cm @username` | `/cm @rahul` |
| `/cdraft` | `/cdraft` |
| `/3tcclassic [league]` | `/3tcclassic` · `/3tc classic` · `/3tcclassic bbl` · `/3tcclassic @ana @bo` |
| `/3tc [overs] [league]` *(two more players tap Join, or tag them)* | `/3tc` · `/3tc 10` · `/3tc 6 bbl` · `/3tc @ana @bo` |
| `/test [30\|40\|50\|60] @user` *(or reply; 40 if you leave it out)* | `/test @rahul` · `/test 30 @rahul` · `/test 60 @rahul` |
| `/ctest [30\|40\|50\|60] @user` *(or reply)* | `/ctest @rahul` · `/ctest 50 @rahul` |
| `/mtest [5\|10\|20] @user` *(or reply)* | `/mtest @rahul` · `/mtest 10 @rahul` · `/mtest 20 @rahul` |
| `/mtest final` — the monthly Grand Final | `/mtest final` |
| `/cmtest [5\|10\|20] @user` *(or reply)* | `/cmtest @rahul` · `/cmtest 10 @rahul` |
| `/mtctable [champions]` | `/mtctable` · `/mtctable champions` |
| `/mtcstats [player]` | `/mtcstats` · `/mtcstats Joe Root` |
| `/mtchonours [ground]` | `/mtchonours` · `/mtchonours Eden Gardens` |
| `/sim [T10\|ISPL\|T20\|ODI\|Test [overs a day]\|<overs 1-50>]` | `/sim T10` · `/sim ISPL` · `/sim 35` · `/sim ODI` · `/sim Test` · `/sim Test 40` |
| `/wpm <overs 1-20> [@user]` | `/wpm 10 @rahul` |
| `/vsbot <overs 1-20>` *(default 5)* | `/vsbot 10` |
| `/wpmbot <overs 1-20>` | `/wpmbot 20` |
| `/lpbot [chat\|app]` | `/lpbot app` |
| `/ispl [@user]` *(or reply)* | `/ispl @rahul` |
| `/cispl` *(reply to a user, or `/cispl @username`)* — ISPL match with league teams, always 10 overs | `/cispl` · `/cispl @rahul` |
| `/isplbot [chat\|app]` | `/isplbot app` |
| `/isplrank [@user\|board]` | `/isplrank` · `/isplrank board` |
| `/isplstats [board\|mine\|<player>]` | `/isplstats tape` · `/isplstats mine` |
| `/isplrank champions` — past months' street champions | `/isplrank champions` |
| `/ispltour` *(reply to a user)* — an official ISPL tournament fixture | `/ispltour @rahul` |
| `/lpmulti AI [overs] [chat\|app]` | `/lpmulti AI` · `/lpm AI 10` |
| `/lpmulti [overs] @username` *(or reply)* | `/lpmulti @rahul` |
| `/ciplbot [league] [chat\|app]` | `/ciplbot ipl app` |
| `/pbo @username` | `/pbo @rahul` |
| `/cipl` *(reply to a user, or `/cipl @username`)* | `/cipl` · `/cipl @rahul` |
| `/cipl <overs>` *(reply **or** tag)* — any length from 1 to 50 overs; 21+ is an ODI | `/cipl 6` · `/cipl 50 @rahul` |
| `/cmulti [overs\|100B]` *(reply to a user)* — each side picks its own league, then a team; 1–50 overs, 21+ is an ODI (`/cipl multi` also works) | `/cmulti 100B` · `/cmulti 50` |
| `/matchinfo` | `/matchinfo` |
| `/resume` · `/rcl` | `/rcl` · `/rcl 1234` |
| `/pause` · `/continue <MatchId>` · `/saved` | `/pause` · `/continue 1234` |
| `/playapp` · `/playchat` | `/playapp` |
| `/endmatch` | `/endmatch` |

## A7 · Tournaments

| Usage | Example |
|-------|---------|
| `/lptour @username` *(or reply)* | `/lptour @rahul` |
| `/lpt` · `/lptable` · `/lptfixtures` | `/lptable` |
| `/ctour` · `/cttable` · `/ctfixtures` | `/cttable` |
| `/clsd <team name>` | `/clsd Mumbai Indians` |
| `/teamtourstats [team name]` | `/teamtourstats Mumbai Indians` |
| `/mvp` | `/mvp` |
| `/cmtours @user2` | `/cmtours @rahul` |
| `/cltour @username` | `/cltour @rahul` |

## A8 · Tournament Draft

| Usage | Example |
|-------|---------|
| `/pick <player name>` | `/pick Virat Kohli` |
| `/dboard` | `/dboard` |
| `/dsquad [team]` | `/dsquad Mumbai` |
| `/dqueue <player name>` | `/dqueue Virat Kohli` |
| `/dsearch <filters>` | `/dsearch platinum bowler available` |
| `/dtrade <team>` | `/dtrade Mumbai` |
| `/dtrades` | `/dtrades` |

## A9 · Franchise Auction

Available in the dedicated Franchise Auction bot; website features are retained.

| Usage | Example |
|-------|---------|
| `/bid [amount]` | `/bid 15` · `/bid 75L` · `/bid` |
| `/aboard` | `/aboard` |
| `/apurse [franchise]` | `/apurse Mumbai` |
| `/artm yes\|no` | `/artm yes` |
| `/arelease [player]` | `/arelease` · `/arelease Gill` |
| `/asquad [franchise]` | `/asquad` · `/asquad Chennai` |
| `/amybids [franchise]` | `/amybids` · `/amybids Chennai` |
| dot shortcuts | `.bid` · `.bid 2cr` · `.purse` · `.squad` · `.board` · `.lb` |
| `/anextplayer [n]` | `/anextplayer 10` |

**RCPL Auction League**

| Usage | Example |
|-------|---------|
| `/rcpl [league]` | `/rcpl` · `/rcpl IPL` · `/rcpl BBL` |
| `/rcpl help` | `/rcpl help` · `/alhelp` |
| `/skipplayer` | `/skipplayer` |
| `/simset [n]` | `/simset` · `/simset 6` |
| `/simtolast` | `/simtolast` |

## A10 · Games

| Usage | Example |
|-------|---------|
| `/catch <bet> <height>` | `/catch 500 3` |
| `/lucky7 <bet>` | `/lucky7 200` |
| `/powerplay <bet> <target>` | `/powerplay 500 2.5` |
| `/score21 <bet>` | `/score21 300` |
| `/unscramble` → `/ju` → `/su` | `/unscramble` |
| `/wordchase` → `/endchase` | `/wordchase` |
| `/bluff` *(reply to your opponent)* | `/bluff` |
| `/mole` · `/cartel` | `/mole` |

## A11 · Help

| Usage | Example |
|-------|---------|
| `/howto` | `/howto` |
| `/matchhelp [topic]` | `/matchhelp approach` |
| `/matchguide [pdf\|md\|topics\|<topic>]` | `/matchguide` · `/matchguide pdf` · `/matchguide cipl` · `/mguide 12` |
| `/report <your message>` | `/report scorecard image missing` |
| `/feedback <your message>` | `/feedback please add T10 tours` |

---

# Appendix B — Admin & owner commands

🔒 These are published only into the DMs of the Telegram IDs in
`config.ADMIN_IDS`; players never see them in the slash menu.

## B1 · Moderation & content

| Usage | What it does |
|-------|--------------|
| `/cmuwarn @user [reason]` | Bot admins/owners: issue a persistent account warning. Five active warnings automatically ban the player from CricMaster Ultra |
| `/cmuunwarn @user [reason]` | Remove the latest active warning. Drops below five lift warning-triggered bans; manual bans remain |
| `/cmuwarns @user [page]` | Inspect active warning count, ban status, and paginated warning/removal history. All three commands accept a Telegram user ID or a reply instead of @user. [Details](docs/warnings.md) |
| `/logoqueue` | Review team logos waiting for approval |
| `/newsqueue` | Review player-submitted CMU News stories waiting for approval |
| `/logounhold <telegram id>` | Let a held user send a team logo again |
| `/approvers` | List who gets team logo / CMU News review DMs |
| `/approvers add <telegram_id>` | Add a team logo / CMU News reviewer (or reply to their message with `/approvers add`) |
| `/approvers remove <telegram_id>` | Remove an added reviewer |
| `/previewsummary` | Render a sample match summary card |
| `/setcardid <player name> \| <file_id>` | Pin a Telegram photo as a player's card |
| `/setmilestone` | Set in-match milestone messages and media |
| `/grant <tier> <telegram_id>` | Grant a subscription tier (e.g. `/grant Upgrade Diamond 12345`) |
| `/givepack <pack_slot\|pack_id> <telegram_id> [qty]` | Owner: drop 1–20 unopened packs into a user's inventory (they open with `/openpack`) |
| `/rsim <telegram_id>` (or reply with `/rsim`) | Bot admins: reset one player's /sim cooldown so they can sim again now — alias `/resetsim` |
| `/clearmatches` | Group/bot admins: preview and confirm clearing matches in this chat (−5 Elo; shared 5 actions/24 hours) |
| `/removematch @user` | Pull one user out of their active match |
| `/tournamentonly block @user [reason]` | Bot admins: warn for 24 hours, then restrict to their current open-round fixtures; add `--grace=0` for immediate restriction; `/touronly @user` is a shortcut. Accepts a Telegram user ID or a reply |
| `/tournamentonly unblock @user` | Restore all game modes; `/touronly off @user` also works |
| `/tournamentonly status @user` · `/tournamentonly list [page]` | Inspect a player's restriction or list restricted players. Players automatically unlock after all captured open-round fixtures finish. [Details](docs/tournament-only.md) |
| `/testwpm [match_id]` | Mini App match diagnostic |
| `/cdraftset` | Read or change the `/cdraft` rating band and allowed editions |

## B2 · Broadcast

| Usage | What it does |
|-------|--------------|
| `/frwd all` or `/frwd` *(reply to a message)* | Copy the replied message to every known active private chat, group, supergroup and channel. Admin-only, from the bot's DM. Works in normal and `FORWARD_ONLY_MODE=true` modes |
| `/frwd_chnl` *(reply)* | Copy only to known active channels. Admin-only, from the bot's DM; also works in forward-only mode. The bot needs permission to post in each channel |
| `/frwd_grp` *(reply)* | Forward to all active groups |
| `/frwd_prvt` *(reply)* | Forward to all active private chats |

## B3 · Tournament Draft

| Usage | What it does |
|-------|--------------|
| `/dadmin` | The Tournament Draft reference card |
| `/dnew <draft name>` | Create a draft and bind it to this group — `/dnew Summer Mega Draft` |
| `/dbind <id>` | Bind an existing draft to this group |
| `/dstart` · `/dpause` · `/dresume` | Start, pause and resume the draft clock |
| `/dtimer <minutes>` | Minutes allowed per pick — `/dtimer 15` |
| `/dhome <country>` · `/dhome sync` | Set the home country and re-flag the pool — `/dhome England` |
| `/dpin on\|off` | Auto-pin the latest pick |
| `/dco <team> \| <telegram id>` | Add a co-owner who may pick — `/dco Mumbai \| 123456789` |
| `/dskip` | Resolve the pick on the clock now |
| `/dautopick` | Grant the team on the clock a random pick of its tier |
| `/dundo` | Roll the last pick back |
| `/dadd <team> \| <player>` | Put a player on a squad — `/dadd Mumbai \| Virat Kohli` |
| `/ddrop <player>` | Send a drafted player back to the pool |
| `/dtradelock on\|off` | Close or reopen the trade window |
| `/dpublish` | Publish drafted squads as a Challenge League |
| `/dcancel` | Cancel the draft |

## B4 · Franchise Auction

Available in the dedicated Franchise Auction bot; `/auction` opens its native
workspace and `/adminhelp` shows the detailed organiser reference below.

| Usage | What it does |
|-------|--------------|
| `/adminhelp` · `/auction` | Every Franchise Auction admin command, section by section |
| `/anew <name>` | Create an auction and bind it here — `/anew Season 2` |
| `/abind <name>` | Bind an existing auction to this group |
| `/addauteam Team One - @owner, @co_owner \| Team Two - 123456789` | Preview and add teams during setup. The first contact owns the team. Use known @usernames or Telegram user IDs, with one team per line or separated by `\|` |
| `/astart` · `/apause` · `/aresume` | Start, pause and resume the auction clock |
| `/anext` | Put the next lot on the block |
| `/aextend [seconds]` | Add seconds to the lot on the block |
| `/asold` · `/aunsold` | Sell at the standing bid, or pass the lot |
| `/aunsold <lot no \| player>, …` | Send those players unsold — `/aunsold 67, 88, 89, 53`. Only players on no squad and with no standing bid go; the rest are named with the reason |
| `/aforce <player \| lot no>` (`/aforcenext`) | That player next — `/aforce Tilak Varma`. Opens at once if the auction is live and nothing is on the block, otherwise straight after the current lot. A withdrawn or unsold player is brought back on the way |
| `/arecall <player \| lot no>` (`/aresell`) | Take a sold player back — `/arecall Tilak Varma`. The buying team is refunded the price (added back to its purse) and loses the player, and he becomes the next lot, auctioned afresh from his base price. Opens at once if the auction is live and nothing is on the block. A finished auction comes back paused. Refused for retained / RTM / drafted players and once the auction is published |
| `/aundobid` | Void the standing bid |
| `/awithdraw <player name>` | Pull a player out of the auction — replies with a confirmation. If two players share the name (a base card and a special version), it asks which one with a button each instead of guessing |
| `/areinstate <player \| lot no>, …` (`/aunwithdraw`) | `/awithdraw`'s opposite — a withdrawn (or unsold) player goes back to the end of the queue |
| `/aincrement 2:10L, 5:20L, 10:25L, 50L` (`/aincrements`) | Bid increments: under ₹2 Cr the least raise is ₹10 L, and so on; one amount alone is a flat step, `reset` restores the default, bare reads it back. Also on the website's setup page |
| `/atimer 60 40 20 10 5` | The staged lot clock: opens with 60s · a bid with under 40s left resets to 40s · 1st warning at 20s and 2nd at 10s ("Selling X to Team for ₹…", with bid buttons) · last 5 counted down in one edited message, then SOLD. `…10 off` = no count; `/atimer 45` = classic clock; `/atimer classic` switches back; bare reads it |
| `/acountdown <seconds \| off>` | The hammer countdown: before a lot is sold or unsold the group gets new messages — "Selling *player* to *team* for *price*" with **3**, then **2**, **1**, and SOLD. Default 3, up to 10; bare reads it back |
| `/abidgap <seconds \| off>` | The room-wide quiet gap after every bid — **off by default**, so many teams can bid at once. Duplicate attempts on the same price are limited per person; a fresh bid after being outbid is allowed immediately. Set seconds to make every other team wait that long after a bid; a bid inside it is answered with the current bid holder. Bare reads it back |
| `/arestart confirm` | Restart the whole auction from the first player: every sale, RTM, unsold player and bid is wiped, purses, squad counts and RTM cards go back, and the pool returns to its opening order. Retained players and expansion picks stay. Bare `/arestart` explains and asks for `confirm`. Refused once squads are published |
| `/asnipe <window> <extend> <max>` | Anti-snipe window, extension and cap — `/asnipe 10 10 5` |
| `/afocus on\|off` | Focus mode: while the auction is live or paused, this group answers auction commands and nothing else (default **on**). Bare `/afocus` reads it back |
| `/adirect on\|off` | Direct bids: may a bidder type their own amount (`/bid 12`), or only take the next step? Default **on**. Off still allows bare `/bid` and the board's buttons |
| `/agrant <franchise> \| <amount>` | Correct a franchise purse — `\| 5` adds ₹5 Cr, `\| -2` takes ₹2 Cr back |
| `/afine <franchise> \| <amount> [\| reason]` | Fine a franchise — docks the purse as a penalty (a positive amount, recorded as its own ledger kind) — `/afine Mumbai \| 2` or `/afine Mumbai \| 50L \| Slow over-rate` |
| `/aco <franchise> \| <telegram id>` | Add a co-owner who may bid |
| `/aretain <franchise> [\| <player> \| price]` | Retain one of that franchise's **last-season** players — `/aretain Kochi \| Gill \| 25`. The name is looked up in its old squad only, so no edition is ever asked for and a surname is enough. `/aretain Kochi` alone lists the squad as buttons |
| `/aprevious [league name \| id]` (`/alastseason`) | Link last season's league, and see which team each franchise was. A franchise nobody matched (a renamed side) gets buttons to pick its old team |
| `/aprevteam <franchise> \| <last season's team>` | Tie a renamed side to its old team by id — `/aprevteam Kochi \| Kochi Tuskers`; `\| none` clears it |
| `/aunretain <player name>` (`/arelease`) | Release a retained player into the pool and refund its contract. **Owners/co-owners** use `/arelease Player Name` or bare `/arelease` for confirmation buttons, in the group or a DM. During an auction: admin `/apause` → owner releases → admin `/astart`. RTM cards stay unchanged; resolve any active RTM first. Auction admins can release a named retained player while paused |
| `/aretlock [on\|off] [all or team name]` · `/aretention` | View retention; admin locks/unlocks all teams or one team |
| `/artmset on [seconds] [premium]` · `/artmset off` | Right To Match rules — `/artmset on 45 2`. Cards are **automatic**: RTM = retention spots − players retained, per franchise (a season with retention off uses a flat count, `/artmset 2`) |
| `/artmcards <franchise> <cards>` | Override one franchise's RTM count — `/artmcards Mumbai 3` (the automatic count stops being re-dealt once the auction opens) |
| `/aratingrule <max rating> <min players>` | Squad rating rule — `/aratingrule 83 4`: every squad must end with at least 4 players rated 83 or lower. `/aratingrule off 83`, `/aratingrule clear`; bare lists the rules and each team's progress |
| `/artmforce yes\|no` | Answer an open RTM on the franchise's behalf |
| `/artmundo <player>` | Undo a match — card and money both back |
| `/aaccel [go]` | Accelerated round — re-list everything unsold |
| `/afinish [go \| go quick \| quick \| slow \| mute]` · `/aend` · `/askip` | End or skip the rest of the auction. Bare previews it; `go` simulates every remaining lot as a bidding war (needs, purse, max bid, squad/overseas/role/rating rules, RTM), runs an accelerated round, tops short squads up free, and completes the auction — then plays it back in the group one lot per message. `go quick` posts 5 lots per message. While it plays back: `quick` switches the rest to 5 lots per message, `slow` back to one per message, `mute` skips to the final summary, bare `/afinish` shows what is left |
| `/aclone <name>` | Start the next season from this one — `/aclone Season 3` |
| `/apublish` | Publish bought squads as a Challenge League |
| `/aunpublish [confirm]` (`/areopen`) | Undo a publish: the auction reopens **paused** so squads can be corrected (`/aaddplayer`, `/aremoveplayer`). Bare previews it; `confirm` reopens. Non-destructive — the published league is left as-is and `/apublish` re-syncs it |
| `/acancel` | Cancel the auction |
| `/apool <min>-<max> [\| set] [\| all]` | Add every card in a rating range to the pool as one set — `/apool 85-90 \| Marquee` |
| `/aaddpl Player Name \| Version, Player Name \| Version` | Add exact player editions to matching existing sets; setup or paused auction, admin only |
| `/aautosets [set size] [marquee] [min rating] [replace] [all] [\| versions]` | Build the whole pool as IPL-style sets: Marquee first, then Batsmen 1 → Bowlers 1 → All-rounders 1 → Wicket-keepers 1 → Batsmen 2 … — `/aautosets 8 12 75 replace`, or only some card versions: `/aautosets 10 10 \| Base, Icon` |
| `/anextset <set \| 80-85>` | Make a set, or every queued player in a rating range, come next |
| `/asetorder A, B, C` | Order the whole queue by set — the numbers `/asets` shows are the order it runs in, and the website's Sets card does the same with ↑ / ↓ |
| `/aaccelmode on\|off` | The automatic ⚡ Accelerated round for unsold players (default on) |
| `/aretainforce <franchise> [\| <player> \| price]` | Owner/co-owner only: instantly retain your team's own previous-squad player; the bare team name lists eligible buttons |
| `/aoffers` · `/aretcancel <player>` | Retention offers (or, in dynamic mode, open talks) waiting, and withdraw / cancel one |
| `/aretmode classic\|dynamic` | Which retention system runs — the slab ladder, or dynamic: owners negotiate, players decide. Only one at a time |
| `/aretslot [add\|edit\|remove\|move\|preset]` | Dynamic slots — `/aretslot add Uncapped \| 70-82 \| 4 \| 🧢`, `/aretslot edit Elite \| range 92-99 \| price 25`, `/aretslot preset 2` |
| `/aretrule [knob value]` | Dynamic rules — `budget 53`, `chances 3`, `counter 90`, `lowball 75 5`, `jitter 4`, `superstar 93`, `loyal 3 12`, `reveal on`, `personality money off`, `reset` |
| `/aretdemand 83=13-17 \| 89=20-24 \| 96=28-32` | The Demand Meter's price curve, in crore |
| `/asetsexport [json\|csv]` | Download every set as a file |
| `/asetsimport [replace]` | Reply to a sets file to load it — only queued players move; `replace` drops queued players it leaves out |
| `/acall [message]` | Tag teams in the group and DM every owner/co-owner; reply to an image or use an image caption |
| `/aremoveteam <franchise> [\| confirm]` | Remove a team: players back in the pool, its purse shared equally |
| `/aaddplayer <franchise> \| <player> \| <price> [\| reason]` (`/asignplayer`) | Sign any catalogue player onto any team at a price you set — the purse is charged and it is recorded in the ledger. Pause the auction first; never while squads are published (`/aunpublish` first) — `/aaddplayer Mumbai \| Virat Kohli \| 12` |
| `/aremoveplayer <franchise> \| <player> [\| reason]` (`/aremplayer`) | Take a player off a team — the signing price is refunded to the purse and the player returns to the pool |
| `/aadminadd <id \| @user \| reply>` | Bot admins only: make someone an auction admin |
| `/aadminremove <id \| @user \| reply>` · `/aadmins` | Remove one, or list them |

**Retention is only ever from last season's squad.** Every retention command,
the buttons and the setup page look the player up in the squad that franchise
had in the league the auction follows (`/aprevious`), so the exact card is
known, no edition is asked for, and a player from another team is refused.
A side that changed its name is tied to its old team once with `/aprevteam`
(or the buttons `/aprevious` shows), by id, so later renames change nothing.

`/aretain` now **offers** the retention: the franchise's owner or a co-owner
presses ✅ Accept (nobody else can), and only then is the player kept.

**Dynamic retention** (`/aretmode dynamic`) replaces that with a negotiation.
Each player fills a slot by rating (🥇 Elite 92–96 from ₹23 Cr, 🥈 Premium
87–91 from ₹18 Cr, 🥉 Core 83–86 from ₹12 Cr, within a ₹53 Cr budget, all
editable). The owner types `/retain <player>` to see his Demand Meter, then
`/retain <player> | <price>` to make an offer (bare `/retain` lists your
last-season squad as buttons). You can also name your team explicitly:
`/retain <team> | <player>` or `/retain <team> | <player> | <price>`.
He ✅ accepts, 💰 counters (take
his ask with the button) or ❌ rejects. After three rejections he walks into the
auction and can't be approached again. His price and personality stay hidden.
**Auction admins** may use every command in this table and no other admin
command in the bot.

**Focus mode.** While an auction bound to a group is live or paused, that group
answers **only** auction commands — `/bid`, `/aboard`, `/apurse`, `/ainfo`,
`/asquad` and the rest — and refuses everything else with one line pointing at
a DM, where the whole rest of the bot still works. Talking is never blocked,
non-auction buttons are refused the same way, admins are never locked out, and
an auction still in setup locks nothing. `/afocus off` turns it off for that
auction; the ⚙️ Settings fold on the auction's page has the same switch.

**One pair of hands per franchise.** Whoever bids first for a franchise on a lot
holds that lot: a second owner or co-owner of the same side is refused by name
until the next lot, because two of them bidding one player is one franchise
raising its own price. An admin bidding from the console is exempt.

**Every auction card has a ❌ Close**, and belongs to whoever asked for it — the
`/ainfo` menu and the 🗂 Sets card can only be driven by the person who sent the
command, and an admin command's answer closes the same way. The pinned board is
the exception on both counts: its quick-bid and RTM buttons are the room's, and
it cannot be closed. Nor are one-line refusals or a pending retention offer
(answer it, or withdraw it with `/aretcancel`).

**Changing the opening purse on the setup page now moves every franchise** to
the new purse — what has already been spent stays spent, and a cut that would
overdraw somebody is refused by name.

## B5 · Lets Play Tournament

| Usage | What it does |
|-------|--------------|
| `/lptadmin` | The Lets Play tournament reference card |
| `/lptnew <name> [\| format \| playoffs \| max teams]` | `/lptnew Summer Smash \| double \| top4 \| 10` |
| `/lptadd <telegram_id> [\| Team Name]` | Enter a player in the tournament |
| `/lptremove <telegram_id>` | Take a player out |
| `/lptrename <telegram_id> \| New Name` | Rename a participant's team |
| `/lptsync` | Resolve placeholder names from Telegram accounts |
| `/lptschedule [single\|double]` | Generate the round-robin fixture list |
| `/lptknockout [top4\|playoffs\|knockout]` | Seed the playoff bracket from the table now (it seeds itself when the last league match is done) |
| `/lptstart` · `/lptpause` · `/lptresume` | Run the tournament |
| `/lptcomplete` · `/lptcancel` | Finish or cancel it |
| `/lptreset` | Clear every result, keeping teams and fixtures |
| `/lptlist` · `/lptuse <id>` · `/lptdelete <id>` | List, switch and delete tournaments |

## B6 · Running tournament (points & fixtures)

| Usage | What it does |
|-------|--------------|
| `/tpoints <TEAM> \| <±N> \| <reason>` | Dock or award points — `/tpoints MI \| +2 \| walkover` |
| `/tpointsclear <TEAM>` | Clear a team's points adjustment |
| `/taddmatch <match number>` · `/addmatch` *(reply to a scorecard)* | Record a fixture played off the bot |
| `/taddmatch <match number> <bot match id>` | Record a fixture from a match the bot played (the id in `MatchNo<id>.txt`) — no file or reply needed |
| `/tfixsync` | Un-stick fixtures still showing as live |
| `/tdeadline 48h` · `/tdeadline +12h` · `/tdeadline off` | Round deadlines. Owners are reminded 24h and 2h before; when time runs out the admins are alerted (group + DM, with /tsim and +24h buttons). **Nothing is simulated automatically**; a simulated match can still be played by its two teams, and the real result replaces it |
| `/tfixturemode batch 3` | Open rounds **1–3**, then **4–6** only when the whole batch finishes. Any positive batch size up to 1000 is supported |
| `/tfixturemode phased 1 3 YYYY-MM-DD HH:MM 1 24h` | Open rounds **1–3** with a shared fixed deadline in IST. After all their fixtures are complete, open the remaining rounds **one at a time**, each with **24 hours** from release. Set the last two values to change the follow-up batch size and hours |
| `/tfixturemode manual 3` · `/tfixturemode next 2` | Open an initial batch manually, then release any number of additional rounds. Completing a batch waits for the admin |
| `/tfixturemode scheduled 3 48h` | Release 3 more rounds every 48 hours while active. The tournament watch handles releases and catches up after restarts; no matches are settled automatically |
| *Match days* (website: tournament → **Match days**) | Play by calendar: two rounds a day by default, a daily opening time, optional rest days, one extra day for a missed match, playoffs one a day, and a morning and results picture in the group. Any `/tfixturemode` mode above or below turns the calendar off |
| `/tfixturemode 3` · `/tfixturemode round` · `/tfixturemode all` | Keep a rolling window of 3 rounds, open one round at a time, or release all fixtures. Existing tournaments retain their current mode |
| `/tsetchat` | Post the tournament's recaps, deadline alerts, bracket and ceremony in this group (default: the first group a tournament match is played in). `/tsetchat @channel` posts them in a channel instead; the website's Match days page does the same |
| `/ttiebreak h2h\|nrr\|nrr_wins_h2h` | Teams level on points: head-to-head first; wins then NRR; or NRR, wins, head-to-head and admin priority |
| `/tstadiums` · `/tstadiums add\|remove <name>` · `/tstadiums all` | The tournament's grounds, picked from Stadium Data (admin site → Conditions → Stadium) |
| `/thome <team> \| <stadium>` | A team's home ground (admins, or the team's owner) |
| `/tprize <award> <coins> [gems]` | Prizes paid when the final is decided: champion, runnerup, orange, purple, mvp |
| `/tsim` · `/tsim <match no> <1\|2\|random\|team>` · `/tsim round` | Simulate a match nobody will play — team 1 wins, team 2 wins or a random winner, with a believable score line (marked *simulated*). Bare `/tsim` lists the open round with buttons; `/tsim round` settles every unplayed match in it at random. Also the 🎲 Simulate button on the admin Schedule page |
| `/tseasons` · `/tseasons 2 \| 3` | Season links. Bare lists 🟢 **running** and ✅ **completed** tournaments (📦 = deleted, stats kept), each numbered. `/tseasons 2 \| 3` — running #2's **Total Season Stats** adds completed #3; `2 \| 3 5` several; `2 \| -3` unlink; `2 \| auto` back to every season in the league; `/tseasons 2` shows its links. Also the 🔗 Link seasons card on the admin Tournaments page |
| `/tratingrule [#id] <max rating> <min players>` | Tournament rating rule — `/tratingrule 83 3`: every Playing XI must field at least 3 players rated 83 or lower (bot XIs too). `/tratingrule off 83`, `/tratingrule clear`; bare lists it. Also on the tournament's admin page |
| `/remindmatch [team] [vs team] [force]` | Nudge two teams to play their pending fixture |

On **Tournaments → Manage**, choose **Shared per round — balanced rotation** to
give every match in a round the same pitch (including matches in different groups).
Edit a whole round's pitch on **Schedule** before play starts. Starting any match
locks the pitch for every match in that round; re-rolling preserves started rounds.
Playoffs retain their own conditions and open as their opponents are confirmed.

**Schedule → Round opening controls** offers the same release modes as the bot,
plus a button to open additional rounds immediately. It shows each round's
status, pitch and completed-match count. Changing the batch size preserves the
current batch and uses the new size for subsequent releases. In batch modes,
`/tdeadline` gives all released unfinished rounds one shared deadline; completing
one round inside the batch does not restart its clock. A completed manual batch
has no active deadline while it waits for the next release.

In phased mode, `/tdeadline 48h` updates the duration for future batches and
`/tdeadline +12h` extends the current deadline. `/ctfixtures` and `/lptfixtures`
show the active deadline in IST. Overdue fixtures remain open for play, and
the next batch opens when the current one is complete.

---

# Appendix C — Where each command works

The bot publishes three separate slash menus (private, group, and admin DMs),
because Telegram caps each scope at 100 commands.

### 💬 DM only

In a group these post a one-line deep link instead of the answer
(`services/dm_only.py`):

`/stats` · `/gstats` · `/statscl` · `/setbo` · `/recentmatches` · `/traits` ·
`/traitboost` · `/traitshop` · `/traitapply` · `/traitupgrade` ·
`/traitreplace` · `/removetrait` · `/selltrait`

### 👥 Group only

These refuse to run in a private chat — they need a second player or a group
audience:

`/bluff` · `/cartel` · `/mole` · `/wordchase` · `/endchase` · `/cltour` ·
`/unscramble` · `/ju` · `/eu` · `/su` · `/cu` · `/ewm` · `/dwm` ·
`/lptour` · `/lpt` · `/lptable` · `/lptfixtures` · `/lptteams` · `/lptstats` ·
`/pick` · `/dboard` · `/dsquad` · `/dqueue` · `/dsearch` · `/cdraft` ·
`/bid` · `/aboard` · `/apurse` · `/artm`

### 🔑 Private-chat entry points

Deep links, typed-reply flows and long rules pages, listed only in the DM menu:

`/start` · `/debut` · `/redeem` · `/feedback` · `/notifications` · `/invite` ·
`/chemhelp` · `/fantasyguide` · `/myfantasy` · `/fantasyleaderboard` ·
`/fantasystats` · `/cmuchange`

### Slash menu and `/commands`

`/commands` lists every game mode, plus every active league from Challenge
Data. The group slash menu lists the same leagues, as many as fit under
Telegram's limit of 100. A new league shows in `/commands` at once and in the
slash menu after the bot restarts.

These modes and controls work and are in `/commands`, but have no slash-menu
entry: `/playmatch`, `/vsbot`, `/wpmbot`, `/botvsbot`, `/botmatch`, `/ipl160`,
`/ju`, `/su`, `/eu`, `/cu`, `/endchase`, `/lptable`, `/lptfixtures`,
`/lptteams` and `/lptstats`. `/coins2gems`, `/botstatus`, `/traitlist` and
`/report` are in the private menu only.

### Not in any slash menu

These work from the keyboard but are deliberately unpublished, because both
player menus sit at Telegram's 100-command ceiling: `/pitchstats`, `/dtrade`,
`/dtrades`, `/bid`, `/aboard`, `/apurse`, and the auction views `/ainfo`,
`/asets`, `/anextset`, `/anextplayer`, `/asquad`, `/asoldlist`,
`/aunsoldlist` (all behind `/ainfo`'s buttons), and `/rank`, `/ranked`,
`/rivalry` and `/halloffame` (all in `/help`), and `/matchguide` (named on
`/howto`, `/matchhelp`, `/tourhelp` and `/commands`).

### Disabled

`/wsp`, `/wspbot` and `/wspb` (auto-simulated "watch mode") are turned off.
The handlers are still in the tree and old `wsp` matches remain viewable in the
admin panel, but the commands are not registered.

---

# Appendix D — Alias index (A→Z)

| Alias | Canonical command |
|-------|-------------------|
| `/16o` | `/ipl160` |
| `/ab` | `/autobuild` |
| `/ach` | `/achievements` |
| `/addmatch` | `/taddmatch` 🔒 |
| `/appmode` | `/playapp` |
| `/arelease` | `/aunretain` 🔒 |
| `/arelistall` | `/aaccel` 🔒 |
| `/auctionboard` | `/aboard` |
| `/ahelp` | `/adminhelp` 🔒 |
| `/acallteams` | `/acall` 🔒 |
| `/amenu` | `/ainfo` |
| `/amysquad` | `/asquad` |
| `/anextplayers` | `/anextplayer` |
| `/aunpause` | `/aresume` 🔒 |
| `/apurses` | `/apurse` |
| `/anextseason` | `/aclone` 🔒 |
| `/aretention` | `/aretlock` 🔒 |
| `/artmrules` | `/artmset` 🔒 |
| `/b` | `/buypl` |
| `/badges` | `/achievements` |
| `/battingorder`, `/bo` | `/setbo` |
| `/bd` | `/bid` |
| `/best11` | `/autobuild` |
| `/bowlout` | `/pbo` |
| `/bstatus`, `/ping` | `/botstatus` |
| `/buy` | `/buypl` |
| `/bvb` | `/botvsbot` |
| `/c` | `/claim` |
| `/c2g` | `/coins2gems` |
| `/cap`, `/captain` | `/setcaptain` |
| `/career` | `/cmucareer` |
| `/careerchange` | `/cmuchange` |
| `/challengedraft` | `/cdraft` |
| `/threetc` | `/3tc` |
| `/challengeiplbot`, `/ciplb` | `/ciplbot` |
| `/chatmode` | `/playchat` |
| `/chem`, `/chemistry`, `/cmuchemistry` | `/cmuchem` |
| `/chemguide` | `/chemhelp` |
| `/clearmatch` | `/clearmatches` |
| `/clschedule`, `/ctsd` | `/clsd` |
| `/cltours` | `/cltour` |
| `/createtour` | `/cmtours` |
| `/code` | `/redeem` |
| `/ctmvp`, `/tourmvp` | `/mvp` |
| `/ctfix` | `/ctfixtures` |
| `/ctinjury` | `/ctinjuries` |
| `/ctournament` | `/ctour` |
| `/ctpoints` | `/cttable` |
| `/d` | `/debut` |
| `/dauto` | `/dautopick` 🔒 |
| `/dcountry` | `/dhome` 🔒 |
| `/dfind`, `/dpool` | `/dsearch` |
| `/dl` | `/daily` |
| `/dpick`, `/pk` | `/pick` |
| `/dq` | `/dqueue` |
| `/draftboard` | `/dboard` |
| `/drelease` | `/ddrop` 🔒 |
| `/dsign` | `/dadd` 🔒 |
| `/dswap` | `/dtrade` |
| `/dtradelog` | `/dtrades` |
| `/dtradex` | `/dtradecancel` |
| `/dunpause` | `/dresume` 🔒 |
| `/elo`, `/myrank` | `/rank` |
| `/em` | `/endmatch` |
| `/ewc` | `/endchase` |
| `/fb` | `/feedback` |
| `/fguide` | `/fantasyguide` |
| `/fl` | `/fantasy` |
| `/flb` | `/fantasyleaderboard` |
| `/fstats` | `/fantasystats` |
| `/fullguide`, `/matchtypes`, `/mguide` | `/matchguide` |
| `/globalstats` | `/gstats` |
| `/odistat`, `/statsodi` | `/odistats` |
| `/gs` | `/gspin` |
| `/guide`, `/help` | `/howto` |
| `/headtohead` | `/h2h` |
| `/hof`, `/records` | `/halloffame` |
| `/howtoplay`, `/mhelp` | `/matchhelp` |
| `/info`, `/pi` | `/playerinfo` |
| `/ip` | `/impact` |
| `/iplsim` | `/ipl160` |
| `/kickmatch`, `/rmatch` | `/removematch` 🔒 |
| `/ladder`, `/rladder` | `/ranked` |
| `/lb`, `/top`, `/leaderboard` | `/cmuleaderboard` |
| `/letsplaybot`, `/lpb` | `/lpbot` |
| `/isplb` | `/isplbot` |
| `/streetcricket` | `/ispl` |
| `/streetrank`, `/isplladder` | `/isplrank` |
| `/streetstats`, `/ispl9` | `/isplstats` |
| `/isplfixtures` | `/ispltour` (read-only hub) |
| `/challengeispl` | `/cispl` |
| `/lm` | `/lastmatch` |
| `/lp` | `/letsplay` |
| `/lpm`, `/letsplaymulti` | `/lpmulti` |
| `/cipl multi` | `/cmulti` |
| `/lptfix` | `/lptfixtures` |
| `/lptplay` | `/lptour` |
| `/lptpoints` | `/lptable` |
| `/lptournament` | `/lpt` |
| `/lptaddteam` | `/lptadd` 🔒 |
| `/lptremoveteam` | `/lptremove` 🔒 |
| `/lptunpause` | `/lptresume` 🔒 |
| `/lsc`, `/scorecard` | `/lastscorecard` |
| `/market`, `/pmarket` | `/playermarket` |
| `/match` | `/playmatch` |
| `/matches`, `/recent` | `/recentmatches` |
| `/matchreminder`, `/nudge`, `/remindmatches` | `/remindmatch` 🔒 |
| `/me`, `/profile` | `/myprofile` |
| `/member`, `/mysub`, `/plans`, `/subscription` | `/membership` |
| `/mfl` | `/myfantasy` |
| `/mi` | `/matchinfo` |
| `/mq`, `/quests` | `/myquest` |
| `/mr`, `/roster` | `/myroster` |
| `/myteam` | `/dsquad` |
| `/myteamstats`, `/teamstour`, `/tts` | `/teamtourstats` |
| `/open` | `/openpack` |
| `/ownedby`, `/whoowns` | `/owners` |
| `/p` | `/purse` |
| `/packs`, `/shop` | `/buypack` |
| `/pausematch` | `/pause` |
| `/pm` | `/playmatch` |
| `/pp` | `/powerplay` |
| `/ps`, `/pstats` | `/pitchstats` |
| `/pxi`, `/xi` | `/playingxi` |
| `/r` | `/resume` |
| `/ref`, `/refer`, `/share` | `/invite` |
| `/rel`, `/release` | `/releasepl` |
| `/relm`, `/rm` | `/releasemultiple` |
| `/resumecl` | `/rcl` |
| `/rival`, `/rivalries` | `/rivalry` |
| `/rtm` | `/artm` |
| `/rtrait` | `/removetrait` |
| `/s` | `/start` |
| `/s21` | `/score21` |
| `/savedmatches` | `/saved` |
| `/sbo` | `/setbo` |
| `/search`, `/sp` | `/searchpl` |
| `/simmatch` | `/sim` |
| `/sms` | `/setmilestone` 🔒 |
| `/so` | `/searchovr` |
| `/spectate` | `/botmatch` |
| `/st` | `/stats` |
| `/straits`, `/tsell` | `/selltrait` |
| `/swap`, `/swappl` | `/swapplayers` |
| `/tapply` | `/traitapply` |
| `/tboost` | `/traitboost` |
| `/teamlogo` | `/setteamlogo` |
| `/tfixheal` | `/tfixsync` 🔒 |
| `/tlist`, `/traitcatalogue` | `/traitlist` |
| `/tn` | `/teamname` |
| `/tours` | `/mytours` |
| `/tpts` | `/tpoints` 🔒 |
| `/thelp`, `/tournamenthelp` | `/tourhelp` |
| `/tsimulate` | `/tsim` 🔒 |
| `/tchat` | `/tsetchat` 🔒 |
| `/tdeadlines` | `/tdeadline` 🔒 |
| `/tfixmode` | `/tfixturemode` 🔒 |
| `/ttb` | `/ttiebreak` 🔒 |
| `/tstadium` | `/tstadiums` 🔒 |
| `/homeground` | `/thome` |
| `/tprizes` | `/tprize` 🔒 |
| `/tott`, `/teamoftournament` | `/tteam` |
| `/bracket` | `/tbracket` |
| `/tptsclear` | `/tpointsclear` 🔒 |
| `/tr` | `/trade` |
| `/trep` | `/traitreplace` |
| `/trtrade`, `/ttrade` | `/tradetrait` |
| `/tshop` | `/traitshop` |
| `/tt` | `/traits` |
| `/tup` | `/traitupgrade` |
| `/u` | `/unscramble` |
| `/unpause` | `/continue` |
| `/vsb` | `/vsbot` |
| `/wc` | `/wordchase` |
| `/wpmb` | `/wpmbot` |
| `/xiimg`, `/xipic` | `/ximage` |

---

# Appendix E — Cooldowns & limits

| Thing | Value |
|-------|-------|
| `/claim` | Hourly (faster on paid tiers) |
| `/daily` | Every 24h, grows with your streak |
| `/gspin` | Every 8h |
| `/cmuweekly` | Every 7 days (Platinum / Diamond) |
| `/letsplay`, `/lpbot`, `/lpmulti`, `/c<league>` | 1–50 overs; 21 or more is an ODI (`/lp ODI`, `/cipl 50`) |
| `/ispl`, `/isplbot`, `/cispl` | Always 10 overs, 2 an over per bowler (ISPL rulebook) |
| `/test`, `/ctest` | Five days of 30, 40, 50 or 60 overs |
| `/mtest`, `/cmtest` | 5, 10 or 20 overs an innings |
| Every Test | 3 rated Tests per pair in 24 hours; reminder at 3 minutes, forfeit at 10 |
| `/sim` | 1–50 overs; 21+ plays as an ODI on the Conditions Engine (`/sim Test`: five days of 90 overs, or 30, 40, 50 or 60 with `/sim Test 40`) |
| `/wpm`, `/wpmbot`, `/vsbot` | Up to 20 overs |
| `/vsbot` default | 5 overs |
| Coins → gems | 1000 coins = 1 gem |
| Challenge League setup timeout | 5 minutes per turn, with a reminder at 4:30 (`CL_SELECT_WINDOW_SECONDS`) |
| Slash menu size | 100 commands per scope (Telegram's ceiling) |
| Ranked: same pair | 3 rated matches per UTC day |

Cooldowns and rewards for many commands are configurable by the operator in the
admin website (`BotCommand` / `CommandReward` rows), so an individual
deployment may differ from the defaults above.

---

*Related docs:* [`docs/`](docs/) holds the design notes behind most of these
systems — e.g. [`docs/franchise-auction.md`](docs/franchise-auction.md),
[`docs/player-draft.md`](docs/player-draft.md),
[`docs/team-chemistry.md`](docs/team-chemistry.md) and
[`docs/pitch-types.md`](docs/pitch-types.md).

### Franchise Auction: rating ranges

- `/aretranges 91-96 | 1 | 2 | 15; 85-90 | 0 | 3 | 8` — admin: range, minimum, maximum, cost each in Cr.
- `/aretmode ranges` — select the new format; classic and dynamic remain available.
- `/apickranges 91-96 | 1 | 2 | 12` — independent range rules for new-team draft picks.
- `/apickorder Gujarat | Lucknow` — set draft seats before the first pick (snake rounds).
- `/retain Player Name` or `/retain Team Name | Player Name` — owner/co-owner retains their team's previous-squad player at the range cost.
- `/retainlock` — owner/co-owner makes team retention final after meeting minimums.
- `/pick Player Name | Version` — new-team owner/co-owner drafts a specific edition after retention closes; the version is optional when the name is unique.

Admins can use `/apick Team Name | Player Name | Version | optional price`.
For example: `/apick INDO-LONDON LIONS | Kagiso Rabada | IPL2026`.
The older `/apick Team Name | Player Name | price` format still works for unique names.

### Franchise Auction: readiness and timed expansion draft

- `/aready` — team retention status, range counts, spend, purse and next pick.
- `/retainlock` — preview retention, then press **Make retention final**; stale previews are refused.
- `/aeligible Team | 91-96 | Bowler | India | 15 | 1` — eligible player filters: team, range, role, country, maximum cost in Cr, page. Blank fields are optional.
- `/ashortlist` — owner/co-owner's ordered team shortlist; `add Player`, `remove Player`, or `clear` edits it.
- `/apickclock 60 | pause` — admin: seconds per pick and timeout action (`pause`, `skip`, or `shortlist`).
- `/apickclock pause`, `resume`, `off` — admin clock controls. Resume gives a full turn. The clock is off by default and only starts after retention closes.

A shortlist timeout only takes an eligible listed player. Empty/ineligible lists
and skips that would prevent range minimums pause the clock without spending a pick.

Teams may enter with **zero retentions**, even when retention minimums are set.
Use `/retainlock`, then **Enter auction without retentions**. The team keeps its
purse and counts as finished. Minimums still apply if it retains any players;
new-team draft minimums are unchanged.

### Range retention: overall count and text input

- `/aretlimits 1 5` — admin: overall min one (if retaining) and max five across all ranges. Zero retentions remain allowed.
- `/aretlimits 0 auto` — follow the sum of range maxima instead of an explicit overall cap.
- `/aretranges 94-96, 0, 2, 17; 90-93, 0, 3, 10` — rating range, minimum players, maximum players, cost each in Cr.
- `/apickranges 94-96, 0, 2, 17; 90-93, 0, 3, 10` — same text format for draft ranges, with independent prices.

Rows can be on separate lines or separated by semicolons; existing pipe syntax
still works. Both admin range editors support pasting and editing these rows.

### Events Hub

- `/event` opens the live tournament browser. Join Solo or create a Multiplayer lobby with a published franchise squad.
- `/eventlobby [code]` reopens a hosting group's lobby or opens an invitation.
- `/eventplay competition-<id>` opens a shared fixture in setup or live play.
- `/eventobjectives`, `/eventtable`, `/eventstats` and `/eventrewards` open a joined tournament. Add an event ID to select a specific tournament.
- `/eventstats` and `/eventtournamentstats` show official batting, bowling, fielding and performance leaderboards. Filter by team, stage or management type.
- `/eventplayer PLAYER NAME` and `/eventstatstour PLAYER NAME` open the player's profile and match history. Partial names work, such as `/eventplayer corbin`.
- `/eventteamstats` shows team totals and opens each team's player leaderboards. `/eventrecords` shows the record holders for each statistics category.
- Statistics commands ask you to choose when you've joined several events. Enter an event ID after the command and before any player name to open that event directly.
- `/eventhelp` lists all six statistics commands.
- `/eventfixtures` has a scorecard for every completed fixture, including AI vs AI.
- `/events` opens the Events Hub and provides join, resume and claim controls in a private chat.
- `/eventplay event-<id>` opens an official CIPL match. Use the same ID with `/pause`, `/continue`, `/playapp`, `/playchat` or `/clear`. Clearing a started official fixture requires confirmation and forfeits the fixture.
- `/liveevents` filters to Live Events. `/myevents` opens joined campaigns and attempt history.
- `/moments` opens Cricket Moments. `/bossbattles` and `/bossbattle` open Boss Battles.

The Events Hub in the MiniApp uses the same official tournament data for sortable leaderboards, player profiles and fixture scorecards. Open CIPL Arena to play an active fixture.

### Advanced `/statstour` selectors

`/statstour Bumrah | S5 vs S6 | Bowl` compares recorded linked seasons. `/statstour Kohli | S5 | For ATK | Home | Win` combines franchise, season, venue and result. `/statstour Hardik | Captain | Both` uses recorded match captaincy, not today's captain. `Chase` and `Defend` select the side's actual innings order (batting second/first). `Form` takes the last five dated matching fixtures. `Vs Pace` and `Vs Spin` show batting runs, balls, average and strike rate from verified deliveries; a missing historical bowling style is unavailable, not guessed. All advanced selectors support the existing result, pitch and phase filters when evidence exists.

### Fielding leaderboards

`/fieldingstats` opens Golden Hands; `/fieldingstats Butter Fingers | S6` selects dropped catches in Season 6. `/fieldingstats Safe Hands | Career` requires at least 10 fully observed catching chances. `/fieldingstats Costliest Drop | Death` ranks individual lives by final batter score minus score before the drop (including runs on the drop delivery). All boards show recorded evidence only and label historical coverage gaps. Switch categories via the external owner-only keyboard; Close keeps the selected statistics visible.


### History & Legacy Centre — /seasons

- `/seasons` or `/seasons <competition>`: compact champions/status overview; season pages, Hall of Fame, franchises, awards, Best XI, captains, owners and fielding.
- `/seasons S5`, `/seasons S5 vs S6`: open a season or compare recorded gameplay metrics. Add `<competition> | ` when several competitions exist.
- `/seasons ATK | Legacy`, `/seasons ATK | VIM`: recorded franchise history or head-to-head comparison. The short form needs exactly one active competition; with several active, name it first: `/seasons <competition> | ATK | VIM`.
- `/seasons Hall of Fame`, `/seasons Awards`, `/seasons Best XI`, `/seasons Captains`, `/seasons Owners`, `/seasons Franchises`.
- `/seasons Fielding | S6 | Butter Fingers`: choose one season and fielding board; omit season for all-time.
- `/seasons Kohli | Bat`, `/seasons Kohli | S5 vs S6`, `/seasons Kohli | Vs Pace | PP`: role-aware player history and advanced StatsTour selectors; coverage depends on recorded evidence.
- `/seasons Records Centre` opens interactive records, while `/seasons record`, `/seasons records` and `/seasons records file` preserve the existing Markdown export.
- Close removes the external keyboard without deleting the message. Season buttons are paginated. Owners are displayed from stored names only, and the ownership register is not a transfer log. Official Best XI selections are preserved, not replaced by a synthetic lineup. Historical delivery metrics exclude simulated scorecards and incomplete innings; result counts can include simulated results.

