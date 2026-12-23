"""The ISPL street ladder — `/isplrank`.

A second ladder beside the all-formats one, so the things worth pinning are:
it rates ISPL matches and nothing else, a bot match or a sim never touches it,
the street figures land on the right captain across the innings swap, and a
*forced* over-8 50-50 is not counted as a call the captain made.
"""

import unittest
from unittest import mock

from services import ispl_rank_service as IR
from services import ranked_service as RS


class _Match:
    """A completed two-captain match row, as ``post_match`` hands one over."""

    def __init__(self, user1=7, user2=9, mid=1, fmt="ISPL", end_reason=None):
        from services.match_outcome import END_COMPLETED
        self.id = mid
        self.user1_id = user1
        self.user2_id = user2
        self.user3_id = None
        self.winner_id = user1
        self.match_format = fmt
        self.overs = 10
        self.status = "completed"
        self.margin_type = "runs"
        self.end_reason = end_reason or END_COMPLETED


def _finished_state(first=7, second=9, **over):
    """A completed ISPL state: ``first`` batted first, ``second`` chased."""
    state = {
        "ispl": True, "match_format": "ISPL", "innings": 2,
        "inn1_bat_team_id": first, "bat_team_id": second, "bowl_team_id": first,
        "inn1_bat_stats": {"1": {"nines": 2}, "2": {"nines": 1}},
        "inn1_fifty50": {"over": 6, "target": 16, "resolved": True, "met": True},
        "bat_stats": {"1": {"nines": 1}},
        "fifty50": {"over": 7, "target": 16, "resolved": True, "met": False},
    }
    state.update(over)
    return state


class DivisionTests(unittest.TestCase):
    def test_the_bands_cover_every_rating_and_are_named_for_the_game(self):
        for rating in (0, 1, 1049, 1050, 1149, 1250, 1349, 1450, 9999):
            name, emoji = IR.division_for(rating)
            self.assertTrue(name and emoji, rating)
        self.assertEqual(IR.division_for(0)[0], "Street Rookie")
        self.assertEqual(IR.division_for(9999)[0], "Street Legend")

    def test_the_bands_match_the_all_formats_ladder(self):
        """A captain who knows one ladder should read the other at a glance."""
        self.assertEqual([floor for floor, _n, _e in IR.DIVISIONS],
                         [floor for floor, _n, _e, _c, _g in RS.DIVISIONS])

    def test_the_next_rung_is_reported_until_the_top(self):
        name, emoji, need = IR.next_division(1400)
        self.assertEqual(name, "Street Legend")
        self.assertEqual(need, 50)
        self.assertIsNone(IR.next_division(1500))


class EligibilityTests(unittest.TestCase):
    def test_an_ispl_match_rates(self):
        self.assertIsNone(IR.unrated_reason(_Match(), _finished_state()))

    def test_a_t20_never_touches_the_street_ladder(self):
        reason = IR.unrated_reason(_Match(fmt="T20"), {"innings": 2})
        self.assertEqual(reason, "not an ISPL match")

    def test_a_ten_over_t20_is_not_street_cricket(self):
        """Read the rules flag, not the over count."""
        self.assertFalse(IR.is_street_match(_Match(fmt="T20"), {"overs": 10}))
        self.assertTrue(IR.is_street_match(_Match(fmt="T20"), {"ispl": True}))

    def test_practice_never_rates(self):
        for flag in ("is_vsbot", "is_bot_match", "is_bot_vs_bot"):
            reason = IR.unrated_reason(_Match(), _finished_state(**{flag: True}))
            self.assertIn("practice", reason or "", flag)

    def test_an_unranked_or_spectated_match_never_rates(self):
        for flag in ("unranked", "stats_disabled", "is_spectator"):
            reason = IR.unrated_reason(_Match(), _finished_state(**{flag: True}))
            self.assertEqual(reason, "unranked match mode", flag)

    def test_a_match_that_does_not_count_for_stats_never_rates(self):
        reason = IR.unrated_reason(_Match(), _finished_state(), count_result=False)
        self.assertEqual(reason, "this match does not count for stats")

    def test_an_abandoned_match_never_rates(self):
        from services.match_outcome import END_AUTO
        reason = IR.unrated_reason(_Match(end_reason=END_AUTO), _finished_state())
        self.assertEqual(reason, "match was not played to completion")

    def test_a_one_captain_match_never_rates(self):
        reason = IR.unrated_reason(_Match(user1=7, user2=7), _finished_state())
        self.assertEqual(reason, "not a two-captain match")
        reason = IR.unrated_reason(_Match(user2=None), _finished_state())
        self.assertEqual(reason, "not a two-captain match")


