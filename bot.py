"""Cricket Simulator Telegram Bot — main entry point (Phase 1 + 2 + Admin)."""

import asyncio
import os
import re
import logging
import threading
import time
from telegram.ext import (
    Application,
    ApplicationBuilder,
    ApplicationHandlerStop,
    CommandHandler,
    CallbackQueryHandler,
    ChatMemberHandler,
    MessageHandler,
    TypeHandler,
    filters,
)
from telegram import (
    BotCommand,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    Update as _TGUpdate,
)

from config import BOT_TOKEN
from database import init_db
from logger import setup_logging
from services.reply_context import bind_reply_context, install_reply_defaults
from services.rich_message_defaults import install_rich_defaults
from services.telegram_user_service import sync_update_users
from services.button_access import (
    bind_button_owner_context,
    button_access_guard,
    install_button_access_defaults,
)

# Phase 1 handlers
from handlers.debut import debut_handler
from handlers.claim import (
    claim_handler, retain_callback,
    release_callback, replace_callback, replace_confirm_callback,
)
from handlers.gspin import gspin_handler, gspin_spin_callback
from handlers.daily import daily_handler, daily_claim_callback
from handlers.myroster import myroster_handler, roster_page_callback
from handlers.playerinfo import playerinfo_handler, player_version_callback
from handlers.owners import owners_handler, owners_page_callback
from handlers.gstats import (gstats_handler, gstats_page_callback,
                             gstats_owners_callback, gstats_odi_callback,
                             gstats_close_callback)
from handlers.odistats import odistats_handler
from handlers.odirecords import odirecords_handler, odirecords_callback
from services.dm_only import DM_ONLY_COMMANDS, dm_only

# Phase 2 handlers
from handlers.release import (
    releasepl_handler, releasemultiple_handler,
    release_one_callback, release_cancel_callback,
    releasemultiple_confirm_callback,
)
from handlers.trade import (
    trade_handler, trade_user1_player_callback, trade_user2_player_callback,
    trade_confirm_callback, trade_cancel_callback,
    trade_rating_callback, trade_myplayer_callback, trade_theirplayer_callback,
    trade_send_callback, trade_accept_callback, trade_reject_callback, trade_back_callback,
)

# Phase 3 handlers
from handlers.lineup import playingxi_handler, swapplayers_handler, setcaptain_handler, bench_callback, autobuild_handler
from handlers.batting_order import setbo_handler
from handlers.ximage import ximage_handler
from handlers.cmuchem import cmuchem_handler
from handlers.chemistry_planner import chemistry_swap_callback
from handlers.search import (
    searchpl_handler, searchovr_handler,
    searchpl_page_callback, searchovr_page_callback,
    search_cancel_callback, noop_callback,
)
from handlers.buy import (
    buypl_handler, buypl_confirm_callback, buypl_cancel_callback,
    buypl_close_callback, player_page_callback, player_page_noop_callback,
    buy_roster_full_callback,
)
from handlers.team import (teamname_handler, teamcolour_handler, purse_handler,
                           stats_handler, statscl_handler)
from handlers.tournament import (
    statstour_handler, statstour_callback, tournamentstats_handler, tournamentstats_callback, fieldingstats_handler, tpotm_handler,
)
from handlers.tournament_duels import tvs_handler, svs_handler, th2h_handler
from handlers.franchise_rivalry import frivalry_handler
from handlers.leaderboard import leaderboard_handler, leaderboard_callback
from handlers.profile import myprofile_handler, myprofile_callback

# Bowl-out handlers
from handlers.bowlout import (
    pbo_handler, pbo_accept_callback, pbo_decline_callback,
    bowlout_pick_callback,
)
from handlers.catch import bal_handler, catch_handler
from handlers.challenge import (
    challenge_handler, challenge_league_handler, challenge_accept_callback,
    challenge_cancel_callback, challenge_deny_callback, challenge_coin_callback,
    challenge_toss_callback, challenge_pick_callback, challenge_team_callback, challenge_multi_league_callback, challenge_team_cancel_callback, challenge_xi_callback,
    challenge_xi_pick_callback, challenge_xi_confirm_callback, challenge_start_match_callback,
    challenge_xi_clear_callback, challenge_xi_edit_callback, challenge_xi_quickselect, challenge_change_handler,
    challenge_xi_useprev_callback,
    challenge_pitch_callback, challenge_talk_callback, challenge_deny_match_callback,
)
from handlers.onboarding import (
    send_start_card, commands_handler, gcjoin_check_callback,
    onboarding_callback, comeback_claim_callback,
)
from handlers.unscramble import unscramble_handler, join_handler as unscramble_join_handler, exit_handler as unscramble_exit_handler, start_handler as unscramble_start_handler, cancel_handler as unscramble_cancel_handler, answer_callback as unscramble_answer_callback
from handlers.report import report_handler
from handlers.coins2gems import coins2gems_handler, coins2gems_callback
from handlers.grant import grant_handler
from handlers.givepack import givepack_handler
from handlers.giveaway import giveaway_join_callback, giveaway_command
from handlers.community import (
    checkin_handler as gc_checkin_handler,
    cxp_handler as gc_cxp_handler,
    community_handler as gc_community_handler,
    gcgames_handler, gclevels_handler, gcrewards_handler, gchelp_handler,
    gctop_handler, gctop_callback,
    gcevent_handler, gcstop_handler, gcsettings_handler,
)
from handlers.community_games import community_game_answer_handler
from handlers.cmushop import cmushop_handler, cmushop_callback
from handlers.cmucareer import cmucareer_handler, cmucareer_callback
from handlers.undo import cmuundo_handler
from handlers.warnings import cmuwarn_handler, cmuunwarn_handler, cmuwarns_handler
from handlers.app import app_handler
from handlers.ipl16 import ipl160_handler

# Match handlers
from handlers.match import (
    playmatch_handler, wpm_handler, cric_join_callback,
    cric_cancel_lobby_callback, cric_coin_callback, cric_decision_callback,
    cric_traits_callback,
    match_accept_callback, match_deny_callback,
    overs_text_handler, overs_button_callback, overs_custom_callback,
    toss_decision_callback,
    opener1_callback, opener2_callback, select_bowler_callback,
    variation_callback, length_callback, spinner_delivery_callback,
    shot_callback, new_over_bowler_callback, new_batsman_callback,
    endmatch_handler, endmatch_yes_callback, endmatch_no_callback,
    clearmatches_handler, removematch_handler,
    resume_handler, lastmatch_handler, recentmatches_handler, info_handler,
    lastscorecard_handler,
    testwpm_handler,
)
from handlers.h2h import h2h_handler

# Auto-simulated match handler (/sim)
from handlers.sim import sim_handler, rsim_handler

# Trait handlers
from handlers.traits import (
    traits_handler, traitshop_handler, traitapply_handler, traitlist_handler,
    traitboost_handler,
    traitupgrade_handler, traitreplace_handler, removetrait_handler,
    selltrait_handler,
    traitbuy_callback, traitreroll_callback, traitshop_cancel_callback,
    trapply_inv_callback, trapply_pl_callback,
    trup_pt_callback, trup_inv_callback,
    trrep_pt_callback, trrep_inv_callback, trrem_pt_callback,
    trsell_callback, trsellok_callback,
    trait_cancel_callback,
)

# Trait-for-trait trading (/tradetrait)
from handlers.tradetrait import (
    tradetrait_handler, tradetrait_user1_callback, tradetrait_user2_callback,
    tradetrait_confirm_callback, tradetrait_cancel_callback,
)

# Player market handlers
from handlers.playermarket import (
    playermarket_handler,
    playermarket_buy_callback,
    playermarket_cancel_callback,
    playermarket_select_callback,
    playermarket_back_callback,
    playermarket_noop_callback,
)

# Pack handlers
from handlers.packs import (
    buypack_handler,
    pack_view_callback,
    pack_back_callback,
    pack_close_callback,
    pack_buy_callback,
    pack_noop_callback,
    openpack_handler,
    pack_open_inventory_callback,
    pack_open_close_callback,
)

# vsbot handlers
from handlers.vsbot import (
    vsbot_handler,
    vsbot_pick_callback,
    vsbot_cancel_callback,
    vsbot_toss_callback,
    vsbot_op1_callback,
    vsbot_op2_callback,
    vsbot_selbowl_callback,
)
from handlers.wpmbot import (
    wpmbot_handler,
    wpmbot_cancel_callback,
    wpmbot_coin_callback,
    wpmbot_toss_callback,
)
# /wsp and /wspbot (auto-simulated "watch mode" matches) are TURNED OFF: their
# handlers are not imported or registered, so the commands and their buttons do
# nothing. handlers/wsp.py, handlers/wspbot.py and services/wsp_autoplay.py are
# left in place — matches already played this way keep their scorecards and
# stay viewable in the admin panel (they are stamped played_via='wsp'), and
# turning the modes back on is just restoring this import block plus the
# registrations and menu entries marked "wsp/wspbot disabled" below.

# Quest handlers
from handlers.quests import (
    myquest_handler,
    quest_tab_callback,
    quest_claim_callback,
    quest_claimall_callback,
    quest_close_callback,
    quest_filter_callback,
    quest_page_callback,
    quest_noop_callback,
)

# Tour handlers
from handlers.tours import (
    cmtours_handler, mytours_handler,
    cmt_matches_callback, cmt_overs_callback, cmt_cancel_callback,
    tour_accept_callback, tour_decline_callback,
    mytours_play_callback, mytours_info_callback,
    mytours_stats_callback, mytours_back_callback,
)

# Challenge League Tours handlers
from handlers.cl_tour import (
    cltour_handler,
    cltset_league_callback, cltset_hostteam_callback, cltset_guestteam_callback,
    cltset_count_callback, cltset_cancel_callback,
    cltour_accept_callback, cltour_decline_callback, cltour_play_callback,
)

# Achievements handlers
from handlers.achievements import (
    achievements_handler,
    achievements_tab_callback,
    achievements_close_callback,
)

# /matchhelp — the Approach-game manual for /letsplay and /cipl
from handlers.matchhelp import (
    matchhelp_handler,
    matchhelp_go_callback,
    matchhelp_close_callback,
)

# /pitchstats — what the surfaces did in real /letsplay and Challenge League matches
from handlers.pitchstats import (
    pitchstats_handler,
    pitchstats_callback,
)

# /howto handler
from handlers.howto import (
    howto_handler,
    howto_tab_callback,
    howto_close_callback,
)
from handlers.chemhelp import (
    chemhelp_handler,
    chemhelp_tab_callback,
    chemhelp_close_callback,
)

# Bot vs Bot
from handlers.botvsbot import (
    botvsbot_handler,
    bvb_pickA_callback,
    bvb_pickB_callback,
    bvb_cancel_callback,
)

# /botmatch spectator mode
from handlers.botmatch import (
    botmatch_handler,
    botmatch_pick_a_callback,
    botmatch_pick_b_callback,
    botmatch_cancel_callback,
)

# Subscription mystery box + recurring drops
from handlers.cmumysterybox import cmumysterybox_handler, mysterybox_callback
from handlers.premium_drops import cmuweekly_handler, cmuchest_handler
# New social & gambling games
from handlers.lucky7 import lucky7_handler, lucky7_callback
from handlers.powerplay import powerplay_handler
from handlers.score21 import score21_handler, score21_callback
from handlers.wordchase import (
    wordchase_handler, wordchase_end_handler,
    wordchase_end_callback, wordchase_message_handler,
)
from handlers.bluffmaster import (
    bluff_handler, bluff_accept_callback, bluff_decline_callback,
    bluff_action_callback, bluff_answer_message,
)
from handlers.molehunt import (
    mole_handler,
    mh_join_callback, mh_start_callback, mh_theme_callback,
    mh_cancel_callback, mh_vote_callback,
    molehunt_message_handler,
)
from handlers.cartel import (
    cartel_handler,
    ct_join_callback, ct_start_callback, ct_theme_callback,
    ct_cancel_callback, ct_vote_callback,
    cartel_message_handler,
)
from handlers.feedback import feedback_handler
from handlers.notifications import notifications_handler, notifications_toggle_callback
from handlers.forward_broadcast import (
    frwd_handler, frwd_grp_handler, frwd_prvt_handler, frwd_chnl_handler,
    forward_only_guard, track_album_message,
)
from handlers.setcardid import setcardid_handler

# Fantasy League handlers
from handlers.fantasy import (
    fantasy_handler, myfantasy_handler,
    fantasyleaderboard_handler, fantasystats_handler,
    fantasyguide_handler, fantasy_lb_callback, fantasy_webapp_handler,
)

logger = logging.getLogger(__name__)


# Keep this list aligned with the canonical command names registered in main().
# Aliases remain supported by CommandHandler, but publishing only canonical names
# keeps Telegram's slash-command menu complete without filling it with duplicates.
#
# EVERY registered command is published. Telegram's 100-command ceiling applies
# per *scope*, not per bot, so the menu is split across scopes rather than
# trimmed:
#
#   • all private chats  — every player command except the group-only ones,
#                          which simply refuse to run in a DM
#   • all group chats    — every player command except the private-only ones
#   • each admin's DM    — the player list plus the admin/owner commands, so
#                          those stay out of everyone else's menu
#
# That gives ~100 slots per bucket instead of 100 in total, which is what makes
# publishing all of them possible.
MENU_LIMIT = 100   # Telegram's setMyCommands ceiling, per scope

# Commands whose handler refuses to run outside a group, so listing them in a
# private chat would only advertise an error message.
GROUP_ONLY_COMMANDS = frozenset({
    "superover",
    "bluff", "cartel", "mole", "wordchase", "cltour",
    "unscramble", "ewm", "dwm",
    # Lets Play Tournament. A fixture is two people in a chat, and the table /
    # fixtures / leaderboards are a public competition everyone in that chat is
    # following — the same call already made for /cltour. They still RUN in DM;
    # this only keeps them out of the private slash menu, which is at Telegram's
    # 100-command ceiling.
    "lptour", "lpt",
    # Tournament evidence is listed in groups; also works in DM and Stats HQ.
    "tourevidence",
    # Tournament Draft. A draft IS a group event — every one of these handlers
    # refuses outside the chat the draft is bound to, so advertising them in a
    # DM would only promise an error. It also keeps them out of the private
    # menu, which is one command short of Telegram's 100-per-scope ceiling.
    "pick", "dboard", "dsquad", "dqueue", "dsearch",
    # Challenge Draft. It needs a second player to tap Join, so it refuses in a
    # private chat outright.
    "cdraft",
    # The other two- and three-captain modes, and the group-only batting games.
    "lpmulti", "cmulti", "cispl", "3tc", "3tcclassic", "hitfest", "hitsix",
})

# Commands that only make sense one-to-one with the bot: deep-link entry
# points, the ones that wait on a typed reply (hopeless in a busy group),
# personal toggles, and the long rules pages nobody wants dumped into a busy
# group. They still RUN anywhere — this only decides which slash menu lists
# them, and the group menu is at Telegram's 100-command ceiling.
PRIVATE_ONLY_COMMANDS = frozenset({
    # Personal membership details stay available in DM's slash menu, leaving
    # room for the group-only standalone Super Over in the group menu.
    "membership",
    "start", "debut", "redeem", "feedback", "notifications", "invite",
    # Rules pages. Their parent commands (/cmuchem, /fantasy) stay in the group
    # menu and both print a "…for the full guide" pointer to these.
    "chemhelp", "fantasyguide",
    # Personal fantasy readouts. These were ALREADY absent from the group menu —
    # the list had grown past Telegram's 100-command ceiling and _clamped was
    # dropping exactly these three off the tail, silently apart from a log line.
    # Listing them here changes nothing a group user sees; it makes the omission
    # a decision instead of an accident, and it is the right decision anyway
    # (they answer about you, in a chat full of other people). /fantasy itself
    # stays in the group menu.
    "myfantasy", "fantasyleaderboard", "fantasystats",
    # Career Player identity edit. It waits on a TYPED name (see
    # docs/career-name-and-country-changes.md), which is the same reason
    # /redeem and /feedback are here — a typed capture in a busy group catches
    # whatever else is being said. Nothing is lost: it still runs anywhere, the
    # ✏️ button under the career card opens the same flow, and its parent
    # /cmucareer stays in the group menu. Moving it also frees the one group
    # slot /cdraft needs; that menu sits exactly at Telegram's 100-per-scope
    # ceiling, and going over makes setMyCommands reject the whole list.
    "cmuchange",
    # Personal conversions, status and reference pages. Out of the group menu so
    # the live league commands fit in it.
    "coins2gems", "botstatus", "traitlist", "report",
    # Test cricket has one group slot, /mtest, whose entry and card name these.
    "mtctable", "test",
})

# The stat and inventory readouts that answer in DM only. Their handlers are
# wrapped in ``dm_only`` at registration, so in a group they post one deep-link
# notice instead of the answer (services/dm_only.py). Kept out of the group
# slash menu too — advertising a command there that only redirects when tapped
# would be a promise the bot doesn't keep.
DM_ONLY_MENU_COMMANDS = frozenset(DM_ONLY_COMMANDS)

# Admin/owner-gated commands. Published only into the DMs of the ids in
# config.ADMIN_IDS, so they are usable from the slash menu by the people who
# own them without ever appearing in a player's list.
ADMIN_MENU_COMMANDS = (
    ("cmuwarn", "Admin: warn a player; 5 warnings trigger a ban"),
    ("cmuunwarn", "Admin: remove a player's latest active warning"),
    ("cmuwarns", "Admin: view warning counts and moderation history"),
    ("logoqueue", "Admin: review team logos waiting for approval"),
    ("newsqueue", "Admin: review CMU News stories waiting for approval"),
    ("logounhold", "Admin: let a held user send a team logo again"),
    ("previewsummary", "Admin: render a sample match summary card"),
    ("grant", "Owner: grant a subscription tier to a user"),
    ("givepack", "Owner: give packs to a user"),
    ("setcardid", "Admin: pin a Telegram photo as a player's card"),
    ("setmilestone", "Admin: set in-match milestone messages and media"),
    ("clearmatches", "Admin: clear stuck matches in this chat"),
    ("removematch", "Admin: remove one stuck match by id"),
    ("frwd_grp", "Admin: forward a replied message to all groups"),
    ("frwd_prvt", "Admin: forward a replied message to all users"),
    ("cdraftset", "Admin: set the /cdraft rating range and allowed editions"),
    ("testwpm", "Admin: Mini App match diagnostic"),
    # CMU Community Arena — admin controls (exempt from the player-menu clamp).
    ("gcevent", "Admin: launch a community game in the Official Group"),
    ("gcstop", "Admin: cancel the active community game"),
    ("gcsettings", "Admin: toggle and view Community Arena settings"),
    # Tournament Draft. A dozen commands is a lot for a player menu that is
    # already at Telegram's ceiling — but the admin bucket is published only into
    # admins' own DMs and is exempt from the clamp, so they cost nothing there.
    ("dadmin", "Admin: Tournament Draft reference"),
    ("dnew", "Admin: create a draft and bind it to this group"),
    ("dbind", "Admin: bind a draft to this group"),
    ("dstart", "Admin: start (or resume) the draft"),
    ("dpause", "Admin: pause the draft clock"),
    ("dresume", "Admin: resume a paused draft"),
    ("dtimer", "Admin: minutes allowed per pick"),
    ("dhome", "Admin: set the draft home country and re-flag the pool"),
    ("dpin", "Admin: pin the latest draft pick — on/off"),
    ("dco", "Admin: add a co-owner who may pick for a team"),
    ("dskip", "Admin: resolve the pick on the clock now"),
    ("dautopick", "Owner: grant a random pick of the slot's tier"),
    ("dundo", "Admin: roll the last draft pick back"),
    ("dtradelock", "Admin: close or reopen the draft trade window"),
    ("dadd", "Admin: put a player on a draft squad"),
    ("ddrop", "Admin: send a drafted player back to the pool"),
    ("dpublish", "Admin: publish drafted squads as a Challenge League"),
    ("dcancel", "Admin: cancel the draft"),
    # Lets Play tournament. Every one of these is bot-admin-only, so they
    # belong in this bucket rather than nowhere: it is exempt from the
    # 100-command clamp and published only into admin DMs, so listing them
    # costs no player a menu entry and the people who actually run a
    # tournament can find them.
    ("lptadmin", "Admin: Lets Play tournament reference card"),
    ("lptnew", "Admin: create and activate a Lets Play tournament"),
    ("lptadd", "Admin: add a team to the tournament"),
    ("lptremove", "Admin: remove a team from the tournament"),
    ("lptrename", "Admin: rename the tournament"),
    ("lptsync", "Admin: resolve placeholder names from Telegram accounts"),
    ("lptschedule", "Admin: generate the fixture list"),
    ("lptknockout", "Admin: seed the playoff bracket from the table"),
    ("lptstart", "Admin: start the tournament"),
    ("lptpause", "Admin: pause the tournament"),
    ("lptresume", "Admin: resume a paused tournament"),
    ("lptcomplete", "Admin: mark the tournament completed"),
    ("lptcancel", "Admin: cancel the tournament"),
    ("lptreset", "Admin: clear every result, keeping teams and fixtures"),
    ("lptlist", "Admin: list every Lets Play tournament"),
    ("lptuse", "Admin: make another tournament the active one"),
    ("lptdelete", "Admin: delete a Lets Play tournament"),
    # Running tournament: the points table, and matches played off the bot.
    ("tpoints", "Admin: dock or award points on the tournament table"),
    ("tpointsclear", "Admin: clear a team's points adjustment"),
    ("taddmatch", "Admin: record a fixture from a bot match id or a replied scorecard"),
    ("tfixsync", "Admin: un-stick fixtures still showing as live"),
    ("dynamics", "Admin: turn the Team Management (Tournament Dynamics) system on/off"),
    ("tournamentonly", "Admin: restrict a user to tournament games"),
    ("remindmatch", "Admin: nudge two teams to play their pending fixture"),
)

