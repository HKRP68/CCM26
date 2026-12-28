"""The Stats HQ bot: settings, commands, buttons and shared links."""
import os
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("DATABASE_URL", "sqlite://")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _stats_hub_world as world
import stats_bot
from handlers import stats_bot as H

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOOD = {"STATS_BOT_TOKEN": "123456:" + "a" * 35, "DATABASE_URL": "postgresql://u:p@h/db"}


class SettingsTests(unittest.TestCase):
    def test_a_good_environment(self):
        s = stats_bot.load_settings({**GOOD, "RENDER_EXTERNAL_URL": "https://stats.onrender.com/", "PORT": "9000"})
        self.assertEqual(("https://stats.onrender.com", 9000), (s.site, s.port))
        self.assertNotIn("aaaa", repr(s))
        self.assertNotIn("u:p", repr(s))
        own = stats_bot.load_settings({**GOOD, "RENDER_EXTERNAL_URL": "https://a.onrender.com", "STATS_WEBAPP_URL": "https://stats.example.com",
                                       "STATS_DATABASE_URL": "sqlite:///x.db"})
        self.assertEqual(("https://stats.example.com", "sqlite:///x.db"), (own.site, own.database_url))

    def test_bad_values_are_named(self):
        for change, word in (({"STATS_BOT_TOKEN": ""}, "STATS_BOT_TOKEN"), ({"BOT_TOKEN": GOOD["STATS_BOT_TOKEN"]}, "same as BOT_TOKEN"),
                             ({"FRANCHISE_BOT_TOKEN": GOOD["STATS_BOT_TOKEN"]}, "same as FRANCHISE_BOT_TOKEN"), ({"DATABASE_URL": ""}, "DATABASE_URL"),
                             ({"STATS_WEBAPP_URL": "http://x.com"}, "https"), ({"PORT": "99999"}, "PORT"), ({"PORT": "x"}, "PORT")):
            with self.assertRaises(ValueError) as caught:
                stats_bot.load_settings({**GOOD, **change})
            self.assertIn(word, str(caught.exception))
            self.assertNotIn(GOOD["STATS_BOT_TOKEN"], str(caught.exception))

    def test_health_needs_a_beating_heart(self):
        health = stats_bot.Health(timeout=5)
        self.assertEqual("starting", health.snapshot()["status"])
        health.ready = True
        health.beat()
        self.assertTrue(health.snapshot()["ready"])
        health.beat_at -= 10
        self.assertEqual(dict(ready=False, status="stalled"), health.snapshot())

    def test_building_the_bot_touches_no_database(self):
        code = ("import os,sys;sys.path.insert(0,os.getcwd());import stats_bot as b\n"
                "s=b.load_settings();a=b.build_application(s)\n"
                "assert sum(map(len,a.handlers.values()))>=15\n"
                "assert not os.path.exists(os.environ['WHERE']),'the database was opened'\n"
                "import config;assert config.BOT_TOKEN==s.token")
        where = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"statsbot-{os.getpid()}.db")
        env = {k: v for k, v in os.environ.items() if k not in ("BOT_TOKEN", "FRANCHISE_BOT_TOKEN")}
        run = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=90,
                             env={**env, **GOOD, "DATABASE_URL": f"sqlite:///{where}", "WHERE": where})
        self.assertEqual(0, run.returncode, run.stderr[-1500:])


