"""Phase 5: real (ball-by-ball) post-match dynamics — captain performance read
from the scorecard, CPI folded from it, XI continuity for Team Unity, and the
both-key reversal that keeps an abstract /tsim result from double-counting with
its real replay. Plan test category 4 (captain performance / CPI)."""

import json
import os
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tour_fixture  # noqa: E402


def setUpModule():
    _tour_fixture.setup_module_db()


def tearDownModule():
    _tour_fixture.teardown_module_db()


def _bat_line(rid, uid, runs, balls, name="P"):
    return {"user_id": uid, "player_id": rid, "roster_id": rid, "name": name,
            "bat_runs": runs, "bat_balls": balls, "bat_fours": 0, "bat_sixes": 0,
            "bat_out": True, "batted": True,
            "bowl_wickets": 0, "bowl_runs": 0, "bowl_balls": 0, "bowl_dots": 0,
            "bowled": False, "role": "Batsman"}


def _bowl_line(rid, uid, wkts, runs, balls, name="B"):
    return {"user_id": uid, "player_id": rid, "roster_id": rid, "name": name,
            "bat_runs": 0, "bat_balls": 0, "bat_fours": 0, "bat_sixes": 0,
            "bat_out": False, "batted": False,
            "bowl_wickets": wkts, "bowl_runs": runs, "bowl_balls": balls,
            "bowl_dots": 0, "bowled": True, "role": "Bowler"}


def _filler(base_rid, uid, n):
    return [{"user_id": uid, "player_id": base_rid + i, "roster_id": base_rid + i,
             "name": f"x{i}", "bat_runs": 5, "bat_balls": 5, "bat_fours": 0,
             "bat_sixes": 0, "bat_out": True, "batted": True, "bowl_wickets": 0,
             "bowl_runs": 0, "bowl_balls": 0, "bowl_dots": 0, "bowled": False}
            for i in range(n)]


class _DynCase(_tour_fixture.FourTeamCase):
    def setUp(self):
        super().setUp()
        from models import TournamentDynamicsConfig
        from services import tournament_dynamics_config as tdc
        row = self.session.query(TournamentDynamicsConfig).first()
        if row is None:
            self.session.add(TournamentDynamicsConfig(enabled=True))
        else:
            row.enabled = True
        self.tour.dynamics_enabled = True
        self.session.commit()
        tdc.invalidate_cache()
        self.tdc = tdc
        from services import tournament_dynamics as td
        self.td = td

    def tearDown(self):
        self.tdc.invalidate_cache()
        super().tearDown()

    def _complete(self, fx, *, winner_slot="1", lines, match_id,
                  host_uid=1001, target_uid=1002, when=None, stage="league"):
        """Turn a scheduled fixture row into a completed ball-by-ball result."""
        t1, t2 = fx.team1_id, fx.team2_id
        fx.status = "completed"
        fx.stage = stage
        fx.match_id = match_id
        fx.host_user_id = host_uid
        fx.target_user_id = target_uid
        fx.winner_team_id = t1 if winner_slot == "1" else (t2 if winner_slot == "2" else None)
        fx.result_type = "win" if winner_slot in ("1", "2") else "tie"
        fx.inn1_runs, fx.inn1_wickets, fx.inn1_balls = 180, 5, 120
        fx.inn2_runs, fx.inn2_wickets, fx.inn2_balls = 150, 9, 120
        fx.scorecard_json = json.dumps(lines)
        fx.completed_at = when or datetime.utcnow()
        self.session.flush()
        return fx

    def _state(self, fx, cap1, role1, cap2, role2, ball_format="T20"):
        return {
            "tournament_id": self.tour.id, "ball_format": ball_format,
            "dynamics": {"enabled": True, "sides": [
                {"tournament_team_id": fx.team1_id, "captain_roster_id": cap1,
                 "captain_role": role1},
                {"tournament_team_id": fx.team2_id, "captain_roster_id": cap2,
                 "captain_role": role2},
            ]},
        }


