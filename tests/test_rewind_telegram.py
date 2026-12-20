"""Simulated Telegram transport, real callbacks, SQLite and engines."""
from datetime import timedelta
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from telegram.error import TelegramError

from handlers import rewind as H
from services import button_access, tournament_only_guard
from services.rewind import game as G, records, views as V
from test_rewind_store import NOW, S, complete, rooms  # noqa: F401


def _update(tg=100, chat=-1, data=None):
    msg = NS(reply_text=AsyncMock(), reply_photo=AsyncMock())
    q = NS(data=data, answer=AsyncMock(), message=msg, edit_message_text=AsyncMock()) if data else None
    return NS(effective_message=msg, effective_chat=NS(id=chat), callback_query=q,
              effective_user=NS(id=tg, is_bot=False))


def _context(*args):
    return NS(bot=NS(username="CmuTestBot", send_message=AsyncMock(),
                     edit_message_text=AsyncMock()), args=list(args))


def _buttons(card):
    return [b.callback_data for row in card.keys for b in row if b.callback_data]


def _verify(card):
    assert len(card.html) < 3800
    assert all(len(key.encode()) <= 64 for key in _buttons(card))
    assert json.dumps(card.blocks)
    if card.keys:
        assert card.markup.to_dict()


@pytest.mark.parametrize("when", [G.START - timedelta(days=1), G.START, NOW, G.END])
def test_calendar_and_all_previews(when):
    tg = 1234567890123
    home = V.home(tg, {}, when)
    _verify(home)
    for data in _buttons(home):
        H._callback(data, tg)
        with pytest.raises(G.RuleError):
            H._callback(data, 7)
    for n in G.DAYS:
        c = V.chapter(tg, -1, n, when)
        _verify(c)
        assert any(":play:" in k for k in _buttons(c)) == (
            G.START <= when < G.END and n <= G.unlocked(when))


def test_guard_and_registration(monkeypatch):
    monkeypatch.setattr(H, "_now", lambda: NOW)
    app = Mock()
    H.register(app)
    assert app.add_handler.call_count == 2
    assert "rewind" in app.add_handler.call_args_list[0].args[0].commands
    assert app.job_queue.run_once.called
    for data in ["rw26:play:100:7", "rw26:invite:100:7", "rw26:g:12:8:join"]:
        assert tournament_only_guard._callback_action(data, NS(bot_data={}), -1)
    assert button_access.is_shared_callback_data("rw26:g:1:2:Drive")
    assert button_access.is_shared_callback_data("rw26:mine")
    assert not button_access.is_shared_callback_data("rw26:play:100:1")
    for bad in ["rw26:g:1:-1:join", "rw26:g::::", "rw26:fake:100:0"]:
        with pytest.raises(G.RuleError):
            H._callback(bad, 100)


def test_all_playing_and_result_screens(rooms):
    for day in G.DAYS:
        v = S.run(S.start, 100, -1, day, False, NOW)
        for _ in range(150):
            card = V.match(v, 100, NOW, "RewindBot")
            _verify(card)
            if day == 10:
                assert "Past you" in card.html
            if v["status"] == "done":
                break
            route, arg = H._callback(_buttons(card)[0], 100)
            assert route == "g"
            v = S.run(S.act, 100, -1, *arg, NOW)
        else:
            pytest.fail("stalled")
        assert "Memory unlocked" in card.html
        _verify(V.top(100, day, S.run(records.leaderboard, day)))
    _verify(V.hall(100, 0, S.run(records.hall)))
    _verify(V.tree(100, S.run(records.community), NOW))
    assert ":legacy:" in str(_buttons(V.home(100, S.run(records.calendar, 100), G.END)))


async def test_command_edit_recovery_and_stale_tap(rooms, monkeypatch):
    monkeypatch.setattr(H, "_now", lambda: NOW)
    update, ctx = _update(), _context()
    await H.command(update, ctx)
    assert "CMU REWIND" in update.effective_message.reply_text.await_args.args[0]
    play = _update(data="rw26:play:100:1")
    await H.command(play, ctx)
    args = play.callback_query.edit_message_text.await_args
    data = args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
    turn = _update(data=data)
    turn.callback_query.answer.side_effect = TelegramError("expired")
    await H.command(turn, ctx)
    turn.callback_query.edit_message_text.assert_awaited_once()
    duplicate = _update(data=data)
    await H.command(duplicate, ctx)
    assert duplicate.callback_query.answer.await_args.kwargs["show_alert"]
    duplicate.callback_query.edit_message_text.assert_not_awaited()
    current = S.run(S.resume, 100, -1, 1)
    assert current["revision"] == 2
    assert "6/30" in V.match(current, 100, NOW).html


