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
from handlers import cipl_play
from services import bot_tactics, cipl_match as cm, cipl_picks, odi_analytics, odi_approach, sim_long
from services.crickidex_arena import _approach_payload
from services.match_state_store import A_PICK_BAT_APPROACH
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


def test_lower_order_wicket_calibration_is_pinned_and_preserves_rating_order():
    state = live()
    prepare(state)
    ctx = replace(odi_approach.context(state), over=36, balls_bowled=216,
                  wickets=8, bat_rating=35, bowl_rating=80, batting_position=10)
    tuned = odi.settings(state)
    previous = {key: value for key, value in tuned.items() if key != "lower_order_wicket_relief"}
    restored = json.loads(json.dumps(previous))

    def wicket(context, settings):
        return odi.baseline(context, settings)[0]["Wicket"]

    assert wicket(ctx, tuned) < wicket(ctx, restored)
    assert wicket(replace(ctx, bat_rating=60), tuned) < wicket(ctx, tuned)
    assert wicket(ctx, restored) == wicket(ctx, {**restored, "lower_order_wicket_relief": 0})
    top_order = replace(ctx, batting_position=4)
    assert wicket(top_order, tuned) == wicket(top_order, restored)


def test_warne_opening_survival_calibration_is_pinned():
    """M#25719: a 55 BAT opener faced a lineup of elite bowlers."""
    state = live(pitch="Flat")
    prepare(state)
    cfg = odi.settings(state)
    assert cfg["batting_survival_model"] == 1
    old = {key: value for key, value in cfg.items() if key != "batting_survival_model"}
    ctx = replace(odi_approach.context(state), over=25, balls_bowled=150,
                  wickets=2, runs=110, bat_rating=55, bowl_rating=98,
                  batting_position=1, balls_faced=81, batter_runs=50)

    def distribution(context, settings, bat):
        base, _, meta = odi.baseline(context, settings)
        return odi.approach_distribution(base, context, settings, bat, "mixed", meta=meta)

    for bat in ("defensive", "rotate", "balanced", "aggressive", "ultra"):
        legacy = distribution(ctx, old, bat)
        revised = distribution(ctx, cfg, bat)
        assert revised["Wicket"] > legacy["Wicket"]
        assert odi.run_expectancy(revised) < odi.run_expectancy(legacy)
        assert sum(revised.values()) == pytest.approx(1)
        assert all(p > 0 and math.isfinite(p) for p in revised.values())
        elite = replace(ctx, bat_rating=95)
        assert distribution(elite, cfg, bat) == distribution(elite, old, bat)
        assert revised["Wicket"] > distribution(elite, cfg, bat)["Wicket"]

    assert distribution(ctx, old, "defensive") == distribution(
        ctx, {**old, "batting_survival_model": 0}, "defensive")
    restored = json.loads(json.dumps(state))
    assert odi.settings(restored)["batting_survival_model"] == 1


def test_weak_batter_settling_and_defensive_protection():
    state = live(pitch="Even")
    prepare(state)
    cfg = odi.settings(state)
    ctx = replace(odi_approach.context(state), over=20, balls_bowled=120,
                  wickets=1, runs=100, bat_rating=55, bowl_rating=98,
                  batting_position=1, balls_faced=60, batter_runs=40)

    def wicket(context, settings, bat):
        base, _, meta = odi.baseline(context, settings)
        return odi.approach_distribution(base, context, settings, bat, "mixed", meta=meta)["Wicket"]

    old = {**cfg, "batting_survival_model": 0}
    assert (wicket(ctx, cfg, "defensive") / wicket(ctx, cfg, "balanced")
            > wicket(ctx, old, "defensive") / wicket(ctx, old, "balanced"))
    for position in (1, 5, 10):
        for faced in (0, 60, 120):
            context = replace(ctx, batting_position=position, balls_faced=faced)
            assert wicket(context, cfg, "rotate") > wicket(
                replace(context, bat_rating=95), cfg, "rotate")
    free = replace(ctx, free_hit=True)
    assert wicket(free, cfg, "balanced") < wicket(ctx, cfg, "balanced")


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


