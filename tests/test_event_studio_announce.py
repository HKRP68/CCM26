"""The launch post: queued by the website, sent once by the bot."""
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from telegram.error import BadRequest, Forbidden, RetryAfter, TimedOut

import models  # noqa: F401
import models_events  # noqa: F401
from database import Base
from models_events import StudioAnnouncement, StudioAudit, StudioEvent, StudioRevision
from services import event_studio as studio, event_studio_announce as announce

NOW = datetime.utcnow().replace(microsecond=0)
GROUP = -100777


@pytest.fixture
def shop(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    @contextmanager
    def session():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(announce, "get_session", session)
    monkeypatch.setattr(announce, "official_group_id", lambda: GROUP)
    monkeypatch.setenv("BOT_USERNAME", "ExampleBot")
    monkeypatch.setenv("MINIAPP_NAME", "app")
    yield session
    engine.dispose()


def _event(db, opens=timedelta(hours=-1), status="live", **fields):
    config = studio.defaults()
    config.update(timezone="Asia/Kolkata", max_users=1500, description="Win <the> cup & more",
                  banner_url="https://example.com/banner.png", **fields)
    config["milestones"] = [{"id": "m1", "stars": 5, "free": {"coins": 100}, "diamond": {"coins": 2500}}]
    event = StudioEvent(name="Cup <b>", slug="cup", command_id="AB12", status=status, draft_number=2, published_number=2,
                        opens_at=NOW + opens, closes_at=NOW + timedelta(days=3))
    db.add(event)
    db.flush()
    db.add(StudioRevision(event_id=event.id, number=2, config=config, actor="operator", action="publish",
                          digest=studio.digest(config)))
    db.commit()
    return event


def _queue(session, when="now", **kwargs):
    with session() as db:
        event = _event(db, **kwargs)
        announce.queue(db, event, when, "operator", NOW)
        db.commit()
        return event.id


def _row(session, key):
    with session() as db:
        return db.get(StudioAnnouncement, key)


def _bot(**kwargs):
    sent = AsyncMock(return_value=SimpleNamespace(message_id=55))
    bot = SimpleNamespace(send_photo=sent, send_message=AsyncMock(return_value=SimpleNamespace(message_id=56)))
    for name, effect in kwargs.items():
        getattr(bot, name).side_effect = effect
    return bot


@pytest.mark.asyncio
async def test_the_post_goes_out_once_with_banner_dates_rewards_and_button(shop):
    key = _queue(shop)
    bot = _bot()
    await announce.send_due(bot, now=NOW)
    await announce.send_due(bot, now=NOW + timedelta(days=1))
    bot.send_photo.assert_awaited_once()
    chat, photo = bot.send_photo.await_args.args
    options = bot.send_photo.await_args.kwargs
    assert (chat, photo) == (GROUP, "https://example.com/banner.png")
    text = options["caption"]
    assert "Cup &lt;b&gt;" in text and "Win &lt;the&gt; cup &amp; more" in text
    assert "IST" in text and "5 stars: up to 2,500 coins" in text
    assert "<b>Places</b> · 1,500" in text and "/event_ab12" in text
    assert len(text) <= 1024
    assert options["reply_markup"].inline_keyboard[0][0].url == f"https://t.me/ExampleBot/app?startapp=events_{key}"
    row = _row(shop, key)
    assert (row.status, row.message_id, row.chat_id) == ("sent", 55, GROUP)
    with shop() as db, pytest.raises(ValueError, match="already announced"):
        announce.queue(db, db.get(StudioEvent, key), "now", "operator", NOW)


@pytest.mark.asyncio
async def test_a_post_for_the_opening_waits_for_it_even_when_it_moves(shop):
    key = _queue(shop, "open", opens=timedelta(hours=2), status="scheduled")
    bot = _bot()
    await announce.send_due(bot, now=NOW + timedelta(hours=1))
    with shop() as db:
        db.get(StudioEvent, key).opens_at = NOW + timedelta(hours=5)
        db.commit()
    await announce.send_due(bot, now=NOW + timedelta(hours=3))
    bot.send_photo.assert_not_awaited()
    await announce.send_due(bot, now=NOW + timedelta(hours=5))
    bot.send_photo.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_refused_banner_still_posts_the_text(shop):
    key = _queue(shop)
    bot = _bot(send_photo=BadRequest("wrong file identifier/HTTP URL specified"))
    await announce.send_due(bot, now=NOW)
    bot.send_message.assert_awaited_once()
    assert _row(shop, key).status == "sent"


@pytest.mark.asyncio
@pytest.mark.parametrize("effect, failure", [(Forbidden("kicked"), "forbidden"), (TimedOut(), "unconfirmed")])
async def test_a_failed_post_is_never_repeated_by_itself(shop, effect, failure):
    key = _queue(shop)
    bot = _bot(send_photo=effect)
    await announce.send_due(bot, now=NOW)
    await announce.send_due(bot, now=NOW + timedelta(hours=1))
    bot.send_photo.assert_awaited_once()
    bot.send_message.assert_not_awaited()
    assert (_row(shop, key).status, _row(shop, key).failure) == ("failed", failure)
    with shop() as db:  # The operator may ask for it again.
        announce.queue(db, db.get(StudioEvent, key), "now", "operator", NOW)
        db.commit()
    bot.send_photo.side_effect = None
    await announce.send_due(bot, now=NOW)
    assert _row(shop, key).status == "sent"


@pytest.mark.asyncio
async def test_flood_control_waits_and_a_lost_worker_is_reported(shop):
    key = _queue(shop)
    bot = _bot(send_photo=RetryAfter(30))
    await announce.send_due(bot, now=NOW, limit=1)
    assert _row(shop, key).status == "queued" and _row(shop, key).due_at > NOW
    with shop() as db:
        row = db.get(StudioAnnouncement, key)
        row.status, row.leased_until = "sending", NOW
        db.commit()
    await announce.send_due(bot, now=NOW + timedelta(minutes=1))
    assert (_row(shop, key).status, _row(shop, key).failure) == ("failed", "unconfirmed")


@pytest.mark.asyncio
async def test_cancelled_and_ended_events_are_not_announced(shop):
    key = _queue(shop)
    with shop() as db:
        db.get(StudioEvent, key).status = "cancelled"
        db.commit()
    bot = _bot()
    await announce.send_due(bot, now=NOW)
    bot.send_photo.assert_not_awaited()
    assert _row(shop, key).status == "cancelled"


def test_an_operator_can_cancel_a_waiting_post(shop):
    key = _queue(shop, "open", opens=timedelta(hours=2), status="scheduled")
    with shop() as db:
        event = db.get(StudioEvent, key)
        announce.cancel(db, event, "operator", NOW)
        db.commit()
        assert announce.view(db, event, studio.revision(db, event).config)["status"] == "cancelled"
        with pytest.raises(ValueError, match="no waiting"):
            announce.cancel(db, event, "operator", NOW)
        assert [row.detail["when"] for row in db.query(StudioAudit).filter_by(action="announcement")] == ["open", "cancelled"]


def test_a_draft_without_dates_or_rewards_still_previews():
    config = studio.defaults()
    event = SimpleNamespace(id=1, name="Draft", published_number=None, opens_at=None, closes_at=None, command_id=None)
    text = announce.compose(event, config)["text"]
    assert "Starts" not in text and "Join with /events" in text
