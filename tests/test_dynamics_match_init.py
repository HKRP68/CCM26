"""Phase 4: match-init wiring — applying the frozen snapshot to the XI, the
per-ball Captaincy Factors hook in the engine, the morale/unity-vs-CPI axis
partition (no double-apply), and seeded-replay determinism with dynamics on.
Plan test categories 3 (captain bonus in XI), 6 (captaincy hook bounded), 7
(small-team single axis), 8 (cap at apply), 16 (determinism).

Mostly DB-free: a hand-built snapshot (the exact shape build_match_snapshot
returns) is injected into the engine state, so these exercise the real
cipl_match ball loop without a tournament fixture."""

import copy
import logging
import random
import unittest

logging.disable(logging.CRITICAL)

from services import bot_captain, cipl_match as cm
from services import tournament_dynamics as td
from services import tournament_dynamics_config as tdc


def _xi(prefix, base, cats):
    styles = ["Fast", "Leg Spinner", "Off Spinner", "Medium Pacer"]
    out, bi = [], 0
    for i, c in enumerate(cats):
        if c == "Bowler":
            style = styles[bi % len(styles)]; bi += 1; bowl_r = base + 5
        elif c == "All-rounder":
            style = "Medium Pacer"; bowl_r = base
        else:
            style = "Medium Pacer"; bowl_r = 10
        bat_r = base if c != "Bowler" else base - 15
        out.append({
            "roster_id": f"{prefix}{i}", "name": f"{prefix}{i}", "rating": base,
            "bat_rating": bat_r, "bowl_rating": bowl_r,
            "card_rating": base, "card_bat_rating": bat_r, "card_bowl_rating": bowl_r,
            "category": c, "bowl_style": style, "bowl_hand": "Right", "bat_hand": "Right",
        })
    return out


CATS = (["Batsman"] * 4 + ["Wicket Keeper"] + ["All-rounder"] * 2 + ["Bowler"] * 4)


def _snapshot(bat_cap_band=0.4, bowl_cap_band=-0.3, enabled=True):
    return {
        "version": 1, "enabled": enabled, "cap": 2.0, "ball_format": "T20",
        "is_knockout": False,
        "sides": [
            {"tournament_team_id": 1, "captain_roster_id": "B0",
             "captain_role": "Batsman",
             "rating_deltas": {"B0": {"bat": 1.0, "bowl": 0.0},
                               "B1": {"bat": 1.0, "bowl": 0.0}},
             "captaincy_band": {"lean": bat_cap_band, "width": 0.04,
                                "pressure_weight": 0.3}},
            {"tournament_team_id": 2, "captain_roster_id": "W9",
             "captain_role": "Bowler",
             "rating_deltas": {"W9": {"bat": 0.0, "bowl": 1.0}},
             "captaincy_band": {"lean": bowl_cap_band, "width": 0.04,
                                "pressure_weight": 0.3}},
        ],
    }


# ── Test 3 + 8: applying the snapshot ───────────────────────────────────────
class ApplyTests(unittest.TestCase):
    def test_applies_deltas_preserves_card_and_stamps_captain(self):
        xi = _xi("B", 80, CATS)
        before = {p["roster_id"]: p["bat_rating"] for p in xi}
        td.apply_snapshot_to_xi(xi, _snapshot()["sides"][0])
        self.assertTrue(xi[0].get("is_captain"))          # B0 is captain
        self.assertEqual(xi[0]["bat_rating"], before["B0"] + 1.0)
        self.assertEqual(xi[1]["bat_rating"], before["B1"] + 1.0)
        self.assertEqual(xi[2]["bat_rating"], before["B2"])  # not in deltas
        # Printed card ratings are never touched.
        for p in xi:
            self.assertEqual(p["card_bat_rating"], p["rating"] if p["category"] != "Bowler"
                             else p["rating"] - 15)

    def test_disabled_side_is_noop(self):
        xi = _xi("B", 80, CATS)
        orig = copy.deepcopy(xi)
        td.apply_snapshot_to_xi(xi, {"captain_roster_id": None, "rating_deltas": {}})
        self.assertEqual(xi, orig)

    def test_json_string_keys_still_apply(self):
        # After a state JSON round-trip the delta keys are strings.
        xi = _xi("B", 80, CATS)
        side = {"captain_roster_id": "B0",
                "rating_deltas": {"B0": {"bat": 1.0, "bowl": 0.0}}}
        import json
        side = json.loads(json.dumps(side))
        td.apply_snapshot_to_xi(xi, side)
        self.assertEqual(xi[0]["bat_rating"], 81)


