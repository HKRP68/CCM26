# CMU Rewind 2026 · One Last Chase

**22–31 December 2026 · India Standard Time (UTC+05:30)**

Send `/rewind` to see your calendar. Register with `/debut` if you are new. Each date opens at 00:00 IST. You can play any unlocked chapter through 23:59 IST on December 31. Finish before January 1 at 00:00 IST, when the event becomes read-only.

Open a day, read the challenge, then choose **Start chapter**, a group invitation or **Play with CMU AI**. Opening a preview costs nothing. Each day has one official attempt across all chats. Reopen its number to recover the last saved turn. You earn that day's memory for finishing, whatever the result.

## The ten matches

| Date | Chapter | How to play | Leaderboard |
|---|---|---|---|
| Dec 22 | The Beginning | Bat for five overs. Save an optional note in private after your innings. | Runs |
| Dec 23 | Six or Nothing | Play a HitFest duel. Both captains face the same prepared deliveries with the same trio. Pick one shot per ball. Six legal balls or two wickets end a turn. | Sixes |
| Dec 24 | The Great Escape | Make 42 from 18 balls with three wickets left. | Balls spared |
| Dec 25 | Secret Santa | A mystery 95+ OVR guest opens for you. Set and defend a five-over total. | Guest's runs |
| Dec 26 | Boxing Day Battle | Alternate two three-over innings each. Combined runs decide the match. A winning lead can end it after three innings. | Aggregate runs |
| Dec 27 | One Last Wicket | Make 20 from two sets of five legal balls. Pick each delivery. One dismissal ends the chase. | Balls spared |
| Dec 28 | Old Rivals | Invite your most frequent 2026 opponent in a shared group for three overs each, or play AI. The bowler locks a hidden plan before the batter chooses. | Runs |
| Dec 29 | The Underdogs | Lead an XI capped at 83 OVR through a five-over match. | Fours |
| Dec 30 | Brothers in Arms | Make 42 from 24 balls. One captain plays the first 12 legal balls and the partner finishes. Both earn the team's result. | Balls spared |
| Dec 31 | One Last Chase | Chase your opening total plus one. The pitch, XI, bowling order and plans come from your saved Day 1 game. Compare cumulative scores every over. | Highest target successfully chased |

The three shared chapters are Days 2, 7 and 9. Start them in a group to play with another person. Joining consumes the guest's attempt too. For Old Rivals the invitation is reserved for the named player. CMU counts completed human matches in 2026, breaking frequency ties by most recent meeting. AI fixtures and cleared games are excluded.

The host can choose AI while waiting for a guest. Once both captains join, play in the original group. If someone goes idle, the waiting captain can request a single AI decision after 90 seconds. Private play uses AI for the other role. No chapter needs a purchased squad. Event cards remain in Rewind.

A fixed-target chase qualifies for the daily board only when successful. Reaching the target on the final ball counts with zero balls spared. Day 1 sets a score and earns a memory without a win. Only Day 1 is required to unlock Day 10.

## Your time capsule

After Day 1, tap **Private time capsule** and send the following in a direct chat with the bot. Replace the sample with your own words.

```text
/rewind note Trust your shot when the last over comes.
```

You can seal one line of up to 180 characters before starting the final. The bot stores the text in a separate database table. Leave out secrets or sensitive details. The bot sends it only to your direct chat before the fifth over, or at the finish if the chase ends early. If delivery fails, reopen `/rewind note` privately. Public records, group cards and graphics never include the message.

## Commands and keepsakes

| Command | What opens |
|---|---|
| `/rewind` | Calendar, earned memories and remaining chapters |
| `/rewind 3` | Day 3 preview, saved turn or result. Use any number from 1 to 10. |
| `/rewind top 3` | Day 3 leaders. Omit the number for today's board. |
| `/rewind prizes` | Overall top-ten pack rewards, standings and payout status |
| `/rewind hall` | The Hall of Memories, including captains who completed just one chapter |
| `/rewind tree` | Community totals. Each completed match adds one light, including shared games. |
| `/rewind lights` | Shareable tree image with the current light count |
| `/rewind wrapped` | Personal PNG with event stats, leading batter, biggest rival and final result. Sent automatically after the final. |
| `/rewind legacy` | Gold Legacy Edition PNG, unlocked at ten memories |
| `/rewind midnight` | On December 31, request a countdown board in this chat. The most recent board updates at one hour, ten minutes, one minute, ten seconds and midnight IST. |

