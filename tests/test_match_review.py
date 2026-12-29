"""The review after a match is told from what happened, so it changes with every match."""
import json
import os
import random
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tour_fixture  # noqa: E402
from _stats_hub_world import play  # noqa: E402

from services import match_review as R  # noqa: E402


def ball(team="Bravo", foe="Alpha", innings=1, over=1, phase="powerplay", runs=1, wicket=False, bowler="Quick", batter="Opener", legal=True, style="Fast", drop=False):
    return dict(team=team, opponent=foe, innings=innings, over=over, phase=phase, team_runs=runs, bat_runs=runs, faced=1, legal=legal, conceded=runs, wicket=wicket,
                bowler_wicket=wicket, bowler=bowler, batter=batter, bowler_style=style, dropped_catch=drop)


def innings(team, foe, number, plan=None):
    """20 overs of 8 runs each, one wicket every five; ``plan`` changes an over: ``{over: (runs by ball, wickets, bowler)}``."""
    out = []
    for over in range(1, 21):
        phase = "powerplay" if over <= 6 else "middle" if over <= 15 else "death"
        runs, falls, bowler = (plan or {}).get(over, ([1, 2, 1, 2, 1, 1], int(over % 5 == 0), "ABCDE"[over % 5]))
        out += [ball(team, foe, number, over, phase, r, i < falls, f"{foe} {bowler}", f"{team} {i % 2}") for i, r in enumerate(runs)]
    return out


def game(first=None, second=None, stands=(), fielding=(), lines=()):
    balls = innings("Bravo", "Alpha", 1, first) + innings("Alpha", "Bravo", 2, second)
    return SimpleNamespace(balls=balls, stands=list(stands), fielding=list(fielding), ball_format="T20", lines=[dict(record_detail=dict(overs=20)), *lines])


QUIET, DEAR = ([0, 1, 0, 1, 0, 1], 1, "Star"), ([6, 4, 6, 2, 4, 1], 0, "Dear")


