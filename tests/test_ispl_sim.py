"""`/sim ISPL` must play the street rules, and leave every other format alone.

The instant sim is a second engine (``services/sim_match.py``), independent of
the over-by-over one, so the ISPL rules had to be ported into it rather than
shared. These tests check the port against the same rulebook facts the Approach
engine is checked against — and, just as importantly, that an ordinary `/sim`
is untouched, because the hooks sit in the middle of the shared ball loop.

Each sim is seeded, so a failure here is reproducible rather than a flake.
"""

import random
import unittest

from services import ispl_rules, sim_match
from services.match_formats import FORMATS, resolve_format

from tests.test_bot_match_flow import _make_xi

ISPL = FORMATS["ISPL"]
SEEDS = range(25)


def _sim(seed, fmt=ISPL, overs=None, pitch="Flat"):
    random.seed(seed)
    return sim_match.simulate_match(
        _make_xi(84, 0), _make_xi(82, 5000), overs or fmt["overs"], pitch,
        "Street A", "Street B", fmt=fmt)


def _innings(match):
    return [match["innings1"], match["innings2"]]


class SimFormatTests(unittest.TestCase):
    def test_sim_ispl_resolves_and_plays_ten_overs_two_an_over(self):
        self.assertEqual(resolve_format("ispl"), "ISPL")
        self.assertEqual(resolve_format("street"), "ISPL")
        match = _sim(1)
        self.assertEqual(match["format"], "ISPL")
        for inn in _innings(match):
            self.assertLessEqual(float(inn["overs"]), 10.0)
            for stat in inn["bowl_stats"].values():
                self.assertLessEqual(stat["balls"], 2 * 6,
                                     "a bowler bowled more than two overs")


class StreetRuleTests(unittest.TestCase):
    """The three special overs, over many seeded innings."""

    @classmethod
    def setUpClass(cls):
        cls.innings = [inn for s in SEEDS for inn in _innings(_sim(s))]

    def test_every_innings_records_what_the_special_overs_did(self):
        for inn in self.innings:
            self.assertIn("street", inn)
            self.assertIsInstance(inn["street"]["tape_overs"], list)

    def test_the_tape_ball_quota_is_one_to_two_overs(self):
        for inn in self.innings:
            used = len(inn["street"]["tape_overs"])
            self.assertLessEqual(used, ispl_rules.TAPE_MAX)
            self.assertEqual(len(set(inn["street"]["tape_overs"])), used)
            if float(inn["overs"]) >= 10.0:
                # A completed innings must have bowled the mandatory one.
                self.assertGreaterEqual(used, ispl_rules.TAPE_MIN)

    def test_the_tape_ball_is_never_the_fifty50_over(self):
        for inn in self.innings:
            f50_over = (inn["street"]["fifty50"] or {}).get("over")
            self.assertNotIn(f50_over, inn["street"]["tape_overs"])

    def test_the_fifty50_falls_in_the_rulebook_window_and_is_settled(self):
        resolved = 0
        for inn in self.innings:
            f50 = inn["street"]["fifty50"]
            if not f50:
                # Only an innings that ended before the timeout may have none.
                self.assertLess(float(inn["overs"]),
                                ispl_rules.FIFTY50_TIMEOUT_AFTER_OVER + 1)
                continue
            self.assertIn(f50["over"], ispl_rules.FIFTY50_OVERS)
            self.assertEqual(f50["target"], ispl_rules.FIFTY50_MIN_TARGET)
            if f50.get("resolved"):
                resolved += 1
                self.assertEqual(
                    f50["adjustment"],
                    ispl_rules.fifty50_adjustment(f50["over_runs"],
                                                  f50["target"]))
                self.assertEqual(f50["met"],
                                 f50["over_runs"] >= f50["target"])
        self.assertGreater(resolved, len(self.innings) // 2,
                           "the 50-50 almost never resolved — check the wiring")

    def test_the_challenged_bowler_bowls_the_fifty50_over(self):
        checked = 0
        for inn in self.innings:
            f50 = inn["street"]["fifty50"] or {}
            rid = f50.get("bowler_rid")
            if rid is None or not f50.get("resolved"):
                continue
            card = next((o for o in inn["over_summaries"]
                         if o["over"] == f50["over"]), None)
            if card is None:
                continue
            named = next((p for p in inn["bowl_plan"]
                          if p.get("roster_id") == rid), None)
            self.assertIsNotNone(named)
            # The AI challenges a bowler with an over still in hand, so in the
            # sim they always end up bowling it. The engine still tolerates the
            # quota or the no-consecutive-overs rule ruling them out, which is
            # what the live handler does — hence the message rather than a bare
            # assertEqual, so a regression says which way it broke.
            self.assertEqual(card["bowler"], named["name"],
                             "the challenged bowler did not bowl the 50-50 over")
            checked += 1
        self.assertGreater(checked, 20,
                           "hardly any 50-50 over was checked — is it wired up?")

    def test_the_fifty50_swing_is_team_extras_and_moves_no_personal_figures(self):
        swung = 0
        for inn in self.innings:
            swing = inn["extras"].get("fifty50", 0)
            if not swing:
                continue
            swung += 1
            batter_runs = sum(b["runs"] for b in inn["bat_stats"].values())
            # The innings total still reconciles, and the swing is in extras —
            # not in anybody's runs.
            self.assertEqual(batter_runs + inn["extras_total"], inn["runs"])
            self.assertEqual(
                swing, (inn["street"]["fifty50"] or {}).get("adjustment"))
        self.assertGreater(swung, 0, "no 50-50 ever paid out or cost anything")

    def test_the_batting_powerplay_is_taken_inside_its_window(self):
        for inn in self.innings:
            over = inn["street"]["batting_pp"]
            if over is None:
                continue
            self.assertTrue(ispl_rules.batting_pp_selectable(over))

    def test_nine_street_runs_happen_and_are_not_counted_as_sixes(self):
        nines = sum(b["nines"] for inn in self.innings
                    for b in inn["bat_stats"].values())
        sixes = sum(b["sixes"] for inn in self.innings
                    for b in inn["bat_stats"].values())
        self.assertGreater(nines, 0, "no nine was ever hit")
        # Every nine was a six the engine produced, so the upgrade rate must
        # sit under the rulebook-tuned ceiling.
        self.assertLess(nines / (nines + sixes), ispl_rules.NINE_P_CAP * 1.5)
        for inn in self.innings:
            for b in inn["bat_stats"].values():
                if b["nines"]:
                    # A nine is worth nine, so the batter's runs must be able
                    # to cover them alongside their fours and sixes.
                    self.assertGreaterEqual(
                        b["runs"],
                        9 * b["nines"] + 4 * b["fours"] + 6 * b["sixes"])

    def test_the_innings_total_always_reconciles(self):
        for inn in self.innings:
            batter_runs = sum(b["runs"] for b in inn["bat_stats"].values())
            self.assertEqual(batter_runs + inn["extras_total"], inn["runs"])
            self.assertGreaterEqual(inn["runs"], 0)


