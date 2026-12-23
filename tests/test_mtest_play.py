"""Mini Test, end to end: launch, the over loop, every decision, the result.

Drives the real ``mtx_`` buttons with a mocked bot against a throwaway sqlite
database. Module swapping follows ``tests/test_threetc_play.py``.
"""

import asyncio
import json
import os
import random
import re
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _module_swap  # noqa: E402

MODULES = (
    "database", "models", "models_events", "config", "handlers.challenge", "handlers.match",
    "handlers.cipl_play", "handlers.letsplay", "handlers.threetc_play", "handlers.mtest",
    "handlers.mtest_play", "handlers.fiveday_play", "handlers.mtc", "handlers.h2h",
    "services.post_match",
    "services.ranked_service", "services.fiveday_match", "services.fiveday_captain",
    "services.fiveday_story",
    "services.season_service", "services.match_rewards", "services.mtest_scorecard",
    "services.mtc_service", "services.mtc_honours", "services.scorecard_delivery",
    "services.match_state_store", "services.cipl_match", "services.cipl_picks",
    "services.mtest_match", "services.mtest_forecast", "services.rich_message")
TG = (9101, 9102)
CHAT = -100777
_saved, _tmp, _engine, _old_env = {}, None, None, {}
_ids = iter(range(5000, 10**9))


def setUpModule():
    global _saved, _tmp, _engine
    for key in ("DATABASE_URL", "RICH_TEXT"):
        _old_env[key] = os.environ.get(key)
    _saved = _module_swap.save(MODULES)
    _module_swap.unload(MODULES)
    _tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    _tmp.close()
    os.environ.update(DATABASE_URL=f"sqlite:///{_tmp.name}", RICH_TEXT="0")
    from database import Base, engine, get_session
    import models
    import models_events  # noqa: F401
    _engine = engine
    Base.metadata.create_all(bind=engine)
    session = get_session()
    for tg, name in zip(TG, ("Ana", "Bo")):
        session.add(models.User(telegram_id=tg, first_name=name, username=name.lower()))
    session.commit()
    session.close()


def tearDownModule():
    _engine.dispose()
    for key, value in _old_env.items():
        os.environ.pop(key, None)
        if value is not None:
            os.environ[key] = value
    _module_swap.restore(_saved)
    os.unlink(_tmp.name)


def make_xi(base, rating=80):
    out = []
    for i in range(11):
        bowls = i >= 5
        out.append({
            "roster_id": base + i, "player_id": base + i, "name": f"P{base + i}",
            "rating": rating, "category": "Wicket Keeper" if i == 0 else
            "Batsman" if i < 5 else "All-rounder" if i < 7 else "Bowler",
            "bat_rating": rating if i < 7 else 35, "bowl_rating": rating if bowls else 20,
            "bowl_style": "Fast" if i % 2 else "Off Spin", "bowl_hand": "Right",
            "bat_hand": "Right", "traits": []})
    return out


class Jobs:
    """A job queue that keeps what was scheduled."""

    def __init__(self):
        self.jobs = []

    def run_once(self, callback, when, *, name=None, data=None, **_):
        job = SimpleNamespace(callback=callback, when=when, name=name, data=data)
        job.schedule_removal = lambda: self.jobs.remove(job) if job in self.jobs else None
        self.jobs.append(job)
        return job

    def get_jobs_by_name(self, name):
        return [j for j in list(self.jobs) if j.name == name]


def make_context():
    sent = []
    ids = iter(range(1, 10**6))

    async def send(chat_id, text=None, **kw):
        sent.append(SimpleNamespace(chat_id=chat_id, text=text, markup=kw.get("reply_markup"),
                                    message_id=next(ids)))
        return sent[-1]

    async def edit(text, chat_id=None, message_id=None, **kw):
        return await send(chat_id, text, **kw)

    bot = MagicMock()
    bot.send_message = AsyncMock(side_effect=send)
    bot.edit_message_text = AsyncMock(side_effect=edit)
    bot.delete_message = AsyncMock()
    bot.edit_message_reply_markup = AsyncMock()

    async def send_photo(chat_id, caption=None, **_kw):
        return await send(chat_id, caption or "")
    bot.send_photo = AsyncMock(side_effect=send_photo)
    return SimpleNamespace(bot=bot, bot_data={}, job_queue=Jobs(), sent=sent, args=[])


