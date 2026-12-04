"""services.auction_intel — the read-only historical-stats façade.

These pin the behaviour the spec is strict about:

* **Identity.** Editions of one cricketer (linked by ``parent_player_id``) read
  as one *combined* career; two different players who merely share a name are
  returned as ``ambiguous`` and never silently merged.
* **Never fabricate.** With no record the readers say so (``has_data=False``)
  and every formatter prints :data:`~services.auction_intel.NO_RECORD` rather
  than a row of zeros.
* **Reuse.** Career totals come straight through ``global_stats_service`` — the
  same sums ``/gstats`` reports — so there is no second stat formula to drift.
* **Gating / flags-off.** ``auction_service.intel_enabled`` is the single gate.
  A fresh auction has every module OFF (so the whole feature is inert, i.e. the
  original experience), enabling one module never enables another, and the
  global master switch force-disables all of them.
* **Caching.** Identical lookups inside the TTL are served from one query, and
  ``invalidate()`` drops the cache.

The suite builds its own in-memory SQLite and seeds only the rows each case
needs, so it is independent of the other suites' fixtures.
"""

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import Base
from models import (AuctionFranchise, AuctionLot, AuctionSeason, Player,
                    PlayerFormHistory, PlayerGameStats, User)
from services import auction_intel as AI
from services import auction_service as A


# Columns the schema insists on but these tests never read.
_HANDS = {"bat_hand": "Right", "bowl_hand": "Right", "bowl_style": "Medium"}


def _player(db, name, version, rating, *, parent=None, active=True,
            category="Batsman"):
    p = Player(name=name, version=version, rating=rating, category=category,
               country="India", is_active=active,
               parent_player_id=(parent.id if parent else None), **_HANDS)
    db.add(p)
    db.flush()
    return p


def _user(db, tg_id, name):
    u = User(telegram_id=tg_id, username=name)
    db.add(u)
    db.flush()
    return u


def _bat_line(db, user, player, **cols):
    row = PlayerGameStats(user_id=user.id, player_id=player.id)
    for k, v in cols.items():
        setattr(row, k, v)
    db.add(row)
    db.flush()
    return row


class AuctionIntelBase(unittest.TestCase):
    def setUp(self):
        # The façade cache is module-global and keyed by card-id tuples; ids
        # repeat across in-memory engines, so clear it or one test reads
        # another's numbers. Clear on the way in and the way out.
        AI.invalidate()
        self.addCleanup(AI.invalidate)

        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.close = lambda: None

        # Virat Kohli — two editions of one cricketer (Gold is a version of Base).
        self.base = _player(self.db, "Virat Kohli", "Base", 93)
        self.gold = _player(self.db, "Virat Kohli", "Gold", 95, parent=self.base)

        self.u1 = _user(self.db, 1001, "alice")
        self.u2 = _user(self.db, 1002, "bob")

        # Base card: two innings, 100 runs, best 80, no bowling.
        _bat_line(self.db, self.u1, self.base, bat_inns=2, runs=100, times_out=1,
                  balls_faced=50, fifties=1, fours=10, sixes=2,
                  highest_score=80, highest_score_not_out=False)
        # Gold card: one innings 50, plus a 2-wkt bowling haul.
        _bat_line(self.db, self.u2, self.gold, bat_inns=1, runs=50, times_out=1,
                  balls_faced=30, highest_score=50, highest_score_not_out=False,
                  bowl_inns=1, wickets_taken=2, runs_conceded=20, balls_bowled=24,
                  best_bowl_wickets=2, best_bowl_runs=20)

        # A cricketer nobody has ever played — the "no record" path.
        self.ghost = _player(self.db, "Nobody Special", "Base", 70)

        # A bare season to hang throwaway lot snapshots off (season_id is NOT
        # NULL); the lots below exist only to be resolved, not auctioned.
        self.lot_season = AuctionSeason(name="Lot Season")
        self.db.add(self.lot_season)
        self.db.flush()
        self.db.commit()


