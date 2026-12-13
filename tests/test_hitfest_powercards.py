"""HitFest 2.0 — Topic 35 Arcade power cards (pure, no Telegram/DB).

Covers the registry, equal allowance, one-shot activation (no duplicates), each
card's bounded effect applied to an already-sampled outcome, and that an empty
card state leaves a standard outcome byte-identical. The records-quarantine
(modified battles excluded from standard/ranked stats) is proven by the DB suite.
"""
import random
import unittest

from services import hitfest_powercards as PC


class RegistryTests(unittest.TestCase):
    def test_six_cards(self):
        self.assertEqual(len(PC.CARDS), 6)
        self.assertEqual(len(PC.ORDER), 6)
        for k in ("double_impact", "extra_life", "perfect_read", "power_surge",
                  "wild_card", "ice_man"):
            self.assertIn(k, PC.CARDS)
            self.assertTrue(PC.label(k))
            self.assertIn(PC.timing(k), ("ball", "over"))


class AllowanceTests(unittest.TestCase):
    def test_equal_allowance_and_one_shot(self):
        cs = PC.new_state()
        self.assertEqual(PC.remaining(cs), PC.ALLOWANCE_DEFAULT)
        self.assertTrue(PC.activate(cs, "double_impact", round_idx=0))
        # one-shot: cannot activate the same card twice
        self.assertFalse(PC.activate(cs, "double_impact", round_idx=0))
        self.assertEqual(PC.remaining(cs), PC.ALLOWANCE_DEFAULT - 1)

    def test_allowance_cap(self):
        cs = PC.new_state()
        for k in ("double_impact", "perfect_read", "power_surge"):
            self.assertTrue(PC.activate(cs, k, round_idx=0))
            PC.apply(cs, dict(type="run", runs=1), round_idx=0, rng=random.Random(1))
        # the 4th distinct card exceeds the default allowance of 3
        self.assertFalse(PC.activate(cs, "ice_man", round_idx=0))
        self.assertEqual(PC.remaining(cs), 0)

    def test_unknown_card_rejected(self):
        self.assertFalse(PC.activate(PC.new_state(), "nope", round_idx=0))


class EffectTests(unittest.TestCase):
    def _rng(self):
        return random.Random(12345)

    def test_double_impact_doubles_capped_at_12(self):
        cs = PC.new_state(); PC.activate(cs, "double_impact", round_idx=0)
        oc, fired, raw = PC.apply(cs, {"type": "run", "runs": 6, "legal": True},
                                  round_idx=0, rng=self._rng())
        self.assertEqual(oc["runs"], 12)         # 6→12, at the cap
        self.assertEqual(raw, 6)
        self.assertIn("double_impact", fired)

    def test_double_impact_on_a_four_is_eight(self):
        cs = PC.new_state(); PC.activate(cs, "double_impact", round_idx=0)
        oc, _, _ = PC.apply(cs, {"type": "run", "runs": 4, "legal": True},
                            round_idx=0, rng=self._rng())
        self.assertEqual(oc["runs"], 8)

    def test_perfect_read_bumps_one_bucket(self):
        cs = PC.new_state(); PC.activate(cs, "perfect_read", round_idx=0)
        oc, fired, raw = PC.apply(cs, {"type": "run", "runs": 2, "legal": True},
                                  round_idx=0, rng=self._rng())
        self.assertEqual(oc["runs"], 4)          # 2→4 (single step)
        self.assertIn("perfect_read", fired)

    def test_extra_life_negates_the_next_wicket_once(self):
        cs = PC.new_state(); PC.activate(cs, "extra_life", round_idx=0)
        oc, fired, _ = PC.apply(cs, {"type": "wicket", "runs": 0, "batter_out": True},
                                round_idx=0, rng=self._rng())
        self.assertEqual(oc["type"], "run")
        self.assertFalse(oc.get("batter_out"))
        self.assertIn("extra_life", fired)
        # Consumed: a second wicket stands.
        oc2, fired2, _ = PC.apply(cs, {"type": "wicket", "runs": 0, "batter_out": True},
                                  round_idx=0, rng=self._rng())
        self.assertEqual(oc2["type"], "wicket")
        self.assertEqual(fired2, [])

    def test_ice_man_saves_only_the_first_wicket_of_its_over(self):
        cs = PC.new_state(); PC.activate(cs, "ice_man", round_idx=1)
        saved, fired, _ = PC.apply(cs, {"type": "wicket", "batter_out": True},
                                   round_idx=1, rng=self._rng())
        self.assertEqual(saved["type"], "run")
        self.assertIn("ice_man", fired)
        # A later wicket in the same over is not saved.
        again, f2, _ = PC.apply(cs, {"type": "wicket", "batter_out": True},
                                round_idx=1, rng=self._rng())
        self.assertEqual(again["type"], "wicket")

    def test_power_surge_can_promote_a_one_to_a_four(self):
        cs = PC.new_state(); PC.activate(cs, "power_surge", round_idx=0)
        # Find a seed where the bounded promotion fires, proving it is reachable
        # and bounded to a four (never beyond).
        promoted = False
        for seed in range(50):
            cs2 = PC.new_state(); PC.activate(cs2, "power_surge", round_idx=0)
            oc, fired, _ = PC.apply(cs2, {"type": "run", "runs": 1, "legal": True},
                                    round_idx=0, rng=random.Random(seed))
            self.assertIn(oc["runs"], (1, 4))     # bounded: only 1 or 4
            if oc["runs"] == 4:
                promoted = True
                self.assertIn("power_surge", fired)
        self.assertTrue(promoted)

    def test_wild_card_is_always_beneficial_and_bounded(self):
        for seed in range(30):
            cs = PC.new_state(); PC.activate(cs, "wild_card", round_idx=0)
            oc, _, raw = PC.apply(cs, {"type": "run", "runs": 2, "legal": True},
                                  round_idx=0, rng=random.Random(seed))
            self.assertGreaterEqual(oc["runs"], raw)   # never worse
            self.assertLessEqual(oc["runs"], PC.DOUBLE_CAP)

    def test_empty_state_leaves_a_standard_outcome_unchanged(self):
        cs = PC.new_state()
        base = {"type": "run", "runs": 3, "legal": True}
        oc, fired, raw = PC.apply(cs, base, round_idx=0, rng=self._rng())
        self.assertEqual(oc["runs"], 3)
        self.assertEqual(fired, [])
        self.assertEqual(raw, 3)


class BattleFlagTests(unittest.TestCase):
    def test_battle_used_any(self):
        self.assertFalse(PC.battle_used_any({"players": [{"name": "a"}]}))
        self.assertFalse(PC.battle_used_any({"players": [{"cards": PC.new_state()}]}))
        used = PC.new_state(); used["used"] = ["double_impact"]
        self.assertTrue(PC.battle_used_any({"players": [{"cards": used}]}))


if __name__ == "__main__":
    unittest.main()