class Base(unittest.IsolatedAsyncioTestCase):
    fmt = "mini"

    async def asyncSetUp(self):
        from handlers import mtest_play
        from services import mtest_match, scorecard_delivery
        self.play, self.M = mtest_play, mtest_match
        self.ctx = make_context()
        # The images are covered by their own test and would dominate the run.
        for target in ("record_and_send", "deliver_card"):
            p = patch.object(scorecard_delivery, target, AsyncMock(return_value=True))
            setattr(self, target, p.start())
            self.addCleanup(p.stop)

    async def begin(self, *, seed=1, fmt=None, ratings=(80, 80), **meta):
        from database import get_session
        from models import Match, User
        fmt = fmt or self.fmt
        session = get_session()
        users = [session.query(User).filter_by(telegram_id=tg).one().id for tg in TG]
        # Earlier matches must not trip the daily pair limit.
        from datetime import datetime, timedelta
        from models import MtcMatch
        session.query(MtcMatch).update({"completed_at": datetime.utcnow() - timedelta(days=2)})
        match = Match(user1_id=users[0], user2_id=users[1], status="active", match_type="mtest",
                      overs=10, chat_id=CHAT, created_at=datetime.utcnow())
        session.add(match)
        if meta.get("mtc_final"):
            session.flush()
            from services import mtc_service
            mtc_service.bind_final(session, meta["mtc_final"], match)
        session.commit()
        self.mid, self.users = match.id, users
        session.close()
        teams = [self.M.build_team(u, u, tg, name, make_xi(base, r), code=name[:3].upper())
                 for u, tg, name, base, r in zip(users, TG, ("Alpha", "Beta"), (100, 200), ratings)]
        await self.play.begin(
            self.ctx, self.mid, fmt, teams, CHAT, pitch_type="Dusty", stadium="Eden Gardens",
            user_names={str(TG[0]): "ana", str(TG[1]): "bo"}, meta=meta, rng_seed=seed)
        return self.state

    @property
    def state(self):
        return self.ctx.bot_data.get(f"ms_{self.mid}")

    def buttons(self):
        """The newest keyboard, as callback data."""
        markup = next(m.markup for m in reversed(self.ctx.sent) if m.markup)
        return [b.callback_data for row in markup.inline_keyboard for b in row]

    async def tap(self, data, tg=None):
        """Press a button as ``tg`` (default: whoever is to act). Returns the alert."""
        if tg is None:
            tg = TG[self.M.actor_idx(self.state)]
        query = SimpleNamespace(data=data, from_user=SimpleNamespace(id=tg), message=MagicMock(),
                                answer=AsyncMock(), edit_message_reply_markup=AsyncMock())
        await self.play.callback(SimpleNamespace(callback_query=query), self.ctx)
        args = query.answer.await_args
        return (args.args[0] if args and args.args else ""), bool(args and args.kwargs.get("show_alert"))

    def update(self, tg=TG[0], chat=CHAT):
        message = MagicMock(chat_id=chat, reply_to_message=None)
        message.reply_text = AsyncMock()
        return SimpleNamespace(effective_message=message, message=message,
                               effective_user=SimpleNamespace(id=tg),
                               effective_chat=SimpleNamespace(id=chat), callback_query=None)

    async def step(self, rng, skip=("declare", "draw", "newball")):
        choices = [b for b in self.buttons() if b.split("_")[1] not in skip]
        return await self.tap(rng.choice(choices))

    async def play_until(self, stop, seed=1, limit=2000):
        rng = random.Random(seed)
        for _ in range(limit):
            if self.state is None or stop(self.state):
                return
            await self.step(rng)
        self.fail("the match never got there")

    def row(self):
        from database import get_session
        from models import Match
        session = get_session()
        try:
            return session.get(Match, self.mid)
        finally:
            session.close()

    def settled(self):
        from database import get_session
        from models import MtcMatch
        session = get_session()
        try:
            return session.query(MtcMatch).filter_by(match_id=self.mid).all()
        finally:
            session.close()


class FullMatch(Base):
    async def test_matches_play_to_a_settled_result(self):
        for seed in range(4):
            with self.subTest(seed=seed):
                await self.begin(seed=seed)
                await self.play_until(lambda s: False, seed)
                self.assertIsNone(self.state)
                self.assertEqual(self.row().status, "completed")
                self.assertEqual(len(self.settled()), 1)
                self.assertTrue(any("Result" in (m.text or "") for m in self.ctx.sent))
                self.assertEqual(self.ctx.job_queue.jobs, [])
                poster = self.deliver_card.await_args.args[2]
                self.assertEqual((poster["card_type"], poster["match_id"]), ("summary", self.mid))

    async def test_wins_pay_coins_and_points(self):
        from database import get_session
        from models import MatchRewardSettlement
        for seed in range(20):
            await self.begin(seed=seed)
            await self.play_until(lambda s: False, seed)
            row = self.settled()[0]
            if row.winner_id:
                break
        self.assertEqual(sorted([row.points1, row.points2]), [0, 12])
        self.assertTrue(row.rated)
        session = get_session()
        paid = session.get(MatchRewardSettlement, self.mid)
        session.close()
        self.assertGreater(paid.winner_coins, 0)

    async def test_over_card_shows_the_match_situation(self):
        await self.begin()
        await self.play_until(lambda s: s["view"] and s["view"]["current_over"] > 1)
        text = next(m.text for m in self.ctx.sent if "End of Over" in (m.text or ""))
        self.assertRegex(text, r"📈 ALP \d+% · Draw \d+% · BET \d+%")
        self.assertNotIn("Impact Player", text)
        self.assertNotIn("Projected", text)


