"""ODI V2 opt-in, probability and shared-runner regressions."""

import copy
from dataclasses import replace
import json
from math import isclose

import pytest

from engine.realism import odi, odi_forecast, odi_v2
from engine.sim.match import MatchSetup, Team, simulate_match
from engine.sim.rng import SimRng
from services import bot_captain, cipl_match as cm, odi_approach, score_projection
from tools.calibrate_odi_approach import team
from tools.odi_v2_reference import era, read_regulation, split


@pytest.fixture
def pin():
    return odi.new_settings(version=odi_v2.VERSION)


def state(pin, length=50, seed=3):
    s = cm.build_cipl_state("v2-test", length, 1, 2, 1, 2, team(1, 0), team(2, 0),
                            "A", "B", 0, ball_format="ODI", odi_settings=pin, rng_seed=seed,
                            conditions={"weather": "Overcast", "day_night": "Night", "dew": "Heavy"})
    s["scheduled_overs"] = length
    return s


def choose_over(s):
    s["current_bowler"] = bot_captain.pick_bowler(s)
    s["batting_approach"] = bot_captain.pick_batting_approach(s)
    s["bowling_approach"] = bot_captain.pick_bowling_approach(s)


def test_flag_rollback_keeps_saved_engine_and_reference(monkeypatch, pin):
    monkeypatch.delenv("CMU_ODI_ENGINE_V2", raising=False)
    v1 = odi.new_settings()
    assert v1["version"] == "odi-approach-1"
    monkeypatch.setenv("CMU_ODI_ENGINE_V2", "1")
    assert odi.new_settings() == pin
    old, new = state(v1), state(pin)
    monkeypatch.setenv("CMU_ODI_ENGINE_V2", "0")
    assert not odi_approach.is_v2(old)
    assert odi_approach.is_v2(new)
    assert odi.settings(json.loads(json.dumps(new))) == pin
    with pytest.raises(odi.ODIUnavailable):
        odi.validate_reference(dict(pin, reference_sha256="0" * 64))
    with pytest.raises(odi.ODIUnavailable):
        odi.validate_reference(dict(pin, ball_rules="two_balls"))


@pytest.mark.parametrize("length", range(21, 51))
def test_ten_windows_follow_legal_ball_progress(length):
    n = 6 * length
    windows = [odi_v2.window(b, n) for b in range(n)]
    assert windows == sorted(windows)
    assert set(windows) == set(range(10))
    if length == 50:
        assert windows == [j for j in range(10) for _ in range(30)]
    assert odi_v2.ball_age(33, 50, "one_ball_finish") == 16
    assert odi_v2.ball_age(34, 50, "one_ball_finish") == 17
    assert odi_v2.ball_age(35, 50, "one_ball_finish") == 18
    assert odi_v2.ball_age(10, 25, "one_ball_finish") == 10


def test_innings_building_and_approaches(pin):
    s = state(pin)
    bowler = cm.eligible_bowlers(s)[0]
    base = odi_approach.context(s, bowler)
    ctx = replace(base, over=26, balls_bowled=156, runs=135, wickets=3)
    contexts = [replace(ctx, batter_runs=r, balls_faced=b) for r, b in ((0, 0), (10, 25), (75, 80), (110, 95))]
    assert len({odi_v2.confidence(x) for x in contexts}) == 4
    assert odi_v2.confidence(contexts[1]) < odi_v2.confidence(contexts[2]) < odi_v2.confidence(contexts[3])
    balanced = [odi.approach_distribution(odi.baseline(x, pin)[0], x, pin) for x in contexts]
    assert balanced[0]["Wicket"] > balanced[-1]["Wicket"] > 0.003
    for ctx in (contexts[0], contexts[-1], replace(ctx, bat_rating=25, bowl_rating=99, wickets=9, free_hit=True)):
        for bat in odi_v2.BAT:
            for bowl in odi_v2.BOWL:
                dist = odi.approach_distribution(odi.baseline(ctx, pin)[0], ctx, pin, bat, bowl)
                assert set(dist) == set(odi_v2.OUTCOMES)
                assert isclose(sum(dist.values()), 1) and min(dist.values()) >= 0
    core = odi.baseline(contexts[-1], pin)[0]
    defend = odi.approach_distribution(core, contexts[-1], pin, "defensive", "balanced")
    rotate = odi.approach_distribution(core, contexts[-1], pin, "rotate", "balanced")
    ultra = odi.approach_distribution(core, contexts[-1], pin, "ultra", "balanced")
    assert defend["Wicket"] < rotate["Wicket"] < ultra["Wicket"]
    assert rotate["Single"] > defend["Single"]
    assert ultra["Six"] > rotate["Six"]
    easier = replace(contexts[-1], bowl_rating=49, batting_position=3)
    tail = replace(contexts[0], bat_rating=29, bowling_type="Leg spin", batting_position=11)
    assert odi.approach_distribution(odi.baseline(tail, pin)[0], tail, pin)["Wicket"] > balanced[-1]["Wicket"]
    assert odi.approach_distribution(odi.baseline(easier, pin)[0], easier, pin)["Six"] > balanced[-1]["Six"]


