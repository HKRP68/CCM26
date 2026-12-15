"""Regression tests for the Challenge League (/cipl) duplicate-picker bug.

A re-prompt (a /rcl resume, or the edit-in-place fallback when a Telegram edit
fails) used to leave the previous bowler/approach picker in the chat while
sending a fresh one — two live pickers, each with a different scorecard, both
still tappable. These tests pin the "at most one live picker" invariant on the
low-level message helpers.

They use lightweight fakes for the Telegram bot so they run under plain
unittest without a network or a real Application.
"""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from telegram.error import BadRequest

from handlers import cipl_play as cp


class _Sent:
    def __init__(self, message_id):
        self.message_id = message_id


class _FakeBot:
    def __init__(self):
        self.sent = []       # list of message_ids sent
        self.deleted = []    # list of message_ids deleted
        self.edited = []     # list of message_ids edited
        self.cleared = []
        self._next_id = 1000
        self.edit_error = None
        self.delete_should_fail = False

    async def send_message(self, chat_id, text, **kwargs):
        self._next_id += 1
        self.sent.append(self._next_id)
        return _Sent(self._next_id)

    async def delete_message(self, chat_id, message_id):
        if self.delete_should_fail:
            raise RuntimeError("simulated delete failure")
        self.deleted.append(message_id)

    async def edit_message_reply_markup(self, chat_id, message_id, reply_markup):
        self.cleared.append((message_id, reply_markup))

    async def edit_message_text(self, text, chat_id=None, message_id=None, **kwargs):
        if self.edit_error:
            raise self.edit_error
        self.edited.append(message_id)


class _FakeContext:
    def __init__(self):
        self.bot = _FakeBot()
        self.bot_data = {}
        self.job_queue = None


def _run(coro):
    # A fresh loop per call: asyncio.run() elsewhere in the suite closes the
    # process-wide loop, and get_event_loop() then raises here — which silently
    # took this whole module out of the run.
    return asyncio.run(coro)


class NewActionMessageTests(unittest.TestCase):
    def test_replaces_previous_picker(self):
        ctx = _FakeContext()
        state = {"chat_id": 42, "match_id": 7, "action_msg_id": 500,
                 "over_msg_ids": [500]}
        _run(cp._new_action_message(ctx, state, "pick a bowler", []))
        # The old picker (500) must be deleted, and exactly one new message sent.
        self.assertIn(500, ctx.bot.deleted)
        self.assertEqual(len(ctx.bot.sent), 1)
        # action_msg_id now points at the new message; the stale id is gone.
        self.assertEqual(state["action_msg_id"], ctx.bot.sent[0])
        self.assertNotIn(500, state["over_msg_ids"])
        self.assertIn(ctx.bot.sent[0], state["over_msg_ids"])

    def test_no_delete_when_no_previous(self):
        ctx = _FakeContext()
        state = {"chat_id": 42, "match_id": 7, "action_msg_id": None,
                 "over_msg_ids": []}
        _run(cp._new_action_message(ctx, state, "pick a bowler", []))
        self.assertEqual(ctx.bot.deleted, [])
        self.assertEqual(len(ctx.bot.sent), 1)

    def test_clears_the_previous_keyboard_if_deletion_fails(self):
        ctx = _FakeContext()
        ctx.bot.delete_should_fail = True
        state = {"chat_id": 42, "match_id": 7, "action_msg_id": 500,
                 "over_msg_ids": [500]}
        _run(cp._new_action_message(ctx, state, "pick a bowler", []))
        self.assertEqual(ctx.bot.cleared, [(500, None)])
        self.assertEqual(state["action_msg_id"], ctx.bot.sent[0])


