"""Complete auction-only Telegram registration, shared by the dedicated runtime.

The live buttons remain shared; personal command cards retain owner checks.
No collecting-game handlers or website application are imported here.
"""

from importlib import import_module

# The retired bot recognises these old shortcuts without loading auction
# handlers. The dedicated bot's live mapping is verified against this list.
DOT_ALIASES = frozenset({
    'bid','bd','b','purse','bal','balance','apurse','squad','asquad','mysquad',
    'board','status','aboard','rtm','artm','info','menu','ainfo','rules','arules',
    'lb','leaderboard','mybids','bids','sold','unsold','next','trade','trades',
    'tradeblock','tradehelp',
})

# Command groups registered by the dedicated workspace, import and guide handlers.
NATIVE_COMMANDS = (
    (('auction', 'start', 'menu'), 'Open the auction workspace and your current roles.'),
    (('auctions',), 'Choose an existing auction from the shared database.'),
    (('newauction',), 'Create an auction with guided setup.'),
    (('addauteam',), 'Preview and add teams in setup. /addauteam Team One - @owner, @co_owner | Team Two - 123456789. You can also paste one team per line.'),
    (('bind',), 'Bind an auction to its Telegram group.'),
    (('settings',), 'Manage every auction rule in the private controls.'),
    (('roles',), 'Show your current global and franchise roles.'),
    (('id',), 'Show Telegram user and group IDs. Reply to identify another user.'),
    (('help',), 'Read the retention, picks, bidding and publishing walkthrough.'),
    (('sampleplayers',), 'Download the example player CSV.'),
    (('importplayers',), 'Import player CSV in the bound auction group.'),
    (('cancel',), 'Cancel an unfinished guided input.'),
    (('coachdraft',), 'The coach draft of your tournament: whose turn it is, and the buttons to pick. Draft Admins start, pause and time it here.'),
    (('pitchdraft',), 'The pitch draft of your tournament: whose turn it is, and the buttons to pick. Draft Admins start, pause and time it here.'),
    (('sign',), 'In the coach draft: pick a coach at your own price, in crore. /sign Fleming 5.5'),
    (('counter',), 'In the coach draft: offer more for the coach another club picked, in crore. /counter 5'),
    (('sold',), 'In the coach draft, for Draft Admins: sell the coach on the table to the highest offer now, without waiting for the time to counter.'),
    (('aicoach',), 'For Draft Admins: the AI finishes the coach draft. Every club gets the kinds of coach it misses, by its squad and its purse. It asks before it starts.'),
    (('commands', 'cmds'), 'Search commands and aliases with /commands retention or /commands trade.'),
)

