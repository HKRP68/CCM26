"""The Test Championship: table, ladder, pair limit, rollover, final, honours."""

import os
import sys
import unittest
import unittest.mock
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import models as m
from handlers import mtc as boards
from services import mtc_honours as H, mtc_service as T, mtest_match as M

NOW = datetime(2026, 11, 20, 12)


def stat(runs=0, balls=0, out=False):
    return {"runs": runs, "balls": balls, "out": out}


def spell(wickets=0, runs=0, balls=0):
    return {"wickets": wickets, "runs": runs, "balls": balls}


def state_for(ids, winner=None, kind="runs", archive=(), fmt="mini", **extra):
    teams = [M.build_team(u, u, 1000 + u, f"Team {u}", [], code=f"T{u}") for u in ids]
    return {"fmt": fmt, "teams": teams, "archive": list(archive), "stadium": "Lord's",
            "result": {"kind": kind, "winner": winner, "margin": 5, "text": "x"}, **extra}


def innings(n, bat, batting, bowling):
    """``batting``/``bowling``: name -> figures, for one innings."""
    order = [{"roster_id": i, "name": k} for i, k in enumerate(batting)]
    attack = [{"roster_id": 50 + i, "name": k} for i, k in enumerate(bowling)]
    return {"n": n, "bat": bat, "bowl": 1 - bat, "batting_order": order, "bowl_xi": attack,
            "bat_stats": {str(i): v for i, v in enumerate(batting.values())},
            "bowl_stats": {str(50 + i): v for i, v in enumerate(bowling.values())}}


