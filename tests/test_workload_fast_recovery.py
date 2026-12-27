import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from services import injury_service as injuries, concussion_substitute as medical


class FastRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 15, 10)
        self.tour = SimpleNamespace(workload_injuries_enabled=True, injury_gentle=True, mid_match_injury_chance=5)
        self.row = SimpleNamespace(match_id=1, tournament_match_id=2,
                                   created_at=self.now, severity="niggle",
                                   matches_remaining=1)

    def test_time_or_match_recovery_deadlines(self):
        for severity, hours in injuries.RECOVERY_HOURS.items():
            self.row.severity = severity
            self.assertEqual(injuries.recovery_deadline(self.tour, self.row),
                             self.now + timedelta(hours=hours))
        self.row.match_id = None
        self.assertIsNone(injuries.recovery_deadline(self.tour, self.row))
        self.row.match_id = 1
        self.tour.workload_injuries_enabled = False
        self.assertIsNone(injuries.recovery_deadline(self.tour, self.row))

    def test_workload_severity_is_shorter(self):
        rng = Mock()
        rng.choices.return_value = [("serious", "Serious", 2, 1)]
        self.assertEqual(injuries._pick_severity("serious", 5, rng, workload_mode=True)[2], 2)
        self.assertEqual(rng.choices.call_args.kwargs["weights"], [90, 9, 1])
        rng.randint.assert_not_called()

    def test_serve_match_honors_timed_recovery_for_only_requested_teams(self):
        self.row.matches_remaining = 3
        self.row.recovered_at = None
        session = Mock()
        query = session.query.return_value.filter.return_value.order_by.return_value.populate_existing.return_value.with_for_update.return_value
        query.all.return_value = [self.row]
        recovered = injuries.serve_match(session, 1, [2], tour=self.tour,
                                         now=self.now + timedelta(hours=1))
        self.assertEqual(recovered, [self.row])
        self.assertEqual(self.row.matches_remaining, 0)
        session.flush.assert_called_once()

    def test_midmatch_chance(self):
        self.assertEqual(medical.chance_for(self.tour), 2)
        self.tour.mid_match_injury_chance = 0
        self.assertEqual(medical.chance_for(self.tour), 0)
        self.tour.mid_match_injury_chance = 100
        self.assertEqual(medical.chance_for(self.tour), 100)
        self.tour.mid_match_injury_chance = 5
        self.tour.workload_injuries_enabled = False
        self.assertEqual(medical.chance_for(self.tour), 5)