class Findings(unittest.TestCase):
    def test_what_is_told_follows_what_happened(self):
        death = R.review(game(first={17: QUIET, 19: QUIET, 20: QUIET}), "Alpha", True)
        early = R.review(game(first={1: QUIET, 3: QUIET, 5: QUIET}), "Alpha", True)
        self.assertIn("bowl_death", [b["key"] for b in death["best"]])
        self.assertNotIn("bowl_powerplay", [b["key"] for b in death["best"]])
        self.assertIn("Alpha Star", death["summary"])
        self.assertIn("bowl_powerplay", [b["key"] for b in early["best"]])
        self.assertNotIn("bowl_death", [b["key"] for b in early["best"]])

    def test_a_bad_last_part_costs_and_says_what_to_try(self):
        bad = R.review(game(first={17: DEAR, 18: ([6, 6, 4, 0, 4, 1], 0, "Dear"), 20: DEAR}), "Alpha", False)
        first = bad["improve"][0]
        self.assertEqual(first["key"], "bowl_death")
        self.assertIn("Alpha Dear went for 67 off 18 balls", first["detail"])
        self.assertIn("Keep two overs of your best bowler for the end.", first["detail"])
        self.assertLess(bad["score"], 50)

    def test_the_same_weakness_twice_is_said(self):
        match = game(first={17: DEAR, 18: DEAR, 20: DEAR})
        self.assertIn(", again.", R.review(match, "Alpha", False, last_improve=("bowl_death",))["improve"][0]["detail"])
        self.assertNotIn("again", R.review(match, "Alpha", False)["improve"][0]["detail"])

    def test_what_led_last_time_steps_back_for_something_nearly_as_strong(self):
        rows = [R.Point("a", "A", 12, "a"), R.Point("b", "B", 10, "b"), R.Point("c", "C", 2.6, "c")]
        self.assertEqual([p.key for p in R._pick(rows, True, ("a",))], ["b", "a", "c"])
        rows[1].runs = 4
        self.assertEqual(R._pick(rows, True, ("a",))[0].key, "a")

    def test_a_stand_a_collapse_and_dropped_catches(self):
        stand = [dict(team="Alpha", names=["Kai", "Sam"], runs=96, balls=54)]
        good = R.points(game(stands=stand), "Alpha", True)
        self.assertIn("Kai and Sam put on 96 off 54", [p.text for p in good])
        self.assertIn("Kai and Sam were allowed to add 96 off 54", [p.text for p in R.points(game(stands=stand), "Bravo", False)])
        fell = R.points(game(second={8: ([0, 0, 0, 1, 0, 0], 3, "Star")}), "Alpha", False)
        self.assertIn("collapse", [p.key for p in fell])
        match = game()
        for b in match.balls[:3]:
            b["dropped_catch"] = True
        self.assertIn("3 catches went down, one off Bravo 0", [p.text for p in R.points(match, "Alpha", False)])

    def test_the_impact_player(self):
        used = dict(match_evidence=dict(impact_players=[dict(user_id=1, in_roster_id=9)]), team_name="Alpha", user_id=1)
        came = lambda **k: dict(user_id=1, roster_id=9, name="Robin", team_name="Alpha", **k)
        good = R.points(game(lines=[used, came(batted=True, bat_runs=41, bat_balls=19)]), "Alpha", True)
        self.assertIn("Robin came in and made it count: 41 off 19", [p.text for p in good])
        idle = R.points(game(lines=[used, came()]), "Alpha", True)
        self.assertIn("Robin came in but neither batted nor bowled", [p.text for p in idle])
        self.assertNotIn("impact", [p.key for p in R.points(game(lines=[used, came()]), "Bravo", True)])

    def test_nothing_without_deliveries(self):
        self.assertIsNone(R.review(SimpleNamespace(balls=[], stands=[], fielding=[], ball_format=None, lines=[]), "Alpha", True))

    def test_a_season_of_matches_is_not_all_the_same(self):
        from services import tournament_service as TS
        from services.stats_hub import book
        def squad(base, name):
            return [dict(roster_id=base + k, player_id=base + k, name=f"{name} {chr(65 + k)}", bat=88 - 5 * k, bowl=80 if k > 4 else 30, style="Off Spin" if k % 2 else "Fast",
                         role="Batsman" if k < 5 else "All-rounder" if k < 7 else "Bowler") for k in range(11)]
        won, lost, best, plain = [], [], set(), book._plain
        book._plain = lambda fixture: {}
        try:
            for seed in range(40):
                rng = random.Random(seed)
                state, c = play(rng, squad(1, "Alp"), squad(101, "Bra"), 1, 2, "Alpha", "Bravo", rng.uniform(.9, 1.1), rng.uniform(.9, 1.1), True)
                fixture = SimpleNamespace(id=seed, match_id=seed, match_no=1, round_no=1, stage="league", completed_at=None, team1_id=1, team2_id=2, winner_team_id=1 if c[0] > c[3] else 2,
                                          result_type="win", result_text="", venue="", home_team_id=1, pitch_type="Flat", inn1_runs=c[0], inn1_wickets=c[1], inn1_balls=c[2], inn2_runs=c[3],
                                          inn2_wickets=c[4], inn2_balls=c[5], is_simulated=False, scorecard_json=json.dumps(TS._collect_player_lines(dict(state, pitch_type="Flat"))))
                match = book._match(fixture, {1: dict(id=1, name="Alpha"), 2: dict(id=2, name="Bravo")})
                for team, name in ((1, "Alpha"), (2, "Bravo")):
                    made = R.review(match, name, fixture.winner_team_id == team)
                    self.assertEqual(made, R.review(match, name, fixture.winner_team_id == team))
                    (won if fixture.winner_team_id == team else lost).append(made["score"])
                    best |= {made["best"][0]["key"]} if made["best"] else set()
        finally:
            book._plain = plain
        self.assertGreaterEqual(len(best), 7)
        self.assertGreater(sum(won) / 40, 65)
        self.assertLess(sum(lost) / 40, 50)
        self.assertGreater(max(won) - min(won), 20)
        self.assertLess(sum(s >= 95 for s in won), 4)


def setUpModule():
    _tour_fixture.setup_module_db()


def tearDownModule():
    _tour_fixture.teardown_module_db()


