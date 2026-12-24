"""What Stats HQ takes from the main bot's /cricinfo website: a league's whole archive."""
import csv
import io
import json
import unittest
import zipfile
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_stats_commands import BotCase  # sets the environment up first
import models
from handlers import stats_bot as H
from services.stats_hub import archive, records
from services.stats_hub.web import create_app

SECRETS = ("Secret XI", "Hidden Hero", "Quiet Ground", "Hidden Draft Cup")


class ArchiveCase(BotCase):
    """Season 1 typed in by hand, 2 saved totals, 3 being played, 4 a draft with things in it."""

    def setUp(self):
        super().setUp()
        for kept in (records, archive):
            kept.clear()
            self.addCleanup(kept.clear)
        s = self.session
        self.series = models.LeagueSeries(name="CMU Cup")
        saved = models.StatsSeason(name="Cup S2", kind="challenge", league_id=901)
        s.add_all([self.series, saved])
        s.flush()
        star = s.query(models.TournamentPlayerStats).filter_by(tournament_id=self.tour_id).order_by(models.TournamentPlayerStats.bat_runs.desc()).first()
        self.star, self.star_runs = star.name, star.bat_runs
        s.add(models.StatsSeasonPlayer(season_id=saved.id, name=star.name, team_name="Old Kings", matches=2, bat_innings=2, bat_runs=70, bat_balls=50, bat_outs=1))
        finished = s.query(models.TournamentMatch).filter_by(tournament_id=self.tour_id, status="completed").first()
        lines = json.loads(finished.scorecard_json)
        for line in lines:
            line.update(name="Hidden Hero", team_name="Secret XI")
        teams = [models.TournamentTeam(tournament_id=self.draft_id, name=name, short_name=name[:3]) for name in ("Secret XI", "Secret Two")]
        s.add_all(teams)
        s.flush()
        s.add(models.TournamentMatch(tournament_id=self.draft_id, team1_id=teams[0].id, team2_id=teams[1].id, status="completed", stage="league", round_no=1, match_no=1,
                                     venue="Quiet Ground", inn1_runs=300, inn2_runs=1, winner_team_id=teams[0].id, scorecard_json=json.dumps(lines), completed_at=datetime(2026, 12, 9)))
        link = lambda no, **k: models.LeagueSeason(series_id=self.series.id, season_no=no, **k)
        s.add_all([link(1), link(2, stats_season_id=saved.id), link(3, tournament_id=self.tour_id), link(4, tournament_id=self.draft_id, name="Hidden Draft Cup")])
        s.commit()
        self.key = f"s{self.series.id}"
        self.client = create_app(token="1:x").test_client()

    def read(self, page, ref="all", /, **given):
        return self.client.get(f"/api/seasons/{self.key}/{ref}/{page}", query_string=given)


