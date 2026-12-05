"""services.auction_commentary + its scheduler hook (Phase 5, flag `commentary`).

These pin what the spec is strict about:

* **Flag-off is inert.** ``_speak_commentary`` is the only new thing on the
  scheduler path; with ``commentary`` off it sends nothing and touches no state,
  so the event drain stays byte-identical to today. (The existing
  ``test_auction_features.AnnouncementTests`` — which run with every intel flag
  off — are the end-to-end witness that the drain is unchanged.)
* **One bounded line.** When on, a newsworthy sale yields exactly one extra
  message; an unremarkable sale yields none.
* **Pure read.** Commentary classifies from the auction's own sold rows and the
  buyer's purse — it never writes, bids, or extends the clock.
* **Gated.** ``intel_enabled(season, "commentary")`` — off by default, one flag
  never enables another, master-off disables.

Self-contained in-memory SQLite, like ``tests/test_auction_dashboard.py``.
"""

import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models import (AuctionEvent, AuctionFranchise, AuctionLot, AuctionSeason,
                    Player)
from services import auction_commentary as CM
from services import auction_scheduler as S
from services import auction_service as A


_HANDS = {"bat_hand": "Right", "bowl_hand": "Right", "bowl_style": "Medium"}


class _Bot:
    def __init__(self):
        self.sent = []
        self._id = 900

    async def send_message(self, chat_id=None, text="", **kwargs):
        self._id += 1
        self.sent.append(text)
        return SimpleNamespace(message_id=self._id)


class CommentaryBase(unittest.TestCase):
    def setUp(self):
        CM.invalidate()
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.close = lambda: None

        self.season = AuctionSeason(
            name="Drama Season", status=A.STATUS_LIVE, chat_id=-1001,
            opening_purse_lakh=1000, min_squad_size=5, max_squad_size=25,
            min_base_price_lakh=10)
        self.db.add(self.season)
        self.db.flush()

        self.mumbai = AuctionFranchise(
            season_id=self.season.id, name="Mumbai", owner_tg_id=7001,
            purse_total_lakh=1000, purse_remaining_lakh=900, squad_size=1)
        self.db.add(self.mumbai)
        self.db.flush()
        self._next_lot = 1

    def tearDown(self):
        CM.invalidate()

    def _sell(self, name, price, *, rating=80, role="Batsman", bids=1,
              buyer=None, overseas=False):
        buyer = buyer or self.mumbai
        p = Player(name=name, version="Base", rating=rating, category=role,
                   country="India", is_active=True, **_HANDS)
        self.db.add(p)
        self.db.flush()
        lot = AuctionLot(
            season_id=self.season.id, name=name, player_id=p.id,
            lot_no=self._next_lot, status=A.LOT_SOLD, sold_to_id=buyer.id,
            rating=rating, category=role, is_overseas=overseas,
            sold_price_lakh=price, bid_count=bids)
        self._next_lot += 1
        self.db.add(lot)
        self.db.flush()
        return lot

    def _sale_event(self, lot):
        ev = AuctionEvent(season_id=self.season.id, kind="lot_sold",
                          lot_id=lot.id, franchise_id=lot.sold_to_id,
                          headline=f"SOLD {lot.name}")
        self.db.add(ev)
        self.db.flush()
        return ev

    def _context(self, n=4, price=100):
        """A handful of ordinary prior sales so averages are meaningful."""
        for i in range(n):
            self._sell(f"Context {i}", price)


# ──────────────────────────────────────────────────────────────────────
# Gate
# ──────────────────────────────────────────────────────────────────────

