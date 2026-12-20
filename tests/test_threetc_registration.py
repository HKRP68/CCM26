"""Every 3TC button must reach a handler, and no two modes may share a prefix.

A callback whose pattern is missing from ``bot.py`` is invisible in testing —
the handlers all pass their own unit tests, and the button simply does nothing
in the chat. So this reads the patterns straight out of ``bot.py`` and checks
each callback string the 3TC modules actually build against them, without
importing the bot (which would need a token and a database).
"""

import ast
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _bot_source():
    with open(os.path.join(ROOT, "bot.py"), encoding="utf-8") as fh:
        return fh.read()


def _registered_patterns():
    """Every ``pattern=r"..."`` literal passed to a CallbackQueryHandler."""
    tree = ast.parse(_bot_source())
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if name != "CallbackQueryHandler":
            continue
        for kw in node.keywords:
            if kw.arg == "pattern" and isinstance(kw.value, ast.Constant):
                out.append(str(kw.value.value))
    return out


def _commands():
    """Every command name registered with a CommandHandler."""
    tree = ast.parse(_bot_source())
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if func != "CommandHandler" or not node.args:
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant):
            names.add(str(first.value))
        elif isinstance(first, (ast.List, ast.Tuple)):
            for item in first.elts:
                if isinstance(item, ast.Constant):
                    names.add(str(item.value))
    return names


class CommandRegistrationTests(unittest.TestCase):
    def test_the_three_3tc_commands_are_registered(self):
        names = _commands()
        for command in ("3tc", "threetc", "3tcclassic", "3tcresume", "3tcend"):
            self.assertIn(command, names, command)

    def test_3tc_is_left_out_of_the_published_slash_menu_on_purpose(self):
        """Both player menus are already one over Telegram's 100-per-scope
        ceiling, and bot._clamped drops the tail — so publishing /3tc silently
        unpublished /fantasystats and /cartel. It stays out until an entry is
        retired, and the tests/test_bot_menu_commands allowlist records that."""
        self.assertNotIn('("3tc", ', _bot_source())
        from tests.test_bot_menu_commands import UNPUBLISHED_ON_PURPOSE
        for name in ("3tc", "threetc", "3tcclassic", "3tcresume", "r3tc", "3tcend", "end3tc"):
            self.assertIn(name, UNPUBLISHED_ON_PURPOSE)

    def test_3tc_is_advertised_where_the_modes_are_listed(self):
        """Unpublished in the slash menu is not unadvertised: /matchhelp's
        first page is where a player looks for the list of modes."""
        import os
        with open(os.path.join(ROOT, "handlers", "matchhelp.py"),
                  encoding="utf-8") as fh:
            self.assertIn("/3tc", fh.read())
        with open(os.path.join(ROOT, "BOT_COMMANDS.md"), encoding="utf-8") as fh:
            self.assertIn("/3tc", fh.read())


