"""The ISPL league's own teams, as an admin set them up in Challenge Data.

This is what /ispltour and the ISPL bot match play with. ``CisplPickerTests``
covers /cispl itself: the host picks any Challenge Data league and a team, the
guest a team from the same league. The six built-in franchises are only the fallback for an ISPL league nobody has
configured. Reading the wrong source is silent: the match starts, with somebody
else's eleven.
"""

import asyncio
import json
import os
import random
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from services import ispl_league as L
from tests.test_ispl_league import _catalogue

ROLES = (["Batsman"] * 5 + ["Wicket Keeper"] * 2 + ["All-rounder"] * 3
         + ["Bowler"] * 4)


class _LeagueDb(unittest.TestCase):
    def setUp(self):
        import database
        import models  # noqa: F401 — registers the tables
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.engine = create_engine(f"sqlite:///{self.path}",
                                    connect_args={"check_same_thread": False})
        database.Base.metadata.create_all(self.engine)
        self.saved = database.SessionLocal, database.engine
        database.SessionLocal = sessionmaker(bind=self.engine, autoflush=False)
        database.engine = self.engine
        self.session = database.SessionLocal()
        self.league = L.ensure_league(self.session)
        self.session.commit()

    def tearDown(self):
        import database
        self.session.close()
        database.SessionLocal, database.engine = self.saved
        self.engine.dispose()
        os.unlink(self.path)

    def _team(self, name, short=None, size=14, league=None):
        from models import ChallengePlayer, ChallengeTeam, Player
        team = ChallengeTeam(league_id=(league or self.league).id, name=name,
                             short_name=short)
        self.session.add(team)
        self.session.flush()
        for i, role in enumerate(ROLES[:size]):
            card = dict(category=role, rating=80 - i, country="India",
                        bat_hand="Right", bowl_hand="Right",
                        bowl_style="Fast", bat_rating=70, bowl_rating=60)
            master = Player(name=f"{name} {i}", version="Base", **card)
            self.session.add(master)
            self.session.flush()
            self.session.add(ChallengePlayer(
                team_id=team.id, source_player_id=master.id, name=master.name,
                sort_order=i, details_json=json.dumps(
                    {"name": master.name, "source_player_id": master.id, **card})))
        self.session.commit()
        return team


