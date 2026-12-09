"""The /cipl approach card as a Bot API 10.1 rich message.

``_approach_card`` (HTML) and ``_approach_card_blocks`` are two live renderings
of the same board, so these tests read both and compare what a captain acts on
— the score, the chase, the batters — and check the block tree is one Telegram
will accept. The senders are tested on their two paths: blocks when rich text
is on, the HTML twin otherwise.
"""

import asyncio
import copy
import html
import json
import os
import random
import sys
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from services import cipl_match as cm  # noqa: E402
from services import rich_message  # noqa: E402
from services.rich_message_html import render  # noqa: E402
from tests.test_cipl_approach import _make_state  # noqa: E402
from tests.test_rich_text_surfaces import BlockTreeAssertions, flatten, tables  # noqa: E402

try:
    import handlers.cipl_play as cp  # needs python-telegram-bot
    _HAVE_CP = True
except Exception:  # pragma: no cover - environment without Telegram deps
    _HAVE_CP = False


def _play_over(s, approach="balanced"):
    s["current_bowler"] = cm.eligible_bowlers(s)[0]
    s["bowling_approach"] = "balanced"
    s["batting_approach"] = approach
    cm.simulate_over(s)


def _state(innings=1, overs_played=0, seed=11, *, overs=5, ball_format="T20"):
    random.seed(seed)
    s = _make_state(overs, ball_format)
    s.update(bat_team_code="MI", bowl_team_code="CSK",
             bat_team_emoji="🔵", bowl_team_emoji="🟡")
    if innings == 2:
        guard = 0
        while not cm.is_innings_over(s) and guard < 50:
            _play_over(s)
            guard += 1
        cm.end_first_innings(s)
    for _ in range(overs_played):
        _play_over(s, "aggressive")
    s["current_bowler"] = cm.eligible_bowlers(s)[0]
    return s


def _of_type(blocks, kind):
    return [b for b in blocks if b.get("type") == kind]


def _commentary(blocks):
    return [b for b in _of_type(blocks, "details")
            if "Commentary" in flatten(b["summary"])]


def _bowlers(blocks):
    return [b for b in _of_type(blocks, "details")
            if "Bowlers" in flatten(b["summary"])]