class CaptainPerformanceTests(_DynCase):
    def test_scorecard_drives_captain_perf_and_cpi(self):
        from models import CaptainMatchPerformance, TournamentTeam
        fx = self.fixtures(1)[0]
        # Side 1 captain (roster 101): a big batting knock. Side 2 captain
        # (roster 201): an expensive, wicketless over.
        lines = ([_bat_line(101, 1001, 80, 45, "Skip1")]
                 + _filler(110, 1001, 10)
                 + [_bowl_line(201, 1002, 1, 45, 24, "Skip2")]
                 + _filler(210, 1002, 10))
        self._complete(fx, winner_slot="1", lines=lines, match_id=5001)
        st = self._state(fx, 101, "Batsman", 201, "Bowler")
        self.td.record_match_dynamics(self.session, st, fx, simulated=False)
        self.session.commit()

        p1 = (self.session.query(CaptainMatchPerformance)
              .filter_by(tournament_team_id=fx.team1_id).one())
        p2 = (self.session.query(CaptainMatchPerformance)
              .filter_by(tournament_team_id=fx.team2_id).one())
        self.assertEqual(p1.captain_roster_id, 101)
        self.assertEqual(p1.runs, 80)
        self.assertGreater(p1.contribution_norm, 50)   # strong batting line
        self.assertEqual(p2.captain_roster_id, 201)
        self.assertLess(p2.contribution_norm, 50)       # poor bowling line
        self.assertTrue(p1.evidence_available)

        t1 = self.session.get(TournamentTeam, fx.team1_id)
        self.assertGreater(t1.cpi, 50)                  # winner + strong captain

    def test_bowler_captain_not_penalized_for_no_runs(self):
        # A bowler captain who took wickets cheaply and never batted must score
        # WELL — role-fair normalization, not a batting-centric one.
        from models import CaptainMatchPerformance
        fx = self.fixtures(1)[0]
        lines = ([_bat_line(101, 1001, 20, 18)] + _filler(110, 1001, 10)
                 + [_bowl_line(201, 1002, 4, 18, 24, "Ace")] + _filler(210, 1002, 10))
        self._complete(fx, winner_slot="2", lines=lines, match_id=5002)
        st = self._state(fx, 101, "Batsman", 201, "Bowler")
        self.td.record_match_dynamics(self.session, st, fx, simulated=False)
        self.session.commit()
        p2 = (self.session.query(CaptainMatchPerformance)
              .filter_by(tournament_team_id=fx.team2_id).one())
        self.assertEqual(p2.runs, 0)
        self.assertGreater(p2.contribution_norm, 60)    # 4-for at 4.5 rpo

    def test_no_snapshot_captain_leaves_cpi_neutral(self):
        from models import CaptainMatchPerformance, TournamentTeam
        fx = self.fixtures(1)[0]
        lines = _filler(100, 1001, 11) + _filler(200, 1002, 11)
        self._complete(fx, winner_slot="1", lines=lines, match_id=5003)
        # State WITHOUT a dynamics snapshot → no captain evidence.
        st = {"tournament_id": self.tour.id, "ball_format": "T20"}
        self.td.record_match_dynamics(self.session, st, fx, simulated=False)
        self.session.commit()
        self.assertEqual((self.session.query(CaptainMatchPerformance)
                          .filter_by(tournament_id=self.tour.id).count()), 0)
        self.assertEqual(self.session.get(TournamentTeam, fx.team1_id).cpi, 50)


