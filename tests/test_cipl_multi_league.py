"""/cipl multi — each side picks a league, then a team from it.

Pins the pieces that make a cross-league friendly work:

  • argument parsing (``multi``, ``multi 10``, ``multi 100B``)
  • which leagues the admin has put in Multi
  • the league → team picker flow for both captains
  • each side's squad, team id and overseas rule come from its OWN league,
    even when a same-named team exists in the other one
  • a format set on the command is not overwritten by a league's own

Follows the throwaway-sqlite pattern from ``tests/test_tournament_team_lock.py``.
"""

import asyncio
import os
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _module_swap  # noqa: E402  (sibling helper; see its docstring)

_PREV_DATABASE_URL = None
_SAVED_MODULES = {}
_TMP = None
_ENGINE = None
_MODULE_NAMES = ("database", "models", "config", "handlers.challenge")


def setUpModule():
    global _PREV_DATABASE_URL, _SAVED_MODULES, _TMP, _ENGINE

    _PREV_DATABASE_URL = os.environ.get("DATABASE_URL")
    _SAVED_MODULES = _module_swap.save(_MODULE_NAMES)
    _module_swap.unload(_MODULE_NAMES)

    _TMP = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    _TMP.close()
    os.environ["DATABASE_URL"] = f"sqlite:///{_TMP.name}"

    from database import Base, engine
    import models  # noqa: F401  (registers the tables on Base)

    _ENGINE = engine
    Base.metadata.create_all(bind=engine)
    _seed()


def tearDownModule():
    if _ENGINE is not None:
        _ENGINE.dispose()
    if _PREV_DATABASE_URL is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = _PREV_DATABASE_URL
    _module_swap.restore(_SAVED_MODULES)
    try:
        os.unlink(_TMP.name)
    except OSError:
        pass


HOST_TG = 7001
GUEST_TG = 7002
IDS = {}


def _seed():
    from database import get_session
    from models import ChallengeLeague, ChallengeMode, ChallengePlayer, ChallengeTeam

    s = get_session()
    try:
        mode = ChallengeMode(name="Multi test mode")
        s.add(mode)
        s.flush()

        def league(name, code, sort, **kw):
            row = ChallengeLeague(mode_id=mode.id, name=name, short_code=code,
                                  sort_order=sort, **kw)
            s.add(row)
            s.flush()
            IDS[code] = row.id
            return row

        def team(lg, name, players, overseas=0):
            row = ChallengeTeam(league_id=lg.id, name=name)
            s.add(row)
            s.flush()
            IDS[(lg.short_code, name)] = row.id
            for i in range(players):
                s.add(ChallengePlayer(team_id=row.id, name=f"{lg.short_code} {name} P{i}",
                                      is_overseas=i < overseas, sort_order=i))

        alpha = league("Alpha League", "ALP", 1, max_overseas=4)
        beta = league("Beta League", "BET", 2, min_overseas=1, max_overseas=11)
        off = league("Off League", "OFF", 3, multi_enabled=False)
        league("Empty League", "EMP", 4)  # no teams → never offered
        league("Dead League", "DED", 5, is_active=False)

        # "Strikers" exists in both Alpha and Beta with different rosters.
        team(alpha, "Strikers", 12)
        team(alpha, "Kings", 12)
        team(beta, "Strikers", 13, overseas=2)
        team(beta, "Heat", 12)
        team(off, "Ghosts", 12)
        s.commit()
    finally:
        s.close()


def _query(data, from_id):
    q = MagicMock()
    q.data = data
    q.from_user.id = from_id
    q.answer = AsyncMock()
    q.edit_message_caption = AsyncMock()
    q.edit_message_text = AsyncMock()
    q.message = MagicMock()
    q.message.reply_text = AsyncMock()
    return q