class Buttons(Base):
    async def test_wrong_captain_and_strangers_are_refused(self):
        await self.begin()
        button = next(b for b in self.buttons() if "_bowler_" in b)
        before = json.dumps(self.state, default=str)
        text, alert = await self.tap(button, TG[0])          # the batting captain
        self.assertTrue(alert and "Wait for your turn" in text)
        text, alert = await self.tap(button, 4242)
        self.assertTrue(alert and "two captains" in text)
        self.assertEqual(json.dumps(self.state, default=str), before)

    async def test_stale_picker_does_nothing(self):
        await self.begin()
        old = next(b for b in self.buttons() if "_bowler_" in b)
        await self.tap(old)
        text, alert = await self.tap(old)
        self.assertTrue(alert)
        self.assertEqual(self.state["next_action"], "PICK_BOWL_APPROACH")

    async def test_garbage_callback_is_refused(self):
        await self.begin()
        for data in ("mtx_nope_1_2", "mtx_bowler_x_1", "mtx_", f"mtx_bowler_{self.mid}_999"):
            _, alert = await self.tap(data)
            self.assertTrue(alert, data)

    async def test_declare_needs_two_taps(self):
        await self.begin()
        await self.play_until(lambda s: any("_declare_" in b for b in self.buttons()))
        button = next(b for b in self.buttons() if "_declare_" in b)
        text, alert = await self.tap(button)
        self.assertIn("again to confirm", text)
        self.assertEqual(self.state["innings_no"], 1)
        await self.tap(button)
        self.assertEqual(self.state["innings_no"], 2)
        self.assertTrue(self.state["archive"][0]["declared"])
        _, alert = await self.tap(button)
        self.assertTrue(alert)
        self.assertEqual(self.state["innings_no"], 2)

    async def test_declare_command(self):
        await self.begin()
        await self.play_until(lambda s: any("_declare_" in b for b in self.buttons()))
        wrong = self.update(TG[1])
        await self.play.declare_handler(wrong, self.ctx)
        self.assertIn("Only the captain who is batting",
                      wrong.effective_message.reply_text.await_args.args[0])
        await self.play.declare_handler(self.update(TG[0]), self.ctx)
        self.assertEqual(self.state["innings_no"], 2)

    async def test_follow_on_choice(self):
        for seed in range(80):
            await self.begin(seed=seed, ratings=(92, 70))
            await self.play_until(lambda s: s["next_action"] == self.M.A_FOLLOW_ON, seed)
            if self.state:
                break
        lead = self.M.actor_idx(self.state)
        enforce = next(b for b in self.buttons() if "_follow_" in b and b.endswith("_1"))
        await self.tap(enforce)
        self.assertEqual(self.state["order"][2], 1 - lead)
        self.assertEqual(self.state["next_action"], self.M.A_BREAK)

    async def test_playing_for_the_draw(self):
        for seed in range(80):
            await self.begin(seed=seed)
            await self.play_until(lambda s: any("_draw_" in b for b in self.buttons()), seed)
            if self.state:
                break
        button = next(b for b in self.buttons() if "_draw_" in b)
        await self.tap(button)
        self.assertFalse(self.state["view"]["mtest"]["draw"])
        await self.tap(button)
        self.assertTrue(self.state["view"]["mtest"]["draw"])
        keys = [b for b in self.buttons() if "_batapp_" in b]
        self.assertEqual(len(keys), 2)
        # An attacking plan from an older keyboard must not get through.
        from engine.approach_modifiers import BATTING_APPROACHES
        from services import mtest_rules as R
        banned = next(i for i, (k, _, _) in enumerate(BATTING_APPROACHES)
                      if k not in R.DRAW_APPROACHES)
        text, alert = await self.tap(re.sub(r"_\d+$", f"_{banned}", keys[0]))
        self.assertTrue(alert)
        await self.play_until(lambda s: False, seed)
        self.assertIn(self.settled()[0].kind, ("drawn", "wickets", "runs", "innings", "tie"))


