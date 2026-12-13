"""Round-by-round schedules, simulated fixtures and self-seeding playoffs.

What these pin down:

  • a generated league opens one round at a time: Round 2 can't be found,
    reserved or shown until every Round 1 fixture is completed
  • a fixture with ``round_no`` 0 and knockout fixtures are never round-locked
  • /tsim's service settles a fixture for team 1, team 2 or at random, with a
    score line that fits the overs and agrees with the winner
  • a fixture in a later round can't be simulated early
  • the last league result seeds the playoff bracket on its own — and does
    nothing when the tournament has no playoffs configured
"""

import itertools
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _module_swap  # noqa: E402  (sibling helper; see its docstring)

_TG = itertools.count(880_001)

_PREV_DATABASE_URL = None
_SAVED_MODULES = {}
_TMP = None
_ENGINE = None
_MODULE_NAMES = ("database", "models", "config",
                 "services.tournament_service", "services.cl_tournament_view",
                 "services.cl_tournament_rich",
                 "services.league_schedule_service", "services.knockout_service")


def setUpModule():
    global _PREV_DATABASE_URL, _SAVED_MODULES, _TMP, _ENGINE

    _PREV_DATABASE_URL = os.environ.get("DATABASE_URL")
    _SAVED_MODULES = _module_swap.save(_MODULE_NAMES)
    _module_swap.unload(_MODULE_NAMES)

    _TMP = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    _TMP.close()
    os.environ["DATABASE_URL"] = f"sqlite:///{_TMP.name}"

    from database import Base, engine
    import models  # noqa: F401  (registers the tables on Base)

    _ENGINE = engine
    Base.metadata.create_all(bind=engine)


def tearDownModule():
    try:
        _ENGINE.dispose()
    except Exception:
        pass
    if _PREV_DATABASE_URL is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = _PREV_DATABASE_URL
    _module_swap.restore(_SAVED_MODULES)
    try:
        os.unlink(_TMP.name)
    except OSError:
        pass


class RoundCase(unittest.TestCase):
    """Four teams, single round-robin (3 rounds of 2), schedule generated."""

    KNOCKOUT = "top4_sf"

    def setUp(self):
        from database import get_session
        from models import (ChallengeMode, ChallengeLeague, ChallengeTeam,
                            Tournament, TournamentTeam)
        from services import tournament_service, league_schedule_service

        self.session = get_session()
        self.ts = tournament_service
        self.lss = league_schedule_service

        mode = ChallengeMode(name=f"Mode {next(_TG)}")
        self.session.add(mode)
        self.session.flush()
        league = ChallengeLeague(mode_id=mode.id, name=f"League {next(_TG)}",
                                 short_code="RND")
        self.session.add(league)
        self.session.flush()
        self.tour = Tournament(
            name="Round Cup", league_id=league.id, league_name=league.name,
            kind="challenge", status="active", league_format="single_rr",
            overs=20, max_teams=8, knockout_type=self.KNOCKOUT)
        self.session.add(self.tour)
        self.session.flush()
        self.teams = {}
        for i, name in enumerate(("Alpha", "Bravo", "Charlie", "Delta")):
            ct = ChallengeTeam(league_id=league.id, name=name, sort_order=i)
            self.session.add(ct)
            self.session.flush()
            tt = TournamentTeam(tournament_id=self.tour.id,
                                challenge_team_id=ct.id, name=name, sort_order=i)
            self.session.add(tt)
            self.session.flush()
            self.teams[name] = tt
        self.lss.generate_schedule(self.session, self.tour.id)
        self.session.commit()

    def tearDown(self):
        self.session.rollback()
        self.session.close()

    def fixtures(self, round_no=None, stage="league"):
        from models import TournamentMatch
        q = (self.session.query(TournamentMatch)
             .filter_by(tournament_id=self.tour.id, stage=stage))
        if round_no is not None:
            q = q.filter_by(round_no=round_no)
        return q.order_by(TournamentMatch.match_no).all()

    def finish_round(self, round_no):
        last = None
        for fx in self.fixtures(round_no):
            if fx.status != "completed":
                last = self.ts.simulate_fixture(self.session, fx.id, "1")
        self.session.commit()
        return last