class GateTests(CommentaryBase):
    def test_commentary_is_off_by_default(self):
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertFalse(A.intel_enabled(self.season, "commentary"))

    def test_enabling_commentary_never_enables_another_module(self):
        A.set_intel_flags(self.db, self.season, {"commentary": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertTrue(A.intel_enabled(self.season, "commentary"))
            for module in A.INTEL_MODULES:
                if module != "commentary":
                    self.assertFalse(A.intel_enabled(self.season, module), module)

    def test_master_switch_off_force_disables_commentary(self):
        A.set_intel_flags(self.db, self.season, {"commentary": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=False):
            self.assertFalse(A.intel_enabled(self.season, "commentary"))


# ──────────────────────────────────────────────────────────────────────
# classify — the pure read
# ──────────────────────────────────────────────────────────────────────

class ClassifyTests(CommentaryBase):
    def test_record_sale_is_the_top_angle(self):
        self._context(price=100)
        lot = self._sell("Star", 500, bids=3)
        cat, text = CM.classify(self.db, self.season, self._sale_event(lot))
        self.assertEqual(cat, "record")
        self.assertIn("RECORD", text)
        self.assertIn("Star", text)

    def test_bidding_war_beats_big_money(self):
        self._context(price=100)
        # Not a record (300 < some earlier? no earlier higher) — force non-record
        # by keeping an earlier higher sale around.
        self._sell("Bigger", 600, bids=2)
        lot = self._sell("Scrap", 300, bids=12)
        cat, text = CM.classify(self.db, self.season, self._sale_event(lot))
        self.assertEqual(cat, "bidding_war")
        self.assertIn("12 bids", text)

    def test_big_money_when_well_over_average(self):
        self._context(price=100)
        self._sell("Bigger", 600, bids=2)          # so 450 is not a record
        lot = self._sell("Pricey", 450, bids=2)    # >= 2x avg (200), few bids
        cat, _ = CM.classify(self.db, self.season, self._sale_event(lot))
        self.assertEqual(cat, "big_sale")

    def test_bargain_when_well_under_average(self):
        self._context(price=200)
        lot = self._sell("Steal", 40, bids=1)      # <= 0.5x avg
        cat, text = CM.classify(self.db, self.season, self._sale_event(lot))
        self.assertEqual(cat, "bargain")
        self.assertIn("Steal", text)

    def test_purse_low_when_buyer_nearly_spent(self):
        self._context(price=100)
        self.mumbai.purse_remaining_lakh = 50     # 5% of 1000
        self.db.flush()
        lot = self._sell("Last", 100, bids=2)
        cat, text = CM.classify(self.db, self.season, self._sale_event(lot))
        self.assertEqual(cat, "purse_low")
        self.assertIn("Mumbai", text)

    def test_unremarkable_sale_is_silent(self):
        self._context(price=100)
        self._sell("Anchor", 400, bids=2)            # a higher prior sale
        lot = self._sell("Ordinary", 110, bids=2)    # ~average, not a record
        self.assertIsNone(CM.classify(self.db, self.season, self._sale_event(lot)))

    def test_early_sales_have_no_record_drama(self):
        # Below the minimum-context threshold there is no "record" claim.
        lot = self._sell("First", 500, bids=1)
        self.assertIsNone(CM.classify(self.db, self.season, self._sale_event(lot)))

    def test_non_sale_events_are_ignored(self):
        ev = AuctionEvent(season_id=self.season.id, kind="lot_opened",
                          lot_id=None, headline="opened")
        self.db.add(ev)
        self.db.flush()
        self.assertIsNone(CM.classify(self.db, self.season, ev))


# ──────────────────────────────────────────────────────────────────────
# line — cooldown + dedup
# ──────────────────────────────────────────────────────────────────────

class CooldownTests(CommentaryBase):
    def test_cooldown_holds_a_second_line_too_soon(self):
        self._context(price=100)
        lot1 = self._sell("One", 500, bids=12)
        lot2 = self._sell("Two", 600, bids=12)
        self.assertIsNotNone(CM.line(self.db, self.season, self._sale_event(lot1), now=100.0))
        # Inside the gap ⇒ held.
        self.assertIsNone(CM.line(self.db, self.season, self._sale_event(lot2), now=101.0))
        # After the gap ⇒ spoken again.
        self.assertIsNotNone(
            CM.line(self.db, self.season, self._sale_event(lot2),
                    now=100.0 + CM.COMMENTARY_GAP + 1))

    def test_same_category_not_repeated_back_to_back(self):
        self._context(price=100)
        # Two records in a row, spaced past the gap: the second is deduped.
        lot1 = self._sell("One", 500, bids=2)
        self.assertIsNotNone(CM.line(self.db, self.season, self._sale_event(lot1), now=10.0))
        lot2 = self._sell("Two", 700, bids=2)
        self.assertIsNone(
            CM.line(self.db, self.season, self._sale_event(lot2),
                    now=10.0 + CM.COMMENTARY_GAP + 1))


# ──────────────────────────────────────────────────────────────────────
# The scheduler hook — the off-path must be inert
# ──────────────────────────────────────────────────────────────────────

class HookTests(CommentaryBase):
    def _speak(self, event):
        bot = _Bot()
        asyncio.run(S._speak_commentary(bot, self.db, self.season, event))
        return bot.sent

    def test_flag_off_sends_nothing_and_records_nothing(self):
        self._context(price=100)
        lot = self._sell("Star", 500, bids=12)
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            # commentary flag is off by default on this season
            sent = self._speak(self._sale_event(lot))
        self.assertEqual(sent, [])
        self.assertEqual(CM._last, {})   # no cooldown state written when off

    def test_flag_on_emits_exactly_one_line_for_a_newsworthy_sale(self):
        A.set_intel_flags(self.db, self.season, {"commentary": True})
        self.db.flush()
        self._context(price=100)
        lot = self._sell("Star", 500, bids=12)
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            sent = self._speak(self._sale_event(lot))
        self.assertEqual(len(sent), 1)
        self.assertIn("Star", sent[0])

    def test_flag_on_stays_silent_for_an_unremarkable_sale(self):
        A.set_intel_flags(self.db, self.season, {"commentary": True})
        self.db.flush()
        self._context(price=100)
        self._sell("Anchor", 400, bids=2)            # a higher prior sale
        lot = self._sell("Ordinary", 110, bids=2)
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            sent = self._speak(self._sale_event(lot))
        self.assertEqual(sent, [])


if __name__ == "__main__":
    unittest.main()
