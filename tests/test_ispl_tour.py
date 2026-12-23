"""ISPL tournaments and the Monthly Street Cricket Championship.

Two things this phase rests on, and both are easy to break without noticing:

* ``/ispltour`` exists only because of ONE ``ChallengeLeague`` row. The
  tournament system dispatches a league's commands from that row and hangs a
  competition off its id, so if the row stops being provisioned the command
  silently disappears — no error, just nothing.
* The championship's history exists only because the street ladder's soft reset
  archives a month BEFORE zeroing it. Get the order wrong and the champion is
  lost the first time anybody plays in the new month.
"""

import unittest

from services import ispl_league as L
from services import ispl_rank_service as IR


class _DB:
    """A private in-memory database with the real schema (see test_ispl_stats)."""

    @staticmethod
    def open():
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from database import Base
        import models  # noqa: F401 — registers the tables
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        return sessionmaker(bind=engine)()

    @staticmethod
    def captains(session, names=("Ava", "Ben", "Cal")):
        from models import User
        users = []
        for i, name in enumerate(names, start=1):
            user = User(telegram_id=i, username=name.lower(),
                        first_name=name, team_name=name)
            session.add(user)
            users.append(user)
        session.commit()
        return users

    @staticmethod
    def ladder(session, user, season_key, rating, played=12, wins=6, nines=0):
        from models import IsplLadder
        row = IsplLadder(user_id=user.id, season_key=season_key, rating=rating,
                         peak_rating=rating, career_peak=rating, played=played,
                         wins=wins, losses=played - wins, draws=0, nines=nines,
                         fifty50_called=4, fifty50_won=2)
        session.add(row)
        session.commit()
        return row


class LeagueRowTests(unittest.TestCase):
    """The one row, and what it switches on."""

    def setUp(self):
        self.session = _DB.open()

    def tearDown(self):
        self.session.close()

    def test_the_row_is_provisioned_with_its_commands(self):
        row = L.ensure_league(self.session)
        self.session.commit()
        self.assertIsNotNone(row)
        self.assertEqual(row.name, L.LEAGUE_NAME)
        self.assertEqual(row.tournament_command, L.TOURNAMENT_COMMAND)
        self.assertEqual(row.fixtures_command, L.FIXTURES_COMMAND)
        self.assertTrue(row.is_active)

    def test_provisioning_twice_makes_one_row(self):
        first = L.ensure_league(self.session)
        self.session.commit()
        second = L.ensure_league(self.session)
        self.session.commit()
        self.assertEqual(first.id, second.id)
        from models import ChallengeLeague
        self.assertEqual(self.session.query(ChallengeLeague).count(), 1)

    def test_an_operators_own_command_names_are_not_overwritten(self):
        """Renaming a league's commands is the operator's call, not ours."""
        row = L.ensure_league(self.session)
        row.tournament_command = "streetcup"
        row.is_active = False
        self.session.commit()
        again = L.ensure_league(self.session)
        self.session.commit()
        self.assertEqual(again.tournament_command, "streetcup")
        self.assertFalse(again.is_active)

    def test_street_cricket_has_no_overseas_limits(self):
        row = L.ensure_league(self.session)
        self.assertEqual(row.overseas_rule_mode, "off")
        self.assertEqual((row.min_overseas, row.max_overseas), (0, 11))

    def test_the_tournament_command_resolves_once_the_row_exists(self):
        from handlers.challenge import is_tournament_command
        self.assertIsNone(is_tournament_command("ispltour", self.session))
        L.ensure_league(self.session)
        self.session.commit()
        league = is_tournament_command("ispltour", self.session)
        self.assertIsNotNone(league, "/ispltour did not resolve")
        self.assertEqual(league.name, L.LEAGUE_NAME)

    def test_the_tournament_view_commands_come_with_it(self):
        from handlers.challenge import is_tournament_view_command
        L.ensure_league(self.session)
        self.session.commit()
        for command in ("ispltourtable", "ispltourstats"):
            self.assertIsNotNone(
                is_tournament_view_command(command, self.session), command)

    def test_the_franchises_need_no_team_rows(self):
        """``_league_teams`` falls back to the built-in names."""
        from handlers.challenge import _league_teams
        row = L.ensure_league(self.session)
        self.session.commit()
        self.assertEqual(_league_teams(self.session, L.LEAGUE_KEY, row),
                         L.TEAM_NAMES)

    def test_a_renamed_league_is_not_provisioned_twice(self):
        from models import ChallengeLeague
        row = L.ensure_league(self.session)
        row.name = "Indian Street Premier League"
        self.session.commit()
        self.assertEqual(L.ensure_league(self.session).id, row.id)
        self.assertEqual(self.session.query(ChallengeLeague).count(), 1)

    def test_a_tournament_fixture_would_play_street_cricket(self):
        """A tournament draft carries the league key, which is the whole gate."""
        from handlers.challenge import is_street_draft
        self.assertTrue(is_street_draft({
            "league_key": L.LEAGUE_KEY, "is_tournament": True,
            "tournament_id": 1, "tournament_overs": 20}))

    def test_an_ispl_tournament_fixture_is_ten_overs_whatever_it_was_created_at(self):
        """The rulebook fixes the length; a 20-over ISPL fixture is not a thing."""
        from handlers import cipl_play
        self.assertTrue(cipl_play._street_match({"league_key": L.LEAGUE_KEY}))
        self.assertEqual(L.OVERS, 10)

    def test_the_boot_seed_provisions_it(self):
        import inspect
        import database
        self.assertTrue(hasattr(database, "_seed_ispl_league"))
        self.assertIn("_seed_ispl_league()", inspect.getsource(database.init_db))


