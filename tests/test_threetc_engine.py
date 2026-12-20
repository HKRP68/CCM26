"""Headless tests for the 3-Team Cricket (3TC) engine core.

These exercise services.threetc_match without any telegram/DB layer: build a
match from three plain engine XIs, auto-play all three innings by picking an
eligible bowler and a balanced approach each over, and assert the format rules
(three innings, each team bats once, bowling alternates correctly, a winner is
computed) plus JSON round-tripping and seed determinism.
"""

import json
import unittest

from services import cipl_match as cm
from services import threetc_match as tc


def _mk_xi(prefix, base_rid):
    xi = []
    cats = (["Batsman"] * 5 + ["All-rounder"] * 2 + ["Bowler"] * 4)
    for i in range(11):
        xi.append({
            "roster_id": base_rid + i,
            "player_id": None,
            "name": f"{prefix}{i + 1}",
            "rating": 72,
            "bat_rating": 78 if i < 7 else 42,
            "bowl_rating": 78 if i >= 6 else 34,
            "card_rating": 72, "card_bat_rating": 78, "card_bowl_rating": 78,
            "category": cats[i], "is_overseas": False,
            "bowl_style": "Fast" if i >= 7 else ("Off Spin" if i == 6 else ""),
            "bowl_hand": "Right", "bat_hand": "Right",
        })
    return xi


def _build(overs=6, seed=424242, bat_order=None):
    teams = [
        tc.build_team(0, 1001, 11, "Alpha", _mk_xi("A", 100), code="ALP", emoji="🔴"),
        tc.build_team(1, 1002, 22, "Bravo", _mk_xi("B", 200), code="BRA", emoji="🔵"),
        tc.build_team(2, 1003, 33, "Charlie", _mk_xi("C", 300), code="CHA", emoji="🟢"),
    ]
    return tc.build_threetc_state(
        match_id=7, overs=overs, teams=teams, chat_id=999,
        bat_order=bat_order, rng_seed=seed,
    )


def _auto_play(state, record_bowl_overs=None):
    """Play a full 3TC match, auto-picking a bowler and balanced approaches.

    If ``record_bowl_overs`` is a list, it accumulates
    ``(bat_idx, over_number, bowling_team_idx)`` tuples so the alternation can be
    asserted exactly.
    """
    safety = 0
    tc.start_innings(state)
    while not tc.is_completed(state):
        safety += 1
        assert safety < 500, "runaway 3TC loop"
        view = state["view"]
        tc.set_bowling_team_for_current_over(state)
        if record_bowl_overs is not None:
            record_bowl_overs.append(
                (view["threetc"]["bat_idx"], view["current_over"],
                 view["threetc"]["bowl_now"]))
        elig = cm.eligible_bowlers(view)
        assert elig, "no eligible bowler"
        summary = tc.play_over(state, elig[0], "Balanced", "Balanced")
        # Default simulate_over auto-advances batsmen, so no pause is expected.
        assert not (isinstance(summary, dict)
                    and (summary.get("paused") or summary.get("delivery_paused")))
        if state["next_action"] == tc.A_INNINGS_BREAK:
            tc.start_innings(state)
    return state


class RotationTests(unittest.TestCase):
    def test_bowl_pair_is_balanced(self):
        self.assertEqual(tc.bowl_pair_for(0), [1, 2])
        self.assertEqual(tc.bowl_pair_for(1), [2, 0])
        self.assertEqual(tc.bowl_pair_for(2), [0, 1])

    def test_over_alternation(self):
        pair = [1, 2]
        self.assertEqual([tc.bowling_team_for_over(pair, n) for n in range(1, 7)],
                         [1, 2, 1, 2, 1, 2])

    def test_over_split_counts(self):
        self.assertEqual(tc.overs_for_bowling_teams(6), (3, 3))
        self.assertEqual(tc.overs_for_bowling_teams(5), (3, 2))
        self.assertEqual(tc.overs_for_bowling_teams(1), (1, 0))