class CallbackRoutingTests(unittest.TestCase):
    """Each button the modules emit must match exactly one pattern."""

    # The callback data 3TC actually builds, with a representative payload.
    SETUP = (
        "tc_cancel_123456",
        "tc_join_123456",
        "tc_source_123456_league",
        "tc_source_123456_roster",
        "tc_league_123456_9",
        "tc_league_123456_back",
        "tc_team_123456_9_2",
        "tc_xi_123456_p1",
        "tc_pick_123456_p2_4096",
        "tc_useprev_123456_p3",
        "tc_clear_123456_p1",
        "tc_edit_123456_p2",
        "tc_confirm_123456_p3",
        "tc_pitch_123456_Hard",
        "tc_start_123456",
    )
    PLAY = (
        "tcp_bowler_77_4096",
        "tcp_bowlapp_77_0",
        "tcp_batapp_77_3",
        "tcp_newbat_77_4096",
        "tcp_next_77_0",
        "tcp_noop",
    )

    @classmethod
    def setUpClass(cls):
        cls.patterns = _registered_patterns()
        cls.compiled = [(p, re.compile(p)) for p in cls.patterns]

    def _matches(self, data):
        return [p for p, rx in self.compiled if rx.search(data)]

    def test_every_setup_button_is_routed_exactly_once(self):
        for data in self.SETUP:
            hits = self._matches(data)
            self.assertEqual(len(hits), 1, f"{data} → {hits}")
            self.assertTrue(hits[0].startswith("^tc_"), f"{data} → {hits}")

    def test_every_play_button_is_routed_exactly_once(self):
        for data in self.PLAY:
            hits = self._matches(data)
            self.assertEqual(len(hits), 1, f"{data} → {hits}")
            self.assertTrue(hits[0].startswith("^tcp_"), f"{data} → {hits}")

    def test_setup_and_gameplay_prefixes_cannot_cross(self):
        """A ``tc_`` pattern must never swallow a ``tcp_`` button, or vice
        versa — the whole reason the play loop has its own prefix."""
        for data in self.PLAY:
            for pattern in self._matches(data):
                self.assertFalse(
                    pattern.startswith("^tc_"),
                    f"the setup pattern {pattern} matches the gameplay button {data}")
        for data in self.SETUP:
            for pattern in self._matches(data):
                self.assertFalse(
                    pattern.startswith("^tcp_"),
                    f"the gameplay pattern {pattern} matches the setup button {data}")

    def test_3tc_patterns_do_not_collide_with_another_mode(self):
        """No non-3TC pattern may claim a 3TC button."""
        for data in self.SETUP + self.PLAY:
            for pattern in self._matches(data):
                self.assertTrue(
                    pattern.startswith("^tc_") or pattern.startswith("^tcp_"),
                    f"{pattern} (another mode) matches the 3TC button {data}")


class EmittedDataTests(unittest.TestCase):
    """The patterns above are only right if they describe what is really sent."""

    def test_the_xi_button_factory_emits_tc_prefixed_data(self):
        from handlers import threetc as tc
        button = tc._xi_button(123456, "p2")
        self.assertEqual(button("Label", "pick", 4096).callback_data,
                         "tc_pick_123456_p2_4096")
        self.assertEqual(button("Label", "xi").callback_data,
                         "tc_xi_123456_p2")

    def test_the_play_button_factory_emits_tcp_prefixed_data(self):
        from handlers import threetc_play as play
        self.assertEqual(
            play._button(77, "bowler")("Label", 4096).callback_data,
            "tcp_bowler_77_4096")

    def test_the_play_loop_parses_its_own_buttons(self):
        from handlers import threetc_play as play
        from services import cipl_picks
        for action, kind in (("bowler", cipl_picks.PICK_BOWLER),
                             ("bowlapp", cipl_picks.PICK_BOWL_APPROACH),
                             ("batapp", cipl_picks.PICK_BAT_APPROACH),
                             ("newbat", cipl_picks.PICK_NEW_BATSMAN)):
            got_kind, mid, value = play._parse(f"tcp_{action}_77_4096")
            self.assertEqual((got_kind, mid, value), (kind, 77, 4096), action)

    def test_an_unknown_action_is_rejected_rather_than_guessed(self):
        from handlers import threetc_play as play
        for bad in ("tcp_wat_77_1", "tcp_bowler_77", "nonsense"):
            with self.assertRaises(ValueError, msg=bad):
                play._parse(bad)

    def test_the_lobby_parses_its_own_buttons(self):
        from handlers import threetc as tc
        self.assertEqual(tc._parse_cb("tc_pick_123456_p2_4096"),
                         (123456, ["p2", "4096"]))
        self.assertEqual(tc._parse_cb("tc_start_123456"), (123456, []))


