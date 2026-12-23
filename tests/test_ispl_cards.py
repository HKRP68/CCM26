"""What the special overs did has to reach the captains' screens.

The rules are only half the feature: a 50-50 that swings the score, a tape-ball
over and a nine into the crowd all have to be *visible*, or the format plays
like an ordinary ten-over match with inexplicable numbers. These tests pin the
over card, the batting line, the Mini App payload and the saved text scorecard
— and, in each case, that a non-ISPL match is rendered exactly as before.
"""

import unittest
import unittest.mock

import handlers.cipl_play as cp
from services import cipl_match, ispl_rules
from services.match_webapp_service import _build_text_scorecard

from tests.test_bot_match_flow import _make_xi
from tests.test_ispl_engine import _ispl_state, _run_over


def _state(ispl=True):
    state = cipl_match.build_cipl_state(
        match_id=5, overs=10 if ispl else 20, bat_user_id=1, bowl_user_id=2,
        bat_user_tg=1, bowl_user_tg=2,
        bat_xi=_make_xi(80, 0), bowl_xi=_make_xi(78, 5000),
        bat_team_name="Street A", bowl_team_name="Street B", chat_id=1,
        pitch_type="Hard", **({"ispl": True} if ispl else {}))
    state["user_names"] = {"1": "A", "2": "B"}
    return state


class OverCardTests(unittest.TestCase):
    """``_ispl_over_lines`` — one line per thing that actually happened."""

    def test_a_quiet_over_says_nothing_extra(self):
        self.assertEqual(cp._ispl_over_lines(_state(), {}), [])

    def test_a_non_ispl_match_never_gets_a_street_line(self):
        summary = {"tape_ball": True, "nines": 2,
                   "fifty50": {"over": 6, "target": 16, "over_runs": 20,
                               "adjustment": 10, "met": True, "bowler": "X"}}
        self.assertEqual(cp._ispl_over_lines(_state(ispl=False), summary), [])

    def test_the_tape_ball_over_is_named(self):
        lines = cp._ispl_over_lines(_state(), {"tape_ball": True})
        self.assertEqual(len(lines), 1)
        self.assertIn("tape ball", lines[0])

    def test_a_nine_is_shouted_with_its_count(self):
        lines = cp._ispl_over_lines(_state(), {"nines": 2})
        self.assertIn("NINE STREET RUNS", lines[0])
        self.assertIn("×2", lines[0])

    def test_a_fifty50_hit_names_the_bowler_the_target_and_the_bonus(self):
        lines = cp._ispl_over_lines(_state(), {"fifty50": {
            "over": 6, "target": 16, "over_runs": 21, "adjustment": 10,
            "met": True, "bowler": "Bowler Bob"}})
        text = " ".join(lines)
        self.assertIn("50-50 OVER HIT", text)
        self.assertIn("Bowler Bob", text)
        self.assertIn("21", text)
        self.assertIn("16", text)
        self.assertIn("+10", text)
        self.assertIn("Street A", text)

    def test_a_fifty50_miss_names_the_penalty(self):
        lines = cp._ispl_over_lines(_state(), {"fifty50": {
            "over": 8, "target": 16, "over_runs": 12, "adjustment": -6,
            "met": False, "bowler": None}})
        text = " ".join(lines)
        self.assertIn("50-50 OVER MISSED", text)
        self.assertIn("-6", text)

    def test_a_maiden_fifty50_explains_why_nothing_changed(self):
        lines = cp._ispl_over_lines(_state(), {"fifty50": {
            "over": 8, "target": 16, "over_runs": 0, "adjustment": 0,
            "met": False, "bowler": None}})
        text = " ".join(lines)
        self.assertIn("50-50 OVER MISSED", text)
        self.assertIn("no bonus, no penalty", text)

    def test_a_players_name_cannot_inject_html_into_the_card(self):
        lines = cp._ispl_over_lines(_state(), {"fifty50": {
            "over": 6, "target": 16, "over_runs": 20, "adjustment": 10,
            "met": True, "bowler": "<b>evil</b>"}})
        self.assertNotIn("<b>evil</b>", " ".join(lines))
        self.assertIn("&lt;b&gt;evil&lt;/b&gt;", " ".join(lines))