class FullMatchTests(unittest.TestCase):
    def test_all_three_teams_bat_once(self):
        state = _build()
        _auto_play(state)
        self.assertTrue(tc.is_completed(state))
        for t in state["teams"]:
            self.assertTrue(t["batted"], f"{t['name']} never batted")
        # current_innings advanced past the last innings.
        self.assertEqual(state["current_innings"], tc.NUM_TEAMS)

    def test_winner_and_standings(self):
        state = _build()
        _auto_play(state)
        self.assertEqual(len(state["standings"]), tc.NUM_TEAMS)
        self.assertEqual(sorted(state["standings"]), [0, 1, 2])
        self.assertIsNotNone(state["result_text"])
        if state["winner_team_idx"] is not None:
            top = state["winner_team_idx"]
            top_runs = state["teams"][top]["bat_runs"]
            for t in state["teams"]:
                # Winner has the most runs (ties handled separately).
                self.assertLessEqual(t["bat_runs"], top_runs)

    def test_tiebreak_fewest_wickets_then_balls(self):
        # Construct a settled, completed state by hand and check ranking only.
        state = _build()
        state["teams"][0].update(batted=True, bat_runs=80, bat_wickets=4, bat_balls=36)
        state["teams"][1].update(batted=True, bat_runs=80, bat_wickets=2, bat_balls=36)
        state["teams"][2].update(batted=True, bat_runs=80, bat_wickets=4, bat_balls=30)
        ranked = tc.compute_standings(state)
        # Same runs: fewest wickets wins; among equal wickets, fewest balls.
        self.assertEqual(ranked[0], 1)          # 2 wkts beats 4
        self.assertEqual(ranked[1], 2)          # 4 wkts, 30 balls beats 36 balls
        self.assertEqual(ranked[2], 0)

    def test_bowling_overs_alternate_within_each_innings(self):
        rec = []
        state = _build()
        _auto_play(state, record_bowl_overs=rec)
        self.assertTrue(rec, "no overs recorded")
        for bat_idx, over_no, bowl_now in rec:
            pair = tc.bowl_pair_for(bat_idx)
            self.assertEqual(bowl_now, tc.bowling_team_for_over(pair, over_no),
                             f"innings bat={bat_idx} over={over_no} bowled by "
                             f"wrong team {bowl_now}")
            self.assertIn(bowl_now, pair)
            self.assertNotEqual(bowl_now, bat_idx)  # a team never bowls to itself

    def test_json_round_trip_keeps_match_playable(self):
        state = _build()
        tc.start_innings(state)
        # Play two overs, then serialize/deserialize and keep going.
        for _ in range(2):
            view = state["view"]
            tc.set_bowling_team_for_current_over(state)
            elig = cm.eligible_bowlers(view)
            tc.play_over(state, elig[0], "Balanced", "Balanced")
            if state["next_action"] == tc.A_INNINGS_BREAK:
                tc.start_innings(state)
        blob = json.dumps(state, default=str)
        restored = json.loads(blob)
        self.assertEqual(restored["mode"], tc.MODE)
        self.assertEqual(restored["match_id"], 7)
        # The restored view still carries its 3TC bookkeeping.
        if restored["view"] is not None:
            self.assertIn("threetc", restored["view"])
            self.assertIn("pools", restored["view"]["threetc"])

    def test_determinism_from_seed(self):
        s1 = _build(seed=13579)
        s2 = _build(seed=13579)
        _auto_play(s1)
        _auto_play(s2)
        line1 = [(t["bat_runs"], t["bat_wickets"], t["bat_balls"]) for t in s1["teams"]]
        line2 = [(t["bat_runs"], t["bat_wickets"], t["bat_balls"]) for t in s2["teams"]]
        self.assertEqual(line1, line2)
        self.assertEqual(s1["winner_team_idx"], s2["winner_team_idx"])

    def test_bat_order_is_respected(self):
        state = _build(bat_order=[2, 0, 1])
        tc.start_innings(state)
        self.assertEqual(state["view"]["threetc"]["bat_idx"], 2)
        # Bowling pair for team 2 is [0, 1]; first over bowled by team 0.
        self.assertEqual(state["view"]["threetc"]["pair"], [0, 1])
        self.assertEqual(state["view"]["threetc"]["bowl_now"], 0)


