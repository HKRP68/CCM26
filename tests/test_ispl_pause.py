"""/rcl, /pause, /continue and /impact in an ISPL match.

An ISPL match is an ordinary over-by-over one with extra questions in the middle
of an over (50-50, tape ball, batting powerplay). Each command runs for real at
each of them, over the fake Telegram and throwaway database of
``test_mtest_play``.
"""

import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_mtest_pause as tests  # noqa: E402

setUpModule, tearDownModule = tests.setUpModule, tests.tearDownModule
shared = tests.shared
TG, CHAT, OTHER_CHAT = tests.TG, tests.CHAT, tests.OTHER_CHAT

#: What the match waits on, the over it happens in, and the button prefix that proves it.
STEPS = {
    "PICK_CIPL_BOWLER": (1, "cipl_bowler_"),
    "PICK_TAPE_OVER": (1, "cipl_tape_"),
    "PICK_BOWL_APPROACH": (1, "cipl_bowlapp_"),
    "PICK_BATTING_PP": (3, "cipl_bpp_"),
    "PICK_BAT_APPROACH": (1, "cipl_batapp_"),
    "PICK_F50_OVER": (6, "cipl_f50ov_"),
    "PICK_F50_BOWLER": (6, "cipl_f50bw_"),
}
BATTING = {"PICK_BATTING_PP", "PICK_BAT_APPROACH", "PICK_F50_OVER", "PICK_F50_BOWLER"}


class ISPL(tests.Paused):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from handlers import cipl_play
        self.cp = cipl_play
        p = patch.object(cipl_play, "BOT_THINK_DELAY", 0)
        p.start()
        self.addCleanup(p.stop)

    async def begin(self, over=1, seed=None):
        from database import get_session
        from models import Match, User
        from services import cipl_match
        session = get_session()
        self.users = [session.query(User).filter_by(telegram_id=tg).one().id for tg in TG]
        match = Match(user1_id=self.users[0], user2_id=self.users[1], status="active",
                      match_type="letsplay", overs=10, chat_id=CHAT)
        session.add(match)
        session.commit()
        self.mid = match.id
        session.close()
        xi, other = shared.make_xi(100), shared.make_xi(200)
        bench = [dict(p, name=f"Sub{p['roster_id']}") for p in
                 (shared.make_xi(300)[2:4] + shared.make_xi(300)[8:10])]
        state = cipl_match.build_cipl_state(
            match_id=self.mid, overs=10, bat_user_id=self.users[0], bowl_user_id=self.users[1],
            bat_user_tg=TG[0], bowl_user_tg=TG[1], bat_xi=xi, bowl_xi=other,
            bat_team_name="Alpha", bowl_team_name="Beta", chat_id=CHAT, pitch_type="Hard", rng_seed=seed,
            ispl=True, bat_bench=bench, bowl_bench=[dict(p, roster_id=p["roster_id"] + 100)
                                                    for p in bench])
        state["user_names"] = {str(TG[0]): "ana", str(TG[1]): "bo"}
        state["current_over"] = over
        await self.cp._ss(self.ctx, self.mid, state, next_action="PICK_CIPL_BOWLER", initial=True)
        await self.cp._prompt_bowler(self.ctx, self.mid, state)

    async def waiting(self):
        return await self.cp._get_next_action(self.ctx, self.mid)

    async def answer(self, action, value):
        from services.cipl_picks import PICK_ACTION
        kind = next(k for k, v in PICK_ACTION.items() if v == action)
        side = "bat_user_tg" if action in BATTING else "bowl_user_tg"
        ok, why = await self.cp.submit_pick(
            self.ctx, self.mid, self.state[side], kind, value)
        self.assertTrue(ok, why)

    async def reach(self, action):
        """Play up to the moment the match asks ``action``."""
        await self.begin(STEPS[action][0])
        for _ in range(8):
            now = await self.waiting()
            if now == action:
                return
            await self.answer(now, self.a_choice(now))
        self.fail(f"never asked {action}, stopped at {now}")

    def a_choice(self, action):
        data = self.buttons_for(STEPS[action][1])[0]
        return int(data.rpartition("_")[2])

    def buttons_for(self, prefix):
        markup = next(m.markup for m in reversed(self.ctx.sent) if m.markup)
        return [b.callback_data for row in markup.inline_keyboard for b in row
                if (b.callback_data or "").startswith(prefix)]


    def asked_last(self, action):
        self.assertTrue(self.buttons_for(STEPS[action][1]), f"{action} was not asked again")


