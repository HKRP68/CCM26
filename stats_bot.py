"""Stats HQ: the separate tournament stats bot and its Mini App.

Run ``python stats_bot.py`` with a new STATS_BOT_TOKEN and the main bot's
DATABASE_URL. One process answers Telegram and serves the Mini App. It only
reads: it creates no tables and runs no migrations, and the only things it writes
are notes: what it posted after a match (``services/stats_hub/after_match.py``),
what it told team owners and who doesn't want that (``owner_news.py``), what it posted
during a franchise draft (``services/stats_hub/draft_posts.py``), and which
commands it answers (``services/stats_hub/shared_commands.py``).
Importing this module does no database or network work.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
import re
import sys
import threading
import time
from typing import Mapping
import uuid
from urllib.parse import urlsplit

logger = logging.getLogger("stats_bot")


@dataclass(frozen=True)
class Settings:
    token: str = field(repr=False)
    database_url: str = field(repr=False)
    site: str | None = None
    port: int = 8080
    main_bot: str | None = None
    all_commands: bool = False
    post_chats: tuple = ()
    draft_chats: tuple = ()
    keep_awake: bool = False
    owner_news: bool = True


#: Where the points table and the cap holders go after each match, unless STATS_POST_CHAT says otherwise:
#: the group the tournament's news goes to (its first match's group, or where /tsetchat was sent).
POST_CHAT = "group"
#: Where franchise draft graphics go, unless STATS_DRAFT_CHAT says otherwise: the official channel.
DRAFT_CHAT = "@cricmasterultra"
#: A question sent while we were down is still answered when it is no older than this.
FRESH_SECONDS = 15 * 60
STALE = "I was offline when you sent that. Please send it again."
#: During a deploy the old and the new copy poll side by side for a while. Only a
#: conflict that goes on for longer means the token really runs somewhere else.
CONFLICT_PATIENCE, CONFLICT_GAP = 300, 90
AWAKE_EVERY = 600


class Health:
    """What /healthz reports: ready only while the bot is really polling."""

    def __init__(self, timeout=60):
        self.ready, self.stage, self.timeout, self.beat_at = False, "starting", timeout, 0.0

    def beat(self):
        self.beat_at = time.monotonic()

    def snapshot(self):
        fresh = self.ready and time.monotonic() - self.beat_at < self.timeout
        return dict(ready=fresh, status="ready" if fresh else "stalled" if self.ready else self.stage)


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    values = os.environ if environ is None else environ
    token = values.get("STATS_BOT_TOKEN", "").strip()
    if not re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{20,}", token):
        raise ValueError("Set STATS_BOT_TOKEN to the new bot's BotFather token.")
    # Two processes polling one token knock each other off Telegram.
    for name in ("BOT_TOKEN", "FRANCHISE_BOT_TOKEN"):
        if token == values.get(name, "").strip():
            raise ValueError(f"STATS_BOT_TOKEN is the same as {name}. Create a new bot with @BotFather.")
    database_url = values.get("STATS_DATABASE_URL", "").strip() or values.get("DATABASE_URL", "").strip()
    if re.search(r"\s", database_url) or not database_url.startswith(
            ("sqlite:///", "postgresql://", "postgres://", "postgresql+psycopg2://")):
        raise ValueError("Set DATABASE_URL or STATS_DATABASE_URL to the main bot's database.")
    site = (values.get("STATS_WEBAPP_URL", "").strip() or values.get("RENDER_EXTERNAL_URL", "").strip()).rstrip("/")
    if site:
        parts = urlsplit(site)
        if parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment:
            raise ValueError("STATS_WEBAPP_URL must be this service's https address, like https://stats.example.com.")
    try:
        port = int(values.get("PORT", "").strip() or 8080)
    except ValueError:
        raise ValueError("PORT must be a number.") from None
    if not 1 <= port <= 65535:
        raise ValueError("PORT must be between 1 and 65535.")
    main_bot = values.get("STATS_MAIN_BOT_USERNAME", "").strip().lstrip("@")
    if main_bot and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", main_bot):
        raise ValueError("STATS_MAIN_BOT_USERNAME must be the main bot's username, without a link.")
    group = values.get("STATS_GROUP_COMMANDS", "").strip().lower()
    if group not in ("", "addressed", "all"):
        raise ValueError("STATS_GROUP_COMMANDS must be 'addressed' or 'all'.")
    chats = values.get("STATS_POST_CHAT", "").strip() or POST_CHAT
    chats = () if chats.lower() in ("off", "none", "no") else tuple(dict.fromkeys(filter(None, re.split(r"[\s,;]+", chats))))
    chats = tuple(POST_CHAT if chat.lower() == POST_CHAT else chat for chat in chats)
    if not all(re.fullmatch(r"group|@[A-Za-z][A-Za-z0-9_]{3,31}|-\d{5,20}", chat) for chat in chats):
        raise ValueError("STATS_POST_CHAT must be group (each tournament's own group), a channel like @yourchannel, a chat ID like -1001234567890, or off.")
    drafts = values.get("STATS_DRAFT_CHAT", "").strip() or DRAFT_CHAT
    drafts = () if drafts.lower() in ("off", "none", "no") else tuple(dict.fromkeys(filter(None, re.split(r"[\s,;]+", drafts))))
    if not all(re.fullmatch(r"@[A-Za-z][A-Za-z0-9_]{3,31}|-\d{5,20}", chat) for chat in drafts):
        raise ValueError("STATS_DRAFT_CHAT must be a channel like @yourchannel, a chat ID like -1001234567890, or off.")
    awake = values.get("STATS_KEEP_AWAKE", "").strip().lower()
    if awake not in ("", "on", "off"):
        raise ValueError("STATS_KEEP_AWAKE must be on or off.")
    letters = values.get("STATS_OWNER_NEWS", "").strip().lower()
    if letters not in ("", "on", "off"):
        raise ValueError("STATS_OWNER_NEWS must be on or off.")
    return Settings(keep_awake=awake == "on", owner_news=letters != "off", token=token, database_url=database_url, site=site or None, port=port, main_bot=main_bot or None, all_commands=group == "all", post_chats=chats, draft_chats=drafts)


def configure_environment(settings: Settings) -> None:
    """Point the shared modules at this bot before any of them is imported."""
    for name, field_name, value in (("config", "BOT_TOKEN", settings.token), ("database", "DATABASE_URL", settings.database_url)):
        module = sys.modules.get(name)
        if module is not None and getattr(module, field_name, value) != value:
            raise RuntimeError("Start stats_bot.py in its own process, before the main application is imported.")
    os.environ["BOT_TOKEN"] = settings.token
    os.environ["DATABASE_URL"] = settings.database_url
    # Reading needs few connections; the main bot needs the rest.
    os.environ.setdefault("DB_POOL_SIZE", "4")
    os.environ.setdefault("DB_MAX_OVERFLOW", "4")


def _only_a_season(row):
    """A changed season, or a tournament whose list of linked seasons changed."""
    from sqlalchemy import inspect
    if row.__tablename__ == "tournaments":
        return {a.key for a in inspect(row).attrs if a.history.has_changes()} <= {"linked_seasons_json"}
    return row.__tablename__ == "league_seasons"


def read_only(factory):
    """Make a session factory whose sessions can never save.

    Some of the main bot's screens tidy a record while they show it. Here that
    tidying is seen by the answer being written and then undone.
    """
    kind = factory.class_

    class ReadOnlySession(kind):
        def commit(self):
            self.flush()

        def flush(self, objects=None):
            # Bringing a season up to date only fills in fields the answer reads
            # from the same objects. Sending that would lock the row until this
            # session ends, with the main bot waiting to write it, and take every
            # later question of the session past the memory.
            if not all(map(_only_a_season, self.dirty)) or self.new or self.deleted:
                super().flush(objects)

    factory.class_ = ReadOnlySession
    return factory


def remember_reads(database):
    """Keep what was read until it changes; the database is far from the app."""
    if database.engine.dialect.name != "postgresql":
        return None  # only PostgreSQL says which tables were written to
    from services.stats_hub import book, dbcache
    memory = dbcache.install(database.engine, database.SessionLocal)
    book.SIGNATURE_TTL = 0  # looking a result up costs nothing now
    return memory.start()


class _RedactingFormatter(logging.Formatter):
    def __init__(self, settings: Settings):
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self.secrets = (settings.token, settings.database_url)

    def format(self, record):
        value = super().format(record)
        for secret in self.secrets:
            value = value.replace(secret, "[redacted]")
        return re.sub(r"bot\d{5,}:[A-Za-z0-9_-]{20,}", "bot[redacted]", value)


def configure_logging(settings: Settings) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(_RedactingFormatter(settings))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    for name in ("httpx", "httpcore", "werkzeug", "apscheduler"):
        logging.getLogger(name).setLevel(logging.WARNING)


async def _error_handler(update, context):
    from telegram.error import Conflict
    if isinstance(context.error, Conflict):
        _conflict(context.application)
        return
    # Network errors can carry request addresses with the token in them. Where it went wrong can't.
    trace = context.error.__traceback__
    while trace is not None and trace.tb_next is not None:
        trace = trace.tb_next
    where = f" at {os.path.basename(trace.tb_frame.f_code.co_filename)}:{trace.tb_lineno}" if trace else ""
    logger.error("Update failed (%s%s).", type(context.error).__name__, where)
    await _apologise(update, context.error)


async def _apologise(update, error):
    """Nobody who asked something is left without a reply."""
    from telegram import Update
    from telegram.error import BadRequest, TelegramError
    from handlers.stats_bot import SORRY
    # When Telegram itself didn't take the answer, it may still have arrived, or nothing else would.
    if not isinstance(update, Update) or isinstance(error, TelegramError) and not isinstance(error, BadRequest):
        return
    try:
        if update.callback_query is not None:
            await update.callback_query.answer(SORRY, show_alert=True)
        elif update.effective_message is not None:
            await update.effective_message.reply_text(SORRY)
    except Exception as exc:
        logger.warning("The apology was not sent (%s).", type(exc).__name__)


def _conflict(application):
    data, now = application.bot_data, time.monotonic()
    first, last = data.get("stats_conflict") or (now, now)
    if now - last > CONFLICT_GAP:
        first = now
    data["stats_conflict"] = (first, now)
    health = data.get("stats_health")
    if now - first < CONFLICT_PATIENCE:
        logger.warning("Another copy of this bot is polling, as during a deploy. Trying again.")
        return
    logger.error("Another process is polling this bot's token. Run only one instance.")
    if health is not None:
        health.ready, health.stage = False, "conflict"
    application.stop_running()


async def _skip_stale(update, context):
    """Messages wait at Telegram while we are down; hours later the answer is no use."""
    from datetime import datetime, timezone
    from telegram.ext import ApplicationHandlerStop
    message = update.message
    if message is None or (datetime.now(timezone.utc) - message.date).total_seconds() <= FRESH_SECONDS:
        return
    told = context.application.bot_data.setdefault("stats_told_stale", {})
    now = time.monotonic()
    if message.chat.type == "private" and now - told.get(message.chat_id, -FRESH_SECONDS) >= FRESH_SECONDS:
        told[message.chat_id] = now  # once is enough for everything that waited
        try:
            await message.reply_text(STALE)
        except Exception as exc:
            logger.warning("A late message was not answered (%s).", type(exc).__name__)
    raise ApplicationHandlerStop


async def _heartbeat(context):
    context.application.bot_data["stats_health"].beat()


async def _say_running(context):
    """Tell the main bot that it can leave the stats commands to us."""
    import asyncio
    from services.stats_hub import shared_commands
    data = context.application.bot_data
    if not data["stats_health"].snapshot()["ready"]:
        return
    try:
        await asyncio.to_thread(shared_commands.beat, *data["stats_who"])
    except Exception as exc:
        # Before the main bot's first start with this version the table isn't there.
        logger.warning("The main bot could not be told that Stats HQ is running (%s).", type(exc).__name__)


async def _stay_awake(context):
    """A visit to our own public address, so a free host doesn't put us to sleep."""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            await client.get(context.application.bot_data["stats_site"] + "/livez")
    except Exception as exc:
        logger.warning("The visit that keeps this service awake failed (%s).", type(exc).__name__)


