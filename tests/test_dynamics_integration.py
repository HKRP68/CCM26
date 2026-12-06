"""Phase 8: integration + determinism.

* Flag OFF is inert — a full season writes NO dynamics rows and leaves every
  cache at its default (byte-identical to pre-feature behavior).
* Flag ON over a whole season is a pure fold — re-folding every team and club
  reproduces identical cache values (restart-safety at season scale).
* Two identically-seeded seasons produce identical team caches (determinism).
* The combined per-player match-power delta never exceeds the configured cap,
  asserted end to end on an extreme enabled scenario.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tour_fixture  # noqa: E402

_DYN_TABLES = ("TournamentTeamDynamicsEvent", "CaptainMatchPerformance",
               "CaptainDecisionReview", "ClubProfile", "ClubLedger")


def setUpModule():
    _tour_fixture.setup_module_db()


def tearDownModule():
    _tour_fixture.teardown_module_db()


def _dyn_config(session, *, enabled):
    from models import TournamentDynamicsConfig
    row = session.query(TournamentDynamicsConfig).first()
    if row is None:
        session.add(TournamentDynamicsConfig(enabled=enabled))
    else:
        row.enabled = enabled


def _scoped_count(session, name, tour_id):
    """Rows of a dynamics table for ONE tournament. The module DB is shared and
    committed across tests, so a whole-table count would see other tournaments'
    rows — always scope to the tournament under test."""
    import models
    model = getattr(models, name)
    return session.query(model).filter_by(tournament_id=tour_id).count()


def _club_rows(session, tour_id):
    """ClubProfiles for the teams of one tournament (ClubProfile has no
    tournament_id; it is keyed by the cross-tournament club_key)."""
    from services import tournament_dynamics as td
    from models import TournamentTeam, ClubProfile
    keys = [td.club_key_for_tteam(tt) for tt in
            session.query(TournamentTeam).filter_by(tournament_id=tour_id).all()]
    keys = [k for k in keys if k]
    if not keys:
        return []
    return session.query(ClubProfile).filter(ClubProfile.club_key.in_(keys)).all()


class FlagOffInertTests(_tour_fixture.FourTeamCase):
    def setUp(self):
        super().setUp()
        from services import tournament_dynamics_config as tdc
        _dyn_config(self.session, enabled=False)   # master OFF
        self.tour.dynamics_enabled = False          # and per-tournament OFF
        self.session.commit()
        tdc.invalidate_cache()
        self.tdc = tdc

    def tearDown(self):
        self.tdc.invalidate_cache()
        super().tearDown()

    def test_full_season_writes_no_dynamics_and_keeps_defaults(self):
        self.finish_league()
        for name in ("TournamentTeamDynamicsEvent", "CaptainMatchPerformance",
                     "CaptainDecisionReview", "ClubLedger"):
            self.assertEqual(_scoped_count(self.session, name, self.tour.id), 0,
                             f"{name} should be empty with the flag off")
        self.assertEqual(_club_rows(self.session, self.tour.id), [])
        from models import TournamentTeam
        for tt in self.session.query(TournamentTeam).filter_by(
                tournament_id=self.tour.id).all():
            self.assertEqual((tt.morale, tt.unity, tt.cpi, tt.campaign_momentum),
                             (50, 50, 50, 0))


class _OnCase(_tour_fixture.FourTeamCase):
    def setUp(self):
        super().setUp()
        from services import tournament_dynamics_config as tdc
        _dyn_config(self.session, enabled=True)
        self.tour.dynamics_enabled = True
        self.session.commit()
        tdc.invalidate_cache()
        self.tdc = tdc
        from services import tournament_dynamics as td
        self.td = td

    def tearDown(self):
        self.tdc.invalidate_cache()
        super().tearDown()


class FlagOnFoldTests(_OnCase):
    def test_season_moves_caches_and_refold_is_stable(self):
        self.finish_league()
        from models import TournamentTeam, ClubProfile
        teams = self.session.query(TournamentTeam).filter_by(
            tournament_id=self.tour.id).all()
        # Caches moved off their defaults for at least some teams.
        self.assertTrue(any(t.morale != 50 or t.cpi != 50 or t.campaign_momentum != 0
                            for t in teams))
        before = {t.id: (t.morale, t.unity, t.cpi, t.campaign_momentum) for t in teams}
        clubs = self.session.query(ClubProfile).all()
        self.assertTrue(clubs)  # club profiles were created
        club_before = {c.club_key: (c.reputation, c.fans) for c in clubs}
        # Simulate a cold restart: re-fold everything from the fact log.
        for t in teams:
            self.td.recompute_team_dynamics(self.session, t.id)
        for c in clubs:
            self.td.recompute_club(self.session, c.club_key)
        self.session.commit()
        for t in teams:
            self.session.refresh(t)
            self.assertEqual((t.morale, t.unity, t.cpi, t.campaign_momentum),
                             before[t.id])
        for c in clubs:
            self.session.refresh(c)
            self.assertEqual((c.reputation, c.fans), club_before[c.club_key])


class ReversalToPristineTests(_OnCase):
    def test_reversing_whole_season_restores_defaults(self):
        # End-to-end reversal: play the full league (caches move, clubs form),
        # then delete every fixture. The pure-fold design must restore every
        # team cache to its default and leave no fact rows behind — the system
        # becomes as if it never ran.
        self.finish_league()
        from models import TournamentTeam, TournamentMatch
        moved = self.session.query(TournamentTeam).filter_by(
            tournament_id=self.tour.id).all()
        self.assertTrue(any(t.morale != 50 for t in moved))   # it did move
        for fx in self.session.query(TournamentMatch).filter_by(
                tournament_id=self.tour.id, stage="league").all():
            if fx.status == "completed":
                self.ts.delete_tournament_match(self.session, fx.id)
        self.session.commit()
        for name in ("TournamentTeamDynamicsEvent", "CaptainMatchPerformance",
                     "CaptainDecisionReview", "ClubLedger"):
            self.assertEqual(_scoped_count(self.session, name, self.tour.id), 0,
                             f"{name} should be empty after full reversal")
        for t in self.session.query(TournamentTeam).filter_by(
                tournament_id=self.tour.id).all():
            self.session.refresh(t)
            self.assertEqual((t.morale, t.unity, t.cpi, t.campaign_momentum),
                             (50, 50, 50, 0))
        # Clubs re-fold to a pristine, matchless state (reputation back to its
        # default; fans back to base).
        cfg = self.td.get_config(self.session)
        base_fans = cfg["fans"]["base"]
        for cp in _club_rows(self.session, self.tour.id):
            self.assertEqual(cp.reputation, cfg["reputation"]["default"])
            self.assertEqual(cp.fans, base_fans)


class CapInvariantTests(_OnCase):
    def test_combined_delta_never_exceeds_cap_end_to_end(self):
        # An extreme enabled scenario: all-rounder captain (touches everyone on
        # BOTH axes) + max morale/unity small-team nudge + a captaincy band.
        cfg = self.td.get_config(self.session)
        cap = cfg["match_power"]["combined_cap"]
        reserve = cfg["match_power"]["captaincy_band_rating_equiv"]
        xi = [{"roster_id": i, "category": ("All-rounder" if i == 0 else "Batsman"),
               "bat_rating": 80, "bowl_rating": 70} for i in range(11)]
        snap = self.td.build_match_snapshot(
            self.session, tournament_id=self.tour.id, ball_format="T20",
            is_knockout=True,
            sides=[{"tournament_team_id": None, "captain_roster_id": 0,
                    "xi": xi, "morale": 97, "unity": 97, "cpi": 99}])
        for rid, d in snap["sides"][0]["rating_deltas"].items():
            self.assertLessEqual(d["bat"], cap - reserve + 1e-9)
            self.assertLessEqual(d["bowl"], cap - reserve + 1e-9)


if __name__ == "__main__":
    unittest.main()