class ParseMultiArgsTests(unittest.TestCase):
    def setUp(self):
        import handlers.challenge as challenge
        self.parse = challenge.parse_multi_args

    def test_not_multi(self):
        self.assertEqual(self.parse([]), (False, None, None, None))
        self.assertEqual(self.parse(["6"]), (False, None, None, None))

    def test_plain_multi_is_full_t20(self):
        self.assertEqual(self.parse(["Multi"]), (True, None, "T20", None))

    def test_multi_with_overs(self):
        self.assertEqual(self.parse(["multi", "10"]), (True, 10, "T20", None))
        self.assertEqual(self.parse(["MULTI", "T5"]), (True, 5, "T20", None))

    def test_multi_hundred(self):
        for token in ("100B", "100b", "100balls", "the100"):
            self.assertEqual(self.parse(["multi", token]), (True, None, "The100", None))

    def test_hundred_with_overs_is_refused(self):
        ok, overs, fmt, error = self.parse(["multi", "100B", "10"])
        self.assertTrue(ok)
        self.assertIsNotNone(error)

    def test_multi_over_twenty_overs_is_an_odi(self):
        self.assertEqual(self.parse(["multi", "50"]), (True, 50, "ODI", None))
        self.assertEqual(self.parse(["multi", "30ov"]), (True, 30, "ODI", None))

    def test_out_of_range_overs(self):
        self.assertIsNotNone(self.parse(["multi", "51"])[3])


class MultiLeagueListTests(unittest.TestCase):
    def test_only_active_enabled_leagues_with_teams(self):
        import handlers.challenge as challenge
        from database import get_session
        s = get_session()
        try:
            leagues = challenge._multi_leagues(s)
        finally:
            s.close()
        self.assertEqual([l["name"] for l in leagues], ["Alpha League", "Beta League"])
        self.assertEqual(leagues[0]["short"], "ALP")