@pytest.mark.parametrize("play_mode,is_bot", [("app", False), ("chat", True)])
def test_private_approach_analytics_only_show_the_viewers_plans(play_mode, is_bot):
    state = live()
    state.update(play_mode=play_mode, is_bot_match=is_bot, innings=2, target=300)
    over = {"over": 1, "runs": 5, "balls": 6, "wickets": 0, "phase": "powerplay", "bowler": "Bowler"}
    state["inn1_approach_log"] = [dict(over, bat="rotate", bowl="variation")]
    state["approach_log"] = [dict(over, bat="defensive", bowl="aggressive")]

    def plans(role, completed=False):
        data = _approach_payload(state, A_PICK_BAT_APPROACH, role, completed=completed)["odiAnalytics"]
        return [[row[0] for row in innings["approaches"]] for innings in data["innings"]]

    assert plans("batting") == [["Variation"], ["Defensive"]]
    assert plans("bowling") == [["Rotate Strike"], ["Aggressive"]]
    assert plans("spectator") == [[], []]
    assert plans("spectator", completed=True) == (
        [["Rotate Strike / Variation"], ["Defensive / Aggressive"]] if is_bot else [[], []])
    state.update(play_mode="chat", is_bot_match=False)
    assert plans("spectator") == [["Rotate Strike / Variation"], ["Defensive / Aggressive"]]


def test_approach_feedback_matches_the_odi_stage_and_repeat_rules():
    state = live(overs=30)
    state.update(current_over=7, last_bat_approach="rotate", bat_repeat=8)
    prepare(state)
    hints = _approach_payload(state, A_PICK_BAT_APPROACH, "batting")["hints"]
    assert hints["stage"] == "Consolidation"
    assert not hints["repeatCanBeRead"]
    summary = {"batting_approach": "rotate", "bowling_approach": "variation", "bat_repeat": 8, "bowl_repeat": 8}
    lines = cipl_play._predictability_lines(state, summary)
    assert len(lines) == 1 and "Two" in lines[0]
    summary["batting_approach"] = "ultra"
    assert len(cipl_play._predictability_lines(state, summary)) == 2
    state["odi_settings"]["features"]["tactics"] = False
    assert cipl_play._predictability_lines(state, summary) == []


def test_final_odi_over_reveals_saved_deliveries_with_the_same_result(monkeypatch):
    import asyncio
    from copy import deepcopy

    state = live(overs=35)
    state.update(innings=2, current_over=35, total_runs=250, target=261)
    prepare(state)
    normal = deepcopy(state)
    assert cipl_play._live_final_over(state)
    ordinary = cm.simulate_over(normal)

    saved = []
    revealed = []

    async def save(_context, _mid, snapshot, *, next_action):
        saved.append(snapshot["_rng_tick"])
        if snapshot.get("over_in_progress"):
            assert _approach_payload(snapshot, next_action, "batting")["overInProgress"]["revealing"]
            with pytest.raises(ValueError, match="already in progress"):
                cipl_picks.validate(snapshot, next_action, cipl_picks.PICK_BAT_APPROACH, 0)

    async def reveal(_context, snapshot, summary):
        assert saved[-1] == snapshot["_rng_tick"]
        assert "FINAL OVER" in cipl_play._final_ball_text(snapshot, summary)
        revealed.append(summary["over_timeline"][-1])

    monkeypatch.setattr(cipl_play, "_ss", save)
    monkeypatch.setattr(cipl_play, "_reveal_final_ball", reveal)
    monkeypatch.setattr(cipl_play, "FINAL_OVER_BALL_DELAY", 0)
    paced = asyncio.run(cipl_play._simulate_live_final_over(None, state["match_id"], state, {}))
    assert revealed == paced["over_timeline"] == ordinary["over_timeline"]
    assert cm.compute_result(state) == cm.compute_result(normal)
    assert not cipl_play._live_final_over(state)

    previous = live(overs=35, version="odi-approach-1")
    previous.update(innings=2, current_over=35, total_runs=250, target=261)
    assert not cipl_play._live_final_over(previous)