class ChallengeDataTests(_LeagueDb):
    def _draft(self, host, target, **extra):
        return {"league_key": L.LEAGUE_KEY, "league_name": "ISPL",
                "host_team": host, "target_team": target,
                "teams": [host, target],
                "ispl_squads": L.build_squads(pool=_catalogue()), **extra}

    def _names(self, draft, side="host"):
        from handlers import challenge as ch
        return [p.name for p in ch._query_team_players(self.session, draft, side)]

    def test_the_picker_offers_the_admins_teams(self):
        from handlers import challenge as ch
        record = ch._get_challenge_league_record(self.session, L.LEAGUE_KEY)
        self.assertEqual(ch._league_teams(self.session, L.LEAGUE_KEY, record),
                         L.TEAM_NAMES)
        self._team("Delhi Heroes")
        self.assertEqual(ch._league_teams(self.session, L.LEAGUE_KEY, record),
                         ["Delhi Heroes"])

    def test_the_squad_is_the_admins_with_or_without_a_pinned_id(self):
        from handlers import challenge as ch
        self._team("Delhi Heroes")
        draft = self._draft("Delhi Heroes", "Delhi Heroes")
        expected = [f"Delhi Heroes {i}" for i in range(14)]
        self.assertEqual(self._names(draft), expected)
        ch._pin_team_identity(draft, "host", self.session)
        self.assertTrue(draft["host_team_id"])
        self.assertEqual(self._names(draft), expected)

    def test_an_admin_team_with_a_built_in_name_wins(self):
        from handlers import challenge as ch
        self._team("Mumbai Gullies", short="MUM")
        self.assertEqual(self._names(self._draft("Mumbai Gullies", "x"))[0],
                         "Mumbai Gullies 0")
        self.assertEqual(ch._team_short_code(
            "Mumbai Gullies", L.LEAGUE_KEY, self.session), "MUM")

    def test_an_empty_admin_team_is_not_filled_with_other_players(self):
        self._team("Mumbai Gullies", size=0)
        self.assertEqual(self._names(self._draft("Mumbai Gullies", "x")), [])

    def test_an_unconfigured_league_still_plays_the_built_in_squads(self):
        draft = self._draft(L.TEAM_NAMES[0], L.TEAM_NAMES[1])
        self.assertEqual(self._names(draft),
                         [c["name"] for c in draft["ispl_squads"][L.TEAM_NAMES[0]]])

    def test_adding_a_team_mid_setup_does_not_swap_the_squad(self):
        """The two sources number players differently, so ids would mix."""
        name = L.TEAM_NAMES[0]
        draft = self._draft(name, L.TEAM_NAMES[1])
        before = self._names(draft)
        self._team(name)
        self.assertEqual(self._names(draft), before)
        self.assertEqual(self._names(self._draft(name, "x"))[0], f"{name} 0")

    def test_a_match_is_built_and_played_from_challenge_data(self):
        """XI, bench and master-card ids, then an innings on street rules."""
        from handlers import challenge as ch, cipl_play
        from services import bot_captain, cipl_match as cm
        self._team("Delhi Heroes")
        self._team("Pune Lanes")
        draft = self._draft("Delhi Heroes", "Pune Lanes")
        xis = {}
        for side in ("host", "target"):
            ids = [int(p.id) for p in ch._query_team_players(
                self.session, draft, side)][2:13]
            ch._challenge_xi_selection(draft, side)["player_ids"] = ids
            xis[side] = cipl_play.build_xi_from_draft(self.session, draft, side)
            self.assertEqual(len(xis[side]), 11)
            self.assertEqual(len(cipl_play.build_bench_from_draft(
                self.session, draft, side)), 3)
        self.assertTrue(all(p["name"].startswith("Pune Lanes") for p in xis["target"]))
        self.assertTrue(ch.is_street_draft(draft))
        random.seed(3)
        state = cm.build_cipl_state(1, 10, 10, 20, 111, 222, xis["host"], xis["target"],
                                    "Delhi Heroes", "Pune Lanes", -1, "Hard", False,
                                    ball_format="T20", ispl=True)
        while not cm.is_innings_over(state):
            state["current_bowler"] = bot_captain.pick_bowler(state)
            state["batting_approach"] = state["bowling_approach"] = "balanced"
            cm.simulate_over(state)
        self.assertGreater(state["total_runs"], 0)

    def test_the_bot_picks_a_team_and_xi_from_challenge_data(self):
        from handlers import challenge as ch
        self._team("Delhi Heroes")
        self._team("Pune Lanes")
        self._team("Too Small", size=5)
        draft = self._draft("Delhi Heroes", None)
        draft["teams"] = ["Delhi Heroes", "Pune Lanes", "Too Small"]
        self.assertEqual(ch._league_squad_sizes(self.session, draft),
                         {"Delhi Heroes": 14, "Pune Lanes": 14, "Too Small": 5})
        draft["target_team"] = ch._pick_bot_league_team(draft, "Delhi Heroes")
        self.assertEqual(draft["target_team"], "Pune Lanes")
        self.assertTrue(ch._autoconfirm_bot_xi(draft))

    def test_a_tournament_on_the_built_in_teams_stays_playable(self):
        from handlers import challenge as ch
        self._team("Delhi Heroes")
        names = ch._tournament_league_teams(self.session, L.LEAGUE_KEY, self.league)
        self.assertEqual(names, ["Delhi Heroes"] + L.TEAM_NAMES)
        self.assertEqual(len(self._names(self._draft(L.TEAM_NAMES[0], "x"))),
                         L.SQUAD_SIZE)

    def test_saving_the_admin_page_keeps_it_street_cricket(self):
        try:
            import admin
        except Exception as exc:            # pragma: no cover - env-dependent
            raise unittest.SkipTest(f"admin app unavailable: {exc}")
        from handlers import challenge as ch
        admin.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        client = admin.app.test_client()
        with client.session_transaction() as flask_session:
            flask_session["admin"] = True
        url = f"/challenge-data/leagues/{self.league.id}"
        self.assertIn("ISPL Street T10", client.get("/challenge-data").get_data(as_text=True))
        self.assertIn("six built-in franchises", client.get(url).get_data(as_text=True))
        client.post(url, data={
            "action": "save_league", "league_name": "Street League",
            "short_code": "SL", "command": "/cispl", "match_format": "T20",
            "overseas_rule_mode": "custom", "league_is_active": "on"})
        client.post(url, data={"action": "add_team", "team_name": "Delhi Heroes",
                               "team_is_active": "on"})
        self.session.expire_all()
        self.assertEqual((self.league.name, self.league.short_code, self.league.match_format),
                         ("Street League", "ISPL", "ISPL"))
        self.assertNotIn("six built-in franchises", client.get(url).get_data(as_text=True))
        self.assertEqual(ch.is_challenge_league_command("cispl", self.session)[0], L.LEAGUE_KEY)
        self.assertEqual(ch._league_teams(self.session, L.LEAGUE_KEY, self.league),
                         ["Delhi Heroes"])