class Case(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        m.Base.metadata.create_all(engine)
        self.s = sessionmaker(bind=engine)()
        self.addCleanup(engine.dispose)
        self.addCleanup(self.s.close)
        for i in range(1, 9):
            self.s.add(m.User(id=i, telegram_id=1000 + i, first_name=f"U{i}"))
        self.s.commit()
        self.when = NOW

    def play(self, one, two, winner=None, kind=None, when=None, **extra):
        """Settle one Test. ``winner`` is 0, 1 or None."""
        kind = kind or ("drawn" if winner is None else "runs")
        # Spread out, so the daily pair limit only bites where a test wants it.
        self.when = when or self.when + timedelta(hours=9)
        match = m.Match(user1_id=one, user2_id=two, status="completed", match_type="mtest",
                        overs=10, winner_id=None if winner is None else (one, two)[winner],
                        end_reason="completed", completed_at=self.when)
        self.s.add(match)
        self.s.flush()
        return match, T.settle(self.s, match, state_for((one, two), winner, kind, **extra),
                               now=self.when)

    def table(self, key="2026-11"):
        return T.table(self.s, key)


class Table(Case):
    def test_points(self):
        self.play(1, 2, 0)
        self.play(1, 2)
        self.play(1, 2, None, "tie")
        rows = {r["user_id"]: r for r in self.table()}
        self.assertEqual((rows[1]["points"], rows[2]["points"]), (12 + 4 + 6, 4 + 6))
        self.assertEqual((rows[1]["won"], rows[1]["drawn"], rows[1]["tied"], rows[2]["lost"]),
                         (1, 1, 1, 1))
        self.assertEqual(rows[1]["pct"], 61.1)

    def test_ranked_by_percentage_and_qualified_first(self):
        for other in (3, 4, 5, 6, 7):
            self.play(1, other, 0)                       # 5 from 5: 100%
        for other in (3, 4, 5, 6, 7, 3, 4):
            self.play(2, other, 0)
        for other in (5, 6):
            self.play(2, other, 1)                       # more wins, lower share
        self.play(8, 7, 0)                               # 100% from one match
        rows = self.table()
        self.assertEqual([r["user_id"] for r in rows[:2]], [1, 2])
        lone = next(r for r in rows if r["user_id"] == 8)
        self.assertFalse(lone["qualified"])
        self.assertGreater(rows.index(lone), 1)

    def test_pair_limit(self):
        for hour in range(3):
            _, out = self.play(1, 2, 0, when=NOW + timedelta(hours=hour))
            self.assertTrue(out["rated"])
        _, out = self.play(2, 1, 0, when=NOW + timedelta(hours=4))
        self.assertFalse(out["rated"])
        self.assertIn("3 rated Tests", out["reason"])
        self.assertEqual({r["played"] for r in self.table()}, {3})
        _, out = self.play(1, 2, 0, when=NOW + timedelta(hours=30))
        self.assertTrue(out["rated"])

    def test_unranked_match_leaves_no_trace(self):
        _, out = self.play(1, 2, 0, unranked_reason="too far apart", stats_disabled=True)
        self.assertFalse(out["rated"])
        self.assertIsNone(out["rewards"])
        self.assertEqual(self.table(), [])
        self.assertIsNone(T.ladder_row(self.s, 1, "2026-11"))

    def test_early_concession_only_hurts_the_quitter(self):
        self.play(1, 2, 1, "forfeit")
        rows = {r["user_id"]: r for r in self.table()}
        self.assertEqual(list(rows), [1])
        self.assertLess(T.ladder_row(self.s, 1, T.live_key()).rating, 1000)
        self.assertEqual(T.ladder_row(self.s, 2, T.live_key()).rating, 1000)

    def test_ladder_moves_apart_from_the_main_rank(self):
        _, out = self.play(1, 2, 0)
        self.assertGreater(out["players"]["1"]["delta"], 0)
        self.assertLess(out["players"]["2"]["delta"], 0)
        self.assertEqual(self.s.query(m.RankedRating).count(), 0)
        self.assertEqual(self.s.query(m.PlayerGameStats).count(), 0)

    def test_ladder_soft_resets(self):
        self.play(1, 2, 0)
        row = T.ladder_row(self.s, 1, T.live_key())
        row.rating, row.season_key = 1200, "2020-01"
        self.assertEqual(T.ladder_row(self.s, 1, T.live_key()).rating, 1100)
        self.assertEqual(row.played, 0)


class GrandFinal(Case):
    def season(self, qualified=2):
        for uid in range(1, 1 + qualified):
            for other in (4, 5, 6, 7, 8):
                self.play(uid, other, 0 if uid == 1 or other != 8 else 1)
        return T.roll(self.s, datetime(2026, 12, 1, 1))

    def final(self, winner, kind="runs"):
        season = T.get_season(self.s, "2026-11")
        match = m.Match(user1_id=1, user2_id=2, status="active", match_type="mtest", overs=40)
        self.s.add(match)
        self.s.flush()
        with unittest.mock.patch.object(T, "datetime", wraps=datetime) as clock:
            clock.utcnow.return_value = datetime(2026, 12, 3)
            T.bind_final(self.s, "2026-11", match)
        match.status, match.end_reason = "completed", "completed"
        match.winner_id = None if winner is None else (1, 2)[winner]
        out = T.settle(self.s, match, state_for((1, 2), winner, kind, mtc_final="2026-11"),
                       now=datetime(2026, 12, 3))
        return season, out

    def test_top_two_meet(self):
        finals = self.season()
        self.assertEqual([(f.leader_id, f.runner_up_id, f.status) for f in finals],
                         [(1, 2, "final")])
        self.assertEqual(finals[0].final_deadline, datetime(2026, 12, 8, 1))
        self.assertEqual(T.roll(self.s, datetime(2026, 12, 1, 2)), [])       # only once
        self.assertEqual(self.s.query(m.NewsArticle).count(), 1)
        for uid, expected in ((1, True), (2, True), (3, False)):
            found = T.pending_final(self.s, uid, now=datetime(2026, 12, 2))
            self.assertEqual(bool(found), expected)

    def test_finalists_are_told_once(self):
        self.season()                    # closed by a table view, not by the job
        self.assertEqual([f.season_key for f in T.unannounced_finals(self.s)], ["2026-11"])
        self.assertEqual(T.unannounced_finals(self.s), [])

    def test_runner_up_must_win(self):
        self.season()
        season, out = self.final(1)
        self.assertEqual((season.champion_id, season.decided_by, season.status), (2, "final", "done"))
        self.assertIn("wins the 2026-11 Test Mace", out["mace"])
        # The final is played in December but moves neither month's table.
        self.assertEqual(T.table(self.s, "2026-12"), [])
        self.assertEqual(self.table()[0]["played"], 5)

    def test_drawn_final_keeps_the_mace_with_the_leader(self):
        self.season()
        season, _ = self.final(None, "drawn")
        self.assertEqual((season.champion_id, season.decided_by), (1, "table"))

    def test_unplayed_final_expires(self):
        self.season()
        T.roll(self.s, datetime(2026, 12, 7))
        season = T.get_season(self.s, "2026-11")
        self.assertEqual(season.status, "final")
        T.roll(self.s, datetime(2026, 12, 8, 2))
        self.assertEqual((season.champion_id, season.status), (1, "done"))
        T.roll(self.s, datetime(2026, 12, 9))
        self.assertEqual(self.s.query(m.NewsArticle).count(), 2)

    def test_a_final_in_progress_is_not_cut_off(self):
        self.season()
        season = T.get_season(self.s, "2026-11")
        match = m.Match(user1_id=1, user2_id=2, status="active", match_type="mtest", overs=40)
        self.s.add(match)
        self.s.flush()
        season.final_match_id = match.id
        T.roll(self.s, datetime(2026, 12, 8, 2))
        self.assertEqual(season.status, "final")
        T.roll(self.s, datetime(2026, 12, 10))
        self.assertEqual(season.status, "done")

    def test_only_the_finalists_can_play_it(self):
        self.season()
        match = m.Match(user1_id=1, user2_id=3, status="active", match_type="mtest", overs=40)
        self.s.add(match)
        self.s.flush()
        with self.assertRaises(ValueError):
            T.bind_final(self.s, "2026-11", match)

    def test_one_qualifier_takes_it_and_none_leaves_it_open(self):
        self.assertEqual(self.season(qualified=1), [])
        self.assertEqual(T.get_season(self.s, "2026-11").champion_id, 1)
        self.play(3, 4, 0, when=datetime(2026, 12, 5))
        T.roll(self.s, datetime(2027, 1, 1))
        december = T.get_season(self.s, "2026-12")
        self.assertEqual((december.champion_id, december.status), (None, "done"))

    def test_champions_board(self):
        self.season()
        self.final(1)
        self.assertIn("November 2026", boards.render_champions(self.s))


class Stats(Case):
    def archive(self):
        return [innings(1, 0, {"Root": stat(41, 20, True), "Pope": stat(9, 10)},
                        {"Lyon": spell(2, 30, 12)}),
                innings(2, 1, {"Head": stat(105, 40), "Carey": stat()},
                        {"Wood": spell(5, 20, 12)}),
                innings(3, 0, {"Root": stat(20, 15), "Pope": stat(0, 1, True)},
                        {"Lyon": spell(4, 11, 12)})]

    def test_player_career(self):
        self.play(1, 2, 1, archive=self.archive())
        root = T.player_career(self.s, "roo")
        self.assertEqual((root["runs"], root["innings"], root["not_outs"], root["high"],
                          root["average"]), (61, 2, 1, "41", 61.0))
        lyon = T.player_career(self.s, "Lyon")
        self.assertEqual((lyon["wickets"], lyon["best"], lyon["match_best"]), (6, "4/11", "6/41"))
        self.assertEqual(T.player_career(self.s, "Head")["hundreds"], 1)
        self.assertIsNone(T.player_career(self.s, "Carey"))      # did not bat
        self.assertIsNone(T.player_career(self.s, "%"))
        self.assertEqual(T.leaders(self.s, "runs")[0], ("Head", 105))
        self.assertEqual(T.leaders(self.s, "wickets", "2020-01"), [])

    def test_honours(self):
        _, out = self.play(1, 2, 1, archive=self.archive())
        self.assertEqual(len(out["honours"]), 4)        # 41, 105*, 5/20 and 4/11
        bat = H.board(self.s, "Lord's", "bat")
        self.assertEqual([(h.player_name, H.figures(h), h.gold) for h in bat],
                         [("Head", "105* (40)", True), ("Root", "41 (20)", False)])
        self.assertEqual([h.gold for h in H.board(self.s, "Lord's", "bowl")], [True, False])
        self.assertEqual(H.find_ground(self.s, "lord"), "Lord's")
        T.roll(self.s, datetime(2027, 3, 1))
        self.assertEqual(H.grounds(self.s), [("Lord's", 4)])

    def test_the_boards_name_every_mark(self):
        self.assertIn("Mini 40 runs or 4 wickets · Major 75 runs or 4 wickets · "
                      "Grand and Classic 100 runs or 5 wickets", boards.render_grounds(self.s))

    def test_unrated_matches_earn_no_honours(self):
        _, out = self.play(1, 2, 1, archive=self.archive(), unranked_reason="x")
        self.assertEqual((out["honours"], H.grounds(self.s)), ([], []))

    def test_a_match_settles_once(self):
        from sqlalchemy.exc import IntegrityError
        match, _ = self.play(1, 2, 1, archive=self.archive())
        with self.assertRaises(IntegrityError):
            T.settle(self.s, match, state_for((1, 2), 1), now=NOW)

    def test_boards_render(self):
        me = self.s.get(m.User, 1)
        for text in (boards.render_table(self.s, me), boards.render_rank(self.s, me),
                     boards.render_leaders(self.s), boards.render_grounds(self.s),
                     boards.render_champions(self.s), boards.render_player(self.s, "<b>")):
            self.assertTrue(text)
        self.play(1, 2, 1, when=datetime.utcnow(), archive=self.archive())
        table = boards.render_table(self.s, me)
        self.assertIn("4 more matches to qualify", table)
        self.assertIn("You:", boards.render_rank(self.s, me))
        self.assertIn("5/20", boards.render_ground(self.s, "Lord"))
        self.assertIn("61 runs", boards.render_player(self.s, "Root"))


if __name__ == "__main__":
    unittest.main()