class DeterminismTests(unittest.TestCase):
    """The engine must replay a match from its seed alone.

    Two entropy sources reach an over: the task-local engine RNG and the stdlib
    ``random`` module, which engine/pressure_engine.py draws from directly. Only
    pinning both makes a replay faithful — see threetc_match.seeded().
    """

    def test_same_state_replays_identically_after_global_entropy_moves(self):
        import copy
        import random

        state = _build(seed=20250101)
        tc.start_innings(state)
        for _ in range(3):
            view = state["view"]
            tc.set_bowling_team_for_current_over(state)
            tc.play_over(state, cm.eligible_bowlers(view)[0], "Balanced", "Balanced")

        base = copy.deepcopy(state)
        results = []
        for burn in (0, 1, 500, 9999):
            # Move the process-wide RNG by a different amount each time: a
            # faithful replay must not notice.
            random.random() if burn == 0 else [random.random() for _ in range(burn)]
            s2 = copy.deepcopy(base)
            view = s2["view"]
            tc.set_bowling_team_for_current_over(s2)
            tc.play_over(s2, cm.eligible_bowlers(view)[0], "Balanced", "Balanced")
            live = s2.get("view") or {}
            results.append(live.get("total_runs", s2["teams"][0]["bat_runs"]))
        self.assertEqual(len(set(results)), 1,
                         f"replay drifted with global RNG position: {results}")

    def test_over_restores_the_process_rng(self):
        """A 3TC over must not reposition the RNG the rest of the bot shares."""
        import random

        state = _build(seed=77)
        tc.start_innings(state)
        random.seed(12345)
        before = random.getstate()
        view = state["view"]
        tc.set_bowling_team_for_current_over(state)
        tc.play_over(state, cm.eligible_bowlers(view)[0], "Balanced", "Balanced")
        self.assertEqual(random.getstate(), before,
                         "the over left the shared stdlib RNG moved")

    def test_full_match_is_reproducible(self):
        a, b = _build(seed=4242), _build(seed=4242)
        _auto_play(a)
        _auto_play(b)
        self.assertEqual(
            [(t["bat_runs"], t["bat_wickets"], t["bat_balls"]) for t in a["teams"]],
            [(t["bat_runs"], t["bat_wickets"], t["bat_balls"]) for t in b["teams"]])


class PickIntegrationTests(unittest.TestCase):
    """3TC reuses the Challenge League pick rules verbatim."""

    def test_cipl_picks_drives_a_3tc_over(self):
        from services import cipl_picks as picks

        state = _build()
        tc.start_innings(state)
        view = state["view"]
        tc.set_bowling_team_for_current_over(state)

        elig = cm.eligible_bowlers(view)
        chosen = picks.validate(view, state["next_action"], picks.PICK_BOWLER,
                                elig[0]["roster_id"])
        picks.apply(view, picks.PICK_BOWLER, chosen)
        self.assertEqual(view["current_bowler"]["roster_id"], elig[0]["roster_id"])

        app = picks.validate(view, tc.A_PICK_BOWL_APPROACH,
                             picks.PICK_BOWL_APPROACH, 0)
        picks.apply(view, picks.PICK_BOWL_APPROACH, app)
        self.assertTrue(view["bowling_approach"])

        app = picks.validate(view, tc.A_PICK_BAT_APPROACH,
                             picks.PICK_BAT_APPROACH, 0)
        picks.apply(view, picks.PICK_BAT_APPROACH, app)
        self.assertTrue(view["batting_approach"])

    def test_out_of_turn_pick_is_refused(self):
        from services import cipl_picks as picks

        state = _build()
        tc.start_innings(state)
        view = state["view"]
        with self.assertRaises(ValueError):
            # It is the bowler's turn, not the batting approach's.
            picks.validate(view, state["next_action"], picks.PICK_BAT_APPROACH, 0)

    def test_actions_match_the_challenge_league_pointers(self):
        from services import match_state_store as store

        self.assertEqual(tc.A_PICK_BOWLER, store.A_PICK_CIPL_BOWLER)
        self.assertEqual(tc.A_PICK_BOWL_APPROACH, store.A_PICK_BOWL_APPROACH)
        self.assertEqual(tc.A_PICK_BAT_APPROACH, store.A_PICK_BAT_APPROACH)
        self.assertEqual(tc.A_PICK_NEW_BATSMAN, store.A_PICK_CIPL_NEW_BATSMAN)
        # The innings break is 3TC's own — two more innings may follow.
        self.assertNotEqual(tc.A_INNINGS_BREAK, store.A_INNINGS_BREAK)

    def test_mode_keeps_cipl_machinery_away(self):
        """mode, not next_action, is what tells the two engines apart."""
        state = _build()
        tc.start_innings(state)
        self.assertEqual(state["mode"], "threetc")
        # The inner view is a genuine CIPL state; the super-state is not.
        self.assertEqual(state["view"]["mode"], "cipl_approach")


class CardDataTests(unittest.TestCase):
    def test_team_lines_follow_batting_order(self):
        state = _build(bat_order=[2, 0, 1])
        tc.start_innings(state)
        lines = tc.team_lines(state)
        self.assertEqual([l["idx"] for l in lines], [2, 0, 1])
        self.assertTrue(lines[0]["is_batting"])
        self.assertFalse(lines[1]["is_batting"])

    def test_break_data_names_the_next_batting_team(self):
        state = _build()
        tc.start_innings(state)
        data = tc.innings_break_card_data(state)
        self.assertEqual(data["innings_no"], 1)
        self.assertEqual(data["total_innings"], 3)
        self.assertEqual(data["next_bat_name"], "Alpha")

    def test_break_data_after_the_last_innings_has_no_next_team(self):
        state = _build()
        _auto_play(state)
        data = tc.innings_break_card_data(state)
        self.assertIsNone(data["next_bat_idx"])
        self.assertIsNone(data["next_bat_name"])
        self.assertTrue(all(l["batted"] for l in data["lines"]))


