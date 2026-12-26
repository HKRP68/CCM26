"""Stats HQ answering the main bot's tournament commands, with pictures."""
from importlib import import_module
import io
import json
import os
import sys
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("DATABASE_URL", "sqlite://")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _stats_hub_world as world
from PIL import Image
from sqlalchemy import event
from sqlalchemy.orm import sessionmaker
from telegram import Update, User
from telegram.error import BadRequest
from telegram.ext import ApplicationBuilder, ExtBot

import database
import models
import stats_bot
from handlers import stats_bot as H, stats_commands as SC
from services import rich_message as R, tournament_service as TS
from services.stats_hub import boards, delivery, graphics

# Loaded now, not inside a test, so none of them keeps a test's database.
for _names, _path, _about in (*SC.VIEWS, *SC.BUTTONS):
    SC._load(_path)
import_module("handlers.tournament_help")

PATIENCE = 30
PRIVATE = dict(id=9000, type="private", first_name="A")
GROUP = dict(id=-100, type="supergroup", title="Fans")


class BotCase(unittest.IsolatedAsyncioTestCase):
    """The real application, stopped at the last step before the network."""

    def setUp(self):
        self.session = world.make_session()()
        self.tour_id, self.draft_id = world.seed(self.session)
        self.session.commit()
        factory = stats_bot.read_only(sessionmaker(bind=self.session.get_bind(), autoflush=False))
        for patcher in (patch.object(database, "SessionLocal", factory), patch.object(database, "get_session", factory),
                        patch.object(ExtBot, "_post", self._post),
                        # On a busy machine a drawing can take longer than the bot waits for it.
                        patch.object(delivery, "PATIENCE", PATIENCE)):
            patcher.start()
            self.addCleanup(patcher.stop)
        # Handlers that imported get_session by name need the same database.
        for name, module in list(sys.modules.items()):
            if name.startswith("handlers.") and getattr(module, "get_session", None) is not None and module.get_session is not factory:
                patcher = patch.object(module, "get_session", factory)
                patcher.start()
                self.addCleanup(patcher.stop)
        graphics.clear()
        delivery._held.clear()
        self.sent, self.refuse = [], None
        bot = delivery.HubBot("123456:" + "a" * 35)
        self.app = ApplicationBuilder().bot(bot).build()
        self.app.bot_data.update(stats_site="https://hq.example.com", stats_main_bot="MainBot")
        H.register(self.app)
        bot._bot_user, bot._initialized, self.app._initialized = User(1, "HQ", True, username="HQBot"), True, True

    def tearDown(self):
        self.session.close()

    async def _post(self, endpoint, data=None, **_options):
        if self.refuse and self.refuse(endpoint, data):
            raise BadRequest(self.refuse.why)
        self.sent.append((endpoint, data))
        if endpoint == "answerCallbackQuery":
            return True
        made = dict(message_id=len(self.sent), date=1, chat=dict(id=1, type="private", first_name="A"), text="x")
        if data.get("rich_message", {}).get("blocks", [{}])[0].get("type") == "photo":
            made["rich_message"] = dict(blocks=[dict(type="photo", photo=[dict(file_id="held", file_unique_id="h", width=1, height=1)])])
        return made

    async def say(self, text, chat=PRIVATE):
        self.sent.clear()
        person = dict(id=9000, is_bot=False, first_name="A")
        message = dict(message_id=1, date=int(time.time()), text="/x" if text.startswith("cb:") else text, chat=chat, **{"from": person})
        message["entities"] = [dict(type="bot_command", offset=0, length=len(message["text"].split()[0]))]
        body = dict(callback_query=dict(id="1", chat_instance="1", data=text[3:], message=message, **{"from": person})) if text.startswith("cb:") else dict(message=message)
        await self.app.process_update(Update.de_json(dict(update_id=1, **body), self.app.bot))
        return list(self.sent)

    @staticmethod
    def words(sent):
        return json.dumps([d for _e, d in sent if isinstance(d, dict)], default=str, ensure_ascii=False)

    @staticmethod
    def pictured(sent):
        return any("stats_board" in d for _e, d in sent if isinstance(d, dict))


