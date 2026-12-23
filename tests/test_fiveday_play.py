"""Classic Test in chat: both questions of a spell, every card, both lobbies.

The fake Telegram and the throwaway database come from ``test_mtest_play``; the
shell (clock, settlement, ``/endmatch``) is tested there and only spot-checked
here with a five-day match inside it.
"""

import html
import json
import os
import random
import re
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_mtest_play as shared  # noqa: E402

setUpModule, tearDownModule = shared.setUpModule, shared.tearDownModule
TG, CHAT = shared.TG, shared.CHAT
FIELD, TEMPO = "PICK_CIPL_BOWLER", "PICK_BAT_APPROACH"
KEEP = {"declare", "shake", "accept", "refuse"}


class FiveDay(shared.Base):
    fmt = "day30"
    #: The line of a spell's card that shows both captains' choices.
    SPELL = re.compile(r"</b>  v  \S+ \w+ [🛡️🧱🎯⚔️]")

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from handlers import fiveday_play
        from services import fiveday_captain, fiveday_match
        self.five, self.T, self.C = fiveday_play, fiveday_match, fiveday_captain
        # Stumps in words, unless a test wants the picture.
        p = patch.object(fiveday_play.mtest_scorecard, "render_stumps", return_value=None)
        self.render_stumps = p.start()
        self.addCleanup(p.stop)

    def texts(self):
        return [m.text or "" for m in self.ctx.sent]

    def labels(self):
        """The words on the newest keyboard."""
        markup = next(m.markup for m in reversed(self.ctx.sent) if m.markup)
        return [b.text for row in markup.inline_keyboard for b in row]

    def button(self, action, last=None):
        """The newest button for ``action``, by its last word when there are several."""
        found = [b for b in self.buttons() if b.split("_")[1] == action
                 and (last is None or b.rpartition("x")[2] == last)]
        return found[0] if found else None

    async def step(self, rng, skip=KEEP):
        await super().step(rng, skip)

    async def begin_late(self, day, **kw):
        """A match that starts on ``day`` of five, so time is short."""
        await self.begin(**kw)
        self.state["clock"] = {"day": day, "pos": 0}
        self.T._wake(self.state)
        return self.state

    async def spell(self, plan="balanced", tempo="steady"):
        await self.tap(self.button("plan", plan))
        await self.tap(self.button("tempo", tempo))

    async def captains(self, stop=lambda s: False, limit=400):
        """Two sensible captains, through the real buttons."""
        for _ in range(limit):
            state = self.state
            if state is None or stop(state):
                return
            if state["next_action"] == self.M.A_BREAK:
                await self.tap(self.button("next"))
            elif state["next_action"] == self.M.A_FOLLOW_ON:
                await self.tap(f"mtx_follow_{self.mid}_{int(self.C.enforce_follow_on(state))}")
            elif state["next_action"] == FIELD:
                if self.C.should_declare(state):
                    batting = TG[self.M.batting_idx(state)]
                    await self.play.declare_handler(self.update(batting), self.ctx)
                    continue
                await self.tap(self.button("plan", self.C.field(state)[1]))
            else:
                await self.tap(self.button("tempo", self.C.tempo(state)))
        self.fail("the match never got there")


class Matches(FiveDay):
    async def test_every_length_plays_to_a_settled_result(self):
        for seed, fmt in enumerate(("day30", "day40", "day50", "day60")):
            with self.subTest(fmt=fmt):
                await self.begin(seed=seed, fmt=fmt)
                await self.captains()
                self.assertIsNone(self.state)
                self.assertEqual(self.row().status, "completed")
                self.assertEqual(len(self.settled()), 1)
                self.assertEqual(self.settled()[0].fmt, fmt)
                self.assertEqual(self.ctx.job_queue.jobs, [])
                self.assertTrue(any("Classic Test · Result" in t for t in self.texts()))
                self.assertEqual(self.deliver_card.await_args.args[2]["card_type"], "summary")

    async def test_any_buttons_still_reach_a_result(self):
        for seed in range(3):
            await self.begin(seed=seed)
            await self.play_until(lambda s: False, seed)
            self.assertEqual(self.row().status, "completed")
            self.assertEqual(len(self.settled()), 1)

    async def test_a_match_that_runs_out_of_time_is_drawn(self):
        await self.begin_late(5)
        await self.captains()
        row, texts = self.settled()[0], self.texts()
        self.assertEqual((row.kind, row.points1, row.points2), ("drawn", 4, 4))
        result = next(t for t in texts if "Classic Test · Result" in t)
        self.assertRegex(result, r"<b>Match drawn</b>\n<i>.+</i>")
        self.assertIsNone(self.row().winner_id)
        self.assertEqual(sum("STUMPS · DAY 5" in t for t in texts), 1)
        self.assertFalse(any("Day 6" in t for t in texts))

    async def test_a_win_on_the_stroke_of_a_break_needs_no_break_card(self):
        """The last over of a session can win the match. Nobody goes to Tea."""
        for day, at in ((2, 10), (2, 20), (2, 30), (5, 30)):
            with self.subTest(day=day, at=at):
                await self.begin(seed=3)
                await self.captains(lambda s: s["innings_no"] == 4 and s["next_action"] == FIELD)
                state = self.state
                state["clock"], state["stops"] = {"day": day, "pos": at - 1}, []
                view = state["view"]
                view["total_runs"] = self.M.target(state) - 1
                said = len(self.ctx.sent)
                for _ in range(6):
                    if self.state is None:
                        break
                    state["clock"], state["stops"] = {"day": day, "pos": at - 1}, []
                    await self.spell("attack", "attack")
                self.assertIsNone(self.state)
                self.assertFalse([t for t in self.texts()[said:]
                                  if re.search("LUNCH|TEA ·|STUMPS", t)])
                self.assertIsNotNone(self.settled()[0].winner_id)

    async def test_the_same_seed_survives_restarts_unchanged(self):
        async def run(restart):
            await self.begin(seed=11)
            rng, n = random.Random(5), 0
            while self.state is not None:
                n += 1
                last = json.dumps(self.state["archive"], default=str)
                if restart and n % 5 == 0:
                    self.ctx.bot_data.clear()
                    await self.play.resume(self.update(), self.ctx, self.mid)
                await self.step(rng)
            return last
        self.assertEqual(await run(False), await run(True))

    async def test_a_match_fits_in_a_sensible_save(self):
        await self.begin(fmt="day60")
        biggest = 0
        while self.state is not None:
            biggest = max(biggest, len(json.dumps(self.state, default=str)))
            size = len(self.ctx.sent)
            await self.captains(lambda s: len(self.ctx.sent) > size)
        self.assertLess(biggest, 120_000)
        self.assertLess(max(len(t) for t in self.texts()), 4096)


