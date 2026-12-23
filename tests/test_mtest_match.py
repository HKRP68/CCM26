"""The Mini Test match engine: rules, innings order, results and replay."""

import json
import random

import pytest

from services import cipl_match as cm
from services import mtest_forecast as F
from services import mtest_match as M
from services import mtest_form, mtest_rules as R
from tools.calibrate_mtest import bat_plan, bowl_plan, decide, make_xi, play


def new(fmt="mini", seed=1, levels=(83, 83)):
    rng = random.Random(seed)
    teams = [M.build_team(i + 1, i + 1, i + 1, name, make_xi(rng, 100 * i + 1, lv))
             for i, (name, lv) in enumerate(zip(("Alpha", "Beta"), levels))]
    return M.build_state(7, fmt, teams, 99, pitch_type="Dusty", rng_seed=seed)


def fake_innings(state, runs, wickets=2, overs=None):
    """Start the innings, set its score by hand and close it."""
    view = M.start_innings(state)
    view["total_runs"], view["total_wickets"] = runs, wickets
    view["current_over"] = (overs or view["overs"]) + 1
    M.close_innings(state)


def over(state, bat="balanced", bowl="balanced"):
    return M.play_over(state, cm.eligible_bowlers(state["view"])[0], bat, bowl)


def test_formats_are_consistent():
    for fmt, f in R.FORMATS.items():
        assert R.format_for_overs(f["overs"]) == fmt
        assert f["quota"] * 5 >= f["overs"]          # five bowlers can always finish
        assert 1 <= f["draw_from"] <= f["overs"]
    assert R.format_for_overs(6) is None


def test_the_last_innings_gets_every_over_left():
    state = new()
    fake_innings(state, 40, 5, overs=3)
    fake_innings(state, 38)
    fake_innings(state, 30, 5, overs=4)
    view = M.start_innings(state)
    assert view["overs"] == 20 - 3 - 5 - 4 == 8
    assert view["target"] == 40 + 30 - 38 + 1
    assert R.quota(view) == 4


def test_declaring_hands_its_overs_to_the_last_innings():
    state = new("classic")
    M.start_innings(state)
    with pytest.raises(ValueError):
        M.declare(state)                            # not before an over is bowled
    over(state)
    M.declare(state)
    assert state["archive"][0]["declared"] and M.overs_remaining(state) == 39
    fake_innings(state, 10); fake_innings(state, 60)
    M.start_innings(state)
    over(state)
    assert not M.can_declare(state)                 # never in the last innings


def test_nobody_declares_the_third_innings_while_behind():
    """It could only lose by an innings, and /endmatch is there to give up."""
    state = new("classic")
    fake_innings(state, 40); fake_innings(state, 60)
    view = M.start_innings(state)
    over(state)
    view["total_runs"] = 19
    assert not M.can_declare(state)
    with pytest.raises(ValueError, match="still trail by 1: .*endmatch"):
        M.declare(state)
    view["total_runs"] = 20                         # level: brave, but there is a match left
    assert M.can_declare(state)
    state = new("classic")
    fake_innings(state, 60)
    M.start_innings(state)
    over(state)
    assert M.can_declare(state)                     # behind in the second is a real tactic


@pytest.mark.parametrize("enforce,order", [(True, [0, 1, 1, 0]), (False, [0, 1, 0, 1])])
def test_follow_on_choice(enforce, order):
    state = new()
    fake_innings(state, 60); fake_innings(state, 60 - R.spec("mini")["follow_on"])
    assert state["next_action"] == M.A_FOLLOW_ON and M.actor_idx(state) == 0
    with pytest.raises(ValueError):
        M.start_innings(state)
    M.choose_follow_on(state, enforce)
    assert state["order"] == order
    M.start_innings(state)
    assert M.batting_idx(state) == order[2]


def test_no_follow_on_one_run_short_or_when_the_second_side_leads():
    for second in (61 - R.spec("mini")["follow_on"], 100):
        state = new()
        fake_innings(state, 60); fake_innings(state, second)
        assert state["next_action"] == M.A_BREAK


