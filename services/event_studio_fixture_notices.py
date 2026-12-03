"""Send the next playable official fixture to each human manager."""

import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import Forbidden, TelegramError

from database import get_session
from models import User
from models_events import StudioCompetition, StudioEvent, StudioFixture, StudioFixtureNotice, StudioParticipant
from services import event_studio as studio, event_studio_competition as play


def reserve(db, now, limit=20):
    bookings = db.execute(select(StudioFixture, StudioCompetition, StudioEvent, User)
        .join(StudioCompetition, StudioCompetition.id == StudioFixture.competition_id)
        .join(StudioEvent, StudioEvent.id == StudioCompetition.event_id)
        .join(StudioParticipant, (StudioParticipant.competition_id == StudioCompetition.id) &
              or_(StudioParticipant.team_key == StudioFixture.home, StudioParticipant.team_key == StudioFixture.away))
        .join(User, User.id == StudioParticipant.user_id)
        .where(StudioFixture.status == 'scheduled', StudioFixture.telegram_command.is_not(None),
               StudioFixture.opens_at <= now, StudioFixture.deadline > now, StudioCompetition.status == 'running',
               StudioEvent.status.in_((*studio.OPEN_STATUSES, 'closing')), User.notifications_enabled.is_(True),
               User.dm_blocked.is_(False), User.is_banned.is_(False))
        .order_by(StudioFixture.opens_at, StudioFixture.match_number, StudioFixture.id))
    output, seen = [], set()
    for fixture, room, event, user in bookings:
        if user.id in seen:
            continue
        config = play._config(db, room)
        if not play._round_open(db, room, fixture, config):
            continue
        seen.add(user.id)
        hours_left = (fixture.deadline - now).total_seconds() / 3600
        reminders = config['notifications']['reminders_hours'] if config['notifications']['enabled'] else ()
        offsets = [0] + sorted(hour for hour in reminders if hours_left <= hour)
        for offset in offsets:
            lookup = select(StudioFixtureNotice).filter_by(fixture_id=fixture.id, user_id=user.id, offset_hours=offset)
            row = db.scalar(lookup)
            if row is None:
                try:
                    with db.begin_nested():
                        row = StudioFixtureNotice(fixture_id=fixture.id, user_id=user.id, offset_hours=offset)
                        db.add(row)
                        db.flush()
                except IntegrityError:
                    continue
            row = studio.lock(db, StudioFixtureNotice, row.id, skip_locked=True)
            if not row or row.completed_at or row.attempts >= 5 or row.next_attempt and row.next_attempt > now:
                continue
            row.attempts += 1
            row.next_attempt = now + timedelta(minutes=2 ** row.attempts)
            managers = play._managers(db, room, fixture)
            zone = ZoneInfo(config['timezone'])
            teams = []
            for key in (fixture.home, fixture.away):
                manager = db.get(User, managers[key].user_id) if key in managers else None
                name = (f'@{manager.username}' if manager.username else manager.first_name or 'Manager') if manager else 'BOT'
                teams.append(f"{config['snapshot'][key]['name']} ({name})")
            opened = fixture.opens_at.replace(tzinfo=timezone.utc).astimezone(zone)
            deadline = fixture.deadline.replace(tzinfo=timezone.utc).astimezone(zone)
            round_no = next((row['round'] for row in config['fixtures'] if row['key'] == fixture.fixture_key), 0)
            heading = 'FIXTURE DEADLINE' if offset else 'YOUR NEXT FIXTURE'
            body = (f'{event.name}\nRound {round_no} · Match {fixture.match_number}\n'
                    f'{" vs ".join(teams)}\n/{fixture.telegram_command}\n'
                    f'Opens {opened:%d %b, %H:%M %Z}\nDeadline {deadline:%d %b, %H:%M %Z}')
            output.append((row.id, row.attempts, user.telegram_id, fixture.id, heading, body))
            break
        if len(output) >= limit:
            break
    return output


def _take():
    with get_session() as db:
        items = reserve(db, datetime.utcnow())
        db.commit()
        return items


def _complete(key, attempt):
    with get_session() as db:
        row = studio.lock(db, StudioFixtureNotice, key)
        if row and row.attempts == attempt:
            row.completed_at = datetime.utcnow()
        db.commit()


async def send_due(bot):
    from services import rich_message as rich
    from html import escape

    for key, attempt, telegram_id, fixture, heading, body in await asyncio.to_thread(_take):
        try:
            await rich.send_rich_message(bot, telegram_id, [rich.heading(heading, 2),
                *[rich.paragraph(line) for line in body.splitlines()]],
                f'<b>{heading}</b>\n{escape(body)}', reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton('Play Match', callback_data=f'ec:fixture:{fixture}')]]))
        except Forbidden:
            pass
        except TelegramError:
            continue
        await asyncio.to_thread(_complete, key, attempt)
