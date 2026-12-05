"""ODI V2 distribution properties and state-machine integration."""
import json
import math
from dataclasses import replace
from itertools import product

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from engine.realism import odi, odi_v2
from engine.sim.rng import SimRng
from services import bot_tactics, cipl_match as cm, odi_analytics, odi_approach, sim_long
from tools.calibrate_odi_approach import team


def live(overs=50, pitch="Hard", seed=17, version=odi_v2.VERSION):
    return cm.build_cipl_state(800, overs, 1, 2, 11, 22, team(1, 0), team(2, 0), "One", "Two",
                               50, pitch_type=pitch, ball_format="ODI", rng_seed=seed,
                               odi_settings=odi.new_settings(version=version) if version is not None else None,
                               conditions={"weather": "Overcast", "humidity": "High",
                                           "wind_strength": "Strong", "day_night": "Night",
                                           "dew": "Heavy"})


def prepare(state):
    state["current_bowler"] = cm.eligible_bowlers(state)[0]
    state["batting_approach"] = "balanced"
    state["bowling_approach"] = "aggressive"


@given(over=st.integers(0, 49), faced=st.integers(0, 200), wickets=st.integers(0, 9),
       batting=st.integers(1, 120), bowling=st.integers(1, 120),
       pitch=st.sampled_from(("Dusty", "Green", "Dry", "Bouncy", "Even", "Hard", "Flat", "Dead")),
       dew=st.floats(0, 1), free=st.booleans(), second=st.booleans(), spin=st.booleans())
@settings(max_examples=90, deadline=None)
def test_probability_pipeline(over, faced, wickets, batting, bowling, pitch, dew, free, second, spin):
    state = live()
    prepare(state)
    ctx = odi_approach.context(state)
    ctx = replace(ctx, over=over, balls_bowled=over * 6, balls_faced=faced, wickets=wickets,
                  bat_rating=batting, bowl_rating=bowling, pitch=pitch, dew=dew, free_hit=free,
                  innings=2 if second else 1, target=300 if second else None, runs=over * 4,
                  bowling_type="Leg spin" if spin else "Fast")
    cfg = odi.settings(state)
    base, node, meta = odi.baseline(ctx, cfg)
    for idx, (bat, bowl) in enumerate(product(cfg["batting"], cfg["bowling"])):
        weights = odi.approach_distribution(base, ctx, cfg, bat, bowl, meta=meta)
        assert set(weights) == set(odi._OUTCOMES)
        assert sum(weights.values()) == pytest.approx(1)
        assert all(math.isfinite(p) and p > 0 for p in weights.values())
        sampled = odi.sample(weights, ctx, cfg, SimRng(idx), node, meta, bat)
        if free and sampled.get("batter_out"):
            assert sampled["wicket_type"].lower() in {"run out", "obstructing the field", "hit the ball twice"}


def test_pinning_and_hidden_plans(monkeypatch):
    monkeypatch.delenv("CMU_ODI_V2_ENABLED", raising=False)
    state = live(version=None)
    assert odi.settings(state)["version"] == odi_v2.VERSION
    prepare(state)
    reading = odi_approach.advice(state, batting=True)
    matrix = bot_tactics.payoff_matrix(state, state["current_bowler"])
    state["bowling_approach"] = "variation"
    assert odi_approach.advice(state, batting=True) == reading
    assert bot_tactics.payoff_matrix(state, state["current_bowler"]) == matrix
    payload = odi_analytics.public_payload(state)
    assert not payload["innings"][0]["approaches"]
    monkeypatch.setenv("CMU_ODI_V2_ENABLED", "0")
    previous = live(version=None)
    assert odi.settings(previous)["version"] == "odi-approach-1"
    assert odi.settings(json.loads(json.dumps(state)))["version"] == odi_v2.VERSION
    monkeypatch.delenv("CMU_ODI_V2_ENABLED")
    assert odi.settings(json.loads(json.dumps(previous)))["version"] == "odi-approach-1"


def test_surface_and_window_change_the_attack_risk():
    early, late = live(pitch="Green"), live(pitch="Flat")
    late.update(current_over=48, total_runs=250, total_wickets=3)
    for state in (early, late):
        prepare(state)
    old = odi_approach.delivery_model(early)
    end = odi_approach.delivery_model(late)
    assert odi_v2.window(60, 300) == 2
    assert odi_v2.window(32, 162) == 1
    assert odi_v2.ball_age(35, 0, "two_then_one") > odi_v2.ball_age(35, 0, "two")
    first = odi_approach.probabilities(old, "ultra", "aggressive")
    final = odi_approach.probabilities(end, "ultra", "aggressive")
    assert final["Four"] + final["Six"] > first["Four"] + first["Six"]


