"""Engine-level integration tests for ISPL special overs through
services.cipl_match.simulate_over (the over-by-over Approach engine).

Outcomes are forced by patching cipl_match.calculate_outcome, so the over
totals — and therefore the 50-50 adjustment — are deterministic.
"""

import unittest
from unittest.mock import patch

from services import cipl_match as cm
from services import ispl_rules
from tests.test_cipl_approach import _mk


def _ispl_state(overs=10):
    bat_xi = ([_mk(i, "Bat%d" % i, "Batsman", 85, 30) for i in range(1, 8)]
              + [_mk(i, "AR%d" % i, "All-rounder", 60, 70, "Off spin") for i in range(8, 12)])
    bowl_xi = ([_mk(100 + i, "Bwl%d" % i, "Bowler", 30, 80, "Fast") for i in range(1, 7)]
               + [_mk(100 + i, "BAR%d" % i, "All-rounder", 60, 70, "Leg spin") for i in range(7, 12)])
    return cm.build_cipl_state(1, overs, 10, 20, 111, 222, bat_xi, bowl_xi,
                               "Team A", "Team B", -100, "Hard", False,
                               ball_format="T20", ispl=True)


def _run_over(st, ball_runs):
    """Bowl one over whose six balls score exactly ``ball_runs`` (a list of 6
    run values, all non-extra non-wicket). Returns the over summary."""
    st["current_bowler"] = cm.eligible_bowlers(st)[0]
    st["batting_approach"] = st["bowling_approach"] = "balanced"
    outcomes = [dict(type="run", runs=r, is_extra=False, batter_out=False)
                for r in ball_runs]
    with patch.object(cm, "calculate_outcome", side_effect=outcomes):
        return cm.simulate_over(st)


def _total_bat_runs(st):
    return sum(v.get("runs", 0) for v in st["bat_stats"].values())


class Fifty50EngineTests(unittest.TestCase):
    def _play_to_fifty50(self, over_runs_balls, target=16, over=6):
        st = _ispl_state()
        st["fifty50"] = {"over": over, "target": target, "bowler_name": "Bwl1",
                         "resolved": False}
        # Bowl ordinary overs up to the 50-50 over (2 runs/ball, no wickets).
        for _ in range(over - 1):
            _run_over(st, [2, 2, 2, 2, 2, 2])
        runs_before = st["total_runs"]
        extras_before = st["extras_total"]
        bat_before = _total_bat_runs(st)
        summary = _run_over(st, over_runs_balls)
        return st, summary, runs_before, extras_before, bat_before

    def test_target_met_adds_half_the_over_as_extras(self):
        # Over of 20 (4,4,4,4,2,2), target 16 -> met -> +floor(20*0.5)=+10.
        st, summary, runs_before, extras_before, bat_before = self._play_to_fifty50(
            [4, 4, 4, 4, 2, 2])
        self.assertTrue(st["fifty50"]["resolved"])
        self.assertTrue(st["fifty50"]["met"])
        self.assertEqual(st["fifty50"]["adjustment"], +10)
        # Team total gained the over's 20 runs plus the +10 bonus.
        self.assertEqual(st["total_runs"] - runs_before, 20 + 10)
        # The +10 is extras; personal batting figures only gained the real 20.
        self.assertEqual(st["extras_total"] - extras_before, 10)
        self.assertEqual(_total_bat_runs(st) - bat_before, 20)
        self.assertEqual(summary["fifty50"]["adjustment"], +10)

    def test_target_missed_deducts_half_the_over(self):
        # Over of 12 (2x6), target 16 -> missed -> -floor(12*0.5) = -6.
        st, summary, runs_before, extras_before, bat_before = self._play_to_fifty50(
            [2, 2, 2, 2, 2, 2])
        self.assertFalse(st["fifty50"]["met"])
        self.assertEqual(st["fifty50"]["adjustment"], -6)
        self.assertEqual(st["total_runs"] - runs_before, 12 - 6)
        self.assertEqual(_total_bat_runs(st) - bat_before, 12)  # personal untouched

    def test_one_run_over_counts_as_zero(self):
        # A one-run over (50% = 0.5 -> 0): no swing in either direction.
        st, summary, runs_before, _, _ = self._play_to_fifty50(
            [1, 0, 0, 0, 0, 0])
        self.assertEqual(st["fifty50"]["adjustment"], 0)
        self.assertEqual(st["total_runs"] - runs_before, 1)

    def test_resolution_only_on_the_designated_over(self):
        st = _ispl_state()
        st["fifty50"] = {"over": 8, "target": 16, "resolved": False}
        for _ in range(7):   # overs 1-7 are not the 50-50 over
            _run_over(st, [4, 4, 4, 4, 4, 4])
        self.assertFalse(st["fifty50"]["resolved"])


