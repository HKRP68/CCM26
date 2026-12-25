"""A Test in the Mini App: its page, its buttons, and what it must never do.

Real matches over the fake Telegram and throwaway database of ``test_mtest_play``;
``/api/match`` is read the way ``admin.match_rest_poll`` builds it.
"""

import json
import os
import random
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_fiveday_play as five  # noqa: E402
import test_mtest_play as shared  # noqa: E402

TG, CHAT = shared.TG, shared.CHAT
_plain = shared.MODULES


def setUpModule():
    shared.MODULES = _plain + ("services.crickidex_arena", "services.match_webapp_service",
                               "services.match_webapp_access", "services.mtest_arena")
    shared.setUpModule()


def tearDownModule():
    shared.tearDownModule()
    shared.MODULES = _plain


class Reads:
    def page(self, tg=TG[0]):
        """What ``/api/match`` sends, through JSON as the browser gets it."""
        from database import get_session
        from models import Match, User
        from services import crickidex_arena
        session = get_session()
        try:
            sent = crickidex_arena.serialize_match_state(
                session, session.get(Match, self.mid),
                session.query(User).filter_by(telegram_id=tg).first())
            return json.loads(json.dumps(sent))
        finally:
            session.close()

    def check(self, sent):
        """Everything on the page must agree with everything else on it."""
        page = sent["testMatch"]
        self.assertEqual((sent["myRole"], sent["isMyTurn"]), ("spectator", False))
        for inn in page["innings"]:
            self.assertEqual(sum(b["runs"] for b in inn["batting"]) + inn["extras"], inn["runs"])
            self.assertEqual(len(inn["fow"]), inn["wickets"])
            self.assertEqual(sum(b["status"] == "out" for b in inn["batting"]), inn["wickets"])
        for idx, team in enumerate(page["teams"]):
            self.assertEqual(team["scores"], [i["score"] for i in page["innings"] if i["bat"] == idx])
        if page["now"] and page["now"]["odds"]:
            self.assertEqual(sum(page["now"]["odds"]), 100)
        return page


