"""services.auction_dashboard — the private franchise dashboard (Phase 3).

These pin what the spec is strict about:

* **Reuse, no second formula.** Purse, the max legal bid, squad shape and needs
  all come straight from ``auction_service`` — the dashboard surfaces the exact
  numbers the engine itself uses (`max_bid_now` especially).
* **Private.** The dashboard is resolved from the actor's own franchise; a
  non-owner resolves to no franchise and sees nothing.
* **Gated.** Every surface is behind ``intel_enabled(season, "dashboard")`` —
  off by default, force-disabled by the global master switch, and enabling it
  never enables another module.
* **Never fabricates.** With no squad the cards say so plainly.

Self-contained in-memory SQLite, like ``tests/test_auction_intel.py``.
"""

import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models import AuctionFranchise, AuctionLot, AuctionSeason, Player, User
from services import auction_dashboard as D
from services import auction_service as A


_HANDS = {"bat_hand": "Right", "bowl_hand": "Right", "bowl_style": "Medium"}


def _player(db, name, rating, role="Batsman"):
    p = Player(name=name, version="Base", rating=rating, category=role,
               country="India", is_active=True, **_HANDS)
    db.add(p)
    db.flush()
    return p


class DashboardBase(unittest.TestCase):
    OWNER_TG = 7001
    STRANGER_TG = 7999

    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.close = lambda: None

        self.season = AuctionSeason(
            name="Dash Season", status=A.STATUS_LIVE,
            opening_purse_lakh=1000, min_squad_size=5, max_squad_size=12,
            min_base_price_lakh=10, max_overseas=4,
            role_minimums_json='{"Bowler": 2}')
        self.db.add(self.season)
        self.db.flush()

        self.fr = AuctionFranchise(
            season_id=self.season.id, name="Mumbai", owner_tg_id=self.OWNER_TG,
            purse_total_lakh=1000, purse_remaining_lakh=500, squad_size=2)
        self.db.add(self.fr)
        self.db.flush()

        # Two signed players (a batsman and a keeper), both rated, one overseas.
        self._sign("Rohit", 90, "Batsman", overseas=False, lot_no=1)
        self._sign("Keeper One", 80, "Wicket Keeper", overseas=True, lot_no=2)
        self.db.commit()

    def _sign(self, name, rating, role, *, overseas, lot_no):
        p = _player(self.db, name, rating, role)
        self.db.add(AuctionLot(
            season_id=self.season.id, name=name, player_id=p.id, lot_no=lot_no,
            status=A.LOT_SOLD, sold_to_id=self.fr.id, rating=rating,
            category=role, is_overseas=overseas, sold_price_lakh=100))
        self.db.flush()


class GateTests(DashboardBase):
    def test_dashboard_is_off_by_default(self):
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertFalse(A.intel_enabled(self.season, "dashboard"))

    def test_enabling_dashboard_never_enables_another_module(self):
        A.set_intel_flags(self.db, self.season, {"dashboard": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertTrue(A.intel_enabled(self.season, "dashboard"))
            for module in A.INTEL_MODULES:
                if module != "dashboard":
                    self.assertFalse(A.intel_enabled(self.season, module), module)

    def test_master_switch_off_force_disables_dashboard(self):
        A.set_intel_flags(self.db, self.season, {"dashboard": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=False):
            self.assertFalse(A.intel_enabled(self.season, "dashboard"))


class AuthzTests(DashboardBase):
    def test_owner_resolves_to_their_franchise(self):
        fr = A.franchise_for_actor(self.db, self.season.id, self.OWNER_TG)
        self.assertIsNotNone(fr)
        self.assertEqual(fr.id, self.fr.id)

    def test_a_stranger_owns_no_franchise(self):
        self.assertIsNone(
            A.franchise_for_actor(self.db, self.season.id, self.STRANGER_TG))


class OverviewTests(DashboardBase):
    def test_overview_surfaces_the_real_engine_numbers(self):
        o = D.overview(self.db, self.season, self.fr)
        # Purse comes straight from the persisted columns.
        self.assertEqual(o["purse"]["remaining_lakh"], 500)
        self.assertEqual(o["purse"]["used_lakh"], 500)
        # Max legal bid is the single rule, not a second formula:
        #   slots_after = max(0, 5 - (2+1)) = 2; reserve = 2*10 = 20; 500-20 = 480
        self.assertEqual(o["max_bid"], A.max_bid_now(self.season, self.fr))
        self.assertEqual(o["max_bid"], 480)
        # Squad shape.
        self.assertEqual(o["squad_size"], 2)
        self.assertEqual(o["avg_ovr"], 85.0)   # (90 + 80) / 2
        self.assertEqual(o["overseas"], 1)

    def test_dashboard_block_returns_blocks_and_html(self):
        blocks, html_text = D.dashboard_block(self.db, self.season, self.fr)
        self.assertTrue(any(b.get("type") == "table" for b in blocks))
        self.assertIn("Mumbai", html_text)
        self.assertIn("Max legal bid", html_text)


class NeedsTests(DashboardBase):
    def test_needs_reflect_the_configured_role_minimum(self):
        # The season needs 2 Bowlers; none are signed, so a need must surface.
        blocks, html_text = D.needs_block(self.db, self.season, self.fr)
        self.assertIn("Bowler", html_text)
        warnings = A.squad_warnings(self.db, self.season, self.fr)
        self.assertTrue(any("Bowler" in w["message"] for w in warnings))

    def test_role_rows_cover_signed_and_required_roles(self):
        rows = {r[0]: r for r in D.role_rows(self.db, self.season, self.fr)}
        # Signed roles appear...
        self.assertIn("Batsman", rows)
        self.assertIn("Wicket Keeper", rows)
        # ...and a required-but-unsigned role shows at zero with its minimum.
        self.assertIn("Bowler", rows)
        self.assertEqual(rows["Bowler"][1], 0)   # have
        self.assertEqual(rows["Bowler"][2], 2)   # minimum


class BestXiTests(DashboardBase):
    def test_best_xi_is_top_by_rating_and_capped(self):
        # Add more players so the squad exceeds XI size.
        for i in range(3, 16):
            self._sign(f"Filler {i}", 50 + i, "Batsman", overseas=False, lot_no=i)
        self.db.commit()
        xi = D.best_xi(self.db, self.fr.id)
        self.assertEqual(len(xi), D.BEST_XI_SIZE)
        ratings = [lot.rating for lot in xi]
        self.assertEqual(ratings, sorted(ratings, reverse=True))
        # The top-rated player (Rohit, 90) is in the XI.
        self.assertTrue(any(lot.name == "Rohit" for lot in xi))

    def test_best_xi_of_empty_squad(self):
        empty = AuctionFranchise(season_id=self.season.id, name="Empty",
                                 owner_tg_id=8080, purse_total_lakh=1000,
                                 purse_remaining_lakh=1000, squad_size=0)
        self.db.add(empty)
        self.db.flush()
        blocks, html_text = D.bestxi_block(self.db, self.season, empty)
        self.assertIn("No players signed", html_text)


if __name__ == "__main__":
    unittest.main()
