"""3TC rows must stay out of every two-player system.

3-Team Cricket is written to the same ``matches`` table as the duels, with the
third captain in ``user3_id``. Any query that reads a row as "the match between
``user1_id`` and ``user2_id``" therefore sees a 3TC game as a head-to-head that
was never played — and its ``winner_id`` can be the third captain, who is in
neither column, so the duel is scored for someone who was not in it.

These tests pin the exclusion at both ends: the shared filter
(``services.match_outcome.two_sided_only``), and the two queries that read the
pair — ``handlers/h2h.py`` and ``services.rivalry_service._history`` — including
that rows written before ``match_type`` existed (NULL) are still counted.
"""

import os
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _module_swap  # noqa: E402

_PREV_DATABASE_URL = None
_SAVED_MODULES = {}
_TMP = None
_ENGINE = None
_MODULE_NAMES = ("database", "models", "models_events", "config",
                 "handlers.h2h", "services.rivalry_service",
                 "services.match_outcome", "services.rich_message",
                 "handlers.profile", "services.miniapp_clubhouse",
                 "services.rewind.store")

ANA, BO, CAL = 7201, 7202, 7203
NAMES = {ANA: "Ana", BO: "Bo", CAL: "Cal"}


def setUpModule():
    global _PREV_DATABASE_URL, _SAVED_MODULES, _TMP, _ENGINE

    _PREV_DATABASE_URL = os.environ.get("DATABASE_URL")
    os.environ["RICH_TEXT"] = "0"
    _SAVED_MODULES = _module_swap.save(_MODULE_NAMES)
    _module_swap.unload(_MODULE_NAMES)

    _TMP = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    _TMP.close()
    os.environ["DATABASE_URL"] = f"sqlite:///{_TMP.name}"

    from database import Base, engine
    import models  # noqa: F401
    import models_events  # noqa: F401

    _ENGINE = engine
    Base.metadata.create_all(bind=engine)


def tearDownModule():
    if _ENGINE is not None:
        _ENGINE.dispose()
    if _PREV_DATABASE_URL is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = _PREV_DATABASE_URL
    os.environ.pop("RICH_TEXT", None)
    _module_swap.restore(_SAVED_MODULES)
    try:
        os.unlink(_TMP.name)
    except OSError:
        pass


def _ids(session):
    from models import User
    out = {}
    for tg, label in NAMES.items():
        user = session.query(User).filter(User.telegram_id == tg).first()
        if not user:
            user = User(telegram_id=tg, first_name=label, username=label.lower())
            session.add(user)
            session.flush()
        out[tg] = user.id
    session.commit()
    return out


class _Fixture(unittest.TestCase):
    """A clean matches table per test, with the three captains present."""

    def setUp(self):
        from database import get_session
        from models import Match
        self.session = get_session()
        self.session.query(Match).delete()
        self.session.commit()
        self.ids = _ids(self.session)
        self.addCleanup(self.session.close)

    def _match(self, **kw):
        from models import Match
        from services.match_outcome import END_COMPLETED
        row = Match(status="completed", end_reason=END_COMPLETED, **kw)
        self.session.add(row)
        self.session.commit()
        return row


class FilterTests(_Fixture):
    def test_the_filter_drops_three_captain_rows_only(self):
        from models import Match
        from services.match_outcome import TYPE_THREETC, two_sided_only

        self._match(user1_id=self.ids[ANA], user2_id=self.ids[BO],
                    winner_id=self.ids[ANA], match_type="cipl_approach")
        self._match(user1_id=self.ids[ANA], user2_id=self.ids[BO],
                    user3_id=self.ids[CAL], winner_id=self.ids[CAL],
                    match_type=TYPE_THREETC)

        kept = self.session.query(Match).filter(two_sided_only(Match)).all()
        self.assertEqual([m.match_type for m in kept], ["cipl_approach"])

    def test_a_row_written_before_match_type_existed_is_kept(self):
        """The NULL trap: ``match_type != 'threetc'`` is NULL for a NULL row,
        which SQL treats as not-true, silently dropping the whole back
        catalogue."""
        from models import Match
        from services.match_outcome import two_sided_only

        self._match(user1_id=self.ids[ANA], user2_id=self.ids[BO],
                    winner_id=self.ids[BO])          # match_type stays NULL
        kept = self.session.query(Match).filter(two_sided_only(Match)).all()
        self.assertEqual(len(kept), 1)
        self.assertIsNone(kept[0].match_type)


