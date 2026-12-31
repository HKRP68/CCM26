# World Tour (`/worldtour`)

A solo campaign: a captain takes their own XI through three ladders of historic sides. Also `/wtour` and `/clubtour`.

| Ladder | Sides | Match | Last side |
| --- | --- | --- | --- |
| T20 | 10, from Netherlands 2009 to India 2024 | 20 overs | All-Time T20 XI |
| ODI | 8, from Kenya 2003 to Australia 2007 | 50 overs | All-Time ODI XI |
| Test | 7, from Zimbabwe 1998 to Australia 2001 | five days | All-Time Test XI |

## How it plays

- The XI is the one of `/xi`, with its traits. It is fixed when the match starts. Changing it later changes the next match.
- One card edits itself. Limited overs: choose the bowler and the plan, or how to bat; one tap is **one over**, **five overs**, or **to the next wicket**. A long tap gives the match back early when two wickets fall, when the death overs start, and near the end of a chase.
- Tests: one tap is a spell, or goes on to stumps. You choose both bowlers, declare, enforce the follow-on or shake hands. The card shows win, draw and lose chances.
- **Ask the coach** plays the sensible move for you.
- A tie in T20 or ODI goes to a Super Over.
- One match can be saved in each format, plus the daily chase, so four can be in progress. Nothing expires. Giving up counts as a defeat.

## Stars, cups and defences

Every side has three stars: win, and two goals of its own. Goals count only in a win, and can be taken in different matches. A side opens when the side before it is beaten.

Winning a ladder wins its cup and opens a **title defence**: the same sides, 2 points stronger, five times. All three cups are the **Triple Crown**.

The world table sorts by stars, then titles, then who got there first.

## The daily chase

Five overs, a given side and target, the same for every captain, **one attempt**. No squad is needed. The attempt is used when the chase starts, so leaving can not buy another. The board sorts winners by balls left, then wickets left. The day turns at midnight IST.

## Rewards

All numbers are in `services/world_tour/rewards.py`.

| | T20 | ODI | Test |
| --- | --- | --- | --- |
| First win over a side | 3,000 to 7,500 | 6,000 to 13,000 | 8,000 to 17,000 |
| Each new star | 1,000 | 1,500 | 2,000 |
| Repeat win, or a draw | 1,500 | 2,500 | 3,500 |

- Repeat rewards: three a day in all formats together. A defeat pays nothing.
- Halfway up a ladder: Bronze Pack. A cup: Silver Pack and 20 gems. Every star of a ladder: 50 gems.
- A title defence pays half of a first win, and a Bronze Pack at the end.
- Triple Crown: Star Pack, once.
- Daily chase: 2,000 coins for a win, 500 for playing.

A pack is given only if the shop has **exactly one active pack with that name**. Otherwise it stays owed, the home screen says so, and it comes the next time the captain opens the tour after the pack is back.

## Changing things

- **A side**: `services/world_tour/teams.py`. The numbers in a player line only compare the eleven with each other; `Stage.level` sets how strong the side is.
- **Difficulty**: change `Stage.level`, then `python tools/calibrate_world_tour.py --fmt t20` plays the ladder by the coach and prints the win rates.
- **The daily chases**: `services/world_tour/daily.py`, eleven that repeat. Changing the list changes the chase of old days on the boards too.

## How it is built

| File | What |
| --- | --- |
| `teams.py`, `daily.py` | the sides, the star goals, the chases |
| `game.py` | one match as a JSON dict; no database, no Telegram |
| `rewards.py` | progress and prizes; no database |
| `store.py` | saved matches, settlement, boards |
| `views.py`, `picture.py` | the cards and the drawn scorecard |
| `handlers/world_tour.py` | the command and the buttons |
| `models_world_tour.py` | three tables of its own, made at start |

The cricket is the engine of `/letsplay`, `/odi` and `/test`. World Tour matches never touch the `Match` table, ranked play or career stats. Coins are paid in the transaction that closes the match, and a revision number refuses an old or a double tap. A match can go on in any chat, and only its owner can press the buttons. An account that may only play tournaments can look, and not play.