class GeneratedKeyboardTests(unittest.TestCase):
    """Route the keyboards the lobby really builds, not samples of them.

    ``RoutingTests`` above checks hand-written callback data, which is only as
    good as the hand that wrote it: the squad-source buttons once emitted
    ``tc_src_*`` while ``bot.py`` registered ``^tc_source_``, so every lobby
    died at squad-source selection and the sample list said it was fine. These
    tests walk each keyboard factory and route every button it actually emits.
    """

    @classmethod
    def setUpClass(cls):
        cls.compiled = [(p, re.compile(p)) for p in _registered_patterns()]

    @staticmethod
    def _draft():
        """A draft far enough along that every factory has something to draw."""
        from handlers import threetc as tc
        draft = {
            "draft_id": 123456,
            "chat_id": -100777,
            "overs": 6,
            "phase": tc.PHASE_LOBBY,
            "squad_source": tc.SRC_LEAGUE,
            "league_key": "cipl",
            "league_name": "Challenge League",
            "league_id": 9,
            "team_ids": {"Alpha Kings": 1, "Bravo Giants": 2,
                         "Charlie Stars": 3, "Delta Royals": 4},
            "pitch_type": None,
            "teams": ["Alpha Kings", "Bravo Giants", "Charlie Stars",
                      "Delta Royals"],
            "team_codes": {"Alpha Kings": "ALK", "Bravo Giants": "BRG",
                           "Charlie Stars": "CHS", "Delta Royals": "DLR"},
            "xi_selections": {"p1": {"confirmed": True, "player_ids": [1] * 11}},
            "turn": "p2",
            "reserved": [],
            "setup_msg_ids": [],
        }
        for n, side in enumerate(tc.SIDES, start=1):
            draft[side] = {"user_id": n, "tg_id": 8100 + n, "name": f"C{n}"}
            draft[f"{side}_team"] = None
        draft["p1_team"] = "Alpha Kings"
        return draft

    def _keyboards(self):
        """Every keyboard the lobby can put on screen, by name."""
        from handlers import threetc as tc
        draft = self._draft()
        out = {
            "lobby": tc.lobby_keyboard(draft),
            "source": tc.source_keyboard(draft),
            "team": tc.team_keyboard(draft),
            "xi_stage": tc.xi_stage_keyboard(draft),
            "pitch": tc.pitch_keyboard(draft),
            "ready": tc.ready_keyboard(draft),
            "postselect_unconfirmed": tc._postselect_keyboard(123456, "p2", False),
            "postselect_confirmed": tc._postselect_keyboard(123456, "p2", True),
        }
        # A lobby with a free slot must also offer Join.
        open_draft = dict(draft)
        open_draft["p3"] = None
        out["lobby_with_a_free_slot"] = tc.lobby_keyboard(open_draft)
        return out

    def _data(self, markup):
        return [b.callback_data for row in markup.inline_keyboard for b in row
                if b.callback_data]

    def test_every_button_the_lobby_builds_is_routed_exactly_once(self):
        seen = 0
        for name, markup in self._keyboards().items():
            for data in self._data(markup):
                seen += 1
                hits = [p for p, rx in self.compiled if rx.search(data)]
                self.assertEqual(
                    len(hits), 1,
                    f"{name} emits {data!r}, matched by {hits} — "
                    f"it must be routed by exactly one registered pattern")
                self.assertTrue(hits[0].startswith("^tc_"),
                                f"{name} emits {data!r}, routed by {hits[0]}")
        self.assertGreater(seen, 15, "the keyboards under test went missing")

    def test_every_button_the_lobby_builds_parses_back(self):
        """Routing is half of it: the handler must also read the payload."""
        from handlers import threetc as tc
        for name, markup in self._keyboards().items():
            for data in self._data(markup):
                draft_id, _extras = tc._parse_cb(data)
                self.assertEqual(draft_id, 123456, f"{name} → {data}")

    def test_the_squad_source_buttons_carry_a_source_the_handler_accepts(self):
        """The regression that started this class: the two buttons must route
        to ``tc_source_callback`` *and* carry a source it recognises."""
        from handlers import threetc as tc
        sources = []
        for data in self._data(tc.source_keyboard(self._draft())):
            _did, extras = tc._parse_cb(data)
            if data.startswith("tc_cancel_"):
                continue
            hits = [p for p, rx in self.compiled if rx.search(data)]
            self.assertEqual(hits, ["^tc_source_"], f"{data} → {hits}")
            sources.append(extras[0] if extras else "")
        self.assertEqual(sorted(sources), sorted([tc.SRC_LEAGUE, tc.SRC_ROSTER]))