class Recovery(Base):
    async def test_rcl_restores_every_decision_after_a_restart(self):
        await self.begin(seed=3)
        rng, seen = random.Random(3), set()
        while self.state is not None:
            action = self.state["next_action"]
            if action not in seen:
                seen.add(action)
                self.ctx.bot_data.clear()                    # the bot restarted
                self.ctx.sent.clear()
                await self.play.resume(self.update(TG[1]), self.ctx, self.mid)
                self.assertEqual(self.state["next_action"], action)
                self.assertTrue(self.buttons())
            await self.step(rng)
        self.assertGreaterEqual(len(seen), 4)
        self.assertEqual(len(self.settled()), 1)

    async def test_same_seed_survives_a_restart_unchanged(self):
        async def run(restart):
            await self.begin(seed=11)
            rng, n = random.Random(5), 0
            while self.state is not None:
                n += 1
                last = json.dumps(self.state["archive"], default=str)
                if restart and n % 7 == 0:
                    self.ctx.bot_data.clear()
                    await self.play.resume(self.update(), self.ctx, self.mid)
                await self.step(rng)
            return last
        self.assertEqual(await run(False), await run(True))

    async def test_rcl_posts_the_buttons_at_the_bottom_of_the_chat(self):
        """An edit in place would change a message nobody can see any more."""
        await self.begin()
        for _ in range(2):                                   # a picker, then an approach
            old, before = self.state["view"]["action_msg_id"], self.buttons()
            for call in ("delete_message", "send_message", "edit_message_text"):
                getattr(self.ctx.bot, call).reset_mock()
            self.ctx.bot_data.pop(f"rcl_cd_{self.mid}", None)
            await self.play.resume(self.update(), self.ctx, self.mid)
            self.ctx.bot.delete_message.assert_awaited_once_with(CHAT, old)
            self.ctx.bot.edit_message_text.assert_not_awaited()
            self.assertEqual(self.ctx.bot.send_message.await_count, 1)
            self.assertEqual(self.buttons(), before)
            tracked = self.state["view"]
            self.assertNotEqual(tracked["action_msg_id"], old)
            self.assertNotIn(old, tracked["over_msg_ids"])
            await self.step(random.Random(1))

    async def test_rcl_edits_a_prompt_too_old_to_delete(self):
        await self.begin()
        old = self.state["view"]["action_msg_id"]
        self.ctx.bot.delete_message.side_effect = RuntimeError("message can't be deleted")
        self.ctx.bot.send_message.reset_mock()
        await self.play.resume(self.update(), self.ctx, self.mid)
        self.assertEqual(self.ctx.bot.edit_message_text.await_args.kwargs["message_id"], old)
        self.ctx.bot.send_message.assert_not_awaited()
        self.assertTrue(self.buttons())

    async def test_a_card_that_cannot_be_made_never_costs_the_result(self):
        from services import mtest_scorecard
        await self.begin(seed=2)
        with patch.object(mtest_scorecard, "final_cards", side_effect=RuntimeError("bad card")):
            await self.play_until(lambda s: False, 2)
        self.assertEqual(self.row().status, "completed")
        self.assertEqual(len(self.settled()), 1)
        self.assertTrue(any("Result" in (m.text or "") for m in self.ctx.sent))
        self.assertIsNone(self.state)

    async def test_strangers_cannot_resume(self):
        await self.begin()
        update = self.update(4242)
        await self.play.resume(update, self.ctx, self.mid)
        self.assertIn("Only the two captains", update.effective_message.reply_text.await_args.args[0])

    async def test_failed_settlement_can_be_retried(self):
        await self.begin(seed=2)
        with patch.object(self.play, "_write_result", return_value=None):
            await self.play_until(lambda s: self.M.is_completed(s), 2)
        self.assertEqual(self.row().status, "active")
        await self.play.resume(self.update(), self.ctx, self.mid)
        self.assertEqual(self.row().status, "completed")
        self.assertEqual(len(self.settled()), 1)

    async def test_failed_settlement_retries_itself(self):
        await self.begin(seed=2)
        with patch.object(self.play, "_write_result", return_value=None):
            await self.play_until(lambda s: self.M.is_completed(s), 2)
            told = len(self.ctx.sent)
            for attempt in range(1, 4):                    # quiet while it keeps failing
                self.ctx.job = self.ctx.job_queue.jobs[-1]
                self.assertEqual(self.ctx.job.data["attempt"], attempt)
                await self.ctx.job.callback(self.ctx)
            self.assertEqual(len(self.ctx.sent), told)
        self.ctx.job = self.ctx.job_queue.jobs[-1]
        await self.ctx.job.callback(self.ctx)
        self.assertEqual(self.row().status, "completed")
        self.assertEqual(len(self.settled()), 1)

    async def test_settling_twice_writes_once(self):
        await self.begin(seed=2)
        captured = {}
        real = self.play._write_result

        def spy(mid, state, **kw):
            captured["state"] = state
            return real(mid, state, **kw)
        with patch.object(self.play, "_write_result", spy):
            await self.play_until(lambda s: False, 2)
        self.assertEqual(real(self.mid, captured["state"]), {})
        self.assertEqual(len(self.settled()), 1)

    async def test_a_failed_championship_write_rolls_the_result_back(self):
        await self.begin(seed=2)
        from services import mtc_service
        with patch.object(mtc_service, "settle", side_effect=RuntimeError("db")):
            await self.play_until(lambda s: self.M.is_completed(s), 2)
        self.assertEqual(self.row().status, "active")
        self.assertEqual(self.settled(), [])


