"""ISPL Phase 6 — what the match-summary card shows for a street match.

The card has no column for the three things street cricket produces — the
nines, the 50-50 swing and the tape-ball overs — so they go in its chip strip.
These tests pin the chips themselves (what they say, and when they say nothing
at all), both engines' adapters into them, and the three drawn glyphs.
"""

import unittest

from services import ispl_rules as R


# ══════════════════════════════════════════════════════════════════════
# The chips
# ══════════════════════════════════════════════════════════════════════

def _state(**over):
    """A finished two-innings ISPL state, overridable key by key."""
    state = {
        "ispl": True,
        "innings": 2,
        "inn1_bat_stats": {"a": {"nines": 2}, "b": {"nines": 1}},
        "inn1_fifty50": {"resolved": True, "adjustment": 13},
        "inn1_tape_overs": [3, 7],
        "bat_stats": {"c": {"nines": 1}},
        "fifty50": {"resolved": True, "adjustment": -8},
        "tape_overs": [4],
    }
    state.update(over)
    return state


def _kinds(chips):
    return [kind for kind, _label, _value in chips]


def _value(chips, kind):
    for k, _label, value in chips:
        if k == kind:
            return value
    return None


def _label(chips, kind):
    for k, label, _value in chips:
        if k == kind:
            return label
    return None


class ChipContentTests(unittest.TestCase):
    """What a street match puts on the card."""

    def test_a_full_match_shows_all_three_chips_in_a_fixed_order(self):
        chips = R.street_summary_chips(_state())
        self.assertEqual(_kinds(chips), ["nine", "fifty50", "tape"])

    def test_nines_are_summed_across_both_innings_and_every_batter(self):
        # 2 + 1 in the first innings, 1 in the second.
        self.assertEqual(_value(R.street_summary_chips(_state()), "nine"), "4 × 9")

    def test_both_innings_swings_are_shown_in_the_order_they_were_bowled(self):
        self.assertEqual(_value(R.street_summary_chips(_state()), "fifty50"),
                         "+13 / -8")

    def test_a_gain_carries_its_plus_sign(self):
        chips = R.street_summary_chips(_state(
            fifty50={"resolved": True, "adjustment": 6}))
        self.assertEqual(_value(chips, "fifty50"), "+13 / +6")

    def test_tape_overs_are_separated_per_innings_not_merged(self):
        # Merged, "3, 7, 4" would read as one innings bowling three tape overs,
        # which the laws do not allow and which is not what happened.
        self.assertEqual(_value(R.street_summary_chips(_state()), "tape"),
                         "3, 7 / 4")

    def test_a_single_tape_over_in_the_whole_match_reads_singular(self):
        chips = R.street_summary_chips(_state(inn1_tape_overs=[], tape_overs=[9]))
        self.assertEqual(_label(chips, "tape"), "Tape over")
        self.assertEqual(_value(chips, "tape"), "9")

    def test_two_tape_overs_in_one_innings_read_plural(self):
        chips = R.street_summary_chips(_state(inn1_tape_overs=[3, 7], tape_overs=[]))
        self.assertEqual(_label(chips, "tape"), "Tape overs")
        self.assertEqual(_value(chips, "tape"), "3, 7")


class ChipAbsenceTests(unittest.TestCase):
    """When the card says nothing — the strip has to stay off other formats."""

    def test_a_match_that_is_not_ispl_gets_no_chips_at_all(self):
        plain = _state()
        plain.pop("ispl")
        self.assertEqual(R.street_summary_chips(plain), [])

    def test_an_ispl_match_where_nothing_street_happened_gets_no_chips(self):
        self.assertEqual(R.street_summary_chips(_state(
            inn1_bat_stats={"a": {"nines": 0}}, bat_stats={"c": {}},
            inn1_fifty50={}, fifty50={},
            inn1_tape_overs=[], tape_overs=[])), [])

    def test_no_nines_drops_only_the_nines_chip(self):
        chips = R.street_summary_chips(_state(
            inn1_bat_stats={"a": {"nines": 0}}, bat_stats={"c": {"nines": 0}}))
        self.assertEqual(_kinds(chips), ["fifty50", "tape"])

    def test_a_challenge_the_innings_never_reached_is_not_a_swing(self):
        # Called for over 8 and all out in the seventh: the 50-50 was never
        # bowled, so there is no swing to show. (An over that was *started* is
        # always settled — see tests/test_ispl_settlement.py.)
        chips = R.street_summary_chips(_state(
            fifty50={"over": 8, "target": 16, "resolved": False}))
        self.assertEqual(_value(chips, "fifty50"), "+13")

    def test_a_zero_swing_is_still_a_swing_and_is_shown(self):
        # A maiden or a single counts as 0 under §59b. It resolved, so the
        # card says so rather than pretending no challenge was made.
        chips = R.street_summary_chips(_state(
            inn1_fifty50={"resolved": True, "adjustment": 0},
            fifty50={"resolved": True, "adjustment": 0}))
        self.assertEqual(_value(chips, "fifty50"), "0 / 0")


