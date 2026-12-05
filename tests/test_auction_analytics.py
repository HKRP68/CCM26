"""services.auction_analytics — spend & records from the logs (Phase 5).

These pin what the spec is strict about:

* **No duplicate state.** Every number is read straight from the auction's own
  records — the persisted purse columns, sold ``AuctionLot`` rows and the
  ``AuctionBid`` log — never reconstructed into a second store.
* **Gated.** Both surfaces are behind ``intel_enabled(season, "analytics")`` —
  off by default, force-disabled by the global master switch, and enabling it
  never enables another module.
* **Never fabricates.** Before anything sells the cards say so plainly; void
  bids never count toward "most contested".

Self-contained in-memory SQLite, like ``tests/test_auction_dashboard.py``.
"""

import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models import (AuctionBid, AuctionFranchise, AuctionLot, AuctionSeason,
                    Player, User)
from services import auction_analytics as AN
from services import auction_service as A


_HANDS = {"bat_hand": "Right", "bowl_hand": "Right", "bowl_style": "Medium"}


def _player(db, name, rating, role="Batsman"):
    p = Player(name=name, version="Base", rating=rating, category=role,
               country="India", is_active=True, **_HANDS)
    db.add(p)
    db.flush()
    return p


class AnalyticsBase(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.close = lambda: None

        self.season = AuctionSeason(
            name="Records Season", status=A.STATUS_LIVE,
            opening_purse_lakh=1000, min_squad_size=5, max_squad_size=12,
            min_base_price_lakh=10, max_overseas=4)
        self.db.add(self.season)
        self.db.flush()

        # Two franchises with different spends (total − remaining).
        self.mumbai = AuctionFranchise(
            season_id=self.season.id, name="Mumbai", owner_tg_id=7001,
            purse_total_lakh=1000, purse_remaining_lakh=400, squad_size=3)
        self.chennai = AuctionFranchise(
            season_id=self.season.id, name="Chennai", owner_tg_id=7002,
            purse_total_lakh=1000, purse_remaining_lakh=750, squad_size=2)
        self.db.add_all([self.mumbai, self.chennai])
        self.db.flush()

        self._next_lot = 1

    def _sell(self, name, price, rating, role, franchise, *, overseas=False):
        p = _player(self.db, name, rating, role)
        lot = AuctionLot(
            season_id=self.season.id, name=name, player_id=p.id,
            lot_no=self._next_lot, status=A.LOT_SOLD, sold_to_id=franchise.id,
            rating=rating, category=role, is_overseas=overseas,
            sold_price_lakh=price)
        self._next_lot += 1
        self.db.add(lot)
        self.db.flush()
        return lot

    def _bid(self, lot, franchise, amount, *, void=False):
        self.db.add(AuctionBid(
            season_id=self.season.id, lot_id=lot.id, franchise_id=franchise.id,
            amount_lakh=amount, by_tg_id=franchise.owner_tg_id, source="test",
            is_void=void))
        self.db.flush()


# ──────────────────────────────────────────────────────────────────────
# Gate
# ──────────────────────────────────────────────────────────────────────

class GateTests(AnalyticsBase):
    def test_analytics_is_off_by_default(self):
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertFalse(A.intel_enabled(self.season, "analytics"))

    def test_enabling_analytics_never_enables_another_module(self):
        A.set_intel_flags(self.db, self.season, {"analytics": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertTrue(A.intel_enabled(self.season, "analytics"))
            for module in A.INTEL_MODULES:
                if module != "analytics":
                    self.assertFalse(A.intel_enabled(self.season, module), module)

    def test_master_switch_off_force_disables_analytics(self):
        A.set_intel_flags(self.db, self.season, {"analytics": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=False):
            self.assertFalse(A.intel_enabled(self.season, "analytics"))


# ──────────────────────────────────────────────────────────────────────
# Reads
# ──────────────────────────────────────────────────────────────────────

class SpendTests(AnalyticsBase):
    def test_spend_leaderboard_reads_the_persisted_purse_biggest_first(self):
        board = AN.spend_leaderboard(self.db, self.season)
        self.assertEqual([r["name"] for r in board], ["Mumbai", "Chennai"])
        self.assertEqual(board[0]["spent"], 600)      # 1000 − 400
        self.assertEqual(board[0]["remaining"], 400)
        self.assertEqual(board[1]["spent"], 250)      # 1000 − 750


class MostExpensiveTests(AnalyticsBase):
    def test_priciest_buys_sorted_descending(self):
        self._sell("Cheap", 50, 70, "Batsman", self.chennai)
        self._sell("Dear", 500, 92, "Batsman", self.mumbai)
        self._sell("Mid", 200, 85, "Bowler", self.chennai)
        dear = AN.most_expensive(self.db, self.season)
        self.assertEqual([r["name"] for r in dear], ["Dear", "Mid", "Cheap"])
        self.assertEqual(dear[0]["price"], 500)
        self.assertEqual(dear[0]["franchise"], "Mumbai")


class PriceByRoleTests(AnalyticsBase):
    def test_price_by_role_counts_total_and_average(self):
        self._sell("Bat A", 100, 80, "Batsman", self.mumbai)
        self._sell("Bat B", 300, 85, "Batsman", self.mumbai)
        self._sell("Bowl A", 400, 88, "Bowler", self.chennai)
        rows = {r["role"]: r for r in AN.price_by_role(self.db, self.season)}
        self.assertEqual(rows["Batsman"]["count"], 2)
        self.assertEqual(rows["Batsman"]["total"], 400)
        self.assertEqual(rows["Batsman"]["avg"], 200)
        self.assertEqual(rows["Bowler"]["avg"], 400)
        # Dearest average first.
        order = [r["role"] for r in AN.price_by_role(self.db, self.season)]
        self.assertEqual(order[0], "Bowler")


class BargainsTests(AnalyticsBase):
    def test_best_value_is_rating_per_lakh(self):
        self._sell("Steal", 50, 90, "Batsman", self.mumbai)      # 1.8 /lakh
        self._sell("Fair", 200, 90, "Batsman", self.chennai)     # 0.45
        value = AN.bargains(self.db, self.season)
        self.assertEqual(value[0]["name"], "Steal")
        self.assertGreater(value[0]["value"], value[1]["value"])

    def test_free_buys_are_skipped(self):
        # A free buy (price 0, e.g. a retention) would divide by zero, so it
        # has no value score and is skipped — never an invented number.
        self._sell("Free", 0, 85, "Batsman", self.chennai)
        self.assertEqual(AN.bargains(self.db, self.season), [])


class MostContestedTests(AnalyticsBase):
    def test_bid_counts_exclude_void_and_sort_hottest_first(self):
        hot = self._sell("Hot", 300, 88, "Batsman", self.mumbai)
        quiet = self._sell("Quiet", 100, 80, "Bowler", self.chennai)
        # Hot: 3 live bids + 1 void (the void must not count).
        for amt in (100, 200, 300):
            self._bid(hot, self.mumbai, amt)
        self._bid(hot, self.chennai, 310, void=True)
        # Quiet: 1 live bid.
        self._bid(quiet, self.chennai, 100)
        contested = AN.most_contested(self.db, self.season)
        self.assertEqual(contested[0]["name"], "Hot")
        self.assertEqual(contested[0]["bids"], 3)
        self.assertEqual(contested[1]["name"], "Quiet")
        self.assertEqual(contested[1]["bids"], 1)


# ──────────────────────────────────────────────────────────────────────
# Formatters
# ──────────────────────────────────────────────────────────────────────

class FormatterTests(AnalyticsBase):
    def test_analytics_block_empty_before_anything_sells(self):
        # Nothing sold and no spend recorded yet.
        empty = AuctionSeason(name="Fresh", status=A.STATUS_LIVE,
                              opening_purse_lakh=1000)
        self.db.add(empty)
        self.db.flush()
        blocks, html_text = AN.analytics_block(self.db, empty)
        self.assertIn("Nothing has sold yet", html_text)

    def test_analytics_block_returns_blocks_and_html(self):
        self._sell("Dear", 500, 92, "Batsman", self.mumbai)
        blocks, html_text = AN.analytics_block(self.db, self.season)
        self.assertTrue(any(b.get("type") == "table" for b in blocks))
        self.assertIn("Mumbai", html_text)
        self.assertIn("Dear", html_text)

    def test_records_block_empty_before_anything_sells(self):
        empty = AuctionSeason(name="Fresh", status=A.STATUS_LIVE,
                              opening_purse_lakh=1000)
        self.db.add(empty)
        self.db.flush()
        blocks, html_text = AN.records_block(self.db, empty)
        self.assertIn("No records yet", html_text)

    def test_records_block_shows_contested_and_value(self):
        hot = self._sell("Hot", 300, 88, "Batsman", self.mumbai)
        self._bid(hot, self.mumbai, 100)
        self._bid(hot, self.chennai, 200)
        self._sell("Steal", 50, 90, "Batsman", self.chennai)
        blocks, html_text = AN.records_block(self.db, self.season)
        self.assertTrue(any(b.get("type") == "table" for b in blocks))
        self.assertIn("Hot", html_text)
        self.assertIn("Steal", html_text)


if __name__ == "__main__":
    unittest.main()