async def _sync_menu(context):
    """Commands and the menu button. Polling never waits for these."""
    from telegram import BotCommand, MenuButtonWebApp, WebAppInfo
    from handlers.stats_commands import slash_menu
    attempt, site = int(context.job.data or 0), context.application.bot_data.get("stats_site")
    try:
        await context.bot.set_my_commands([BotCommand(*item) for item in slash_menu()])
        if site:
            await context.bot.set_chat_menu_button(menu_button=MenuButtonWebApp("Stats HQ", WebAppInfo(site + "/")))
    except Exception as exc:
        logger.warning("Menu update delayed (%s).", type(exc).__name__)
        if attempt < 5:
            context.job_queue.run_once(_sync_menu, min(300, 15 * 2 ** attempt), data=attempt + 1)


async def _post_init(application):
    data = application.bot_data
    me = await application.bot.get_me()
    data["stats_main_app"] = bool(getattr(me, "has_main_web_app", False))
    data["stats_bot_link"] = dict(name=me.username, app=data["stats_main_app"])
    data["stats_health"].beat()
    application.job_queue.run_repeating(_heartbeat, interval=10, first=1)
    application.job_queue.run_once(_sync_menu, 0, data=0)
    from services.stats_hub.shared_commands import BEAT
    data["stats_who"] = (uuid.uuid4().hex, me.id, me.username, bool(getattr(me, "can_read_all_group_messages", False)), data["stats_main_app"])
    application.job_queue.run_repeating(_say_running, interval=BEAT, first=3)
    if not data["stats_who"][3]:
        logger.info("Group privacy is on: in groups where this bot isn't an admin it only sees commands that name it.")
    if data.get("stats_keep_awake") and data.get("stats_site"):
        application.job_queue.run_repeating(_stay_awake, interval=AWAKE_EVERY, first=AWAKE_EVERY)
    if data.get("stats_post_chats"):
        from services.stats_hub.after_match import EVERY, Desk
        application.job_queue.run_repeating(Desk(data["stats_post_chats"]).look, interval=EVERY, first=10, name="after_match",
                                            job_kwargs=dict(max_instances=1, coalesce=True, misfire_grace_time=60))
        logger.info("After each tournament match, posting to %s.", ", ".join("the tournament's group" if c == POST_CHAT else c for c in data["stats_post_chats"]))
    if data.get("stats_owner_news"):
        from services.stats_hub.after_match import EVERY
        from services.stats_hub.owner_news import Letters
        application.job_queue.run_repeating(Letters().look, interval=EVERY, first=15, name="owner_news",
                                            job_kwargs=dict(max_instances=1, coalesce=True, misfire_grace_time=60))
        from services.stats_hub import ready_news
        application.job_queue.run_repeating(ready_news.ReadyDesk().look, interval=ready_news.EVERY, first=25, name="match_ready",
                                            job_kwargs=dict(max_instances=1, coalesce=True, misfire_grace_time=60))
        logger.info("Team owners get a private message before their matches and after each one.")
    from handlers import stats_pictures
    application.job_queue.run_repeating(stats_pictures.tell, interval=stats_pictures.EVERY, first=12, name="own_pictures",
                                        job_kwargs=dict(max_instances=1, coalesce=True, misfire_grace_time=30))
    from services.stats_hub import coach_desk
    # The coach draft and the pitch draft themselves are in the Draft-auction bot (franchise_bot.py).
    application.job_queue.run_repeating(coach_desk.ClubDesk(data.get("stats_post_chats") or (), private=bool(data.get("stats_owner_news"))).look, interval=coach_desk.CLUBS_EVERY, first=5, name="clubs",
                                        job_kwargs=dict(max_instances=1, coalesce=True, misfire_grace_time=30))
    if data.get("stats_draft_chats"):
        from services.stats_hub import draft_posts
        application.job_queue.run_repeating(draft_posts.DraftDesk(data["stats_draft_chats"]).look, interval=draft_posts.EVERY, first=20, name="draft_posts",
                                            job_kwargs=dict(max_instances=1, coalesce=True, misfire_grace_time=60))
        logger.info("Franchise draft graphics go to %s.", ", ".join(data["stats_draft_chats"]))
    data["stats_health"].ready = True


