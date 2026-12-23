# HitFest 2.0 — Player Guide

**Unleash the madness.** HitFest is a fast, turn-based batting shoot-out played
right in the group chat. You manage a trio of **real 92+ superstar** batsmen,
pick your shots ball by ball, and chase the highest score. It's all for fun —
HitFest has its own records and never touches your normal CMU team, matches or
stats.

> HitFest runs in any Telegram group or supergroup where CMU is present (never
> in DMs), when the global feature switch is on. No Official GC membership or
> Community Arena activation is required. Each group has its own battle and
> records; you still cannot play two CMU games at once.

---

## Quick start

1. Type **`/hitfest`** (or **`/batbattle`**) in the group.
2. A lobby opens. Tap **Join** to get in. The host picks the **format** and
   taps **Start** (a full lobby auto-starts).
3. Everyone is dealt three random 92+ batsmen. On your turn, tap a **shot
   button** for each ball.
4. Six legal balls or two wickets end your over. Highest total wins. 🏆

Each turn has a shot clock — if it runs out, the ball is auto-played for you, so
keep an eye on your turn.

---

## The formats

| Format | Overs | Notes |
|--------|:-----:|-------|
| ⚡ **Super Over** | 1 | One over, maximum destruction. |
| 💥 **Power Bash** | 2 | Two overs, bigger totals. |
| 🔥 **Boundary Blitz** | 3 | Three overs; batting order rotates each round. |
| 🛣 **Street Mayhem** | 5 | Arcade ruleset — some sixes become **nines**, plus Double Trouble / Swing Ball / Powerplay twists. |

Pick **Ranked** to put your rating on the line, or **Casual** for a relaxed game.
(Street Mayhem and experimental twists don't count toward Ranked.)

---

## How a ball works

- Each ball shows the real bowler and the delivery coming at you. Choose a shot
  that **suits** the delivery (e.g. Loft a full ball, Sweep a leg-spinner) for
  the best chance of a boundary — a wrong or defensive shot is far riskier.
- **Ratings barely matter.** A 92 can out-hit a 100: it's about shot choice,
  timing and a bit of luck, not who's got the bigger card.
- **Two wickets** end your over early. **Wides and no-balls** don't use up a
  legal ball, and a **free hit** can't get you out (except a run-out).

---

## The pictures

Each picture leads its card, with the same figures in text folded underneath:

- **The line-up** — every manager's three batters, before the first ball.
- **You're up** — the last over ball by ball, your trio, the standings and what
  you need.
- **Every ball** — what just happened, the score, the over so far, who is
  batting and the runs you need to lead.
- **The result** — the winner, the final table and the match awards.

You keep one colour for the whole battle. If Telegram will not take a picture,
the card arrives as text and the game carries on.

---

## Your commands

| Command | What it does |
|---------|--------------|
| `/hitfest`, `/batbattle` | Open or create a battle lobby |
| `/hitcancel` | Cancel the current lobby/battle (host or group admin) |
| `/hitrules` | How scoring works |
| `/hitrecords`, `/hittop` | 🏅 Records Centre — leaderboards (runs, sixes, wins, best over, strike rate, and more) with filters |
| `/hitstats` | 📊 Your career profile (or `@someone`'s) — totals, form, batting, rivalries, achievements |
| `/hitvs @user` | ⚔️ Head-to-head rivalry with another manager |
| `/hitranked` | 🏆 Your Ranked points, division and the ranked leaderboard |
| `/hittitles` | 🎖 Equip a title you've unlocked |
| `/hitchallenges` | 🎯 Your daily & weekly challenges and progress |
| `/hitchampions`, `/hitweekly` | 👑 This week's championship + Hall of Fame |
| `/hitpredictstats` | 🔮 Your winner-prediction accuracy |
| `/hitreplay` | 🎬 Replay the last battle's highlights, ball by ball |

Navigation buttons on records/profile/replay screens belong to **you** — only the
person who opened a screen can page through it.

---

## For spectators

Not batting? You can still join the fun:

- **Vote** in the winner-prediction poll before the first ball (your prediction
  stats are tracked — see `/hitpredictstats`).
- **React** with Telegram reactions (🔥 🚀 🐐 😂 💀) on the live battle message.
- Watch the **Live Battle Centre** — it pins itself, updates every ball, and has
  tap-to-expand scorecards, standings and highlights.

---

## After the battle

The final card shows the **podium**, **match awards** (Six Machine, Best Strike
Rate, Best Over, clutch moments) and your **rewards**. From there you can:

- 🔁 **Rematch** — start a fresh lobby (everyone re-joins; nobody is auto-added).
- 🗳️ **Vote Format** — the community poll picks the next format.
- 📊 **Records** · 🎬 **Replay** · 📤 **Share** · ❌ **Close**.

---

## Good to know

- **One battle per group at a time**, and you can't be in a HitFest battle and a
  normal CMU match at once — finish one first.
- **Your HitFest records are separate** from your cricket career and are never
  affected by it (and vice-versa).
- **Rewards** (CXP) are capped and credited once per battle; playing your own
  shots (not timing out) is what qualifies you.
- **No gambling, no entry fees** — predictions and votes are just for fun and
  stats.

Have fun, and swing big. 🏏💥

## HitFest 2.1 shot clock

New battles use a 40-second per-delivery clock and a 40-second first-ball window. Hosts/admins can use `/hittime 10` through `/hittime 60` or `/hittime reset` during Casual setup/registration; Ranked uses the admin default. Five automatic delivery attempts maximum per manager across the battle (extras count). The sixth timeout forfeits remaining turns; committed runs remain, but no podium rewards or positive RP. No whole-over autoplay. Existing completed records are unchanged.

New battles default to `live` presentation: one pinned centre plus one fresh delivery card at the bottom of chat. `compact` sends one card per turn and edits that card; `minimal` keeps only the pinned centre. Configure `message_mode` on the HitFest admin page. Old controls are retired; a failed/ambiguous delivery-card send falls back to the known pinned message instead of resending blindly. New-turn cards mention the manager and combine the preceding over/round summary. The host can be replied to using their original command message.

New-turn reply targets use the manager's recent group message when available; the stable user-ID mention is present even if Telegram cannot reply to the original message. The reply-target cache is bounded and not persisted.

## Broadcast rich-message layout

Live delivery cards now use separate native compact score and crease tables, one evidence-based event headline, short boundary commentary, a single lead target, and the next bowler/shot clock. Major events get pull quotations. Turn-start cards combine the previous over result with the next manager's mention and 92+ trio; completed-round standings are expandable. The pinned battle centre shows the live standings and keeps full round scorecards, analysis and highlights expandable. Native shot controls remain outside the message. Standard HTML fallback preserves scores, player names and timing without pretending to support rich tables. Existing Live/Compact/Minimal delivery-frequency modes remain unchanged; this change adds no separate `/hitstyle` setting.
