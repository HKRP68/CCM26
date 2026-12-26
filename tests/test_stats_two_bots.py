"""One question about tournament stats gets one answer: from Stats HQ, or from the main bot when it can't."""
import asyncio
from datetime import datetime, timedelta
import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("DATABASE_URL", "sqlite://")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from telegram import Update
from telegram.error import BadRequest, Conflict, NetworkError, RetryAfter, TimedOut
from telegram.ext import ApplicationHandlerStop, ExtBot, TypeHandler

import database
import models
import stats_bot
from handlers import stats_bot as H, stats_commands as SC
from services.dm_only import build_start_payload, parse_start_payload
from services.stats_hub import delivery, shared_commands as shared
from test_stats_commands import GROUP, PRIVATE, BotCase as _BotCase

HUB = ("run1", 77, "HQBot", True)


class Case(_BotCase):
    """Stats HQ as it really runs, with the database both bots share."""

    def setUp(self):
        super().setUp()
        self.engine = self.session.get_bind()
        for patcher in (patch.object(database, "engine", self.engine), patch.object(shared, "WAIT", 0.02)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.app.add_handler(TypeHandler(Update, stats_bot._skip_stale), group=-1)
        self.app.add_error_handler(stats_bot._error_handler)
        self.star = self.session.query(models.TournamentPlayerStats).filter_by(tournament_id=self.tour_id).order_by(
            models.TournamentPlayerStats.bat_runs.desc()).first().name

    def texts(self):
        return [d.get("text") for e, d in self.sent if e == "sendMessage"]

    def group_message(self, text, number=1):
        """What the main bot sees of the same message."""
        message = SimpleNamespace(text=text, message_id=number, reply_text=AsyncMock(), entities=[])
        return SimpleNamespace(message=message, effective_message=message, effective_chat=SimpleNamespace(id=GROUP["id"], type="supergroup"))

    def main_bot(self, status="administrator", **member):
        look = AsyncMock(side_effect=status) if isinstance(status, Exception) else AsyncMock(return_value=SimpleNamespace(status=status, **member))
        return SimpleNamespace(bot=SimpleNamespace(username="MainBot", get_chat_member=look), bot_data={})

    async def main_answers(self, update, context):
        """True when the main bot's own handler would go on to answer."""
        try:
            await shared.main_bot_guard(update, context)
        except ApplicationHandlerStop:
            return False
        return True


class WhoAnswersTests(Case):
    async def test_the_first_to_note_a_message_answers_it(self):
        self.assertEqual([True, False, True], [shared.claim(-1, 5, "hq"), shared.claim(-1, 5, "main"), shared.claim(-1, 6, "main")])
        with patch.object(shared, "_engine", side_effect=RuntimeError):
            self.assertIsNone(shared.claim(-1, 7, "hq"))

    async def test_running_is_known_only_while_it_is_said(self):
        self.assertIsNone(shared.running())
        shared.beat(*HUB)
        shared.beat(*HUB)
        self.assertEqual((77, "HQBot", True), tuple(shared.running()[k] for k in ("id", "name", "all")))
        shared.rest("an older copy")
        self.assertIsNotNone(shared.running())
        notes = models.StatsHubNote.__table__
        shared.claim(-1, 1, "hq")
        with self.engine.begin() as db:
            db.execute(notes.update().values(at=datetime.utcnow() - timedelta(days=2)))
        self.assertIsNone(shared.running())
        shared.beat(*HUB)
        self.assertTrue(shared.claim(-1, 1, "hq"))  # old notes were cleared
        shared.rest("run1")
        self.assertIsNone(shared.running())

    async def test_both_bots_in_a_group_give_one_answer(self):
        shared.beat(*HUB)
        for number, text in enumerate((f"/statstour {self.star}", "/tournamentstats", "/seasons", "/mvp", "/tourevidence positions"), 1):
            with self.subTest(text):
                self.session.query(models.StatsHubNote).filter(models.StatsHubNote.key.like("cmd:%")).delete(synchronize_session=False)
                self.session.commit()
                update = self.group_message(text)
                self.assertTrue(await self.say(text, GROUP))
                self.assertFalse(await self.main_answers(update, self.main_bot()))
                update.message.reply_text.assert_not_awaited()

    async def test_the_main_bot_answers_when_stats_hq_is_down_or_does_not_react(self):
        self.assertTrue(await self.main_answers(self.group_message("/statstour X", 1), self.main_bot()))
        self.assertEqual([], await self.say("/statstour X", GROUP))  # woke up later: already answered
        shared.beat(*HUB)
        for number, context in ((2, self.main_bot()), (3, self.main_bot(BadRequest("CHAT_ADMIN_REQUIRED")))):
            self.assertTrue(await self.main_answers(self.group_message("/statstour X", number), context))

    async def test_the_main_bot_links_to_stats_hq_where_it_cannot_answer(self):
        shared.beat("run1", 77, "HQBot", False)
        for number, (status, word) in enumerate((("member", "admin"), ("left", "Add it")), 1):
            update, context = self.group_message(f"/statstour {self.star}", number), self.main_bot(status)
            self.assertFalse(await self.main_answers(update, context))
            said = update.message.reply_text.await_args
            self.assertIn("@HQBot", said.args[0])
            self.assertIn(word, said.args[0])
            self.assertIn("https://t.me/HQBot?start=cmd_statstour-", said.kwargs["reply_markup"].inline_keyboard[0][0].url)
        private = self.group_message("/mvp")
        private.effective_chat = SimpleNamespace(id=5, type="private")
        self.assertFalse(await self.main_answers(private, self.main_bot()))
        private.message.reply_text.assert_awaited_once()
        # Who a reply was to can't travel in a link.
        reply = self.group_message("/th2h", 9)
        reply.message.reply_to_message = SimpleNamespace(message_id=8)
        self.assertTrue(await self.main_answers(reply, self.main_bot("left")))

    async def test_a_link_that_cannot_be_sent_leaves_the_answer_to_the_main_bot(self):
        shared.beat(*HUB)
        update = self.group_message("/mvp")
        update.message.reply_text.side_effect = RuntimeError
        with self.assertLogs("services.stats_hub.shared_commands", "ERROR"):
            self.assertTrue(await self.main_answers(update, self.main_bot("left")))

    async def test_everything_else_stays_with_the_main_bot(self):
        shared.beat(*HUB)
        for text in ("/cttable", "/lp", "/stats Kohli", "hello", "/statstour@HQBot Kohli"):
            update = self.group_message(text)
            self.assertTrue(await self.main_answers(update, self.main_bot()), text)
            update.message.reply_text.assert_not_awaited()

    async def test_before_the_table_exists_nothing_changes(self):
        models.StatsHubNote.__table__.drop(self.engine)
        self.assertTrue(await self.main_answers(self.group_message("/mvp"), self.main_bot()))
        self.assertEqual([], await self.say("/mvp", GROUP))
        self.assertTrue(await self.say("/mvp@HQBot", GROUP))

    async def test_a_leagues_own_stats_command(self):
        tour = self.session.get(models.Tournament, self.tour_id)
        for view, answers in (("stats", True), ("table", False)):
            with patch.object(SC, "_named", return_value=("league", tour.league_id or 1, view, tour.id)), \
                    patch("handlers.cl_tournament.show_tournament_view", new=AsyncMock()) as shown:
                self.session.query(models.StatsHubNote).delete()
                self.session.commit()
                await self.say("/tiplthing", GROUP)
                self.assertEqual(answers, shown.await_count == 1, view)

    def test_every_shared_name_is_answered_here_and_known_to_the_main_bot(self):
        self.assertLessEqual(shared.COMMANDS, SC.NAMES)
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bot.py")) as file:
            source = file.read()
        self.assertEqual([], [n for n in shared.COMMANDS if f'"{n}"' not in source])


class NeverSilentTests(Case):
    async def test_a_link_from_the_main_bot_is_answered_at_once(self):
        payload = build_start_payload("statstour", self.star.split())
        self.assertEqual(("statstour", self.star.split()), parse_start_payload(payload, allowed=None))
        self.assertEqual((None, []), parse_start_payload(payload))
        self.assertIn(self.star, self.words(await self.say(f"/start {payload}")))
        self.assertIn("main bot", self.words(await self.say("/start cmd_tsim")))
        self.assertIn("I don't know", self.words(await self.say("/start cmd_nonsense")))

    async def test_a_failure_before_the_card_is_said(self):
        with patch.object(SC, "_pick", side_effect=RuntimeError("dsn")), self.assertLogs("stats_bot", "ERROR") as logs:
            await self.say(f"/statstour {self.star}")
        self.assertEqual([H.SORRY], self.texts())
        self.assertNotIn("dsn", str(logs.output))
        with patch.object(SC, "_pick", side_effect=RuntimeError), self.assertLogs("stats_bot", "ERROR"):
            sent = await self.say("cb:mvp_bat_9000")
        self.assertEqual(H.SORRY, sent[-1][1]["text"])

    async def test_a_slow_answer_is_announced_and_a_stuck_one_given_up(self):
        async def slow(update, _context):
            await asyncio.sleep(0.2)
            await update.effective_message.reply_text("done")
        real = asyncio.sleep
        with patch.object(H, "asyncio", SimpleNamespace(**{**vars(asyncio), "sleep": lambda s: real(s / 100)})), patch.object(SC, "_load", return_value=slow):
            await self.say("/statstour x")
            self.assertEqual([H.WORKING, "done"], self.texts())
            self.assertIn("deleteMessage", [e for e, _d in self.sent])
            with patch.object(H, "GIVE_UP_AFTER", 0.05):
                await self.say("/statstour x")
            self.assertEqual([H.TOO_LONG], self.texts())

    async def test_what_waited_while_we_were_down(self):
        now = time.time()
        with patch("test_stats_commands.time.time", return_value=now - 600):
            self.assertIn(self.star, self.words(await self.say(f"/statstour {self.star}")))
        with patch("test_stats_commands.time.time", return_value=now - 3600):
            await self.say("/mvp")
            self.assertEqual([stats_bot.STALE], self.texts())
            self.assertEqual([], await self.say("/mvp"))
            self.assertEqual([], await self.say("/table", GROUP))

    async def test_telegram_asking_for_a_break_does_not_lose_the_answer(self):
        never_left = NetworkError("x")
        never_left.__cause__ = type("ConnectError", (Exception,), {})()
        maybe_there = TimedOut()
        maybe_there.__cause__ = type("ReadTimeout", (Exception,), {})()
        bot = delivery.HubBot("123456:" + "a" * 35)
        with patch.object(delivery.asyncio, "sleep", AsyncMock()):
            for error, tries in ((RetryAfter(3), 2), (never_left, 2), (maybe_there, 1), (RetryAfter(300), 1)):
                post = AsyncMock(side_effect=[error, {"ok": 1}])
                with patch.object(ExtBot, "_post", post):
                    try:
                        await bot._post("sendMessage", {"chat_id": 1, "text": "x"})
                    except (RetryAfter, NetworkError):
                        pass
                self.assertEqual(tries, post.await_count, repr(error))

    async def test_a_deploy_does_not_stop_the_bot(self):
        stopped = []
        health = stats_bot.Health()
        health.ready = True
        app = SimpleNamespace(bot_data=dict(stats_health=health), stop_running=lambda: stopped.append(1))
        context, clock = SimpleNamespace(error=Conflict("x"), application=app), SimpleNamespace(now=1000.0)
        with patch.object(stats_bot.time, "monotonic", lambda: clock.now):
            for step in (0, 30, 30, 1000, 30):  # a short overlap, then another one much later
                clock.now += step
                await stats_bot._error_handler(None, context)
            self.assertEqual([], stopped)
            for _ in range(12):
                clock.now += 30
                await stats_bot._error_handler(None, context)
        self.assertTrue(stopped)
        self.assertEqual("conflict", health.stage)

    async def test_running_is_said_only_while_polling(self):
        health = stats_bot.Health()
        context = SimpleNamespace(application=SimpleNamespace(bot_data=dict(stats_health=health, stats_who=HUB)))
        await stats_bot._say_running(context)
        self.assertIsNone(shared.running())
        health.ready = True
        health.beat()
        await stats_bot._say_running(context)
        self.assertIsNotNone(shared.running())
        await stats_bot._post_stop(context.application)
        self.assertIsNone(shared.running())

    def test_waiting_messages_are_kept(self):
        with open(stats_bot.__file__) as file:
            self.assertIn("drop_pending_updates=False", file.read())
        good = {"STATS_BOT_TOKEN": "123456:" + "a" * 35, "DATABASE_URL": "sqlite:///x.db"}
        self.assertFalse(stats_bot.load_settings(good).keep_awake)
        self.assertTrue(stats_bot.load_settings({**good, "STATS_KEEP_AWAKE": "on"}).keep_awake)
        with self.assertRaises(ValueError):
            stats_bot.load_settings({**good, "STATS_KEEP_AWAKE": "maybe"})
