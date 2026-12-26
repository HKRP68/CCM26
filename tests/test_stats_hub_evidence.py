"""Stats HQ Advanced: figures, scope, privacy, filters, and unknowns."""
from datetime import datetime
import json
from unittest.mock import patch

from test_stats_hub import HubCase, TOKEN
from services.stats_hub import evidence


class EvidenceWebTests(HubCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from models import TournamentMatch, TournamentQualificationSnapshot, TournamentStrictDay, TournamentTeam
        session = cls.Session()
        fixture = session.query(TournamentMatch).filter_by(tournament_id=cls.tid, status="completed").first()
        lines = json.loads(fixture.scorecard_json)
        own = next(l for l in lines if l.get("batted") and l["team_name"] == "Mumbai Masters")
        opponent = next(l for l in lines if l["team_name"] != "Mumbai Masters")
        team = session.query(TournamentTeam).filter_by(tournament_id=cls.tid, name=own["team_name"]).one()
        other = session.query(TournamentTeam).filter_by(tournament_id=cls.tid, name=opponent["team_name"]).one()
        cls.team, cls.player, cls.fixture = team.id, own["name"], fixture.id
        cls.runs = own["bat_runs"]
        cls.won = fixture.winner_team_id == team.id
        fixture.host_user_id, fixture.target_user_id = own["user_id"], opponent["user_id"]
        own.update(batting_position=1, rating=83, gender="female")
        uid, other_uid = str(own["user_id"]), str(opponent["user_id"])
        context = dict(team_by_user={uid: team.id, other_uid: other.id}, toss_winner_user_id=own["user_id"],
                       impact_players=[dict(in_roster_id=own["roster_id"], user_id=uid)],
                       sledging_covered=True, sledges=[dict(escalated=True, batter=own["name"], batting_team=team.name,
                           batter_rid=own["roster_id"], bowler=opponent["name"], bowling_team=other.name,
                           bowler_rid=opponent["roster_id"])],
                       managers={uid: dict(telegram_id=987654321, manager="987654321", team=team.name),
                                 other_uid: dict(telegram_id=987654322, manager="@Coach", team=other.name)})
        lines[0]["match_evidence"] = context
        lines[0]["match_potm"] = dict(roster_id=own["roster_id"], team=team.name)
        fixture.scorecard_json = json.dumps(lines)
        # Second match records the unnamed manager: it now makes the minimum
        # two-match manager leaderboard but their numerical Telegram ID is secret.
        second = next(f for f in session.query(TournamentMatch).filter_by(tournament_id=cls.tid, status="completed")
                      if f.id != fixture.id and team.id in (f.team1_id, f.team2_id))
        secondary = json.loads(second.scorecard_json)
        side_uid = str(next(l["user_id"] for l in secondary if l["team_name"] == team.name))
        secondary[0]["match_evidence"] = dict(team_by_user={side_uid: team.id},
            managers={side_uid: dict(telegram_id=987654321, manager=None, team=team.name)})
        second.scorecard_json = json.dumps(secondary)
        now = datetime(2026, 12, 10)
        session.add(TournamentStrictDay(tournament_id=cls.tid, team_id=team.id, day_key="2026-12-10",
                    due_json="[]", opened_at=now, deadline_at=now, status="missed",
                    decided_at=now, offender_tg_id=987654321, note="secret discipline note"))
        forecast = dict(available=True, stage="League", samples=30000, teams={str(team.id): team.name},
                        models={m: dict(primary="Top 4", teams=[dict(id=team.id, cutoffs=[
                            dict(label="Top 4", chance=chance, lower=chance-1, upper=chance+1, proof="sampled")])],
                            nrr_note="NRR proxy") for m, chance in (("neutral", 25), ("strength", 50))})
        session.add(TournamentQualificationSnapshot(tournament_id=cls.tid, revision="a", fixture_id=fixture.id,
                    fixture_no=fixture.match_no, captured_at=now, computed_at=now, inputs_json="secret snapshot input",
                    forecast_json=json.dumps(forecast)))
        session.add(TournamentQualificationSnapshot(tournament_id=cls.tid, revision="b", fixture_id=second.id,
                    fixture_no=second.match_no, captured_at=now, inputs_json="secret pending input"))
        session.commit()
        session.close()

    def setUp(self):
        super().setUp()
        from services.stats_hub.web import create_app
        patcher = patch("database.get_session", side_effect=self.Session)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = create_app(TOKEN).test_client()
        self.base = f"/api/t/{self.tid}/evidence"

    def ask(self, category, **params):
        answer = self.client.get(self.base, query_string=dict(category=category, **params))
        self.assertEqual(200, answer.status_code, answer.text)
        self.assertEqual(category, answer.json["category"])
        return answer.json

    def test_all_categories_are_public_safe_and_read_only(self):
        from sqlalchemy import event
        engine = self.session.get_bind()
        commits = []
        listen = lambda _conn: commits.append(1)
        event.listen(engine, "commit", listen)
        self.addCleanup(event.remove, engine, "commit", listen)
        for category in evidence.CATEGORIES:
            data = self.ask(category)
            self.assertIn("tables", data)
            self.assertIn("note", data)
            for hidden in ("987654321", "987654322", "secret discipline note", "secret snapshot input",
                           "secret pending input", "telegram_id", "owner_tg_id", "user_id"):
                self.assertNotIn(hidden, json.dumps(data), category)
            for t in data["tables"]:
                self.assertTrue(all(len(r) == len(t["columns"]) for r in t["rows"]), category)
        self.assertEqual([], commits)
        self.assertEqual(404, self.client.get(f"/api/t/{self.draft}/evidence").status_code)
        self.assertEqual(405, self.client.post(self.base).status_code)

    def test_match_evidence_boards_and_rating_filter(self):
        positions = self.ask("positions")
        self.assertTrue(any(row[0] == 1 and self.player in row[1] for row in positions["tables"][0]["rows"]))
        impact = self.ask("impact")
        if self.runs > 0:
            self.assertIn([f"{self.player} (Mumbai Masters)", self.runs, 1], impact["tables"][0]["rows"])
        self.assertEqual(1, impact["tables"][3]["rows"][0][1])
        self.assertTrue(self.ask("fights")["tables"][0]["rows"])
        self.assertTrue(self.ask("toss")["tables"][0]["rows"])
        self.assertTrue(self.ask("manager")["tables"][0]["rows"])
        self.assertEqual([], self.ask("rating", rating=82)["tables"][0]["rows"])
        if self.runs > 0:
            self.assertTrue(self.ask("rating", rating=83)["tables"][0]["rows"])
        self.assertTrue(self.ask("gender")["tables"][0]["rows"])
        self.assertIn(["Mumbai Masters", 1, 1, 0, 0, 0], self.ask("fairplay")["tables"][0]["rows"])

    def test_forecast_selection_and_pending(self):
        pending = self.ask("qual")
        self.assertIn("background worker", pending["note"])
        self.assertEqual(2, len(pending["fixtures"]))
        self.assertEqual(25, self.ask("qual", fixture=self.fixture)["tables"][0]["rows"][0][1])
        self.assertEqual(50, self.ask("qual", fixture=self.fixture, model="strength")["tables"][0]["rows"][0][1])
        self.assertIn("Historic odds are not invented", self.ask("qual", fixture=999999)["note"])
        self.assertEqual(1, self.ask("qualmin")["covered"])

    def test_dependency_and_validation(self):
        data = self.ask("dependency", team=self.team, player=self.player, threshold=self.runs)
        self.assertTrue(any(r[0] == "M1" and r[-1] == self.runs for r in data["tables"][0]["rows"]))
        for query in ("category=nope", "category=rating&rating=101", "category=qual&model=invalid",
                      "category=dependency&team=999999&player=X", "category=dependency&threshold=-1",
                      "category=dependency&team=1&player=X&player=x"):
            self.assertEqual(400, self.client.get(self.base+"?"+query).status_code, query)

    def test_fielding_board_parity(self):
        from services import statstour_fielding as F, statstour_advanced as A
        boards, coverage = F.leaderboards(self.session, self.tour, A.Query(), ((), (), ()), "")
        data = self.ask("fielding")
        self.assertEqual(coverage["evidence"], data["covered"])
        self.assertEqual([[r["name"], r["team"], r["value"], r["coverage"]] for r in boards["hands"]],
                         data["tables"][0]["rows"])


def test_js_report_selection_and_filters():
    """Exercise frontend logic without a network or a Telegram session."""
    import shutil
    import subprocess
    from pathlib import Path
    import pytest
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    subprocess.run([node, str(Path(__file__).with_name("statshub_evidence_ui_test.cjs"))], check=True, timeout=15)
