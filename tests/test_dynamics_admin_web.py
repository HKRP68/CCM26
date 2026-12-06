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
        # The form must carry a CSRF token or the save returns "session
        # expired" under Flask-WTF (which is on in production).
        self.assertIn('name="csrf_token"', body)
        # Starts off, so the header carries the "system off" hint.
        self.assertIn("system off", body)

    def test_save_requires_a_csrf_token(self):
        """With CSRF enforcement on (as in production), a form that carries a
        valid csrf_token saves instead of returning 'session expired'."""
        import re as _re
        app = self.admin.app
        prev = app.config.get("WTF_CSRF_ENABLED")
        app.config["WTF_CSRF_ENABLED"] = True
        try:
            client = app.test_client()
            with client.session_transaction() as sess:
                sess["admin"] = True
            # Render the page to mint a token tied to this client's session,
            # then post it back — mirrors a real browser round-trip.
            body = client.get(f"/tournaments/{self.tour.id}").get_data(as_text=True)
            m = _re.search(r'name="csrf_token"\s+value="([^"]+)"', body)
            self.assertIsNotNone(m, "detail page did not render a csrf_token")
            resp = client.post(f"/tournaments/{self.tour.id}",
                               data={"action": "save_dynamics",
                                     "dynamics_master": "on",
                                     "dynamics_enabled": "on",
                                     "csrf_token": m.group(1)},
                               follow_redirects=True)
            self.assertEqual(200, resp.status_code)
            self.session.expire_all()
            self.assertTrue(self.tour.dynamics_enabled)
            self.assertNotIn("session expired", resp.get_data(as_text=True).lower())
        finally:
            app.config["WTF_CSRF_ENABLED"] = prev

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