class MatchPowerOffEvidenceTests(_DynCase):
    """Regression: with the master + per-tournament switches ON but the
    match-power sub-switch OFF, the match-init snapshot must still freeze the
    captain identity (so CaptainMatchPerformance / CPI are recorded) while
    applying no rating deltas and no per-ball captaincy band."""

    def _mp_off(self):
        from models import TournamentDynamicsConfig
        self.session.query(TournamentDynamicsConfig).first().match_power_enabled = False
        self.session.commit()
        self.tdc.invalidate_cache()

    def test_disabled_snapshot_still_carries_captain_and_no_deltas(self):
        self._mp_off()
        xi = [{"roster_id": 101, "category": "Batsman", "bat_rating": 80,
               "bowl_rating": 40}] + [
              {"roster_id": 110 + i, "category": "Batsman", "bat_rating": 70,
               "bowl_rating": 40} for i in range(10)]
        snap = self.td.build_match_snapshot(
            self.session, tournament_id=self.tour.id, ball_format="T20",
            is_knockout=True,
            sides=[{"tournament_team_id": None, "captain_roster_id": 101,
                    "xi": xi, "morale": 97, "unity": 97, "cpi": 99}])
        self.assertFalse(snap["enabled"])                 # match power off
        side = snap["sides"][0]
        self.assertEqual(side["captain_roster_id"], 101)  # identity preserved
        self.assertEqual(side["captain_role"], "Batsman")  # role resolved anyway
        self.assertEqual(side["rating_deltas"], {})        # no pinned deltas
        self.assertIsNone(side["captaincy_band"])          # no per-ball band

    def test_captain_perf_recorded_with_match_power_off(self):
        from models import CaptainMatchPerformance
        self._mp_off()
        fx = self.fixtures(1)[0]
        lines = ([_bat_line(101, 1001, 70, 40, "Skip1")] + _filler(110, 1001, 10)
                 + [_bowl_line(201, 1002, 3, 20, 24, "Skip2")] + _filler(210, 1002, 10))
        self._complete(fx, winner_slot="1", lines=lines, match_id=5101)
        # A snapshot with enabled=False (as the handler now stores it) but the
        # captain identity frozen in — exactly what build_match_snapshot returns.
        st = {"tournament_id": self.tour.id, "ball_format": "T20",
              "dynamics": {"enabled": False, "sides": [
                  {"tournament_team_id": fx.team1_id, "captain_roster_id": 101,
                   "captain_role": "Batsman"},
                  {"tournament_team_id": fx.team2_id, "captain_roster_id": 201,
                   "captain_role": "Bowler"}]}}
        self.td.record_match_dynamics(self.session, st, fx, simulated=False)
        self.session.commit()
        p1 = (self.session.query(CaptainMatchPerformance)
              .filter_by(tournament_team_id=fx.team1_id).one())
        self.assertEqual(p1.captain_roster_id, 101)
        self.assertTrue(p1.evidence_available)             # evidence NOT dropped


class ReversalClearsCaptainTests(_DynCase):
    def test_reversing_only_captain_fixture_clears_cached_captain(self):
        from models import TournamentTeam, TournamentMatch, CaptainMatchPerformance
        fx = self.fixtures(1)[0]
        lines = ([_bat_line(101, 1001, 60, 40, "Skip1")] + _filler(110, 1001, 10)
                 + [_bowl_line(201, 1002, 2, 30, 24, "Skip2")] + _filler(210, 1002, 10))
        self._complete(fx, winner_slot="1", lines=lines, match_id=5201)
        st = self._state(fx, 101, "Batsman", 201, "Bowler")
        self.td.record_match_dynamics(self.session, st, fx, simulated=False)
        self.session.commit()
        t1 = self.session.get(TournamentTeam, fx.team1_id)
        self.assertEqual(t1.captain_roster_id, 101)        # cached from the fold

        tm = self.session.get(TournamentMatch, fx.id)
        self.td.reverse_match_dynamics(self.session, tm)
        self.session.commit()
        self.session.refresh(t1)
        # No performance survives → the cache must be cleared, not left stale,
        # so the next launch's fallback can't reuse a deleted match's captain.
        self.assertEqual((self.session.query(CaptainMatchPerformance)
                          .filter_by(tournament_team_id=fx.team1_id).count()), 0)
        self.assertIsNone(t1.captain_roster_id)
        self.assertIsNone(t1.captain_player_id)
        self.assertEqual(t1.cpi, 50)                       # CPI back to neutral


