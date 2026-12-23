"""ISPL street statistics — the figures no ordinary scorecard records.

Three things are easy to get silently wrong here and all three are pinned:
a nine must never be counted as a six, the tape-ball spell has to be credited
to the bowler who actually bowled it (the match state records *which* overs
carried the tape ball, not whose), and a replayed match completion must not
double every row.
"""

import os
import tempfile
import unittest

from services import ispl_stats_service as IS


def _rid(player_id):
    return str(1000 + player_id)


def _xi(player_ids, names=None):
    names = names or {}
    return [{"roster_id": 1000 + pid, "player_id": pid,
             "name": names.get(pid, f"P{pid}")} for pid in player_ids]


def _state(bat1=None, bowl1=None, bat2=None, bowl2=None,
           first_ids=(1, 2, 3), second_ids=(4, 5, 6), user_a=10, user_b=20):
    """A completed ISPL state: ``first_ids`` batted first for ``user_a``."""
    return {
        "ispl": True, "innings": 2,
        "inn1_bat_team_id": user_a, "inn1_bowl_team_id": user_b,
        "bat_team_id": user_b, "bowl_team_id": user_a,
        "inn1_bat_xi": _xi(first_ids), "inn1_bowl_xi": _xi(second_ids),
        "bat_xi": _xi(second_ids), "bowl_xi": _xi(first_ids),
        "inn1_bat_stats": bat1 or {},
        "inn1_bowl_stats": bowl1 or {},
        "bat_stats": bat2 or {},
        "bowl_stats": bowl2 or {},
    }


class _DB:
    """A private in-memory database with the real schema.

    Built with its own engine and sessionmaker rather than by repointing
    ``database``'s global one: every service here takes a session as an
    argument, so nothing needs patching, and a combined run of the suites
    cannot end up writing into this one's database (the repo already has
    cross-suite pollution; see CLAUDE.md).
    """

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
    def seed(session, count=6):
        """Two captains and ``count`` cricketers."""
        from models import Player, User
        users = []
        for tg, name in ((1, "Ava"), (2, "Ben")):
            user = User(telegram_id=tg, username=name.lower(),
                        first_name=name, team_name=name)
            session.add(user)
            users.append(user)
        players = []
        for i in range(count):
            player = Player(name=f"Street{i}", country="India",
                            category="Bowler" if i > 2 else "Batsman",
                            rating=80, bat_rating=80, bowl_rating=80,
                            bat_hand="Right", bowl_hand="Right",
                            bowl_style="Fast", is_active=True)
            session.add(player)
            players.append(player)
        session.commit()
        return users, players

    @staticmethod
    def match(session, a, b):
        from models import Match
        row = Match(user1_id=a.id, user2_id=b.id, winner_id=a.id, overs=10,
                    status="completed", end_reason="completed",
                    margin_type="runs")
        session.add(row)
        session.commit()
        return row