class CommandTests(BotCase):
    async def test_every_view_command_answers(self):
        silent = []
        for name in sorted(SC.NAMES):
            with self.subTest(name):
                sent = await self.say(f"/{name}")
                if not sent or "couldn't be loaded" in self.words(sent):
                    silent.append(name)
        self.assertEqual([], silent)

    async def test_every_tournament_command_of_the_main_bot_is_covered(self):
        """Whatever /tourhelp lists either shows its figures here or says where it works."""
        from handlers.tournament_help import all_commands
        for name in sorted(set(all_commands()) - SC.NAMES):
            with self.subTest(name):
                self.assertTrue(await self.say(f"/{name}"))
                if name not in {n for n, _w in H.BOT_COMMANDS}:
                    self.assertIn("main bot", self.words(self.sent))

    async def test_tables_and_stats_come_with_a_picture(self):
        for text in ("/cttable", "/tournamentstats", "/mvp", "/ctfixtures", "/table", "/results", "/leaders runs", "/form", "/poster", "/alltime", "/tform", "/tscout 200", f"/ttable #{self.tour_id}"):
            with self.subTest(text):
                delivery._held.clear()
                sent = await self.say(text)
                self.assertTrue(self.pictured(sent), self.words(sent)[:300])
                body = sent[-1][1]
                self.assertEqual("photo", body["rich_message"]["blocks"][0]["type"])
                picture = Image.open(io.BytesIO(body["stats_board"].input_file_content))
                self.assertEqual(1280, picture.width)
                self.assertLess(picture.height, 2400)
                # The figures stay readable, and copyable, without the picture.
                self.assertIn("Show as text", self.words(sent))

    async def test_a_finished_tournament_still_answers(self):
        self.session.get(models.Tournament, self.tour_id).status = "completed"
        self.session.get(models.Tournament, self.tour_id).is_active = False
        self.session.commit()
        for text in ("/cttable", "/tournamentstats", f"cb:tstat_wkts_9000_{self.tour_id}"):
            with self.subTest(text):
                self.assertTrue(self.pictured(await self.say(text)))

    async def test_a_hidden_tournament_is_never_shown(self):
        name = self.session.get(models.Tournament, self.draft_id).name
        for text in (f"/tournamentstats #{self.draft_id}", f"/cttable #{self.draft_id}", f"cb:tstat_runs_9000_{self.draft_id}"):
            with self.subTest(text):
                self.assertNotIn(name, self.words(await self.say(text)))

    async def test_play_and_admin_commands_only_point_to_the_main_bot(self):
        for name in ("tsim 1", "lptour", "pick x", "ctstrict"):
            sent = await self.say(f"/{name}")
            self.assertIn("main bot", self.words(sent))
            self.assertIn("https://t.me/MainBot", str(sent[0][1]["reply_markup"].to_dict()))
        self.assertIn("main bot", self.words(await self.say("cb:lpt_play_1")))

    async def test_tournament_evidence_is_available_in_stats_hq(self):
        sent = await self.say(f"/tourevidence #{self.tour_id} coverage")
        self.assertIn("Evidence:", self.words(sent))
        self.assertIn("Batting Positions", self.words(sent))
        button = sent[-1][1]["reply_markup"].inline_keyboard[0][0]
        self.assertIn(f"/t/{self.tour_id}/stats/evidence/coverage", button.web_app.url)
        group = await self.say(f"/tourevidence@HQBot #{self.tour_id} overs", GROUP)
        self.assertIn(f"t{self.tour_id}-stats-evidence-overs", group[-1][1]["reply_markup"].inline_keyboard[0][0].url)
        self.assertIn("qualification forecast", self.words(await self.say("/tourevidence")).lower())
        investment = await self.say(f"/tourevidence #{self.tour_id} investment draft")
        self.assertIn("No unambiguous completed auction/draft", self.words(investment))
        button = investment[-1][1]["reply_markup"].inline_keyboard[0][0]
        self.assertIn(f"/t/{self.tour_id}/stats/evidence/investment/draft", button.web_app.url)

    async def test_nothing_is_ever_saved(self):
        writes = []
        engine = self.session.get_bind()
        event.listen(engine, "commit", lambda _c: writes.append("commit"))
        before = self.session.query(models.TournamentPlayerStats).count()
        for text in ("/seasons", "/tnrr", "/ctfitness", "/statstour", "/cttable", "/tteam", "/tourevidence coverage", "/tourevidence qualmin"):
            await self.say(text)
        self.assertEqual([], writes)
        db = database.SessionLocal()
        db.add(models.Tournament(name="Never", kind="challenge", status="active"))
        db.commit()
        db.close()
        self.session.expire_all()
        self.assertIsNone(self.session.query(models.Tournament).filter_by(name="Never").first())
        self.assertEqual(before, self.session.query(models.TournamentPlayerStats).count())

    async def test_in_a_group_shared_names_wait_to_be_addressed(self):
        self.assertEqual([], await self.say("/cttable", GROUP))
        self.assertEqual([], await self.say("/tsim 1", GROUP))
        self.assertEqual([], await self.say("/cttable@OtherBot", GROUP))
        self.assertTrue(self.pictured(await self.say("/cttable@HQBot", GROUP)))
        self.assertTrue(await self.say("/table", GROUP))
        self.app.bot_data["stats_all_commands"] = True
        self.assertTrue(self.pictured(await self.say("/ctteams", GROUP)))
        self.assertEqual([], await self.say("/nosuchthing@OtherBot", GROUP))
        self.assertEqual([], await self.say("/nosuchthing", GROUP))
        self.assertIn("I don't know /nosuchthing", self.words(await self.say("/nosuchthing@HQBot", GROUP)))


