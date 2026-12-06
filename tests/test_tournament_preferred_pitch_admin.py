"""Preferred pitches, driven through the Flask admin app.

What is pinned here: a tournament can be created with a preferred-pitch mode,
share and list; the Manage page saves them (and refuses an over-long list
instead of trimming it); each team saves its own list; and the pages that show
all of this still render.
"""

import json
import itertools
import os
import re
import sys
import tempfile
import unittest
import asyncio
from types import SimpleNamespace
from unittest import mock

_PREV_DATABASE_URL = None
_SAVED_MODULES = {}
_TMP = None
_ENGINE = None

# Everything that caches a reference to ``database`` / ``models``, for the reason
# tests/test_auction_bidding.py gives at length. ``admin`` is in the list because
# it binds ``get_session`` at import time.
_MODULE_NAMES = ("database", "models", "config", "admin",
                 "handlers.tournament_admin",
                 "services.tournament_service",
                 "services.league_schedule_service")

_PID = itertools.count(1)


def _unload(names):
    for name in names:
        sys.modules.pop(name, None)
        parent, _, child = name.rpartition(".")
        package = sys.modules.get(parent) if parent else None
        if package is not None:
            try:
                delattr(package, child)
            except AttributeError:
                pass


def _restore(saved):
    for name, module in saved.items():
        parent, _, child = name.rpartition(".")
        if module is None:
            _unload([name])
            continue
        sys.modules[name] = module
        package = sys.modules.get(parent) if parent else None
        if package is not None:
            setattr(package, child, module)


def setUpModule():
    global _PREV_DATABASE_URL, _SAVED_MODULES, _TMP, _ENGINE

    _PREV_DATABASE_URL = os.environ.get("DATABASE_URL")
    _SAVED_MODULES = {name: sys.modules.get(name) for name in _MODULE_NAMES}
    _unload(_MODULE_NAMES)

    _TMP = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    _TMP.close()
    os.environ["DATABASE_URL"] = f"sqlite:///{_TMP.name}"
    os.environ.setdefault("BOT_TOKEN", "test-token")
    os.environ.setdefault("ADMIN_PASSWORD", "test")
    os.environ.setdefault("ADMIN_USERNAME", "admin")

    from database import Base, engine
    import models  # noqa: F401  (registers the tables on Base)

    _ENGINE = engine
    Base.metadata.create_all(bind=engine)


def tearDownModule():
    try:
        _ENGINE.dispose()
    except Exception:
        pass
    if _PREV_DATABASE_URL is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = _PREV_DATABASE_URL
    _restore(_SAVED_MODULES)
    try:
        os.unlink(_TMP.name)
    except OSError:
        pass


class PreferredPitchAdminTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        try:
            import admin
        except Exception as exc:            # pragma: no cover - env-dependent
            raise unittest.SkipTest(f"admin app unavailable: {exc}")
        admin.app.config["TESTING"] = True
        admin.app.config["WTF_CSRF_ENABLED"] = False
        cls.admin = admin

    def setUp(self):
        from database import get_session
        from models import ChallengeMode, ChallengeLeague, ChallengeTeam
        self.session = get_session()
        tag = next(_PID)
        mode = ChallengeMode(name=f"Mode {tag}")
        self.session.add(mode)
        self.session.flush()
        self.league = ChallengeLeague(mode_id=mode.id, name=f"League {tag}",
                                      short_code="PP")
        self.session.add(self.league)
        self.session.flush()
        self.cteams = []
        for i, name in enumerate(("Alpha", "Bravo", "Charlie", "Delta")):
            ct = ChallengeTeam(league_id=self.league.id, name=name, sort_order=i)
            self.session.add(ct)
            self.cteams.append(ct)
        self.session.commit()
        self.client = self.admin.app.test_client()
        with self.client.session_transaction() as flask_session:
            flask_session["admin"] = True

    def tearDown(self):
        self.session.rollback()
        self.session.close()

    def create(self, **extra):
        from models import Tournament
        data = {"action": "create_tournament", "name": f"Cup {next(_PID)}",
                "league_id": str(self.league.id), "tour_format": "double_round_robin",
                "team_ids": [str(ct.id) for ct in self.cteams]}
        data.update(extra)
        response = self.client.post("/tournaments", data=data,
                                    follow_redirects=True)
        self.assertEqual(200, response.status_code)
        self.session.expire_all()
        return (self.session.query(Tournament).filter_by(name=data["name"]).one())

    def detail(self, t, data=None):
        url = f"/tournaments/{t.id}"
        response = (self.client.post(url, data=data, follow_redirects=True)
                    if data else self.client.get(url))
        self.assertEqual(200, response.status_code)
        self.session.expire_all()
        return response.get_data(as_text=True)

    def test_dynamics_admin_switches_are_independent_and_persist(self):
        from models import TournamentDynamicsConfig, Tournament
        from services import tournament_dynamics_config, tournament_dynamics
        t = self.create()
        other = Tournament(name="Other dynamics tournament", kind="letsplay")
        self.session.add(other)
        self.session.commit()
        self.assertIn("Advanced Tournament Team Management", self.detail(t))
        self.assertFalse(t.dynamics_enabled)
        flags = {"enabled": "1", "match_power_enabled": "1",
                 "reputation_enabled": "1", "fans_enabled": "1",
                 "decision_review_enabled": "1", "letsplay_rep_fans_enabled": "1"}
        row = self.session.query(TournamentDynamicsConfig).order_by(TournamentDynamicsConfig.id).first()
        old = {key: getattr(row, key) for key in flags} if row else None
        try:
            self.detail(t, {"action": "save_dynamics_global", **flags})
            self.assertFalse(t.dynamics_enabled)
            self.assertFalse(other.dynamics_enabled)
            self.detail(t, {"action": "save_dynamics_tournament", "dynamics_enabled": "1"})
            self.assertTrue(t.dynamics_enabled)
            self.assertFalse(other.dynamics_enabled)
            self.assertTrue(tournament_dynamics.is_enabled(self.session, t.id))
            self.detail(t, {"action": "save_dynamics_global", **flags, "match_power_enabled": "0"})
            self.assertFalse(tournament_dynamics_config.get_config(self.session)["match_power_enabled"])
            self.detail(t, {"action": "save_dynamics_global", **flags, "enabled": "invalid"})
            self.assertTrue(tournament_dynamics_config.get_config(self.session)["enabled"])
            self.detail(t, {"action": "save_dynamics_global", **flags, "enabled": "0"})
            self.assertTrue(t.dynamics_enabled)
            self.assertFalse(tournament_dynamics.is_enabled(self.session, t.id))
            self.detail(t, {"action": "save_dynamics_tournament", "dynamics_enabled": "0"})
            self.assertFalse(t.dynamics_enabled)
            anon = self.admin.app.test_client()
            response = anon.post(f"/tournaments/{t.id}", data={
                "action": "save_dynamics_tournament", "dynamics_enabled": "1"})
            self.assertIn(response.status_code, (302, 400, 403))
            self.session.expire_all()
            self.assertFalse(t.dynamics_enabled)
        finally:
            self.session.expire_all()
            row = self.session.query(TournamentDynamicsConfig).order_by(TournamentDynamicsConfig.id).first()
            if row:
                if old is None:
                    self.session.delete(row)
                else:
                    for key, value in old.items():
                        setattr(row, key, value)
                self.session.commit()
            tournament_dynamics_config.invalidate_cache()

    def test_mid_match_injury_probability_can_be_created_changed_and_disabled(self):
        t = self.create(mid_match_injury_chance="25")
        self.assertEqual(t.mid_match_injury_chance, 25)
        body = self.detail(t)
        self.assertIn('name="mid_match_injury_chance"', body)
        for value in (75, 0, 100):
            self.detail(t, {"action": "save_settings", "name": t.name,
                            "mid_match_injury_chance": str(value)})
            self.assertEqual(t.mid_match_injury_chance, value)
        self.detail(t, {"action": "save_settings", "name": t.name})
        self.assertEqual(t.mid_match_injury_chance, 100,
                         "older forms must not reset the medical chance")

    def test_special_tournament_graphics_can_be_enabled_previewed_and_disabled(self):
        import io
        from PIL import Image
        t = self.create()
        self.assertFalse(t.special_graphics_enabled)
        self.assertIn('name="special_graphics_enabled"', self.detail(t))
        for enabled in ("1", "0"):
            self.detail(t, {"action": "save_graphics", "special_graphics_enabled": enabled})
            self.assertEqual(t.special_graphics_enabled, enabled == "1")
        self.detail(t, {"action": "save_graphics", "special_graphics_enabled": "invalid"})
        self.assertFalse(t.special_graphics_enabled)
        response = self.client.get(f"/tournaments/{t.id}/summary-preview.png")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "image/png")
        self.assertEqual(Image.open(io.BytesIO(response.data)).size, (1536, 864))
        html = self.client.get(f"/tournaments/{t.id}/summary-preview.html")
        self.assertEqual(html.status_code, 200)
        self.assertEqual(html.mimetype, "text/html")
        self.assertIn('class="potm-strip-inner"', html.get_data(as_text=True))
        self.session.expire_all()
        self.assertFalse(t.special_graphics_enabled, "preview must not enable the design")

    def test_letsplay_has_an_independent_graphics_switch(self):
        from models import Tournament
        t = Tournament(name="LP graphics", kind="letsplay")
        self.session.add(t)
        self.session.commit()
        body = self.detail(t, {"action": "save_graphics", "special_graphics_enabled": "1"})
        self.assertTrue(t.special_graphics_enabled)
        self.assertIn("Special tournament graphics", body)

    def test_season_number_is_saved_and_used_by_the_tournament_preview(self):
        t = self.create()
        self.assertIn('name="season_number"', self.detail(t))
        data = {"action": "save_graphics", "special_graphics_enabled": "0"}
        self.detail(t, {**data, "season_number": "12"})
        self.assertEqual(t.season_number, 12)
        self.detail(t, {**data, "season_number": "2.5"})
        self.assertEqual(t.season_number, 12)
        for variant in (1, 2):
            response = self.client.get(f"/tournaments/{t.id}/summary-preview.html?variant={variant}")
            self.assertEqual(response.status_code, 200)
            self.assertIn('"season": "SEASON 12"', response.get_data(as_text=True))

    def test_type2_can_be_selected_and_previewed_without_changing_type1(self):
        import io
        from PIL import Image
        tour = self.create()
        self.assertEqual(tour.special_graphics_type, 1)
        self.detail(tour, {"action":"save_graphics", "special_graphics_enabled":"2"})
        self.assertTrue(tour.special_graphics_enabled)
        self.assertEqual(tour.special_graphics_type, 2)
        response = self.client.get(f"/tournaments/{tour.id}/summary-preview.png")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Image.open(io.BytesIO(response.data)).size, (1536, 1024))
        html = self.client.get(f"/tournaments/{tour.id}/summary-preview.html?variant=1").get_data(as_text=True)
        self.assertIn('class="season-ribbon"', html)
        self.session.expire_all()
        self.assertEqual(tour.special_graphics_type, 2)
        self.detail(tour, {"action":"save_graphics", "special_graphics_enabled":"1"})
        self.assertEqual(tour.special_graphics_type, 1)

    def test_captain_broadcast_persistence_and_preview_with_uploaded_player(self):
        import io
        from PIL import Image
        from models import ChallengePlayer, Tournament, TournamentMatch
        from services import asset_store

        tour = self.create()
        team, opponent = self.cteams[:2]
        captain = ChallengePlayer(team_id=team.id, name="Actual Captain")
        self.session.add(captain)
        self.session.commit()
        url = f"/challenge-data/leagues/{self.league.id}/teams/{team.id}"
        self.assertIn("Captain portrait library", self.client.get(url).get_data(as_text=True))
        self.assertIn("Captain Broadcast — S6", self.detail(tour))
        before_matches = self.session.query(TournamentMatch).count()
        raw = io.BytesIO()
        Image.new("RGBA", (90, 150), "#6F45F5").save(raw, "PNG")
        raw.seek(0)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(asset_store, "PROJECT_ROOT", folder):
            res = self.client.post(url, data={"action": "save_broadcast_portrait",
                "portrait_player_id": str(captain.id), "portrait": (raw, "captain.png"),
                "zoom": "130", "pan": "12", "lift": "-15"}, follow_redirects=True)
            self.assertIn("Captain Broadcast branding saved.", res.get_data(as_text=True))
            args = {"variant": 3, "season": 6, "team1": team.id, "team2": opponent.id, "captain1": captain.id,
                    "header1": "alternate", "zoom1": 125}
            response = self.client.get(f"/tournaments/{tour.id}/summary-preview.html", query_string=args)
            self.assertEqual(response.status_code, 200)
            data = json.loads(re.search(r'id="broadcast-data">(.*?)</script>', response.get_data(as_text=True), re.S)[1])
            self.assertTrue(data["isS6"])
            portrait = data["sides"][0]["captain"]
            self.assertEqual(portrait["name"], captain.name)
            self.assertEqual((portrait["zoom"], portrait["pan"], portrait["lift"]), (125, 12, -15))
            self.assertTrue(portrait["photo"].startswith("data:image/webp"))
            self.assertEqual(data["modes"][0], "alternate")
            png = self.client.get(f"/tournaments/{tour.id}/summary-preview.png", query_string=args)
            self.assertEqual(png.status_code, 200)
            self.assertEqual(Image.open(io.BytesIO(png.data)).size, (1536, 864))
            single = self.client.post(f"{url}/broadcast-preview", data={
                "player_id": str(captain.id), "zoom": "135", "header": "alternate"})
            self.assertEqual(single.status_code, 200)
            self.assertIn('"teamPreview": true', single.get_data(as_text=True))
            self.assertIn('"zoom": 135', single.get_data(as_text=True))

        self.session.expire_all()
        self.assertFalse(tour.special_graphics_enabled)
        self.assertEqual(self.session.query(TournamentMatch).count(), before_matches)
        self.detail(tour, {"action": "save_graphics", "special_graphics_enabled": "3", "season_number": "6"})
        self.assertTrue(tour.special_graphics_enabled)
        self.assertEqual((tour.special_graphics_type, tour.season_number), (3, 6))

        lp = Tournament(name="Lets Play", kind="letsplay")
        self.session.add(lp)
        self.session.commit()
        self.detail(lp, {"action": "save_graphics", "special_graphics_enabled": "3"})
        self.assertFalse(lp.special_graphics_enabled)
        self.assertEqual(self.client.get(f"/tournaments/{lp.id}/summary-preview.html?variant=3").status_code, 404)

    def test_changing_graphics_invalidates_only_this_tournaments_summary_cache(self):
        from models import Match, MatchScorecardImage, TournamentMatch, User
        tour, other = self.create(), self.create()
        users = [User(telegram_id=8_900_000 + next(_PID)) for _ in range(2)]
        self.session.add_all(users)
        self.session.flush()
        matches = [Match(user1_id=users[0].id, user2_id=users[1].id,
                         tournament_id=tour_id)
                   for tour_id in (tour.id, other.id, None, None)]
        self.session.add_all(matches)
        self.session.flush()
        self.session.add(TournamentMatch(tournament_id=tour.id, match_id=matches[3].id))
        images = [MatchScorecardImage(match_id=match.id, card_type=kind,
                      innings=0 if kind == "summary" else 1, payload_json="{}",
                      file_id="cached", delivered=True)
                  for match in matches for kind in ("summary", "batting")]
        self.session.add_all(images)
        self.session.commit()
        self.detail(tour, {"action": "save_graphics", "special_graphics_enabled": "1"})
        for image in images:
            changed = image.card_type == "summary" and image.match_id in (
                matches[0].id, matches[3].id)
            self.assertEqual(image.file_id, None if changed else "cached")
            self.assertTrue(image.delivered)
            self.assertEqual(image.payload_json, "{}")

    def test_mid_match_injury_probability_is_clamped_and_defaults_to_five(self):
        t = self.create()
        self.assertEqual(t.mid_match_injury_chance, 5)
        for value, expected in (("-1", 0), ("101", 100), ("invalid", 100)):
            self.detail(t, {"action": "save_settings", "name": t.name,
                            "mid_match_injury_chance": value})
            self.assertEqual(t.mid_match_injury_chance, expected)

    def test_letsplay_admin_can_set_the_mid_match_injury_probability(self):
        from models import Tournament
        name = f"Medical LP {next(_PID)}"
        response = self.client.post("/lptournaments", data={
            "action": "create", "name": name, "mid_match_injury_chance": "0"},
            follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.session.expire_all()
        t = self.session.query(Tournament).filter_by(name=name).one()
        self.assertEqual(t.mid_match_injury_chance, 0)
        body = self.detail(t, {"action": "save_settings", "name": name,
                               "mid_match_injury_chance": "35"})
        self.assertEqual(t.mid_match_injury_chance, 35)
        self.assertIn('name="mid_match_injury_chance"', body)

    def test_create_with_a_tournament_list(self):
        t = self.create(pitch_mode="tour_preferred", preferred_pitch_pct="70",
                        preferred_pitch_limit="3",
                        preferred_pitches=["Green", "Dusty"])
        self.assertEqual(t.pitch_mode, "tour_preferred")
        self.assertEqual(t.preferred_pitch_pct, 70)
        self.assertEqual(t.preferred_pitch_limit, 3)
        self.assertEqual(json.loads(t.preferred_pitches_json), ["Green", "Dusty"])
        self.assertIn("Tournament preferred pitches", self.detail(t))

    def test_the_create_page_offers_the_new_modes(self):
        body = self.client.get("/tournaments").get_data(as_text=True)
        self.assertIn('value="team_preferred"', body)
        self.assertIn('name="preferred_pitches"', body)

    def test_settings_save_and_re_stamp_the_schedule(self):
        from services import league_schedule_service as lss
        t = self.create()
        lss.generate_schedule(self.session, t.id)
        self.session.commit()
        self.detail(t, {"action": "save_settings", "name": t.name,
                        "pitch_mode": "tour_preferred",
                        "preferred_pitch_pct": "100", "preferred_pitch_limit": "4",
                        "preferred_pitches": ["Flat"]})
        self.assertEqual(t.pitch_mode, "tour_preferred")
        pitches = {fx.pitch_type for fx in lss.list_fixtures(self.session, t.id)}
        self.assertEqual(pitches, {"Flat"})

    def test_an_over_long_list_is_refused_not_trimmed(self):
        t = self.create(preferred_pitches=["Green"])
        body = self.detail(t, {"action": "save_settings", "name": t.name,
                               "pitch_mode": "tour_preferred",
                               "preferred_pitch_pct": "80",
                               "preferred_pitch_limit": "2",
                               "preferred_pitches": ["Green", "Dusty", "Flat"]})
        self.assertIn("at most 2", body)
        self.assertEqual(json.loads(t.preferred_pitches_json), ["Green"])

    def test_a_team_saves_its_own_list(self):
        from models import TournamentTeam
        t = self.create(pitch_mode="team_preferred")
        tt = self.session.query(TournamentTeam).filter_by(tournament_id=t.id).first()
        tt.home_pitch = "Bouncy"
        self.session.commit()
        body = self.detail(t, {"action": "set_team_preferred_pitches",
                               "team_id": str(tt.id),
                               "preferred_pitches": ["Green", "Hard"]})
        self.assertIn("Green, Hard", body)
        self.session.refresh(tt)
        self.assertEqual(json.loads(tt.preferred_pitches_json), ["Green", "Hard"])
        self.assertIsNone(tt.home_pitch)

    def test_playoff_conditions_and_private_fixture_setting_from_website(self):
        from models import TournamentMatch, TournamentTeam
        from services import league_schedule_service as lss
        t = self.create()
        lss.generate_schedule(self.session, t.id)
        self.session.commit()
        body = self.detail(t, {'action': 'save_playoff_conditions', 'playoff_pitches': ['Green'],
                               'playoff_stadiums': ['Wankhede Stadium']})
        self.assertIn('Playoff pitches and stadiums', body)
        self.assertEqual(json.loads(t.playoff_conditions_json)['pitches'], ['Green'])
        fx = lss.list_fixtures(self.session, t.id)[0]
        self.detail(t, {'action': 'set_fixture_super_overs', 'fixture_id': str(fx.id), 'planned_super_overs': '2'})
        self.assertEqual(fx.planned_super_overs, 2)
        schedule = self.client.get(f'/tournaments/{t.id}/schedule')
        self.assertEqual(schedule.status_code, 200)
        self.assertIn('Two Super Overs', schedule.get_data(as_text=True))
        dashboard = self.client.get(f'/tournaments/{t.id}/dashboard')
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn('League stage', dashboard.get_data(as_text=True))
        team = self.session.query(TournamentTeam).filter_by(tournament_id=t.id).first()
        self.detail(t, {'action': 'set_team_award_photo', 'team_id': str(team.id),
                        'award_photo_url': 'https://example.com/team.png'})
        self.assertEqual(team.award_photo_url, 'https://example.com/team.png')
        fx.status = 'live'
        self.session.commit()
        self.detail(t, {'action': 'set_fixture_super_overs', 'fixture_id': str(fx.id), 'planned_super_overs': '1'})
        self.assertEqual(fx.planned_super_overs, 2)

    def test_channel_configuration_and_automatic_most_catches_award(self):
        t = self.create()
        body = self.detail(t, {'action':'save_tournament_channels', 'channels':'@FirstChannel\n-1001234567890\n@firstchannel'})
        self.assertEqual(json.loads(t.channels_json), ['@firstchannel', '-1001234567890'])
        self.assertIn('Most Catches', body)
        self.assertNotIn('Best Catch', body)
        self.assertNotIn('save_best_catch', body)
        self.assertIn('-1001234567890', body)
        self.assertIn('Most Dot Balls', body)
        self.assertIn('Winning Captain', body)
        self.detail(t, {'action':'save_tournament_channels', 'channels':'invalid'})
        self.assertEqual(json.loads(t.channels_json), ['@firstchannel', '-1001234567890'])

    def test_fixture_winner_can_be_selected_changed_and_cleared_from_schedule(self):
        from services import league_schedule_service as lss
        t = self.create()
        lss.generate_schedule(self.session, t.id)
        fx = lss.list_fixtures(self.session, t.id)[0]
        fx.planned_super_overs = 2
        self.session.commit()
        for winner_id in (fx.team2_id, fx.team1_id, None):
            body = self.detail(t, {
                'action': 'set_fixture_winner', 'fixture_id': str(fx.id),
                'planned_winner_team_id': str(winner_id) if winner_id else '',
                'return_to': 'schedule',
            })
            self.assertIn('Match winner setting saved.', body)
            self.assertEqual(fx.planned_winner_team_id, winner_id)
            self.assertEqual(fx.planned_super_overs, 2)
            forms = re.findall(r'<form\b[^>]*>.*?</form>', body, re.S)
            form = next(form for form in forms
                        if 'name="action" value="set_fixture_winner"' in form
                        and f'name="fixture_id" value="{fx.id}"' in form)
            self.assertIn('100% Win', form)
            self.assertIn('name="csrf_token"', form)
            self.assertIn('name="return_to" value="schedule"', form)
            self.assertEqual(set(re.findall(r'<option value="([^"]*)"', form)),
                             {'', str(fx.team1_id), str(fx.team2_id)})
            value = str(winner_id) if winner_id else ''
            self.assertRegex(form, rf'<option value="{value}" selected>')

    def test_fixture_winner_rejects_other_teams_fixtures_and_invalid_values(self):
        from models import TournamentTeam
        from services import league_schedule_service as lss
        t, other = self.create(), self.create()
        lss.generate_schedule(self.session, t.id)
        lss.generate_schedule(self.session, other.id)
        self.session.commit()
        fx = lss.list_fixtures(self.session, t.id)[0]
        other_fx = lss.list_fixtures(self.session, other.id)[0]
        outsider = (self.session.query(TournamentTeam)
                    .filter(TournamentTeam.tournament_id == t.id,
                            TournamentTeam.id.notin_([fx.team1_id, fx.team2_id]))
                    .first())
        self.detail(t, {'action': 'set_fixture_winner', 'fixture_id': str(fx.id),
                        'planned_winner_team_id': str(fx.team1_id)})
        for fixture_id, team_id in ((fx.id, outsider.id), (fx.id, other_fx.team1_id),
                                    (fx.id, 9999999), (fx.id, 'invalid'),
                                    (other_fx.id, other_fx.team1_id), (9999999, fx.team1_id)):
            with self.subTest(fixture_id=fixture_id, team_id=team_id):
                body = self.detail(t, {'action': 'set_fixture_winner',
                                       'fixture_id': str(fixture_id),
                                       'planned_winner_team_id': str(team_id)})
                self.assertIn('Error:', body)
                self.assertEqual(fx.planned_winner_team_id, fx.team1_id)
                self.assertIsNone(other_fx.planned_winner_team_id)

    def test_started_fixture_winner_cannot_be_changed_or_cleared(self):
        from services import league_schedule_service as lss
        t = self.create()
        lss.generate_schedule(self.session, t.id)
        fx = lss.list_fixtures(self.session, t.id)[0]
        fx.planned_winner_team_id = fx.team1_id
        self.session.commit()
        for status in ('live', 'completed'):
            fx.status = status
            self.session.commit()
            for winner_id in (str(fx.team2_id), ''):
                with self.subTest(status=status, winner_id=winner_id):
                    body = self.detail(t, {'action': 'set_fixture_winner',
                                           'fixture_id': str(fx.id),
                                           'planned_winner_team_id': winner_id})
                    self.assertIn('Error:', body)
                    self.assertEqual(fx.planned_winner_team_id, fx.team1_id)
            schedule = self.client.get(f'/tournaments/{t.id}/schedule').get_data(as_text=True)
            forms = re.findall(r'<form\b[^>]*>.*?</form>', schedule, re.S)
            self.assertFalse(any('name="action" value="set_fixture_winner"' in form
                                 and f'name="fixture_id" value="{fx.id}"' in form
                                 for form in forms))

    def test_fixture_winner_requires_admin_login(self):
        from services import league_schedule_service as lss
        t = self.create()
        lss.generate_schedule(self.session, t.id)
        fx = lss.list_fixtures(self.session, t.id)[0]
        self.session.commit()
        anonymous = self.admin.app.test_client()
        response = anonymous.post(f'/tournaments/{t.id}', data={
            'action': 'set_fixture_winner', 'fixture_id': str(fx.id),
            'planned_winner_team_id': str(fx.team1_id),
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login', response.location)
        self.session.expire_all()
        self.assertIsNone(fx.planned_winner_team_id)

    def test_shared_round_pitch_can_be_created_and_edited_until_play_starts(self):
        from services import league_schedule_service as lss
        t = self.create(pitch_mode="round")
        lss.generate_schedule(self.session, t.id)
        self.session.commit()
        first = lss.list_fixtures(self.session, t.id)[0]
        self.detail(t, {"action": "set_round_pitch", "round_no": str(first.round_no), "pitch_type": "Green"})
        rows = [fx for fx in lss.list_fixtures(self.session, t.id) if fx.round_no == first.round_no]
        self.assertEqual({fx.pitch_type for fx in rows}, {"Green"})
        first.status = "live"
        self.session.commit()
        body = self.detail(t, {"action": "set_round_pitch", "round_no": str(first.round_no), "pitch_type": "Flat"})
        self.assertIn("pitch is locked", body)
        self.assertEqual({fx.pitch_type for fx in rows}, {"Green"})
        self.detail(t, {"action": "save_settings", "name": t.name, "pitch_mode": "host"})
        self.assertEqual(t.pitch_mode, "round")

    def test_batch_release_controls_save_on_create_manage_and_schedule(self):
        from services import league_schedule_service as lss
        t = self.create(fixture_release_present="1", fixture_release_mode="manual",
                        fixture_round_window="2", fixture_batch_hours="24")
        lss.generate_schedule(self.session, t.id)
        self.session.commit()
        self.assertEqual(lss.release_mode(t), "manual")
        self.assertEqual(lss.open_round(self.session, t.id), 2)
        body = self.client.get(f"/tournaments/{t.id}/schedule").get_data(as_text=True)
        self.assertIn("Round opening controls", body)
        self.assertIn("Round 1 · Open", body)
        self.assertIn("Round 2 · Open", body)
        self.assertIn("Round 3 · Locked", body)
        self.detail(t, {"action": "open_next_rounds", "round_count": "1"})
        self.assertEqual(lss.open_round(self.session, t.id), 3)
        self.detail(t, {"action": "save_fixture_release", "fixture_release_mode": "batch",
                        "fixture_round_window": "2", "fixture_batch_hours": "48"})
        self.assertEqual(lss.release_mode(t), "batch")
        self.assertEqual(lss.open_round(self.session, t.id), 3)
        self.detail(t, {"action": "save_settings", "name": t.name,
                        "fixture_release_present": "1", "fixture_release_mode": "scheduled",
                        "fixture_round_window": "3", "fixture_batch_hours": "72"})
        self.assertEqual(lss.release_mode(t), "scheduled")
        self.assertEqual(t.fixture_batch_hours, 72)

    def test_invalid_release_input_rolls_back(self):
        t = self.create()
        self.detail(t, {"action": "save_fixture_release", "fixture_release_mode": "manual",
                        "fixture_round_window": "0", "fixture_batch_hours": "48"})
        self.assertEqual(t.fixture_release_mode, "rolling")

    def test_phased_release_controls_save_and_render_ist(self):
        from datetime import datetime
        from services import league_schedule_service as lss

        data = {"fixture_release_present": "1", "fixture_release_mode": "phased",
                "fixture_initial_round_from": "1", "fixture_initial_round_to": "2",
                "fixture_initial_deadline_at": "2038-02-01T00:15", "fixture_followup_rounds": "1",
                "fixture_followup_hours": "24"}
        t = self.create(**data)
        lss.generate_schedule(self.session, t.id)
        self.session.commit()
        self.assertEqual(t.fixture_initial_deadline_at, datetime(2038, 1, 31, 18, 45))
        body = self.client.get(f"/tournaments/{t.id}/schedule").get_data(as_text=True)
        self.assertIn("01 Feb 2038, 00:15 IST", body)
        self.assertIn('value="2038-02-01T00:15"', body)
        self.assertIn("Round 3 · Locked", body)
        self.detail(t, {**data, "action": "save_fixture_release", "fixture_followup_hours": "36"})
        self.assertEqual(t.round_hours, 36)
        invalid_end = str(lss.last_league_round(self.session, t.id) + 1)
        self.detail(t, {**data, "action": "save_fixture_release", "fixture_initial_round_to": invalid_end})
        self.assertEqual(t.fixture_initial_round_to, 2)

    def test_bot_release_commands_and_legacy_modes(self):
        from handlers import tournament_admin as handler
        from services import league_schedule_service as lss
        t = self.create()
        lss.generate_schedule(self.session, t.id)
        self.session.commit()
        model, tid = type(t), t.id
        with mock.patch.object(handler, "get_session", return_value=self.session), \
             mock.patch.object(handler, "_resolve_tournament", side_effect=lambda db, args: db.get(model, tid)), \
             mock.patch.object(handler, "_require_admin", new=mock.AsyncMock(return_value=True)), \
             mock.patch.object(handler, "_reply", new=mock.AsyncMock()) as reply:
            for args, mode, end in ((["manual", "2"], "manual", 2),
                                    (["next", "1"], "manual", 3),
                                    (["round"], "rolling", 1),
                                    (["batch", "2"], "batch", 2),
                                    (["scheduled", "2", "24h"], "scheduled", 2),
                                    (["3"], "rolling", 3),
                                    (["all"], "all", None)):
                asyncio.run(handler.tfixturemode_handler(None, SimpleNamespace(args=args)))
                t = self.session.get(model, tid)
                self.assertEqual(lss.release_mode(t), mode)
                self.assertEqual(lss.open_round(self.session, t.id), end)
            asyncio.run(handler.tfixturemode_handler(None, SimpleNamespace(args=["batch", "0"])))
            t = self.session.get(model, tid)
            self.assertEqual(lss.release_mode(t), "all")
            self.assertIn("Choose between", reply.call_args.args[1])
            args = ["phased", "1", "2", "2038-02-01", "00:15", "1", "24h"]
            asyncio.run(handler.tfixturemode_handler(None, SimpleNamespace(args=args)))
            t = self.session.get(model, tid)
            self.assertEqual(lss.release_mode(t), "phased")
            self.assertEqual(lss.open_round(self.session, t.id), 2)
            self.assertIn("01 Feb 2038, 00:15 IST", reply.call_args.args[1])



if __name__ == "__main__":
    unittest.main()