class BowlingPoolTests(unittest.TestCase):
    """Each bowling captain keeps their own predictability history.

    ``cipl_match.approach_context`` prices a repeated bowling approach through
    ``bowl_repeat``/``last_bowl_approach``. Those live on the view, which the two
    bowling captains take turns owning, so the pools have to carry them: without
    that, one captain's pick resets the other's run and a captain inherits
    repetitions they never chose.
    """

    def test_each_bowling_captain_sees_only_their_own_repeat_run(self):
        state = _build(overs=6, seed=7)
        tc.start_innings(state)
        plan = {}                      # captain index → the approach they stick to
        seen = []                      # (captain, repeat they were shown, last pick)
        for _ in range(5):
            if tc.is_completed(state) or state["next_action"] != tc.A_PICK_BOWLER:
                break
            tc.set_bowling_team_for_current_over(state)
            view = state["view"]
            who = view["threetc"]["bowl_now"]
            plan.setdefault(who, "Attacking" if len(plan) == 0 else "Defensive")
            seen.append((who, int(view.get("bowl_repeat") or 0),
                         view.get("last_bowl_approach")))
            tc.play_over(state, cm.eligible_bowlers(view)[0],
                         "Balanced", plan[who])

        self.assertGreaterEqual(len(seen), 5, "need both captains twice over")
        # Every captain is only ever shown their own last pick, never the other's.
        for who, _run, last in seen:
            self.assertIn(last, (None, plan[who]),
                          f"captain {who} was shown {last!r}, which is the other "
                          f"captain's approach")
        # And their run climbs instead of being reset by the other captain's over.
        first = seen[0][0]
        runs = [run for who, run, _ in seen if who == first]
        self.assertEqual(runs, sorted(runs),
                         f"captain {first}'s repeat run went backwards: {runs}")
        self.assertGreater(max(runs), 0,
                           "sticking to one approach never built a repeat run")

    def test_a_pool_saved_before_the_fields_existed_still_loads(self):
        """An in-flight match saved by the previous build has no pooled run."""
        state = _build(overs=4, seed=11)
        tc.start_innings(state)
        view = state["view"]
        for pool in view["threetc"]["pools"].values():
            pool.pop("bowl_repeat", None)
            pool.pop("last_bowl_approach", None)
        tc._load_bowling_team(view, view["threetc"]["pair"][1])
        self.assertEqual(view["bowl_repeat"], 0)
        self.assertIsNone(view["last_bowl_approach"])