class BattingLineTests(unittest.TestCase):
    def test_nines_are_counted_beside_the_fours_and_sixes(self):
        state = _state()
        player = state["batting_order"][0]
        stats = {str(player["roster_id"]): {"runs": 41, "balls": 18, "fours": 2,
                                            "sixes": 1, "nines": 3,
                                            "out": False}}
        line = cp._bat_line(player, stats)
        self.assertIn("2×4", line)
        self.assertIn("1×6", line)
        self.assertIn("3×9", line)

    def test_a_batter_with_no_nines_reads_exactly_as_before(self):
        state = _state()
        player = state["batting_order"][0]
        stats = {str(player["roster_id"]): {"runs": 20, "balls": 15, "fours": 2,
                                            "sixes": 1, "nines": 0,
                                            "out": False}}
        self.assertNotIn("×9", cp._bat_line(player, stats))


class TextScorecardTests(unittest.TestCase):
    """The saved scorecard gains a 9s column only where there are nines."""

    def _card(self, nines):
        innings = [{
            "number": 1, "bat_team": "Street A", "runs": 120, "wickets": 3,
            "overs": "10.0",
            "batting": [{"name": "Hitter", "runs": 60, "balls": 24,
                         "fours": 4, "sixes": 3, "sr": 250.0,
                         "how_out": "not out",
                         **({"nines": nines} if nines else {})}],
            "bowling": [{"name": "Trundler", "overs": "2", "maidens": 0,
                         "runs": 30, "wickets": 1, "econ": 15.0}],
        }]
        return _build_text_scorecard(5, innings, result_text="Street A won")

    def test_an_innings_with_nines_gets_the_column(self):
        card = self._card(2)
        self.assertIn("9s", card)
        header = next(l for l in card.splitlines() if "Batsman" in l)
        row = next(l for l in card.splitlines() if "Hitter" in l)
        # Both are right-aligned in the same width, so the last character of
        # the "9s" label and of the count sit in the same column.
        col = header.rindex("9s") + 1
        self.assertEqual(row[col], "2")
        # The 9s column goes between the sixes and the strike rate.
        self.assertLess(header.rindex("6s"), header.rindex("9s"))
        self.assertLess(header.rindex("9s"), header.rindex("SR"))

    def test_an_innings_without_nines_is_laid_out_as_before(self):
        card = self._card(0)
        self.assertNotIn("9s", card)
        header = next(l for l in card.splitlines() if "Batsman" in l)
        self.assertTrue(header.rstrip().endswith("SR"))


class EndToEndCardTests(unittest.TestCase):
    """A real over, bowled by the real engine, rendered by the real card.

    This is the join the unit tests above cannot cover: the engine writes the
    street facts onto the over summary under one set of names, and the card
    reads them under another. A rename on either side breaks the feature
    silently — the match plays correctly and says nothing about it.
    """

    def _rendered(self, st, summary):
        return cp._render_over_summary(st, summary)

    def test_a_fifty50_over_reaches_the_card_with_its_swing(self):
        st = _ispl_state()
        st["fifty50"] = {"over": 1, "target": 16, "bowler_rid": None,
                         "bowler_name": "Bwl1", "forced": False,
                         "resolved": False}
        summary = _run_over(st, [4, 4, 4, 4, 4, 1])      # 21 off the over
        self.assertEqual(summary["fifty50"]["over_runs"], 21)
        self.assertEqual(summary["fifty50"]["adjustment"], 10)
        card = self._rendered(st, summary)
        self.assertIn("50-50 OVER HIT", card)
        self.assertIn("+10", card)
        self.assertIn("Bwl1", card)

    def test_a_tape_over_and_a_nine_reach_the_card(self):
        st = _ispl_state()
        st["tape_overs"] = [1]
        with unittest.mock.patch.object(
                ispl_rules, "nine_run_probability", return_value=1.0):
            summary = _run_over(st, [6, 0, 0, 0, 0, 0])
        card = self._rendered(st, summary)
        self.assertIn("tape ball", card)
        self.assertIn("NINE STREET RUNS", card)
        # The nine is in the batter's line as a nine, not as a six.
        self.assertIn("×9", card)
        self.assertEqual(summary["nines"], 1)

    def test_an_ordinary_over_card_says_nothing_about_the_street(self):
        st = _ispl_state()
        card = self._rendered(st, _run_over(st, [1, 1, 1, 1, 1, 1]))
        for word in ("50-50", "tape ball", "NINE STREET RUNS"):
            self.assertNotIn(word, card)

    def test_a_nine_is_never_counted_as_a_six(self):
        stat = cipl_match._new_bat_stat()
        self.assertIn("nines", stat)
        self.assertEqual(stat["nines"], 0)
        self.assertEqual(ispl_rules.NINE_RUNS, 9)
        self.assertTrue(ispl_rules.is_ispl(_state()))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
