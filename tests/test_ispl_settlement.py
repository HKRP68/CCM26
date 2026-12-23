"""ISPL: the 50-50 over is always settled, the two-over cap always holds, and
the AI captain is not a script.

Three faults these pin:

* a 50-50 over ended early (last wicket, or the winning run) was never settled,
  so finishing the over early was a way out of the penalty;
* the sim picked bowlers one over at a time, so an attack with exactly enough
  overs in it could be left with only a bowled-out bowler for the last over;
* the AI made the same calls in the same overs every match.
"""

import collections
import itertools
import random
import unittest
from unittest.mock import patch

from engine.bowler_manager import BowlerManager
from services import cipl_match as cm
from services import ispl_ai, ispl_engine, ispl_rules as R, match_formats, sim_match
from tests.test_ispl_engine import _ispl_state, _run_over


def _run(runs):
    return dict(type="run", runs=runs, is_extra=False, batter_out=False)


WICKET = dict(type="wicket", runs=0, is_extra=False, batter_out=True,
              wicket_type="Bowled")


def _bowl(state, outcomes):
    state["current_bowler"] = cm.eligible_bowlers(state)[0]
    state["batting_approach"] = state["bowling_approach"] = "balanced"
    # ISPL has its own engine; every other format uses the shared one.
    engine, name = ((ispl_engine, "bowl") if R.is_ispl(state)
                    else (cm, "calculate_outcome"))
    with patch.object(engine, name, side_effect=list(outcomes)) as ball:
        summary = cm.simulate_over(state)
    return summary, ball.call_count


def _at_fifty50(target=None, **over):
    """A state about to bowl its 50-50 over (over 6), 60 on the board."""
    state = _ispl_state()
    for _ in range(5):
        _run_over(state, [2] * 6)
    state["fifty50"] = {"over": 6, "target": 16, "bowler_rid": None,
                        "bowler_name": None, "forced": False, "resolved": False}
    if target is not None:
        state["innings"], state["target"] = 2, target
        state["inn1_runs"] = target - 1
    state.update(over)
    return state


class RunsRequiredTests(unittest.TestCase):
    def test_outside_a_live_fifty50_it_is_plain_subtraction(self):
        self.assertEqual(R.chase_runs_required(60, 70), 10)
        self.assertEqual(R.chase_runs_required(75, 70), 0)

    def test_the_answer_is_the_fewest_runs_that_really_win(self):
        def wins(total, target, over_runs):
            return (total >= target
                    and total + R.fifty50_adjustment(over_runs, 16) >= target)
        for start, target, scored in itertools.product((40, 60), range(41, 95), range(0, 30)):
            total = start + scored
            need = R.chase_runs_required(total, target, scored)
            self.assertTrue(wins(total + need, target, scored + need))
            for fewer in range(need):
                self.assertFalse(wins(total + fewer, target, scored + fewer))


