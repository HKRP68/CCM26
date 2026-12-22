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