def test_recovery_waits_for_the_opening_picker():
    async def scenario():
        ctx = _FakeContext()
        match = SimpleNamespace(id=7100, overs=20, stadium="Eden Gardens")
        bat = SimpleNamespace(id=1, telegram_id=11, username="bat")
        bowl = SimpleNamespace(id=2, telegram_id=22, username="bowl")
        announcing = asyncio.Event()
        release = asyncio.Event()

        async def announce(*args):
            announcing.set()
            await release.wait()

        with patch.object(cp.cipl_match, "build_cipl_state", return_value={}), \
                patch.object(cp, "_ss", new_callable=AsyncMock) as save, \
                patch.object(cp, "_cleanup_setup_and_announce", side_effect=announce), \
                patch.object(cp, "_prompt_bowler", new_callable=AsyncMock) as prompt, \
                patch.object(cp, "_gs", new_callable=AsyncMock) as load:
            launch = asyncio.create_task(cp.begin_cipl_match(
                ctx, 42, match, bat, bowl, [], [], "Bat", "Bowl", "Hard",
                draft={"conditions": {"day_night": "Night"}}))
            try:
                await asyncio.wait_for(announcing.wait(), timeout=1)
                resumed = await cp.cipl_resume(
                    ctx, match.id, only_if_stalled=True, lock_timeout=0.01)
                assert resumed is None
                load.assert_not_awaited()
            finally:
                release.set()
                await launch
            save.assert_awaited_once()
            assert save.await_args.kwargs["initial"] is True
            prompt.assert_awaited_once()
        cp.release_match_lock(match.id)

    _run(scenario())


def test_only_the_current_bowler_card_can_advance_the_match():
    async def scenario():
        ctx = _FakeContext()
        mid, actor = 7101, 22
        bowler = {"roster_id": 600, "name": "Bowler"}
        state = {"chat_id": 42, "bowl_user_tg": actor, "action_msg_id": 501,
                 "bowl_xi": [bowler]}
        with patch.object(cp, "_gs", return_value=state), \
                patch.object(cp, "_get_next_action", return_value=cp.A_PICK_CIPL_BOWLER), \
                patch.object(cp, "_innings_quota_used", return_value=False), \
                patch.object(cp.cipl_match, "eligible_bowlers", return_value=[bowler]), \
                patch.object(cp, "_ss", new_callable=AsyncMock) as save, \
                patch.object(cp, "_prompt_bowl_approach", new_callable=AsyncMock) as advance:
            ok, reason = await cp.submit_pick(ctx, mid, actor, cp.PICK_BOWLER,
                                              600, prompt=(42, 500))
            assert not ok and "replaced" in reason
            save.assert_not_awaited()
            ok, _ = await cp.submit_pick(ctx, mid, actor, cp.PICK_BOWLER,
                                         600, prompt=(42, 501))
            assert ok
            assert state["current_bowler"] == bowler
            assert save.await_args.kwargs["next_action"] == cp.A_PICK_BOWL_APPROACH
            advance.assert_awaited_once()
        cp.release_match_lock(mid)

    _run(scenario())


class EditActionMessageTests(unittest.TestCase):
    def test_edit_in_place_keeps_single_message(self):
        ctx = _FakeContext()
        state = {"chat_id": 42, "match_id": 7, "action_msg_id": 500,
                 "over_msg_ids": [500]}
        _run(cp._edit_action_message(ctx, state, "choose approach", []))
        # Successful edit → no new message, no delete, same id retained.
        self.assertEqual(ctx.bot.sent, [])
        self.assertEqual(ctx.bot.deleted, [])
        self.assertEqual(ctx.bot.edited, [500])
        self.assertEqual(state["action_msg_id"], 500)

    def test_deleted_picker_is_replaced(self):
        ctx = _FakeContext()
        ctx.bot.edit_error = BadRequest("Message to edit not found")
        state = {"chat_id": 42, "match_id": 7, "action_msg_id": 500,
                 "over_msg_ids": [500]}
        _run(cp._edit_action_message(ctx, state, "choose approach", []))
        self.assertEqual(ctx.bot.deleted, [])
        self.assertEqual(len(ctx.bot.sent), 1)
        self.assertEqual(state["action_msg_id"], ctx.bot.sent[0])
        self.assertNotIn(500, state["over_msg_ids"])

    def test_uncertain_edit_failure_keeps_the_existing_picker(self):
        ctx = _FakeContext()
        ctx.bot.edit_error = RuntimeError("simulated edit failure")
        state = {"chat_id": 42, "match_id": 7, "action_msg_id": 500,
                 "over_msg_ids": [500]}
        with self.assertRaisesRegex(RuntimeError, "simulated edit failure"):
            _run(cp._edit_action_message(ctx, state, "choose approach", []))
        self.assertEqual(ctx.bot.sent, [])
        self.assertEqual(state["action_msg_id"], 500)


if __name__ == "__main__":
    unittest.main()
