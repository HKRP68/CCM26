"""services.auction_smart_chat — strict informational routing (Phase 4).

These pin what the spec is strict about:

* **Bids stay explicit.** `answer` only ever reads; it never creates a lot or a
  bid or writes auction state. Free text is answered with information or nothing.
* **Deterministic routing.** `route` matches a small set of anchored shapes and
  leaves everything else (ordinary chat, commands, dot-commands, long messages)
  alone.
* **Gated & off by default.** `smart_chat` is off on a fresh auction.

Self-contained in-memory SQLite.
"""

import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models import (AuctionBid, AuctionFranchise, AuctionLot, AuctionSeason,
                    Player, PlayerGameStats, User)
from services import auction_intel as AI
from services import auction_service as A
from services import auction_smart_chat as SC


_HANDS = {"bat_hand": "Right", "bowl_hand": "Right", "bowl_style": "Medium"}


def _player(db, name, rating=90, role="Batsman"):
    p = Player(name=name, version="Base", rating=rating, category=role,
               country="India", is_active=True, **_HANDS)
    db.add(p)
    db.flush()
    return p


class RouteTests(unittest.TestCase):
    def test_recognised_shapes(self):
        self.assertEqual(SC.route("stats Kohli"), ("stats", "Kohli"))
        self.assertEqual(SC.route("Kohli stats"), ("stats", "Kohli"))
        self.assertEqual(SC.route("compare Kohli and Rohit"),
                         ("compare", ("Kohli", "Rohit")))
        self.assertEqual(SC.route("compare Kohli vs Rohit"),
                         ("compare", ("Kohli", "Rohit")))
        self.assertEqual(SC.route("who bought Bumrah"), ("history", "Bumrah"))
        self.assertEqual(SC.route("who is next")[0], "next")
        self.assertEqual(SC.route("next player")[0], "next")
        self.assertEqual(SC.route("my purse")[0], "mypurse")
        self.assertEqual(SC.route("my squad")[0], "mysquad")

    def test_ignored_text(self):
        for t in ("hello everyone", "", "/astats Kohli", ".bid",
                  "what a great auction this is turning out to be honestly",
                  "line one\nline two"):
            self.assertIsNone(SC.route(t), t)

    def test_long_message_is_ignored(self):
        self.assertIsNone(SC.route("stats " + "x" * 200))


class AnswerBase(unittest.TestCase):
    def setUp(self):
        AI.invalidate()
        self.addCleanup(AI.invalidate)
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.close = lambda: None

        self.season = AuctionSeason(name="Chat Season", status=A.STATUS_LIVE,
                                    chat_id=-100123, max_squad_size=12,
                                    min_squad_size=5, min_base_price_lakh=10)
        self.db.add(self.season)
        self.db.flush()
        self.fr = AuctionFranchise(season_id=self.season.id, name="Mumbai",
                                   owner_tg_id=11, purse_total_lakh=1000,
                                   purse_remaining_lakh=600, squad_size=2)
        self.db.add(self.fr)
        self.db.flush()

        self.kohli = _player(self.db, "Virat Kohli", 93)
        self.rohit = _player(self.db, "Rohit Sharma", 90)
        self.db.add(PlayerGameStats(user_id=1, player_id=self.kohli.id,
                                    bat_inns=10, runs=500, times_out=8,
                                    balls_faced=360, highest_score=100))
        # A past sale so "who bought" has something to report.
        past = AuctionSeason(name="Last Year")
        self.db.add(past)
        self.db.flush()
        self.db.add(AuctionLot(season_id=past.id, name="Virat Kohli",
                               player_id=self.kohli.id, lot_no=1,
                               status=A.LOT_SOLD, sold_to_id=self.fr.id,
                               sold_price_lakh=500))
        self.db.commit()


class GateTests(AnswerBase):
    def test_smart_chat_off_by_default(self):
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertFalse(A.intel_enabled(self.season, "smart_chat"))


class AnswerTests(AnswerBase):
    def test_stats_returns_a_rich_card(self):
        result = SC.answer(self.db, self.season, 11, ("stats", "Virat Kohli"))
        self.assertIsInstance(result, tuple)
        blocks, html_text = result
        self.assertTrue(any(b.get("type") == "table" for b in blocks))

    def test_stats_stays_silent_on_unknown_player(self):
        self.assertIsNone(
            SC.answer(self.db, self.season, 11, ("stats", "Nobody At All")))

    def test_compare_returns_html(self):
        result = SC.answer(self.db, self.season, 11,
                           ("compare", ("Virat Kohli", "Rohit Sharma")))
        self.assertIsInstance(result, str)
        self.assertIn("Virat Kohli", result)

    def test_history_reports_the_past_sale(self):
        result = SC.answer(self.db, self.season, 11, ("history", "Virat Kohli"))
        self.assertIsInstance(result, str)
        self.assertIn("Mumbai", result)

    def test_purse_for_owner_and_silence_for_stranger(self):
        owner = SC.answer(self.db, self.season, 11, ("mypurse", None))
        self.assertIn("Mumbai", owner)
        self.assertIsNone(SC.answer(self.db, self.season, 999, ("mypurse", None)))

    def test_squad_for_owner(self):
        result = SC.answer(self.db, self.season, 11, ("mysquad", None))
        self.assertIn("Mumbai", result)

    def test_answer_never_writes_auction_state(self):
        lots_before = self.db.query(AuctionLot).count()
        bids_before = self.db.query(AuctionBid).count()
        for routed in (("stats", "Virat Kohli"),
                       ("compare", ("Virat Kohli", "Rohit Sharma")),
                       ("history", "Virat Kohli"),
                       ("mypurse", None), ("mysquad", None)):
            SC.answer(self.db, self.season, 11, routed)
        self.db.commit()
        self.assertEqual(self.db.query(AuctionLot).count(), lots_before)
        self.assertEqual(self.db.query(AuctionBid).count(), bids_before)


if __name__ == "__main__":
    unittest.main()