@unittest.skipUnless(_HAVE_CP, "handlers.cipl_play (python-telegram-bot) not importable")
class ApproachCardBlocksTests(unittest.TestCase, BlockTreeAssertions):

    def test_first_over_is_well_formed_without_commentary(self):
        s = _state()
        blocks = cp._approach_card_blocks(s)
        self.assertGreater(self.assertWellFormed(blocks), 0)
        self.assertEqual(_commentary(blocks), [])           # no prior over
        self.assertEqual(_of_type(blocks, "pullquote"), [])  # no chase yet
        self.assertIn("Yet to bat", flatten(blocks))

    def test_score_and_batters_agree_with_html(self):
        s = _state(overs_played=1)
        html_card = cp._approach_card(s)
        text = flatten(cp._approach_card_blocks(s))
        self.assertIn(cm.format_score(s), html_card)
        self.assertIn(cm.format_score(s), text)
        for key in ("striker_idx", "non_striker_idx"):
            player = s["batting_order"][s[key]]
            st = s["bat_stats"][str(player["roster_id"])]
            self.assertIn(f"{st['runs']}({st['balls']})", html_card)
            self.assertIn(f"{player['name']} {st['runs']} {st['balls']}", text)

    def test_batting_badges_are_shared_by_telegram_cards(self):
        s = _state()
        player = s["batting_order"][s["striker_idx"]]
        stats = s["bat_stats"][str(player["roster_id"])]
        for runs, balls, badge in ((49, 30, ""), (30, 16, "⚡ "), (50, 29, "🔥 "),
                                   (75, 52, "🚀 "), (100, 69, "💯 ")):
            with self.subTest(runs=runs):
                stats.update(runs=runs, balls=balls)
                name = f"{badge}{player['name']}"
                self.assertTrue(cp._bat_line(player, s["bat_stats"]).startswith(name))
                self.assertIn(f"🔹 {name}", cp._approach_card(s))
                self.assertIn(f"🔹 {name}", flatten(cp._approach_card_blocks(s)))

    def test_partnership_bonus_uses_four_units_in_t20_and_the_hundred(self):
        for fmt, threshold in (("T20", 24), ("The100", 20)):
            with self.subTest(fmt=fmt):
                s = _state()
                s.update(ball_format=fmt, partnership_runs=62, partnership_balls=threshold - 1)
                self.assertNotIn("scoring bonus", cp._approach_card(s))
                self.assertNotIn("scoring bonus", flatten(cp._approach_card_blocks(s)))
                s["partnership_balls"] = threshold
                self.assertIn("✨ +3% scoring bonus", cp._approach_card(s))
                self.assertIn("✨ +3% scoring bonus", flatten(cp._approach_card_blocks(s)))

    def test_over_recap_shows_the_active_partnership_bonus(self):
        s = _state()
        s.update(partnership_runs=62, partnership_balls=24)
        summary = {"over_no": 4, "over_timeline": ["1"] * 6, "over_runs": 6,
                   "over_wickets": 0, "momentum_shift": 0,
                   "bowler": s["current_bowler"], "bowler_figures": "0/6"}
        self.assertIn("🤝 Partnership: <b>62</b> (24) · ✨ +3% scoring bonus",
                      cp._render_over_summary(s, summary))

    def test_chase_is_a_pullquote_matching_html(self):
        s = _state(innings=2, overs_played=1)
        c = cm.chase(s)
        self.assertGreater(c["runs_required"], 0)
        html_card = cp._approach_card(s)
        self.assertIn(f"Need {c['runs_required']} off {c['balls_remaining']}",
                      html_card)
        blocks = cp._approach_card_blocks(s)
        quotes = _of_type(blocks, "pullquote")
        self.assertEqual(len(quotes), 1)
        # A pullquote takes text (and credit) only — no caption field.
        self.assertEqual(set(quotes[0]), {"type", "text"})
        self.assertIn(f"Need {c['runs_required']} off {c['balls_remaining']}",
                      flatten(quotes[0]))
        # Target and both rates sit on the paragraph right under it.
        after = blocks[blocks.index(quotes[0]) + 1]
        self.assertEqual(after["type"], "paragraph")
        self.assertIn(f"Target {c['target']}", flatten(after))
        self.assertIn(f"RRR {c['rrr']:.2f}", flatten(after))

    def test_commentary_sits_collapsed_with_every_ball(self):
        s = _state(overs_played=1)
        blocks = cp._approach_card_blocks(s)
        self.assertWellFormed(blocks)
        details = _commentary(blocks)
        self.assertEqual(len(details), 1)
        self.assertNotIn("is_open", details[0])      # buttons stay on screen
        inside = flatten(details[0])
        rows = cp._commentary_rows(s)
        self.assertTrue(rows)
        for over, line, _emoji in rows:
            self.assertIn(over, inside)
            self.assertIn(line, inside)

    def test_heading_names_innings_team_pitch_and_match_id(self):
        s = _state()
        s["pitch_type"], s["match_id"] = "Hard", 4321
        blocks = cp._approach_card_blocks(s)
        self.assertEqual(blocks[0]["type"], "heading")
        head = flatten(blocks[0])
        self.assertIn("Innings 1", head)
        self.assertIn(str(s["bat_team_name"]), head)
        sub = flatten(blocks[1])
        self.assertIn("Hard pitch", sub)
        self.assertIn("#4321", sub)
        card = cp._approach_card(s)
        first = card.split("\n", 1)[0]
        for bit in ("Innings 1", "Hard pitch", "#4321"):
            self.assertIn(bit, first)

    def test_every_bowler_sits_collapsed_with_the_current_one_first(self):
        s = _state(overs_played=2)
        blocks = cp._approach_card_blocks(s)
        self.assertWellFormed(blocks)
        bowlers = _bowlers(blocks)
        self.assertEqual(len(bowlers), 1)
        self.assertNotIn("is_open", bowlers[0])       # buttons stay on screen
        rows = cp._bowler_rows(s)
        self.assertTrue(rows[0]["current"])
        self.assertEqual(sum(r["current"] for r in rows), 1)
        inside = flatten(bowlers[0])
        for r in rows:
            self.assertIn(r["name"], inside)
        # Anyone who has bowled is on the list with their figures.
        bowled = [r for r in rows if r["balls"]]
        self.assertTrue(bowled)
        html_card = cp._approach_card(s)
        self.assertIn("BOWLERS", html_card)
        tail = html_card.split("BOWLERS", 1)[1]
        self.assertIn("<blockquote expandable>", tail)
        for r in rows:
            self.assertIn(r["name"], tail)

    def test_hundred_bowler_workload_reads_in_balls(self):
        s = _state(overs=20, ball_format="The100")
        s["bowl_stats"][str(s["current_bowler"]["roster_id"])] = {
            "balls": 5, "runs": 7, "wickets": 1}
        card, blocks = cp._approach_card_renderings(s, ())
        bowling = _of_type(blocks, "table")[-1]["cells"]
        self.assertEqual(flatten(bowling[0][1]), "B")
        self.assertEqual(flatten(bowling[1][1]), "5b")
        self.assertIn("1/7 (5b)", card)
        self.assertEqual(cp._bowler_rows(s)[0]["overs"], "5b")

    def test_probability_is_visible_and_uses_the_live_model_in_both_renderings(self):
        for enabled in (True, False):
            with self.subTest(model_enabled=enabled), patch.object(cm, "CHASE_MODEL_CONTROL", enabled):
                s = _state(innings=2, overs_played=1, overs=20)
                odds = cm.chase_chance_now(s)
                with patch.object(cm, "chase_chance_now", wraps=cm.chase_chance_now) as model:
                    fallback, blocks = cp._approach_card_renderings(s, [])
                model.assert_called_once_with(s)
                bat, bowl = odds["chasing_chance"], odds["defending_chance"]
                self.assertEqual(bat + bowl, 100)
                visible = flatten([b for b in blocks if b["type"] != "details"])
                self.assertIn("Win probability", visible)
                self.assertIn(f"CSK {bat}% · MI {bowl}%", visible)
                self.assertRegex(visible, r"[█▏▎▍▌▋▊▉░]{10}")
                self.assertIn(f"CSK <b>{bat}%</b> · MI <b>{bowl}%</b>", fallback)

    def test_no_probability_without_a_live_estimate(self):
        first = _state()
        chasing = _state(innings=2)
        settled = dict(chasing, total_wickets=chasing["wicket_limit"])
        with patch.object(cm, "chase_chance_now", return_value=None) as model:
            for s in (first, settled, chasing):
                fallback, blocks = cp._approach_card_renderings(s, [])
                self.assertNotIn("Win probability", flatten(blocks))
                self.assertNotIn("Win probability", fallback)
        model.assert_called_once_with(chasing)

    def test_header_shows_only_the_active_phase_in_both_renderers(self):
        formats = (("T20", 20, 6, 16), ("T20", 5, 2, 4),
                   ("The100", 20, 5, 16), ("ODI", 50, 10, 40), ("ODI", 30, 6, 24))
        for fmt, overs, powerplay_end, middle_end in formats:
            state = _state(overs=overs, ball_format=fmt)
            unit = "sets" if fmt == "The100" else "overs"
            phases = ((powerplay_end, "Powerplay"),
                      (powerplay_end + 1, f"Middle {unit}"),
                      (middle_end, f"Middle {unit}"),
                      (middle_end + 1, f"Death {unit}"))
            for current_over, label in phases:
                with self.subTest(format=fmt, overs=overs, over=current_over):
                    state["current_over"] = current_over
                    card, blocks = cp._approach_card_renderings(state, ())
                    self.assertEqual(flatten(blocks[0]), f"🏏 Innings 1 · {label} · {state['bat_team_name']}")
                    self.assertIn(f"<b>Innings 1 · {label}</b>", card.splitlines()[0])

    def test_completed_innings_has_no_phase_label(self):
        state = _state(innings=2)
        state["total_runs"] = state["target"]
        card, blocks = cp._approach_card_renderings(state, ())
        self.assertEqual(flatten(blocks[0]), f"🏏 Innings 2 · {state['bat_team_name']}")
        self.assertIn("<b>Innings 2</b>", card.splitlines()[0])

    def test_long_names_are_compact_only_in_rich_stat_tables(self):
        s = _state(overs_played=1)
        striker = s["batting_order"][s["striker_idx"]]
        striker["name"] = "Christopher Alexander Nicholas van der <Merwe>"
        s["current_bowler"]["name"] = "Mohammad Abdul-Rahman D'Arcy"
        s["current_bowler"]["impact_replacement"] = True
        s["last_over_commentary"] = [{"over": "1.0", "type": "ball",
                                      "text": f"{striker['name']} defends."}]
        original = copy.deepcopy(s)
        card, blocks = cp._approach_card_renderings(s, [["Choose your batting approach."]])
        rich_html = render(blocks)
        self.assertTrue(rich_html.startswith("<h3>🏏 Innings 1"))
        self.assertIn("<hr/>", rich_html)
        for table in tables(blocks):
            self.assertTrue(table["is_compact"])
            self.assertTrue(table["is_bordered"])
            for row in table["cells"]:
                self.assertEqual(row[0]["align"], "left")
                self.assertTrue(all(cell["align"] == "right" for cell in row[1:]))
        batting = _of_type(blocks, "table")[1]["cells"]
        self.assertEqual(flatten(batting[1][0]), "🔹 CAN van der <Merwe>")
        self.assertIn("CAN van der &lt;Merwe&gt;", rich_html)
        self.assertIn("MAR D&#x27;Arcy -IP", rich_html)
        self.assertIn(html.escape(striker["name"]), card)
        self.assertIn(html.escape(s["current_bowler"]["name"]), card)
        self.assertIn(striker["name"], flatten(_commentary(blocks)))
        self.assertEqual(s, original)

    def test_collisions_use_the_lineups_and_current_bowler_label_is_reused(self):
        s = _state()
        s["batting_order"][0]["name"] = "Louis Pretorius"
        s["batting_order"][2]["name"] = "Lhuan Pretorius"
        s["current_bowler"]["name"] = "Liza Pretorius"
        blocks = cp._approach_card_blocks(s)
        _, batting, current_bowler, bowling_attack = tables(blocks)
        self.assertEqual(flatten(batting["cells"][1][0]), "🔹 Louis Pretorius")
        self.assertEqual(flatten(current_bowler["cells"][1][0]), "🎯 Liza Pretorius")
        self.assertIn("Liza Pretorius", flatten(bowling_attack["cells"][1][0]))

    def test_identical_players_on_opposing_teams_keep_compact_labels(self):
        s = _state()
        batter = s["batting_order"][s["striker_idx"]]
        bowler = s["current_bowler"]
        batter["name"] = bowler["name"] = "Shane Warne"
        original = copy.deepcopy(s)
        names = cp._approach_table_player_names(s)
        self.assertEqual(names["bat", str(batter["roster_id"])], "S Warne")
        self.assertEqual(names["bowl", str(bowler["roster_id"])], "S Warne")
        text = flatten(cp._approach_card_blocks(s))
        self.assertIn("🔹 S Warne", text)
        self.assertIn("🎯 S Warne", text)
        self.assertNotIn("Shane Warne #", text)
        self.assertEqual(s, original)

    def test_prompt_lines_follow_a_divider(self):
        s = _state()
        s["user_names"] = {"5": "Khalid Hasan"}
        blocks = cp._approach_card_blocks(s, [
            [cp._rich_mention(s, 5), ", choose your ",
             rich_message.bold("Batting Approach"), ":"]])
        self.assertEqual(blocks[-2]["type"], "divider")
        last = blocks[-1]
        self.assertEqual(last["type"], "paragraph")
        self.assertIn("Khalid Hasan, choose your Batting Approach:", flatten(last))
        self.assertIn("tg://user?id=5", json.dumps(last))

    def test_bot_is_not_a_mention(self):
        self.assertEqual(flatten(cp._rich_mention({}, cp.BOT_TG_ID_)), "🤖 Bot")

    def test_chem_and_ovr_matchup_not_on_card(self):
        # The CHEM / OVR match-up table was removed from the approach card; it
        # must not render even when both sides have chemistry/trait data.
        s = _state(innings=2, overs_played=1)
        chem = ("🟧 61/100", "🟥 51/100")
        boost = ({"base": 85, "effective": 85.3, "bonus": 0.3},
                 {"base": 83, "effective": 83.0, "bonus": 0.0})
        with patch.object(cp, "_chem_badges", lambda st: chem), \
                patch.object(cp, "_trait_boost", lambda st: boost):
            blocks = cp._approach_card_blocks(s)
        self.assertWellFormed(blocks)
        text = flatten(blocks)
        self.assertNotIn("CHEM", text)
        self.assertNotIn("OVR", text)

    def test_no_matchup_table_outside_lets_play(self):
        text = flatten(cp._approach_card_blocks(_state()))
        self.assertNotIn("CHEM", text)
        self.assertNotIn("OVR", text)

    def test_broken_state_returns_none(self):
        self.assertIsNone(cp._approach_card_blocks({"bat_team_name": "X"}))