class Launching(FiveDay):
    async def test_the_announcement_says_what_is_being_played(self):
        await self.begin(fmt="day50")
        text = self.texts()[0]
        for part in ("CLASSIC TEST", "Five days · 50 overs a day", "Dusty pitch", "Eden Gardens",
                     "D1 ", "D5 ", "Lead by 150", "<b>draw</b>"):
            self.assertIn(part, text)
        self.assertIn("pink ball" if self.state["night"] else "red ball", text)

    async def test_day_one_has_the_weather_of_the_pitch_report(self):
        report = {"day_night": "Night", "weather": "Overcast", "humidity": "High",
                  "temperature": 19, "wind_strength": "Light", "wind_direction": "Crosswind"}
        teams = [self.M.build_team(i, i, tg, n, shared.make_xi(b), code=n)
                 for i, tg, n, b in ((1, TG[0], "AAA", 100), (2, TG[1], "BBB", 200))]
        state = self.T.build_state(1, "day30", teams, CHAT, stadium="Eden Gardens", rng_seed=1,
                                   **self.T.opening_day(report))
        self.assertTrue(state["night"])
        self.assertEqual((state["sky"][0]["temperature_c"], state["weather"]["cloud_cover"]),
                         (19.0, state["sky"][0]["cloud_cover"]))
        self.assertGreater(state["sky"][0]["cloud_cover"], 60)
        self.assertNotEqual(state["sky"][0], state["sky"][1])
        self.assertEqual(self.T.opening_day(None), {})


