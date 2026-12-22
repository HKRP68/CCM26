"""Automatic audible Telegram DMs for unfinished Rewind chapters.

An insert before delivery prevents duplicate pushes across processes/restarts.
A known Telegram flood rejection is safe to retry. Unknown transport outcomes
are not retried within the same slot (Telegram has no send idempotency key).
"""
import asyncio
from datetime import datetime
import logging
import os
import time

from sqlalchemy import exists, func, select
from telegram import InlineKeyboardMarkup
from telegram.error import Forbidden, RetryAfter, TelegramError

from models import User
from models_rewind import RewindEntry, RewindReminder
from services.rewind import game as G, store as S, views as V
from services.tournament_only_service import is_restricted

logger = logging.getLogger(__name__)
BATCH = 60
PACE = 0.15
INTERVAL = 60


def enabled():
    return (os.getenv("CMU_REWIND_ENABLED", "1") == "1"
            and os.getenv("CMU_REWIND_REMINDERS_ENABLED", "1") == "1")


def slot_at(now):
    now = now.astimezone(G.IST)
    if not G.START <= now < G.END or not 9 <= now.hour < 23:
        return None
    day = G.unlocked(now)
    evening = 21 if day == 10 else 20
    return day, int(now.hour >= evening)


def eligible():
    return (User.telegram_id > 0, User.is_banned.is_(False),
            User.notifications_enabled.isnot(False), User.dm_blocked.isnot(True),
            User.needs_debut.isnot(True))


def candidates(db, day, slot):
    completed = (select(func.count(RewindEntry.day))
                 .where(RewindEntry.tg == User.telegram_id,
                        RewindEntry.day.between(1, day),
                        RewindEntry.outcome.isnot(None))
                 .correlate(User).scalar_subquery())
    reserved = exists().where(RewindReminder.tg == User.telegram_id,
                              RewindReminder.day == day,
                              RewindReminder.slot == slot)
    return list(db.scalars(select(User.telegram_id)
                          .where(*eligible(), completed < day, ~reserved)
                          .order_by(User.id).limit(BATCH)))


def reserve(db, tg, day, slot):
    # Recheck after the batch query: the user may have finished, blocked the
    # bot, or disabled notifications while earlier pushes were being sent.
    user = db.scalar(select(User).where(User.telegram_id == tg, *eligible()))
    if user is None:
        return None
    finished = set(db.scalars(select(RewindEntry.day)
                              .where(RewindEntry.tg == tg,
                                     RewindEntry.day.between(1, day),
                                     RewindEntry.outcome.isnot(None))))
    pending = [n for n in range(1, day + 1) if n not in finished]
    if not pending:
        return None
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    result = db.execute(insert(RewindReminder).values(tg=tg, day=day, slot=slot)
                        .on_conflict_do_nothing(index_elements=["tg", "day", "slot"]))
    if result.rowcount != 1:
        return None
    # Record a suppressed slot as well, so suspended captains cannot clog up
    # the batch. The next slot can notify if their restriction was lifted.
    if is_restricted(user, db):
        return None
    return pending


def release(db, tg, day, slot):
    row = db.get(RewindReminder, (tg, day, slot))
    if row:
        db.delete(row)


def mark_blocked(db, tg):
    user = db.scalar(select(User).where(User.telegram_id == tg))
    if user:
        user.dm_blocked = True


def message(day, slot, pending):
    title = ("⏳ CMU REWIND • FINAL REMINDER" if day == 10 and slot
             else "🔔 CMU REWIND • DAILY REMINDER")
    chapter = G.DAYS[day].name
    missing = ", ".join(str(n) for n in pending)
    lines = [title, "", f"Day {day}/10 · {chapter}",
             f"Memories collected: {day-len(pending)}/{day} unlocked",
             f"Unfinished chapters: {missing}", ""]
    if 1 in pending:
        lines.append("Your first score sets your target for One Last Chase.")
    elif day == 10:
        lines.append("Beat your Day 1 score in the final chase.")
    lines.append("Finish all 10 to qualify for pack prizes and your gold Legacy card.")
    lines.append("Top 3: Ultimate Legend Pack · 4–8: Legend Pack · 9–10: Mixed Pack")
    lines.extend(["Complete any remaining chapters by 31 December, 23:59 IST.",
                  "", "Tap below to play. /notifications off stops reminders."])
    return "\n".join(lines)


def _now():
    return datetime.now(G.IST)


async def tick(context):
    """Only the currently open reminder slot runs, including after downtime."""
    if not enabled():
        return
    slot_key = slot_at(_now())
    if slot_key is None:
        return
    retry_at = context.bot_data.get("rewind_reminders_retry_at", 0)
    if time.monotonic() < retry_at:
        return
    day, slot = slot_key
    try:
        targets = await asyncio.to_thread(S.run, candidates, day, slot)
        for tg in targets:
            if not enabled() or slot_at(_now()) != slot_key:
                break
            pending = await asyncio.to_thread(S.run, reserve, tg, day, slot)
            if not pending:
                continue
            # Recheck the event clock immediately before sending.
            if not enabled() or slot_at(_now()) != slot_key:
                await asyncio.to_thread(S.run, release, tg, day, slot)
                break
            try:
                await context.bot.send_message(
                    chat_id=tg, text=message(day, slot, pending),
                    parse_mode=None, disable_notification=False,
                    reply_markup=InlineKeyboardMarkup(
                        [[V.personal(tg, "🏏 Open Rewind", "home")]]))
            except RetryAfter as exc:
                delay = exc.retry_after
                if hasattr(delay, "total_seconds"):
                    delay = delay.total_seconds()
                context.bot_data["rewind_reminders_retry_at"] = time.monotonic() + max(1, delay)
                await asyncio.to_thread(S.run, release, tg, day, slot)
                break
            except Forbidden:
                await asyncio.to_thread(S.run, mark_blocked, tg)
            except TelegramError as exc:
                # The request may already have reached Telegram: retain the
                # reservation and let the next normal slot remind if needed.
                logger.debug("Rewind reminder delivery (%s)", type(exc).__name__)
            await asyncio.sleep(PACE)
    except Exception as exc:
        logger.error("Rewind reminder tick failed (%s)", type(exc).__name__)