def test_free_hit_sampler_restricts_dismissal(pin):
    s = state(pin)
    choose_over(s)
    model = odi_approach.delivery_model(s, free_hit=True)
    ctx, _, _, node, meta, _ = model
    rng = SimRng(1)
    weights = dict.fromkeys(odi_v2.OUTCOMES, 0.0)
    weights["Wicket"] = 1.0
    assert odi.sample(weights, ctx, pin, rng, node, meta)["wicket_type"] == "Run Out"
    weights.update(Wicket=0.0, Extras=1.0)
    extras = [odi.sample(weights, ctx, pin, rng, node, meta) for _ in range(200)]
    assert any(x["extra_type"] == "Wide" for x in extras)
    assert all(x.get("wicket_type", "").lower() in odi_v2.FREE_HIT_OUTS for x in extras)


def test_pause_and_forecast_do_not_change_next_outcomes(pin):
    left, right = state(pin), state(pin)
    choose_over(left)
    choose_over(right)
    full = cm.simulate_over(left)
    step = cm.simulate_over(right, pause_after_delivery=True)
    while step.get("delivery_paused"):
        saved = json.loads(json.dumps(right))
        score_projection.project_first_innings(saved)
        right = saved
        step = cm.simulate_over(right, pause_after_delivery=True)
    assert full["over_timeline"] == step["over_timeline"]
    for key in ("total_runs", "total_wickets", "extras_total", "bat_stats", "bowl_stats", "approach_log"):
        assert left[key] == right[key]


@pytest.mark.parametrize("length", (21, 25, 30, 40, 50))
def test_instant_and_interactive_play_legal_matches(pin, length):
    rows = []
    setup = MatchSetup(fmt="ODI", team1=Team("A", team(1, 0)), team2=Team("B", team(2, 0)),
                       pitch="Green", overs=length, seed=987, commentary=False, odi_settings=pin,
                       odi_observer=lambda row, _time: rows.append(row))
    result = simulate_match(setup)
    assert result["engine_version"] == odi_v2.VERSION
    assert result["drama"] == []
    assert result["innings"][0]["max_overs"] <= length
    assert len(rows) and len(result["innings"]) == 2
    for innings in result["innings"]:
        assert innings["runs"] == innings["extras"] + sum(p["runs"] for p in innings["batting"])
        assert innings["legal_balls"] == sum(p["balls"] for p in innings["bowling"])
    s = state(pin, length)
    for _ in range(length):
        if cm.is_innings_over(s):
            break
        previous = s.get("prev_bowler_rid")
        choose_over(s)
        player = s["current_bowler"]
        assert player["roster_id"] != previous and cm.overs_left(s, player) > 0
        cm.simulate_over(s)
    assert cm.is_innings_over(s)


def test_forecast_contract_and_terminal_values(pin):
    s = state(pin)
    ctx = odi_approach.context(s)
    active = replace(ctx, over=30, balls_bowled=180, runs=170, wickets=4)
    expected, low, high = odi_forecast.score_range(active, pin)
    assert active.runs <= low <= expected <= high
    won = replace(active, innings=2, target=160)
    live = replace(active, innings=2, target=260)
    assert odi_forecast.chase_win(won, pin) == 1
    assert 0 < odi_forecast.chase_win(live, pin) < 1
    assert odi_forecast.chase_win(replace(live, wickets=10), pin) == 0
    assert odi_forecast.score_range(replace(active, wickets=10), pin) == (170, 170, 170)