class SettingTheField(FiveDay):
    async def test_two_bowlers_are_suggested_and_can_be_changed(self):
        await self.begin()
        desk = self.state["desk"]
        self.assertEqual(desk["bowlers"], self.C.suggest_bowlers(self.state))
        ticks = {b: b.rpartition("x")[2] for b in self.buttons() if "_tick_" in b}
        view = self.state["view"]
        rid = {i: str(view["bowl_xi"][int(i)]["roster_id"]) for i in ticks.values()}
        other = next(b for b, i in ticks.items() if rid[i] not in desk["bowlers"])
        first, second = desk["bowlers"]
        await self.tap(other)                              # a third tick replaces the oldest
        self.assertEqual(self.state["desk"]["bowlers"], [second, rid[ticks[other]]])
        await self.tap(self.button("tick", ticks[other]))  # and a ticked one comes off
        self.assertEqual(self.state["desk"]["bowlers"], [second])
        text, alert = await self.tap(self.button("plan", "attack"))
        self.assertTrue(alert and "two bowlers" in text)
        self.assertEqual(self.state["next_action"], FIELD)
        markup = self.ctx.sent[-1].markup.inline_keyboard
        self.assertEqual(sum(b.text.startswith("✅") for row in markup for b in row), 1)

    async def test_bouncers_need_a_quick(self):
        await self.begin()
        view = self.state["view"]
        spin = [str(p["roster_id"]) for p in self.T.bowling_options(view) if self.T.is_spin(p)][:2]
        self.state["desk"]["bowlers"] = spin
        text, alert = await self.tap(self.button("plan", "bouncers"))
        self.assertTrue(alert and "quick" in text)
        self.assertIsNone(view["field"])

    async def test_the_plan_is_a_secret_until_the_spell_is_bowled(self):
        await self.begin()
        text, alert = await self.tap(self.button("plan", "contain"))
        self.assertFalse(alert)
        self.assertIn("secret", text)
        prompt = self.texts()[-1]
        self.assertIn("how will you bat", prompt)
        self.assertNotIn("Contain", prompt)
        await self.tap(self.button("tempo", "positive"))
        card = next(t for t in reversed(self.texts()) if self.SPELL.search(t))
        self.assertIn("BET 🧤 <b>Contain</b>  v  🟦 ALP 🎯 <b>Positive</b>", card)

    async def test_wrong_captains_and_strangers_are_refused(self):
        await self.begin()
        before = json.dumps(self.state, default=str)
        for tg, words in ((TG[0], "Wait for your turn"), (4242, "two captains")):
            for button in (self.button("tick"), self.button("plan", "attack")):
                text, alert = await self.tap(button, tg)
                self.assertTrue(alert and words in text)
        self.assertEqual(json.dumps(self.state, default=str), before)

    async def test_old_buttons_do_nothing(self):
        await self.begin()
        old = {k: self.button(k) for k in ("tick", "plan")}
        await self.tap(self.button("plan", "balanced"))
        text, alert = await self.tap(old["plan"])          # the batting captain is up now
        old["tempo"] = self.button("tempo")
        await self.tap(self.button("tempo", "steady"))
        spells = self.state["view"]["current_over"]
        for data in old.values():
            text, alert = await self.tap(data)
            self.assertTrue(alert and "moment has passed" in text, data)
        self.assertEqual(self.state["view"]["current_over"], spells)
        for data in (f"mtx_plan_{self.mid}_", f"mtx_tick_{self.mid}_1x1x99",
                     f"mtx_tempo_{self.mid}_1x1xslog", f"mtx_bowler_{self.mid}_100"):
            _, alert = await self.tap(data)
            self.assertTrue(alert, data)

    async def test_the_new_ball_can_be_taken_or_left(self):
        from services import fiveday_rules as D
        due = D.new_ball_due(30)
        for take in (True, False):
            await self.begin(seed=2)
            for tempo in range(200):
                if self.state["next_action"] == FIELD and self.T.new_ball_due(self.state["view"]):
                    break
                if self.state["next_action"] == self.M.A_BREAK:
                    await self.tap(self.button("next"))
                else:
                    await self.spell("contain", "dig")
            view = self.state["view"]
            self.assertGreaterEqual(self.T.ball_overs(view), due)
            self.assertIn("New ball", self.texts()[-1])           # offered as taken
            self.assertIn("✅ Take the new ball", self.labels())
            if not take:
                await self.tap(self.button("ball"))
                self.assertIn("new ball due", self.texts()[-1])
                self.assertIn("⬜ Take the new ball", self.labels())
            number, over = view["ball"]["number"], view["current_over"]
            await self.spell("contain", "dig")
            if self.state["view"] is view:
                self.assertEqual(view["ball"]["number"], number + take)
                if not take:
                    self.assertFalse(self.state["desk"]["new_ball"])   # asked once
                self.assertGreater(view["current_over"], over)


class AtTheCrease(FiveDay):
    async def until_tempo(self, wanted, seeds=range(12)):
        """Play to a batting prompt where ``wanted(state)`` holds."""
        for seed in seeds:
            await self.begin(seed=seed)
            await self.captains(lambda s: s["next_action"] == TEMPO and wanted(s))
            if self.state is not None:
                return self.state
        self.fail("no match got there")

    async def test_a_nightwatchman_only_when_it_makes_sense(self):
        state = await self.until_tempo(self.five._can_watch)
        self.assertTrue(self.T.last_spell_of_day(state))
        self.assertIsNotNone(self.button("night"))
        text, _ = await self.tap(self.button("night"))
        self.assertIn("will go in", text)
        self.assertTrue(self.state["desk"]["night"])
        seen = {}
        real = self.T.play_spell
        with patch.object(self.T, "play_spell",
                          lambda *a, **k: seen.update(k) or real(*a, **k)):
            await self.tap(self.button("tempo", "dig"))
        self.assertTrue(seen["night_watch"])
        await self.until_tempo(lambda s: not self.T.last_spell_of_day(s))
        self.assertIsNone(self.button("night"))

    async def test_declaring_takes_two_taps(self):
        await self.until_tempo(lambda s: s["view"]["current_over"] > 1)
        button = self.button("declare")
        text, alert = await self.tap(button)
        self.assertTrue(alert and "again to confirm" in text)
        self.assertEqual(self.state["innings_no"], 1)
        await self.tap(button)
        self.assertEqual(self.state["innings_no"], 2)
        self.assertTrue(self.state["archive"][0]["declared"])
        self.assertTrue(any("declare at" in t for t in self.texts()))
        self.assertIn("End of innings 1 of 4", self.texts()[-1])

    async def test_declare_command_works_while_the_field_is_being_set(self):
        await self.begin()
        await self.spell()
        wrong = self.update(TG[1])
        await self.play.declare_handler(wrong, self.ctx)
        self.assertIn("Only the captain who is batting",
                      wrong.effective_message.reply_text.await_args.args[0])
        await self.play.declare_handler(self.update(TG[0]), self.ctx)
        self.assertEqual(self.state["innings_no"], 2)

    async def test_the_follow_on_is_a_choice(self):
        for seed in range(40):
            await self.begin(seed=seed, ratings=(90, 74))
            await self.captains(lambda s: s["next_action"] == self.M.A_FOLLOW_ON)
            if self.state:
                break
        lead = self.M.actor_idx(self.state)
        self.assertIn("Follow-on available", self.texts()[-1])
        await self.tap(next(b for b in self.buttons() if "_follow_" in b and b.endswith("_1")))
        self.assertEqual(self.state["order"][2], 1 - lead)
        self.assertIn("Follow-on enforced", self.texts()[-1])
        await self.tap(self.button("next"))
        self.assertEqual(self.state["next_action"], FIELD)