class Commands(ISPL):
    async def test_rcl_asks_the_same_question_again(self):
        for action in STEPS:
            with self.subTest(action=action):
                await self.asyncSetUp()
                await self.reach(action)
                self.ctx.sent.clear()
                self.assertTrue(await self.cp.cipl_resume(self.ctx, self.mid))
                self.asked_last(action)
                self.assertEqual(await self.waiting(), action)

    async def test_the_rcl_command_finds_the_match(self):
        from handlers import match
        for handler in (self.cp.rcl_handler, match.resume_handler):
            with self.subTest(handler=handler.__name__):
                await self.asyncSetUp()
                await self.reach("PICK_TAPE_OVER")
                self.ctx.sent.clear()
                await self.run_command(handler)
                for task in [t for k, t in self.ctx.bot_data.items()
                             if str(k).startswith("manual_rcl_task")]:
                    await task
                self.asked_last("PICK_TAPE_OVER")

    async def test_pause_and_continue_return_to_the_same_question(self):
        for action in STEPS:
            with self.subTest(action=action):
                await self.asyncSetUp()
                await self.reach(action)
                street = {k: self.state.get(k) for k in
                          ("fifty50", "tape_overs", "tape_declined", "batting_pp",
                           "batting_pp_declined", "current_over", "total_runs")}
                said = await self.run_command(self.pause.pause_handler)
                self.assertIn("Match paused", said[0])
                self.assertIsNone(self.state)
                self.assertEqual(self.row().status, "paused")
                self.ctx.sent.clear()
                await self.carry_on(OTHER_CHAT)
                self.assertEqual(self.row().status, "active")
                self.assertEqual({m.chat_id for m in self.ctx.sent}, {OTHER_CHAT})
                self.assertIn("Match resumed", " ".join(m.text for m in self.ctx.sent))
                self.asked_last(action)
                self.assertEqual(await self.waiting(), action)
                self.assertTrue(self.state["ispl"])
                self.assertEqual({k: self.state.get(k) for k in street}, street)

    async def test_a_continued_match_plays_on(self):
        await self.reach("PICK_BAT_APPROACH")
        await self.run_command(self.pause.pause_handler)
        await self.carry_on()
        await self.answer("PICK_BAT_APPROACH", 0)
        self.assertGreater((self.state["current_over"] - 1) * 6 + self.state["current_ball"], 0)


class Impact(ISPL):
    async def test_both_captains_can_open_the_picker_at_every_question(self):
        for action in STEPS:
            for tg in TG:
                with self.subTest(action=action, tg=tg):
                    await self.asyncSetUp()
                    await self.reach(action)
                    self.ctx.sent.clear()
                    said = await self.run_command(self.cp.impact_handler, tg)
                    self.assertEqual(said, [])
                    self.assertTrue(self.buttons_for("cipl_imp"))
                    self.assertEqual(await self.waiting(), action)

    async def test_a_substitute_joins_and_survives_a_pause(self):
        await self.reach("PICK_TAPE_OVER")
        out = next(p for p in self.state["bowl_xi"]
                   if p["roster_id"] != self.state["current_bowler"]["roster_id"]
                   and p["category"] == "Bowler")
        sub = next(p for p in self.state["bowl_bench"] if p["category"] == "Bowler")
        self.state["play_mode"] = "app"         # submit_impact is the Mini App's way in
        ok, said = await self.cp.submit_impact(
            self.ctx, self.mid, TG[1], sub["roster_id"], out["roster_id"])
        self.assertTrue(ok, said)
        self.state["play_mode"] = "chat"
        await self.run_command(self.pause.pause_handler)
        await self.carry_on()
        names = [p["name"] for p in self.state["bowl_xi"] if p.get("active", True)]
        self.assertIn(sub["name"], names)
        said = await self.run_command(self.cp.impact_handler, TG[1])
        self.assertIn("already used", said[0])
        self.asked_last("PICK_TAPE_OVER")