class StreetFigureTests(unittest.TestCase):
    """The figures must follow the captain through the innings swap."""

    def test_each_captain_gets_their_own_innings(self):
        state = _finished_state(first=7, second=9)
        self.assertEqual(IR.street_figures(state, 7), (3, 1, 1))
        self.assertEqual(IR.street_figures(state, 9), (1, 1, 0))

    def test_somebody_who_did_not_play_has_nothing(self):
        self.assertEqual(IR.street_figures(_finished_state(), 99), (0, 0, 0))

    def test_a_forced_fifty50_is_not_a_call_the_captain_made(self):
        """Over 8 is compulsory when you decline — crediting it is a lie."""
        state = _finished_state(
            inn1_fifty50={"over": 8, "forced": True, "resolved": True, "met": True})
        nines, called, won = IR.street_figures(state, 7)
        self.assertEqual((called, won), (0, 0))
        self.assertEqual(nines, 3, "the nines still count")

    def test_a_first_innings_record_survives_the_innings_break(self):
        """``reset_innings_state`` wipes it; ``end_first_innings`` archives it."""
        from services import cipl_match, ispl_rules
        import sys
        sys.path.insert(0, "tests")
        from test_bot_match_flow import _make_xi
        state = cipl_match.build_cipl_state(
            match_id=1, overs=10, bat_user_id=7, bowl_user_id=9,
            bat_user_tg=70, bowl_user_tg=90, bat_xi=_make_xi(80, 0),
            bowl_xi=_make_xi(78, 5000), bat_team_name="A", bowl_team_name="B",
            chat_id=1, pitch_type="Hard", ispl=True)
        state["fifty50"] = {"over": 6, "resolved": True, "met": True}
        state["tape_overs"] = [3]
        state["batting_pp"] = 4
        cipl_match.end_first_innings(state)
        self.assertEqual(state["inn1_fifty50"]["over"], 6)
        self.assertEqual(state["inn1_tape_overs"], [3])
        self.assertEqual(state["inn1_batting_pp"], 4)
        # And the live innings really was reset for the chase.
        self.assertIsNone(state["fifty50"])
        self.assertEqual(state["tape_overs"], [])
        self.assertIsNone(ispl_rules.fifty50_over_of(state))

    def test_an_empty_state_reports_zeroes_rather_than_guessing(self):
        self.assertEqual(IR.street_figures({}, 7), (0, 0, 0))
        self.assertEqual(IR.street_figures(None, 7), (0, 0, 0))

    def test_a_corrupt_nine_count_is_skipped_not_fatal(self):
        state = _finished_state()
        state["inn1_bat_stats"]["3"] = {"nines": "lots"}
        self.assertEqual(IR.street_figures(state, 7)[0], 3)


class _Row:
    """A stand-in for an ``IsplLadder`` row."""

    def __init__(self, rating=1000, played=0, season_key="2026-12"):
        self.user_id = 1
        self.season_key = season_key
        self.rating = self.peak_rating = self.career_peak = rating
        self.played = played
        self.wins = self.losses = self.draws = 0
        self.nines = self.fifty50_called = self.fifty50_won = 0


class RatingMoveTests(unittest.TestCase):
    def test_a_win_raises_and_a_loss_lowers(self):
        winner, loser = _Row(), _Row()
        up = IR._apply_change(winner, +24, 1.0)
        down = IR._apply_change(loser, -24, 0.0)
        self.assertEqual((up["after"], up["delta"]), (1024, 24))
        self.assertEqual((down["after"], down["delta"]), (976, -24))
        self.assertEqual((winner.wins, winner.losses), (1, 0))
        self.assertEqual((loser.wins, loser.losses), (0, 1))
        self.assertEqual(winner.played, 1)

    def test_a_tie_is_recorded_as_a_draw(self):
        row = _Row()
        IR._apply_change(row, 0, 0.5)
        self.assertEqual((row.wins, row.losses, row.draws), (0, 0, 1))

    def test_a_rating_never_falls_below_the_floor(self):
        row = _Row(rating=IR.MIN_RATING)
        self.assertEqual(IR._apply_change(row, -500, 0.0)["after"], IR.MIN_RATING)

    def test_peaks_only_ever_rise(self):
        row = _Row(rating=1200)
        row.peak_rating = row.career_peak = 1300
        IR._apply_change(row, -50, 0.0)
        self.assertEqual((row.peak_rating, row.career_peak), (1300, 1300))
        IR._apply_change(row, +200, 1.0)
        self.assertEqual((row.peak_rating, row.career_peak), (1350, 1350))

    def test_crossing_a_band_is_reported(self):
        promoted = IR._apply_change(_Row(rating=1040), +20, 1.0)
        self.assertTrue(promoted["promoted"])
        self.assertEqual(promoted["division"], "Gully Regular")
        relegated = IR._apply_change(_Row(rating=1055), -20, 0.0)
        self.assertTrue(relegated["relegated"])
        self.assertEqual(relegated["division"], "Street Rookie")


