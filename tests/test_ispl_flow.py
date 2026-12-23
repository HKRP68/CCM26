"""The ISPL decision chain must drive itself and stop at the human's prompt.

ISPL inserts three tactical turns into the per-over Approach chain, two of them
in the middle of it:

    over start → (50-50 strategic timeout, before over 6)
               → (challenged bowler forced on the 50-50 over)
               → bowler → TAPE BALL? → bowling plan → BATTING POWERPLAY?
               → batting plan → the over is bowled

Those insertions are the riskiest part of the feature, because the chain is a
hand-written state machine spread over several functions and shared with the
live ranked ``/cipl``. Four things must hold every time:

  1. the chain stops at whichever link the human owns, and never bowls the over
     before they have answered;
  2. the links the AI owns are answered instantly, with no keyboard and no
     inactivity timer — including on the bot's own bowler/plan path, which does
     not go through ``submit_pick``;
  3. answering a tactical turn resumes the chain exactly where it was
     interrupted — it never re-asks an earlier link or skips a later one;
  4. an unanswered tactical turn is settled on the clock by the AI's choice,
     not by a fine or a forfeit.

As in ``tests/test_bot_match_flow.py``, the real ``handlers.cipl_play``
functions run against a fake state store and a fake Telegram bot, so the wiring
under test is the shipped code.
"""

import asyncio
import random
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import handlers.cipl_play as cp
from services import cipl_match, ispl_ai, ispl_rules
from services.cipl_picks import (
    PICK_BATTING_PP, PICK_BOWL_APPROACH, PICK_BOWLER, PICK_F50_BOWLER,
    PICK_F50_OVER, PICK_TAPE_OVER)

from tests.test_bot_match_flow import _make_xi