class SettlingForADraw(FiveDay):
    async def to_the_end(self):
        """The last session of the match, with an innings in progress."""
        await self.begin_late(5)
        await self.captains(self.T.can_shake)
        self.assertIsNotNone(self.state)

    async def offer(self):
        button = self.button("shake")
        self.assertIsNotNone(button)
        by = self.M.actor_idx(self.state)
        await self.tap(button)
        self.assertEqual(self.state["offer"]["by"], by)
        return TG[by], TG[1 - by]

    async def test_no_offer_before_the_last_session(self):
        await self.begin()
        self.assertIsNone(self.button("shake"))
        text, alert = await self.tap(f"mtx_shake_{self.mid}_1x1")
        self.assertTrue(alert)

    async def test_hands_are_shaken_by_both(self):
        await self.to_the_end()
        mine, theirs = await self.offer()
        accept = self.button("accept")
        text, alert = await self.tap(accept, mine)
        self.assertTrue(alert and "other captain" in text)
        text, alert = await self.tap(accept, theirs)
        self.assertTrue(alert and "again to confirm" in text)
        self.assertIsNotNone(self.state)
        await self.tap(accept, theirs)
        self.assertIsNone(self.state)
        self.assertEqual((self.settled()[0].kind, self.row().margin_type), ("drawn", "drawn"))

    async def test_playing_on_ends_the_offer(self):
        await self.to_the_end()
        mine, theirs = await self.offer()
        accept, refuse = self.button("accept"), self.button("refuse")
        await self.tap(refuse, theirs)
        for button in (accept, refuse):
            text, alert = await self.tap(button, theirs)
            self.assertTrue(alert and "lapsed" in text)
        text, alert = await self.tap(f"mtx_shake_{self.mid}_{accept.rpartition('_')[2]}", mine)
        self.assertTrue(alert)                             # one offer a spell

    async def test_an_offer_lapses_with_the_next_spell(self):
        await self.to_the_end()
        await self.offer()
        accept = self.button("accept")
        at = accept.rpartition("_")[2]
        self.ctx.sent.pop()                                # look past the offer
        if self.state["next_action"] == FIELD:
            await self.tap(f"mtx_plan_{self.mid}_{at}xcontain")
        await self.tap(f"mtx_tempo_{self.mid}_{at}xdig")
        if self.state is not None:
            self.assertNotIn("offer", self.state)
            for tg in TG:
                text, alert = await self.tap(accept, tg)
                self.assertTrue(alert and "lapsed" in text)