class IdentityResolutionTests(AuctionIntelBase):
    def test_editions_of_one_cricketer_resolve_to_a_combined_identity(self):
        r = AI.resolve(self.db, "Virat Kohli")
        self.assertEqual(r.status, "ok")
        self.assertEqual(r.identity.base_id, self.base.id)
        self.assertEqual(set(r.identity.card_ids), {self.base.id, self.gold.id})
        self.assertEqual(r.identity.name, "Virat Kohli")

    def test_two_different_players_sharing_a_name_are_ambiguous_not_merged(self):
        a = _player(self.db, "Sam Curran", "Base", 85)
        b = _player(self.db, "Sam Curran", "Base", 88)  # distinct base, no parent
        self.db.commit()
        r = AI.resolve(self.db, "Sam Curran")
        self.assertEqual(r.status, "ambiguous")
        self.assertIsNone(r.identity)
        bases = {c.base_id for c in r.candidates}
        self.assertEqual(bases, {a.id, b.id})
        # Candidates ranked best-rating first.
        self.assertEqual(r.candidates[0].rating, 88)

    def test_unknown_name_is_not_found(self):
        self.assertEqual(AI.resolve(self.db, "No Such Cricketer").status,
                         "not_found")
        self.assertEqual(AI.resolve(self.db, "   ").status, "not_found")

    def test_identity_from_base_round_trips_to_the_combined_identity(self):
        ident = AI.identity_from_base(self.db, self.base.id)
        self.assertIsNotNone(ident)
        self.assertEqual(set(ident.card_ids), {self.base.id, self.gold.id})
        self.assertIsNone(AI.identity_from_base(self.db, 999999))

    def test_resolve_for_lot_shows_the_snapshot_but_reads_stats_from_the_card(self):
        # The lot's snapshot has drifted (rating/version) from the live card.
        lot = AuctionLot(season_id=self.lot_season.id, name="Virat Kohli", player_id=self.base.id,
                         rating=99, category="Batsman", country="India",
                         version="Legend", lot_no=1, status=A.LOT_QUEUED)
        self.db.add(lot)
        self.db.flush()
        ident = AI.resolve_for_lot(self.db, lot)
        self.assertEqual(ident.source, "lot")
        self.assertEqual(ident.rating, 99)            # display from the snapshot
        self.assertEqual(ident.version, "Legend")
        self.assertEqual(set(ident.card_ids),         # stats from the master card
                         {self.base.id, self.gold.id})

    def test_resolve_for_lot_falls_back_to_name_when_the_card_was_deleted(self):
        lot = AuctionLot(season_id=self.lot_season.id, name="Virat Kohli", player_id=None,
                         rating=90, category="Batsman", country="India",
                         lot_no=2, status=A.LOT_QUEUED)
        self.db.add(lot)
        self.db.flush()
        ident = AI.resolve_for_lot(self.db, lot)
        self.assertEqual(ident.source, "lot")
        self.assertEqual(set(ident.card_ids), {self.base.id, self.gold.id})

    def test_resolve_for_lot_of_an_unknown_player_is_an_empty_snapshot(self):
        lot = AuctionLot(season_id=self.lot_season.id, name="Ghost Who Walks", player_id=None,
                         rating=90, category="Batsman", country="India",
                         lot_no=3, status=A.LOT_QUEUED)
        self.db.add(lot)
        self.db.flush()
        ident = AI.resolve_for_lot(self.db, lot)
        self.assertEqual(ident.source, "snapshot")
        self.assertEqual(ident.card_ids, ())
        self.assertFalse(AI.career(self.db, ident.card_ids)["has_data"])


