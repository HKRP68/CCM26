"""services.auction_scouting — read-only scouting & valuation (Phase 2).

These pin the behaviour the spec is strict about:

* **Reuse, never a second stat store.** Fair value anchors on the existing
  rating ladder (`auction_service.base_price_for`) and blends realized past
  sale prices; value/rating-vs-performance read off `auction_intel`/
  `global_stats_service`; form reuses `form_service`'s scoring.
* **Never fabricate / never mislead on small samples.** A thin record reads as
  an *estimate* with its innings count, not a confident verdict; a player with
  no record at all gets `auction_intel.NO_RECORD`.
* **Advisory only.** Nothing here is presented as a bid target, and it never
  touches the bidding engine.
* **Gated.** Every surface is behind `intel_enabled(season, "scouting")` — off
  by default, force-disabled by the global master switch.

Self-contained in-memory SQLite, like `tests/test_auction_intel.py`.
"""

import json
import unittest
from datetime import datetime, timedelta
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models import (AuctionFranchise, AuctionLot, AuctionSeason, Player,
                    PlayerFormHistory, PlayerGameStats, User)
from services import auction_intel as AI
from services import auction_scouting as S
from services import auction_service as A


_HANDS = {"bat_hand": "Right", "bowl_hand": "Right", "bowl_style": "Medium"}

# A predictable rating → base-price ladder so base_price_for is deterministic.
_LADDER = [
    {"min_rating": 90, "max_rating": None, "base_lakh": 200},
    {"min_rating": 85, "max_rating": 89, "base_lakh": 100},
    {"min_rating": 80, "max_rating": 84, "base_lakh": 50},
    {"min_rating": 0, "max_rating": 79, "base_lakh": 20},
]


def _player(db, name, rating, *, role="Batsman", version="Base", parent=None):
    p = Player(name=name, version=version, rating=rating, category=role,
               country="India", is_active=True,
               parent_player_id=(parent.id if parent else None), **_HANDS)
    db.add(p)
    db.flush()
    return p


def _user(db, tg_id):
    u = User(telegram_id=tg_id, username=f"u{tg_id}")
    db.add(u)
    db.flush()
    return u


def _stat(db, user, player, **cols):
    row = PlayerGameStats(user_id=user.id, player_id=player.id)
    for k, v in cols.items():
        setattr(row, k, v)
    db.add(row)
    db.flush()
    return row


class ScoutingBase(unittest.TestCase):
    def setUp(self):
        S.invalidate()
        self.addCleanup(S.invalidate)

        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.close = lambda: None

        self.season = AuctionSeason(name="Scout Season")
        self.season.base_price_rules_json = json.dumps(_LADDER)
        self.db.add(self.season)
        self.db.flush()

        self.u1, self.u2 = _user(self.db, 1), _user(self.db, 2)

        # The star: rated 88, a heavy run-scorer (avg ~100, SR ~160).
        self.star = _player(self.db, "Star Batter", 88)
        _stat(self.db, self.u1, self.star, bat_inns=6, runs=600, times_out=6,
              balls_faced=375, fifties=4, hundreds=2, highest_score=150)

        # Five weak same-role peers in the ±2 band (avg ~20) — the baseline the
        # star is measured against. Plenty of innings so the baseline is solid.
        self.peers = []
        for i in range(5):
            p = _player(self.db, f"Peer {i}", 87 + (i % 3))  # 87..89
            _stat(self.db, self.u1, p, bat_inns=5, runs=100, times_out=5,
                  balls_faced=100, highest_score=30)
            self.peers.append(p)

        # A thin-sample player: only 2 innings — must read as an estimate.
        self.thin = _player(self.db, "Thin Record", 88)
        _stat(self.db, self.u1, self.thin, bat_inns=2, runs=40, times_out=2,
              balls_faced=40, highest_score=25)

        # A player with no record at all.
        self.ghost = _player(self.db, "No Record Guy", 88)

        self.db.commit()

    def _ident(self, name):
        r = AI.resolve(self.db, name)
        assert r.status == "ok", (name, r.status)
        return r.identity