class RoundLockTests(RoundCase):
    def test_round_one_is_open_first(self):
        self.assertEqual(self.lss.current_round(self.session, self.tour.id), 1)
        progress = self.lss.round_progress(self.session, self.tour.id)
        self.assertEqual((progress["round"], progress["rounds"],
                          progress["played"], progress["total"]), (1, 3, 0, 2))

    def test_a_later_round_cannot_be_found_or_reserved(self):
        later = self.fixtures(2)[0]
        a, b = later.team1_id, later.team2_id
        self.assertIsNone(self.lss.find_open_fixture(self.session, self.tour.id, a, b))
        self.assertIsNone(self.lss.reserve_fixture(self.session, self.tour.id, a, b))
        self.assertNotIn(b, self.lss.remaining_opponents(self.session, self.tour.id, a))
        self.assertIsNotNone(
            self.lss.find_open_fixture(self.session, self.tour.id, a, b,
                                       include_locked=True))
        msg = self.lss.round_lock_message(self.session, self.tour.id, a, b)
        self.assertIn("Round 2", msg)
        self.assertIn("Round 1", msg)

    def test_finishing_a_round_opens_the_next(self):
        last = self.finish_round(1)
        self.assertEqual(self.lss.current_round(self.session, self.tour.id), 2)
        later = self.fixtures(2)[0]
        self.assertIsNotNone(self.lss.find_open_fixture(
            self.session, self.tour.id, later.team1_id, later.team2_id))
        self.assertIn("Round 2 is now open", self.ts.schedule_news(self.session, last))

    def test_a_round_zero_fixture_is_never_locked(self):
        extra = self.lss.add_fixture(self.session, self.tour.id,
                                     self.teams["Alpha"].id, self.teams["Bravo"].id)
        self.assertTrue(self.lss.fixture_in_open_round(self.session, extra))

    def test_the_fixture_list_shows_only_the_open_round(self):
        from services import cl_tournament_view as ctv
        text = ctv.render_fixtures(self.session, self.tour)
        self.assertIn("Round 1 of 3", text)
        self.assertEqual(text.count("⚪"), 2)
        self.assertIn("🔒 4 matches in later rounds", text)

    def test_a_live_fixture_in_a_closed_round_is_still_recordable(self):
        # A match reserved in Round 1 is recorded even if an admin settles the
        # rest of the round meanwhile: the result lookup ignores the lock.
        fx = self.fixtures(1)[0]
        self.lss.reserve_fixture(self.session, self.tour.id, fx.team1_id, fx.team2_id)
        self.assertEqual(self.ts._find_open_fixture(
            self.session, self.tour.id, fx.team1_id, fx.team2_id).id, fx.id)


class AllAtOnceTests(RoundCase):
    """``fixtures_all_at_once``: every fixture shown and playable, no lock."""

    def setUp(self):
        super().setUp()
        self.tour.fixtures_all_at_once = True
        self.session.commit()

    def test_a_later_round_can_be_found_and_reserved(self):
        later = self.fixtures(3)[0]
        a, b = later.team1_id, later.team2_id
        self.assertIsNotNone(self.lss.find_open_fixture(
            self.session, self.tour.id, a, b))
        self.assertIn(b, self.lss.remaining_opponents(self.session, self.tour.id, a))
        self.assertIsNone(self.lss.round_lock_message(
            self.session, self.tour.id, a, b))
        self.assertTrue(self.lss.fixture_in_open_round(self.session, later))
        self.assertIsNotNone(self.lss.reserve_fixture(
            self.session, self.tour.id, a, b))

    def test_a_later_round_can_be_simulated(self):
        self.ts.simulate_fixture(self.session, self.fixtures(3)[0].id, "1")

    def test_the_fixture_list_shows_every_fixture(self):
        from services import cl_tournament_view as ctv
        text = ctv.render_fixtures(self.session, self.tour)
        self.assertEqual(text.count("⚪"), 6)
        self.assertNotIn("🔒", text)
        self.assertNotIn("Round 1 of 3", text)
        self.assertIn("Full schedule", text)

    def test_no_round_opened_news(self):
        last = self.finish_round(1)
        self.assertNotIn("now open", self.ts.schedule_news(self.session, last))

    def test_switching_back_restores_the_round_lock(self):
        self.tour.fixtures_all_at_once = False
        self.session.commit()
        later = self.fixtures(2)[0]
        self.assertIsNone(self.lss.find_open_fixture(
            self.session, self.tour.id, later.team1_id, later.team2_id))