class CareerReaderTests(AuctionIntelBase):
    def test_combined_career_sums_every_edition_across_owners(self):
        ident = AI.resolve(self.db, "Virat Kohli").identity
        data = AI.career(self.db, ident.card_ids)
        self.assertTrue(data["has_data"])
        t, d = data["totals"], data["derived"]
        self.assertEqual(t["bat_inns"], 3)
        self.assertEqual(t["runs"], 150)
        self.assertEqual(t["owners"], 2)
        self.assertEqual(t["wickets_taken"], 2)
        self.assertEqual(data["hs"], "80")            # best of the per-owner bests
        self.assertEqual(data["bbf"], "2/20")
        self.assertEqual(d["bat_avg"], 75.0)          # 150 / 2 outs
        self.assertEqual(d["bat_sr"], 187.5)          # 150 * 100 / 80 balls
        self.assertEqual(d["economy"], 5.0)           # 20 * 6 / 24 balls

    def test_numbers_match_the_gstats_aggregate_verbatim(self):
        from services import global_stats_service as G
        ids = list(AI.resolve(self.db, "Virat Kohli").identity.card_ids)
        self.assertEqual(AI.career(self.db, ids)["totals"],
                         G.aggregate_stats(self.db, ids))

    def test_single_edition_career_reads_only_that_card(self):
        data = AI.career(self.db, (self.base.id,))
        self.assertEqual(data["totals"]["runs"], 100)
        self.assertEqual(data["totals"]["bat_inns"], 2)

    def test_career_of_a_player_with_no_record_has_no_data(self):
        self.assertFalse(AI.career(self.db, (self.ghost.id,))["has_data"])
        self.assertFalse(AI.career(self.db, ())["has_data"])

    def test_per_version_lists_each_edition_separately(self):
        ident = AI.resolve(self.db, "Virat Kohli").identity
        rows = {r["version"]: r for r in AI.per_version(self.db, ident.card_ids)}
        self.assertEqual(rows["Base"]["runs"], 100)
        self.assertEqual(rows["Base"]["wickets"], 0)
        self.assertEqual(rows["Gold"]["runs"], 50)
        self.assertEqual(rows["Gold"]["wickets"], 2)
        # A single-edition card has no per-version breakdown.
        self.assertEqual(AI.per_version(self.db, (self.base.id,)), [])


class FormAndHistoryTests(AuctionIntelBase):
    def test_recent_form_reads_the_latest_performances_newest_first(self):
        now = datetime.utcnow()
        self.db.add_all([
            PlayerFormHistory(user_id=self.u1.id, player_id=self.base.id, runs=10,
                              balls=8, out=True, recorded_at=now - timedelta(days=2)),
            PlayerFormHistory(user_id=self.u1.id, player_id=self.base.id, runs=40,
                              balls=25, out=False, recorded_at=now - timedelta(days=1)),
        ])
        self.db.commit()
        data = AI.recent_form(self.db, (self.base.id,))
        self.assertTrue(data["has_data"])
        self.assertEqual(data["games"][0]["runs"], 40)   # most recent first
        self.assertFalse(data["games"][0]["out"])

    def test_recent_form_with_no_record_has_no_data(self):
        self.assertFalse(AI.recent_form(self.db, (self.ghost.id,))["has_data"])
        self.assertFalse(AI.recent_form(self.db, ())["has_data"])

    def test_auction_history_reports_past_sales_with_price_and_franchise(self):
        season = AuctionSeason(name="Legacy Season")
        self.db.add(season)
        self.db.flush()
        mumbai = AuctionFranchise(season_id=season.id, name="Mumbai")
        self.db.add(mumbai)
        self.db.flush()
        self.db.add(AuctionLot(season_id=season.id, name="Virat Kohli",
                               player_id=self.base.id, lot_no=1, status=A.LOT_SOLD,
                               sold_to_id=mumbai.id, sold_price_lakh=500))
        self.db.commit()
        rows = AI.auction_history(self.db, (self.base.id,))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["price_lakh"], 500)
        self.assertEqual(rows[0]["franchise"], "Mumbai")
        self.assertEqual(rows[0]["season"], "Legacy Season")

    def test_auction_history_of_an_unsold_player_is_empty(self):
        self.assertEqual(AI.auction_history(self.db, (self.ghost.id,)), [])