class MultiPickerFlowTests(unittest.TestCase):
    def setUp(self):
        import handlers.challenge as challenge
        from database import get_session
        self.challenge = challenge
        s = get_session()
        try:
            leagues = challenge._multi_leagues(s)
        finally:
            s.close()
        self.draft = {
            "draft_id": 515151,
            "chat_id": -100,
            "host_tg_id": HOST_TG,
            "target_tg_id": GUEST_TG,
            "league_key": challenge.MULTI_LEAGUE_KEY,
            "league_name": challenge.MULTI_LEAGUE_NAME,
            "multi": True,
            "multi_leagues": leagues,
            "ball_format": "The100",
            "ball_format_locked": True,
            "teams": [],
            "team_codes": {},
            "turn": "host",
            "vs_bot": False,
            "host": {"user_id": 1, "tg_id": HOST_TG, "name": "Ana"},
            "target": {"user_id": 2, "tg_id": GUEST_TG, "name": "Bo"},
        }
        self.context = MagicMock()
        self.context.job_queue = None
        self.context.bot_data = {
            challenge._challenge_team_draft_key(self.draft["draft_id"]): self.draft}

    def _league(self, idx, from_id):
        q = _query(f"cl_mlg_{self.draft['draft_id']}_{idx}", from_id)
        asyncio.run(self.challenge.challenge_multi_league_callback(
            MagicMock(callback_query=q), self.context))
        return q

    def _team(self, name, from_id):
        idx = self.draft["teams"].index(name) if name in self.draft["teams"] else 0
        q = _query(f"cl_team_{self.draft['draft_id']}_{idx}", from_id)
        asyncio.run(self.challenge.challenge_team_callback(
            MagicMock(callback_query=q), self.context))
        return q

    def _buttons(self):
        markup = self.challenge._team_keyboard_for(self.draft, self.draft["draft_id"])
        return [b.callback_data for row in markup.inline_keyboard for b in row]

    def test_host_sees_leagues_first(self):
        data = self._buttons()
        self.assertIn(f"cl_mlg_{self.draft['draft_id']}_0", data)
        self.assertFalse(any(d.startswith("cl_team_") for d in data))
        self.assertIn("pick a league", self.challenge._team_picker_prompt(self.draft, "host"))

    def test_team_before_league_is_refused(self):
        q = self._team("Strikers", HOST_TG)
        self.assertIsNone(self.draft.get("host_team"))
        self.assertTrue(q.answer.call_args.kwargs.get("show_alert"))

    def test_guest_cannot_pick_the_hosts_league(self):
        q = self._league(0, GUEST_TG)
        self.assertNotIn("host_league_key", self.draft)
        self.assertTrue(q.answer.call_args.kwargs.get("show_alert"))

    def test_full_flow_cross_league(self):
        self._league(0, HOST_TG)
        self.assertEqual(self.draft["host_league_name"], "Alpha League")
        self.assertEqual(sorted(self.draft["teams"]), ["Kings", "Strikers"])
        self.assertIn(f"cl_mlg_{self.draft['draft_id']}_back", self._buttons())
        self._team("Strikers", HOST_TG)
        self.assertEqual(self.draft["host_team"], "Strikers")
        self.assertEqual(self.draft["turn"], "target")
        # Guest starts on the league list again.
        self.assertFalse(any(d.startswith("cl_team_") for d in self._buttons()))
        self._league(1, GUEST_TG)
        self.assertEqual(self.draft["target_league_name"], "Beta League")
        # Same name, different league → allowed and not hidden.
        self.assertIn(f"cl_team_{self.draft['draft_id']}_0", self._buttons())
        self._team("Strikers", GUEST_TG)
        self.assertEqual(self.draft["target_team"], "Strikers")
        self.assertEqual(self.draft["turn"], "complete")

        from database import get_session
        s = get_session()
        try:
            self.assertEqual(self.challenge._resolve_team_id(s, self.draft, "host"),
                             IDS[("ALP", "Strikers")])
            self.assertEqual(self.challenge._resolve_team_id(s, self.draft, "target"),
                             IDS[("BET", "Strikers")])
            self.assertEqual(len(self.challenge._query_team_players(s, self.draft, "host")), 12)
            self.assertEqual(len(self.challenge._query_team_players(s, self.draft, "target")), 13)
        finally:
            s.close()

        # Each side keeps its own league's overseas rule.
        self.assertEqual(self.challenge._challenge_overseas_rule(self.draft, "host").limits, (0, 4))
        self.assertEqual(self.challenge._challenge_overseas_rule(self.draft, "target").limits, (1, 11))

        # Loading a squad must not replace the format chosen on the command.
        players, team_id, cfg = self.challenge._load_team_players_with_retry(self.draft, "host")
        self.assertEqual(cfg.get("overseas_max"), 4)
        self.assertEqual(self.draft["ball_format"], "The100")

    def test_back_returns_to_league_list(self):
        self._league(0, HOST_TG)
        self._league("back", HOST_TG)
        self.assertNotIn("host_league_key", self.draft)
        self.assertNotIn("host", self.draft.get("side_overseas") or {})
        self.assertFalse(any(d.startswith("cl_team_") for d in self._buttons()))

    def test_same_league_same_team_follows_league_rule(self):
        from database import get_session
        from models import ChallengeLeague
        s = get_session()
        try:
            s.get(ChallengeLeague, IDS["ALP"]).same_team_allowed = False
            s.commit()
            self._league(0, HOST_TG)
            self._team("Kings", HOST_TG)
            self._league(0, GUEST_TG)
            q = self._team("Kings", GUEST_TG)
            self.assertIsNone(self.draft.get("target_team"))
            self.assertTrue(q.answer.call_args.kwargs.get("show_alert"))
        finally:
            s.get(ChallengeLeague, IDS["ALP"]).same_team_allowed = True
            s.commit()
            s.close()


class ImpactSwapPerUserRulesTests(unittest.TestCase):
    def test_by_user_overrides_the_shared_limit(self):
        from services.impact_player import cipl_swap_error
        xi = [{"roster_id": i, "is_overseas": i < 4, "active": True} for i in range(11)]
        incoming = {"roster_id": 99, "is_overseas": True}
        state = {"bat_xi": xi, "bat_user_tg": HOST_TG,
                 "xi_rules": {"min_overseas": 0, "max_overseas": 11,
                              "by_user": {str(HOST_TG): {"min_overseas": 0,
                                                          "max_overseas": 4}}}}
        # Swapping a local out for an overseas player would make five.
        self.assertIn("overseas", cipl_swap_error(state, "bat", 10, incoming).lower())
        state["xi_rules"]["by_user"] = {}
        self.assertNotIn("overseas", cipl_swap_error(state, "bat", 10, incoming).lower())