class ChampionshipTests(unittest.TestCase):
    def setUp(self):
        self.session = _DB.open()
        self.users = _DB.captains(self.session)

    def tearDown(self):
        self.session.close()

    def _finish_a_month(self, season_key="2026-11"):
        for user, rating, wins, nines in zip(
                self.users, (1400, 1300, 1100), (9, 6, 3), (9, 6, 3)):
            _DB.ladder(self.session, user, season_key, rating,
                       wins=wins, nines=nines)

    def test_a_finished_month_is_archived_best_first(self):
        self._finish_a_month()
        self.assertEqual(IR.finalize_season(self.session, "2026-11"), 3)
        self.session.commit()
        podium = IR.season_podium(self.session, "2026-11")
        self.assertEqual([row.rank for row in podium], [1, 2, 3])
        self.assertEqual([row.rating for row in podium], [1400, 1300, 1100])
        self.assertEqual(podium[0].user_id, self.users[0].id)
        self.assertEqual(podium[0].division, "Gully Master")

    def test_the_street_figures_are_archived_with_the_rating(self):
        self._finish_a_month()
        IR.finalize_season(self.session, "2026-11")
        self.session.commit()
        champion = IR.season_podium(self.session, "2026-11")[0]
        self.assertEqual(champion.nines, 9)
        self.assertEqual(champion.wins, 9)
        self.assertEqual(champion.fifty50_called, 4)

    def test_archiving_a_month_twice_adds_nothing(self):
        self._finish_a_month()
        self.assertEqual(IR.finalize_season(self.session, "2026-11"), 3)
        self.session.commit()
        self.assertEqual(IR.finalize_season(self.session, "2026-11"), 0)
        self.session.commit()
        self.assertEqual(len(IR.season_podium(self.session, "2026-11")), 3)

    def test_a_captain_short_of_the_board_is_not_a_champion(self):
        _DB.ladder(self.session, self.users[0], "2026-11", 1500,
                   played=IR.MIN_GAMES_FOR_BOARD - 1, wins=1)
        self.assertEqual(IR.finalize_season(self.session, "2026-11"), 0)

    def test_the_month_is_archived_before_the_reset_destroys_it(self):
        """The whole point: a rollover must not lose the champion."""
        self._finish_a_month()
        # One captain plays in the new month; the other two never touch theirs.
        row = IR.get_row(self.session, self.users[0].id, create=True,
                         live_key="2026-12")
        self.session.commit()
        self.assertEqual(row.season_key, "2026-12")
        self.assertEqual(row.rating, IR.RS.soft_reset(1400))
        self.assertEqual(row.played, 0, "the new month starts clean")
        self.assertEqual(row.nines, 0)
        podium = IR.season_podium(self.session, "2026-11")
        self.assertEqual(len(podium), 3, "the whole month must be archived")
        self.assertEqual(podium[0].rating, 1400)
        self.assertEqual(podium[0].nines, 9)

    def test_the_champions_list_is_one_row_a_month_most_recent_first(self):
        for season_key, rating in (("2026-09", 1200), ("2026-10", 1350),
                                   ("2026-11", 1400)):
            _DB.ladder(self.session, self.users[0], season_key, rating)
            _DB.ladder(self.session, self.users[1], season_key, rating - 100)
            IR.finalize_season(self.session, season_key)
            self.session.commit()
            # Clear the ladder so the next month can be seeded on top.
            from models import IsplLadder
            self.session.query(IsplLadder).delete()
            self.session.commit()
        listed = IR.champions(self.session)
        self.assertEqual([key for key, _row in listed],
                         ["2026-11", "2026-10", "2026-09"])
        self.assertTrue(all(row.rank == 1 for _key, row in listed))

    def test_an_empty_or_missing_season_archives_nothing_and_does_not_raise(self):
        self.assertEqual(IR.finalize_season(self.session, "2026-01"), 0)
        self.assertEqual(IR.finalize_season(self.session, None), 0)
        self.assertEqual(IR.finalize_season(self.session, ""), 0)


class ChampionCardTests(unittest.TestCase):
    def setUp(self):
        from handlers import isplrank
        self.H = isplrank

        class _Champion:
            rating = 1420
            wins = 11
            played = 14
            nines = 9

        class _User:
            first_name = "Ava"
            team_name = ""
            username = "ava"

        self.row = _Champion()
        self.user = _User()

    def test_the_history_lists_a_month_and_its_champion(self):
        text = self.H.render_champions([("2026-11", self.row, self.user)])
        self.assertIn("2026-11", text)
        self.assertIn("Ava", text)
        self.assertIn("1420", text)
        self.assertIn("11W of 14", text)
        self.assertIn("9×9️⃣", text)

    def test_no_finished_month_says_how_the_title_is_decided(self):
        text = self.H.render_champions([])
        self.assertIn("No month has finished yet", text)
        self.assertIn("/isplrank board", text)

    def test_the_board_names_the_championship(self):
        from tests.test_ispl_rank import _Row
        row = _Row(rating=1290, played=12)
        text = self.H.render_board([(1, row, self.user)], "2026-12")
        self.assertIn("Monthly Street Cricket Championship", text)
        self.assertIn("/isplrank champions", text)

    def test_every_history_word_routes_there(self):
        for word in ("champions", "champs", "history", "winners"):
            self.assertIn(word, self.H.CHAMPION_WORDS)
        # And a board word still goes to the board.
        self.assertFalse(self.H.BOARD_WORDS & self.H.CHAMPION_WORDS)

    def test_the_history_is_valid_telegram_html(self):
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

        for text in (self.H.render_champions([("2026-11", self.row, self.user)]),
                     self.H.render_champions([])):
            parser = _Balance()
            parser.feed(text)
            self.assertEqual(parser.stack, [], text)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