class DeliveryTests(BotCase):
    async def test_a_second_ask_reuses_the_picture_telegram_has(self):
        await self.say("/cttable")
        sent = await self.say("/cttable")
        self.assertFalse(self.pictured(sent))
        self.assertEqual("held", sent[0][1]["rich_message"]["blocks"][0]["photo"]["media"])

    async def test_a_refused_picture_leaves_the_plain_answer(self):
        self.refuse = lambda _e, d: "stats_board" in d
        self.refuse.why = "Bad Request: PHOTO_INVALID_DIMENSIONS"
        with self.assertLogs("services.stats_hub.delivery", "WARNING"):
            sent = await self.say("/cttable")
        self.assertEqual(1, len(sent))
        self.assertEqual("table", next(b["type"] for b in sent[0][1]["rich_message"]["blocks"] if b["type"] == "table"))

    async def test_an_unchanged_edit_is_not_sent_again(self):
        self.refuse = lambda e, _d: e == "editMessageText"
        self.refuse.why = "Bad Request: message is not modified"
        sent = await self.say(f"cb:tstat_runs_9000_{self.tour_id}")
        self.assertEqual(["answerCallbackQuery"], [e for e, _d in sent])

    async def test_a_drawing_fault_never_loses_the_answer(self):
        with patch.object(graphics, "paint", side_effect=RuntimeError("no font")), self.assertLogs("services.stats_hub.delivery", "ERROR"):
            sent = await self.say("/cttable")
        self.assertIn("table", self.words(sent))

    async def test_the_answer_opens_its_tournament(self):
        sent = await self.say("/cttable")
        self.assertIn(f"/t/{self.tour_id}", str(sent[0][1]["reply_markup"].to_dict()))


