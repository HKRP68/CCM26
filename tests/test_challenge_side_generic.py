"""The Challenge League selection helpers must work for ANY draft side key.

/cipl drafts have two sides, ``host`` and ``target``. 3-Team Cricket
(handlers/threetc.py) reuses the same team/XI selection helpers with three
sides, ``p1``/``p2``/``p3``. These tests pin BOTH halves of that contract:
the two-sided behaviour is byte-for-byte what it was, and an arbitrary side key
resolves through the same code path.
"""

import unittest

from handlers import challenge as ch


class SideTeamNameTests(unittest.TestCase):
    def test_host_and_target_read_their_own_keys(self):
        draft = {"host_team": "Mumbai", "target_team": "Chennai"}
        self.assertEqual(ch._side_team_name(draft, "host"), "Mumbai")
        self.assertEqual(ch._side_team_name(draft, "target"), "Chennai")

    def test_three_team_sides_resolve(self):
        draft = {"p1_team": "Eagles", "p2_team": "Kites", "p3_team": "Kingfishers"}
        self.assertEqual(ch._side_team_name(draft, "p1"), "Eagles")
        self.assertEqual(ch._side_team_name(draft, "p2"), "Kites")
        self.assertEqual(ch._side_team_name(draft, "p3"), "Kingfishers")

    def test_missing_side_or_team_is_none(self):
        self.assertIsNone(ch._side_team_name({}, "host"))
        self.assertIsNone(ch._side_team_name({"host_team": "Mumbai"}, None))
        self.assertIsNone(ch._side_team_name(None, "host"))


class SideTeamIdTests(unittest.TestCase):
    def test_pinned_id_is_read_per_side(self):
        draft = {"host_team_id": 7, "target_team_id": "9", "p3_team_id": 11}
        self.assertEqual(ch._side_team_id(draft, "host"), 7)
        self.assertEqual(ch._side_team_id(draft, "target"), 9)   # str coerced
        self.assertEqual(ch._side_team_id(draft, "p3"), 11)

    def test_absent_blank_or_unparseable_is_none(self):
        self.assertIsNone(ch._side_team_id({}, "host"))
        self.assertIsNone(ch._side_team_id({"host_team_id": 0}, "host"))
        self.assertIsNone(ch._side_team_id({"host_team_id": "abc"}, "host"))
        self.assertIsNone(ch._side_team_id({"host_team_id": 7}, None))
        self.assertIsNone(ch._side_team_id(None, "host"))


class SideLeagueKeyTests(unittest.TestCase):
    def test_per_side_key_wins_over_the_draft_wide_one(self):
        draft = {"league_key": "cipl", "host_league_key": "cbbl",
                 "p2_league_key": "cint"}
        self.assertEqual(ch._side_league_key(draft, "host"), "cbbl")
        self.assertEqual(ch._side_league_key(draft, "p2"), "cint")

    def test_falls_back_to_the_draft_wide_key(self):
        draft = {"league_key": "cipl"}
        self.assertEqual(ch._side_league_key(draft, "host"), "cipl")
        self.assertEqual(ch._side_league_key(draft, "target"), "cipl")
        self.assertEqual(ch._side_league_key(draft, "p1"), "cipl")
        # No side at all still answers with the draft-wide key.
        self.assertEqual(ch._side_league_key(draft, None), "cipl")
        self.assertEqual(ch._side_league_key(draft), "cipl")

    def test_no_keys_at_all_is_none(self):
        self.assertIsNone(ch._side_league_key({}, "host"))
        self.assertIsNone(ch._side_league_key(None, "host"))


if __name__ == "__main__":
    unittest.main()