def test_innings_victory_for_either_side():
    state = new()
    fake_innings(state, 70); fake_innings(state, 20)
    M.choose_follow_on(state, True)
    fake_innings(state, 31, 5)
    assert state["result"] == {"kind": "innings", "winner": 0, "margin": 19,
                               "text": "Alpha win by an innings and 19 runs"}
    state = new()
    fake_innings(state, 20); fake_innings(state, 70); fake_innings(state, 49, 5)
    assert (state["result"]["winner"], state["result"]["text"]) == (
        1, "Beta win by an innings and 1 run")


def test_wiping_out_the_deficit_exactly_still_needs_one_run():
    state = new()
    fake_innings(state, 20); fake_innings(state, 50); fake_innings(state, 30, 5)
    assert not M.is_completed(state) and M.target(state) == 1


@pytest.mark.parametrize("score,wickets,draw,kind,winner,text", [
    (31, 2, False, "wickets", 1, "Beta win by 3 wickets"),
    (30, 2, False, "tie", None, "Match tied"),
    (12, 2, False, "runs", 0, "Alpha win by 18 runs"),
    (12, 2, True, "drawn", None, "Match drawn"),
    (12, 5, True, "runs", 0, "Alpha win by 18 runs"),
    (31, 2, True, "drawn", None, "Match drawn"),
])
def test_last_innings_results(score, wickets, draw, kind, winner, text):
    state = new()
    for runs in (40, 40, 30):
        fake_innings(state, runs)
    view = M.start_innings(state)
    assert view["target"] == 31
    if draw:
        M.play_for_draw(state)
    view["total_runs"], view["total_wickets"] = score, wickets
    view["current_over"] = view["overs"] + 1
    M.close_innings(state)
    r = state["result"]
    assert (r["kind"], r["winner"], r["text"]) == (kind, winner, text)
    assert M.is_completed(state) and state["view"] is None and M.actor_idx(state) is None


def test_playing_for_the_draw_is_final_and_limits_the_batting():
    state = new()
    M.start_innings(state)
    with pytest.raises(ValueError):
        M.play_for_draw(state)                      # last innings only
    state = new()
    for runs in (60, 40, 60):
        fake_innings(state, runs)
    M.start_innings(state)
    M.play_for_draw(state)
    with pytest.raises(ValueError):
        over(state, "ultra")
    with pytest.raises(ValueError):
        M.play_for_draw(state)
    over(state, "defensive", "aggressive")
    assert F.forecast(state)["bat"] == 0


def test_too_late_to_play_for_the_draw():
    state = new()
    for runs in (60, 40, 60):
        fake_innings(state, runs)
    view = M.start_innings(state)
    view["current_over"] = view["overs"]            # one over left, two needed
    assert not M.can_play_for_draw(state)


def test_wear_and_workload_carry_across_innings():
    state = new("classic")
    view = M.start_innings(state)
    assert R.wear(view) == 0 and R.ball_state(view) == "new"
    bowler = cm.eligible_bowlers(view)[0]
    M.play_over(state, bowler, "defensive", "defensive")
    bowled = state["view"]["bowl_stats"][str(bowler["roster_id"])]["balls"]
    assert bowled == 6
    M.declare(state)
    fake_innings(state, 20, 5, overs=3)
    view = M.start_innings(state)                   # Alpha bat again, Beta bowl again
    assert R.wear(view) == pytest.approx(4 / 40)
    # An innings off with the bat gives back half of what one over cost.
    assert 80 < mtest_form.stamina(view, bowler["roster_id"]) < 100
    assert R.ball_state(view) == "new"              # a fresh ball every innings


def test_ball_ages_and_a_new_one_can_be_taken():
    state = new("grand")
    view = M.start_innings(state)
    seen = []
    for o in range(1, 18):
        view["current_over"] = o
        seen.append(R.ball_state(view))
    assert list(dict.fromkeys(seen)) == ["new", "soft", "old"]
    assert M.can_take_new_ball(state)
    M.take_new_ball(state)
    assert R.ball_state(view) == "new" and not M.can_take_new_ball(state)


