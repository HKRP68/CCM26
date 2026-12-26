"""The main bot's tournament commands, answered by Stats HQ.

The cards are the main bot's own handlers, so the figures, filters and buttons
are the same in both bots. Only commands that show something are here. Playing,
drafting and admin commands change matches that live in the main bot's memory,
so those names get a link to the main bot instead.

Nothing is saved: ``stats_bot.py`` gives this process a database session whose
``commit`` never reaches the database.
"""
from importlib import import_module
import logging
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import CallbackQueryHandler, CommandHandler, MessageHandler, filters

from services import tournament_service as TS
from services.stats_hub import shared_commands as shared

logger = logging.getLogger(__name__)
ANY, LEAGUE, LETSPLAY, WITH_ID, FREE = "any", "challenge", "letsplay", "id", "free"

# (names, handler, which tournament it is about). ``id`` handlers look the
# tournament up themselves, so they are given its number.
VIEWS = (
    ("statstour tstats", "tournament:statstour_handler", ANY),
    ("tournamentstats", "tournament:tournamentstats_handler", ANY),
    ("tpotm", "tournament:tpotm_handler", ANY),
    ("fieldingstats", "tournament:fieldingstats_handler", ANY),
    ("tourevidence", "tournament_evidence:tourevidence_handler", ANY),
    ("mvp tourmvp ctmvp", "tournament_mvp:mvp_handler", ANY),
    ("tteam tott teamoftournament", "tournament_admin:tteam_handler", ANY),
    ("tbracket bracket", "tournament_admin:tbracket_handler", ANY),
    ("clsd clschedule ctsd", "cl_tournament:clsd_handler", ANY),
    ("teamowner teamowners towner", "cl_tournament:teamowner_handler", ANY),
    ("teamtourstats teamstour myteamstats tts", "cl_tournament:teamtourstats_handler", ANY),
    ("ctour ctournament thub", "cl_tournament:ctour_handler", LEAGUE),
    ("cttable ctpoints", "cl_tournament:cttable_handler", LEAGUE),
    ("ctfixtures ctfix", "cl_tournament:ctfixtures_handler", LEAGUE),
    ("ctteams", "cl_tournament:ctteams_handler", LEAGUE),
    ("ctinjuries ctinjury", "cl_tournament:ctinjuries_handler", LEAGUE),
    ("ctqual tqualify", "qualification_race:ctqual_handler", LEAGUE),
    ("clsquad csquad ctsquad", "challenge_squad:clsquad_handler", LEAGUE),
    ("lpt lptournament", "lp_tournament:lpt_handler", LETSPLAY),
    ("lptable lptpoints", "lp_tournament:lptable_handler", LETSPLAY),
    ("lptfixtures lptfix", "lp_tournament:lptfixtures_handler", LETSPLAY),
    ("lptteams", "lp_tournament:lptteams_handler", LETSPLAY),
    ("lptstats", "lp_tournament:lptstats_handler", LETSPLAY),
    ("tvs", "tournament_duels:tvs_handler", WITH_ID),
    ("svs", "tournament_duels:svs_handler", WITH_ID),
    ("th2h", "tournament_duels:th2h_handler", WITH_ID),
    ("frivalry frh2h", "franchise_rivalry:frivalry_handler", WITH_ID),
    ("tnrr", "tournament_nrr:tnrr_handler", WITH_ID),
    ("cttoday", "tournament_today:cttoday_handler", WITH_ID),
    ("ctschedule", "tournament_daily_schedule:ctschedule_handler", WITH_ID),
    ("ctactivity", "tournament_professionalism:ctactivity_handler", WITH_ID),
    ("ctfitness", "tournament_professionalism:ctfitness_handler", WITH_ID),
    ("seasons tlegacy", "league_seasons:seasons_handler", FREE),
    ("tourhelp thelp tournamenthelp", "tournament_help:tourhelp_handler", FREE),
    ("mtctable", "mtc:mtctable_handler", FREE),
    ("mtcrank", "mtc:mtcrank_handler", FREE),
    ("mtcstats", "mtc:mtcstats_handler", FREE),
    ("mtchonours", "mtc:mtchonours_handler", FREE),
)
BUTTONS = (
    (r"^stour_", "tournament:statstour_callback", ANY),
    (r"^tstat_", "tournament:tournamentstats_callback", ANY),
    (r"^mvp_", "tournament_mvp:mvp_callback", ANY),
    (r"^ls_", "league_seasons:seasons_callback", FREE),
    (r"^ctv_", "cl_tournament:ct_view_callback", LEAGUE),
    (r"^ctsd_", "cl_tournament:clsd_pick_callback", ANY),
    (r"^ctts_", "cl_tournament:teamtourstats_pick_callback", ANY),
    (r"^ctq:", "qualification_race:ctqual_callback", LEAGUE),
    (r"^clsq_", "challenge_squad:clsquad_callback", LEAGUE),
    (r"^ctd:", "tournament_today:cttoday_callback", LEAGUE),
    (r"^lptv_", "lp_tournament:lpt_view_callback", LETSPLAY),
    (r"^lptstat_", "lp_tournament:lptstats_callback", LETSPLAY),
    (r"^wt20f:", "t20_championship:fixture_page_callback", FREE),
    (r"^wt20s:", "t20_championship:leaderboard_callback", FREE),
)
# Main bot names whose answer is one of Stats HQ's own cards, with the words
# that pick it.
OWN = {"ttable": "table", "tfixtures": "fixtures", "tpending": "fixtures", "tlive": "live", "tresults": "results", "tcompare": "compare",
       "tform": "form", "tfinishers": "leaders finisher", "treport": "poster", "tanalytics": "phases", "tscout": "scout"}
