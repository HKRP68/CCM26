# Stats HQ

A separate Telegram bot with its own Mini App for tournament tables, scorecards, stats, records and media. `python stats_bot.py` runs both in one process. It reads the main bot's database. The only things it writes there are notes: each post it made, that it is running, and which group commands it answered.

## Set it up

1. In [@BotFather](https://t.me/BotFather), send `/newbot` and copy the new token. Don't reuse the main bot's token: Telegram allows one running copy per token.
2. In Render, choose **New → Blueprint**, pick this repository and set the blueprint file to `render.stats-bot.yaml`. Or create a **Web Service** with build command `pip install -r requirements.txt` and start command `python stats_bot.py`.
3. Set two variables: `STATS_BOT_TOKEN` (the new token) and `DATABASE_URL` (copied from the main bot's service).
4. When the service is live, open the bot and send `/start`. The **Stats HQ** button beside the message box is added by the bot itself.
5. Optional, for links that open the Mini App straight from a group: in BotFather, open your bot's **Bot Settings → Configure Mini App**, turn it on and give it the service's address (`https://….onrender.com/`). Then restart the service. Until then, group links open the bot's private chat, which shows the button.

Deploy the main bot first if its database is behind the code: Stats HQ expects the tables the main bot has already created.

On Render's free plan a service sleeps after 15 minutes without web visits, and a sleeping bot doesn't answer. Use one of these:

- a paid plan;
- an uptime monitor on `https://….onrender.com/livez`;
- `STATS_KEEP_AWAKE=on`: the bot visits its own address every ten minutes. It can't wake itself once it sleeps.

The last two keep the service running all month, about 744 hours. Render's free plan has a monthly allowance shared by all free services in the workspace, so check it first if other free services run there too.

### When it doesn't answer

- Messages sent while it was down, restarting or being deployed are kept by Telegram and answered when it is back. After more than 15 minutes it asks for the question again.
- An answer that takes long shows "typing…", then a short note. After two minutes it says so and stops waiting.
- An error is always answered, and the log says where it happened: `Update failed (… at file.py:123)`.
- "Another copy of this bot is polling" in the log is normal during a deploy. If it goes on for five minutes, the token is running somewhere else and the bot stops.

### Speed

Stats HQ keeps what it has read in memory. Every four seconds, while someone is using it, it asks the database which tables changed, and reads only those again. So a new result shows within a few seconds (occasionally about ten), and screens that didn't change cost nothing. The first visit after a start or a sleep still has to read everything once: allow a few seconds, more on Render's free plan, which has very little processor time. The log says `Main pages ready.`, and then `Player and season figures ready.`, when that is done.

A finished match is opened once. What is kept is its scorecard without the ball-by-ball rows, so `/seasons`, `/statstour` and the records only add figures up.

### Memory

Render's free plan gives a service 512 MB. One that asks for more is stopped and started again, and until it is back every screen of the Mini App says that the figures couldn't be loaded. So Stats HQ reads long scorecards a few at a time, one big page after another, and from about two thirds of the limit it lets go of kept figures and pictures, which are simply read again when someone wants them. The log then says `Memory was … MB of 512`. If your plan has more, the limit is found by itself where the server tells it; otherwise set `STATS_MEMORY_MB`, for example `2048`.

If a picture takes longer than about half a second to draw, the bot sends the text at once and adds the picture to the same message.

6. Optional: set `STATS_MAIN_BOT_USERNAME` (without the @). When someone asks this bot to play a match or run a draft, its answer then has a button to the main bot.

## Posts after each match

About half a minute after a tournament match ends, however its result was recorded, Stats HQ posts in **the tournament's own group**:

- the points table, with a dashed line under the last team that qualifies and the match it counts up to;
- an Orange Cap and a Purple Cap card in one message: the leader, four figures, and the next four;
- in the playoffs, the bracket in place of the table;
- in a CMU Season 7 tournament also season milestones (500 runs, 20 wickets, ...) and, after the final, the champions.

To set it up, **add the Stats HQ bot to that group** and let it send photos. The group is the one where the main bot posts the tournament's news: where its first match was played, or where an admin sent `/tsetchat`. If the tournament has a channel (website, Match days, *Where pictures and news go*), the posts go there: add the Stats HQ bot to that channel as an admin. A tournament without either gets no posts.

`STATS_POST_CHAT` changes the place: `group` (the default), an `@channel` where the bot is an admin, a chat ID, several with commas, or `off`.

- Every active tournament is included. Drafts and cancelled ones never are.
- Several results at once, such as a simulated round, make one table and one caps post.
- Nothing is posted twice, also not after a restart. A refused post is tried again for six hours. The tournament's page on the website lists each post under "Recent channel deliveries", with the reason if one failed.
- A sleeping free service can't post. After it wakes it posts for matches of the last six hours.
- The main bot stops posting the bracket, the season milestones and the champions once Stats HQ has posted for that tournament. If Stats HQ stops (it is noticed within five minutes), is switched off, or its last post failed, the main bot posts them again. Neither bot repeats what the other already posted in the same chat.

## Private messages to team owners

**Before a match (Match Ready).** With match days on, every team that plays gets one message in the morning (08:00 IST, or when the day opens if that is later): its matches, a few words on each opponent, and a checklist. Six hours before the day closes a second one goes only to teams that still have a match to play and still miss something. Nothing is sent between 23:00 and 8:00, except on a day that is over by then.

- The bot ticks the list itself: no injured player in the team, Bat First XI, Bowl First XI, a captain who plays in both, the pitch for a home match, and coaches who are paid. Without a Bowl First XI the Bat First XI plays both ways, so that is no fault.
- The same list is on top of **My club** in the Mini App and under `/ready`.
- On the website, **Match days** has "Match Ready: 11 of 15 teams" with what each team misses and whom to remind. A team's list is only for its owners and the admins.

**After a match** the bot writes to the owner and co-owners of both teams, in private: the result, their place and what they still need, how morale, unity, captain form and fans moved and why, who is hurt, and the next match. When it is settled, it also tells them that they are through or out.

- **Each owner must press Start in Stats HQ once.** Telegram does not let a bot write first. The link `t.me/<your stats bot>?start=teamnews` does it, and the table posted in the group has the same button.
- An owner turns the messages off with `/teamnews off`, with the button under each message, or in the Mini App under **My club**.
- On the website, a tournament's page has "Private messages to team owners": a switch for that tournament, and which owners get the messages, turned them off, or still have to press Start.
- `STATS_OWNER_NEWS=off` turns them off everywhere. They are on by default.
- Several results at once make one message. Between midnight and 7:00 IST they arrive without a sound. Nothing is sent twice, and a message that failed is tried again for six hours.

## Franchise draft graphics

During a franchise draft, Stats HQ posts pictures in the **main channel**:

- each trade before the draft;
- the players every team retained, when Trade & Retain closes, and a card for each team that kept somebody;
- the start, with the first-round order;
- a summary after **every round**: who signed whom, prices, the purse left after each signing and the biggest buy;
- a **squad card** when a team is finished: every player by role, rating, price, who was retained, and what is left;
- the end: every squad with its average rating and spending, and the five biggest buys.

To set it up, make the Stats HQ bot an **admin of the channel** with the right to post. The channel is `@cricmasterultra`. `STATS_DRAFT_CHAT` changes it: an `@channel`, a chat ID, several with commas, or `off`.

- To keep a test draft out, open it on the website: **Draft Settings → Main Channel Graphics → Off**. A draft without a Telegram group is never posted.
- A post waits 40 seconds, so a pick that is undone at once never appears. A round or squad corrected after it was posted is posted again.
- Rounds filled by Auto Draft are left out; the squad cards, up to ten in one message, and the final card follow.
- Nothing is posted twice. A refused post is tried again. News older than three hours, for example after a long sleep, is not posted.
- Deploy the main site or the franchise bot first: they create the table where Stats HQ notes what it posted.

## Commands

| Command | What it does |
|---|---|
| `/hub` | Opens the Mini App |
| `/table` | Points table |
| `/live` · `/fixtures` · `/results` | Matches |
| `/leaders` | Top three in four lists. `/leaders sixes`, `/leaders economy`, `/leaders strike rate` `/leaders partnership` and others give one list |
| `/player Kohli` | A player's figures, or a choice when several match |
| `/team Mumbai` | A team's season |
| `/myclub` | For a team's owner: place, what they need, next match and the dressing room. `/myclub Mumbai` shows another team |
| `/ready` | For a team's owner: the next matches, a few words on each opponent, and what the team still misses |
| `/teamsheet` | For a team's owner: the saved Playing XI and Impact options, a button to change them, and one to take the best team |
| `/ground` | For a team's owner: the three home pitches, how worn they are, buttons to pick one for the next home match and for the groundstaff |
| `/skipper` | For a team's owner: who the captain is, what each kind of captain gives, and buttons to change it. `/skipper Kohli` names one at once |
| `/playerphoto` | For a team's owner, in private: an own picture for a player. Reply to a PNG sent as a File with `/playerphoto Aiden Markram`; an admin approves it. See `docs/player-jerseys.md`. |
| `/coaches` | For a team's owner: purse, coaches and last crowd, and during the coach draft a button to the bot it runs in. In a group: every club |
| `/coachstats` | Every coach's matches, wins and the best of each kind. `/coachstats Fleming` shows one coach |
| `/spirit` | Morale, unity, captain and fans of every team |
| `/teamnews on` · `/teamnews off` | The private messages before and after your matches |
| `/compare Kohli v Rohit` | Two players side by side: two bowlers on bowling, two batters on batting, others on both |
| `/form` | Best players over their last five matches |
| `/poster` | The season on one picture |
| `/phases` | Best in the powerplay, middle and death overs |
| `/scout 88` | Best players rated 88 or lower |
| `/alltime` | Records across every season. `/alltime sixes` gives one list, `/alltime partnership` the highest partnerships |
| `/grounds` | Scoring at each ground. `/grounds Eden` shows one ground and who does well there |
| `/trades` | Trades between teams |
| `/download` | Every player's figures as an Excel file. `/download csv` gives CSV, `/download S5` one season |
| `/media` | Scorecards, player cards, channel posts and news |
| `/tournaments` | Pick the tournament this chat talks about |
| `/rules` | Points, tie-breaks, playoffs and squad rules |
| `/help` | The list above, with examples |

Add a season to look back: `/table S5`, or a tournament number: `/statstour #12`.

### Your captain

The owner or a co-owner names the captain: **My club → Captain → Change captain** in the Mini App, or `/skipper`. An admin still can on the website's Challenge Data page; it is the same captain.

- A batter or keeper as captain helps all batsmen, a bowler all bowlers, an all-rounder everyone in both. The page says how much.
- The bonus counts only when the captain is in the starting eleven. If the captain is injured or not in the saved Playing XI, My club says so.
- A match that has started keeps the captain it started with. A change counts from the next one.
- A new captain costs the team a little unity, once. Not when the old one is injured.

### Coach stats

**Stats → Coaches** in the Mini App (where clubs have coaches), or `/coachstats`. A match counts for a coach who was in the club's staff when it was played.

- Everyone: matches, won, lost, win rate, home and playoff wins, titles, last five, price, fees, and what each win cost.
- By kind: the team's run rate for a Batting Coach, wickets of the fast bowlers or the spinners for a Pace or Spin Coach, catches and run outs a match for a Fielding Coach (needs the ball-by-ball record), wins after a defeat for a Mental Coach.
- One coach's page also has the club's results without that coach, every club, every match, and the same coach in the league's other seasons. "All seasons" adds them up.

### Your home ground

Only in tournaments whose Pitch setting is **Home grounds**. An admin switches it on the tournament's page on the website; every other tournament plays as before. Switch it on only when the main bot, the website and Stats HQ all run a version that has it: an older one would record home matches without their pitch.

- Every team has three home pitches. Their owner picks three different types under **My club** or with `/ground`, until the first home match. An admin can change them later on the website.
- The types are Dusty, Green, Dry, Bouncy, Even, Hard and Flat.
- **Pitch draft** (optional): on the tournament's page an admin starts it after the coach draft and before the first home match. There is a fixed number of each type: seven for 15 teams, so 49 pitches and 4 to spare. Three rounds, each the other way round; who picked first in the coach draft picks last here. It runs in the **Draft-auction bot** (`/pitchdraft` there), like the coach draft. A pick is free, and the admin sets the time for it, from 20 seconds to 24 hours. When the time is up, or a team has no owner, the pick is made for them: what they had before, or the type with the most left. Owners pick with the buttons in the group, in their private chat with that bot, or in the Stats HQ Mini App. The admin can pause, go on, take back the last pick, or end it: then the rest is picked for the teams. No home match can start until the draft is over: a match that is being set up is called off, and can be set up again later. Very late in the draft the last pitch of a type can be kept for a team that has no other choice.
- **A new pitch during the season** (needs Clubs and coaches): 50 lakh for the first, 1 crore for the second, two at most, from the club's purse. It is one of the spare ones, the old one goes back, and it starts fresh. Not while a match is on at the ground, or once both captains have been told about that pitch.
- Every match wears the pitch it is played on: Fresh, Used (25%), Worn (50%), Crumbling (75%). Turning pitches wear faster, 50-over matches wear more. The others recover a little.
- A worn pitch helps spinners and makes runs harder, for both teams. Fully worn costs about 4 to 8 percent of a first innings, most in 50-over matches.
- For each home match the owner picks a pitch. Without a choice it is the freshest. The opponent sees the choice.
- After each match, home or away, the groundstaff do one job: roll (10 off the wear), water (5 off, damp for the next match, which helps fast bowlers) or rest (20 off, closed for the next home match).
- Before the toss both captains are told the pitch and its condition, with a picture. From then on it is locked.
- Playoffs, neutral matches and matches whose pitch an admin fixed on the schedule page are on a fresh pitch and wear nothing.
- Taking a result back takes its wear back. A match whose pitch both captains were already told is still played on exactly that.

### Clubs and coaches

Only in tournaments where an admin turned on **Clubs and coaches** (the tournament's page on the website). It needs Team Management. Deploy the main bot, the website, Stats HQ and the Draft-auction bot first; an older main bot would play matches without the coaches.

- **Purse**: what a team had left in the player auction or franchise draft, plus 10 crore for everyone. Without an auction the admin types it in. Both can be changed.
- **The same purse for the season**: that money is for the coach draft. When the draft is over, every club's purse becomes the same **3 crore**, whatever it had left. The admin changes the amount in the same section (0 = each keeps what the draft left it), also later: then every purse moves by the difference. Taking a pick back before the first match gives the draft money back. A tournament whose draft was over before this existed gets it once, when the bot starts, unless it has begun to play.
  - The amount has to carry the match fees. A club earns about 41 lakh from a home and an away match together (25 lakh of tickets, 3 lakh of TV and 5 lakh of sponsor for each), and an average staff costs about 50 lakh a home match. In a trial of 28 matches almost no club missed a fee with 3 crore; with 2 crore it was one to four in ten, with 50 lakh half to nine in ten.
- **The draft** runs in the **Draft-auction bot** (`franchise_bot.py`): in the tournament's group, in the owners' private chats with it, and with `/coachdraft`. Draft Admins start, pause, time and end it there, or on the website. The Stats HQ Mini App shows every coach, and owners can pick there too. See [the bot's own page](franchise-bot.md#coach-draft-and-pitch-draft). Six rounds. The smallest purse picks first and every round turns round. Head Coaches come first, then one each of Batting, Pace, Spin, Fielding and Mental. A pick takes 90 seconds unless the admin changes it: anything from 20 seconds to 24 hours.
- **A coach let go by mistake**: website, tournament page, Clubs and coaches, *Coaches let go: undo a mistake*. *Give back* restores the contract and the money. A club that signed the coach since loses the coach and gets its price back. It works until one of these clubs has played a match after the goodbye.
- When a club's time is up, the bot picks from the list its owner saved in the Mini App (tap the hearts), or passes. A club that let its time run out gets a fifth of the time the next time, at least 20 seconds. A club without an owner is passed over.
- **Own price**: a club can offer more than a coach's price at once, with `/sign Fleming 5.5` (in crore), the buttons or the Mini App. Higher offers keep others away.
- **Counters**: every coach who is picked, of any kind and with any stars, stays on the table for 20 seconds, or the time the admin set. Any club with the money and a free place for him can offer at least 25 lakh more with `/counter 5`, the buttons or the Mini App, and the clock starts again. The club that picked him can answer. The highest offer gets him and is paid. A club that loses its pick picks again at once. In one draft a club can go after two picks of others; answering for its own pick doesn't count. The admin sets that time, up to 24 hours, and 0 turns counters off.
- The admin can pause, go on, take back the last pick or end it. Afterwards any club can sign a coach who is free.
- **Prices**: a Head Coach costs 1.5, 2.5 or 4 crore by stars and 9, 15 or 21 lakh for each home match. The others cost 50 lakh, 1 or 2 crore and 4, 7 or 10 lakh. The website lists all 81 coaches and can change, add or remove them until they are signed.
- **A bigger stadium**: 5,000 more seats for 40 lakh, up to 60,000, before or after the draft. They stay for the next seasons, and count in the club's value at what they cost.
- **Income**: a ground has 40,000 seats at first. About 25,000 fans come at a ticket price of 100, more after wins and in a home playoff, fewer at a higher price. The owner sets the price. Every match also brings 3 lakh of TV money. A walkover or an abandoned match brings nothing and costs nothing.
- **Shirt sponsor**: each club gets three offers and takes one for the whole season. Safe: 5 lakh a match. Winner: 2 lakh a match and 6 more for a win. Big stage: 3 lakh a match and 1 crore for reaching the playoffs. The sponsors are invented names.
- **Targets**, each paid once: three wins in a row 30 lakh, four home wins 30 lakh, 30,000 fans at home 20 lakh, the playoffs 50 lakh, the title 2 crore.
- **Season report**: one picture of a club's season, in the Mini App at any time and sent to its owners after the final. The group then gets the table of the richest clubs. A club's value is its purse, what its coaches cost, 400 rupees for each fan of an average home crowd, 40 lakh for each win and 5 crore for the title.
- **Not paid**: a coach the purse can't cover gets angry. He helps no more, the team is slightly weaker and morale falls. The owner can pay what is owed at any time. If the next fee can't be paid either, he leaves, morale falls again, and the next match is harder.
- **In a match**: with three stars, a Head Coach or a Batting Coach is worth about 3 wins in 100, a Pace Coach about 2, the others 1 to 2. All six with three stars beat a team without any in about 66 of 100 matches, but cost 14 crore. What they add to batting and bowling counts toward the same limit as morale and the captain, so no team can stack more than that. Fielding points have no such limit, because they do little.
- Taking a result back takes its money back too.
- **The next season**: when League Seasons creates the next tournament, or an admin turns this on in it, each club that is back keeps the coaches and the shirt sponsor it had at the end of last season. The coaches cost nothing to keep and get the same fee for a home match. A fee a club still owes comes along: that coach is angry until he is paid. The list of coaches, the extra money and the seconds for a pick are last season's too.
  - New again: the purse (what the new player auction left, plus the extra), the ticket price, targets, crowds and wins.
  - The draft fills only the free places. Before it starts, an owner can let a coach go to make room, or pay one.
  - An owner can change a sponsor that stayed until the club's first match begins.
  - A club is recognised by its team in the league, by the link an admin set in the player auction (also under a new name), or by its name. A new team starts without coaches, and the coaches of a team that is gone are free.
  - The website can also start a season with nothing from the last one: turn it off, then "Start fresh". Then there are no coaches, sponsors or unpaid fees from last season, the standard list of coaches, 10 crore extra for every club and 90 seconds for a pick.

### Your Playing XI before the match

Owners and co-owners set their team under **My club** or with `/teamsheet`, at any time before the toss.

- Eleven players in batting order, and five Impact Player options. Tap two players and they change places. The rules (keeper, bowling, overseas, ratings) are ticked off as you choose.
- A second eleven for matches where you bowl first, if you want one.
- It stays saved for every match until you change it. Nobody else sees it before the toss, also not in a group.
- After the toss nobody picks. The main bot posts both teams as one picture and the match goes on.
- Until the host presses **Start Match**, each captain can still change their team in the match group: `/change 2 13` brings in number 13 for number 2, and `/change 2 5` swaps two places in the batting order. Under the Playing XI picture is a list of both squads, folded by team, with a number for every fit player: 1 to 11 the eleven, 12 to 16 the Impact options, then the rest of the squad. Anyone on it can come in; the two players simply take each other's place, so an Impact option can be changed too. `/change` alone shows your own list. The list and the picture are made again in the same messages, and the caption says what changed. It is for this match only: the saved team stays.
- The Impact Player can only be one of the five options.
- If someone is injured by then, an Impact option takes the place and a squad player becomes the new option. A team that saved nothing plays its last Playing XI, or its best one.
- One-day tournaments have no Impact options.

The website has the switch, each team's state and a form for every team: the tournament's page, **Teams**, "Playing XIs before the match". It is on by default. Switched off, captains pick in the chat after the toss as before. Friendlies, drafts, bot matches and super overs always use the picker in the chat.

### From the `/cricinfo` website

Open a league in the Mini App to find these on its first page. Each works for all seasons or one:

- **Matches**: every result and fixture, by team
- **Stats explorer**: runs and wickets by team, opponent, ground, pitch, stage or player
- **Record book**: every list with full rankings, from most runs to fastest fifty partnership; tap a record to open its match. It has partnerships (highest, for each wicket, most runs as a pair), single innings and spells, and team records; the best of them are on the league's front page
- **Head to head**: two teams or two players, with their direct duels
- **Grounds**: scoring at each ground and on each pitch, and the best players there
- **Download**: Excel or CSV
- A player's league page has their last matches and figures by opponent, ground, pitch and phase

Draft and cancelled seasons are left out here, also from the files.

### The main bot's tournament commands

These work here with the same words, filters and buttons, for the running tournament or a finished one:

- **Stats**: `/statstour`, `/tournamentstats`, `/fieldingstats`, `/tourevidence`, `/mvp`, `/tpotm`, `/tteam`, `/teamtourstats`
- **Seasons**: `/seasons`, `/svs`, `/frivalry`
- **Duels**: `/tvs`, `/th2h`
- **Challenge Leagues**: `/ctour`, `/cttable`, `/ctfixtures`, `/ctteams`, `/clsd`, `/clsquad`, `/ctinjuries`, `/ctqual`, `/tnrr`, `/tbracket`, and each league's own commands
- **Lets Play**: `/lpt`, `/lptable`, `/lptfixtures`, `/lptteams`, `/lptstats`
- **Test Championship**: `/mtctable`, `/mtcrank`, `/mtcstats`, `/mtchonours`

Commands that play a match, run a draft or change a tournament stay in the main bot. Asking for one here gives a link to it.

### Which bot answers

Tournament stats are this bot's job: `/statstour`, `/tournamentstats`, `/fieldingstats`, `/tourevidence`, `/mvp`, `/tpotm`, `/teamtourstats`, `/tvs`, `/svs`, `/th2h`, `/frivalry`, `/seasons`, `/lptstats`, `/mtcstats`, their aliases, and each league's own stats, player and MVP commands.

| Where someone asks | What happens |
|---|---|
| A group with both bots | Stats HQ answers, the main bot stays quiet |
| A group where Stats HQ is missing or can't see plain commands | The main bot sends a button that opens the answer in Stats HQ |
| The main bot's private chat | The same button |
| Stats HQ is stopped, asleep or doesn't react within three seconds | The main bot answers itself |

**Make Stats HQ an admin of each group** (no special rights needed). Otherwise Telegram's privacy mode hides plain commands from it. Turning privacy off in BotFather (**Bot Settings → Group Privacy**) works too, but then remove the bot from the group and add it again. The main bot notices a change within ten minutes.

Tables, fixtures, squads, injuries and brackets stay in the main bot too, because captains need them to play. In a group with both bots, those names answer here only when addressed: `/cttable@YourStatsBot`. If a group doesn't have the main bot, set `STATS_GROUP_COMMANDS=all` and the plain names work.

Deploy the main bot first: it creates the table the two bots use (`stats_hq_notes`). Until both run this version, the main bot answers as before.

### Pictures

Reports, Statsguru, "What happens when", comparisons and their commands are described in [the statistics platform](stats-platform.md).

The Mini App has **Stats → Match evidence** (or **Advanced Stats** from a league season's Stats page): sixteen match-evidence/investment reports plus catches, drops and costliest chances. Choose a rating limit, forecast model/fixture, or team/players/run threshold on the relevant report. Auction and draft investment uses actual signed contracts; select either acquisition channel from the report or run `/tourevidence #ID investment draft` / `/tourevidence #ID investment auction`. Fixture cards display the underlying gameplay match ID separately from their schedule number when linked. See [the evidence guide](tournament-evidence.md). `/tourevidence #ID category` includes an Open in Stats HQ link to the report.

Answers with figures come with a picture, except `/statstour`, `/seasons` and `/tourevidence`, which are sent as text at once. It uses the tournament's own special graphics if it has them (Spacial, Type 2, Captain Broadcast or CMU Season 7), and otherwise its scorecard theme. "Show as text" under the picture has the full table. If Telegram won't take the picture, the text answer is sent by itself.

## The Mini App

The look follows the CMU Season 7 graphics package: navy ground, faceted ice, cyan strips, leaning plates, and each team's own colour. The question mark, then Display, has a light version. The 15 Season 7 teams show the package's colour and logo when none is set on the website.

- **My club** (only for people who own a team in the tournament): place and what is needed, the next match against that opponent, injuries, morale, unity and captain form, how each match moved them and why, fans and reputation, and the switch for private messages.
  - Panels at the top show only what needs a decision: no Playing XI, a captain who doesn't count, a draft that is coming or on, an unpaid coach, no sponsor. The rest is one line of buttons (Playing XI, Coaches and money, Home ground).
  - After the coach draft, **Coaches and money** no longer lists the market and the last picks. **See free coaches** opens the list; a club that misses a kind sees those coaches at once.
- **Matches**, My club, a team's results and `/fixtures` show every match of the schedule. One that can't be played yet has a lock and the time it opens. `/ctfixtures` and `/clsd` in the main bot do the same.
- **Home**: live scoreboard or latest result, the story so far, table, leaders, fixtures, injuries and news.
- **Table**: standings with form and what each team needs, every dressing room side by side (each team's own page has its details too), position after every round, net run rate, playoffs.
- **Matches**: scorecards, over-by-over charts, partnerships, fall of wickets, scorecard pictures, live scores.
- **Stats**: leaders, every player in a sortable table, compare, filters for all players at once (result, part of innings, pace or spin, pitch, ground, opponent, stage, recent form, all seasons), teams and head to head, tournament and all-time records, grounds and pitches, and a chart of any stat against any other.
- **Leagues** (the opening screen, once a competition is set up on the website under Tournament Panel → League Seasons): open a league, such as IPL, for its stats over every season: totals, champions, all-time leaders, every player's career, teams, captains. The strip at the top switches to one season and keeps the page you are on. "Table, matches and scorecards" goes on to that season's own pages. Hand-recorded seasons show results and awards only. Without a competition the app opens on the running tournament, as before.
- **Media**: posters in the tournament's own graphics to save or share, scorecards, player cards, team of the tournament, channel posts, news, badges.
- **Help** (the question mark): rules, a net run rate calculator, what each stat means, the main bot's commands.

## Good to know

- Tables, stats, scorecards, published news and graphics already sent to a channel can be read by anyone with the address, like `/stats` on the website. Draft, scheduled and cancelled tournaments, unpublished news and unsent posts are never shown. Telegram IDs are not sent to the page.
- Figures update a few seconds after a match ends; live scores every 8 seconds.
- Over-by-over charts, phases and head-to-heads need a match's ball-by-ball record. Older and simulated matches may not have one, and the page says so. A season kept from a deleted tournament has totals only.
- `/livez` says the web page is up. `/healthz` returns 200 only while the bot is also connected to Telegram.
- "Another process is polling this bot's token" in the log means the token is running somewhere else. Stop the other copy.
