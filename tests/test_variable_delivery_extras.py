"""Variable extras regressions: penalty, strike, balls and individual totals."""
import random

import pytest

from engine.delivery_extras import additional_runs
from tests.test_cric_mechanics import _state, _apply


@pytest.mark.parametrize("kind,possible", [
    ("Wide", {0, 1, 2, 3, 4}),
    ("No Ball", {0, 1, 2, 3, 4, 6}),
])
def test_conditional_extra_runs_are_variable_and_seeded(kind, possible):
    rng = random.Random(42)
    values = [additional_runs(kind, rng) for _ in range(5000)]
    assert set(values) == possible
    assert values.count(0) > len(values) / 2
    rng = random.Random(42)
    assert values == [additional_runs(kind, rng) for _ in values]


@pytest.mark.parametrize("runs", [0, 1, 2, 3, 4])
def test_wide_accounting(runs):
    state, _, _ = _state()
    state["free_hit"] = True
    _apply(state, {"type": "wide", "runs": runs})
    assert state["total_runs"] == state["extras_total"] == state["wides"] == 1 + runs
    assert state["partnership_runs"] == 1 + runs
    assert state["current_ball"] == 0
    assert state["striker_idx"] == runs % 2
    assert state["free_hit"] is True
    assert state["bat_stats"]["100"]["runs"] == state["bat_stats"]["100"]["balls"] == 0
    assert state["bowl_stats"]["200"]["runs"] == 1 + runs
    assert state["bowl_stats"]["200"]["balls"] == 0


@pytest.mark.parametrize("runs", [0, 1, 2, 3, 4, 6])
def test_no_ball_accounting(runs):
    state, _, _ = _state()
    _apply(state, {"type": "noball", "runs": runs})
    assert state["total_runs"] == state["partnership_runs"] == 1 + runs
    assert state["extras_total"] == state["noballs"] == 1
    assert state["current_ball"] == 0
    assert state["striker_idx"] == runs % 2
    assert state["free_hit"] is True
    bat = state["bat_stats"]["100"]
    assert bat["runs"] == runs
    assert bat["balls"] == 1
    assert bat["fours"] == int(runs == 4)
    assert bat["sixes"] == int(runs == 6)
    assert state["bowl_stats"]["200"]["runs"] == 1 + runs
    assert state["bowl_stats"]["200"]["balls"] == 0


@pytest.mark.parametrize("kind,total,label", [
    ("Wide", 1, "[1↔️]"), ("Wide", 2, "[2↔️]"), ("Wide", 5, "[5↔️]"),
    ("No Ball", 1, "[1 🅽🅱 ]"), ("No Ball", 2, "[2 🅽🅱 ]"),
    ("No Ball", 7, "[7 🅽🅱 ]"),
])
def test_extra_marker(kind, total, label):
    from engine.delivery_extras import extra_marker, extra_kind
    assert extra_marker(kind, total) == label
    assert extra_kind(label) == ("WD" if kind == "Wide" else "NB")
    assert extra_kind(label + "+W") == extra_kind(label)
    assert extra_kind("4") is None
    state, _, _ = _state()
    _apply(state, {"type": "wide" if kind == "Wide" else "noball", "runs": total - 1})
    assert state["timeline"][-1] == label