NAMES = frozenset(name for names, _path, _about in VIEWS for name in names.split()) | frozenset(OWN)
# Every card once, under its best-known name; ``slash_menu`` adds the aliases.
MENU = (
    ("statstour", "Any player's stats, with filters"), ("tournamentstats", "Every leaderboard"), ("fieldingstats", "Catches, drops and lives"),
    ("tourevidence", "Match evidence and qualification history"),
    ("mvp", "Most valuable players"), ("tpotm", "Player of the Match awards"), ("seasons", "League Seasons: champions, awards, records"),
    ("tvs", "Batter v bowler"), ("svs", "Batter v bowler, all seasons"), ("frivalry", "Two teams across seasons"), ("th2h", "Captain v captain"),
    ("ctour", "Tournament front page"), ("cttable", "League points table"), ("ctfixtures", "This round's fixtures"),
    ("ctteams", "Teams and owners"), ("teamtourstats", "A team in numbers"), ("clsd", "One team's schedule"), ("clsquad", "A squad and its ratings"),
    ("ctinjuries", "Who is injured"), ("ctqual", "Who can still qualify"), ("tnrr", "How net run rate was worked out"),
    ("tteam", "Team of the Tournament"), ("tbracket", "Playoff bracket"), ("lpt", "Lets Play tournament"), ("lptable", "Lets Play points table"),
    ("lptfixtures", "Lets Play fixtures"), ("lptteams", "Lets Play teams"), ("lptstats", "Lets Play leaderboards"),
    ("teamowner", "Who owns each team"), ("cttoday", "Today's matches"), ("ctschedule", "The daily schedule"),
    ("ctactivity", "How active each captain is"), ("ctfitness", "Fitness of a squad"),
    ("mtctable", "Test Championship table"), ("mtcrank", "Test Championship rankings"),
    ("mtcstats", "Test Championship stats"), ("mtchonours", "Test Championship honours"), ("tourhelp", "Every tournament command"),
)
# Where "Open in Stats HQ" goes under a card, when a page matches it.
#: Long, foldable answers people page through: sent as text at once, no picture.
PLAIN = {"statstour", "seasons", "tourevidence"}
PAGES = {"tourevidence": "stats/evidence", "fieldingstats": "stats/evidence/fielding", "statstour": "stats/filter", "tournamentstats": "stats", "seasons": "stats/seasons", "tnrr": "table", "cttable": "table", "lptable": "table",
         "ctfixtures": "matches", "lptfixtures": "matches", "ctteams": "stats/teams", "lptteams": "stats/teams", "tteam": "media/xi"}
