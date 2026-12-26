"""Gameplay match ID is not a fixture number or a tournament-match PK."""
import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

from test_stats_hub import HubCase, TOKEN


class FixtureMatchIdTests(HubCase):
    def test_reserved_game_id_visible_immediately_and_cleared_on_release(self):
        from models import Match, TournamentMatch
        from services import league_schedule_service as L, tournament_webapp as W
        from services import cl_tournament_view as V, cl_tournament_rich as R
        from services.stats_hub import book, views
        from services.stats_hub.web import create_app

        fx = self.session.query(TournamentMatch).filter_by(tournament_id=self.tid, status="scheduled").one()
        fixture_id, number = fx.id, fx.match_no
        linked = L.reserve_fixture(self.session, self.tid, fx.team1_id, fx.team2_id)
        self.assertEqual(fixture_id, linked.id)
        self.assertIsNone(W._fixture(linked, {}, None)["match_id"])
        previous = self.session.query(Match).filter_by(tournament_id=self.tid).first()
        m = Match(id=124373, user1_id=previous.user1_id, user2_id=previous.user2_id,
                  tournament_id=self.tid, status="active", overs=20)
        self.session.add(m)
        self.session.flush()
        self.assertEqual(fixture_id, L.bind_fixture_match(self.session, fixture_id, m.id).id)
        self.session.commit()

        with patch("database.get_session", side_effect=self.Session):
            client = create_app(TOKEN).test_client()
            fixture = next(f for f in client.get(f"/api/t/{self.tid}").json["fixtures"] if f["id"] == fixture_id)
            self.assertEqual((fixture_id, number, 124373, "live"), (fixture["id"], fixture["match_no"], fixture["match_id"], fixture["status"]))
            detail = client.get(f"/api/t/{self.tid}/match/{fixture_id}").json["head"]
            self.assertEqual(124373, detail["match_id"])
        self.assertIn("Game #124373", V.render_fixtures(self.session, self.tour))
        self.assertIn("Game #124373", json.dumps(R.fixtures_blocks(self.session, self.tour), ensure_ascii=False))
        self.assertEqual(124373, W._fixture(linked, {}, None)["match_id"])
        self.assertEqual(number, W._fixture(linked, {}, None)["match_no"])

        # Read-only completed results also retain their underlying identifier.
        completed = next(f for f in book.read(self.session, self.tour).matches if f.match_id)
        self.assertEqual(completed.match_id, views._result(completed)["match_id"])

        L.release_fixture(self.session, fixture_id, match_id=m.id)
        self.session.commit()
        self.session.refresh(linked)
        self.assertEqual("scheduled", linked.status)
        self.assertIsNone(W._fixture(linked, {}, None)["match_id"])


def test_main_miniapp_fixture_card_shows_game_id_without_replacing_fixture():
    import pytest
    node = shutil.which("node")
    if not node:
        pytest.skip("Node unavailable")
    path = Path(__file__).resolve().parents[1] / "templates" / "webapp.html"
    script = r"""
const assert = require("node:assert/strict"), fs = require("node:fs"), vm = require("node:vm");
const source = fs.readFileSync(process.argv[1], "utf8");
const ctx = vm.createContext({tnData:{my_team_ids:[]},tnLogo:()=>"",tnTeamName:()=>"Team",escapeHtml:String});
vm.runInContext(source.slice(source.indexOf("function tnFixtureCard("), source.indexOf("function tnHighlight(")),ctx);
const base={id:99,match_no:12,stage_label:"League",status:"live",has_scorecard:true};
ctx.fx={...base,match_id:124373};
const text=vm.runInContext("tnFixtureCard(fx)",ctx);
assert.match(text,/Match 12/);
assert.match(text,/Game #124373/);
assert.match(text,/openTournamentScorecard\(99\)/);
ctx.fx={...base,status:"scheduled",match_id:null,has_scorecard:false};
assert.doesNotMatch(vm.runInContext("tnFixtureCard(fx)",ctx),/Game #/);
"""
    subprocess.run([node, "-e", script, str(path)], check=True, timeout=15)
