"""Official Event Studio enrollment, command and notification integration."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from sqlalchemy import select

from models import User
from models_events import StudioCompetition, StudioEvent, StudioFixture, StudioFixtureNotice, StudioFixtureResult
from services import event_studio as studio, event_studio_competition as play
from services import event_studio_fixture_notices as notifications, event_studio_participation as participation
from services import event_studio_play as legacy
from tests.test_event_competitions import _new, _users
from tests.test_event_studio import NOW, sessions  # noqa: F401


def _another(db, event, code, *, legacy_scope=False):
    frozen = studio.revision(db, event, published=True).config
    config = {name: frozen[name] for name in studio.defaults()}
    if legacy_scope:
        config.update(objective_scope='fixture', tournament_objectives=[], milestones=[])
        config = studio.generate(studio.normalize(config), 'all', overwrite=True)
    row = studio.create(db, code, code.lower(), 'operator', config, command_id=code)
    studio.publish(db, row, 1, 'operator', NOW)
    return row


def test_concurrent_events_and_shared_legacy_participation(sessions, monkeypatch):
    monkeypatch.setenv('EVENT_STUDIO_MULTIPLAYER', '1')
    with sessions() as db:
        event = _new(db)
        other = _another(db, event, 'IPL26', legacy_scope=True)
        user_id = _users(db)[0].id
        event_id, other_id = event.id, other.id
        db.commit()
    gate = Barrier(2)

    def enroll(shared):
        with sessions() as db:
            user = db.get(User, user_id)
            gate.wait(timeout=10)
            try:
                if shared:
                    play.create(db, user, event_id, 'multi', 'team-0', NOW)
                else:
                    legacy.join(db, user, other_id, 'team-0', 'tournament_team', NOW)
                db.commit()
                return 'enrolled'
            except participation.AlreadyParticipating:
                db.rollback()
                return 'blocked'

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(enroll, (True, False))) == ['blocked', 'enrolled']
    with sessions() as db:
        assert len(participation.active(db, user_id, NOW)) == 1


def test_fixture_namespace_and_durable_opening_notice(sessions):
    with sessions() as db:
        event = _new(db, teams=4)
        event.command_id = 'SA20'
        cfg = studio.revision(db, event, published=True).config
        studio.revision(db, event, published=True).config = {**cfg, 'notifications': {
            'enabled': True, 'reminders_hours': []}}
        first, second = _users(db)
        for user in (first, second):
            user.notifications_enabled = True
            user.dm_blocked = False
        room = play.create(db, first, event.id, 'solo', 'team-0', NOW)
        other = play.create(db, second, event.id, 'solo', 'team-0', NOW)
        assert (room.command_code, other.command_code) == ('SA20A', 'SA20B')
        fixtures = db.scalars(select(StudioFixture).filter_by(competition_id=room.id)
                              .order_by(StudioFixture.match_number)).all()
        assert [row.match_number for row in fixtures] == list(range(1, len(fixtures) + 1))
        assert sum(row.telegram_command is None for row in fixtures) == 3
        assert all(row.telegram_command.startswith('sa20abot') for row in fixtures if row.telegram_command)
        first_fixture = next(row for row in fixtures if row.telegram_command)
        at = first_fixture.opens_at + timedelta(seconds=1)
        db.commit()
        assert len(notifications.reserve(db, at)) == 2
        db.commit()
        assert notifications.reserve(db, at) == []
        for notice in db.scalars(select(StudioFixtureNotice)):
            notice.completed_at = at
        db.commit()
        assert notifications.reserve(db, at + timedelta(minutes=3)) == []


def test_official_journey_releases_without_erasing_fixture_command(sessions):
    with sessions() as db:
        event = _new(db)
        user = _users(db)[0]
        room = play.create(db, user, event.id, 'solo', 'team-0', NOW)
        fixture = db.scalar(select(StudioFixture).filter_by(competition_id=room.id))
        original = fixture.telegram_command
        next_event = _another(db, event, 'PSL26')
        assert participation.active(db, user.id, NOW)
        play.run_fixture(db, fixture.id, fixture.deadline + timedelta(seconds=1))
        assert db.get(StudioFixtureResult, fixture.id).kind == 'forfeited'
        assert not participation.active(db, user.id, fixture.deadline + timedelta(seconds=1))
        play.create(db, user, next_event.id, 'solo', 'team-0', NOW)
        assert fixture.telegram_command == original
        assert db.get(StudioEvent, event.id) is event
        assert db.get(StudioCompetition, room.id).status == 'completed'


def test_started_fixture_completes_at_deadline_from_its_checkpoint(sessions):
    with sessions() as db:
        event = _new(db)
        user = _users(db)[0]
        room = play.create(db, user, event.id, 'solo', 'team-0', NOW)
        fixture = db.scalar(select(StudioFixture).filter_by(competition_id=room.id))
        config = play._config(db, room)
        fixture.setup = {'toss': {'winner': 'team-0', 'decision': 'bat'}, 'xis': {'team-0': [
            card['roster_id'] for card in config['snapshot']['team-0']['squad']]}}
        play._launch(db, fixture, room, event, config, play._managers(db, room, fixture), fixture.opens_at, 'app')
        fixture.state = {**fixture.state, 'event_paused': True}
        now = fixture.due_at + timedelta(seconds=1)
        assert participation.active(db, user.id, now)
        for _ in range(10):
            play.run_fixture(db, fixture.id, now)
            db.flush()
            if fixture.status == 'completed':
                break
        result = db.get(StudioFixtureResult, fixture.id)
        assert result.kind == 'completed'
        assert result.detail['scorecard']
        assert not participation.active(db, user.id, now)