def slash_menu():
    """All the names this bot answers, for Telegram's "/" menu (at most 100)."""
    from handlers.stats_bot import BOT_COMMANDS
    from handlers.stats_reports import COMMANDS
    listed = {name for name, _what in MENU}
    same = [(name, next(n for n in names.split() if n in listed)) for names, _path, _about in VIEWS for name in names.split() if name not in listed]
    same += [(name, target) for name, target in OWN.items()]
    main = [*BOT_COMMANDS[:-1], *COMMANDS, *MENU]
    # Second names work whether or not they fit; only the menu has a limit.
    return [*main, *((name, f"Same as /{target}") for name, target in same[:98 - len(main)]), BOT_COMMANDS[-1], ("start", "Start the bot")]


MAIN_ONLY = ("Playing matches, drafts and admin tools run in the main bot, where the live match is. "
             "Everything that shows tables, stats and records works here: /help lists it.")


def _load(path):
    module, name = path.split(":")
    return getattr(import_module(f"handlers.{module}"), name)


def _pick(tournament_id, kind, held):
    """The tournament a command is about, as ``(id, its kind)``.

    The one named, else the one this chat chose, else the one being played,
    else the latest finished one, so stats don't vanish after the final.
    """
    from database import get_session
    from services.stats_hub import book, views
    session = get_session()
    try:
        if tournament_id:
            tour = book.visible(session, tournament_id)
            return (tour.id, TS.tournament_kind(tour)) if tour is not None else None
        rows = [t for t in views.tournaments(session) if kind is None or t["kind"] == kind]
        row = next((t for t in rows if t["id"] == held), rows[0] if rows else None)
        return (row["id"], row["kind"]) if row else None
    finally:
        session.close()


def _addressed(update, context):
    from handlers.stats_bot import _meant_for_me
    return context.application.bot_data.get("stats_all_commands") or _meant_for_me(update, context)


async def _mine(update, context, shared_name):
    """Whether to answer here. In a supergroup a stats name is ours unless the main bot was first."""
    import asyncio
    from handlers.stats_bot import _meant_for_me
    if _meant_for_me(update, context):
        return True
    message = getattr(update, "message", None)
    if shared_name and message is not None and update.effective_chat.type == "supergroup":
        first = await asyncio.to_thread(shared.claim, update.effective_chat.id, message.message_id, "hq")
        if first is not None:
            return first
    return bool(context.application.bot_data.get("stats_all_commands"))


def _name(path):
    return re.split(r"[:_]", path.split(":")[1])[0]


def _page(path):
    """The Mini App page for a handler in ``VIEWS``."""
    return PAGES.get(_name(path), "")


async def _run(*args, **named):
    from handlers.stats_bot import patiently
    async with patiently(args[1]):
        await _run_now(*args, **named)


async def _run_now(handler, update, context, about, tournament_id=None, page="", draw=True):
    """Call a main bot handler with its tournament chosen and pictures on."""
    import asyncio
    from handlers.stats_bot import link_button
    from services.stats_hub import delivery
    kind = about if about in (LEAGUE, LETSPLAY) else None
    chosen = None
    if about != FREE:
        chosen = await asyncio.to_thread(_pick, tournament_id, kind, context.chat_data.get("tournament"))
        if chosen is None:
            await _tell(update, "That tournament isn't available. /tournaments lists them." if tournament_id else
                        "There is no Lets Play tournament yet." if kind == LETSPLAY else "No tournament has started yet.")
            return
        if kind and chosen[1] != kind:
            await _tell(update, "That tournament is a Lets Play one: use /lpt, /lptable or /lptstats." if chosen[1] == LETSPLAY else
                        "That tournament is a Challenge League one: use /ctour, /cttable or /tournamentstats.")
            return
    about_id = chosen
    if chosen is None and page:
        about_id = await asyncio.to_thread(_pick, None, None, context.chat_data.get("tournament"))
    button = link_button(context, update.effective_chat, "Open in Stats HQ", f"/t/{about_id[0]}" + (f"/{page}" if page else "")) if about_id else None
    with delivery.pictures(chosen[0] if chosen else None, button=button, draw=draw):
        # Handlers for any tournament ask for the running Challenge League one,
        # so the choice answers under that name.
        with TS.viewing(chosen[0] if chosen else None, kind or TS.KIND_CHALLENGE):
            await handler(update, context)


