"""/cispl plays with the teams an admin set up in Challenge Data.

The six built-in franchises are only the fallback for an ISPL league nobody has
configured. Reading the wrong source is silent: the match starts, with somebody
else's eleven.
"""

import json
import os
import random
import tempfile
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from services import ispl_league as L
from tests.test_ispl_league import _catalogue

ROLES = (["Batsman"] * 5 + ["Wicket Keeper"] * 2 + ["All-rounder"] * 3
         + ["Bowler"] * 4)


class ChallengeDataTests(unittest.TestCase):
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

    def _team(self, name, short=None, size=14):
        from models import ChallengePlayer, ChallengeTeam, Player
        team = ChallengeTeam(league_id=self.league.id, name=name, short_name=short)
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


if __name__ == "__main__":
    unittest.main()