FORWARD_ONLY_MENU_COMMANDS = (
    ("frwd", "Admin: copy a replied message to every active chat"),
    ("frwd_chnl", "Admin: copy a replied message to all channels"),
)


def is_forward_only_mode() -> bool:
    """Whether the bot should accept only an admin's private broadcast commands.

    Set ``FORWARD_ONLY_MODE=true`` when gameplay and all automatic notices need
    to be paused, while retaining a single, admin-only broadcast doorway.
    """
    return os.getenv("FORWARD_ONLY_MODE", "").strip().lower() in {
        "1", "true", "yes", "on",
    }

# Telegram allows 100 entries per scope, and the live league commands
# (/cipl27, /csa20, …) are added to the group menu from Challenge Data at
# startup, so this list must leave them room. Retired to make that room, all
# still working and all in /commands: /playmatch, /vsbot, /wpmbot, /botvsbot,
# /botmatch, /ipl160, the Unscramble and Word Chase lobby controls, and the
# Lets Play Tournament views that /lpt opens.
BOT_MENU_COMMANDS = (
    ("start", "Welcome card: what to do next and what is ready"),
    ("debut", "Create your account and receive a starting squad"),
    ("claim", "Claim your hourly player and coin reward"),
    ("gspin", "Lucky Card Pick — pick a card, win a reward"),
    ("daily", "Claim your daily reward"),
    ("cmumysterybox", "Open your subscriber Mystery Box 🎁"),
    ("cmuweekly", "Claim your weekly card (Platinum/Diamond) 🏆"),
    ("cmuchest", "Open your coin chests (Platinum/Diamond) 🪙"),
    ("myroster", "View your player roster"),
    ("playerinfo", "View details for a player"),
    ("releasepl", "Release one player from your roster"),
    ("releasemultiple", "Release multiple roster players"),
    ("trade", "Trade players with another user"),
    ("cmucareer", "Create and train your own Career Player 🎖"),
    ("cmuchange", "Change your Career Player's name or country ✏️"),
    ("playingxi", "View or manage your playing XI"),
    ("ximage", "View your Playing XI as an image"),
    ("cmuchem", "Check your Playing XI's Team Chemistry 🧪"),
    ("chemhelp", "How Team Chemistry works 📖"),
    ("autobuild", "Build your best available playing XI"),
    ("swapplayers", "Swap two players in your lineup"),
    ("setbo", "View or change your batting order (e.g. /sbo 2 11)"),
    ("setcaptain", "Set your team captain"),
    ("searchpl", "Search for a player by name"),
    ("searchovr", "Search players by overall rating"),
    ("buypl", "Buy a player"),
    ("teamname", "Set your team name"),
    ("purse", "Check your balance"),
    ("coins2gems", "Convert coins into gems (1000 coins = 1 gem)"),
    ("cmushop", "Browse the CMU shop 🛍️"),
    ("stats", "View player game statistics"),
    ("gstats", "Global player stats — every owner, every match type 🌍"),
    ("owners", "See who owns a player in this group 👥"),
    ("statscl", "View any Challenge League player's stats"),
    # /statstour, /tournamentstats and the other tournament stats are in the
    # Stats HQ bot's menu. In a group, tapping a menu entry adds that bot's name
    # to the command, so listing them here would send people to the wrong bot.
    ("cmuleaderboard", "View the leaderboard"),
    ("myprofile", "View your profile"),
    ("membership", "View your membership, perks and the plans 💳"),
    ('superover', 'Play an unranked Super Over against a friend'),
    ("wpm", "Match lobby up to 20 overs — tag/reply to invite a player (Mini App)"),
    ("sim", "Simulate a full match instantly"),
    ("endmatch", "Request to end your active match"),
    ("resume", "Resume your active match (same as /rcl) — /resume <MatchId> works too"),
    ("rcl", "Resume a stuck league, Lets Play, ISPL, Test, Live Event or 3TC match"),
    ("letsplay", "/lp: play a user with your own roster, 1-50 overs"),
    ("lpmulti", "Your roster vs a league team, captained by the AI or a friend"),
    ("cmulti", "Multi League: each side picks its own league and team"),
    ("lpbot", "Practice a 20-over Lets Play against the bot (unranked)"),
    ("ispl", "ISPL street cricket T10 — 50-50 over, tape ball, 9 street runs 🎾"),
    ("cispl", "ISPL street cricket T10 with league teams 🎾"),
    ("isplbot", "ISPL street cricket T10 against the bot (unranked) 🎾"),
    ("lptour", "Play your Lets Play Tournament fixture 🏆"),
    ("lpt", "Lets Play Tournament — table, fixtures & teams 🏆"),
    ("pick", "Tournament Draft: pick a player when you're on the clock 🎯"),
    ("warmup", "Tournament warm-up matches: see and play them"),
    ("dboard", "Tournament Draft: the live board"),
    ("dsquad", "Tournament Draft: a team's drafted squad"),
    ("dqueue", "Tournament Draft: your auto-pick wishlist"),
    ("dsearch", "Tournament Draft: browse the pool — who's still available"),
    # /dtrade and /dtrades are NOT here. The group menu is exactly at
    # Telegram's 100-command ceiling, and _clamped drops the tail rather than
    # letting setMyCommands reject the whole call — so publishing them would
    # cost two existing player commands their menu entry. They are group-only
    # commands anyway, and the draft group is told about them where it matters:
    # the "draft complete" announcement, the footer of /dsquad, /dadmin, and
    # the completed-trade card's own pointer to /dtrades.
    ("ciplbot", "Practice a league match against the bot (unranked)"),
    ("3tc", "3-Team Cricket: three captains in one match"),
    ("3tcclassic", "3TC Classic: three captains, eight players each"),
    ("test", "Classic Test: five days, played a spell at a time"),
    ("mtest", "Mini Test: two innings each. The five-day Classic Test: /test"),
    ("mtctable", "Test Championship table, champions and Grand Final"),
    # /3tcresume and /3tcend are in-match controls, reached from the match's
    # own cards, so they take no menu slot.
    ("change", "Change your XI/batting order during match setup"),
    ("botstatus", "Bot ping, uptime & status"),
    ("lastmatch", "View your last match"),
    ("recentmatches", "View your recent matches"),
    ("h2h", "Head-to-head record vs another player"),
    ("matchinfo", "View active match information"),
    ("report", "Send feedback or report an issue"),
    ("cmuundo", "Undo your latest eligible action"),
    ("app", "Open the Cricket Simulator Mini App"),
    ("ewm", "Enable welcome messages for this chat"),
    ("dwm", "Disable welcome messages for this chat"),
    ("pbo", "Start a player bowl-out"),
    ("catch", "Catch coins using your purse"),
    ("bal", "Check your catch-game balance"),
    ("cm", "Start a two-wicket challenge match"),
    ("cdraft", "Draft an XI pick-by-pick, then play the match"),
    ("event", "Browse, join and resume Live Event tournaments"),
    ("unscramble", "Create an Unscramble Player lobby"),
    ("traits", "View your traits and inventory"),
    ("traitboost", "What your traits add to your XI's Team Overall"),
    ("traitlist", "Browse every trait in the game"),
    ("traitshop", "Browse the daily trait shop"),
    ("traitapply", "Apply a trait to a player"),
    ("traitupgrade", "Upgrade a player trait"),
    ("traitreplace", "Replace a player trait"),
    ("tradetrait", "Trade a trait with another user"),
    ("removetrait", "Remove a trait from a player (back to inventory)"),
    ("selltrait", "Sell a trait from your inventory for gems"),
    ("playermarket", "Browse the player market"),
    ("buypack", "Browse and buy card packs"),
    ("openpack", "Open a pack from your inventory"),
    ("cmtours", "Create a tournament"),
    ("mytours", "View your tournaments"),
    ("rcpl", "Auction League: bid for a squad, then play the season"),
    ("worldtour", "World Tour: beat 25 great sides with your own XI"),
    ("rewind", "CMU Rewind 2026: ten matches, 22-31 December"),
    ("hitfest", "HitFest: live batting battle"),
    ("hitsix", "HitSix: your daily batting career"),
    ("cltour", "Challenge League Tour — best-of series vs a friend"),
    ("myquest", "View and claim quest rewards"),
    ("achievements", "View your achievements"),
    ("howto", "Open the help guide"),
    ("matchhelp", "How to play LetsPlay & CIPL"),
    # /pitchstats is deliberately NOT here. The private menu is at Telegram's
    # 100-command ceiling exactly, and _clamped drops the TAIL of the list when
    # it overflows — so publishing this one would silently unpublish
    # /fantasyguide instead. The command works from the keyboard either way and
    # is advertised in /start's command list and by /matchhelp; give it a menu
    # slot by retiring another entry from this list, not by growing it.
    ("invite", "Invite friends and view referrals"),
    ("redeem", "Redeem a reward code"),
    # New social & gambling games
    ("lucky7", "Bet on two dice summing below/above/exactly 7"),
    ("powerplay", "Crash game — bet on a multiplier before it crashes"),
    ("score21", "Play Blackjack against the dealer"),
    ("wordchase", "Guess cricket and CCM26 terms (group)"),
    ("bluff", "Challenge someone to a cricket trivia bluff duel"),
    ("mole", "Start a Mole Hunt social deduction game (group)"),
    ("cartel", "Start a Cricket Cartel multi-role deduction game (group)"),
    ("feedback", "Send feedback or a bug report"),
    ("notifications", "Turn reminder notifications on or off"),
    ("fantasy", "Open the weekly fantasy cricket league"),
    ("myfantasy", "View your fantasy squad and points"),
    ("fantasyleaderboard", "Fantasy league leaderboard"),
    ("fantasystats", "Top fantasy scorers this week"),
    ("fantasyguide", "Learn fantasy rules and commands"),
)


def _with_leagues(commands, leagues):
    """``commands`` plus the live league commands, placed after /cmulti.

    Only as many leagues as there are free slots: a long league list must not
    push an existing command off the end of the menu.
    """
    names = {c for c, _d in commands}
    extra = [(c, f"{name}: challenge a user with league teams"[:256])
             for c, name in leagues if c not in names]
    room = max(0, MENU_LIMIT - len(commands))
    if len(extra) > room:
        logger.warning("Group menu has room for %s league commands; only in "
                       "/commands: %s", room,
                       ", ".join(c for c, _d in extra[room:]))
    at = next((i + 1 for i, (c, _d) in enumerate(commands) if c == "cmulti"),
              len(commands))
    return commands[:at] + extra[:room] + commands[at:]


def _menu_for_scope(scope):
    """The published command list for one Telegram scope.

    ``scope`` is 'private', 'group' or 'admin'. Group-only commands are left out
    of private menus (and vice versa) because their handlers refuse to run
    there, so advertising them would only promise an error. DM-only commands
    are dropped from the group menu for the same reason: in a group they answer
    with a redirect, not with the thing the menu entry describes.
    """
    if scope == "group":
        hidden = PRIVATE_ONLY_COMMANDS | DM_ONLY_MENU_COMMANDS
        return [(c, d) for c, d in BOT_MENU_COMMANDS if c not in hidden]
    commands = [(c, d) for c, d in BOT_MENU_COMMANDS
                if c not in GROUP_ONLY_COMMANDS]
    if scope == "admin":
        # An admin's DM list is the player list plus the admin commands, which
        # can run past the ceiling. Admin commands go first so that if the clamp
        # bites it drops the tail of the player list — which those admins still
        # have in every other chat — rather than the commands only they can use.
        return list(ADMIN_MENU_COMMANDS) + commands
    return commands


def _clamped(commands, label, expected=False):
    """Trim to Telegram's per-scope ceiling.

    Going over makes setMyCommands reject the whole call, which would freeze
    that menu on whatever was published last — far worse than dropping the tail.

    ``expected`` marks a scope where overflow is by design rather than a bug:
    the admin DM list is the player list *plus* the admin commands, so it is
    over the ceiling whenever the player list is anywhere near it. The tail that
    goes is the end of the player list, which those admins still have in every
    other chat, so that is worth a single line at INFO, not an error on every
    startup. A private or group scope going over is a real defect and still
    shouts.
    """
    if len(commands) <= MENU_LIMIT:
        return commands
    dropped = [c for c, _d in commands[MENU_LIMIT:]]
    if expected:
        logger.info(
            "%s menu trimmed from %s to Telegram's %s per scope; these stay "
            "reachable in every other chat: %s", label, len(commands),
            MENU_LIMIT, ", ".join(dropped))
    else:
        logger.error(
            "%s menu has %s entries but Telegram allows %s per scope — "
            "not publishing: %s", label, len(commands), MENU_LIMIT,
            ", ".join(dropped))
    return commands[:MENU_LIMIT]


async def flush_live_matches(application):
    """On shutdown, save any over-by-over match whose latest state is only in
    memory (its DB write failed). A deploy's SIGTERM would otherwise take that
    over with the process, and the next boot would play it again."""
    try:
        from handlers.cipl_play import flush_unsaved_matches
        await flush_unsaved_matches(application)
    except Exception:
        logger.exception("Shutdown flush of live matches failed")


async def register_bot_menu(application):
    """Publish every registered command, split across Telegram command scopes.

    The 100-command ceiling is per scope, so private chats, group chats and
    admin DMs each get their own list. Nothing a user can actually run is left
    unadvertised.
    """
    if is_forward_only_mode():
        # Clear the player menus left behind by normal mode. Only configured
        # admins receive the one broadcast command in their private chat.
        await application.bot.set_my_commands([])
        await application.bot.set_my_commands(
            [], scope=BotCommandScopeAllPrivateChats())
        await application.bot.set_my_commands(
            [], scope=BotCommandScopeAllGroupChats())
        for admin_id in _admin_menu_ids():
            try:
                await application.bot.set_my_commands(
                    [BotCommand(name, description)
                     for name, description in FORWARD_ONLY_MENU_COMMANDS],
                    scope=BotCommandScopeChat(chat_id=admin_id))
            except Exception:
                logger.warning("Could not publish the forward-only menu to %s",
                               admin_id, exc_info=True)
        logger.info("Forward-only mode: published /frwd for configured admins")
        return

    # Start the event-loop lag sampler here: post_init runs on the same loop
    # that will serve every update, which is exactly what we want to measure.
    try:
        from services import loop_monitor
        loop_monitor.start()
    except Exception:
        logger.exception("Could not start the event-loop lag monitor")

    def _as_commands(pairs):
        return [BotCommand(name, description) for name, description in pairs]

    private = _clamped(_menu_for_scope("private"), "Private-chat")
    from services.league_commands import live_league_commands
    leagues = await asyncio.to_thread(live_league_commands)
    group = _with_leagues(
        _clamped(_menu_for_scope("group"), "Group-chat"), leagues)

    # The default scope backs every chat Telegram has no more specific list for.
    await application.bot.set_my_commands(_as_commands(private))
    await application.bot.set_my_commands(
        _as_commands(private), scope=BotCommandScopeAllPrivateChats())
    await application.bot.set_my_commands(
        _as_commands(group), scope=BotCommandScopeAllGroupChats())
    logger.info("Registered bot-menu commands: %s private, %s group",
                len(private), len(group))

    # Admin commands go only into the admins' own DMs, so they are reachable
    # from the slash menu without ever showing up in a player's list. A failure
    # here (admin never started the bot, id mistyped) must not stop startup.
    admin_menu = _clamped(_menu_for_scope("admin"), "Admin", expected=True)
    published_for = 0
    for admin_id in _admin_menu_ids():
        try:
            await application.bot.set_my_commands(
                _as_commands(admin_menu),
                scope=BotCommandScopeChat(chat_id=admin_id))
            published_for += 1
        except Exception:
            logger.warning("Could not publish the admin menu to %s", admin_id,
                           exc_info=True)
    if published_for:
        logger.info("Registered %s admin commands for %s admin chat(s)",
                    len(ADMIN_MENU_COMMANDS), published_for)


def _admin_menu_ids():
    """Telegram ids that should see the admin commands in their slash menu."""
    try:
        from services.admin_ids import configured_admin_ids, configured_owner_ids
        return sorted({int(i) for i in
                       (configured_admin_ids() | configured_owner_ids()) if i})
    except Exception:
        logger.debug("admin id lookup for the menu failed", exc_info=True)
        return []


def _dm_only_handlers():
    """command name → the handler ``/start cmd_<name>`` should run.

    Built on demand from names already imported at module scope, so a command
    that loses its handler fails loudly at import rather than silently dropping
    its deep link. Every key must appear in DM_ONLY_COMMANDS — the pairing is
    pinned by tests/test_dm_only_commands.py.
    """
    return {
        "stats": stats_handler,
        "gstats": gstats_handler,
        "statscl": statscl_handler,
        "setbo": setbo_handler,
        "recentmatches": recentmatches_handler,
        "traits": traits_handler,
        "traitboost": traitboost_handler,
        "traitshop": traitshop_handler,
        "traitapply": traitapply_handler,
        "traitupgrade": traitupgrade_handler,
        "traitreplace": traitreplace_handler,
        "removetrait": removetrait_handler,
        "selltrait": selltrait_handler,
    }


async def _replay_dm_only_command(update, context, payload):
    """Run the command a group redirect deep-linked here. True if it ran.

    The handlers read their input from ``context.args``, so the decoded
    arguments are put back there before dispatch — ``/gstats Virat Kohli`` in a
    group therefore opens the DM already showing Kohli's card, not a usage line.
    """
    from services.dm_only import parse_start_payload
    command, decoded = parse_start_payload(payload)
    handler = _dm_only_handlers().get(command) if command else None
    if handler is None:
        return False
    context.args = decoded
    try:
        await handler(update, context)
    except Exception:
        logger.exception("deep-linked /%s failed", command)
        try:
            await update.message.reply_text(
                f"⚠️ Couldn't run /{command} — try typing it here.")
        except Exception:
            pass
    return True


async def start_handler(update, context):
    # Handle deep-link payloads from group redirects: /start spin or /start daily
    # Also handle referral: /start ref<inviter_telegram_id>
    args = (context.args or []) if hasattr(context, 'args') else []
    payload = (args[0].lower() if args else "")

    # Record a daily "start" activity for User Retention stats. Best-effort and
    # throttled to once per user per day; skipped for users who haven't done
    # /debut yet (no User row). Runs off the event loop so it never delays the
    # welcome reply.
    try:
        tg_user = update.effective_user
        if tg_user:
            from services.activity_service import record_start
            await asyncio.to_thread(record_start, tg_user.id)
    except Exception:
        pass

    # ── DM-only command replay: cmd_<command>[-<base64url args>] ──
    # The "📩 Open in DM" button a group redirect posts lands here. Running the
    # command now is the whole point of the redirect — landing on a generic
    # welcome would just make the player retype what they already typed.
    # Matched against the RAW payload: the argument blob is base64, so the
    # lower-cased copy above would decode to mush.
    if args and str(args[0]).startswith("cmd_"):
        replayed = await _replay_dm_only_command(update, context, str(args[0]))
        if replayed:
            return

    if payload == "rewindnote":
        from handlers.rewind import private_link
        return await private_link(update, context)

    if re.fullmatch(r"wtd_[a-f0-9]{12}", payload):
        from handlers.world_tour import accept
        return await accept(update, context, payload.removeprefix("wtd_"))

    if re.fullmatch(r"eventlobby_[a-f0-9]{24}", payload):
        from handlers.event_competitions import deep_link
        await deep_link(update, context, payload.removeprefix("eventlobby_"))
        return

    # ── Referral payload ──
    if payload.startswith("ref"):
        try:
            inviter_tg_id = int(payload[3:])
        except (ValueError, TypeError):
            inviter_tg_id = None

        invitee_tg_user = update.effective_user
        if inviter_tg_id and invitee_tg_user and inviter_tg_id != invitee_tg_user.id:
            # Try to create or find a User row for the invitee + record referral.
            # We don't auto-create the invitee here — we want a Real User row
            # from /debut. So if invitee has no User yet, we stash the inviter
            # in user_data and the /debut handler will record on completion.
            try:
                session = get_session()
                try:
                    from models import User
                    from services.referral_service import record_referral
                    inviter = session.query(User).filter(
                        User.telegram_id == inviter_tg_id).first()
                    invitee = session.query(User).filter(
                        User.telegram_id == invitee_tg_user.id).first()
                    if inviter and invitee:
                        # Both exist → record now
                        record_referral(session, inviter.id, invitee.id)
                        session.commit()
                    elif inviter:
                        # Invitee hasn't done /debut yet — stash inviter
                        context.user_data["pending_inviter_tg_id"] = inviter_tg_id
                finally:
                    session.close()
            except Exception:
                import logging
                logging.exception("referral start payload handling failed")
            # Continue to show welcome — let them do /debut

    if payload in ("debut", "debut_app"):
        # Deep link from a group welcome button → run the debut flow in DM.
        from handlers.debut import debut_handler
        await debut_handler(update, context)
        return

    # Open-lobby match deep link from a group: cricket_<matchId>_<chatId>
    # (the group "Play Match" button routes here). Open the same Mini App
    # board, passing match_id/chat_id on the query string the frontend reads.
    if payload.startswith("cricket_"):
        webapp_url = os.getenv("WEBAPP_URL", "").strip()
        if webapp_url and webapp_url.startswith("https://"):
            from urllib.parse import urlparse
            from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
            rest = args[0][len("cricket_"):]  # keep original case for ids
            last = rest.rfind("_")
            if last != -1:
                m_id, c_id = rest[:last], rest[last + 1:]
            else:
                m_id, c_id = rest, "0"
            p = urlparse(webapp_url)
            host = f"{p.scheme}://{p.netloc}"
            url = f"{host}/cricket?match_id={m_id}&chat_id={c_id}"
            kb = InlineKeyboardMarkup([[
                InlineKeyboardButton("🎮 Open Match",
                                     web_app=WebAppInfo(url=url))
            ]])
            await update.message.reply_text(
                "🏏 Tap below to open the match board in the Mini App.",
                parse_mode="HTML", reply_markup=kb,
            )
            return

    # Live match deep link: lm_<id> → open the Mini App live-match board
    if payload.startswith("lm_") or payload.startswith("sc_"):
        webapp_url = os.getenv("WEBAPP_URL", "").strip()
        if webapp_url and webapp_url.startswith("https://"):
            from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
            is_sc = payload.startswith("sc_")
            label = "📋 View Scorecard" if is_sc else "🎮 Open Match"
            kb = InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    label,
                    web_app=WebAppInfo(url=webapp_url + "#" + payload),
                )
            ]])
            await update.message.reply_text(
                "🏏 Tap below to open in the Mini App.",
                parse_mode="HTML", reply_markup=kb,
            )
            return

    _MINIAPP_SCREENS = {
        "spin": "🎴 Open Lucky Card Pick", "daily": "📅 Open Daily",
        "market": "🌟 Open Market", "xi": "👥 Open XI",
        "roster": "👥 Open Squad", "packs": "🎴 Open Packs",
        "freepack": "📦 Open Free Pack", "quests": "🎯 Open Quests",
        "achievements": "🏆 Open Achievements", "season": "👑 Open Season",
        "clubs": "🛡️ Open Clubs", "leaderboard": "🏆 Open Ranks",
        "invite": "🎟️ Open Invite",
    }
    # How each screen is referred to in a sentence, where the button label
    # above (emoji + "Open ...") does not read as prose.
    _MINIAPP_SCREEN_NAMES = {
        "spin": "Lucky Card Pick", "daily": "Daily Reward",
        "market": "the Market", "xi": "your Playing XI",
        "roster": "your Squad", "packs": "Packs",
        "freepack": "the Free Pack", "quests": "Quests",
        "achievements": "Achievements", "season": "Season",
        "clubs": "Clubs", "leaderboard": "the Leaderboard",
        "invite": "Invite & Win",
    }
    if payload in _MINIAPP_SCREENS:
        webapp_url = os.getenv("WEBAPP_URL", "").strip()
        if webapp_url and webapp_url.startswith("https://"):
            from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
            label = _MINIAPP_SCREENS[payload]
            kb = InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    label,
                    web_app=WebAppInfo(url=webapp_url + "#" + payload),
                )
            ]])
            # The screen's own name, not the deep-link key: "/start spin"
            # used to answer "open the spin screen", which is not what the
            # screen has been called since it became a card pick.
            screen_name = _MINIAPP_SCREEN_NAMES.get(payload, payload)
            await update.message.reply_text(
                f"<b>Welcome!</b> Tap below to open {screen_name}.",
                parse_mode="HTML", reply_markup=kb,
            )
            return

    # CMU 16-0 deep link (group button + result-share "Play" button use
    # ?start=ipl160 so the game opens here in DM as a real Mini App).
    if payload == "ipl160":
        from handlers.ipl16 import send_ipl160_launch
        await send_ipl160_launch(update, context)
        return

    # Bare /start: a short rich card instead of the full command wall — the
    # newcomer's three steps, the running journey, or a "ready now" status.
    # The full list lives behind /commands (services/command_catalog.py).
    await send_start_card(
        update, context,
        extra_html=_get_start_rookie_notice() + _get_start_branding())


