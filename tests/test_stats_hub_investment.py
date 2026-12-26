"""Both auction and franchise draft use actual linked, sold contract evidence."""
from datetime import datetime
import json
from unittest.mock import patch

from test_stats_hub import HubCase, TOKEN
from services.stats_hub import investment


class InvestmentTests(HubCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from models import (AuctionSeason, AuctionFranchise, AuctionLot, AuctionTrade,
                            FranchiseDraftPick, LeagueSeason, LeagueSeries, Player,
                            Tournament, TournamentMatch)
        session = cls.Session()
        tour = session.get(Tournament, cls.tid)
        source = AuctionSeason(name="S2 acquisitions", status="completed", league_id=tour.league_id)
        # Another season on the same league must never be selected by recency.
        other = AuctionSeason(name="Do not mix this season", status="completed", league_id=tour.league_id)
        series = LeagueSeries(name="Test Series")
        session.add_all([source, other, series]); session.flush()
        session.add(LeagueSeason(series_id=series.id, season_no=2, league_id=tour.league_id,
                                tournament_id=tour.id, auction_season_id=source.id))
        mum = AuctionFranchise(season_id=source.id, name="Mumbai Masters", owner_tg_id=987654321)
        delhi = AuctionFranchise(season_id=source.id, name="Delhi Dynamos")
        other_team = AuctionFranchise(season_id=other.id, name="Mumbai Masters")
        session.add_all([mum, delhi, other_team]); session.flush()
        now = datetime(2026, 11, 25)

        def lot(letter, acquisition, price, *, status="sold", player_name=None, season=None, team=None):
            master = session.query(Player).filter_by(name=f"MUM Player{letter}").one()
            row = AuctionLot(season_id=(season or source).id, player_id=master.id,
                             name=player_name or master.name, rating=83, category=master.category, lot_no=ord(letter)-64,
                             status=status, acquisition=acquisition, sold_to_id=(team or mum).id if status=="sold" else None,
                             sold_price_lakh=price, sold_at=now if status=="sold" else None)
            session.add(row); session.flush()
            return row
        a = lot("A", "auction", 600)
        b = lot("B", "drafted", 300)
        c = lot("C", "drafted", 120)
        d = lot("D", "retained", 0)
        e = lot("E", "rtm", 500)
        f = lot("F", "auction", 800)
        lot("G", "auction", None, status="unsold")
        lot("H", "autofill", None)
        lot("I", "auction", 999999, season=other, team=other_team)
        # Same printed name, different card identity and no appearances.
        unknown = Player(name="MUM PlayerA", rating=99, category="Batsman", version="Alternative", country="India", bat_hand="Right", bowl_hand="Right", bowl_style="Fast")
        session.add(unknown); session.flush()
        session.add(AuctionLot(season_id=source.id, player_id=unknown.id, name="MUM PlayerA",
                               rating=99, lot_no=99, status="sold", acquisition="auction", sold_to_id=delhi.id, sold_price_lakh=100))
        session.add(FranchiseDraftPick(season_id=source.id, overall_no=7, franchise_id=mum.id, lot_id=b.id, price_lakh=300, actor_tg_id=987654321))
        # Trade after signing excludes the individual from value rankings.
        session.add(AuctionTrade(season_id=source.id, team_a_id=delhi.id, team_b_id=mum.id,
                                status="completed", lots_a_json=json.dumps([f.id]), lots_b_json="[]",
                                phase="mid_season", cash_lakh=1234, completed_at=datetime(2026, 12, 4), note="secret trade note"))
        # Pre-signing rights trade should not spoil a later valid draft signing.
        session.add(AuctionTrade(season_id=source.id, team_a_id=delhi.id, team_b_id=mum.id,
                                status="completed", lots_a_json=json.dumps([b.id]), lots_b_json="[]",
                                phase="pre_auction", completed_at=datetime(2026, 11, 20)))
        cls.source_id = source.id
        # Three real completed matches for Mumbai: explicit deterministic
        # aggregate lines and award evidence for those cards.
        count = 0
        for match in session.query(TournamentMatch).filter_by(tournament_id=cls.tid, status="completed"):
            lines = json.loads(match.scorecard_json)
            own = [ln for ln in lines if ln["team_name"] == "Mumbai Masters"]
            if not own:
                continue
            count += 1
            by = {ln["player_id"]: ln for ln in own}
            by[a.player_id].update(batted=True, bat_runs=10, bat_balls=20)
            by[b.player_id].update(bowled=True, bowl_wickets=2, bowl_balls=12)
            by[d.player_id].update(batted=True, bat_runs=5, bat_balls=15)
            by[e.player_id].update(bowled=True, bowl_wickets=0, bowl_balls=12)
            by[f.player_id].update(batted=True, bat_runs=20, bat_balls=20)
            lines[0]["match_potm"] = dict(name=by[a.player_id]["name"], team="Mumbai Masters",
                                          player_id=a.player_id, roster_id=by[a.player_id]["roster_id"])
            match.scorecard_json = json.dumps(lines)
        assert count == 3
        session.commit(); session.close()

    def setUp(self):
        super().setUp()
        from services.stats_hub.web import create_app
        patcher = patch("database.get_session", side_effect=self.Session)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = create_app(TOKEN).test_client()
        self.base = f"/api/t/{self.tid}/evidence?category=investment"

    def ask(self, source="all"):
        response = self.client.get(self.base + "&source=" + source)
        self.assertEqual(200, response.status_code, response.text)
        return response.json

    def named(self, data, name):
        return next(t for t in data["tables"] if t["title"] == name)["rows"]

    def test_both_channels_and_exact_recorded_costs(self):
        data = self.ask()
        self.assertEqual(8, data["summary"]["Recorded signings"])
        costs = self.named(data, "Costliest signed contracts")
        self.assertTrue(any(r[0]=="MUM PlayerA" and r[1]=="Mumbai Masters" and r[2]=="Auction" and r[5]==600 and r[6]==3 and r[7]==30 for r in costs))
        self.assertTrue(any(r[0]=="MUM PlayerB" and r[2]=="Draft #7" and r[5]==300 and r[8]==6 for r in costs))
        self.assertTrue(any(r[0]=="MUM PlayerC" and r[2]=="Expansion draft" for r in costs))
        self.assertTrue(any(r[0]=="MUM PlayerD" and r[2]=="Retained" and r[5]==0 for r in costs))
        self.assertFalse(any(r[5]==999999 or r[0]=="MUM PlayerG" for r in costs))
        self.assertTrue(any(r[0]=="MUM PlayerA" and r[1]=="Delhi Dynamos" and r[6] is None for r in costs))
        self.assertEqual(4, self.ask("auction")["summary"]["Recorded signings"])
        self.assertEqual(2, self.ask("draft")["summary"]["Recorded signings"])
        self.assertEqual(1, self.ask("retained")["summary"]["Recorded signings"])
        self.assertEqual(1, self.ask("other")["summary"]["Recorded signings"])

    def test_values_by_opportunity_and_transfers(self):
        data = self.ask()
        runs = self.named(data, "Best value per run")
        wickets = self.named(data, "Best value per wicket")
        potm = self.named(data, "Best value per POTM")
        self.assertTrue(any(r[0]=="MUM PlayerA" and r[-1]==20.0 for r in runs))
        self.assertTrue(any(r[0]=="MUM PlayerB" and r[-1]==50.0 for r in wickets))
        self.assertTrue(any(r[0]=="MUM PlayerD" and r[-1]==0.0 for r in runs))
        self.assertTrue(any(r[0]=="MUM PlayerA" and r[-1]==200.0 for r in potm))
        self.assertFalse(any(r[0]=="MUM PlayerF" for r in runs))
        self.assertIn("Transferred", next(r[-1] for r in self.named(data,"Costliest signed contracts") if r[0]=="MUM PlayerF"))
        self.assertEqual(1,data["summary"]["Transferred contracts"])
        self.assertTrue(any(r[0]=="MUM PlayerE" and r[-1]=="0 wickets from 36 legal balls"
                            for r in self.named(data, "Costly contracts with zero output")))
        self.assertFalse(any(r[0]=="MUM PlayerE" for r in wickets))

    def test_bot_uses_same_draft_report(self):
        from handlers import tournament_evidence
        with patch.object(tournament_evidence, "get_session", side_effect=self.Session):
            result = tournament_evidence.report(self.tid, "investment", "draft")
            self.assertIn("Draft #7", result)
            self.assertIn("300", result)
            self.assertNotIn("MUM PlayerA", result)
            self.assertIn("Best value per wicket", result)

    def test_public_read_only_and_invalid_source(self):
        from sqlalchemy import event
        engine = self.session.get_bind()
        commits = []
        fn = lambda _: commits.append(1)
        event.listen(engine, "commit", fn); self.addCleanup(event.remove, engine, "commit", fn)
        rendered = json.dumps(self.ask())
        for secret in ("987654321", "secret trade note", "actor_tg_id", "owner_tg_id", "Do not mix this season"):
            self.assertNotIn(secret, rendered)
        self.assertEqual([], commits)
        self.assertEqual(400, self.client.get(self.base + "&source=bad").status_code)
        self.assertEqual(404, self.client.get(f"/api/t/{self.draft}/evidence?category=investment").status_code)
        self.assertEqual(405, self.client.post(self.base).status_code)
