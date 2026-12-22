"""Unit tests for services.ispl_rules — the ISPL special-rules arithmetic.

The 50-50 cases mirror the worked examples in the ISPL T10 Rulebook 2024 §59b.
"""

import pytest

from services import ispl_rules as R


# ── 50-50 adjustment (rulebook §59b worked examples) ──────────────────────

@pytest.mark.parametrize("over_runs,target,expected", [
    # Hit examples from the rulebook (target 16):
    (20, 16, +10),   # 50% of 20 = 10 → 30
    (21, 16, +10),   # 50% of 21 = 10.5 → floor 10 → 31
    (16, 16, +8),    # exactly on target
    # Miss examples from the rulebook (target 16):
    (12, 16, -6),    # 50% of 12 = 6 → deduct 6
    (13, 16, -6),    # 50% of 13 = 6.5 → floor 6 → deduct 6
    (14, 16, -7),
    # One-run over and maiden count as zero runs → no swing either way:
    (1, 16, 0),
    (0, 16, 0),
    # A custom higher target the batting captain set:
    (20, 24, -10),   # 20 < 24 → miss → -floor(20*0.5)
    (24, 24, +12),   # meets the custom target
])
def test_fifty50_adjustment(over_runs, target, expected):
    assert R.fifty50_adjustment(over_runs, target) == expected


def test_fifty50_credit_runs_floor_cases():
    assert R.fifty50_credit_runs(1) == 0
    assert R.fifty50_credit_runs(0) == 0
    assert R.fifty50_credit_runs(2) == 2


def test_fifty50_target_floor():
    assert R.normalize_fifty50_target(10) == 16
    assert R.normalize_fifty50_target(18) == 18
    assert R.normalize_fifty50_target("bad") == 16


# ── bowler eligibility ────────────────────────────────────────────────────

def test_bowler_eligible_by_overs():
    b = {"name": "Pacer"}
    assert R.fifty50_bowler_eligible(b, 0) is True
    assert R.fifty50_bowler_eligible(b, 1) is True
    assert R.fifty50_bowler_eligible(b, 2) is False


def test_bowler_u19_excluded():
    assert R.fifty50_bowler_eligible({"name": "Kid", "is_u19": True}, 0) is False
    assert R.fifty50_bowler_eligible({"name": "Kid", "age": 17}, 0) is False


# ── nine-run probability ──────────────────────────────────────────────────

def test_nine_run_probability_bounds_and_monotonic():
    low = R.nine_run_probability(40, None)
    high = R.nine_run_probability(95, "Aggressive")
    assert 0.0 <= low <= R.NINE_P_CAP
    assert low < high <= R.NINE_P_CAP


# ── six -> nine upgrade ───────────────────────────────────────────────────

class _FixedRng:
    def __init__(self, value):
        self._value = value

    def random(self):
        return self._value


def test_upgrade_six_to_nine_fires_and_skips():
    six = {"type": "run", "runs": 6, "is_extra": False}
    # rng draw below the probability -> upgrade
    up = R.maybe_upgrade_six_to_nine(six, batting_rating=95, batting_approach="Aggressive",
                                     rng=_FixedRng(0.0))
    assert up["runs"] == R.NINE_RUNS and up["nine_run"] is True
    assert six["runs"] == 6  # original untouched (copy returned)
    # rng draw at 1.0 -> never upgrades
    same = R.maybe_upgrade_six_to_nine(six, batting_rating=95, batting_approach="Aggressive",
                                       rng=_FixedRng(1.0))
    assert same["runs"] == 6 and "nine_run" not in same


def test_upgrade_only_clean_legal_six():
    # a four is never upgraded
    assert R.maybe_upgrade_six_to_nine({"type": "run", "runs": 4}, rng=_FixedRng(0.0))["runs"] == 4
    # a six off an extra (no-ball/free-hit) is never upgraded
    assert R.maybe_upgrade_six_to_nine(
        {"type": "run", "runs": 6, "is_extra": True}, rng=_FixedRng(0.0))["runs"] == 6
    # a wicket is never upgraded
    assert R.maybe_upgrade_six_to_nine({"type": "wicket", "runs": 0}, rng=_FixedRng(0.0))["runs"] == 0


def test_tape_ball_weight_hook_tilts_known_keys():
    hook = R.tape_ball_weight_hook()
    out = hook({"Dot": 1.0, "Single": 1.0, "Four": 1.0, "Six": 1.0, "Wicket": 1.0})
    assert out["Six"] == pytest.approx(R.TAPE_WEIGHT_TILT["Six"])
    assert out["Single"] == pytest.approx(R.TAPE_WEIGHT_TILT["Single"])
    # keys not in the tilt are untouched; unknown keys don't raise
    assert R.tape_ball_weight_hook()({"Three": 1.0}) == {"Three": 1.0}


# ── power play windows ────────────────────────────────────────────────────

def test_powerplay_windows():
    assert R.is_bowling_pp_over(1) and R.is_bowling_pp_over(2)
    assert not R.is_bowling_pp_over(3)
    assert R.batting_pp_selectable(3) and R.batting_pp_selectable(9)
    assert not R.batting_pp_selectable(10)
    assert R.batting_pp_forced(9, already_taken=False) is True
    assert R.batting_pp_forced(9, already_taken=True) is False
    assert R.batting_pp_forced(8, already_taken=False) is False


# ── activation helper ─────────────────────────────────────────────────────

def test_is_ispl():
    assert R.is_ispl("ISPL") and R.is_ispl("ispl")
    assert R.is_ispl({"ispl": True})
    assert R.is_ispl({"match_format": "ISPL"})
    assert R.is_ispl({"label": "ISPL"})
    assert not R.is_ispl("T20")
    assert not R.is_ispl({"ispl": False})
    assert not R.is_ispl(None)
