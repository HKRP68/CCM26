import json
import unittest
from datetime import datetime

from services.event_quick_tour import prepare, rules, schedule


class QuickTourTests(unittest.TestCase):
    def build(self, rows=None, order="cab", mode="json", fmt="T20"):
        config = dict(kind="live", timezone="Asia/Kolkata", fixture_overrides={},
                      schedule=dict(preset="round_robin", seed=None, round_spacing_days=1,
                                    window_hours=20, grace=30, fixtures_per_day=24,
                                    playing_days=list(range(1, 8)), blackouts=[]))
        league = {"teams": [dict(key=k, name=k.upper(), players=[i]) for i, k in enumerate("abc", 1)]}
        return prepare(config, league, list(order), mode, json.dumps(rows), fmt, datetime(2027, 1, 1, 9))

    def test_round_robins(self):
        for mode, count in (("single", 3), ("double", 6)):
            config = self.build(mode=mode, fmt="ODI")
            self.assertEqual(len(schedule.generate(config)), count)
            self.assertEqual([x["threshold"] for x in config["objectives"]], [1, 12, 4])

    def test_order_and_independent_stars(self):
        config = self.build([dict(match=9, home=1, away=2, objectives=["win", "runs:120", "wickets:4"]),
                             dict(home=2, away=3)])
        first, second = schedule.generate(config)
        self.assertEqual((first["home"], first["away"]), ("c", "a"))
        self.assertEqual(config["teams"][0]["players"], [3])
        self.assertEqual(second["away"], "b")
        self.assertEqual(set(config["fixture_overrides"]), {"match-9"})
        config["fixtures"] = [first, second]
        goals = rules.fixture_rules(config, first["key"])["objectives"]
        self.assertEqual(rules.fixture_rules(config, second["key"])["objectives"], config["objectives"])
        for n in range(4):
            scores = dict(win=int(n == 3), runs=120 if n >= 1 else 0, wickets=4 if n >= 2 else 0)
            self.assertEqual(sum(r["met"] for r in rules.evaluate(goals, scores, {})), n)

    def test_bad_rows(self):
        valid = dict(home=1, away=2)
        for rows in ([], [valid, dict(valid, match=1)], [dict(valid, home=True)],
                     [dict(valid, away=4)], [dict(valid, away=1)], [dict(valid, typo=4)],
                     [dict(valid, objectives=["win"])], [dict(valid, objectives=["win", "win", "runs:2"])],
                     [dict(valid, objectives=["win", "wickets:11", "runs:2"])]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.build(rows)
        with self.assertRaises(ValueError):
            self.build([valid], order="aab")

    def test_explicit_times_override_automatic_dates_and_grace(self):
        config = self.build([
            dict(home=2, away=3, start="2027-02-01T17:30Z", end="2027-02-02T00:00+05:30"),
            dict(home=1, away=2, start="2027-02-02 00:00", end="2027-02-02 01:00"),
        ])
        self.assertEqual(config["opens_at"], "2027-02-01T23:00")
        self.assertEqual(config["closes_at"], "2027-02-02T01:00")
        first, second = schedule.generate(config)
        self.assertEqual(first["deadline"], second["opens_at"])
        self.assertEqual(second["deadline"], "2027-02-01T19:30:00+00:00")
        self.assertEqual((first["grace"], second["grace"]), (0, 0))

    def test_mixed_schedule(self):
        config = self.build([dict(home=1, away=2, start="2027-03-01 09:00", end="2027-03-01 11:00"),
                             dict(home=2, away=3)])
        first, second = schedule.generate(config)
        self.assertEqual(second["grace"], 30)
        self.assertEqual(config["closes_at"], "2027-03-03T05:30")
        self.assertEqual(first["deadline"], "2027-03-01T05:30:00+00:00")

    def test_invalid_times_and_conflicts(self):
        match = dict(home=1, away=2, start="2027-01-01 18:00", end="2027-01-01 21:00")
        for change in (dict(end=None), dict(end="2027-01-01 18:00"), dict(start="2027-02-30 18:00"),
                       dict(start="2027-01-01"), dict(end="2027-01-01 17:59"), dict(end="2029-01-01 21:00")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.build([dict(match, **change)])
        with self.assertRaisesRegex(ValueError, "both start and end"):
            self.build([dict(home=1, away=2, start=match["start"])])
        with self.assertRaisesRegex(ValueError, "overlapping"):
            self.build([match, dict(match, away=3)])

    def test_out_of_order_windows_for_a_shared_team_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "chronological order"):
            self.build([
                dict(home=1, away=2, start="2027-02-02 00:00", end="2027-02-02 01:00"),
                dict(home=2, away=3, start="2027-02-01 23:00", end="2027-02-02 00:00"),
            ])

    def test_independent_teams_need_not_be_in_date_order(self):
        config = dict(kind="live", timezone="Asia/Kolkata", fixture_overrides={},
                      schedule=dict(preset="round_robin", seed=None, round_spacing_days=1,
                                    window_hours=20, grace=30, fixtures_per_day=24,
                                    playing_days=list(range(1, 8)), blackouts=[]))
        copied = {"teams": [dict(key=k, name=k.upper(), players=[i]) for i, k in enumerate("abcd", 1)]}
        rows = [
            dict(home=1, away=2, start="2027-02-02 18:00", end="2027-02-02 21:00"),
            dict(home=3, away=4, start="2027-02-01 18:00", end="2027-02-01 21:00"),
        ]
        prepared = prepare(config, copied, list("abcd"), "json", json.dumps(rows), "T20")
        self.assertEqual([f["round"] for f in schedule.generate(prepared)], [1, 1])

    def test_extreme_offset_reports_validation_error(self):
        with self.assertRaisesRegex(ValueError, "out of range"):
            self.build([dict(home=1, away=2, start="9999-12-31T23:00Z", end="9999-12-31T23:01Z")])