class RivalryHistoryTests(_Fixture):
    def test_a_3tc_game_is_not_rivalry_history(self):
        from services.match_outcome import TYPE_THREETC
        from services import rivalry_service

        self._match(user1_id=self.ids[ANA], user2_id=self.ids[BO],
                    winner_id=self.ids[ANA], match_type="cipl_approach")
        self._match(user1_id=self.ids[ANA], user2_id=self.ids[BO],
                    user3_id=self.ids[CAL], winner_id=self.ids[CAL],
                    match_type=TYPE_THREETC, margin_type="runs", margin_value=12)

        history = rivalry_service._history(self.session, self.ids[ANA], self.ids[BO])
        self.assertEqual(len(history), 1, "the 3TC row was counted as a duel")
        self.assertEqual(history[0].match_type, "cipl_approach")

    def test_the_third_captains_win_is_not_read_as_a_tie(self):
        """The specific misread: p3 wins, so neither pair column holds the
        winner, and the row looks like a drawn duel between p1 and p2."""
        from services.match_outcome import TYPE_THREETC
        from services import rivalry_service

        row = self._match(user1_id=self.ids[ANA], user2_id=self.ids[BO],
                          user3_id=self.ids[CAL], winner_id=self.ids[CAL],
                          match_type=TYPE_THREETC, margin_type="runs",
                          margin_value=12)
        self.assertNotIn(row.winner_id, (self.ids[ANA], self.ids[BO]))
        self.assertEqual(
            rivalry_service._history(self.session, self.ids[ANA], self.ids[BO]), [])


class H2HCommandTests(_Fixture):
    """/h2h itself, not a replica of its query."""

    def _run_h2h(self):
        import asyncio
        from handlers import h2h as mod

        update = MagicMock()
        update.effective_user = MagicMock(id=ANA, username="ana", first_name="Ana")
        update.message = MagicMock()
        update.message.reply_text = AsyncMock()
        context = MagicMock()

        from models import User
        target = self.session.query(User).filter(User.telegram_id == BO).first()
        target_id = target.id
        original = mod.resolve_command_target

        def _resolve(session, *a, **k):
            return session.query(User).filter(User.id == target_id).first(), None

        mod.resolve_command_target = _resolve
        try:
            asyncio.run(mod.h2h_handler(update, context))
        finally:
            mod.resolve_command_target = original
        return " ".join(str(c.args[0]) for c in update.message.reply_text.call_args_list)

    def test_h2h_counts_the_duel_and_not_the_3tc_game(self):
        from services.match_outcome import TYPE_THREETC

        self._match(user1_id=self.ids[ANA], user2_id=self.ids[BO],
                    winner_id=self.ids[ANA], match_type="cipl_approach",
                    margin_type="runs", margin_value=7)
        self._match(user1_id=self.ids[ANA], user2_id=self.ids[BO],
                    user3_id=self.ids[CAL], winner_id=self.ids[CAL],
                    match_type=TYPE_THREETC, margin_type="runs", margin_value=12)

        text = self._run_h2h()
        self.assertIn("Played <b>1</b>", text)
        self.assertNotIn("Played <b>2</b>", text)

    def test_h2h_with_only_a_3tc_game_reports_no_series(self):
        from services.match_outcome import TYPE_THREETC

        self._match(user1_id=self.ids[ANA], user2_id=self.ids[BO],
                    user3_id=self.ids[CAL], winner_id=self.ids[CAL],
                    match_type=TYPE_THREETC, margin_type="runs", margin_value=12)
        self.assertIn("No completed matches between you two yet", self._run_h2h())


if __name__ == "__main__":
    unittest.main()