class Clock(Base):
    async def fire(self):
        job = self.ctx.job_queue.jobs[-1]
        self.ctx.job_queue.jobs.remove(job)
        await job.callback(SimpleNamespace(bot=self.ctx.bot, bot_data=self.ctx.bot_data,
                                           job_queue=self.ctx.job_queue, job=job))

    async def test_reminder_then_forfeit(self):
        await self.begin()
        self.assertEqual(len(self.ctx.job_queue.jobs), 1)
        self.state["turn_at"] -= 200
        await self.fire()
        self.assertTrue(any("your turn" in (m.text or "") for m in self.ctx.sent))
        self.assertEqual(self.row().status, "active")
        self.assertEqual(self.ctx.bot.send_message.await_args.kwargs["reply_to_message_id"],
                         self.state["view"]["action_msg_id"], "a tap jumps to the buttons")
        self.state["turn_at"] -= 600
        await self.fire()
        row = self.row()
        self.assertEqual((row.status, row.margin_type), ("completed", "forfeit"))
        self.assertEqual(row.winner_id, self.users[0])         # the bowling captain was away

    async def test_the_reminder_is_cleared_away_once_they_have_played(self):
        await self.begin()
        self.state["turn_at"] -= 200
        await self.fire()
        reminder = self.ctx.sent[-1]
        self.assertIn("your turn", reminder.text)
        await self.play_until(lambda s: s["view"]["current_over"] > 1)
        deleted = [c.args[1] for c in self.ctx.bot.delete_message.await_args_list]
        self.assertEqual(deleted.count(reminder.message_id), 1)

    async def test_a_forfeit_that_cannot_be_saved_waits_quietly(self):
        await self.begin()
        self.state["turn_at"] -= 200
        await self.fire()
        self.state["turn_at"] -= 600
        told = len(self.ctx.sent)
        with patch.object(self.play, "_write_result", return_value=None), \
                patch.object(self.ctx.job_queue, "run_once",
                             wraps=self.ctx.job_queue.run_once) as again:
            await self.fire()
        self.assertEqual(len(self.ctx.sent), told)
        self.assertGreaterEqual(again.call_args.args[1], self.play.RETRY_AFTER)
        await self.fire()
        self.assertEqual(self.row().margin_type, "forfeit")

    async def test_a_move_resets_the_clock(self):
        await self.begin()
        stale = self.ctx.job_queue.jobs[-1]
        self.state["turn_at"] -= 5000
        await self.tap(next(b for b in self.buttons() if "_bowler_" in b))
        self.assertLess(time.time() - self.state["turn_at"], 5)
        await stale.callback(SimpleNamespace(bot=self.ctx.bot, bot_data=self.ctx.bot_data,
                                             job_queue=self.ctx.job_queue, job=stale))
        self.assertEqual(self.row().status, "active")

    async def lose_the_next_question(self):
        """Tap with Telegram down. Returns what brings it back."""
        from telegram.error import TimedOut
        bot = self.ctx.bot
        working = bot.send_message.side_effect, bot.edit_message_text.side_effect
        pick = next(b for b in self.buttons() if "_bowler_" in b)
        bot.send_message.side_effect = bot.edit_message_text.side_effect = TimedOut()
        await self.tap(pick)

        def restore():
            bot.send_message.side_effect, bot.edit_message_text.side_effect = working
        return restore

    def next_tick(self):
        return round(self.ctx.job_queue.jobs[-1].when)

    async def test_a_question_that_never_arrived_is_asked_again(self):
        await self.begin()
        restore = await self.lose_the_next_question()
        told = len(self.ctx.sent)
        waits = [self.next_tick()]
        for _ in range(5):                                      # still down
            await self.fire()
            waits.append(self.next_tick())
        self.assertEqual(waits, [3, 10, 30, 60, 60, 60])
        self.assertEqual(len(self.ctx.sent), told)
        restore()
        self.state["turn_at"] -= 170
        await self.fire()
        self.assertEqual(len(self.ctx.sent), told + 1)
        self.assertTrue(any("_bowlapp_" in b for b in self.buttons()))
        # Their time starts when they can see the question.
        self.assertLess(time.time() - self.state["turn_at"], 5)
        self.assertGreater(self.next_tick(), self.play.REMIND_AFTER - 5)
        await self.play_until(lambda s: s["view"]["current_over"] > 1)

    async def test_a_restart_still_asks_the_question_again(self):
        await self.begin()
        restore = await self.lose_the_next_question()
        self.ctx.job_queue.jobs.clear()
        restore()
        await self.play.heartbeat(self.ctx, self.mid, self.state)
        await self.fire()
        self.assertTrue(any("_bowlapp_" in b for b in self.buttons()))

    async def test_a_chat_that_cannot_be_reached_does_not_hold_the_match_for_ever(self):
        await self.begin()
        await self.lose_the_next_question()
        for _ in range(40):
            if self.state is None or self.M.is_completed(self.state):
                break
            self.state["turn_at"] -= self.next_tick()           # the time it waited
            await self.fire()
        self.assertEqual(self.row().margin_type, "forfeit")

    async def test_heartbeat_gives_a_restarted_match_time(self):
        await self.begin()
        self.state["turn_at"] -= 9000
        self.ctx.job_queue.jobs.clear()
        await self.play.heartbeat(self.ctx, self.mid, self.state)
        self.assertEqual(len(self.ctx.job_queue.jobs), 1)
        left = self.play.FORFEIT_AFTER - (time.time() - self.state["turn_at"])
        self.assertGreater(left, self.play.RESTART_GRACE - 5)