class NoRecordFormatterTests(AuctionIntelBase):
    """Every formatter degrades to a clear note, never fabricated numbers."""

    def _ghost(self):
        return AI.resolve(self.db, "Nobody Special").identity

    def test_compact_line_says_no_record(self):
        line = AI.compact_line(self.db, self._ghost())
        self.assertIn(AI.NO_RECORD, line)

    def test_career_block_says_no_record(self):
        self.assertIn(AI.NO_RECORD, AI.career_block(self.db, self._ghost()))

    def test_form_block_says_no_record(self):
        self.assertIn(AI.NO_RECORD, AI.form_block(self.db, self._ghost()))

    def test_history_block_says_no_previous_auction(self):
        self.assertIn("No previous auction", AI.history_block(self.db, self._ghost()))

    def test_compare_block_says_no_record_when_neither_has_data(self):
        g = self._ghost()
        self.assertIn(AI.NO_RECORD, AI.compare_block(self.db, g, g))

    def test_populated_formatters_carry_the_real_numbers(self):
        ident = AI.resolve(self.db, "Virat Kohli").identity
        block = AI.career_block(self.db, ident)
        self.assertIn("Runs 150", block)
        self.assertNotIn(AI.NO_RECORD, block)
        self.assertIn("📊 CMU", AI.compact_line(self.db, ident))


class CacheTests(AuctionIntelBase):
    def test_identical_lookups_are_cached_until_invalidated(self):
        first = AI.career(self.db, (self.base.id,))
        self.assertEqual(first["totals"]["runs"], 100)
        # Change the record underneath the cache.
        _bat_line(self.db, self.u2, self.base, bat_inns=1, runs=50, times_out=0)
        self.db.commit()
        # Still the cached value — the TTL has not elapsed.
        self.assertEqual(AI.career(self.db, (self.base.id,))["totals"]["runs"], 100)
        # After an explicit invalidate the fresh total is read.
        AI.invalidate()
        self.assertEqual(AI.career(self.db, (self.base.id,))["totals"]["runs"], 150)