if __name__ == "__main__":
    unittest.main()


class MiddlewareAccessTests(unittest.TestCase):
    """The two guards that sit *in front of* every 3TC callback.

    The tests above call the handlers and the keyboard factories directly, so
    they cannot see a button that PTB's middleware rejects before the handler
    runs — which is exactly how /3tc's Join came to be owner-locked to the host.
    """

    def _data_from_every_keyboard(self):
        from tests.test_threetc_registration import GeneratedKeyboardTests as G
        gen = G("test_every_button_the_lobby_builds_is_routed_exactly_once")
        out = []
        for markup in gen._keyboards().values():
            out.extend(gen._data(markup))
        return out

    def test_every_lobby_button_is_a_shared_prefix(self):
        """``button_access`` owner-locks any keyboard sent while handling an
        update, so a prefix missing from SHARED_CALLBACK_PREFIXES answers the
        second and third captains with "this button is not for you" before
        their handler is ever reached."""
        from services.button_access import is_shared_callback_data
        for data in self._data_from_every_keyboard():
            self.assertTrue(
                is_shared_callback_data(data),
                f"{data!r} is owner-locked: the lobby card is posted while "
                f"handling the HOST's /3tc, so only the host could press it")

    def test_the_over_loop_buttons_are_shared_too(self):
        """Bowling and batting prompts alternate between two captains, neither
        of whom need be whoever's tap posted the card."""
        from services.button_access import is_shared_callback_data
        for data in ("tcp_bowler_12_3", "tcp_bowlapp_12_Yorkers",
                     "tcp_batapp_12_Balanced", "tcp_newbat_12_4",
                     "tcp_next_12_0", "tcp_noop"):
            self.assertTrue(is_shared_callback_data(data), data)

    def test_3tc_is_gameplay_to_the_tournament_only_guard(self):
        """A tournament-only account may not open a casual match. /3tc starts
        one, so it has to be classified — an unlisted start command returns
        early and is allowed through."""
        from services.tournament_only_guard import (
            START_COMMANDS, CONTINUE_COMMANDS, GAME_CALLBACK_PREFIXES)
        for name in ("3tc", "threetc"):
            self.assertIn(name, START_COMMANDS)
        for name in ("3tcresume", "r3tc"):
            self.assertIn(name, CONTINUE_COMMANDS)
        for data in ("tc_join_1", "tcp_bowler_12_3"):
            self.assertTrue(data.startswith(GAME_CALLBACK_PREFIXES), data)

    def test_the_guard_reads_all_three_captains_off_a_draft(self):
        from services.tournament_only_guard import _participants
        draft = {"p1": {"user_id": 1, "tg_id": 11},
                 "p2": {"user_id": 2, "tg_id": 22},
                 "p3": {"user_id": 3, "tg_id": 33}}
        internal, telegram = _participants(draft)
        self.assertEqual(internal, {1, 2, 3})
        self.assertEqual(telegram, {11, 22, 33})

    def test_the_guard_reads_the_third_captain_off_a_match_record(self):
        from services.tournament_only_guard import _participants
        internal, _tg = _participants({"user1_id": 7, "user2_id": 8,
                                       "user3_id": 9})
        self.assertEqual(internal, {7, 8, 9})

    def test_the_3tc_callbacks_resolve_to_the_right_record(self):
        """tc_ carries a draft id, tcp_ a match id. Getting this wrong denies
        the captains their own match rather than letting a stranger in."""
        from types import SimpleNamespace
        from services.tournament_only_guard import _callback_action
        draft = {"p1": {"user_id": 1, "tg_id": 11}}
        ctx = SimpleNamespace(bot_data={"tc_draft_555": draft})
        action = _callback_action("tc_team_555_9_2", ctx, -100)
        self.assertEqual(action.record, draft)
        action = _callback_action("tcp_bowler_777_3", ctx, -100)
        self.assertEqual(action.match_id, 777)


