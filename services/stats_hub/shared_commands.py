"""Which bot answers a tournament stats command: Stats HQ, unless it can't.

Both bots know ``/statstour`` and the other names in ``COMMANDS``. The main bot
leaves them to Stats HQ and only answers when Stats HQ is not running or did
not react, so a question gets one answer: never two, and never none.

They agree through ``stats_hq_notes`` in the shared database. Stats HQ writes
there every minute that it is running. In a supergroup, where both bots see a
message under the same number, whoever notes that number first answers it. The
main bot waits a moment before it tries.

The main bot creates the table. While it is missing, both bots behave as they
did before: the main bot answers, and Stats HQ only when addressed.
"""
import asyncio
from datetime import datetime, timedelta
import json
import logging
import time

logger = logging.getLogger(__name__)

#: Names about figures only. Tables, fixtures, squads and brackets stay in the
#: main bot too: captains use them to find and play their next match.
COMMANDS = frozenset(
    "statstour tournamentstats fieldingstats tourevidence mvp tourmvp ctmvp tpotm teamtourstats teamstour myteamstats tts "
    "tvs svs th2h frivalry frh2h seasons lptstats mtcstats".split())
#: The same for a league's own commands, such as /tiplstats, /tiplplayer and /tiplmvp.
VIEWS = frozenset(("stats", "player", "mvp"))

ALIVE = "alive"
BEAT, LEASE = 60, timedelta(minutes=3)
KEEP = timedelta(days=1)
WAIT = 3.0              # seconds the main bot gives Stats HQ to react
PRESENCE_SECONDS = 600  # how long it remembers whether Stats HQ is in a group


# ── The notes ────────────────────────────────────────────────────────

def _notes():
    from models import StatsHubNote
    return StatsHubNote.__table__


def _engine():
    import database
    return database.engine


def claim(chat_id, message_id, who):
    """True for the first bot to ask, False for the other, None when it can't be told."""
    from sqlalchemy.exc import IntegrityError
    try:
        with _engine().begin() as db:
            db.execute(_notes().insert().values(key=f"cmd:{chat_id}:{message_id}", value=who, at=datetime.utcnow()))
        return True
    except IntegrityError:
        return False
    except Exception as exc:
        logger.warning("Who answers could not be noted (%s).", type(exc).__name__)
        return None


def beat(run, bot_id, username, reads_all, app=False):
    """Stats HQ: say that we are running, and drop yesterday's notes."""
    from sqlalchemy.exc import IntegrityError
    notes, now = _notes(), datetime.utcnow()
    said = dict(value=json.dumps(dict(run=run, id=bot_id, name=username, all=bool(reads_all), app=bool(app))), at=now)
    with _engine().begin() as db:
        db.execute(notes.delete().where(notes.c.key.like("cmd:%") & (notes.c.at < now - KEEP)))
        known = db.execute(notes.update().where(notes.c.key == ALIVE).values(**said)).rowcount
    if not known:
        try:
            with _engine().begin() as db:
                db.execute(notes.insert().values(key=ALIVE, **said))
        except IntegrityError:
            pass  # another copy just did


def rest(run):
    """Stats HQ is stopping. A newer copy that already took over stays noted."""
    notes = _notes()
    with _engine().begin() as db:
        db.execute(notes.delete().where((notes.c.key == ALIVE) & notes.c.value.like(f'%"{run}"%')))


def running():
    """``{id, name, all, app}`` of Stats HQ while it is running, else None. ``app``: a link can open its Mini App."""
    notes = _notes()
    try:
        with _engine().connect() as db:
            row = db.execute(notes.select().where(notes.c.key == ALIVE)).first()
        if row is None or row.at < datetime.utcnow() - LEASE:
            return None
        found = json.loads(row.value)
        return found if found.get("id") and found.get("name") else None
    except Exception as exc:
        logger.warning("Stats HQ could not be looked up (%s).", type(exc).__name__)
        return None


# ── The main bot's side ──────────────────────────────────────────────

async def _presence(context, chat_id, hub):
    """``hears`` plain commands in this group, is ``deaf`` to them, is ``absent``, or ``unknown``."""
    held = context.bot_data.setdefault("stats_hq_presence", {})
    found = held.get(chat_id)
    if found and time.monotonic() < found[0]:
        return found[1]
    try:
        member = await context.bot.get_chat_member(chat_id, hub["id"])
        if member.status in ("left", "kicked") or getattr(member, "is_member", True) is False:
            state = "absent"
        elif member.status in ("administrator", "creator") or hub.get("all"):
            state = "hears"
        else:
            state = "deaf"  # Telegram's privacy mode: only addressed commands reach it
    except Exception as exc:
        logger.info("Whether Stats HQ is in chat %s is not known (%s).", chat_id, type(exc).__name__)
        state = "unknown"
    if len(held) > 2000:
        held.clear()
    held[chat_id] = (time.monotonic() + PRESENCE_SECONDS, state)
    return state


async def _point(message, hub, command, args, presence):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from services.dm_only import build_start_payload
    name = hub["name"]
    hint = {"absent": " Add it to this group and it answers here.",
            "deaf": " Make it an admin of this group and it answers here."}.get(presence, "")
    await message.reply_text(
        f"📊 Tournament stats are in @{name}. Tap for your answer.{hint}",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(
            "Open in Stats HQ", url=f"https://t.me/{name}?start={build_start_payload(command, args)}")]]))


async def leave_to_stats_hq(update, context):
    """Main bot: True when Stats HQ takes this command, False when we should answer it."""
    from services.command_token import command_name
    message, chat = getattr(update, "message", None), getattr(update, "effective_chat", None)
    words = (getattr(message, "text", None) or "").split()
    if not words or chat is None:
        return False
    hub = await asyncio.to_thread(running)
    ours, presence = False, ""
    if chat.type == "supergroup" and "@" not in words[0]:
        if hub:
            presence = await _presence(context, chat.id, hub)
            if presence in ("hears", "unknown"):
                ours = True  # if it doesn't react, it is stuck or can't hear us
                await asyncio.sleep(WAIT)
        if await asyncio.to_thread(claim, chat.id, message.message_id, "main") is False:
            return True
    name = command_name(words[0])
    # A link can't carry whose message "/th2h" was a reply to.
    if hub is None or ours or name == "th2h" and getattr(message, "reply_to_message", None):
        return False
    try:
        await _point(message, hub, name, words[1:], presence)
    except Exception:
        logger.exception("the way to Stats HQ could not be sent")
        return False
    return True


async def main_bot_guard(update, context):
    """Before the main bot's own handlers; its bans and gates have already run or still will."""
    from telegram.ext import ApplicationHandlerStop
    from services.command_token import command_name_from_update
    if command_name_from_update(update, getattr(context.bot, "username", None)) in COMMANDS and await leave_to_stats_hq(update, context):
        raise ApplicationHandlerStop


def register_main_bot(application):
    from telegram import Update
    from telegram.ext import TypeHandler
    application.add_handler(TypeHandler(Update, main_bot_guard), group=-20)