class FairValueTests(ScoutingBase):
    def test_rating_only_uses_the_base_price_ladder(self):
        fv = S.fair_value(self.db, self.season, self._ident("Star Batter"))
        self.assertEqual(fv["basis"], "rating")
        self.assertEqual(fv["samples"], 0)
        self.assertEqual(fv["fair_lakh"], A.base_price_for(self.season, 88))  # 100
        self.assertEqual(fv["anchor_lakh"], 100)

    def test_past_sales_blend_into_the_estimate(self):
        # One lot per (season, player), so two sales live in two seasons.
        for name, price in (("Legacy A", 300), ("Legacy B", 260)):
            legacy = AuctionSeason(name=name)
            self.db.add(legacy)
            self.db.flush()
            fr = AuctionFranchise(season_id=legacy.id, name="Kings")
            self.db.add(fr)
            self.db.flush()
            self.db.add(AuctionLot(season_id=legacy.id, name="Star Batter",
                                   player_id=self.star.id, lot_no=1,
                                   status=A.LOT_SOLD, sold_to_id=fr.id,
                                   sold_price_lakh=price))
        self.db.commit()
        fv = S.fair_value(self.db, self.season, self._ident("Star Batter"))
        self.assertEqual(fv["basis"], "rating+sales")
        self.assertEqual(fv["samples"], 2)
        # Blended estimate sits above the pure rating anchor (100) and within
        # the span of the anchor and the realized prices.
        self.assertGreater(fv["fair_lakh"], 100)
        self.assertEqual(fv["low"], 100)
        self.assertEqual(fv["high"], 300)

    def test_no_rating_and_no_sales_is_empty(self):
        ident = AI.Identity(name="Nobody", rating=None, card_ids=())
        fv = S.fair_value(self.db, None, ident)
        self.assertIsNone(fv["fair_lakh"])
        self.assertEqual(fv["basis"], "none")


class PerformanceReadTests(ScoutingBase):
    def test_star_outperforms_its_rating_peers(self):
        rvp = S.rating_vs_performance(self.db, self._ident("Star Batter"))
        self.assertTrue(rvp["has_data"])
        self.assertGreater(rvp["delta_pct"], 0)
        self.assertIn("Outperforms", rvp["verdict"])
        self.assertFalse(rvp["estimate"])           # peer innings >= MIN_PEER_INNINGS

    def test_value_index_is_high_for_an_overperformer(self):
        vi = S.value_index(self.db, self.season, self._ident("Star Batter"))
        self.assertTrue(vi["has_data"])
        self.assertGreater(vi["index"], 50)

    def test_hidden_gem_flags_the_overperformer_only(self):
        self.assertTrue(S.hidden_gem(self.db, self.season,
                                     self._ident("Star Batter"))["is_gem"])
        self.assertFalse(S.hidden_gem(self.db, self.season,
                                      self._ident("Peer 0"))["is_gem"])

    def test_hidden_gem_needs_a_sound_sample(self):
        # Thin record never reads as a gem however good the two innings look.
        self.assertFalse(S.hidden_gem(self.db, self.season,
                                      self._ident("Thin Record"))["is_gem"])


class FormConsistencyRiskTests(ScoutingBase):
    def _add_form(self, player, scores):
        now = datetime.utcnow()
        for i, runs in enumerate(scores):
            self.db.add(PlayerFormHistory(
                user_id=self.u1.id, player_id=player.id, runs=runs, balls=30,
                out=True, recorded_at=now - timedelta(days=len(scores) - i)))
        self.db.commit()

    def test_form_index_reads_recent_matches(self):
        self._add_form(self.star, [60, 70, 55, 80, 90])
        fi = S.form_index(self.db, self._ident("Star Batter"))
        self.assertTrue(fi["has_data"])
        self.assertGreater(fi["score"], 0)
        self.assertEqual(fi["games"], 5)

    def test_form_index_needs_minimum_games(self):
        self._add_form(self.star, [60, 70])          # only 2 < MIN_FORM_GAMES
        fi = S.form_index(self.db, self._ident("Star Batter"))
        self.assertFalse(fi["has_data"])

    def test_consistency_needs_minimum_innings(self):
        # The star has one career row (no per-innings spread) and no form yet.
        con = S.consistency(self.db, self._ident("Thin Record"))
        self.assertFalse(con["has_data"])

    def test_consistency_scores_a_spread(self):
        self._add_form(self.star, [50, 52, 48, 51, 49])   # tight spread
        con = S.consistency(self.db, self._ident("Star Batter"))
        self.assertTrue(con["has_data"])
        self.assertGreaterEqual(con["index"], 0)
        self.assertLessEqual(con["index"], 100)

    def test_risk_flags_a_thin_sample(self):
        rk = S.risk(self.db, self._ident("Thin Record"))
        self.assertIn("limited CMU sample", rk["reasons"])
        self.assertNotEqual(rk["level"], "🟢 Low")


