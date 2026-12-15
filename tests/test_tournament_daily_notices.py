import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from services.tournament_daily_notices import notice_stage, mark


class NoticeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026,12,15,12)
        self.row = SimpleNamespace(deadline_at=self.now+timedelta(hours=7),
            schedule_sent_at=None, early_reminder_sent_at=None, reminder_sent_at=None)

    def test_schedule_then_reminders_once(self):
        self.assertEqual(notice_stage(self.row,"pending",self.now),"schedule")
        mark(self.row,"schedule",self.now)
        self.assertIsNone(notice_stage(self.row,"pending",self.now))
        early = self.now+timedelta(hours=2)
        self.assertEqual(notice_stage(self.row,"pending",early),"early")
        mark(self.row,"early",early)
        self.assertIsNone(notice_stage(self.row,"pending",early))
        urgent = self.now+timedelta(hours=6)
        self.assertEqual(notice_stage(self.row,"pending",urgent),"urgent")
        mark(self.row,"urgent",urgent)
        self.assertIsNone(notice_stage(self.row,"pending",urgent))

    def test_no_reminder_after_completion_or_deadline(self):
        mark(self.row,"schedule",self.now)
        self.assertIsNone(notice_stage(self.row,"completed",self.now+timedelta(hours=6)))
        self.assertIsNone(notice_stage(self.row,"pending",self.row.deadline_at))

    def test_late_schedule_does_not_duplicate_alert(self):
        now = self.row.deadline_at-timedelta(hours=1)
        mark(self.row,"schedule",now)
        self.assertIsNone(notice_stage(self.row,"pending",now))
