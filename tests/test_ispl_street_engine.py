"""The ISPL street engine (services/ispl_engine.py)."""

import random
import unittest
from collections import Counter
from unittest import mock

from engine.sim.rng import SimRng
from services import bot_captain, cipl_match as cm
from services import ispl_engine as E
from services import ispl_rules as R
from services import sim_match
from services.match_formats import FORMATS
from tests.test_bot_match_flow import _make_xi


def _state(ispl=True, **kw):
    return cm.build_cipl_state(
        match_id=7, overs=10, bat_user_id=1, bowl_user_id=2, bat_user_tg=1, bowl_user_tg=2,
        bat_xi=_make_xi(82, 0), bowl_xi=_make_xi(82, 5000), bat_team_name="A",
        bowl_team_name="B", chat_id=1, pitch_type="Even", rng_seed=99, ispl=ispl, **kw)


def _over(state, bat="balanced", bowl="balanced"):
    state["current_bowler"] = cm.eligible_bowlers(state)[0]
    state["batting_approach"], state["bowling_approach"] = bat, bowl
    return cm.simulate_over(state)


def _runs(table):
    return sum(E.RUNS[k] * p for k, p in table.items())


class BallModelTests(unittest.TestCase):

    def test_chances_always_add_up(self):
        rng = random.Random(1)
        for _ in range(400):
            ball = E.Ball(
                bat=rng.uniform(10, 105), bowl=rng.uniform(10, 105),
                family=rng.choice(("pace", "spin", "")), part_timer=rng.random() < .2,
                bat_app=rng.choice(E.BAT_KEYS), bowl_app=rng.choice(E.BOWL_KEYS),
                bat_repeat=rng.randint(1, 10), bowl_repeat=rng.randint(1, 10),
                bowled=rng.randint(0, 59), wickets=rng.randint(0, 9), faced=rng.randint(0, 50),
                need=rng.choice((None, 1, 40, 200)), pitch=rng.choice(list(E.PITCHES) + ["Odd"]),
                tape=rng.random() < .3, batting_pp=rng.random() < .3,
                f50_need=rng.choice((None, -5, 1, 16)), f50_left=rng.randint(1, 6),
                free_hit=rng.random() < .1)
            table = E.weights(ball)
            self.assertEqual(set(table), set(E.OUTCOMES))
            self.assertAlmostEqual(sum(table.values()), 1.0, places=9)
            self.assertTrue(all(p >= 0 for p in table.values()))
            self.assertLessEqual(table["Wicket"], E.WICKET_CAP + 1e-9)

    def test_better_batter_scores_more_and_lasts_longer(self):
        good, poor = E.weights(E.Ball(bat=92)), E.weights(E.Ball(bat=70))
        self.assertGreater(_runs(good), _runs(poor))
        self.assertLess(good["Wicket"], poor["Wicket"])

    def test_tape_ball_is_a_weapon_for_pace_and_a_gift_from_spin(self):
        for family, better in (("pace", self.assertGreater), ("spin", self.assertLess)):
            plain, tape = (E.weights(E.Ball(family=family, tape=t)) for t in (False, True))
            value = [_runs(t) - 8 * t["Wicket"] for t in (plain, tape)]
            better(value[0], value[1], family)

    def test_special_overs_change_the_over(self):
        plain = E.weights(E.Ball(bowled=30, wickets=2))
        for special in (dict(batting_pp=True), dict(f50_need=16)):
            table = E.weights(E.Ball(bowled=30, wickets=2, **special))
            self.assertGreater(_runs(table), _runs(plain))
            self.assertGreater(table["Wicket"], plain["Wicket"])

    def test_needing_runs_brings_more_boundaries_and_more_wickets(self):
        easy, hard = (E.weights(E.Ball(bowled=30, wickets=3, need=n)) for n in (30, 75))
        self.assertGreater(hard["Six"], easy["Six"])
        self.assertGreater(hard["Wicket"], easy["Wicket"])

    def test_a_side_in_trouble_rebuilds(self):
        self.assertLess(E.risk(E.Ball(bowled=18, wickets=5)), E.risk(E.Ball(bowled=18)))

    def test_the_field_answers_both_ways(self):
        hot, par, cold = (E.weights(E.Ball(heat=h)) for h in (1, 0, -1))
        self.assertLess(hot["Six"], par["Six"])
        self.assertGreater(cold["Six"], par["Six"])
        self.assertEqual(E.heat(0, 0), 0.0)

    def test_heat_ignores_the_fifty50_swing(self):
        s = _state()
        s.update(current_over=7, over_runs=[8] * 5 + [27],
                 fifty50={"over": 6, "resolved": True, "over_runs": 18, "target": 16})
        self.assertEqual(E.from_state(s, bowler=s["bowl_xi"][-1]).heat, E.heat(18, 6))

    def test_repeating_a_plan_is_read(self):
        fresh, stale = E.Ball(bat_app="ultra"), E.Ball(bat_app="ultra", bat_repeat=5)
        self.assertGreater(E.weights(stale)["Wicket"], E.weights(fresh)["Wicket"])
        self.assertLess(_runs(E.weights(stale)), _runs(E.weights(fresh)))

    def test_no_plan_is_always_right(self):
        best_bat, best_bowl = Counter(), Counter()
        for kw in ({}, dict(bowled=24, wickets=2, faced=8), dict(bowled=24, wickets=6, bat=65),
                   dict(bowled=48, wickets=3), dict(bowled=48, wickets=8, bat=50),
                   dict(bowled=36, wickets=3, need=35), dict(bowled=36, wickets=4, need=60)):
            m = E.payoffs(E.Ball(**kw))
            best_bat.update(max(range(5), key=lambda i: m[i][j]) for j in range(5))
            best_bowl.update(min(range(5), key=lambda j: m[i][j]) for i in range(5))
        self.assertGreaterEqual(len(best_bat), 4)
        self.assertGreaterEqual(len(best_bowl), 4)
        for counts in (best_bat, best_bowl):
            self.assertLess(max(counts.values()), .7 * sum(counts.values()))

    def test_free_hit_only_allows_a_run_out(self):
        rng, seen = random.Random(3), set()
        for _ in range(4000):
            oc = E.bowl(E.Ball(free_hit=True, fielding=70), rng)
            seen.add(oc["wicket_type"])
        self.assertEqual(seen, {None, "Run Out"})

    def test_nines_are_rare_and_marked(self):
        rng, nines, sixes = random.Random(4), 0, 0
        for _ in range(12000):
            oc = E.bowl(E.Ball(bat=90, bat_app="ultra"), rng)
            sixes += oc["type"] == "run" and oc["runs"] == 6
            nines += oc["runs"] == R.NINE_RUNS
            self.assertEqual(bool(oc.get("nine_run")), oc["runs"] == R.NINE_RUNS)
        self.assertTrue(0 < nines < sixes / 3)


