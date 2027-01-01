"""Stable Telegram command mappings for the official Event Studio schedule."""

import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from models_events import StudioCompetition, StudioEvent, StudioFixture, StudioParticipant, StudioRevision

EVENT_ID = re.compile(r'[A-Za-z0-9]{1,20}', re.ASCII)
FIXTURE_COMMAND = re.compile(r'[a-z0-9]+(?:m|bot)[0-9]+', re.ASCII)


def _league_commands(db):
    from models import ChallengeLeague
    from services.tournament_service import league_view_commands

    taken = set()
    for league in db.scalars(select(ChallengeLeague)):
        names = [league.command, league.tournament_command, league.fixtures_command]
        names.extend(command for _, command, *_ in league_view_commands(league))
        taken.update(name.lower().lstrip('/') for name in names if name)
    return taken


def event_id(db, value):
    value = (value or '').strip()
    if not EVENT_ID.fullmatch(value):
        raise ValueError('Enter an Event ID with 1–20 letters or digits.')
    code = value.upper()
    if db.scalar(select(StudioEvent.id).filter_by(command_id=code)) is not None:
        raise ValueError('That Event ID is already in use.')
    if f'event_{code.lower()}' in _league_commands(db):
        raise ValueError('The Event ID conflicts with an existing Telegram command.')
    return code


def free_ids(db, event):
    """Event IDs this event could take, best first."""
    preferred = re.sub(r'[^A-Za-z0-9]', '', event.slug)[:20]
    for base in (preferred, f'EVENT{event.id}'):
        if not base:
            continue
        for index in range(1000):
            try:
                yield event_id(db, base if index == 0 else f'{base[:16]}{index}')
            except ValueError:
                continue


def assign_event(db, event):
    if event.command_id:
        return
    for code in free_ids(db, event):
        try:
            with db.begin_nested():
                event.command_id = code
                db.flush()
            return
        except IntegrityError:
            continue
    raise ValueError('Could not allocate a Telegram Event ID.')


def _suffix(number):
    letters = ''
    while number:
        number, digit = divmod(number - 1, 26)
        letters = chr(ord('A') + digit) + letters
    return letters


def assign_instance(db, room, event):
    if room.command_code:
        return
    assign_event(db, event)
    number = 1
    while True:
        code = event.command_id + _suffix(number)
        number += 1
        if db.scalar(select(StudioCompetition.id).filter_by(command_code=code)) is not None:
            continue
        try:
            with db.begin_nested():
                room.command_code = code
                db.flush()
            return
        except IntegrityError:
            continue


def assign_fixture(db, fixture, room, human_teams, *, taken=None):
    if fixture.telegram_command or not fixture.home or not fixture.away or not fixture.match_number:
        return
    count = int(fixture.home in human_teams) + int(fixture.away in human_teams)
    if not count:
        return
    prefix = f"{room.command_code.lower()}{'m' if count == 2 else 'bot'}"
    taken = _league_commands(db) if taken is None else taken
    token = str(fixture.match_number)
    while prefix + token in taken:
        token = '0' + token
    if len(prefix + token) > 32:
        raise ValueError('No valid command was available for that fixture.')
    fixture.telegram_command = prefix + token


def backfill(db):
    """Normalize published IDs and attach commands without rewriting results."""
    from services import event_studio as studio

    events = db.scalars(select(StudioEvent.id).where(StudioEvent.published_number.is_not(None),
                                                     StudioEvent.command_id.is_(None))).all()
    for key in events:
        event = studio.lock(db, StudioEvent, key)
        config = db.get(StudioRevision, (event.id, event.published_number)).config
        if config['kind'] == 'live':
            assign_event(db, event)
    room_ids = db.scalars(select(StudioCompetition.id).join(StudioFixture).where(
        StudioFixture.match_number.is_(None)).distinct()).all()
    taken = _league_commands(db) if room_ids else set()
    for key in room_ids:
        current = db.get(StudioCompetition, key)
        if current is None:
            continue
        event = studio.lock(db, StudioEvent, current.event_id)
        room = studio.lock(db, StudioCompetition, key)
        if not room or not event:
            continue
        assign_instance(db, room, event)
        config = db.get(StudioRevision, (room.event_id, room.revision)).config
        order = {row['key']: number for number, row in enumerate(config['fixtures'], 1)}
        human_teams = set(db.scalars(select(StudioParticipant.team_key).where(
            StudioParticipant.competition_id == key, StudioParticipant.user_id.is_not(None))))
        for fixture in db.scalars(select(StudioFixture).filter_by(competition_id=key)):
            fixture.match_number = fixture.match_number or order.get(fixture.fixture_key)
            assign_fixture(db, fixture, room, human_teams, taken=taken)
