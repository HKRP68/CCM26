"""HitFest 2.0 — Topic 34 random battle conditions (pure, no Telegram/DB).

Covers the condition registry invariants, the controlled-vs-casual draw, the
bounded boundary reference, the effect bundle and the bowler-bias pool filter.
Fairness (one shared schedule per round) and persistence (no reroll) are proven
by the DB lifecycle suite.
"""
import unittest

from services import hitfest_conditions as C


class RegistryTests(unittest.TestCase):
    def test_eight_conditions_all_present(self):
        self.assertEqual(len(C.CONDITIONS), 8)
        for key in ("highway", "pocket_stadium", "under_the_lights", "pace_assault",
                    "spin_attack", "yorker_challenge", "full_toss_festival",
                    "nightmare_over"):
            self.assertIn(key, C.CONDITIONS)
            self.assertTrue(C.label(key))
            self.assertTrue(C.blurb(key))

    def test_ranked_safe_excludes_the_two_asymmetric_conditions(self):
        self.assertNotIn("nightmare_over", C.RANKED_SAFE)
        self.assertNotIn("full_toss_festival", C.RANKED_SAFE)
        # The other six are ranked-safe.
        self.assertEqual(set(C.RANKED_SAFE),
                         {"highway", "pocket_stadium", "under_the_lights",
                          "pace_assault", "spin_attack", "yorker_challenge"})
        self.assertFalse(C.ranked_safe("nightmare_over"))
        self.assertTrue(C.ranked_safe("highway"))

    def test_every_condition_pitch_is_a_known_surface(self):
        from engine import pitch_registry
        for key, d in C.CONDITIONS.items():
            self.assertTrue(pitch_registry.is_known(d["pitch"]),
                            f"{key} has unknown pitch {d['pitch']!r}")


class BoundaryReferenceTests(unittest.TestCase):
    def test_reference_is_always_within_the_safe_band(self):
        for key in C.CONDITIONS:
            ref = C.boundary_reference(key)
            self.assertGreaterEqual(ref, C.BOUNDARY_MIN)
            self.assertLessEqual(ref, C.BOUNDARY_MAX)

    def test_unknown_and_none_use_the_arcade_default(self):
        self.assertEqual(C.boundary_reference(None), C.BOUNDARY_DEFAULT)
        self.assertEqual(C.boundary_reference("not_a_condition"), C.BOUNDARY_DEFAULT)

    def test_batting_friendly_raises_and_bowling_friendly_lowers(self):
        self.assertGreater(C.boundary_reference("full_toss_festival"), C.BOUNDARY_DEFAULT)
        self.assertLess(C.boundary_reference("nightmare_over"), C.BOUNDARY_DEFAULT)


class ChooseTests(unittest.TestCase):
    def test_ranked_is_deterministic_and_always_ranked_safe(self):
        for seed in range(20):
            k1 = C.choose(None, ranked=True, seed=seed)
            k2 = C.choose(None, ranked=True, seed=seed)
            self.assertEqual(k1, k2)                 # reproducible
            self.assertIn(k1, C.RANKED_SAFE)         # controlled subset

    def test_ranked_ignores_a_hand_picked_asymmetric_condition(self):
        # A manager cannot force a favourable/unfair ranked condition.
        picked = C.choose("full_toss_festival", ranked=True, seed=3)
        self.assertIn(picked, C.RANKED_SAFE)
        self.assertNotEqual(picked, "full_toss_festival")

    def test_casual_honours_an_explicit_valid_pick(self):
        self.assertEqual(C.choose("nightmare_over", ranked=False, seed=1), "nightmare_over")
        self.assertEqual(C.choose("highway", ranked=False, seed=99), "highway")

    def test_casual_random_is_deterministic_and_can_reach_all_eight(self):
        self.assertEqual(C.choose(None, ranked=False, seed=5),
                         C.choose("random", ranked=False, seed=5))
        seen = {C.choose(None, ranked=False, seed=s) for s in range(400)}
        self.assertEqual(seen, set(C.CONDITIONS))    # every condition reachable


class EffectsTests(unittest.TestCase):
    def test_effects_bundle_is_bounded_and_complete(self):
        for key in C.CONDITIONS:
            eff = C.effects(key)
            self.assertIn(eff["pitch"], (None,) + tuple(
                d["pitch"] for d in C.CONDITIONS.values()))
            self.assertIn(eff["bowler_bias"], (None, "pace", "spin", "death"))
            self.assertGreaterEqual(eff["boundary_reference"], C.BOUNDARY_MIN)
            self.assertLessEqual(eff["boundary_reference"], C.BOUNDARY_MAX)
            self.assertGreaterEqual(eff["length_p"], 0.0)
            self.assertLessEqual(eff["length_p"], 1.0)

    def test_none_is_an_empty_effect(self):
        eff = C.effects(None)
        self.assertIsNone(eff["pitch"])
        self.assertIsNone(eff["bowler_bias"])
        self.assertEqual(eff["boundary_reference"], C.BOUNDARY_DEFAULT)


class BowlerBiasPoolTests(unittest.TestCase):
    def _pool(self):
        # Minimal fake 92+ cards: two seamers (one accurate/varied = death), one
        # spinner. _bias_pool only reads bowl_style + attrs.
        return [
            dict(pid=1, bowl_style="Fast Bowler", attrs=dict(accuracy=90, variation=88)),
            dict(pid=2, bowl_style="Medium Pacer", attrs=dict(accuracy=40, variation=42)),
            dict(pid=3, bowl_style="Off Spinner", attrs=dict(accuracy=70, variation=70)),
        ]

    def test_pace_and_spin_filters(self):
        from services import hitfest_players as P
        pool = self._pool()
        pace = P._bias_pool(pool, "pace")
        spin = P._bias_pool(pool, "spin")
        self.assertEqual({c["pid"] for c in pace}, {1, 2})
        self.assertEqual({c["pid"] for c in spin}, {3})

    def test_death_prefers_the_most_accurate_seamer(self):
        from services import hitfest_players as P
        death = P._bias_pool(self._pool(), "death")
        self.assertTrue(death)
        self.assertEqual(death[0]["pid"], 1)      # highest accuracy+variation seamer
        self.assertTrue(all(c["bowl_style"] != "Off Spinner" for c in death))

    def test_no_bias_returns_the_pool(self):
        from services import hitfest_players as P
        pool = self._pool()
        self.assertEqual(P._bias_pool(pool, None), pool)


if __name__ == "__main__":
    unittest.main()