class PageTests(ArchiveCase):
    def test_a_draft_season_is_nowhere(self):
        for kind in ("matches", "explore", "records", "grounds", "versus", "trades"):
            answer = self.read(kind)
            self.assertEqual(200, answer.status_code, kind)
            for word in SECRETS:
                self.assertNotIn(word, answer.get_data(as_text=True), kind)
            self.assertEqual(404, self.read(kind, "4").status_code, kind)
        for given in (dict(kind="versus", kind_="players", a="Hidden Hero", b=self.star), dict(kind="versus", a="Secret XI", b="Mumbai Masters")):
            answer = self.client.get(f"/api/seasons/{self.key}/all/versus", query_string=dict(kind=given.get("kind_", ""), a=given["a"], b=given["b"]))
            self.assertEqual(["message"], list(answer.json))
        for kind, name in (("person", "Hidden Hero"), ("grounds", "Quiet Ground")):
            self.assertEqual(404, self.read(kind, name=name).status_code)
        for path in ("4.xlsx", "4.csv"):
            self.assertEqual(404, self.client.get(f"/download/{self.key}/{path}").status_code)
        self.assertEqual(404, self.client.get(f"/download/t/{self.draft_id}.csv").status_code)
        self.assertNotIn("Secret", self.client.get(f"/download/{self.key}/all.csv").get_data(as_text=True))

    def test_unknown_addresses(self):
        for path in (f"/api/seasons/{self.key}/9/matches", f"/api/seasons/{self.key}/x/matches", "/api/seasons/s999/all/matches", "/api/seasons/challenge/all/matches",
                     f"/api/seasons/{self.key}/all/nothing", f"/download/{self.key}/all.exe", f"/download/{self.key}/all.csv?layout=x", "/download/t/x.csv"):
            self.assertEqual(404, self.client.get(path).status_code, path)

    def test_the_explorer_adds_up(self):
        all_time = self.read("explore", player=self.star).json
        self.assertEqual((self.star_runs + 70, 1), (all_time["rows"][0]["r"], all_time["saved"]))
        self.assertEqual(self.star_runs, self.read("explore", "3", player=self.star).json["rows"][0]["r"])
        whole = self.read("explore", "3").json
        self.assertEqual((6, 25), (whole["matches"], len(whole["rows"])))
        pages = [self.read("explore", "3", page=n).json["rows"] for n in (1, 2)]
        self.assertEqual(whole["total"], len({p["name"] for rows in pages for p in rows}))
        against = [self.read("explore", "3", player=self.star, opponent=team).json["rows"] for team in whole["opponents"]]
        self.assertEqual(self.star_runs, sum(rows[0]["r"] for rows in against if rows))
        self.assertEqual([], self.read("explore", pitch="moon dust").json["rows"])
        self.assertEqual(200, self.read("explore", page="'", by="x", team="x" * 500).status_code)

    def test_records_lead_to_their_match(self):
        data = self.read("records", key="hs").json
        first = data["rows"][0]
        self.assertEqual((1, self.tour_id, "3"), (first["rank"], first["t"], first["ref"]))
        self.assertEqual(200, self.client.get(f"/api/t/{first['t']}/match/{first['m']}").status_code)
        self.assertEqual({"Mumbai Masters"}, {r["name"] for r in self.read("records", key="total", q="mumbai").json["rows"]})
        self.assertTrue(self.read("records", key="partnership").json["rows"])

    def test_a_ground(self):
        venue = self.read("grounds").json["venues"][0]
        self.assertEqual(("Eden Gardens", 6), (venue["name"], venue["m"]))
        data = self.read("grounds", name="Eden Gardens").json
        self.assertEqual((6, venue["chased"]), (data["m"], data["chases"]))
        self.assertEqual(sorted((p["r"] for p in data["bat"]), reverse=True), [p["r"] for p in data["bat"]])

    def test_head_to_head(self):
        names = self.read("versus").json["names"]
        self.assertEqual(4, len(names))
        met = self.read("versus", a="Mumbai Masters", b="Delhi Dynamos").json
        self.assertEqual(met["met"], met["a"]["won"] + met["b"]["won"] + met["tied"] + met["nr"])
        self.assertEqual(met["met"], len(met["games"]))
        people = self.read("explore", "3").json["rows"]
        one, two = self.star, next(p["name"] for p in people if p["team"] != people[0]["team"])
        data = self.read("versus", kind="players", a=one, b=two).json
        self.assertEqual((one, two, self.star_runs + 70), (data["a"]["name"], data["b"]["name"], data["a"]["r"]))
        self.assertIn("message", self.read("versus", kind="players", a=one, b=one).json)

    def test_a_player_closer(self):
        data = self.read("person", name=self.star).json
        self.assertTrue(data["recent"] and data["phases"] and data["splits"]["opponent"])
        self.assertEqual(self.star_runs, sum(row["r"] for row in data["splits"]["opponent"]))
        self.assertEqual(self.tour_id, data["recent"][0]["t"])

    def test_the_figures_are_the_websites(self):
        """Keeping the scorecards must not change what the shared readers work out."""
        from services import cricket_portal_export as E, cricket_portal_statistics as S, league_records as R, league_season_service as LS
        season = next(x for x in LS.seasons(self.session, self.series) if x.season_no == 3)
        shown = archive._open(self.session, self.key, "3")[0]
        drop = lambda data: {k: v for k, v in data.items() if k != "generated_at"}
        self.assertEqual(drop(E.snapshot(self.session, self.series, season)), drop(E.snapshot(self.session, shown, season)))
        self.assertEqual(S.venue_profile(self.session, self.series, season, "Eden Gardens")["phases"], S.venue_profile(self.session, shown, season, "Eden Gardens")["phases"])
        ranks = lambda data: [(b["key"], [(e["rank"], e["name"], e["display"]) for e in b["entries"]]) for b in data["boards"]]
        self.assertEqual(ranks(R.boards(self.session, self.series, season)), ranks(R.boards(self.session, shown, season, source=lambda db, item: shown.held_games(db, item))))


