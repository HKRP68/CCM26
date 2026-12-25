"""The ISPL scorecard in the Mini App: the figures its street rules add.

Plays a match with the real commands (see ``test_ispl_pause``) and reads what
``/api/match`` would send for it.
"""

import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ispl_pause as pause  # noqa: E402

TG = pause.TG
EXTRA = ("services.crickidex_arena", "services.match_webapp_service")
_plain = pause.tests._plain


def setUpModule():
    pause.tests._plain = _plain + EXTRA
    pause.setUpModule()


def tearDownModule():
    pause.tearDownModule()
    pause.tests._plain = _plain


class Arena(pause.ISPL):
    def payload(self, tg=TG[0]):
        from database import get_session
        from models import Match, User
        from services import crickidex_arena
        session = get_session()
        try:
            return crickidex_arena.serialize_match_state(
                session, session.get(Match, self.mid),
                session.query(User).filter_by(telegram_id=tg).one())
        finally:
            session.close()

    async def play_until(self, stop, limit=400):
        rng = random.Random(4)
        for _ in range(limit):
            if self.state is None or stop(self.state):
                return
            action = await self.waiting()
            choices = self.buttons_for(pause.STEPS[action][1])
            await self.answer(action, int(rng.choice(choices).rpartition("_")[2]))
        self.fail("the match never got there")

    def check_innings(self, payload, idx, stats):
        """Batters plus extras must add up to the total, 50-50 swing included."""
        innings = payload["innings"][idx]
        self.assertTrue(innings["extrasKnown"])
        batted = {str(p["id"]) for p in payload["host" if idx == 0 else "guest"]["xi"]}
        self.assertEqual(sum(s["runs"] for rid, s in stats.items() if rid in batted)
                         + innings["extras"], innings["runs"])

    async def test_both_innings_add_up_and_name_their_street_calls(self):
        await self.begin(seed=7)        # the same match every time: this one goes the distance
        await self.play_until(lambda s: s["innings"] == 1 and s["current_over"] > 8)
        now = self.payload()
        self.check_innings(now, 0, now["innings1Stats"])
        calls, = now["street"]
        self.assertTrue(calls["tape"])
        self.assertTrue(calls["fifty50"]["resolved"])
        self.assertEqual(calls["fifty50"]["swing"], self.state["fifty50"]["adjustment"])
        await self.play_until(lambda s: s["innings"] == 2 and s["current_over"] > 2)
        now = self.payload()
        self.check_innings(now, 0, now["innings1Stats"])
        self.check_innings(now, 1, now["innings2Stats"])
        self.assertEqual(len(now["street"]), 2)
        self.assertEqual(now["street"][0]["fifty50"], calls["fifty50"])

    async def test_a_nine_is_counted_and_marked(self):
        await self.begin(over=2)
        striker = self.state["batting_order"][0]
        self.state["bat_stats"].setdefault(str(striker["roster_id"]), {}).update(
            runs=9, balls=1, nines=1, out=False)
        self.state["timeline"] = ["9️⃣", "🅽🅱"]
        await self.cp._ss(self.ctx, self.mid, self.state)
        now = self.payload()
        self.assertEqual(now["innings1Stats"][str(striker["roster_id"])]["nines"], 1)
        self.assertEqual(now["timeline"], [{"label": "9", "kind": "nine"},
                                           {"label": "nb", "kind": "extra"}])

    async def test_captains_only_watch_a_match_played_in_the_chat(self):
        await self.begin()
        for tg in TG:
            now = self.payload(tg)
            self.assertEqual((now["myRole"], now["isMyTurn"]), ("spectator", False))
            self.assertIsNotNone(now["street"])
