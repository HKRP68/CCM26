"""Mini Test confidence, rhythm and stamina."""

import json
import random

import pytest

from services import cipl_match as cm
from services import mtest_form as F
from services import mtest_match as M
from services import mtest_rules as R
from tools.calibrate_mtest import make_xi


def new(fmt="mini", seed=1):
    rng = random.Random(seed)
    teams = [M.build_team(i + 1, i + 1, i + 1, f"T{i}", make_xi(rng, 100 * i + 1, 83))
             for i in (0, 1)]
    return M.build_state(7, fmt, teams, 99, pitch_type="Dusty", rng_seed=seed)


def opened(fmt="mini"):
    state = new(fmt)
    view = M.start_innings(state)
    s, n = (view["batting_order"][view[k]]["roster_id"] for k in ("striker_idx", "non_striker_idx"))
    return state, view, s, n, cm.eligible_bowlers(view)[0]["roster_id"]


def ball(view, s, n, b, runs=0, **kw):
    kw.setdefault("approach", "balanced")
    F.after_ball(view, s, n, b, runs=runs, **kw)


def test_runs_build_confidence_and_dots_drain_it():
    _, view, s, n, b = opened()
    start = F.confidence(view, s)
    ball(view, s, n, b, 4)
    after_four = F.confidence(view, s)
    ball(view, s, n, b, 0)
    assert start < after_four > F.confidence(view, s)
    assert F.confidence(view, n) == F.opening_confidence(view["batting_order"][1])


def test_a_dot_is_judged_by_what_the_batter_was_trying():
    moves = {}
    for plan in F.DOT:
        _, view, s, n, b = opened()
        before = F.confidence(view, s)
        ball(view, s, n, b, 0, approach=plan)
        moves[plan] = F.confidence(view, s) - before
    assert moves["defensive"] > 0 > moves["rotate"] > moves["balanced"]
    assert moves["balanced"] > moves["aggressive"] > moves["ultra"]


def test_a_wicket_shakes_the_partner_and_lifts_the_bowler():
    _, view, s, n, b = opened()
    partner, mood = F.confidence(view, n), F.rhythm(view, b)
    ball(view, s, n, b, out_rid=s, bowlers_wicket=True)
    assert F.confidence(view, n) < partner and F.rhythm(view, b) > mood
    # A run out is no credit to the bowler, and shakes whoever is left.
    striker, mood = F.confidence(view, s), F.rhythm(view, b)
    ball(view, s, n, b, out_rid=n)
    assert F.confidence(view, s) < striker and F.rhythm(view, b) == mood


def test_byes_tire_the_bowler_but_move_nobodys_mood():
    _, view, s, n, b = opened()
    before = F.confidence(view, s), F.rhythm(view, b)
    ball(view, s, n, b, 4, off_bat=False, cost=30)
    assert (F.confidence(view, s), F.rhythm(view, b)) == before
    assert F.stamina(view, b) == 95


def test_quicks_and_attacking_plans_cost_the_most():
    _, view, *_ = opened()
    quick, spin = (F.over_cost(view, kind, turn, "mixed")
                   for kind, turn in (("Fast", False), ("Off spin", True)))
    assert quick > F.over_cost(view, "Medium", False, "mixed") > spin
    assert F.over_cost(view, "Fast", False, "aggressive") > quick
    assert quick > F.over_cost(view, "Fast", False, "defensive")


def test_every_meter_moves_the_odds_the_right_way():
    _, view, s, n, b = opened()
    striker, bowler = {"roster_id": s}, {"roster_id": b}
    mt = view["mtest"]

    def wicket(**meters):
        mt.update({k: {str(rid): v} for k, (rid, v) in meters.items()})
        return R.multipliers(view, striker, bowler, False)["Wicket"]

    even = wicket(confidence=(s, 40), rhythm=(b, 50), stamina=(b, 100))
    assert wicket(confidence=(s, 5)) > even > wicket(confidence=(s, 95))
    wicket(confidence=(s, 40))
    assert wicket(rhythm=(b, 95)) > even > wicket(rhythm=(b, 5))
    wicket(rhythm=(b, 50))
    assert wicket(stamina=(b, 5)) < even


def test_meters_stay_between_0_and_100():
    _, view, s, n, b = opened()
    for runs in (6, 0):
        for _ in range(200):
            ball(view, s, n, b, runs, approach="ultra", beaten=not runs, cost=30)
            assert 0 <= F.confidence(view, s) <= 100 and 0 <= F.rhythm(view, b) <= 100
            assert 0 <= F.stamina(view, b) <= 100


def test_an_over_tires_the_bowler_and_rests_the_others():
    state, view, *_ = opened()
    first, second = cm.eligible_bowlers(view)[:2]
    M.play_over(state, first, "defensive", "balanced")
    tired = F.stamina(view, first["roster_id"])
    assert tired < 90 and F.change(view, "stamina", second["roster_id"]) == 0
    M.play_over(state, second, "defensive", "balanced")
    assert F.stamina(view, first["roster_id"]) > tired


