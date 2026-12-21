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