class SeasonTests(BotCase):
    """The Mini App's side-by-side seasons and its filtered lists."""

    def tour(self):
        return self.session.get(models.Tournament, self.tour_id)

    def test_no_filter_gives_the_same_figures_as_the_leaderboards(self):
        from services.stats_hub import book, seasons
        want = {p["key"]: (p["r"], p["b"], p["w"], p["rc"], p["s6"]) for p in book.read(self.session, self.tour()).players.values()}
        got = {p["key"]: (p["r"], p["b"], p["w"], p["rc"], p["s6"]) for p in seasons.explore(self.session, self.tour(), {})["players"]}
        self.assertEqual({k: v for k, v in want.items() if k in got}, got)
        self.assertGreater(len(got), 20)

    def test_the_parts_add_up_to_the_whole(self):
        from services.stats_hub import seasons
        run = lambda **f: sum(p["r"] for p in seasons.explore(self.session, self.tour(), f)["players"])
        self.assertEqual(run(), run(result="won") + run(result="lost"))
        self.assertEqual(run(role="first") + run(role="chase"), sum(run(phase=p) for p in ("pp", "mid", "dth")))
        self.assertGreater(run(result="won"), 0)
        self.assertGreater(run(phase="dth"), 0)

    def test_an_opponent_and_recent_matches(self):
        from services.stats_hub import seasons
        everyone = seasons.explore(self.session, self.tour(), {})
        rival = everyone["teams"][0]
        found = seasons.explore(self.session, self.tour(), dict(opp=rival))["players"]
        self.assertTrue(found)
        self.assertNotIn(rival, {p["team"] for p in found})
        self.assertLessEqual(max(p["m"] for p in seasons.explore(self.session, self.tour(), dict(last="3"))["players"]), 3)
        self.assertEqual([], seasons.explore(self.session, self.tour(), dict(pitch="moon dust"))["players"])

    def test_nonsense_filters_are_ignored(self):
        from services.stats_hub import seasons
        self.assertEqual(len(seasons.explore(self.session, self.tour(), {})["players"]),
                         len(seasons.explore(self.session, self.tour(), dict(phase="x", last="999999", span="'"))["players"]))

    def test_seasons_show_only_public_tournaments_and_saved_ones(self):
        from services.stats_hub import records, seasons
        records.clear()
        saved = models.StatsSeason(name="Cup S0", kind="challenge", league_id=self.tour().league_id)
        self.session.add(saved)
        self.session.flush()
        self.session.add(models.StatsSeasonPlayer(season_id=saved.id, name="Old Hand", team_name="Kings", matches=3, bat_innings=3, bat_runs=90, bat_balls=60, bat_outs=1))
        self.session.commit()
        data = seasons.index(self.session, "challenge")
        names = [s["name"] for s in data["seasons"]]
        self.assertEqual([self.tour().name, "Cup S0"], names)
        self.assertEqual(90, data["seasons"][1]["r"])
        self.assertIsNone(data["seasons"][1]["t"])

    def test_posters_are_served_only_for_public_tournaments(self):
        from services.stats_hub import web
        client = web.create_app("1:x").test_client()
        shown = client.get(f"/media/board/{self.tour_id}/poster.jpg")
        self.assertEqual((200, "image/jpeg"), (shown.status_code, shown.mimetype))
        for path in (f"/media/board/{self.draft_id}/poster.jpg", f"/media/board/{self.tour_id}/nothing.jpg"):
            self.assertEqual(404, client.get(path).status_code)
        for path in ("/api/seasons", f"/api/seasons?t={self.draft_id}", f"/api/t/{self.tour_id}/explore?span=all&phase=pp"):
            self.assertEqual(200, client.get(path).status_code)
        self.assertEqual(404, client.get(f"/api/t/{self.draft_id}/explore").status_code)