def test_chronological_cutoffs_and_corrupt_score_rejected():
    assert [split(day) for day in ("2015-12-31", "2024-12-31", "2025-01-01", "2026-01-01", "2026-12-01")] == [
        None, "train", "validation", "test", None]
    assert era("2025-07-01") != era("2025-07-02")
    bad = {"info": {"overs": 50, "balls_per_over": 6, "teams": ["A", "B"], "outcome": {"winner": "A"}},
           "innings": [{"team": "A", "overs": [{"over": 0, "deliveries": [
               {"runs": {"batter": 4, "total": 5, "extras": 0}}]}]}, {"team": "B", "overs": []}]}
    with pytest.raises(ValueError, match="delivery_accounting"):
        read_regulation(copy.deepcopy(bad))


def test_rain_can_reduce_short_odi_to_twenty_without_switching_engine(pin):
    from services import rain_interruption

    s = state(pin, 21)
    for _ in range(7):
        choose_over(s)
        cm.simulate_over(s)
    s["conditions"]["weather"] = "Overcast"
    record = rain_interruption.apply(s, 7)
    assert record["new_overs"] == 20
    assert s["scheduled_overs"] == 21
    assert cm.approach_engine_format(s).name == "ListA"
    choose_over(s)
    cm.simulate_over(s)
    assert s["approach_log"][-1]["balls"] == 6


def test_difficulty_cannot_change_delivery_with_the_same_decisions(pin):
    easy, hard = state(pin, seed=357), state(pin, seed=357)
    for key, s in (("easy", easy), ("hard", hard)):
        s["bot_difficulty"] = key
        s["current_bowler"] = cm.eligible_bowlers(s)[0]
        s["batting_approach"] = "rotate"
        s["bowling_approach"] = "variation"
        cm.simulate_over(s)
    for key in ("total_runs", "total_wickets", "extras_total", "bat_stats", "bowl_stats", "approach_log"):
        assert easy[key] == hard[key]


def test_published_live_event_accepts_its_v2_pin_after_rollback(pin, monkeypatch):
    from services import event_studio_cricket, match_webapp_service

    monkeypatch.setenv("CMU_ODI_ENGINE_V2", "0")
    seed = "01" * 32
    config = {"format": "ODI", "engine": pin["version"], "odi_settings": pin,
              "reference_hash": pin["reference_sha256"], "pitch": "Dry",
              "snapshot": {"a": {"name": "A"}, "b": {"name": "B"}}}
    game = event_studio_cricket.build_state(config, "live-odi", "a", "b", {"a": team(1, 0), "b": team(2, 0)},
                                           seed, batting="a")
    choose_over(game)
    assert event_studio_cricket.resolve_over(game, seed, 0) is None
    assert cm.balls_bowled(game) == 6
    assert match_webapp_service.approach_scorecard(game, official_event=True)["ok"]
    with pytest.raises(RuntimeError, match="unavailable engine version"):
        event_studio_cricket.build_state(dict(config, engine="odi-approach-1"), "wrong-pin", "a", "b", {}, seed)


def test_tournament_draft_keeps_v2_pin_when_flag_changes(pin, monkeypatch):
    from types import SimpleNamespace
    from services import tournament_match_settings

    monkeypatch.setenv("CMU_ODI_ENGINE_V2", "1")
    monkeypatch.setenv("CMU_ODI_APPROACH_ENABLED", "1")
    draft = {}
    tournament = SimpleNamespace(overs=35)
    assert tournament_match_settings.apply_format_to_draft(tournament, draft) == 35
    assert draft["odi_settings"] == pin
    monkeypatch.delenv("CMU_ODI_ENGINE_V2")
    assert tournament_match_settings.apply_format_to_draft(tournament, draft) == 35
    assert draft["odi_settings"] == pin
