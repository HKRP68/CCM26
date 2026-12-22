"""One Telegram entry point for CMU Rewind. No catch-all chat handlers."""
import asyncio
from datetime import datetime, timedelta
import logging
from math import ceil
import os

from telegram.error import BadRequest, TelegramError
from telegram.ext import CallbackQueryHandler, CommandHandler

from models_rewind import RewindClock
from services import rich_message as R
from services.rewind import game as G, prizes, records, reminders, store as S, views as V

logger = logging.getLogger(__name__)


def _now():
    return datetime.now(G.IST)


def _enabled():
    return os.getenv("CMU_REWIND_ENABLED", "1") == "1"


async def _db(fn, *args):
    return await asyncio.to_thread(S.run, fn, *args)


async def _show(update, card, *, fresh=False):
    if update.callback_query and not fresh:
        if await R.edit_rich(update.callback_query, card.blocks, card.html, reply_markup=card.markup):
            return
    await R.reply_rich(update.effective_message, card.blocks, card.html, reply_markup=card.markup)


def _screen(db, tg, chat, route, n, now):
    if route in ("home", "mine"):
        return V.home(tg, records.calendar(db, tg), now)
    if route == "day" and n in G.DAYS:
        view = S.resume(db, tg, chat, n)
        if view:
            return view
        rival = None
        if n == 7 and G.unlocked(now) >= 7 and now < G.END:
            rival = S.rival(db, S.player(db, tg)["uid"], now)
        return V.chapter(tg, chat, n, now, rival)
    if route in ("play", "invite"):
        return S.start(db, tg, chat, n, route == "invite", now)
    if route == "top":
        return V.top(tg, n, records.leaderboard(db, n))
    if route == "hall":
        return V.hall(tg, n, records.hall(db, n))
    if route == "prizes":
        return V.prizes(tg, *prizes.board(db), now)
    if route == "tree":
        return V.tree(tg, records.community(db), now)
    raise G.RuleError("Try /rewind or /rewind followed by a day from 1 to 10.")


def _command(args, now):
    if not args:
        return "home", 0
    key = args[0].lower()
    if key.isascii() and key.isdecimal() and len(key) <= 2:
        return "day", int(key)
    if key == "top":
        if len(args) == 1:
            return key, G.unlocked(now) or 1
        if len(args) == 2 and args[1].isascii() and args[1].isdecimal() and len(args[1]) <= 2:
            return key, int(args[1])
    if key in ("hall", "tree", "lights", "wrapped", "legacy", "note", "midnight", "prizes"):
        return key, 0
    raise G.RuleError("Use /rewind, /rewind 1–10, or /rewind top, hall, prizes, tree, note, wrapped, legacy or midnight.")


def _callback(data, tg):
    if data == "rw26:mine":
        return "mine", 0
    parts = data.split(":")
    if len(parts) == 5 and parts[:2] == ["rw26", "g"]:
        _, _, gid, rev, move = parts
        if gid.isdecimal() and rev.isdecimal() and len(gid) <= 10 and len(rev) <= 6:
            return "g", (int(gid), int(rev), move)
    if len(parts) == 4 and parts[0] == "rw26" and parts[1] in (
            "day", "play", "invite", "home", "top", "hall", "tree", "lights", "wrapped", "legacy", "prizes"):
        if parts[2] != str(tg):
            raise G.RuleError("Open your own calendar with /rewind.")
        if parts[3].isdecimal() and len(parts[3]) <= 7:
            return parts[1], int(parts[3])
    raise G.RuleError(S.STALE)


async def _time_capsule(update, context, message, now, *, reveal=False):
    tg = update.effective_user.id
    # Never echo typed text, even in an error or as a quoted reply to a group.
    chat = tg if reveal else update.effective_chat.id
    text = await _db(S.note, tg, chat, message, now)
    if reveal and not text.startswith("💌"):
        return
    await context.bot.send_message(chat_id=tg, text=text, parse_mode=None, protect_content=True)


async def _picture(update, tg, now, legacy):
    stats = await _db(records.wrapped, tg, now)
    if legacy and stats["days"] != 10:
        raise G.RuleError("Collect all ten memories to unlock your Legacy card.")
    caption = (f'{stats["name"]}  ·  {"2026 Legacy Edition" if legacy else "CMU Wrapped 2026"}\n'
               f'{stats["days"]}/10 memories  ·  {stats["wins"]} wins  ·  {stats["runs"]} runs\n'
               f'{stats["sixes"]} sixes  ·  {stats["last_ball"]} last-ball wins\n'
               f'Leading batter  ·  {stats["mvp"]}\nRival  ·  {stats["rival"]}\n'
               f'Final chase  ·  {stats["final"]}')
    try:
        from services.rewind.artwork import render
        photo = await asyncio.to_thread(render, stats, legacy)
        await update.effective_message.reply_photo(photo, caption=caption, parse_mode=None)
    except Exception as exc:
        logger.warning("Rewind image unavailable (%s)", type(exc).__name__)
        await update.effective_message.reply_text(caption, parse_mode=None)


