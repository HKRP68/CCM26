import unittest
from types import SimpleNamespace
from unittest.mock import patch

from handlers import tournament_strict_panel as panel
from services import tournament_strict_panel as P
from services import tournament_strict_days as daily


class StrictPanelTest(unittest.TestCase):
    def test_owner_generation_chat_and_message(self):
        state = {"nonce":"abc", "routes":{"0":["home", 1, "review", 0]},
                 "chat":9, "message":10, "expires":100}
        data = "cts:u123:abc:0"
        self.assertEqual(panel.resolve_button(data, 123, state, 9, 10, 99),
                         ["home", 1, "review", 0])
        for bad in [
            (data, 124, state, 9, 10, 99),
            (data, 123, state, 8, 10, 99),
            (data, 123, state, 9, 11, 99),
            (data, 123, state, 9, 10, 101),
            ("cts:u123:old:0", 123, state, 9, 10, 99),
            ("cts:u123:abc:999", 123, state, 9, 10, 99),
        ]:
            self.assertIsNone(panel.resolve_button(*bad))
        state["busy"] = True
        self.assertIsNone(panel.resolve_button(data, 123, state, 9, 10, 99))

    def test_preset_reason_is_attestation(self):
        self.assertIn("independently checked", P.decision_note("confirm", "no_show"))
        self.assertIn("opponent unavailable", P.decision_note("excuse", "opponent"))
        with self.assertRaises(ValueError):
            P.decision_note("confirm", "opponent")

    def test_decision_revision_changes(self):
        row = SimpleNamespace(tournament_id=1, team_id=2, day_key="2026-12-15",
            due_json="[3]", opened_at=None, deadline_at=None, status="review",
            card="none", offender_tg_id=None, decided_at=None, decided_by=None)
        before = daily.row_version(row)
        row.card = "yellow"
        self.assertNotEqual(before, daily.row_version(row))

    def test_keyboard_data_size(self):
        state = {}
        keyboard = panel._keyboard(9999999999999999, state, [[("Review", ("case", 1, "2026-12-15", 2, "review", 0))]])
        self.assertLessEqual(len(keyboard.inline_keyboard[0][0].callback_data.encode()), 64)
