import json
import unittest

from services import tournament_professionalism_rich as cards
from services.tournament_workload import Profile


class ProfessionalismRichTests(unittest.TestCase):
    def test_activity_has_every_team_and_card(self):
        entries = [("A & B", "review", "none"), ("<C>", "missed", "tournament_only"),
                   ("D", "completed", "none")]
        result = cards.activity_card("Cup", "2026-12-15", entries)
        table = next(b for b in result.blocks if b["type"] == "table")
        self.assertEqual(len(table["cells"]), len(entries) + 1)
        self.assertIn("A &amp; B", result.html)
        self.assertIn("&lt;C&gt;", result.html)
        self.assertIn("Tournament only", result.html)
        self.assertIn("1 completed", result.html)
        json.dumps(result.blocks)

    def test_fitness_has_native_table_and_complete_workload_details(self):
        p = Profile(fitness=60, energy=48, sharpness=91,
                    load_1h=24, load_24h=48, load_72h=72, load_7d=96)
        entries = [("Player & One", p, False, True),
                   ("No history", Profile(), False, False),
                   ("Injured", p, True, True)]
        result = cards.fitness_card("Team", entries)
        table = next(b for b in result.blocks if b["type"] == "table")
        self.assertEqual([c["text"] for c in table["cells"][1]],
                         ["Player & One", "60%", "48%", "91%"])
        self.assertNotIn("🔴", result.html)
        self.assertNotIn("🟡", result.html)
        self.assertNotIn("🟢", result.html)
        self.assertEqual([c["text"] for c in table["cells"][2]][1:], ["—", "—", "—"])
        details = next(b for b in result.blocks if b["type"] == "details")
        self.assertEqual(len(details["blocks"][0]["cells"]), len(entries) + 1)
        self.assertIn("24 / 48 / 72 / 96", result.html)
        self.assertIn("Player &amp; One", result.html)
        self.assertIn("No history", result.html)
        json.dumps(result.blocks)

    def test_admin_help_and_confirmation(self):
        help_card = cards.strict_help_card()
        self.assertIn("/ctstrict confirm", help_card.html)
        self.assertIn("/ctstrict excuse", help_card.html)
        result = cards.decision_card("Cup", "2026-12-15", 7, "missed", "yellow")
        self.assertIn("🟨 Yellow", result.html)
        self.assertIn("2026-12-15", result.html)
        self.assertIn("7", result.html)
        self.assertIn("audit log", result.html)
        json.dumps(result.blocks)

    def test_no_truncation(self):
        entries = [(f"{i} " + "<&>" * 80, Profile(), False, False) for i in range(25)]
        result = cards.fitness_card("Cup", entries)
        self.assertIn("24 &lt;&amp;&gt;", result.html)
        self.assertGreater(len(result.html), 3900)