class TypedXiGateTests(unittest.TestCase):
    """The one 3TC input that is text, not a callback.

    /3tc and every 3TC button are classified for the tournament-only gate, but
    a captain can become restricted *during* setup — a grace period that expires
    between the lobby and the XI step. ``tc_quickselect`` takes eleven typed
    squad numbers, so without classifying it that captain could still confirm
    an XI. The guard must recognise the same input the handler consumes, and no
    more: a stray row of numbers in a busy chat is not gameplay.
    """

    @staticmethod
    def _ctx(draft, chat_id=-1001):
        from types import SimpleNamespace
        bot_data = {}
        if draft is not None:
            bot_data[f"tc_draft_chat_{chat_id}"] = 909
            bot_data["tc_draft_909"] = draft
        return SimpleNamespace(bot_data=bot_data)

    @staticmethod
    def _update(text, tg_id=4242, chat_id=-1001):
        from types import SimpleNamespace
        message = SimpleNamespace(text=text, web_app_data=None)
        return SimpleNamespace(effective_message=message,
                               effective_user=SimpleNamespace(id=tg_id),
                               effective_chat=SimpleNamespace(id=chat_id))

    @staticmethod
    def _draft(**over):
        draft = {"phase": "xi", "squad_source": "league",
                 "p1": {"user_id": 1, "tg_id": 4242}, "p1_team": "Mumbai",
                 "p2": {"user_id": 2, "tg_id": 4243},
                 "p3": {"user_id": 3, "tg_id": 4244}}
        draft.update(over)
        return draft

    def _action(self, text, draft, **kw):
        from services.tournament_only_guard import _text_action
        return _text_action(self._update(text, **kw), self._ctx(draft))

    XI = "1 2 3 4 5 6 7 8 9 10 11"

    def test_the_literals_match_the_handler(self):
        """The guard cannot import the handler at request time, so it carries
        the two values as literals. If either is renamed, this fails here
        rather than silently opening the gate again."""
        from handlers import threetc as tc
        self.assertEqual(tc.PHASE_XI, "xi")
        self.assertEqual(tc.SRC_LEAGUE, "league")
        self.assertEqual(tc.SIDES, ("p1", "p2", "p3"))
        self.assertEqual(tc._chat_key(-1001), "tc_draft_chat_-1001")
        self.assertEqual(tc._draft_key(909), "tc_draft_909")

    def test_a_captains_typed_xi_is_gameplay(self):
        action = self._action(self.XI, self._draft())
        self.assertIsNotNone(action, "the typed XI bypassed the gate")
        self.assertEqual(action.record["p1_team"], "Mumbai")

    def test_a_stranger_typing_eleven_numbers_is_not(self):
        self.assertIsNone(self._action(self.XI, self._draft(), tg_id=9999))

    def test_numbers_typed_outside_the_xi_step_are_not(self):
        self.assertIsNone(self._action(self.XI, self._draft(phase="ready")))

    def test_own_squad_mode_has_no_typed_xi(self):
        """Quick-select is league-mode only — the handler returns early."""
        self.assertIsNone(self._action(self.XI, self._draft(squad_source="roster")))

    def test_a_captain_without_a_franchise_yet_is_not(self):
        self.assertIsNone(self._action(self.XI, self._draft(p1_team=None)))

    def test_the_wrong_number_of_numbers_is_not(self):
        for text in ("1 2 3", "1 2 3 4 5 6 7 8 9 10 11 12"):
            self.assertIsNone(self._action(text, self._draft()), text)

    def test_chat_with_no_3tc_draft_is_not(self):
        self.assertIsNone(self._action(self.XI, None))