class LiveSettlementTests(unittest.TestCase):
    def test_passing_the_target_does_not_win_if_the_penalty_undoes_it(self):
        # 60 on the board, 64 to win. A four gets there, but 4 off a missed
        # 50-50 is worth 2, so the over goes on and the chase is still alive.
        state = _at_fifty50(target=64)
        _summary, balls = _bowl(state, [_run(4)] + [_run(0)] * 5)
        self.assertEqual(balls, 6)
        self.assertEqual(state["total_runs"], 62)
        self.assertFalse(cm.is_innings_over(state))
        self.assertEqual(cm.chase(state)["runs_required"], 2)
        self.assertEqual(state["current_over"], 7)

    def test_a_chase_that_survives_the_penalty_wins_on_the_spot(self):
        state = _at_fifty50(target=64)
        summary, balls = _bowl(state, [_run(4), _run(4), _run(6)])
        self.assertEqual(balls, 2)
        self.assertEqual(state["total_runs"], 64)     # 68, less half of 8
        self.assertTrue(state["fifty50"]["resolved"])
        self.assertEqual(summary["fifty50"]["adjustment"], -4)
        self.assertTrue(cm.is_innings_over(state))
        self.assertEqual(cm.compute_result(state)["winner"], state["bat_team_name"])

    def test_all_out_inside_the_over_still_pays_the_penalty(self):
        state = _at_fifty50(total_wickets=9)
        _bowl(state, [_run(6), _run(4), WICKET])
        self.assertTrue(cm.is_innings_over(state))
        self.assertTrue(state["fifty50"]["resolved"])
        self.assertEqual(state["total_runs"], 60 + 10 - 5)

    def test_all_out_after_meeting_the_challenge_still_gets_the_bonus(self):
        state = _at_fifty50(total_wickets=9)
        _bowl(state, [_run(6), _run(6), _run(6), WICKET])
        self.assertEqual(state["total_runs"], 60 + 18 + 9)

    def test_the_bonus_counts_towards_the_chase_at_the_end_of_the_over(self):
        state = _at_fifty50(target=85)
        _bowl(state, [_run(6), _run(6), _run(6)] + [_run(0)] * 3)
        self.assertEqual(state["total_runs"], 87)
        self.assertTrue(cm.is_innings_over(state))

    def test_an_over_paused_mid_way_settles_the_same(self):
        # The ball-by-ball mode parks the over after every delivery and may be
        # restored from storage in between.
        import json
        state = _at_fifty50(target=64)
        state["current_bowler"] = cm.eligible_bowlers(state)[0]
        state["batting_approach"] = state["bowling_approach"] = "balanced"
        with patch.object(ispl_engine, "bowl", side_effect=[_run(4), _run(4)]):
            cm.simulate_over(state, pause_after_delivery=True)
            self.assertFalse(cm.is_innings_over(state))
            state = json.loads(json.dumps(state))
            cm.simulate_over(state, pause_after_delivery=True)
        self.assertTrue(cm.is_innings_over(state))
        self.assertEqual(state["total_runs"], 64)
        self.assertEqual(state["fifty50"]["adjustment"], -4)

    def test_another_format_wins_the_moment_it_passes_the_target(self):
        state = _at_fifty50(target=64)
        state["ispl"], state["match_format"] = False, "T20"
        self.assertFalse(R.is_ispl(state))
        _summary, balls = _bowl(state, [_run(4)] + [_run(0)] * 5)
        self.assertEqual((balls, state["total_runs"]), (1, 64))


class RulebookRewardTests(unittest.TestCase):
    """§59b v-viii: a flat half of the over, on or off, as team extras only."""

    def test_the_rulebooks_worked_examples(self):
        for balls, swing, worth in (
                ([6, 6, 4, 4, 0, 0], 10, 30),       # 20 -> 30
                ([6, 6, 6, 3, 0, 0], 10, 31),       # 21 -> 31, half rounds down
                ([6, 6, 0, 0, 0, 0], -6, 6),        # 12 -> 6
                ([6, 6, 1, 0, 0, 0], -6, 7)):       # 13 -> 7
            with self.subTest(scored=sum(balls)):
                state = _at_fifty50()
                _bowl(state, [_run(r) for r in balls])
                self.assertEqual(state["fifty50"]["adjustment"], swing)
                self.assertEqual(state["total_runs"] - 60, worth)
                self.assertEqual(state["extras_total"], swing)
                batters = sum(b["runs"] for b in state["bat_stats"].values())
                bowlers = sum(b["runs"] for b in state["bowl_stats"].values())
                self.assertEqual(batters, 60 + sum(balls))
                self.assertEqual(bowlers, 60 + sum(balls))
                self.assertEqual(batters + state["extras_total"], state["total_runs"])

    def test_a_higher_challenge_pays_no_more_than_half(self):
        state = _at_fifty50()
        state["fifty50"]["target"] = 24
        _bowl(state, [_run(6)] * 4 + [_run(0)] * 2)
        self.assertEqual(state["fifty50"]["adjustment"], 12)