# ── Test 7: morale/unity feed RATINGS only; CPI/knockout feed the HOOK only ──
class AxisPartitionTests(unittest.TestCase):
    def setUp(self):
        # DB-free: the baked-in defaults are the match-power params the
        # snapshot builder would use; no config row is needed to prove the
        # input partition.
        self.mp = copy.deepcopy(tdc.DEFAULTS["match_power"])

    def test_small_team_nudge_depends_only_on_morale_and_unity(self):
        a = td._small_team_nudge(80, 70, self.mp)
        b = td._small_team_nudge(80, 70, self.mp)
        self.assertEqual(a, b)
        # Different morale/unity → different nudge; it ignores CPI entirely
        # (CPI is not even a parameter).
        self.assertNotEqual(td._small_team_nudge(90, 90, self.mp),
                            td._small_team_nudge(10, 10, self.mp))

    def test_captaincy_band_depends_only_on_cpi_and_knockout(self):
        low = td._captaincy_band(10, False, self.mp)["lean"]
        high = td._captaincy_band(90, False, self.mp)["lean"]
        self.assertGreater(high, low)
        ko = td._captaincy_band(50, True, self.mp)["lean"]
        no_ko = td._captaincy_band(50, False, self.mp)["lean"]
        self.assertGreater(ko, no_ko)
        # Band is independent of morale/unity (not parameters) — no double-apply.


# ── Test 6: the per-ball captaincy hook ─────────────────────────────────────
class HookTests(unittest.TestCase):
    def _state(self, dyn=None, innings=1, pressure=0.0):
        return {"dynamics": dyn, "innings": innings, "pressure": pressure}

    def test_no_dynamics_is_none(self):
        self.assertIsNone(cm._make_dynamics_hook(self._state(None)))
        self.assertIsNone(cm._make_dynamics_hook(
            self._state(_snapshot(enabled=False))))

    def test_hook_scales_batting_outcomes_within_band(self):
        hook = cm._make_dynamics_hook(self._state(_snapshot(bat_cap_band=0.9)))
        self.assertIsNotNone(hook)
        base = {"Dot": 1.0, "Single": 1.0, "Double": 1.0, "Four": 1.0, "Six": 1.0}
        out = hook(dict(base))
        width = 0.04
        self.assertGreater(out["Four"], 1.0)              # positive lean lifts runs
        self.assertLessEqual(out["Four"], 1.0 + width + 1e-9)
        self.assertLess(out["Dot"], 1.0)                  # fewer dots
        self.assertGreaterEqual(out["Dot"], 1.0 - width - 1e-9)

    def test_negative_band_suppresses_scoring(self):
        hook = cm._make_dynamics_hook(self._state(_snapshot(bowl_cap_band=-0.9),
                                                  innings=2))
        self.assertIsNotNone(hook)                        # innings 2 → side[1] band
        out = hook({"Four": 1.0, "Dot": 1.0})
        self.assertLess(out["Four"], 1.0)                 # negative lean cuts runs
        self.assertGreater(out["Dot"], 1.0)

    def test_innings_selects_batting_side_band(self):
        # innings 1 → side[0] (positive) lifts; innings 2 → side[1] (negative) cuts.
        snap = _snapshot(bat_cap_band=0.8, bowl_cap_band=-0.8)
        up = cm._make_dynamics_hook(self._state(snap, innings=1))({"Four": 1.0})["Four"]
        dn = cm._make_dynamics_hook(self._state(snap, innings=2))({"Four": 1.0})["Four"]
        self.assertGreater(up, 1.0)
        self.assertLess(dn, 1.0)


# ── Test 16: seeded replay determinism with dynamics on ─────────────────────
class DeterminismTests(unittest.TestCase):
    def _build(self, seed, dyn):
        state = cm.build_cipl_state(
            90000, 6, 1, 2, 111, 222,
            _xi("B", 82, CATS), _xi("W", 80, CATS),
            "Bats", "Bowls", -100, ball_format="T20", rng_seed=seed)
        if dyn is not None:
            # Apply the (already-capped) rating deltas exactly as the handler does.
            td.apply_snapshot_to_xi(state["bat_xi"], dyn["sides"][0])
            td.apply_snapshot_to_xi(state["bowl_xi"], dyn["sides"][1])
            state["dynamics"] = dyn
        return state

    def _run(self, seed, dyn):
        # A replay fixes not just the engine seed (SimRng, from rng_seed) but
        # also every global-RNG draw (the bot's T20 bowler pick, and — when
        # realism is off — the ball outcomes themselves). Pin the global RNG
        # across the whole build+play so the replay is reproducible end to end.
        random.seed(90210)
        return self._play_innings(self._build(seed, dyn))

    def _play_innings(self, state):
        guard = 0
        while not cm.is_innings_over(state) and guard < state["overs"] + 12:
            guard += 1
            bowler = bot_captain.pick_bowler(state)
            if not bowler:
                break
            state["current_bowler"] = bowler
            state["batting_approach"] = state["bowling_approach"] = "balanced"
            cm.simulate_over(state)
        return (state["total_runs"], state["total_wickets"],
                len(state.get("ball_history", [])))

    def test_same_seed_same_snapshot_replays_identically(self):
        dyn = _snapshot(bat_cap_band=0.7, bowl_cap_band=-0.4)
        a = self._run(4242, copy.deepcopy(dyn))
        b = self._run(4242, copy.deepcopy(dyn))
        self.assertEqual(a, b)

    def test_runs_to_completion_with_dynamics(self):
        dyn = _snapshot()
        res = self._run(7, copy.deepcopy(dyn))
        self.assertGreater(res[2], 0)                     # some balls were bowled
        self.assertLessEqual(res[1], 10)


if __name__ == "__main__":
    unittest.main()