# module, command aliases, callable name. Kept explicit so the supported bot
# surface can be reviewed without importing the main cricket application.
COMMANDS = (
    ('draft', ('dcall', 'dcallteams'), 'dcall_handler'),
    ('draft', ('dpreview','dsearch','dhistory','dclock','dcorrect','dpoolremove','dretention','dretain','dunretain','dimportteams','dapick','daskip','draftpause','dremoveteam','dautofill','autodraft','dforcestart','dforce'), 'command_handler'),
    ('draft', ('draftroom', 'droom'), 'command_handler'),
    ('draft', ('draft', 'dboard', 'dnew', 'dsetup', 'dprices', 'dcustom',
               'dorder', 'drounds', 'daddrounds', 'dstart', 'dpause', 'dresume', 'dfinish',
               'dundo', 'dpick', 'dpool', 'dsquad', 'drules', 'dhelp',
               'dteam', 'dskip', 'ddone', 'dskips', 'dtimer'), 'command_handler'),
    ('draft', ('dadmin','dadminadd','dadminremove','dadmins','draftcommands','dcommands','dcmds',
               'dbind','dpublish','dpurse','downer','dco','dpooladd','drolemin','drolemax','dratingrule','dcancel'), 'command_handler'),
    ('auction', ('bid', 'bd'), 'bid_handler'),
    ('auction', ('artm', 'rtm'), 'artm_handler'),
    ('auction', ('aboard', 'auctionboard'), 'aboard_handler'),
    ('auction', ('apurse', 'apurses'), 'apurse_handler'),
    ('auction', ('ainfo', 'amenu'), 'ainfo_handler'),
    ('auction', ('arules', 'asettings'), 'arules_handler'),
    ('auction', ('asets',), 'asets_handler'),
    ('auction', ('anextset',), 'anextset_handler'),
    ('auction', ('anextplayer', 'anextplayers'), 'anextplayer_handler'),
    ('auction', ('asquad', 'amysquad'), 'asquad_handler'),
    ('auction', ('ateamsummary', 'asummary'), 'ateamsummary_handler'),
    ('auction', ('asearch',), 'asearch_handler'),
    ('auction', ('astats', 'aplayerstats'), 'astats_handler'),
    ('auction', ('aform',), 'aform_handler'),
    ('auction', ('acompare',), 'acompare_handler'),
    ('auction', ('ahistory', 'aplayerhistory'), 'ahistory_handler'),
    ('auction', ('ascout', 'ascouting'), 'ascout_handler'),
    ('auction', ('avaluation', 'avalue'), 'avaluation_handler'),
    ('auction', ('aalternatives', 'aalts'), 'aalternatives_handler'),
    ('auction', ('myauction', 'amyauction'), 'myauction_handler'),
    ('auction', ('aneed', 'aneeds'), 'aneed_handler'),
    ('auction', ('abestxi', 'abestXI'), 'abestxi_handler'),
    ('auction', ('atarget', 'atargets'), 'atarget_handler'),
    ('auction', ('aanalytics', 'aanalysis'), 'aanalytics_handler'),
    ('auction', ('arecords',), 'arecords_handler'),
    ('auction', ('apredict',), 'apredict_handler'),
    ('auction', ('apredictors', 'aguessboard'), 'apredictors_handler'),
    ('auction', ('agrades', 'agrade'), 'agrades_handler'),
    ('auction', ('arecap',), 'arecap_handler'),
    ('auction', ('asoldlist',), 'asoldlist_handler'),
    ('auction', ('aunsoldlist',), 'aunsoldlist_handler'),
    ('auction', ('aleaderboard', 'alb'), 'aleaderboard_handler'),
    ('auction', ('amybids', 'amybidhistory'), 'amybids_handler'),
    ('auction', ('adminhelp', 'ahelp'), 'aadmin_handler'),
    ('auction', ('anew',), 'anew_handler'),
    ('auction', ('abind',), 'abind_handler'),
    ('auction', ('astart',), 'astart_handler'),
    ('auction', ('apause',), 'apause_handler'),
    ('auction', ('aresume', 'aunpause'), 'astart_handler'),
    ('auction', ('anext',), 'anext_handler'),
    ('auction', ('aextend',), 'aextend_handler'),
    ('auction', ('asold',), 'asold_handler'),
    ('auction', ('aunsold',), 'aunsold_handler'),
    ('auction', ('aundobid',), 'aundobid_handler'),
    ('auction', ('awithdraw',), 'awithdraw_handler'),
    ('auction', ('areinstate', 'aunwithdraw'), 'areinstate_handler'),
    ('auction', ('aforce', 'aforcenext'), 'aforce_handler'),
    ('auction', ('arecall', 'aresell'), 'arecall_handler'),
    ('auction', ('aincrement', 'aincrements'), 'aincrement_handler'),
    ('auction', ('atimer',), 'atimer_handler'),
    ('auction', ('acountdown',), 'acountdown_handler'),
    ('auction', ('arestart',), 'arestart_handler'),
    ('auction', ('abidgap',), 'abidgap_handler'),
    ('auction', ('asnipe',), 'asnipe_handler'),
    ('auction', ('afocus', 'afocusmode'), 'afocus_handler'),
    ('auction', ('adirect', 'adirectbids'), 'adirect_handler'),
    ('auction', ('agrant',), 'agrant_handler'),
    ('auction', ('afine',), 'afine_handler'),
    ('auction', ('aco',), 'aco_handler'),
    ('auction', ('apublish',), 'apublish_handler'),
    ('auction', ('aunpublish', 'areopen'), 'aunpublish_handler'),
    ('auction', ('aaddplayer', 'asignplayer'), 'aaddplayer_handler'),
    ('auction', ('aremoveplayer', 'aremplayer'), 'aremoveplayer_handler'),
    ('auction', ('acancel',), 'acancel_handler'),
    ('auction', ('aretain',), 'aretain_handler'),
    ('auction', ('aretainforce',), 'aretainforce_handler'),
    ('auction', ('retain',), 'retain_handler'),
    ('auction', ('retainlock',), 'retainlock_handler'),
    ('auction', ('aready',), 'aready_handler'),
    ('auction', ('apickclock',), 'apickclock_handler'),
    ('auction', ('ashortlist',), 'ashortlist_handler'),
    ('auction', ('aeligible',), 'aeligible_handler'),
    ('auction', ('aretranges', 'apickranges'), 'aranges_handler'),
    ('auction', ('apickorder',), 'apickorder_handler'),
    ('auction', ('aretlimits',), 'aretlimits_handler'),
    ('auction', ('aretmode',), 'aretmode_handler'),
    ('auction', ('aretslot', 'aretslots'), 'aretslot_handler'),
    ('auction', ('aretrule', 'aretrules'), 'aretrule_handler'),
    ('auction', ('aretdemand',), 'aretdemand_handler'),
    ('auction', ('aprevious', 'alastseason'), 'aprevious_handler'),
    ('auction', ('aprevteam',), 'aprevteam_handler'),
    ('auction', ('asetsexport',), 'asetsexport_handler'),
    ('auction', ('asetsimport',), 'asetsimport_handler'),
    ('auction', ('aoffers',), 'aoffers_handler'),
    ('auction', ('aretcancel',), 'aretcancel_handler'),
    ('auction', ('aunretain', 'arelease'), 'aunretain_handler'),
    ('auction', ('aretlock', 'aretention'), 'aretlock_handler'),
    ('auction', ('aretained', 'allretained'), 'aretained_handler'),
    ('auction', ('aratingrule', 'aratingrules'), 'aratingrule_handler'),
    ('auction', ('artmset', 'artmrules'), 'artmset_handler'),
    ('auction', ('artmcards',), 'artmcards_handler'),
    ('auction', ('artmforce',), 'artmforce_handler'),
    ('auction', ('artmundo',), 'artmundo_handler'),
    ('auction', ('aaccel', 'arelistall'), 'aaccel_handler'),
    ('auction', ('afinish', 'aend', 'askip'), 'afinish_handler'),
    ('auction', ('aclone', 'anextseason'), 'aclone_handler'),
    ('auction', ('apick',), 'apick_handler'),
    ('auction', ('apicks', 'apickboard'), 'apicks_handler'),
    ('auction', ('apickset', 'apickrules'), 'apickset_handler'),
    ('auction', ('apickskip', 'apickpass'), 'apickskip_handler'),
    ('auction', ('apickundo',), 'apickundo_handler'),
    ('auction', ('apool',), 'apool_handler'),
    ('auction', ('aaddpl',), 'aaddpl_handler'),
    ('auction', ('aautosets', 'aautoset'), 'aautosets_handler'),
    ('auction', ('asetorder',), 'asetorder_handler'),
    ('auction', ('aaccelmode',), 'aaccelmode_handler'),
    ('auction', ('acall', 'acallteams'), 'acall_handler'),
    ('auction', ('aremoveteam',), 'aremoveteam_handler'),
    ('auction', ('aadminadd',), 'aadminadd_handler'),
    ('auction', ('aadminremove',), 'aadminremove_handler'),
    ('auction', ('aadmins',), 'aadmins_handler'),
    ('trade', ('atrade',), 'atrade_handler'),
    ('trade', ('atrades', 'atradelog'), 'atrades_handler'),
    ('trade', ('atradehelp', 'tradehelp'), 'atradehelp_handler'),
    ('trade', ('atradecash',), 'atradecash_handler'),
    ('trade', ('atradecancel',), 'atradecancel_handler'),
    ('trade', ('atradeblock', 'atblock'), 'atradeblock_handler'),
    ('trade', ('atraderules',), 'atraderules_handler'),
    ('trade', ('atradewindow',), 'atradewindow_handler'),
    ('trade', ('atradedeadline',), 'atradedeadline_handler'),
    ('trade', ('atradeapprove',), 'atradeapprove_handler'),
    ('trade', ('atradeveto',), 'atradeveto_handler'),
    ('trade', ('atradeundo',), 'atradeundo_handler'),
)