class CollectTests(unittest.TestCase):
    """``collect`` maps roster ids to real players and sums both innings."""

    @classmethod
    def setUpClass(cls):
        cls.session = _DB.open()
        cls.users, cls.players = _DB.seed(cls.session)

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def _collect(self, **kwargs):
        ids = [p.id for p in self.players]
        state = _state(first_ids=ids[:3], second_ids=ids[3:],
                       user_a=self.users[0].id, user_b=self.users[1].id,
                       **kwargs)
        return IS.collect(self.session, state)

    def test_a_batter_with_nines_is_collected_against_the_real_player(self):
        pid = self.players[0].id
        rows = self._collect(bat1={_rid(pid): {"nines": 2, "runs": 44,
                                               "balls": 20, "fours": 3,
                                               "sixes": 1}})
        self.assertEqual(set(rows), {pid})
        self.assertEqual(rows[pid]["nines"], 2)
        self.assertEqual(rows[pid]["bat_runs"], 44)
        self.assertEqual(rows[pid]["user_id"], self.users[0].id)

    def test_a_nine_is_never_counted_as_a_six(self):
        pid = self.players[0].id
        rows = self._collect(bat1={_rid(pid): {"nines": 3, "sixes": 1}})
        self.assertEqual(rows[pid]["nines"], 3)
        self.assertEqual(rows[pid]["bat_sixes"], 1)

    def test_a_cricketer_with_no_street_figure_is_left_out(self):
        """Their ordinary figures are already in the scorecard."""
        pid = self.players[1].id
        rows = self._collect(bat1={_rid(pid): {"runs": 60, "balls": 30,
                                               "sixes": 4, "nines": 0}})
        self.assertEqual(rows, {})

    def test_the_tape_spell_is_credited_to_the_bowler_who_bowled_it(self):
        pid = self.players[3].id
        rows = self._collect(bowl1={_rid(pid): {"tape_overs": 2,
                                                "tape_runs": 11,
                                                "tape_wickets": 3}})
        self.assertEqual(rows[pid]["tape_overs"], 2)
        self.assertEqual(rows[pid]["tape_wickets"], 3)
        self.assertEqual(rows[pid]["user_id"], self.users[1].id)

    def test_both_innings_are_summed_for_a_player_who_batted_and_bowled(self):
        pid = self.players[0].id
        rows = self._collect(
            bat1={_rid(pid): {"nines": 2}},
            bowl2={_rid(pid): {"tape_overs": 1, "tape_runs": 14,
                               "fifty50_bowled": 1, "fifty50_defended": 0}})
        self.assertEqual(rows[pid]["nines"], 2)
        self.assertEqual(rows[pid]["tape_overs"], 1)
        self.assertEqual(rows[pid]["fifty50_bowled"], 1)

    def test_an_unknown_roster_id_is_ignored_not_fatal(self):
        rows = self._collect(bat1={"999999": {"nines": 5}})
        self.assertEqual(rows, {})

    def test_a_corrupt_figure_is_skipped(self):
        pid = self.players[0].id
        rows = self._collect(bat1={_rid(pid): {"nines": "three", "runs": 10}})
        self.assertEqual(rows, {}, "nothing countable means no row")

    def test_an_abandoned_first_innings_is_still_collected(self):
        """``innings`` 1 means the live keys are the only innings there is."""
        pid = self.players[0].id
        ids = [p.id for p in self.players]
        state = _state(first_ids=ids[:3], second_ids=ids[3:],
                       user_a=self.users[0].id, user_b=self.users[1].id,
                       bat1={_rid(pid): {"nines": 1}})
        state["innings"] = 1
        rows = IS.collect(self.session, state)
        self.assertEqual(rows[pid]["nines"], 1)


class RecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = _DB.open()
        cls.users, cls.players = _DB.seed(cls.session)

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def _write(self, **kwargs):
        ids = [p.id for p in self.players]
        state = _state(first_ids=ids[:3], second_ids=ids[3:],
                       user_a=self.users[0].id, user_b=self.users[1].id,
                       **kwargs)
        match = _DB.match(self.session, *self.users)
        written = IS.record_match(self.session, match, state)
        self.session.commit()
        return match, state, written

    def test_a_match_writes_a_row_per_cricketer_with_a_street_figure(self):
        from models import IsplPlayerStat
        before = self.session.query(IsplPlayerStat).count()
        _match, _state, written = self._write(
            bat1={_rid(self.players[0].id): {"nines": 2}},
            bowl1={_rid(self.players[3].id): {"tape_overs": 1, "tape_runs": 6}})
        self.assertEqual(written, 2)
        self.assertEqual(self.session.query(IsplPlayerStat).count(), before + 2)

    def test_replaying_a_completion_updates_rather_than_doubles(self):
        from models import IsplPlayerStat
        match, state, _ = self._write(
            bat1={_rid(self.players[0].id): {"nines": 2}})
        count = (self.session.query(IsplPlayerStat)
                 .filter(IsplPlayerStat.match_id == match.id).count())
        IS.record_match(self.session, match, state)
        self.session.commit()
        self.assertEqual(
            self.session.query(IsplPlayerStat)
            .filter(IsplPlayerStat.match_id == match.id).count(), count)

    def test_a_non_ispl_match_writes_nothing(self):
        ids = [p.id for p in self.players]
        state = _state(first_ids=ids[:3], second_ids=ids[3:],
                       user_a=self.users[0].id, user_b=self.users[1].id,
                       bat1={_rid(self.players[0].id): {"nines": 2}})
        state["ispl"] = False
        match = _DB.match(self.session, *self.users)
        self.assertEqual(IS.record_match(self.session, match, state), 0)

    def test_a_match_with_no_street_figures_writes_nothing(self):
        _match, _state, written = self._write(
            bat1={_rid(self.players[0].id): {"runs": 50, "sixes": 3}})
        self.assertEqual(written, 0)

    def test_practice_is_recorded_too(self):
        """A nine is a nine whoever was in the other dugout."""
        ids = [p.id for p in self.players]
        state = _state(first_ids=ids[:3], second_ids=ids[3:],
                       user_a=self.users[0].id, user_b=self.users[1].id,
                       bat1={_rid(self.players[0].id): {"nines": 4}})
        state["is_bot_match"] = True
        match = _DB.match(self.session, *self.users)
        self.assertEqual(IS.record_match(self.session, match, state), 1)


class BoardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = _DB.open()
        cls.users, cls.players = _DB.seed(cls.session)
        ids = [p.id for p in cls.players]
        state = _state(
            first_ids=ids[:3], second_ids=ids[3:],
            user_a=cls.users[0].id, user_b=cls.users[1].id,
            bat1={_rid(ids[0]): {"nines": 2, "runs": 44},
                  _rid(ids[1]): {"nines": 5, "runs": 70}},
            bowl1={_rid(ids[3]): {"tape_overs": 2, "tape_runs": 11,
                                  "tape_wickets": 3, "fifty50_bowled": 2,
                                  "fifty50_defended": 2},
                   _rid(ids[4]): {"tape_overs": 2, "tape_runs": 30,
                                  "tape_wickets": 1, "fifty50_bowled": 1,
                                  "fifty50_defended": 1}})
        match = _DB.match(cls.session, *cls.users)
        IS.record_match(cls.session, match, state)
        cls.session.commit()
        cls.ids = ids

    @classmethod
    def tearDownClass(cls):
        cls.session.close()

    def test_the_nines_board_ranks_on_nines(self):
        rows = IS.board(self.session, "nines")
        self.assertEqual([r["nines"] for r in rows], [5, 2])
        self.assertEqual(rows[0]["name"], "Street1")

    def test_a_board_only_lists_players_with_that_figure(self):
        """A batter with no tape over does not belong on the tape board."""
        names = {r["name"] for r in IS.board(self.session, "tape")}
        self.assertEqual(names, {"Street3", "Street4"})
        self.assertNotIn("Street0", names)

    def test_the_fifty50_board_ranks_on_overs_defended_not_a_percentage(self):
        """Both are on 100%; the one who did it twice leads."""
        rows = IS.board(self.session, "fifty50")
        self.assertEqual(rows[0]["name"], "Street3")
        self.assertEqual(rows[0]["fifty50_defended"], 2)
        self.assertEqual(IS.fifty50_rate(rows[0]), 100)
        self.assertEqual(IS.fifty50_rate(rows[1]), 100)

    def test_the_tape_board_ranks_on_wickets_then_on_runs(self):
        rows = IS.board(self.session, "tape")
        self.assertEqual([r["tape_wickets"] for r in rows], [3, 1])
        self.assertEqual(IS.tape_economy(rows[0]), 5.5)

    def test_mine_narrows_the_board_to_one_captains_squads(self):
        theirs = {r["name"] for r in
                  IS.board(self.session, "nines", user_id=self.users[1].id)}
        mine = {r["name"] for r in
                IS.board(self.session, "nines", user_id=self.users[0].id)}
        self.assertEqual(mine, {"Street0", "Street1"})
        self.assertEqual(theirs, set())

    def test_an_unknown_board_falls_back_to_the_nines(self):
        self.assertEqual(IS.board(self.session, "nonsense"),
                         IS.board(self.session, "nines"))

    def test_a_player_card_sums_their_whole_record(self):
        card = IS.player_card(self.session, self.ids[3])
        self.assertEqual(card["tape_overs"], 2)
        self.assertEqual(card["fifty50_defended"], 2)
        self.assertEqual(card["matches"], 1)

    def test_a_player_with_no_street_record_has_no_card(self):
        self.assertIsNone(IS.player_card(self.session, self.ids[2]))

    def test_the_rates_are_none_rather_than_zero_when_nothing_was_bowled(self):
        """A bowler who has bowled no tape over has no economy, not 0.0."""
        self.assertIsNone(IS.tape_economy({"tape_overs": 0, "tape_runs": 0}))
        self.assertIsNone(IS.fifty50_rate({"fifty50_bowled": 0}))
        self.assertIsNone(IS.tape_economy(None))


