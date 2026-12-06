"""The /dynamics admin command — the in-chat control for the Tournament
Dynamics master switch, per-tournament opt-in and sub-system flags. Drives the
handler the way Telegram does (a fake Update/Context), asserting each toggle
writes the right flag and that the status read-out reflects both gates."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _tour_fixture  # noqa: E402
import _module_swap  # noqa: E402

# tournament_admin binds get_session/models at import time, so it must be
# imported fresh against the test database. Save/unload it symmetrically (not a
# bare pop) so the next suite's own save/restore sees the state it expects.
_ADMIN_MOD = ("handlers.tournament_admin",)
_SAVED_ADMIN = {}


def setUpModule():
    _tour_fixture.setup_module_db()
    global _SAVED_ADMIN
    _SAVED_ADMIN = _module_swap.save(_ADMIN_MOD)
    _module_swap.unload(_ADMIN_MOD)


def tearDownModule():
    _module_swap.restore(_SAVED_ADMIN)
    _tour_fixture.teardown_module_db()


class DynamicsCommandTests(_tour_fixture.FourTeamCase):
    ADMIN = 7777

    def setUp(self):
        super().setUp()
        from services import tournament_dynamics_config as tdc
        from models import TournamentDynamicsConfig
        # The config row lives in the module-scoped DB, so clear it between
        # tests to start each from the off/no-row state.
        self.session.query(TournamentDynamicsConfig).delete()
        self.session.commit()
        tdc.invalidate_cache()
        self.tdc = tdc

    def tearDown(self):
        self.tdc.invalidate_cache()
        super().tearDown()

    def run_cmd(self, *args):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import patch
        from handlers import tournament_admin as H

        replies = []

        async def reply_text(text, **kwargs):
            replies.append(text)

        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=self.ADMIN),
            effective_message=SimpleNamespace(reply_text=reply_text))
        context = SimpleNamespace(args=list(args))
        self.session.commit()
        with patch.object(H, "is_admin", lambda uid: uid == self.ADMIN):
            asyncio.run(H.dynamics_handler(update, context))
        self.session.expire_all()
        return "\n".join(replies)

    def _row(self):
        from models import TournamentDynamicsConfig
        return self.session.query(TournamentDynamicsConfig).first()

    # ── master switch ──────────────────────────────────────────────────
    def test_master_on_creates_row_and_enables(self):
        self.assertIsNone(self._row())          # no config row yet
        text = self.run_cmd("on")
        self.assertTrue(self._row().enabled)
        self.assertIn("ON", text)

    def test_master_off_disables(self):
        self.run_cmd("on")
        self.run_cmd("off")
        self.assertFalse(self._row().enabled)

    # ── per-tournament opt-in ──────────────────────────────────────────
    def test_tour_opt_in_sets_flag(self):
        self.run_cmd("on")
        text = self.run_cmd("tour", "on", f"#{self.tour.id}")
        self.session.refresh(self.tour)
        self.assertTrue(self.tour.dynamics_enabled)
        self.assertIn("ON", text)

    def test_tour_opt_in_warns_when_master_off(self):
        # Opting a tournament in while the master is off must warn, not silently
        # pretend the feature is live.
        text = self.run_cmd("tour", "on", f"#{self.tour.id}")
        self.session.refresh(self.tour)
        self.assertTrue(self.tour.dynamics_enabled)
        self.assertIn("master switch is still OFF", text)

    def test_tour_off_clears_flag(self):
        self.run_cmd("on")
        self.run_cmd("tour", "on", f"#{self.tour.id}")
        self.run_cmd("tour", "off", f"#{self.tour.id}")
        self.session.refresh(self.tour)
        self.assertFalse(self.tour.dynamics_enabled)

    # ── sub-system flags ───────────────────────────────────────────────
    def test_sub_flag_toggles_column(self):
        self.run_cmd("on")
        self.run_cmd("sub", "power", "off")
        self.assertFalse(self._row().match_power_enabled)
        self.run_cmd("sub", "power", "on")
        self.assertTrue(self._row().match_power_enabled)

    def test_unknown_sub_flag_is_rejected(self):
        text = self.run_cmd("sub", "nonsense", "on")
        self.assertIn("Names:", text)

    # ── status read-out ────────────────────────────────────────────────
    def test_status_reports_both_gates(self):
        self.tour.is_active = True            # a genuinely running tournament
        self.session.commit()
        self.run_cmd("on")
        self.run_cmd("tour", "on", f"#{self.tour.id}")
        text = self.run_cmd()
        self.assertIn("Master switch: 🟢 ON", text)
        self.assertIn("active", text)        # the opted-in running tournament

    def test_non_admin_blocked(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import asyncio
        from handlers import tournament_admin as H
        replies = []

        async def reply_text(text, **kwargs):
            replies.append(text)

        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=999),   # not the admin
            effective_message=SimpleNamespace(reply_text=reply_text))
        context = SimpleNamespace(args=["on"])
        with patch.object(H, "is_admin", lambda uid: uid == self.ADMIN):
            asyncio.run(H.dynamics_handler(update, context))
        self.assertIsNone(self._row())        # nothing was created/changed
        self.assertTrue(any("admin" in r.lower() for r in replies))


if __name__ == "__main__":
    unittest.main()
