"""HitFest 2.0 — Topic 36 highlights & replay (pure, no Telegram, no DB).

Every assertion exercises the committed-evidence contract: highlights are built
only from stored deliveries / round summaries / standings, and the replay reads
the stored ball log without re-simulating anything.
"""
import unittest
from unittest import mock

from services import hitfest_highlights as HL


def _six(seq, rnd=0, batter=0):
    return dict(outcome="6", runs=6, legal=True, round=rnd, seq=seq,
                batter=batter, shot="Slog", variation="Full", length="Full",
                source="manual")


def _ball(seq, outcome, runs, *, rnd=0, batter=0, legal=True, source="manual",
          card=None, raw_runs=None):
    d = dict(outcome=outcome, runs=runs, legal=legal, round=rnd, seq=seq,
             batter=batter, shot="Drive", variation="Good", length="Good",
             source=source)
    if card:
        d["card"] = card
    if raw_runs is not None:
        d["raw_runs"] = raw_runs
    return d


def _player(name, tg, total, *, wickets=0, sixes=0, balls=6, deliveries=None,
            rounds=None, trio=None):
    return dict(name=name, tg=tg, user=tg, runs=total, bonus=0, wickets=wickets,
                sixes=sixes, fours=0, balls=balls,
                deliveries=deliveries or [], rounds=rounds or [],
                trio=trio or [dict(name=name + " A"), dict(name=name + " B"),
                               dict(name=name + " C")])


def _state(players, *, overs=1, schedule=None, model="so-tactics-v4"):
    s = dict(players=players, overs=overs, mode="classic", round=0, model=model)
    if schedule is not None:
        s["schedule"] = schedule
    return s


class HighlightsTests(unittest.TestCase):

    def test_six_burst_and_perfect_36(self):
        deliveries = [_six(i) for i in range(6)]
        rounds = [dict(round=0, runs=36, wkts=0, extras=0,
                       bat=[dict(name="A", runs=36, balls=6, fours=0, sixes=6, out=False, how=None),
                            dict(name="B", runs=0, balls=0, fours=0, sixes=0, out=False, how=None)])]
        champ = _player("SHANKS", 1, 36, sixes=6, balls=6, deliveries=deliveries, rounds=rounds)
        other = _player("RIVAL", 2, 30, sixes=5, balls=6)
        reel = HL.highlights(_state([champ, other]))
        joined = " | ".join(reel)
        self.assertIn("SHANKS goes berserk — 6 consecutive sixes.", reel)
        self.assertIn("Perfect 36 — SHANKS hits six sixes.", reel)
        self.assertTrue(reel[-1].startswith("Champion crowned — SHANKS wins by 6 runs"))

    def test_consecutive_sixes_broken_by_a_dot(self):
        # 5 sixes, a dot, then one six → longest run is 5, not 6.
        deliveries = [_six(0), _six(1), _six(2), _six(3), _six(4),
                      _ball(5, "dot", 0), _six(6)]
        self.assertEqual(HL._max_consecutive_sixes(deliveries), 5)

    def test_extras_neither_extend_nor_break_a_burst(self):
        deliveries = [_six(0), _six(1), _ball(2, "wide", 1, legal=False), _six(2)]
        self.assertEqual(HL._max_consecutive_sixes(deliveries), 3)

    def test_both_wickets_lost_names_the_bowler(self):
        rounds = [dict(round=0, runs=4, wkts=2, extras=0,
                       bat=[dict(name="A", runs=4, balls=3, fours=1, sixes=0, out=True, how="b"),
                            dict(name="B", runs=0, balls=2, fours=0, sixes=0, out=True, how="b")])]
        p = _player("VICTIM", 1, 4, wickets=2, balls=5, rounds=rounds)
        win = _player("WINNER", 2, 40, balls=6)
        schedule = [dict(name="Bumrah")]
        reel = HL.highlights(_state([p, win], schedule=schedule))
        self.assertTrue(any("Bumrah strikes twice — VICTIM loses both wickets." == x for x in reel))

    def test_champion_margin_singular_run(self):
        reel = HL.highlights(_state([_player("A", 1, 37), _player("B", 2, 36)]))
        self.assertEqual(reel[-1], "Champion crowned — A wins by 1 run.")

    def test_tie_is_shared_not_a_false_champion(self):
        reel = HL.highlights(_state([_player("A", 1, 30, sixes=0),
                                     _player("B", 2, 30, sixes=0)]))
        self.assertTrue(reel[-1].startswith("Honours shared —"))

    def test_highlights_are_capped(self):
        players = []
        for i in range(12):
            rounds = [dict(round=0, runs=36, wkts=0, extras=0,
                           bat=[dict(name="X", runs=36, balls=6, fours=0, sixes=6, out=False, how=None)])]
            players.append(_player(f"M{i}", i + 1, 36 - i, sixes=6, balls=6,
                                   deliveries=[_six(j) for j in range(6)], rounds=rounds))
        reel = HL.highlights(_state(players), limit=HL.MAX_HIGHLIGHTS)
        self.assertLessEqual(len(reel), HL.MAX_HIGHLIGHTS)
        self.assertTrue(reel[-1].startswith("Champion crowned"))

    def test_empty_state_is_safe(self):
        self.assertEqual(HL.highlights(_state([])), [])


class ReplayTests(unittest.TestCase):

    def _battle(self):
        p1 = _player("A", 1, 20, deliveries=[_six(1), _ball(3, "4", 4), _ball(5, "dot", 0, rnd=1)])
        p2 = _player("B", 2, 12, deliveries=[_ball(2, "1", 1), _ball(4, "wicket", 0, legal=True)])
        return _state([p1, p2], overs=2, schedule=[dict(name="Bowler-R0"), dict(name="Bowler-R1")])

    def test_replay_balls_are_ordered_by_seq(self):
        rows = HL.replay_balls(self._battle())
        self.assertEqual([r["seq"] for r in rows], [1, 2, 3, 4, 5])
        self.assertEqual(len(rows), 5)

    def test_replay_rows_carry_batter_and_bowler_identity(self):
        rows = HL.replay_balls(self._battle())
        first = rows[0]
        self.assertEqual(first["batter"], "A A")          # trio[0] name
        self.assertEqual(first["bowler"], "Bowler-R0")
        last = rows[-1]
        self.assertEqual(last["round"], 1)
        self.assertEqual(last["bowler"], "Bowler-R1")

    def test_ball_line_renders_without_error(self):
        for r in HL.replay_balls(self._battle()):
            line = HL.ball_line(r)
            self.assertIsInstance(line, str)
            self.assertTrue(line)

    def test_replay_never_re_simulates(self):
        # Patching the ball engine to explode proves the replay path reads
        # committed evidence only and never resolves a delivery.
        with mock.patch("services.hitfest_ball.resolve",
                        side_effect=AssertionError("replay must not re-simulate")):
            state = self._battle()
            rows = HL.replay_balls(state)
            reel = HL.highlights(state)
        self.assertEqual(len(rows), 5)
        self.assertIsInstance(reel, list)


if __name__ == "__main__":
    unittest.main()