class StrictTeamIdentityTests(unittest.TestCase):
    """Cross-league isolation: a team is its immutable ``ChallengeTeam.id``.

    Rows live in their own ``multi_enabled=False`` leagues (so the Multi picker
    list the other suites assert on is untouched) and are removed in
    ``tearDownClass``. Exercises ``services.challenge_identity`` and the
    ``handlers.challenge`` helpers directly against the seeded sqlite DB.
    """

    NEW_IDS = {}

    @classmethod
    def setUpClass(cls):
        from database import get_session
        from models import (ChallengeLeague, ChallengeMode, ChallengePlayer,
                             ChallengeTeam)
        s = get_session()
        try:
            mode = s.query(ChallengeMode).first()

            def league(name, code, **kw):
                row = ChallengeLeague(mode_id=mode.id, name=name, short_code=code,
                                      multi_enabled=False, **kw)
                s.add(row)
                s.flush()
                cls.NEW_IDS[code] = row.id
                return row

            def team(lg, name, short, nplayers):
                row = ChallengeTeam(league_id=lg.id, name=name, short_name=short)
                s.add(row)
                s.flush()
                cls.NEW_IDS[(lg.short_code, name)] = row.id
                for i in range(nplayers):
                    s.add(ChallengePlayer(team_id=row.id,
                                          name=f"{lg.short_code} {name} P{i}",
                                          sort_order=i))
                return row

            la = league("Reg Alpha", "REGA")
            lb = league("Reg Beta", "REGB")
            # Same FULL name AND same SHORT name across two leagues, different rosters.
            team(la, "Titans", "TT", 11)
            team(lb, "Titans", "TT", 13)
            # An empty-roster team sharing a name with a populated one elsewhere.
            team(la, "Empties", "EMP", 0)
            team(lb, "Empties", "EMP", 12)
            # Two ACTIVE leagues sharing a short_code — the ambiguous-key case.
            ld1 = league("Dup One", "DUP")
            ld2 = league("Dup Two", "DUP")
            team(ld1, "Clash", "CL", 11)
            team(ld2, "Clash", "CL", 12)
            cls.NEW_IDS["REGA"], cls.NEW_IDS["REGB"] = la.id, lb.id
            cls.NEW_IDS["DUP1"], cls.NEW_IDS["DUP2"] = ld1.id, ld2.id
            s.commit()
        finally:
            s.close()

    @classmethod
    def tearDownClass(cls):
        from database import get_session
        from models import ChallengeLeague
        s = get_session()
        try:
            for code in ("REGA", "REGB", "DUP1", "DUP2"):
                lg = s.get(ChallengeLeague, cls.NEW_IDS.get(code))
                if lg is not None:
                    s.delete(lg)          # cascades to teams + players
            s.commit()
        finally:
            s.close()

    def setUp(self):
        from database import get_session
        from services import challenge_identity
        import handlers.challenge as challenge
        self.ci = challenge_identity
        self.challenge = challenge
        self.s = get_session()

    def tearDown(self):
        self.s.close()

    # ── same full name / short name in different leagues ────────────────────
    def test_same_full_name_resolves_to_distinct_ids(self):
        a = self.ci.resolve_team(self.s, team_name="Titans", league_id=self.NEW_IDS["REGA"])
        b = self.ci.resolve_team(self.s, team_name="Titans", league_id=self.NEW_IDS["REGB"])
        self.assertEqual(a.id, self.NEW_IDS[("REGA", "Titans")])
        self.assertEqual(b.id, self.NEW_IDS[("REGB", "Titans")])
        self.assertNotEqual(a.id, b.id)

    def test_same_short_name_does_not_cross_leagues(self):
        # Short name is never an identifier; only the league-scoped id is used.
        a = self.ci.resolve_team(self.s, team_name="Titans", league_id=self.NEW_IDS["REGA"])
        self.assertEqual(a.short_name, "TT")
        # Branding (short code) resolved by the authoritative id.
        self.assertEqual(self.challenge._team_short_code(
            "Titans", None, self.s, team_id=self.NEW_IDS[("REGA", "Titans")]), "TT")
        # ...and via the (normalized) league key, scoped to that league.
        key = self.challenge.normalize_challenge_league("REGA")
        self.assertEqual(self.challenge._team_short_code("Titans", key, self.s), "TT")
        # Both "Titans" share short "TT" yet keep separate rosters.
        self.assertEqual(len(a.players), 11)

    def test_same_full_and_short_name_isolated_rosters(self):
        a = self.ci.resolve_team(self.s, team_id=self.NEW_IDS[("REGA", "Titans")])
        b = self.ci.resolve_team(self.s, team_id=self.NEW_IDS[("REGB", "Titans")])
        self.assertEqual(sorted(p.name for p in a.players)[0], "REGA Titans P0")
        self.assertEqual(sorted(p.name for p in b.players)[0], "REGB Titans P0")
        self.assertEqual(len(a.players), 11)
        self.assertEqual(len(b.players), 13)

    # ── empty squad must not inherit another league's squad ─────────────────
    def test_empty_squad_does_not_inherit(self):
        empty = self.ci.resolve_team(self.s, team_name="Empties",
                                     league_id=self.NEW_IDS["REGA"])
        self.assertEqual(empty.id, self.NEW_IDS[("REGA", "Empties")])
        self.assertEqual(len(empty.players), 0)
        # The populated same-named team in the other league is untouched.
        full = self.ci.resolve_team(self.s, team_name="Empties",
                                    league_id=self.NEW_IDS["REGB"])
        self.assertEqual(len(full.players), 12)

    # ── invalid / mismatched league never triggers a global lookup ──────────
    def test_invalid_league_id_no_global_lookup(self):
        # A league id that does not exist → no team, NOT a global name match.
        self.assertIsNone(self.ci.resolve_team(
            self.s, team_name="Titans", league_id=999999))
        # No league context at all → a name is not a global identity.
        self.assertIsNone(self.ci.resolve_team(self.s, team_name="Titans"))

    def test_team_id_rejected_against_wrong_league(self):
        # A valid team id from league A must not resolve under league B.
        self.assertIsNone(self.ci.resolve_team(
            self.s, team_id=self.NEW_IDS[("REGA", "Titans")],
            league_id=self.NEW_IDS["REGB"]))
        self.assertFalse(self.ci.team_in_league(
            self.s, self.NEW_IDS[("REGA", "Titans")], self.NEW_IDS["REGB"]))
        self.assertTrue(self.ci.team_in_league(
            self.s, self.NEW_IDS[("REGA", "Titans")], self.NEW_IDS["REGA"]))

    # ── duplicate league codes do not override a pinned league id ───────────
    def test_duplicate_codes_do_not_override_pinned_ids(self):
        # Two active leagues share short_code "DUP". A pinned league id selects
        # exactly one; the ambiguous key never overrides it.
        one = self.ci.resolve_team(self.s, team_name="Clash", league_id=self.NEW_IDS["DUP1"])
        two = self.ci.resolve_team(self.s, team_name="Clash", league_id=self.NEW_IDS["DUP2"])
        self.assertEqual(one.league_id, self.NEW_IDS["DUP1"])
        self.assertEqual(two.league_id, self.NEW_IDS["DUP2"])
        self.assertNotEqual(one.id, two.id)
        self.assertEqual(len(one.players), 11)
        self.assertEqual(len(two.players), 12)
        # _resolve_draft_league honours the pinned side id over the shared key.
        draft = {"host_league_id": self.NEW_IDS["DUP2"], "host_league_key": "DUP"}
        resolved = self.challenge._resolve_draft_league(self.s, draft, "host")
        self.assertEqual(resolved.id, self.NEW_IDS["DUP2"])

    # ── renaming a team preserves its squad (id is stable) ──────────────────
    def test_rename_preserves_squad(self):
        from models import ChallengeTeam
        tid = self.NEW_IDS[("REGA", "Titans")]
        team = self.s.get(ChallengeTeam, tid)
        original = team.name
        try:
            team.name = "Renamed Titans"
            self.s.commit()
            got = self.ci.resolve_team(self.s, team_id=tid, league_id=self.NEW_IDS["REGA"])
            self.assertEqual(got.id, tid)
            self.assertEqual(len(got.players), 11)
        finally:
            self.s.get(ChallengeTeam, tid).name = original
            self.s.commit()

    # ── draft-level: pinned id drives query, name fallback stays scoped ─────
    def test_query_team_players_prefers_pinned_id(self):
        draft = {"host_team": "Titans", "host_team_id": self.NEW_IDS[("REGB", "Titans")],
                 "host_league_id": self.NEW_IDS["REGB"], "host_league_key": "REGB",
                 "multi": True}
        players = self.challenge._query_team_players(self.s, draft, "host")
        self.assertEqual(len(players), 13)
        self.assertEqual(self.challenge._resolve_team_id(self.s, draft, "host"),
                         self.NEW_IDS[("REGB", "Titans")])

    def test_query_team_players_no_league_returns_empty_not_global(self):
        # A legacy draft whose league cannot be resolved must NOT borrow a
        # same-named team from another league — it loads an empty roster.
        draft = {"host_team": "Titans"}
        self.assertEqual(self.challenge._query_team_players(self.s, draft, "host"), [])
        self.assertIsNone(self.challenge._resolve_team_id(self.s, draft, "host"))

    # ── canonical reference (id is the truth, name is a label) ──────────────
    def test_parse_ref_reads_only_ids(self):
        p = self.ci.parse_ref
        self.assertEqual(p("IPL#7/SRH#42"), {"league_id": 7, "team_id": 42})
        self.assertEqual(p("SRH#42"), {"league_id": None, "team_id": 42})
        self.assertEqual(p("#42"), {"league_id": None, "team_id": 42})
        self.assertEqual(p("7/42"), {"league_id": 7, "team_id": 42})
        self.assertEqual(p("42"), {"league_id": None, "team_id": 42})
        self.assertIsNone(p("Strikers"))   # a bare name is not an id
        self.assertIsNone(p(""))

    def test_canonical_ref_roundtrips_and_is_rename_proof(self):
        from models import ChallengeTeam
        tid = self.NEW_IDS[("REGB", "Titans")]
        team = self.s.get(ChallengeTeam, tid)
        ref = self.ci.canonical_ref(team, team.league)
        # Human-readable, with the two real ids embedded.
        self.assertEqual(ref, f"REGB#{self.NEW_IDS['REGB']}/TT#{tid}")
        got = self.ci.resolve_ref(self.s, ref)
        self.assertEqual(got.id, tid)
        # Rename the team: the reference still resolves to the same squad,
        # because only the #id is used.
        original = team.name
        try:
            team.name = "Totally Different Name"
            self.s.commit()
            self.assertEqual(self.ci.resolve_ref(self.s, ref).id, tid)
        finally:
            self.s.get(ChallengeTeam, tid).name = original
            self.s.commit()

    def test_resolve_ref_validates_expected_league(self):
        ref = f"REGA#{self.NEW_IDS['REGA']}/TT#{self.NEW_IDS[('REGA', 'Titans')]}"
        # Correct league → resolves.
        self.assertEqual(self.ci.resolve_ref(
            self.s, ref, expected_league_id=self.NEW_IDS["REGA"]).id,
            self.NEW_IDS[("REGA", "Titans")])
        # A different expected league → rejected, never a cross-league match.
        self.assertIsNone(self.ci.resolve_ref(
            self.s, ref, expected_league_id=self.NEW_IDS["REGB"]))

    def test_matches_accepts_canonical_ref(self):
        from services import challenge_squad
        rows = challenge_squad.team_rows(self.s)
        tid = self.NEW_IDS[("REGA", "Titans")]
        found = challenge_squad.matches(
            rows, f"REGA#{self.NEW_IDS['REGA']}/TT#{tid}", ("name", "short_name"))
        self.assertEqual([r.id for r in found], [tid])
        # A bare "#id" works too.
        self.assertEqual(
            [r.id for r in challenge_squad.matches(rows, f"#{tid}", ("name",))], [tid])

    def test_audit_reports_shared_names_and_duplicate_keys(self):
        from tools.audit_challenge_identity import run_audit
        report = run_audit(self.s)
        self.assertIn("dup", report["duplicate_league_keys"])
        self.assertIn("titans", report["shared_team_names_across_leagues"])
        self.assertIn("tt", report["shared_short_names_across_leagues"])
        # The FK keeps every player attached to a real team.
        self.assertEqual(report["dangling_player_rows"], [])


if __name__ == "__main__":
    unittest.main()
