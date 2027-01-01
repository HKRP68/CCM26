"""Tell players about event rewards they have not claimed while there is still time."""

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from time import monotonic
from zoneinfo import ZoneInfo

from sqlalchemy import select
from telegram import InlineKeyboardMarkup
from telegram.error import Forbidden, TelegramError

from database import get_session
from models import User
from models_events import (StudioClaimNotice, StudioCompetitionReward, StudioEnrollment, StudioEntitlement,
                           StudioEvent, StudioParticipant, StudioStarClaim)
from services import event_studio as studio, event_studio_star_shop as star_shop
from services.cooldown_notifier import _in_quiet_hours
from services.miniapp_buttons import miniapp_button

logger = logging.getLogger(__name__)
DEFAULT_HOURS = 24
LONGEST = timedelta(days=60)  # The largest claim_days an event can have.
MAX_ATTEMPTS = 3
RESCAN_SECONDS = 300


def hours(config):
    """Hours before the claim window closes, or 0 when this event sends no such message."""
    settings = config["notifications"]
    return settings.get("claim_hours", DEFAULT_HOURS) if settings["enabled"] else 0


def _waiting(db, event, config, now):
    """Players with something left to claim, as user IDs."""
    found = set()
    for user_id, assets in db.execute(
            select(StudioEnrollment.user_id, StudioEntitlement.assets)
            .join(StudioEntitlement, StudioEntitlement.enrollment_id == StudioEnrollment.id)
            .where(StudioEnrollment.event_id == event.id, StudioEntitlement.claimed_at.is_(None),
                   StudioEntitlement.expires_at > now)):
        if assets:
            found.add(user_id)
    rewards = [StudioCompetitionReward]
    if config["milestones"] or star_shop.enabled(config):
        rewards.append(StudioStarClaim)  # Stars only count once claimed.
    for table in rewards:
        found.update(db.scalars(select(StudioParticipant.user_id).join(table, table.participant_id == StudioParticipant.id)
                                .where(StudioParticipant.event_id == event.id, StudioParticipant.user_id.is_not(None),
                                       table.claimed_at.is_(None), table.expires_at > now)))
    return found


def reserve(now, limit=25):
    """Pick the next players and note the attempt before anything is sent."""
    output = []
    with get_session() as db:
        events = db.execute(select(StudioEvent.id, StudioEvent.closes_at).where(
            StudioEvent.published_number.is_not(None), StudioEvent.status.not_in(("draft", "deleted")),
            StudioEvent.closes_at > now - LONGEST, StudioEvent.closes_at <= now + timedelta(days=7))
            .order_by(StudioEvent.closes_at)).all()
        for event_id, closes_at in events:
            event = db.get(StudioEvent, event_id)
            config = studio.revision(db, event, published=True).config
            lead = hours(config)
            expires = closes_at + timedelta(days=config["claim_days"])
            if not lead or not max(closes_at, expires - timedelta(hours=lead)) <= now < expires:
                continue
            notices = {row.user_id: row for row in db.scalars(select(StudioClaimNotice).filter_by(event_id=event_id))}
            waiting = sorted(user for user in _waiting(db, event, config, now) if user not in notices or (
                notices[user].completed_at is None and notices[user].due_at <= now))
            for user_id in waiting:
                if len(output) >= limit:
                    break
                user = db.get(User, user_id)
                row = notices.get(user_id)
                if row is None:
                    row = StudioClaimNotice(event_id=event_id, user_id=user_id, attempts=0, due_at=now)
                    db.add(row)
                if (not user.telegram_id or user.is_banned or user.dm_blocked or not user.notifications_enabled
                        or row.attempts >= MAX_ATTEMPTS):
                    row.completed_at, row.outcome = now, "failed" if row.attempts else "skipped"
                    continue
                row.attempts += 1
                row.due_at = now + timedelta(minutes=5 * 2 ** row.attempts)
                until = expires.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(config["timezone"]))
                output.append({"event_id": event_id, "user_id": user_id, "telegram_id": user.telegram_id,
                               "text": f"{event.name}\nYou still have rewards to claim. "
                                       f"They expire on {until:%d %b, %H:%M %Z}.\nOpen /myevents to claim them."})
        db.commit()
    return output


def settle(delivery, outcome, now):
    with get_session() as db:
        row = db.get(StudioClaimNotice, (delivery["event_id"], delivery["user_id"]), with_for_update=True)
        if row and row.completed_at is None:
            row.completed_at, row.outcome = now, outcome
        if outcome == "blocked":
            user = db.get(User, delivery["user_id"])
            if user:
                user.dm_blocked = True
        db.commit()


async def send_due(bot, *, state=None, now=None):
    """``state`` is a dict the caller keeps, so an idle bot looks only every few minutes."""
    if _in_quiet_hours() or (state is not None and monotonic() < state.get("event_claim_idle_until", 0)):
        return
    due = await asyncio.to_thread(reserve, now or datetime.utcnow())
    if not due and state is not None:
        state["event_claim_idle_until"] = monotonic() + RESCAN_SECONDS
    for delivery in due:
        button = miniapp_button("Claim rewards", f'events_{delivery["event_id"]}')
        try:
            await bot.send_message(delivery["telegram_id"], delivery["text"],
                                   reply_markup=InlineKeyboardMarkup([[button]]) if button else None)
            outcome = "sent"
        except Forbidden:
            outcome = "blocked"
        except TelegramError:
            logger.warning("Reward reminder for event %s will retry", delivery["event_id"])
            continue
        await asyncio.to_thread(settle, delivery, outcome, now or datetime.utcnow())