class MiniPage(Reads, shared.Base):
    async def test_every_stage_of_a_match(self):
        await self.begin(seed=3)
        page = self.check(self.page())
        self.assertEqual([t["scores"] for t in page["teams"]], [["0/0"], []])
        self.assertIn("pick a bowler", page["now"]["waiting"])
        self.assertEqual(len(page["now"]["crease"]["batters"]), 2)
        seen = 0
        while self.state is not None:
            state = self.state
            if len(state["archive"]) >= seen and state["next_action"] == self.M.A_BREAK:
                seen += 1
                page = self.check(self.page())
                self.assertIsNone(page["now"]["crease"])
                self.assertEqual(page["now"]["title"], "Innings break")
                self.assertTrue(page["feed"][0]["items"])       # the wickets of what is over
            elif state["view"] and state["view"]["current_over"] == 3:
                page = self.check(self.page())
                kinds = {i["kind"] for i in page["feed"][0]["items"]}
                self.assertTrue({"ball", "over"} <= kinds)
                self.assertEqual([o["n"] for o in page["now"]["crease"]["overs"]], [1, 2])
            await self.step(random.Random(len(json.dumps(state["archive"], default=str))))
        self.assertGreaterEqual(seen, 2)

    async def test_the_page_outlives_the_match(self):
        await self.begin(seed=3)
        await self.play_until(lambda s: len(s["archive"]) == 2 and s["view"])
        live = self.page()["testMatch"]
        await self.play_until(lambda s: False)
        self.assertIsNone(self.state)
        sent = self.page()
        page = self.check(sent)
        self.assertEqual((sent["status"], page["status"], page["now"]), ("completed", "completed", None))
        row = self.row()
        self.assertEqual(page["result"]["winner"] is None, row.winner_id is None)
        for before, after in zip(live["innings"][:2], page["innings"]):
            for key in ("score", "label", "batting", "bowling", "fow", "how"):
                self.assertEqual(before[key], after[key], key)
        self.assertEqual([t["name"] for t in page["teams"]], [t["name"] for t in live["teams"]])
        self.assertEqual(len(page["teams"][0]["xi"]), 11)
        self.assertTrue(page["feed"])
        self.assertTrue(page["result"]["potm"]["name"])

    async def test_a_conceded_match_still_has_a_page(self):
        await self.begin(seed=3)
        await self.play_until(lambda s: s["view"] and s["view"]["current_over"] == 3)
        async with self.play.get_match_lock(self.mid):
            await self.play._forfeit(self.ctx, self.mid, self.state, 0, "Conceded.")
        page = self.page()["testMatch"]
        self.assertEqual(page["result"]["winner"], 1)
        self.assertIsNone(page["result"]["potm"])
        innings, = page["innings"]
        self.assertEqual(sum(r["runs"] for r in innings["batting"]) + innings["extras"], innings["runs"])
        self.assertTrue(innings["bowling"])

    async def test_a_picked_plan_is_not_on_the_page(self):
        await self.begin(seed=3)
        await self.play_until(lambda s: s["next_action"] == "PICK_BAT_APPROACH")
        plan = self.state["view"]["bowling_approach"]
        self.assertTrue(plan)
        before = json.dumps(self.page())
        self.state["view"]["bowling_approach"] = "secret_plan"
        await self.play.cp._ss(self.ctx, self.mid, self.state)
        after = json.dumps(self.page())
        self.assertNotIn("secret_plan", after)
        self.assertEqual(before, after)

    async def test_the_mini_app_can_neither_play_nor_settle_it(self):
        from database import get_session
        from services import match_webapp_service as W
        await self.begin(seed=3)
        self.assertTrue(W.is_view_only_match(self.state))
        session = get_session()
        self.addCleanup(session.close)
        user = self.state["teams"][0]["user_id"]
        ok, why = W.abandon_match(session, self.mid, user)
        self.assertFalse(ok)
        self.assertIn("/endmatch", why)
        self.assertIsNone(W.build_snapshot(session, self.mid, user))
        self.assertFalse(W.get_scorecard_any(session, self.mid, user)["ok"])
        # Seen by a poll after the last ball, before the chat has settled it.
        self.M.forfeit(self.state, 0)
        await self.play.cp._ss(self.ctx, self.mid, self.state, next_action="COMPLETED", force=True)
        self.assertIsNone(W.ensure_webapp_match_completed(session, self.mid))
        self.assertIsNone(W.finalize_webapp_match(session, self.mid))
        self.assertNotEqual(self.row().status, "completed")
        self.assertEqual(self.page()["status"], "completed")


class Linked:
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from telegram import InlineKeyboardButton
        p = patch.object(self.play.cp, "_miniapp_row", side_effect=lambda s: [[
            InlineKeyboardButton("📊 View Match", url=f"https://t.me/b?startapp=cricket_{s['match_id']}_{s['chat_id']}")]])
        p.start()
        self.addCleanup(p.stop)

    def linked(self, message):
        rows = message.markup.inline_keyboard if message.markup else []
        return any(b.url and f"cricket_{self.mid}_{CHAT}" in b.url for r in rows for b in r)


class MiniButtons(Linked, shared.Base):
    async def test_the_scorecard_is_a_tap_away_from_launch_to_result(self):
        await self.begin(seed=3)
        launch, prompt = self.ctx.sent[0], self.ctx.sent[-1]
        self.assertTrue(self.linked(launch))
        self.assertIn("Manage match", prompt.text)
        self.assertIn(f"cricket_{self.mid}_{CHAT}", prompt.text)
        self.assertFalse(self.linked(prompt))                   # its buttons are for playing
        await self.play_until(lambda s: False)
        self.assertTrue(self.linked(next(m for m in self.ctx.sent if "· Result" in (m.text or ""))))


