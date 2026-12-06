"""Phase 7: UI touchpoints — the Team Management view and its flag-gating, and
the per-team Mini App dynamics payload. Presentation only; these assert the new
surfaces appear when the system is on and vanish cleanly when it is off."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tour_fixture  # noqa: E402


def setUpModule():
    _tour_fixture.setup_module_db()


def tearDownModule():
    _tour_fixture.teardown_module_db()


class _UICase(_tour_fixture.FourTeamCase):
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
        from services import cl_tournament_view as ctv
        self.ctv = ctv

    def tearDown(self):
        self.tdc.invalidate_cache()
        super().tearDown()

    def _disable_master(self):
        from models import TournamentDynamicsConfig
        self.session.query(TournamentDynamicsConfig).first().enabled = False
        self.session.commit()
        self.tdc.invalidate_cache()


class ViewsForTests(_UICase):
    def test_management_tab_present_when_opted_in(self):
        self.assertIn("management", self.ctv.views_for(self.tour))

    def test_management_tab_absent_when_not_opted_in(self):
        self.tour.dynamics_enabled = False
        self.session.commit()
        self.assertNotIn("management", self.ctv.views_for(self.tour))


class RenderTests(_UICase):
    def test_renders_team_stats_when_enabled(self):
        self.finish_round(1)   # moves morale/unity, creates club profiles
        text = self.ctv.render_team_dynamics(self.session, self.tour)
        self.assertIn("Team Management", text)
        self.assertIn("Morale", text)
        self.assertIn("CPI", text)
        # Every team is listed.
        for tt in self.teams.values():
            self.assertIn(tt.name, text)

    def test_render_says_off_when_master_disabled(self):
        self._disable_master()
        text = self.ctv.render_team_dynamics(self.session, self.tour)
        self.assertIn("off for this tournament", text)
        self.assertNotIn("Morale", text)

    def test_dispatch_via_render(self):
        out = self.ctv.render(self.session, self.tour, "management")
        self.assertIn("Team Management", out)


class RichManagementTests(_UICase):
    def test_native_table_details_and_html_team_expansion(self):
        from services import ctour_management as M, cl_tournament_rich as rich
        self.finish_round(1)
        data = M.load(self.session, self.tour)
        blocks = rich.management_blocks(self.session, self.tour, data=data)
        self.assertTrue(any(b["type"] == "table" for b in blocks))
        self.assertEqual(len([b for b in blocks if b["type"] == "details"]), len(self.teams))
        row = data["rows"][0]
        expanded = M.load(self.session, self.tour, team_id=row["id"])
        self.assertEqual(expanded["selected"]["id"], row["id"])
        self.assertIn("Last recorded captain", M.html(self.tour, expanded))
        self.assertIsNone(M.load(self.session, self.tour, team_id=-1)["selected"])

    def test_challenge_data_designation_visible_before_first_match(self):
        import json
        from models import ChallengeTeam, ChallengePlayer
        from services import ctour_management as M, tournament_dynamics as TD
        from services.captain_broadcast_branding import player_revision, designated_captain
        team = next(iter(self.teams.values()))
        franchise = self.session.get(ChallengeTeam, team.challenge_team_id)
        player = ChallengePlayer(team_id=franchise.id, name="Designated Test Captain")
        self.session.add(player)
        self.session.flush()
        franchise.broadcast_branding_json = json.dumps({
            "captain_id": player.id, "captain_revision": player_revision(player)})
        self.session.flush()
        data = M.load(self.session, self.tour, team_id=team.id)
        self.assertEqual(data["selected"]["designated_captain"], player.name)
        self.assertIsNone(data["selected"]["captain"])
        self.assertIn(player.name, M.html(self.tour, data))
        self.assertEqual(TD._branding_captain(self.session, franchise.id,
                                              [{"roster_id": player.id}]), player.id)
        self.assertIsNone(TD._branding_captain(self.session, franchise.id, []))
        other = next(tt for tt in self.teams.values() if tt.id != team.id)
        wrong = self.session.get(ChallengeTeam, other.challenge_team_id)
        wrong.broadcast_branding_json = franchise.broadcast_branding_json
        self.assertIsNone(designated_captain(self.session, wrong))
        franchise.broadcast_branding_json = "{}"
        self.assertIsNone(TD._branding_captain(self.session, franchise.id,
                                              [{"roster_id": player.id}]))
        self.assertIsNone(M.load(self.session, self.tour, team_id=team.id)["selected"]["designated_captain"])

    def test_sort_clamp_and_disabled(self):
        from services import ctour_management as M
        for i, team in enumerate(self.teams.values()):
            team.cpi = i * 10
        self.session.flush()
        data = M.load(self.session, self.tour, page=999, metric="cpi")
        self.assertEqual(data["page"], data["pages"])
        self.assertEqual([r["cpi"] for r in data["rows"]], [30, 20, 10, 0])
        self._disable_master()
        data = M.load(self.session, self.tour)
        self.assertFalse(data["enabled"])
        self.assertEqual(data["rows"], [])
        self.assertFalse(any(b["type"] == "table" for b in M.blocks(self.tour, data)))


class WebappPayloadTests(_UICase):
    def test_team_dynamics_payload_shape(self):
        from services import tournament_webapp
        self.finish_round(1)
        tt = next(iter(self.teams.values()))
        pay = tournament_webapp._team_dynamics_payload(self.session, tt)
        for key in ("morale", "unity", "cpi", "momentum", "reputation",
                    "reputation_tier", "fans", "last_review"):
            self.assertIn(key, pay)
        self.assertIsInstance(pay["morale"], int)
        # A simulated round created a club profile → reputation/fans present.
        self.assertIsNotNone(pay["reputation"])
        self.assertIsNotNone(pay["fans"])

    def test_payload_last_review_absent_without_review(self):
        from services import tournament_webapp
        tt = next(iter(self.teams.values()))
        pay = tournament_webapp._team_dynamics_payload(self.session, tt)
        self.assertIsNone(pay["last_review"])

    def test_payload_preserves_zero_cpi_and_reputation(self):
        # A genuine 0 must serialize as 0, not the 50 default (parity with the
        # Telegram management renderer).
        from services import tournament_webapp
        from models import ClubProfile
        self.finish_round(1)
        tt = next(iter(self.teams.values()))
        tt.cpi = 0
        from services import tournament_dynamics as td
        cp = self.session.query(ClubProfile).filter_by(
            club_key=td.club_key_for_tteam(tt)).first()
        cp.reputation = 0
        self.session.flush()
        pay = tournament_webapp._team_dynamics_payload(self.session, tt)
        self.assertEqual(pay["cpi"], 0)
        self.assertEqual(pay["reputation"], 0)


if __name__ == "__main__":
    unittest.main()
