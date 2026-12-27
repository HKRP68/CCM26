"""Stats HQ answering from memory, and sending slow pictures afterwards."""
import asyncio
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
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

import database
import models
import stats_bot
from services import record_telemetry, scorecard_lines, tournament_service as TS
from services.stats_hub import book, dbcache, delivery, graphics
from services.stats_hub.web import create_app
from test_stats_commands import BotCase


class MemoryCase(unittest.TestCase):
    """A database that counts writes the way PostgreSQL does."""

    def setUp(self):
        self.session = world.make_session()()
        self.tour_id, self.draft_id = world.seed(self.session)
        self.session.commit()
        self.engine, self.writes, self.asked = self.session.get_bind(), {}, []
        self.factory = stats_bot.read_only(sessionmaker(bind=self.engine, autoflush=False))
        with patch.object(dbcache, "_tell"):       # what the tests write comes from another program
            self.memory = dbcache.install(self.engine, self.factory, counts=lambda: {t: self.writes.get(t, 0) for t in database.Base.metadata.tables}, reads=self.engine)
        real = self.memory.fetch
        self.memory.fetch = lambda statement, args: (self.asked.append(statement), real(statement, args))[1]
        for patcher in (patch.object(database, "SessionLocal", self.factory), patch.object(database, "get_session", self.factory), patch.object(book, "SIGNATURE_TTL", 0)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(setattr, dbcache, "ACTIVE", None)
        book.clear()

    def wrote(self, *tables):
        """Another program changed these tables."""
        for table in tables:
            self.writes[table] = self.writes.get(table, 0) + 1
        self.memory.check()

    def names(self):
        with self.factory() as db:
            return [t.name for t in db.query(models.TournamentTeam).order_by(models.TournamentTeam.id)]


class MemoryTests(MemoryCase):
    def test_a_question_is_asked_once_until_its_table_changes(self):
        first = self.names()
        self.assertEqual(first, self.names())
        self.assertEqual(1, len(self.asked))
        self.session.query(models.TournamentTeam).order_by(models.TournamentTeam.id).first().name = "New Name"
        self.session.commit()
        self.wrote("news_articles")
        self.assertEqual(first, self.names())
        self.wrote("tournament_teams")
        self.assertEqual("New Name", self.names()[0])
        self.assertEqual(2, len(self.asked))

    def test_what_this_program_saves_is_seen_at_once(self):
        """The database's own count of a write can come seconds late."""
        teams, kept = models.TournamentTeam.__table__, dbcache.Kept(9)
        first = kept.get("names", self.names)
        dbcache._tell(self.engine, self.memory)
        with self.engine.begin() as db:
            db.execute(teams.update().values(name="Mine"))
        self.assertEqual({"Mine"}, set(self.names()))
        self.memory.check()                             # the count is still the old one
        self.assertEqual({"Mine"}, set(kept.get("names", self.names)))
        self.assertNotEqual(first, self.names())
        asked = len(self.asked)
        self.names()
        self.assertEqual(asked, len(self.asked))
        with self.engine.connect() as db:
            db.execute(teams.update().values(name="Undone"))
            db.rollback()
        self.assertEqual({"Mine"}, set(self.names()))
        self.assertEqual(asked, len(self.asked))
        self.wrote("tournament_teams")                  # it arrives: read once more
        self.names()
        self.assertEqual(asked + 1, len(self.asked))

    def test_who_reads_while_it_is_being_kept_does_not_leave_the_old_answer(self):
        """The commit is announced just before the database keeps it: someone can still read the old rows then."""
        from sqlalchemy import event
        teams = models.TournamentTeam.__table__
        dbcache._tell(self.engine, self.memory)
        counts = []
        event.listen(self.engine, "commit", lambda _connection: counts.append(dict(self.memory.mine)))
        with self.engine.begin() as db:
            db.execute(teams.update().values(name="Mine"))
        self.assertEqual(1, len(counts))
        self.assertNotEqual(counts[0], dict(self.memory.mine))       # told once more when it was over
        after = dict(self.memory.mine)
        with self.engine.connect() as db:
            db.execute(teams.select()).all()
        self.assertEqual(after, dict(self.memory.mine))

    def test_other_values_are_another_question(self):
        with self.factory() as db:
            teams = [db.get(models.TournamentTeam, i) for i in [t.id for t in self.session.query(models.TournamentTeam)]]
        self.assertEqual(len(teams), len({t.id for t in teams}))
        self.assertEqual(len(teams), len(self.asked))

    def test_tidying_is_seen_by_its_own_session_and_never_saved(self):
        before = self.names()
        with self.factory() as db:
            db.query(models.TournamentTeam).order_by(models.TournamentTeam.id).first().name = "Tidied"
            db.commit()
            self.assertIn("Tidied", [n for n, in db.query(models.TournamentTeam.name)])
        self.assertEqual(before, self.names())
        self.session.expire_all()
        self.assertEqual(0, self.session.query(models.TournamentTeam).filter_by(name="Tidied").count())

    def test_only_plain_reading_is_remembered(self):
        for sql in ("SELECT now()", "SELECT * FROM users FOR UPDATE", "UPDATE users SET id = 1", "WITH x AS (DELETE FROM users RETURNING id) SELECT * FROM x",
                    "SELECT pg_advisory_lock(1)", "SELECT nextval('a')", "SELECT CURRENT_TIMESTAMP"):
            self.assertFalse(dbcache._plain(sql), sql)
        self.assertTrue(dbcache._plain("\n SELECT teams.updated_at, teams.deleted FROM teams"))

    def test_live_scores_and_people_have_their_own_limits(self):
        self.memory.check()
        made = time.monotonic()
        tag = self.memory.tag(("users",))
        self.wrote("users")
        self.assertTrue(self.memory.valid(("users",), tag, made))
        self.assertFalse(self.memory.valid(("users",), tag, made - 121))
        self.assertFalse(self.memory.valid(("match_state",), self.memory.tag(("match_state",)), made - 5))

    def test_changed_answers_are_read_again_before_anyone_asks(self):
        self.names()
        self.wrote("tournament_teams")
        self.assertEqual(1, self.memory.refresh())
        self.asked.clear()
        self.names()
        self.assertEqual([], self.asked)

    def test_a_broken_statement_still_fails(self):
        with self.assertRaises(Exception), self.factory() as db:
            db.execute(text("SELECT * FROM no_such_table"))
        self.assertTrue(self.names())

    def test_the_memory_stays_small(self):
        with patch.object(dbcache, "MAX_BYTES", 2000):
            with self.factory() as db:
                for row in self.session.query(models.TournamentTeam):
                    db.get(models.TournamentTeam, row.id)
        self.assertLessEqual(self.memory.size, 4000)
        self.assertEqual(self.memory.size, sum(a.size for a in self.memory.answers.values()))


class LongTextTests(MemoryCase):
    """Scorecards travel once for each version of their row."""

    def setUp(self):
        super().setUp()
        self.version = {}
        self.sent = []
        plain = self.memory.fetch

        def postgres(statement, args):
            """Enough of PostgreSQL for the two statements the memory writes itself."""
            if "xmin" not in statement:
                return plain(statement, args)
            if "ANY(%s)" in statement:
                self.sent.append(sorted(args[0][0]))
                with self.engine.connect() as db:
                    return [(str(i), self.version.get(i, "7"), db.execute(text("SELECT scorecard_json FROM tournament_matches WHERE id = :i"), dict(i=i)).scalar()) for i in args[0][0]], None
            rows, what = plain(self.asked_for, args)
            at = next(i for i, c in enumerate(what) if c[0] == "tournament_matches_scorecard_json")
            return [tuple(f"{r[0]}:{self.version.get(r[0], '7')}" if i == at and v is not None else v for i, v in enumerate(r)) for r in rows], what
        real = dbcache._marked

        def marked(statement):
            self.asked_for = statement
            return real(statement)
        self.memory.fetch, self.memory.versions = postgres, True
        patcher = patch.object(dbcache, "_marked", marked)
        patcher.start()
        self.addCleanup(patcher.stop)

    def cards(self, **only):
        with self.factory() as db:
            return {m.id: m.scorecard_json for m in db.query(models.TournamentMatch).filter_by(**only)}

    def test_the_same_text_comes_back(self):
        want = {m.id: m.scorecard_json for m in self.session.query(models.TournamentMatch)}
        self.assertEqual(want, self.cards())
        self.assertEqual(want, self.cards())
        self.assertEqual([sorted(i for i, card in want.items() if card)], self.sent)
        self.assertEqual({i: c for i, c in want.items() if c}, self.cards(status="completed"))  # another question, no text again
        self.assertEqual(1, len(self.sent))

    def test_one_new_result_costs_one_scorecard(self):
        self.cards()
        row = self.session.query(models.TournamentMatch).first()
        row.scorecard_json = "[]"
        self.session.commit()
        self.version[row.id] = "8"
        self.wrote("tournament_matches")
        self.assertEqual("[]", self.cards()[row.id])
        self.assertEqual([row.id], self.sent[-1])

    def test_a_row_written_in_between_is_read_whole(self):
        """Never a new scorecard beside the old result."""
        row = self.session.query(models.TournamentMatch).first()
        fetch = self.memory.fetch

        def written_meanwhile(statement, args):
            if "ANY(%s)" in statement:
                row.result_text, row.scorecard_json = "Replayed", "[]"
                self.session.commit()
                self.version[row.id] = "8"
            return fetch(statement, args)
        self.memory.fetch = written_meanwhile
        with self.factory() as db:
            got = db.get(models.TournamentMatch, row.id)
            self.assertEqual(("Replayed", "[]"), (got.result_text, got.scorecard_json))
        self.memory.fetch = fetch
        with self.factory() as db:  # the mixed answer wasn't kept
            got = db.get(models.TournamentMatch, row.id)
            self.assertEqual(("Replayed", "[]"), (got.result_text, got.scorecard_json))
        self.assertEqual(self.memory.size, sum(a.size for a in self.memory.answers.values()))

    def test_a_small_budget_still_answers(self):
        with patch.object(dbcache, "MAX_TEXT", 1000):
            self.assertEqual({m.id: m.scorecard_json for m in self.session.query(models.TournamentMatch)}, self.cards())
        self.assertEqual(1, len(self.memory.texts))

    def test_only_simple_questions_are_marked(self):
        self.assertEqual({}, dbcache._marked("SELECT DISTINCT tournament_matches.scorecard_json AS a \nFROM tournament_matches")[1])
        self.assertEqual({}, dbcache._marked("SELECT tournament_matches.id AS a \nFROM tournament_matches \nWHERE tournament_matches.scorecard_json IS NOT NULL")[1])


class SeasonTidyingTests(MemoryCase):
    def test_bringing_a_season_up_to_date_writes_nothing(self):
        from handlers import league_seasons
        series = models.LeagueSeries(name="CMU Cup")
        self.session.add(series)
        self.session.flush()
        league = self.session.get(models.Tournament, self.tour_id).league_id
        # The second has no tournament yet, and must not be given the first one's.
        self.session.add_all([models.LeagueSeason(series_id=series.id, season_no=n, league_id=league) for n in (1, 2)])
        self.session.commit()
        sent = []
        event.listen(self.engine, "before_cursor_execute", lambda _c, _cur, statement, *_a: sent.append(statement))
        with patch.object(league_seasons, "get_session", self.factory):
            answer = league_seasons._prepare_seasons("", 1)
        self.assertIn("S1 · In play", answer["text"])  # linked just now, for this answer only
        self.assertEqual([], [s for s in sent if not s.lstrip().upper().startswith("SELECT")])
        with self.factory() as db:
            from services import league_season_service as LS
            rows = LS.preload(db, db.query(models.LeagueSeries).one())
            LS.sync_series(db, db.query(models.LeagueSeries).one())
            self.assertEqual([self.tour_id, None], [row.tournament_id for row in rows])
            self.assertIn("runs", LS.honours(rows[0])["orange_cap"]["value"])


class WebTests(MemoryCase):
    def setUp(self):
        super().setUp()
        self.app = create_app(token="1:x")
        self.client = self.app.test_client()

    def test_a_page_seen_before_costs_no_question(self):
        paths = ("/api/home", f"/api/t/{self.tour_id}", f"/api/t/{self.tour_id}/players", f"/api/t/{self.tour_id}/media")
        first = [self.client.get(p).data for p in paths]
        self.asked.clear()
        self.assertEqual(first, [self.client.get(p).data for p in paths])
        self.assertEqual([], self.asked)

    def test_a_new_result_and_a_hidden_tournament_show_at_once(self):
        path = f"/api/t/{self.tour_id}"
        self.assertEqual(200, self.client.get(path).status_code)
        tour = self.session.get(models.Tournament, self.tour_id)
        tour.name = "Renamed"
        self.session.commit()
        self.wrote("tournaments")
        self.assertEqual("Renamed", self.client.get(path).json["tournament"]["name"])
        tour.status = "cancelled"
        self.session.commit()
        self.wrote("tournaments")
        self.assertEqual(404, self.client.get(path).status_code)
        self.assertNotIn("Renamed", self.client.get("/api/home").get_data(as_text=True))

    def test_the_main_pages_are_made_ready(self):
        self.app.warm()
        self.asked.clear()
        self.client.get(f"/api/t/{self.tour_id}")
        self.assertEqual([], self.asked)
        self.wrote("tournament_matches")
        self.app.warm({"tournament_matches"})
        self.asked.clear()
        self.client.get(f"/api/t/{self.tour_id}")
        self.assertEqual([], self.asked)


class PlainAnswerTests(BotCase):
    """/statstour and /seasons are sent as text at once: no picture, and no reading twice."""

    def setUp(self):
        super().setUp()
        self.series = models.LeagueSeries(name="CMU Cup")
        self.session.add(self.series)
        self.session.flush()
        self.session.add(models.LeagueSeason(series_id=self.series.id, season_no=1, tournament_id=self.tour_id))
        self.session.commit()
        self.star = self.session.query(models.TournamentPlayerStats).order_by(models.TournamentPlayerStats.bat_runs.desc()).first().name
        scorecard_lines.clear()

    async def test_no_picture_is_drawn(self):
        with patch.object(graphics, "for_message", side_effect=AssertionError("drawn")):
            for command in (f"/statstour {self.star}", f"/statstour {self.star} | Death", "/seasons", f"/seasons {self.star}", f"cb:ls_r_{self.series.id}_0-runs_9000"):
                sent = [x for x in await self.say(command) if x[0] != "answerCallbackQuery"]
                self.assertEqual(1, len(sent), command)
                self.assertFalse(self.pictured(sent), command)
                self.assertTrue(sent[0][1]["rich_message"]["blocks"], command)
                self.assertIn("Open in Stats HQ", str(sent[0][1]["reply_markup"].to_dict()), command)
            await self.say("/statstour")
            self.assertNotIn("Open in Stats HQ", self.words(self.sent))

    async def test_each_scorecard_is_opened_once(self):
        opened = []
        real = scorecard_lines._card
        with patch.object(scorecard_lines, "_card", lambda raw: (opened.append(raw), real(raw))[1]), \
                patch("services.record_telemetry.analyse", wraps=record_telemetry.analyse) as analyse:
            for command in (f"/seasons {self.star}", f"/statstour {self.star}", f"cb:ls_r_{self.series.id}_0-hs_9000", f"/seasons {self.star}"):
                self.assertNotIn("couldn't", self.words(await self.say(command)).lower())
        self.assertEqual(6, len(opened))
        self.assertEqual(6, analyse.call_count)

    async def test_the_overview_opens_none(self):
        with patch.object(scorecard_lines, "_card", side_effect=AssertionError("opened")):
            self.assertIn("CMU Cup", self.words(await self.say("/seasons")))

    async def test_every_records_button_works(self):
        from services import league_records
        for key in league_records.LABELS:
            sent = await self.say(f"cb:ls_r_{self.series.id}_0-{key}_9000")
            self.assertEqual("editMessageText", sent[-1][0], key)
            self.assertIn(league_records.LABELS[key], self.words(sent), key)
            self.assertNotIn("older card", self.words(sent), key)

    async def test_a_failed_button_says_so(self):
        with patch("handlers.league_seasons._prepare_callback", side_effect=RuntimeError("no database")):
            self.assertIn("couldn't be loaded", self.words(await self.say(f"cb:ls_r_{self.series.id}_0-runs_9000")))

    async def test_a_card_closed_meanwhile_is_not_sent_again(self):
        from handlers import league_seasons

        async def closed_during(*_a, **_k):
            league_seasons._CLOSED_CARDS.add((9000, 1))
            return False
        self.addCleanup(league_seasons._CLOSED_CARDS.clear)
        with patch("handlers.league_seasons.R.edit_rich", closed_during):
            sent = await self.say(f"cb:ls_r_{self.series.id}_0-runs_9000")
        self.assertEqual(["answerCallbackQuery"], [e for e, _d in sent])

    async def test_getting_ready_opens_the_matches(self):
        from handlers import stats_commands
        await asyncio.to_thread(stats_commands.warm)
        with patch.object(scorecard_lines, "_card", side_effect=AssertionError("opened")):
            self.assertIn(self.star, self.words(await self.say(f"/seasons {self.star}")))


class ShortScorecardTests(unittest.TestCase):
    def setUp(self):
        session = world.make_session()()
        self.addCleanup(session.close)
        world.seed(session)
        self.raw = [m.scorecard_json for m in session.query(models.TournamentMatch) if m.scorecard_json]
        scorecard_lines.clear()

    def test_the_figures_are_the_full_ones(self):
        for raw in self.raw:
            full, short = json.loads(raw), scorecard_lines.card(raw)
            self.assertEqual(TS._aggregate_player_stats([(None, full)]), TS._aggregate_player_stats([(None, short["lines"])]))
            whole = record_telemetry.analyse(full[0]["record_detail"], lines=full)
            self.assertEqual({k: v for k, v in whole.items() if k != "deliveries"}, short["analytics"])
            self.assertLess(len(json.dumps(short["lines"])), len(raw) / 4)

    def test_everyone_gets_their_own_copy(self):
        scorecard_lines.card(self.raw[0])["lines"][0]["name"] = "Changed"
        self.assertNotEqual("Changed", scorecard_lines.card(self.raw[0])["lines"][0]["name"])

    def test_damaged_text(self):
        self.assertIsNone(scorecard_lines.card("{}"))
        self.assertEqual([], scorecard_lines.archive("{}"))
        with self.assertRaises(ValueError):
            scorecard_lines.card("not json")
        odd = scorecard_lines.card(json.dumps([1, dict(name="A", bowled=True, bowl_wickets=1, record_detail=dict(version=1, deliveries=["x", 3]))]))
        self.assertEqual(["A"], [line["name"] for line in odd["lines"]])
        for deliveries in (1, "x", dict(a=1), [dict(innings=1, team=["odd"])]):
            line = dict(name="A", batted=True, bat_runs=90, bowled=True, bowl_wickets=3, record_detail=dict(version=1, deliveries=deliveries))
            self.assertEqual(90, scorecard_lines.card(json.dumps([line]))["lines"][0]["bat_runs"], deliveries)


class LatePictureTests(BotCase):
    async def _slow(self, text, during=None):
        real = graphics.for_message

        def drawing(*given):
            time.sleep(0.25)
            return real(*given)
        with patch.object(delivery, "PATIENCE", 0.05), patch.object(graphics, "for_message", drawing):
            await self.say(text)
            first = list(self.sent)
            if during:
                await during(first)
            while delivery._later:
                await asyncio.sleep(0.02)
        return first, self.sent[len(first):]

    async def test_words_go_first_and_the_picture_follows(self):
        first, then = await self._slow("/cttable")
        self.assertEqual(1, len(first))
        self.assertFalse(self.pictured(first))
        self.assertIn("Open in Stats HQ", str(first[0][1]["reply_markup"].to_dict()))
        self.assertEqual(["editMessageText"], [e for e, _d in then])
        self.assertTrue(self.pictured(then))
        self.assertIn("Open in Stats HQ", str(then[0][1]["reply_markup"].to_dict()))

    async def test_a_late_picture_never_covers_a_newer_answer(self):
        async def tap(_first):
            await self.app.bot._post("editMessageText", dict(chat_id=1, message_id=1, text="newer"))
        _first, then = await self._slow("/cttable", tap)
        self.assertFalse(self.pictured(then))


if __name__ == "__main__":
    unittest.main()
