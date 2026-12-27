"""Morale, unity, captain, crowd and team talks: felt in a match, seen by the
captains, and never changing a tournament that was already running."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import _tour_fixture
from tests.test_dynamics_realpost import _DynCase, _bat_line, _filler


def setUpModule():
    _tour_fixture.setup_module_db()


def tearDownModule():
    _tour_fixture.teardown_module_db()


def _xi(base, captain="Batsman"):
    kinds = [captain, "Batsman", "Wicket Keeper", "All-rounder", "Bowler"]
    return [{"roster_id": base + n, "category": kind, "bat_rating": 80, "bowl_rating": 80} for n, kind in enumerate(kinds)]


class DressingRoomTests(_DynCase):
    def setUp(self):
        super().setUp()
        from services import dressing_room
        self.room = dressing_room
        self.fx = self.fixtures(1)[0]
        self.a = self.by_id(self.fx.team1_id)
        self.b = self.by_id(self.fx.team2_id)

    def by_id(self, tid):
        from models import TournamentTeam
        return self.session.get(TournamentTeam, tid)

    def snapshot(self, strength="light", **one):
        side = {"tournament_team_id": self.a.id, "captain_roster_id": None, "xi": _xi(100), "morale": 50, "unity": 50, "cpi": 50}
        return self.td.build_match_snapshot(
            self.session, tournament_id=self.tour.id, ball_format="T20", sides=[{**side, **one}], strength=strength)["sides"][0]

    def finish(self, fx, *, lines=None, match_id=7001, talk=None, **result):
        lines = lines or [_bat_line(101, 1001, 40, 30)] + _filler(110, 1001, 10) + _filler(200, 1002, 11)
        self._complete(fx, lines=lines, match_id=match_id, **result)
        state = self._state(fx, 101, "Batsman", None, None)
        state["dynamics"]["sides"][0]["talk"] = talk
        return state

    def test_the_captain_bonus_is_the_same_on_every_level(self):
        for strength in ("light", "normal", "strong"):
            for role, wants in (("Batsman", {0: (1, 0), 1: (1, 0), 2: (1, 0), 3: (0, 0), 4: (0, 0)}),
                                ("Bowler", {0: (0, 1), 1: (0, 0), 2: (0, 0), 3: (0, 0), 4: (0, 1)}),
                                ("All-rounder", {n: (.5, .5) for n in range(5)})):
                got = self.snapshot(strength, xi=_xi(100, role), captain_roster_id=100)["rating_deltas"]
                self.assertEqual({n: (got[100 + n]["bat"], got[100 + n]["bowl"]) for n in range(5)}, wants, (strength, role))

    def test_a_stronger_level_is_felt_more_and_light_is_as_before(self):
        worth = [self.snapshot(s, morale=80, unity=70)["rating_deltas"][101]["bat"] for s in ("light", "normal", "strong")]
        self.assertAlmostEqual(worth[0], .8 * (.6 * .6 + .4 * .4), places=3)
        self.assertTrue(worth[0] < 1 < worth[1] < worth[2])
        # Nothing new reaches a tournament on light.
        self.assertEqual(self.snapshot("light", home=True, fans=40000, talk="attack")["rating_deltas"][101], {"bat": 0, "bowl": 0})

    def test_the_crowd_helps_only_the_home_team_and_has_a_limit(self):
        points = lambda **more: self.snapshot("normal", **more)["rating_deltas"][101]["bat"]
        self.assertEqual((points(fans=40000), points(home=True, fans=None)), (0, 0))
        self.assertTrue(0 < points(home=True, fans=10000) < points(home=True, fans=40000) == points(home=True, fans=10**7) == .6)

    def test_a_talk_is_a_trade_never_a_gift(self):
        points = lambda talk: self.snapshot("normal", talk=talk)["rating_deltas"][101]
        self.assertEqual(points("attack"), {"bat": 1, "bowl": -.7})
        self.assertEqual(points("calm"), {"bat": -1, "bowl": .7})     # the exact opposite
        self.assertEqual(points("together"), {"bat": 0, "bowl": 0})
        self.assertIsNone(self.snapshot("normal", talk="nonsense")["talk"])

    def test_a_talk_does_nothing_on_light(self):
        self.assertIsNone(self.snapshot("light", talk="attack")["talk"])

    def test_the_streak_is_the_one_of_that_match(self):
        from models import TournamentTeamDynamicsEvent as Event
        for n, result in enumerate(("win", "win", "loss"), 1):
            self.session.add(Event(tournament_id=self.tour.id, tournament_team_id=self.a.id, source_match_id=n, seq=n, result_type=result,
                                   morale_input_json="{}", unity_input_json="{}", version=1))
        self.session.flush()
        self.assertEqual([self.td._run(self.session, self.a, n) for n in (1, 2, 3)], [1, 2, -1])

    def test_the_match_reads_the_tournament_and_the_home_team(self):
        from models import ClubProfile
        self.tour.dynamics_strength = "normal"
        self.fx.home_team_id = self.a.id
        self.a.morale = 90
        self.session.add(ClubProfile(club_key=self.td.club_key_for_tteam(self.a), kind="challenge", fans=40000))
        self.session.commit()
        snap = self.td.prepare_match_snapshot(self.tour.id, [
            {"challenge_team_id": self.b.challenge_team_id, "xi": _xi(200), "talk": "calm"},
            {"challenge_team_id": self.a.challenge_team_id, "xi": _xi(100)}], reserved_fixture_id=self.fx.id)
        away, home = snap["sides"]
        self.assertEqual((away["talk"], away["rating_deltas"][201]), ("calm", {"bat": -1, "bowl": .7}))
        self.assertAlmostEqual(home["rating_deltas"][101]["bat"], 2 * .6 * .8 + .6, places=3)

    def test_a_talk_changes_what_the_result_does(self):
        moved = {}
        for talk in (None, "attack", "calm", "together"):
            state = self.finish(self.fx, talk=talk)
            self.td.record_match_dynamics(self.session, state, self.fx)
            self.session.flush()
            moved[talk] = self.a.morale - 50, self.a.unity - 50
            self.assertEqual(self.fx._spirit_report[0]["talk"], talk)
            self.td.reverse_match_dynamics(self.session, self.fx)
            self.session.flush()
            self.assertEqual((self.a.morale, self.a.unity), (50, 50))
        self.assertTrue(moved["attack"][0] > moved[None][0] > moved["calm"][0] > 0)
        self.assertGreaterEqual(moved["together"][1], moved[None][1] + 2)

    def test_an_injured_player_does_not_cost_unity(self):
        from models import TournamentInjury
        first, second = [f for f in self.fixtures(1) + self.fixtures(2) if self.a.id in (f.team1_id, f.team2_id)][:2]
        eleven = lambda uid, base: _filler(base, uid, 11)
        slot = lambda f: 1001 if f.team1_id == self.a.id else 1002
        self._complete(first, lines=eleven(slot(first), 100), match_id=1)
        # 105 to 108 are out; 111 to 114 come in.
        lines = [line for line in eleven(slot(second), 100) if line["roster_id"] not in range(105, 109)]
        lines += _filler(111, slot(second), 4)
        self._complete(second, lines=lines, match_id=2)
        cont = lambda: self.td._xi_continuity(self.session, {}, self.a, second)
        self.assertEqual(cont()["voluntary_changes"], 4)
        for rid in range(105, 109):
            self.session.add(TournamentInjury(tournament_id=self.tour.id, tournament_team_id=self.a.id, roster_id=rid, player_name="P",
                                              injury_type="Knock", severity="niggle", matches_out=1, matches_remaining=0,
                                              tournament_match_id=first.id, served_json=json.dumps([second.id])))
        self.session.flush()
        self.assertEqual((cont()["voluntary_changes"], cont()["xi_overlap"]), (0, 1.0))

    def test_a_title_is_worth_more_than_a_playoff_win_and_old_rows_stay(self):
        rc = self.tdc.DEFAULTS["reputation"]
        playoff, title = {"stage": "eliminator"}, {"stage": "final", "title": True}
        old = [self.td._rep_delta("win", f, rc) for f in (playoff, title)]
        new = [self.td._rep_delta("win", f, rc, whole_stage=True) for f in (playoff, title)]
        self.assertEqual(old, [1.5, 1.5])
        self.assertTrue(new[1] > new[0] > 1.5)

    def test_rows_from_before_fold_as_they_did(self):
        from models import TournamentTeamDynamicsEvent as Event
        for n in range(1, 5):
            self.session.add(Event(tournament_id=self.tour.id, tournament_team_id=self.a.id, source_match_id=n, seq=n, result_type="win",
                                   morale_input_json="{}", unity_input_json="{}", version=1))
        self.session.flush()
        self.td.recompute_team_dynamics(self.session, self.a.id)
        before = self.a.unity
        for row in self.session.query(Event).filter_by(tournament_team_id=self.a.id):
            row.version = 2
        self.session.flush()
        self.td.recompute_team_dynamics(self.session, self.a.id)
        self.assertGreater(self.a.unity, before)    # a run of wins now brings a team together

    def test_a_chase_won_with_the_tail_is_a_comeback(self):
        self.finish(self.fx, winner_slot="2")
        self.fx.inn1_runs, self.fx.inn2_runs, self.fx.inn2_wickets = 150, 151, 8
        self.assertTrue(self.td._detect_comeback(self.fx, self.b))
        self.assertFalse(self.td._detect_comeback(self.fx, self.a))
        self.fx.inn2_wickets = 3
        self.assertFalse(self.td._detect_comeback(self.fx, self.b))

    def test_the_result_card_says_what_moved_and_why(self):
        self.a.name = "A & B"
        state = self.finish(self.fx, talk="attack")
        self.td.record_match_dynamics(self.session, state, self.fx)
        text = self.room.news(self.fx._spirit_report)
        self.assertIn("<b>A &amp; B</b>", text)
        for part in ("Morale 50 →", "won", "team talk: 🔥 Attack", "Fans +"):
            self.assertIn(part, text)
        # Recording it again changes nothing, so it says nothing.
        del self.fx._spirit_report
        self.td.record_match_dynamics(self.session, state, self.fx)
        self.assertFalse(hasattr(self.fx, "_spirit_report"))
        self.assertIsNone(self.room.news(None))

    def test_before_the_toss(self):
        self.tour.dynamics_strength = "normal"
        self.fx.home_team_id = self.b.id
        self.session.commit()
        text, talks = self.room.brief(self.session, self.tour, self.a.name.upper(), self.b.name)
        self.assertTrue(talks)
        self.assertIn(f"<b>{self.b.name}</b> 🏠", text)
        self.assertIn("No captain set, so no captain bonus", text)
        self.assertIn("Attack: +1.0 batting, −0.7 bowling today", text)
        self.assertIn("Stay calm: +0.7 bowling, −1.0 batting today", text)
        self.tour.dynamics_strength = "light"
        self.assertFalse(self.room.brief(self.session, self.tour, self.a.name, self.b.name)[1])
        self.assertIsNone(self.room.brief(self.session, self.tour, self.a.name, "Nobody"))
        self.tour.dynamics_enabled = False
        self.session.commit()
        self.assertIsNone(self.room.brief(self.session, self.tour, self.a.name, self.b.name))

    def test_the_match_day_card_gets_the_figures(self):
        from services.s7 import matchday
        self.a.morale = 81
        self.session.commit()
        view = matchday.view_of(self.session, self.tour, self.a.name, self.b.name)
        self.assertEqual(view["spirit"][0][0], 81)
        tall = matchday.draw(view).height
        self.assertEqual(tall - matchday.draw({**view, "spirit": None}).height, matchday.ROW)


class TeamTalkButtonTests(unittest.TestCase):
    def setUp(self):
        from handlers import challenge
        self.c = challenge
        self.draft = {"draft_id": 5, "chat_id": -1, "is_tournament": True, "tournament_id": 1, "host_tg_id": 11, "target_tg_id": 22,
                      "host": {"name": "Asha <3"}, "target": {"name": "Ravi"}, "host_team": "A", "target_team": "B"}
        self.sent = []

        async def send(chat_id, text, **more):
            self.sent.append((text, more["reply_markup"]))
            return SimpleNamespace(message_id=9)
        self.context = SimpleNamespace(bot=SimpleNamespace(send_message=send), bot_data={challenge._challenge_team_draft_key(5): self.draft})

    def press(self, who, key):
        said, edits = [], []

        async def answer(text, show_alert=False):
            said.append(text)

        async def edit(text, **more):
            edits.append(text)
        query = SimpleNamespace(data=f"cl_talk_5_{key}", from_user=SimpleNamespace(id=who), answer=answer, edit_message_text=edit,
                                message=SimpleNamespace(reply_markup=None))
        asyncio.run(self.c.challenge_talk_callback(SimpleNamespace(callback_query=query), self.context))
        return said[0], edits

    def test_each_captain_picks_in_secret(self):
        with mock.patch.object(self.c, "_dressing_room", return_value=("ROOM", True)):
            asyncio.run(self.c._send_dressing_room(self.context, self.draft))
        text, keyboard = self.sent[0]
        self.assertEqual((text, len(keyboard.inline_keyboard[0]), self.draft["setup_msg_ids"]), ("ROOM", 3, [9]))
        said, edits = self.press(11, "attack")
        self.assertIn("Attack", said)
        self.assertEqual(edits, ["ROOM\n\n✅ Asha &lt;3 gave a team talk."])    # who, never what
        self.assertEqual(self.press(11, "calm")[1], [])                        # changed quietly
        self.assertIn("Only the two captains", self.press(33, "calm")[0])
        self.assertEqual(self.draft["team_talks"], {"11": "calm"})
        self.context.bot_data.clear()
        self.assertIn("too late", self.press(22, "calm")[0])

    def test_trouble_never_stops_the_toss_and_other_matches_have_none(self):
        with mock.patch.object(self.c, "_dressing_room", side_effect=RuntimeError):
            asyncio.run(self.c._send_dressing_room(self.context, self.draft))
        with mock.patch.object(self.c, "_dressing_room", return_value=("ROOM", True)) as made:
            for change in ({"is_tournament": False}, {"vs_bot": True}, {"standalone_super_over": True}):
                asyncio.run(self.c._send_dressing_room(self.context, {**self.draft, **change}))
        made.assert_not_called()
        self.assertEqual(self.sent, [])


del _DynCase


if __name__ == "__main__":
    unittest.main()