async def _tell(update, text):
    if update.callback_query is not None:
        await update.callback_query.answer(text[:190], show_alert=True)
    else:
        await update.effective_message.reply_text(text)


def warm():
    """Read what the long answers need, so the first person asking doesn't wait for it.

    Every finished match is opened once here; after that a player's career and
    the records only add figures up.
    """
    from database import get_session
    from handlers import league_seasons, tournament
    from models import TournamentPlayerStats
    from services import league_season_service as LS, player_stat_splits as splits
    chosen = _pick(None, None, None)
    session = get_session()
    try:
        leagues = [series.id for series in LS.series_list(session, active_only=True)][:3]
        star = (session.query(TournamentPlayerStats.name).filter_by(tournament_id=chosen[0])
                .order_by(TournamentPlayerStats.bat_runs.desc()).limit(1).scalar()) if chosen else None
    finally:
        session.close()
    if star:
        tournament._player_cards(chosen[0], star, splits.parse_filters([]), None, [])
        league_seasons._prepare_seasons(star, 0)
    for number in leagues:
        league_seasons._prepare_callback("o", number, "0", 0)
        league_seasons._prepare_callback("r", number, "0-runs", 0)
        league_seasons._prepare_callback("f", number, "0-hands", 0)


def _command(path, about, shared_name=False):
    async def handler(update, context):
        if update.effective_message is None or not await _mine(update, context, shared_name):
            return
        args, number = list(context.args or []), None
        if about != FREE and args and re.fullmatch(r"#\d{1,9}", args[0]):
            number = int(args[0][1:])
        if about == WITH_ID and number is None:
            import asyncio
            chosen = await asyncio.to_thread(_pick, None, None, context.chat_data.get("tournament"))
            if chosen:
                number = chosen[0]
                context.args = [f"#{number}", *args]
        elif about in (LEAGUE, LETSPLAY) and number is not None:
            context.args = args[1:]  # these handlers take the tournament from ``viewing``
        if about == LETSPLAY and number is not None:
            context.chat_data["tournament"] = number  # its buttons don't carry the number
        page = _page(path)
        if _name(path) == "tourevidence":
            from services.stats_hub.evidence import CATEGORIES
            words = args[1:] if number else args
            if words and words[0].lower() in CATEGORIES:
                page += "/" + words[0].lower()
                if words[0].lower() == "investment" and len(words) > 1:
                    from services.stats_hub.investment import SOURCES
                    if words[1].lower() in SOURCES:
                        page += "/" + words[1].lower()
        await _run(_load(path), update, context, about, number, page, _name(path) not in PLAIN)
    return handler


def _own(target):
    from handlers.stats_bot import _command as own_card
    name, *words = target.split()
    show = own_card(name)

    async def handler(update, context):
        if update.effective_message is not None and _addressed(update, context):
            context.args = [*words, *(context.args or [])]
            await show(update, context)
    return handler


def _button(path, about):
    async def handler(update, context):
        data = update.callback_query.data or ""
        if data.startswith("ctd:") and ":tag:" in data:
            await _tell(update, "Calling players to a match works in the main bot.")
            return
        await _run(_load(path), update, context, about, page=_page(path), draw=_name(path) not in PLAIN)
    return handler


# ── Names set by an admin, and names that belong to the main bot ─────

def main_bot_names():
    """Tournament commands that change something, so only the main bot has them."""
    from handlers.stats_bot import BOT_COMMANDS
    from handlers.stats_reports import COMMANDS
    from handlers.tournament_help import all_commands
    # The rest are the main bot's match coordination commands.
    extra = "cltour cltours tdynamics tournamentonly touronly tready tbusy tavailable tchallenge tfans tagteam ctstrict tours mytours cmtours createtour livematch".split()
    return (set(all_commands()) | set(extra)) - NAMES - {name for name, _what in (*BOT_COMMANDS, *COMMANDS)}


