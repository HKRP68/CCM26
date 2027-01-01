# World Tour (`/worldtour`)

A solo campaign: a captain takes their own XI through three ladders of historic sides. Also `/wtour` and `/clubtour`.

| Ladder | Sides | Match | Last side |
| --- | --- | --- | --- |
| T20 | 10, from Netherlands 2009 to India 2024 | 20 overs | All-Time T20 XI |
| ODI | 8, from Kenya 2003 to Australia 2007 | 50 overs | All-Time ODI XI |
| Test | 7, from Zimbabwe 1998 to Australia 2001 | five days | All-Time Test XI |

## How it plays

- The XI is the one of `/xi`, with its traits. It is fixed when the match starts. Changing it later changes the next match.
- One card edits itself. Limited overs: choose the bowler and the plan, or how to bat; one tap is **one ball**, **one over**, **five overs**, or **to the next wicket**. A long tap gives the match back early when two wickets fall, when the death overs start, and near the end of a chase.
- Tests: one tap is a spell, or goes on to stumps. You choose both bowlers, declare, enforce the follow-on or shake hands. The card shows win, draw and lose chances.
- The card shows the score and target first, then the batters, their stand, the last over and how far you are with each star. In a chase it shows the needed rate and your chance, before that where the innings is heading. After the match it names the **turning point**.
- **Ask the coach** plays the sensible move for you.
- A tie in T20 or ODI goes to a Super Over.
- One match can be saved in each format, plus one each of the daily chase, a great moment, the weekly boss, a challenge, a CMU champion and a champion XI. Nothing expires. Giving up counts as a defeat.

## Stars, cups and defences

Every side has three stars: win, and two goals of its own. Goals count only in a win, and can be taken in different matches. A side opens when the side before it is beaten.

Winning a ladder wins its cup and opens a **title defence**: the same sides, 2 points stronger, five times. All three cups are the **Triple Crown**.

The world table sorts by stars, then titles, then who got there first.

## The daily chase

Five overs, a given side and target, the same for every captain, **one attempt**. No squad is needed. The attempt is used when the chase starts, so leaving can not buy another. The board sorts winners by balls left, then wickets left. The day turns at midnight IST.

**Streak**: days in a row with a finished chase, won or lost. Day 3 pays 1,000 coins, every 7th day 3,000, every 30th a Silver Pack. A missed day starts it again. The page has a button for an **evening reminder**: one private message between 19:00 and 23:00 IST, only to captains who asked and have not played. `CMU_WORLD_TOUR_REMINDERS_ENABLED=0` stops all of them.

## Great moments (`/worldtour moments`)

Ten finishes of about two minutes, ball by ball. Six are real matches, with the real score and target. The other side is the nearest one of this tour (England 2022 stands in for 2016), and the card says so. Four never happened. Both sides are lent. Play them as often as you like; the first win of each pays 1,000 coins.

## The weekly boss (`/worldtour boss`)

A very strong side for everybody, a new one every Monday (IST), six in turn. Ten overs, your own XI, you bat first. **Three attempts** a week, used when they start; the best one is on the board, sorted by the size of the win. The first win of the week pays 3,000 coins. Conditions are the same for all, and the hidden luck of the day is off.

## Challenge a friend (`/worldtour duel`)

Two captains play the same ten overs against the same side, with their own XIs or with one given XI. In a group the bot posts an invitation; elsewhere there is a link to send. Each has one attempt and a week. The first to finish sees only their own score, and both get a message at the end. If only one of them plays in time, they win. **It pays no coins**, because a second account could farm them.

## CMU Heritage (`/worldtour heritage`)

The champions of our own CMU Cup, seasons 1 to 6, one after the other: 20 overs, your own XI, three stars each. They have the eleven that started the real final and the ratings of that day; these are never moved. Each chapter tells the season, the final, its star and the winning manager.

- The first win over each pays 5,000 coins and each star 1,000. Repeat wins share the three a day of the ladders. All six: Silver Pack and 20 gems, once.
- Heritage stars and wins are counted apart: the world table and the Triple Crown are about the three tours.
- The data is from the owner's archive of the finals. Three things are not in it and were chosen: how each side captains, the one trait of the star of the final, and the two extra star goals. The archive does not have the pitch of home matches either, so it is Even, like all six finals. An Impact Player is told in the story and does not play.
- **A new champion** (Season 7): one more entry at the end of `heritage.CHAPTERS`. It opens for everybody who has beaten the ones before it.

## Champion XIs: become the boss (`/worldtour champions`)