async def _post_stop(application):
    health = application.bot_data["stats_health"]
    health.ready, health.stage = False, "stopping"
    who = application.bot_data.get("stats_who")
    if who:
        import asyncio
        from services.stats_hub import shared_commands
        try:
            await asyncio.to_thread(shared_commands.rest, who[0])
        except Exception as exc:
            logger.warning("The main bot could not be told that Stats HQ stops (%s).", type(exc).__name__)


def build_application(settings: Settings, health: Health | None = None):
    """The Telegram side, without touching the database or the network."""
    configure_environment(settings)
    from services.rich_message_defaults import install_rich_defaults
    install_rich_defaults()
    # The eight seconds the main bot allows a card is too short with a picture on it.
    from services import rich_message
    rich_message.NATIVE_TIMEOUT_SECONDS = 45.0
    from telegram import Update
    from telegram.ext import ApplicationBuilder, TypeHandler
    from telegram.request import HTTPXRequest
    from handlers.stats_bot import register
    from services.stats_hub.delivery import HubBot
    bot = HubBot(settings.token, request=HTTPXRequest(connection_pool_size=32, pool_timeout=30, connect_timeout=15, read_timeout=35, write_timeout=30),
                 get_updates_request=HTTPXRequest(connection_pool_size=1, read_timeout=40, connect_timeout=15))
    application = ApplicationBuilder().bot(bot).concurrent_updates(8).post_init(_post_init).post_stop(_post_stop).build()
    application.bot_data.update(stats_site=settings.site, stats_health=health or Health(), stats_main_bot=settings.main_bot,
                                stats_all_commands=settings.all_commands, stats_post_chats=settings.post_chats, stats_draft_chats=settings.draft_chats, stats_keep_awake=settings.keep_awake, stats_owner_news=settings.owner_news)
    application.add_handler(TypeHandler(Update, _skip_stale), group=-1)
    register(application)
    application.add_error_handler(_error_handler)
    return application