class Cards(FiveDay):
    async def play_and_watch(self, **kw):
        """A whole match in a chat that edits in place. Returns what was deleted."""
        deleted = []

        async def rewrite(text, chat_id=None, message_id=None, **kw):
            message = next(m for m in self.ctx.sent if m.message_id == message_id)
            message.text, message.markup = text, kw.get("reply_markup")
            return message
        self.ctx.bot.delete_message = AsyncMock(side_effect=lambda c, m: deleted.append(m))
        self.ctx.bot.edit_message_text = AsyncMock(side_effect=rewrite)
        await self.begin(**kw)
        await self.captains()
        return deleted

    async def test_breaks_stay_in_the_chat_and_spells_do_not(self):
        deleted = set(await self.play_and_watch(seed=5, fmt="day40"))
        kept = [m.text for m in self.ctx.sent if m.message_id not in deleted]
        both = "\n".join(kept)
        for title in ("LUNCH · DAY 1", "TEA · DAY 1", "STUMPS · DAY 1"):
            self.assertEqual(both.count(title), 1, title)
        # One message is a prompt, then the spell it led to. The next spell clears it
        # away, and only the last one of each innings is kept.
        self.assertGreater(len(deleted), 10)
        self.assertNotIn("set your field", both)
        self.assertNotIn("how will you bat", both)
        self.assertIn(len(self.SPELL.findall(both)), range(1, 5))

    async def test_stumps_adds_up(self):
        reports = []
        real = self.T.play_spell
        await self.begin(seed=6, fmt="day40")
        with patch.object(self.T, "play_spell",
                          lambda *a, **k: reports.append(real(*a, **k)) or reports[-1]):
            await self.captains(lambda s: len(s["days"]) >= 1)
        day = self.state["days"][0]
        card = html.unescape(next(t for t in self.texts() if "STUMPS · DAY 1" in t))
        self.assertIn(day["situation"], card)
        self.assertRegex(card, r"STUMPS · DAY 1</b> · (An even day|\w+'s day, \d sessions? to \d)")
        self.assertRegex(card, r"🏏 P\d+ \d+\* · P\d+ \d+\*|End of innings|need|trail|lead")
        for name in ("Morning", "Afternoon", "Evening") if not self.state["night"] else (
                "Afternoon", "Evening", "Night"):
            self.assertIn(f"• {name}:", card)
        self.assertIn("Day 2:", card)
        self.assertIn("Best of the day", card)
        self.assertEqual(sum(sum(s["runs"]) for s in self.state["sessions"][:3]),
                         sum(r["runs"] for r in reports))

    async def test_stumps_is_a_picture_with_the_story_under_it(self):
        self.render_stumps.return_value = b"png"
        await self.begin(seed=6, fmt="day40")
        await self.captains()
        photos = [c.kwargs for c in self.ctx.bot.send_photo.await_args_list]
        self.assertEqual(self.render_stumps.call_count, len(photos))
        self.assertGreaterEqual(len(photos), 2)
        for number, photo in enumerate(photos, 1):
            caption = photo["caption"]
            self.assertIn(f"STUMPS · DAY {number}", caption)
            self.assertIn(f"Day {number + 1}:", caption)
            self.assertLess(len(caption), 1024)
            # The same Stumps is not told a second time in words.
            self.assertEqual(sum(f"STUMPS · DAY {number}<" in t for t in self.texts()), 1)

    async def test_stumps_falls_back_to_words(self):
        self.render_stumps.side_effect = RuntimeError("no fonts")
        await self.begin(seed=6, fmt="day40")
        await self.captains(lambda s: len(s["days"]) >= 1)
        self.assertFalse(self.ctx.bot.send_photo.await_count)
        card = next(t for t in self.texts() if "STUMPS · DAY 1" in t)
        self.assertIn("Best of the day", card)

    async def test_a_board_that_cannot_be_made_never_holds_up_the_match(self):
        await self.begin(seed=6, fmt="day40")
        with patch.object(self.five.mtest_scorecard, "stumps_payload", side_effect=KeyError("x")):
            await self.captains(lambda s: len(s["days"]) >= 1)
        self.assertTrue(any("STUMPS · DAY 1" in t for t in self.texts()))
        self.assertTrue(self.buttons())

    async def test_a_washed_out_day_is_told_once(self):
        await self.begin(seed=1)
        await self.spell()
        state, said = self.state, len(self.ctx.sent)
        state["stops"] = [{"kind": "rain", "at": state["clock"]["pos"], "lose": 30}]
        await self.spell("contain", "dig")
        both = "\n".join(self.texts()[said:])
        self.assertEqual(both.count("STUMPS · DAY 1"), 1)
        self.assertNotIn("LUNCH", both)
        self.assertIn(f"• {'Night' if state['night'] else 'Evening'}: no play", both)
        self.assertRegex(both, r"Rain stops play, \d+ overs lost")
        self.assertEqual(self.state["clock"]["day"], 2)

    async def test_spell_card_lists_the_biggest_events_in_order(self):
        events = [{"k": k, "at": str(i), "text": k} for i, k in enumerate(
            ["ball", "wicket", "night", "fifty", "wicket", "review", "hundred", "stand"])]
        self.assertEqual([e["at"] for e in self.five.story.biggest(events, 4)],
                         ["1", "3", "4", "6"])

    async def test_traits_that_fired_are_shown(self):
        await self.begin()
        for player in self.state["view"]["bowl_xi"]:
            player["traits"] = [{"effect_key": "bowl_wicket_hunter", "level": 3, "emoji": "🎯",
                                 "display_name": "Wicket Hunter"}]
        await self.spell()
        self.assertTrue(any("✨ 🎯 Wicket Hunter Lv.3" in t for t in self.texts()))