class Saved(_tour_fixture.FourTeamCase):
    def test_a_played_match_is_reviewed_from_its_scorecard_and_shown_in_the_club(self):
        from datetime import datetime
        from models import CaptainDecisionReview, TournamentDynamicsConfig, TournamentTeam
        from services import captain_review as cr, tournament_dynamics_config as tdc, tournament_service as TS
        from services.stats_hub import club
        s = self.session
        row = s.query(TournamentDynamicsConfig).first() or TournamentDynamicsConfig()
        row.enabled = True; s.add(row); self.tour.dynamics_enabled = True; tdc.invalidate_cache()
        self.addCleanup(tdc.invalidate_cache)
        fx = self.fixtures(1)[0]
        one, two = s.get(TournamentTeam, fx.team1_id), s.get(TournamentTeam, fx.team2_id)
        squad = lambda base, name: [dict(roster_id=base + k, player_id=base + k, name=f"{name}{chr(65 + k)}", bat=80, bowl=80 if k > 4 else 30, style="Fast", role="Bowler" if k > 4 else "Batsman") for k in range(11)]
        state, c = play(random.Random(3), squad(1, "P"), squad(101, "Q"), 1, 2, one.name, two.name, 1.1, .9, True)
        fx.status, fx.match_id, fx.completed_at, fx.result_type = "completed", 8901, datetime.utcnow(), "win"
        fx.winner_team_id = one.id if c[0] > c[3] else two.id
        fx.inn1_runs, fx.inn1_wickets, fx.inn1_balls, fx.inn2_runs, fx.inn2_wickets, fx.inn2_balls = c
        fx.scorecard_json = json.dumps(TS._collect_player_lines(dict(state, pitch_type="Flat")))
        s.flush()
        state["decision_log"] = [dict(kind="bowler", actor_tg=one.owner_tg_id, innings=2, over=18, phase="death", wickets=3, team_name=one.name, bowler_rating=85, bowler_category="Bowler")]
        cr.persist_reviews(s, state, fx); s.commit()
        saved = s.query(CaptainDecisionReview).filter_by(source_match_id=8901, tournament_team_id=one.id).one()
        self.assertTrue(json.loads(saved.best_json) or json.loads(saved.improve_json))
        self.assertTrue(all(r["key"] and r["detail"] for r in json.loads(saved.best_json)))
        self.assertNotIn("Death-overs bowling.", saved.summary_text)
        shown = club._review(saved)
        self.assertEqual(shown["score"], saved.score)
        self.assertTrue(shown["best"] or shown["improve"])
        # Nobody made a call for the other side: still no score, as before.
        self.assertFalse(s.query(CaptainDecisionReview).filter_by(source_match_id=8901, tournament_team_id=two.id).one().evidence_available)
        from handlers.cipl_play import _captain_review_card_line
        self.assertIn(f"{saved.score}/100", _captain_review_card_line(s, fx))


class FansOfASeason(_tour_fixture.FourTeamCase):
    """Every team begins every season with 40,000 fans, and its matches move that number."""

    def setUp(self):
        super().setUp()
        from models import ClubProfile, TournamentDynamicsConfig
        from services import tournament_dynamics as TD, tournament_dynamics_config as tdc
        row = self.session.query(TournamentDynamicsConfig).first() or TournamentDynamicsConfig()
        row.enabled = True; self.session.add(row); self.tour.dynamics_enabled = True; tdc.invalidate_cache()
        self.addCleanup(tdc.invalidate_cache)
        self.TD, self.team = TD, self.team_row()
        self.key = TD.club_key_for_tteam(self.team)
        TD.get_or_create_club(self.session, self.key, kind="challenge") if not self.session.query(ClubProfile).filter_by(club_key=self.key).first() else None
        self.session.commit()

    def team_row(self):
        from models import TournamentTeam
        return self.session.query(TournamentTeam).filter_by(tournament_id=self.tour.id).order_by(TournamentTeam.id).first()

    def play(self, tid, *results):
        from models import ClubLedger
        for i, rt in enumerate(results):
            self.session.add(ClubLedger(club_key=self.key, source_match_id=tid * 1000 + i, tournament_id=tid, version=2, facts_json=json.dumps(dict(result_type=rt, stage="league"))))
            self.session.flush()
        self.TD.recompute_club(self.session, self.key); self.session.commit()

    def test_forty_thousand_before_the_first_match_whatever_an_older_season_did(self):
        fans = lambda: self.TD.club_fans(self.session, self.team)
        self.assertEqual(fans(), 40_000)
        self.play(self.tour.id + 500, "win", "win", "win")      # another season of the same club
        self.assertEqual(fans(), 40_000)
        self.play(self.tour.id, "win")
        first = fans()
        self.assertTrue(45_000 < first < 50_000, first)
        self.play(self.tour.id + 1, "loss")
        self.assertEqual(fans(), first)

    def test_losing_costs_less_each_time_and_a_floor_stays(self):
        self.play(self.tour.id, *["loss"] * 28)
        low = self.TD.club_fans(self.session, self.team)
        self.assertTrue(20_000 <= low < 21_000, low)
        fc = self.TD.get_config(self.session)["fans"]
        at = [self.TD._fans_from_points(-15 * n, fc) for n in range(4)]
        self.assertGreater(at[0] - at[1], at[1] - at[2])

    def test_the_moves_add_up_to_the_total(self):
        from models import ClubLedger, ClubProfile
        self.play(self.tour.id, "win", "loss", "loss", "loss", "win", "win", "tie")
        rows = self.session.query(ClubLedger).filter_by(club_key=self.key, tournament_id=self.tour.id).all()
        club = self.session.query(ClubProfile).filter_by(club_key=self.key).one()
        self.assertEqual(40_000 + sum(r.fan_delta for r in rows), club.fans)
        self.assertEqual(self.TD.club_fans(self.session, self.team), club.fans)


if __name__ == "__main__":
    unittest.main()