A captain who has won any cup can put their XI on a **throne** (`/worldtour throne`). Others take it on while they are away: ten overs, the challenger brings their own XI and bats first, **one attempt a day against each champion**. A tie, or giving up, counts as a defence. The list sorts by matches unbeaten.

- The side is a copy of the captain's XI with its own ratings. Update copies `/xi` again; the record stays. The captain also picks the home pitch.
- It plays **the way its captain plays**. Every plan a captain taps in a limited-overs match is counted by phase (powerplay, middle, death), and the bowlers they pick themselves (`habits.py`, kept in `progress["habits"]`; older overs fade). The champion side then makes part of its choices that way and the rest as the bot captain. Asking the coach teaches it nothing. The card shows the style, so a challenger can prepare. Ratings are never changed.
- The challenger gets 1,500 coins for the first win of the day. **The owner earns nothing**, because a second account could lose to it all day.
- When the XI is beaten its captain gets a private message, at most one a day, with a button to challenge back if the winner has a throne too.

## Badges, cabinet and the scorecard picture

27 badges, in `badges.py`; they pay nothing. `/worldtour cabinet` draws one picture to share: cups, best performances, badges.

While you play, the card is led by an **approach picture**: score, what is needed, your chance, the batters and bowlers, the last over, your stars and the runs of each over (for a Test: the lead, win/draw/lose, the day). The same figures in words fold under it. Ball by ball there is one picture an over: during the over the card is in words, so each ball is quick. If a picture can't be sent, the card is all words, as before.

Every finished match gets a drawn **scorecard** in the same look: the best three batters and bowlers of each side, the player of the match, the stars and the coins. A cup turns the result and the frame gold. After changing `board.py` or `look.py`, bump `board.VERSION`.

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
- A champion XI: 1,500 coins, for one win a day.
- CMU Heritage: 5,000 coins for each champion, 1,000 for each star, a Silver Pack and 20 gems for all six.

A pack is given only if the shop has **exactly one active pack with that name**. Otherwise it stays owed, the home screen says so, and it comes the next time the captain opens the tour after the pack is back.

## Changing things

- **A side**: `services/world_tour/teams.py`. The numbers in a player line only compare the eleven with each other; `Stage.level` sets how strong the side is.
- **Difficulty**: change `Stage.level`, then `python -m tools.calibrate_world_tour --fmt t20` plays the ladder by the coach and prints the win rates. Measure with the XI regular players have, not with a middling one: an XI of 93 with trait cards and the coach in charge wins about 48% of the T20 ladder, 47% of the ODI ladder and 37% of the Test ladder (74%, 60% and 49% before 1 January 2027). `Stage.difficulty` is how sharp their captain is: the first side of a ladder is normal, the rest are hard. The weekly bosses, the daily chase, the great moments and the CMU champions have levels of their own.
- **Great moments**: `moments.py`. After a change, `python -m tools.calibrate_world_tour --moments --n 90` shows how often each is won; set `grade` to match.
- **Bosses**: `boss.py`; `--boss --own 88` measures them.
- **How closely a champion XI follows its captain**: `habits.TRUST`; `--throne --own 88` plays level sides against five styles. Bowling is kept low on purpose: the same plan every over is easy to read. The coach now wins 40 to 65% of level matches.
- **The daily chases**: `services/world_tour/daily.py`, eleven that repeat. Changing the list changes the chase of old days on the boards too.

## How it is built

| File | What |
| --- | --- |
| `teams.py`, `daily.py`, `moments.py`, `boss.py` | the sides, the star goals, the chases, the finishes, the bosses |
| `game.py` | one match as a JSON dict; no database, no Telegram |
| `rewards.py` | progress and prizes; no database |
| `store.py` | saved matches, settlement, boards |
| `duels.py` | challenges |
| `heritage.py` | the CMU champions |
| `champions.py`, `habits.py` | champion XIs, and how a captain plays |
| `badges.py` | the badges and when they are won |
| `reminders.py` | the evening message |
| `views.py` | the cards |
| `look.py` | what the pictures share |
| `board.py`, `picture.py`, `cabinet.py` | the approach picture, the scorecard, the cabinet |
| `handlers/world_tour.py` | the command and the buttons |
| `models_world_tour.py` | seven tables of its own, made at start |

The cricket is the engine of `/letsplay`, `/odi` and `/test`. World Tour matches never touch the `Match` table, ranked play or career stats. Coins are paid in the transaction that closes the match, and a revision number refuses an old or a double tap. A match can go on in any chat, and only its owner can press the buttons. An account that may only play tournaments can look, and not play.
