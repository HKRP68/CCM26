"""services.auction_strategy — the private Strategy Room (Phase 3).

These pin what the spec is strict about:

* **Engine-invisible.** Targets are a planning note only — nothing here is read
  by the auto-pick shortlist or the bidding engine, and the max-bid *hint* is
  never compared against `max_bid_now`. (These tests assert the data stays in
  its own table and the service never touches auction state.)
* **Private per franchise.** A target belongs to one franchise; another
  franchise's reads never see it.
* **Gated.** Behind `intel_enabled(season, "strategy_room")` — off by default.
* **Idempotent writes.** Adding the same player twice updates rather than
  duplicates (the unique constraint is the guarantee).

Self-contained in-memory SQLite.
"""

import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models import AuctionFranchise, AuctionSeason, AuctionTarget, Player, User
from services import auction_intel as AI
from services import auction_service as A
from services import auction_strategy as STR


_HANDS = {"bat_hand": "Right", "bowl_hand": "Right", "bowl_style": "Medium"}


def _player(db, name, rating=85, role="Batsman", parent=None):
    p = Player(name=name, version="Base", rating=rating, category=role,
               country="India", is_active=True,
               parent_player_id=(parent.id if parent else None), **_HANDS)
    db.add(p)
    db.flush()
    return p


class StrategyBase(unittest.TestCase):
    def setUp(self):
        AI.invalidate()
        self.addCleanup(AI.invalidate)

        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.close = lambda: None

        self.season = AuctionSeason(name="Strat Season", status=A.STATUS_LIVE)
        self.db.add(self.season)
        self.db.flush()
        self.fr = AuctionFranchise(season_id=self.season.id, name="Mumbai",
                                   owner_tg_id=11)
        self.rival = AuctionFranchise(season_id=self.season.id, name="Chennai",
                                      owner_tg_id=22)
        self.db.add_all([self.fr, self.rival])
        self.db.flush()

        _player(self.db, "Virat Kohli", 93)
        _player(self.db, "Jasprit Bumrah", 90, role="Bowler")
        self.db.commit()

    def _ident(self, name):
        return AI.resolve(self.db, name).identity


class GateTests(StrategyBase):
    def test_off_by_default_and_isolated(self):
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertFalse(A.intel_enabled(self.season, "strategy_room"))
        A.set_intel_flags(self.db, self.season, {"strategy_room": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertTrue(A.intel_enabled(self.season, "strategy_room"))
            for module in A.INTEL_MODULES:
                if module != "strategy_room":
                    self.assertFalse(A.intel_enabled(self.season, module), module)


class TargetTests(StrategyBase):
    def test_add_list_and_remove(self):
        STR.add(self.db, self.season, self.fr, self._ident("Virat Kohli"))
        rows = STR.targets(self.db, self.season, self.fr)
        self.assertEqual([t.player_name for t in rows], ["Virat Kohli"])
        self.assertTrue(STR.remove(self.db, self.season, self.fr,
                                   self._ident("Virat Kohli")))
        self.assertEqual(STR.targets(self.db, self.season, self.fr), [])

    def test_add_is_idempotent(self):
        STR.add(self.db, self.season, self.fr, self._ident("Virat Kohli"))
        STR.add(self.db, self.season, self.fr, self._ident("Virat Kohli"))
        self.assertEqual(len(STR.targets(self.db, self.season, self.fr)), 1)

    def test_note_and_hint_create_or_update(self):
        ident = self._ident("Jasprit Bumrah")
        STR.set_note(self.db, self.season, self.fr, ident, "death overs")
        STR.set_max_hint(self.db, self.season, self.fr, ident, 250)
        row = STR.targets(self.db, self.season, self.fr)[0]
        self.assertEqual(row.note, "death overs")
        self.assertEqual(row.max_bid_hint_lakh, 250)

    def test_targets_are_private_per_franchise(self):
        STR.add(self.db, self.season, self.fr, self._ident("Virat Kohli"))
        # The rival franchise sees nothing of Mumbai's list.
        self.assertEqual(STR.targets(self.db, self.season, self.rival), [])

    def test_hint_sorts_before_unhinted(self):
        STR.add(self.db, self.season, self.fr, self._ident("Virat Kohli"))
        STR.set_max_hint(self.db, self.season, self.fr,
                         self._ident("Jasprit Bumrah"), 300)
        names = [t.player_name for t in STR.targets(self.db, self.season, self.fr)]
        self.assertEqual(names[0], "Jasprit Bumrah")

    def test_clear_removes_all(self):
        STR.add(self.db, self.season, self.fr, self._ident("Virat Kohli"))
        STR.add(self.db, self.season, self.fr, self._ident("Jasprit Bumrah"))
        self.assertEqual(STR.clear(self.db, self.season, self.fr), 2)
        self.assertEqual(STR.targets(self.db, self.season, self.fr), [])

    def test_block_returns_blocks_and_html(self):
        STR.set_max_hint(self.db, self.season, self.fr,
                         self._ident("Virat Kohli"), 250)
        blocks, html_text = STR.targets_block(self.db, self.season, self.fr)
        self.assertTrue(any(b.get("type") == "table" for b in blocks))
        self.assertIn("Virat Kohli", html_text)

    def test_empty_block_explains_how_to_add(self):
        blocks, html_text = STR.targets_block(self.db, self.season, self.fr)
        self.assertIn("No targets yet", html_text)

    def test_nothing_written_to_auction_state(self):
        # The strategy room must never create lots/bids or alter the franchise;
        # it writes only to its own table.
        from models import AuctionLot, AuctionBid
        purse_before = self.fr.purse_remaining_lakh
        squad_before = self.fr.squad_size
        STR.add(self.db, self.season, self.fr, self._ident("Virat Kohli"))
        STR.set_max_hint(self.db, self.season, self.fr,
                         self._ident("Virat Kohli"), 250)
        self.db.commit()
        self.assertEqual(self.db.query(AuctionTarget).count(), 1)
        # No lots or bids created, and the franchise's purse/squad are untouched.
        self.assertEqual(self.db.query(AuctionLot).count(), 0)
        self.assertEqual(self.db.query(AuctionBid).count(), 0)
        self.assertEqual(self.fr.purse_remaining_lakh, purse_before)
        self.assertEqual(self.fr.squad_size, squad_before)


if __name__ == "__main__":
    unittest.main()