class LeagueSeasonTests(BotCase):
    """The website's League Seasons: one competition, new squads every season."""

    def setUp(self):
        super().setUp()
        from services.stats_hub import records
        records.clear()
        self.addCleanup(records.clear)
        s = self.session
        tour = s.get(models.Tournament, self.tour_id)
        self.series = models.LeagueSeries(name="CMU Cup")
        saved = models.StatsSeason(name="Cup S2", kind="challenge", league_id=901)
        s.add_all([self.series, saved])
        s.flush()
        star = s.query(models.TournamentPlayerStats).filter_by(tournament_id=tour.id).order_by(models.TournamentPlayerStats.bat_runs.desc()).first()
        self.star, self.star_runs = star.name, star.bat_runs
        # The same cricketer on another card edition, so with another player id.
        s.add(models.StatsSeasonPlayer(season_id=saved.id, player_id=99999, name=star.name, team_name="Old Kings", matches=2, bat_innings=2, bat_runs=70, bat_balls=50, bat_outs=1))
        link = lambda no, **k: models.LeagueSeason(series_id=self.series.id, season_no=no, **k)
        s.add_all([link(1, honours_json='{"champion": {"team": "Old Kings"}, "mvp": {"player": "Legend", "team": "Old Kings"}}'),
                   link(2, stats_season_id=saved.id, honours_json='{"champion": {"team": "Old Kings"}}'),
                   link(3, tournament_id=tour.id), # The website copies the tournament's name onto the season.
                   link(4, tournament_id=self.draft_id, name=s.get(models.Tournament, self.draft_id).name)])
        s.commit()
        self.key = f"s{self.series.id}"

    def test_the_competition_comes_first_with_every_season(self):
        from services.stats_hub import seasons
        data = seasons.index(self.session, None, self.tour_id)
        self.assertEqual((self.key, "CMU Cup", True), (data["scope"], data["label"], data["series"]))
        self.assertEqual([4, 3, 2, 1], [x["no"] for x in data["seasons"]])
        by = {x["no"]: x for x in data["seasons"]}
        self.assertEqual("Legend", by[1]["mvp"]["player"])       # typed in by an admin, no figures
        self.assertEqual(70, by[2]["r"])                          # kept from a deleted tournament
        self.assertEqual(self.tour_id, by[3]["t"])
        self.assertEqual([("Old Kings", 2)], [(t["team"], t["n"]) for t in data["titles"]])

    def test_a_draft_season_gives_nothing_away(self):
        from services.stats_hub import seasons
        draft = self.session.get(models.Tournament, self.draft_id)
        season = seasons.index(self.session, self.key)["seasons"][0]
        self.assertEqual((None, 0, "Starting soon"), (season["t"], season["players"], season["stage"]))
        self.assertNotIn(draft.name, str(seasons.index(self.session, self.key)))

    def test_a_player_is_one_person_over_all_seasons(self):
        from services.stats_hub import records, seasons
        people = {p["name"]: p for p in seasons.people(self.session, self.key)["players"]}
        self.assertEqual(self.star_runs + 70, people[self.star]["r"])
        self.assertEqual([2, 3], [x["no"] for x in people[self.star]["seasons"]])
        best = next(b for b in records.all_time(self.session, self.key)["boards"] if b["key"] == "r")["rows"]
        self.assertEqual(self.star_runs + 70, next(r["v"] for r in best if r["name"] == self.star))

    def test_team_history_and_unknown_competitions(self):
        from services.stats_hub import web
        client = web.create_app("1:x").test_client()
        teams = {t["name"]: t for t in client.get(f"/api/seasons/{self.key}/history").get_json()["teams"]}
        self.assertEqual(2, teams["Old Kings"]["titles"])
        self.assertEqual(200, client.get(f"/api/seasons/{self.key}/players").status_code)
        for path in ("s999", "challenge", "x", "s"):
            self.assertEqual(404, client.get(f"/api/seasons/{path}/history").status_code, path)

    def test_the_opening_screen_lists_the_league_and_its_seasons(self):
        from services.stats_hub import seasons, web
        home = web.create_app("1:x").test_client().get("/api/home").get_json()
        league = home["leagues"][0]
        self.assertEqual((self.key, "CMU Cup", True), (league["key"], league["label"], league["series"]))
        self.assertEqual(["4", "3", "2", "1"], [x["ref"] for x in league["seasons"]])
        self.assertEqual([None, self.tour_id, None, None], [x["t"] for x in league["seasons"]])
        self.assertEqual("Old Kings", league["seasons"][3]["champion"])
        self.assertNotIn(self.session.get(models.Tournament, self.draft_id).name, str(home["leagues"]))
        # A league page joins the three answers on "ref", so each must use the same one.
        for scope in [x["key"] for x in home["leagues"]]:
            refs = {x["ref"] for x in seasons.index(self.session, scope)["seasons"]}
            self.assertLessEqual({x["ref"] for x in next(l for l in home["leagues"] if l["key"] == scope)["seasons"]}, refs, scope)
            people = seasons.people(self.session, scope)["players"]
            self.assertLessEqual({x["ref"] for p in people for x in p["seasons"]}, refs, scope)
            self.assertEqual(len(people), len({p["id"] for p in people}), scope)

    def test_captains_of_a_cancelled_season_are_not_counted(self):
        from services.stats_hub import seasons
        s, draft = self.session, self.session.get(models.Tournament, self.draft_id)
        draft.status = "completed"
        sides = [models.TournamentTeam(tournament_id=draft.id, name=n) for n in ("Hidden A", "Hidden B")]
        s.add_all(sides)
        s.flush()
        s.add(models.TournamentMatch(tournament_id=draft.id, match_no=1, team1_id=sides[0].id, team2_id=sides[1].id, winner_team_id=sides[0].id, match_id=987001, status="completed"))
        s.add(models.CaptainMatchPerformance(tournament_id=draft.id, source_match_id=987001, tournament_team_id=sides[0].id, captain_name="Secret Skipper", evidence_available=True))
        s.commit()
        names = lambda: [c["name"] for c in seasons.history(s, self.key)["captains"]]
        self.assertIn("Secret Skipper", names())
        draft.status = "cancelled"
        s.commit()
        self.assertNotIn("Secret Skipper", names())

    def test_cancelling_a_finished_season_hides_it_at_once(self):
        """Its awards were copied to the season, and its figures may be in the cache."""
        from services.stats_hub import seasons, web
        s, tour = self.session, self.session.get(models.Tournament, self.tour_id)
        link = s.query(models.LeagueSeason).filter_by(tournament_id=tour.id).one()
        link.honours_json = '{"champion": {"team": "Gone Giants"}, "mvp": {"player": "Gone Hero", "team": "Gone Giants"}, "best_xi": {"players": ["Gone Hero"]}}'
        tour.status, tour.is_active = "completed", False
        s.commit()
        client = web.create_app("1:x").test_client()
        paths = ["/api/home", f"/api/seasons?scope={self.key}", f"/api/records?scope={self.key}"] + [f"/api/seasons/{self.key}/{x}" for x in ("players", "history")]
        read = lambda: " ".join(client.get(p).get_data(as_text=True) for p in paths)
        before = read()
        self.assertIn("Gone Giants", before)
        self.assertIn("Gone Hero", before)
        self.assertIn(tour.name, before)
        tour.status = "cancelled"
        s.commit()
        after = read()   # no clearing of the cache here
        for word in ("Gone Giants", "Gone Hero", tour.name):
            self.assertNotIn(word, after)
        season = next(x for x in seasons.index(s, self.key)["seasons"] if x["no"] == 3)
        self.assertEqual(("Cancelled", False, 0, None), (season["stage"], season["done"], season["players"], season["ended"]))
        people = {p["name"]: p for p in seasons.people(s, self.key)["players"]}
        self.assertEqual(70, people[self.star]["r"])

    async def test_hub_opens_a_league_that_has_no_tournament_to_show(self):
        s = self.session
        for tour in s.query(models.Tournament):
            tour.status = "draft"
        s.commit()
        sent = await self.say("/hub")
        self.assertIn("Open Stats HQ", str(sent[-1][1]["reply_markup"].to_dict()))
        s.query(models.LeagueSeason).delete()
        s.commit()
        self.assertIn("No tournament has started yet", self.words(await self.say("/hub")))

    def test_a_shared_league_link_is_answered(self):
        from handlers import stats_bot
        self.assertIn("CMU Cup", str(vars(stats_bot.opened(self.session, f"/l/{self.key}/3"))))
        self.assertIsNone(stats_bot.opened(self.session, "/l/s999"))
        tour = self.session.get(models.Tournament, self.tour_id)
        self.assertEqual(f"/l/{self.key}", stats_bot.league_path(self.session, tour))

    async def test_the_bot_offers_league_seasons(self):
        for text in ("/start", "/hub"):
            sent = await self.say(text)
            self.assertIn("League Seasons", str(sent[-1][1].get("reply_markup") and sent[-1][1]["reply_markup"].to_dict()), text)
        self.assertIn("CMU Cup", self.words(await self.say("/seasons")))


