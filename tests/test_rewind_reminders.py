"""Private pushes with a fake Telegram transport and actual SQLite claims."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.error import Forbidden, RetryAfter, TimedOut

from models import User, Tournament, TournamentStrictDay
from models_rewind import RewindReminder, RewindEntry
from services.rewind import game as G, reminders as R, store as S
from test_rewind_store import rooms, complete  # noqa: F401


@pytest.fixture
def delivery(rooms, monkeypatch):
    with rooms.begin() as db:
        for model in (Tournament, TournamentStrictDay, RewindReminder):
            model.__table__.create(db.get_bind(), checkfirst=True)
    monkeypatch.setattr(R, "PACE", 0)
    monkeypatch.setattr(R, "_now", lambda: G.START + timedelta(hours=9))
    monkeypatch.setenv("CMU_REWIND_ENABLED", "1")
    monkeypatch.setenv("CMU_REWIND_REMINDERS_ENABLED", "1")
    return rooms, SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()), bot_data={})


@pytest.mark.parametrize("offset, expected", [
    (-1, None), (0, None), (8.99, None), (9, (1, 0)),
    (19.9, (1, 0)), (20, (1, 1)), (23, None),
    (9*24+20, (10, 0)), (9*24+21, (10, 1)), (10*24, None)])
def test_slots(offset, expected):
    assert R.slot_at(G.START + timedelta(hours=offset)) == expected


async def test_registered_audience_and_restart(delivery, monkeypatch):
    rooms, ctx = delivery
    with rooms.begin() as db:
        db.get(User, 2).notifications_enabled = False
        db.get(User, 3).dm_blocked = True
        db.add_all([User(telegram_id=401, is_banned=True),
                    User(telegram_id=402, needs_debut=True),
                    User(telegram_id=403, tournament_only=True),
                    User(telegram_id=-20)])
    await R.tick(ctx)
    assert ctx.bot.send_message.await_count == 1
    sent = ctx.bot.send_message.await_args.kwargs
    assert sent["chat_id"] == 100 and not sent["disable_notification"]
    assert sent["reply_markup"].inline_keyboard[0][0].callback_data == "rw26:home:100:0"
    assert "Unfinished chapters: 1" in sent["text"]
    restarted = SimpleNamespace(bot=ctx.bot, bot_data={})
    await R.tick(restarted)
    assert ctx.bot.send_message.await_count == 1
    monkeypatch.setattr(R, "_now", lambda: G.START + timedelta(hours=20))
    await R.tick(restarted)
    assert ctx.bot.send_message.await_count == 2


async def test_finish_and_catchup(delivery, monkeypatch):
    rooms, ctx = delivery
    complete(S.run(S.start, 100, -1, 1, False, G.START))
    with rooms.begin() as db:
        db.get(User, 2).notifications_enabled = False
        db.get(User, 3).notifications_enabled = False
    await R.tick(ctx)
    ctx.bot.send_message.assert_not_awaited()
    monkeypatch.setattr(R, "_now", lambda: G.START + timedelta(days=1, hours=20))
    await R.tick(ctx)
    assert "Unfinished chapters: 2" in ctx.bot.send_message.await_args.kwargs["text"]
    assert ctx.bot.send_message.await_count == 1
    monkeypatch.setattr(R, "_now", lambda: G.END)
    await R.tick(ctx)
    assert ctx.bot.send_message.await_count == 1


async def test_retry_and_blocked(delivery):
    rooms, ctx = delivery
    ctx.bot.send_message.side_effect = RetryAfter(120)
    await R.tick(ctx)
    assert ctx.bot.send_message.await_count == 1
    with rooms() as db:
        assert db.get(RewindReminder, (100, 1, 0)) is None
    await R.tick(ctx)
    assert ctx.bot.send_message.await_count == 1
    ctx.bot_data.clear()
    ctx.bot.send_message.side_effect = [Forbidden("blocked"), TimedOut(), None]
    await R.tick(ctx)
    assert ctx.bot.send_message.await_count == 4
    with rooms() as db:
        assert db.get(User, 1).dm_blocked
        assert db.get(RewindReminder, (200, 1, 0))
    await R.tick(ctx)
    assert ctx.bot.send_message.await_count == 4


async def test_pause(delivery, monkeypatch):
    _, ctx = delivery
    monkeypatch.setenv("CMU_REWIND_REMINDERS_ENABLED", "0")
    await R.tick(ctx)
    ctx.bot.send_message.assert_not_awaited()


def test_duplicate_reservations_and_preferences(delivery):
    rooms, _ = delivery
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: S.run(R.reserve, 100, 1, 0), range(4)))
    assert results.count([1]) == 1
    with rooms.begin() as db:
        db.get(User, 2).notifications_enabled = False
    assert S.run(R.reserve, 200, 1, 0) is None
