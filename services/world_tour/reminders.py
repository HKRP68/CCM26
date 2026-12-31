"""The evening message about the daily chase, for captains who asked for one.

The day is written down before the message leaves, so two processes or a restart
never send it twice. Only a flood refusal from Telegram gives the day back.
"""
import asyncio
from datetime import datetime
import logging
import os
import time

from sqlalchemy import exists, select, update
from telegram import InlineKeyboardMarkup
from telegram.error import Forbidden, RetryAfter, TelegramError

from models import User
from models_world_tour import (WorldTourCaptain as Captain, WorldTourReminder as Reminder,
                               WorldTourResult as Result)
from services.tournament_only_service import is_restricted
from services.world_tour import daily, rewards as W, store as S, views as V

logger = logging.getLogger(__name__)
INTERVAL, BATCH, PACE = 120, 60, 0.15
HOURS = range(19, 23)                   # India time


def _now():
    return datetime.now(daily.IST)


def open_day():
    """The number of today's chase in the evening, else ``None``."""
    now = _now()
    on = os.getenv("CMU_WORLD_TOUR_REMINDERS_ENABLED", "1") == "1"
    return daily.number(now) if on and now.hour in HOURS else None


def _eligible(day):
    played = exists().where(Result.user_id == User.id, Result.day == day,
                            Result.outcome.isnot(None))
    return (Reminder.sent < day, User.telegram_id > 0, User.is_banned.is_(False),
            User.notifications_enabled.isnot(False), User.dm_blocked.isnot(True),
            User.needs_debut.isnot(True), ~played)


def waiting(db, day):
    return list(db.scalars(select(Reminder.tg).join(User, User.telegram_id == Reminder.tg)
                           .where(*_eligible(day)).order_by(Reminder.tg).limit(BATCH)))


def reserve(db, tg, day):
    """The text for this captain, or ``None`` when there is no reason to write any more."""
    u = db.scalar(select(User).join(Reminder, User.telegram_id == Reminder.tg)
                  .where(Reminder.tg == tg, *_eligible(day)))
    if u is None or db.execute(update(Reminder).where(Reminder.tg == tg, Reminder.sent < day)
                               .values(sent=day)).rowcount != 1 or is_restricted(u, db):
        return None
    cap = db.get(Captain, u.id)
    n = W.streak_now(S.progress(db, u.id), day) if cap else 0
    ch = daily.chase(day)
    text = (f"🎯 Daily chase, day {day}: {ch['title']}\n"
            f"{ch['target']} from {ch['overs']} overs. It closes at midnight.")
    if n:
        goal, what = W.next_streak(n)
        text += f"\n🔥 You have {n} day{'s' * (n != 1)} in a row. Day {goal} brings {what}."
    return text


def release(db, tg, day):
    db.execute(update(Reminder).where(Reminder.tg == tg, Reminder.sent == day).values(sent=day - 1))


def blocked(db, tg):
    row = db.get(Reminder, tg)
    if row is not None:
        db.delete(row)
    db.execute(update(User).where(User.telegram_id == tg).values(dm_blocked=True))


async def tick(context):
    day = open_day()
    if day is None or time.monotonic() < context.bot_data.get("world_tour_retry_at", 0):
        return
    run = lambda fn, *args: asyncio.to_thread(S.run, fn, *args)
    try:
        for tg in await run(waiting, day):
            if open_day() != day:
                return
            text = await run(reserve, tg, day)
            if not text:
                continue
            try:
                await context.bot.send_message(
                    chat_id=tg, text=text, parse_mode=None,
                    reply_markup=InlineKeyboardMarkup([
                        [V.key(tg, "🏏 Play it now", "day")]]))
            except RetryAfter as exc:
                wait = exc.retry_after
                wait = wait.total_seconds() if hasattr(wait, "total_seconds") else wait
                context.bot_data["world_tour_retry_at"] = time.monotonic() + max(1, wait)
                await run(release, tg, day)
                return
            except Forbidden:
                await run(blocked, tg)
            except TelegramError as exc:
                logger.debug("World Tour reminder (%s)", type(exc).__name__)
            await asyncio.sleep(PACE)
    except Exception as exc:
        logger.error("World Tour reminders failed (%s)", type(exc).__name__)
