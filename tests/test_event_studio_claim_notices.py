"""The message that event rewards are about to expire."""
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from telegram.error import Forbidden, TimedOut

import models_events  # noqa: F401
from database import Base
from models import User
from models_events import (StudioClaimNotice, StudioCompetition, StudioCompetitionReward, StudioEnrollment,
                           StudioEntitlement, StudioEvent, StudioGame, StudioParticipant, StudioResult, StudioRevision)
from services import event_studio as studio, event_studio_claim_notices as notices

CLOSE = datetime(2026, 12, 10, 12)
EXPIRES = CLOSE + timedelta(days=7)
LATE = EXPIRES - timedelta(hours=20)


@pytest.fixture
def session(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    @contextmanager
    def opened():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(notices, "get_session", opened)
    monkeypatch.setattr(notices, "_in_quiet_hours", lambda: False)
    yield opened
    engine.dispose()


def _seed(session, **settings):
    """Five players: three campaign rewards, one shared reward, one already claimed."""
    with session() as db:
        config = studio.defaults()
        config["notifications"].update({"enabled": True, **settings})
        event = StudioEvent(name="Cup", slug="cup", status="completed", draft_number=1, published_number=1,
                            opens_at=CLOSE - timedelta(days=5), closes_at=CLOSE)
        db.add(event)
        users = [User(telegram_id=100 + n, notifications_enabled=n != 1) for n in range(5)]
        db.add_all(users)
        db.flush()
        db.add(StudioRevision(event_id=event.id, number=1, config=config, actor="op", action="publish",
                              digest=studio.digest(config)))
        for n, user in enumerate(users[:4]):
            entry = StudioEnrollment(event_id=event.id, user_id=user.id, team_key="a", mode="tournament_team",
                                     revision=1, roster=[])
            db.add(entry)
            db.flush()
            game = StudioGame(enrollment_id=entry.id, fixture_key="challenge", status="completed", home="a", away="b",
                              opens_at=CLOSE - timedelta(days=1), deadline=CLOSE, due_at=CLOSE)
            db.add(game)
            db.flush()
            db.add(StudioResult(game_id=game.id, kind="completed", winner="a", detail={}, recorded_at=CLOSE))
            db.flush()
            db.add(StudioEntitlement(enrollment_id=entry.id, source="x", game_id=game.id, tier="free",
                                     assets={} if n == 2 else {"coins": 5}, expires_at=EXPIRES,
                                     claimed_at=CLOSE if n == 3 else None))
        room = StudioCompetition(event_id=event.id, revision=1, kind="solo", status="completed",
                                 host_id=users[4].id, created_at=CLOSE, join_until=CLOSE)
        db.add(room)
        db.flush()
        entrant = StudioParticipant(event_id=event.id, competition_id=room.id, user_id=users[4].id, team_key="a", revision=1,
                                    joined_at=CLOSE)
        db.add(entrant)
        db.flush()
        db.add(StudioCompetitionReward(participant_id=entrant.id, source="y", tier="free", assets={"gems": 1},
                                       expires_at=EXPIRES))
        db.commit()
        return event.id


def _bot(effect=None):
    return SimpleNamespace(send_message=AsyncMock(side_effect=effect))


def _sent(bot):
    return [call.args[0] for call in bot.send_message.await_args_list]


@pytest.mark.asyncio
async def test_only_players_with_something_to_claim_are_told_once(session):
    _seed(session)
    bot = _bot()
    await notices.send_due(bot, now=EXPIRES - timedelta(hours=30))
    assert _sent(bot) == []
    await notices.send_due(bot, now=LATE)
    await notices.send_due(bot, now=LATE + timedelta(hours=2))
    # 101 switched notifications off, 102 won nothing, 103 has claimed.
    assert _sent(bot) == [100, 104]
    assert "17 Dec, 17:30 IST" in bot.send_message.await_args.args[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("settings", [{"enabled": False}, {"claim_hours": 0}])
async def test_the_event_can_switch_it_off(session, settings):
    _seed(session, **settings)
    bot = _bot()
    await notices.send_due(bot, now=LATE)
    bot.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_nothing_goes_out_after_the_rewards_expired_or_to_a_deleted_event(session):
    key = _seed(session)
    bot = _bot()
    await notices.send_due(bot, now=EXPIRES + timedelta(minutes=1))
    with session() as db:
        db.get(StudioEvent, key).status = "deleted"
        db.commit()
    await notices.send_due(bot, now=LATE)
    bot.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_failed_message_is_tried_three_times_and_a_block_is_remembered(session):
    _seed(session)
    bot = _bot(TimedOut())
    for step in range(6):
        await notices.send_due(bot, now=LATE + timedelta(hours=step))
    assert _sent(bot).count(100) == 3
    with session() as db:
        db.query(StudioClaimNotice).delete()
        db.commit()
    await notices.send_due(_bot(Forbidden("blocked")), now=LATE)
    with session() as db:
        assert db.query(User).filter_by(telegram_id=100).one().dm_blocked


@pytest.mark.asyncio
async def test_an_idle_bot_does_not_look_every_tick(session, monkeypatch):
    calls = []
    monkeypatch.setattr(notices, "reserve", lambda now: calls.append(now) or [])
    state = {}
    await notices.send_due(_bot(), state=state)
    await notices.send_due(_bot(), state=state)
    assert len(calls) == 1


def test_new_events_remind_by_default_and_saved_ones_keep_their_choice():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        fresh = studio.create(db, "New", "new-cup", "op")
        assert studio.revision(db, fresh).config["notifications"] == {
            "enabled": True, "reminders_hours": [6, 1], "claim_hours": 24}
    assert studio.normalize({"notifications": {"enabled": False, "reminders_hours": [3]}})["notifications"]["enabled"] is False
    with pytest.raises(ValueError, match="12 to 168"):
        studio.normalize({"notifications": {"claim_hours": 2}})