HOST, GUEST = 9001, 9002


class CisplPickerTests(_LeagueDb):
    """/cispl typed in a group, then every button pressed for real."""

    def setUp(self):
        super().setUp()
        from handlers import challenge as ch
        from models import ChallengeLeague, User
        self.ch = ch
        for tg, name in ((HOST, "Ana"), (GUEST, "Bo")):
            self.session.add(User(telegram_id=tg, username=name.lower(),
                                  first_name=name, team_name=name))
        self.leagues = {}
        for i, (name, code, extra) in enumerate((
                ("Indian League", "INL", {}),
                ("Big Hundred", "BHL", {"match_format": "The100", "multi_enabled": False}),
                ("No Players League", "NPL", {}),
                ("Switched Off", "OFF", {"is_active": False}))):
            row = ChallengeLeague(mode_id=self.league.mode_id, name=name,
                                  short_code=code, sort_order=i, **extra)
            self.session.add(row)
            self.session.flush()
            self.leagues[code] = row
        for code in ("INL", "BHL", "OFF"):
            self._team(f"{code} Lions", league=self.leagues[code])
            self._team(f"{code} Tigers", league=self.leagues[code])
        self.context = SimpleNamespace(
            args=None, bot_data={}, job_queue=None, application=None,
            bot=SimpleNamespace(send_message=AsyncMock(), delete_message=AsyncMock()))

    def _command(self, text="/cispl"):
        message = MagicMock(text=text, caption=None)
        message.reply_text = AsyncMock(return_value=MagicMock(message_id=5))
        message.reply_to_message.from_user = SimpleNamespace(
            id=GUEST, is_bot=False, username="bo", first_name="Bo", last_name=None)
        update = SimpleNamespace(
            effective_message=message, message=message,
            effective_user=SimpleNamespace(id=HOST, is_bot=False, username="ana",
                                           first_name="Ana", last_name=None),
            effective_chat=SimpleNamespace(id=-77))
        with patch.object(self.ch.R, "reply_rich",
                          AsyncMock(return_value=MagicMock(message_id=5))):
            asyncio.run(self.ch.challenge_league_handler(update, self.context))
        self.replies = [str(c.args[0]) for c in message.reply_text.call_args_list]
        return next((v for k, v in self.context.bot_data.items()
                     if isinstance(v, dict) and "draft_id" in v), None)

    def _buttons(self, draft):
        markup = self.ch._team_keyboard_for(draft, draft["draft_id"])
        return {b.text: b.callback_data for row in markup.inline_keyboard for b in row}

    def _press(self, data, who):
        query = MagicMock(data=data)
        query.from_user.id = who
        for name in ("answer", "edit_message_caption", "edit_message_text"):
            setattr(query, name, AsyncMock())
        handler = (self.ch.challenge_multi_league_callback if data.startswith("cl_mlg_")
                   else self.ch.challenge_team_callback)
        with patch.object(self.ch.R, "reply_rich",
                          AsyncMock(return_value=MagicMock(message_id=6))):
            asyncio.run(handler(SimpleNamespace(callback_query=query), self.context))
        return query

    def _teams(self, draft):
        return [draft["teams"][int(d.rsplit("_", 1)[1])]
                for d in self._buttons(draft).values() if d.startswith("cl_team_")]

    def _pick(self, draft, team, who):
        return self._press(f"cl_team_{draft['draft_id']}_{draft['teams'].index(team)}", who)

    def test_the_host_is_offered_the_challenge_data_leagues(self):
        draft = self._command()
        buttons = self._buttons(draft)
        self.assertEqual([t for t, d in buttons.items() if d.startswith("cl_mlg_")],
                         ["INL", "BHL"])
        self.assertEqual(self._teams(draft), [])
        prompt = self.ch._team_picker_prompt(draft, "host")
        self.assertIn("pick a league", prompt)
        self.assertIn("ISPL street rules · 10 overs", prompt)

    def test_an_ispl_league_with_its_own_players_is_one_of_the_choices(self):
        self._team("Delhi Heroes")
        self.assertIn("ISPL", self._buttons(self._command()))

    def test_host_picks_league_then_team_and_guest_only_a_team(self):
        draft = self._command()
        self._press(self._buttons(draft)["INL"], HOST)
        self.assertEqual(self._teams(draft), ["INL Lions", "INL Tigers"])
        self._pick(draft, "INL Lions", HOST)
        self.assertEqual((draft["host_team"], draft["turn"]), ("INL Lions", "target"))
        # The guest is on the teams of the host's league straight away.
        self.assertEqual(self._teams(draft), ["INL Lions", "INL Tigers"])
        self.assertFalse(any(d.startswith("cl_mlg_") for d in self._buttons(draft).values()))
        for choice in ("1", "back"):
            query = self._press(f"cl_mlg_{draft['draft_id']}_{choice}", GUEST)
            self.assertTrue(query.answer.call_args.kwargs["show_alert"])
        self.assertEqual(draft["target_league_name"], "Indian League")
        self._pick(draft, "INL Tigers", GUEST)
        self.assertEqual((draft["target_team"], draft["turn"]), ("INL Tigers", "complete"))

    def test_the_guest_cannot_pick_for_the_host(self):
        draft = self._command()
        self._press(self._buttons(draft)["INL"], GUEST)
        self.assertNotIn("host_league_key", draft)

    def test_the_host_can_go_back_and_choose_another_league(self):
        draft = self._command()
        self._press(self._buttons(draft)["INL"], HOST)
        self._press(self._buttons(draft)["◀ Leagues"], HOST)
        self.assertIsNone(draft.get("target_league_key"))
        self._press(self._buttons(draft)["BHL"], HOST)
        self.assertEqual(self._teams(draft), ["BHL Lions", "BHL Tigers"])
        self.assertEqual(draft["target_league_key"], "bhl")

    def test_a_league_that_forbids_a_mirror_match_hides_the_hosts_team(self):
        self.leagues["INL"].same_team_allowed = False
        self.session.commit()
        draft = self._command()
        self._press(self._buttons(draft)["INL"], HOST)
        self._pick(draft, "INL Lions", HOST)
        self.assertEqual(self._teams(draft), ["INL Tigers"])

    def test_the_match_launches_as_ten_over_street_cricket(self):
        """Even from a league whose own format is The Hundred."""
        from handlers import cipl_play
        from models import Match
        draft = self._command()
        self._press(self._buttons(draft)["BHL"], HOST)
        self._pick(draft, "BHL Lions", HOST)
        self._pick(draft, "BHL Tigers", GUEST)
        draft["conditions"] = {"day_night": "Night"}
        for side, team in (("host", "BHL Lions"), ("target", "BHL Tigers")):
            players = self.ch._load_team_players_with_retry(draft, side)[0]
            self.assertTrue(all(p.name.startswith(team) for p in players))
            draft.setdefault("xi_selections", {})[side] = {
                "player_ids": [int(p.id) for p in players][3:], "confirmed": True}
        save, query = AsyncMock(), MagicMock(message=None)
        query.answer, query.edit_message_text = AsyncMock(), AsyncMock()
        with patch.object(cipl_play, "_ss", save), \
                patch.object(cipl_play, "_cleanup_setup_and_announce", AsyncMock()), \
                patch.object(cipl_play, "_prompt_bowler", AsyncMock()):
            asyncio.run(cipl_play._launch_after_toss(
                self.context, query, draft, draft["draft_id"], "bat", "host"))
        match = self.session.query(Match).one()
        self.assertEqual(match.overs, 10)
        state = save.call_args.args[2]
        self.assertTrue(state["ispl"])
        self.assertEqual(state["ball_format"], "T20")
        self.assertEqual((state["bat_team_name"], state["bowl_team_name"]),
                         ("BHL Lions", "BHL Tigers"))

    def test_another_length_is_refused(self):
        self.assertIsNone(self._command("/cispl 20"))
        self.assertIn("always 10 overs", self.replies[0])

    def test_no_league_with_players_says_what_to_do(self):
        for row in self.leagues.values():
            row.is_active = False
        self.session.commit()
        self.assertIsNone(self._command())
        self.assertIn("Challenge Data", self.replies[0])


if __name__ == "__main__":
    unittest.main()