class AlternativesTests(ScoutingBase):
    def test_lists_similar_players_excluding_self(self):
        rows = S.alternatives(self.db, self.season, self._ident("Star Batter"))
        names = {r["identity"].name for r in rows}
        self.assertNotIn("Star Batter", names)
        self.assertTrue(any(n.startswith("Peer") for n in names))

    def test_available_players_are_marked_and_ranked_first(self):
        # Put Peer 0 on the block in this auction.
        self.db.add(AuctionLot(season_id=self.season.id, name="Peer 0",
                               player_id=self.peers[0].id, lot_no=1,
                               status=A.LOT_ON_BLOCK))
        self.db.commit()
        rows = S.alternatives(self.db, self.season, self._ident("Star Batter"))
        self.assertTrue(rows[0]["available"])        # available sorts first
        self.assertEqual(rows[0]["identity"].name, "Peer 0")

    def test_editions_of_one_player_are_not_listed_twice(self):
        # A Gold edition of Peer 1 must not create a second row for that base.
        _player(self.db, "Peer 1", 95, version="Gold", parent=self.peers[1])
        self.db.commit()
        rows = S.alternatives(self.db, self.season, self._ident("Star Batter"))
        bases = [r["identity"].base_id for r in rows]
        self.assertEqual(len(bases), len(set(bases)))


class FormatterTests(ScoutingBase):
    def test_scout_block_of_a_known_player_is_a_verified_read(self):
        block = S.scout_block(self.db, self.season, self._ident("Star Batter"))
        self.assertIn("Fair value", block)
        self.assertIn("Risk", block)
        self.assertIn("verified CMU records", block)
        self.assertIn("not a bid target", block)

    def test_scout_block_marks_a_thin_record_as_an_estimate(self):
        block = S.scout_block(self.db, self.season, self._ident("Thin Record"))
        self.assertIn("limited sample", block)
        self.assertNotIn("verified CMU records", block)

    def test_scout_block_of_a_no_record_player_says_so(self):
        block = S.scout_block(self.db, self.season, self._ident("No Record Guy"))
        self.assertIn(AI.NO_RECORD, block)

    def test_valuation_block_shows_past_sales(self):
        legacy = AuctionSeason(name="Legacy")
        self.db.add(legacy)
        self.db.flush()
        fr = AuctionFranchise(season_id=legacy.id, name="Kings")
        self.db.add(fr)
        self.db.flush()
        self.db.add(AuctionLot(season_id=legacy.id, name="Star Batter",
                               player_id=self.star.id, lot_no=1,
                               status=A.LOT_SOLD, sold_to_id=fr.id,
                               sold_price_lakh=300))
        self.db.commit()
        block = S.valuation_block(self.db, self.season, self._ident("Star Batter"))
        self.assertIn("fair value", block.lower())
        self.assertIn("Past auctions", block)
        self.assertIn("Kings", block)

    def test_alternatives_block_lists_a_peer(self):
        block = S.alternatives_block(self.db, self.season,
                                     self._ident("Star Batter"))
        self.assertIn("Alternatives to", block)
        self.assertIn("Peer", block)


class ScoutingGateTests(ScoutingBase):
    def test_scouting_is_off_by_default(self):
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertFalse(A.intel_enabled(self.season, "scouting"))

    def test_enabling_scouting_turns_only_it_on(self):
        A.set_intel_flags(self.db, self.season, {"scouting": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertTrue(A.intel_enabled(self.season, "scouting"))
            self.assertFalse(A.intel_enabled(self.season, "historical_stats"))

    def test_master_switch_off_disables_scouting(self):
        A.set_intel_flags(self.db, self.season, {"scouting": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=False):
            self.assertFalse(A.intel_enabled(self.season, "scouting"))


if __name__ == "__main__":
    unittest.main()
