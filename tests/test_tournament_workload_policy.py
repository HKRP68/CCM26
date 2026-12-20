import unittest
from datetime import datetime, timedelta

from services.tournament_workload import Profile, adjusted_chance, profile
from services.tournament_strict_policy import evaluate_day


class WorkloadTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 15, 10)
        self.fast = {"roster_id": 1, "bowl_balls": 24}
        self.reserve = {"roster_id": 2, "bat_balls": 20}

    def test_returning_player_and_fresh_reserve(self):
        p = profile([(self.now - timedelta(minutes=30), self.fast)], self.now)
        self.assertLess(p.fitness, 100)
        self.assertEqual(p.load_1h, 48)
        self.assertGreater(adjusted_chance(12, [self.fast], {1:p}), 4)
        self.assertEqual(adjusted_chance(12, [self.reserve], {1:p}), 4)

    def test_accumulation_and_recovery(self):
        single = [(self.now - timedelta(minutes=30), self.fast)]
        double = single + [(self.now - timedelta(hours=2), self.fast)]
        self.assertLess(profile(double, self.now).energy, profile(single, self.now).energy)
        recovered = profile(double, self.now + timedelta(days=8))
        self.assertEqual(recovered, Profile())

    def test_caps_and_disabled(self):
        p = Profile(fitness=20, rest_hours=.1)
        self.assertEqual(adjusted_chance(12, [self.fast], {1:p}), 10)
        self.assertEqual(adjusted_chance(0, [self.fast], {1:p}), 0)
        self.assertEqual(adjusted_chance(100, [self.fast], {1:p}), 100)

    def test_gentle_two_match_workload_and_fast_recovery(self):
        events = [(self.now - timedelta(minutes=30), self.fast), (self.now, self.fast)]
        current = profile(events, self.now)
        self.assertGreaterEqual(current.fitness, 89)
        self.assertGreaterEqual(current.energy, 90)
        self.assertGreaterEqual(profile(events, self.now + timedelta(hours=3)).fitness, 99)
        self.assertEqual(profile(events, self.now + timedelta(hours=12)).fitness, 100)

    def test_future_evidence_not_counted(self):
        self.assertEqual(profile([(self.now + timedelta(hours=1), self.fast)], self.now), Profile())


class StrictPolicyTests(unittest.TestCase):
    def test_bye_and_exemption(self):
        self.assertEqual(evaluate_day(due_ids=[], completed_ids=[]).status, "bye")
        result = evaluate_day(due_ids=[1], completed_ids=[], verified_excused_ids=[1], closed=True)
        self.assertEqual(result.status, "excused")

    def test_no_fault_without_evidence(self):
        result = evaluate_day(due_ids=[1], completed_ids=[], closed=True)
        self.assertEqual(result.status, "review")
        self.assertEqual(result.disciplinary_card, "none")

    def test_progressive_discipline_and_completion(self):
        for prior, card in enumerate(("yellow", "final_warning", "tournament_only", "admin_review")):
            result = evaluate_day(due_ids=[1], completed_ids=[], confirmed_fault_ids=[1],
                                  closed=True, prior_offences=prior)
            self.assertEqual(result.disciplinary_card, card)
        self.assertEqual(evaluate_day(due_ids=[1, 2], completed_ids=[1], closed=True).status, "completed")

    def test_technical_hold(self):
        result = evaluate_day(due_ids=[1], completed_ids=[], confirmed_fault_ids=[1],
                              closed=True, technical_hold=True, prior_offences=2)
        self.assertEqual(result.disciplinary_card, "none")