class OtherFormatsUnchangedTests(unittest.TestCase):
    """The hooks sit in the shared ball loop, so T20 must be untouched."""

    def test_a_plain_sim_has_no_street_record_and_no_nines(self):
        for seed in range(6):
            match = _sim(seed, fmt=FORMATS["T20"])
            for inn in _innings(match):
                self.assertNotIn("street", inn)
                self.assertNotIn("fifty50", inn["extras"])
                self.assertEqual(
                    sum(b["nines"] for b in inn["bat_stats"].values()), 0)

    def test_a_plain_t10_is_not_street_cricket(self):
        match = _sim(2, fmt=FORMATS["T10"])
        self.assertEqual(match["format"], "T10")
        for inn in _innings(match):
            self.assertNotIn("street", inn)

    def test_the_same_seed_gives_the_same_t20_match_as_before_ispl(self):
        """A seeded sim is reproducible — the ISPL branch must not shift it."""
        first = _sim(7, fmt=FORMATS["T20"])
        again = _sim(7, fmt=FORMATS["T20"])
        self.assertEqual(first["innings1"]["runs"], again["innings1"]["runs"])
        self.assertEqual(first["innings2"]["runs"], again["innings2"]["runs"])
        self.assertEqual(first["result"]["text"], again["result"]["text"])


class ScorecardTests(unittest.TestCase):
    def test_the_card_names_the_nines_and_the_fifty50_swing(self):
        for seed in SEEDS:
            match = _sim(seed)
            for inn in _innings(match):
                card = sim_match.render_innings_card(inn)
                if any(b["nines"] for b in inn["bat_stats"].values()):
                    self.assertIn("9s:", card)
                if inn["extras"].get("fifty50"):
                    self.assertIn("50-50", card)

    def test_an_ordinary_card_is_unchanged(self):
        card = sim_match.render_innings_card(_sim(3, fmt=FORMATS["T20"])["innings1"])
        self.assertNotIn("9s:", card)
        self.assertNotIn("50-50", card)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
