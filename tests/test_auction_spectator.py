"""services.auction_spectator — the free prediction game (Phase 5).

These pin what the spec is strict about:

* **Isolated from the engine.** Guesses live only in ``auction_predictions`` and
  scoring writes only that table — a prediction never changes a purse, a bid or a
  lot outcome. A spectator who owns no franchise can still play.
* **Pull, not push.** Nothing hooks the hammer: ``score_pending`` scores sold
  lots lazily, when the leaderboard is read.
* **Gated.** ``intel_enabled(season, "spectator")`` — off by default, one flag
  never enables another, master-off disables.
* **Fair play.** One guess per person per lot; a guess after the hammer is
  refused; closest guess wins.

Self-contained in-memory SQLite, like ``tests/test_auction_dashboard.py``.
"""

import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models import (AuctionFranchise, AuctionLot, AuctionPrediction,
                    AuctionSeason, Player)
from services import auction_service as A
from services import auction_spectator as SP


_HANDS = {"bat_hand": "Right", "bowl_hand": "Right", "bowl_style": "Medium"}


class SpectatorBase(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.close = lambda: None

        self.season = AuctionSeason(
            name="Guess Season", status=A.STATUS_LIVE, chat_id=-1001,
            opening_purse_lakh=1000, min_squad_size=5, max_squad_size=25,
            min_base_price_lakh=10)
        self.db.add(self.season)
        self.db.flush()

        self.fr = AuctionFranchise(
            season_id=self.season.id, name="Mumbai", owner_tg_id=7001,
            purse_total_lakh=1000, purse_remaining_lakh=1000, squad_size=0)
        self.db.add(self.fr)
        self.db.flush()
        self._next_lot = 1

    def _lot(self, name, status=A.LOT_ON_BLOCK, price=None, rating=80):
        p = Player(name=name, version="Base", rating=rating, category="Batsman",
                   country="India", is_active=True, **_HANDS)
        self.db.add(p)
        self.db.flush()
        lot = AuctionLot(
            season_id=self.season.id, name=name, player_id=p.id,
            lot_no=self._next_lot, status=status, rating=rating,
            category="Batsman",
            sold_price_lakh=price,
            sold_to_id=(self.fr.id if status == A.LOT_SOLD else None))
        self._next_lot += 1
        self.db.add(lot)
        self.db.flush()
        return lot


# ──────────────────────────────────────────────────────────────────────
# Gate
# ──────────────────────────────────────────────────────────────────────

class GateTests(SpectatorBase):
    def test_spectator_is_off_by_default(self):
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertFalse(A.intel_enabled(self.season, "spectator"))

    def test_enabling_spectator_never_enables_another_module(self):
        A.set_intel_flags(self.db, self.season, {"spectator": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertTrue(A.intel_enabled(self.season, "spectator"))
            for module in A.INTEL_MODULES:
                if module != "spectator":
                    self.assertFalse(A.intel_enabled(self.season, module), module)

    def test_master_switch_off_force_disables_spectator(self):
        A.set_intel_flags(self.db, self.season, {"spectator": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=False):
            self.assertFalse(A.intel_enabled(self.season, "spectator"))


# ──────────────────────────────────────────────────────────────────────
# predict — the only write, and it is isolated
# ──────────────────────────────────────────────────────────────────────

class PredictTests(SpectatorBase):
    def test_a_guess_is_recorded_for_an_open_lot(self):
        lot = self._lot("Star")
        SP.predict(self.db, self.season, lot, 111, 200, user_name="Ann")
        row = (self.db.query(AuctionPrediction)
               .filter(AuctionPrediction.lot_id == lot.id,
                       AuctionPrediction.user_tg_id == 111).one())
        self.assertEqual(row.guess_lakh, 200)
        self.assertEqual(row.user_name, "Ann")
        self.assertFalse(row.scored)

    def test_a_repeat_guess_overwrites_not_duplicates(self):
        lot = self._lot("Star")
        SP.predict(self.db, self.season, lot, 111, 200)
        SP.predict(self.db, self.season, lot, 111, 350)
        rows = (self.db.query(AuctionPrediction)
                .filter(AuctionPrediction.lot_id == lot.id,
                        AuctionPrediction.user_tg_id == 111).all())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].guess_lakh, 350)

    def test_a_guess_after_the_hammer_is_refused(self):
        lot = self._lot("Gone", status=A.LOT_SOLD, price=300)
        with self.assertRaises(A.AuctionError):
            SP.predict(self.db, self.season, lot, 111, 200)

    def test_predicting_never_touches_the_purse_or_creates_a_bid(self):
        from models import AuctionBid
        lot = self._lot("Star")
        before = int(self.fr.purse_remaining_lakh or 0)
        SP.predict(self.db, self.season, lot, 111, 200)
        self.db.flush()
        self.db.refresh(self.fr)
        self.assertEqual(int(self.fr.purse_remaining_lakh or 0), before)
        self.assertEqual(self.db.query(AuctionBid).count(), 0)


# ──────────────────────────────────────────────────────────────────────
# score_pending — pull-scored, closest wins
# ──────────────────────────────────────────────────────────────────────

class ScoringTests(SpectatorBase):
    def test_only_sold_lots_are_scored(self):
        open_lot = self._lot("OnBlock")
        SP.predict(self.db, self.season, open_lot, 111, 200)
        scored = SP.score_pending(self.db, self.season)
        self.assertEqual(scored, 0)
        row = self.db.query(AuctionPrediction).one()
        self.assertFalse(row.scored)

    def test_closest_guess_scores_highest(self):
        lot = self._lot("Star")
        SP.predict(self.db, self.season, lot, 111, 290)   # off by 10
        SP.predict(self.db, self.season, lot, 222, 100)   # off by 200
        # The lot now sells for 300.
        lot.status = A.LOT_SOLD
        lot.sold_price_lakh = 300
        self.db.flush()
        self.assertEqual(SP.score_pending(self.db, self.season), 2)
        rows = {r.user_tg_id: r for r in self.db.query(AuctionPrediction).all()}
        self.assertTrue(rows[111].scored and rows[222].scored)
        self.assertGreater(rows[111].points, rows[222].points)
        # The closest guesser gets the bonus on top of closeness.
        self.assertGreaterEqual(rows[111].points, SP.CLOSEST_BONUS)

    def test_scoring_is_idempotent(self):
        lot = self._lot("Star")
        SP.predict(self.db, self.season, lot, 111, 300)
        lot.status = A.LOT_SOLD
        lot.sold_price_lakh = 300
        self.db.flush()
        self.assertEqual(SP.score_pending(self.db, self.season), 1)
        # A second pass finds nothing new to score.
        self.assertEqual(SP.score_pending(self.db, self.season), 0)


# ──────────────────────────────────────────────────────────────────────
# leaderboard + formatter
# ──────────────────────────────────────────────────────────────────────

class LeaderboardTests(SpectatorBase):
    def _sell(self, name, price, guesses):
        lot = self._lot(name)
        for tg, (guess, nm) in guesses.items():
            SP.predict(self.db, self.season, lot, tg, guess, user_name=nm)
        lot.status = A.LOT_SOLD
        lot.sold_price_lakh = price
        self.db.flush()
        return lot

    def test_leaderboard_orders_by_total_points(self):
        self._sell("A", 300, {111: (300, "Ann"), 222: (100, "Bob")})
        self._sell("B", 200, {111: (210, "Ann"), 222: (0, "Bob")})
        SP.score_pending(self.db, self.season)
        board = SP.leaderboard(self.db, self.season)
        self.assertEqual(board[0]["name"], "Ann")
        self.assertGreater(board[0]["points"], board[1]["points"])
        self.assertEqual(board[0]["played"], 2)

    def test_leaderboard_block_empty_state(self):
        blocks, html_text = SP.leaderboard_block(self.db, self.season)
        self.assertIn("No scored guesses yet", html_text)

    def test_leaderboard_block_renders_a_table(self):
        self._sell("A", 300, {111: (300, "Ann"), 222: (100, "Bob")})
        SP.score_pending(self.db, self.season)
        blocks, html_text = SP.leaderboard_block(self.db, self.season)
        self.assertTrue(any(b.get("type") == "table" for b in blocks))
        self.assertIn("Ann", html_text)


if __name__ == "__main__":
    unittest.main()