class RichCards(FiveDay):
    """The same match in a chat that takes rich messages."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from services import rich_message
        self.rich = rich_message
        rich_message.reset_support_latch()
        self.addCleanup(rich_message.reset_support_latch)
        p = patch.object(rich_message.config, "RICH_TEXT_ENABLED", True)
        p.start()
        self.addCleanup(p.stop)
        self.posts, self.refuse = [], None

        async def post(endpoint, payload):
            content = payload["rich_message"]
            self.posts.append((endpoint, payload))
            if self.refuse:
                raise self.refuse
            edited = payload.get("message_id")
            self.ctx.sent.append(SimpleNamespace(
                chat_id=payload["chat_id"], text=self.five.X.plain(content["blocks"]),
                markup=payload.get("reply_markup"), message_id=edited or 10**6 + len(self.posts)))
            return {"message_id": self.ctx.sent[-1].message_id, "date": 0,
                    "chat": {"id": payload["chat_id"], "type": "supergroup"}}
        self.ctx.bot._post = AsyncMock(side_effect=post)

    def html_sent(self):
        """What went out as ordinary text instead."""
        bot = self.ctx.bot
        return [c.kwargs.get("text") or next(a for a in c.args if isinstance(a, str))
                for f in (bot.send_message, bot.edit_message_text) for c in f.await_args_list]

    async def test_every_card_of_a_match_goes_out_rich(self):
        await self.begin(seed=6, fmt="day40")
        await self.captains()
        self.assertIsNone(self.state)
        cards = [json.dumps(p["rich_message"]["blocks"], ensure_ascii=False) for _, p in self.posts]
        for words in ("tick two bowlers", "how will you bat?", "Plan guide", "Tempo guide",
                      "LUNCH · DAY 1", "TEA · DAY 1", "End of innings 1 of 4", "  v  "):
            self.assertTrue(any(words in card for card in cards), words)
        for text in self.html_sent():
            self.assertNotRegex(text, "set your field|how will you bat|LUNCH|TEA ·|End of innings")
            self.assertIsNone(self.SPELL.search(text))
        # One message is asked, answered and ends up as the spell.
        prompt = next(i for i, card in enumerate(cards) if "tick two bowlers" in card)
        ends = [(e, p.get("message_id")) for e, p in self.posts[prompt + 1:prompt + 3]]
        self.assertEqual([e for e, _ in ends], ["editMessageText"] * 2)
        self.assertEqual(len({m for _, m in ends}), 1)
        self.assertNotIn("reply_markup", self.posts[prompt + 2][1])

    async def test_a_refused_card_goes_out_in_words(self):
        from telegram.error import BadRequest
        await self.begin()
        self.refuse = BadRequest("can't parse rich message blocks")
        await self.tap(self.button("plan", "contain"))
        self.assertEqual(self.state["next_action"], TEMPO)
        text = self.html_sent()[-1]
        self.assertIn("how will you bat", text)
        self.assertIn("🟦 ALP 🏏", html.unescape(text))
        self.assertTrue(self.button("tempo", "steady"))
        await self.tap(self.button("tempo", "steady"))
        self.assertTrue(any(self.SPELL.search(t) for t in self.html_sent()))
        self.assertEqual(self.state["next_action"], FIELD)

    async def test_a_card_that_cannot_be_drawn_still_asks_the_question(self):
        broken = {name: patch.object(self.five.X, name, side_effect=KeyError(name))
                  for name in ("standing", "over_by_over")}
        await self.begin()
        for p in broken.values():
            p.start()
            self.addCleanup(p.stop)
        await self.tap(self.button("plan", "attack"))
        self.assertRegex(self.texts()[-1], r"@ana</a>, choose how to bat\.$")
        await self.tap(self.button("tempo", "steady"))
        self.assertRegex(self.texts()[-1], r"@bo</a>, set the field\.$")
        self.assertRegex(self.texts()[-2], r"^<b>ALP \d+/\d+</b>$")
        self.assertGreater(self.state["view"]["current_over"], 1)


class Recovery(FiveDay):
    async def test_rcl_restores_every_decision_after_a_restart(self):
        seen = set()
        for seed in range(12):
            await self.begin(seed=seed, ratings=(88, 76))
            while self.state is not None and len(seen) < 4:
                action = self.state["next_action"]
                if action not in seen:
                    seen.add(action)
                    self.ctx.bot_data.clear()
                    self.ctx.sent.clear()
                    await self.play.resume(self.update(TG[1]), self.ctx, self.mid)
                    self.assertEqual(self.state["next_action"], action)
                    self.assertTrue(self.buttons())
                size = len(self.ctx.sent)
                await self.captains(lambda s: len(self.ctx.sent) > size)
            if len(seen) == 4:
                break
        self.assertEqual(seen, {FIELD, TEMPO, self.M.A_BREAK, self.M.A_FOLLOW_ON})

    async def test_a_broken_spell_goes_back_to_the_save(self):
        await self.begin()
        await self.tap(self.button("plan", "attack"))
        tempo = self.button("tempo", "steady")

        def half(state, *_a, **_k):
            state["view"]["total_runs"] = 999
            raise RuntimeError("boom")
        with patch.object(self.T, "play_spell", half):
            await self.tap(tempo)
        self.assertTrue(any("could not be bowled" in t for t in self.texts()))
        await self.play.resume(self.update(), self.ctx, self.mid)
        self.assertEqual(self.state["view"]["total_runs"], 0)
        await self.tap(self.button("tempo", "steady"))
        self.assertGreater(self.state["view"]["current_over"], 1)

    async def test_a_card_that_fails_never_loses_the_spell(self):
        await self.begin(seed=6)
        with patch.object(self.five, "spell_card", side_effect=RuntimeError("bad card")):
            try:
                await self.spell()
            except RuntimeError:
                pass
        self.ctx.bot_data.clear()                   # what a restart would find
        await self.play.resume(self.update(), self.ctx, self.mid)
        self.assertGreater(self.state["view"]["current_over"], 1)
        self.assertTrue(self.buttons())

    async def test_a_lost_message_never_replays_the_spell(self):
        await self.begin()
        await self.tap(self.button("plan", "attack"))
        tempo = self.button("tempo", "steady")
        sending = self.ctx.bot.send_message.side_effect
        self.ctx.bot.edit_message_text.side_effect = RuntimeError("down")
        self.ctx.bot.send_message.side_effect = RuntimeError("down")
        await self.tap(tempo)
        score = (self.state["view"]["total_runs"], self.state["view"]["current_over"])
        self.ctx.bot.send_message.side_effect = sending
        self.ctx.bot_data.clear()
        await self.play.resume(self.update(), self.ctx, self.mid)
        self.assertEqual((self.state["view"]["total_runs"], self.state["view"]["current_over"]),
                         score)
        self.assertIn("set your field", self.texts()[-1])

    async def test_an_absent_captain_is_reminded_then_loses(self):
        await self.begin()
        await self.spell()
        for idle in (200, 600):
            self.state["turn_at"] -= idle
            job = self.ctx.job_queue.jobs.pop()
            await job.callback(SimpleNamespace(bot=self.ctx.bot, bot_data=self.ctx.bot_data,
                                               job_queue=self.ctx.job_queue, job=job))
        self.assertEqual((self.row().status, self.row().margin_type), ("completed", "forfeit"))

    async def test_the_next_spell_clears_the_reminder_and_keeps_the_buttons(self):
        await self.begin()
        await self.spell()
        self.state["turn_at"] -= 200
        job = self.ctx.job_queue.jobs.pop()
        await job.callback(SimpleNamespace(bot=self.ctx.bot, bot_data=self.ctx.bot_data,
                                           job_queue=self.ctx.job_queue, job=job))
        reminder = self.ctx.sent[-1]
        self.assertIn("your turn", reminder.text)
        await self.play.resume(self.update(), self.ctx, self.mid)     # they typed /rcl
        shown = self.ctx.sent[-1]
        self.assertGreater(shown.message_id, reminder.message_id, "under the reminder, not above it")
        self.assertIn("set your field", shown.text)
        await self.spell()
        deleted = [c.args[1] for c in self.ctx.bot.delete_message.await_args_list]
        self.assertEqual(deleted.count(reminder.message_id), 1)

    async def test_ticking_a_bowler_does_not_reset_the_clock(self):
        await self.begin()
        self.state["turn_at"] -= 100
        started = self.state["turn_at"]
        await self.tap(self.button("tick"))
        self.assertEqual(self.state["turn_at"], started)


class Commands(FiveDay):
    async def test_matchinfo_and_endmatch(self):
        await self.begin()
        text = await self.play.live_info_for(self.ctx, TG[0])
        for part in ("Classic Test", "Day 1", "to Drinks", "to set the field"):
            self.assertIn(part, text)
        update = self.update(TG[0])
        await self.play.end_handler(update, self.ctx, self.mid)
        markup = update.effective_message.reply_text.await_args.kwargs["reply_markup"]
        await self.tap(markup.inline_keyboard[0][0].callback_data, TG[0])
        self.assertEqual(self.settled()[0].winner_id, self.users[1])

    def test_parse_day(self):
        from handlers.mtest import CLASSIC_USAGE, parse_day
        self.assertEqual(parse_day([]), ("day40", []))
        self.assertEqual(parse_day(["@bo"]), ("day40", ["@bo"]))
        for n in (30, 40, 50, 60):
            self.assertEqual(parse_day([str(n), "@bo"]), (f"day{n}", ["@bo"]))
            self.assertIn(f"/test {n} @user", CLASSIC_USAGE)
        self.assertEqual(parse_day(["45", "@bo"]), (None, ["@bo"]))
        self.assertEqual(parse_day(["90"]), (None, []))
        self.assertEqual(parse_day(["123456789"]), ("day40", ["123456789"]))


class Lobbies(shared.Launch):
    """Both lobbies hand over a playable Classic Test."""

    # Only the helpers are wanted; the Mini Test's own tests run in their file.
    test_mtest_lobby = test_mtest_without_an_opponent_explains_itself = test_cmtest_lobby = None

    def ana(self):
        update = self.update()
        update.effective_chat.type = "supergroup"
        update.effective_user = SimpleNamespace(id=TG[0], username="ana", first_name="Ana",
                                                last_name=None, is_bot=False, full_name="Ana")
        return update

    async def test_own_rosters(self):
        from database import get_session
        from handlers import letsplay, mtest
        from models import UserRoster
        self.close_open_matches()
        session = get_session()
        for user, base in zip(self.users_by_tg(session), (3000, 4000)):
            for i, player in enumerate(self.add_players(session, base)):
                session.add(UserRoster(user_id=user.id, player_id=player.id, order_position=i + 1))
        session.commit()
        session.close()
        update = self.ana()
        self.ctx.args = ["60", "@bo"]
        await mtest.test_handler(update, self.ctx)
        text = update.effective_message.reply_text.await_args.args[0]
        self.assertIn("CLASSIC TEST — Match Invitation", text)
        self.assertIn("5 days, 60 overs a day", text)
        draft = next(v for v in self.ctx.bot_data.values()
                     if isinstance(v, dict) and v.get("mtest"))
        self.assertEqual((draft["mtest"], draft["overs"]), ("day60", 20))
        await letsplay._prompt_pitch(self.ctx, draft)
        self.assertIn("runs for days, hard to force a win", self.ctx.sent[-1].text)
        draft.update(pitch_type="Green", status="showxi", toss_winner_side="guest",
                     toss_decision="bowl")
        await letsplay._launch_match(self.ctx, draft, "bowl", "guest")
        row = self.newest()
        self.assertEqual((row.match_type, row.overs, row.pitch_type), ("mtest", 20, "Green"))
        self.assertEqual((self.state["fmt"], self.state["pitch_type"]), ("day60", "Green"))
        self.assertEqual(self.state["teams"][0]["user_tg"], TG[0])
        self.assertIn("set your field", self.ctx.sent[-1].text)

    async def test_wrong_day_length_and_no_opponent(self):
        from handlers import mtest
        self.close_open_matches()
        update = self.ana()
        for handler, args, words in ((mtest.test_handler, ["45", "@bo"], "30, 40, 50 or 60"),
                                     (mtest.ctest_handler, ["20", "@bo"], "30, 40, 50 or 60"),
                                     (mtest.test_handler, [], "CMU Classic Test"),
                                     (mtest.ctest_handler, [], "CMU Classic Test")):
            self.ctx.args = args
            await handler(update, self.ctx)
            self.assertIn(words, update.effective_message.reply_text.await_args.args[0])

    def test_the_pitch_menu_speaks_of_a_test_only_in_a_test(self):
        from handlers import challenge
        from services import letsplay_rich
        from services.match_constants import PITCH_TYPES
        from services.fiveday_rules import TOSS
        from services.mtest_rules import pitch_hints
        self.assertEqual(set(TOSS), set(PITCH_TYPES))
        draft = {"host": {"name": "Ana"}, "host_team": "Alpha", "target_team": "Beta"}
        for fmt, words in ((None, None), ("mini", "runs everywhere"), ("day40", "runs for days")):
            draft["mtest"] = fmt
            if fmt:
                self.assertEqual(set(pitch_hints(fmt)), set(PITCH_TYPES))
            for text in (challenge._pitch_prompt(draft), str(challenge._pitch_prompt_blocks(draft))):
                self.assertEqual("T20 track" in text, not fmt)
                self.assertTrue(not fmt or words in text)
            own = str(letsplay_rich.pitch_prompt_blocks(draft))
            self.assertEqual("hard to force a win" in own, bool(fmt))
            self.assertTrue(not fmt or words in own)

    def test_the_recap_says_how_long_a_test_is(self):
        from handlers import challenge
        self.assertEqual(challenge._draft_length_label({"mtest": "day40", "overs": 20}),
                         "Classic Test · 5 days, 40 overs a day")
        self.assertEqual(challenge._draft_length_label({"overs": 20}), "20-over match")
        ready = challenge._challenge_match_ready_text({"mtest": "day40", "overs": 20})
        self.assertIn("Game Mode:</b> Classic Test · 5 days, 40 overs a day", ready)

    def test_the_league_lobby_reports_on_a_test_pitch(self):
        from handlers import challenge
        draft = {"host_team": "Alpha", "target_team": "Beta", "mtest": "day40"}
        self.assertIn("starts", challenge._apply_pitch(draft, "Dusty"))
        self.assertIn("nobody wants to bat last", draft["conditions"]["best_toss_reason"])
        draft = {"host_team": "Alpha", "target_team": "Beta", "mtest": "mini"}
        self.assertIn("Dew", challenge._apply_pitch(draft, "Dusty"))

    async def test_league_teams(self):
        from database import get_session
        from handlers import challenge, cipl_play, mtest
        from models import ChallengeLeague, ChallengeMode, ChallengePlayer, ChallengeTeam
        self.close_open_matches()
        session = get_session()
        mode = ChallengeMode(name="Leagues five-day")
        session.add(mode)
        session.flush()
        league = ChallengeLeague(mode_id=mode.id, name="Five Day League", short_code="FDL")
        session.add(league)
        session.flush()
        for name, base in (("Alpha", 100), ("Beta", 200)):
            team = ChallengeTeam(league_id=league.id, name=name, short_name=name[:3].upper())
            session.add(team)
            session.flush()
            session.add_all([ChallengePlayer(team_id=team.id, name=p["name"],
                                             details_json=json.dumps(p))
                             for p in shared.make_xi(base)])
        session.commit()
        users = self.users_by_tg(session)
        self.ctx.args = ["40", "@bo"]
        with patch.object(challenge, "_arm_selection_timer", AsyncMock()):
            await mtest.ctest_handler(self.ana(), self.ctx)
        draft = next(v for v in self.ctx.bot_data.values()
                     if isinstance(v, dict) and v.get("mtest"))
        self.assertEqual((draft["mtest"], draft["overs"], draft["host_picks_league"]),
                         ("day40", 20, True))
        self.assertIn("5 days, 40 overs a day", challenge._team_picker_prompt(draft, "host"))
        draft.update(host_team="Alpha", target_team="Beta")
        with patch("services.fiveday_rules.DAY_NIGHT_CHANCE", 1.0):
            card = challenge._apply_pitch(draft, "Dry")
        self.assertIn("Day-night Test, pink ball", card)
        # The report the captains read is the weather they play the first day in.
        from models import Match
        match = Match(user1_id=users[0].id, user2_id=users[1].id, status="active",
                      match_type="mtest", overs=20, chat_id=CHAT, stadium="Eden Gardens")
        session.add(match)
        session.commit()
        self.mid = match.id
        sides = [(u, shared.make_xi(b), n, n[:3].upper(), "🏏")
                 for u, b, n in zip(users, (100, 200), ("Alpha", "Beta"))]
        await cipl_play._begin_test(self.ctx, CHAT, match, draft, {"weather": "made up"}, "Dry",
                                    *sides)
        session.close()
        state = self.state
        self.assertEqual((state["fmt"], state["night"]), ("day40", True))
        self.assertEqual(state["sky"][0]["temperature_c"], draft["conditions"]["temperature"])
        self.assertTrue(re.search("Classic Test|CLASSIC TEST", self.ctx.sent[0].text))