def _warm_pictures():
    try:
        from services.stats_hub.media import warm
        logger.info("Artwork ready (%s files copied from the database).", warm())
    except Exception as exc:
        logger.warning("Uploaded artwork could not be copied (%s). Pictures may be plain.", type(exc).__name__)


def _get_ready(app, memory):
    """Read the main pages before the first visitor, then keep the open ones fresh."""
    if memory is not None:
        try:
            app.warm()
            logger.info("Main pages ready.")
        except Exception as exc:
            logger.warning("The main pages could not be prepared (%s).", type(exc).__name__)
        memory.listeners.append(app.warm)
        try:
            from handlers.stats_commands import warm
            warm()
            logger.info("Player and season figures ready.")
        except Exception as exc:
            logger.warning("Player and season figures could not be prepared (%s).", type(exc).__name__)
    _warm_pictures()


def main() -> int:
    from dotenv import load_dotenv
    load_dotenv(os.getenv("STATS_ENV_FILE", ".env"))
    try:
        settings = load_settings()
        configure_environment(settings)
    except (ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    configure_logging(settings)
    from services.stats_hub import room
    room.settle()
    health, server = Health(), None
    try:
        import database
        read_only(database.SessionLocal)
        memory = remember_reads(database)
        application = build_application(settings, health)
        from services.stats_hub.web import Server, create_app
        app = create_app(settings.token, health.snapshot, lambda: application.bot_data.get("stats_bot_link"))
        server = Server(app, settings.port).start()
        guard = room.Guard().start()
        logger.info("Keeping inside %s MB of memory.", guard.most >> 20)
        health.stage = "telegram"
        threading.Thread(target=_get_ready, args=(app, memory), name="stats-hq-ready", daemon=True).start()
        if not settings.site:
            logger.warning("STATS_WEBAPP_URL is not set, so answers have no Mini App button.")
        logger.info("Stats HQ is starting on port %s.", settings.port)
        # What was sent while this bot slept, restarted or was deployed is answered now, not thrown away.
        application.run_polling(allowed_updates=["message", "callback_query"], drop_pending_updates=False, timeout=25, bootstrap_retries=5)
        return 0
    except Exception as exc:
        logger.error("Stats HQ could not start (%s). Check its token, database address and port.", type(exc).__name__)
        return 1
    finally:
        if server:
            server.close()


if __name__ == "__main__":
    raise SystemExit(main())