class Conceding(Base):
    async def concede(self, tg):
        update = self.update(tg)
        await self.play.end_handler(update, self.ctx, self.mid)
        markup = update.effective_message.reply_text.await_args.kwargs["reply_markup"]
        return markup.inline_keyboard[0][0].callback_data

    async def test_quitting_early_costs_the_quitter_but_pays_nobody(self):
        await self.begin()
        data = await self.concede(TG[0])
        _, alert = await self.tap(data, TG[1])
        self.assertTrue(alert)
        await self.tap(data, TG[0])
        row = self.settled()[0]
        self.assertEqual(row.winner_id, self.users[1])
        self.assertEqual((row.points1, row.points2), (0, None))

    async def test_conceding_shows_the_score_and_takes_the_buttons_down(self):
        await self.begin()
        await self.play_until(lambda s: s["view"] and s["view"]["current_over"] > 2)
        view, data = self.state["view"], await self.concede(TG[0])
        prompt, score = view["action_msg_id"], f"{view['total_runs']}/{view['total_wickets']}"
        query = SimpleNamespace(data=data, from_user=SimpleNamespace(id=TG[0]), message=MagicMock(),
                                answer=AsyncMock(), edit_message_reply_markup=AsyncMock())
        with patch.object(self.play, "_write_result", return_value=None):
            await self.play.callback(SimpleNamespace(callback_query=query), self.ctx)
        query.edit_message_reply_markup.assert_not_awaited()      # not saved: try again
        await self.play.callback(SimpleNamespace(callback_query=query), self.ctx)
        query.edit_message_reply_markup.assert_awaited_once_with(reply_markup=None)
        card = self.ctx.sent[-1].text
        self.assertIn("conceded", card)
        self.assertIn(score, card)
        self.assertNotIn("⏳", card)
        self.assertIn(prompt, [c.args[1] for c in self.ctx.bot.delete_message.await_args_list])

    async def test_quitting_after_an_innings_pays_the_winner(self):
        await self.begin()
        await self.play_until(lambda s: s["innings_no"] == 2)
        await self.tap(await self.concede(TG[0]), TG[0])
        row = self.settled()[0]
        self.assertEqual((row.points1, row.points2), (0, 12))
        from database import get_session
        from models import MatchRewardSettlement, MtcPlayerStat
        session = get_session()
        self.assertIsNone(session.get(MatchRewardSettlement, self.mid))
        self.assertEqual(session.query(MtcPlayerStat).filter_by(match_id=self.mid).count(), 0)
        session.close()


class Commands(Base):
    async def test_rcl_endmatch_and_matchinfo_find_the_test(self):
        from handlers import cipl_play, match
        await self.begin()
        self.ctx.bot_data.clear()
        with patch("handlers.event_studio.handle_match_command", AsyncMock(return_value=False)):
            self.ctx.sent.clear()
            await cipl_play.rcl_handler(self.update(), self.ctx)
            self.assertTrue(self.buttons())
            self.ctx.args = [str(self.mid)]
            self.ctx.bot_data.pop(f"rcl_cd_{self.mid}", None)
            self.ctx.sent.clear()
            await cipl_play.rcl_handler(self.update(), self.ctx)
            self.assertTrue(self.buttons())
            self.ctx.args = []
            update = self.update()
            await match.endmatch_handler(update, self.ctx)
            self.assertIn("Concede this Test", update.message.reply_text.await_args.args[0])
            update = self.update()
            await match.info_handler(update, self.ctx)
            self.assertIn("to pick a bowler", update.message.reply_text.await_args.args[0])
        await self.tap(await Conceding.concede(self, TG[0]), TG[0])

    async def test_history_shows_every_innings_not_a_sum(self):
        """Two innings a side used to read as one "541/20", and as "1st" and "2nd"."""
        from database import get_session
        from handlers import h2h, match
        from models import Match
        await self.begin()
        await self.play_until(lambda s: s["innings_no"] == 3)
        first, second = ("&amp;".join(f" {i['runs']}{'' if i['all_out'] else '/' + str(i['wickets'])}"
                                      + (" d" if i["declared"] else "") + " " for i in
                                      self.state["archive"] if i["bat"] == side).strip()
                         for side in (0, 1))
        await self.tap(await Conceding.concede(self, TG[0]), TG[0])

        async def say(handler, *args):
            update, self.ctx.args = self.update(), list(args)
            await handler(update, self.ctx)
            sent = update.message.reply_text.await_args
            return sent.args[0], sent.kwargs.get("reply_markup")

        text, _ = await say(match.lastmatch_handler)
        self.assertIn(f"🔴 @ana: <b>{first}", text)
        self.assertIn(f"🟢 @bo: <b>{second}</b>", text)
        with patch.dict(os.environ, BOT_USERNAME="cmu_bot"):
            text, buttons = await say(match.recentmatches_handler)
        self.assertRegex(text, rf"{re.escape(first)}.* vs {re.escape(second)}.*/lsc {self.mid}</code>")
        self.assertNotIn(f"sc_{self.mid}", str(buttons))      # the Mini App has no page for it
        text, _ = await say(h2h.h2h_handler, "@bo")
        self.assertRegex(text, rf"{re.escape(first)}.* vs {re.escape(second)}")
        session = get_session()
        try:
            row = session.get(Match, self.mid)
            self.assertIn(f"@ana vs @bo · {first}", match._describe_scorecard_match(session, self.mid))
            row.batting_first_id = row.user2_id
            self.assertIn(f"@bo vs @ana · {first}", match._describe_scorecard_match(session, self.mid))
        finally:
            session.rollback()
            session.close()

    def test_history_wording(self):
        from handlers.h2h import _margin_text
        from services.match_outcome import margin_phrase
        for kind, value, text in (("runs", 12, "by 12 runs"), ("drawn", None, "Drawn"),
                                  ("innings", 1, "by an innings and 1 run"),
                                  ("innings", 7, "by an innings and 7 runs")):
            row = SimpleNamespace(margin_type=kind, margin_value=value)
            self.assertEqual(margin_phrase(row), text)
            if value:
                self.assertEqual(_margin_text(row), text)

    def test_parse_format(self):
        from handlers.mtest import parse_format
        self.assertEqual(parse_format([]), ("mini", []))
        self.assertEqual(parse_format(["10", "@bo"]), ("classic", ["@bo"]))
        self.assertEqual(parse_format(["@bo"]), ("mini", ["@bo"]))
        self.assertEqual(parse_format(["FINAL"]), ("final", []))
        self.assertEqual(parse_format(["7", "@bo"]), (None, ["@bo"]))
        self.assertEqual(parse_format(["123456789"]), ("mini", ["123456789"]))