async def test_group_never_gets_capsule(rooms, monkeypatch):
    monkeypatch.setattr(H, "_now", lambda: NOW)
    secret = "hidden-abc<&>"
    complete(S.run(S.start, 100, -1, 1, False, NOW))
    ctx = _context("note", secret)
    public = _update()
    await H.command(public, ctx)
    assert secret not in str(public.effective_message.reply_text.await_args)
    ctx.bot.send_message.assert_not_awaited()
    await H.command(_update(chat=100), ctx)
    ctx.bot.send_message.reset_mock()
    v = S.run(S.start, 100, -1, 10, False, NOW)
    while v["status"] == "live":
        turn = _update(data=_buttons(V.match(v, 100, NOW))[0])
        await H.command(turn, ctx)
        assert secret not in str(turn.callback_query.edit_message_text.await_args)
        updated = S.run(S.resume, 100, -1, 10)
        assert updated["revision"] > v["revision"]
        v = updated
    ctx.bot.send_message.assert_awaited_once()
    sent = ctx.bot.send_message.await_args.kwargs
    assert sent["protect_content"] and sent["chat_id"] == 100
    assert sent["parse_mode"] is None and secret in sent["text"]


async def test_clock_only_edits_opted_in_board_and_recovers(rooms, monkeypatch):
    ctx = _context("midnight")
    monkeypatch.setattr(H, "_now", lambda: NOW)
    update = _update()
    update.effective_message.reply_text.return_value = NS(message_id=754)
    await H.command(update, ctx)
    monkeypatch.setattr(H, "_now", lambda: G.END)
    ctx.bot.edit_message_text.side_effect = TelegramError("offline")
    await H.tick(ctx)
    ctx.bot.edit_message_text.side_effect = None
    await H.tick(ctx)
    await H.tick(ctx)
    assert ctx.bot.edit_message_text.await_count == 2
    sent = ctx.bot.edit_message_text.await_args.kwargs
    assert "Happy 2027" in sent["text"] and sent["message_id"] == 754 and sent["chat_id"] == -1
    ctx.bot.send_message.assert_not_awaited()


async def test_kill_switch(rooms, monkeypatch):
    monkeypatch.setenv("CMU_REWIND_ENABLED", "0")
    update = _update(data="rw26:play:100:1")
    await H.command(update, _context())
    assert "paused" in update.callback_query.answer.await_args.args[0]
    assert not S.run(records.calendar, 100)


async def test_personal_artwork_and_legacy_gate(rooms, monkeypatch):
    from PIL import Image

    monkeypatch.setattr(H, "_now", lambda: NOW)
    complete(S.run(S.start, 100, -1, 1, False, NOW))
    u = _update()
    await H.command(u, _context("legacy"))
    u.effective_message.reply_photo.assert_not_awaited()
    assert "ten memories" in u.effective_message.reply_text.await_args.args[0]
    for day in range(2, 11):
        complete(S.run(S.start, 100, -1, day, False, NOW))
    for mode in ("wrapped", "legacy", "lights"):
        u = _update()
        await H.command(u, _context(mode))
        u.effective_message.reply_photo.assert_awaited_once()
        data = u.effective_message.reply_photo.await_args.args[0]
        with Image.open(data) as image:
            assert image.format == "PNG"
            assert image.size == (1080, 1080 if mode == "lights" else 1350)
            image.verify()


async def test_broken_image_uses_saved_text(rooms, monkeypatch):
    from services.rewind import artwork
    monkeypatch.setattr(artwork, "render", Mock(side_effect=OSError("font error")))
    complete(S.run(S.start, 100, -1, 1, False, NOW))
    update = _update()
    await H.command(update, _context("wrapped"))
    assert "1/10 memories" in update.effective_message.reply_text.await_args.args[0]