class ChallengedBowlerTests(unittest.TestCase):
    def test_held_back_from_the_over_before(self):
        state = _at_fifty50()
        rid = cm.eligible_bowlers(state)[0]["roster_id"]
        state["fifty50"].update(over=7, bowler_rid=rid)
        self.assertNotIn(rid, [p["roster_id"] for p in cm.eligible_bowlers(state)])
        _bowl(state, [_run(1)] * 6)
        self.assertIn(rid, [p["roster_id"] for p in cm.eligible_bowlers(state)])

    def test_may_bowl_earlier_if_that_leaves_them_an_over(self):
        state = _at_fifty50()
        fresh = next(p["roster_id"] for p in cm.eligible_bowlers(state)
                     if not state["bowl_stats"][str(p["roster_id"])]["overs_done"])
        state["fifty50"].update(over=8, bowler_rid=fresh)
        self.assertIn(fresh, [p["roster_id"] for p in cm.eligible_bowlers(state)])
        state["bowl_stats"][str(fresh)]["overs_done"] = 1
        self.assertNotIn(fresh, [p["roster_id"] for p in cm.eligible_bowlers(state)])

    def test_the_last_overs_bowler_cannot_be_challenged_for_the_next(self):
        state = _at_fifty50()
        previous = state["prev_bowler_rid"]
        self.assertNotIn(previous, [p["roster_id"] for p in
                                    R.fifty50_eligible_bowlers(state)])
        self.assertIn(previous, [p["roster_id"] for p in
                                 R.fifty50_eligible_bowlers(state, 8)])


def _side(offset, bowlers):
    roles = ["Batsman"] * (10 - bowlers) + ["Wicket Keeper"] + ["Bowler"] * bowlers
    return [dict(name=f"P{offset}_{i}", rating=75, bat_rating=60 + i,
                 bowl_rating=60 + (i * 7 + offset) % 30, category=role,
                 bat_hand="Right", bowl_hand="Right",
                 bowl_style=("Fast", "Off Spinner", "Medium")[i % 3])
            for i, role in enumerate(roles)]


def _sim(fmt, seed, bowlers=5):
    # The legacy ball model draws from the global stream, so ``seed`` alone does
    # not replay a match; seed both, or a failure here could never be reproduced.
    random.seed(seed)
    return sim_match.simulate_match(
        home_xi=_side(0, bowlers), away_xi=_side(100, bowlers),
        overs=match_formats.FORMATS[fmt]["overs"], pitch_type="Hard",
        home_name="A", away_name="B", fmt=match_formats.FORMATS[fmt], seed=seed)


class BowlingOrderTests(unittest.TestCase):
    def test_the_look_ahead_agrees_with_trying_every_order(self):
        class Fmt:
            max_bowler_overs, allow_consecutive_overs = 2, False
        side = [dict(name=n, roster_id=n, will_bowl=True) for n in "ABCD"]

        def possible(left, last, overs):
            return overs == 0 or any(
                n and i != last and possible(
                    [m - (j == i) for j, m in enumerate(left)], i, overs - 1)
                for i, n in enumerate(left))
        for left in itertools.product(range(3), repeat=4):
            manager = BowlerManager(side, Fmt)
            for player, n in zip(side, left):
                manager._quota[player["name"]] = 2 - n
            for i, overs in itertools.product(range(4), range(7)):
                if not left[i]:
                    continue
                after = [n - (j == i) for j, n in enumerate(left)]
                self.assertEqual(manager._can_finish(side[i], overs),
                                 possible(after, i, overs), (left, i, overs))

    def test_five_bowlers_are_never_asked_for_an_illegal_over(self):
        for fmt, seeds in (("ISPL", 40), ("T10", 40), ("T20", 12)):
            cap = match_formats.FORMATS[fmt]["max_bowler_overs"]
            for seed in range(seeds):
                match = _sim(fmt, seed)
                for inn in (match["innings1"], match["innings2"]):
                    plan = [p["name"] for p in inn["bowl_plan"]]
                    self.assertLessEqual(max(collections.Counter(plan).values()),
                                         cap, (fmt, seed, plan))
                    self.assertTrue(all(a != b for a, b in zip(plan, plan[1:])))