def _named(command):
    """What an admin-named command such as ``/tipltable`` shows, or ``None``."""
    from database import get_session
    from handlers import challenge
    session = get_session()
    try:
        hit = challenge.is_tournament_view_command(command, session)
        league, view = hit if hit else (challenge.is_fixtures_command(command, session), "info")
        if league is not None:
            running = TS.get_active_tournament(session, league_id=league.id)
            if running is None:
                from services.stats_hub import book
                tour = book.visible_query(session)
                from models import Tournament
                running = tour.filter(Tournament.league_id == league.id).order_by(Tournament.id.desc()).first()
            return ("league", league.id, view, running.id if running else None)
        from services import t20_championship as cup
        found = cup.find_command(session, command)
        if found:
            return ("cup", found[1])
        if challenge.is_tournament_command(command, session) is not None:
            return ("main",)
        return None
    finally:
        session.close()


async def ask(update, context, command, args):
    """Answer a command that came with a link from the main bot."""
    context.args = list(args)
    for names, path, about in VIEWS:
        if command in names.split():
            return await _command(path, about)(update, context)
    if command in OWN:
        return await _own(OWN[command])(update, context)
    if re.fullmatch(r"[a-z0-9_]{1,40}", command):
        await _by_name(update, context, command, True)


async def other(update, context):
    """Every command that isn't registered by name."""
    message = update.effective_message
    words = ((message.text or "") if message else "").split()
    if not words:
        return
    command, _at, bot = words[0][1:].lower().partition("@")
    if bot and bot != (context.bot.username or "").lower():
        return
    if not re.fullmatch(r"[a-z0-9_]{1,40}", command):
        return
    context.args = words[1:]
    await _by_name(update, context, command, _addressed(update, context))


async def _by_name(update, context, command, addressed):
    """A name an admin chose, or one of the main bot's. Unaddressed, only a league's stats are ours."""
    import asyncio
    message = update.effective_message
    if not addressed and update.effective_chat.type != "supergroup":
        return
    if command in main_bot_names():
        if addressed:
            await point_to_main(update, context)
        return
    try:
        found = await asyncio.to_thread(_named, command)
    except Exception:
        logger.exception("command lookup failed")
        if not addressed:
            return
        await message.reply_text("That couldn't be loaded. Try again in a minute.")
        return
    if found and found[0] == "league" and found[2] in shared.VIEWS:
        if not await _mine(update, context, True):
            return
    elif not addressed:
        return
    if found and found[0] == "league" and found[3]:
        from handlers.cl_tournament import show_tournament_view
        league_id, view = found[1:3]

        async def show(update, context):
            await show_tournament_view(update, context, league_id, view)
        await _run(show, update, context, LEAGUE, found[3])
    elif found and found[0] == "league":
        await message.reply_text("This league hasn't started a tournament yet.")
    elif found and found[0] == "cup" and found[1] not in ("play", "deadline"):
        async def show_cup(update, context):
            from database import get_session
            from handlers.t20_championship import dispatch
            session = get_session()
            try:
                await dispatch(update, context, session, command)
            finally:
                session.close()
        await _run(show_cup, update, context, FREE)
    elif found:
        await point_to_main(update, context)
    elif update.effective_chat.type == "private" or "@" in (message.text or "").split()[0]:
        await message.reply_text(f"I don't know /{command}. /help lists what I can show; matches and everything else are in the main bot.")


async def point_to_main(update, context):
    name = context.application.bot_data.get("stats_main_bot")
    button = InlineKeyboardMarkup([[InlineKeyboardButton("Open the main bot", url=f"https://t.me/{name}")]]) if name else None
    await update.effective_message.reply_text(MAIN_ONLY, reply_markup=button)


async def unknown_button(update, context):
    await update.callback_query.answer("That button works in the main bot.", show_alert=True)


def register(application):
    for names, path, about in VIEWS:
        ours = [name for name in names.split() if name in shared.COMMANDS]
        rest = [name for name in names.split() if name not in shared.COMMANDS]
        for group, shared_name in ((ours, True), (rest, False)):
            if group:
                application.add_handler(CommandHandler(group, _command(path, about, shared_name)))
    for name, target in OWN.items():
        application.add_handler(CommandHandler(name, _own(target)))
    for pattern, path, about in BUTTONS:
        application.add_handler(CallbackQueryHandler(_button(path, about), pattern=pattern))
    application.add_handler(MessageHandler(filters.COMMAND, other))
    application.add_handler(CallbackQueryHandler(unknown_button))
