"""Stats HQ answering from memory, and sending slow pictures afterwards."""
import asyncio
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