CALLBACKS = (
    ('draft', 'callback_handler', '^fd_'),
    ('auction', 'bid_callback', '^au_bid_'),
    ('auction', 'me_callback', '^au_me_'),
    ('auction', 'rtm_callback', '^au_rtm_'),
    ('auction', 'info_callback', '^au_info_'),
    ('auction', 'stat_callback', '^au_stat_'),
    ('auction', 'sets_callback', '^au_sets_'),
    ('auction', 'close_callback', '^au_x_'),
    ('auction', 'withdraw_pick_callback', '^au_wd_'),
    ('auction', 'retention_offer_callback', '^au_ret_'),
    ('auction', 'retention_final_callback', '^au_rfinal_'),
    ('auction', 'retention_talk_callback', '^au_rtn_'),
    ('auction', 'retention_pick_callback', '^au_rpk_'),
    ('auction', 'release_callback', '^au_rel_'),
    ('trade', 'trade_callback', '^au_tr_'),
)


async def bind_update_owner(update, _context):
    from services.button_access import bind_button_owner_context
    bind_button_owner_context(update)


def register_auction_handlers(app, *, include_solo_league=False):
    """Register every existing franchise command without unrelated bot features."""
    from telegram import Update
    from telegram.ext import CallbackQueryHandler, CommandHandler, MessageHandler, TypeHandler, filters
    from services.button_access import button_access_guard, install_button_access_defaults

    from services.ban_guard import check_ban

    app.add_handler(TypeHandler(Update, check_ban), group=-90)
    install_button_access_defaults()
    app.add_handler(TypeHandler(Update, button_access_guard), group=-60)
    app.add_handler(TypeHandler(Update, bind_update_owner), group=-50)
    modules = {'auction':import_module('handlers.auction'),
               'trade':import_module('handlers.auction_trade'),
               'draft':import_module('handlers.franchise_draft')}
    for module, commands, name in COMMANDS:
        app.add_handler(CommandHandler(list(commands), getattr(modules[module], name)))
    for module, name, pattern in CALLBACKS:
        app.add_handler(CallbackQueryHandler(getattr(modules[module], name), pattern=pattern))
    app.add_handler(MessageHandler(filters.TEXT & filters.ChatType.GROUPS & filters.Regex(r'^\.[A-Za-z]'),
                                   modules['auction'].dot_command_handler), group=11)
    # Smart chat (flag-gated "smart_chat"): a low-priority listener that answers
    # strict informational questions in an auction-bound group. Its own group so
    # it never blocks another handler; inert unless the chat is bound and the
    # flag is on. Bids are never placed here — only information is returned.
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.GROUPS,
                                   modules['auction'].smart_chat_handler), group=21)
    app.add_handler(MessageHandler((filters.PHOTO | filters.Document.IMAGE) & filters.CaptionRegex(
        r'(?i)^/acall(?:teams)?(?:@[a-z0-9_]+)?(?:\s|$)'), modules['auction'].acall_handler))
    app.add_handler(MessageHandler((filters.PHOTO | filters.Document.IMAGE) & filters.CaptionRegex(
        r'(?i)^/dcall(?:teams)?(?:@[a-z0-9_]+)?(?:\s|$)'), modules['draft'].dcall_handler))
    if include_solo_league:
        import_module('handlers.auction_league').register(app)