class SimulateTests(RoundCase):
    def test_each_outcome_picks_the_right_winner(self):
        a, b = self.fixtures(1)
        self.ts.simulate_fixture(self.session, a.id, "1")
        self.ts.simulate_fixture(self.session, b.id, "2")
        self.assertEqual(a.winner_team_id, a.team1_id)
        self.assertEqual(b.winner_team_id, b.team2_id)
        self.assertGreater(a.inn1_runs, a.inn2_runs)
        self.assertGreater(b.inn2_runs, b.inn1_runs)
        for fx in (a, b):
            self.assertEqual(fx.status, "completed")
            self.assertIn("(simulated)", fx.result_text)
            self.assertLessEqual(fx.inn1_balls, 120)
            self.assertLessEqual(fx.inn2_balls, 120)
            self.assertLessEqual(fx.inn2_wickets, 10)

    def test_random_still_decides_a_winner(self):
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "random", rng=random.Random(3))
        self.assertIn(fx.winner_team_id, (fx.team1_id, fx.team2_id))

    def test_the_table_moves(self):
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")
        winner = [t for t in self.teams.values() if t.id == fx.team1_id][0]
        self.session.refresh(winner)
        self.assertEqual(winner.won, 1)

    def test_a_later_round_cannot_be_simulated_early(self):
        with self.assertRaises(ValueError) as ctx:
            self.ts.simulate_fixture(self.session, self.fixtures(2)[0].id, "1")
        self.assertIn("Round 1", str(ctx.exception))

    def test_a_completed_fixture_cannot_be_simulated_again(self):
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")
        with self.assertRaises(ValueError):
            self.ts.simulate_fixture(self.session, fx.id, "2")

    def test_a_bad_outcome_is_refused(self):
        with self.assertRaises(ValueError):
            self.ts.simulate_fixture(self.session, self.fixtures(1)[0].id, "3")

    def test_simulation_respects_planned_fixture_winner_and_super_overs(self):
        fx = self.fixtures(1)[0]
        fx.planned_winner_team_id = fx.team2_id
        self.session.flush()
        with self.assertRaisesRegex(ValueError, "configured winner"):
            self.ts.simulate_fixture(self.session, fx.id, "1")
        fx.planned_super_overs = 1
        self.session.flush()
        with self.assertRaisesRegex(ValueError, "planned Super Over"):
            self.ts.simulate_fixture(self.session, fx.id, "2")
        fx.planned_super_overs = 0
        self.session.flush()
        self.ts.simulate_fixture(self.session, fx.id, "random")
        self.assertEqual(fx.planned_winner_team_id, fx.winner_team_id)

    def test_exact_margin_both_batting_orders(self):
        for fx, choice, kind, number in zip(self.fixtures(1), ("1", "2"),
                                              ("wickets", "runs"), (10, 87)):
            original = {"1": fx.team1_id, "2": fx.team2_id}
            self.ts.simulate_fixture(self.session, fx.id, choice,
                rng=random.Random(44), margin_type=kind, margin_value=number)
            self.assertEqual(fx.winner_team_id, original[choice])
            self.assertEqual(number, 10-fx.inn2_wickets if kind == "wickets"
                             else fx.inn1_runs-fx.inn2_runs)
            self.assertIn(f"by {number} {kind}", fx.result_text)
            self.assertTrue(fx.is_simulated)

    def test_wicket_win_slot_swap_is_restored_when_the_result_is_removed(self):
        # A wicket win is a chase: the loser bats first, so the fixture swaps its
        # two slots to keep innings 1 in slot 1. Removing the result must put the
        # scheduled order back so the Record form asks for the same side first.
        fx = self.fixtures(1)[0]
        original = (fx.team1_id, fx.team2_id)
        self.ts.simulate_fixture(self.session, fx.id, "1", rng=random.Random(5),
                                 margin_type="wickets", margin_value=4)
        self.session.flush()
        # Slots swapped while the result stands; innings 1 belongs to slot 1.
        self.assertTrue(fx.sim_teams_swapped)
        self.assertEqual((fx.team1_id, fx.team2_id), (original[1], original[0]))
        self.assertEqual(fx.winner_team_id, original[0])  # team "1" won the chase
        self.ts.delete_tournament_match(self.session, fx.id)
        self.session.flush()
        self.assertEqual("scheduled", fx.status)
        self.assertFalse(fx.sim_teams_swapped)
        self.assertEqual((fx.team1_id, fx.team2_id), original)

    def test_invalid_wicket_margin_does_not_change_fixture(self):
        fx = self.fixtures(1)[0]
        for value in (0, 11, "-1", "2.5"):
            with self.assertRaises(ValueError):
                self.ts.simulate_fixture(self.session, fx.id, "1",
                    margin_type="wickets", margin_value=value)
        self.assertEqual("scheduled", fx.status)
        self.assertIsNone(fx.scorecard_json)

    def test_zero_over_quota_is_rejected_in_controlled_mode(self):
        # A configured zero-over quota must reach validation in the controlled
        # path rather than being silently defaulted to 20.
        self.tour.overs = 0
        self.session.flush()
        fx = self.fixtures(1)[0]
        with self.assertRaises(ValueError):
            self.ts.simulate_fixture(self.session, fx.id, "1",
                                     margin_type="runs", margin_value=10)
        self.assertEqual("scheduled", fx.status)
        self.assertIsNone(fx.inn1_runs)
        self.assertIsNone(fx.scorecard_json)

    def test_hundred_rejected_before_any_result_is_recorded(self):
        from models import ChallengeLeague, TournamentPlayerStats
        league = self.session.get(ChallengeLeague, self.tour.league_id)
        league.match_format = "The100"
        self.session.commit()
        fx = self.fixtures(1)[0]
        for options in ({}, {"full_scorecard": True},
                        {"margin_type": "runs", "margin_value": 15},
                        {"full_scorecard": True, "margin_type": "wickets", "margin_value": 5}):
            with self.subTest(options=options):
                with self.assertRaisesRegex(ValueError, "Hundred.*100-ball"):
                    self.ts.simulate_fixture(self.session, fx.id, "1", **options)
                self.assertEqual("scheduled", fx.status)
                self.assertIsNone(fx.inn1_runs)
                self.assertIsNone(fx.inn2_runs)
                self.assertIsNone(fx.scorecard_json)
                self.assertIsNone(fx.winner_team_id)
                self.assertFalse(self.session.query(TournamentPlayerStats).filter_by(
                    tournament_id=self.tour.id).count())

    def test_full_run_margin_records_stats_without_historical_publication_scan(self):
        import json
        from unittest.mock import patch
        from models import ChallengePlayer, TournamentPlayerStats, User
        fx = self.fixtures(1)[0]
        winner_id = fx.team2_id
        for team in self.teams.values():
            if team.id not in (fx.team1_id, fx.team2_id):
                continue
            tg = next(_TG)
            self.session.add(User(telegram_id=tg, first_name=team.name))
            team.owner_tg_id = tg
            for i, role in enumerate(["WK"] + ["Batsman"]*5 + ["Bowler"]*5):
                self.session.add(ChallengePlayer(team_id=team.challenge_team_id,
                    name=f"{team.name} {i}", sort_order=i,
                    details_json=json.dumps(dict(category=role, rating=85,
                                      bat_rating=80, bowl_rating=80))))
        self.session.commit()
        with patch('services.league_record_publications.reconcile',
                   side_effect=AssertionError('Simulations must not rebuild played-match publications')) as reconcile:
            self.ts.simulate_fixture(self.session, fx.id, "2", rng=random.Random(44),
                margin_type="runs", margin_value=35, full_scorecard=True)
            self.session.commit()
            reconcile.assert_not_called()
        self.assertEqual("completed", fx.status)
        self.assertEqual(winner_id, fx.winner_team_id)
        self.assertEqual(35, fx.inn1_runs - fx.inn2_runs)
        self.assertEqual(22, len(json.loads(fx.scorecard_json)))
        stats = self.session.query(TournamentPlayerStats).filter_by(tournament_id=self.tour.id).all()
        self.assertEqual(22, len(stats))
        self.assertEqual(fx.inn1_runs + fx.inn2_runs, sum(x.bat_runs for x in stats))

    def test_full_simulated_fixture_has_reconciled_player_stats(self):
        import json
        from models import ChallengePlayer, TournamentPlayerStats, User
        fx = self.fixtures(1)[0]
        for team in self.teams.values():
            if team.id not in (fx.team1_id, fx.team2_id):
                continue
            tg = next(_TG)
            user = User(telegram_id=tg, first_name=team.name)
            self.session.add(user)
            team.owner_tg_id = tg
            # Shared XI validation accepts role aliases; the delivery model
            # must accept the identical XI instead of rejecting its bowlers.
            for i, role in enumerate(["WK"] + ["Batsman"]*5 + ["Bowl"]*3 + ["ALR"]*2):
                self.session.add(ChallengePlayer(team_id=team.challenge_team_id,
                    name=f"{team.name} {i}", sort_order=i,
                    details_json=json.dumps(dict(category=role, rating=85,
                                      bat_rating=80, bowl_rating=80))))
        self.tour.pitch_mode = "fixture"
        fx.pitch_type = "Green"
        self.session.commit()
        self.ts.simulate_fixture(self.session, fx.id, "1", rng=random.Random(3),
            margin_type="wickets", margin_value=7, full_scorecard=True)
        self.session.flush()
        self.assertEqual(3, fx.inn2_wickets)
        lines = json.loads(fx.scorecard_json)
        self.assertEqual(22, len(lines))
        self.assertTrue(all(x["simulated"] for x in lines))
        self.assertTrue(lines[0]["match_potm"]["name"])
        self.assertEqual("Green", lines[0]["played_pitch"])
        self.assertEqual("Green", lines[0]["simulation_conditions"]["pitch_type"])
        self.assertEqual("Green", fx.pitch_type)
        self.assertIn(lines[0]["simulation_conditions"]["day_night"], ("Day", "Night"))
        for first, runs, wkts, balls in [(True, fx.inn1_runs, fx.inn1_wickets, fx.inn1_balls),
                                         (False, fx.inn2_runs, fx.inn2_wickets, fx.inn2_balls)]:
            bat = [x for x in lines if x["batting_first"] == first]
            bowl = [x for x in lines if x["batting_first"] != first]
            self.assertEqual(runs, sum(x["bat_runs"] for x in bat))
            self.assertEqual(wkts, sum(x["bat_out"] for x in bat))
            self.assertEqual(balls, sum(x["bat_balls"] for x in bat))
            self.assertEqual(runs, sum(x["bowl_runs"] for x in bowl))
            self.assertEqual(wkts, sum(x["bowl_wickets"] for x in bowl))
            self.assertEqual(balls, sum(x["bowl_balls"] for x in bowl))
        from engine.context_commentary import build_feed
        from services.record_telemetry import analyse
        from services.tournament_editorial_evidence import match_facts
        detail = lines[0]["record_detail"]
        analysis = analyse(detail, lines)
        self.assertNotIn("invalid_reason", analysis)
        for i in (1, 2):
            events = [e for e in detail["deliveries"] if e["innings"] == i]
            runs, wkts, balls = (getattr(fx, f"inn{i}_{key}")
                                 for key in ("runs", "wickets", "balls"))
            lost = 0
            for event in events:
                self.assertEqual(lost + 1, event["wicket_number"])
                lost += int(event["wicket"])
            self.assertEqual(wkts, lost)
            stands = [s for s in analysis["partnerships"] if s["innings"] == i]
            self.assertEqual(len(stands), len({s["wicket"] for s in stands}))
            self.assertEqual(runs, sum(s["runs"] for s in stands))
            self.assertEqual(balls, sum(s["balls"] for s in stands))
            self.assertEqual(wkts, sum(s["closed"] for s in stands))
            self.assertEqual(balls, len(build_feed(detail, innings=i, runs=runs,
                wickets=wkts, legal_balls=balls, limit=balls)))
        facts = match_facts(fx)
        self.assertFalse(any("unavailable or unreconciled" in fact for fact in facts))
        self.assertTrue(any("powerplay:" in fact for fact in facts))
        self.assertTrue(any("added" in fact and "for wicket" in fact for fact in facts))
        stats = self.session.query(TournamentPlayerStats).filter_by(
            tournament_id=self.tour.id).all()
        self.assertEqual(22, len(stats))
        self.assertEqual(fx.inn1_runs + fx.inn2_runs, sum(x.bat_runs for x in stats))
        self.ts.delete_tournament_match(self.session, fx.id)
        self.session.flush()
        self.assertEqual("scheduled", fx.status)
        self.assertFalse(self.session.query(TournamentPlayerStats).filter_by(
            tournament_id=self.tour.id).count())

    def test_full_simulation_accepts_normalised_role_aliases(self):
        # An XI whose bowling options use the "All Round" alias passes the XI
        # validator (which normalises the role), so the delivery model must see
        # the same normalised category and not reject the XI's bowlers.
        import json
        from models import ChallengePlayer, User
        fx = self.fixtures(1)[0]
        for team in self.teams.values():
            if team.id not in (fx.team1_id, fx.team2_id):
                continue
            tg = next(_TG)
            self.session.add(User(telegram_id=tg, first_name=team.name))
            team.owner_tg_id = tg
            roles = ["WK"] + ["Batsman"] * 5 + ["Bowler"] + ["All Round"] * 4
            for i, role in enumerate(roles):
                self.session.add(ChallengePlayer(team_id=team.challenge_team_id,
                    name=f"{team.name} {i}", sort_order=i,
                    details_json=json.dumps(dict(category=role, rating=80,
                                      bat_rating=78, bowl_rating=78))))
        self.session.commit()
        self.ts.simulate_fixture(self.session, fx.id, "1", rng=random.Random(9),
                                 margin_type="runs", margin_value=20, full_scorecard=True)
        self.session.flush()
        lines = json.loads(fx.scorecard_json)
        self.assertEqual(22, len(lines))

    def test_scorelines_scale_with_overs(self):
        rng = random.Random(7)
        for overs in (5, 10, 20, 50):
            for chaser_wins in (True, False):
                (r1, w1, b1), (r2, w2, b2) = self.ts.simulated_scoreline(
                    overs, chaser_wins, rng=rng)
                self.assertLessEqual(b1, overs * 6)
                self.assertLessEqual(b2, overs * 6)
                self.assertTrue(0 <= w1 <= 10 and 0 <= w2 <= 10)
                self.assertEqual(r2 > r1, chaser_wins)