@pytest.mark.parametrize("outcome", [
    {"type": "extra", "runs": 1, "is_extra": True, "extra_type": "Leg Bye", "batter_out": True},
    {"type": "wicket", "runs": 0, "batter_out": True, "wicket_type": "Bowled"},
    {"type": "wicket", "runs": 1, "batter_out": True, "wicket_type": "Run Out",
     "run_out_non_striker": True},
    {"type": "extra", "runs": 0, "is_extra": True, "extra_type": "Wide"}])
def test_an_over_survives_any_kind_of_ball(monkeypatch, outcome):
    state, view, *_ = opened("grand")
    seen, real = [], cm.calculate_outcome

    def fake(**kw):
        seen.append(1)
        return dict(outcome) if len(seen) == 1 else real(**kw)

    monkeypatch.setattr(cm, "calculate_outcome", fake)
    M.play_over(state, cm.eligible_bowlers(view)[0], "balanced", "balanced")
    assert view["current_over"] == 2 and len(seen) >= 6


def test_the_night_rests_bowlers_and_unsettles_batters():
    _, view, s, n, b = opened()
    view["mtest"]["stamina"] = {str(b): 40.0}
    view["mtest"]["confidence"].update({str(s): 90.0, str(n): 10.0})
    F.overnight(view)
    assert F.stamina(view, b) == 52
    assert F.confidence(view, s) < 90 and F.confidence(view, n) == 10


@pytest.mark.parametrize("enforce", [True, False])
def test_enforcing_the_follow_on_gives_the_attack_no_rest(enforce):
    state, view, *_ = opened()
    view["total_runs"], view["current_over"] = 80, 6
    M._close_innings(state)
    view = M.start_innings(state)
    b = str(cm.eligible_bowlers(view)[0]["roster_id"])
    view["mtest"]["stamina"][b] = 40.0
    view["total_runs"], view["current_over"] = 10, 6
    M._close_innings(state)
    assert state["next_action"] == M.A_FOLLOW_ON
    M.choose_follow_on(state, enforce)
    view = M.start_innings(state)
    if not enforce:                                 # they bat first, then bowl
        view["total_runs"], view["current_over"] = 5, 6
        M._close_innings(state)
        view = M.start_innings(state)
    assert F.stamina(view, b) == (40 if enforce else 70)


def test_a_match_saved_before_the_meters_plays_on():
    state, view, *_ = opened()
    state.pop("form", None)
    for key in ("confidence", "rhythm", "stamina", "form_was"):
        view["mtest"].pop(key, None)
    view["mtest"]["bowl_before"] = {}
    state = json.loads(json.dumps(state))
    while not M.is_completed(state):
        if state["next_action"] == M.A_FOLLOW_ON:
            M.choose_follow_on(state, True)
        elif state["view"] is None:
            M.start_innings(state)
        else:
            M.play_over(state, cm.eligible_bowlers(state["view"])[0], "rotate", "mixed")
    assert state["result"]


def test_the_cards_show_the_meters():
    from handlers import mtest_play as play
    state, view, s, n, b = opened()
    bowler = next(p for p in view["bowl_xi"] if p["roster_id"] == b)
    M.play_over(state, bowler, "aggressive", "aggressive")
    lines = play.form_lines(view, bowler=bowler)
    assert len(lines) == 3 and all("▰" in line for line in lines)
    assert f"🔋 {F.stamina(view, b):.0f}% {F.stamina_label(F.stamina(view, b))}" in lines[-1]
    assert any("▲" in line or "▼" in line for line in lines[:2])
    text, rows, _ = play.cp.bowler_prompt(
        view, lambda label, value: label, extra_prompt=play._extra_prompt(state, picking=True),
        tag_for=play._bowler_tag(view))
    assert all("🔋" in label for row in rows for label in row)
    assert "🎳" in text and lines[0].split(" ▰")[0] in text


def test_other_formats_keep_the_general_fatigue():
    rng = random.Random(1)
    xi = [make_xi(rng, 1, 83), make_xi(rng, 101, 83)]
    view = cm.build_cipl_state(match_id=1, overs=20, bat_user_id=1, bowl_user_id=2, bat_user_tg=1,
                               bowl_user_tg=2, bat_xi=xi[0], bowl_xi=xi[1], bat_team_name="A",
                               bowl_team_name="B", chat_id=1, pitch_type="Hard")
    bowler = cm.eligible_bowlers(view)[0]
    view["current_over"] = 5
    view["approach_log"] = [{"over": o, "bowler_rid": bowler["roster_id"]} for o in (1, 3)]
    assert cm.approach_context(view, bowler)["bowler_over_index"] == 3
    view["mtest"] = {"fmt": "grand", "balls_before": 0}
    assert cm.approach_context(view, bowler)["bowler_over_index"] == 1