class EngineFigureTests(unittest.TestCase):
    """The figures have to be recorded as the over is bowled."""

    def _over(self, ball_runs, tape=False, fifty50=None):
        import sys
        sys.path.insert(0, "tests")
        from test_ispl_engine import _ispl_state, _run_over
        state = _ispl_state()
        if tape:
            state["tape_overs"] = [1]
        if fifty50 is not None:
            state["fifty50"] = fifty50
        _run_over(state, ball_runs)
        return state["bowl_stats"][str(state["prev_bowler_rid"])]

    def test_a_tape_over_is_recorded_on_its_bowler(self):
        stat = self._over([1, 1, 1, 1, 1, 1], tape=True)
        self.assertEqual(stat["tape_overs"], 1)
        self.assertEqual(stat["tape_runs"], 6)

    def test_an_ordinary_over_records_no_tape_spell(self):
        stat = self._over([1, 1, 1, 1, 1, 1])
        self.assertEqual(stat["tape_overs"], 0)
        self.assertEqual(stat["tape_runs"], 0)

    def test_a_bowler_who_holds_the_fifty50_over_is_credited(self):
        stat = self._over([0, 1, 0, 1, 0, 1],
                          fifty50={"over": 1, "target": 16, "resolved": False})
        self.assertEqual(stat["fifty50_bowled"], 1)
        self.assertEqual(stat["fifty50_defended"], 1)

    def test_a_bowler_taken_for_the_target_is_not_credited_with_defending(self):
        stat = self._over([4, 4, 4, 4, 4, 4],
                          fifty50={"over": 1, "target": 16, "resolved": False})
        self.assertEqual(stat["fifty50_bowled"], 1)
        self.assertEqual(stat["fifty50_defended"], 0)

    def test_a_forced_fifty50_still_credits_whoever_bowled_it(self):
        """On a forced over 8 the batting captain never named a bowler."""
        stat = self._over([0, 0, 0, 0, 0, 0],
                          fifty50={"over": 1, "target": 16, "forced": True,
                                   "bowler_rid": None, "resolved": False})
        self.assertEqual(stat["fifty50_bowled"], 1)
        self.assertEqual(stat["fifty50_defended"], 1)

    def test_the_sim_records_the_same_figures(self):
        import random
        import sys
        sys.path.insert(0, "tests")
        from test_bot_match_flow import _make_xi
        from services import sim_match
        from services.match_formats import FORMATS
        random.seed(11)
        match = sim_match.simulate_match(
            _make_xi(84, 0), _make_xi(82, 5000), 10, "Flat", "A", "B",
            fmt=FORMATS["ISPL"])
        for key in ("innings1", "innings2"):
            innings = match[key]
            stats = [innings["bowl_stats"].get(id(p), {})
                     for p in innings["bowl_plan"]]
            self.assertTrue(any(s.get("tape_overs") for s in stats),
                            f"{key}: no tape over was recorded on a bowler")
            self.assertTrue(any(s.get("fifty50_bowled") for s in stats),
                            f"{key}: no 50-50 over was recorded on a bowler")

    def test_a_non_ispl_match_records_no_street_figures(self):
        import random
        import sys
        sys.path.insert(0, "tests")
        from test_bot_match_flow import _make_xi
        from services import sim_match
        random.seed(11)
        match = sim_match.simulate_match(
            _make_xi(84, 0), _make_xi(82, 5000), 20, "Flat", "A", "B")
        for stat in match["innings1"]["bowl_stats"].values():
            self.assertEqual(stat.get("tape_overs", 0), 0)
            self.assertEqual(stat.get("fifty50_bowled", 0), 0)


