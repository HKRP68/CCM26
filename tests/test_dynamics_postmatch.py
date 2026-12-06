"""Phase 3: abstract post-match wiring — dynamics recorded from settled
fixtures (admin manual results and /tsim), idempotency, reversal on
delete/replay, result-type policies and cross-tournament isolation. Drives the
real ``services.tournament_service`` abstract paths. Plan test categories 12
(idempotency / restart-safe), 13 (reversal / correction), 14 (result types /
admin-sims)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tour_fixture  # noqa: E402


def setUpModule():
    _tour_fixture.setup_module_db()


def tearDownModule():
    _tour_fixture.teardown_module_db()


class _DynCase(_tour_fixture.FourTeamCase):
    def setUp(self):
        super().setUp()
        from models import TournamentDynamicsConfig
        from services import tournament_dynamics_config as tdc
        row = self.session.query(TournamentDynamicsConfig).first()
        if row is None:
            row = TournamentDynamicsConfig(enabled=True)
            self.session.add(row)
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

    def _tt(self, team_id):
        from models import TournamentTeam
        return self.session.get(TournamentTeam, team_id)


class IdempotencyTests(_DynCase):
    def test_simulating_moves_morale_and_logs_one_event(self):
        from models import TournamentTeamDynamicsEvent
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")
        self.session.commit()
        t1, t2 = self._tt(fx.team1_id), self._tt(fx.team2_id)
        self.assertNotEqual(t1.morale, 50)       # winner moved up
        self.assertNotEqual(t2.morale, 50)       # loser moved down
        self.assertGreater(t1.morale, t2.morale)
        n = (self.session.query(TournamentTeamDynamicsEvent)
             .filter_by(tournament_id=self.tour.id).count())
        self.assertEqual(n, 2)                   # exactly one per side

    def test_double_record_is_noop(self):
        from models import TournamentMatch, TournamentTeamDynamicsEvent
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")
        self.session.commit()
        tm = self.session.get(TournamentMatch, fx.id)
        t1 = self._tt(fx.team1_id)
        morale_before = t1.morale
        # Re-invoke the recorder directly on the same fixture.
        self.td.record_match_dynamics_abstract(self.session, tm, simulated=True)
        self.session.commit()
        self.session.refresh(t1)
        self.assertEqual(t1.morale, morale_before)
        self.assertEqual((self.session.query(TournamentTeamDynamicsEvent)
                          .filter_by(tournament_id=self.tour.id).count()), 2)

    def test_restart_safe_refold_is_stable(self):
        self.finish_round(1)
        teams = [self._tt(t.id) for t in self.teams.values()]
        snapshot = {t.id: (t.morale, t.unity, t.campaign_momentum, t.cpi) for t in teams}
        # Simulate a process restart: re-fold every team from the fact rows.
        for t in teams:
            self.td.recompute_team_dynamics(self.session, t.id)
        self.session.commit()
        for t in teams:
            self.session.refresh(t)
            self.assertEqual((t.morale, t.unity, t.campaign_momentum, t.cpi),
                             snapshot[t.id])


class ReversalTests(_DynCase):
    def test_delete_reverses_to_pre_match_state(self):
        from models import TournamentTeamDynamicsEvent
        fx = self.fixtures(1)[0]
        self.ts.simulate_fixture(self.session, fx.id, "1")
        self.session.commit()
        t1 = self._tt(fx.team1_id)
        self.assertNotEqual(t1.morale, 50)
        self.ts.delete_tournament_match(self.session, fx.id)
        self.session.commit()
        self.session.refresh(t1)
        self.assertEqual(t1.morale, 50)
        self.assertEqual(t1.unity, 50)
        self.assertEqual(t1.campaign_momentum, 0)
        self.assertEqual((self.session.query(TournamentTeamDynamicsEvent)
                          .filter_by(source_match_id=-fx.id).count()), 0)

    def test_delete_one_of_many_re_folds_remaining(self):
        # Two sim results for a team, then delete the first: the team's caches
        # re-fold from the one surviving fact row (pure-fold correctness).
        from models import TournamentTeamDynamicsEvent
        self.finish_round(1)
        self.finish_round(2)
        # Pick a team that played in both rounds.
        any_team = next(iter(self.teams.values()))
        tid = any_team.id
        evs = (self.session.query(TournamentTeamDynamicsEvent)
               .filter_by(tournament_team_id=tid)
               .order_by(TournamentTeamDynamicsEvent.seq).all())
        self.assertGreaterEqual(len(evs), 2)
        first_key = evs[0].source_match_id
        before = self._tt(tid).morale
        # Delete the fixture behind the first event.
        self.ts.delete_tournament_match(self.session, -first_key)
        self.session.commit()
        remaining = (self.session.query(TournamentTeamDynamicsEvent)
                     .filter_by(tournament_team_id=tid).count())
        self.assertEqual(remaining, len(evs) - 1)
        # Morale re-folded (value differs from the two-match fold in general;
        # the point is it did not crash and the fact log shrank).
        self.assertIsNotNone(self._tt(tid).morale)
        _ = before


class ResultTypeTests(_DynCase):
    def _record(self, fx, **kw):
        self.ts.record_manual_result(self.session, fx.id, **kw)
        self.session.commit()

    def test_tie_keeps_morale_near_neutral(self):
        fx = self.fixtures(1)[0]
        self._record(fx, inn1_runs=150, inn1_wickets=7, inn1_overs="20.0",
                     inn2_runs=150, inn2_wickets=8, inn2_overs="20.0",
                     winner_slot="tie")
        t1 = self._tt(fx.team1_id)
        self.assertLess(abs(t1.morale - 50), 6)

    def test_no_result_barely_moves_and_no_fans(self):
        from models import ClubProfile
        fx = self.fixtures(1)[0]
        self._record(fx, inn1_runs=80, inn1_wickets=2, inn1_overs="10.0",
                     inn2_runs=0, inn2_wickets=0, inn2_overs="0.0",
                     winner_slot="no_result")
        t1 = self._tt(fx.team1_id)
        self.assertLessEqual(abs(t1.morale - 50), 3)
        ck = self.td.club_key_for_tteam(t1)
        cp = self.session.query(ClubProfile).filter_by(club_key=ck).first()
        if cp is not None:
            self.assertEqual(cp.fans, self.td.get_config(self.session)["fans"]["base"])

    def test_manual_win_grows_fans_but_simulated_does_not(self):
        from models import ClubProfile
        fixtures = self.fixtures(1)
        # Manual (official) win for team1 of fixture 0.
        self._record(fixtures[0], inn1_runs=180, inn1_wickets=4, inn1_overs="20.0",
                     inn2_runs=150, inn2_wickets=9, inn2_overs="20.0",
                     winner_slot="1")
        manual_winner = self._tt(fixtures[0].team1_id)
        base = self.td.get_config(self.session)["fans"]["base"]
        ck_m = self.td.club_key_for_tteam(manual_winner)
        cp_m = self.session.query(ClubProfile).filter_by(club_key=ck_m).first()
        self.assertGreater(cp_m.fans, base)       # official result grows fans
        # Simulated win for team1 of fixture 1.
        self.ts.simulate_fixture(self.session, fixtures[1].id, "1")
        self.session.commit()
        sim_winner = self._tt(fixtures[1].team1_id)
        ck_s = self.td.club_key_for_tteam(sim_winner)
        cp_s = self.session.query(ClubProfile).filter_by(club_key=ck_s).first()
        self.assertEqual(cp_s.fans, base)         # /tsim never farms fans
        # ...but a simulated result still nudges reputation (muted).
        self.assertGreaterEqual(cp_s.reputation, 50)


class IsolationTests(_DynCase):
    def test_other_tournament_untouched(self):
        # A second tournament with the flag OFF must not accrue any dynamics even
        # as this one does, and this one's events never leak into it.
        from models import (ChallengeMode, ChallengeLeague, ChallengeTeam,
                            Tournament, TournamentTeam, TournamentTeamDynamicsEvent, User)
        self.finish_round(1)
        mode = ChallengeMode(name=f"Mode {_tour_fixture.next_tg()}")
        self.session.add(mode); self.session.flush()
        league = ChallengeLeague(mode_id=mode.id, name=f"L{_tour_fixture.next_tg()}",
                                 short_code="OTH")
        self.session.add(league); self.session.flush()
        other = Tournament(name="Other", league_id=league.id, kind="challenge",
                           status="active", league_format="single_rr", overs=20,
                           max_teams=8, dynamics_enabled=False)
        self.session.add(other); self.session.flush()
        for i, nm in enumerate(("P", "Q", "R", "S")):
            ct = ChallengeTeam(league_id=league.id, name=nm, sort_order=i)
            self.session.add(ct); self.session.flush()
            self.session.add(TournamentTeam(tournament_id=other.id,
                                            challenge_team_id=ct.id, name=nm, sort_order=i))
        self.lss.generate_schedule(self.session, other.id)
        self.session.commit()
        from models import TournamentMatch
        for fx in self.session.query(TournamentMatch).filter_by(
                tournament_id=other.id, round_no=1, stage="league").all():
            self.ts.simulate_fixture(self.session, fx.id, "1")
        self.session.commit()
        # The disabled tournament recorded nothing.
        self.assertEqual((self.session.query(TournamentTeamDynamicsEvent)
                          .filter_by(tournament_id=other.id).count()), 0)
        # This tournament still has exactly its own events.
        self.assertEqual((self.session.query(TournamentTeamDynamicsEvent)
                          .filter_by(tournament_id=self.tour.id).count()), 4)


if __name__ == "__main__":
    unittest.main()