class _FakeBot:
    def __init__(self):
        self.posts = []
        self.send_message = AsyncMock(
            return_value=type("M", (), {"message_id": 77})())
        self.edit_message_text = AsyncMock()
        self.delete_message = AsyncMock()

    async def _post(self, endpoint, payload):
        self.posts.append((endpoint, payload))
        return {"message_id": 88, "date": 0,
                "chat": {"id": 42, "type": "group"}}


class _Ctx:
    def __init__(self):
        self.bot = _FakeBot()
        self.bot_data = {}
        self.job_queue = None


@unittest.skipUnless(_HAVE_CP, "handlers.cipl_play (python-telegram-bot) not importable")
class ActionMessageRichTests(unittest.TestCase):

    def setUp(self):
        rich_message.reset_support_latch()
        self.addCleanup(rich_message.reset_support_latch)
        self.blocks = [rich_message.paragraph("board")]

    def _state(self, action_msg_id=None):
        return {"chat_id": 42, "match_id": 7, "action_msg_id": action_msg_id,
                "over_msg_ids": [action_msg_id] if action_msg_id else []}

    def test_bowler_picker_uses_compact_names_and_preserves_selection_ids(self):
        from telegram import InlineKeyboardButton

        s = _state()
        first, second, third, fourth = cm.eligible_bowlers(s)[:4]
        first["name"] = "Quinton de Kock"
        second["name"] = "Lhuan dre Pretorius"
        third["name"] = "Jos Buttler"
        fourth["name"] = "James Buttler"
        original = copy.deepcopy(s)
        fallback, keyboard, blocks = cp.bowler_prompt(
            s, lambda label, rid: InlineKeyboardButton(label, callback_data=f"pick_{rid}"))
        buttons = {btn.callback_data: btn.text for row in keyboard for btn in row}
        for player, name in ((first, "Q de Kock"), (second, "LD Pretorius"),
                             (third, "Jos Buttler"), (fourth, "James Buttler")):
            self.assertTrue(buttons[f"pick_{player['roster_id']}"].startswith(f"{name} ("))
        self.assertIn("Q de Kock", flatten(tables(blocks)))
        self.assertIn("Quinton de Kock", fallback)
        self.assertEqual(s, original)

    def test_identical_bowler_names_keep_separate_selection_ids(self):
        from telegram import InlineKeyboardButton

        s = _state()
        first, second = cm.eligible_bowlers(s)[:2]
        first["name"] = second["name"] = "Mohammed Shami"
        original = copy.deepcopy(s)
        _, keyboard, blocks = cp.bowler_prompt(
            s, lambda label, rid: InlineKeyboardButton(label, callback_data=f"pick_{rid}"))
        buttons = {btn.callback_data: btn.text for row in keyboard for btn in row}
        self.assertNotEqual(first["roster_id"], second["roster_id"])
        for player in (first, second):
            self.assertTrue(buttons[f"pick_{player['roster_id']}"].startswith("M Shami ("))
        self.assertNotIn("Mohammed Shami #", flatten(tables(blocks)))
        self.assertEqual(s, original)

    def test_new_message_goes_out_rich(self):
        ctx, state = _Ctx(), self._state()
        with patch.object(config, "RICH_TEXT_ENABLED", True):
            asyncio.run(cp._new_action_message(ctx, state, "<b>html</b>", [],
                                               blocks=self.blocks))
        self.assertEqual(ctx.bot.posts[0][0], "sendRichMessage")
        ctx.bot.send_message.assert_not_called()
        self.assertEqual(state["action_msg_id"], 88)
        self.assertIn(88, state["over_msg_ids"])

    def test_new_message_is_html_when_rich_is_off(self):
        ctx, state = _Ctx(), self._state()
        with patch.object(config, "RICH_TEXT_ENABLED", False):
            asyncio.run(cp._new_action_message(ctx, state, "<b>html</b>", [],
                                               blocks=self.blocks))
        self.assertEqual(ctx.bot.posts, [])
        ctx.bot.send_message.assert_awaited_once()
        self.assertEqual(state["action_msg_id"], 77)

    def test_edit_in_place_goes_out_rich(self):
        ctx, state = _Ctx(), self._state(action_msg_id=500)
        with patch.object(config, "RICH_TEXT_ENABLED", True):
            asyncio.run(cp._edit_action_message(ctx, state, "<b>html</b>", [],
                                                blocks=self.blocks))
        endpoint, payload = ctx.bot.posts[0]
        self.assertEqual(endpoint, "editMessageText")
        self.assertEqual(payload["message_id"], 500)
        ctx.bot.edit_message_text.assert_not_called()
        self.assertEqual(state["action_msg_id"], 500)

    def test_edit_without_blocks_stays_html(self):
        ctx, state = _Ctx(), self._state(action_msg_id=500)
        with patch.object(config, "RICH_TEXT_ENABLED", True):
            asyncio.run(cp._edit_action_message(ctx, state, "<b>html</b>", []))
        self.assertEqual(ctx.bot.posts, [])
        ctx.bot.edit_message_text.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(_HAVE_CP, "handlers.cipl_play not importable")