class TsimCommandTests(RoundCase):
    """The /tsim pieces that don't need Telegram: listing, parsing, settling."""

    def setUp(self):
        super().setUp()
        import importlib
        self.ta = importlib.import_module("handlers.tournament_admin")

    def test_the_listing_offers_only_the_open_round(self):
        text, kb = self.ta._sim_listing(self.session, self.tour)
        self.assertIn("Round 1 of 3", text)
        rows = kb.inline_keyboard
        # two fixtures with three buttons each, then "simulate all"
        self.assertEqual(len(rows), 3)
        self.assertTrue(rows[0][0].callback_data.startswith(self.ta.CB_SIM))
        self.assertTrue(rows[-1][0].callback_data.startswith(self.ta.CB_SIM + "round"))

    def test_a_team_name_picks_its_slot(self):
        fx = self.fixtures(1)[0]
        name = [t.name for t in self.teams.values() if t.id == fx.team2_id][0]
        self.assertEqual(self.ta._sim_outcome(self.session, self.tour, fx, name), "2")
        self.assertEqual(self.ta._sim_outcome(self.session, self.tour, fx, "rand"),
                         "random")

    def test_simulating_the_round_reports_the_next_one(self):
        text = self.ta._simulate(self.session, self.tour,
                                 self.ta._open_fixtures(self.session, self.tour),
                                 "random")
        self.assertIn("2 fixtures simulated", text)
        self.assertIn("Round 2 is now open", text)