def _get_start_rookie_notice():
    """One line on the welcome message when the bot is members-only.

    /start is a doorway command that keeps working while Rookie mode is on, so
    it is the first place a new player can be told that the command list below
    needs a membership — rather than finding out command by command.
    """
    try:
        from services import rookie_gate
        if not rookie_gate.is_rookie_mode_active():
            return ""
        return (f"\n🔒 The bot is <b>members-only</b> right now — "
                f"{rookie_gate.rookie_price_label()} unlocks everything below "
                f"(every higher plan includes it). See /membership.\n")
    except Exception:
        logger.exception("Rookie start notice failed (non-fatal)")
        return ""


def _get_start_branding():
    """Fetch branding HTML snippet for the /start welcome message."""
    try:
        from services.referral_service import format_branding_html
        s = get_session()
        try:
            return format_branding_html(s)
        finally:
            s.close()
    except Exception:
        return ""


def start_admin_panel():
    """Run the Flask admin panel in a background thread."""
    try:
        from admin import app as flask_app
        port = int(os.getenv("ADMIN_PORT", os.getenv("PORT", 5000)))
        logger.info(f"Admin panel starting on port {port}...")
        flask_app.run(
            host="0.0.0.0",
            port=port,
            debug=False,
            use_reloader=False,
        )
    except Exception:
        logger.exception("Admin panel crashed")


def _send_bot_dm_blocking(chat_id, text):
    """Synchronous DM helper for use from the Flask admin panel (and other
    sync callers). Sends ``text`` as HTML to ``chat_id`` on a throwaway Bot
    instance + event loop. Returns True on success, False on any failure.
    """
    try:
        import asyncio
        from telegram import Bot
        install_rich_defaults()
        bot_instance = Bot(token=BOT_TOKEN)

        async def _send():
            await bot_instance.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        try:
            loop = asyncio.new_event_loop()
            loop.run_until_complete(_send())
            loop.close()
            return True
        except Exception:
            logger.exception("Async send failed")
            return False
    except Exception:
        logger.exception("Bot DM send failed")
        return False


def _send_admin_reply_blocking(chat_id, text):
    """Send an admin reply to a user's /report through the bot (sync)."""
    return _send_bot_dm_blocking(
        chat_id, "📬 <b>Admin reply to your /report:</b>\n\n" + text)


def register_live_event_handlers(app):
    from handlers.event_studio import command as event_command, callback as event_callback
    from handlers.event_competitions import (
        command as competition_command, callback as competition_callback, dynamic_command, player_search_reply,
    )

    app.add_handler(CommandHandler(["eventplay", "myevents", "moments", "bossbattles", "bossbattle"], event_command))
    app.add_handler(CommandHandler(
        ["event", "events", "liveevents", "hotevents", "eventjoin", "eventlobby", "eventroom", "eventhelp", "myevent",
         "eventfixtures", "eventobjectives", "eventtable", "eventqualification", "eventstats", "eventtournamentstats",
         "eventstatstour", "eventplayer", "eventteamstats", "eventrecords", "eventrewards", "eventpass", "eventclaim",
         "eventnews", "eventhistory", "eventawards", "eventshop", "starshop", "trophies", "manager", "eventdressing"],
        competition_command))
    app.add_handler(CallbackQueryHandler(competition_callback, pattern=r"^ec:"))
    app.add_handler(MessageHandler(filters.COMMAND & filters.Regex(
        r"(?i)^/(?:event_[a-z0-9]{1,20}|[a-z0-9]+(?:m|bot)[0-9]+)(?:@[a-z0-9_]+)?(?:\s|$)"),
        dynamic_command), group=-2)
    app.add_handler(MessageHandler(filters.TEXT & filters.REPLY & ~filters.COMMAND, player_search_reply), group=-2)
    app.add_handler(CallbackQueryHandler(event_callback, pattern=r"^ev:"))


