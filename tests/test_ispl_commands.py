"""/ispl and /isplbot must open the Lets Play flows with the street rules on.

Neither command owns a match flow: both hand straight over to the shared ones
with ``street=True``, which is the single switch that turns a Lets Play draft
into an ISPL draft and, at launch, an ISPL match state. These tests pin that
chain end to end — command → handler → draft → state — because a break
anywhere in it is silent: the match would simply play as an ordinary ten-over
Lets Play, with none of the special overs and nothing to say so.
"""

import asyncio
import unittest
from unittest.mock import MagicMock

import handlers.cipl_play as cp
import handlers.ispl as ispl_cmd
from handlers import letsplay as lp
from services import cipl_match, ispl_rules
from services.match_formats import FORMATS


class CommandWiringTests(unittest.TestCase):
    """Both commands delegate, with the street switch set."""

    def setUp(self):
        self.update, self.ctx = MagicMock(), MagicMock()
        self.calls = []

    def _spy(self, module, name):
        real = getattr(module, name)

        async def spy(update, context, **kw):
            self.calls.append((name, kw))

        setattr(module, name, spy)
        self.addCleanup(setattr, module, name, real)

    def test_ispl_opens_the_letsplay_invitation_as_street_cricket(self):
        self._spy(lp, "letsplay_handler")
        asyncio.run(ispl_cmd.ispl_handler(self.update, self.ctx))
        self.assertEqual(self.calls, [("letsplay_handler", {"street": True})])

    def test_isplbot_opens_the_practice_flow_as_street_cricket(self):
        from handlers import lpbot
        self._spy(lpbot, "lpbot_handler")
        asyncio.run(ispl_cmd.isplbot_handler(self.update, self.ctx))
        self.assertEqual(self.calls, [("lpbot_handler", {"street": True})])

    def test_the_difficulty_button_restarts_isplbot_not_lpbot(self):
        """The bot-level buttons must come back to the command that opened them."""
        from unittest.mock import AsyncMock

        from handlers import botlevel, lpbot
        self.assertIn("ISPL", botlevel.length_banner("ispl", ""))
        self.assertEqual(botlevel.length_banner("lp", ""), "")

        self._spy(ispl_cmd, "isplbot_handler")
        self._spy(lpbot, "lpbot_handler")
        update = MagicMock()
        update.callback_query = AsyncMock()
        update.callback_query.data = "botdiff_normal_ispl__5"
        update.effective_user.id = 5
        ctx = MagicMock()
        ctx.bot_data, ctx.user_data = {}, {}
        asyncio.run(botlevel.difficulty_callback(update, ctx))

        self.assertEqual([name for name, _ in self.calls], ["isplbot_handler"])


class StreetDraftTests(unittest.TestCase):
    """A street draft is recognised, labelled and ten overs long."""

    def _draft(self):
        return {"ball_format": ispl_rules.FORMAT_KEY,
                "overs": FORMATS[ispl_rules.FORMAT_KEY]["overs"]}

    def test_a_street_draft_is_recognised_and_an_ordinary_one_is_not(self):
        self.assertTrue(lp.is_ispl_draft(self._draft()))
        for other in ({"ball_format": "T20", "overs": 20},
                      {"ball_format": "ODI", "overs": 50}, {}, None):
            self.assertFalse(lp.is_ispl_draft(other))

    def test_the_cards_name_the_format_rather_than_just_the_length(self):
        label = lp.draft_format_label(self._draft())
        self.assertIn("ISPL", label)
        self.assertIn("10", label)
        # An ordinary Lets Play draft is untouched.
        self.assertEqual(lp.draft_format_label({"ball_format": "T20", "overs": 20}),
                         "20 Overs")

    def test_a_street_draft_is_the_rulebook_length(self):
        self.assertEqual(lp.draft_overs(self._draft()), 10)


class StreetStateTests(unittest.TestCase):
    """The flag the draft carries must reach the match state."""

    def _state(self, **kw):
        from tests.test_bot_match_flow import _make_xi
        return cipl_match.build_cipl_state(
            match_id=1, overs=10, bat_user_id=1, bowl_user_id=2,
            bat_user_tg=1, bowl_user_tg=2,
            bat_xi=_make_xi(80, 0), bowl_xi=_make_xi(78, 5000),
            bat_team_name="A", bowl_team_name="B", chat_id=1,
            pitch_type="Hard", **kw)

    def test_the_launched_state_is_an_ispl_state_with_six_ball_overs(self):
        state = self._state(ispl=True)
        self.assertTrue(ispl_rules.is_ispl(state))
        self.assertEqual(state["overs"], 10)
        # Street cricket is still bowled in ordinary six-ball overs: the
        # special overs are rules on top, not a different unit.
        self.assertEqual(cipl_match.balls_per_unit(state), 6)
        self.assertEqual(cipl_match.total_balls(state), 60)
        self.assertEqual(cipl_match.max_bowler_overs(state), 2)
        # And it starts with the street slate empty.
        self.assertEqual(state["tape_overs"], [])
        self.assertIsNone(state["fifty50"])
        self.assertIsNone(state["batting_pp"])

    def test_an_ordinary_ten_over_match_is_not_street_cricket(self):
        state = self._state()
        self.assertFalse(ispl_rules.is_ispl(state))
        self.assertNotIn("tape_overs", state)

    def test_the_board_names_the_format(self):
        self.assertIn("ISPL", cipl_match.format_label(self._state(ispl=True)))

    def test_the_rematch_button_reopens_isplbot(self):
        state = self._state(ispl=True)
        state["is_letsplay"] = True
        self.assertEqual(cp._rematch_row(state)[0][0].callback_data,
                         "botmatch_again_ispl")
        # The ordinary Lets Play button is unchanged.
        self.assertEqual(
            cp._rematch_row({"is_letsplay": True})[0][0].callback_data,
            "botmatch_again_lp")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