class IsplPhaseTests(unittest.TestCase):
    def test_bowling_pp_and_batting_pp_over_are_powerplay(self):
        st = _ispl_state()
        # Overs 1-2 are the mandatory bowling powerplay.
        st["current_over"] = 1
        self.assertEqual(cm.approach_phase(st), "powerplay")
        st["current_over"] = 2
        self.assertEqual(cm.approach_phase(st), "powerplay")
        # Over 5 with no batting PP taken is the middle.
        st["current_over"] = 5
        st["batting_pp"] = None
        self.assertEqual(cm.approach_phase(st), "middle")
        # Taking the batting PP in over 5 makes it a powerplay over.
        st["batting_pp"] = 5
        self.assertEqual(cm.approach_phase(st), "powerplay")

    def test_reset_innings_state(self):
        st = _ispl_state()
        st["tape_overs"] = [1, 2]
        st["fifty50"] = {"over": 6}
        st["batting_pp"] = 4
        ispl_rules.reset_innings_state(st)
        self.assertEqual(st["tape_overs"], [])
        self.assertIsNone(st["fifty50"])
        self.assertIsNone(st["batting_pp"])


class NineRunEngineTests(unittest.TestCase):
    def test_six_upgrades_to_nine_and_credits_batter(self):
        st = _ispl_state()
        st["current_bowler"] = cm.eligible_bowlers(st)[0]
        st["batting_approach"] = st["bowling_approach"] = "balanced"
        striker_rid = str(st["batting_order"][st["striker_idx"]]["roster_id"])
        six = dict(type="run", runs=6, is_extra=False, batter_out=False)
        # Force every six to become a nine.
        with patch.object(cm, "calculate_outcome", return_value=six), \
                patch.object(ispl_rules, "nine_run_probability", return_value=1.0):
            cm.simulate_over(st)
        bs = st["bat_stats"][striker_rid]
        # Striker faced all six balls (no strike rotation on a nine) and each was 9.
        self.assertEqual(bs["runs"], 54)
        self.assertEqual(bs["nines"], 6)
        self.assertEqual(bs["sixes"], 0)
        self.assertEqual(st["total_runs"], 54)


class TapeOverEngineTests(unittest.TestCase):
    def test_summary_flags_the_tape_over(self):
        st = _ispl_state()
        st["tape_overs"] = [1]
        summary = _run_over(st, [1, 1, 1, 1, 1, 1])
        self.assertTrue(summary.get("tape_ball"))

    def test_tape_not_applied_on_the_fifty50_over(self):
        # Even if an over is wrongly in both lists, the 50-50 wins (§59a-iii):
        # the summary should still resolve the 50-50 and not crash.
        st = _ispl_state()
        st["tape_overs"] = [6]
        st["fifty50"] = {"over": 6, "target": 16, "resolved": False}
        for _ in range(5):
            _run_over(st, [2, 2, 2, 2, 2, 2])
        summary = _run_over(st, [4, 4, 4, 4, 2, 2])
        self.assertTrue(st["fifty50"]["resolved"])


if __name__ == "__main__":
    unittest.main()