class XiContinuityTests(_DynCase):
    def _team_pair_across_rounds(self):
        # Find a team that appears in both round 1 and round 2, and the two
        # fixtures it plays, so we can give it overlapping XIs.
        r1 = {f.id: f for f in self.fixtures(1)}
        r2 = self.fixtures(2)
        for f1 in r1.values():
            for f2 in r2:
                common = {f1.team1_id, f1.team2_id} & {f2.team1_id, f2.team2_id}
                if common:
                    return common.pop(), f1, f2
        self.fail("no team plays in both rounds")

    def test_overlap_recorded_in_unity_input(self):
        from models import TournamentTeamDynamicsEvent
        tt_id, f1, f2 = self._team_pair_across_rounds()
        roster = list(range(301, 312))             # a stable XI of 11

        def lines_for(fx, uid_host, uid_target):
            # tt_id fields the stable roster under whichever user it controls.
            host_is_tt = (fx.team1_id == tt_id)
            tt_uid = uid_host if host_is_tt else uid_target
            opp_uid = uid_target if host_is_tt else uid_host
            tt_lines = [_bat_line(r, tt_uid, 10, 10) for r in roster]
            opp_lines = _filler(900, opp_uid, 11)
            return tt_lines + opp_lines

        self._complete(f1, winner_slot="1", lines=lines_for(f1, 1001, 1002),
                       match_id=6001, host_uid=1001, target_uid=1002,
                       when=datetime.utcnow() - timedelta(hours=2))
        self.td.record_match_dynamics(
            self.session,
            {"tournament_id": self.tour.id, "ball_format": "T20",
             "dynamics": {"sides": [
                 {"tournament_team_id": f1.team1_id},
                 {"tournament_team_id": f1.team2_id}]}},
            f1)
        # Second match: same 11 for tt_id → overlap 1.0.
        self._complete(f2, winner_slot="1", lines=lines_for(f2, 1003, 1004),
                       match_id=6002, host_uid=1003, target_uid=1004,
                       when=datetime.utcnow())
        self.td.record_match_dynamics(
            self.session,
            {"tournament_id": self.tour.id, "ball_format": "T20",
             "dynamics": {"sides": [
                 {"tournament_team_id": f2.team1_id},
                 {"tournament_team_id": f2.team2_id}]}},
            f2)
        self.session.commit()

        ev2 = (self.session.query(TournamentTeamDynamicsEvent)
               .filter_by(tournament_team_id=tt_id, source_match_id=6002).one())
        unity = json.loads(ev2.unity_input_json)
        self.assertIsNotNone(unity["xi_overlap"])
        self.assertAlmostEqual(unity["xi_overlap"], 1.0, places=5)
        self.assertEqual(unity["voluntary_changes"], 0)


class BothKeyReversalTests(_DynCase):
    def test_reverse_clears_abstract_and_real_keys(self):
        # A /tsim result (abstract, −id key) that is later bound to a real
        # match_id: reversal must clear BOTH so a real replay cannot double-count.
        from models import TournamentTeamDynamicsEvent, TournamentMatch
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")   # abstract, key −fx.id
        self.session.commit()
        self.assertEqual((self.session.query(TournamentTeamDynamicsEvent)
                          .filter_by(source_match_id=-fx.id).count()), 2)
        # Bind a real match id to the fixture (as a launch would).
        tm = self.session.get(TournamentMatch, fx.id)
        tm.match_id = 7001
        self.session.flush()
        # Reverse now: _match_key(tm) is the POSITIVE 7001, but the abstract
        # rows live under −fx.id. The both-key reverse still clears them.
        self.td.reverse_match_dynamics(self.session, tm)
        self.session.commit()
        self.assertEqual((self.session.query(TournamentTeamDynamicsEvent)
                          .filter_by(tournament_id=self.tour.id).count()), 0)


if __name__ == "__main__":
    unittest.main()
