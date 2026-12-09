"""Opt-in tournament group message focus. No Telegram permission changes."""
import asyncio
import html
import logging
import time

from telegram.ext import ApplicationHandlerStop, filters
from telegram.error import BadRequest
from database import get_session

logger = logging.getLogger(__name__)
KEY = "tournament_match_focus_v1"
MAX_SECONDS = 7200
LIVE = ("active", "playing", "in_progress")


def groups(context):
    return context.bot_data.setdefault(KEY, {})


def player_ids(state):
    return frozenset(x for x in (state.get("bat_user_tg"), state.get("bowl_user_tg"))
                     if type(x) is int and x > 0)


def allowed_sender(message, users):
    # Anonymous admin/channel messages cannot prove the player's identity.
    return (message.sender_chat is None and message.from_user is not None
            and message.from_user.id in users)


def live_matches(chat_id, mid=None):
    from models import Match, MatchState, TournamentMatch
    from services.match_state_store import _deserialize, A_COMPLETED
    session = get_session()
    try:
        query = (session.query(Match, MatchState)
                 .join(MatchState, MatchState.match_id == Match.id)
                 .filter(Match.chat_id == chat_id, Match.status.in_(LIVE),
                         Match.tournament_id.isnot(None)))
        if mid is not None:
            query = query.filter(Match.id == mid)
        out = []
        for match, row in query.all():
            if row.next_action == A_COMPLETED:
                continue
            state = _deserialize(row.state_json)
            if (not state or state.get("mode") != "cipl_approach"
                    or str(state.get("match_id")) != str(match.id)
                    or str(state.get("tournament_id")) != str(match.tournament_id)
                    or state.get("chat_id") != chat_id):
                continue
            fx = session.query(TournamentMatch).filter_by(
                match_id=match.id, tournament_id=match.tournament_id, status="live").first()
            if fx is None:
                continue
            users = player_ids(state)
            bot_uid = state.get("bot_user_id")
            if len(users) != 2 or (bot_uid is not None and
                    bot_uid in (state.get("bat_team_id"), state.get("bowl_team_id"))):
                continue
            out.append((match.id, users, state.get("bat_team_name", "Team 1"),
                        state.get("bowl_team_name", "Team 2"), fx.match_no))
        return out
    finally:
        session.close()


async def _admin(chat, user, context):
    from services.admin_ids import is_bot_admin
    if not user:
        return False
    if is_bot_admin(user.id):
        return True
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return member.status in ("creator", "administrator")
    except Exception:
        return False


async def _end(context, chat_id, entry, reason):
    if groups(context).get(chat_id) is not entry:
        return
    groups(context).pop(chat_id, None)
    try:
        await context.bot.send_message(chat_id, "🔓 Match Focus ended · " + reason)
    except Exception:
        logger.debug("Focus end notice failed", exc_info=True)


async def _check(context, chat_id, entry):
    if time.monotonic() >= entry["expires"]:
        await _end(context, chat_id, entry, "two-hour safety limit reached")
        return None
    try:
        rows = await asyncio.to_thread(live_matches, chat_id, entry["mid"])
    except Exception:
        logger.exception("Focus match lookup failed; opening group")
        await _end(context, chat_id, entry, "match status unavailable")
        return None
    if groups(context).get(chat_id) is not entry:
        return None
    if len(rows) != 1:
        await _end(context, chat_id, entry, "match finished, paused or no longer active")
        return None
    return rows[0]


async def _tick(context):
    chat_id, entry = context.job.data
    if groups(context).get(chat_id) is not entry or not await _check(context, chat_id, entry):
        context.job.schedule_removal()


def _control_command(message, bot_username):
    text = (message.text or "").split()
    if not text:
        return None
    name, _, target = text[0].lower().partition("@")
    if target and target != (bot_username or "").lower():
        return None
    if name not in ("/matchfocus", "/tfocus"):
        return None
    return text[1].lower() if len(text) == 2 else None


async def focus_guard(update, context):
    # Callbacks and service updates remain available; do not touch old history.
    msg = update.message or update.edited_message
    chat = update.effective_chat
    if not msg or not chat or chat.type not in ("group", "supergroup"):
        return
    entry = groups(context).get(chat.id)
    if not entry or filters.StatusUpdate.ALL.check_update(update):
        return
    match = await _check(context, chat.id, entry)
    if not match:
        return
    if allowed_sender(msg, match[1]):
        return
    action = _control_command(msg, context.bot.username)
    if (update.message and msg.sender_chat is None and action == "off"
            and await _admin(chat, msg.from_user, context)):
        await _end(context, chat.id, entry, "emergency stop by admin")
    # Ignore all spectator commands, including commands that cannot be deleted.
    if msg.date.timestamp() >= entry["started"]:
        try:
            await context.bot.delete_message(chat.id, msg.message_id)
        except BadRequest as exc:
            if "message to delete not found" not in str(exc).lower():
                logger.warning("Focus delete failed in chat %s: %s", chat.id, exc)
                await _end(context, chat.id, entry, "message deletion unavailable")
        except Exception:
            logger.warning("Focus delete failed in chat %s", chat.id, exc_info=True)
            await _end(context, chat.id, entry, "message deletion unavailable")
    raise ApplicationHandlerStop