class ISPLFlowTests(unittest.TestCase):
    """Each test installs its own fakes and restores cipl_play afterwards."""

    BOT_UID = 99
    HUMAN_UID = 7
    MID = 77

    # ── harness ──────────────────────────────────────────────────────

    def setUp(self):
        random.seed(5)
        self._saved = {name: getattr(cp, name) for name in
                       ("_gs", "_ss", "_get_next_action", "_miniapp_row",
                        "_arm_timer", "_cancel_timer", "BOT_THINK_DELAY")}
        self.store = {"state": None, "next": None}
        self.armed = []
        self.sent = []

        async def _gs(ctx, mid):
            return self.store["state"]

        async def _ss(ctx, mid, s, next_action=None, last_prompt_msg_id=None):
            self.store["state"] = s
            if next_action:
                self.store["next"] = next_action

        async def _get_next_action(ctx, mid):
            return self.store["next"]

        cp._gs, cp._ss, cp._get_next_action = _gs, _ss, _get_next_action
        cp._miniapp_row = lambda s: None
        cp._arm_timer = lambda ctx, mid, expected: self.armed.append(expected)
        cp._cancel_timer = lambda ctx, mid: None
        cp.BOT_THINK_DELAY = 0

        msg = MagicMock()
        msg.message_id = 1

        async def _send(chat_id, text=None, **kw):
            self.sent.append(text or "")
            return msg

        async def _edit(*a, **kw):
            self.sent.append(kw.get("text") or (a[2] if len(a) > 2 else ""))
            return msg

        self.ctx = MagicMock()
        self.ctx.bot.send_message = AsyncMock(side_effect=_send)
        self.ctx.bot.edit_message_text = AsyncMock(side_effect=_edit)
        self.ctx.bot.delete_message = AsyncMock()
        self.ctx.job_queue = None
        self.ctx.bot_data = {}

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(cp, name, value)

    def _state(self, *, bot_bowls=None, over=1):
        """A live ISPL state, optionally with the bot on one side."""
        xi_a, xi_b = _make_xi(80, 0), _make_xi(78, 5000)
        if bot_bowls is None:
            bat_uid, bowl_uid = self.HUMAN_UID, self.HUMAN_UID + 1
            bat_tg, bowl_tg = self.HUMAN_UID, self.HUMAN_UID + 1
        elif bot_bowls:
            bat_uid, bowl_uid = self.HUMAN_UID, self.BOT_UID
            bat_tg, bowl_tg = self.HUMAN_UID, -1
        else:
            bat_uid, bowl_uid = self.BOT_UID, self.HUMAN_UID
            bat_tg, bowl_tg = -1, self.HUMAN_UID
        state = cipl_match.build_cipl_state(
            match_id=self.MID, overs=10, bat_user_id=bat_uid,
            bowl_user_id=bowl_uid, bat_user_tg=bat_tg, bowl_user_tg=bowl_tg,
            bat_xi=xi_b if bot_bowls is False else xi_a,
            bowl_xi=xi_a if bot_bowls is False else xi_b,
            bat_team_name="Bat side", bowl_team_name="Bowl side",
            chat_id=1, pitch_type="Hard", ispl=True)
        if bot_bowls is not None:
            cp.mark_bot_match(state, self.BOT_UID)
        state["user_names"] = {str(self.HUMAN_UID): "You",
                               str(self.HUMAN_UID + 1): "Them", "-1": "🤖 Bot"}
        state["current_over"] = over
        self.store["state"] = state
        return state

    def _pick(self, kind, value, actor_tg=None):
        """One pick through the real ``submit_pick`` entry point."""
        if actor_tg is None:
            actor_tg = (self.HUMAN_UID
                        if kind in (PICK_F50_OVER, PICK_F50_BOWLER,
                                    PICK_BATTING_PP)
                        else self.HUMAN_UID + 1)
        ok, err = asyncio.run(cp.submit_pick(
            self.ctx, self.MID, actor_tg, kind, value))
        self.assertTrue(ok, err)
        return self.store["state"]

    # ── the 50-50 strategic timeout ──────────────────────────────────

    def test_over_six_stops_at_the_fifty50_timeout_before_anything_else(self):
        state = self._state(over=6)
        asyncio.run(cp._prompt_bowler(self.ctx, self.MID, state))
        result = self.store["state"]

        self.assertEqual(self.store["next"], cp.A_PICK_F50_OVER)
        self.assertEqual(self.armed, [cp.A_PICK_F50_OVER])
        # Not a step further: no bowler, no over.
        self.assertIsNone(result.get("current_bowler"))
        self.assertEqual(result["current_over"], 6)
        self.assertEqual(result["current_ball"], 0)

    def test_the_timeout_is_offered_once_and_only_in_over_six(self):
        for over in (5, 7):
            with self.subTest(over=over):
                state = self._state(over=over)
                self.assertFalse(ispl_rules.fifty50_due(state))
        state = self._state(over=6)
        self.assertTrue(ispl_rules.fifty50_due(state))
        asyncio.run(cp._prompt_bowler(self.ctx, self.MID, state))
        self._pick(PICK_F50_OVER, 7)
        self.assertFalse(ispl_rules.fifty50_due(self.store["state"]))

    def test_choosing_the_over_then_asks_for_the_bowler_then_resumes(self):
        self._state(over=6)
        asyncio.run(cp._prompt_bowler(self.ctx, self.MID, self.store["state"]))

        state = self._pick(PICK_F50_OVER, 7)
        self.assertEqual(self.store["next"], cp.A_PICK_F50_BOWLER)
        self.assertEqual(state["fifty50"]["over"], 7)
        self.assertEqual(state["fifty50"]["target"],
                         ispl_rules.FIFTY50_MIN_TARGET)
        self.assertIsNone(state["fifty50"].get("bowler_rid"))
        self.assertIsNone(state.get("current_bowler"))

        rid = ispl_rules.fifty50_eligible_bowlers(state)[0]["roster_id"]
        state = self._pick(PICK_F50_BOWLER, rid)
        self.assertEqual(state["fifty50"]["bowler_rid"], rid)
        # Over 6 is an ordinary over, so the chain resumes at the bowler pick.
        self.assertEqual(self.store["next"], cp.A_PICK_CIPL_BOWLER)
        self.assertEqual(state["current_over"], 6)
        self.assertEqual(state["current_ball"], 0)

    def test_declining_forces_over_eight_and_asks_no_bowler(self):
        self._state(over=6)
        asyncio.run(cp._prompt_bowler(self.ctx, self.MID, self.store["state"]))

        state = self._pick(PICK_F50_OVER, 0)
        f50 = state["fifty50"]
        self.assertTrue(f50["forced"])
        self.assertEqual(f50["over"], ispl_rules.FIFTY50_FORCED_OVER)
        self.assertIsNone(f50.get("bowler_rid"))
        # Straight on to the over — the bowling captain picks as usual.
        self.assertEqual(self.store["next"], cp.A_PICK_CIPL_BOWLER)

    def test_the_challenged_bowler_is_forced_onto_the_fifty50_over(self):
        state = self._state(over=6)
        rid = ispl_rules.fifty50_eligible_bowlers(state)[0]["roster_id"]
        state["fifty50"] = {"over": 7, "target": 16, "bowler_rid": rid,
                            "forced": False, "resolved": False}
        state["current_over"] = 7
        self.store["state"] = state

        asyncio.run(cp._prompt_bowler(self.ctx, self.MID, state))
        result = self.store["state"]

        # No bowler prompt: the challenged bowler is put on and the chain moves
        # to the bowling plan.
        self.assertIsNotNone(result.get("current_bowler"))
        self.assertEqual(result["current_bowler"]["roster_id"], rid)
        self.assertEqual(self.store["next"], cp.A_PICK_BOWL_APPROACH)
        self.assertTrue(any("50-50 OVER" in t for t in self.sent))

    def test_the_fifty50_over_is_never_a_tape_over(self):
        state = self._state(over=7)
        rid = ispl_rules.fifty50_eligible_bowlers(state)[0]["roster_id"]
        state["fifty50"] = {"over": 7, "target": 16, "bowler_rid": rid,
                            "forced": False, "resolved": False}
        self.store["state"] = state

        asyncio.run(cp._prompt_bowler(self.ctx, self.MID, state))
        # Bowling plan, not the tape question.
        self.assertEqual(self.store["next"], cp.A_PICK_BOWL_APPROACH)
        self.assertIsNone(ispl_rules.tape_due(self.store["state"]))

    # ── tape ball and batting powerplay, in the middle of the chain ──

    def test_the_tape_question_sits_between_the_bowler_and_the_plan(self):
        state = self._state(over=1)
        asyncio.run(cp._prompt_bowler(self.ctx, self.MID, state))
        self.assertEqual(self.store["next"], cp.A_PICK_CIPL_BOWLER)

        rid = cipl_match.eligible_bowlers(self.store["state"])[0]["roster_id"]
        state = self._pick(PICK_BOWLER, rid)
        self.assertEqual(self.store["next"], cp.A_PICK_TAPE_OVER)
        self.assertEqual(state["current_bowler"]["roster_id"], rid)
        self.assertIsNone(state.get("bowling_approach"))

        state = self._pick(PICK_TAPE_OVER, 1)
        self.assertEqual(state["tape_overs"], [1])
        self.assertEqual(self.store["next"], cp.A_PICK_BOWL_APPROACH)
        self.assertEqual(state["current_ball"], 0)

    def test_declining_the_tape_ball_is_remembered_for_that_over(self):
        state = self._state(over=1)
        asyncio.run(cp._prompt_bowler(self.ctx, self.MID, state))
        rid = cipl_match.eligible_bowlers(self.store["state"])[0]["roster_id"]
        self._pick(PICK_BOWLER, rid)
        state = self._pick(PICK_TAPE_OVER, 0)

        self.assertEqual(state.get("tape_overs"), [])
        self.assertIn(1, state.get("tape_declined") or [])
        self.assertIsNone(ispl_rules.tape_due(state))
        self.assertEqual(self.store["next"], cp.A_PICK_BOWL_APPROACH)

    def test_the_powerplay_question_sits_between_the_two_plans(self):
        state = self._state(over=4)
        state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
        state["tape_overs"] = [1, 2]            # quota spent: no tape question
        self.store["state"] = state
        self.store["next"] = cp.A_PICK_BOWL_APPROACH

        state = self._pick(PICK_BOWL_APPROACH, 0)
        self.assertEqual(self.store["next"], cp.A_PICK_BATTING_PP)
        self.assertIsNotNone(state.get("bowling_approach"))
        self.assertIsNone(state.get("batting_approach"))

        state = self._pick(PICK_BATTING_PP, 1)
        self.assertEqual(state["batting_pp"], 4)
        self.assertEqual(cipl_match.approach_phase(state), "powerplay")
        self.assertEqual(self.store["next"], cp.A_PICK_BAT_APPROACH)
        self.assertEqual(state["current_ball"], 0)

    def test_the_forced_links_cannot_be_declined(self):
        # Over 9 with the powerplay untaken: it is compulsory.
        state = self._state(over=9)
        state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
        state["tape_overs"] = [1, 2]
        self.store["state"] = state
        self.assertEqual(ispl_rules.batting_pp_due(state), "forced")
        ok, err = asyncio.run(cp.submit_pick(
            self.ctx, self.MID, self.HUMAN_UID, PICK_BATTING_PP, 0))
        self.assertFalse(ok)
        self.assertIsNone(self.store["state"].get("batting_pp"))

        # Over 10 with no tape over bowled: it has to be this one.
        state = self._state(over=10)
        state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
        state["batting_pp"] = 9
        self.store["state"] = state
        self.assertEqual(ispl_rules.tape_due(state), "forced")
        ok, err = asyncio.run(cp.submit_pick(
            self.ctx, self.MID, self.HUMAN_UID + 1, PICK_TAPE_OVER, 0))
        self.assertFalse(ok)
        self.assertEqual(self.store["state"].get("tape_overs"), [])

    def test_the_wrong_captain_cannot_answer_a_tactical_turn(self):
        state = self._state(over=1)
        state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
        self.store["state"] = state
        self.store["next"] = cp.A_PICK_TAPE_OVER
        # The tape ball belongs to the bowling captain, not the batting one.
        ok, err = asyncio.run(cp.submit_pick(
            self.ctx, self.MID, self.HUMAN_UID, PICK_TAPE_OVER, 1))
        self.assertFalse(ok)
        self.assertEqual(self.store["state"].get("tape_overs"), [])

    # ── the AI's side answers itself, with no keyboard and no clock ──

    def test_the_bot_answers_its_own_tactical_turns_instantly(self):
        # Bot bowling: it owns the tape ball, the human owns the powerplay.
        state = self._state(bot_bowls=True, over=4)
        asyncio.run(cp._prompt_bowler(self.ctx, self.MID, state, first=True))
        result = self.store["state"]

        self.assertIsNotNone(result.get("current_bowler"))
        self.assertIsNotNone(result.get("bowling_approach"))
        # The tape decision was taken by the AI, never put on the clock.
        self.assertNotIn(cp.A_PICK_TAPE_OVER, self.armed)
        # ...and it was settled one way or the other, so it is not re-asked.
        self.assertIsNone(ispl_rules.tape_due(result))
        # The chain stopped at the human's batting powerplay.
        self.assertEqual(self.store["next"], cp.A_PICK_BATTING_PP)
        self.assertEqual(self.armed, [cp.A_PICK_BATTING_PP])
        self.assertEqual(result["current_ball"], 0)

    def test_the_bot_bowling_still_bowls_its_mandatory_tape_over(self):
        """The bot's bowler path skips ``submit_pick`` — the quota must hold."""
        state = self._state(bot_bowls=True, over=10)
        state["batting_pp"] = 9
        self.store["state"] = state
        asyncio.run(cp._prompt_bowler(self.ctx, self.MID, state))
        result = self.store["state"]

        self.assertEqual(result["tape_overs"], [10])
        self.assertEqual(self.armed, [cp.A_PICK_BAT_APPROACH])

    def test_the_bot_batting_answers_the_powerplay_and_hands_back(self):
        state = self._state(bot_bowls=False, over=9)
        state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
        state["tape_overs"] = [1, 2]
        self.store["state"] = state
        self.store["next"] = cp.A_PICK_BOWL_APPROACH

        state = self._pick(PICK_BOWL_APPROACH, 0, actor_tg=self.HUMAN_UID)
        # Over 9 forces the powerplay; the AI takes it and the over is bowled.
        self.assertEqual(state.get("batting_pp"), 9)
        self.assertNotIn(cp.A_PICK_BATTING_PP, self.armed)

    # ── the clock settles an unanswered turn, it does not punish ─────

    def test_an_unanswered_tactical_turn_is_settled_by_the_ai(self):
        state = self._state(over=6)
        asyncio.run(cp._prompt_bowler(self.ctx, self.MID, state))
        self.assertEqual(self.store["next"], cp.A_PICK_F50_OVER)

        expected = ispl_ai.choose_fifty50_over(self.store["state"])
        asyncio.run(cp._ispl_auto(self.ctx, self.MID, self.store["state"],
                                  PICK_F50_OVER))
        result = self.store["state"]

        self.assertIsNotNone(result.get("fifty50"))
        if expected:
            self.assertEqual(result["fifty50"]["over"], expected)
        else:
            self.assertTrue(result["fifty50"]["forced"])
        # The match carried on rather than ending or being penalised.
        self.assertNotEqual(self.store["next"], cp.A_PICK_F50_OVER)
        self.assertFalse(result.get("forfeited"))

    # ── resuming (/rcl, /continue, automatic recovery) ──

    def _resume(self):
        """One /rcl through the real ``cipl_resume``; returns the new buttons."""
        self.ctx.bot.send_message.reset_mock()
        self.ctx.bot.delete_message.reset_mock()
        with patch.object(cp, "_match_row_status", lambda mid: "active"), \
                patch.object(cp, "_flush_dirty_locked", AsyncMock()), \
                patch.object(cp, "_refresh_tournament_impact_benches",
                             AsyncMock(return_value=True)):
            self.assertTrue(asyncio.run(cp.cipl_resume(self.ctx, self.MID)))
        call = self.ctx.bot.send_message.await_args
        markup = call.kwargs.get("reply_markup") if call else None
        return [b.callback_data for row in (markup.inline_keyboard if markup else [])
                for b in row]

    def test_resume_re_asks_the_tape_question_and_keeps_the_bowler(self):
        state = self._state(over=1)
        asyncio.run(cp._prompt_bowler(self.ctx, self.MID, state))
        rid = cipl_match.eligible_bowlers(self.store["state"])[0]["roster_id"]
        self._pick(PICK_BOWLER, rid)

        # A new card with both choices, not an unchanged edit of the old one.
        self.assertEqual(self._resume(), [f"cipl_tape_{self.MID}_1",
                                          f"cipl_tape_{self.MID}_0"])
        self.ctx.bot.delete_message.assert_awaited()
        self.assertEqual(self.store["next"], cp.A_PICK_TAPE_OVER)
        self.assertEqual(self.store["state"]["current_bowler"]["roster_id"], rid)

        state = self._pick(PICK_TAPE_OVER, 1)
        self.assertEqual(state["tape_overs"], [1])
        self.assertEqual(self.store["next"], cp.A_PICK_BOWL_APPROACH)

    def test_resume_re_asks_both_steps_of_the_fifty50(self):
        state = self._state(over=6)
        asyncio.run(cp._prompt_bowler(self.ctx, self.MID, state))
        self.assertIn(f"cipl_f50ov_{self.MID}_7", self._resume())
        self.assertEqual(self.store["next"], cp.A_PICK_F50_OVER)

        self._pick(PICK_F50_OVER, 7)
        buttons = self._resume()
        self.assertTrue(buttons)
        self.assertTrue(all(b.startswith("cipl_f50bw_") for b in buttons))
        self.assertEqual(self.store["next"], cp.A_PICK_F50_BOWLER)
        self.assertEqual(self.store["state"]["fifty50"]["over"], 7)

    def test_resume_re_asks_the_batting_powerplay_and_keeps_the_plan(self):
        state = self._state(over=4)
        state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
        state["tape_overs"] = [1, 2]
        self.store["next"] = cp.A_PICK_BOWL_APPROACH
        plan = self._pick(PICK_BOWL_APPROACH, 0)["bowling_approach"]

        self.assertEqual(self._resume(), [f"cipl_bpp_{self.MID}_1",
                                          f"cipl_bpp_{self.MID}_0"])
        self.assertEqual(self.store["next"], cp.A_PICK_BATTING_PP)
        self.assertEqual(self.store["state"]["bowling_approach"], plan)

    def test_resume_does_not_ask_again_for_a_saved_answer(self):
        # Interrupted after the answer was saved but before the next prompt.
        state = self._state(over=1)
        state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
        state["tape_overs"] = [1]
        self.store["next"] = cp.A_PICK_TAPE_OVER
        self._resume()
        self.assertEqual(self.store["next"], cp.A_PICK_BOWL_APPROACH)
        self.assertIsNotNone(self.store["state"]["current_bowler"])

        state = self._state(over=4)
        state.update(current_bowler=cipl_match.eligible_bowlers(state)[0],
                     tape_overs=[1, 2], bowling_approach="attack", batting_pp=4)
        self.store["next"] = cp.A_PICK_BATTING_PP
        self._resume()
        self.assertEqual(self.store["next"], cp.A_PICK_BAT_APPROACH)

    def test_a_mini_app_match_can_answer_from_the_chat(self):
        # The Mini App has no screen for these turns, so they are asked in chat.
        state = self._state(over=1)
        state["play_mode"] = "app"
        state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
        self.store["next"] = cp.A_PICK_TAPE_OVER
        self.assertEqual(self._pick(PICK_TAPE_OVER, 1)["tape_overs"], [1])

    def test_between_overs_controls_stay_open_during_the_ispl_turns(self):
        from services import impact_player, live_batting
        state = self._state(over=6)
        for action in cp._ISPL_ACTIONS:
            with self.subTest(action=action):
                self.assertTrue(impact_player.cipl_is_legal_break(state, action))
                self.assertIsNone(live_batting.blocked_reason(state, action))

    def test_the_timeout_default_is_a_legal_pick_for_every_turn(self):
        """What the clock applies must be something ``validate`` would accept."""
        from services.cipl_picks import PICK_ACTION
        from services.cipl_picks import validate as validate_pick

        state = self._state(over=6)
        for kind, chooser in (
                (PICK_F50_OVER, ispl_ai.choose_fifty50_over),
                (PICK_TAPE_OVER, ispl_ai.choose_tape_over),
                (PICK_BATTING_PP, ispl_ai.choose_batting_pp)):
            with self.subTest(kind=kind):
                probe = dict(state)
                probe["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
                value = chooser(probe)
                # Raises if the clock would apply something illegal.
                validate_pick(probe, PICK_ACTION[kind], kind, value)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
