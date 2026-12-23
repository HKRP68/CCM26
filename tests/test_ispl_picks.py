"""The ISPL special-over decision layer: flow helpers (services.ispl_rules)
and the server-side pick validation/apply (services.cipl_picks).

Pure — no Telegram, no DB.
"""

import unittest

from services import cipl_picks as picks
from services import ispl_rules as R
from services.match_state_store import (
    A_PICK_F50_OVER, A_PICK_F50_BOWLER, A_PICK_TAPE_OVER, A_PICK_BATTING_PP,
)
from tests.test_ispl_engine import _ispl_state


def _at_over(over, **kw):
    st = _ispl_state()
    st["current_over"] = over
    st.update(kw)
    return st


class Fifty50FlowTests(unittest.TestCase):
    def test_timeout_offered_once_at_over_six(self):
        self.assertFalse(R.fifty50_due(_at_over(5)))
        self.assertTrue(R.fifty50_due(_at_over(6)))
        self.assertFalse(R.fifty50_due(_at_over(7)))
        # Already decided -> never offered again.
        self.assertFalse(R.fifty50_due(_at_over(6, fifty50={"over": 7})))

    def test_eligible_bowlers_exclude_those_who_bowled_two_overs(self):
        st = _at_over(6)
        bowlers = R.fifty50_eligible_bowlers(st)
        self.assertTrue(bowlers)
        # Mark the first bowler as having bowled 2 overs -> ineligible.
        rid = str(bowlers[0]["roster_id"])
        st["bowl_stats"][rid]["overs_done"] = 2
        remaining = [p["roster_id"] for p in R.fifty50_eligible_bowlers(st)]
        self.assertNotIn(bowlers[0]["roster_id"], remaining)
        # One over bowled is still eligible.
        st["bowl_stats"][rid]["overs_done"] = 1
        self.assertIn(bowlers[0]["roster_id"],
                      [p["roster_id"] for p in R.fifty50_eligible_bowlers(st)])

    def test_selectable_overs_shrink_as_the_innings_goes_on(self):
        self.assertEqual(R.fifty50_selectable_overs(_at_over(6)), [6, 7, 8])
        self.assertEqual(R.fifty50_selectable_overs(_at_over(8)), [8])

    def test_validate_and_apply_a_challenge(self):
        st = _at_over(6)
        over = picks.validate(st, A_PICK_F50_OVER, picks.PICK_F50_OVER, 7)
        picks.apply(st, picks.PICK_F50_OVER, over)
        self.assertEqual(st["fifty50"]["over"], 7)
        self.assertEqual(st["fifty50"]["target"], R.FIFTY50_MIN_TARGET)
        self.assertFalse(st["fifty50"]["forced"])
        bowler = R.fifty50_eligible_bowlers(st)[0]
        chosen = picks.validate(st, A_PICK_F50_BOWLER, picks.PICK_F50_BOWLER,
                                bowler["roster_id"])
        picks.apply(st, picks.PICK_F50_BOWLER, chosen)
        self.assertEqual(st["fifty50"]["bowler_rid"], bowler["roster_id"])

    def test_declining_forces_over_eight_with_no_bowler_choice(self):
        st = _at_over(6)
        value = picks.validate(st, A_PICK_F50_OVER, picks.PICK_F50_OVER, 0)
        picks.apply(st, picks.PICK_F50_OVER, value)
        self.assertEqual(st["fifty50"]["over"], R.FIFTY50_FORCED_OVER)
        self.assertTrue(st["fifty50"]["forced"])
        self.assertIsNone(st["fifty50"]["bowler_rid"])

    def test_cannot_set_a_past_over_or_an_ineligible_bowler(self):
        st = _at_over(8)
        with self.assertRaises(ValueError):
            picks.validate(st, A_PICK_F50_OVER, picks.PICK_F50_OVER, 6)
        st2 = _at_over(6)
        with self.assertRaises(ValueError):
            picks.validate(st2, A_PICK_F50_BOWLER, picks.PICK_F50_BOWLER, 999999)


class TapeOverFlowTests(unittest.TestCase):
    def test_optional_early_and_forced_on_the_last_chance(self):
        self.assertEqual(R.tape_due(_at_over(1)), "optional")
        # Last over of a 10-over innings with none used -> must take it now.
        self.assertEqual(R.tape_due(_at_over(10)), "forced")
        # Already used the max -> no longer asked.
        self.assertIsNone(R.tape_due(_at_over(5, tape_overs=[1, 2])))

    def test_never_offered_on_the_fifty50_over(self):
        st = _at_over(7, fifty50={"over": 7, "target": 16})
        self.assertIsNone(R.tape_due(st))

    def test_forced_skips_the_fifty50_over_when_counting_what_is_left(self):
        # Over 9, none used, and over 10 is the 50-50 -> over 9 is the last
        # over that can carry the tape ball, so it is forced.
        st = _at_over(9, fifty50={"over": 10, "target": 16})
        self.assertEqual(R.tape_due(st), "forced")

    def test_apply_records_and_decline_is_remembered(self):
        st = _at_over(3)
        picks.apply(st, picks.PICK_TAPE_OVER,
                    picks.validate(st, A_PICK_TAPE_OVER, picks.PICK_TAPE_OVER, 1))
        self.assertEqual(st["tape_overs"], [3])
        st2 = _at_over(3)
        picks.apply(st2, picks.PICK_TAPE_OVER,
                    picks.validate(st2, A_PICK_TAPE_OVER, picks.PICK_TAPE_OVER, 0))
        self.assertEqual(st2["tape_overs"], [])
        self.assertIsNone(R.tape_due(st2))   # not asked twice in the same over

    def test_cannot_decline_a_forced_tape_over(self):
        st = _at_over(10)
        with self.assertRaises(ValueError):
            picks.validate(st, A_PICK_TAPE_OVER, picks.PICK_TAPE_OVER, 0)


