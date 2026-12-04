"""Bulk base-price recalculation and rating-band validation.

What is pinned here:

  • **Editing the ladder never moves a lot by itself.** Repricing an existing
    pool is an explicit, admin-driven action (`recalculate_queued_base_prices`),
    never a side effect of saving bands.
  • **Every rating 1–100 prices the way the CMU Season 6 ladder says**, and the
    reported-bug ratings (86, 87, 88, 90, 91) in particular.
  • **The recalc only touches queued auction lots.** Sold, unsold, on-block,
    bid-on, retained/drafted and hand-overridden lots are preserved; ids, sets,
    lot numbers and versions are never touched.
  • **It is atomic and reserve-safe**: a recalc that would strand a franchise's
    minimum squad is refused whole, leaving every price as it was.
  • **One season's recalc never reaches another season's lots.**
  • **The validator reports the exact ratings** that are uncovered, overlapping
    or duplicated — not a generic "there are gaps".
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_auction_bidding import (  # noqa: E402,F401  (module fixtures)
    ALICE, BOB, NOW, AuctionCase, setUpModule, tearDownModule)


# The CMU Season 6 ladder from the proposal, in lakh. Highest band first.
CMU_S6 = [
    {"min_rating": 97, "max_rating": None, "base_lakh": 400},
    {"min_rating": 94, "max_rating": 96, "base_lakh": 300},
    {"min_rating": 91, "max_rating": 93, "base_lakh": 200},
    {"min_rating": 90, "max_rating": 90, "base_lakh": 150},
    {"min_rating": 87, "max_rating": 89, "base_lakh": 100},
    {"min_rating": 84, "max_rating": 86, "base_lakh": 75},
    {"min_rating": 82, "max_rating": 83, "base_lakh": 50},
    {"min_rating": 1, "max_rating": 81, "base_lakh": 20},
]


def expected_cmu_lakh(rating):
    """What the CMU S6 ladder should charge for a rating — independent of code."""
    if rating >= 97:
        return 400
    if 94 <= rating <= 96:
        return 300
    if 91 <= rating <= 93:
        return 200
    if rating == 90:
        return 150
    if 87 <= rating <= 89:
        return 100
    if 84 <= rating <= 86:
        return 75
    if 82 <= rating <= 83:
        return 50
    return 20


class BasePriceCase(AuctionCase):
    """An auction with the CMU S6 ladder and a few hand-made pool players."""

    def set_ladder(self, rules):
        self.season.base_price_rules_json = json.dumps(rules)
        self.session.commit()

    def add_player(self, name, rating, **kwargs):
        from models import Player
        defaults = dict(category="Batsman", country="India", version="Base",
                        bat_hand="Right", bowl_hand="Right",
                        bowl_style="Medium Pacer", bat_rating=rating,
                        bowl_rating=max(0, rating - 10), is_active=True)
        defaults.update(kwargs)
        player = Player(name=name, rating=rating, **defaults)
        self.session.add(player)
        self.session.flush()
        return player

    def pooled(self, name):
        from models import AuctionLot
        return (self.session.query(AuctionLot)
                .filter(AuctionLot.season_id == self.season.id,
                        AuctionLot.name == name).first())


class BoundaryPricingTests(BasePriceCase):

    def test_every_rating_1_to_100_prices_to_the_ladder(self):
        self.set_ladder(CMU_S6)
        for rating in range(1, 101):
            self.assertEqual(
                expected_cmu_lakh(rating),
                self.A.base_price_for(self.season, rating),
                f"rating {rating} priced wrong")

    def test_the_reported_bug_ratings(self):
        self.set_ladder(CMU_S6)
        price = lambda r: self.A.base_price_for(self.season, r)
        self.assertEqual(75, price(86))     # ₹75 L
        self.assertEqual(100, price(87))    # ₹1 Cr
        self.assertEqual(100, price(88))    # ₹1 Cr
        self.assertEqual(150, price(90))    # ₹1.5 Cr
        self.assertEqual(200, price(91))    # ₹2 Cr


class RecalculationTests(BasePriceCase):

    def _build_stale_pool(self):
        """Two mid-rated players built under the DEFAULT ladder → ₹20 L each.

        This is the reported bug exactly: an 87 and an 86 come out of the pool
        builder at the floor because the default ladder has no band for them.
        """
        self.shreyas = self.add_player("Shreyas Iyer", 87)
        self.abhishek = self.add_player("Abhishek Sharma", 86)
        self.A.add_players_to_pool(self.session, self.season,
                                   [self.shreyas, self.abhishek])
        self.session.commit()

    def test_default_ladder_leaves_mid_ratings_at_the_floor(self):
        self._build_stale_pool()
        self.assertEqual(20, self.pooled("Shreyas Iyer").base_price_lakh)
        self.assertEqual(20, self.pooled("Abhishek Sharma").base_price_lakh)

    def test_preview_reports_changes_without_touching_anything(self):
        self._build_stale_pool()
        self.set_ladder(CMU_S6)
        report = self.A.recalculate_queued_base_prices(self.session, self.season,
                                                        apply=False)
        self.assertEqual(2, report["updated"])
        self.assertFalse(report["applied"])
        # Nothing was written.
        self.assertEqual(20, self.pooled("Shreyas Iyer").base_price_lakh)
        names = {c["name"]: (c["old_lakh"], c["new_lakh"])
                 for c in report["updates"]}
        self.assertEqual((20, 100), names["Shreyas Iyer"])
        self.assertEqual((20, 75), names["Abhishek Sharma"])

    def test_apply_reprices_queued_lots(self):
        self._build_stale_pool()
        self.set_ladder(CMU_S6)
        report = self.A.recalculate_queued_base_prices(self.session, self.season,
                                                        apply=True)
        self.session.commit()
        self.assertTrue(report["applied"])
        self.assertEqual(100, self.pooled("Shreyas Iyer").base_price_lakh)
        self.assertEqual(75, self.pooled("Abhishek Sharma").base_price_lakh)

    def test_ids_sets_lot_numbers_and_versions_survive(self):
        self.shreyas = self.add_player("Shreyas Iyer", 87, version="Icon")
        self.A.add_players_to_pool(self.session, self.season, [self.shreyas],
                                   set_name="Marquee")
        self.session.commit()
        before = self.pooled("Shreyas Iyer")
        snapshot = (before.id, before.player_id, before.lot_no,
                    before.set_name, before.version)
        self.set_ladder(CMU_S6)
        self.A.recalculate_queued_base_prices(self.session, self.season,
                                              apply=True)
        self.session.commit()
        after = self.pooled("Shreyas Iyer")
        self.assertEqual(snapshot, (after.id, after.player_id, after.lot_no,
                                    after.set_name, after.version))
        self.assertEqual(100, after.base_price_lakh)

    def test_repeating_a_recalc_changes_nothing_the_second_time(self):
        self._build_stale_pool()
        self.set_ladder(CMU_S6)
        first = self.A.recalculate_queued_base_prices(self.session, self.season,
                                                      apply=True)
        self.session.commit()
        self.assertEqual(2, first["updated"])
        second = self.A.recalculate_queued_base_prices(self.session, self.season,
                                                       apply=True)
        self.session.commit()
        self.assertEqual(0, second["updated"])
        self.assertFalse(second["applied"])

    def test_an_audit_event_records_the_recalc(self):
        self._build_stale_pool()
        self.set_ladder(CMU_S6)
        self.A.recalculate_queued_base_prices(self.session, self.season,
                                              apply=True, by_tg_id=ALICE)
        self.session.commit()
        history = self.A.base_price_recalc_history(self.session, self.season.id)
        self.assertEqual(1, len(history))
        detail = json.loads(history[0].detail_json)
        self.assertEqual(2, detail["updated"])
        self.assertEqual(ALICE, history[0].by_tg_id)


class ProtectionTests(BasePriceCase):

    def setUp(self):
        super().setUp()
        # A spread of players so each protected state has a real lot.
        self.q1 = self.add_player("Queued One", 87)
        self.q2 = self.add_player("Queued Two", 86)
        self.sold = self.add_player("Sold Star", 90)
        self.unsold = self.add_player("Unsold Soul", 88)
        self.bid = self.add_player("Bid On", 92)
        self.retained = self.add_player("Retained Hero", 95)
        self.override = self.add_player("Override Case", 87)
        self.A.add_players_to_pool(self.session, self.season, [
            self.q1, self.q2, self.sold, self.unsold, self.bid,
            self.retained, self.override])
        self.session.commit()
        # Force the protected states directly.
        self.pooled("Sold Star").status = self.A.LOT_SOLD
        self.pooled("Unsold Soul").status = self.A.LOT_UNSOLD
        self.pooled("Bid On").current_bid_lakh = 50
        r = self.pooled("Retained Hero")
        r.status = self.A.LOT_SOLD
        r.acquisition = self.A.ACQ_RETAINED
        self.session.commit()
        # A hand-set override on a queued lot.
        self.A.set_base_price(self.session, self.season,
                              self.pooled("Override Case"), 300)
        self.session.commit()
        self.set_ladder(CMU_S6)

    def _price(self, name):
        return self.pooled(name).base_price_lakh

    def test_only_queued_auction_lots_move(self):
        before = {n: self._price(n) for n in (
            "Sold Star", "Unsold Soul", "Bid On", "Retained Hero",
            "Override Case")}
        report = self.A.recalculate_queued_base_prices(self.session, self.season,
                                                       apply=True)
        self.session.commit()
        # The two plain queued lots were re-priced.
        self.assertEqual(100, self._price("Queued One"))
        self.assertEqual(75, self._price("Queued Two"))
        # Everything protected is untouched.
        for name, price in before.items():
            self.assertEqual(price, self._price(name), f"{name} moved")
        self.assertEqual(2, report["updated"])
        self.assertEqual(1, report["overrides"])
        # sold + unsold + bid-on + retained = 4 protected.
        self.assertEqual(4, report["protected"])

    def test_override_is_repriced_only_when_included(self):
        report = self.A.recalculate_queued_base_prices(
            self.session, self.season, apply=True, include_overrides=True)
        self.session.commit()
        self.assertEqual(100, self._price("Override Case"))   # 300 → 100
        self.assertEqual(0, report["overrides"])
        self.assertFalse(self.pooled("Override Case").base_price_overridden,
                         "re-pricing clears the override flag")


class ReserveIntegrityTests(AuctionCase):
    """A recalc that would strand a minimum squad is refused whole."""

    purse_lakh = 100          # ₹1 Cr — deliberately tiny
    min_squad = 2

    def set_ladder(self, rules):
        self.season.base_price_rules_json = json.dumps(rules)
        self.session.commit()

    def add_player(self, name, rating):
        from models import Player
        p = Player(name=name, rating=rating, category="Batsman",
                   country="India", version="Base", bat_hand="Right",
                   bowl_hand="Right", bowl_style="Medium Pacer",
                   bat_rating=rating, bowl_rating=0, is_active=True)
        self.session.add(p)
        self.session.flush()
        return p

    def test_a_recalc_that_breaks_squad_completion_is_rejected(self):
        from models import AuctionLot
        self.set_ladder([{"min_rating": 0, "max_rating": None, "base_lakh": 20}])
        players = [self.add_player(f"Cheap {i}", 90) for i in range(2)]
        self.A.add_players_to_pool(self.session, self.season, players)
        self.session.commit()
        # Floor 20, reserve 2*20=40 ≤ 100 purse: fine so far.
        self.assertEqual(20, self.season.min_base_price_lakh)
        # Now a ladder that makes every queued lot ₹60 L: reserve 2*60=120 > 100.
        self.set_ladder([{"min_rating": 0, "max_rating": None, "base_lakh": 60}])
        with self.assertRaises(self.A.AuctionError) as caught:
            self.A.recalculate_queued_base_prices(self.session, self.season,
                                                  apply=True)
        self.assertIn("minimum squad", str(caught.exception))
        self.session.rollback()
        # Nothing was committed: the prices are still the built-in ₹20 L.
        rows = (self.session.query(AuctionLot)
                .filter(AuctionLot.season_id == self.season.id).all())
        self.assertTrue(all(r.base_price_lakh == 20 for r in rows))

    def test_live_auction_refuses_a_bulk_recalc(self):
        self.set_ladder([{"min_rating": 0, "max_rating": None, "base_lakh": 20}])
        players = [self.add_player(f"P{i}", 90) for i in range(3)]
        self.A.add_players_to_pool(self.session, self.season, players)
        self.session.commit()
        self.A.start(self.session, self.season, now=NOW)
        self.session.commit()
        with self.assertRaises(self.A.AuctionError) as caught:
            self.A.recalculate_queued_base_prices(self.session, self.season,
                                                  apply=True)
        self.assertIn("setup or", str(caught.exception).lower())


class SeasonIsolationTests(BasePriceCase):

    def test_a_recalc_never_reaches_another_season(self):
        from models import AuctionLot
        # This season: a stale 87 that the recalc will fix.
        mine = self.add_player("Mine 87", 87)
        self.A.add_players_to_pool(self.session, self.season, [mine])
        self.session.commit()
        self.set_ladder(CMU_S6)

        # A second, independent season with its own 87 built at ₹20 L.
        other = self.A.create_season(self.session, "Other Season",
                                     min_squad_size=2, max_squad_size=5,
                                     max_overseas=8, opening_purse_lakh=10_000,
                                     bid_gap_seconds=0)
        self.A.bind_chat(self.session, other, -999_123)
        theirs = self.add_player("Theirs 87", 87)
        self.A.add_players_to_pool(self.session, other, [theirs])
        self.session.commit()
        theirs_lot_id = (self.session.query(AuctionLot)
                         .filter(AuctionLot.season_id == other.id).first()).id

        self.A.recalculate_queued_base_prices(self.session, self.season,
                                              apply=True)
        self.session.commit()

        self.assertEqual(100, self.pooled("Mine 87").base_price_lakh)
        other_lot = (self.session.query(AuctionLot)
                     .filter(AuctionLot.id == theirs_lot_id).first())
        self.assertEqual(20, other_lot.base_price_lakh,
                         "the other season's lot must be untouched")


class ValidationTests(unittest.TestCase):
    """Pure validation of the rating ladder — no database needed."""

    def setUp(self):
        from services import auction_service as A
        self.A = A

    def test_a_clean_contiguous_ladder_is_covered_and_ok(self):
        report = self.A.validate_base_price_rules(CMU_S6)
        self.assertTrue(report["ok"])
        self.assertTrue(report["covered"])
        self.assertEqual([], report["issues"])

    def test_a_gap_names_the_exact_ratings_but_does_not_block(self):
        rules = [{"min_rating": 50, "max_rating": None, "base_lakh": 100}]
        report = self.A.validate_base_price_rules(rules)
        self.assertTrue(report["ok"])          # gaps warn, never block
        self.assertFalse(report["covered"])
        self.assertEqual([(1, 49)], report["gaps"])
        gap = next(i for i in report["issues"] if i["type"] == "gap")
        self.assertIn("49-1", gap["message"])

    def test_an_overlap_is_reported_with_the_exact_rating_and_blocks(self):
        rules = [
            {"min_rating": 90, "max_rating": None, "base_lakh": 200},
            {"min_rating": 1, "max_rating": 91, "base_lakh": 50},
        ]
        report = self.A.validate_base_price_rules(rules)
        self.assertFalse(report["ok"])
        overlap = next(i for i in report["issues"] if i["type"] == "overlap")
        self.assertIn(91, overlap["ratings"])

    def test_duplicate_bands_block_and_name_the_band(self):
        rules = [
            {"min_rating": 87, "max_rating": 88, "base_lakh": 100},
            {"min_rating": 87, "max_rating": 88, "base_lakh": 90},
            {"min_rating": 1, "max_rating": 86, "base_lakh": 20},
            {"min_rating": 89, "max_rating": None, "base_lakh": 300},
        ]
        report = self.A.validate_base_price_rules(rules)
        self.assertFalse(report["ok"])
        dup = next(i for i in report["issues"] if i["type"] == "duplicate")
        self.assertIn("88-87", dup["message"])

    def test_zero_or_negative_price_blocks(self):
        rules = [{"min_rating": 1, "max_rating": None, "base_lakh": 0}]
        report = self.A.validate_base_price_rules(rules)
        self.assertFalse(report["ok"])
        self.assertTrue(any(i["type"] == "non_positive_price"
                            for i in report["issues"]))

    def test_an_out_of_range_rating_blocks(self):
        rules = [{"min_rating": 1, "max_rating": 150, "base_lakh": 20}]
        report = self.A.validate_base_price_rules(rules)
        self.assertFalse(report["ok"])
        self.assertTrue(any(i["type"] == "invalid_rating"
                            for i in report["issues"]))


if __name__ == "__main__":
    unittest.main()
