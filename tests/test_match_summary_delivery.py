"""The Match Summary card must actually reach the chat when a match ends.

The bug this pins: ``_miniapp_row`` returned the python-telegram-bot
``InlineKeyboardMarkup.inline_keyboard`` TUPLE, and the end-of-match code did
``miniapp_row + _rematch_row(state)`` to bolt the Rematch button on. ``tuple +
list`` raises TypeError, so every finished /lpbot and /ciplbot match died right
there — no result message, no scorecard image, and the live state was never
cleaned up. A human-vs-human match skipped that line and was unaffected, which
is exactly why it read as "the bot matches don't generate a scorecard".
"""

import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock
from unittest.mock import AsyncMock, MagicMock

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import handlers.cipl_play as cp


def _state(bot=True):
    state = {
        "match_id": 42, "chat_id": 555, "is_private": False,
        "overs": 20, "stadium": "Eden Gardens",
        "bat_team_name": "Bot XI", "bowl_team_name": "You",
        "is_letsplay": True,
    }
    if bot:
        state["is_bot_match"] = True
        state["bot_user_id"] = 99
        state["bot_persona"] = "tactician"
    return state


class MiniappRowTests(unittest.TestCase):
    def setUp(self):
        self._real = cp._miniapp_row

    def tearDown(self):
        cp._miniapp_row = self._real

    def test_the_row_is_a_list_so_buttons_can_be_appended(self):
        """Whatever the keyboard builder hands back, the Rematch button has to
        be appendable to it."""
        import services.match_broadcast as mb
        real = mb.play_match_keyboard
        mb.play_match_keyboard = lambda *a, **k: InlineKeyboardMarkup(
            [[InlineKeyboardButton("📊 View Match", url="https://example.test")]])
        try:
            rows = cp._miniapp_row(_state())
        finally:
            mb.play_match_keyboard = real

        self.assertIsInstance(rows, list)
        combined = rows + cp._rematch_row(_state())
        self.assertEqual(len(combined), 2)
        # And it still builds a real keyboard.
        self.assertEqual(len(InlineKeyboardMarkup(combined).inline_keyboard), 2)

    def test_a_broken_keyboard_builder_returns_none_not_an_exception(self):
        import services.match_broadcast as mb
        real = mb.play_match_keyboard

        def boom(*a, **k):
            raise RuntimeError("no bot username configured")

        mb.play_match_keyboard = boom
        try:
            self.assertIsNone(cp._miniapp_row(_state()))
        finally:
            mb.play_match_keyboard = real

    def test_the_rematch_button_carries_the_mode(self):
        lp = cp._rematch_row(_state())
        self.assertEqual(lp[0][0].callback_data, "botmatch_again_lp")
        cipl = cp._rematch_row({"league_key": "bbl"})
        self.assertEqual(cipl[0][0].callback_data, "botmatch_again_cipl_bbl")


class SummaryCaptionTests(unittest.TestCase):
    def test_a_practice_card_names_the_venue_and_the_bot_style(self):
        caption = cp._summary_caption(_state(), "🏆 Bot XI beat You by 6 wickets!")
        self.assertIn("Match Summary", caption)
        self.assertIn("Eden Gardens", caption)
        self.assertIn("Bot captain", caption)
        self.assertIn("unranked", caption)

    def test_a_human_match_card_has_no_bot_line(self):
        caption = cp._summary_caption(_state(bot=False), "🤝 Match Tied!")
        self.assertNotIn("Bot captain", caption)

    def test_a_broken_state_still_yields_a_caption(self):
        caption = cp._summary_caption({"is_bot_match": True}, "result")
        self.assertIn("result", caption)

    def test_the_hundred_is_not_described_as_overs(self):
        """A 100-ball match says so, exactly as the match-start card does."""
        state = _state()
        state["ball_format"] = "The100"
        caption = cp._summary_caption(state, "🏆 Bot XI won")
        self.assertIn("The Hundred (100 balls)", caption)
        self.assertNotIn("overs", caption)

    def test_an_over_based_match_still_says_overs(self):
        state = _state()
        state["overs"] = 10
        caption = cp._summary_caption(state, "🏆 Bot XI won")
        self.assertIn("10 overs", caption)