class LookTests(BotCase):
    def look(self, **changes):
        tour = self.session.get(models.Tournament, self.tour_id)
        for name, value in changes.items():
            setattr(tour, name, value)
        self.session.commit()
        return graphics._look_for(self.session, tour)

    def test_a_tournament_with_its_own_design_uses_it(self):
        for number, key in ((1, "spacial"), (2, "type2"), (3, "captain")):
            with patch("services.captain_broadcast_branding.eligible", return_value=True):
                self.assertEqual(key, self.look(special_graphics_enabled=True, special_graphics_type=number)[0])
        self.assertEqual("theme", self.look(special_graphics_enabled=False)[0])

    def test_otherwise_the_website_theme_is_used(self):
        from services import config_service
        for theme, key in (("diwali", "theme"), ("christmas", "theme"), ("spacial", "spacial"), ("spacial_type2", "type2")):
            with patch.object(config_service, "get_scorecard_theme", return_value=theme):
                self.assertEqual((key, theme), graphics._look_for(self.session, None))

    def test_every_look_draws(self):
        blocks = [R.heading("Cup · Runs"), R.table([[R.cell(h, header=True) for h in ("#", "PLAYER", "RUNS")], [R.cell("🥇"), R.cell("Zoë Ωmega " * 6), R.cell("9")]])]
        for key in graphics.LOOKS:
            with self.subTest(key), patch.object(graphics, "_look_for", return_value=(key, "republic_day" if key == "theme" else None)):
                graphics.clear()
                self.assertTrue(graphics.picture(self.session, blocks, self.tour_id).startswith(b"\xff\xd8"))