def test_tired_players_and_draw_fields_change_the_odds():
    state = new()
    view = M.start_innings(state)
    s, b = view["batting_order"][0], view["bowl_xi"][-1]
    fresh = R.multipliers(view, s, b, False)
    view["mtest"]["bat_before"][str(s["roster_id"])] = 60
    assert R.multipliers(view, s, b, False)["Wicket"] > fresh["Wicket"]
    view["mtest"]["bat_before"].clear()
    view["mtest"]["stamina"][str(b["roster_id"])] = 15
    assert R.multipliers(view, s, b, False)["Wicket"] < fresh["Wicket"]


@pytest.mark.parametrize("fmt", list(R.FORMATS))
def test_same_seed_same_match(fmt):
    assert play(fmt, 5) == play(fmt, 5)


def test_a_saved_match_resumes_exactly_where_it_was():
    def run(reload):
        rng, state = random.Random(4), new("classic", 8)
        while not M.is_completed(state):
            if reload:
                state = json.loads(json.dumps(state))
            if state["next_action"] == M.A_FOLLOW_ON:
                M.choose_follow_on(state, True)
            elif state["view"] is None:
                M.start_innings(state)
            elif not decide(state, rng):
                M.play_over(state, cm.eligible_bowlers(state["view"])[0],
                            bat_plan(state, rng), bowl_plan(state, rng))
        return state["result"], [(i["runs"], i["wickets"], i["balls"]) for i in state["archive"]]
    assert run(True) == run(False)


def test_whole_matches_respect_every_limit():
    kinds = set()
    for seed in range(60):
        rng, state = random.Random(seed), new(seed=seed, levels=(80, 86))
        while not M.is_completed(state):
            if state["next_action"] == M.A_FOLLOW_ON:
                M.choose_follow_on(state, seed % 2 == 0)
            elif state["view"] is None:
                M.start_innings(state)
            elif not decide(state, rng):
                M.play_over(state, rng.choice(cm.eligible_bowlers(state["view"])),
                            bat_plan(state, rng), bowl_plan(state, rng))
        kinds.add(state["result"]["kind"])
        assert state["overs_used"] <= 20 and len(state["days"]) <= R.DAYS
        for inn in state["archive"]:
            assert inn["wickets"] <= 5 and inn["runs"] == sum(
                s["runs"] for s in inn["bat_stats"].values()) + inn["extras_total"]
            quota = max(2, -(-2 * inn["max_overs"] // 5))
            assert all(s["balls"] <= quota * 6 for s in inn["bowl_stats"].values())
    assert {"wickets", "runs", "innings"} <= kinds


def test_forfeit_gives_the_match_to_the_other_captain():
    state = new()
    M.start_innings(state)
    M.forfeit(state, 0)
    assert state["result"]["winner"] == 1 and M.is_completed(state)
    assert M.innings_played(state) == [], "not a ball was bowled"


def test_a_forfeit_keeps_the_score_of_the_innings_it_cut_short():
    state = new()
    view = M.start_innings(state)
    over(state)
    runs, wickets = view["total_runs"], view["total_wickets"]
    M.forfeit(state, 0)
    (cut,) = M.innings_played(state)
    assert (cut["runs"], cut["wickets"], cut["overs"]) == (runs, wickets, "1.0")
    assert state["archive"] == [], "it counts for nothing"


def test_an_ordinary_match_is_never_a_test():
    assert not R.is_test({}) and not R.is_test(None)


@pytest.mark.parametrize("fmt", sorted(R.FORMATS))
def test_the_forecast_always_adds_up(fmt):
    state = new(fmt, seed=4)
    while True:
        view = M.start_innings(state)
        while state.get("view") is not None and not M.is_completed(state):
            bar = F.forecast(state)
            assert sum(bar.values()) == 100 and min(bar.values()) >= 0
            if state["innings_no"] == R.INNINGS and R.overs_left(view) < R.spec(fmt)["draw_from"]:
                assert bar["draw"] == 0          # too late to call it
            over(state)
        if M.is_completed(state):
            assert F.forecast(state) is None
            return


def test_every_innings_of_every_format_has_a_forecast():
    want = {f"{fmt}/{n}" for fmt in (*R.FORMATS, "day") for n in range(1, R.INNINGS + 1)}
    assert set(F._table()) == want | {f"{fmt}/{R.INNINGS}d" for fmt in R.FORMATS}
