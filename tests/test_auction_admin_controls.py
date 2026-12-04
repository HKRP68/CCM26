"""The auctioneer's player controls: reinstate, force next, unsold in bulk,
and the bid ladder.

What is pinned here:

  • **/areinstate is /awithdraw's opposite.** A withdrawn (or unsold) player
    goes back to the tail of the queue with no trace of his last time on the
    block; a sold or live one is refused.
  • **/aforce puts one player next.** Live with an empty block, he opens at
    once; otherwise he is first in the queue and nothing on the block moves.
    A withdrawn player is brought back on the way.
  • **/arecall undoes a sale and runs the player again, next.** The buyer is
    refunded through the ledger, every bid is voided, and he is first in the
    queue; nothing on the block moves.
  • **/aunsold 67, 88 only touches players nobody has bought or bid on**, and
    names every one it skipped rather than refusing the batch.
  • **The bid ladder can be set by command and website**, is parsed once, and
    applies from the next raise.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_auction_bidding import (  # noqa: E402,F401  (module fixtures)
    ALICE, NOW, AuctionCase, setUpModule, tearDownModule)


class ReinstateTests(AuctionCase):

    def setUp(self):
        super().setUp()
        self.build_pool()

    def test_a_withdrawn_player_goes_back_to_the_tail_of_the_queue(self):
        lots = self.A.queued_lots(self.session, self.season)
        first, last = lots[0], lots[-1]
        self.A.withdraw_lot(self.session, self.season, first)
        self.session.commit()
        lot = self.A.reinstate_lot(self.session, self.season, first)
        self.session.commit()
        self.assertEqual(self.A.LOT_QUEUED, lot.status)
        self.assertGreater(lot.lot_no, last.lot_no)

    def test_an_unsold_player_can_be_reinstated_too(self):
        lot = self.start()
        self.A.pass_lot(self.session, self.season, lot)
        self.session.commit()
        lot = self.A.reinstate_lot(self.session, self.season, lot)
        self.assertEqual(self.A.LOT_QUEUED, lot.status)

    def test_a_queued_or_sold_player_is_refused(self):
        queued = self.A.queued_lots(self.session, self.season)[1]
        with self.assertRaises(self.A.AuctionError):
            self.A.reinstate_lot(self.session, self.season, queued)
        lot = self.start()
        self.A.place_bid(self.session, self.season, lot, self.mumbai,
                         lot.base_price_lakh, now=NOW, by_tg_id=ALICE)
        lot = self.A.sell_lot(self.session, self.season, lot, now=NOW)
        with self.assertRaises(self.A.AuctionError) as caught:
            self.A.reinstate_lot(self.session, self.season, lot)
        self.assertIn("undo the sale", str(caught.exception).lower())


class ForceNextTests(AuctionCase):

    def setUp(self):
        super().setUp()
        self.build_pool()

    def test_forced_before_the_start_is_the_first_lot(self):
        wanted = self.A.queued_lots(self.session, self.season)[-1]
        lot, opened = self.A.force_next(self.session, self.season, wanted)
        self.session.commit()
        self.assertFalse(opened)
        self.assertEqual(wanted.id, self.start().id)

    def test_forced_while_a_lot_is_up_waits_for_it(self):
        standing = self.start()
        wanted = self.A.queued_lots(self.session, self.season)[-1]
        lot, opened = self.A.force_next(self.session, self.season, wanted,
                                        now=NOW)
        self.session.commit()
        self.assertFalse(opened)
        self.assertEqual(standing.id,
                         self.A.current_lot(self.session, self.season).id)
        self.assertEqual(wanted.id,
                         self.A.next_queued(self.session, self.season.id).id)

    def test_forced_on_an_empty_block_opens_at_once(self):
        standing = self.start()
        self.A.pass_lot(self.session, self.season, standing)
        self.session.commit()
        wanted = self.A.queued_lots(self.session, self.season)[-1]
        lot, opened = self.A.force_next(self.session, self.season, wanted,
                                        now=NOW)
        self.session.commit()
        self.assertTrue(opened)
        self.assertEqual(self.A.LOT_ON_BLOCK, lot.status)
        self.assertEqual(wanted.id, self.season.current_lot_id)

    def test_a_withdrawn_player_is_brought_back_and_put_first(self):
        wanted = self.A.queued_lots(self.session, self.season)[2]
        self.A.withdraw_lot(self.session, self.season, wanted)
        self.session.commit()
        self.A.force_next(self.session, self.season, wanted)
        self.session.commit()
        self.assertEqual(wanted.id,
                         self.A.next_queued(self.session, self.season.id).id)

    def test_the_lot_on_the_block_cannot_be_forced(self):
        standing = self.start()
        with self.assertRaises(self.A.AuctionError):
            self.A.force_next(self.session, self.season, standing)


class WithdrawServiceTests(AuctionCase):
    """/awithdraw never guesses between two players who share a name.

    The pool holds two Virat Kohlis — a Base card and an Icon version, two
    different ``player_id``s under one name — so "withdraw Virat Kohli" is the
    textbook ambiguous case the chooser exists for.
    """

    def setUp(self):
        super().setUp()
        self.build_pool()

    def test_candidates_return_every_lot_that_shares_the_name(self):
        both = self.A.withdraw_candidates(self.session, self.season,
                                          "Virat Kohli")
        self.assertEqual(2, len(both))
        self.assertTrue(all(lot.name == "Virat Kohli" for lot in both))
        # Told apart by the rating on the card — exactly what the buttons show.
        self.assertEqual({97, 99}, {lot.rating for lot in both})

    def test_a_unique_substring_resolves_to_one(self):
        hits = self.A.withdraw_candidates(self.session, self.season, "Bumrah")
        self.assertEqual(1, len(hits))
        self.assertEqual("Jasprit Bumrah", hits[0].name)

    def test_an_exact_name_wins_over_a_longer_substring(self):
        # "Virat Kohli" is a substring of nothing else here, but the exact
        # branch must still be the one that fires — both Virats, not a guess.
        hits = self.A.withdraw_candidates(self.session, self.season,
                                          "virat kohli")
        self.assertEqual(2, len(hits))

    def test_an_unknown_name_matches_nothing(self):
        self.assertEqual([], self.A.withdraw_candidates(
            self.session, self.season, "Nobody At All"))

    def test_withdrawing_an_already_withdrawn_player_is_refused(self):
        lot = self.A.withdraw_candidates(self.session, self.season, "Bumrah")[0]
        self.A.withdraw_lot(self.session, self.season, lot)
        self.session.commit()
        with self.assertRaises(self.A.AuctionError) as caught:
            self.A.withdraw_lot(self.session, self.season, lot)
        self.assertIn("already withdrawn", str(caught.exception).lower())


class RecallTests(AuctionCase):

    def setUp(self):
        super().setUp()
        self.build_pool()

    def sell_first(self):
        lot = self.start()
        self.A.place_bid(self.session, self.season, lot, self.mumbai,
                         lot.base_price_lakh, now=NOW, by_tg_id=ALICE)
        lot = self.A.sell_lot(self.session, self.season, lot, now=NOW)
        self.session.commit()
        return lot

    def test_the_buyer_is_refunded_and_the_player_opens_afresh(self):
        before = int(self.mumbai.purse_remaining_lakh)
        sold = self.sell_first()
        self.assertLess(int(self.mumbai.purse_remaining_lakh), before)
        lot, opened = self.A.recall_sale(self.session, self.season, sold,
                                         now=NOW)
        self.session.commit()
        mumbai = self.A.franchises(self.session, self.season.id)[0]
        self.assertEqual(before, int(mumbai.purse_remaining_lakh))
        self.assertEqual(0, int(mumbai.squad_size))
        self.assertEqual([], self.A.squad(self.session, mumbai.id))
        self.assert_ledger_agrees("after a recall")
        # Live with an empty block: straight back under the hammer, no bid.
        self.assertTrue(opened)
        self.assertEqual(self.A.LOT_ON_BLOCK, lot.status)
        self.assertEqual(sold.id, self.season.current_lot_id)
        self.assertIsNone(lot.current_bidder_id)
        self.assertIsNone(lot.current_bid_lakh)
        self.assertIsNone(lot.sold_to_id)

    def test_recall_leaves_the_rest_of_the_queue_numbers_alone(self):
        sold = self.sell_first()
        self.A.open_next_lot(self.session, self.season, now=NOW)
        self.session.commit()
        before = {lot.id: lot.lot_no for lot in self.A.queued_lots(self.session, self.season)}
        self.A.recall_sale(self.session, self.season, sold, now=NOW)
        self.session.commit()
        after = {lot.id: lot.lot_no for lot in self.A.queued_lots(self.session, self.season)
                 if lot.id != sold.id}
        self.assertEqual(before, after)

    def test_a_stale_second_recall_cannot_refund_the_same_sale_twice(self):
        from database import get_session
        from models import AuctionLot, AuctionSeason
        sold = self.sell_first()
        other = get_session()
        try:
            stale_season = other.get(AuctionSeason, self.season.id)
            stale_lot = other.get(AuctionLot, sold.id)
            self.A.recall_sale(self.session, self.season, sold, now=NOW)
            self.session.commit()
            with self.assertRaises(self.A.AuctionError):
                self.A.recall_sale(other, stale_season, stale_lot, now=NOW)
            other.rollback()
            self.assert_ledger_agrees('one recall across stale sessions')
            refunds = [r for r in self.A.ledger(self.session, self.mumbai.id)
                       if r.kind == self.A.LEDGER_REFUND]
            self.assertEqual(1, len(refunds))
        finally:
            other.close()

    def test_recalled_while_a_lot_is_up_waits_for_it(self):
        sold = self.sell_first()
        standing = self.A.open_next_lot(self.session, self.season, now=NOW)
        self.session.commit()
        lot, opened = self.A.recall_sale(self.session, self.season, sold,
                                         now=NOW)
        self.session.commit()
        self.assertFalse(opened)
        self.assertEqual(self.A.LOT_QUEUED, lot.status)
        self.assertEqual(standing.id,
                         self.A.current_lot(self.session, self.season).id)
        self.assertEqual(sold.id,
                         self.A.next_queued(self.session, self.season.id).id)

    def test_a_finished_auction_comes_back_paused_with_him_first(self):
        sold = self.sell_first()
        self.season.status = self.A.STATUS_COMPLETED
        self.session.commit()
        lot, opened = self.A.recall_sale(self.session, self.season, sold,
                                         now=NOW)
        self.session.commit()
        self.assertFalse(opened)
        self.assertEqual(self.A.STATUS_PAUSED, self.season.status)
        self.assertEqual(sold.id,
                         self.A.next_queued(self.session, self.season.id).id)

    def test_unsold_and_published_are_refused(self):
        queued = self.A.queued_lots(self.session, self.season)[1]
        with self.assertRaises(self.A.AuctionError):
            self.A.recall_sale(self.session, self.season, queued)
        sold = self.sell_first()
        self.season.published_at = NOW
        self.session.commit()
        with self.assertRaises(self.A.AuctionError) as caught:
            self.A.recall_sale(self.session, self.season, sold)
        self.assertIn("published", str(caught.exception).lower())


class BulkUnsoldTests(AuctionCase):

    def setUp(self):
        super().setUp()
        self.build_pool()

    def test_lot_numbers_and_names_both_resolve(self):
        lots = self.A.queued_lots(self.session, self.season)
        found, misses = self.A.find_lots(
            self.session, self.season,
            f"{lots[0].lot_no}, #{lots[1].lot_no} {lots[2].lot_no}, "
            f"Rinku, 999, Nobody")
        self.assertEqual([lots[0].id, lots[1].id, lots[2].id],
                         [lot.id for lot in found[:3]])
        self.assertEqual("Rinku Singh", found[3].name)
        self.assertEqual(["999", "Nobody"], [token for token, _ in misses])

    def test_queued_players_go_unsold_without_opening(self):
        lots = self.A.queued_lots(self.session, self.season)
        done, skipped = self.A.mark_unsold(self.session, self.season,
                                           lots[2:4])
        self.session.commit()
        self.assertEqual(2, len(done))
        self.assertEqual([], skipped)
        for lot in lots[2:4]:
            self.session.refresh(lot)
            self.assertEqual(self.A.LOT_UNSOLD, lot.status)

    def test_sold_and_bid_on_players_are_skipped_by_name(self):
        lot = self.start()
        self.A.place_bid(self.session, self.season, lot, self.mumbai,
                         lot.base_price_lakh, now=NOW, by_tg_id=ALICE)
        sold = self.A.sell_lot(self.session, self.season, lot, now=NOW)
        live = self.A.open_next_lot(self.session, self.season, now=NOW)
        self.A.place_bid(self.session, self.season, live, self.mumbai,
                         live.base_price_lakh, now=NOW, by_tg_id=ALICE)
        waiting = self.A.next_queued(self.session, self.season.id)
        self.session.commit()

        done, skipped = self.A.mark_unsold(self.session, self.season,
                                           [sold, live, waiting])
        self.session.commit()
        self.assertEqual([waiting.id], [lot.id for lot in done])
        reasons = {lot.id: why for lot, why in skipped}
        self.assertIn("Mumbai", reasons[sold.id])
        self.assertIn("standing bid", reasons[live.id])
        self.session.refresh(live)
        self.assertEqual(self.A.LOT_ON_BLOCK, live.status)

    def test_emptying_the_queue_in_setup_does_not_finish_the_auction(self):
        lots = self.A.queued_lots(self.session, self.season)
        self.A.mark_unsold(self.session, self.season, lots)
        self.session.commit()
        self.assertEqual(self.A.STATUS_SETUP, self.season.status)
        self.assertFalse(self.season.accelerated_done)

    def test_a_lot_opened_after_it_was_read_is_not_marked_unsold(self):
        from models import AuctionLot
        lot = self.A.queued_lots(self.session, self.season)[0]
        (self.session.query(AuctionLot).filter(AuctionLot.id == lot.id)
         .update({"status": self.A.LOT_ON_BLOCK},
                 synchronize_session=False))
        done, skipped = self.A.mark_unsold(self.session, self.season, [lot])
        self.assertEqual([], done)
        self.assertIn("just gone on the block", skipped[0][1])

    def test_the_lot_on_the_block_is_passed_when_nobody_bid(self):
        live = self.start()
        done, _ = self.A.mark_unsold(self.session, self.season, [live])
        self.session.commit()
        self.session.refresh(live)
        self.assertEqual(self.A.LOT_UNSOLD, live.status)
        self.assertIsNone(self.season.current_lot_id)


class IncrementTests(AuctionCase):

    def test_a_ladder_parses_sorts_and_gets_a_catch_all(self):
        rules = self.A.parse_increment_rules("5:20L, 2:10L, 10 = 25L")
        self.assertEqual(
            [{"upto_lakh": 200, "step_lakh": 10},
             {"upto_lakh": 500, "step_lakh": 20},
             {"upto_lakh": 1000, "step_lakh": 25},
             {"upto_lakh": 0, "step_lakh": 25}], rules)

    def test_a_single_amount_is_a_flat_step(self):
        self.assertEqual([{"upto_lakh": 0, "step_lakh": 25}],
                         self.A.parse_increment_rules("25L"))

    def test_a_step_bigger_than_its_band_is_refused(self):
        with self.assertRaises(self.A.AuctionError) as caught:
            self.A.parse_increment_rules("2:10")
        self.assertIn("10L", str(caught.exception))

    def test_two_catch_alls_are_refused(self):
        with self.assertRaises(self.A.AuctionError):
            self.A.parse_increment_rules("25L, 50L")

    def test_saving_changes_the_next_minimum_bid(self):
        self.build_pool()
        lot = self.start()
        self.A.place_bid(self.session, self.season, lot, self.mumbai,
                         lot.base_price_lakh, now=NOW, by_tg_id=ALICE)
        self.A.set_increment_rules(self.session, self.season,
                                   self.A.parse_increment_rules("1L"))
        self.assertEqual(lot.current_bid_lakh + 1,
                         self.A.next_min_bid(self.season, lot))
        self.A.set_increment_rules(self.session, self.season, None)
        self.assertEqual(self.A.DEFAULT_INCREMENT_RULES,
                         self.A.increment_rules(self.season))


if __name__ == "__main__":
    unittest.main()
