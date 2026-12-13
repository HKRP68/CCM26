"""HitFest 2.1 live-card publication contract (no network or real Telegram)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from telegram.error import NetworkError

from handlers import hitfest as H
from services import hitfest_engine as E


def _battle(mode="live"):
    return dict(id=1, chat=-1001, score=10, control=None, revision=2,
                state=dict(message_mode=mode, round=0, overs=5, index=0,
                           players=[E.participant(1, 1, "A")], delivery_seq=0))


def test_live_identity_follows_delivery_and_turn():
    b = _battle()
    s = b["state"]
    a = H._live_identity(s)
    s["delivery_seq"] = 1
    assert H._live_identity(s) != a
    s["message_mode"] = "compact"
    a = H._live_identity(s)
    s["delivery_seq"] += 1
    assert H._live_identity(s) == a
    s["round"] = 1
    assert H._live_identity(s) != a


def test_republish_edits_instead_of_resending():
    b = _battle()
    bot = SimpleNamespace(edit_message_reply_markup=AsyncMock())
    send = AsyncMock(side_effect=[SimpleNamespace(message_id=11), SimpleNamespace(message_id=12)])
    with patch.object(H.S, "message_ids", return_value=True), \
         patch.object(H.R, "send_rich_message", send), \
         patch.object(H, "_live_card_view", return_value=([], "card")), \
         patch.object(H, "_edit_live_card", new_callable=AsyncMock) as edit:
        assert asyncio.run(H._publish_live_card(bot, b, None)) == 11
        assert asyncio.run(H._publish_live_card(bot, b, None)) == 11
        assert send.await_count == 1
        assert edit.await_count == 1
        b["state"]["delivery_seq"] = 1
        assert asyncio.run(H._publish_live_card(bot, b, None)) == 12
        assert send.await_count == 2
        bot.edit_message_reply_markup.assert_awaited_once_with(chat_id=-1001, message_id=11, reply_markup=None)


def test_ambiguous_send_recovery_uses_canonical_card():
    b = _battle()
    bot = SimpleNamespace(edit_message_reply_markup=AsyncMock())
    send = AsyncMock(side_effect=NetworkError("lost receipt"))
    with patch.object(H.S, "message_ids", return_value=True), \
         patch.object(H.R, "send_rich_message", send), \
         patch.object(H, "_live_card_view", return_value=([], "card")), \
         patch.object(H, "render", return_value=([], "centre")), \
         patch.object(H, "_edit_live_card", new_callable=AsyncMock) as edit:
        with pytest.raises(NetworkError):
            asyncio.run(H._publish_live_card(bot, b, None))
        assert asyncio.run(H._publish_live_card(bot, b, None)) == 10
        assert send.await_count == 1
        edit.assert_awaited_once_with(bot, -1001, 10, [], "centre", None)
