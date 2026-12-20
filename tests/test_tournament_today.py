import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from handlers import tournament_today as handler
from services import tournament_today as today


class TodayTests(unittest.TestCase):
    def test_owner_and_callback_round_trip(self):
        owner = 9999999999999999
        b = handler._button(owner, "Tag", "tag", 2**31-1, 2**31-1, 2**31-1, "2026-12-15")
        self.assertLessEqual(len(b.callback_data.encode()), 64)
        self.assertEqual(handler.parse_button(b.callback_data, owner),
                         ("tag", 2**31-1, 2**31-1, 2**31-1, "2026-12-15"))
        self.assertIsNone(handler.parse_button(b.callback_data, owner-1))
        self.assertIsNone(handler.parse_button("ctd:bad", owner))

    def test_fixture_status_and_date(self):
        start = datetime(2026, 12, 15)
        row = SimpleNamespace(opened_at=start, deadline_at=start+timedelta(days=1))
        fx = SimpleNamespace(team1_id=1, team2_id=2, status="completed",
                             is_simulated=False, match_id=3, completed_at=start+timedelta(hours=1),
                             host_user_id=1, target_user_id=2, scorecard_json='[{"roster_id": 1}]',
                             tournament_stage_id=1)
        self.assertEqual(today.fixture_state(None, 1, fx, row, None, 1), "played today")
        fx.is_simulated = True
        self.assertEqual(today.fixture_state(None, 1, fx, row, None, 1), "resolved")
        self.assertEqual(today.fixture_state(None, 9, fx, row, None, 1), "withdrawn")
        fx.status = "scheduled"
        self.assertEqual(today.fixture_state(None, 1, fx, row, None, 2), "unavailable")
        with patch.object(today.intel, "fixture_status", return_value="pending release"):
            self.assertEqual(today.fixture_state(None, 1, fx, row, 1, 1), "pending release")

    def test_render_no_tag_for_spectator_or_wrong_chat(self):
        data = dict(team="A", tour="Cup", day="2026-12-15", status="pending", target=1, done=0,
                    deadline="16 Dec, 00:00 IST", active=True, tid=1, team_id=2, group_id=9,
                    command="tipl", manager=False,
                    fixtures=[dict(id=3, match=3, round=1, rival="B", rival_id=4, status="open")])
        def tags(chat):
            _, _, kb = handler._render(data, 10, chat)
            return [b for row in kb.inline_keyboard for b in row if "Tag " in b.text]
        self.assertFalse(tags(9))
        data["manager"] = True
        self.assertFalse(tags(8))
        self.assertEqual(len(tags(9)), 1)
        data["fixtures"][0]["status"] = "live"
        self.assertFalse(tags(9))
