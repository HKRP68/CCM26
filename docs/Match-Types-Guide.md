# 🏏 CMU Cricket — The Complete Match & Tournament Guide

Every way to play a match, every tour and tournament, and exactly how to start
each one — written for players. Get this file any time from the bot with
`/matchguide` (Markdown) or `/matchguide pdf` (PDF), or read just one part in
chat with `/matchguide <topic>` — e.g. `/matchguide letsplay`.

> **Legend.** `<required>` is yours to fill in, `[optional]` may be left out.
> 👥 = group only · 💬 = DM (private chat with the bot) only.
> **Reply** = send the command as a *reply* to your opponent's message.
> **Ranked** = moves your ladder rating (see [Ranked ladder](#-ranked-ladder-rivalries--rewards)).

---

## 📑 Contents

| # | Part | Topic key |
|---|------|-----------|
| 1 | [Getting started](#-1-getting-started) | `start` |
| 2 | [Which match should I play?](#-2-which-match-should-i-play) | `choose` |
| 3 | [How a match plays](#-3-how-a-match-plays) | `howtoplay` |
| 4 | [Lets Play](#-4-lets-play) | `letsplay` |
| 5 | [Lets Play Multi](#-5-lets-play-multi) | `lpmulti` |
| 6 | [Challenge Leagues — CIPL, BBL, INT…](#-6-challenge-leagues--cipl-bbl-int) | `cipl` |
| 7 | [Multi League & The Hundred](#-7-multi-league--the-hundred) | `cmulti` |
| 8 | [Challenge Draft](#-8-challenge-draft) | `cdraft` |
| 9 | [3-Team Cricket (3TC)](#-9-3-team-cricket-3tc) | `threetc` |
| 10 | [Play Match — ball by ball](#-10-play-match--ball-by-ball) | `playmatch` |
| 11 | [Two-wicket Challenge](#-11-two-wicket-challenge) | `cm` |
| 12 | [Mini App match lobby](#-12-mini-app-match-lobby) | `wpm` |
| 13 | [Instant Sim — T10, T20, ODI, Test](#-13-instant-sim--t10-t20-odi-test) | `sim` |
| 14 | [Play against the bot](#-14-play-against-the-bot) | `bot` |
| 15 | [Watch bot vs bot](#-15-watch-bot-vs-bot) | `botvsbot` |
| 16 | [Super Over & Bowl-out](#-16-super-over--bowl-out) | `superover` |
| 17 | [Challenge League Tour (series)](#-17-challenge-league-tour-series) | `cltour` |
| 18 | [Friendly Tours](#-18-friendly-tours) | `tours` |
| 19 | [Lets Play Tournament](#-19-lets-play-tournament) | `lpt` |
| 20 | [Challenge League Tournament](#-20-challenge-league-tournament) | `ctour` |
| 21 | [Tournament Draft](#-21-tournament-draft) | `draft` |
| 22 | [Franchise Auction](#-22-franchise-auction) | `auction` |
| 23 | [RCPL Auction League](#-23-rcpl-auction-league) | `rcpl` |
| 24 | [League Seasons](#-24-league-seasons) | `seasons` |
| 25 | [Fantasy League](#-25-fantasy-league) | `fantasy` |
| 26 | [Ranked ladder, rivalries & rewards](#-26-ranked-ladder-rivalries--rewards) | `ranked` |
| 27 | [During a match — pause, resume, fix](#-27-during-a-match--pause-resume-fix) | `controls` |
| 28 | [Troubleshooting & FAQ](#-28-troubleshooting--faq) | `faq` |
| 29 | [ISPL Street Cricket (T10)](#-29-ispl-street-cricket-t10) | `ispl` |
| 30 | [Mini Test Championship](#-30-mini-test-championship) | `mtest` |
| 31 | [Classic Test](#-31-classic-test) | `test` |

---

## 🚀 1. Getting started
<!-- topic: start begin newbie setup -->

The bot is built around a community. Matches, tournaments, drafts and auctions
happen in the **official group**; announcements, events and downtime notices go
out in the **official channel**. Both links are at the bottom of every `/start`
message.

### Your first ten minutes

| Step | Do this | Where |
|------|---------|-------|
| 1 | Join the **official channel** | link under `/start` |
| 2 | Join the **official group** | link under `/start` |
| 3 | Open a private chat with the bot and send `/start` | DM |
| 4 | `/debut` — create your account and get your starting squad | DM |
| 5 | `/claim`, `/daily`, `/gspin` — your first extra cards and coins | DM |
| 6 | `/autobuild` — the bot picks your best legal Playing XI | DM |
| 7 | `/setcaptain <player>` — choose your captain | DM |
| 8 | `/setbo` — check or change your batting order | DM |
| 9 | `/teamname <name>` — name your side | DM |
| 10 | Play! `/lpbot` to practise, then `/letsplay @friend` in the group | DM / group |

```text
/start
/debut
/claim
/autobuild
/setcaptain Virat Kohli
/teamname Delhi Dynamos
/lpbot                ← a practice match against the AI
/letsplay @rahul      ← your first real match (in the group)
```

### Good to know before you play

* **You need a legal Playing XI.** Most matches check your top 11 before the
  invite is even sent. `/playingxi` shows it, `/autobuild` fixes it,
  `/ximage` draws it, `/cmuchem` shows its Team Chemistry.
* **New-player journey.** After `/debut` you get a checklist (join the group,
  `/claim`, `/daily`, play a match, open a pack, win a match). Each step pays
  coins/gems the first time; finishing them all pays a bonus. `/start` shows
  your progress.
* **Members-only (Rookie) mode / Official GC.** If the operator has switched
  these on, `/start` tells you; see `/membership` and tap **✅ I've joined**
  after joining the group.
* **Help in chat:** `/howto` (the whole bot), `/matchhelp` (the Approach game,
  12 pages), `/tourhelp` (every tournament command), `/matchguide` (this file).

---

## 🧭 2. Which match should I play?
<!-- topic: choose which compare modes types -->

| I want to… | Play | Squad used | Overs | Ranked | Rewards |
|-----------|------|------------|-------|--------|---------|
| Beat a friend with **my own cards** | `/letsplay` | your roster + traits | 20 (or 1–20) | ✅ (5+ overs) | ✅ |
| Practise my roster vs the AI | `/lpbot` | your roster | 20 | ❌ | ❌ |
| My roster vs a **real franchise** | `/lpmulti` | yours vs a league team | 20 (or 1–20) | ❌ | ❌ |
| Play with **franchise squads** (IPL, BBL…) | `/cipl` `/cbbl` `/cint` `/c<league>` | league teams, no traits | 20 (or 1–20) | ✅ | ✅ |
| Two **different** leagues, or The Hundred | `/cmulti` | league teams | 20 / 1–20 / 100 balls | ✅ | ✅ |
| Practise league cricket vs the AI | `/ciplbot` | league teams | 20 | ❌ | ❌ |
| **Draft** both XIs pick by pick | `/cdraft` 👥 | drafted | 20 | ✅ | ✅ |
| Play **3TC Classic** | `/3tcclassic` 👥 | three squads of eight | 6 + 6 each | ✅ | Season points |
| Play **three captains** in one match | `/3tc` 👥 | league teams or yours | 6 each (1–20) | ✅ (5+ each) | Season points |
| Play a **five-day Test**, a spell at a time | `/test`, `/ctest` | your roster + traits, or league teams | 30, 40, 50 or 60 a day | ✅ Test Championship | ✅ (win or loss) |
| Play a **short Test**, two innings each | `/mtest`, `/cmtest` | your roster + traits, or league teams | 5, 10 or 20 an innings | ✅ Test Championship | ✅ (win or loss) |
| Control **every ball** (delivery + shot) | `/playmatch` | your roster | 1–20 (guest picks) | ✅ | ✅ |
| A quick 2-wicket shoot-out | `/cm` | your roster | up to 2 | — | ✅ |
| Play inside the **Mini App** | `/wpm`, `/wpmbot` | your roster | 1–20 | `/wpm` ✅ | ✅ |
| Result **instantly**, no clicking | `/sim` | your roster | T10/T20/ODI/Test/1–20 | ❌ | ❌ |
| A quick game vs a bot team | `/vsbot` | your roster | 1–20 (default 5) | ❌ | ❌ |
| Just **watch** | `/botvsbot`, `/botmatch` | bot teams | — | ❌ | ❌ |
| A **best-of series** vs one friend | `/cltour` | fixed league teams | 20 | ✅ | ✅ |
| A **competition** with a table & playoffs | `/lptour`, `/ctour` | roster / franchise | 20 | ✅ | ✅ |
| Run a franchise for a **whole season**, solo | `/rcpl` 💬 | auctioned squad | 20 | ❌ | season prizes |
| Bid against friends and AI managers in a group | `/rcpl` 👥 | auctioned squad | 20 | ❌ | group standings |

**Short version:** new → `/lpbot`. With a friend → `/letsplay`. Franchise
cricket → `/cipl`. Three of you → `/3tc`. A five-day Test → `/test`, a short one
→ `/mtest`. In a hurry → `/sim`.
Competitive → tournaments (§19–20).

---

## 🎮 3. How a match plays
<!-- topic: howtoplay approach over engine rules -->

Lets Play, Challenge League (`/cipl`…), `/cmulti`, `/cdraft`, `/lpmulti`,
`/lpbot`, `/ciplbot`, `/3tc`, CL Tour and tournament fixtures all use the same
**over-by-over Approach game**. `/playmatch`, `/wpm` and `/cm` are
ball-by-ball instead (§10–12).

### Setup

1. **Invite** — the guest gets Accept / Deny (30 seconds).
2. **Pitch** — the host picks one (Flat, Hard, Even, Bouncy, Dry, Green, Dusty…).
   Tournament fixtures have their pitch fixed in advance.
3. **Traits vote** (Lets Play only) — both captains say whether traits play.
   Yes + yes = on, no + no = off, a split defers to the lower-rated XI.
4. **Toss** — the guest calls heads/tails, the winner bats or bowls. The toss
   comes *before* the XIs, so both captains know who bats first.
5. **Playing XI** — shown for both sides with who bats first. Batting order is
   set automatically by batting rating; tweak it with `/change <out> <in>`,
   then the host taps **Start Match**.

### Every over

1. The bowling captain picks a **bowler** (max 4 overs each in a T20, never
   two in a row).
2. …then a hidden **bowling plan**: 🛡 Defensive · ⚖ Balanced · ☠️ Mixed ·
   🔥 Aggressive · 🌀 Variation.
3. The batting captain picks a hidden **batting intent**: 🛡 Defensive ·
   🔁 Rotate Strike · ⚖ Balanced · 🚀 Aggressive · 💥 Ultra Attack.
4. Both are revealed and the over is bowled ball by ball.

### What decides the over

* **Counters.** Guess the plan right and you get +8% runs; walk into a plan
  your intent can't answer and the bowler gets +10% wicket chance. Best replies:
  vs Defensive → Ultra, vs Mixed → Rotate, vs Aggressive → Aggressive,
  vs Variation → Balanced.
* **Don't be predictable.** The same pick 4 overs running gets read (worse up
  to 6); one different over resets it.
* **Phases.** Powerplay 1–6 (attack pays), Middle 7–16 (rotate; Ultra is the
  worst pick), Death 17–20 (Ultra is worth most, never block).
* **Pitch.** Each surface has a par score and changes for the 2nd innings — read
  the toss tip. `/pitchstats` shows real numbers per pitch.
* **Momentum & pressure** (−2…+2) — boundaries and partnerships build it;
  wickets, maidens and a climbing required rate pull it down.
* **Weather & dew** — cloud and wind change during the match; on a night match
  dew builds late in the match. There is no rain and no DLS.
* **Traits** (Lets Play only), **Team Chemistry** (`/chemhelp`) and **form**
  (last matches nudge ratings).

### Impact Player

One substitution per side per match, IPL-style: before any over, tap the
Impact button or send `/impact` to bring a bench player on for someone in the
XI. Overseas ✈️ subs only while your XI is under the overseas cap.

### After the match

Batting & bowling scorecards after each innings, a summary card, a **match
analysis HTML file** (phase splits, worms, win probability, every over's
approach duel), and a highlights reel of the 3–5 biggest moments. Lost a card?
`/lastscorecard`. A tie goes to a **Super Over** (§16).

> Deep dive with the live numbers: `/matchhelp` (or `/matchhelp approach`).

---

## 🤝 4. Lets Play
<!-- topic: letsplay lp friendly roster -->

**Your own collected squad, traits and all, against another player's.** The
flagship mode.

**Start it** (in the group):

```text
/letsplay @rahul          ← 20 overs
/lp 5 @rahul              ← a 5-over friendly (any 1–20)
/letsplay                 ← as a reply to their message
```

**Rules**
* Both players need a legal Playing XI — checked before the invite goes out.
* Default 20 overs; custom 1–20 for friendlies. Tournament fixtures are always 20.
* Traits are live (after the traits vote).
* Ranked when 5+ overs; pays coins, gems, quest progress and career stats.
  Under 5 overs still pays and counts for rivalries, but isn't ranked.

**Tips** — `/setbo` saves your order so every match reuses it. `/playapp` moves
the match into the Mini App so your picks stay private.

**Related** — `/lpbot` (practice vs AI), `/lptour` (tournament fixture),
`/lpmulti` (vs a franchise).

---

## 🔀 5. Lets Play Multi
<!-- topic: lpmulti lpm -->

**Your own roster vs a real Challenge League franchise** (e.g. your XI vs
Mumbai Indians).

```text
/lpmulti AI              ← you pick League → Team; the AI captains it
/lpm AI 10 app           ← 10 overs, played in the Mini App
/lpmulti @rahul          ← Rahul accepts, picks League → Team and captains it
```

* The franchise fields its best legal XI automatically; the rest of its squad
  is the Impact Player bench.
* From the pitch onwards it is the normal Lets Play flow (`/change`, toss…).
* Leagues offered are the ones admins tick **Include in Multi**.
* **Always unranked** — no stats, POTM, coins, gems or W/L.

---

## 🏟 6. Challenge Leagues — CIPL, BBL, INT…
<!-- topic: cipl cbbl cint challenge league franchise ipl bbl -->

**Franchise cricket with fixed squads** — IPL, BBL, Internationals, and any
league an admin adds. No traits: it's pure ratings and captaincy.

**Start it** — reply to your opponent's message in the group:

```text
/cipl          ← IPL challenge
/cbbl          ← BBL
/cint          ← International
/cipl 6        ← a 6-over friendly (1–20)
/challengeIPL  ← long form, same thing
```

**Flow:** host picks a team → guest picks a team → host picks the pitch → both
the toss (guest calls, winner bats or bowls) → both pick a Playing XI (numbered
squad list, tap or type numbers) → host taps Start Match → overs.
Each setup turn has **5 minutes** (reminder at 4:30); nobody is fined for a
challenge that times out before the match starts.

**Rules** — the league's own XI rules apply (keeper, five bowling options,
overseas cap). Ranked, pays rewards. Any admin league answers `/c<league>` and
`/challenge<league>`; add `bot` (e.g. `/ciplbot`) to play the AI.

---

## 🌐 7. Multi League & The Hundred
<!-- topic: cmulti multi hundred 100b -->

**Each side picks its own league, then a team** — e.g. MI vs Sydney Sixers.

```text
/cmulti          ← 20 overs (reply to your opponent)
/cmulti 10       ← 10 overs
/cmulti 100B     ← The Hundred: 100 balls a side
/cipl multi      ← the long form still works
```

The Hundred is always 100 balls — don't add an over count with it. Hundred
leagues, tournaments and CL Tour matches always play full length.

---

## 🃏 8. Challenge Draft
<!-- topic: cdraft draft-challenge picks -->

**Both captains build an XI pick by pick, then play.** 👥 Group only.

```text
/cdraft        ← open it; a second player joins
```

* The bot deals **11 slots**. Each slot offers two cards of the **same role
  within a point of OVR** — the captain on the clock takes one and the other
  goes to the opponent.
* Career cards are never dealt.
* After 11 slots it is an ordinary Challenge League match: pitch, XI screen,
  toss, overs, Super Over on a tie.

---

## 🔺 9. 3-Team Cricket (3TC)
<!-- topic: threetc 3tc 3tcclassic classic three-team solidarity -->

**Three captains, one match.** 👥 Group only. Ranked from 5 overs per team.

### 3TC Classic

Start with `/3tcclassic` or `/3tc classic` for the format played in South
Africa’s 2020 Solidarity Cup. Invite two captains or let them tap **Join**.
Select **League teams** for a Challenge League with at least three eligible
franchises, or **Our own squads** for personal rosters. Each captain taps
eight names in batting order or types eight squad numbers. The host chooses
the pitch and starts the draw.

* **36 overs.** A draw sets who bats, who bowls and who waits in the dugout.
  Rotate after six overs. Every team bats once in each 18-over half.
* **Halftime.** The leading team bats first. Tied teams reverse their original
  order. Each team resumes its innings against the other opponent, keeping
  its runs, wickets and batters. Each bowler gets up to three overs in total.
* **Last batter.** After seven wickets the remaining player bats alone and can
  score only even runs. The eighth wicket ends that team’s innings.
* **Medals.** A two-way tie for gold goes to a Super Over. Captains pick the
  bowler and approaches. A tied decider repeats with the order reversed.
  Teams tied for silver share silver. Three equal totals mean shared gold.
* **Scorecards.** At the finish you get three team cards and one match
  summary with halftime scores, final totals and any rating changes.

### Standard 3TC

Choose an over count for three full XIs. Each side bats one continuous innings.

```text
/3tc           ← 6 overs each (an 18-over match)
/3tc 10        ← 10 overs each (1–20)
/3tc 6 bbl     ← choose the league the franchises come from
/3tc @ana @bo  ← reserve the two open slots for these players
```

### Standard rules

* **Three innings.** Each team bats **once**, for the full over count.
* While one team bats, the **other two share the bowling, alternating overs** —
  you bowl over 1, your rival bowls over 2, you bowl over 3, and so on. Each
  bowling team keeps its own figures and its own no-two-overs-in-a-row rule.
* With an odd over count the first team of the pair bowls one over more.
* **Most runs wins.** A tie on runs is broken by **fewest wickets**, then by
  **fewest balls faced**.

### Standard setup

1. `/3tc` posts a lobby with two open slots. **The order players join is the
   order they bat** — the host bats first. There is no toss.
2. The host chooses where the squads come from: **league franchises** or
   **everyone's own squad**.
3. Tap **League teams** to choose a Challenge League with at least three active
   squads of 11 or more players. A league key such as `bbl` or `cbbl` skips this
   list. Each captain picks a different franchise in turn, then picks eleven
   from it using the same numbered picker and the same league XI
   rules as `/cipl` (keeper, five bowling options, overseas cap). Tap the
   numbers or type all eleven at once.
   Own-squad mode skips the picker and uses each captain's current Playing XI.
4. The host picks the pitch, then taps **Start Match**.

### Controls for both modes

Each over, the captain of the team **bowling that over** picks the bowler and
the bowling approach, then the **batting** captain picks the batting approach.
The third captain sits that over out. Between innings a break card shows every
team’s score. The next batting captain starts play.

| Command | What it does |
|---------|--------------|
| `/matchinfo` · `/mi` | See the three scores and who acts next |
| `/3tcresume` · `/r3tc` | Restore the saved turn or break (any captain) |
| `/lastmatch` · `/lm` | See the most recent result |
| `/recentmatches` | Find match IDs in a private chat |
| `/rcl` · `/resumecl` · `/resume` · `/r` | Restore the controls in the original group. From a DM use `/rcl 1234` with the match ID |
| `/3tcend` · `/end3tc` · `/endmatch` · `/em` | Abandon the match (any captain), with no fine |

**Night arena scoreboard.** The over card and each break lead with a picture of all
three sides: a ring per team filling with runs, a white mark at the score to beat,
and who bowls next. Powerplay, last over, new leaders and the gold Super Over get
their own strip. An admin can turn it off (website → Scorecard settings); the
buttons work the same either way.

Each innings card shows the batting side and both opponents’ bowling figures.
The final **Match Summary** shows the podium and each captain’s rating change.
Use `/lastscorecard` or `/lsc 1234` to replay the images by match ID.

**Ranked play.** A completed match counts once per captain. Elo averages the
two results against the other captains. A sole first place counts as a win,
a sole last place as a loss, and second or a shared place as a draw. Only an
outright winner earns season points. The 24-hour limit applies to every pair.
If any pair is capped, the entire match is unranked. Short games, abandoned
matches and own squads with a gap of 10 or more overall also earn no rating.
3TC does not add head-to-head records, career stats or match coin and gem payouts.

---

## 🎯 10. Play Match — ball by ball
<!-- topic: playmatch pm ballbyball -->

**Full control of every delivery.** The bowler picks a delivery (and length for
pacers), the batter picks a shot, every ball.

```text
/playmatch @rahul     ← or /pm, /match
```

* Uses your roster and Playing XI. After accepting, the guest picks the overs (1–20).
* Each action has a timer: a warning at 45s, a forfeit at 90s (with a fine).
* `/endmatch` ends it early — a fine scaled by balls bowled is **burned**, not
  paid to your opponent.
* Ranked and rewarded (coins per over for winner and loser).

---

## ⚡ 11. Two-wicket Challenge
<!-- topic: cm twowicket -->

A fast shoot-out: **2 wickets per innings, up to 2 overs**, in the Mini App
match flow.

```text
/cm @rahul       ← or reply to them with /cm
```

Both XIs must be legal; only one challenge can wait in a chat at a time.

---

## 📱 12. Mini App match lobby
<!-- topic: wpm miniapp app -->

**A match played inside the Cricket Simulator Mini App.**

```text
/wpm 10            ← an open 10-over lobby anyone can join
/wpm 10 @rahul     ← invite one player directly
/wpmbot 20         ← vs a bot team, in the Mini App
/app               ← just open the Mini App
```

* 1–20 overs. `/wpmbot` has an autoplay toggle to let the AI play your side.
* Any over-by-over match can also move to the Mini App mid-game with `/playapp`
  (and back with `/playchat`).

---

## 🖥 13. Instant Sim — T10, T20, ODI, Test
<!-- topic: sim simulate t10 odi -->

**The whole match is simulated at once** — scorecard, winner and a ball-by-ball
commentary file.

```text
/sim            ← T20 vs an auto-generated Sim XI
/sim T10
/sim ISPL       ← street cricket, with the special overs (see 29)
/sim 12         ← custom 1–20 overs
/sim ODI        ← 50 overs
/sim Test       ← five days: sessions, new balls, follow-ons, declarations, draws
/sim Test 40    ← 40 overs a day (30, 40, 50, 60 or 90)
/sim            ← as a reply to a player: your XI vs theirs
```

| Format | Overs | Max per bowler | Powerplay | Death from |
|--------|-------|----------------|-----------|------------|
| T10 | 10 | 2 | 1–3 | 8 |
| ISPL | 10 | 2 | 1–2 + one you choose | 8 |
| T20 | 20 | 4 | 1–6 | 16 |
| ODI | 50 | 10 | 1–10 | 41 |
| Test | 5 days of 30, 40, 50, 60 or 90 | — | — | — |

* Uses your saved batting order (`/setbo`); only bowlers and all-rounders bowl.
* **Cooldown: 4 hours** (shorter on paid tiers). Replying to a player is a
  challenge: it uses **both** players' cooldowns, so you can't challenge someone
  who is still on cooldown. A rejected command never costs you a sim.

---

## 🤖 14. Play against the bot
<!-- topic: bot lpbot ciplbot vsbot wpmbot ai practice -->

| Command | What it is |
|---------|-----------|
| `/lpbot [chat\|app]` | **Lets Play vs the AI captain** — your roster, 20 overs, Approach game. Pick your new batsman after each wicket |
| `/ciplbot [league] [chat\|app]` | **Challenge League vs the AI** — you pick team, pitch and XI; the bot takes another team and fields its best XI. `/ciplbot bbl app` |
| `/vsbot <overs>` | Your XI vs a pre-built bot team, in chat (1–20, default 5) |
| `/wpmbot <overs>` | The same in the Mini App |
| `/lpmulti AI` | Your roster vs an AI-captained franchise (§5) |

```text
/lpbot          ← remembers chat/app from last time
/lpbot app
/ciplbot ipl chat
/vsbot 10
```

`/lpbot` and `/ciplbot` are **unranked practice**: no stats, POTM, coins, gems,
W/L or streak — and walking away mid-over costs nothing. The bot's picks stay
hidden, just like a human's.

---

## 👀 15. Watch bot vs bot
<!-- topic: botvsbot botmatch spectate watch -->

```text
/botvsbot      ← pick two bot teams and watch them play
/botmatch      ← spectate a bot-vs-bot match
```

Pure entertainment: no rewards, no stats.

---

## 🔥 16. Super Over & Bowl-out
<!-- topic: superover tie bowlout pbo -->

### Super Over (automatic on a tie)

In `/letsplay`, `/cipl`/`/c<league>` and `/cdraft`, a tie goes to a Super Over
played like a 1-over `/playmatch` — delivery and shot picks every ball.

* Each side: max **6 legal balls or 2 wickets**, whichever first.
* Wides/no-balls add runs and are re-bowled; byes/leg byes are legal balls.
* The side that batted **second** bats first in the Super Over.
* Still level after countback? Another Super Over — players already used are spent.

### Bowl-out

A tie-breaker and a standalone game: each side picks 5 bowlers, 10 deliveries
are bowled at the stumps, most hits wins; level → sudden death, one ball each.

```text
/pbo @rahul      ← a standalone player bowl-out (or /bowlout)
```

---

## 🏆 17. Challenge League Tour (series)
<!-- topic: cltour series bestof -->

**A best-of-3, 5 or 7 series between two players** with fixed franchise teams.

```text
/cltour @rahul     ← create (or reply)
/cltour            ← show your tour and the "Play Match N" button
```

1. Host picks a league → host picks a team → guest picks a team.
2. Host picks the length: **3, 5 or 7** matches → guest accepts.
3. Each match is a normal `/cipl` match (pitch, toss, XIs, overs), always full
   length. Only the next unplayed match can be started.

---

## 🧳 18. Friendly Tours
<!-- topic: tours cmtours mytours -->

**A personal multi-match tour against one player.**

```text
/cmtours @rahul    ← create: matches (3–6) → overs (5/8/10/15/20) → invite
/mytours           ← your tours: play the next match, info, stats
```

---

## 🎖 19. Lets Play Tournament
<!-- topic: lpt lptour letsplay-tournament -->

**A league of players** — each fixture is a normal Lets Play match with your
own roster, feeding a points table with NRR, leaderboards and optional playoffs.

**How to join:** a bot admin enters you by Telegram id. Ask in the group.

**Play your fixture** (reply to your opponent, or tag them):

```text
/lptour @rahul
```

**Follow it**

| Command | Shows |
|---------|-------|
| `/lpt` | Front page — table, fixtures, teams |
| `/lptable` | Points table (P W L T · Pts · NRR) |
| `/lptfixtures` | This round's fixtures, with your next matches on top |
| `/lptteams` | Who is in it |
| `/lptstats` | Leaderboards — runs, wickets, sixes, average, economy |

**Rules the bot enforces**
1. The tournament must be **running** (not draft/paused/finished).
2. Both players must be **entered**.
3. Your pairing must have a fixture in the **open round** — rounds open one at a
   time. (A tournament with no schedule is *free play*: anyone vs anyone.)
4. Both need a legal Playing XI.
5. Fixtures are always 20 overs. The fixture is claimed when the match starts, so a
   denied invite costs nothing.

Formats: single or double round-robin; playoffs none / top 4 / IPL playoffs /
knockout.

---

## 🏅 20. Challenge League Tournament
<!-- topic: ctour tournament cltournament franchise-tournament tipl -->

**A franchise tournament** — teams are owned (and co-owned) by players, squads
come from the league (or from a draft/auction), every fixture is a `/cipl`
match.

**Play your fixture** — use your league's tournament command, as a reply to the
opposing owner, e.g. `/tipl`. The pitch is fixed per fixture (home ground if
set). Owners: `/thome <team> | <stadium>` sets your home ground.

**Follow it**

| Command | Shows |
|---------|-------|
| `/ctour` | Front page |
| `/cttable` | Points table |
| `/ctfixtures` | Schedule, one round at a time |
| `/ctteams` · `/teamowner` | Teams and their owners |
| `/clsd <team>` | One team's schedule, form and results |
| `/teamtourstats [team]` | A team's tournament by the numbers |
| `/ctinjuries` | Who is injured and for how many matches |
| `/tournamentstats` · `/statstour <player>` | Stat boards · one player |
| `/mvp` | Most Valuable Player table |
| `/tteam` | Team of the Tournament |
| `/tbracket` | Playoff bracket picture |

**Several at once.** Each league can run its own tournament in parallel, with
its own commands — for `/tipl`: `/tiplinfo`, `/tipltable`, `/tiplfixtures`,
`/tiplteams`, `/tiplinjuries`, `/tiplstats`, `/tiplmvp`, `/tiplplayer <name>`.
The general commands list them all when more than one is running.

`/tourhelp` puts every tournament command on one card.

---

## 📝 21. Tournament Draft
<!-- topic: draft tournament-draft dpick -->

**How franchise owners build their squads, live, pick by pick**, from a player
pool the admin uploads. 👥 Runs in the group it is bound to.

| Command | What it does |
|---------|--------------|
| `/pick <player>` | Make your pick when you're on the clock |
| `/dboard` | Live board — who's up, time left, recent picks |
| `/dsearch [filters]` | Browse the pool — 🟢 available / 🔴 taken |
| `/dsquad [team]` | A squad by tier, slot progress, overseas count |
| `/dqueue <player>` | Your wishlist — used if your clock runs out |
| `/dtrade <team>` · `/dtrades` · `/dtradecancel` | Trade after the draft · the log · cancel your offer |

**Rules:** a slot's tier is a *ceiling* (a Platinum slot can take a Gold
player, but the slot is spent); the overseas cap refuses a pick that breaks it;
role minimums (keeper, bowlers) are enforced while you still have slots to obey
them. When done, the admin publishes the squads into a Challenge League and the
tournament (§20) begins.

---

## 🔨 22. Franchise Auction
<!-- topic: auction franchise-auction bid ipl-auction -->

**IPL-style auction in the group**: every franchise has a purse, players come up
in sets, the room bids.

```text
/bid           ← bid the next minimum (the safest, fastest bid)
/bid 15        ← ₹15 Cr      /bid 75L ← ₹75 lakh
.bid           ← dot shortcut (also .purse .squad .board .lb .mybids)
```

| Command | What it does |
|---------|--------------|
| `/aboard` | Live board with quick-bid buttons |
| `/apurse [franchise]` | Purses, max bids, squad counts, RTM cards |
| `/asquad [franchise]` | A squad with purse and max bid |
| `/ainfo` · `/arules` | Where it stands · every number it runs by |
| `/asets` · `/anextset` · `/anextplayer` | Sets and who is next |
| `/asoldlist` · `/aunsoldlist` · `/aretained` | Sold, unsold, retained |
| `/aleaderboard` · `/amybids` | Spend ranking · your bid history |
| `/artm yes\|no` | Answer a Right To Match on your former player |
| `/atrade <team>` · `/atradehelp` | IPL-style trades, before/during/after |

**The clock (default):** a lot opens with 60s; a bid with under 40s left puts
it back to 40s; ⚠️ 1st warning at 20s, ⚠️⚠️ 2nd at 10s, then a 5-4-3-2-1 count
and SOLD/UNSOLD. Retention and RTM work like the real IPL. Read-only commands
also answer in DM. Full guides: `docs/Franchise-Auction-Guide-Users.pdf`.

---

## 💼 23. RCPL Auction League
<!-- topic: rcpl auction-league solo career al -->

**Group multiplayer.** Open `/rcpl` in the group and choose a league. Each
manager can claim one franchise. The host starts a 45-second countdown
and AI managers take the open teams. Send `/rcplbid` or tap the quoted price.
Each bid resets the 30-second clock. Use `/auction` to reopen the live
board, purses and squads.

The host can pause, resume or end bidding. Selected unsold players return
for one accelerated round. Ending early honours the high bid and fills
any gaps in the squads. Reply to another manager with `/rcpl play` to play
your scheduled fixture with your claimed franchises. Both managers must be
ready to start. Send `/rcpl play` without a reply for a fixture against AI.
Human-involved fixtures use live match controls. AI-only fixtures simulate
automatically.

**Solo career.** In a private chat, you run one franchise for an IPL-style
season against AI managers.

```text
/rcpl            ← the hub: start, continue, or see the last career
/rcpl IPL        ← straight to that league's teams
/rcpl help       ← the full guide (/alhelp)
```

1. **Pick your franchise**, AI retentions on/off, AI difficulty (Easy/Normal/Hard).
   Entry fee **100 💎** per season.
2. **Retention** — keep up to 3 (₹18 / 14 / 10 Cr). Sides that keep ≤ 2 get an RTM card.
3. **Auction** — purse ₹120 Cr; sets Marquee → rating bands by role → Emerging →
   Accelerated. Each AI raise: **Bid**, **🚀 Jump** or **Pass** (20s). ⚡ Fast,
   ⏭ Skip player (`/skipplayer`), ⏸ Pause (`/alpause`/`/alresume`),
   `/simset [n]`, `/simtolast`.
4. **Squad rules** — ≥ 4 BAT, 4 BOWL, 1 WK, 2 AR; ≤ 18 players, ≤ 8 overseas.
5. **Trade window** — AI offers + up to 2 swaps of your own (`/altrade`).
6. **Season** — round robin + IPL playoffs. `/alplay` plays your next match
   (ball by ball, 20 overs; AI matches are simmed). `/altable`, `/alfixtures`,
   `/alstats`, `/alsquad`, `/alpurse`, `/alcard`.
7. **Career** — Start Season N+1; ratings move with performance; `/alhof` is the
   Hall of Fame. `/alquit` discards (fee not refunded).

**Prizes per season:** champions 25,000 coins + 15 💎, runners-up 10,000 + 5 💎,
playoffs 4,000 coins (once per season, max one paid season per 48 h, not if you
conceded a match). Matches themselves are unranked.

---

## 📚 24. League Seasons
<!-- topic: seasons league-seasons history champions -->

A competition (e.g. "IPL") played season after season, with a history of
champions. Each new season starts by mega auction, mini auction or manual teams.

```text
/seasons                    ← every season: champion, runner-up, caps
/seasons IPL                ← one competition
/seasons Virat Kohli        ← one player, season by season
```

---

## 🧮 25. Fantasy League
<!-- topic: fantasy fl -->

A weekly fantasy cricket league: pick a squad in the Mini App, score points from
real in-bot performances.

| Command | What it does |
|---------|--------------|
| `/fantasy` | Open the league and the squad picker |
| `/myfantasy` | Your squad and points |
| `/fantasyleaderboard` | The leaderboard |
| `/fantasystats` | Top scorers this week |
| `/fantasyguide` | The rules |

---

## 📈 26. Ranked ladder, rivalries & rewards
<!-- topic: ranked rank rivalry rewards elo ladder -->

### Ranked ladder

Eligible completed PvP matches of 5+ overs (Lets Play, CIPL/Challenge League, 3TC,
`/playmatch`, `/wpm`, including their Super Over and bowl-out finishes) affect
ranked ratings. Beating a stronger player pays more. Standalone Super Over
practice is unranked.

| Division | Rating |
|----------|--------|
| 🥉 Bronze | below 1050 |
| 🥈 Silver | 1050 |
| 🥇 Gold | 1150 |
| 🔷 Platinum | 1250 |
| 💎 Diamond | 1350 |
| 👑 Legend | 1450 |

* First 10 matches are placements (bigger swings).
* Monthly season: with 5+ ranked matches you're paid by division (Silver 1,000
  coins → Legend 20,000 coins + 10 💎); ratings then reset halfway to 1000.
* The same pair can affect ratings 3 times in a **rolling 24 hours**. Positive
  gains fall to **100%, 50%, 25%** for the first, second and third meeting;
  subsequent meetings award no ranked or season points. Swapping sides or
  crossing midnight does not reset the limit. Rated losses keep their full Elo cost.
* Wins against an opponent **400+ rating below** give **zero ranked gain and
  zero season points**. Smaller gaps already reduce rewards through Elo.
* Match season points come **only from eligible ranked wins**: 25 against an
  equal-rated player, scaled up for stronger opponents and down for weaker
  opponents, then reduced by the same repeat-opponent multiplier. Losses and
  draws give no season points. Quick Match results give no match points.
* Game activities also earn small season bonuses: claims, daily/login rewards,
  packs, quest claims, upgrades, trades, traits, achievements and reward drops.
  Each category has a daily limit, with **40 activity points maximum per UTC
  day** across all categories. These bonuses do not change ranked ratings or
  season wins. See [the full activity table](ranked-season-scoring.md#game-activity-points).
* Never rated: bot matches, `/lpmulti`, under-5-over friendlies, "won't count"
  mismatches, unranked practice and matches stopped without a completed result.

`/rank` · `/ranked` · `/rivalry @user` · `/h2h @user`

### Rivalries

After 5 meetings two players become a named rivalry: series score on every
result card, +250 coins per rivalry win, and rounds of 5 (winner of a round:
+3,000 coins + 2 💎). Bonuses count 5+ over matches, up to 3 per pair per day.

### Match rewards

Winners and losers earn coins per over played (defaults 300 / 150, operator
configurable), plus gems, quest progress (`/myquest`), achievements and career
stats. Unranked practice modes pay nothing.

---

## 🛠 27. During a match — pause, resume, fix
<!-- topic: controls pause resume continue saved endmatch -->

| Command | What it does |
|---------|--------------|
| `/matchinfo` | Striker, bowler, score, target |
| `/impact` | Open the Impact Player picker |
| `/change <out> <in>` | Swap a player in your XI after the toss, before the match starts. In a tournament with saved teams the list under the Playing XI picture has every number, and the picture changes too |
| `/pause` | Save a Lets Play / Challenge League match exactly where it is ⏸️ |
| `/continue <MatchId>` | Carry it on from that ball, in any group (other captain taps ✅ Ready) |
| `/saved` | Your paused, cleared and timed-out matches |
| `/resume` · `/rcl [MatchId]` | Buttons disappeared? Bring the match back |
| `/playapp` · `/playchat` | Move the match to the Mini App / back to chat |
| `/endmatch` | Ask to end your match (a fine applies) |
| `/clearmatches` | Clear a stuck match in this chat (it is saved first) |
| `/lastscorecard` | Re-send the last scorecards in this chat |

---

## ❓ 28. Troubleshooting & FAQ
<!-- topic: faq help trouble stuck problems -->

**"Your XI is not valid."** Run `/autobuild`, then check `/playingxi`. You need
a keeper and enough bowling options.

**The buttons vanished.** `/resume` (or `/rcl`, or `/rcl <MatchId>`).

**The chat is stuck with an old match.** `/clearmatches` — a Lets Play /
Challenge League match is saved first, so `/continue` it later.

**"There is already a challenge waiting in this chat."** One lobby per chat:
finish or let it expire, or play in another group.

**My opponent has no @username.** Reply to their message with the command.

**My tournament fixture won't start.** The tournament may be paused, your
fixture may be in a round that hasn't opened, or one of you isn't entered —
the bot's reply says which. Check `/lptfixtures` or `/ctfixtures`.

**Why didn't my rating change?** Bot matches, `/lpmulti`, under-5-over matches
and the 4th+ match of the day between the same pair are not rated.

**`/sim` says I'm on cooldown.** It's every 4 hours (less on paid tiers).

**Something else?** `/report <message>` or `/feedback <message>` reaches the
admins.


## 🎾 29. ISPL Street Cricket (T10)
<!-- topic: ispl isplbot cispl isplrank isplstats ispltour street streetcricket tapeball fifty50 -->

Ten overs a side, two overs a bowler, and three special overs that exist in no
other CMU format. Same roster, same buttons and same cards as `/letsplay`, but
ISPL has **its own match engine**, built for ten overs.

| Command | What it is |
|---|---|
| `/ispl [@user]` | Challenge a player to an ISPL T10 with your own roster |
| `/isplbot [chat\|app]` | ISPL T10 against the AI captain — unranked practice |
| `/cispl [@user]` | **League teams** under street rules — the host picks a league and a team, the guest picks a team from it |
| `/isplrank [@user\|board]` | Your street-cricket ladder card, or the season's table |
| `/isplstats [board\|mine\|<player>]` | The street leaderboards: nines, 50-50 overs defended, tape-ball spells |
| `/ispltour [@user]` | An official ISPL tournament fixture (`/ispltourtable` for the standings) |

**Street scoreboard.** An admin can turn on a picture scoreboard for ISPL matches
(website → Scorecard settings). Tape-ball, 50-50 and power-play overs each get
their own banner; the buttons work the same.

**Match summary.** Every ISPL match ends with its own street poster: the result,
both scores, each side's 50-50 result, tape-ball overs and nines, the top players
and the Player of the Match.

Aliases: `/streetcricket`, `/isplb`, `/challengeISPL`, `/streetrank`, `/streetstats`.

### How a street over is decided

- **Batter against bowler** still counts most. The stronger side wins more often,
  not every time.
- **Your plan against theirs.** Every plan has a good answer. Ultra Attack hurts a
  Defensive field, Variation is the answer to a slogger, Rotate Strike beats Mixed,
  and Defensive or Aggressive batting stands up to Aggressive bowling.
- **Don't repeat yourself.** From the third over in a row on the same plan, the
  other side starts to read you.
- **New batters are at risk** for their first few balls, then settle. After about
  28 balls they tire.
- **Need runs? Your batters swing harder.** That means more boundaries and more
  wickets. A side that is cruising takes fewer risks.
- **The field reacts.** After a big over it drops back; after a quiet one it comes
  in and there are gaps to hit. It works the same for both sides.
- **The special overs matter.** The tape ball is a weapon for a pace bowler and a
  gift from a spinner. Batters go hard in the 50-50 over and the power play, and
  get out more too.

`/sim ISPL` and the win chance on the cards use the same engine.

### The 50-50 over

After over 5 the batting captain is offered a **strategic timeout**. Take it
and you choose **which of overs 6, 7 or 8** carries the 50-50, and **which
bowler** you challenge to bowl it — only a bowler who has bowled **at most one
over** so far, and no U19 player.

- Score **16 or more** in that over → your side gains **half the over's runs**
  on top.
- Fall short → you **lose half** of them.
- The swing lands **however the over ends**. Lose your last wicket half way
  through and it still counts. In a chase, passing the target inside the 50-50
  over only wins if you are **still past it after the swing**; if not, the over
  carries on.
- A half run rounds **down**; a **1-run over or a maiden counts as 0**, so
  there is nothing to lose and nothing to gain from one.
- The swing is **team extras**. No batter's and no bowler's personal figures
  move, however it goes.

The challenged bowler **has to** bowl it, so they are held back until then, and
you cannot challenge whoever bowled the last over for the very next one.

**Decline** and over 8 becomes a **compulsory** 50-50 — with the bowling
captain choosing who bowls it, not you.

> 21 runs in the over → **+10** → the over is worth **31**.
> 12 runs in the over → **−6** → the over is worth **6**.

### The tape-ball over

The bowling captain **must** bowl **one** tape-ball over and may bowl **two**,
anywhere in the innings. The tape ball comes off the pitch quicker: harder to
time, but it flies when the batter connects. Save it for a **pace** bowler. You are asked before the over,
once the bowler is set. If you reach the last over that could still carry it,
it is bowled with the tape ball whether you like it or not. It is **never** the
50-50 over.

### Nine street runs

A ball hit clean over the fence into the crowd is **9 runs**, credited to the
**batter**. It needs power, timing and intent — play aggressively and you will
see more of them. A nine is a crowd boundary: nobody runs, so the strike does
not change.

### The tactical power-play

Overs **1-2** are the bowling power-play. The batting captain takes **one more**
power-play in overs **3-9**, asked before each over; untaken by over 9, it is
compulsory there. Only three fielders may stand outside the circle in it.

### League teams, street rules — `/cispl`

`/cispl` plays an ISPL match between two teams from any **Challenge Data**
league (IPL, BBL and so on). Reply to your opponent with `/cispl`, then:

1. The **host picks a league**.
2. The **host picks a team** from it.
3. The **guest picks a team** from the same league.

After that it runs like `/cipl`: pitch, Playing XIs, toss. The match is always
ten overs under the street rules above, whatever the league's own format. Until
they pick a team, the host can tap **◀ Leagues** to choose another league.

**Admins:** every active league with players in **Challenge Data** is offered.

`/ispltour` and `/ciplbot ispl` play the league that is itself called **ISPL**.
Give it teams under **Challenge Data → ISPL**; until you do, it uses six
built-in franchises: 🔵 Mumbai Gullies, 🟡 Chennai Streets, 🔴 Bengaluru
Tapeballers, 🟣 Kolkata Alleys, 🟠 Hyderabad Sixers and 🟢 Srinagar Chinars.

### Tennis-ball ratings

A tape ball is light and skids, so the street game rewards slightly different
cricketers. In **every** ISPL match — `/ispl`, `/isplbot`, `/cispl` and
`/sim ISPL` — a small adjustment is applied to what the engine reads:

| | On a tape ball |
|---|---|
| Pace and seam bowlers | **Better** — the ball comes off the pitch quicker |
| Spinners | **Worse** — a light ball grips less |
| Power hitters | **Better** |
| Batters who live on timing | **Worse** — less of the ball's own weight to use |

Nothing moves by more than **6**, and your **cards are not changed** — the
printed ratings stay exactly as they are, and the adjustment applies only inside
an ISPL match. The XI picker tells you which way each pick leans
(🎾 *Tape-ball specialist*, 💥 *Power hitter*, 🧊 *Built for the hard ball*), so
the best T20 XI is not automatically the best street XI.

### The street ladder — `/isplrank`

Street cricket has **its own ladder**, beside `/rank`'s all-formats one. Ten
overs, two an over, a 50-50 over to call and a tape ball to place is a different
game, and being good at it is a separate skill — so an ISPL match rates on
**both** tables. Nothing about `/rank` changed.

| | |
|---|---|
| `/isplrank` | Your card: rating, division, nines hit, 50-50 record |
| `/isplrank board` | The season's street table (also `top`, `ladder`) |
| `/isplrank @user` | Somebody else's card |

Divisions, on the same bands as `/rank`: 🥉 Street Rookie · 🥈 Gully Regular
1050 · 🥇 Street Smart 1150 · 🔷 Tape Ball Pro 1250 · 🎾 Gully Master 1350 ·
👑 Street Legend 1450. Three ranked street matches put you on the board, and
the table resets with the monthly season (your rating carries half way back,
your career best never resets).

**What rates:** `/ispl` and `/cispl` against another captain. **What does not:**
`/isplbot`, `/sim ISPL`, a spectated match, and anything that already does not
count for stats. The same anti-boosting rules as `/rank` apply — three rated
meetings per pair in a rolling 24 hours, with gains at 100%, 50%, 25%.

A **forced** over-8 50-50 does not count towards your 50-50 record. It is
compulsory when you decline, so crediting it would be crediting you for a
decision the rulebook made.

### The street boards — `/isplstats`

Street cricket produces three things an ordinary scorecard has no column for,
so each gets a board. They are about **cricketers**, not captains, and every
completed ISPL match feeds them — practice included, because a nine is a nine
whoever was in the other dugout.

| | |
|---|---|
| `/isplstats` | 9️⃣ **Street runs** — who has hit the most balls into the crowd |
| `/isplstats fifty50` | 🎲 **50-50 overs defended** — bowlers who held the batting side under the target |
| `/isplstats tape` | 🎾 **Tape-ball specialists** — ranked on wickets, then on runs conceded |
| `/isplstats mine` | Any board, narrowed to your own squads |
| `/isplstats <player>` | One cricketer's whole street record |

The 50-50 board ranks on **how many** overs a bowler defended, not on a
percentage: defending your only one proves nothing. The tape board shows runs
per tape-ball over beside the wickets.

### The match card

Street cricket produces three things the scorecard's columns cannot hold, so
the match-summary graphic carries them in a strip of chips under the header:

| | |
|---|---|
| **Street runs** | how many balls went into the crowd — `4 × 9` |
| **50-50 swing** | what each innings' challenge cost or earned — `+13 / -8` |
| **Tape overs** | which overs were bowled with the tape ball, per innings — `3, 7 / 4` |

A chip appears only when there is something to say. A match with no nines
simply has no nines chip, and a 50-50 over the innings never got to is not
a swing, so it is not shown. Every other format's card is unchanged — without
chips there is no strip, and the card is the one it has always been.

### Tournaments and the monthly championship

**`/ispltour`** is the official ISPL competition. It is the bot's ordinary
tournament system pointed at the ISPL league, so everything that comes with a
tournament comes with it — fixtures, a table (`/ispltourtable`), statistics
(`/ispltourstats`) and the read-only hub (`/isplfixtures`). An admin creates one
on the website against the **ISPL** league and picks which franchises take part;
every fixture is then a ten-over street match under the rules above, whatever
length the tournament was created at.

**The Monthly Street Cricket Championship** is the street ladder itself: whoever
tops `/isplrank board` when the month ends is that month's champion, and the
title is recorded. `/isplrank champions` lists the past months' winners with the
rating, record and nines they finished on. The ladder then resets into the new
month — ratings carry half way back, career bests never reset — so each month is
a fresh title race.

### Playing one

```
/isplbot          ← practise against the AI first
/ispl @friend     ← then the real thing, with your own roster
/cispl @friend    ← or with league teams: host picks the league
/sim ISPL         ← the whole match at once, the AI making every street call
/isplrank         ← where you stand on the street ladder
/isplstats        ← who is actually good at the street game
/ispltour         ← the official competition
```

Per over you answer: your bowler → tape ball? → bowling plan → power-play? →
batting plan. The AI answers whichever of those belong to it, instantly. Leave
a street decision unanswered and the clock plays the AI's choice for you — a
tactical toggle never costs you the match.

**Related** — `/matchhelp` (the Approach game), `/letsplay`, `/lpbot`, `/cipl`.

---

## 🏏 30. Mini Test Championship
<!-- topic: mtest cmtest minitest testchampionship declare mtctable mtcrank mtcstats mtchonours mace followon -->

Two innings each, played over by over, with a championship that ends in a Grand
Final every month.

| Format | Command | Overs an innings | Wickets | Match overs | Follow-on lead | Bowler limit |
|--------|---------|------------------|---------|-------------|----------------|--------------|
| **Mini** | `/mtest @user` | 5 | 5 | 20 | 25 | 2 |
| **Major** | `/mtest 10 @user` | 10 | 7 | 40 | 50 | 3 |
| **Grand** | `/mtest 20 @user` | 20 | 10 | 80 | 90 | 5 |

`/mtest` uses your own Playing XI and traits. `/cmtest` takes the same lengths
with **league teams**: the host picks a league, then each captain picks a team.
Both count for the championship. The invitation, pitch and toss work as in
`/letsplay` and `/cipl`. There is no Impact Player.

### Time is a resource

The first three innings stop at the format's overs. **The last innings gets
every over still left in the match.** Bowl a side out early, or declare, and you
buy more time to win.

* **Declare** — the button on the batting captain's card, or `/declare`. Any
  time between overs in the first three innings, after at least one over. Not in
  the third while you are still behind, which could only lose.
* **Follow-on** — lead by the number in the table after the first innings and
  you choose: make them bat again at once, or bat again yourself.
* **Play for the draw** — see below.

### How a Test ends

| What happens in the last innings | Result |
|----------------------------------|--------|
| The target is passed | Win by wickets |
| Bowled out, or short when the overs run out | **Loss by runs** |
| Scores level | Tie |
| You called the draw and survived | Draw |
| You called the draw and were bowled out | Loss |

A side can also win by an innings, without batting twice.

**A draw has to be earned.** In the last innings, with at least 2 overs left (4
in Major, 8 in Grand), tap **Play for the draw**. You give up the chase for
good and can only choose Defensive or Rotate Strike. Survive every over and the
match is drawn. Fall short without calling it and you lose.

### What changes during a match

* **The ball** — new, it swings and seams. Then it goes soft and batting is
  easiest. Old, it reverses and grips. After 15 overs of an innings the bowling
  captain may take a **new ball**.
* **The pitch** wears through all four innings, so batting last is hardest.
* **Long stays** wear batters down. The card marks anyone tiring.
* **Five days** — the overs are split into five days, with a stumps score at the
  end of each.
* **The forecast** — every over card shows the chance of each result, such as
  `ALP 46% · Draw 21% · BET 33%`. It only describes the match. It never changes
  a ball.

### Confidence, rhythm and stamina

Every over card shows how the players in the middle are feeling:

```
🏏 J Root ▰▰▰▱▱ 63 ▲14 · In control
🏏 B Stokes ▰▰▱▱▱ 31 · Nervy
🎳 M Starc ▰▰▰▱▱ 66 · In rhythm · 🔋 41% Tiring
```

* **Confidence** — a new batter is short of it. Runs build it and dot balls drain
  it. A blocked ball *helps* a batter told to play **Defensive**, but hurts one
  who is swinging. Low confidence costs wickets. High confidence brings
  boundaries and safety. It drops when a partner is out, a catch goes down, or
  play stops for the night.
* **Rhythm** — dots and wickets build it, boundaries break it. The bowler buttons
  show 🔥 for a bowler in rhythm and ❄️ for one who is struggling.
* **Stamina 🔋** — quicks burn it fastest, spinners slowest, and an **Aggressive**
  plan costs the most. Under 65% a bowler starts to lose bite.
* **Rest** — bowlers recover a little with each over off, more overnight, and
  half of what they have lost while their side bats. Enforce the **follow-on**
  and they get no such rest.

A captain can play a new batter in, then attack once they are set, and save the
quicks for when the ball or the pitch helps them. Card ratings never change.

### Your turn, and leaving

You are reminded after **3 minutes** and lose the match after **10**. `/rcl`
brings the current buttons back. `/endmatch` concedes: it counts as a loss, with
no coin fine.

### The championship

| Result | Points |
|--------|--------|
| Win | 12 |
| Tie | 6 |
| Draw | 4 |
| Loss | 0 |

* `/mtctable` ranks captains by the **share of points won**, so playing more
  never beats playing better. You need **5 matches** in the month to qualify.
* Two captains can play **3 rated Tests against each other in 24 hours**. After
  that, or when the XIs are 10 or more rating points apart in `/mtest`, the
  match is unranked.
* If a captain quits or times out before an innings is complete, they take the
  loss but the opponent earns no points.
* `/mtcrank` is a separate Test ladder with its own divisions. Tests do not move
  `/rank`.
* A win or loss pays the normal match coins and gems. Draws, ties and matches
  that were conceded pay none.

### The Grand Final and the Mace

When the month ends the top two have **7 days** to play `/mtest final`, a Grand
Test with their own teams. A win takes the **Mace**. If the final is drawn, tied
or not played, the table leader keeps it, so second place has to win.
`/mtctable champions` lists every holder.

### Stats and the Honours Boards

* `/mtcstats` shows the leading run scorers and wicket takers;
  `/mtcstats Joe Root` one player's Test career: average, best innings and match
  figures, fifties, hundreds and five-fors. Test figures stay out of T20 career
  stats.
* `/mtchonours` lists the grounds with an **Honours Board**, and
  `/mtchonours Eden Gardens` opens one. One innings gets a name on it: 40 runs or
  4 wickets in a Mini Test, 75 or 4 in a Major, 100 or 5 in a Grand or Classic. A true
  hundred or five-for is marked 🥇 in any format. Names are never removed.

**Related** — `/test` (five days, see 31), `/matchhelp`, `/letsplay`, `/cipl`, `/lsc`.

---

## 🏏 31. Classic Test
<!-- topic: test ctest classictest fiveday spell tempo nightwatchman stumps weather draw -->

The full game: five days, two innings each, ten wickets, weather, and a draw
when time runs out. You play **a spell at a time**, so a whole Test is about 35
turns for each captain.

| Command | Overs a day | Overs in the match | Follow-on lead | New ball after |
|---------|-------------|--------------------|----------------|----------------|
| `/test 30 @user` | 30 | 150 | 100 | 27 overs |
| `/test @user` | 40 | 200 | 125 | 36 overs |
| `/test 50 @user` | 50 | 250 | 150 | 44 overs |
| `/test 60 @user` | 60 | 300 | 175 | 53 overs |

`/test` uses your own Playing XI and traits. `/ctest` takes the same lengths with
**league teams**. Shorter days mean faster scoring and more wickets, so every
length gives a real contest: about one Test in six is drawn.

### A spell

A day is six spells, split by Drinks, Lunch, Tea and Stumps. The last session of
the match is played in shorter ones. For each spell:

1. **The captain in the field** ticks two bowlers, one for each end, and taps a
   plan. The plan stays secret until the spell is over.
2. **The batting captain** sees the bowlers and picks a tempo.

| Plan | What it does |
|------|--------------|
| 🗡️ **Attack** | Slips in. More wickets, but gaps for the batters |
| ⚖️ **Balanced** | A bit of both |
| 🧤 **Contain** | Men back. Fewer boundaries and fewer wickets |
| 💥 **Bouncers** | Quicks only. Dangerous, and hard on their legs |

| Tempo | What it does |
|-------|--------------|
| 🛡️ **Dig in** | Survive, few runs |
| 🧱 **Steady** | Normal Test batting |
| 🎯 **Positive** | Look to score, with some risk |
| ⚔️ **Attack** | Fast runs, big risk |

Two wickets end a spell early, so both captains can think again.

**No choice is best every time.** Swing at a spread field and you are caught in
the deep. Block with men round the bat and one will carry. Dig in while a pair is
nervy, score once both are settled; attack a new batter, spread the field for two
who are set.

### Read the match

* **Your card** reads from the top down: the clock, both sides' scores, the
  situation, each side's chances, then the batters, the bowlers and the ball. Your
  question comes last, right above the buttons. Tap **Plan guide** or
  **Tempo guide** for what each choice does, and **The numbers** for full figures,
  exact meters and who won each session.
* **Faces and marks** — batters: 😰 nervy, 😐 finding their feet, 😎 in control,
  🔥 on fire, 😓 tiring. Bowlers: ⚡ quick, 🌀 spinner, 🔥 in rhythm, ❄️ struggling.
* **Swing, Seam, Turn** — up to three dots each on every card: what the ball is
  doing right now.
* **The ball** — new it swings, old it reverses and grips. When the overs in the
  table are up, the captain in the field may tick **Take the new ball**.
* **The pitch** — a green top helps the quicks early, then flattens out. A dry or
  dusty one turns more every day, so bat first there. Elsewhere batting last is a
  small help, because you know what you need. The pitch menu says what each does.
* **Confidence, rhythm and stamina** — the same meters as in the Mini Test (see
  30). A bowler kept on all day is tired on the next, spinners included, so turn
  to a third and a fourth bowler in time. A night's sleep brings back about half.
* **The weather** — rain and bad light take overs out of the match for good. Each
  evening's card shows tomorrow's forecast, so plan your declaration around it.
* **Day-Night Tests** — about one in seven, with a pink ball that swings more
  when it is new.

### Captain's calls

* **Declare** — the button on the batting captain's card, or `/declare`. Between
  spells, in the first three innings, but not in the third while you are still
  behind. Changing innings costs an over or two.
* **Follow-on** — lead by the number in the table and you choose. Enforce it and
  your bowlers get no rest.
* **Nightwatchman** — tick it before the last spell of a day. If a wicket falls, a
  bowler goes in to protect the next batter.
* **Offer a draw** — in the last session of day five. It counts only when the
  other captain accepts.

### How it ends

| What happens | Result |
|--------------|--------|
| The target is passed | Win by wickets |
| Bowled out in the last innings | Loss by runs, or a tie if scores are level |
| Bowled out twice and still behind | Loss by an innings |
| Time runs out | **Draw**, whoever is ahead |

Nobody has to call a draw here, as they do in a Mini Test. Bat out the last day
and you have saved it.

### Stumps

Every evening the scoreboard goes up as a picture: the scores, who won each
session, the not-out pair, the best of the day, the chance of each result and
tomorrow's weather. The last poster shows how close it was, with the Player of
the Match.

### What it counts for

A Classic Test gives the same points as a Mini Test, in the same table
(`/mtctable`), ladder (`/mtcrank`) and stats (`/mtcstats`), and pays the coins of
a T20. The limits on rated matches in 30 apply here too. A hundred or a five-for
goes up on the ground's Honours Board. You are reminded after **3 minutes** and
lose the match after **10**. `/rcl` brings the current buttons back.

Want to see one first? `/sim Test 40` plays the same game in a second.

**Related** — `/mtest`, `/cmtest`, `/mtchonours`, `/matchhelp`, `/sim`.

---

*Commands and numbers here are the defaults; an operator can change cooldowns
and rewards, and the bot's own replies (`/arules`, `/rcpl help`, `/matchhelp`)
always show what is live. Get this guide again with `/matchguide`.*