async def _handle(update, context, *, note_link=False):
    user, query = update.effective_user, update.callback_query
    if not user or user.is_bot or not update.effective_message or not update.effective_chat:
        return
    tg, chat, now = user.id, update.effective_chat.id, _now()
    answered = False
    try:
        if not _enabled():
            raise G.RuleError("CMU Rewind is paused.")
        if query:
            route, arg = _callback(query.data, tg)
        else:
            route, arg = ("note", 0) if note_link else _command(context.args, now)
        if route == "note":
            message = "" if note_link else " ".join(context.args[1:]).strip()
            await _time_capsule(update, context, message, now)
            return
        if route == "midnight":
            await _watch(update, now)
            return
        if route in ("wrapped", "legacy", "lights"):
            if query:
                await query.answer()
                answered = True
            if route == "lights":
                from services.rewind.artwork import tree
                stats = await _db(records.community)
                photo = await asyncio.to_thread(tree, stats)
                await update.effective_message.reply_photo(photo, caption="One light for every finished match.")
            else:
                await _picture(update, tg, now, route == "legacy")
            return
        if route == "g":
            page = await _db(S.act, tg, chat, *arg, now)
        else:
            page = await _db(_screen, tg, chat, route, arg, now)
        if query:
            try:
                await query.answer()
            except TelegramError:
                pass  # An expired spinner must never suppress the committed score.
            answered = True
        # Only the successful, terminal action sends a keepsake. Reopening
        # the scorecard never sends another photo.
        finished_final = route == "g" and page["day"] == 10 and page["status"] == "done"
        if isinstance(page, dict):
            if page["newly_revealed"]:
                try:
                    await _time_capsule(update, context, "", now, reveal=True)
                except Exception as exc:
                    logger.warning("Rewind private delivery unavailable (%s)", type(exc).__name__)
            page = V.match(page, tg, now, context.bot.username)
        await _show(update, page, fresh=route == "mine")
        if finished_final:
            await _picture(update, tg, now, legacy=False)
    except G.RuleError as exc:
        error = str(exc)
    except Exception as exc:
        # Keep note content and SQL parameter values out of the logger.
        logger.error("Rewind interaction failed (%s)", type(exc).__name__)
        error = "Could not display Rewind. Reopen /rewind for your saved progress."
    else:
        return
    if query and not answered:
        await query.answer(error, show_alert=True)
    else:
        await update.effective_message.reply_text(error, do_quote=False)


async def command(update, context):
    await _handle(update, context)


async def private_link(update, context):
    await _handle(update, context, note_link=True)


def _clock_text(stats, remaining):
    if remaining:
        hours, seconds = divmod(remaining, 3600)
        minutes, seconds = divmod(seconds, 60)
        title = f"🕛 CMU · {hours:02}:{minutes:02}:{seconds:02} until 2027 IST"
    else:
        title = "🎆 Happy 2027, CMU!"
    return (f'{title}\n\n🎄 {stats["lights"]:,} lights · {stats["captains"]:,} captains\n'
            f'Best opening  ·  {stats["opening"]}\n'
            f'Highest chapter total  ·  {stats["highest"]}\n'
            f'Final chases won  ·  {stats["finals"]}\n\n'
            + ("This board updates at the final hour, 10 minutes, 1 minute, 10 seconds and midnight."
               if remaining else "Your Hall of Memories is open forever in /rewind."))


def _remember_clock(db, chat, message, remaining):
    db.merge(RewindClock(chat_id=chat, message_id=message, remaining=remaining))


async def _watch(update, now):
    if now < G.END - timedelta(days=1):
        raise G.RuleError("The live countdown opens on 31 December IST.")
    remaining = max(0, ceil((G.END - now).total_seconds()))
    text = _clock_text(await _db(records.community), remaining)
    sent = await update.effective_message.reply_text(text, parse_mode=None)
    if remaining:
        await _db(_remember_clock, update.effective_chat.id, sent.message_id, remaining)


def _due(db, remaining):
    clocks = db.query(RewindClock.chat_id, RewindClock.message_id).filter(
        RewindClock.remaining > remaining).all()
    return clocks, records.community(db) if clocks else None


def _mark(db, chat, mid, remaining):
    db.query(RewindClock).filter(RewindClock.chat_id == chat, RewindClock.message_id == mid,
                                 RewindClock.remaining > remaining).update({"remaining": remaining})


async def tick(context):
    """Edit opted-in boards only. Missed midnight edits can recover on restart."""
    if not _enabled():
        return
    remaining = max(0, ceil((G.END - _now()).total_seconds()))
    clocks, stats = await _db(_due, remaining)
    for chat, mid in clocks:
        try:
            if remaining and _now() >= G.END:
                break
            await context.bot.edit_message_text(chat_id=chat, message_id=mid, parse_mode=None,
                                                text=_clock_text(stats, remaining))
        except BadRequest as exc:
            if "not modified" not in str(exc).lower():
                continue
        except TelegramError:
            continue
        await _db(_mark, chat, mid, remaining)
        await asyncio.sleep(.08)


def register(app):
    app.add_handler(CommandHandler("rewind", command))
    app.add_handler(CallbackQueryHandler(command, pattern=r"^rw26:"))
    now = _now()
    if app.job_queue and prizes.enabled():
        app.job_queue.run_repeating(prizes.tick, interval=300, first=35,
                                    name="rewind_prizes",
                                    job_kwargs={"max_instances": 1, "coalesce": True})
    if app.job_queue and reminders.enabled() and now < G.END:
        app.job_queue.run_repeating(reminders.tick, interval=reminders.INTERVAL, first=20,
                                    name="rewind_daily_reminders",
                                    job_kwargs={"max_instances": 1, "coalesce": True})
    if app.job_queue and _enabled() and now < G.END + timedelta(days=1):
        for seconds in (3600, 600, 60, 10, 0, -60, -300):
            when = G.END - timedelta(seconds=seconds)
            if when > now:
                app.job_queue.run_once(tick, when=when, name=f"rewind_{seconds}")
        if now >= G.END:
            app.job_queue.run_once(tick, when=10, name="rewind_recover")