class MalformedStateTests(unittest.TestCase):
    """A card must never be the thing that fails."""

    def test_rubbish_in_a_nine_count_is_skipped_not_raised(self):
        chips = R.street_summary_chips(_state(
            inn1_bat_stats={"a": {"nines": "two"}, "b": {"nines": 1},
                            "c": None, "d": {"nines": None}}))
        self.assertEqual(_value(chips, "nine"), "2 × 9")

    def test_a_rubbish_adjustment_reads_as_zero_rather_than_raising(self):
        chips = R.street_summary_chips(_state(
            fifty50={"resolved": True, "adjustment": "lots"}))
        self.assertEqual(_value(chips, "fifty50"), "+13 / 0")

    def test_an_empty_state_is_not_an_ispl_match(self):
        self.assertEqual(R.street_summary_chips({}), [])
        self.assertEqual(R.street_summary_chips(None), [])


class AbandonedInningsTests(unittest.TestCase):
    """A match that never reached the break still has figures worth showing."""

    def test_a_match_stopped_in_the_first_innings_reads_the_live_keys(self):
        chips = R.street_summary_chips({
            "ispl": True, "innings": 1,
            "bat_stats": {"a": {"nines": 2}},
            "fifty50": {"resolved": True, "adjustment": 7},
            "tape_overs": [2]})
        self.assertEqual(_value(chips, "nine"), "2 × 9")
        self.assertEqual(_value(chips, "fifty50"), "+7")
        self.assertEqual(_value(chips, "tape"), "2")

    def test_the_live_keys_are_not_counted_twice_after_the_break(self):
        # end_first_innings archives into inn1_* and resets the live keys. If
        # both were read for innings 1 the nines would double.
        chips = R.street_summary_chips({
            "ispl": True, "innings": 2,
            "inn1_bat_stats": {"a": {"nines": 3}},
            "bat_stats": {},
            "inn1_tape_overs": [1], "tape_overs": []})
        self.assertEqual(_value(chips, "nine"), "3 × 9")


# ══════════════════════════════════════════════════════════════════════
# The two engines' adapters
# ══════════════════════════════════════════════════════════════════════

class SimAdapterTests(unittest.TestCase):
    """``/sim`` keeps its street figures in a different shape to the handler."""

    def _inn(self, nines, adjustment, tape):
        return {"bat_stats": {1: {"nines": nines}},
                "street": {"fifty50": {"resolved": True,
                                       "adjustment": adjustment},
                           "tape_overs": list(tape)}}

    def test_a_sim_innings_pair_produces_the_same_three_chips(self):
        chips = R.sim_street_chips(self._inn(2, 9, [2]), self._inn(1, -7, [5, 6]))
        self.assertEqual(_kinds(chips), ["nine", "fifty50", "tape"])
        self.assertEqual(_value(chips, "nine"), "3 × 9")
        self.assertEqual(_value(chips, "fifty50"), "+9 / -7")
        self.assertEqual(_value(chips, "tape"), "2 / 5, 6")

    def test_an_innings_with_no_street_block_is_not_an_ispl_innings(self):
        # Every other format's sim innings has no "street" key at all, so the
        # caller never has to ask what format it was.
        self.assertEqual(R.sim_street_chips({"bat_stats": {1: {"runs": 40}}},
                                            {"bat_stats": {}}), [])

    def test_no_innings_at_all_is_handled(self):
        self.assertEqual(R.sim_street_chips(), [])
        self.assertEqual(R.sim_street_chips(None, None), [])