class ClassicButtons(Linked, five.FiveDay):
    async def test_breaks_and_a_resumed_match_link_to_it_too(self):
        await self.begin(seed=5)
        self.assertTrue(self.linked(self.ctx.sent[0]))
        with self.assertNoLogs("handlers", "ERROR"):
            await self.play_until(lambda s: s["clock"]["day"] == 2)
            for word in ("LUNCH", "TEA", "STUMPS"):
                card = next(m for m in self.ctx.sent if word in (m.text or "").split("\n")[0])
                self.assertTrue(self.linked(card), word)
            # Stumps with its picture: the button goes under the photo.
            self.render_stumps.return_value = b"png"
            await self.play_until(lambda s: s["clock"]["day"] == 3)
            markup = self.ctx.bot.send_photo.await_args.kwargs["reply_markup"]
            self.assertIn(f"cricket_{self.mid}_{CHAT}", markup.inline_keyboard[0][0].url)
            await self.play.reopen(self.ctx, self.mid, self.state)
            self.assertTrue(self.linked(next(m for m in self.ctx.sent if "resumed" in (m.text or ""))))
            await self.play_until(lambda s: False)
        self.assertTrue(self.linked(next(m for m in self.ctx.sent if "· Result" in (m.text or ""))))


class ClassicPage(Reads, five.FiveDay):
    def forget_the_log(self):
        """A poster stored before it kept what happened in each session."""
        from database import get_session
        from models import MatchScorecardImage
        session = get_session()
        row = session.query(MatchScorecardImage).filter_by(match_id=self.mid, card_type="summary").one()
        payload = json.loads(row.payload_json)
        for day in payload["days"]:
            day.pop("log", None)
            day.pop("note", None)
        row.payload_json = json.dumps(payload)
        session.commit()
        session.close()

    async def test_spells_days_and_sky_and_the_page_afterwards(self):
        await self.begin(seed=5)
        rng, deepest = random.Random(5), 0
        while self.state is not None:
            state = self.state
            if state["next_action"] == five.TEMPO:
                # The field is set but secret until the spell is bowled.
                before = self.page()
                state["view"]["field"]["plan"] = "secret_plan"
                state["desk"]["marker"] = "secret_desk"
                await self.play.cp._ss(self.ctx, self.mid, state)
                self.assertEqual(before, self.page())
                state["view"]["field"]["plan"] = "balanced"
                if state["clock"]["day"] > deepest:
                    deepest = state["clock"]["day"]
                    page = self.check(before)
                    self.assertEqual(page["now"]["day"], deepest)
                    self.assertTrue({"Sky", "Pitch", "Ball"} <= {k for k, _ in page["now"]["facts"]})
                    self.assertEqual(len([d for d in page["days"] if len(d["sessions"]) == 3]),
                                     deepest - 1)
                    day_one = page["days"][0]["sessions"] if deepest > 1 else None
            spells = len(state.get("spells") or [])
            await self.step(rng)
            if self.state and len(self.state.get("spells") or []) > spells:
                top = self.page()["testMatch"]["feed"][0]["items"]
                if top:
                    self.assertEqual(top[0]["kind"], "spell")
        self.assertGreater(deepest, 1)
        page = self.check(self.page())
        # Whose session each was, and what was scored, is still there.
        first = page["days"][0]
        self.assertEqual(first["sessions"], day_one)
        self.assertEqual([s["name"] for s in day_one], ["Morning", "Afternoon", "Evening"])
        self.assertTrue(first["note"])
        self.forget_the_log()
        page = self.check(self.page())
        self.assertEqual([(s["name"], s["winner"]) for s in page["days"][0]["sessions"]],
                         [(s["name"], s["winner"]) for s in day_one])
        self.assertEqual(page["label"], "Classic Test")
        self.assertTrue(page["result"]["text"])
        self.assertLessEqual(len(page["days"]), 5)