class AutoPlayoffTests(RoundCase):
    def test_the_last_league_result_seeds_the_playoffs(self):
        self.finish_round(1)
        self.finish_round(2)
        self.assertEqual(self.fixtures(stage="semifinal"), [])
        last = self.finish_round(3)
        self.session.refresh(self.tour)
        self.assertTrue(self.tour.knockout_generated)
        semis = self.fixtures(stage="semifinal")
        self.assertEqual(len(semis), 2)
        self.assertTrue(all(fx.team1_id and fx.team2_id for fx in semis))
        self.assertEqual(len(self.fixtures(stage="final")), 1)
        self.assertIn("Playoffs are set", self.ts.schedule_news(self.session, last))

    def test_the_bracket_is_simulable_through_to_a_champion(self):
        for rnd in (1, 2, 3):
            self.finish_round(rnd)
        for fx in self.fixtures(stage="semifinal"):
            self.ts.simulate_fixture(self.session, fx.id, "1")
        final = self.fixtures(stage="final")[0]
        self.assertTrue(final.team1_id and final.team2_id)
        self.ts.simulate_fixture(self.session, final.id, "2")
        self.assertEqual(self.ts.tournament_champion(self.session, self.tour.id).id,
                         final.team2_id)


class IplPlayoffTests(RoundCase):
    KNOCKOUT = "ipl_playoffs"

    def test_ipl_playoffs_seed_too(self):
        for rnd in (1, 2, 3):
            self.finish_round(rnd)
        self.session.refresh(self.tour)
        self.assertTrue(self.tour.knockout_generated)


class NoPlayoffTests(RoundCase):
    KNOCKOUT = None

    def test_nothing_is_seeded_without_a_knockout_type(self):
        for rnd in (1, 2, 3):
            self.finish_round(rnd)
        self.session.refresh(self.tour)
        self.assertFalse(self.tour.knockout_generated)
        self.assertEqual(self.ts.maybe_auto_knockout(self.session, self.tour.id), 0)



