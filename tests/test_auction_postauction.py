"""services.auction_postauction — the finished-auction wrap-up (Phase 5).

These pin what the spec is strict about:

* **Only when finished.** Both cards return a clear "still running" note until
  the season is ``STATUS_COMPLETED``; the grade is meaningless before then.
* **Labelled analytical.** The A–F grade is a reading of squad strength vs. the
  field and the auction's own rules — the card says as much and the grade is
  derived, never a stored verdict.
* **Reuse, no new maths.** Grades compose `auction_squad_report.team_data`; the
  recap composes the `auction_analytics` reads. Read-only throughout.
* **Gated.** ``intel_enabled(season, "post_auction")`` — off by default, one flag
  never enables another, master-off disables.

Self-contained in-memory SQLite, like ``tests/test_auction_dashboard.py``.
"""

import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models import AuctionFranchise, AuctionLot, AuctionSeason, Player
from services import auction_postauction as PA
from services import auction_service as A


_HANDS = {"bat_hand": "Right", "bowl_hand": "Right", "bowl_style": "Medium"}


class PostAuctionBase(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.close = lambda: None

        self.season = AuctionSeason(
            name="Wrap Season", status=A.STATUS_COMPLETED,
            opening_purse_lakh=1000, min_squad_size=2, max_squad_size=12,
            min_base_price_lakh=10, max_overseas=4)
        self.db.add(self.season)
        self.db.flush()

        # A strong squad and a thin one, so the grades should differ.
        self.strong = self._franchise("Strong", remaining=400)
        self.weak = self._franchise("Weak", remaining=950)
        self._sign(self.strong, "Ace", 95, "Batsman", 300, lot_no=1)
        self._sign(self.strong, "Gun", 90, "Bowler", 300, lot_no=2)
        self._sign(self.weak, "Rookie", 55, "Batsman", 50, lot_no=3)
        self.db.commit()

    def _franchise(self, name, *, remaining):
        fr = AuctionFranchise(season_id=self.season.id, name=name,
                              owner_tg_id=abs(hash(name)) % 100000,
                              purse_total_lakh=1000,
                              purse_remaining_lakh=remaining,
                              squad_size=0)
        self.db.add(fr)
        self.db.flush()
        return fr

    def _sign(self, fr, name, rating, role, price, *, lot_no):
        p = Player(name=name, version="Base", rating=rating, category=role,
                   country="India", is_active=True, **_HANDS)
        self.db.add(p)
        self.db.flush()
        self.db.add(AuctionLot(
            season_id=self.season.id, name=name, player_id=p.id, lot_no=lot_no,
            status=A.LOT_SOLD, sold_to_id=fr.id, rating=rating, category=role,
            is_overseas=False, sold_price_lakh=price,
            bat_rating=rating, bowl_rating=rating))
        fr.squad_size = int(fr.squad_size or 0) + 1
        self.db.flush()


# ──────────────────────────────────────────────────────────────────────
# Gate
# ──────────────────────────────────────────────────────────────────────

class GateTests(PostAuctionBase):
    def test_post_auction_is_off_by_default(self):
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertFalse(A.intel_enabled(self.season, "post_auction"))

    def test_enabling_post_auction_never_enables_another_module(self):
        A.set_intel_flags(self.db, self.season, {"post_auction": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertTrue(A.intel_enabled(self.season, "post_auction"))
            for module in A.INTEL_MODULES:
                if module != "post_auction":
                    self.assertFalse(A.intel_enabled(self.season, module), module)

    def test_master_switch_off_force_disables_post_auction(self):
        A.set_intel_flags(self.db, self.season, {"post_auction": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=False):
            self.assertFalse(A.intel_enabled(self.season, "post_auction"))


# ──────────────────────────────────────────────────────────────────────
# Grades
# ──────────────────────────────────────────────────────────────────────

class GradeTests(PostAuctionBase):
    def test_a_stronger_squad_grades_higher(self):
        graded = {g["team"].name: g for g in PA.grade_all(self.db, self.season)}
        self.assertIn("Strong", graded)
        self.assertIn("Weak", graded)
        self.assertGreater(graded["Strong"]["score"], graded["Weak"]["score"])
        # Grades are letters from the A–F band.
        self.assertIn(graded["Strong"]["grade"], list("ABCDF"))

    def test_grades_block_waits_until_the_auction_is_complete(self):
        self.season.status = A.STATUS_LIVE
        self.db.flush()
        blocks, html_text = PA.grades_block(self.db, self.season)
        self.assertIn("still running", html_text)

    def test_grades_block_renders_a_table_with_reasons(self):
        blocks, html_text = PA.grades_block(self.db, self.season)
        self.assertTrue(any(b.get("type") == "table" for b in blocks))
        self.assertIn("Strong", html_text)
        self.assertIn("grade", html_text.lower())
        # The analytical label is present.
        self.assertIn("not a verdict", html_text.lower())

    def test_a_squad_short_of_the_minimum_is_marked_down(self):
        # The minimum squad is 2; give a third franchise just one player.
        thin = self._franchise("Thin", remaining=900)
        self._sign(thin, "Lonely", 80, "Batsman", 100, lot_no=9)
        self.db.commit()
        g = {x["team"].name: x for x in PA.grade_all(self.db, self.season)}["Thin"]
        self.assertTrue(any("short of the minimum" in r for r in g["reasons"]))


# ──────────────────────────────────────────────────────────────────────
# Recap
# ──────────────────────────────────────────────────────────────────────

class RecapTests(PostAuctionBase):
    def test_recap_waits_until_the_auction_is_complete(self):
        self.season.status = A.STATUS_PAUSED
        self.db.flush()
        blocks, html_text = PA.recap_block(self.db, self.season)
        self.assertIn("still running", html_text)

    def test_recap_totals_and_headline_buys(self):
        blocks, html_text = PA.recap_block(self.db, self.season)
        self.assertTrue(any(b.get("type") == "table" for b in blocks))
        # Three players sold; the priciest is one of the 300s.
        self.assertIn("players sold", html_text)
        self.assertIn("Ace", html_text)
        self.assertIn("Strong", html_text)


if __name__ == "__main__":
    unittest.main()