def main():
    setup_logging()
    install_reply_defaults()
    install_button_access_defaults()
    install_rich_defaults()
    logger.info("=" * 50)
    logger.info("CRICKET BOT STARTING...")
    logger.info("=" * 50)

    # Show env status
    logger.info("  BOT_TOKEN: %s", "set" if BOT_TOKEN else "NOT SET")
    logger.info("  DATABASE_URL: %s", "set" if os.getenv("DATABASE_URL") else "local default")
    logger.info("  ADMIN_PASSWORD: %s", "set" if os.getenv('ADMIN_PASSWORD') else "using default")
    logger.info("  PORT: %s", os.getenv('PORT', os.getenv('ADMIN_PORT', '5000')))
    forward_only_mode = is_forward_only_mode()
    if forward_only_mode:
        logger.warning(
            "FORWARD_ONLY_MODE is enabled: gameplay, tracking, jobs, and all "
            "non-/frwd replies are paused.")

    logger.info("Initialising database...")
    try:
        init_db()
        print("  Database: ✅ initialised")
    except Exception:
        logger.exception("Database init failed")
        print("  Database: ❌ FAILED")
        return

    # Seed players if table is empty
    try:
        from database import get_session
        from models import Player
        session = get_session()
        count = session.query(Player).count()
        session.close()
        logger.info("  Players in DB: %s", count)
        if count == 0 and not forward_only_mode:
            logger.info("  Seeding 3,165 players...")
            from seed_players import seed
            seed()
            session = get_session()
            count = session.query(Player).count()
            session.close()
            logger.info("  After seed: %s players", count)
    except Exception:
        logger.exception("Seed failed")
        logger.warning("  Seed FAILED (you can seed from admin panel)")

    # Check data file exists
    data_path = os.path.join(os.path.dirname(__file__), "data", "players.json")
    logger.info("  data/players.json: %s", "found" if os.path.exists(data_path) else "NOT FOUND")

    # Report the database round trip. Most handlers run several queries
    # synchronously per command, so this number is multiplied into every reply
    # the bot sends — it is usually the single largest term in "why is the bot
    # slow", and it is fixed by hosting, not by code.
    try:
        from database import measure_round_trip
        db_rtt = measure_round_trip()
        if db_rtt is None:
            logger.warning("  DB round-trip: could not measure")
        elif db_rtt >= 25:
            logger.warning(
                "  DB round-trip: %.0f ms — SLOW. The app and the database look "
                "like they are in different regions; every query a command runs "
                "pays this twice-over in user-visible latency. Co-locating them "
                "is the single biggest available speed-up.", db_rtt)
        else:
            logger.info("  DB round-trip: %.1f ms", db_rtt)
    except Exception:
        logger.exception("DB round-trip probe failed (non-fatal)")

    # ── Start admin panel FIRST (Render health check needs this) ─────
    # Forward-only mode deliberately exposes no admin web activity either.
    admin_thread = None
    admin_port = os.getenv("ADMIN_PORT", os.getenv("PORT", 5000))
    if not forward_only_mode:
        admin_thread = threading.Thread(target=start_admin_panel, daemon=True)
        admin_thread.start()
        logger.info("  Admin panel: starting on port %s", admin_port)

        import time
        time.sleep(2)  # give Flask a moment to bind the port

    # ── Start Telegram bot ───────────────────────────────────────────
    if not BOT_TOKEN:
        logger.warning(
            "BOT_TOKEN not set — bot will NOT run%s.",
            "; admin panel is still running" if admin_thread else "")
        if admin_thread:
            admin_thread.join()
        return

    ai_supervisor = None
    polling_lease = None
    try:
        from database import engine
        from services.polling_lease import PollingLease, telegram_error_handler
        polling_lease = PollingLease(BOT_TOKEN, engine)
        if not polling_lease.acquire():
            logger.critical("Another deployment owns this bot token; refusing to poll")
            raise SystemExit(1)
        logger.info("  Telegram bot: starting...")
        logger.info("Starting bot...")
        # Keep the bot responsive under load.  PTB processes updates
        # sequentially by default, so a single slow DB/image-heavy command can
        # otherwise make every later command wait behind it.
        concurrent_updates = int(os.getenv("BOT_CONCURRENT_UPDATES", "16"))
        connection_pool_size = int(os.getenv("BOT_CONNECTION_POOL_SIZE", "32"))
        pool_timeout = float(os.getenv("BOT_POOL_TIMEOUT", "10"))
        class _ReadyApplication(Application):
            async def start(self):
                await super().start()
                if not forward_only_mode:
                    from services import hitsix_tournament_service
                    hitsix_tournament_service.mark_ready()

        app = (ApplicationBuilder()
               .application_class(_ReadyApplication)
               .token(BOT_TOKEN)
               .post_init(register_bot_menu)
               .post_shutdown(flush_live_matches)
               .concurrent_updates(concurrent_updates)
               .connection_pool_size(connection_pool_size)
               .pool_timeout(pool_timeout)
               .build())
        app.add_error_handler(telegram_error_handler)

        if forward_only_mode:
            app.add_handler(TypeHandler(_TGUpdate, forward_only_guard), group=-100)
            app.add_handler(CommandHandler("frwd", frwd_handler))
            app.add_handler(CommandHandler("frwd_chnl", frwd_chnl_handler))
            logger.info("Forward-only bot is running; private admin /frwd and /frwd_chnl are enabled.")
            app.run_polling(
                drop_pending_updates=True,
                allowed_updates=["message", "channel_post", "my_chat_member"],
            )
            return

        def _is_storage_only_command(update):
            """Compatibility hook: all current commands use normal middleware."""
            return False

        # ── Middleware ordering ───────────────────────────────────────
        # Every middleware below sits in its own NEGATIVE handler group so it
        # runs before the command handlers in groups 0+. PTB runs only the
        # FIRST matching handler per group, so each one needs a group of its
        # own; the numbers are spaced by ten purely to leave room to insert a
        # new gate between two existing ones later without renumbering.
        # Order: ban → auction handoff → button owner → reply context →
        # chat tracker → maintenance → Rookie membership gate → handlers.

        # ── Reply-context middleware (group=-50, runs before outbound replies) ──
        # Refreshing the sender's stored username/name is a *blocking* DB round
        # trip. Running it on every single update (every button tap, every
        # message) serialises the asyncio event loop behind that I/O and is a
        # major source of the "buttons take forever" lag under load. Usernames
        # rarely change, so throttle the sync per user with a small TTL cache:
        # the first interaction syncs, subsequent ones within the window skip the
        # DB entirely. Command handlers that need a *fresh* reply/mention target
        # still resolve it themselves (see resolve_command_target).
        user_sync_ttl = float(os.getenv("USER_SYNC_TTL_SECONDS", "300"))
        user_sync_cache = {}

        async def _bind_reply_context(update, context):
            bind_reply_context(update)
            bind_button_owner_context(update)
            user = getattr(update, "effective_user", None)
            now = time.monotonic()
            if user is not None:
                last = user_sync_cache.get(user.id)
                if last is not None and now - last < user_sync_ttl:
                    return  # synced recently — skip the blocking DB write
            # The user sync is a blocking DB write. Run it in a worker thread so
            # it never freezes the event loop (and every other update queued on
            # it) while waiting on the database round-trip.
            def _do_user_sync():
                session = get_session()
                try:
                    sync_update_users(session, update)
                    session.commit()
                except Exception:
                    session.rollback()
                    raise
                finally:
                    session.close()
            try:
                await asyncio.to_thread(_do_user_sync)
                if user is not None:
                    user_sync_cache[user.id] = now
                    # Opportunistic prune so the cache can't grow without
                    # bound on a long-running, high-traffic bot.
                    if len(user_sync_cache) > 10000:
                        cutoff = now - user_sync_ttl
                        for uid in [u for u, ts in user_sync_cache.items()
                                    if ts < cutoff]:
                            user_sync_cache.pop(uid, None)
            except Exception:
                logger.exception("Failed to sync Telegram user details")
        app.add_handler(TypeHandler(_TGUpdate, _bind_reply_context), group=-50)

        # ── Button-owner guard (group=-60, before callbacks) ──
        app.add_handler(TypeHandler(_TGUpdate, button_access_guard), group=-60)

        # A dedicated auction bot may share this database. Hand commands and
        # callbacks off before any game gates or mutation handlers run.
        from services.auction_bot_handoff import register_main_auction_handoff
        register_main_auction_handoff(app)

        # Tournament stats are answered by the Stats HQ bot. While it runs, the
        # main bot stays quiet or links to it, and answers only if it can't.
        from services.stats_hub.shared_commands import register_main_bot
        register_main_bot(app)

        # ── Chat-tracker middleware (group=-40) ──
        async def _track_chat(update, context):
            if _is_storage_only_command(update):
                return
            try:
                from services.chat_tracker import (
                    record_chat, record_chat_member_async)
                record_chat(update)
                # Learns which managers are in this group — /owners reads it.
                # Decides on the loop (a dict lookup on all but a handful of
                # updates) and does the rare write in a worker thread, so a
                # slow database round trip can't stall the update queue.
                await record_chat_member_async(update)
            except Exception:
                pass
        app.add_handler(TypeHandler(_TGUpdate, _track_chat), group=-40)

        # ── Community Arena activity middleware (group=-39) ──
        # Chat XP + inactivity tracking for the Official GC only. Cheap: a fast
        # in-memory path handles the vast majority of messages with no DB cost,
        # and everything here is best-effort so it can never block gameplay.
        async def _community_activity(update, context):
            try:
                from services import community_config_service as _C
                if not _C.is_enabled():
                    return
                from services.gc_gate import official_group_id as _ogid
                gid = _ogid()
                chat = getattr(update, "effective_chat", None)
                if gid is None or chat is None or getattr(chat, "id", None) != gid:
                    return
                user = getattr(update, "effective_user", None)
                # Only genuine NEW messages count — not callback queries or
                # edited messages (both of which surface via effective_message).
                msg = getattr(update, "message", None)
                if (user is None or getattr(user, "is_bot", False) or msg is None
                        or getattr(update, "callback_query", None) is not None):
                    return
                from services import community_game_service as _G
                from services import community_scheduler as _S
                from services import community_chat_service as _CC
                text = getattr(msg, "text", None) or ""
                is_cmd = text.lstrip().startswith("/")
                active = _G.has_active_game(chat.id)
                # Genuine human conversation feeds the inactivity timer.
                if (text and not is_cmd and not active
                        and not getattr(msg, "forward_origin", None)
                        and not getattr(msg, "forward_date", None)):
                    _S.note_human_activity(chat.id)
                # Chat XP (service applies all eligibility + throttles).
                await _CC.maybe_award_chat_xp(
                    update, tg_user_id=user.id, chat_id=chat.id,
                    config=_C.get_config())
            except Exception:
                pass
        app.add_handler(TypeHandler(_TGUpdate, _community_activity), group=-39)

        # ── Maintenance middleware (group=-30) ──
        async def _maintenance_check(update, context):
            if _is_storage_only_command(update):
                return
            try:
                from services.maintenance_service import (
                    should_block_update, get_maintenance_message,
                    should_reply_with_maintenance,
                )
                if not should_block_update(update):
                    return
                # Blocked — reply only to commands. Non-command group chatter
                # is stopped silently to avoid spamming every message during
                # maintenance mode.
                if should_reply_with_maintenance(
                    update, getattr(context.bot, "username", None)
                ):
                    try:
                        text = get_maintenance_message()
                        if update.message:
                            await update.message.reply_text(text, parse_mode="HTML")
                        elif update.callback_query:
                            # Shouldn't reach here since callbacks bypass, but defensive
                            await update.callback_query.answer(
                                "Bot under maintenance", show_alert=True)
                    except Exception:
                        pass
                raise ApplicationHandlerStop
            except ApplicationHandlerStop:
                raise
            except Exception:
                logger.exception("Maintenance check failed (non-fatal)")
        app.add_handler(TypeHandler(_TGUpdate, _maintenance_check), group=-30)

        # ── Ban guard (group=-90, before every replying/mutating handler) ──
        async def _ban_check(update, context):
            from services.ban_guard import check_ban
            needs_debut = await check_ban(update, context)

            # Admin "Reset user": everything but the doorway commands points
            # the player back to /debut (services/user_reset_service.py).
            if needs_debut:
                from services import user_reset_service
                bot_username = getattr(context.bot, "username", None)
                if not user_reset_service.should_block_update(update, bot_username):
                    return
                try:
                    if update.callback_query:
                        await update.callback_query.answer(
                            user_reset_service.RESET_ALERT, show_alert=True)
                    elif update.message:
                        await update.message.reply_text(
                            user_reset_service.RESET_NOTICE, parse_mode="HTML")
                except Exception:
                    pass
                raise ApplicationHandlerStop
        app.add_handler(TypeHandler(_TGUpdate, _ban_check), group=-90)

        # Focus guard blocks spectator messages before game handlers.
        from handlers.match_focus import focus_guard, focus_command_route
        app.add_handler(TypeHandler(_TGUpdate, focus_guard), group=-95, )
        app.add_handler(CommandHandler(["matchfocus", "tfocus"], focus_command_route), group=-16)

        # Gameplay-only gate, after bans and before membership/command routing.
        # Shared tournament/casual buttons are classified from server state.
        from services.tournament_only_guard import tournament_only_guard
        app.add_handler(TypeHandler(_TGUpdate, tournament_only_guard), group=-15)

        # ── Rookie membership gate (group=-10, last middleware) ──
        # While Rookie mode is ON, only members (any tier — Rookie and up) may
        # use the bot; everyone else gets the upsell and nothing else, apart
        # from the doorway commands in services/rookie_gate.py. Runs LAST of
        # the middleware so "the bot is down" and "you are banned" still win
        # over "you need a membership".
        #
        # The tier lookup is a blocking DB read, so it is cached per user for a
        # short window (a freshly activated membership therefore unlocks the
        # bot within one TTL, without a bot restart) and skipped entirely —
        # zero DB cost — whenever Rookie mode is off.
        rookie_cache_ttl = float(os.getenv("ROOKIE_CACHE_TTL_SECONDS", "30"))
        rookie_cache = {}

        async def _rookie_check(update, context):
            if _is_storage_only_command(update):
                return
            try:
                from services import rookie_gate
                if not rookie_gate.is_rookie_mode_active():
                    return
                user = update.effective_user
                if not user:
                    return

                now = time.monotonic()
                cached = rookie_cache.get(user.id)
                if cached and now - cached[0] < rookie_cache_ttl:
                    has_membership, has_account = cached[1], cached[2]
                else:
                    def _query_access():
                        from database import get_session as _gs
                        from models import User as _User
                        s = _gs()
                        try:
                            u = (s.query(_User)
                                 .filter(_User.telegram_id == user.id)
                                 .first())
                            return rookie_gate.has_access(u), u is not None
                        finally:
                            s.close()
                    has_membership, has_account = await asyncio.to_thread(
                        _query_access)
                    rookie_cache[user.id] = (now, has_membership, has_account)
                    if len(rookie_cache) > 10000:
                        cutoff = now - rookie_cache_ttl
                        for uid in [u for u, entry in rookie_cache.items()
                                    if entry[0] < cutoff]:
                            rookie_cache.pop(uid, None)

                # A fresh debutant typing their referral code is still inside
                # the /debut flow the gate just let through — don't swallow it.
                user_data = getattr(context, "user_data", None) or {}
                allow_text = bool(user_data.get("awaiting_referral_code"))

                bot_username = getattr(context.bot, "username", None)
                if not rookie_gate.should_block_update(
                        update, has_membership=has_membership,
                        bot_username=bot_username, allow_text=allow_text):
                    return

                if rookie_gate.should_reply(update, bot_username):
                    try:
                        if update.callback_query:
                            await update.callback_query.answer(
                                rookie_gate.rookie_required_alert(),
                                show_alert=True)
                        elif update.message:
                            await update.message.reply_text(
                                rookie_gate.rookie_required_message(
                                    is_new_user=not has_account),
                                parse_mode="HTML")
                    except Exception:
                        pass
                raise ApplicationHandlerStop
            except ApplicationHandlerStop:
                raise
            except Exception:
                # Never let a broken gate take the whole bot down with it.
                logger.exception("Rookie gate failed (non-fatal)")
        app.add_handler(TypeHandler(_TGUpdate, _rookie_check), group=-10)

        # ── Last-seen tracker (group=-45) ──
        # Stamps User.last_seen_at at most once an hour per user, off the event
        # loop. The comeback job (services/comeback_service.py) reads it to find
        # who has gone quiet, and it clears a stale dm_blocked flag: someone
        # talking to the bot has evidently unblocked it.
        _seen_mem = {}
        _SEEN_EVERY = 3600

        async def _touch_last_seen(update, context):
            try:
                user = update.effective_user
                if not user or user.is_bot:
                    return
                now = time.monotonic()
                if now - _seen_mem.get(user.id, -_SEEN_EVERY) < _SEEN_EVERY:
                    return
                _seen_mem[user.id] = now
                if len(_seen_mem) > 50000:
                    _seen_mem.clear()
                from services.comeback_service import touch_last_seen
                asyncio.get_running_loop().run_in_executor(
                    None, touch_last_seen, user.id)
            except Exception:
                pass
        app.add_handler(TypeHandler(_TGUpdate, _touch_last_seen), group=-45)

        # ── Official GC join gate (group=-12, just before the Rookie gate) ──
        # While "Force Official GC join" is ON, every command and button is
        # locked until the user joins the Official GC; doorway commands
        # (/start, /debut, /help…) stay open — see services/gc_gate.py.
        # Membership is cached per user: members for GC_CACHE_TTL_SECONDS
        # (10 min), non-members for 30 s so a fresh join unlocks quickly even
        # without the "I've joined" button. A failed lookup fails OPEN.
        gc_member_ttl = float(os.getenv("GC_CACHE_TTL_SECONDS", "600"))
        gc_nonmember_ttl = 30.0
        gc_cache = {}
        app.bot_data["gc_member_cache"] = gc_cache

        async def _gc_check(update, context):
            if _is_storage_only_command(update):
                return
            try:
                from services import gc_gate
                from services.config_service import get_config
                cfg = get_config()
                if not gc_gate.is_gc_gate_active(cfg):
                    return
                user_data = getattr(context, "user_data", None) or {}
                allow_text = bool(user_data.get("awaiting_referral_code"))
                bot_username = getattr(context.bot, "username", None)
                if not gc_gate.needs_check(update, bot_username=bot_username,
                                           cfg=cfg, allow_text=allow_text):
                    return

                user = update.effective_user
                now = time.monotonic()
                cached = gc_cache.get(user.id)
                if cached and now < cached[0]:
                    is_member = cached[1]
                else:
                    is_member = await gc_gate.check_membership(
                        context.bot, gc_gate.official_group_id(cfg), user.id)
                    if is_member is not None:
                        ttl = gc_member_ttl if is_member else gc_nonmember_ttl
                        gc_cache[user.id] = (now + ttl, is_member)
                        if len(gc_cache) > 20000:
                            for uid in [u for u, e in gc_cache.items() if e[0] < now]:
                                gc_cache.pop(uid, None)
                if not gc_gate.should_block_update(
                        update, is_member=is_member, bot_username=bot_username,
                        cfg=cfg, allow_text=allow_text):
                    return

                if gc_gate.should_reply(update, bot_username):
                    try:
                        if update.callback_query:
                            await update.callback_query.answer(
                                gc_gate.join_required_alert(), show_alert=True)
                        elif update.message:
                            await update.message.reply_text(
                                gc_gate.join_required_message(
                                    cfg, first_name=user.first_name),
                                parse_mode="HTML",
                                reply_markup=gc_gate.join_keyboard(cfg),
                                disable_web_page_preview=True)
                    except Exception:
                        pass
                raise ApplicationHandlerStop
            except ApplicationHandlerStop:
                raise
            except Exception:
                logger.exception("Official GC gate failed (non-fatal)")
        app.add_handler(TypeHandler(_TGUpdate, _gc_check), group=-12)

        # Record process start time for /botstatus uptime reporting.
        from datetime import datetime as _dt_now
        app.bot_data["bot_start_time"] = _dt_now.utcnow()

        # ── Command handlers ─────────────────────────────────────────
        # ── Core commands + short aliases ────────────────────────────
        from handlers.botstatus import botstatus_handler
        register_live_event_handlers(app)
        from handlers.competition_universe import register as register_competition_universe
        register_competition_universe(app)
        from handlers.cmu_gpt import register as register_cmu_gpt
        register_cmu_gpt(app)
        app.add_handler(CommandHandler(["botstatus", "bstatus", "ping"], botstatus_handler))
        app.add_handler(CommandHandler(["start", "s"], start_handler))
        app.add_handler(CommandHandler(["debut", "d"], debut_handler))
        app.add_handler(CommandHandler(["commands", "cmds"], commands_handler))
        app.add_handler(CallbackQueryHandler(gcjoin_check_callback,
                                             pattern=r"^gcjoin_check$"))
        app.add_handler(CallbackQueryHandler(onboarding_callback,
                                             pattern=r"^onb_"))
        app.add_handler(CallbackQueryHandler(comeback_claim_callback,
                                             pattern=r"^comeback_claim_\d+$"))
        app.add_handler(CommandHandler(["claim", "c"], claim_handler))
        app.add_handler(CommandHandler(["gspin", "gs"], gspin_handler))
        app.add_handler(CommandHandler(["daily", "dl"], daily_handler))
        app.add_handler(CommandHandler(["myroster", "mr", "roster"], myroster_handler))
        app.add_handler(CommandHandler(["playerinfo", "pi", "info"], playerinfo_handler))
        app.add_handler(CallbackQueryHandler(player_version_callback, pattern=r"^plv_"))
        app.add_handler(CommandHandler(["releasepl", "release", "rel"], releasepl_handler))
        app.add_handler(CommandHandler(["releasemultiple", "relm", "rm"], releasemultiple_handler))
        app.add_handler(CommandHandler(["trade", "tr"], trade_handler))
        app.add_handler(CommandHandler(["playingxi", "pxi", "xi"], playingxi_handler))
        app.add_handler(CommandHandler(["ximage", "xiimg", "xipic"], ximage_handler))
        app.add_handler(CommandHandler(
            ["cmuchem", "cmuchemistry", "chem", "chemistry"], cmuchem_handler))
        app.add_handler(CommandHandler(["autobuild", "ab", "best11"], autobuild_handler))
        app.add_handler(CommandHandler(["swapplayers", "swappl", "swap"], swapplayers_handler))
        # /setbo, /sbo — set your own batting order (roster slots 1-11). The
        # order saved here is what /letsplay and the Mini App XI screen use.
        # DM-only: an eleven-line order posted into a group is pure noise.
        app.add_handler(CommandHandler(
            ["setbo", "sbo", "battingorder", "bo"],
            dm_only("setbo", setbo_handler)))
        app.add_handler(CommandHandler(["setcaptain", "captain", "cap"], setcaptain_handler))
        app.add_handler(CommandHandler(["searchpl", "search", "sp"], searchpl_handler))
        app.add_handler(CommandHandler(["searchovr", "so"], searchovr_handler))
        app.add_handler(CallbackQueryHandler(searchpl_page_callback, pattern=r"^spl_"))
        app.add_handler(CallbackQueryHandler(searchovr_page_callback, pattern=r"^sovr_"))
        app.add_handler(CallbackQueryHandler(search_cancel_callback, pattern=r"^searchcancel_"))
        app.add_handler(CallbackQueryHandler(noop_callback, pattern=r"^noop$"))
        app.add_handler(CallbackQueryHandler(giveaway_join_callback, pattern=r"^gwjoin_"))
        app.add_handler(CommandHandler(["giveaway", "giveaways", "gw"], giveaway_command))
        app.add_handler(CommandHandler(["buypl", "buy", "b"], buypl_handler))
        app.add_handler(CommandHandler(["teamname", "tn"], teamname_handler))
        # Both spellings, because half the world types "color".
        app.add_handler(CommandHandler(
            ["setteamcolour", "setteamcolor", "teamcolour", "teamcolor"],
            teamcolour_handler))
        app.add_handler(CommandHandler(["purse", "p"], purse_handler))
        # The stat readouts all answer in DM — a group full of managers pulling
        # career cards buried every match and lobby under them. In a group each
        # posts one deep-link notice that replays the command in the DM.
        app.add_handler(CommandHandler(
            ["stats", "st"], dm_only("stats", stats_handler)))
        # 🥇 ODI / ◀ Short formats — the same record, the other format. Long
        # innings live in their own table, so one card carries both rather
        # than a player having to know a second command.
        from handlers.team import stats_format_callback
        app.add_handler(CallbackQueryHandler(stats_format_callback,
                                             pattern=r"^stfmt_"))
        # /gstats — the same career record summed over every owner and match
        # type, paged edition by edition, with a 👥 Owners flip;
        # /owners — who is holding the card, group first (trade finder). That
        # one stays in the group: naming the people around you is its point.
        app.add_handler(CommandHandler(
            ["gstats", "globalstats"], dm_only("gstats", gstats_handler)))
        # /odistats — the long-format career, kept in its own table because an
        # innings of 21 overs or more is played under ODI rules and never
        # mixed into the short-format record. See handlers/odistats.py.
        # /odistats and /odirecords answer where they are typed. Both player
        # slash menus are at Telegram's 100-command ceiling, so neither is
        # published there (see tests/test_bot_menu_commands.py's
        # UNPUBLISHED_ON_PURPOSE); they are reached from the 🥇 ODI button on
        # /stats and /gstats, from /commands, and from BOT_COMMANDS.md.
        app.add_handler(CommandHandler(
            ["odistats", "odistat", "statsodi"], odistats_handler))
        # /odirecords — the long-format leaderboards. Seven boards behind one
        # row of buttons; see handlers/odirecords.py. Stays in the group: a
        # leaderboard is for the group to read, like /leaderboard.
        app.add_handler(CommandHandler(
            ["odirecords", "odilb", "odileaderboard"], odirecords_handler))
        app.add_handler(CallbackQueryHandler(odirecords_callback,
                                             pattern=r"^odirec_"))
        app.add_handler(CallbackQueryHandler(gstats_page_callback,
                                             pattern=r"^gstpg_"))
        app.add_handler(CallbackQueryHandler(gstats_owners_callback,
                                             pattern=r"^gstow_"))
        # 🥇 ODI — the same card, showing the long-format record instead.
        app.add_handler(CallbackQueryHandler(gstats_odi_callback,
                                             pattern=r"^gstodi_"))
        app.add_handler(CallbackQueryHandler(gstats_close_callback,
                                             pattern=r"^gstcl_"))
        app.add_handler(CommandHandler(
            ["owners", "ownedby", "whoowns"], owners_handler))
        app.add_handler(CallbackQueryHandler(owners_page_callback, pattern=r"^own_"))
        app.add_handler(CommandHandler(
            "statscl", dm_only("statscl", statscl_handler)))
        app.add_handler(CommandHandler("statstour", statstour_handler))
        app.add_handler(CallbackQueryHandler(statstour_callback, pattern=r"^stour_"))
        app.add_handler(CommandHandler("tvs", tvs_handler))
        app.add_handler(CommandHandler("svs", svs_handler))
        app.add_handler(CommandHandler("th2h", th2h_handler))
        app.add_handler(CommandHandler(["frivalry", "frh2h"], frivalry_handler))
        app.add_handler(CommandHandler("tournamentstats", tournamentstats_handler))
        app.add_handler(CommandHandler("tpotm", tpotm_handler))
        app.add_handler(CommandHandler("fieldingstats", fieldingstats_handler))
        from handlers.tournament_evidence import tourevidence_handler
        app.add_handler(CommandHandler("tourevidence", tourevidence_handler))
        app.add_handler(CallbackQueryHandler(tournamentstats_callback, pattern=r"^tstat_"))
        # 🏟 League Seasons: every season of a competition, its champions and
        # its players' stats (services/league_season_service.py).
        from handlers.league_seasons import seasons_handler, seasons_callback
        app.add_handler(CommandHandler("seasons", seasons_handler))
        from handlers.stats_website import stats_website_handler
        app.add_handler(CommandHandler(["cricinfo", "statsweb", "recordsweb"], stats_website_handler))
        app.add_handler(CallbackQueryHandler(seasons_callback, pattern=r"^ls_"))

        # ── Challenge League Tournament: the public follow-along views ──
        # Read-only. Starting a match is still the league's own gated tournament
        # command; these only show the table, the schedule and the field. The
        # ``ctv_`` callback prefix is outside the ``cl_`` namespace the Challenge
        # League match callbacks own.
        from handlers.cl_tournament import (
            ctour_handler, cttable_handler, ctfixtures_handler,
            ctteams_handler, ctinjuries_handler, ct_view_callback,
            clsd_handler, clsd_pick_callback,
            teamtourstats_handler, teamtourstats_pick_callback,
            teamowner_handler, tagteam_handler,
        )
        # Deliberately absent from BOT_MENU_COMMANDS: both slash menus are at
        # Telegram's 100-command-per-scope ceiling, and pushing one over silently
        # truncates somebody else's command off the tail. They are advertised in
        # /help, from the tournament hub's own buttons, and by whatever alias a
        # league sets as its ``fixtures_command``.
        app.add_handler(CommandHandler(["ctour", "ctournament"], ctour_handler))
        app.add_handler(CommandHandler(["cttable", "ctpoints"], cttable_handler))
        from handlers.tournament_nrr import tnrr_handler
        app.add_handler(CommandHandler("tnrr", tnrr_handler))
        from handlers.qualification_race import ctqual_handler, ctqual_callback
        app.add_handler(CommandHandler("ctqual", ctqual_handler))
        app.add_handler(CallbackQueryHandler(ctqual_callback, pattern=r"^ctq:"))
        from handlers.live_match_centre import livematch_handler
        app.add_handler(CommandHandler("livematch", livematch_handler))
        app.add_handler(CommandHandler(["ctfixtures", "ctfix"], ctfixtures_handler))
        app.add_handler(CommandHandler("ctteams", ctteams_handler))
        from handlers.challenge_squad import clsquad_handler, clsquad_callback
        app.add_handler(CommandHandler(["clsquad", "csquad", "ctsquad"], clsquad_handler))
        app.add_handler(CallbackQueryHandler(clsquad_callback, pattern=r"^clsq_"))
        app.add_handler(CommandHandler(["ctinjuries", "ctinjury"],
                                       ctinjuries_handler))
        from handlers.tournament_professionalism import ctactivity_handler, ctfitness_handler, ctstrict_handler
        app.add_handler(CommandHandler("ctactivity", ctactivity_handler))
        from handlers.tournament_today import cttoday_handler, cttoday_callback
        app.add_handler(CommandHandler("cttoday", cttoday_handler))
        from handlers.tournament_daily_schedule import ctschedule_handler
        app.add_handler(CommandHandler("ctschedule", ctschedule_handler))
        app.add_handler(CallbackQueryHandler(cttoday_callback, pattern=r"^ctd:"))
        from handlers.warmups import warmup_handler, warmup_callback
        app.add_handler(CommandHandler(["warmup", "warmups"], warmup_handler))
        app.add_handler(CallbackQueryHandler(warmup_callback, pattern=r"^wu:"))
        app.add_handler(CommandHandler("ctfitness", ctfitness_handler))
        app.add_handler(CommandHandler("ctstrict", ctstrict_handler))
        from handlers.tournament_strict_panel import strict_panel_callback
        app.add_handler(CallbackQueryHandler(strict_panel_callback, pattern=r"^cts:"))
        app.add_handler(CallbackQueryHandler(ct_view_callback, pattern=r"^ctv_"))
        from handlers.t20_championship import fixture_page_callback, today_handler
        from handlers.t20_championship import leaderboard_callback as wt20_leaderboard_callback
        app.add_handler(CommandHandler("wtctoday", today_handler))
        app.add_handler(CallbackQueryHandler(fixture_page_callback, pattern=r"^wt20f:"))
        app.add_handler(CallbackQueryHandler(wt20_leaderboard_callback, pattern=r"^wt20s:"))
        # /clsd <TEAM NAME> — one team's schedule: where they stand, their form,
        # what they play next and every result so far. Takes the team NAME (not
        # ownership) so a captain can scout the side they are about to face, and
        # it reads the live Lets Play tournament too when no Challenge League one
        # is running. ``ctsd_`` is its own callback prefix because the ``ctv_``
        # handler reads everything after the first underscore as a view name.
        app.add_handler(CommandHandler(
            ["clsd", "clschedule", "ctsd"], clsd_handler))
        app.add_handler(CallbackQueryHandler(clsd_pick_callback,
                                             pattern=r"^ctsd_"))

        # /teamowner [TEAM NAME] — who owns and co-owns each team. Names are
        # printed as plain text (no ``@``), so nobody listed gets pinged.
        app.add_handler(CommandHandler(
            ["teamowner", "teamowners", "towner"], teamowner_handler))
        app.add_handler(CommandHandler("tagteam", tagteam_handler))

        # ── /teamtourstats — one team's tournament by the numbers ──
        # /tournamentstats ranks players across the whole competition and /clsd
        # shows a team's fixtures; this is the card a team opens about itself:
        # standing and form, what it scores and concedes, its best and worst
        # days with the bat, and which of its own players are carrying it. No
        # name needed — it defaults to the team the viewer runs.
        app.add_handler(CommandHandler(
            ["teamtourstats", "teamstour", "myteamstats", "tts"],
            teamtourstats_handler))
        app.add_handler(CallbackQueryHandler(teamtourstats_pick_callback,
                                             pattern=r"^ctts_"))

        # ── /mvp — Most Valuable Player across the whole tournament ──
        # The one board that ranks a tournament rather than one column of it:
        # batting, bowling, wins and Player of the Match awards in a single
        # impact-point total, with Overall / Batting / Bowling tabs. Reads the
        # live Lets Play tournament too when no Challenge League one is running.
        from handlers.tournament_mvp import mvp_handler, mvp_callback
        app.add_handler(CommandHandler(
            ["mvp", "tourmvp", "ctmvp"], mvp_handler))
        app.add_handler(CallbackQueryHandler(mvp_callback, pattern=r"^mvp_"))

        # ── /remindmatch — nudge two teams to play what they still owe ──
        # Posts in the chat it was run in AND DMs every owner/co-owner of both
        # sides. Bot admins only, on every alias and on the buttons too: making
        # the bot tag people and DM them is not a capability to hand to whoever
        # can type. Always previews first — tagging a dozen people is not a
        # thing to do by typo — and a reminded fixture goes quiet for 12 hours.
        from handlers.match_reminders import (
            remindmatch_handler, remindmatch_callback,
        )
        app.add_handler(CommandHandler(
            ["remindmatch", "remindmatches", "matchreminder", "nudge"],
            remindmatch_handler))
        app.add_handler(CallbackQueryHandler(remindmatch_callback,
                                             pattern=r"^mrem_"))
        from handlers.t20_match_reminders import matchremind_callback, matchremind_handler
        app.add_handler(CommandHandler("matchremind", matchremind_handler))
        app.add_handler(CallbackQueryHandler(matchremind_callback, pattern=r"^wt20r:"))
        app.add_handler(CommandHandler(["cmuleaderboard", "leaderboard", "lb", "top"], leaderboard_handler))
        app.add_handler(CommandHandler(["myprofile", "profile", "me"], myprofile_handler))
        app.add_handler(CommandHandler(["playmatch", "pm", "match"], playmatch_handler))
        app.add_handler(CommandHandler("wpm", wpm_handler))
        app.add_handler(CommandHandler(["sim", "simmatch"], sim_handler))
        app.add_handler(CommandHandler(["rsim", "resetsim"], rsim_handler))
        app.add_handler(CommandHandler("testwpm", testwpm_handler))
        app.add_handler(CommandHandler(["endmatch", "em"], endmatch_handler))
        app.add_handler(CommandHandler(["clearmatches", "clearmatch"], clearmatches_handler))
        from handlers.match_control import (
            clear_callback, undoclear_handler, history_handler, access_handler,
        )
        app.add_handler(CallbackQueryHandler(clear_callback, pattern=r"^mctrl_(yes|no)_"))
        app.add_handler(CommandHandler("undoclear", undoclear_handler))
        app.add_handler(CommandHandler("controlhistory", history_handler))
        app.add_handler(CommandHandler("controlaccess", access_handler))
        app.add_handler(CommandHandler(["removematch", "rmatch", "kickmatch"], removematch_handler))
        app.add_handler(CommandHandler(["resume", "r"], resume_handler))
        app.add_handler(CommandHandler(["lastmatch", "lm"], lastmatch_handler))
        # Re-sends the archived scorecard images of the chat's last match. Not
        # in BOT_MENU_COMMANDS: both player scopes sit AT Telegram's 100-command
        # ceiling, so an entry here would cost an existing command its slot. It
        # is advertised in /help, /matchhelp and under every match result.
        app.add_handler(CommandHandler(
            ["lastscorecard", "lsc", "scorecard"], lastscorecard_handler))
        app.add_handler(CommandHandler(
            ["recentmatches", "recent", "matches"],
            dm_only("recentmatches", recentmatches_handler)))
        app.add_handler(CommandHandler(["h2h", "headtohead"], h2h_handler))
        # ── Ranked ladder, rivalries, Hall of Fame ──
        # Not in BOT_MENU_COMMANDS: both slash menus sit at Telegram's
        # 100-command ceiling. Documented in BOT_COMMANDS.md.
        from handlers.ranked import rank_handler, ranked_handler, rivalry_handler
        from handlers.halloffame import halloffame_handler, halloffame_callback
        app.add_handler(CommandHandler(["rank", "myrank", "elo"], rank_handler))
        app.add_handler(CommandHandler(["ranked", "ladder", "rladder"], ranked_handler))
        app.add_handler(CommandHandler(["rivalry", "rivalries", "rival"], rivalry_handler))
        app.add_handler(CommandHandler(["halloffame", "hof", "records"],
                                       halloffame_handler))
        app.add_handler(CallbackQueryHandler(halloffame_callback, pattern=r"^hof_"))
        app.add_handler(CommandHandler(["matchinfo", "mi"], info_handler))

        # ── User feedback ────────────────────────────────────────────
        app.add_handler(CommandHandler("report", report_handler))

        # ── Coins → Gems conversion ──────────────────────────────────
        app.add_handler(CommandHandler(["coins2gems", "c2g"], coins2gems_handler))
        app.add_handler(CallbackQueryHandler(coins2gems_callback, pattern=r"^c2g:"))

        # ── Owner-only subscription grant (hidden from menu) ─────────
        app.add_handler(CommandHandler("grant", grant_handler))
        app.add_handler(CommandHandler("givepack", givepack_handler))

        # Account moderation: five active warnings trigger the existing ban guard.
        app.add_handler(CommandHandler("cmuwarn", cmuwarn_handler))
        app.add_handler(CommandHandler("cmuunwarn", cmuunwarn_handler))
        app.add_handler(CommandHandler("cmuwarns", cmuwarns_handler))

        # ── CMU Shop image gallery ───────────────────────────────────
        # PTB requires lowercase command names and lowercases incoming ones
        # before matching, so "cmushop" also handles a user typing /CMUshop.
        app.add_handler(CommandHandler("cmushop", cmushop_handler))
        app.add_handler(CallbackQueryHandler(cmushop_callback, pattern=r"^cmushop:"))

        # ── Career Player creation + management ──────────────────────
        # One owner drives the whole wizard, so the callbacks deliberately stay
        # OUT of services.button_access.SHARED_CALLBACK_PREFIXES.
        app.add_handler(CommandHandler(["cmucareer", "career"], cmucareer_handler))
        app.add_handler(CallbackQueryHandler(cmucareer_callback,
                                             pattern=r"^cmucareer:"))
        # Name/country changes for an existing career card. Same single-owner
        # rule, so cmuchg: also stays out of SHARED_CALLBACK_PREFIXES.
        from handlers.career_change import (cmuchange_handler,
                                            cmuchange_callback,
                                            career_name_text)
        app.add_handler(CommandHandler(["cmuchange", "careerchange"],
                                       cmuchange_handler))
        app.add_handler(CallbackQueryHandler(cmuchange_callback,
                                             pattern=r"^cmuchg:"))
        # The typed custom name arrives as an ordinary message. Own group (8)
        # so it can never starve the other text handlers, and it returns on a
        # dictionary miss for every user who hasn't asked to type one.
        from telegram.ext import MessageHandler as _ChgMsgHandler
        from telegram.ext import filters as _chg_filters
        app.add_handler(_ChgMsgHandler(
            _chg_filters.TEXT & ~_chg_filters.COMMAND, career_name_text), group=8)

        # ── Team logos (/setteamlogo) + the admin approval queue ─────
        from handlers.team_logo import (setteamlogo_handler, logoqueue_handler,
                                        logounhold_handler, previewsummary_handler,
                                        team_logo_callback, team_logo_message)
        app.add_handler(CommandHandler(["setteamlogo", "teamlogo"],
                                       setteamlogo_handler))
        app.add_handler(CommandHandler("logoqueue", logoqueue_handler))
        app.add_handler(CommandHandler("logounhold", logounhold_handler))
        app.add_handler(CommandHandler("previewsummary", previewsummary_handler))
        app.add_handler(CallbackQueryHandler(team_logo_callback,
                                             pattern=r"^tlogo:"))
        from handlers import own_pictures as _own_pictures
        app.add_handler(CallbackQueryHandler(_own_pictures.pressed, pattern=_own_pictures.PATTERN))
        # Serves two awaited inputs, both in a DM: the owner's image and an
        # admin's typed rejection reason. Own group (9) so it stays purely
        # additive, and it returns on a miss for everyone who asked for
        # neither.
        from telegram.ext import MessageHandler as _TlMsgHandler
        from telegram.ext import filters as _tl_filters
        app.add_handler(_TlMsgHandler(
            (_tl_filters.PHOTO | _tl_filters.Document.IMAGE | _tl_filters.TEXT)
            & _tl_filters.ChatType.PRIVATE,
            team_logo_message,
        ), group=9)
        logger.info("Registered /setteamlogo + /logoqueue handlers")

        # ── CMU News: admin review of player-submitted stories ───────
        from handlers.news import news_callback, newsqueue_handler
        app.add_handler(CommandHandler("newsqueue", newsqueue_handler))
        app.add_handler(CallbackQueryHandler(news_callback, pattern=r"^news:"))

        # ── Who reviews team logos + CMU News ────────────────────────
        # One command (list / add / remove) and kept out of the admin menu,
        # which is already at Telegram's per-scope ceiling.
        from handlers.approval_reviewers import approvers_handler
        app.add_handler(CommandHandler("approvers", approvers_handler))

        # ── Admin reply-forward broadcasts ───────────────────────────
        app.add_handler(CommandHandler("frwd", frwd_handler))
        app.add_handler(CommandHandler("frwd_chnl", frwd_chnl_handler))
        app.add_handler(CommandHandler("frwd_grp", frwd_grp_handler))
        app.add_handler(CommandHandler("frwd_prvt", frwd_prvt_handler))
        # Buffer album (media-group) parts admins send to the bot DM so the
        # forward commands can copy every image, not just the replied one.
        # Own group (7) so it's purely additive — PTB runs one handler per
        # group, and this must not starve other private-message handlers.
        from telegram.ext import MessageHandler as _AlbumMsgHandler
        from telegram.ext import filters as _album_filters
        app.add_handler(_AlbumMsgHandler(
            (_album_filters.PHOTO | _album_filters.VIDEO | _album_filters.Document.ALL)
            & _album_filters.ChatType.PRIVATE,
            track_album_message,
        ), group=7)

        # ── Admin: the Challenge Draft player pool ───────────────────
        from handlers.cdraft_admin import cdraftset_handler
        app.add_handler(CommandHandler("cdraftset", cdraftset_handler))

        # ── Admin: manually seed a player card file_id ───────────────
        app.add_handler(CommandHandler("setcardid", setcardid_handler))

        # ── Undo command — reverses last /buy or /release within 60s ─
        app.add_handler(CommandHandler("cmuundo", cmuundo_handler))
        logger.info("Registered /cmuundo handler (60s undo window)")

        # ── Mini App launcher ────────────────────────────────────────
        app.add_handler(CommandHandler("app", app_handler))
        logger.info("Registered /app handler (Mini App)")

        # ── 16-0 IPL Sim Mini App ────────────────────────────────────
        app.add_handler(CommandHandler(["ipl160", "16o", "iplsim"], ipl160_handler))
        # The literal "/16-0IPL" isn't a valid Telegram command (hyphen +
        # uppercase), so it never arrives as a bot_command — catch the text.
        app.add_handler(MessageHandler(
            filters.Regex(r"(?i)^/16-0ipl\b"), ipl160_handler), group=5)
        logger.info("Registered /ipl160 handler (16-0 IPL Sim Mini App)")

        # ── Chat membership tracking ────────────────────────────────
        from services.chat_tracker import handle_chat_member_update
        app.add_handler(ChatMemberHandler(
            handle_chat_member_update,
            ChatMemberHandler.MY_CHAT_MEMBER,
        ))

        # ── Welcome new members + /ewm /dwm toggles ─────────────────
        from handlers.welcome import (
            new_member_handler, enable_welcome_handler, disable_welcome_handler,
        )
        app.add_handler(MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS, new_member_handler))
        app.add_handler(CommandHandler("ewm", enable_welcome_handler))
        app.add_handler(CommandHandler("dwm", disable_welcome_handler))

        # ── Bowl-out command ─────────────────────────────────────────
        app.add_handler(CommandHandler(["pbo", "bowlout"], pbo_handler))
        app.add_handler(CommandHandler("catch", catch_handler))
        app.add_handler(CommandHandler("bal", bal_handler))
        app.add_handler(CommandHandler("cm", challenge_handler))
        # /cdraft — Challenge Draft. Two players build an XI pick by pick from
        # the master card pool, then the match runs as a Challenge League
        # fixture (the cl_* / cipl_* callbacks below take it from the pitch on).
        from handlers.cdraft import (
            cdraft_handler, cdraft_join_callback, cdraft_cancel_callback,
            cdraft_pick_callback,
        )
        app.add_handler(CommandHandler(["cdraft", "challengedraft"], cdraft_handler))
        app.add_handler(CallbackQueryHandler(cdraft_join_callback, pattern=r"^cdj_"))
        app.add_handler(CallbackQueryHandler(cdraft_cancel_callback, pattern=r"^cdc_"))
        app.add_handler(CallbackQueryHandler(cdraft_pick_callback, pattern=r"^cdp_"))
        # /rcpl — Auction League careers in DM and a shared auction in groups.
        from handlers.auction_league import register as _register_auction_league
        _register_auction_league(app)
        # /change <out> <in> — swap a Playing XI player. Runs in group 0 (before
        # the group-1 league command regex, which safely ignores it). The router
        # serves both the Challenge League (/cm, /cipl) and /letsplay drafts.
        from handlers.letsplay import change_router as _change_router
        app.add_handler(CommandHandler("change", _change_router))
        app.add_handler(MessageHandler(
            filters.Regex(r"^/[A-Za-z0-9_]+(?:@\w+)?(?:\s|$)"),
            challenge_league_handler,
        ), group=1)
        app.add_handler(CallbackQueryHandler(challenge_accept_callback, pattern=r"^cm_accept_"))
        app.add_handler(CallbackQueryHandler(challenge_deny_callback, pattern=r"^cm_deny_"))
        app.add_handler(CallbackQueryHandler(challenge_cancel_callback, pattern=r"^cm_cancel_"))
        app.add_handler(CallbackQueryHandler(challenge_coin_callback, pattern=r"^cm_coin_"))
        app.add_handler(CallbackQueryHandler(challenge_toss_callback, pattern=r"^cm_toss_"))
        app.add_handler(CallbackQueryHandler(challenge_pick_callback, pattern=r"^cm_pick_"))
        app.add_handler(CallbackQueryHandler(challenge_team_callback, pattern=r"^cl_team_"))
        # /cipl multi — each side picks a league before its team.
        app.add_handler(CallbackQueryHandler(challenge_multi_league_callback, pattern=r"^cl_mlg_"))
        app.add_handler(CallbackQueryHandler(challenge_pitch_callback, pattern=r"^cl_pitch_"))
        app.add_handler(CallbackQueryHandler(challenge_talk_callback, pattern=r"^cl_talk_"))
        app.add_handler(CallbackQueryHandler(challenge_deny_match_callback, pattern=r"^cl_denymatch_"))
        app.add_handler(CallbackQueryHandler(challenge_team_cancel_callback, pattern=r"^cl_cancel_"))
        app.add_handler(CallbackQueryHandler(challenge_xi_callback, pattern=r"^cl_xi_"))
        app.add_handler(CallbackQueryHandler(challenge_xi_useprev_callback, pattern=r"^cl_useprev_"))
        app.add_handler(CallbackQueryHandler(challenge_xi_pick_callback, pattern=r"^cl_pick_"))
        app.add_handler(CallbackQueryHandler(challenge_xi_confirm_callback, pattern=r"^cl_confirm_"))
        app.add_handler(CallbackQueryHandler(challenge_xi_clear_callback, pattern=r"^cl_clear_"))
        app.add_handler(CallbackQueryHandler(challenge_xi_edit_callback, pattern=r"^cl_edit_"))
        app.add_handler(CallbackQueryHandler(challenge_start_match_callback, pattern=r"^cl_start_"))
        # Typed quick-select: a participant replies with 11 numbers to set their
        # XI. Own dedicated group (6) — group 2 already holds the WordChase and
        # Bluff text handlers, and PTB runs only the first matching handler per
        # group, so sharing a group would starve those games. It is an O(1)
        # no-op for any text that isn't an active XI quick-select.
        app.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            challenge_xi_quickselect,
        ), group=6)
        # Challenge League over-by-over "approach" match flow
        from handlers.cipl_play import (
            cipl_coin_callback, cipl_toss_callback, cipl_bowler_callback,
            cipl_bowlapp_callback, cipl_batapp_callback, cipl_newbat_callback,
            cipl_f50over_callback, cipl_f50bowler_callback,
            cipl_tape_callback, cipl_battingpp_callback,
            rcl_handler,
            cipl_impact_callback, cipl_impact_out_callback,
            cipl_impact_in_callback, cipl_impact_pos_callback,
            cipl_impact_cancel_callback, impact_handler,
            cipl_concussion_callback, concussion_handler,
        )
        app.add_handler(CallbackQueryHandler(cipl_coin_callback, pattern=r"^cipl_coin_"))
        app.add_handler(CallbackQueryHandler(cipl_toss_callback, pattern=r"^cipl_toss_"))
        app.add_handler(CallbackQueryHandler(cipl_bowler_callback, pattern=r"^cipl_bowler_"))
        app.add_handler(CallbackQueryHandler(cipl_bowlapp_callback, pattern=r"^cipl_bowlapp_"))
        app.add_handler(CallbackQueryHandler(cipl_batapp_callback, pattern=r"^cipl_batapp_"))
        app.add_handler(CallbackQueryHandler(cipl_newbat_callback, pattern=r"^cipl_newbat_"))
        # ISPL special overs — the 50-50 challenge, the tape-ball over and the
        # batting powerplay (services/ispl_rules.py).
        app.add_handler(CallbackQueryHandler(cipl_f50over_callback, pattern=r"^cipl_f50ov_"))
        app.add_handler(CallbackQueryHandler(cipl_f50bowler_callback, pattern=r"^cipl_f50bw_"))
        app.add_handler(CallbackQueryHandler(cipl_tape_callback, pattern=r"^cipl_tape_"))
        app.add_handler(CallbackQueryHandler(cipl_battingpp_callback, pattern=r"^cipl_bpp_"))
        # Impact Player — one swap per side, between overs or at the innings
        # break. Shared by /letsplay and every Challenge League mode, since both
        # run on the same over-by-over engine. Longer prefixes are registered
        # first: r"^cipl_imp_" cannot match "cipl_impo_", but keeping the order
        # explicit makes that intentional rather than lucky.
        app.add_handler(CallbackQueryHandler(cipl_impact_out_callback, pattern=r"^cipl_impo_"))
        app.add_handler(CallbackQueryHandler(cipl_impact_in_callback, pattern=r"^cipl_impi_"))
        app.add_handler(CallbackQueryHandler(cipl_impact_pos_callback, pattern=r"^cipl_impp_"))
        app.add_handler(CallbackQueryHandler(cipl_impact_cancel_callback, pattern=r"^cipl_impx_"))
        app.add_handler(CallbackQueryHandler(cipl_impact_callback, pattern=r"^cipl_imp_"))
        app.add_handler(CommandHandler(["impact", "ip"], impact_handler))
        # ── /3tc — 3-Team Cricket ────────────────────────────────────
        # Three captains, three innings: each team bats once while the other
        # two share the bowling, alternating overs. Played over by over on the
        # same approach engine as the Challenge League, but with its own
        # handlers so nothing two-sided has to learn about a third side.
        # Unranked in v1: no career stats, no rewards.
        from handlers.threetc import (
            threetc_handler, tc_cancel_callback, tc_join_callback,
            tc_source_callback, tc_league_callback, tc_team_callback, tc_xi_callback,
            tc_pick_callback, tc_useprev_callback, tc_clear_callback,
            tc_edit_callback, tc_confirm_callback, tc_pitch_callback,
            tc_start_callback, tc_quickselect,
        )
        from handlers.threetc_play import (
            submit_pick as tcp_submit_pick,
            next_innings_callback as tcp_next_callback,
            noop_callback as tcp_noop_callback,
            threetc_resume_handler, threetc_end_handler,
        )
        app.add_handler(CommandHandler(["3tc", "threetc", "3tcclassic"], threetc_handler))
        app.add_handler(CommandHandler(["3tcresume", "r3tc"], threetc_resume_handler))
        app.add_handler(CommandHandler(["3tcend", "end3tc"], threetc_end_handler))
        # Setup callbacks. No prefix here is a prefix of another (cancel/clear
        # and confirm share only "c"), but they are listed longest-first by
        # habit so a later addition cannot be shadowed by accident.
        app.add_handler(CallbackQueryHandler(tc_cancel_callback, pattern=r"^tc_cancel_"))
        app.add_handler(CallbackQueryHandler(tc_confirm_callback, pattern=r"^tc_confirm_"))
        app.add_handler(CallbackQueryHandler(tc_useprev_callback, pattern=r"^tc_useprev_"))
        app.add_handler(CallbackQueryHandler(tc_league_callback, pattern=r"^tc_league_"))
        app.add_handler(CallbackQueryHandler(tc_source_callback, pattern=r"^tc_source_"))
        app.add_handler(CallbackQueryHandler(tc_clear_callback, pattern=r"^tc_clear_"))
        app.add_handler(CallbackQueryHandler(tc_pitch_callback, pattern=r"^tc_pitch_"))
        app.add_handler(CallbackQueryHandler(tc_start_callback, pattern=r"^tc_start_"))
        app.add_handler(CallbackQueryHandler(tc_team_callback, pattern=r"^tc_team_"))
        app.add_handler(CallbackQueryHandler(tc_join_callback, pattern=r"^tc_join_"))
        app.add_handler(CallbackQueryHandler(tc_pick_callback, pattern=r"^tc_pick_"))
        app.add_handler(CallbackQueryHandler(tc_edit_callback, pattern=r"^tc_edit_"))
        app.add_handler(CallbackQueryHandler(tc_xi_callback, pattern=r"^tc_xi_"))
        # Gameplay callbacks, under their own tcp_ prefix so no setup button
        # can ever be routed into the play loop (or the other way round).
        app.add_handler(CallbackQueryHandler(tcp_next_callback, pattern=r"^tcp_next_"))
        app.add_handler(CallbackQueryHandler(tcp_noop_callback, pattern=r"^tcp_noop$"))
        app.add_handler(CallbackQueryHandler(
            tcp_submit_pick,
            pattern=r"^tcp_(?:bowler|bowlapp|batapp|newbat)_"))
        # Typed eleven-number XI select, in a group of its own (12) for the
        # same reason challenge_xi_quickselect has one (6): PTB runs only the
        # first matching handler per group, so sharing would starve the other
        # text games. Group-filtered because 3TC is group-only, and an O(1)
        # no-op unless a 3TC XI picker is live in this chat.
        app.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND & filters.ChatType.GROUPS,
            tc_quickselect,
        ), group=12)
        # ── /test and /mtest — Test cricket ──────────────────────────
        # Two innings a side: five days a spell at a time (/test, /ctest), or
        # over by over (/mtest, /cmtest). The lobbies are Lets Play's and
        # /cispl's; mtx_ buttons play the match.
        from handlers.mtest import (cmtest_handler, ctest_handler, mtest_handler,
                                    test_handler)
        from handlers.mtest_play import callback as mtest_callback, declare_handler
        from handlers.mtc import (mtchonours_handler, mtcrank_handler, mtcstats_handler,
                                  mtctable_handler)
        app.add_handler(CommandHandler("test", test_handler))
        app.add_handler(CommandHandler("ctest", ctest_handler))
        app.add_handler(CommandHandler("mtest", mtest_handler))
        app.add_handler(CommandHandler("cmtest", cmtest_handler))
        app.add_handler(CommandHandler("declare", declare_handler))
        app.add_handler(CommandHandler("mtctable", mtctable_handler))
        app.add_handler(CommandHandler("mtcrank", mtcrank_handler))
        app.add_handler(CommandHandler("mtcstats", mtcstats_handler))
        app.add_handler(CommandHandler("mtchonours", mtchonours_handler))
        app.add_handler(CallbackQueryHandler(mtest_callback, pattern=r"^mtx_"))
        from handlers.live_batting import manage_handler, batting_callback
        app.add_handler(CommandHandler(
            ["managebatting", "retire", "retireout", "liveorder", "lbo"], manage_handler))
        app.add_handler(CallbackQueryHandler(batting_callback, pattern=r"^lb_"))
        app.add_handler(CallbackQueryHandler(cipl_concussion_callback, pattern=r"^cipl_cs_"))
        app.add_handler(CommandHandler(["concussion", "medicalsub"], concussion_handler))
        # /rcl — resume a stuck Challenge League match from where it left off
        app.add_handler(CommandHandler(["rcl", "resumecl"], rcl_handler))
        from handlers.tournament_recovery import recovermatch_handler, recoverfixture_handler
        app.add_handler(CommandHandler("recovermatch", recovermatch_handler))
        app.add_handler(CommandHandler("recoverfixture", recoverfixture_handler))
        from handlers.tournament_result_recovery import recoverresult_handler, recovercheck_handler
        app.add_handler(CommandHandler("recoverresult", recoverresult_handler))
        app.add_handler(CommandHandler("recovercheck", recovercheck_handler))
        from handlers.match_inspect import inspect_handler, txt_handler, html_handler, debug_handler, archive_handler, inspect_callback
        app.add_handler(CommandHandler("matchinspect", inspect_handler))
        app.add_handler(CommandHandler("matchtxt", txt_handler))
        app.add_handler(CommandHandler("matchhtml", html_handler))
        app.add_handler(CommandHandler("matchdebug", debug_handler))
        app.add_handler(CommandHandler("matcharchive", archive_handler))
        app.add_handler(CommandHandler("matchrepair", recovermatch_handler))
        app.add_handler(CallbackQueryHandler(inspect_callback, pattern=r"^mbb:"))
        from handlers.blackbox_restore import restore_handler, restore_callback
        app.add_handler(CommandHandler("blackboxrestore", restore_handler))
        app.add_handler(CallbackQueryHandler(restore_callback, pattern=r"^bbr:"))
        from handlers.match_inspect import records_handler
        app.add_handler(CommandHandler("matchrecords", records_handler))
        # Pause / save / continue a Challenge League or Lets Play match, and
        # move a live one between the chat buttons and the Mini App.
        from handlers.cipl_pause import (
            continue_handler, pause_handler, playapp_handler, playchat_handler,
            restorematch_handler, saved_callback, saved_handler,
        )
        app.add_handler(CommandHandler(["pause", "pausematch"], pause_handler))
        app.add_handler(CommandHandler(["saved", "savedmatches"], saved_handler))
        app.add_handler(CommandHandler(["continue", "unpause"], continue_handler))
        app.add_handler(CommandHandler("restorematch", restorematch_handler))
        app.add_handler(CommandHandler(["playapp", "appmode"], playapp_handler))
        app.add_handler(CommandHandler(["playchat", "chatmode"], playchat_handler))
        app.add_handler(CallbackQueryHandler(saved_callback, pattern=r"^svm_"))
        from handlers.match_handover import handover_handler, handover_callback
        app.add_handler(CommandHandler(["handover", "transfermatch"], handover_handler))
        app.add_handler(CallbackQueryHandler(handover_callback, pattern=r"^ho_"))
        # Super Over (tied /cipl, /c[league] and /letsplay matches) — interactive
        # user-vs-user, ball by ball; outcomes from the SimCricketX engine.
        from handlers.super_over import (
            so_bat_callback, so_batok_callback, so_bowl_callback,
            so_bowlok_callback, so_deliv_callback, so_len_callback,
            so_shot_callback,
        )
        from handlers.play_super_over import superover_handler, superover_invite_callback
        app.add_handler(CommandHandler(["superover", "pso"], superover_handler))
        app.add_handler(CallbackQueryHandler(superover_invite_callback, pattern=r'^sop_(accept|deny)_\d+$'))
        from handlers.super_over_squad import super_over_squad_callback
        app.add_handler(CallbackQueryHandler(super_over_squad_callback, pattern=r'^sos_(pick|ok|cancel)_'))
        app.add_handler(CallbackQueryHandler(so_batok_callback, pattern=r"^so_batok_"))
        app.add_handler(CallbackQueryHandler(so_bat_callback, pattern=r"^so_bat_"))
        app.add_handler(CallbackQueryHandler(so_bowlok_callback, pattern=r"^so_bowlok_"))
        app.add_handler(CallbackQueryHandler(so_bowl_callback, pattern=r"^so_bowl_"))
        app.add_handler(CallbackQueryHandler(so_deliv_callback, pattern=r"^so_dv_"))
        app.add_handler(CallbackQueryHandler(so_len_callback, pattern=r"^so_ln_"))
        app.add_handler(CallbackQueryHandler(so_shot_callback, pattern=r"^so_sh_"))
        # /letsplay — friendly head-to-head played with each user's own roster.
        # Reuses the Challenge League over-by-over engine; traits are active.
        from handlers.letsplay import (
            letsplay_handler, letsplay_invite_callback, letsplay_pitch_callback,
            letsplay_startmatch_callback, letsplay_coin_callback,
            letsplay_toss_callback, letsplay_traits_callback,
        )
        app.add_handler(CommandHandler(["letsplay", "lp"], letsplay_handler))
        app.add_handler(CallbackQueryHandler(letsplay_invite_callback, pattern=r"^lp_(accept|deny)_"))
        # The pre-toss Trait Vote — both captains answer before the pitch.
        app.add_handler(CallbackQueryHandler(letsplay_traits_callback, pattern=r"^lp_traits_"))
        app.add_handler(CallbackQueryHandler(letsplay_pitch_callback, pattern=r"^lp_pitch_"))
        app.add_handler(CallbackQueryHandler(letsplay_startmatch_callback, pattern=r"^lp_startmatch_"))
        app.add_handler(CallbackQueryHandler(letsplay_coin_callback, pattern=r"^lp_coin_"))
        app.add_handler(CallbackQueryHandler(letsplay_toss_callback, pattern=r"^lp_toss_"))

        # ── /lpbot + /ciplbot — unranked practice vs the AI captain ──
        # Both replay the /letsplay and /cipl flows with the bot in the other
        # dugout, so they reuse the callbacks registered above and in the
        # cipl_play block. Registered in the default handler group so they run
        # before the catch-all league-command regex handler (group 1).
        from handlers.lpbot import lpbot_handler, botmatch_again_callback
        from handlers.ciplbot import ciplbot_handler
        app.add_handler(CommandHandler(["lpbot", "lpb", "letsplaybot"], lpbot_handler))
        app.add_handler(CommandHandler(["ciplbot", "ciplb", "challengeiplbot"],
                                       ciplbot_handler))
        app.add_handler(CallbackQueryHandler(botmatch_again_callback,
                                             pattern=r"^botmatch_again_"))
        # ── /ispl + /isplbot — ISPL street cricket (T10) ─────────────
        # The same two flows with the street rules switched on, so they reuse
        # every callback registered above; only the three special-over screens
        # of handlers/cipl_play.py are their own.
        from handlers.ispl import ispl_handler, isplbot_handler
        app.add_handler(CommandHandler(["ispl", "streetcricket"], ispl_handler))
        app.add_handler(CommandHandler(["isplbot", "isplb"], isplbot_handler))
        # /isplrank — the street-cricket ladder, separate from /rank's
        # all-formats one (an ISPL match rates on both).
        from handlers.isplrank import isplrank_handler
        app.add_handler(CommandHandler(
            ["isplrank", "streetrank", "isplladder"], isplrank_handler))
        # /isplstats — the street leaderboards (nines, 50-50 overs defended,
        # tape-ball spells). Its tabs use the ``isplst_`` prefix.
        from handlers.isplstats import isplstats_handler, isplstats_callback
        app.add_handler(CommandHandler(
            ["isplstats", "streetstats", "ispl9"], isplstats_handler))
        app.add_handler(CallbackQueryHandler(isplstats_callback,
                                             pattern=r"^isplst_"))
        # /lpmulti — your roster vs a Challenge League team (AI or a user).
        # Its pickers use the ``lpm_`` prefix (clear of /letsplay's ``lp_``).
        from handlers.lpmulti import lpmulti_handler, lpmulti_callback
        app.add_handler(CommandHandler(["lpmulti", "lpm", "letsplaymulti"],
                                       lpmulti_handler))
        app.add_handler(CallbackQueryHandler(lpmulti_callback, pattern=r"^lpm_"))
        from handlers.botlevel import difficulty_callback, play_mode_callback
        app.add_handler(CallbackQueryHandler(difficulty_callback,
                                             pattern=r"^botdiff_"))
        app.add_handler(CallbackQueryHandler(play_mode_callback,
                                             pattern=r"^botplay_"))

        # ── Lets Play Tournament ─────────────────────────────────────
        # A CIPL-style competition whose teams are users, entered by Telegram id.
        # /lptour plays a fixture through the /letsplay flow registered above;
        # everything else follows or administers the competition. The ``lptv_``
        # and ``lptstat_`` callback prefixes deliberately avoid the ``lp_``
        # namespace the /letsplay match callbacks own.
        from handlers.lp_tournament import (
            lptour_handler, lpt_handler, lpt_view_callback,
            lptable_handler, lptfixtures_handler, lptteams_handler,
            lptstats_handler, lptstats_callback,
            lptadmin_handler, lptnew_handler, lptadd_handler, lptremove_handler,
            lptrename_handler, lptsync_handler, lptschedule_handler,
            lptknockout_handler, lptstart_handler, lptpause_handler,
            lptcomplete_handler, lptcancel_handler, lptreset_handler,
            lptlist_handler, lptuse_handler, lptdelete_handler,
        )
        app.add_handler(CommandHandler(["lptour", "lptplay"], lptour_handler))
        app.add_handler(CommandHandler(["lpt", "lptournament"], lpt_handler))
        app.add_handler(CallbackQueryHandler(lpt_view_callback, pattern=r"^lptv_"))
        app.add_handler(CommandHandler(["lptable", "lptpoints"], lptable_handler))
        app.add_handler(CommandHandler(["lptfixtures", "lptfix"], lptfixtures_handler))
        app.add_handler(CommandHandler("lptteams", lptteams_handler))
        app.add_handler(CommandHandler("lptstats", lptstats_handler))
        app.add_handler(CallbackQueryHandler(lptstats_callback, pattern=r"^lptstat_"))
        app.add_handler(CommandHandler("lptadmin", lptadmin_handler))
        app.add_handler(CommandHandler("lptnew", lptnew_handler))
        app.add_handler(CommandHandler(["lptadd", "lptaddteam"], lptadd_handler))
        app.add_handler(CommandHandler(["lptremove", "lptremoveteam"],
                                       lptremove_handler))
        app.add_handler(CommandHandler("lptrename", lptrename_handler))
        app.add_handler(CommandHandler("lptsync", lptsync_handler))
        app.add_handler(CommandHandler("lptschedule", lptschedule_handler))
        app.add_handler(CommandHandler("lptknockout", lptknockout_handler))
        app.add_handler(CommandHandler("lptstart", lptstart_handler))
        app.add_handler(CommandHandler("lptpause", lptpause_handler))
        app.add_handler(CommandHandler(["lptresume", "lptunpause"], lptstart_handler))
        app.add_handler(CommandHandler("lptcomplete", lptcomplete_handler))
        app.add_handler(CommandHandler("lptcancel", lptcancel_handler))
        app.add_handler(CommandHandler("lptreset", lptreset_handler))
        app.add_handler(CommandHandler("lptlist", lptlist_handler))
        app.add_handler(CommandHandler("lptuse", lptuse_handler))
        app.add_handler(CommandHandler("lptdelete", lptdelete_handler))

        from handlers import tournament_intelligence as tournament_intel
        app.add_handler(CommandHandler(
            ["thub", "tfixtures", "tlive", "tpending", "tresults", "ttable", "tstats",
             "tcompare", "tqualify", "tnrr", "tform", "tanalytics", "tlegacy", "treport",
             "tready", "tbusy", "tavailable", "tchallenge", "tfans", "tscout", "tfinishers"], tournament_intel.command))
        app.add_handler(CallbackQueryHandler(tournament_intel.callback,
                         pattern=r"^tintel:[1-9]\d{0,9}:[a-z_]+:\d{1,16}$"))
        app.add_handler(CallbackQueryHandler(tournament_intel.invitation_callback,
                         pattern=r"^tinvite:[1-9]\d{0,9}:[1-9]\d{0,9}:[a-f0-9]{16}:[yn]$"))
        app.add_handler(CallbackQueryHandler(tournament_intel.fan_callback,
                         pattern=r"^tifan:[1-9]\d{0,9}:[1-9]\d{0,9}:[1-9]\d{0,9}$"))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,
                                       tournament_intel.smart_query), group=19)

        # ── Tournament admin: the table, and matches played off the bot ──
        # One set of commands for whichever tournament is running — Challenge
        # League or Lets Play — because both sit on the same engine. Bot-admin
        # only, and deliberately outside the read-only ``ctv_``/``lptv_``
        # namespaces. Absent from BOT_MENU_COMMANDS for the same reason the
        # follow-along commands are: both slash menus are at Telegram's
        # 100-command ceiling.
        from handlers.tournament_admin import (
            tpoints_handler, tpointsclear_handler, taddmatch_handler,
            taddmatch_callback, tfixsync_handler, CB_IMPORT,
            tratingrule_handler, tseasons_handler, dynamics_handler,
            tsim_handler, tsim_callback, CB_SIM,
            tsetchat_handler, tdeadline_handler, tdeadline_callback,
            tfixturemode_handler,
            ttiebreak_handler, tstadiums_handler, thome_handler,
            tprize_handler, tteam_handler, tbracket_handler, awardceremony_handler, tchannels_handler,
        )
        from handlers.tournament_only import tournamentonly_handler
        app.add_handler(CommandHandler(["tournamentonly", "touronly"],
                                       tournamentonly_handler))
        app.add_handler(CommandHandler(["tpoints", "tpts"], tpoints_handler))
        app.add_handler(CommandHandler(["tpointsclear", "tptsclear"],
                                       tpointsclear_handler))
        app.add_handler(CommandHandler(["taddmatch", "addmatch"],
                                       taddmatch_handler))
        app.add_handler(CallbackQueryHandler(taddmatch_callback,
                                             pattern=r"^" + CB_IMPORT))
        app.add_handler(CommandHandler(["tfixsync", "tfixheal"], tfixsync_handler))
        app.add_handler(CommandHandler(["tratingrule", "tratingrules"], tratingrule_handler))
        app.add_handler(CommandHandler(["tseasons", "tseason"], tseasons_handler))
        app.add_handler(CommandHandler(["dynamics", "teamdynamics", "tdynamics"],
                                       dynamics_handler))
        app.add_handler(CommandHandler(["tsim", "tsimulate"], tsim_handler))
        # /tourhelp — every tournament command on one card (admin sections for
        # bot admins). Advertised from /commands and the tournament hubs: the
        # slash menus are at Telegram's 100-command ceiling.
        from handlers.tournament_help import tourhelp_handler
        app.add_handler(CommandHandler(["tourhelp", "thelp", "tournamenthelp"],
                                       tourhelp_handler))
        app.add_handler(CallbackQueryHandler(tsim_callback,
                                             pattern=r"^" + CB_SIM))
        app.add_handler(CommandHandler(["tsetchat", "tchat"], tsetchat_handler))
        app.add_handler(CommandHandler(["tdeadline", "tdeadlines"], tdeadline_handler))
        app.add_handler(CallbackQueryHandler(tdeadline_callback, pattern=r"^tdl_"))
        # Round-by-round release (the default) vs every fixture at once.
        app.add_handler(CommandHandler(["tfixturemode", "tfixmode"],
                                       tfixturemode_handler))
        app.add_handler(CommandHandler(["ttiebreak", "ttb"], ttiebreak_handler))
        app.add_handler(CommandHandler(["tstadiums", "tstadium"], tstadiums_handler))
        app.add_handler(CommandHandler(["thome", "homeground"], thome_handler))
        app.add_handler(CommandHandler(["tprize", "tprizes"], tprize_handler))
        app.add_handler(CommandHandler("awardceremony", awardceremony_handler))
        app.add_handler(CommandHandler("tchannels", tchannels_handler))
        app.add_handler(CommandHandler(["tteam", "teamoftournament", "tott"],
                                       tteam_handler))
        app.add_handler(CommandHandler(["tbracket", "bracket"], tbracket_handler))

        # ── Tournament Draft ─────────────────────────────────────────
        # Teams pick their squads live in one bound group chat; the finished
        # squads are published into a Challenge League and play from there.
        # Every ``dr_`` button is owner-locked to whoever ran the command that
        # posted it (services.button_access.OWNER_RULES). The lock rides in the
        # callback data rather than in this process's memory, so it survives a
        # restart; handlers/draft.py still re-checks each pick against the team
        # on the clock on top of it.
        from handlers.draft import (
            pick_handler, pick_callback, dboard_handler, board_view_callback,
            dsquad_handler, dqueue_handler, dsearch_handler, search_callback,
            dpin_handler,
            dadmin_handler, dnew_handler, dbind_handler, dtimer_handler,
            dco_handler, dstart_handler, dpause_handler, dcancel_handler,
            dskip_handler, dautopick_handler, dundo_handler, dpublish_handler,
            dhome_handler, dadd_handler, ddrop_handler,
        )
        # Not "/p": that is already /purse, registered above, and PTB runs
        # the first handler that matches — the alias would be dead.
        app.add_handler(CommandHandler(["pick", "pk", "dpick"], pick_handler))
        app.add_handler(CallbackQueryHandler(pick_callback, pattern=r"^dr_pick_"))
        app.add_handler(CommandHandler(["dboard", "draftboard"], dboard_handler))
        app.add_handler(CallbackQueryHandler(board_view_callback,
                                             pattern=r"^dr_view_"))
        app.add_handler(CommandHandler(["dsearch", "dfind", "dpool"],
                                       dsearch_handler))
        app.add_handler(CallbackQueryHandler(search_callback,
                                             pattern=r"^dr_srch_"))
        app.add_handler(CommandHandler(["dsquad", "myteam"], dsquad_handler))
        app.add_handler(CommandHandler(["dqueue", "dq"], dqueue_handler))
        app.add_handler(CommandHandler("dadmin", dadmin_handler))
        app.add_handler(CommandHandler("dnew", dnew_handler))
        app.add_handler(CommandHandler("dbind", dbind_handler))
        app.add_handler(CommandHandler("dstart", dstart_handler))
        app.add_handler(CommandHandler(["dresume", "dunpause"], dstart_handler))
        app.add_handler(CommandHandler("dpause", dpause_handler))
        app.add_handler(CommandHandler("dcancel", dcancel_handler))
        app.add_handler(CommandHandler("dtimer", dtimer_handler))
        app.add_handler(CommandHandler(["dhome", "dcountry"], dhome_handler))
        app.add_handler(CommandHandler("dpin", dpin_handler))
        app.add_handler(CommandHandler("dco", dco_handler))
        app.add_handler(CommandHandler("dskip", dskip_handler))
        # Owner-only inside the handler, not here: the gate has to answer the
        # person who typed it rather than look like a command that doesn't exist.
        app.add_handler(CommandHandler(["dautopick", "dauto"], dautopick_handler))
        app.add_handler(CommandHandler("dundo", dundo_handler))
        app.add_handler(CommandHandler("dpublish", dpublish_handler))
        # The admin's hands on a squad. These enforce no squad rule at all —
        # an admin untangling a mess has to be able to pass through an illegal
        # squad to reach a legal one — so instead each one announces itself in
        # the draft group, is recorded, and reports the rule state of every
        # squad it touched. handlers/draft.py has the reasoning.
        app.add_handler(CommandHandler(["dadd", "dsign"], dadd_handler))
        app.add_handler(CommandHandler(["ddrop", "drelease"], ddrop_handler))

        # /dtrade — the post-draft trade window. Shaped like /trade, but with
        # no same-OVR rule: any player for any player, package deals included,
        # checked only against the squad rules the draft itself enforced. Its
        # dt_ buttons are SHARED (services.button_access), not owner-locked
        # like the dr_ ones — the second franchise has to be able to drive the
        # same message, and handlers/draft_trade.py authorises every press
        # against the team the presser owns and the step the offer is on.
        from handlers.draft_trade import (
            dtrade_handler, dtrades_handler, dtradecancel_handler,
            dtradelock_handler, trade_button_callback as dtrade_button_callback,
        )
        app.add_handler(CommandHandler(["dtrade", "dswap"], dtrade_handler))
        app.add_handler(CommandHandler(["dtrades", "dtradelog"],
                                       dtrades_handler))
        app.add_handler(CommandHandler(["dtradecancel", "dtradex"],
                                       dtradecancel_handler))
        app.add_handler(CommandHandler("dtradelock", dtradelock_handler))
        app.add_handler(CallbackQueryHandler(dtrade_button_callback,
                                             pattern=r"^dt_"))

        # Franchise auctions run in franchise_bot.py. The shared website and
        # database retain all auction features; this bot only redirects old commands.

        app.add_handler(CommandHandler(["unscramble", "u"], unscramble_handler))
        app.add_handler(CommandHandler("ju", unscramble_join_handler))
        app.add_handler(CommandHandler("eu", unscramble_exit_handler))
        app.add_handler(CommandHandler("su", unscramble_start_handler))
        app.add_handler(CommandHandler("cu", unscramble_cancel_handler))
        app.add_handler(CallbackQueryHandler(unscramble_join_handler, pattern=r"^us_join$"))
        app.add_handler(CallbackQueryHandler(unscramble_answer_callback, pattern=r"^us_ans_"))

        # ── Trait system ─────────────────────────────────────────────
        # Every trait command is a private inventory operation, so they all
        # answer in DM. /tradetrait is the one exception below: a trade needs
        # both managers in the same room, which is what the group is for.
        app.add_handler(CommandHandler(
            ["traits", "tt"], dm_only("traits", traits_handler)))
        # /traitlist — the full catalogue. Read-only and useful to quote in a
        # group, so unlike the inventory commands it is not DM-gated.
        app.add_handler(CommandHandler(
            ["traitlist", "tlist", "traitcatalogue"], traitlist_handler))
        # /traitboost — what the traits on your XI add to its Team Overall.
        # It reads out your own squad, so it answers in DM like the rest of the
        # inventory commands.
        app.add_handler(CommandHandler(
            ["traitboost", "tboost"], dm_only("traitboost", traitboost_handler)))
        app.add_handler(CommandHandler(
            ["traitshop", "tshop"], dm_only("traitshop", traitshop_handler)))
        app.add_handler(CommandHandler(
            ["traitapply", "tapply"], dm_only("traitapply", traitapply_handler)))
        app.add_handler(CommandHandler(
            ["traitupgrade", "tup"],
            dm_only("traitupgrade", traitupgrade_handler)))
        app.add_handler(CommandHandler(
            ["traitreplace", "trep"],
            dm_only("traitreplace", traitreplace_handler)))
        app.add_handler(CommandHandler(
            ["removetrait", "rtrait"],
            dm_only("removetrait", removetrait_handler)))
        # /selltrait — cash an inventory trait in for gems (30% below buy value).
        app.add_handler(CommandHandler(
            ["selltrait", "tsell", "straits"],
            dm_only("selltrait", selltrait_handler)))
        # /tradetrait @user — swap an inventory trait, same level both ways.
        app.add_handler(CommandHandler(
            ["tradetrait", "ttrade", "trtrade"], tradetrait_handler))

        app.add_handler(CallbackQueryHandler(traitbuy_callback, pattern=r"^trbuy_"))
        app.add_handler(CallbackQueryHandler(traitreroll_callback, pattern=r"^trreroll_"))
        app.add_handler(CallbackQueryHandler(traitshop_cancel_callback, pattern=r"^trshopcancel_"))
        app.add_handler(CallbackQueryHandler(trapply_inv_callback, pattern=r"^trapply_inv_"))
        app.add_handler(CallbackQueryHandler(trapply_pl_callback, pattern=r"^trapply_pl_"))
        app.add_handler(CallbackQueryHandler(trup_pt_callback, pattern=r"^trup_pt_"))
        app.add_handler(CallbackQueryHandler(trup_inv_callback, pattern=r"^trup_inv_"))
        app.add_handler(CallbackQueryHandler(trrep_pt_callback, pattern=r"^trrep_pt_"))
        app.add_handler(CallbackQueryHandler(trrep_inv_callback, pattern=r"^trrep_inv_"))
        app.add_handler(CallbackQueryHandler(trrem_pt_callback, pattern=r"^trrem_pt_"))
        # Sell: picker → confirm screen (trsell_) → the sale itself (trsellok_).
        # Both patterns are anchored on a trailing id, so "trsellok_5" can never
        # fall through to the confirm-screen handler.
        app.add_handler(CallbackQueryHandler(trsellok_callback, pattern=r"^trsellok_\d+$"))
        app.add_handler(CallbackQueryHandler(trsell_callback, pattern=r"^trsell_\d+$"))
        app.add_handler(CallbackQueryHandler(trait_cancel_callback, pattern=r"^trcancel$"))
        # Trait-for-trait swap.
        app.add_handler(CallbackQueryHandler(tradetrait_user1_callback, pattern=r"^tt1_"))
        app.add_handler(CallbackQueryHandler(tradetrait_user2_callback, pattern=r"^tt2_"))
        app.add_handler(CallbackQueryHandler(tradetrait_confirm_callback, pattern=r"^ttcfrm_"))
        app.add_handler(CallbackQueryHandler(tradetrait_cancel_callback, pattern=r"^ttcancel_"))

        # ── Player Market ────────────────────────────────────────────
        app.add_handler(CommandHandler(["playermarket", "pmarket", "market"], playermarket_handler))
        app.add_handler(CallbackQueryHandler(playermarket_select_callback, pattern=r"^pmsel_"))
        app.add_handler(CallbackQueryHandler(playermarket_buy_callback, pattern=r"^pmbuy_"))
        app.add_handler(CallbackQueryHandler(playermarket_back_callback, pattern=r"^pmback_"))
        app.add_handler(CallbackQueryHandler(playermarket_noop_callback, pattern=r"^pmnoop_"))
        app.add_handler(CallbackQueryHandler(playermarket_cancel_callback, pattern=r"^pmcancel_"))

        # ── Packs ──────────────────────────────────────────────────
        app.add_handler(CommandHandler(["buypack", "packs", "shop"], buypack_handler))
        app.add_handler(CallbackQueryHandler(pack_view_callback, pattern=r"^pkv_"))
        app.add_handler(CallbackQueryHandler(pack_back_callback, pattern=r"^pkbk_"))
        app.add_handler(CallbackQueryHandler(pack_close_callback, pattern=r"^pkc_"))
        app.add_handler(CallbackQueryHandler(pack_buy_callback, pattern=r"^pkb_"))
        app.add_handler(CallbackQueryHandler(pack_noop_callback, pattern=r"^pknoop_"))
        app.add_handler(CommandHandler(["openpack", "open"], openpack_handler))
        # opkc_ before opk_ so longer prefix matches first
        app.add_handler(CallbackQueryHandler(pack_open_close_callback, pattern=r"^opkc_"))
        app.add_handler(CallbackQueryHandler(pack_open_inventory_callback, pattern=r"^opk_"))

        # ── Tours ──────────────────────────────────────────────────
        app.add_handler(CommandHandler(["cmtours", "createtour"], cmtours_handler))
        app.add_handler(CommandHandler(["mytours", "tours"], mytours_handler))
        # `cancel_cmt_` must be registered before `ctm_` to avoid regex confusion;
        # all three picker patterns start with distinct prefixes anyway.
        app.add_handler(CallbackQueryHandler(cmt_cancel_callback, pattern=r"^cancel_cmt_"))
        app.add_handler(CallbackQueryHandler(cmt_matches_callback, pattern=r"^ctm_"))
        app.add_handler(CallbackQueryHandler(cmt_overs_callback, pattern=r"^cto_"))
        app.add_handler(CallbackQueryHandler(tour_accept_callback, pattern=r"^tac_"))
        app.add_handler(CallbackQueryHandler(tour_decline_callback, pattern=r"^tdc_"))
        app.add_handler(CallbackQueryHandler(mytours_play_callback, pattern=r"^mtp_"))
        app.add_handler(CallbackQueryHandler(mytours_info_callback, pattern=r"^mti_"))
        app.add_handler(CallbackQueryHandler(mytours_stats_callback, pattern=r"^mts_"))
        app.add_handler(CallbackQueryHandler(mytours_back_callback, pattern=r"^mtb_"))

        # ── Challenge League Tours ─────────────────────────────────────
        # /cltour with a target creates a tour; without one it shows your tour.
        # Prefixes are distinct from the CIPL `cl_*` callbacks (these start `clt`).
        app.add_handler(CommandHandler(["cltour", "cltours"], cltour_handler))
        app.add_handler(CallbackQueryHandler(cltset_league_callback, pattern=r"^cltset_lg_"))
        app.add_handler(CallbackQueryHandler(cltset_hostteam_callback, pattern=r"^cltset_ht_"))
        app.add_handler(CallbackQueryHandler(cltset_guestteam_callback, pattern=r"^cltset_gt_"))
        app.add_handler(CallbackQueryHandler(cltset_count_callback, pattern=r"^cltset_n_"))
        app.add_handler(CallbackQueryHandler(cltset_cancel_callback, pattern=r"^cltset_x_"))
        app.add_handler(CallbackQueryHandler(cltour_accept_callback, pattern=r"^clt_acc_"))
        app.add_handler(CallbackQueryHandler(cltour_decline_callback, pattern=r"^clt_dec_"))
        app.add_handler(CallbackQueryHandler(cltour_play_callback, pattern=r"^cltplay_"))

        # ── vsbot ────────────────────────────────────────────────────
        app.add_handler(CommandHandler(["vsbot", "vsb"], vsbot_handler))
        app.add_handler(CallbackQueryHandler(vsbot_pick_callback, pattern=r"^vsb_pick_"))
        app.add_handler(CallbackQueryHandler(vsbot_cancel_callback, pattern=r"^vsb_cancel_"))
        app.add_handler(CallbackQueryHandler(vsbot_toss_callback, pattern=r"^vsb_toss_"))
        app.add_handler(CallbackQueryHandler(vsbot_op1_callback, pattern=r"^vsb_op1_"))
        app.add_handler(CallbackQueryHandler(vsbot_op2_callback, pattern=r"^vsb_op2_"))
        app.add_handler(CallbackQueryHandler(vsbot_selbowl_callback, pattern=r"^vsb_selbowl_"))

        # ── wpmbot (vs bot, played in the Mini App) ──────────────────
        app.add_handler(CommandHandler(["wpmbot", "wpmb"], wpmbot_handler))
        app.add_handler(CallbackQueryHandler(wpmbot_cancel_callback, pattern=r"^wpmb_cancel_"))
        app.add_handler(CallbackQueryHandler(wpmbot_coin_callback, pattern=r"^wpmb_coin_"))
        app.add_handler(CallbackQueryHandler(wpmbot_toss_callback, pattern=r"^wpmb_toss_"))

        # ── wsp / wspbot disabled ────────────────────────────────────
        # The auto-simulated watch-mode matches are turned off: no command and
        # no callback handlers are registered, so /wsp, /wspbot and /wspb are
        # inert and their old buttons do nothing. See the note by the removed
        # imports at the top of this file for how to switch them back on.

        # ── Quests ──────────────────────────────────────────────────
        app.add_handler(CommandHandler(["myquest", "mq", "quests"], myquest_handler))
        app.add_handler(CallbackQueryHandler(quest_tab_callback, pattern=r"^qst_tab_"))
        app.add_handler(CallbackQueryHandler(quest_filter_callback, pattern=r"^qst_flt_"))
        app.add_handler(CallbackQueryHandler(quest_page_callback, pattern=r"^qst_pg_"))
        app.add_handler(CallbackQueryHandler(quest_noop_callback, pattern=r"^qst_noop_"))
        # IMPORTANT: claimall must register BEFORE claim so the longer pattern wins
        app.add_handler(CallbackQueryHandler(quest_claimall_callback, pattern=r"^qst_claimall_"))
        app.add_handler(CallbackQueryHandler(quest_claim_callback, pattern=r"^qst_claim_"))
        app.add_handler(CallbackQueryHandler(quest_close_callback, pattern=r"^qst_close_"))

        # ── Achievements ────────────────────────────────────────────
        app.add_handler(CommandHandler(["achievements", "ach", "badges"], achievements_handler))
        app.add_handler(CallbackQueryHandler(achievements_tab_callback, pattern=r"^ach_tab_"))
        app.add_handler(CallbackQueryHandler(achievements_close_callback, pattern=r"^ach_close_"))

        # ── /howto Tutorial ─────────────────────────────────────────
        app.add_handler(CommandHandler(["howto", "help", "guide"], howto_handler))
        app.add_handler(CallbackQueryHandler(howto_tab_callback, pattern=r"^howto_tab_"))
        app.add_handler(CallbackQueryHandler(howto_close_callback, pattern=r"^howto_close_"))

        # ── /matchhelp — the Approach game, page by page ─────────────
        app.add_handler(CommandHandler(["matchhelp", "mhelp", "howtoplay"],
                                       matchhelp_handler))
        app.add_handler(CallbackQueryHandler(matchhelp_go_callback,
                                             pattern=r"^mhelp_go_"))
        app.add_handler(CallbackQueryHandler(matchhelp_close_callback,
                                             pattern=r"^mhelp_close_"))

        # ── /matchguide — every match type & tournament, as a file ───
        from handlers.match_guide import matchguide_handler, matchguide_callback
        app.add_handler(CommandHandler(["matchguide", "mguide", "fullguide",
                                        "matchtypes"], matchguide_handler))
        app.add_handler(CallbackQueryHandler(matchguide_callback,
                                             pattern=r"^mguide_"))

        # ── /pitchstats — the surfaces' real record ──────────────────
        app.add_handler(CommandHandler(["pitchstats", "pstats", "ps"],
                                       pitchstats_handler))
        app.add_handler(CallbackQueryHandler(pitchstats_callback,
                                             pattern=r"^pst\|"))

        # ── /chemhelp Chemistry guide ───────────────────────────────
        app.add_handler(CommandHandler(["chemhelp", "chemguide"], chemhelp_handler))
        app.add_handler(CallbackQueryHandler(chemhelp_tab_callback, pattern=r"^chemhelp_tab_"))
        app.add_handler(CallbackQueryHandler(chemhelp_close_callback, pattern=r"^chemhelp_close_"))

        # ── /membership — plan status + price list ──────────────────
        # One of the doorway commands that stay open while Rookie mode is on
        # (services/rookie_gate.py) — it is what a locked-out player is told
        # to send, so it must always answer.
        from handlers.membership import membership_handler
        app.add_handler(CommandHandler(
            ["membership", "member", "mysub", "subscription", "plans"],
            membership_handler))

        # ── /invite Referral system ─────────────────────────────────
        from handlers.invite import invite_handler
        app.add_handler(CommandHandler(["invite", "ref", "refer", "share"], invite_handler))

        # ── /redeem Referral code redemption ──────────────────────
        from handlers.redeem import (
            redeem_handler, text_code_handler, refcode_skip_callback,
        )
        app.add_handler(CommandHandler(["redeem", "code"], redeem_handler))
        app.add_handler(CallbackQueryHandler(refcode_skip_callback,
                                              pattern=r"^refcode_skip_"))
        # Text fallback: in DM only, catches bare codes typed after /debut.
        # text_code_handler checks the `awaiting_referral_code` flag and
        # returns early if not set, so other text messages pass through.
        app.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE,
            text_code_handler,
        ), group=0)

        # ── Bot vs Bot spectator mode ─────────────────────────────────
        app.add_handler(CommandHandler(["botvsbot", "bvb"], botvsbot_handler))
        app.add_handler(CallbackQueryHandler(bvb_pickA_callback, pattern=r"^bvb_pickA_"))
        app.add_handler(CallbackQueryHandler(bvb_pickB_callback, pattern=r"^bvb_pickB_"))
        app.add_handler(CallbackQueryHandler(bvb_cancel_callback, pattern=r"^bvb_cancel_"))

        # ── /botmatch Spectator Mode ────────────────────────────────
        app.add_handler(CommandHandler(["botmatch", "spectate"], botmatch_handler))
        app.add_handler(CallbackQueryHandler(botmatch_pick_a_callback, pattern=r"^botmatch_a_"))
        app.add_handler(CallbackQueryHandler(botmatch_pick_b_callback, pattern=r"^botmatch_b_"))
        app.add_handler(CallbackQueryHandler(botmatch_cancel_callback, pattern=r"^botmatch_cancel_"))

        # ── Claim flow callbacks ─────────────────────────────────────
        app.add_handler(CallbackQueryHandler(retain_callback, pattern=r"^retain_"))
        app.add_handler(CallbackQueryHandler(release_callback, pattern=r"^release_"))
        app.add_handler(CallbackQueryHandler(replace_callback, pattern=r"^replace_"))
        app.add_handler(CallbackQueryHandler(replace_confirm_callback, pattern=r"^repl_"))

        # ── Daily & GSpin callbacks ──────────────────────────────────
        app.add_handler(CallbackQueryHandler(daily_claim_callback, pattern=r"^dailyclaim_"))
        app.add_handler(CallbackQueryHandler(gspin_spin_callback, pattern=r"^gspin_"))

        # ── Release callbacks ────────────────────────────────────────
        app.add_handler(CallbackQueryHandler(release_one_callback, pattern=r"^rlone_"))
        app.add_handler(CallbackQueryHandler(release_cancel_callback, pattern=r"^rlcancel$"))
        app.add_handler(CallbackQueryHandler(releasemultiple_confirm_callback, pattern=r"^rlm_"))
        # Legacy patterns (ignored gracefully)
        app.add_handler(CallbackQueryHandler(release_cancel_callback, pattern=r"^rlconfirm_"))
        app.add_handler(CallbackQueryHandler(release_cancel_callback, pattern=r"^relmconf_"))
        app.add_handler(CallbackQueryHandler(release_cancel_callback, pattern=r"^rldup_"))
        app.add_handler(CallbackQueryHandler(roster_page_callback, pattern=r"^roster_page_"))
        app.add_handler(CallbackQueryHandler(bench_callback, pattern=r"^viewbench_"))
        app.add_handler(CallbackQueryHandler(
            chemistry_swap_callback, pattern=r"^chem_(?:recs|pick|apply|cancel)_"))

        # ── Buy callbacks ────────────────────────────────────────────
        app.add_handler(CallbackQueryHandler(buypl_confirm_callback, pattern=r"^buypl_"))
        app.add_handler(CallbackQueryHandler(buypl_cancel_callback, pattern=r"^buycancel"))
        # One buy at a time: this closes the card a refused /buypl pointed at.
        app.add_handler(CallbackQueryHandler(buypl_close_callback, pattern=r"^buyclose_"))
        app.add_handler(CallbackQueryHandler(player_page_callback, pattern=r"^plpg_"))
        app.add_handler(CallbackQueryHandler(player_page_noop_callback, pattern=r"^plpgnoop_"))
        app.add_handler(CallbackQueryHandler(buy_roster_full_callback, pattern=r"^buyfull_"))

        # ── Match callbacks ──────────────────────────────────────────
        app.add_handler(CallbackQueryHandler(cric_join_callback, pattern=r"^cric_join$"))
        app.add_handler(CallbackQueryHandler(cric_cancel_lobby_callback, pattern=r"^cric_cancel_lobby$"))
        # The pre-toss Trait Vote — both captains answer before the coin call.
        app.add_handler(CallbackQueryHandler(cric_traits_callback, pattern=r"^cric_traits:"))
        app.add_handler(CallbackQueryHandler(cric_coin_callback, pattern=r"^cric_coin:"))
        app.add_handler(CallbackQueryHandler(cric_decision_callback, pattern=r"^cric_decision:"))
        app.add_handler(CallbackQueryHandler(match_accept_callback, pattern=r"^matchacc_"))
        app.add_handler(CallbackQueryHandler(match_deny_callback, pattern=r"^matchdeny_"))
        app.add_handler(CallbackQueryHandler(overs_button_callback, pattern=r"^oversset_"))
        app.add_handler(CallbackQueryHandler(overs_custom_callback, pattern=r"^overscustom_"))
        app.add_handler(CallbackQueryHandler(toss_decision_callback, pattern=r"^toss_"))
        app.add_handler(CallbackQueryHandler(opener1_callback, pattern=r"^op1_"))
        app.add_handler(CallbackQueryHandler(opener2_callback, pattern=r"^op2_"))
        app.add_handler(CallbackQueryHandler(select_bowler_callback, pattern=r"^selbowl_"))
        app.add_handler(CallbackQueryHandler(variation_callback, pattern=r"^bvar_"))
        app.add_handler(CallbackQueryHandler(length_callback, pattern=r"^blen_"))
        app.add_handler(CallbackQueryHandler(spinner_delivery_callback, pattern=r"^bspin_"))
        app.add_handler(CallbackQueryHandler(shot_callback, pattern=r"^bshot_"))
        app.add_handler(CallbackQueryHandler(new_over_bowler_callback, pattern=r"^nbowl_"))
        app.add_handler(CallbackQueryHandler(new_batsman_callback, pattern=r"^newbat_"))

        # ── Bowl-out callbacks ───────────────────────────────────────
        app.add_handler(CallbackQueryHandler(pbo_accept_callback, pattern=r"^pboacc_"))
        app.add_handler(CallbackQueryHandler(pbo_decline_callback, pattern=r"^pbodec_"))
        app.add_handler(CallbackQueryHandler(bowlout_pick_callback, pattern=r"^bopick_"))
        app.add_handler(CallbackQueryHandler(endmatch_yes_callback, pattern=r"^endmatch_"))
        app.add_handler(CallbackQueryHandler(endmatch_no_callback, pattern=r"^endmatchno_"))

        # ── Leaderboard & Profile ──────────────────────────────────
        app.add_handler(CallbackQueryHandler(leaderboard_callback, pattern=r"^lb_"))
        app.add_handler(CallbackQueryHandler(myprofile_callback, pattern=r"^mp_"))

        # ── Trade callbacks ──────────────────────────────────────────
        app.add_handler(CallbackQueryHandler(trade_user1_player_callback, pattern=r"^t1p_"))
        app.add_handler(CallbackQueryHandler(trade_user2_player_callback, pattern=r"^t2p_"))
        app.add_handler(CallbackQueryHandler(trade_confirm_callback, pattern=r"^tcfrm_"))
        app.add_handler(CallbackQueryHandler(trade_cancel_callback, pattern=r"^tcancel_"))
        # Legacy trade callback patterns are routed to compatibility wrappers.
        app.add_handler(CallbackQueryHandler(trade_rating_callback, pattern=r"^trate_"))
        app.add_handler(CallbackQueryHandler(trade_myplayer_callback, pattern=r"^tmypl_"))
        app.add_handler(CallbackQueryHandler(trade_theirplayer_callback, pattern=r"^tthpl_"))
        app.add_handler(CallbackQueryHandler(trade_send_callback, pattern=r"^tsend_"))
        app.add_handler(CallbackQueryHandler(trade_accept_callback, pattern=r"^taccept_"))
        app.add_handler(CallbackQueryHandler(trade_reject_callback, pattern=r"^treject_"))
        app.add_handler(CallbackQueryHandler(trade_cancel_callback, pattern=r"^tcancel$"))
        app.add_handler(CallbackQueryHandler(trade_back_callback, pattern=r"^tback_"))

        # ── Social & Gambling Games ──────────────────────────────────
        # Subscription mystery box + recurring drops
        app.add_handler(CommandHandler("cmumysterybox", cmumysterybox_handler))
        app.add_handler(CallbackQueryHandler(mysterybox_callback, pattern=r"^cmb_"))
        app.add_handler(CommandHandler("cmuweekly", cmuweekly_handler))
        app.add_handler(CommandHandler("cmuchest", cmuchest_handler))

        app.add_handler(CommandHandler("lucky7", lucky7_handler))
        app.add_handler(CallbackQueryHandler(lucky7_callback, pattern=r"^l7_"))

        app.add_handler(CommandHandler(["powerplay", "pp"], powerplay_handler))

        app.add_handler(CommandHandler(["score21", "s21"], score21_handler))
        app.add_handler(CallbackQueryHandler(score21_callback, pattern=r"^s21_"))

        app.add_handler(CommandHandler(["wordchase", "wc"], wordchase_handler))
        app.add_handler(CommandHandler(["endchase", "ewc"], wordchase_end_handler))
        app.add_handler(CallbackQueryHandler(wordchase_end_callback, pattern=r"^wc_end_"))

        app.add_handler(CommandHandler("bluff", bluff_handler))
        app.add_handler(CallbackQueryHandler(bluff_accept_callback, pattern=r"^bm_accept_"))
        app.add_handler(CallbackQueryHandler(bluff_decline_callback, pattern=r"^bm_decline_"))
        app.add_handler(CallbackQueryHandler(bluff_action_callback, pattern=r"^bm_answer_|^bm_steal_"))

        app.add_handler(CommandHandler("mole", mole_handler))
        app.add_handler(CallbackQueryHandler(mh_join_callback, pattern=r"^mh_join_"))
        app.add_handler(CallbackQueryHandler(mh_start_callback, pattern=r"^mh_start_"))
        app.add_handler(CallbackQueryHandler(mh_theme_callback, pattern=r"^mh_theme_"))
        app.add_handler(CallbackQueryHandler(mh_cancel_callback, pattern=r"^mh_cancel_"))
        app.add_handler(CallbackQueryHandler(mh_vote_callback, pattern=r"^mh_vote"))

        app.add_handler(CommandHandler("cartel", cartel_handler))
        app.add_handler(CallbackQueryHandler(ct_join_callback, pattern=r"^ct_join_"))
        app.add_handler(CallbackQueryHandler(ct_start_callback, pattern=r"^ct_start_"))
        app.add_handler(CallbackQueryHandler(ct_theme_callback, pattern=r"^ct_theme_"))
        app.add_handler(CallbackQueryHandler(ct_cancel_callback, pattern=r"^ct_cancel_"))
        app.add_handler(CallbackQueryHandler(ct_vote_callback, pattern=r"^ct_vote"))

        app.add_handler(CommandHandler(["feedback", "fb"], feedback_handler))
        app.add_handler(CommandHandler(["notifications", "notify", "notif"], notifications_handler))
        app.add_handler(CallbackQueryHandler(notifications_toggle_callback, pattern=r"^notif_toggle:"))

        # ── Fantasy League ───────────────────────────────────────────
        app.add_handler(CommandHandler(["fantasy", "fl"], fantasy_handler))
        app.add_handler(CommandHandler(["myfantasy", "mfl"], myfantasy_handler))
        app.add_handler(CommandHandler(["fantasyleaderboard", "flb"], fantasyleaderboard_handler))
        app.add_handler(CommandHandler(["fantasystats", "fstats"], fantasystats_handler))
        app.add_handler(CommandHandler(["fantasyguide", "fguide"], fantasyguide_handler))
        app.add_handler(CallbackQueryHandler(fantasy_lb_callback, pattern=r"^fant_lb_"))
        app.add_handler(MessageHandler(
            filters.StatusUpdate.WEB_APP_DATA, fantasy_webapp_handler,
        ), group=5)

        # Social game group message handlers run alongside overs_text_handler
        # (separate groups so each processes independently)
        app.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND & filters.ChatType.GROUPS,
            wordchase_message_handler,
        ), group=2)
        app.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND & filters.ChatType.GROUPS,
            molehunt_message_handler,
        ), group=3)
        app.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND & filters.ChatType.GROUPS,
            cartel_message_handler,
        ), group=4)
        app.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE,
            bluff_answer_message,
        ), group=2)

        from handlers.rewind import register as register_rewind
        register_rewind(app)
        from handlers.world_tour import register as register_world_tour
        register_world_tour(app)
        from handlers.hitfest import register as register_hitfest
        register_hitfest(app)
        from handlers.hitsix import register as register_hitsix
        register_hitsix(app)
        from handlers.hitsix_tournament import register as register_hitsix_tournament
        register_hitsix_tournament(app)

        # ── CMU Community Arena ──────────────────────────────────────
        app.add_handler(CommandHandler("community", gc_community_handler))
        app.add_handler(CommandHandler("cxp", gc_cxp_handler))
        app.add_handler(CommandHandler("checkin", gc_checkin_handler))
        app.add_handler(CommandHandler("gctop", gctop_handler))
        app.add_handler(CommandHandler("gcgames", gcgames_handler))
        app.add_handler(CommandHandler("gclevels", gclevels_handler))
        app.add_handler(CommandHandler("gcrewards", gcrewards_handler))
        app.add_handler(CommandHandler("gchelp", gchelp_handler))
        app.add_handler(CommandHandler("gcevent", gcevent_handler))
        app.add_handler(CommandHandler("gcstop", gcstop_handler))
        app.add_handler(CommandHandler("gcsettings", gcsettings_handler))
        app.add_handler(CallbackQueryHandler(gctop_callback, pattern=r"^gctop:"))
        # Group answer router for active community games (own group so it runs
        # alongside the other social-game handlers; never stops propagation).
        app.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND & filters.ChatType.GROUPS,
            community_game_answer_handler,
        ), group=11)

        # Private owner-only delivery emoji pack manager.
        from handlers.emojipack import register as register_emojipack
        register_emojipack(app)

        # /setmilestone — admin-configured in-match milestone messages + media.
        # Capture active editor replies in private chats and groups before
        # gameplay handlers. The router stops processing only consumed replies.
        from handlers.setmilestone import (
            setmilestone_handler, milestone_callback, milestone_reply_router,
        )
        app.add_handler(CommandHandler(["setmilestone", "sms"], setmilestone_handler))
        app.add_handler(CallbackQueryHandler(milestone_callback, pattern=r"^msm_"))
        app.add_handler(MessageHandler(
            (filters.TEXT | filters.ANIMATION | filters.PHOTO | filters.VIDEO
             | filters.Document.ALL) & (~filters.COMMAND | filters.Regex(r"(?i)^/cancel(?:@\w+)?$")),
            milestone_reply_router,
        ), group=-1)

        # ── Text handler for over selection (must be LAST) ───────────
        app.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND, overs_text_handler))

        logger.info("Bot is running. Press Ctrl+C to stop.")
        logger.info("=" * 50)
        logger.info("EVERYTHING RUNNING! Admin: port %s | Bot: polling", admin_port)
        logger.info("=" * 50)

        # Start the match heartbeat (keeps in-progress matches from getting stuck)
        try:
            from services.match_heartbeat import start_heartbeat
            start_heartbeat(app)
        except Exception:
            logger.exception("Failed to start match heartbeat")

        # Start the giveaway scheduler (announces + draws giveaways on time)
        try:
            from services.giveaway_scheduler import start_giveaway_scheduler
            start_giveaway_scheduler(app)
        except Exception:
            logger.exception("Failed to start giveaway scheduler")

        # Start the CMU Community Arena scheduler (auto games + game reveals).
        try:
            from services.community_scheduler import start_community_scheduler
            start_community_scheduler(app)
        except Exception:
            logger.exception("Failed to start community scheduler")

        # The draft pick clock. DB-backed and swept rather than a run_once per
        # pick, because a redeploy mid-draft would otherwise strand every team
        # on the clock — same reasoning as the giveaway sweeper above.
        try:
            from services.draft_scheduler import start_draft_scheduler
            start_draft_scheduler(app)
        except Exception:
            logger.exception("Failed to start the draft clock")

        from services.event_studio_worker import register as register_event_worker
        register_event_worker(app)

        # Historical qualification estimates are computed off the match path,
        # from the committed, immutable result-time inputs.
        if app.job_queue:
            from services.qualification_history import job as qualification_history_job
            app.job_queue.run_repeating(qualification_history_job, interval=30, first=20,
                                        name="qualification_history", job_kwargs={"max_instances": 1})

        # The franchise bot runs the draft; everybody has started this one, so
        # it calls the owners when a draft is about to start.
        if app.job_queue:
            from services import franchise_draft_launch
            app.job_queue.run_repeating(franchise_draft_launch.main_bot_job, interval=franchise_draft_launch.EVERY, first=25,
                                        name="franchise_draft_calls", job_kwargs={"max_instances": 1})

        # Durable record recaps and scorecard-correction edits.
        try:
            from services.league_record_publications import publication_job
            if app.job_queue:
                app.job_queue.run_repeating(publication_job, interval=30, first=30,
                                             name="league_record_publications")
        except Exception:
            logger.exception("Failed to schedule record publications")

        try:
            from services.tournament_channels import publication_job as channel_publication_job
            if app.job_queue:
                app.job_queue.run_repeating(channel_publication_job, interval=30, first=30,
                                            name="tournament_channel_publications")
        except Exception:
            logger.exception("Failed to schedule tournament channel publications")

        try:
            from handlers.own_pictures import review_job as own_pictures_job
            if app.job_queue:
                app.job_queue.run_repeating(own_pictures_job, interval=30, first=40, name="own_pictures")
        except Exception:
            logger.exception("Failed to schedule the players' pictures")

        from services.tournament_match_delivery import delivery_job, bothealth_handler, retrydelivery_handler
        app.add_handler(CommandHandler("bothealth", bothealth_handler))
        app.add_handler(CommandHandler("retrydelivery", retrydelivery_handler))
        from services.match_recorder import health_handler
        app.add_handler(CommandHandler("recorderhealth", health_handler))
        if app.job_queue:
            app.job_queue.run_repeating(delivery_job, interval=5, first=2,
                                        name="tournament_match_delivery", job_kwargs={"max_instances": 1})
        if app.job_queue:
            from services.tournament_pulse import job as tournament_pulse_job
            app.job_queue.run_repeating(tournament_pulse_job, interval=120, first=120,
                                        name="tournament_intelligence_progress")

        # Schedule periodic tour expiry (every hour)
        try:
            async def _tour_expiry_job(ctx):
                from database import get_session as _gs
                from services.tour_service import expire_old_tours, expire_overdue_invites
                s = _gs()
                try:
                    n1 = expire_overdue_invites(s)
                    n2 = expire_old_tours(s)
                    s.commit()
                    if n1 or n2:
                        logger.info(f"Tour expiry: {n1} invites, {n2} tours")
                except Exception:
                    s.rollback()
                    logger.exception("Tour expiry job failed")
                finally:
                    s.close()
            if app.job_queue:
                app.job_queue.run_repeating(_tour_expiry_job, interval=3600, first=60,
                                             name="tour_expiry")
        except Exception:
            logger.exception("Failed to schedule tour expiry")

        # Tournament watch (every 2 minutes): round deadlines and reminders,
        # round recaps, the playoff bracket, the awards ceremony. The service
        # decides what is due; this job only sends it. See
        # services/tournament_watch.py.
        try:
            from handlers.tournament_admin import tournament_watch_job
            if app.job_queue:
                from services.tournament_only_service import refresh_job
                app.job_queue.run_repeating(refresh_job, interval=60, first=15,
                                             name="tournament_only_refresh")
                app.job_queue.run_repeating(tournament_watch_job, interval=120,
                                             first=90, name="tournament_watch")
        except Exception:
            logger.exception("Failed to schedule the tournament watch")

        # Schedule periodic stuck-match cleanup (every hour). A match is
        # "stuck" if its status='active' but its MatchState hasn't been
        # touched in 24+ hours (server crashed, user vanished, etc).
        # Pending invites older than 1 hour also get auto-expired.
        try:
            async def _stuck_match_cleanup(ctx):
                from database import get_session as _gs
                from models import Match, MatchState
                from services.match_outcome import mark_end, END_AUTO
                from datetime import datetime as _dt, timedelta as _td
                s = _gs()
                try:
                    now = _dt.utcnow()
                    stale_cutoff = now - _td(hours=24)
                    invite_cutoff = now - _td(hours=1)

                    # Pending invites that have been hanging around
                    expired_invites = 0
                    pending = (s.query(Match)
                                .filter(Match.status == "pending",
                                        Match.created_at < invite_cutoff)
                                .all())
                    for m in pending:
                        m.status = "expired"
                        m.completed_at = now
                        mark_end(m, END_AUTO)
                        expired_invites += 1

                    # Active matches with no MatchState updates in 24h
                    abandoned = 0
                    active = (s.query(Match)
                                .filter(Match.status == "active",
                                        Match.created_at < stale_cutoff)
                                .all())
                    for m in active:
                        # Check MatchState's last_modified
                        ms = (s.query(MatchState)
                                .filter(MatchState.match_id == m.id)
                                .first())
                        if ms is None or ms.last_modified < stale_cutoff:
                            m.status = "abandoned"
                            m.completed_at = now
                            m.margin_type = "abandoned"
                            m.margin_value = 0
                            mark_end(m, END_AUTO)
                            abandoned += 1

                    if expired_invites or abandoned:
                        s.commit()
                        logger.info(
                            f"Match cleanup: {expired_invites} stale invites "
                            f"expired, {abandoned} stuck matches abandoned")

                    # A tournament fixture goes 'live' when its match starts and
                    # 'completed' when the result is recorded. Any path that ends
                    # a match without recording — including the ones just
                    # abandoned above — leaves it on 'live', where the dashboard
                    # and every fixture list keep calling a finished match "in
                    # progress". Put those back to 'scheduled' so they can be
                    # replayed or entered by hand.
                    from services import league_schedule_service as _lss
                    from services import t20_championship
                    healed = _lss.heal_live_fixtures(s)
                    championship_healed = t20_championship.heal_abandoned(s)
                    from services import warmups as _warmups
                    championship_healed += _warmups.heal(s)
                    if healed or championship_healed:
                        s.commit()
                        logger.info("Match cleanup: %d stale competition fixture(s) released",
                                    len(healed) + championship_healed)
                except Exception:
                    s.rollback()
                    logger.exception("Stuck-match cleanup job failed")
                finally:
                    s.close()
            if app.job_queue:
                app.job_queue.run_repeating(_stuck_match_cleanup, interval=3600,
                                             first=120, name="stuck_match_cleanup")
        except Exception:
            logger.exception("Failed to schedule stuck-match cleanup")

        # ── Cooldown-ready notifications ──
        # Nudges users when their daily/gspin/claim/free-pack cooldowns are up.
        try:
            async def _cooldown_notify_job(context):
                try:
                    from services.cooldown_notifier import run_cooldown_notifications
                    await run_cooldown_notifications(context.application)
                except Exception:
                    logger.exception("Cooldown notification job failed")
                # Also sweep abandoned Mini-App matches (force-end after timeout)
                try:
                    from database import get_session
                    from services.match_webapp_service import sweep_stale_webapp_matches
                    _s = get_session()
                    try:
                        n = sweep_stale_webapp_matches(_s)
                        if n:
                            logger.info(f"Swept {n} stale Mini-App match(es)")
                    finally:
                        _s.close()
                except Exception:
                    logger.exception("Stale webapp match sweep failed")
            if app.job_queue:
                # Every 5 minutes. First run after 90s (let startup settle).
                app.job_queue.run_repeating(_cooldown_notify_job, interval=300,
                                             first=90, name="cooldown_notifications")
                logger.info("Cooldown notification job scheduled (every 5 min)")
        except Exception:
            logger.exception("Failed to schedule cooldown notifications")

        # ── Retention jobs: journey cards + comeback nudges ──
        try:
            async def _onboarding_flush_job(context):
                try:
                    from services.onboarding_service import flush_pending
                    await flush_pending(context.application.bot)
                except Exception:
                    logger.exception("Onboarding card flush failed")

            async def _comeback_job(context):
                try:
                    from services.comeback_service import run_comeback_tick
                    await run_comeback_tick(context.application)
                except Exception:
                    logger.exception("Comeback nudge tick failed")

            if app.job_queue:
                app.job_queue.run_repeating(_onboarding_flush_job, interval=20,
                                            first=30, name="onboarding_cards")
                comeback_every = int(os.getenv("COMEBACK_INTERVAL_SECONDS", "3600"))
                app.job_queue.run_repeating(_comeback_job, interval=comeback_every,
                                            first=300, name="comeback_nudges")
                logger.info("Retention jobs scheduled (journey cards 20s, comeback %ss)",
                            comeback_every)
        except Exception:
            logger.exception("Failed to schedule retention jobs")

        # ── Monthly season rollover safety net ──
        try:
            async def _season_rollover_job(context):
                try:
                    from database import get_session
                    from services.season_service import ensure_current_season
                    s = get_session()
                    try:
                        ensure_current_season(s)
                        s.commit()
                    finally:
                        s.close()
                except Exception:
                    logger.exception("Season rollover job failed")
            if app.job_queue:
                app.job_queue.run_repeating(_season_rollover_job, interval=3600,
                                             first=150, name="season_rollover")
                from handlers.mtc import season_job as _mtc_season_job
                app.job_queue.run_repeating(_mtc_season_job, interval=3600,
                                             first=180, name="mtc_season")
                logger.info("Season rollover job scheduled (hourly)")
        except Exception:
            logger.exception("Failed to schedule season rollover")

        if app.job_queue:
            from services.economy_review import reconciliation_job
            app.job_queue.run_repeating(reconciliation_job, interval=86400, first=300,
                                        name="economy_reconciliation")

        # ── Hall of Fame background work ──
        # The scan harvests finished scorecards into the Hall of Fame,
        # back-filling history 200 matches at a time.
        try:
            from handlers.halloffame import hall_of_fame_scan_job
            if app.job_queue:
                app.job_queue.run_repeating(hall_of_fame_scan_job, interval=900,
                                             first=240, name="hall_of_fame_scan")
                logger.info("Hall of Fame scan job scheduled")
        except Exception:
            logger.exception("Failed to schedule the Hall of Fame job")

        # ── /predict was removed: hand back any stake still open ──
        try:
            async def _refund_open_predictions(context):
                def _run():
                    from database import get_session
                    from services.prediction_service import refund_all_open
                    s = get_session()
                    try:
                        refund_all_open(s)
                        s.commit()
                    except Exception:
                        s.rollback()
                        logger.exception("Refunding open predictions failed")
                    finally:
                        s.close()
                await asyncio.to_thread(_run)
            if app.job_queue:
                app.job_queue.run_once(_refund_open_predictions, when=60,
                                       name="refund_open_predictions")
        except Exception:
            logger.exception("Failed to schedule the prediction refund")

        # ── Fantasy auto-lock ──
        # Locks any open fantasy league whose admin-set lock time (IST) has
        # passed, then broadcasts the lock notice to active groups.
        try:
            async def _fantasy_autolock_job(context):
                try:
                    from database import get_session
                    from services import fantasy_service
                    s = get_session()
                    try:
                        locked = fantasy_service.apply_auto_locks(s)
                        s.commit()
                    finally:
                        s.close()
                    for _name, chat_ids, msg in locked:
                        for cid in chat_ids:
                            try:
                                await context.bot.send_message(
                                    cid, msg, parse_mode="HTML")
                            except Exception:
                                pass
                except Exception:
                    logger.exception("Fantasy auto-lock job failed")
            if app.job_queue:
                app.job_queue.run_repeating(_fantasy_autolock_job, interval=60,
                                             first=45, name="fantasy_autolock")
                logger.info("Fantasy auto-lock job scheduled (every 60s)")
        except Exception:
            logger.exception("Failed to schedule fantasy auto-lock")

        # Wire up cross-thread bot ref for admin Send-Now button
        try:
            import asyncio as _asyncio
            from admin import set_bot_for_admin
            try:
                loop = _asyncio.get_event_loop()
            except RuntimeError:
                loop = _asyncio.new_event_loop()
            set_bot_for_admin(app.bot, loop, app)
        except Exception:
            logger.exception("Failed to wire bot for admin notifications")

        # Normal deployment automatically runs the existing paid-AI worker.
        # Forward-only mode returned above; no additional service is needed.
        from services import commentary_worker_supervisor
        ai_supervisor = commentary_worker_supervisor.start()

        app.run_polling(
            drop_pending_updates=True,
            allowed_updates=[
                "message", "callback_query", "chat_member", "my_chat_member",
                "edited_message", "channel_post",
                # HitFest spectator predictions (Topic 33): per-user votes on the
                # non-anonymous winner poll arrive as poll_answer updates. The
                # HitFest PollAnswerHandler records only its own prediction polls.
                "poll_answer",
            ],
        )

    except Exception:
        logger.exception("Bot crashed")
        if ai_supervisor is not None:
            ai_supervisor.stop()
        raise
    finally:
        if ai_supervisor is not None:
            ai_supervisor.stop()
        if polling_lease is not None:
            polling_lease.close()


if __name__ == "__main__":
    main()
