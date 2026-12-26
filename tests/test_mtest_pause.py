"""Pause, save and continue a Test, and what /impact says in one.

Real commands and ``mtx_`` buttons over the fake Telegram and throwaway database
of ``test_mtest_play``.
"""

import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_mtest_play as shared  # noqa: E402

TG, CHAT, OTHER_CHAT = shared.TG, shared.CHAT, -100888
_plain = shared.MODULES


def setUpModule():
    shared.MODULES = _plain + (
        "handlers.cipl_pause", "handlers.match_control", "handlers.event_studio",
        "services.saved_match_service", "services.match_control_service",
        "services.hitfest_lock", "services.match_handover")
    shared.setUpModule()


def tearDownModule():
    shared.tearDownModule()
    shared.MODULES = _plain


class Paused(shared.Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from handlers import cipl_pause, event_studio
        from services import saved_match_service
        self.pause, self.svc = cipl_pause, saved_match_service
        p = patch.object(event_studio, "handle_match_command", AsyncMock(return_value=False))
        p.start()
        self.addCleanup(p.stop)
        from database import get_session
        from models import Match, MatchControlAction, MatchState, SavedMatch
        session = get_session()
        # Earlier tests must not hold the chat, use up the daily allowance or crowd /saved.
        session.query(Match).update({"status": "completed"})
        session.query(MatchState).delete()
        session.query(MatchControlAction).delete()
        session.query(SavedMatch).delete()
        session.commit()
        session.close()

    async def run_command(self, handler, tg=TG[0], chat=CHAT, args=()):
        update = self.update(tg, chat)
        update.effective_chat.type = "supergroup"
        update.effective_user.first_name = "Someone"
        self.ctx.args = list(args)
        await handler(update, self.ctx)
        return [c.args[0] for c in update.effective_message.reply_text.await_args_list]

    async def press(self, data, tg, chat=CHAT):
        query = SimpleNamespace(
            data=data, from_user=SimpleNamespace(id=tg, first_name="Someone"),
            message=MagicMock(chat_id=chat, chat=SimpleNamespace(id=chat, type="supergroup")),
            answer=AsyncMock(), edit_message_reply_markup=AsyncMock(),
            edit_message_text=AsyncMock())
        await self.pause.saved_callback(SimpleNamespace(callback_query=query), self.ctx)
        return query

    def saved(self):
        return self.svc.get_saved(self.mid)

    async def carry_on(self, chat=CHAT):
        await self.run_command(self.pause.continue_handler, TG[1], chat)
        await self.press(f"svm_ok_{self.mid}", TG[0], chat)


class Pausing(Paused):
    async def test_the_match_leaves_the_chat_and_stops_the_clock(self):
        await self.begin()
        await self.play_until(lambda s: s["view"]["current_over"] == 3)
        # A second player must not be able to play on a prompt left behind.
        prompt = self.state["view"]["action_msg_id"]
        said = await self.run_command(self.pause.pause_handler)
        self.assertIn("Match paused", said[0])
        self.assertIn(f"/continue {self.mid}", said[0])
        self.assertIsNone(self.state)
        self.assertEqual(self.row().status, "paused")
        self.assertEqual(self.ctx.job_queue.jobs, [])
        self.assertIn(prompt, [c.args[1] for c in self.ctx.bot.delete_message.await_args_list])
        self.assertIsNone(await self.play.match_in_chat(CHAT))
        self.assertIn("Alpha", self.saved()["title"])
        self.assertIn("(2.0 ov) vs Beta", self.saved()["title"])

    async def test_only_a_captain_may_pause_and_only_in_its_own_chat(self):
        await self.begin()
        self.assertIn("Only the two captains",
                      (await self.run_command(self.pause.pause_handler, 555))[0])
        self.assertIn("where the match is running", (await self.run_command(
            self.pause.pause_handler, chat=OTHER_CHAT, args=[str(self.mid)]))[0])
        self.assertIsNotNone(self.state)
        self.assertEqual(self.row().status, "active")

    async def test_it_costs_the_same_as_pausing_any_other_match(self):
        from database import get_session
        from models import MatchControlAction
        await self.begin()
        await self.run_command(self.pause.pause_handler, TG[1])
        session = get_session()
        self.addCleanup(session.close)
        action = session.query(MatchControlAction).one()
        self.assertEqual((action.telegram_id, action.outcome, action.rating_delta),
                         (TG[1], "success", -5))

    async def test_a_grand_final_is_played_to_the_end(self):
        await self.begin()
        self.state["mtc_final"] = "2026-11"
        said = await self.run_command(self.pause.pause_handler)
        self.assertIn("Grand Final can't be paused", said[0])
        self.assertIsNotNone(self.state)

    async def test_a_finished_test_cannot_be_saved(self):
        await self.begin()
        self.M.forfeit(self.state, 0)
        self.assertFalse(self.svc.is_saveable(self.state))
        said = await self.run_command(self.pause.pause_handler)
        self.assertIn("No live", said[0])


class Continuing(Paused):
    async def test_it_picks_up_the_very_ball_and_plays_to_a_result(self):
        for action in ("PICK_CIPL_BOWLER", "PICK_BOWL_APPROACH", "PICK_BAT_APPROACH",
                       self.M.A_BREAK):
            with self.subTest(action=action):
                await self.asyncSetUp()
                await self.begin(seed=3)
                await self.play_until(lambda s: s["next_action"] == action
                                      and (len(s["archive"]) or s["view"]["current_over"] > 2))
                before = json.loads(json.dumps(self.svc.clean_state(self.state), default=str))
                await self.run_command(self.pause.pause_handler)
                await self.carry_on()
                self.assertEqual(self.row().status, "active")
                after = json.loads(json.dumps(self.svc.clean_state(self.state), default=str))
                for key in ("next_action", "archive", "innings_no", "days", "order"):
                    self.assertEqual(after[key], before[key])
                self.assertEqual((after["view"] or {}).get("total_runs"),
                                 (before["view"] or {}).get("total_runs"))
                await self.play_until(lambda s: False, 3)
                self.assertEqual(self.row().status, "completed")
                self.assertEqual(len(self.settled()), 1)

    async def test_the_captain_gets_a_full_clock(self):
        await self.begin()
        self.state.update(reminded=True, turn_at=self.state["turn_at"] - 590)
        await self.run_command(self.pause.pause_handler)
        await self.carry_on()
        self.assertFalse(self.state["reminded"])
        job, = self.ctx.job_queue.jobs
        self.assertGreater(job.when, self.play.REMIND_AFTER - 5)

    async def test_another_group_can_host_the_rest(self):
        await self.begin()
        await self.play_until(lambda s: s["view"]["current_over"] == 3)
        await self.run_command(self.pause.pause_handler)
        self.ctx.sent.clear()
        await self.carry_on(OTHER_CHAT)
        self.assertEqual(self.row().chat_id, OTHER_CHAT)
        await self.play_until(lambda s: s["view"] is None or s["view"]["current_over"] == 5)
        self.assertEqual({m.chat_id for m in self.ctx.sent}, {OTHER_CHAT})

    async def test_the_other_captain_has_to_be_ready(self):
        await self.begin()
        await self.run_command(self.pause.pause_handler)
        await self.run_command(self.pause.continue_handler, TG[0])
        self.assertIn("tap <b>✅ Ready</b>", self.ctx.sent[-1].text)
        await self.press(f"svm_ok_{self.mid}", TG[0])
        self.assertIsNone(self.state)
        await self.press(f"svm_ok_{self.mid}", TG[1])
        self.assertIsNotNone(self.state)

    async def test_resume_finds_the_match_paused_in_this_chat(self):
        from handlers import match
        for args in ((), ("id",)):
            with self.subTest(args=args):
                await self.begin()
                await self.run_command(self.pause.pause_handler, TG[len(args)])
                await self.run_command(match.resume_handler,
                                       args=[str(self.mid)] if args else ())
                self.assertIn(f"Continue match #{self.mid}?", self.ctx.sent[-1].text)

    async def test_resume_finds_it_behind_ten_newer_ones_elsewhere(self):
        from datetime import datetime, timedelta
        from database import get_session
        from handlers import match
        from models import SavedMatch
        await self.begin()
        await self.run_command(self.pause.pause_handler)
        session = get_session()
        for i in range(12):
            session.add(SavedMatch(match_id=900000 + i, status="saved", reason="paused",
                                   user1_tg=TG[0], user2_tg=TG[1], chat_id=CHAT - 1,
                                   state_json="{}", next_action="X",
                                   saved_at=datetime.utcnow() + timedelta(minutes=i + 1)))
        session.commit()
        session.close()
        await self.run_command(match.resume_handler)
        self.assertIn(f"Continue match #{self.mid}?", self.ctx.sent[-1].text)

    async def test_a_match_paused_here_comes_before_a_live_event_elsewhere(self):
        from handlers import event_studio, match
        await self.begin()
        await self.run_command(self.pause.pause_handler)

        async def busy(update, context, action, *, auto=False):
            return auto                 # this captain also has a Live Event fixture

        with patch.object(event_studio, "handle_match_command", side_effect=busy) as asked:
            await self.run_command(match.resume_handler)
            self.assertIn(f"Continue match #{self.mid}?", self.ctx.sent[-1].text)
            await self.press(f"svm_delok_{self.mid}", TG[1])
            await self.run_command(match.resume_handler)
            self.assertTrue(asked.await_args.kwargs["auto"], "with nothing saved it is their fixture")

    async def test_a_discarded_test_is_gone(self):
        await self.begin()
        await self.run_command(self.pause.pause_handler)
        await self.press(f"svm_delok_{self.mid}", TG[1])
        self.assertEqual(self.row().status, "abandoned")
        self.assertIn("no saved match", (await self.run_command(
            self.pause.continue_handler, args=[str(self.mid)]))[0])


class OtherCommands(Paused):
    async def test_impact_does_not_exist_in_a_test(self):
        from handlers import cipl_play
        await self.begin()
        said = await self.run_command(cipl_play.impact_handler)
        self.assertEqual(said, [cipl_play.NO_IMPACT_IN_TESTS])

    async def test_a_test_stays_in_the_chat(self):
        await self.begin()
        said = await self.run_command(self.pause.playapp_handler)
        self.assertIn("played with the chat buttons", said[0])
        self.assertNotIn("play_mode", self.state)

    async def clear(self):
        """What /clearmatches does once an admin has confirmed it."""
        from handlers import match_control
        from services import match_control_service as control
        from services.match_state_store import cleanup_state
        action = control.reserve(TG[0], CHAT, "clearmatches")
        match_control._clear(self.ctx, CHAT, [self.mid], action)
        cleanup_state(self.ctx, self.mid)
        self.assertIsNone(self.state)
        return action

    async def test_a_cleared_test_can_be_continued(self):
        await self.begin()
        await self.play_until(lambda s: s["view"]["current_over"] == 3)
        runs = self.state["view"]["total_runs"]
        await self.clear()
        await self.carry_on()
        self.assertEqual(self.state["view"]["total_runs"], runs)

    async def test_a_clear_can_be_undone(self):
        from handlers import match_control
        await self.begin()
        await self.play_until(lambda s: s["view"]["current_over"] == 3)
        runs = self.state["view"]["total_runs"]
        self.state.update(reminded=True, turn_at=self.state["turn_at"] - 590)
        action = await self.clear()
        with patch.object(self.pause, "_is_admin", return_value=True):
            said = await self.run_command(match_control.undoclear_handler, args=[str(action)])
        self.assertIn("Clear undone", said[0])
        self.assertIn("Match restored", self.ctx.sent[-2].text)
        self.assertEqual(self.state["view"]["total_runs"], runs)
        self.assertFalse(self.state["reminded"])
        self.assertTrue(self.ctx.job_queue.jobs)


class FiveDays(Paused):
    fmt = "day30"

    async def test_a_classic_test_keeps_its_plans_and_drops_an_open_offer(self):
        from services import fiveday_rules as D
        await self.begin()
        plan = next(b for b in self.buttons() if b.split("_")[1] == "plan"
                    and b.endswith("balanced"))
        self.assertIn("balanced", D.PLANS)
        await self.tap(plan)
        self.assertEqual(self.state["next_action"], "PICK_BAT_APPROACH")
        desk = dict(self.state["desk"])
        self.state["offer"] = {"by": 0, "at": "1x1"}
        self.ctx.sent.clear()
        await self.run_command(self.pause.pause_handler)
        await self.carry_on()
        self.assertEqual(self.state["next_action"], "PICK_BAT_APPROACH")
        self.assertEqual(self.state["desk"], desk)
        self.assertNotIn("offer", self.state)
        # The batting captain must not learn the field from the pause.
        words = " ".join(m.text or "" for m in self.ctx.sent)
        self.assertNotIn(D.PLANS["balanced"]["label"], words)