class ForecastTests(unittest.TestCase):

    def test_chance_moves_the_right_way(self):
        chance = E.chase_win_probability
        self.assertEqual(chance(0, 10, 3), 1.0)
        self.assertEqual(chance(5, 0, 3), 0.0)
        self.assertEqual(chance(5, 6, 10), 0.0)
        asks = [chance(n, 30, 3) for n in range(1, 140)]
        self.assertTrue(all(a >= b - 1e-6 for a, b in zip(asks, asks[1:])))
        self.assertGreater(chance(50, 30, 2), chance(50, 30, 6))
        self.assertGreater(chance(50, 30, 3, 8), chance(50, 30, 3, -8))
        self.assertGreater(E.expected_runs(60, 0), E.expected_runs(60, 5))

    def test_the_card_shows_the_street_forecast(self):
        s = _state()
        while not cm.is_innings_over(s):
            _over(s)
        cm.end_first_innings(s)
        info = cm.chase_chance_now(s)
        self.assertEqual(info["source"], "street")
        self.assertEqual(info["chasing_chance"] + info["defending_chance"], 100)


class LiveMatchTests(unittest.TestCase):

    def test_only_street_matches_use_it(self):
        with mock.patch.object(E, "bowl", side_effect=AssertionError("street engine")):
            _over(_state(ispl=False))
            old = _state()
            del old["street_engine"]        # started before the engine existed
            _over(old)
            with self.assertRaises(AssertionError):
                _over(_state())

    def test_same_seed_same_over(self):
        first, second = _state(), _state()
        for s in (first, second):
            _over(s, "ultra", "aggressive")
        self.assertEqual(first["last_over_timeline"], second["last_over_timeline"])

    def test_pausing_does_not_change_the_over(self):
        whole, parts = _state(), _state()
        _over(whole)
        parts["current_bowler"] = cm.eligible_bowlers(parts)[0]
        parts["batting_approach"] = parts["bowling_approach"] = "balanced"
        while cm.simulate_over(parts, pause_after_delivery=True).get("delivery_paused"):
            pass
        self.assertEqual(whole["last_over_timeline"], parts["last_over_timeline"])

    def test_player_traits_still_count(self):
        s = _state()
        s["batting_order"][0]["traits"] = [{"effect_key": "x"}]
        with mock.patch.object(cm, "_make_trait_hook", return_value=None) as hook:
            _over(s)
        self.assertEqual(hook.call_args_list[0].args[0], [{"effect_key": "x"}])

    def test_ai_captain_weighs_the_street_engine(self):
        s = _state()
        s["current_bowler"] = bot_captain.pick_bowler(s)
        with mock.patch.object(E, "state_payoffs", wraps=E.state_payoffs) as asked:
            self.assertIn(bot_captain.pick_bowling_approach(s), E.BOWL_KEYS)
            self.assertIn(bot_captain.pick_batting_approach(s), E.BAT_KEYS)
        self.assertTrue(asked.called)

    def test_instant_sim_uses_it_for_ispl_only(self):
        args = (_make_xi(84, 0), _make_xi(82, 5000), 10, "Even", "A", "B")
        with mock.patch.object(E, "bowl", wraps=E.bowl) as bowled:
            sim_match.simulate_match(*args, fmt=FORMATS["T10"])
            self.assertFalse(bowled.called)
            sim_match.simulate_match(*args, fmt=FORMATS["ISPL"])
            self.assertTrue(bowled.called)


class BalanceTests(unittest.TestCase):
    """Loose bounds on the shape of an innings, so a retune cannot quietly
    bring back the T20-cut-in-half that this engine replaced."""

    def test_ten_overs_feel_like_ten_overs(self):
        totals, wickets, nines = [], [], 0
        for seed in range(120):
            s = _state()
            s["rng_seed"] = seed
            random.seed(seed)
            while not cm.is_innings_over(s):
                _over(s, *E.pick_approaches(E.from_state(s, bowler=s["bowl_xi"][-1]),
                                            SimRng(seed)))
            totals.append(s["total_runs"])
            wickets.append(s["total_wickets"])
            nines += sum(b.get("nines", 0) for b in s["bat_stats"].values())
        mean = lambda v: sum(v) / len(v)
        self.assertTrue(88 <= mean(totals) <= 130, mean(totals))
        self.assertTrue(4.2 <= mean(wickets) <= 7.5, mean(wickets))
        self.assertLess(sum(w <= 1 for w in wickets), 12)
        self.assertTrue(.2 <= nines / 120 <= 2.0, nines / 120)


if __name__ == "__main__":
    unittest.main()