class ReplayTests(RoundCase):
    """A fixture settled by /tsim can still be played by its two teams: the
    simulated result stays until the real one is recorded over it."""

    def name_of(self, team_id):
        return next(n for n, t in self.teams.items() if t.id == team_id)

    def play(self, fx, *, first_wins=False, reserved=True):
        """Record a bot-played match between ``fx``'s teams (team 2 bats first)."""
        t1, t2 = self.teams[self.name_of(fx.team2_id)], self.teams[self.name_of(fx.team1_id)]
        state = {
            "tournament_id": self.tour.id, "match_id": None,
            "reserved_fixture_id": fx.id if reserved else None,
            "tournament_team_by_user": {101: t1.challenge_team_id,
                                        202: t2.challenge_team_id},
            "inn1_bat_team_id": 101, "inn1_bowl_team_id": 202,
            "bat_team_id": 202, "bowl_team_id": 101,
            "inn1_runs": 180, "inn1_wickets": 5,
            "total_runs": 150 if first_wins else 181, "total_wickets": 8,
        }
        recorded = self.ts.record_tournament_match(self.session, state)
        self.session.commit()
        return recorded

    def test_a_simulated_fixture_is_flagged(self):
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")
        self.assertTrue(fx.is_simulated)

    def test_it_can_be_found_and_reserved_without_losing_its_result(self):
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")
        self.session.commit()
        a, b = fx.team1_id, fx.team2_id
        self.assertEqual(self.lss.find_open_fixture(self.session, self.tour.id, a, b).id, fx.id)
        self.assertIn(b, self.lss.remaining_opponents(self.session, self.tour.id, a))
        reserved = self.lss.reserve_fixture(self.session, self.tour.id, a, b)
        self.assertEqual(reserved.id, fx.id)
        self.session.refresh(fx)
        self.assertEqual(fx.status, "completed")       # still on the table
        self.assertIn("(simulated)", fx.result_text)

    def test_the_played_result_replaces_the_simulated_one(self):
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")   # team 1 "won"
        self.session.commit()
        recorded = self.play(fx, first_wins=True)             # team 2 really won
        self.assertEqual(recorded.id, fx.id)
        self.session.refresh(fx)
        self.assertFalse(fx.is_simulated)
        self.assertNotIn("(simulated)", fx.result_text or "")
        self.assertEqual((fx.inn1_runs, fx.inn2_runs), (180, 150))
        winner = self.teams[self.name_of(fx.winner_team_id)]
        loser_id = fx.team1_id if fx.winner_team_id == fx.team2_id else fx.team2_id
        loser = self.teams[self.name_of(loser_id)]
        self.session.refresh(winner)
        self.session.refresh(loser)
        # Counted once — the simulated result is gone, not added to.
        self.assertEqual((winner.played, winner.won), (1, 1))
        self.assertEqual((loser.played, loser.won), (1, 0))
        # Played for real now: no second replay.
        self.assertIsNone(self.lss.replayable_fixture(
            self.session, self.tour.id, fx.team1_id, fx.team2_id))

    def test_a_pair_search_finds_it_without_a_reservation(self):
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")
        self.session.commit()
        self.assertEqual(self.play(fx, reserved=False).id, fx.id)

    def test_an_abandoned_replay_keeps_the_simulated_result(self):
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")
        self.session.commit()
        self.lss.reserve_fixture(self.session, self.tour.id, fx.team1_id, fx.team2_id)
        self.lss.release_fixture(self.session, fx.id)
        self.lss.heal_live_fixtures(self.session, self.tour.id)
        self.session.commit()
        self.session.refresh(fx)
        self.assertEqual(fx.status, "completed")
        self.assertTrue(fx.is_simulated)

    def test_two_drafts_cannot_both_claim_the_replay(self):
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")
        self.session.commit()
        a, b = fx.team1_id, fx.team2_id
        first = self.lss.reserve_fixture(self.session, self.tour.id, a, b)
        self.session.commit()
        self.assertEqual(first.id, fx.id)
        self.assertIsNotNone(first.replay_claimed_at)
        self.assertIsNone(self.lss.reserve_fixture(self.session, self.tour.id, a, b))
        # The pre-launch checks don't offer it either while it is being replayed.
        self.assertIsNone(self.lss.find_open_fixture(self.session, self.tour.id, a, b))
        self.assertNotIn(b, self.lss.remaining_opponents(self.session, self.tour.id, a))

    def test_the_claimed_replay_still_records_by_pair(self):
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")
        self.lss.reserve_fixture(self.session, self.tour.id, fx.team1_id, fx.team2_id)
        self.session.commit()
        recorded = self.play(fx, reserved=False)
        self.assertEqual(recorded.id, fx.id)
        self.session.refresh(fx)
        self.assertIsNone(fx.replay_claimed_at)
        self.assertFalse(fx.is_simulated)

    def test_releasing_a_replay_frees_the_claim(self):
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")
        a, b = fx.team1_id, fx.team2_id
        self.lss.reserve_fixture(self.session, self.tour.id, a, b)
        self.lss.release_fixture(self.session, fx.id)
        self.session.commit()
        self.assertEqual(self.lss.reserve_fixture(self.session, self.tour.id, a, b).id,
                         fx.id)

    def test_an_abandoned_claim_lapses(self):
        from datetime import datetime, timedelta
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")
        a, b = fx.team1_id, fx.team2_id
        self.lss.reserve_fixture(self.session, self.tour.id, a, b)
        self.session.commit()
        fx.replay_claimed_at = datetime.utcnow() - timedelta(
            minutes=self.lss.REPLAY_CLAIM_MINUTES + 1)
        self.session.commit()
        self.assertEqual(self.lss.reserve_fixture(self.session, self.tour.id, a, b).id,
                         fx.id)

    def test_a_real_result_is_never_replayable(self):
        fx = self.fixtures(1)[0]
        self.play(fx, reserved=False)
        self.session.refresh(fx)
        self.assertFalse(fx.is_simulated)
        self.assertIsNone(self.lss.find_open_fixture(
            self.session, self.tour.id, fx.team1_id, fx.team2_id))

    def test_league_replays_stop_once_the_playoffs_are_drawn(self):
        for rnd in (1, 2, 3):
            self.finish_round(rnd)
        self.session.refresh(self.tour)
        self.assertTrue(self.tour.knockout_generated)
        fx = self.fixtures(1)[0]
        self.assertIsNone(self.lss.replayable_fixture(
            self.session, self.tour.id, fx.team1_id, fx.team2_id))

    def test_a_knockout_replay_stops_once_the_next_round_is_played(self):
        for rnd in (1, 2, 3):
            self.finish_round(rnd)
        semis = self.fixtures(stage="semifinal")
        for semi in semis:
            self.ts.simulate_fixture(self.session, semi.id, "1")
        self.session.commit()
        semi = semis[0]
        self.assertIsNotNone(self.lss.replayable_fixture(
            self.session, self.tour.id, semi.team1_id, semi.team2_id))
        final = self.fixtures(stage="final")[0]
        self.ts.simulate_fixture(self.session, final.id, "1")
        self.session.commit()
        self.assertIsNone(self.lss.replayable_fixture(
            self.session, self.tour.id, semi.team1_id, semi.team2_id))

    def test_a_knockout_replay_moves_the_real_winner_on(self):
        for rnd in (1, 2, 3):
            self.finish_round(rnd)
        semi = self.fixtures(stage="semifinal")[0]
        self.ts.simulate_fixture(self.session, semi.id, "1")
        self.session.commit()
        final = self.fixtures(stage="final")[0]
        self.assertIn(semi.team1_id, (final.team1_id, final.team2_id))
        sim_winner, real_winner = semi.team1_id, semi.team2_id
        self.play(semi, first_wins=True)      # team 2 bats first and wins
        self.session.refresh(final)
        self.session.refresh(semi)
        self.assertEqual(semi.winner_team_id, real_winner)
        self.assertIn(real_winner, (final.team1_id, final.team2_id))
        self.assertNotIn(sim_winner, (final.team1_id, final.team2_id))