async def matchfocus_handler(update, context):
    chat, user, msg = update.effective_chat, update.effective_user, update.effective_message
    if not chat or not msg or chat.type not in ("group", "supergroup"):
        if msg:
            await msg.reply_text("Use /matchfocus in the tournament group.")
        return
    if not user or msg.sender_chat is not None:
        await msg.reply_text("Use your personal Telegram identity, not anonymous admin mode.")
        return
    args = list(getattr(context, "args", []) or [])
    action = args[0].lower() if args else "on"
    if action not in ("on", "off", "status") or len(args) > 2:
        await msg.reply_text("Usage: /matchfocus [on [MatchID] | off | status]")
        return
    entry = groups(context).get(chat.id)
    try:
        if action in ("off", "status"):
            if not entry:
                await msg.reply_text("🔓 Match Focus is off.")
                return
            current = await _check(context, chat.id, entry)
            if not current:
                return
            if user.id not in current[1] and not await _admin(chat, user, context):
                return
            if action == "off":
                await _end(context, chat.id, entry, "disabled by player/admin")
            else:
                await msg.reply_text(f"🔒 Match Focus active · match #{entry['mid']}")
            return
        if entry:
            current = await _check(context, chat.id, entry)
            if current:
                if user.id in current[1]:
                    await msg.reply_text("🔒 Match Focus is already active.")
                return
        mid = None
        if len(args) == 2:
            raw = args[1].lstrip("#")
            if not raw.isascii() or not raw.isdigit() or len(raw) > 10:
                await msg.reply_text("Invalid match ID.")
                return
            mid = int(raw)
        rows = await asyncio.to_thread(live_matches, chat.id, mid)
        # One group-wide focus cannot be safely applied to simultaneous games.
        if len(rows) != 1 or (mid is not None and len(await asyncio.to_thread(live_matches, chat.id)) != 1):
            await msg.reply_text("Focus requires exactly one active human-vs-human tournament match in this group.")
            return
        mid, users, batting, bowling, fixture_no = rows[0]
        if user.id not in users:
            await msg.reply_text("Only either of the two current playing users can activate Match Focus.")
            return
        me = await context.bot.get_chat_member(chat.id, context.bot.id)
        if me.status not in ("creator", "administrator") or (
                chat.type == "supergroup" and me.status != "creator"
                and not getattr(me, "can_delete_messages", False)):
            await msg.reply_text("CMU must be a group administrator with Delete Messages permission.")
            return
        if context.job_queue is None:
            await msg.reply_text("Focus unavailable: automatic unlock scheduler is not configured.")
            return
        # Recheck after network I/O; no await between publishing the entry and scheduling.
        latest = await asyncio.to_thread(live_matches, chat.id)
        if len(latest) != 1 or latest[0][0] != mid or user.id not in latest[0][1] or groups(context).get(chat.id):
            await msg.reply_text("Match changed. Try again.")
            return
        entry = {"mid": mid, "started": time.time() - 1, "expires": time.monotonic() + MAX_SECONDS}
        groups(context)[chat.id] = entry
        try:
            context.job_queue.run_repeating(_tick, interval=15, first=15, data=(chat.id, entry),
                                            name=f"match-focus:{chat.id}:{mid}")
        except Exception:
            groups(context).pop(chat.id, None)
            raise
        try:
            await msg.reply_text(
                f"🔒 <b>MATCH FOCUS ACTIVATED</b>\n\n"
                f"Match {fixture_no} · {html.escape(batting)} vs {html.escape(bowling)}\n"
                "Only the two current playing users may chat. Spectator and non-playing admin "
                "messages are deleted, including media and commands.\n\n"
                "Spectating buttons stay available. Ends automatically when the match finishes "
                "or pauses, or after two hours.\n"
                "Either player or a group admin can use /matchfocus off.",
                parse_mode="HTML")
        except Exception:
            await _end(context, chat.id, entry, "activation notice failed")
            raise
    except Exception:
        logger.exception("Match Focus control failed")
        await msg.reply_text("Match Focus could not be changed. Check bot permissions and server logs.")