class ContextCommentaryCardTests(unittest.TestCase, BlockTreeAssertions):
    def test_both_approach_renderings_and_completed_over_use_cached_lines(self):
        from engine.context_commentary import Line
        s = _state(overs_played=1)
        lines = (Line(1, 1, 1, 2, 0, "routine", "Two runs added.",
                      "J Bumrah to K Williamson — 2", 1, "runs"),)
        decorated = (Line(1, 1, 1, 2, 0, "routine", "Two runs added. The scoreboard keeps moving.",
                          "J Bumrah to K Williamson — 2", 1, "runs", ai_assisted=True),)
        original = copy.deepcopy(s)
        with patch.object(cp, "_verified_last_over", return_value=lines), \
             patch("services.tournament_commentary.decorate", return_value=decorated) as cache, \
             patch("services.tournament_commentary.schedule") as enqueue, \
             patch("services.tournament_commentary.choose") as provider:
            fallback, blocks = cp._approach_card_renderings(s, ())
            self.assertWellFormed(blocks)
            self.assertEqual(len(_commentary(blocks)), 1)
            self.assertNotIn("is_open", _commentary(blocks)[0])
            self.assertEqual(cache.call_count, 1)
            with patch.object(cp, "_render_over_summary", return_value="Over recap"):
                recap = cp.completed_over_card(s, {})
            for surface in (fallback, flatten(blocks), recap):
                self.assertIn("J Bumrah to K Williamson — 2", surface)
                self.assertIn("The scoreboard keeps moving.", surface)
                self.assertIn("AI-assisted", surface)
            self.assertIn("<blockquote expandable>", recap)
            enqueue.assert_not_called()
            provider.assert_not_called()
        self.assertEqual(s, original)

    def test_unreconciled_evidence_keeps_legacy_rows(self):
        s = _state(overs_played=1)
        s["last_over_commentary"] = [{"type": "ball", "over": "0.1", "text": "Original <line>"}]
        with patch.object(cp, "_verified_last_over", return_value=()):
            self.assertEqual(cp._commentary_rows(s), [("0.1", "Original <line>", "")])
            self.assertIn("Original &lt;line&gt;", cp._commentary_block(s))

    def test_html_truncates_only_whole_entries(self):
        rows = [("Bumrah to Williamson — 2", "<" * 100, "")] * 20
        out = cp._commentary_block({}, rows=rows, drama=[], max_chars=600)
        self.assertLessEqual(len(out), 600)
        self.assertTrue(out.endswith("</blockquote>"))
        self.assertEqual(out.count("<b>"), out.count("</b>"))
        self.assertIn("More in View Match", out)