class Cards(Base):
    async def test_cards_render_and_scores_add_up(self):
        from services import mtest_scorecard as S, scorecard_delivery as D
        await self.begin(seed=4)
        captured = {}
        real = self.play._write_result
        with patch.object(self.play, "_write_result",
                          lambda mid, st, **kw: captured.update(st=st) or real(mid, st, **kw)):
            await self.play_until(lambda s: False, 4)
        cards = S.final_cards(captured["st"])
        for inn in captured["st"]["archive"]:
            bat = next(c for c in cards if c["innings"] == inn["n"] and c["card_type"] == "batting")
            p = bat["payload"]
            self.assertEqual(sum(r["runs"] for r in p["batsmen_rows"]) + p["extras_dict"]["total"],
                             inn["runs"])
            self.assertTrue(S.is_test_card(p))
        json.dumps([c["payload"] for c in cards])
        # Two archived innings of a live Test are never summed up as a result.
        self.assertEqual(D.ensure_summary_card(self.mid, cards[:4]), cards[:4])
        self.assertTrue(S.render_summary(cards[-1]["payload"])[:4] == b"\x89PNG")
        self.assertIn(captured["st"]["result"]["text"], S.text_summary(cards[-1]["payload"]))


class Launch(Base):
    """The two lobbies hand over a playable Test."""

    def add_players(self, session, base):
        from models import Player
        out = []
        for p in make_xi(base):
            row = Player(name=f"{p['name']}-{base}", rating=80, category=p["category"],
                         country="India", bat_hand="Right", bowl_hand="Right",
                         bowl_style=p["bowl_style"], bat_rating=p["bat_rating"],
                         bowl_rating=p["bowl_rating"])
            session.add(row)
            out.append(row)
        session.flush()
        return out

    def newest(self):
        from database import get_session
        from models import Match
        session = get_session()
        row = session.query(Match).order_by(Match.id.desc()).first()
        session.close()
        self.mid = row.id
        return row

    def users_by_tg(self, session):
        from models import User
        return [session.query(User).filter_by(telegram_id=tg).one() for tg in TG]

    def close_open_matches(self):
        from database import get_session
        from models import Match
        session = get_session()
        session.query(Match).filter(Match.status == "active").update({"status": "abandoned"})
        session.commit()
        session.close()

    async def test_mtest_lobby(self):
        from database import get_session
        from handlers import letsplay, mtest
        from models import UserRoster
        self.close_open_matches()
        session = get_session()
        for user, base in zip(self.users_by_tg(session), (3000, 4000)):
            if not session.query(UserRoster).filter_by(user_id=user.id).count():
                for i, player in enumerate(self.add_players(session, base)):
                    session.add(UserRoster(user_id=user.id, player_id=player.id,
                                           order_position=i + 1))
        session.commit()
        session.close()
        update = self.update()
        update.effective_chat.type = "supergroup"
        update.effective_user = SimpleNamespace(id=TG[0], username="ana", first_name="Ana",
                                                last_name=None, is_bot=False, full_name="Ana")
        self.ctx.args = ["10", "@bo"]
        await mtest.mtest_handler(update, self.ctx)
        text = update.effective_message.reply_text.await_args.args[0]
        self.assertIn("Major Test", text)
        draft = next(v for v in self.ctx.bot_data.values()
                     if isinstance(v, dict) and v.get("mtest"))
        self.assertEqual((draft["mtest"], draft["overs"]), ("classic", 20))
        draft.update(pitch_type="Dusty", status="showxi", toss_winner_side="guest",
                     toss_decision="bat")
        await letsplay._launch_match(self.ctx, draft, "bat", "guest")
        row = self.newest()
        self.assertEqual((row.match_type, row.overs, row.pitch_type), ("mtest", 20, "Dusty"))
        self.assertEqual((self.state["mode"], self.state["fmt"]), ("mtest", "classic"))
        self.assertEqual(self.state["teams"][0]["user_tg"], TG[1])       # the guest bats
        await self.play_until(lambda s: s["view"] and s["view"]["current_over"] >= 1)

    async def test_mtest_without_an_opponent_explains_itself(self):
        from handlers import mtest
        self.close_open_matches()
        update = self.update()
        update.effective_user = SimpleNamespace(id=TG[0], username="ana", first_name="Ana",
                                                last_name=None, is_bot=False, full_name="Ana")
        self.ctx.args = ["7"]
        await mtest.mtest_handler(update, self.ctx)
        self.assertIn("5, 10 or 20", update.effective_message.reply_text.await_args.args[0])
        self.ctx.args = ["final"]
        await mtest.mtest_handler(update, self.ctx)
        self.assertIn("no Grand Final", update.effective_message.reply_text.await_args.args[0])

    async def test_cmtest_lobby(self):
        from database import get_session
        from handlers import challenge, cipl_play, mtest
        from models import ChallengeLeague, ChallengeMode, ChallengePlayer, ChallengeTeam
        self.close_open_matches()
        session = get_session()
        mode = ChallengeMode(name="Leagues")
        session.add(mode)
        session.flush()
        league = ChallengeLeague(mode_id=mode.id, name="Test League", short_code="TSL")
        session.add(league)
        session.flush()
        picks = {}
        for name, base in (("Alpha", 100), ("Beta", 200)):
            team = ChallengeTeam(league_id=league.id, name=name, short_name=name[:3].upper())
            session.add(team)
            session.flush()
            ids = []
            for p in make_xi(base):
                row = ChallengePlayer(team_id=team.id, name=p["name"],
                                      details_json=json.dumps(p))
                session.add(row)
                session.flush()
                ids.append(row.id)
            picks[name] = (team.id, ids)
        session.commit()
        users = [u.id for u in self.users_by_tg(session)]
        session.close()
        update = self.update()
        update.effective_user = SimpleNamespace(id=TG[0], username="ana", first_name="Ana",
                                                last_name=None, is_bot=False, full_name="Ana")
        self.ctx.args = ["20", "@bo"]
        with patch.object(challenge, "_arm_selection_timer", AsyncMock()):
            await mtest.cmtest_handler(update, self.ctx)
        draft = next(v for v in self.ctx.bot_data.values()
                     if isinstance(v, dict) and v.get("mtest"))
        self.assertEqual((draft["mtest"], draft["overs"], draft["host_picks_league"]),
                         ("grand", 40, True))
        self.assertIn("Grand Test", challenge._team_picker_prompt(draft, "host"))
        for side, name in (("host", "Alpha"), ("target", "Beta")):
            draft.update({f"{side}_league_key": "ispl", f"{side}_league_id": draft["multi_leagues"][0]["id"],
                          f"{side}_league_name": "Test League", f"{side}_team": name,
                          f"{side}_team_id": picks[name][0]})
        self.assertFalse(challenge.is_street_draft(draft))        # even with ISPL squads
        draft.update(pitch_type="Green", turn="complete", xi_selections={
            side: {"player_ids": picks[name][1], "finalized": True}
            for side, name in (("host", "Alpha"), ("target", "Beta"))})
        query = SimpleNamespace(answer=AsyncMock(), edit_message_text=AsyncMock(),
                                message=SimpleNamespace(message_id=1), data="x")
        await cipl_play._launch_after_toss(self.ctx, query, draft, draft["draft_id"], "bat", "host")
        self.assertEqual(query.answer.await_args.args, ())
        row = self.newest()
        self.assertEqual((row.match_type, row.overs), ("mtest", 40))
        self.assertEqual(self.state["fmt"], "grand")
        self.assertEqual([t["user_id"] for t in self.state["teams"]], users)
        self.assertEqual(self.state["teams"][0]["challenge_team_id"], picks["Alpha"][0])
        self.assertEqual(self.state["league_name"], "Test League")
        # A second tap on Start must not cancel the live Test.
        self.assertIsNotNone(await cipl_play._live_cipl_state(self.ctx, draft))
        await self.play_until(lambda s: s["view"] and s["view"]["current_over"] >= 2)


if __name__ == "__main__":
    unittest.main()