class BoardTests(unittest.TestCase):
    def read(self, *blocks):
        return boards.read(list(blocks))

    def test_a_ranking_keeps_names_teams_and_figures_apart(self):
        head = [R.cell(h, header=True) for h in ("#", "PLAYER", "TEAM", "RUNS", "SR")]
        board = self.read(R.heading("🏆 Cup S6"), R.paragraph("🏏 Most Runs · Top 10"),
                          R.table([head, [R.cell("🥇"), R.cell("Asha"), R.cell("Mumbai Masters"), R.cell("241"), R.cell("145.18")]]))
        row = board.sections[0].rows[0]
        self.assertEqual(("Cup S6", "Most Runs · Top 10"), (board.title, board.subtitle))
        self.assertEqual(("1", "Asha", "Mumbai Masters", ("241", "145.18")), (row.rank, row.name, row.sub, row.values))

    def test_labelled_figures_become_tiles(self):
        cells = [[R.cell([R.bold("Inns"), " ", "5"]), R.cell([R.bold("Runs"), " ", "134"]), R.cell([R.bold("Avg"), " ", "—"])]]
        section = self.read(R.paragraph("Asha"), R.table(cells)).sections[0]
        self.assertEqual(("tiles", [("Inns", "5", ""), ("Runs", "134", ""), ("Avg", "—", "")]), (section.kind, section.rows))

    def test_a_written_ranking_is_read_too(self):
        board = self.read(R.paragraph("🏅 Cup — MVP"), *(R.paragraph(t) for t in ("🥇 Asha · Kings — 471 pts", "   🎮 5 · 🏏 134", "🥈 Bo · Hawks — 454 pts")))
        self.assertEqual([("1", "Asha", "Kings · Matches 5 · 134", ("471 pts",)), ("2", "Bo", "Hawks", ("454 pts",))],
                         [(r.rank, r.name, r.sub, r.values) for r in board.sections[0].rows])

    def test_plain_words_get_no_picture(self):
        self.assertIsNone(self.read(R.paragraph("No qualifying players yet.")))
        self.assertIsNone(self.read(R.heading("Help"), R.paragraph("/table — the table"), R.paragraph("/live — live scores")))

    def test_whose_team_it_is_stays_out_of_a_shared_picture(self):
        board = self.read(R.heading("📊 Mumbai Masters  👈 your team"), R.table([[R.cell(R.bold("Runs")), R.cell("724")], [R.cell(R.bold("Rate")), R.cell("8.2")]]))
        self.assertEqual("Mumbai Masters", board.title)


class ViewingTests(BotCase):
    def test_the_main_bot_is_unaffected_outside_the_block(self):
        self.session.get(models.Tournament, self.tour_id).is_active = False
        self.session.commit()
        self.assertIsNone(TS.get_active_tournament(self.session))
        with TS.viewing(self.tour_id):
            self.assertEqual(self.tour_id, TS.get_active_tournament(self.session).id)
        self.assertIsNone(TS.get_active_tournament(self.session))


if __name__ == "__main__":
    unittest.main()