Wrapped uses your Rewind team totals, including the shared partnership. It counts last-ball wins on successful target chases. The rivalry field uses your broader 2026 match history. Both PNGs are commemorative. They confer no roster power, coins, gems or ranking points. The calendar, board, cards and personal results remain available after the event.

## Operator notes

- The bot registers `/rewind` and the time-capsule deep link at startup. The catalogue lists it under **Events** in `/commands`. The existing Telegram slash-menu slots stay unchanged.
- The server clock gates starts, joins and every turn. `CMU_REWIND_ENABLED` defaults to `1`. Set it to `0` and restart to pause the feature and its scheduled edits. To leave the archive available after January 1, keep the flag on.
- Normal `database.init_db()` creates seven additive tables on a future deployment. They are `rewind_2026_games`, `rewind_2026_entries`, `rewind_2026_notes`, `rewind_2026_clocks` `rewind_2026_reminders`, `rewind_2026_prize_settlement` and `rewind_2026_prizes`. No backfill or destructive migration is needed. A unique captain/day reservation and a revision check protect results across workers. An edit failure can be recovered with `/rewind N`.
- Use the existing active, non-career player catalogue. Regular chapters draw two distinct XIs. Day 2 needs three 92+ batters and one 92+ bowler. Day 4 needs a 95+ batting option. Day 8 needs a legal XI within the cap. Insufficient cards prevent admission without committing a score. A shared lobby can retry after the pool is fixed.
- The bot edits only requested countdown messages. The job queue retries missed final edits at one and five minutes past midnight and on startup during January 1. Chat permissions, Telegram rate limits and connection delays can affect update timing. Daily Rewind reminders are separate from these countdown boards.
- For local checks use a disposable SQLite database, project requirements, pytest and `pytest-asyncio<1`. The tests drive the event calendar with injected dates. No bot token or calendar override is needed for the event suites.

```sh
DATABASE_URL=sqlite:///rewind-test.db python3 -m pytest --asyncio-mode=auto -q tests/test_rewind*.py
```

### Daily push reminders

Eligible registered captains receive an automatic Telegram DM in the 09:00 and
20:00 IST slots (21:00 for the evening slot on December 31) if any unlocked
chapter is unfinished. The button opens their calendar. No completion or
subscription is needed to receive the first reminder; captains with all
unlocked chapters finished, muted notifications, blocked DMs, banned or
restricted accounts are skipped. The final quiet period starts at 23:00 IST.
Telegram device settings and whether the user has started a private bot chat
determine whether the push reaches their device.

`CMU_REWIND_REMINDERS_ENABLED=0` pauses reminders independently of gameplay.
The worker uses bounded batches and persistent per-captain slot reservations
to avoid duplicate messages across restarts. Only the current slot is sent
after downtime; explicit Telegram rate limits are retried, ambiguous network
failures wait for the next normal slot. No messages are sent after the event.


### Overall pack prizes

The prize board requires **10/10 completed chapters**. Rank by most wins,
then highest successfully chased Day 10 target (zero if unsuccessful),
then earliest completion of all ten chapters. Telegram ID is the stable
fallback for an exact tie. Banned/reset accounts are ineligible. A winner
banned or reset after the freeze keeps the rank; the pack stays pending until
the ban is lifted or they /debut again, and is never passed on. The Hall
of Memories stays inclusive; the prize board is separate.

- 1–3: one Ultimate Legend Pack each
- 4–8: one Legend Pack each
- 9–10: one Mixed Pack each

At 00:05 IST on 1 January 2027 or the next available worker tick, standings
freeze. Pack rewards appear in the winners’ unopened inventory; /openpack
opens them. The settlement transaction serializes across processes and
keeps a durable paid marker even after opening. Exact active pack names
must resolve uniquely. Mixed Pack is admin-configured, not seeded by the
default catalogue; any absent or ambiguous pack stays pending until the
catalogue is corrected. Other packs are granted normally. No payment,
random substitute, coins or gems. `CMU_REWIND_PRIZES_ENABLED=0` pauses payout.