class MatchRecovery(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.state = live(overs=21)
        self.replay = live(overs=21)

    @precondition(lambda self: not cm.is_innings_over(self.state))
    @rule(park=st.booleans(), bat=st.sampled_from(tuple(odi.new_settings(version=odi_v2.VERSION)["batting"])),
          bowl=st.sampled_from(tuple(odi.new_settings(version=odi_v2.VERSION)["bowling"])))
    def advance(self, park, bat, bowl):
        for state in (self.state, self.replay):
            prepare(state)
            state.update(batting_approach=bat, bowling_approach=bowl)
        result = cm.simulate_over(self.state, pause_after_delivery=park)
        while result.get("delivery_paused"):
            self.state = json.loads(json.dumps(self.state))
            result = cm.simulate_over(self.state, pause_after_delivery=park)
        cm.simulate_over(self.replay)

    @precondition(lambda self: cm.is_innings_over(self.state) and self.state["innings"] == 1)
    @rule()
    def change_innings(self):
        for state in (self.state, self.replay):
            cm.end_first_innings(state)

    @precondition(lambda self: cm.is_innings_over(self.state) and self.state["innings"] == 2)
    @rule()
    def terminal(self):
        assert cm.compute_result(self.state) == cm.compute_result(self.replay)

    @invariant()
    def reconcile(self):
        for field in ("total_runs", "total_wickets", "current_ball", "current_over", "bat_stats", "bowl_stats"):
            # Compare accounting, independent of presentational commentary.
            assert self.state[field] == self.replay[field]
        assert self.state["total_runs"] == self.state["extras_total"] + sum(
            p["runs"] for p in self.state["bat_stats"].values())
        assert cm.balls_bowled(self.state) == sum(p["balls"] for p in self.state["bowl_stats"].values())
        bowlers = [row["bowler_rid"] for row in self.state["approach_log"]]
        assert all(a != b for a, b in zip(bowlers, bowlers[1:]))
        assert all(p["balls"] <= 30 for p in self.state["bowl_stats"].values())


TestMatchRecovery = MatchRecovery.TestCase
TestMatchRecovery.settings = settings(max_examples=15, stateful_step_count=47, deadline=None)


@given(seed=st.integers(0, 100000), overs=st.sampled_from((21, 35, 50)))
@settings(max_examples=12, deadline=None)
def test_auto_sim_scorecards(seed, overs):
    import os
    from unittest.mock import patch
    with patch.dict(os.environ, {"CMU_ODI_V2_ENABLED": "1"}):
        result = sim_long.simulate_long_match(team(1, 0), team(2, 0), "One", "Two", "ODI",
                                              seed=seed, overs=overs)
    assert result["odi_engine"]["version"] == odi_v2.VERSION
    assert result["seed"] == seed
    for innings in result["innings"]:
        assert innings["legal_balls"] <= innings["max_overs"] * 6
        assert innings["legal_balls"] == sum(b["balls"] for b in innings["bowling"])
        assert innings["runs"] == innings["extras"] + sum(b["runs"] for b in innings["batting"])
        assert all(b["balls"] <= -(-overs // 5) * 6 for b in innings["bowling"])
        assert not innings["wagon"]


def test_concurrent_seeded_matches_are_isolated():
    from concurrent.futures import ThreadPoolExecutor

    def play(seed):
        state = live(overs=21, seed=seed)
        for _ in range(7):
            prepare(state)
            cm.simulate_over(state)
        return state["total_runs"], state["total_wickets"], state["bat_stats"], state["bowl_stats"]

    seeds = [17, 81, 17, 81]
    expected = [play(seed) for seed in seeds]
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(play, seeds)) == expected


def test_v2_rain_target_and_scaled_windows():
    from services.rain_interruption import apply

    state = live(overs=35)
    for _ in range(8):
        prepare(state)
        cm.simulate_over(state)
    state["is_bot_match"] = False
    event = apply(state, 5)
    assert event and state["overs"] == 30
    while not cm.is_innings_over(state):
        prepare(state)
        cm.simulate_over(state)
    first = state["total_runs"]
    cm.end_first_innings(state)
    assert state["overs"] == 30
    assert state["target"] > 0
    assert state["odi_first_balls"] <= 180
    assert first > 0


def test_advice_prices_the_same_due_weather_as_delivery():
    from services import weather_drift
    state = live()
    prepare(state)
    state["conditions"]["timeline"] = [
        {"inn": 1, "over": 1, "set": {"weather": "Overcast", "dew": "Heavy"}, "done": False}
    ]
    before = odi_approach.delivery_model(state)
    assert not state["conditions"]["timeline"][0]["done"]
    weather_drift.apply_due(state)
    after = odi_approach.delivery_model(state)
    assert odi_approach.probabilities(before, "rotate", "mixed") == odi_approach.probabilities(
        after, "rotate", "mixed")
