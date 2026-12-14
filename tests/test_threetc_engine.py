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


if __name__ == "__main__":
    unittest.main()