class CommandNameTests(unittest.TestCase):
    def test_no_clash_with_the_other_bots_in_a_shared_group(self):
        """/start and /help answer only when addressed; every other name must be ours alone."""
        import re
        from pathlib import Path
        ours = {name for name, _what in H.BOT_COMMANDS} - {"help"}
        taken = set()
        for path in [Path(ROOT, "bot.py"), Path(ROOT, "services/command_catalog.py"), Path(ROOT, "handlers/franchise_bot.py"),
                     Path(ROOT, "handlers/franchise_commands.py"), Path(ROOT, "services/franchise_bot_registry.py")]:
            for group in re.findall(r"CommandHandler\(\s*(\[[^\]]*\]|[\"'][a-z0-9_]+[\"'])", path.read_text()):
                taken.update(re.findall(r"[\"']([a-z0-9_]+)[\"']", group))
        self.assertGreater(len(taken), 100)
        self.assertEqual(set(), ours & taken)
        from handlers import stats_reports as SR
        # /stats and /records are the main bot's too: here they answer only in private or when addressed.
        self.assertEqual(SR.SHARED, {name for name, _what in SR.COMMANDS} & taken)

    def test_every_listed_command_is_registered(self):
        added = []
        H.register(SimpleNamespace(add_handler=added.append))
        names = {c for h in added for c in getattr(h, "commands", ())}
        from handlers import stats_commands as SC, stats_reports as SR
        reports = {n for n, _w in SR.COMMANDS}
        moved = {"coachdraft", "pitchdraft", "sign", "counter", "sold", "aicoach"}      # to the Draft-auction bot: Stats HQ only says so
        self.assertEqual({n for n, _w in H.BOT_COMMANDS} | {"start"} | moved | SC.NAMES | reports, names)
        self.assertFalse(reports & (SC.NAMES | {n for n, _w in H.BOT_COMMANDS}))
        self.assertLessEqual({n for n, _w in SC.MENU}, SC.NAMES)
        self.assertFalse(SC.NAMES & {n for n, _w in H.BOT_COMMANDS})
        menu = SC.slash_menu()
        listed = [n for n, _w in menu]
        self.assertEqual(len(listed), len(set(listed)))
        # Everything has a line of its own except some second names, which still work when typed.
        self.assertLessEqual(names - set(listed) - moved, SC.NAMES - {n for n, _w in SC.MENU})
        self.assertLessEqual(len(menu), 100)  # Telegram's limit
        for name, what in menu:
            self.assertRegex(name, r"^[a-z0-9_]{1,32}$")
            self.assertTrue(3 <= len(what) <= 256, name)


class LinkTests(unittest.TestCase):
    def test_links_survive_the_round_trip(self):
        for path in ("/t/12", "/t/12/table", "/t/12/p/r55", "/t/12/m/9/charts", "/t/12/stats/compare/r5/n0a1b2c3d4e5f", "/news/4", "/l/s1", "/l/s12/5", "/l/challenge/t3/stats/sr", "/l/s1/all/teams"):
            token = H.token_for(path)
            self.assertRegex(token, r"^[A-Za-z0-9_-]{1,64}$")
            self.assertEqual(path, H.path_for(token))

    def test_other_tokens_are_refused(self):
        for token in ("", "ref123", "t", "t12/../x", "news-x", "t12-<b>", "l-", "l-x1", "l-s1-<b>"):
            self.assertIsNone(H.path_for(token))


def chat_update(text, chat="private"):
    message = SimpleNamespace(text=text, chat_id=5, reply_text=AsyncMock())
    return SimpleNamespace(effective_message=message, effective_chat=SimpleNamespace(type=chat, id=5), effective_user=SimpleNamespace(id=700100), callback_query=None)


class AnswerTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        from services.stats_hub import book, records
        book.clear(), records.clear()
        cls.Session = world.make_session()
        session = cls.Session()
        cls.tid, cls.draft = world.seed(session)
        session.close()

    def setUp(self):
        for target, value in (("database.get_session", self.Session), ("handlers.stats_bot.reply_rich", None)):
            patcher = patch(target, side_effect=value) if value else patch(target, new_callable=AsyncMock)
            made = patcher.start()
            self.addCleanup(patcher.stop)
        self.sent = made
        self.context = SimpleNamespace(args=[], chat_data={}, bot=SimpleNamespace(username="StatsBot"), application=SimpleNamespace(
            bot_data=dict(stats_site="https://s.example.com", stats_main_app=False)))

    async def ask(self, text, chat="private"):
        name, *args = text[1:].split()
        handlers = []
        H.register(SimpleNamespace(add_handler=handlers.append))
        self.context.args = args
        update = chat_update(text, chat)
        handler = next(h for h in handlers if name.split("@")[0] in getattr(h, "commands", ()))
        await handler.callback(update, self.context)
        self.update = update
        return self.sent.await_args

    async def test_every_command_answers_with_a_button(self):
        for name, _what in H.BOT_COMMANDS:
            if name in ("download", "teamnews", "sign", "counter"):  # a file, a switch, two actions: test_stats_archive.py, test_stats_club.py, test_club_coaches_hq.py
                continue
            self.sent.reset_mock()
            call = await self.ask("/" + name)
            self.assertIsNotNone(call, name)
            self.assertTrue(call.args[1] and call.args[2], name)
            url = call.kwargs["reply_markup"].inline_keyboard[0][0].web_app.url
            self.assertTrue(url.startswith("https://s.example.com/?p=/"), url)
            self.update.effective_message.reply_text.assert_not_awaited()

    async def test_groups_get_a_link_not_a_mini_app_button(self):
        """Telegram rejects the whole message if a group button opens a Mini App."""
        for main, way in ((False, "start"), (True, "startapp")):
            self.context.application.bot_data["stats_main_app"] = main
            for name in ("table", "media", "leaders", "tournaments"):
                call = await self.ask("/" + name, "supergroup")
                for row in call.kwargs["reply_markup"].inline_keyboard:
                    for button in row:
                        self.assertIsNone(button.web_app)
            call = await self.ask("/table", "supergroup")
            self.assertEqual(f"https://t.me/StatsBot?{way}=t{self.tid}-table", call.kwargs["reply_markup"].inline_keyboard[0][0].url)

    async def test_player_lookup(self):
        self.assertIn("MUM PlayerA", (await self.ask("/player mum playera")).args[2])
        many = await self.ask("/player playera")
        buttons = [b for row in many.kwargs["reply_markup"].inline_keyboard[1:] for b in row]
        self.assertEqual(4, len(buttons))
        self.assertTrue(all(len(b.callback_data.encode()) <= 64 for b in buttons))
        self.assertIn("No player", (await self.ask("/player <b>nobody")).args[2])
        self.assertNotIn("<b>nobody", self.sent.await_args.args[2])

    async def test_a_season_can_be_named(self):
        self.assertIn("Test League S2", (await self.ask("/table s2")).args[2])
        self.assertIn("sixes", (await self.ask("/leaders sixes season 2")).args[2].lower())
        self.assertIn("strike rate", (await self.ask("/leaders strike rate")).args[2])

    async def test_buttons(self):
        for data, word in ((f"hq:t:{self.tid}", "points table"), (f"hq:l:{self.tid}:sr", "strike rate"), (f"hq:p:{self.tid}:r1", "MUM PlayerA")):
            update = chat_update("")
            update.callback_query = SimpleNamespace(data=data, answer=AsyncMock(), message=update.effective_message)
            await H.pressed(update, self.context)
            self.assertIn(word, self.sent.await_args.args[2])
        self.assertEqual(self.tid, self.context.chat_data["tournament"])
        self.sent.reset_mock()
        update.callback_query.data = f"hq:t:{self.draft}"
        await H.pressed(update, self.context)
        self.sent.assert_not_awaited()

    async def test_shared_links_open_their_page(self):
        call = await self.ask(f"/start t{self.tid}-m-1")
        self.assertIn("Mumbai Masters v Delhi Dynamos", call.args[2])
        self.assertIn(f"/t/{self.tid}/m/1", call.kwargs["reply_markup"].inline_keyboard[0][0].web_app.url)
        self.sent.reset_mock()
        await self.ask(f"/start t{self.draft}")
        self.sent.assert_not_awaited()
        self.assertIn("isn't available", self.update.effective_message.reply_text.await_args.args[0])

    async def test_start_and_help_stay_quiet_in_groups_unless_addressed(self):
        for text in ("/start", "/help", "/help@OtherBot"):
            await self.ask(text, "supergroup")
        self.sent.assert_not_awaited()
        self.assertIsNotNone(await self.ask("/help@StatsBot", "supergroup"))

    async def test_failures_are_plain(self):
        with patch("handlers.stats_bot.choose", side_effect=RuntimeError("dsn")):
            await self.ask("/table")
        self.assertEqual(H.SORRY, self.update.effective_message.reply_text.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
