import unittest
from services.potm_leaderboards import rank_seasons


class PotmRankingTests(unittest.TestCase):
    def test_partial_total_keeps_known_awards(self):
        rows = rank_seasons([
            ("S1", [("Player A", "X", 10, 4, False)]),
            ("S2", [("player a", "Y", 8, 2, True), ("Player B", "Z", 5, 5, False)]),
        ])
        self.assertEqual(rows[0].display, "6+")
        self.assertEqual(rows[0].matches, 18)
        self.assertEqual(rows[0].rate, "33.3%+")
        self.assertEqual(rows[0].breakdown, [("S1", "4", 10), ("S2", "2+", 8)])
        self.assertEqual(rows[1].display, "5")

    def test_zero_is_distinct_from_unknown(self):
        rows = rank_seasons([("S1", [("Known", "X", 2, 0, False),
                                     ("Unknown", "X", 3, 0, True)])])
        self.assertEqual([r.display for r in rows], ["0", "—"])

    def test_multiple_teams_in_one_season(self):
        row = rank_seasons([("S1", [("A", "X", 2, 1, False), ("a", "Y", 3, 2, False)])])[0]
        self.assertEqual(row.display, "3")
        self.assertEqual(row.teams, {"X", "Y"})
        self.assertEqual(len(row.breakdown), 1)