class RecentResultsTests(_Fixture):
    """``/myprofile``'s results page and the Mini App clubhouse.

    Both read the opponent as "whichever of user1/user2 is not me", which a
    three-captain match has no answer to: p1 was shown a 3TC game as a result
    against p2 — a LOSS to someone who may not have won it, since the winner can
    be p3 — and p3, in neither column, never saw the match at all.
    """

    def _rows(self):
        self._match(user1_id=self.ids[ANA], user2_id=self.ids[BO],
                    winner_id=self.ids[ANA], match_type="cipl_approach",
                    margin_type="runs", margin_value=9, overs=20)
        self._match(user1_id=self.ids[ANA], user2_id=self.ids[BO],
                    user3_id=self.ids[CAL], winner_id=self.ids[CAL],
                    match_type="threetc", margin_type="runs", margin_value=12,
                    overs=6)

    def _user(self, tg):
        from models import User
        return self.session.query(User).filter(User.telegram_id == tg).first()

    def test_the_profile_results_page_leaves_3tc_out(self):
        from handlers import profile

        self._rows()
        text, _buttons = profile._format_results(self.session, self._user(ANA))
        # The duel is there and the 3TC game is not: with it in, Ana reads a
        # second line, a loss "to Bo", for a match Cal won.
        self.assertIn("won by 9 runs", text)
        self.assertEqual(text.count("🟢"), 1, text)
        self.assertNotIn("lost", text.lower(), text)
        self.assertNotIn("12 runs", text, text)

    def test_the_profile_results_page_of_the_third_captain_is_empty(self):
        """Cal is in neither pair column, so excluding the row costs nothing —
        and leaving it in would show Cal's own win to Ana and Bo but not Cal."""
        from handlers import profile

        self._rows()
        text, _buttons = profile._format_results(self.session, self._user(CAL))
        self.assertIn("No completed matches yet", text)

    def test_the_clubhouse_leaves_3tc_out(self):
        from services import miniapp_clubhouse

        self._rows()
        payload = miniapp_clubhouse.matches(self.session, self._user(ANA), None)
        self.assertEqual(len(payload["matches"]), 1,
                         f"3TC reached the clubhouse: {payload['matches']}")
        self.assertEqual(payload["matches"][0]["result"], "Won")
        self.assertEqual(payload["matches"][0]["overs"], 20)


class RewindRivalTests(_Fixture):
    """Rewind's "rival" is the player you met most often in the year.

    3TC is correctly registered as ``pvp`` in ``MATCH_TYPE_FAMILY`` — it is
    three humans — so the family filter does not exclude it. But it is not a
    *meeting*: the query reads ``user2_id`` as the opponent, which in a
    three-captain match is simply the second captain, and the third is
    invisible. Counting it would credit two players with a duel they never
    played.
    """

    def _meeting(self, **kw):
        from datetime import datetime
        return self._match(completed_at=datetime(2026, 6, 1), **kw)

    def _rival_of(self, tg):
        from database import get_session
        from models import User
        from datetime import datetime, timezone
        from services.rewind import store
        session = get_session()
        try:
            user = session.query(User).filter(User.telegram_id == tg).first()
            now = datetime(2026, 12, 1, tzinfo=timezone.utc)
            return store.rival(session, user.id, now)
        finally:
            session.close()

    def test_a_3tc_game_is_not_a_meeting(self):
        self._meeting(user1_id=self.ids[ANA], user2_id=self.ids[BO],
                      user3_id=self.ids[CAL], winner_id=self.ids[CAL],
                      match_type="threetc")
        self.assertIsNone(self._rival_of(ANA),
                          "a 3TC game was counted as a duel with p2")

    def test_a_real_duel_is_still_a_meeting(self):
        """The filter must only remove the three-captain rows."""
        self._meeting(user1_id=self.ids[ANA], user2_id=self.ids[BO],
                      winner_id=self.ids[ANA], match_type="cipl_approach")
        rival = self._rival_of(ANA)
        self.assertIsNotNone(rival, "the duel stopped counting")
        self.assertEqual(rival.get("played"), 1)
