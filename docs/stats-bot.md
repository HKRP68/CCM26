# Stats HQ

A separate Telegram bot with its own Mini App for tournament tables, scorecards, stats, records and media. `python stats_bot.py` runs both in one process. It reads the main bot's database and never writes to it.

## Set it up

1. In [@BotFather](https://t.me/BotFather), send `/newbot` and copy the new token. Don't reuse the main bot's token: Telegram allows one running copy per token.
2. In Render, choose **New → Blueprint**, pick this repository and set the blueprint file to `render.stats-bot.yaml`. Or create a **Web Service** with build command `pip install -r requirements.txt` and start command `python stats_bot.py`.
3. Set two variables: `STATS_BOT_TOKEN` (the new token) and `DATABASE_URL` (copied from the main bot's service).
4. When the service is live, open the bot and send `/start`. The **Stats HQ** button beside the message box is added by the bot itself.
5. Optional, for links that open the Mini App straight from a group: in BotFather, open your bot's **Bot Settings → Configure Mini App**, turn it on and give it the service's address (`https://….onrender.com/`). Then restart the service. Until then, group links open the bot's private chat, which shows the button.

Deploy the main bot first if its database is behind the code: Stats HQ expects the tables the main bot has already created.

On Render's free plan a service sleeps after 15 minutes without web visits, and a sleeping bot doesn't answer. Keep it awake with an uptime monitor on `https://….onrender.com/livez`, or use a paid plan.

## Commands

| Command | What it does |
|---|---|
| `/hub` | Opens the Mini App |
| `/table` | Points table |
| `/live` · `/fixtures` · `/results` | Matches |
| `/leaders` | Top three in four lists. `/leaders sixes`, `/leaders economy`, `/leaders strike rate` and others give one list |
| `/player Kohli` | A player's figures, or a choice when several match |
| `/team Mumbai` | A team's season |
| `/compare Kohli v Rohit` | Two players side by side |
| `/media` | Scorecards, player cards, channel posts and news |
| `/tournaments` | Pick the tournament this chat talks about |
| `/rules` | Points, tie-breaks, playoffs and squad rules |
| `/help` | The list above, with examples |

Add a season to look back: `/table S5`. In groups, `/start` and `/help` answer only when addressed (`/help@YourStatsBot`), so the bot can share a group with the main one. No other command name is used by the main bot or the auction bot.

## The Mini App

- **Home**: live scoreboard or latest result, the story so far, table, leaders, fixtures, injuries and news.
- **Table**: standings with form and what each team needs, position after every round, net run rate, playoffs.
- **Matches**: scorecards, over-by-over charts, partnerships, fall of wickets, scorecard pictures, live scores.
- **Stats**: leaders, every player in a sortable table, compare, teams and head to head, tournament and all-time records, grounds and pitches, and a chart of any stat against any other.
- **Media**: scorecards, player cards, team of the tournament, channel posts, news, badges.
- **Help** (the question mark): rules, a net run rate calculator, what each stat means, the main bot's commands.

## Good to know

- Tables, stats, scorecards, published news and graphics already sent to a channel can be read by anyone with the address, like `/stats` on the website. Draft, scheduled and cancelled tournaments, unpublished news and unsent posts are never shown. Telegram IDs are not sent to the page.
- Figures update a few seconds after a match ends; live scores every 8 seconds.
- Over-by-over charts, phases and head-to-heads need a match's ball-by-ball record. Older and simulated matches may not have one, and the page says so.
- `/livez` says the web page is up. `/healthz` returns 200 only while the bot is also connected to Telegram.
- "Another process is polling this bot's token" in the log means the token is running somewhere else. Stop the other copy.
