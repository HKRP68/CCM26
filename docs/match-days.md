# Match days

Website: open a tournament, then **Match days**. Everything below is done there.

| Setting | Meaning | Default |
|---|---|---|
| Day 1 opens | Start date and daily opening time (IST). A day lasts until the next one opens | you choose |
| Rounds a day | 2 rounds = 2 matches for every team, against two different teams | 2 |
| Extra days for a missed match | How long a missed match can still be played | 1 |
| Rest day after how many days | A catch-up day without new matches | 0 (none) |
| Playoff matches a day | Playoffs get their own days once the bracket exists | 1 |
| Longest injury (matches) | A serious injury lasts 4 matches when this is 4 | 4 |
| Open the next day early | As soon as all matches so far are played, or only at its time | yes |
| Daily pictures | Morning card, results card | on |

Rounds keep their order and still decide the table. Eight teams in a single
round-robin need 4 days, ten teams need 5. With an odd number of teams one team
rests in each round.

**The next day opens early** when every match up to the open day is played: within
two minutes the results card is posted and the next day opens. No deadline moves.
Example: Day 1 ends on 2 Jan at 00:00 and Day 2 on 3 Jan at 00:00. All of Day 1 is
played by 1 Jan, 20:00, so Day 2 can be played from then until 3 Jan, 00:00. One
unplayed match, a carried-over one too, holds the next day back until its normal
time. A rest day is kept, and a playoff waits until both teams are known. In strict
mode the day that opened early has its own duty, with its own unchanged deadline.
Switch it off with *Open the next day early: No*.

**Buttons:** move all days, open the next day now, move one match to another
day, see or send a picture, balance home matches, turn match days off.

**In the group:** the morning card, one reminder four hours before a day ends
(it names every team that still has a match, the second one included, and is
also sent privately), and the results card. A match whose extra day has passed
goes to the admins with buttons. The bot never simulates a match by itself.

**Look of the pictures:** a tournament whose graphics are set to *CMU Season 7*
gets the day's fixtures and results in that design (`services/s7/day.py`), with
the franchise logos and colours. Every other tournament gets the plain dark card.

In the morning picture a house marks the home team and a plane the away team
(🏠 and ✈️ where the day is sent as text). A match without a home team has none.

**Matches of later days** are listed everywhere with a lock and the time they
open. They can be seen, not played.

**A channel for the pictures** (website, Match days, "Where pictures and news go"):
add the main bot to the channel as an admin who may post, type `@channelname` and
press *Use this channel*. A private channel is named with the link of any post in
it. The bot saves it only after it has really posted there. Daily pictures,
reminders, warm-ups, recaps, the bracket and the posts of Stats HQ then go to the
channel. The group stays the place for matches and commands. `/tsetchat @channel`
does the same.

**Warm-up matches** (website, Match days, "Warm-up matches"; match days can be
off): *Draw* gives every team one friendly; with an odd number of teams one team
plays twice, once at home and once away. *Send to group and owners* posts the
picture and writes to every owner. To play one, an owner replies to the other
owner in the group with the tournament's command and the word `warmup`, just as a
tournament match is started. `/warmup` lists them, with buttons that do the same.
It is a match with the saved Playing XI, captain, coaches and home pitch, but it
adds no points, stats, coins, fines, injuries, club money or pitch wear. A match
that ends without a result can be played again, and *Play again* takes a result
back. Stats HQ lists them until the first real match starts.

**Strict daily mode:** the day is the match day, and a team owes each match on
its last day, not only one match a day. After the last day this goes on for the
extra days. A match moved to a later day is no longer owed today. When you open
the next day early, teams keep the time they were promised for the day before.

**A match moved to a rest day** makes it a playing day, and the group is told.

**Going back to an older version of the bot:** turn match days off first. An
older version does not know the opening times and lets teams play a later day's
matches early. For the same reason, update the bot before turning match days on.

**Pausing** a tournament does not stop its calendar. Use *Move all days*.

## Top 8 Double Chance Playoffs

Tournament → *Stages & playoffs* → Knockout type → **Top 8 Double Chance**. It can be
changed until the bracket exists. The nine matches make themselves after the last
league match, and every result fills the next one.

| Match | Teams | Winner | Loser |
|---|---|---|---|
| Qualifier 1 | 1st v 4th | Semifinal 1 | Knockout 1 |
| Qualifier 2 | 2nd v 3rd | Semifinal 2 | Knockout 2 |
| Eliminator 1 | 5th v 8th | Knockout 1 | out |
| Eliminator 2 | 6th v 7th | Knockout 2 | out |
| Knockout 1 | loser Q1 v winner E1 | Semifinal 2 | out |
| Knockout 2 | loser Q2 v winner E2 | Semifinal 1 | out |
| Semifinals, Final | | | |

The team that finished higher in the league is at home, on its own pitch and in its
own stadium. The final is neutral: it takes its pitch and stadium from *Playoff
venues*. With 15 teams playing each other twice: 210 league matches (28 a team, 14 at
home) and 9 playoffs. With one playoff match a day they take 9 days, with two a day 5.

*Download all info* in the tournament's menu gives one JSON file with every team,
player, coach, stadium, pitch and match (`services/tournament_info.py`).

Code of the playoffs: `services/double_chance.py`.

Code: `services/match_days.py`, `services/match_day_card.py`, `services/warmups.py`, `handlers/warmups.py`.