class ApplyResultTests(unittest.TestCase):
    """``apply_result`` with the database seams stubbed out."""

    def setUp(self):
        self.rows = {7: _Row(), 9: _Row()}
        patches = [
            mock.patch.object(IR.RS, "_live_key", lambda session: "2026-12"),
            mock.patch.object(IR.RS, "_pair_games_recent",
                              lambda *a, **k: 0),
            mock.patch.object(IR, "get_row",
                              lambda session, uid, create=False, live_key=None:
                              self.rows.get(uid)),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_rated_match_moves_both_captains_in_opposite_directions(self):
        out = IR.apply_result(None, _Match(), _finished_state(), winner_id=7)
        self.assertTrue(out["rated"])
        self.assertGreater(out["players"][7]["delta"], 0)
        self.assertLess(out["players"][9]["delta"], 0)
        self.assertEqual(out["players"][7]["delta"], -out["players"][9]["delta"])

    def test_the_street_figures_land_on_the_right_captain(self):
        IR.apply_result(None, _Match(), _finished_state(), winner_id=7)
        self.assertEqual(self.rows[7].nines, 3)
        self.assertEqual(self.rows[9].nines, 1)
        self.assertEqual(
            (self.rows[7].fifty50_called, self.rows[7].fifty50_won), (1, 1))
        self.assertEqual(
            (self.rows[9].fifty50_called, self.rows[9].fifty50_won), (1, 0))

    def test_a_tie_moves_both_towards_each_other(self):
        self.rows[7].rating = 1200
        out = IR.apply_result(None, _Match(), _finished_state(), tie=True)
        self.assertTrue(out["rated"])
        self.assertLess(out["players"][7]["delta"], 0)
        self.assertGreater(out["players"][9]["delta"], 0)

    def test_a_match_with_no_winner_and_no_tie_is_refused(self):
        out = IR.apply_result(None, _Match(), _finished_state(), winner_id=None)
        self.assertFalse(out["rated"])
        self.assertEqual(out["reason"], "no winner")

    def test_the_pair_cap_blocks_a_farmed_rematch(self):
        with mock.patch.object(IR.RS, "_pair_games_recent",
                               lambda *a, **k: RS.PAIR_DAILY_CAP):
            out = IR.apply_result(None, _Match(), _finished_state(), winner_id=7)
        self.assertFalse(out["rated"])
        self.assertIn("daily cap", out["reason"])
        self.assertEqual(self.rows[7].played, 0, "the row must not have moved")

    def test_a_non_ispl_match_is_refused_before_anything_is_touched(self):
        out = IR.apply_result(None, _Match(fmt="T20"), {"innings": 2},
                              winner_id=7)
        self.assertFalse(out["rated"])
        self.assertEqual(out["reason"], "not an ISPL match")
        self.assertEqual(self.rows[7].played, 0)


class CardTests(unittest.TestCase):
    def setUp(self):
        from handlers import isplrank
        self.H = isplrank

        class _User:
            first_name = "Rahul"
            team_name = ""
            username = "rahul"
        self.user = _User()

    def test_a_captain_who_has_never_played_is_told_how_to_start(self):
        text = self.H.render_card(self.user, None, None)
        self.assertIn("No ranked street matches", text)
        self.assertIn("/ispl", text)
        self.assertIn("never rate", text)

    def test_a_played_card_shows_the_street_figures(self):
        row = _Row(rating=1290, played=12)
        row.wins, row.losses = 8, 4
        row.nines, row.fifty50_called, row.fifty50_won = 7, 6, 4
        text = self.H.render_card(self.user, row, 3)
        self.assertIn("Tape Ball Pro", text)
        self.assertIn("1290", text)
        self.assertIn("#3 this season", text)
        self.assertIn("7 street runs", text)
        self.assertIn("4/6 hit (67%)", text)

    def test_a_captain_without_a_fifty50_is_not_shown_a_zero_rate(self):
        row = _Row(rating=1100, played=3)
        self.assertIsNone(self.H._success_line(row))
        self.assertNotIn("50-50 overs:", self.H.render_card(self.user, row, 1))

    def test_a_captain_short_of_the_board_is_told_how_many_more(self):
        row = _Row(rating=1010, played=1)
        text = self.H.render_card(self.user, row, None)
        self.assertIn(f"{IR.MIN_GAMES_FOR_BOARD - 1} more match", text)

    def test_an_empty_board_says_what_puts_you_on_it(self):
        text = self.H.render_board([], "2026-12")
        self.assertIn(str(IR.MIN_GAMES_FOR_BOARD), text)

    def test_the_board_lists_divisions_and_what_rates(self):
        row = _Row(rating=1290, played=12)
        row.wins, row.losses, row.nines = 8, 4, 7
        text = self.H.render_board([(1, row, self.user)], "2026-12")
        self.assertIn("Rahul", text)
        self.assertIn("7×9️⃣", text)
        self.assertIn("Street Legend", text)
        self.assertIn("/sim ISPL", text)

    def test_the_cards_are_valid_telegram_html(self):
        from html.parser import HTMLParser

        class _Balance(HTMLParser):
            def __init__(self):
                super().__init__()
                self.stack = []

            def handle_starttag(self, tag, attrs):
                self.stack.append(tag)

            def handle_endtag(self, tag):
                assert self.stack and self.stack[-1] == tag, f"</{tag}>"
                self.stack.pop()

        row = _Row(rating=1290, played=12)
        row.nines, row.fifty50_called, row.fifty50_won = 7, 6, 4
        for text in (self.H.render_card(self.user, row, 3),
                     self.H.render_card(self.user, None, None),
                     self.H.render_board([(1, row, self.user)], "2026-12", "You: 1")):
            parser = _Balance()
            parser.feed(text)
            self.assertEqual(parser.stack, [], text)


class PostMatchCardTests(unittest.TestCase):
    def _card(self, street):
        from services.post_match import render_card
        return render_card({"ispl_rank": street}, {})

    def test_the_street_ladder_gets_its_own_line(self):
        text = self._card({"rated": True, "players": {
            7: {"after": 1024, "delta": 24, "emoji": "🥈", "nines": 3,
                "fifty50_called": 1, "fifty50_won": 1},
            9: {"after": 976, "delta": -24, "emoji": "🥉", "relegated": True,
                "division": "Street Rookie", "nines": 0,
                "fifty50_called": 0, "fifty50_won": 0}}})
        self.assertIn("Street ladder", text)
        self.assertIn("+24", text)
        self.assertIn("-24", text)
        self.assertIn("Street runs", text)
        self.assertIn("1/1", text)
        self.assertIn("⬇️", text)

    def test_a_non_ispl_match_says_nothing_about_the_street_ladder(self):
        """post_match drops the key entirely, so the card stays clean."""
        from services.post_match import render_card
        self.assertNotIn("Street ladder", render_card({"ranked": {}}, {}))

    def test_an_unrated_street_match_says_why(self):
        text = self._card({"rated": False,
                           "reason": "bot matches are practice — they never rate"})
        self.assertIn("Street ladder unrated", text)
        self.assertIn("practice", text)


class CommandTests(unittest.TestCase):
    def test_isplrank_is_registered(self):
        import re
        from pathlib import Path
        src = Path("bot.py").read_text(encoding="utf-8")
        names = set()
        for entry in re.findall(r'CommandHandler\(\s*(\[[^\]]*\])', src):
            names.update(re.findall(r'"([a-z0-9_]+)"', entry))
        self.assertIn("isplrank", names)

    def test_a_board_word_routes_to_the_board(self):
        from handlers.isplrank import BOARD_WORDS
        self.assertIn("board", BOARD_WORDS)
        self.assertIn("top", BOARD_WORDS)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