class MultipleOpenRoundsTests(RoundCase):
    def test_window_controls_visibility_playability_and_advances(self):
        self.tour.fixture_round_window = 2
        self.session.commit()
        self.assertEqual(self.lss.open_round(self.session, self.tour.id), 2)
        round_two = self.fixtures(2)[0]
        round_three = self.fixtures(3)[0]
        self.assertTrue(self.lss.fixture_in_open_round(self.session, round_two))
        self.assertFalse(self.lss.fixture_in_open_round(self.session, round_three))
        visible, locked, progress = self.lss.split_open_round(
            self.session, self.tour.id, self.fixtures())
        self.assertEqual({f.round_no for f in visible}, {1, 2})
        self.assertEqual(locked, len(self.fixtures(3)))
        self.assertEqual(progress['open_through'], 2)
        self.ts.simulate_fixture(self.session, round_two.id, '1')
        self.finish_round(1)
        self.assertEqual(self.lss.open_round(self.session, self.tour.id), 3)
        self.assertTrue(self.lss.fixture_in_open_round(self.session, round_three))


class BatchReleaseTests(RoundCase):
    KNOCKOUT = None

    def setUp(self):
        super().setUp()
        self.tour.league_format = "double_rr"
        self.lss.generate_schedule(self.session, self.tour.id)
        self.session.commit()

    def test_batches_wait_for_every_round_instead_of_sliding(self):
        self.lss.configure_release(self.session, self.tour, "batch", 3)
        self.finish_round(3)  # later rounds can finish first
        last = self.finish_round(1)
        self.assertEqual(self.lss.open_round(self.session, self.tour.id), 3)
        self.assertNotIn("now open", self.ts.schedule_news(self.session, last))
        last = self.finish_round(2)
        self.assertEqual(self.lss.open_round(self.session, self.tour.id), 6)
        self.assertIn("Rounds 4–6 are now open", self.ts.schedule_news(self.session, last))

    def test_manual_batch_waits_and_accepts_a_different_next_size(self):
        self.lss.configure_release(self.session, self.tour, "manual", 3)
        for rnd in (1, 2, 3):
            self.finish_round(rnd)
        for completed in self.fixtures():
            if completed.status == "completed":
                completed.is_simulated = False  # no earlier simulated fixture to replay
        self.session.flush()
        self.assertEqual(self.lss.open_round(self.session, self.tour.id), 3)
        fx = self.fixtures(4)[0]
        self.assertFalse(self.lss.fixture_in_open_round(self.session, fx))
        self.assertIsNone(self.lss.reserve_fixture(self.session, self.tour.id, fx.team1_id, fx.team2_id))
        with self.assertRaises(ValueError):
            self.ts.simulate_fixture(self.session, fx.id, "1")
        visible, locked, progress = self.lss.split_open_round(self.session, self.tour.id, self.fixtures())
        self.assertEqual({f.round_no for f in visible}, {1, 2, 3})
        self.assertTrue(progress["awaiting_release"])
        self.assertIn("waiting", self.lss.round_banner(progress, locked, self.tour))
        self.assertEqual(self.lss.open_next_rounds(self.session, self.tour, 2), 5)
        self.assertTrue(self.lss.fixture_in_open_round(self.session, fx))
        self.assertFalse(self.lss.fixture_in_open_round(self.session, self.fixtures(6)[0]))
        self.session.commit()
        self.session.expire_all()
        self.assertEqual(self.lss.open_round(self.session, self.tour.id), 5)

    def test_changing_batch_size_preserves_the_open_batch(self):
        self.lss.configure_release(self.session, self.tour, "batch", 3)
        for rnd in (1, 2, 3):
            self.finish_round(rnd)
        self.assertEqual(self.lss.open_round(self.session, self.tour.id), 6)
        self.lss.configure_release(self.session, self.tour, "batch", 1)
        self.assertEqual(self.lss.open_round(self.session, self.tour.id), 6)

    def test_scheduled_releases_catch_up_without_settling_matches(self):
        from datetime import datetime, timedelta
        now = datetime(2026, 10, 23, 10)
        self.lss.configure_release(self.session, self.tour, "scheduled", 2, 24, now=now)
        self.assertFalse(self.lss.release_scheduled_rounds(self.session, self.tour, now=now + timedelta(hours=23)))
        self.assertTrue(self.lss.release_scheduled_rounds(self.session, self.tour, now=now + timedelta(hours=49)))
        self.assertEqual(self.lss.open_round(self.session, self.tour.id), 6)
        self.assertIsNone(self.tour.fixture_next_release_at)
        self.assertTrue(all(f.status == "scheduled" for f in self.fixtures()))
        self.assertFalse(self.lss.release_scheduled_rounds(self.session, self.tour, now=now + timedelta(hours=100)))

    def test_switching_modes_does_not_close_a_live_fixture(self):
        self.tour.fixtures_all_at_once = True
        fx = self.fixtures(5)[0]
        fx.status = "live"
        self.session.flush()
        self.lss.configure_release(self.session, self.tour, "manual", 1)
        self.assertTrue(self.lss.fixture_in_open_round(self.session, fx))

    def test_invalid_release_controls_leave_existing_settings(self):
        for mode, size, hours in (("unknown", 3, 48), ("manual", 0, 48), ("scheduled", 3, 0)):
            with self.assertRaises(ValueError):
                self.lss.configure_release(self.session, self.tour, mode, size, hours)
        self.assertEqual(self.lss.release_mode(self.tour), "rolling")