class SimSettlementTests(unittest.TestCase):
    def test_a_fifty50_over_that_started_is_always_settled_and_honoured(self):
        early = 0
        for seed in range(120):
            match = _sim("ISPL", seed, bowlers=5 + seed % 2)
            for inn in (match["innings1"], match["innings2"]):
                f50 = inn["street"]["fifty50"]
                if not f50 or inn["balls"] <= (f50["over"] - 1) * 6:
                    continue
                self.assertTrue(f50["resolved"], (seed, inn["overs"], f50))
                early += inn["balls"] < f50["over"] * 6
                if f50["bowler_rid"] is not None:
                    self.assertEqual(inn["bowl_plan"][f50["over"] - 1]["roster_id"],
                                     f50["bowler_rid"], seed)
                self.assertEqual(
                    sum(b["runs"] for b in inn["bat_stats"].values())
                    + inn["extras_total"], inn["runs"], seed)
        self.assertGreater(early, 0, "no over ended early: the case went untested")

    def test_the_result_agrees_with_the_settled_totals(self):
        for seed in range(80):
            match = _sim("ISPL", seed)
            first, second = match["innings1"]["runs"], match["innings2"]["runs"]
            won_by = match["result"]["margin_type"]
            self.assertEqual(won_by == "wickets", second > first, seed)


class AiVarietyTests(unittest.TestCase):
    def test_no_call_is_the_same_every_match(self):
        fifty50, tape, powerplay = (collections.Counter() for _ in range(3))
        for seed in range(80):
            match = _sim("ISPL", seed, bowlers=6)
            for inn in (match["innings1"], match["innings2"]):
                street = inn["street"]
                fifty50[(street["fifty50"] or {}).get("over")] += 1
                tape[tuple(street["tape_overs"])] += 1
                powerplay[street["batting_pp"]] += 1
        for name, calls in (("50-50", fifty50), ("tape", tape), ("pp", powerplay)):
            with self.subTest(call=name):
                self.assertGreaterEqual(len(calls), 3)
                self.assertLess(max(calls.values()), 0.7 * sum(calls.values()), calls)

    def test_a_live_match_gets_the_same_answer_when_asked_again(self):
        state = _at_fifty50(match_id=77)
        for choose in (ispl_ai.choose_fifty50_over, ispl_ai.choose_tape_over,
                       ispl_ai.choose_batting_pp):
            self.assertEqual(len({choose(state) for _ in range(10)}), 1)

    def test_two_live_matches_are_not_the_same_script(self):
        overs = {ispl_ai.choose_fifty50_over(_at_fifty50(match_id=m)) for m in range(30)}
        self.assertGreater(len(overs), 1)

    def test_it_waits_when_wickets_are_down_and_goes_when_set(self):
        def share_of_six(**over):
            state = _at_fifty50(**over)
            return sum(ispl_ai.choose_fifty50_over(state, random.Random(i)) == 6
                       for i in range(300)) / 300
        settled = share_of_six(batters_balls=[14, 12])
        shaky = share_of_six(batters_balls=[1, 0], total_wickets=5)
        self.assertGreater(settled, shaky + 0.2)

    def test_the_tape_ball_goes_to_pace(self):
        state = _at_fifty50(fifty50=None)
        spinner = dict(bowl_style="Off Spinner", bowl_rating=80)
        quick = dict(bowl_style="Fast", bowl_rating=80)
        def taken(bowler):
            state["current_bowler"] = bowler
            return sum(ispl_ai.choose_tape_over(state, random.Random(i)) for i in range(200))
        self.assertEqual(taken(spinner), 0)
        # ... unless the innings may end with the compulsory one still unbowled.
        state["total_wickets"] = 7
        self.assertEqual(taken(spinner), 200)
        state["total_wickets"] = 0
        self.assertGreater(taken(quick), 20)


if __name__ == "__main__":
    unittest.main()
