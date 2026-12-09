"""Regression coverage for stale setup timers and duplicate scorecard edits."""
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest


@pytest.mark.asyncio
async def test_old_selection_timeout_does_not_cancel_new_window():
    from handlers import challenge as ch
    draft = {"draft_id": 41, "chat_id": -100, "sel_generation": 2,
             "sel_awaiting": [123], "sel_phase": "xi"}
    ctx = SimpleNamespace(bot_data={ch._challenge_team_draft_key(41): draft,
                                     ch._challenge_draft_chat_key(-100): 41},
                          job=SimpleNamespace(data={"draft_id":41,"generation":1}),
                          bot=AsyncMock(), job_queue=None)
    await ch._selection_forfeit(ctx)
    assert ctx.bot_data[ch._challenge_team_draft_key(41)] is draft
    ctx.bot.delete_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_absolute_expiry_leaves_active_xi():
    from handlers import challenge as ch
    draft = {"draft_id":41,"chat_id":-100,"sel_generation":3,"sel_awaiting":[123]}
    ctx = SimpleNamespace(bot_data={ch._challenge_team_draft_key(41):draft},
                          job=SimpleNamespace(data={"draft_id":41,"chat_id":-100,"message_id":5}),
                          bot=AsyncMock(),job_queue=None)
    await ch._expire_challenge_draft(ctx)
    assert ctx.bot_data[ch._challenge_team_draft_key(41)] is draft


@pytest.mark.asyncio
async def test_unchanged_live_scorecard_does_not_send_duplicate():
    from handlers import cipl_play as cp
    from telegram.error import BadRequest
    ctx = SimpleNamespace(bot=AsyncMock())
    ctx.bot.edit_message_text.side_effect=BadRequest("Message is not modified")
    state={"chat_id":-100,"action_msg_id":5,"over_msg_ids":[5]}
    await cp._edit_action_message(ctx,state,"score",None,extras=False)
    ctx.bot.send_message.assert_not_awaited()
    ctx.bot.delete_message.assert_not_awaited()
    assert state["action_msg_id"]==5


@pytest.mark.asyncio
async def test_network_edit_failure_does_not_create_new_card():
    from handlers import cipl_play as cp
    from telegram.error import TimedOut
    ctx=SimpleNamespace(bot=AsyncMock())
    ctx.bot.edit_message_text.side_effect=TimedOut()
    state={"chat_id":-100,"action_msg_id":5,"over_msg_ids":[5]}
    with pytest.raises(TimedOut):
        await cp._edit_action_message(ctx,state,"score",None,extras=False)
    ctx.bot.send_message.assert_not_awaited()
    assert state["action_msg_id"]==5