class HandlerTests(unittest.TestCase):
    def setUp(self):
        from handlers import isplstats
        self.H = isplstats
        self.rows = [
            {"player_id": 1, "name": "Virat", "matches": 4, "nines": 7,
             "bat_runs": 180, "tape_overs": 0, "tape_runs": 0,
             "tape_wickets": 0, "fifty50_bowled": 0, "fifty50_defended": 0},
            {"player_id": 2, "name": "Bumrah", "matches": 3, "nines": 0,
             "bat_runs": 10, "tape_overs": 5, "tape_runs": 31,
             "tape_wickets": 6, "fifty50_bowled": 3, "fifty50_defended": 2},
        ]

    def test_every_board_word_resolves(self):
        for word, kind in (("9s", "nines"), ("street", "nines"),
                           ("5050", "fifty50"), ("50-50", "fifty50"),
                           ("tape", "tape"), ("tapeball", "tape")):
            self.assertEqual(self.H._board_kind(word), kind, word)
        self.assertIsNone(self.H._board_kind("virat"))

    def test_an_empty_board_says_how_to_fill_it(self):
        text = self.H.render_board("nines", [])
        self.assertIn("Nothing on this board yet", text)
        self.assertIn("/ispl", text)

    def test_each_board_shows_its_own_figure(self):
        self.assertIn("7</b>×9️⃣", self.H.render_board("nines", self.rows))
        self.assertIn("2</b>/3 defended",
                      self.H.render_board("fifty50", self.rows))
        self.assertIn("6</b>w in 5 tape overs",
                      self.H.render_board("tape", self.rows))

    def test_the_mine_scope_is_named_and_drops_the_hint(self):
        text = self.H.render_board("nines", self.rows, mine=True)
        self.assertIn("your squads", text)
        self.assertNotIn("/isplstats mine", text)

    def test_a_player_card_lists_only_the_figures_they_have(self):
        text = self.H.render_player(self.rows[1])
        self.assertIn("50-50 overs: 2 defended of 3 bowled (67%)", text)
        self.assertIn("5 overs, 6w for 31", text)
        self.assertNotIn("street run", text, "Bumrah has hit no nines")

    def test_a_card_for_nobody_is_none(self):
        self.assertIsNone(self.H.render_player(None))

    def test_the_boards_are_valid_telegram_html(self):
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

        texts = [self.H.render_board(k, self.rows) for k in IS.BOARDS]
        texts += [self.H.render_board("nines", []),
                  self.H.render_player(self.rows[1])]
        for text in texts:
            parser = _Balance()
            parser.feed(text)
            self.assertEqual(parser.stack, [], text)

    def test_the_tabs_mark_the_active_board_and_keep_the_scope(self):
        markup = self.H._rows_keyboard("tape", mine=True)
        buttons = markup.inline_keyboard[0]
        self.assertEqual(len(buttons), len(IS.BOARDS))
        active = [b for b in buttons if b.text.startswith("•")]
        self.assertEqual(len(active), 1)
        self.assertIn("tape", active[0].callback_data)
        self.assertTrue(all(b.callback_data.endswith("_mine") for b in buttons))

    def test_isplstats_is_registered_with_its_callback(self):
        import re
        from pathlib import Path
        src = Path("bot.py").read_text(encoding="utf-8")
        names = set()
        for entry in re.findall(r'CommandHandler\(\s*(\[[^\]]*\])', src):
            names.update(re.findall(r'"([a-z0-9_]+)"', entry))
        self.assertIn("isplstats", names)
        self.assertIn("isplst_", src)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
