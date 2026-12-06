"""Phase 2 unit tests for services.tournament_dynamics — the pure formulas and
ordered folds (no match engine, no post-match wiring). Covers the plan's test
categories 1 (captain bonus by role), 2 (morale + unity), 5 (CPI), 8 (combined
cap), 9 (campaign momentum), 10 (reputation), 11 (fans)."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _module_swap  # noqa: E402

MODULE_NAMES = ("database", "models", "config",
                "services.tournament_dynamics",
                "services.tournament_dynamics_config")
_STATE = {}


def setUpModule():
    _STATE["prev"] = os.environ.get("DATABASE_URL")
    _STATE["saved"] = _module_swap.save(MODULE_NAMES)
    _module_swap.unload(MODULE_NAMES)
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    _STATE["tmp"] = tmp.name
    os.environ["DATABASE_URL"] = f"sqlite:///{tmp.name}"
    from database import Base, engine
    import models  # noqa: F401
    _STATE["engine"] = engine
    Base.metadata.create_all(bind=engine)


def tearDownModule():
    try:
        _STATE["engine"].dispose()
    except Exception:
        pass
    if _STATE.get("prev") is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = _STATE["prev"]
    _module_swap.restore(_STATE["saved"])
    try:
        os.unlink(_STATE["tmp"])
    except OSError:
        pass


class _Base(unittest.TestCase):
    def setUp(self):
        from database import get_session
        from models import Tournament, TournamentTeam, TournamentDynamicsConfig
        from services import tournament_dynamics_config as tdc
        self.session = get_session()
        self.td = __import__("services.tournament_dynamics", fromlist=["x"])
        self.tdc = tdc
        # Enable the system globally for this DB.
        cfg_row = self.session.query(TournamentDynamicsConfig).first()
        if cfg_row is None:
            cfg_row = TournamentDynamicsConfig(enabled=True)
            self.session.add(cfg_row)
        else:
            cfg_row.enabled = True
        self.session.flush()
        tdc.invalidate_cache()
        self.tour = Tournament(name="Dyn Cup", kind="challenge", status="active",
                               overs=20, dynamics_enabled=True)
        self.session.add(self.tour)
        self.session.flush()
        self._ttid_seq = iter(range(1, 999))
        self.cfg = tdc.get_config(self.session)

    def tearDown(self):
        self.tdc.invalidate_cache()
        self.session.rollback()
        self.session.close()

    def _team(self, name="A", challenge_team_id=None, user_tg_id=None):
        from models import TournamentTeam
        tt = TournamentTeam(tournament_id=self.tour.id, name=name,
                            challenge_team_id=challenge_team_id, user_tg_id=user_tg_id)
        self.session.add(tt)
        self.session.flush()
        return tt

    def _event(self, tt, match_id, seq, result_type, *, margin="comfortable",
               knockout=False, opp=0.5, own=0.5, xi_overlap=None,
               voluntary_changes=0, captain_changed=False, captain_retained=False,
               sustained=False, poor_run=False, collapse=False, comeback=False,
               captain_contribution=None):
        from models import TournamentTeamDynamicsEvent
        facts = {"opp_strength": opp, "own_strength": own,
                 "collapse": collapse, "comeback": comeback}
        if captain_contribution is not None:
            facts["captain_contribution"] = captain_contribution
        ufacts = {"xi_overlap": xi_overlap, "voluntary_changes": voluntary_changes,
                  "captain_changed": captain_changed, "captain_retained": captain_retained,
                  "sustained": sustained, "poor_run": poor_run}
        row = TournamentTeamDynamicsEvent(
            tournament_id=self.tour.id, tournament_team_id=tt.id,
            source_match_id=match_id, seq=seq, result_type=result_type,
            is_knockout=knockout, margin_bucket=margin,
            morale_input_json=json.dumps(facts),
            unity_input_json=json.dumps(ufacts),
            momentum_input_json=json.dumps({"opp_strength": opp, "own_strength": own}))
        self.session.add(row)
        self.session.flush()
        return row

    def _perf(self, tt, match_id, seq, role, *, fmt="T20", runs=0, balls=0,
              wickets=0, rc=0, bb=0, knockout=False, evidence=True):
        from models import CaptainMatchPerformance
        norm = self.td.normalize_captain_contribution(
            role, fmt, runs=runs, balls=balls, wickets=wickets,
            runs_conceded=rc, balls_bowled=bb, is_knockout=knockout, cfg=self.cfg)
        row = CaptainMatchPerformance(
            tournament_id=self.tour.id, tournament_team_id=tt.id,
            source_match_id=match_id, seq=seq, role=role, ball_format=fmt,
            runs=runs, balls=balls, wickets=wickets, runs_conceded=rc,
            balls_bowled=bb, contribution_norm=norm, is_knockout=knockout,
            evidence_available=evidence)
        self.session.add(row)
        self.session.flush()
        return row

    def _xi(self, cats):
        return [{"roster_id": i, "category": c, "bat_rating": 70, "bowl_rating": 60,
                 "card_bat_rating": 70, "card_bowl_rating": 60}
                for i, c in enumerate(cats)]

    def _ledger(self, club_key, match_id, facts):
        from models import ClubLedger
        row = ClubLedger(club_key=club_key, source_match_id=match_id,
                         facts_json=json.dumps(facts))
        self.session.add(row)
        self.session.flush()
        return row

    def _club(self, key="challenge:1"):
        return self.td.get_or_create_club(self.session, key, kind="challenge",
                                          challenge_team_id=int(key.split(":")[1]))


# ── Test 1: captain role bonus values ──────────────────────────────────────
class CaptainRoleBonusTests(_Base):
    def _snap_deltas(self, cats, captain_idx, morale=50, unity=50):
        tt = self._team()
        sides = [{"tournament_team_id": tt.id, "captain_roster_id": captain_idx,
                  "xi": self._xi(cats), "morale": morale, "unity": unity, "cpi": 50}]
        snap = self.td.build_match_snapshot(self.session, tournament_id=self.tour.id,
                                            ball_format="T20", sides=sides)
        return snap["sides"][0]

    def test_batsman_captain_gives_plus_one_bat_to_batsmen_and_keepers(self):
        # morale/unity neutral → no small-team nudge, so deltas are the pure bonus.
        sd = self._snap_deltas(["Batsman", "Bowler", "All-rounder", "Wicket Keeper"], 0)
        self.assertEqual(sd["captain_role"], "Batsman")
        d = sd["rating_deltas"]
        self.assertAlmostEqual(d[0]["bat"], 1.0)      # batsman captain himself
        self.assertAlmostEqual(d[3]["bat"], 1.0)      # keeper gets it
        self.assertEqual(d.get(1, {}).get("bat", 0), 0)   # bowler: no bat bonus
        self.assertEqual(d.get(2, {}).get("bat", 0), 0)   # all-rounder: not a specialist bat
        for v in d.values():
            self.assertEqual(v["bowl"], 0.0)

    def test_bowler_captain_gives_plus_one_bowl_to_bowlers(self):
        sd = self._snap_deltas(["Batsman", "Bowler", "Bowler", "All-rounder"], 1)
        self.assertEqual(sd["captain_role"], "Bowler")
        d = sd["rating_deltas"]
        self.assertAlmostEqual(d[1]["bowl"], 1.0)
        self.assertAlmostEqual(d[2]["bowl"], 1.0)
        self.assertEqual(d.get(0, {}).get("bowl", 0), 0)
        self.assertEqual(d.get(3, {}).get("bowl", 0), 0)

    def test_allrounder_captain_gives_half_both_to_everyone(self):
        sd = self._snap_deltas(["All-rounder", "Batsman", "Bowler", "Wicket Keeper"], 0)
        self.assertEqual(sd["captain_role"], "All-rounder")
        for rid in range(4):
            self.assertAlmostEqual(sd["rating_deltas"][rid]["bat"], 0.5)
            self.assertAlmostEqual(sd["rating_deltas"][rid]["bowl"], 0.5)

    def test_no_captain_no_bonus(self):
        # Neutral morale/unity → no small-team nudge either, so every delta is 0.
        sd = self._snap_deltas(["Batsman", "Bowler"], None, morale=50, unity=50)
        self.assertIsNone(sd["captain_role"])
        for v in sd["rating_deltas"].values():
            self.assertEqual(v["bat"], 0.0)
            self.assertEqual(v["bowl"], 0.0)

    def test_disabled_config_yields_no_deltas(self):
        from models import TournamentDynamicsConfig
        self.session.query(TournamentDynamicsConfig).first().enabled = False
        self.session.flush()
        self.tdc.invalidate_cache()
        sd = self._snap_deltas(["Batsman", "Bowler"], 0)
        self.assertEqual(sd["rating_deltas"], {})
        self.tdc.invalidate_cache()


# ── Test 8: combined cap ≤ +2 ───────────────────────────────────────────────
class CombinedCapTests(_Base):
    def test_combined_delta_never_exceeds_cap(self):
        tt = self._team()
        cats = ["Batsman", "Wicket Keeper", "All-rounder", "Bowler", "Batsman"]
        # Max-out morale/unity and CPI so every modifier pushes positive.
        sides = [{"tournament_team_id": tt.id, "captain_roster_id": 0,
                  "xi": self._xi(cats), "morale": 100, "unity": 100, "cpi": 100}]
        snap = self.td.build_match_snapshot(self.session, tournament_id=self.tour.id,
                                            ball_format="T20", sides=sides,
                                            is_knockout=True)
        sd = snap["sides"][0]
        cap = snap["cap"]
        band = sd["captaincy_band"]
        mp = self.cfg["match_power"]
        band_equiv = mp["captaincy_band_rating_equiv"] if band else 0.0
        for rid, d in sd["rating_deltas"].items():
            # rating delta + the full captaincy-band rating-equivalent ≤ cap
            self.assertLessEqual(d["bat"] + band_equiv, cap + 1e-9,
                                 f"bat over cap for {rid}")
            self.assertLessEqual(d["bowl"] + band_equiv, cap + 1e-9,
                                 f"bowl over cap for {rid}")

    def test_cap_rating_deltas_clamps_symmetric_floor(self):
        out = self.td.cap_rating_deltas({1: {"bat": 9.0, "bowl": -9.0}}, 2.0, reserve=0.6)
        self.assertAlmostEqual(out[1]["bat"], 1.4)   # cap - reserve
        self.assertAlmostEqual(out[1]["bowl"], -2.0)  # floor at -cap


# ── Test 2a: morale ─────────────────────────────────────────────────────────
class MoraleTests(_Base):
    def _morale_after(self, specs):
        tt = self._team()
        for i, kw in enumerate(specs, start=1):
            self._event(tt, match_id=i, seq=i, **kw)
        self.td.recompute_team_dynamics(self.session, tt.id)
        self.session.flush()
        return tt.morale

    def test_win_raises_loss_lowers(self):
        base = self.cfg["morale"]["default"]
        self.assertGreater(self._morale_after([{"result_type": "win"}]), base)
        self.assertLess(self._morale_after([{"result_type": "loss"}]), base)

    def test_winning_streak_compounds(self):
        one = self._morale_after([{"result_type": "win"}])
        four = self._morale_after([{"result_type": "win"}] * 4)
        self.assertGreater(four, one)

    def test_never_pinned_at_extremes(self):
        hi = self._morale_after([{"result_type": "win", "margin": "heavy",
                                  "knockout": True}] * 20)
        lo = self._morale_after([{"result_type": "loss", "margin": "heavy",
                                  "knockout": True}] * 20)
        self.assertLess(hi, 100)
        self.assertGreater(lo, 0)
        self.assertLessEqual(hi, self.cfg["morale"]["max"])
        self.assertGreaterEqual(lo, self.cfg["morale"]["min"])

    def test_recovery_toward_neutral(self):
        # A big win then a long quiet run of no-results drifts back toward 50.
        tt = self._team()
        self._event(tt, 1, 1, "win", margin="heavy")
        self.td.recompute_team_dynamics(self.session, tt.id)
        self.session.flush()
        high = tt.morale
        for i in range(2, 12):
            self._event(tt, i, i, "no_result", margin="na")
        self.td.recompute_team_dynamics(self.session, tt.id)
        self.session.flush()
        self.assertLess(tt.morale, high)
        self.assertGreater(tt.morale, self.cfg["morale"]["default"] - 5)

    def test_upset_win_beats_a_normal_win(self):
        normal = self._morale_after([{"result_type": "win", "opp": 0.5, "own": 0.5}])
        upset = self._morale_after([{"result_type": "win", "opp": 0.9, "own": 0.3}])
        self.assertGreater(upset, normal)


# ── Test 2b: unity (and separation from Chemistry) ──────────────────────────
class UnityTests(_Base):
    def _unity_after(self, specs):
        tt = self._team()
        for i, kw in enumerate(specs, start=1):
            self._event(tt, match_id=i, seq=i, **kw)
        self.td.recompute_team_dynamics(self.session, tt.id)
        self.session.flush()
        return tt.unity

    def test_continuity_builds_unity(self):
        stable = self._unity_after([{"result_type": "win", "xi_overlap": 1.0,
                                     "captain_retained": True}] * 5)
        churned = self._unity_after([{"result_type": "win", "xi_overlap": 0.3,
                                      "voluntary_changes": 6, "captain_changed": True}] * 5)
        self.assertGreater(stable, churned)

    def test_captain_changes_hurt_unity(self):
        base = self.cfg["unity"]["default"]
        churn = self._unity_after([{"result_type": "tie", "xi_overlap": 1.0,
                                    "captain_changed": True}] * 4)
        self.assertLess(churn, base + 10)  # captain churn blunts the gains

    def test_forced_changes_not_penalized_beyond_free_allowance(self):
        # voluntary_changes stays within the free allowance → no change penalty.
        free = self.cfg["unity"]["free_changes"]
        kept = self._unity_after([{"result_type": "win", "xi_overlap": 0.9,
                                   "voluntary_changes": free, "captain_retained": True}] * 3)
        self.assertGreater(kept, self.cfg["unity"]["default"])

    def test_unity_is_not_chemistry(self):
        # Unity is persisted tournament state; Team Chemistry is a runtime XI
        # calculation that is never even applied to CIPL players. Assert they are
        # separate code paths (no shared column/function).
        import services.chemistry as chem
        self.assertFalse(hasattr(chem, "recompute_team_dynamics"))
        from models import TournamentTeam
        self.assertTrue(hasattr(TournamentTeam, "unity"))
        self.assertFalse(hasattr(TournamentTeam, "chemistry"))


# ── Test 9: campaign momentum ───────────────────────────────────────────────
class MomentumTests(_Base):
    def _mom_after(self, results, **kw):
        tt = self._team()
        for i, rt in enumerate(results, start=1):
            self._event(tt, match_id=i, seq=i, result_type=rt, **kw)
        self.td.recompute_team_dynamics(self.session, tt.id)
        self.session.flush()
        return tt.campaign_momentum

    def test_winning_run_positive_losing_run_negative(self):
        self.assertGreater(self._mom_after(["win"] * 4), 40)
        self.assertLess(self._mom_after(["loss"] * 4), -40)

    def test_recovery_from_defeats_regains_momentum(self):
        sunk = self._mom_after(["loss", "loss", "loss"])
        recovering = self._mom_after(["loss", "loss", "loss", "win", "win"])
        self.assertGreater(recovering, sunk)

    def test_only_last_window_counts(self):
        # Old results outside the window don't dominate: 5 losses then 5 wins is
        # strongly positive because the window is the last 5.
        val = self._mom_after(["loss"] * 5 + ["win"] * 5)
        self.assertGreater(val, 40)

    def test_bounded(self):
        val = self._mom_after(["win"] * 10, opp=0.95, own=0.2, knockout=True)
        self.assertLessEqual(val, self.cfg["momentum"]["cap"])


# ── Test 5: CPI ─────────────────────────────────────────────────────────────
class CPITests(_Base):
    def _cpi(self, perf_specs, event_specs=None):
        tt = self._team()
        event_specs = event_specs or [{"result_type": "win"}] * len(perf_specs)
        for i, (p, e) in enumerate(zip(perf_specs, event_specs), start=1):
            self._event(tt, match_id=i, seq=i, **e)
            self._perf(tt, match_id=i, seq=i, **p)
        self.td.recompute_team_dynamics(self.session, tt.id)
        self.session.flush()
        return tt.cpi

    def test_neutral_start_without_evidence(self):
        tt = self._team()
        self.td.recompute_team_dynamics(self.session, tt.id)
        self.session.flush()
        self.assertEqual(tt.cpi, self.cfg["cpi"]["default"])

    def test_bowler_not_penalized_for_no_runs(self):
        # A captain who takes wickets but scores nothing should rate highly.
        cpi = self._cpi([{"role": "Bowler", "wickets": 3, "rc": 18, "bb": 24,
                          "runs": 1, "balls": 2}] * 4)
        self.assertGreater(cpi, 55)

    def test_batsman_not_penalized_for_no_wickets(self):
        cpi = self._cpi([{"role": "Batsman", "runs": 70, "balls": 45}] * 4)
        self.assertGreater(cpi, 55)

    def test_recent_form_weighted_over_old(self):
        # Same two innings in opposite order: the one that ENDS well rates higher,
        # because recent form is weighted more than old form.
        poor_then_great = self._cpi(
            [{"role": "Batsman", "runs": 5, "balls": 10},
             {"role": "Batsman", "runs": 90, "balls": 45}])
        great_then_poor = self._cpi(
            [{"role": "Batsman", "runs": 90, "balls": 45},
             {"role": "Batsman", "runs": 5, "balls": 10}])
        self.assertGreater(poor_then_great, great_then_poor)

    def test_one_great_game_does_not_dominate_season(self):
        spike = self._cpi(
            [{"role": "Batsman", "runs": 120, "balls": 50}]
            + [{"role": "Batsman", "runs": 10, "balls": 15}] * 5)
        # After five ordinary games the single spike is heavily discounted.
        self.assertLess(spike, 70)


# ── Test 10: reputation ─────────────────────────────────────────────────────
class ReputationTests(_Base):
    def test_starts_neutral_with_tier(self):
        cp = self._club()
        self.assertEqual(cp.reputation, self.cfg["reputation"]["default"])
        self.assertEqual(cp.reputation_tier, "Established")

    def test_reputation_moves_slowly_and_wins_raise_it(self):
        cp = self._club()
        for i in range(1, 6):
            self._ledger(cp.club_key, i, {"result_type": "win"})
        self.td.recompute_club(self.session, cp.club_key)
        self.session.flush()
        self.assertGreater(cp.reputation, self.cfg["reputation"]["default"])
        # 5 wins move it only a few points (slow-moving).
        self.assertLess(cp.reputation - self.cfg["reputation"]["default"], 6)

    def test_title_and_tiers(self):
        cp = self._club()
        for i in range(1, 30):
            self._ledger(cp.club_key, i, {"result_type": "win", "opp": 0.8, "own": 0.4})
        self._ledger(cp.club_key, 100, {"result_type": "win", "stage": "final", "title": True})
        self.td.recompute_club(self.session, cp.club_key)
        self.session.flush()
        self.assertGreater(cp.reputation, 60)
        self.assertIn(cp.reputation_tier, ("Respected", "Elite", "Legendary"))

    def test_persists_across_tournaments(self):
        # The ClubProfile is keyed by club_key, independent of any one
        # tournament — a second lookup (as a later tournament would do) finds the
        # same, carried-forward prestige.
        cp = self._club("challenge:7")
        for i in range(1, 6):
            self._ledger(cp.club_key, i, {"result_type": "win"})
        self.td.recompute_club(self.session, cp.club_key)
        self.session.flush()
        again = self.td.get_or_create_club(self.session, "challenge:7", kind="challenge",
                                           challenge_team_id=7)
        self.assertEqual(again.id, cp.id)
        self.assertGreater(again.reputation, self.cfg["reputation"]["default"])

    def test_simulated_results_are_muted(self):
        real = self._club("challenge:11")
        sim = self._club("challenge:12")
        for i in range(1, 6):
            self._ledger(real.club_key, i, {"result_type": "win"})
            self._ledger(sim.club_key, 100 + i, {"result_type": "win", "simulated": True})
        self.td.recompute_club(self.session, real.club_key)
        self.td.recompute_club(self.session, sim.club_key)
        self.session.flush()
        gain_real = real.reputation - self.cfg["reputation"]["default"]
        gain_sim = sim.reputation - self.cfg["reputation"]["default"]
        self.assertGreater(gain_real, gain_sim)


# ── Test 11: fans ───────────────────────────────────────────────────────────
class FansTests(_Base):
    def test_wins_grow_fans_with_diminishing_returns(self):
        cp = self._club("challenge:21")
        for i in range(1, 6):
            self._ledger(cp.club_key, i, {"result_type": "win", "win_streak": i})
        self.td.recompute_club(self.session, cp.club_key)
        self.session.flush()
        after5 = cp.fans
        self.assertGreater(after5, self.cfg["fans"]["base"])
        # Marginal gain shrinks: gain from match 20→21 < gain from match 1→2.
        cp2 = self._club("challenge:22")
        self._ledger(cp2.club_key, 1, {"result_type": "win"})
        self.td.recompute_club(self.session, cp2.club_key)
        self.session.flush()
        first_gain = cp2.fans - self.cfg["fans"]["base"]
        for i in range(2, 40):
            self._ledger(cp2.club_key, i, {"result_type": "win"})
        self.td.recompute_club(self.session, cp2.club_key)
        self.session.flush()
        fans_before_last = json.loads(cp2.history_json)[-2]["fans"]
        last_gain = cp2.fans - fans_before_last
        self.assertLess(last_gain, first_gain)

    def test_poor_run_declines_fans(self):
        cp = self._club("challenge:23")
        for i in range(1, 11):
            self._ledger(cp.club_key, i, {"result_type": "win"})
        self.td.recompute_club(self.session, cp.club_key)
        self.session.flush()
        peak = cp.fans
        for i in range(11, 21):
            self._ledger(cp.club_key, i, {"result_type": "loss"})
        self.td.recompute_club(self.session, cp.club_key)
        self.session.flush()
        self.assertLess(cp.fans, peak)
        self.assertGreaterEqual(cp.fans, self.cfg["fans"]["min"])
        self.assertEqual(cp.fans_peak, peak)

    def test_simulated_and_ineligible_never_farm_fans(self):
        cp = self._club("challenge:24")
        for i in range(1, 11):
            self._ledger(cp.club_key, i, {"result_type": "win", "simulated": True})
            self._ledger(cp.club_key, 100 + i, {"result_type": "win", "fan_eligible": False})
        self.td.recompute_club(self.session, cp.club_key)
        self.session.flush()
        self.assertEqual(cp.fans, self.cfg["fans"]["base"])


class SettingsJsonValidationTests(_Base):
    """get_config must survive a malformed settings_json: a non-object root and
    a null/scalar section override both fall back to defaults instead of raising
    (which would break even a disabled tournament's load)."""

    def _set_settings(self, raw):
        from models import TournamentDynamicsConfig
        self.session.query(TournamentDynamicsConfig).first().settings_json = raw
        self.session.flush()
        self.tdc.invalidate_cache()

    def test_non_object_root_falls_back_to_defaults(self):
        self._set_settings("[1]")
        cfg = self.tdc.get_config(self.session)       # must not raise
        self.assertIsInstance(cfg, dict)
        self.assertIn("fans", cfg)
        self.assertEqual(cfg["fans"]["base"], self.tdc.DEFAULTS["fans"]["base"])

    def test_null_section_does_not_wipe_required_defaults(self):
        self._set_settings(json.dumps({"fans": None}))
        cfg = self.tdc.get_config(self.session)       # must not raise
        self.assertIsInstance(cfg["fans"], dict)       # section retained
        self.assertEqual(cfg["fans"]["base"], self.tdc.DEFAULTS["fans"]["base"])

    def test_valid_partial_override_still_applies(self):
        self._set_settings(json.dumps({"fans": {"base": 1234}}))
        cfg = self.tdc.get_config(self.session)
        self.assertEqual(cfg["fans"]["base"], 1234)
        # Untouched keys in the same section keep their defaults.
        self.assertEqual(cfg["fans"]["min"], self.tdc.DEFAULTS["fans"]["min"])

    def test_non_numeric_leaf_override_is_ignored(self):
        # A numeric default must not be replaced by a non-numeric value, which
        # would raise downstream in the arithmetic folds.
        self._set_settings(json.dumps({"fans": {"base": "abc"}}))
        cfg = self.tdc.get_config(self.session)
        self.assertEqual(cfg["fans"]["base"], self.tdc.DEFAULTS["fans"]["base"])
        # A bool is not accepted as a numeric leaf either.
        self._set_settings(json.dumps({"fans": {"base": True}}))
        cfg = self.tdc.get_config(self.session)
        self.assertEqual(cfg["fans"]["base"], self.tdc.DEFAULTS["fans"]["base"])


class FanCurveRobustnessTests(_Base):
    """_fans_from_points must never crash: an extreme negative points total
    would overflow math.exp, and a non-positive points_scale (bad config) would
    divide by zero. Both must resolve to the configured floor / a safe scale."""

    def test_extreme_negative_points_returns_floor_without_overflow(self):
        fc = self.cfg["fans"]
        # ~1e9 net-negative points would overflow math.exp(-points/scale).
        val = self.td._fans_from_points(-1_000_000_000.0, fc)
        self.assertEqual(val, fc["min"])

    def test_non_positive_points_scale_falls_back_to_default_scale(self):
        # A non-positive points_scale must not divide by zero, AND must fall back
        # to the DEFAULT scale (not an arbitrary 1.0 that would inflate fans).
        from services.tournament_dynamics_config import DEFAULTS
        ref = dict(self.cfg["fans"], points_scale=DEFAULTS["fans"]["points_scale"])
        for bad_scale in (0, -5):
            bad = dict(self.cfg["fans"], points_scale=bad_scale)
            self.assertEqual(self.td._fans_from_points(1000.0, bad),       # no raise
                             self.td._fans_from_points(1000.0, ref))

    def test_normal_points_still_grow_fans(self):
        fc = self.cfg["fans"]
        self.assertGreater(self.td._fans_from_points(1000.0, fc), fc["base"])

    def test_zero_taper_ref_is_constant_base_even_when_exp_would_overflow(self):
        # With no taper the curve is constant at base, independent of points —
        # the overflow short-circuit must not wrongly collapse it to the floor.
        fc = dict(self.cfg["fans"], taper_ref=0)
        base = max(fc["min"], fc["base"])
        # A huge net-negative total (exp would overflow) still yields the base.
        self.assertEqual(self.td._fans_from_points(-1_000_000_000.0, fc), base)
        # And a normal total yields the same constant base.
        self.assertEqual(self.td._fans_from_points(500.0, fc), base)


class ReferenceDivisorRobustnessTests(_Base):
    """normalize_captain_contribution divides by the captain_perf reference
    points. A settings_json override of 0 passes _deep_merge's (numeric) check
    but would raise ZeroDivisionError — a non-positive reference must fall back
    to the format default instead."""

    def test_zero_reference_divisor_falls_back_to_default(self):
        import copy
        bad = copy.deepcopy(self.cfg)
        for k in ("bat_runs_ref", "bat_sr_ref", "bowl_wkt_ref", "bowl_econ_ref"):
            bad["captain_perf"]["T20"][k] = 0
        kw = dict(runs=40, balls=25, wickets=2, runs_conceded=30, balls_bowled=24)
        # Must not raise, and must match the default-config score (defaults kept).
        score = self.td.normalize_captain_contribution("All-rounder", "T20",
                                                       cfg=bad, **kw)
        ref_score = self.td.normalize_captain_contribution("All-rounder", "T20",
                                                           cfg=self.cfg, **kw)
        self.assertTrue(0.0 <= score <= 100.0)
        self.assertAlmostEqual(score, ref_score)

    def test_negative_reference_divisor_also_falls_back(self):
        import copy
        bad = copy.deepcopy(self.cfg)
        bad["captain_perf"]["T20"]["bat_runs_ref"] = -5
        score = self.td.normalize_captain_contribution(
            "Batsman", "T20", runs=50, balls=30, cfg=bad)   # must not misbehave
        ref_score = self.td.normalize_captain_contribution(
            "Batsman", "T20", runs=50, balls=30, cfg=self.cfg)
        self.assertAlmostEqual(score, ref_score)


if __name__ == "__main__":
    unittest.main()
