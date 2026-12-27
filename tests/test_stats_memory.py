"""Stats HQ stays inside a small server's memory, and says the same as before."""
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("BOT_TOKEN", "1:test")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _stats_platform_world as world
import _stats_hub_world as base
import models
from services import league_records, scorecard_lines as SL, tournament_service as TS
from services.stats_hub import archive, book as B, dbcache, facts, graphics, room
from services.stats_hub.web import create_app

MB = 1 << 20


class GuardTests(unittest.TestCase):
    def guard(self, sizes, **given):
        """``sizes``: the memory in MB each time it is looked at; the last one stays."""
        left, went = list(sizes), []
        look = lambda: (left.pop(0) if len(left) > 1 else left[0]) * MB
        steps = lambda: [(n, lambda n=n: went.append(n)) for n in ("a", "b")]
        last = lambda: [("c", lambda: went.append("c"))]
        return room.Guard(512 * MB, look, steps, last, tidy=lambda: None, **given), went

    def test_nothing_goes_while_there_is_room(self):
        guard, went = self.guard([330])
        self.assertEqual(([], []), (guard.check(0), went))

    def test_it_stops_as_soon_as_there_is_room_again(self):
        guard, went = self.guard([360, 360, 290])
        self.assertEqual((["a"], ["a"]), (guard.check(0), went))

    def test_giving_freed_memory_back_can_be_enough(self):
        guard, went = self.guard([360, 300])
        self.assertEqual(([], []), (guard.check(0), went))

    def test_costly_figures_go_only_when_it_is_tight(self):
        guard, _went = self.guard([360])
        self.assertEqual(["a", "b"], guard.check(0))
        guard, _went = self.guard([420])
        self.assertEqual(["a", "b", "c"], guard.check(0))

    def test_it_does_not_let_go_over_and_over(self):
        guard, went = self.guard([360])
        guard.check(0)
        self.assertEqual([], guard.check(5))
        self.assertEqual(["a", "b"], guard.check(room.REST_SECONDS + 1))
        guard, went = self.guard([360, 360, 360, 360, 420])
        guard.check(0)
        self.assertTrue(guard.check(5))  # tight: at once

    def test_the_limit(self):
        self.assertEqual(1024 * MB, room.limit("1024"))
        with patch("builtins.open", side_effect=OSError):
            for given in ("", "lots", "5"):
                self.assertEqual(512 * MB, room.limit(given))

    @unittest.skipUnless(sys.platform.startswith("linux"), "reads /proc")
    def test_it_sees_the_real_memory(self):
        self.assertGreater(room.used(), 20 * MB)
        room.settle()
        room.give_back()


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.clear)
        self.clear()
        self.factory = base.make_session()
        self.session = self.factory()
        self.addCleanup(self.session.close)
        world.seed(self.session)
        self.session.commit()
        self.tour = self.session.query(models.Tournament).filter_by(name="Test League S2").one()

    @staticmethod
    def clear():
        B.clear(); archive.clear(); SL.clear(); facts.forget(0)

    def matches(self):
        from sqlalchemy.orm import defer
        self.session.expunge_all()
        return self.session.query(models.TournamentMatch).options(defer(models.TournamentMatch.scorecard_json)).order_by(models.TournamentMatch.id).all()

    def test_texts_come_a_few_at_a_time_in_order(self):
        wanted = [m.scorecard_json for m in self.session.query(models.TournamentMatch).order_by(models.TournamentMatch.id)]
        rows, asked = self.matches(), []
        from sqlalchemy import event
        note = lambda _c, _cu, statement, *_a: asked.append(statement)
        event.listen(self.session.get_bind(), "before_cursor_execute", note)
        self.addCleanup(event.remove, self.session.get_bind(), "before_cursor_execute", note)
        with patch.object(SL, "AT_ONCE", 4):
            self.assertEqual(wanted, list(SL.texts(self.session, rows)))
        self.assertEqual(-(-len(rows) // 4), len(asked))
        from sqlalchemy import inspect
        self.assertTrue(all("scorecard_json" in inspect(m).unloaded for m in rows))  # not kept by the session

    def test_a_change_not_saved_yet_counts(self):
        rows = self.matches()
        rows[0].scorecard_json = "[]"
        with self.session.no_autoflush:
            self.assertEqual("[]", next(SL.texts(self.session, rows)))

    def test_shared_words(self):
        lines = [{"name": "Some One", "runs": 4, "more": [None, 1.5, {"x y": True}]}]
        copy = SL.shared(json.loads(json.dumps(lines)))
        again = SL.shared(json.loads(json.dumps(lines)))
        self.assertEqual(lines, copy)
        self.assertIs(copy[0]["name"], again[0]["name"])

    def test_a_book_never_holds_every_delivery_unpacked(self):
        book = B.build(self.session, self.tour)
        self.assertTrue(any(m.balls for m in book.matches))
        for match in book.matches:
            self.assertFalse(hasattr(match, "short"))
            for line in match.lines:
                self.assertNotIn("deliveries", line.get("record_detail") or {})
        B.Balls.close()
        with patch.object(B.Balls, "OPEN", 2):
            for match in book.matches:
                list(match.balls)
            self.assertLessEqual(len(B.Balls._open), 2)
        B.Balls.close()
        self.assertEqual(0, len(B.Balls._open))

    def test_the_rows_of_older_questions_go(self):
        held = facts.read(self.session, self.tour)
        self.assertIs(held, facts.read(self.session, self.tour))
        facts.forget(0)
        again = facts.read(self.session, self.tour)
        self.assertIsNot(held, again)
        self.assertEqual(len(held.balls), len(again.balls))

    def test_a_season_read_match_by_match_is_the_same(self):
        season = self.session.query(models.LeagueSeason).filter_by(tournament_id=self.tour.id).one()
        seen = []
        whole = league_records.evidence(self.session, season)
        self.assertEqual(whole, league_records.evidence(self.session, season, each=lambda game: seen.append(game["fixture_id"])))
        self.assertEqual([g["fixture_id"] for g in whole], seen)

    def test_every_step_of_letting_go_can_be_taken_and_undone(self):
        app = create_app("1:test")
        with patch("database.get_session", self.factory):
            paths = [f"/api/t/{self.tour.id}{x}" for x in ("", "/guru/options", "/evidence")] + ["/api/seasons/s1/all/explore"]
            before = [app.test_client().get(p) for p in paths]
            for _name, drop in room._steps() + room._last_steps():
                drop()
            after = [app.test_client().get(p) for p in paths]
        clock = lambda r: {k: v for k, v in r.get_json().items() if k != "updated"}
        self.assertEqual([200] * len(paths), [r.status_code for r in before])
        self.assertEqual([clock(r) for r in before], [clock(r) for r in after])

    def test_reading_waits_its_turn(self):
        done = threading.Event()

        def read():
            session = self.factory()
            try:
                B.read(session, session.get(models.Tournament, self.tour.id))
            finally:
                session.close()
            done.set()
        with room.heavy:
            thread = threading.Thread(target=read, daemon=True)
            thread.start()
            self.assertFalse(done.wait(.3))
        self.assertTrue(done.wait(10))
        thread.join(5)

    def test_answers_arrive_whole_with_and_without_compression(self):
        with patch("database.get_session", self.factory):
            client = create_app("1:test").test_client()
            path = f"/api/t/{self.tour.id}/players"
            plain = client.get(path)
            small = client.get(path, headers={"Accept-Encoding": "gzip"})
            self.assertEqual("gzip", small.headers["Content-Encoding"])
            self.assertEqual(plain.get_json(), json.loads(gzip.decompress(small.data)))
            self.assertEqual(304, client.get(path, headers={"If-None-Match": small.headers["ETag"]}).status_code)


class TextTests(unittest.TestCase):
    def test_a_kept_text_comes_back_as_it_was(self):
        for text in (None, "", "[]", json.dumps([{"name": "Zoë ü 😀"}], ensure_ascii=False)):
            self.assertEqual(text, dbcache._unpack(dbcache._pack(text)))
        long = json.dumps([{"batter": "Player A", "runs": 4}] * 4000)
        self.assertLess(len(dbcache._pack(long)) * 10, len(long))


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class BusyScreenTests(unittest.TestCase):
    def test_the_app_asks_again_while_the_server_starts(self):
        script = Path(__file__).with_name("statshub_busy_ui_test.cjs")
        done = subprocess.run([shutil.which("node"), str(script)], capture_output=True, text=True, timeout=20)
        self.assertEqual(0, done.returncode, done.stderr)


if __name__ == "__main__":
    unittest.main()
