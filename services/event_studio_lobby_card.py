"""Publish or update the hosting group's one persistent registration message."""

import asyncio
from datetime import datetime, timedelta
import logging

from sqlalchemy import or_, select
from telegram import InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden, RetryAfter

from database import get_session
from models import User
from models_events import StudioCompetition, StudioEvent, StudioLobbyCard
from services import event_studio as studio
from services import rich_message as rich

logger = logging.getLogger(__name__)


def _reserve(room_id, chat_id, *, refresh=False):
    from handlers.event_competitions import _lobby_panel
    from services import event_studio_competition as play

    now = datetime.utcnow()
    query = (select(StudioCompetition.id, StudioCompetition.event_id).join(StudioLobbyCard)
             .where(StudioCompetition.chat_id.is_not(None), StudioLobbyCard.failure.is_(None),
                    StudioLobbyCard.due_at <= now,
                    or_(StudioLobbyCard.leased_until.is_(None), StudioLobbyCard.leased_until <= now))
             .order_by(StudioLobbyCard.due_at, StudioCompetition.id).limit(1))
    if room_id is not None:
        query = query.where(StudioCompetition.id == room_id, StudioCompetition.chat_id == chat_id)
    if not refresh:
        query = query.where(StudioLobbyCard.delivered_version != StudioCompetition.version)
    with get_session() as db:
        candidate = db.execute(query).first()
        if not candidate:
            return None
        key, event_id = candidate
        event = studio.lock(db, StudioEvent, event_id, skip_locked=True)
        if not event or event.status == "deleted":
            return None
        room = studio.lock(db, StudioCompetition, key, skip_locked=True)
        if not room:
            return None
        card = db.get(StudioLobbyCard, room.id)
        if card.failure or (not refresh and card.delivered_version == room.version) or card.due_at > now or (
                card.leased_until and card.leased_until > now):
            return None
        host = db.get(User, room.host_id)
        actor = play._human_side(db, room, host.id)
        view = play._lobby_view(db, room, event, play._config(db, room), actor, host, now)
        text, rows, blocks = _lobby_panel(view, now, False, shared=True)
        card.leased_until = now + timedelta(minutes=2)
        card.attempts += 1
        packet = room.id, room.chat_id, room.message_id, room.version, card.attempts, text, rows, blocks
        db.commit()
        return packet


def _record(key, version, attempt, message, *, retry=None, failure=None, missing=False):
    with get_session() as db:
        room = studio.lock(db, StudioCompetition, key)
        card = db.get(StudioLobbyCard, key)
        if not room or not card or card.attempts != attempt:
            return
        card.leased_until = None
        if missing:
            room.message_id = None
        if retry is not None and attempt < 8:
            card.due_at = datetime.utcnow() + retry
        elif failure or retry is not None:
            card.failure = failure or "retry_limit"
        else:
            room.message_id = message
            card.delivered_version = version
            card.attempts = 0
        db.commit()


async def send_due(bot, room_id=None, chat_id=None, *, limit=10, refresh=False):
    handled = False
    for _ in range(limit):
        packet = await asyncio.to_thread(_reserve, room_id, chat_id, refresh=refresh and room_id is not None)
        refresh = False
        if not packet:
            break
        key, chat, message, version, attempt, text, rows, blocks = packet
        markup = InlineKeyboardMarkup(rows) if rows else None
        try:
            if message:
                if not await rich.edit_rich_message(bot, chat, message, blocks, reply_markup=markup,
                                                    fallback_text=text, strict_transport=True):
                    with rich.legacy_delivery():
                        await bot.edit_message_text(text, chat_id=chat, message_id=message, reply_markup=markup, parse_mode="HTML")
            else:
                sent = await rich.send_rich_message(bot, chat, blocks, text, reply_markup=markup, strict_transport=True)
                message = sent.message_id
        except BadRequest as exc:
            reason = str(exc).lower()
            if "not modified" in reason:
                await asyncio.to_thread(_record, key, version, attempt, message)
            elif message and ("message to edit not found" in reason or "message can't be edited" in reason):
                await asyncio.to_thread(_record, key, version, attempt, message, retry=timedelta(), missing=True)
            else:
                logger.warning("Live Event registration card %s could not be sent: %s", key, exc)
                await asyncio.to_thread(_record, key, version, attempt, message, failure="bad_request")
        except Forbidden:
            await asyncio.to_thread(_record, key, version, attempt, message, failure="forbidden")
        except RetryAfter as exc:
            delay = exc.retry_after if isinstance(exc.retry_after, timedelta) else timedelta(seconds=exc.retry_after)
            await asyncio.to_thread(_record, key, version, attempt, message, retry=delay)
        except Exception:
            logger.exception("Live Event registration card %s delivery could not be confirmed", key)
            if message:
                await asyncio.to_thread(_record, key, version, attempt, message, retry=timedelta(seconds=30))
            else:
                await asyncio.to_thread(_record, key, version, attempt, message, failure="unconfirmed_delivery")
        else:
            await asyncio.to_thread(_record, key, version, attempt, message)
        handled = True
    return handled


def is_hosting_card(room_id, chat_id):
    with get_session() as db:
        return db.scalar(select(StudioLobbyCard.competition_id).join(StudioCompetition)
                         .where(StudioLobbyCard.competition_id == room_id, StudioCompetition.chat_id == chat_id)) is not None
