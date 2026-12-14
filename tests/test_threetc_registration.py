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
        for command in ("3tc", "threetc", "3tcresume", "3tcend"):
            self.assertIn(command, names, command)

    def test_3tc_is_in_the_command_description_list(self):
        self.assertIn('("3tc", ', _bot_source())


class CallbackRoutingTests(unittest.TestCase):
    """Each button the modules emit must match exactly one pattern."""

    # The callback data 3TC actually builds, with a representative payload.
    SETUP = (
        "tc_cancel_123456",
        "tc_join_123456",
        "tc_source_123456_league",
        "tc_source_123456_roster",
        "tc_team_123456_2",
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


if __name__ == "__main__":
    unittest.main()