class FileTests(ArchiveCase):
    def test_excel_and_csv(self):
        book = self.client.get(f"/download/{self.key}/all.xlsx")
        self.assertIn("xl/workbook.xml", zipfile.ZipFile(io.BytesIO(book.data)).namelist())
        self.assertEqual("https://web.telegram.org", book.headers["Access-Control-Allow-Origin"])
        self.assertIn('filename="cmu-cup-all-seasons-player-stats.xlsx"', book.headers["Content-Disposition"])
        rows = list(csv.DictReader(io.StringIO(self.client.get(f"/download/{self.key}/3.csv").get_data(as_text=True).lstrip("\ufeff"))))
        self.assertEqual(str(self.star_runs), next(r["Runs"] for r in rows if r["Player Name"] == self.star))

    def test_a_tournament_outside_any_league(self):
        self.session.query(models.LeagueSeason).delete()
        self.session.commit()
        self.assertEqual(200, self.client.get(f"/download/t/{self.tour_id}.csv").status_code)


class ChatTests(ArchiveCase):
    async def ask(self, text, name):
        sent = dict(reply_document=AsyncMock(), reply_text=AsyncMock(), reply_chat_action=AsyncMock())
        update = SimpleNamespace(effective_message=SimpleNamespace(text=text, chat_id=5, **sent), effective_chat=SimpleNamespace(type="supergroup", id=5), callback_query=None)
        context = SimpleNamespace(args=text.split()[1:], chat_data={}, bot=SimpleNamespace(username="StatsBot"), application=SimpleNamespace(bot_data=dict(stats_site="https://s.example.com", stats_main_app=False)))
        added = []
        H.register(SimpleNamespace(add_handler=added.append))
        with patch("handlers.stats_bot.reply_rich", new_callable=AsyncMock) as rich:
            await next(h for h in added if name in getattr(h, "commands", ())).callback(update, context)
        return sent, rich

    async def test_the_file_comes_into_the_chat(self):
        for text, name in (("/download", "cmu-cup-all-seasons-player-stats.xlsx"), ("/download csv S2", "cmu-cup-season-3-player-stats.csv"), ("/download S2 csv", "cmu-cup-season-3-player-stats.csv")):
            sent, _rich = await self.ask(text, "download")
            self.assertEqual(name, sent["reply_document"].await_args.kwargs["filename"], text)
            self.assertGreater(len(sent["reply_document"].await_args.kwargs["document"]), 500)
        sent, _rich = await self.ask("/download nonsense", "download")
        sent["reply_document"].assert_not_awaited()
        self.assertIn("nonsense", sent["reply_text"].await_args.args[0])

    async def test_grounds_and_trades(self):
        _sent, rich = await self.ask("/grounds", "grounds")
        self.assertIn("Eden Gardens", rich.await_args.args[2])
        self.assertNotIn("Quiet Ground", rich.await_args.args[2])
        _sent, rich = await self.ask("/grounds eden", "grounds")
        self.assertIn("Most runs here", rich.await_args.args[2])
        # A ground's name can't be in a Telegram link, so the button opens the list.
        self.assertEqual(f"https://t.me/StatsBot?start=l-{self.key}-all-grounds", rich.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url)
        _sent, rich = await self.ask("/trades", "trades")
        self.assertIn("No trade", rich.await_args.args[2])


if __name__ == "__main__":
    unittest.main()