class StreetChipsDirectTests(unittest.TestCase):
    """The shared builder takes batters as a dict or a plain sequence."""

    def test_a_plain_sequence_of_batter_stats_works(self):
        chips = R.street_chips([([{"nines": 1}, {"nines": 2}], {}, [])])
        self.assertEqual(_value(chips, "nine"), "3 × 9")

    def test_a_dict_of_batter_stats_works(self):
        chips = R.street_chips([({"x": {"nines": 1}, "y": {"nines": 2}}, {}, [])])
        self.assertEqual(_value(chips, "nine"), "3 × 9")


# ══════════════════════════════════════════════════════════════════════
# The drawn glyphs
# ══════════════════════════════════════════════════════════════════════

class GlyphTests(unittest.TestCase):
    """Each chip's icon is drawn from primitives — the bundled faces have no
    emoji, so a street glyph has to be built the way the trophy is."""

    def _draw(self, kind):
        from PIL import Image, ImageDraw
        from services import match_summary_card as MSC
        img = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
        MSC._draw_glyph(ImageDraw.Draw(img), kind, 30, 30)
        return img.tobytes()

    def test_every_street_glyph_draws_something(self):
        blank = self._draw("nothing-is-drawn-for-this")
        for kind in ("nine", "tape", "fifty50"):
            with self.subTest(kind=kind):
                self.assertNotEqual(self._draw(kind), blank,
                                    f"{kind} drew the fallback dot")

    def test_the_three_street_glyphs_are_distinguishable_from_each_other(self):
        drawn = {kind: self._draw(kind) for kind in ("nine", "tape", "fifty50")}
        self.assertEqual(len(set(drawn.values())), 3)

    def test_the_existing_glyphs_are_untouched(self):
        # The street kinds were added beside these, not in place of them.
        blank = self._draw("nothing-is-drawn-for-this")
        for kind in ("venue", "pitch", "weather", "ball", "toss"):
            with self.subTest(kind=kind):
                self.assertNotEqual(self._draw(kind), blank)


# ══════════════════════════════════════════════════════════════════════
# End to end
# ══════════════════════════════════════════════════════════════════════

class CardRenderTests(unittest.TestCase):

    def _render(self, chips):
        from services.match_summary_card import generate_match_summary
        return generate_match_summary(
            inn1_team="Mumbai Gullies", inn1_runs=121, inn1_wickets=5,
            inn1_overs="10.0", inn2_team="Chennai Streets", inn2_runs=114,
            inn2_wickets=8, inn2_overs="10.0", winner_name="Mumbai Gullies",
            win_margin_text="won by 7 runs", overs_total=10,
            potm_name="Street Kid", potm_stats="58 (24)",
            potm_team="Mumbai Gullies", conditions=chips)

    def test_a_street_card_renders_with_its_chips(self):
        png = self._render(R.street_summary_chips(_state()))
        self.assertIsNotNone(png)
        self.assertGreater(len(png), 1000)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")

    def test_the_strip_makes_the_card_taller_than_one_without_it(self):
        from PIL import Image
        import io
        with_chips = Image.open(io.BytesIO(self._render(
            R.street_summary_chips(_state()))))
        without = Image.open(io.BytesIO(self._render(None)))
        self.assertGreater(with_chips.height, without.height)
        self.assertEqual(with_chips.width, without.width)


class PayloadWiringTests(unittest.TestCase):
    """The handler's payload only grows a strip for a street match."""

    def test_the_payload_builder_asks_ispl_rules_for_the_chips(self):
        import inspect
        from handlers import cipl_play
        source = inspect.getsource(cipl_play.cipl_summary_payload)
        self.assertIn("street_summary_chips(state)", source)
        self.assertIn('payload["conditions"] = street_chips', source)

    def test_the_sim_passes_its_own_innings_to_its_own_adapter(self):
        import inspect
        from services import sim_match
        source = inspect.getsource(sim_match.render_match_summary_image)
        self.assertIn("sim_street_chips(i1, i2)", source)


if __name__ == "__main__":
    unittest.main()
