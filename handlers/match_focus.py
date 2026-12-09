"""Opt-in tournament group message focus. No Telegram permission changes."""
import asyncio
import html
import logging
import time

from telegram.ext import ApplicationHandlerStop, filters
from telegram.error import BadRequest, Forbidden, RetryAfter, NetworkError
from database import get_session

logger = logging.getLogger(__name__)
KEY = "tournament_match_focus_v1"
MAX_SECONDS = 7200
CHECK_INTERVAL = 2.0
STATUS_GRACE = 15.0
LIVE = ("active", "playing", "in_progress")


def groups(context):
    return context.bot_data.setdefault(KEY, {})


def player_ids(state):
    ids = set()
    for value in (state.get("bat_user_tg"), state.get("bowl_user_tg")):
        if type(value) is int and value > 0:
            ids.add(value)
        elif isinstance(value, str) and value.isascii() and value.isdigit() and int(value) > 0:
            ids.add(int(value))
    return frozenset(ids)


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
            if state.get("is_bot_match") or len(users) != 2 or (bot_uid is not None and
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


async def _check(context, chat_id, entry, *, force=False):
    if groups(context).get(chat_id) is not entry:
        return None
    if time.monotonic() >= entry["expires"]:
        await _end(context, chat_id, entry, "two-hour safety limit reached")
        return None
    # Coalesce simultaneous updates. A database query for every spectator
    # message can exhaust the same pool the match engine needs.
    async with entry["check_lock"]:
        if groups(context).get(chat_id) is not entry:
            return None
        now = time.monotonic()
        if not force and now - entry["last_check"] < CHECK_INTERVAL:
            return entry["current"] if now - entry["last_ok"] <= STATUS_GRACE else None
        entry["last_check"] = now
        try:
            rows = await asyncio.to_thread(live_matches, chat_id)
        except Exception:
            logger.warning("Focus status check failed in %s", chat_id, exc_info=True)
            entry["last_error"] = "Temporary match-status lookup failure"
            # One DB hiccup must not unlock an otherwise active match. Never
            # delete indefinitely against an unverified stale allowlist.
            if now - entry["last_ok"] <= STATUS_GRACE:
                return entry["current"]
            await _end(context, chat_id, entry, "match status unavailable")
            return None
        if groups(context).get(chat_id) is not entry:
            return None
        if len(rows) != 1 or rows[0][0] != entry["mid"]:
            await _end(context, chat_id, entry, "match finished, paused or group match changed")
            return None
        entry["current"] = rows[0]
        entry["last_ok"] = time.monotonic()
        return rows[0]


async def _tick(context):
    chat_id, entry = context.job.data
    await _check(context, chat_id, entry, force=True)
    if groups(context).get(chat_id) is not entry:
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


def _permission_error(exc):
    if isinstance(exc, Forbidden):
        return True
    text = str(exc).casefold()
    return any(s in text for s in ("not enough rights", "need administrator rights",
                                    "chat admin required", "bot is not a member",
                                    "bot was kicked"))


async def _delete(context, chat_id, message_id, entry):
    if groups(context).get(chat_id) is not entry:
        return
    try:
        await context.bot.delete_message(chat_id, message_id)
        entry["deleted"] += 1
        return
    except RetryAfter as exc:
        delay = exc.retry_after
        if hasattr(delay, "total_seconds"):
            delay = delay.total_seconds()
        entry["last_error"] = f"Telegram rate limit ({delay:g}s)"
        # Schedule a bounded retry instead of blocking the gameplay update
        # queue or abandoning Focus. Never delete after the session ends.
        if 0 <= delay <= 60 and context.job_queue:
            async def retry(ctx):
                if groups(ctx).get(chat_id) is not entry or not await _check(ctx, chat_id, entry):
                    return
                try:
                    await ctx.bot.delete_message(chat_id, message_id)
                    entry["deleted"] += 1
                except Exception as retry_exc:
                    entry["failed"] += 1
                    entry["last_error"] = str(retry_exc)[:180]
                    if _permission_error(retry_exc):
                        await _end(ctx, chat_id, entry, "message deletion permission lost")
            context.job_queue.run_once(retry, when=float(delay)+0.2)
            return
        entry["failed"] += 1
    except BadRequest as exc:
        if "message to delete not found" in str(exc).lower():
            return
        entry["failed"] += 1
        entry["last_error"] = str(exc)[:180]
        if _permission_error(exc):
            await _end(context, chat_id, entry, "message deletion permission lost")
    except (Forbidden, NetworkError) as exc:
        entry["failed"] += 1
        entry["last_error"] = str(exc)[:180]
        if _permission_error(exc):
            await _end(context, chat_id, entry, "message deletion permission lost")
    except Exception as exc:
        entry["failed"] += 1
        entry["last_error"] = str(exc)[:180]
        logger.exception("Focus deletion failed in %s", chat_id)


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
    if (update.message and msg.sender_chat is None and action in ("off", "status")
            and await _admin(chat, msg.from_user, context)):
        # Route through the control handler, which reports status even if the
        # current match lookup is unavailable.
        await matchfocus_handler(update, context, args_override=[action])
        raise ApplicationHandlerStop
    # Ignore all spectator commands, including commands that cannot be deleted.
    entry["blocked"] += 1
    if msg.message_id > entry["activation_message_id"]:
        await _delete(context, chat.id, msg.message_id, entry)
    raise ApplicationHandlerStop


async def matchfocus_handler(update, context, *, args_override=None):
    chat, user, msg = update.effective_chat, update.effective_user, update.effective_message
    if not chat or not msg or chat.type not in ("group", "supergroup"):
        if msg:
            await msg.reply_text("Use /matchfocus in the tournament group.")
        return
    if not user or msg.sender_chat is not None:
        await msg.reply_text("Use your personal Telegram identity, not anonymous admin mode.")
        return
    args = list(args_override if args_override is not None else (getattr(context, "args", []) or []))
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
            admin = await _admin(chat, user, context)
            if action == "off" and admin:
                await _end(context, chat.id, entry, "emergency stop by admin")
                return
            current = await _check(context, chat.id, entry, force=True)
            if not current:
                return
            if user.id not in current[1] and not admin:
                return
            if action == "off":
                await _end(context, chat.id, entry, "disabled by playing user")
            else:
                left = max(0, int(entry["expires"] - time.monotonic()))
                await msg.reply_text(
                    f"🔒 Match Focus active · match #{entry['mid']}\n"
                    f"Playing users: {', '.join(map(str, sorted(current[1])))}\n"
                    f"Blocked updates: {entry['blocked']}\n"
                    f"Deleted messages: {entry['deleted']}\n"
                    f"Deletion failures: {entry['failed']}\n"
                    f"Last issue: {entry['last_error'] or 'None'}\n"
                    f"Safety unlock: {left//60}m {left%60}s")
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
        now = time.monotonic()
        entry = {"mid": mid, "activation_message_id": msg.message_id,
                 "expires": now + MAX_SECONDS, "current": latest[0],
                 "last_check": now, "last_ok": now, "check_lock": asyncio.Lock(),
                 "blocked": 0, "deleted": 0, "failed": 0, "last_error": None}
        groups(context)[chat.id] = entry
        try:
            context.job_queue.run_repeating(_tick, interval=5, first=5, data=(chat.id, entry),
                                            name=f"match-focus:{chat.id}:{mid}")
        except Exception:
            groups(context).pop(chat.id, None)
            raise
        try:
            await msg.reply_text(
                f"🔒 <b>MATCH FOCUS ACTIVATED</b>\n\n"
                f"Match {fixture_no} · {html.escape(batting)} vs {html.escape(bowling)}\n"
                "Only the two current playing users may chat. Spectator and non-playing admin "
                "messages are automatically deleted, including media and commands.\n\n"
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


async def focus_command_route(update, context):
    # Registered before unrelated membership/tournament command gates but after
    # ban and maintenance checks. No other command is granted an exemption.
    await matchfocus_handler(update, context)
    raise ApplicationHandlerStop
