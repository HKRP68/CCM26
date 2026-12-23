"""The full command list, grouped for /commands.

/start used to print all of these in one wall of text. New players bounced
off it, so /start now shows a short card and this catalogue lives behind
/commands (a collapsible rich message, one section per category).
"""

EVENT_STATISTICS_HELP = (
    ("/eventstats /eventtournamentstats", "Batting, bowling, fielding and performance leaderboards"),
    ("/eventplayer /eventstatstour PLAYER NAME", "Player statistics and scorecards. Try /eventplayer corbin"),
    ("/eventteamstats", "Official team totals and team player leaderboards"),
    ("/eventrecords", "Tournament records and the players who hold them"),
)


COMMAND_CATEGORIES = (
    ('🚀 Getting started', (
        '/debut /d - Create account & get your starter XI',
        '/claim /c - Claim 1 player + coins (hourly)',
        '/daily /dl - Daily reward (24h)',
        '/gspin /gs - Lucky Card Pick (8h)',
        '/purse /p - Check balance',
        '/botstatus - Bot ping, uptime & status',
        '/myprofile /me - Your profile',
        '/leaderboard /lb /top - Leaderboard',
    )),
    ('👥 Squad & players', (
        '/myroster /mr - View your roster',
        '/playingxi /pxi /xi - Playing XI',
        '/ximage /xiimg - Playing XI as an image',
        '/playerinfo /pi [name] - Player details',
        '/stats /st [name] - Player game stats',
        '/gstats [name] - Global stats — every owner, every match type',
        '/odistats [name] [global] - ODI career — every innings of 21+ overs',
        '/odirecords /odilb - ODI leaderboards — runs, wickets, best figures',
        '/owners [name] - Who owns this player in this group',
        '/searchpl /sp [name] - Search player',
        '/searchovr /so [rating] - Search by OVR',
        '/buypl /buy /b [name] - Buy a player',
        '/swapplayers /swap [n1] [n2] - Swap positions',
        '/setcaptain /cap [name] - Set captain',
        '/teamname /tn [name] - Set team name',
        '/setteamlogo - Set your team crest (DM, needs admin approval)',
        "/setteamcolour [#hex] - Set your team's scorecard colour",
        '/release /rel [name|pos] - Release for coins',
        '/releasemultiple /relm [from] [to] - Range release',
        '/trade /tr @user - Trade players',
    )),
    ('🏏 Play matches', (
        '/matchguide /mguide [topic|pdf] - 📘 The complete guide to every match type & tournament, as a file (or one topic in chat)',
        '/catch [bet] [height] - Risk purse coins in the catching game',
        '/cm @user - Two-wicket challenge mode',
        '/cdraft - Challenge Draft: someone joins, then you both build an XI pick by pick from the full player pool (11 slots, two same-role cards a slot — you take one, your opponent gets the other), and play it out',
        '/letsplay /lp [overs] @user - Reply or tag to play with your own roster (20 overs, or 1-50: /lp 5 @user)',
        '/lpmulti /lpm AI | @user [overs] - Lets Play Multi: your roster vs a league team (League → Team), captained by the AI or the invited player (unranked)',
        '/challengeIPL /cipl [overs] - Reply to a user to start an IPL challenge (20 overs, or 1-50: /cipl 6)',
        '/cmulti [overs|100B] - Multi League: each side picks a league, then a team (/cmulti 100B = The Hundred; /cipl multi also works)',
        '/challengeBBL /cbbl - Reply to a user to start a BBL challenge',
        '/challengeINT /cint - Reply to a user to start an international challenge',
        '/ispl [@user] - ISPL street cricket T10 with your own roster',
        '/cispl [@user] - ISPL street cricket T10 with league teams',
        '/3tc - 3-Team Cricket: three captains in one match',
        '/3tcclassic - 3TC Classic: three captains, eight players each',
        '/superover /pso @user - Unranked Super Over against a friend',
        '/pbo /bowlout - Player bowl-out',
        '/sim [format] - Simulate a full match instantly: T10, ISPL, T20, ODI or Test',
        '/playmatch /pm @user - Play a match',
        '/wpm [overs] [@user] - Match lobby up to 20 overs; tag/reply to invite a player (Mini App)',
        '/vsbot [overs] - Play a bot opponent in chat',
        '/wpmbot [overs] - Play a bot opponent in the Mini App (up to 20 overs)',
        '/lpbot /lpb - Practice Lets Play vs the bot, your roster, 20 overs (unranked)',
        '/ciplbot /ciplb [league] - Practice a league match vs the bot (unranked)',
        '/isplbot /isplb - Practice ISPL street cricket vs the bot (unranked)',
        '/botvsbot /botmatch - Watch two bot teams play',
        '/rcpl [league] /al - Host or join a franchise auction in a group, or play a solo career in DM (solo entry 100 💎)',
        '/endmatch /em - End match (fine applies)',
        '/clearmatches - Group/bot admins: preview and confirm clearing matches here (−5 Elo)',
        '/controlhistory - Your pause/clear records (5 shared uses per rolling 24 hours)',
        '/undoclear <action ID> - Group/bot admins: undo a clear within 10 minutes',
        '/removematch @user - Admin: remove a player stuck in a match',
        '/resume /r - If buttons disappear mid-match',
        '/rcl - Resume a stuck Challenge League (/cipl) or Live Event match',
        '/handover /transfermatch @manager - Offer live tournament control to your team’s owner/co-owner; receiver accepts within 60 seconds',
    )),
    ('🎮 Mini & sim games', (
        '/hitfest /batbattle - HitFest: live batting battle (group)',
        '/hitsix - HitSix: your daily batting career (group)',
        '/hitleague - HitSix tournament (group)',
        '/ipl160 /16o - 16-0 IPL season simulator (Mini App)',
        '/unscramble - Unscramble Player lobby: /ju join, /su start, /eu leave, /cu cancel',
        '/wordchase /wc - Word Chase (group); the host ends it with /endchase',
    )),
    ('Events', (
        '/rewind [day] - CMU Rewind 2026 · 22–31 December IST, ten matches and your Wrapped card',
        '/competitions /worldrank /collection - Competition Universe, verified PvP and honours',
        '/ctanalytics /eventanalytics - Official tournament analytics by instance',
        '/event /events /liveevents /hotevents - Browse and join official Live Events',
        '/myevents - Open joined events and legacy campaigns',
        '/eventlobby [code] - Open a group lobby or use an invitation',
        '/eventplay [event-match ID] - Open or resume an official CIPL match',
        '/eventjoin [code] /eventroom - Enter an invitation or view your lobby',
        '/myevent /eventhelp - Your Live Events and navigation help',
        '/eventfixtures /eventtable - Schedule, scorecards and standings',
        *(f"{commands} - {description}" for commands, description in EVENT_STATISTICS_HELP),
        '/eventobjectives /eventclaim /eventpass - Stars and rewards',
        '/eventshop - Spend event stars',
        '/eventdressing - Dressing Room and recent form',
        '/eventnews /eventhistory /manager - Available tournament sections',
        '/moments - Open Cricket Moments',
        '/bossbattles - Open Boss Battles',
    )),
    ('🏆 Ranked & records', (
        '/pitchstats /ps [pitch] - What each pitch actually does in Lets Play & League matches: runs/over, wickets/over, bat-first vs chasing win %, and which approaches earn',
        '/rank [@user] - Your ranked rating, division and ladder position 📈',
        "/ranked - This season's ranked ladder (paid by division at month end)",
        '/rivalry [@user] - Your rivalries, or the series with one player ⚔️',
        '/halloffame /hof - All-time records: top scores, best figures, streaks 🏛️',
    )),
    ('🗓 Tournaments & draft', (
        '/tourhelp /thelp - Every tournament command on one card 📖',
        '/cmtours /mytours - Create a tour with a friend, or view your tours',
        '/cltour @user - Challenge League Tour: best-of series vs a friend',
        '/lptour @user - Play your Lets Play Tournament fixture (official result)',
        '/lpt - Lets Play Tournament hub: table, fixtures, teams',
        '/lptable /lptfixtures /lptteams /lptstats - Tournament table, schedule, field, leaders',
        "/pick <player> - Tournament Draft: make your pick when you're on the clock",
        '/dboard /dsquad /dqueue - Draft board, your squad, your auto-pick wishlist',
        '/dtrade /dtrades - Trade players with another franchise once the draft is done',
        '/ctour - Challenge League Tournament hub: table, fixtures, teams',
        '/cttable /ctfixtures /ctteams - Tournament table, schedule (done matches struck through), field',
        '/ctinjuries - Who is ruled out injured, and for how many more matches 🚑',
        "/clsd <team> - One team's schedule: standing, form, next matches, results",
        "/teamowner [team] - Who owns and co-owns each tournament team (names shown, nobody tagged)",
        "/tagteam [#ID] <team> - Call a tournament team's managers to play in the group",
        "/teamtourstats [team] - Your team's tournament by the numbers: standing, what you score and concede, best and worst totals, and your top run-scorers and wicket-takers",
        '/mvp - Tournament Most Valuable Player: batting + bowling + wins + POTM awards in one impact-point total',
        '/tvs [#ID] Batter | Bowler - Recorded batter/bowler encounters in a tournament',
        '/svs [#ID] Batter | Bowler - Recorded encounters across the current and linked seasons',
        '/frivalry /frh2h [#ID] Team A | Team B - Franchise wins, ties, Super Overs and recent meetings across linked seasons',
        "/statstour <player> [| filters] - Tournament player stats by result, pitch and phase",
        "/seasons [competition] [| player] [| filters] - Champions, all-time leaders, and player splits by season",
        "/remindmatch [team] [vs team] - Admin: nudge two teams to play what they still owe — posts here and DMs both sides' owners and co-owners",
    )),
    ('🔨 Franchise Auction', (
        '/bid [amount] - Bid for the player on the block (bare /bid = the next minimum)',
        '/aboard - The live auction board',
        "/apurse [franchise] - Every purse, or one franchise's squad",
        '/artm yes|no - Answer a Right To Match on your former player',
        '/ainfo - Rules, sets, next player, squads, purses, sold & unsold — as buttons',
        '/arules - Purse, squad caps, base prices, bid steps, the clock — before you bid',
        '/asets /anextset /anextplayer - The sets, the next set, who is up next',
        '/asquad [team] /asoldlist /aunsoldlist - Squads, sold and unsold players',
        '/astats [player][, season] - Historical CMU stats (no name = the player on the block); admin must enable Intelligence',
        '/aform [player] - The player\'s most recent CMU performances',
        '/acompare player1, player2 - Side-by-side CMU career comparison',
        '/ahistory [player] - Previous auction prices and franchises',
        '/ascout [player] - Scouting read: fair value, form, consistency, risk, hidden gem',
        '/avaluation [player] - Estimated fair value and past sale prices',
        '/aalternatives [player] - Similar players (available first)',
        '/myauction - Your private franchise dashboard: purse, max legal bid, squad shape, needs (admin must enable Intelligence)',
        '/aneed - What your franchise still has to buy to meet every rule',
        '/abestxi - Your best XI by OVR from the current squad',
        '/atarget - Your private target list (add/remove/note/max/clear); planning notes only, never bids or auto-picks',
        '/aanalytics - Spend leaderboard, priciest buys and price by role (admin must enable Intelligence)',
        '/arecords - Most-contested lots and best-value buys from this auction',
        '/apredict - Guess the on-block lot\'s price (spectator game — never affects the auction; admin must enable Spectator)',
        '/apredictors - Spectator prediction leaderboard (closest guesses win; aliases /aguessboard)',
        '/agrades - Post-auction analytical A–F grade per franchise (admin must enable Post-auction; after the auction finishes)',
        '/arecap - Post-auction recap: total spend, headline buys and each squad',
        '/aretlock /apicks - Who kept whom, and the expansion picks',
        '/aretained - Every team\'s retained players, tap a team to expand',
        "/arelease [player] - Owners: release one of your kept players back into the auction (his price returns to your purse) while the retention / release window is open; bare lists them as buttons",
        '/aleaderboard /amybids - Who has spent most; your own bid history',
        '.bid .purse .squad .board .lb - Dot shortcuts in the auction group',
    )),
    ('⚡ Traits', (
        '/traits /tt - Your traits & inventory',
        '/traitlist /tlist - Every trait, effect and price',
        "/traitboost - What your equipped traits add to your XI's Team Overall ⚡",
        '/traitshop /tshop - Daily trait shop',
        '/traitapply /tapply - Apply trait to player',
        '/traitupgrade /tup - Level up a trait',
        '/traitreplace /trep - Replace a trait',
        '/removetrait /rtrait - Remove a trait (back to inventory)',
        '/selltrait /tsell - Sell an inventory trait for gems',
        '/tradetrait /ttrade @user - Swap a trait, same level both ways',
    )),
)


LEAGUE_CATEGORY = '🏟 League matches'


def categories_with_leagues(leagues):
    """COMMAND_CATEGORIES plus the live leagues, right after Play matches.

    ``leagues`` is ``services.league_commands.live_league_commands()``. They
    come from Challenge Data, so they cannot be written into the list above.
    """
    if not leagues:
        return COMMAND_CATEGORIES
    lines = tuple(f"/{command} [overs] - {name}: reply to or tag a user to play"
                  for command, name in leagues)
    at = next(i for i, (title, _l) in enumerate(COMMAND_CATEGORIES)
              if title == '🏏 Play matches') + 1
    return (COMMAND_CATEGORIES[:at] + ((LEAGUE_CATEGORY, lines),)
            + COMMAND_CATEGORIES[at:])