class SharedRoundPitchTests(RoundCase):
    KNOCKOUT = None

    def setUp(self):
        super().setUp()
        self.tour.pitch_mode = "round"
        self.lss.assign_fixture_venues(self.session, self.tour.id, overwrite=True)
        self.session.commit()

    def test_each_round_shares_one_pitch_and_the_rotation_is_balanced(self):
        pitches = []
        for rnd in (1, 2, 3):
            unique = {fx.pitch_type for fx in self.fixtures(rnd)}
            self.assertEqual(len(unique), 1)
            pitches.extend(unique)
        self.assertEqual(len(set(pitches)), 3)
        self.assertTrue(self.lss.pitch_locked(self.tour))
        fx = self.fixtures(1)[0]
        by_id = {t.id: t.name for t in self.teams.values()}
        pitch, _ = self.lss.locked_pitch_for_pair(self.session, self.tour, by_id[fx.team1_id], by_id[fx.team2_id])
        self.assertEqual(pitch, fx.pitch_type)

    def test_fixture_edits_apply_to_the_whole_round(self):
        self.lss.set_fixture_pitch(self.session, self.fixtures(1)[0].id, "Green")
        self.assertEqual({fx.pitch_type for fx in self.fixtures(1)}, {"Green"})
        with self.assertRaises(ValueError):
            self.lss.set_round_pitch(self.session, self.tour.id, 1, "")

    def test_started_round_is_frozen_even_when_rerolling(self):
        first, second = self.fixtures(1)
        pitch = first.pitch_type
        first.status = "live"
        self.session.flush()
        with self.assertRaisesRegex(ValueError, "locked"):
            self.lss.set_fixture_pitch(self.session, second.id, "Green")
        self.lss.assign_fixture_venues(self.session, self.tour.id, overwrite=True)
        self.assertEqual({fx.pitch_type for fx in self.fixtures(1)}, {pitch})
        self.assertTrue(self.lss.round_summaries(self.session, self.tour.id)[1]["pitch_locked"])

    def test_added_fixture_inherits_the_round_pitch_across_groups(self):
        first = self.fixtures(1)[0]
        first.stage = "group"
        first.status = "live"
        self.session.flush()
        extra = self.lss.add_fixture(self.session, self.tour.id, first.team1_id, first.team2_id, round_no=1)
        self.assertEqual(extra.pitch_type, first.pitch_type)


if __name__ == "__main__":
    unittest.main()
