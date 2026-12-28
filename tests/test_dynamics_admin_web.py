"""Team Management (Tournament Dynamics) activation, driven through the Flask
admin app.

What is pinned here: the tournament detail page renders the Team Management
card; POSTing ``action=save_dynamics`` flips both the global master switch
(``TournamentDynamicsConfig.enabled``) and this tournament's opt-in
(``Tournament.dynamics_enabled``); an unchecked box turns the matching gate
back off; and ``services.tournament_dynamics.is_enabled`` agrees with the two
gates afterwards.
"""

import itertools
import os
import sys
import tempfile
import unittest

_PREV_DATABASE_URL = None
_SAVED_MODULES = {}
_TMP = None
_ENGINE = None

# Everything that caches a reference to ``database`` / ``models``. ``admin`` is
# in the list because it binds ``get_session`` at import time.
_MODULE_NAMES = ("database", "models", "config", "admin",
                 "handlers.tournament_admin",
                 "services.tournament_service",
                 "services.tournament_dynamics",
                 "services.tournament_dynamics_config",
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


class DynamicsAdminWebTests(unittest.TestCase):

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
        from models import (ChallengeMode, ChallengeLeague, ChallengeTeam,
                             Tournament, TournamentDynamicsConfig)
        self.session = get_session()
        # The master-switch config row is module-scoped state; clear it so each
        # test starts from "system off".
        for row in self.session.query(TournamentDynamicsConfig).all():
            self.session.delete(row)
        tag = next(_PID)
        mode = ChallengeMode(name=f"Mode {tag}")
        self.session.add(mode)
        self.session.flush()
        self.league = ChallengeLeague(mode_id=mode.id, name=f"League {tag}",
                                      short_code="DY")
        self.session.add(self.league)
        self.session.flush()
        self.tour = Tournament(name=f"Cup {tag}", league_id=self.league.id,
                               kind="challenge")
        self.session.add(self.tour)
        self.session.commit()
        self.client = self.admin.app.test_client()
        with self.client.session_transaction() as flask_session:
            flask_session["admin"] = True

    def tearDown(self):
        self.session.rollback()
        self.session.close()

    def test_saving_works_with_the_form_check_on(self):
        """As on the real site: a form without its token ends the login."""
        import html
        import re
        from models import Tournament
        address = f"/tournaments/{self.tour.id}"
        self.admin.app.config["WTF_CSRF_ENABLED"] = True
        try:
            page = self.client.get(address).get_data(as_text=True)
            form = next(f for f in re.findall(r"<form.*?</form>", page, re.S) if 'value="save_dynamics"' in f)
            sent = {k: html.unescape(v) for k, v in re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', form)}
            reply = self.client.post(address, data={**sent, "dynamics_master": "on", "dynamics_enabled": "on", "dynamics_strength": "normal"})
        finally:
            self.admin.app.config["WTF_CSRF_ENABLED"] = False
        self.assertNotIn("login", reply.location)
        self.session.expire_all()
        self.assertTrue(self.session.get(Tournament, self.tour.id).dynamics_enabled)

    def test_every_form_of_the_website_carries_its_token(self):
        import re
        from pathlib import Path
        missing = []
        for path in sorted((Path(__file__).parents[1] / "templates").rglob("*.html")):
            text = path.read_text(encoding="utf-8")
            macros = [m[1] for m in re.finditer(r"{%-?\s*macro (\w+)\(.*?endmacro", text, re.S) if "csrf_token" in m[0]]
            for form in re.finditer(r"<form\b[^>]*method\s*=\s*[\"']?post.*?</form>", text, re.S | re.I):
                if "csrf_token" not in form[0] and not any(re.search(rf"{{{{\s*{name}\(", form[0]) for name in macros):
                    missing.append(f"{path.name}:{text[:form.start()].count(chr(10)) + 1}")
        self.assertEqual(missing, [])

    def test_the_strength_is_chosen_here(self):
        from models import Tournament
        self.assertEqual(self.tour.dynamics_strength, "normal")
        self.save(dynamics_master="on", dynamics_enabled="on", dynamics_strength="strong")
        self.session.expire_all()
        self.assertEqual(self.session.get(Tournament, self.tour.id).dynamics_strength, "strong")
        self.save(dynamics_master="on", dynamics_enabled="on", dynamics_strength="mad")
        self.session.expire_all()
        self.assertEqual(self.session.get(Tournament, self.tour.id).dynamics_strength, "strong")
        page = self.client.get(f"/tournaments/{self.tour.id}").get_data(as_text=True)
        self.assertIn('<option value="strong" selected>', page)

    def test_messages_to_team_owners_are_switched_here(self):
        from models import TournamentTeam, User
        from services.stats_hub import owner_news
        tag = 880000000 + self.tour.id * 10
        self.session.add_all([User(telegram_id=tag, first_name="Asha <3"),
                              TournamentTeam(tournament_id=self.tour.id, name="Alpha", owner_tg_id=tag),
                              TournamentTeam(tournament_id=self.tour.id, name="Beta", owner_tg_id=tag + 1),
                              TournamentTeam(tournament_id=self.tour.id, name="Gamma")])
        self.session.commit()
        owner_news.choose(tag + 1, owner_news.BLOCKED)
        page = " ".join(self.client.get(f"/tournaments/{self.tour.id}").get_data(as_text=True).split())
        self.assertIn("Asha &lt;3 (no message yet)", page)
        self.assertIn(f"{tag + 1} (must press Start)", page)
        self.assertIn("<strong>Gamma</strong>: no owner set", page)
        self.assertIn("Stats HQ is not running now", page)
        for on in ("0", "1"):
            self.client.post(f"/tournaments/{self.tour.id}", data={"action": "set_owner_news", "on": on}, follow_redirects=True)
            self.assertEqual(owner_news.tournament_on(self.tour.id), on == "1")

    def test_playing_xis_are_saved_here(self):
        import json
        from models import ChallengePlayer, ChallengeTeam, Tournament, TournamentTeam
        from services import team_sheet
        side = ChallengeTeam(league_id=self.league.id, name="Alpha")
        self.session.add(side)
        self.session.flush()
        team = TournamentTeam(tournament_id=self.tour.id, name="Alpha", challenge_team_id=side.id)
        roles = ["Wicket Keeper"] * 2 + ["Batsman"] * 8 + ["Bowler"] * 9
        self.session.add_all([team, *(ChallengePlayer(team_id=side.id, name=f"Man <{n}", sort_order=n, details_json=json.dumps(dict(category=r, rating=90 - n))) for n, r in enumerate(roles))])
        self.session.commit()
        where = f"/tournaments/{self.tour.id}"
        page = " ".join(self.client.get(f"{where}?sheet={team.id}").get_data(as_text=True).split())
        self.assertIn("Playing XIs before the match", page)
        self.assertIn("Man &lt;0", page)
        form = {f"p_{p['id']}": place for p, place in team_sheet.website(self.session, self.tour, team.id)["rows"]}
        short = {**form, next(iter(form)): ""}
        reply = self.client.post(where, data={"action": "save_team_sheet", "team": team.id, "plan": "main", **short}, follow_redirects=True)
        self.assertIn("You have 10", reply.get_data(as_text=True))
        self.assertEqual(team_sheet.saved(self.session, team.id), {})
        self.client.post(where, data={"action": "save_team_sheet", "team": team.id, "plan": "main", **form})
        self.session.expire_all()
        self.assertEqual(set(team_sheet.saved(self.session, team.id)), {"main"})
        self.client.post(where, data={"action": "clear_team_sheet", "team": team.id, "plan": "main"})
        self.session.expire_all()
        self.assertEqual(team_sheet.saved(self.session, team.id), {})
        self.client.post(where, data={"action": "best_team_sheet", "team": team.id})
        self.session.expire_all()
        self.assertEqual(set(team_sheet.saved(self.session, team.id)), {"main"})
        self.client.post(where, data={"action": "best_team_sheet", "team": 10 ** 6})      # not a team of this tournament
        for on in ("0", "1"):
            self.client.post(where, data={"action": "switch_team_sheets", "on": on})
            self.session.expire_all()
            self.assertEqual(self.session.get(Tournament, self.tour.id).team_sheets_enabled, on == "1")

    def test_home_grounds_are_switched_on_and_set_here(self):
        from models import Tournament, TournamentTeam
        from services import home_ground
        team = TournamentTeam(tournament_id=self.tour.id, name="Alpha <1>")
        self.session.add(team)
        self.session.commit()
        where = f"/tournaments/{self.tour.id}"
        self.assertNotIn('id="home-grounds"', self.client.get(where).get_data(as_text=True))
        self.client.post(where, data={"action": "save_settings", "name": self.tour.name, "pitch_mode": "ground"})
        self.session.expire_all()
        page = self.client.get(where).get_data(as_text=True)
        self.assertIn('id="home-grounds"', page)
        self.assertIn('<option value="ground" selected>', page)
        self.assertIn("Alpha &lt;1&gt;", page)

        def kinds():
            self.session.expire_all()
            return [p.type for p in home_ground.pitches(self.session, self.session.get(Tournament, self.tour.id), self.session.get(TournamentTeam, team.id))]
        before = kinds()
        for team_id, chosen in ((team.id, ["Dry", "Dry", "Flat"]), (10 ** 6, ["Dry", "Green", "Flat"]), ("x", ["Dry", "Green", "Flat"])):
            self.assertEqual(200, self.client.post(where, data={"action": "set_home_pitches", "team": team_id, "kind": chosen}, follow_redirects=True).status_code)
            self.assertEqual(before, kinds())
        self.client.post(where, data={"action": "set_home_pitches", "team": team.id, "kind": ["Dry", "Green", "Flat"]})
        self.assertEqual(["Dry", "Green", "Flat"], kinds())
        self.client.post(where, data={"action": "set_home_pitches", "team": team.id, "kind": ["Dead", "Green", "Flat"]})
        self.assertEqual(["Dry", "Green", "Flat"], kinds())                 # not offered any more
        self.session.get(TournamentTeam, team.id).ground_pitches_json = '["Dead", "Green", "Flat"]'
        self.session.commit()
        self.client.post(where, data={"action": "set_home_pitches", "team": team.id, "kind": ["Dead", "Green", "Hard"]})
        self.assertEqual(["Dead", "Green", "Hard"], kinds())
        self.assertIn("<option selected>Dead</option>", self.client.get(where).get_data(as_text=True))        # so that saving again keeps it

    def test_the_pitch_draft_is_run_from_here(self):
        from models import Tournament, TournamentTeam
        from services import pitch_draft as P
        self.session.get(Tournament, self.tour.id).pitch_mode = "ground"
        self.session.add_all([TournamentTeam(tournament_id=self.tour.id, name=n, owner_tg_id=i) for i, n in enumerate(("Alpha", "Bravo"), 1)])
        self.session.commit()
        where = f"/tournaments/{self.tour.id}"

        def do(what, **more):
            reply = self.client.post(where, data={"action": "pitch_draft", "do": what, **more}, follow_redirects=True)
            self.assertEqual(200, reply.status_code)
            self.session.expire_all()
            return reply.get_data(as_text=True)
        self.assertIn("Start the pitch draft", self.client.get(where).get_data(as_text=True))
        self.assertIn("Not done", do("start", seconds="3"))
        self.assertIn("Activate the tournament first", do("start", seconds="60"))
        self.session.get(Tournament, self.tour.id).status = "active"
        self.session.commit()
        page = do("start", seconds="1.5", seconds_unit="60")
        self.assertEqual(90, P.world(self.session, self.tour.id).draft.seconds)
        page = do("time", seconds="2", seconds_unit="3600")
        self.assertIn("counts from the next pick on", page)
        self.assertIn('value="2" required', page)
        self.assertIn('<option value="3600" selected>hours</option>', page)
        self.assertIn("Not done", do("time", seconds="25", seconds_unit="3600"))
        page = do("start", seconds="60")
        self.assertIn("started already", page)
        self.assertIn("to choose", page)
        P.pick(self.session.get(Tournament, self.tour.id), P.on_turn(P.world(self.session, self.tour.id)), "Green")
        self.assertIn("is paused", do("pause"))
        self.assertIn("was taken back", do("undo"))
        self.assertIn("goes on", do("resume"))
        page = do("finish")
        self.assertIn("Every team has three pitches", page)
        self.assertIn("Spare now: Dusty", page)
        self.assertIn("Draft again", page)

    def test_clubs_and_coaches_are_run_from_here(self):
        from models import Tournament, TournamentCoach, TournamentDynamicsConfig, TournamentTeam
        from services import club_coaches as C
        from services.tournament_dynamics_config import invalidate_cache
        teams = [TournamentTeam(tournament_id=self.tour.id, name=name, owner_tg_id=n) for n, name in enumerate(("Alpha <1>", "Bravo"), 1)]
        self.session.add_all(teams)
        self.session.commit()
        ids = [t.id for t in teams]
        where = f"/tournaments/{self.tour.id}"

        def do(what, **more):
            reply = self.client.post(where, data={"action": "club_coaches", "do": what, **more}, follow_redirects=True)
            self.assertEqual(200, reply.status_code)
            self.session.expire_all()
            return reply.get_data(as_text=True)

        def world():
            return C.world(self.session, self.tour.id)
        self.assertIn('id="coaches"', self.client.get(where).get_data(as_text=True))
        self.assertIsNone(world())
        self.assertIn("110 coaches", do("on"))
        page = self.client.get(where).get_data(as_text=True)
        self.assertIn("Add extra coaches", page)
        self.assertIn("Jhulan Goswami", page)
        extra = self.session.query(TournamentCoach).filter_by(tournament_id=self.tour.id, name="Catherine Dalton").one()
        self.session.delete(extra)
        self.session.commit()
        self.assertIn("Added 1 extra coach.", do("extra_coaches"))
        self.assertIn("110 coaches", self.client.get(where).get_data(as_text=True))
        self.assertIn("extra coaches are in the list already", do("extra_coaches"))
        self.assertIn("Coaches are on already", do("on"))
        page = do("settings", grant="10", seconds="60", **{f"purse_{ids[0]}": "2.5", f"purse_{ids[1]}": "4"})
        self.assertIn("Alpha &lt;1&gt;", page)
        self.assertEqual([125 * C.CRORE // 10, 14 * C.CRORE], [world().clubs[i].purse for i in ids])
        for bad in (dict(grant="x"), dict(grant="nan"), dict(grant="-1"), dict(grant="10", seconds="5")):
            self.assertIn("Not saved", do("settings", **{"seconds": "60", **bad}))
        page = do("settings", grant="10", seconds="1", seconds_unit="3600", counter="20", counter_unit="60")
        self.assertEqual((3600, 1200), (world().draft.seconds, world().draft.counter_seconds))
        self.assertIn('<option value="3600" selected>hours</option>', page)
        self.assertIn('<option value="60" selected>minutes</option>', page)
        self.assertIn("the draft takes about 16 hours if", page)       # 12 picks of an hour, and 20 minutes for each to counter
        self.assertIn("Draft-auction bot isn't running", page)
        self.assertIn("/tsetchat", page)
        from services import draft_bot
        draft_bot.beat("DraftBot")
        self.session.get(Tournament, self.tour.id).announce_chat_id = "-1007"
        self.session.commit()
        page = self.client.get(where).get_data(as_text=True)
        self.assertNotIn("bot isn't running", page)
        self.assertIn("https://t.me/DraftBot", page)
        self.assertIn("coach was saved", do("coach", name="New <Man>", kind="spin", stars="2", price="75.5", fee="6"))
        new = self.session.query(TournamentCoach).filter_by(name="New <Man>").one()
        self.assertEqual((7_550_000, 600_000), (new.price, new.fee))
        self.assertIn("in the list already", do("coach", name="New <Man>", kind="spin", stars="2", price="1", fee="6"))
        do("coach", coach=new.id, name="Newer", kind="bat", stars="1", price="1", fee="1")
        self.assertIn("removed", do("coach", coach=new.id, remove="1"))
        self.assertIn("Team Management", do("start"))
        self.session.get(Tournament, self.tour.id).dynamics_enabled = True
        config = self.session.query(TournamentDynamicsConfig).first() or TournamentDynamicsConfig()
        config.enabled = True
        self.session.add(config)
        self.session.commit()
        invalidate_cache()
        self.assertIn("Activate the tournament first", do("start"))
        self.session.get(Tournament, self.tour.id).status = "active"
        self.session.commit()
        self.assertIn("draft has started", do("start"))
        self.assertEqual(("live", ids), (world().draft.status, world().order))
        do("pause")
        self.assertEqual("paused", world().draft.status)
        do("resume")
        C.pick(self.tour, ids[0], next(c.id for c in world().coaches.values() if c.name == "Tom Moody"))
        self.session.commit()
        page = self.client.get(where).get_data(as_text=True)
        self.assertIn("Sold to Alpha &lt;1&gt;", page)
        self.assertIn("Can still offer more: Bravo", page)
        self.assertIn("Too late", do("sell", n="0"))
        self.assertIn("Tom Moody is sold to Alpha", do("sell", n=world().bid.n))
        self.assertEqual([ids[0]], list(world().hired.values()))
        self.assertIn("Tom Moody", do("undo"))
        self.assertEqual({}, world().hired)
        page = do("ai")
        self.assertIn("The AI signed 12 coaches", page)
        self.assertIn("Every club has all six kinds now", page)
        self.assertNotIn("AI picks for every club", page)
        self.assertIn("Take back what the AI picked", page)
        self.assertIn("AI picks for every club", do("undo"))
        self.assertEqual({}, world().hired)
        do("finish")
        self.assertEqual("done", world().draft.status)
        self.assertIn("could not be read", do("nonsense"))
        moody = next(c.id for c in world().coaches.values() if c.name == "Tom Moody")
        C.pick(self.tour, ids[0], moody)
        self.assertNotIn('id="let-go"', self.client.get(where).get_data(as_text=True))
        C.let_go(self.tour, ids[0], moody)
        C.pick(self.tour, ids[1], moody)
        self.session.expire_all()
        page = self.client.get(where).get_data(as_text=True)
        self.assertIn('id="let-go"', page)
        self.assertIn("now with Bravo", page)
        page = do("give_back", team=ids[0], coach=moody)
        self.assertIn(f"Tom Moody: back with the same contract. Bravo no longer have Tom Moody ({C.money(world().coaches[moody].price)} back).", page)
        self.assertEqual({moody: ids[0]}, world().hired)
        self.assertIn("nothing to give back", do("give_back", team=ids[0]))
        do("off")
        self.assertIsNone(world())
        self.assertEqual(0, self.session.query(TournamentCoach).count())

    def save(self, **fields):
        data = {"action": "save_dynamics"}
        data.update(fields)
        response = self.client.post(f"/tournaments/{self.tour.id}", data=data,
                                    follow_redirects=True)
        self.assertEqual(200, response.status_code)
        self.session.expire_all()
        return response.get_data(as_text=True)

    def _master_enabled(self):
        from models import TournamentDynamicsConfig
        row = (self.session.query(TournamentDynamicsConfig)
               .order_by(TournamentDynamicsConfig.id).first())
        return bool(row and row.enabled)

    def test_detail_page_renders_the_team_management_card(self):
        body = self.client.get(f"/tournaments/{self.tour.id}").get_data(as_text=True)
        self.assertIn('value="save_dynamics"', body)
        self.assertIn('name="dynamics_master"', body)
        self.assertIn('name="dynamics_enabled"', body)
        # Starts off, so the header carries the "system off" hint.
        self.assertIn("system off", body)

    def test_both_gates_turn_on_and_is_enabled_agrees(self):
        from services import tournament_dynamics as td
        self.save(dynamics_master="on", dynamics_enabled="on")
        self.assertTrue(self._master_enabled())
        self.assertTrue(self.tour.dynamics_enabled)
        self.assertTrue(td.is_enabled(self.session, self.tour.id))

    def test_unchecked_boxes_turn_each_gate_back_off(self):
        from services import tournament_dynamics as td
        self.save(dynamics_master="on", dynamics_enabled="on")
        self.assertTrue(td.is_enabled(self.session, self.tour.id))

        # A form that omits dynamics_enabled (box unchecked) opts the tournament
        # out again; the master stays as submitted.
        self.save(dynamics_master="on")
        self.assertTrue(self._master_enabled())
        self.assertFalse(self.tour.dynamics_enabled)
        self.assertFalse(td.is_enabled(self.session, self.tour.id))

        # Clearing the master too turns the whole system off.
        self.save()
        self.assertFalse(self._master_enabled())
        self.assertFalse(self.tour.dynamics_enabled)

    def test_opted_in_without_master_warns_and_is_still_disabled(self):
        from services import tournament_dynamics as td
        body = self.save(dynamics_enabled="on")
        self.assertTrue(self.tour.dynamics_enabled)
        self.assertFalse(self._master_enabled())
        self.assertFalse(td.is_enabled(self.session, self.tour.id))
        # The re-rendered page flags the half-on state.
        self.assertIn("master switch is off", body)

    def test_save_writes_an_admin_log_entry(self):
        from models import AdminLog
        self.save(dynamics_master="on", dynamics_enabled="on")
        entry = (self.session.query(AdminLog)
                 .filter_by(action="tournament_dynamics", target_id=self.tour.id)
                 .first())
        self.assertIsNotNone(entry)


if __name__ == "__main__":
    unittest.main()
