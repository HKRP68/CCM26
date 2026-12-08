import unittest

from engine.death_rotation import active, redistribute


class DeathRotationTests(unittest.TestCase):
    def test_only_full_t20_overs_16_to_20(self):
        for over in range(21):
            self.assertEqual(active(over, "T20", 120), 15 <= over <= 19)
        for fmt, balls in (("T20", 90), ("The100", 100), ("ODI", 300),
                           ("ListA", 300), ("Test", 120), ("T10", 60)):
            self.assertFalse(active(15, fmt, balls))

    def test_protected_drama_is_exempt(self):
        for over in range(15, 20):
            self.assertTrue(active(over, "T20", 120))
            self.assertFalse(active(over, "T20", 120, protected=True))

    def test_mass_and_boundaries_preserved(self):
        for scale in (0.01, 1, 100):
            before = {k: v * scale for k, v in dict(Dot=24, Single=30,
                Double=12, Three=2, Four=18, Six=7, Wicket=5, Extras=2).items()}
            after = redistribute(before)
            self.assertAlmostEqual(after["Dot"], before["Dot"] * .60)
            self.assertAlmostEqual(after["Single"], before["Single"] + before["Dot"] * .32)
            self.assertAlmostEqual(after["Double"], before["Double"] + before["Dot"] * .08)
            self.assertAlmostEqual(sum(after.values()), sum(before.values()))
            for k in ("Four", "Six", "Three", "Wicket", "Extras"):
                self.assertEqual(after[k], before[k])
                self.assertAlmostEqual(after[k] / sum(after.values()), before[k] / sum(before.values()))
            self.assertEqual(before["Dot"], 24 * scale)

    def test_interactive_keys_and_no_dots(self):
        before = {"dot": 20, "1": 30, "2": 10, "4": 20, "6": 20}
        after = redistribute(before, dot="dot", single="1", double="2")
        for k, v in {"dot": 12, "1": 36.4, "2": 11.6, "4": 20, "6": 20}.items():
            self.assertAlmostEqual(after[k], v)
        self.assertEqual(redistribute({"Dot": 0, "Four": 1}), {"Dot": 0, "Four": 1})

    def test_standalone_rotation_buckets_keep_ordinary_shots_unchanged(self):
        before = {"Dot": 20, "Single": 30, "Double": 10, "Four": 20, "Six": 20}
        after = redistribute(before, single="RotationSingle", double="RotationDouble")
        for k, v in {**before, "Dot": 12, "RotationSingle": 6.4, "RotationDouble": 1.6}.items():
            self.assertAlmostEqual(after[k], v)
        self.assertAlmostEqual(sum(after.values()), sum(before.values()))