class BattingPowerplayFlowTests(unittest.TestCase):
    def test_window_and_forced_over_nine(self):
        self.assertIsNone(R.batting_pp_due(_at_over(2)))     # bowling PP overs
        self.assertEqual(R.batting_pp_due(_at_over(3)), "optional")
        self.assertEqual(R.batting_pp_due(_at_over(9)), "forced")
        self.assertIsNone(R.batting_pp_due(_at_over(5, batting_pp=4)))  # taken

    def test_apply_sets_the_over_and_decline_is_remembered(self):
        st = _at_over(4)
        picks.apply(st, picks.PICK_BATTING_PP,
                    picks.validate(st, A_PICK_BATTING_PP, picks.PICK_BATTING_PP, 1))
        self.assertEqual(st["batting_pp"], 4)
        st2 = _at_over(4)
        picks.apply(st2, picks.PICK_BATTING_PP,
                    picks.validate(st2, A_PICK_BATTING_PP, picks.PICK_BATTING_PP, 0))
        self.assertIsNone(st2["batting_pp"])
        self.assertIsNone(R.batting_pp_due(st2))

    def test_cannot_decline_on_over_nine(self):
        st = _at_over(9)
        with self.assertRaises(ValueError):
            picks.validate(st, A_PICK_BATTING_PP, picks.PICK_BATTING_PP, 0)


class PickOwnershipTests(unittest.TestCase):
    def test_each_ispl_decision_belongs_to_the_right_captain(self):
        self.assertEqual(picks.ISPL_PICK_SIDE[picks.PICK_F50_OVER], "bat")
        self.assertEqual(picks.ISPL_PICK_SIDE[picks.PICK_F50_BOWLER], "bat")
        self.assertEqual(picks.ISPL_PICK_SIDE[picks.PICK_BATTING_PP], "bat")
        self.assertEqual(picks.ISPL_PICK_SIDE[picks.PICK_TAPE_OVER], "bowl")

    def test_wrong_action_is_refused(self):
        st = _at_over(6)
        with self.assertRaises(ValueError):
            # Sending a 50-50 over pick while a different turn is live.
            picks.validate(st, A_PICK_TAPE_OVER, picks.PICK_F50_OVER, 7)


if __name__ == "__main__":
    unittest.main()


class IsplAiDecisionTests(unittest.TestCase):
    """The AI choices double as the live handler's timeout defaults, so they
    must always be values validate() accepts."""

    def test_challenges_one_of_the_weakest_eligible_bowlers(self):
        import random
        from services import ispl_ai
        st = _at_over(6)
        weakest = min(p.get("bowl_rating", 50)
                      for p in R.fifty50_eligible_bowlers(st))
        for seed in range(40):
            chosen = ispl_ai.choose_fifty50_bowler(st, random.Random(seed))
            self.assertLessEqual(chosen["bowl_rating"],
                                 weakest + ispl_ai.CHALLENGE_SPREAD)
            self.assertIn(ispl_ai.choose_fifty50_over(st, random.Random(seed)),
                          R.FIFTY50_OVERS)

    def test_declines_when_nobody_is_eligible(self):
        from services import ispl_ai
        st = _at_over(6)
        for p in st["bowl_xi"]:
            st["bowl_stats"][str(p["roster_id"])]["overs_done"] = 2
        self.assertIsNone(ispl_ai.choose_fifty50_bowler(st))
        self.assertEqual(ispl_ai.choose_fifty50_over(st), 0)

    def test_tape_is_taken_when_forced_and_refused_when_not_due(self):
        from services import ispl_ai
        self.assertEqual(ispl_ai.choose_tape_over(_at_over(10)), 1)   # forced
        st = _at_over(5, tape_overs=[1, 2])                            # quota full
        self.assertEqual(ispl_ai.choose_tape_over(st), 0)

    def test_batting_pp_forced_on_over_nine(self):
        from services import ispl_ai
        self.assertEqual(ispl_ai.choose_batting_pp(_at_over(9)), 1)
        # Three down early: hold it.
        self.assertEqual(ispl_ai.choose_batting_pp(_at_over(5, total_wickets=3)), 0)

    def test_ai_choices_always_validate(self):
        from services import ispl_ai
        for over in range(1, 11):
            st = _at_over(over)
            if R.tape_due(st):
                picks.validate(st, A_PICK_TAPE_OVER, picks.PICK_TAPE_OVER,
                               ispl_ai.choose_tape_over(st))
            if R.batting_pp_due(st):
                picks.validate(st, A_PICK_BATTING_PP, picks.PICK_BATTING_PP,
                               ispl_ai.choose_batting_pp(st))
            if R.fifty50_due(st):
                picks.validate(st, A_PICK_F50_OVER, picks.PICK_F50_OVER,
                               ispl_ai.choose_fifty50_over(st))