class RngIsolationTests(unittest.TestCase):
    """A 3TC over draws from its own stream and nobody else's.

    The engine binds a per-match ``SimRng`` through ``engine.match_random``.
    An earlier draft instead seeded and restored the process-wide ``random``,
    because two modules still drew from it directly
    (``engine/pressure_engine.py`` and ``services/sledging.py``). That worked
    only while one match was simulating: ``play_over`` runs in a worker thread,
    so concurrent matches could consume each other's entropy and either restore
    could clobber the other's progress. Both modules now draw through
    ``match_random``, and these tests hold that line.
    """

    @staticmethod
    def _one_over(state):
        tc.set_bowling_team_for_current_over(state)
        elig = cm.eligible_bowlers(state["view"])
        return tc.play_over(state, elig[0], "Balanced", "Balanced")

    def test_an_over_does_not_touch_the_process_wide_rng(self):
        import random as stdrandom

        state = _build(overs=2)
        tc.start_innings(state)
        stdrandom.seed(1234)
        before = stdrandom.getstate()
        for _ in range(2):
            if tc.is_completed(state) or state["next_action"] != tc.A_PICK_BOWLER:
                break
            self._one_over(state)
        self.assertEqual(
            before, stdrandom.getstate(),
            "a 3TC over moved the process-wide RNG: another match's stream, or "
            "any other part of the bot, would be repositioned by it")

    def test_the_process_wide_rng_does_not_change_the_result(self):
        """Same seed, different global entropy -> same match."""
        import random as stdrandom

        lines = []
        for consume in (0, 977):
            stdrandom.seed(42)
            for _ in range(consume):
                stdrandom.random()
            state = _build(overs=2, seed=20200718)
            _auto_play(state)
            lines.append(tc.team_lines(state))
        self.assertEqual(lines[0], lines[1])

    def test_two_matches_interleaved_do_not_disturb_each_other(self):
        """Over-for-over interleaving must read the same as playing alone.

        This is the concurrency case in miniature: the handler plays each over
        in a worker thread, so two live matches really do take turns inside one
        process.
        """
        def solo(seed):
            state = _build(overs=2, seed=seed)
            tc.start_innings(state)
            out = []
            while not tc.is_completed(state):
                if state["next_action"] != tc.A_PICK_BOWLER:
                    break
                out.append(self._one_over(state))
                if len(out) >= 4:
                    break
            return [o["over_runs"] for o in out], tc.team_lines(state)

        alone_a, lines_a = solo(111)
        alone_b, lines_b = solo(222)

        a = _build(overs=2, seed=111)
        b = _build(overs=2, seed=222)
        tc.start_innings(a)
        tc.start_innings(b)
        mixed_a, mixed_b = [], []
        for _ in range(4):
            if not tc.is_completed(a) and a["next_action"] == tc.A_PICK_BOWLER:
                mixed_a.append(self._one_over(a)["over_runs"])
            if not tc.is_completed(b) and b["next_action"] == tc.A_PICK_BOWLER:
                mixed_b.append(self._one_over(b)["over_runs"])

        self.assertEqual(alone_a, mixed_a, "match A changed when B played alongside")
        self.assertEqual(alone_b, mixed_b, "match B changed when A played alongside")
        # The runs are the headline; the scorecards catch a divergence that
        # happens to leave the over totals alone (a different wicket, a
        # different striker).
        self.assertEqual(lines_a, tc.team_lines(a),
                         "match A's scorecard changed when B played alongside")
        self.assertEqual(lines_b, tc.team_lines(b),
                         "match B's scorecard changed when A played alongside")
        self.assertTrue(any(alone_a), "the over totals were never collected")


if __name__ == "__main__":
    unittest.main()


class ResultWordingTests(unittest.TestCase):
    """The result line has to name what actually decided the match.

    ``compute_standings`` ranks on (most runs, fewest wickets, fewest balls), so
    two of the three orderings are settled below the run total — where
    "N runs clear" is 0 and explains nothing.
    """

    def _state(self, figures):
        """A completed match whose three teams finished on ``figures``.

        ``figures`` is ``(runs, wickets, balls)`` per team in Alpha/Bravo/
        Charlie order; the match is taken as played so only the result line is
        under test.
        """
        state = _build()
        for idx, (runs, wkts, balls) in enumerate(figures):
            team = state["teams"][idx]
            team.update({"batted": True, "bat_runs": runs, "bat_wickets": wkts,
                         "bat_balls": balls,
                         "bat_overs": f"{balls // 6}.{balls % 6}"})
        return tc._complete_match(state)

    def test_a_win_on_runs_reads_as_runs(self):
        state = self._state([(120, 4, 36), (99, 6, 36), (80, 8, 36)])
        self.assertEqual(state["winner_team_idx"], 0)
        self.assertIn("21 runs clear of Bravo", state["result_text"])

    def test_one_run_is_singular(self):
        state = self._state([(100, 4, 36), (99, 6, 36), (80, 8, 36)])
        self.assertIn("1 run clear of Bravo", state["result_text"])
        self.assertNotIn("1 runs", state["result_text"])

    def test_a_win_on_wickets_says_so(self):
        """Level on runs, so the margin is 0: "0 runs clear of Bravo" told the
        captains nothing about why they had lost."""
        state = self._state([(80, 2, 36), (80, 4, 36), (70, 5, 36)])
        self.assertEqual(state["winner_team_idx"], 0)
        text = state["result_text"]
        self.assertNotIn("0 run", text)
        self.assertIn("level with Bravo on 80", text)
        self.assertIn("wickets lost (2 to 4)", text)

    def test_a_win_on_balls_says_so(self):
        """Level on runs AND wickets: the balls used decided it."""
        state = self._state([(80, 3, 30), (80, 3, 36), (70, 5, 36)])
        self.assertEqual(state["winner_team_idx"], 0)
        text = state["result_text"]
        self.assertNotIn("0 run", text)
        self.assertIn("balls used (30 to 36)", text)

    def test_identical_figures_are_still_a_tie(self):
        """The tie test is unchanged: same runs, wickets and balls."""
        state = self._state([(80, 3, 36), (80, 3, 36), (70, 5, 36)])
        self.assertIsNone(state["winner_team_idx"])
        self.assertIn("Tied", state["result_text"])
        self.assertIn("Alpha", state["result_text"])
        self.assertIn("Bravo", state["result_text"])