class EndOfMatchDeliveryTests(unittest.TestCase):
    """Drive the real end-of-match tail with fakes and assert the photo goes."""

    def setUp(self):
        self._saved = {name: getattr(cp, name) for name in
                       ("_gs", "_ss", "_miniapp_row", "_delete_prev_over",
                        "_build_cipl_summary_image", "cleanup_state",
                        "release_match_lock", "_team_user_mentions",
                        "_innings_scorecard")}
        self.state = _state()
        cp._miniapp_row = lambda s: [[InlineKeyboardButton(
            "📊 View Match", url="https://example.test")]]
        cp._build_cipl_summary_image = lambda s, r: b"PNGDATA"
        cp.cleanup_state = lambda ctx, mid: None
        cp.release_match_lock = lambda mid: None
        cp._team_user_mentions = lambda s: {}
        cp._innings_scorecard = lambda s, innings_label="": "scorecard"
        milestones = mock.patch.object(cp, "_fire_milestones_async")
        milestones.start()
        self.addCleanup(milestones.stop)

        async def _noop(*args, **kwargs):
            return None

        cp._delete_prev_over = _noop
        cp._ss = _noop

        async def _gs(ctx, mid):
            return self.state

        cp._gs = _gs

        self.ctx = MagicMock()
        self.ctx.bot.send_message = AsyncMock()
        self.ctx.bot.send_photo = AsyncMock()
        self.ctx.bot.send_document = AsyncMock()
        self.ctx.bot.unpin_chat_message = AsyncMock()
        self.ctx.bot.edit_message_text = AsyncMock()

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(cp, name, value)

    async def _complete(self, finalization=None):
        result = {"tie": False, "winner": "Bot XI", "loser": "You",
                  "margin": 6, "margin_type": "wickets"}
        real_compute = cp.cipl_match.compute_result
        real_finalize = cp.asyncio.to_thread
        cp.cipl_match.compute_result = lambda s: result

        async def _to_thread(fn, *args, **kwargs):
            if getattr(fn, "__name__", "") == "_finalize_match_db" and finalization is not None:
                return await finalization()
            return fn(*args, **kwargs)

        cp.asyncio.to_thread = _to_thread
        try:
            await cp._complete_match(self.ctx, 42, self.state)
        finally:
            cp.cipl_match.compute_result = real_compute
            cp.asyncio.to_thread = real_finalize

    def _run(self, finalization=None):
        asyncio.run(self._complete(finalization))

    def test_the_winner_is_visible_while_finalization_is_still_running(self):
        """A blocked stats/reward transaction must not hide a decided result."""
        self.ctx.bot.send_message.return_value = SimpleNamespace(message_id=701)

        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()

            async def finalize():
                entered.set()
                await release.wait()
                return None, ""

            task = asyncio.create_task(self._complete(finalize))
            try:
                await asyncio.wait_for(entered.wait(), timeout=1)
                self.assertFalse(task.done())
                self.ctx.bot.send_message.assert_awaited_once()
                text = self.ctx.bot.send_message.await_args.args[1]
                self.assertIn("Bot XI", text)
                self.assertIn("6 wickets", text)
                self.assertLess(text.index("beat"), text.index("<blockquote"))
                self.assertEqual(self.state["result_msg_id"], 701)
                # Summary delivery now runs alongside this blocked finalizer.
            finally:
                release.set()
                await task

        asyncio.run(scenario())

    def test_a_failed_early_result_send_does_not_stop_finalization(self):
        self.ctx.bot.send_message.side_effect = [
            RuntimeError("Telegram offline"), SimpleNamespace(message_id=702)]
        finalize = AsyncMock(return_value=(None, ""))
        self._run(finalize)
        finalize.assert_awaited_once()
        self.assertEqual(self.ctx.bot.send_message.await_count, 2)
        self.ctx.bot.send_photo.assert_awaited_once()

    def test_rewards_and_tournament_news_update_the_existing_result(self):
        self.ctx.bot.send_message.return_value = SimpleNamespace(message_id=703)
        prize = {"w_coins": 100, "w_gems": 2, "l_coins": 20, "l_gems": 1}
        self._run(AsyncMock(return_value=(prize, "The next round is open.")))
        self.ctx.bot.send_message.assert_awaited_once()
        self.ctx.bot.edit_message_text.assert_awaited_once()
        edit = self.ctx.bot.edit_message_text.await_args.kwargs
        self.assertEqual(edit["chat_id"], self.state["chat_id"])
        self.assertEqual(edit["message_id"], 703)
        self.assertIn("+100 coins", edit["text"])
        self.assertIn("The next round is open.", edit["text"])
        self.assertEqual(edit["reply_markup"],
                         self.ctx.bot.send_message.await_args.kwargs["reply_markup"])

    def test_retry_reuses_the_saved_result_message(self):
        self.state["result_msg_id"] = 704
        prize = {"w_coins": 100, "w_gems": 2, "l_coins": 20, "l_gems": 1}
        finalize = AsyncMock(return_value=(prize, ""))
        self._run(finalize)
        finalize.assert_awaited_once()
        self.ctx.bot.send_message.assert_not_awaited()
        self.ctx.bot.edit_message_text.assert_awaited_once()
        self.assertEqual(
            self.ctx.bot.edit_message_text.await_args.kwargs["message_id"], 704)

    def test_a_failed_result_commit_keeps_the_match_for_recovery(self):
        self.ctx.bot.send_message.return_value = SimpleNamespace(message_id=706)
        finalize = AsyncMock(side_effect=[RuntimeError("commit failed"), (None, "")])
        with mock.patch.object(cp, "cleanup_state") as cleanup, \
                mock.patch.object(cp, "_schedule_cipl_recovery") as retry, \
                mock.patch.object(cp, "_ss", new_callable=AsyncMock) as save:
            self._run(finalize)
            cleanup.assert_not_called()
            retry.assert_called_once_with(self.ctx, 42)
            self.assertFalse(self.state["prompt_delivered"])
            self.assertFalse(any(call.kwargs.get("next_action") == cp.A_COMPLETED
                                 for call in save.await_args_list))

            self._run(finalize)
            cleanup.assert_called_once_with(self.ctx, 42)
            self.assertEqual(save.await_args.kwargs["next_action"], cp.A_COMPLETED)
        self.ctx.bot.send_message.assert_awaited_once()
        self.ctx.bot.send_photo.assert_awaited_once()

    def test_a_failed_result_edit_sends_the_enriched_result(self):
        self.ctx.bot.send_message.return_value = SimpleNamespace(message_id=705)
        self.ctx.bot.edit_message_text.side_effect = RuntimeError("message deleted")
        prize = {"w_coins": 100, "w_gems": 2, "l_coins": 20, "l_gems": 1}
        self._run(AsyncMock(return_value=(prize, "The next round is open.")))
        self.ctx.bot.edit_message_text.assert_awaited_once()
        self.assertEqual(self.ctx.bot.send_message.await_count, 2)
        text = self.ctx.bot.send_message.await_args.args[1]
        self.assertIn("+100 coins", text)
        self.assertIn("The next round is open.", text)
        self.ctx.bot.send_photo.assert_awaited_once()
    def test_summary_is_delivered_while_accounting_is_still_running(self):
        """A slow standings/rewards transaction cannot hold back the summary."""
        async def run():
            accounting_started = asyncio.Event()
            release_accounting = asyncio.Event()
            delivered = []

            async def worker(fn, *args, **kwargs):
                if fn.__name__ == '_finalize_match_db':
                    accounting_started.set()
                    await release_accounting.wait()
                    return None, ''
                if fn.__name__ == 'snapshot':
                    return None
                return fn(*args, **kwargs)

            async def photo(*args, **kwargs):
                await accounting_started.wait()
                self.assertFalse(release_accounting.is_set())
                delivered.append('summary')
                release_accounting.set()

            result = dict(tie=False, winner='Bot XI', loser='You', margin=6, margin_type='wickets')
            self.ctx.bot.send_photo.side_effect = photo
            with mock.patch.object(cp.asyncio, 'to_thread', side_effect=worker), \
                    mock.patch.object(cp.cipl_match, 'compute_result', return_value=result):
                await asyncio.wait_for(cp._complete_match(self.ctx, 42, self.state), timeout=2)
            self.assertEqual(['summary'], delivered)

        asyncio.run(run())

    def test_a_bot_match_posts_both_the_result_and_the_summary_image(self):
        self._run()
        self.ctx.bot.send_message.assert_called_once()
        self.ctx.bot.send_photo.assert_called_once()
        # The image goes out with the View Match AND the Rematch button.
        markup = self.ctx.bot.send_photo.call_args.kwargs["reply_markup"]
        self.assertEqual(len(markup.inline_keyboard), 2)

    def test_the_image_still_goes_when_the_result_message_fails(self):
        self.ctx.bot.send_message = AsyncMock(side_effect=RuntimeError("flood wait"))
        self._run()
        self.ctx.bot.send_photo.assert_called_once()

    def test_a_keyboard_failure_does_not_cost_the_image(self):
        def boom(state):
            raise TypeError("can only concatenate tuple (not \"list\") to tuple")

        cp._miniapp_row = boom
        self._run()
        self.ctx.bot.send_photo.assert_called_once()

    def test_the_match_analysis_file_is_sent_too(self):
        """The third artefact of a finished match, after the result message and
        the summary image: the analysis report, as a real HTML document."""
        self._run()
        self.ctx.bot.send_document.assert_called_once()
        kwargs = self.ctx.bot.send_document.call_args.kwargs
        self.assertEqual(kwargs["filename"], "MatchAnalysis42.html")
        body = kwargs["document"].getvalue().decode("utf-8")
        self.assertIn("<!doctype html>", body)
        self.assertIn("Bot XI beat You by 6 wickets", body)
        # Self-contained: a downloaded file that fetches anything is a blank page.
        self.assertNotIn("https://", body)

    def test_the_analysis_file_goes_out_after_the_image(self):
        """Order matters in chat: result, then card, then the deep dive."""
        calls = []
        self.ctx.bot.send_message = AsyncMock(side_effect=lambda *a, **k: calls.append("msg"))
        self.ctx.bot.send_photo = AsyncMock(side_effect=lambda *a, **k: calls.append("photo"))
        self.ctx.bot.send_document = AsyncMock(side_effect=lambda *a, **k: calls.append("doc"))
        self._run()
        self.assertEqual(calls, ["msg", "photo", "doc"])

    def test_a_failed_analysis_send_does_not_strand_the_live_state(self):
        """The result is already committed by this point. A file that will not
        send must not stop the cleanup — that would leave the match parked on a
        consumed approach pick."""
        cleaned = []
        cp.cleanup_state = lambda ctx, mid: cleaned.append(mid)
        self.ctx.bot.send_document = AsyncMock(side_effect=RuntimeError("too big"))
        self._run()
        self.assertEqual(cleaned, [42])

    def test_a_broken_report_builder_does_not_cost_the_cleanup(self):
        cleaned = []
        cp.cleanup_state = lambda ctx, mid: cleaned.append(mid)
        import services.match_analysis as ma
        real = ma.build_match_analysis_html

        def boom(*a, **k):
            raise ValueError("bad state")

        ma.build_match_analysis_html = boom
        try:
            self._run()
        finally:
            ma.build_match_analysis_html = real
        self.ctx.bot.send_document.assert_not_called()
        self.assertEqual(cleaned, [42])

    def test_the_summary_is_archived_for_lastscorecard(self):
        """A /cipl summary used to be sent and forgotten, so /lastscorecard
        answered "no scorecard yet" for every Challenge League match."""
        from services import scorecard_delivery as sd

        def build(state, result):
            state["_summary_payload"] = {"inn1_team": "You", "winner_name": "Bot XI"}
            return b"PNGDATA"

        cp._build_cipl_summary_image = build
        recorded = []
        with mock.patch.object(sd, "record_cards",
                               side_effect=lambda *a, **k: recorded.append(a)), \
                mock.patch.object(sd, "mark_delivered"):
            self._run()
        self.ctx.bot.send_photo.assert_called_once()
        self.assertEqual(len(recorded), 1)
        match_id, chat_id, cards = recorded[0]
        self.assertEqual(match_id, 42)
        self.assertEqual(chat_id, self.state["chat_id"])
        self.assertEqual(cards[0]["card_type"], sd.CARD_SUMMARY)
        self.assertEqual(cards[0]["payload"]["winner_name"], "Bot XI")
        # The payload does not ride along in the saved match state.
        self.assertNotIn("_summary_payload", self.state)


if __name__ == "__main__":
    unittest.main()