class IntelGateTests(AuctionIntelBase):
    """``auction_service.intel_enabled`` — the single flags gate."""

    def _season(self):
        season = AuctionSeason(name="Gate Season")
        self.db.add(season)
        self.db.flush()
        return season

    def test_a_fresh_auction_has_every_module_off(self):
        season = self._season()
        self.assertEqual(A.intel_flags(season), {})
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            for module in A.INTEL_MODULES:
                self.assertFalse(A.intel_enabled(season, module), module)

    def test_enabling_one_module_never_enables_another(self):
        season = self._season()
        A.set_intel_flags(self.db, season, {"historical_stats": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertTrue(A.intel_enabled(season, "historical_stats"))
            for module in A.INTEL_MODULES:
                if module != "historical_stats":
                    self.assertFalse(A.intel_enabled(season, module), module)

    def test_disabling_a_module_turns_it_back_off(self):
        season = self._season()
        A.set_intel_flags(self.db, season, {"historical_stats": True})
        A.set_intel_flags(self.db, season, {"historical_stats": False})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertFalse(A.intel_enabled(season, "historical_stats"))

    def test_master_switch_off_force_disables_every_module(self):
        season = self._season()
        A.set_intel_flags(self.db, season, {"historical_stats": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=False):
            self.assertFalse(A.intel_enabled(season, "historical_stats"))

    def test_unknown_module_and_none_season_are_always_off(self):
        season = self._season()
        A.set_intel_flags(self.db, season, {"historical_stats": True})
        self.db.flush()
        with mock.patch.object(A, "_intel_master_on", return_value=True):
            self.assertFalse(A.intel_enabled(season, "no_such_module"))
            self.assertFalse(A.intel_enabled(None, "historical_stats"))

    def test_set_intel_flags_ignores_junk_keys(self):
        season = self._season()
        A.set_intel_flags(self.db, season, {"bogus": True, "historical_stats": True})
        self.assertNotIn("bogus", A.intel_flags(season))
        self.assertTrue(A.intel_flags(season)["historical_stats"])


def _tour_stat(db, tour, player, user, **cols):
    from models import TournamentPlayerStats
    row = TournamentPlayerStats(tournament_id=tour.id, player_id=player.id,
                                user_id=user.id, name=player.name)
    for k, v in cols.items():
        setattr(row, k, v)
    db.add(row)
    db.flush()
    return row


def _saved_stat(db, season, player, **cols):
    from models import StatsSeasonPlayer
    row = StatsSeasonPlayer(season_id=season.id, player_id=player.id,
                            name=player.name)
    for k, v in cols.items():
        setattr(row, k, v)
    db.add(row)
    db.flush()
    return row


class SeasonRefAndFeaturedTests(AuctionIntelBase):
    """Season lines are source-tagged, and an auction's featured-competition
    refs narrow which competitions the SEASON STATS block shows."""

    def setUp(self):
        super().setUp()
        from models import Tournament, StatsSeason
        self.tour = Tournament(name="IPL 2024")
        self.db.add(self.tour)
        self.db.flush()
        self.saved = StatsSeason(name="World Cup 2023")
        self.db.add(self.saved)
        self.db.flush()
        # Kohli's base card in each competition.
        _tour_stat(self.db, self.tour, self.base, self.u1, matches=14,
                   bat_innings=14, bat_runs=700, bat_balls=500, bat_outs=12,
                   fifties=5, hundreds=1, highest_score=113)
        _saved_stat(self.db, self.saved, self.base, matches=11, bat_innings=11,
                    bat_runs=600, bat_balls=620, bat_outs=5, fifties=6,
                    hundreds=1, highest_score=103)
        self.db.commit()
        AI.invalidate()

    def test_season_lines_carry_source_tagged_refs(self):
        rows = AI.seasons(self.db, (self.base.id,))
        by_ref = {r["ref"]: r for r in rows}
        self.assertIn(f"t:{self.tour.id}", by_ref)
        self.assertIn(f"s:{self.saved.id}", by_ref)
        self.assertEqual(by_ref[f"t:{self.tour.id}"]["runs"], 700)
        self.assertEqual(by_ref[f"s:{self.saved.id}"]["runs"], 600)

    def test_featured_refs_narrow_to_the_chosen_competitions(self):
        only_tour = AI.seasons(self.db, (self.base.id,),
                               refs=[f"t:{self.tour.id}"])
        self.assertEqual([r["ref"] for r in only_tour], [f"t:{self.tour.id}"])
        # Empty / None ⇒ every competition (today's behaviour).
        self.assertEqual(len(AI.seasons(self.db, (self.base.id,), refs=[])), 2)
        self.assertEqual(len(AI.seasons(self.db, (self.base.id,))), 2)

    def test_featured_filter_shares_one_cached_base_list(self):
        # Filtering must not poison the cache for a later unfiltered read.
        AI.seasons(self.db, (self.base.id,), refs=[f"t:{self.tour.id}"])
        self.assertEqual(len(AI.seasons(self.db, (self.base.id,))), 2)

    def test_career_card_returns_blocks_and_an_html_fallback(self):
        ident = AI.resolve(self.db, "Virat Kohli").identity
        blocks, html_text = AI.career_card(self.db, ident)
        self.assertTrue(blocks)
        self.assertIn("TOTAL CMU STATS", html_text)
        # A table block is present (native rich rendering).
        self.assertTrue(any(b.get("type") == "table" for b in blocks))

    def test_seasons_card_respects_featured_refs(self):
        ident = AI.resolve(self.db, "Virat Kohli").identity
        blocks, html_text = AI.seasons_card(self.db, ident,
                                            refs=[f"s:{self.saved.id}"])
        self.assertIn("World Cup 2023", html_text)
        self.assertNotIn("IPL 2024", html_text)


class RoleGatingTests(AuctionIntelBase):
    """A card shows the stats that matter for the player's role: batting for a
    batsman, bowling for a bowler, both for an all-rounder."""

    def _card(self, name, category, bat=True, bowl=False):
        p = _player(self.db, name, "Base", 85, category=category)
        u = _user(self.db, 5000 + p.id, f"owner{p.id}")
        cols = {}
        if bat:
            cols.update(bat_inns=10, runs=400, times_out=8, balls_faced=300,
                        highest_score=90, highest_score_not_out=False, fifties=3)
        if bowl:
            cols.update(bowl_inns=10, wickets_taken=20, runs_conceded=600,
                        balls_bowled=720, best_bowl_wickets=4, best_bowl_runs=25)
        _bat_line(self.db, u, p, **cols)
        self.db.commit()
        AI.invalidate()
        return AI.resolve(self.db, name).identity

    def test_role_shows_matrix(self):
        self.assertEqual(AI._role_shows("Bowler"), (False, True))
        self.assertEqual(AI._role_shows("Batsman"), (True, False))
        self.assertEqual(AI._role_shows("Wicket Keeper"), (True, False))
        self.assertEqual(AI._role_shows("All-rounder"), (True, True))
        self.assertEqual(AI._role_shows("Allrounder"), (True, True))
        self.assertEqual(AI._role_shows(None), (True, False))

    def _captions(self, blocks):
        return {b.get("caption") for b in blocks if b.get("type") == "table"}

    def test_bowler_card_shows_bowling_not_batting(self):
        ident = self._card("Jasprit Bumrah", "Bowler", bat=False, bowl=True)
        blocks, _ = AI.career_card(self.db, ident)
        caps = self._captions(blocks)
        self.assertIn("Bowling", caps)
        self.assertNotIn("Batting", caps)

    def test_batsman_card_shows_batting_not_bowling(self):
        ident = self._card("Rohit Sharma", "Batsman", bat=True, bowl=False)
        blocks, _ = AI.career_card(self.db, ident)
        caps = self._captions(blocks)
        self.assertIn("Batting", caps)
        self.assertNotIn("Bowling", caps)

    def test_allrounder_card_shows_both(self):
        ident = self._card("Ben Stokes", "All-rounder", bat=True, bowl=True)
        blocks, _ = AI.career_card(self.db, ident)
        caps = self._captions(blocks)
        self.assertIn("Batting", caps)
        self.assertIn("Bowling", caps)


class FeaturedSeasonsServiceTests(AuctionIntelBase):
    """``auction_service.featured_seasons`` / ``set_featured_seasons`` round-trip
    and drop refs that name no real competition."""

    def setUp(self):
        super().setUp()
        from models import Tournament
        self.tour = Tournament(name="IPL 2024")
        self.db.add(self.tour)
        self.db.flush()
        self.db.commit()

    def _season(self):
        season = AuctionSeason(name="Featured Season")
        self.db.add(season)
        self.db.flush()
        return season

    def test_default_is_empty_meaning_all(self):
        self.assertEqual(A.featured_seasons(self._season()), [])

    def test_round_trips_known_refs(self):
        season = self._season()
        A.set_featured_seasons(self.db, season, [f"t:{self.tour.id}"])
        self.db.flush()
        self.assertEqual(A.featured_seasons(season), [f"t:{self.tour.id}"])

    def test_unknown_refs_are_dropped(self):
        season = self._season()
        kept = A.set_featured_seasons(
            self.db, season, [f"t:{self.tour.id}", "t:99999", "garbage", "s:1"])
        self.db.flush()
        # Only the real tournament survives; the missing/malformed refs go.
        self.assertEqual(kept, [f"t:{self.tour.id}"])
        self.assertEqual(A.featured_seasons(season), [f"t:{self.tour.id}"])

    def test_clearing_restores_all(self):
        season = self._season()
        A.set_featured_seasons(self.db, season, [f"t:{self.tour.id}"])
        A.set_featured_seasons(self.db, season, [])
        self.db.flush()
        self.assertEqual(A.featured_seasons(season), [])
        self.assertIsNone(season.featured_seasons_json)


if __name__ == "__main__":
    unittest.main()
