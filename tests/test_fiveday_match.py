"""The five-day Test engine: the clock, the cricket, the results, the captains."""

import json
import random
from collections import Counter
from types import SimpleNamespace

import pytest

from engine.sim import outcome
from engine.sim.models import Weather
from services import cipl_match as cm
from services import fiveday_captain as C
from services import fiveday_match as T
from services import fiveday_rules as D
from services import fiveday_story as story
from services import mtest_forecast
from services import mtest_form as F
from services import mtest_match as M

#: The two all-rounders and three bowlers, at 6 to 10 in the order.
STYLES = ("Right arm off break", "Left arm medium fast", "Right arm fast", "Right arm leg break",
          "Right arm fast medium")
DRY_SKY = Weather(cloud_cover=10, humidity=40, rain_chance=0, temperature_c=24, wind_kph=8)
WET_SKY = Weather(cloud_cover=95, humidity=90, rain_chance=100, temperature_c=16, wind_kph=8)


def xi(base, level=82):
    out = []
    for i in range(11):
        kind = ("Wicketkeeper" if i == 5 else "Batsman" if i < 6 else
                "All-rounder" if i < 8 else "Bowler")
        bat, bowl = (level, 35) if i < 6 else (level - 5, level - 4) if i < 8 else (42, level)
        out.append({"roster_id": base + i, "name": f"P{base + i}", "category": kind,
                    "rating": level, "bat_rating": bat - i % 3, "bowl_rating": bowl,
                    "bowl_style": STYLES[i - 6] if i > 5 else "", "bat_hand": "Right"})
    return out


def new(per_day=30, seed=1, *, sky=DRY_SKY, levels=(82, 82), **options):
    teams = [M.build_team(i + 1, i + 1, i + 1, name, xi(100 * (i + 1), levels[i]), code=name[:3].upper())
             for i, name in enumerate(("Alpha", "Bravo"))]
    options.setdefault("pitch_type", "Even")
    return T.build_state(1, D.key_for(per_day), teams, 1, rng_seed=seed, sky=sky,
                         day_night=options.pop("day_night", False), **options)


def opened(per_day=30, seed=1, **options):
    state = new(per_day, seed, **options)
    return state, T.start_innings(state)


def spell(state, tempo="steady", plan="balanced", new_ball=False, **options):
    T.set_field(state, C.suggest_bowlers(state), plan, new_ball)
    return T.play_spell(state, tempo, **options)


def give_innings(state, runs, wickets=10):
    """Close the innings in progress on a chosen score."""
    view = T.start_innings(state)
    view["total_runs"], view["total_wickets"] = runs, wickets
    T._end_innings(state, view)


def every_ball(monkeypatch, *results):
    """Script ``outcome.resolve``: these balls, then dots for ever."""
    balls = iter(results)
    monkeypatch.setattr(outcome, "resolve",
                        lambda *a, **k: next(balls, None) or outcome.BallResult("Dot"))


def wicket(kind="Bowled"):
    return outcome.BallResult("Wicket", wicket_type=kind)


# ── the clock ────────────────────────────────────────────────────────

@pytest.mark.parametrize("n", D.PACE)
def test_a_day_is_six_spells_and_adds_up(n):
    for day in range(1, D.DAYS):
        ends = D.marks(n, day)
        assert len(ends) == 6 and ends[-1] == n
        assert [ends[1], ends[3], ends[5]] == D.session_marks(n)
        sizes = [b - a for a, b in zip([0, *ends], ends)]
        assert max(sizes) - min(sizes) <= 1
    last = D.marks(n, D.DAYS)
    assert last[-1] == n and len(last) == 8            # the last evening is cut finer
    assert sorted(last) == last and len(set(last)) == 8


def test_every_break_has_its_name():
    assert [D.break_name(1, i) for i in range(6)] == [
        "Drinks", "Lunch", "Drinks", "Tea", "Drinks", "Stumps"]
    assert D.break_name(1, 3, night=True) == "Dinner"
    assert D.break_name(D.DAYS, 5) == "The last hour" and D.break_name(D.DAYS, 7) == "Stumps"


@pytest.mark.parametrize("n,due", [(30, 27), (40, 36), (50, 44), (60, 53), (90, 80)])
def test_the_new_ball_comes_after_the_same_share_of_a_day(n, due):
    assert D.new_ball_due(n) == due


def test_a_day_ends_at_stumps_and_the_next_begins_fresh(monkeypatch):
    every_ball(monkeypatch)
    state, view = opened()
    stops = []
    while state["clock"]["day"] == 1:
        stops.append(spell(state)["stop"])
    # Bowled all day by one side, 30 overs also bring the second new ball.
    assert stops == ["Drinks", "Lunch", "Drinks", "Tea", "Drinks", "new ball", "Stumps"]
    assert state["clock"] == {"day": 2, "pos": 0}
    assert state["days"][0]["day"] == 1 and view["current_over"] == 31
    assert [s["name"] for s in state["sessions"]] == ["Morning", "Afternoon", "Evening"]


def test_two_quick_wickets_bring_the_captains_back(monkeypatch):
    every_ball(monkeypatch, wicket(), wicket())
    state, _ = opened(60)
    report = spell(state)
    assert report["stop"] == "wickets" and len(report["overs"]) == 1
    assert T.spell_left(state) == 9 and not T.opening_of_spell(state)


def test_a_change_of_innings_costs_time_and_a_lone_over_is_not_played(monkeypatch):
    every_ball(monkeypatch, *[wicket()] * 10)
    state, _ = opened(30)
    state["clock"]["pos"] = 1
    report = spell(state)
    while state["innings_no"] == 1:
        report = spell(state)
    assert report["innings_end"] == "all out"
    # Two overs of cricket and one for the change leave one before Drinks: gone.
    assert state["clock"]["pos"] == 5 and state["archive"][0]["overs"] == "1.4"


# ── results ──────────────────────────────────────────────────────────

def test_a_side_that_runs_out_of_time_draws_even_with_its_last_over(monkeypatch):
    every_ball(monkeypatch)
    state = new()
    give_innings(state, 100), give_innings(state, 90), give_innings(state, 100)
    T.start_innings(state)
    state["clock"] = {"day": 5, "pos": 28}
    report = spell(state)
    assert report["innings_end"] == "time"
    assert state["result"]["kind"] == M.DRAW and len(state["archive"]) == 4


def test_time_saves_a_side_still_behind_after_following_on(monkeypatch):
    every_ball(monkeypatch)
    state = new()
    give_innings(state, 400), give_innings(state, 100)
    M.choose_follow_on(state, True)
    T.start_innings(state)
    state["clock"] = {"day": 5, "pos": 28}
    spell(state)
    assert state["result"]["kind"] == M.DRAW and state["result"]["winner"] is None


def test_level_scores_at_stumps_on_day_five_are_a_draw_not_a_tie(monkeypatch):
    every_ball(monkeypatch)
    state = new()
    give_innings(state, 100), give_innings(state, 90), give_innings(state, 100)
    view = T.start_innings(state)
    view["total_runs"] = view["target"] - 1
    state["clock"] = {"day": 5, "pos": 28}
    spell(state)
    assert state["result"]["kind"] == M.DRAW


def test_level_scores_all_out_are_a_tie(monkeypatch):
    every_ball(monkeypatch, wicket())
    state = new()
    give_innings(state, 100), give_innings(state, 90), give_innings(state, 100)
    view = T.start_innings(state)
    view.update(total_runs=view["target"] - 1, total_wickets=9, next_batsman_idx=11)
    spell(state)
    assert state["result"]["kind"] == M.TIE


def test_level_after_a_follow_on_still_needs_one_run():
    state = new()
    give_innings(state, 400), give_innings(state, 150)
    M.choose_follow_on(state, True)
    give_innings(state, 250)
    view = T.start_innings(state)
    assert state["innings_no"] == 4 and view["target"] == 1


def test_an_innings_win():
    state = new()
    give_innings(state, 400), give_innings(state, 150)
    assert state["next_action"] == M.A_FOLLOW_ON
    M.choose_follow_on(state, True)
    give_innings(state, 100)
    assert state["result"]["text"] == "Alpha win by an innings and 150 runs"


def test_the_target_ends_the_match_on_the_spot(monkeypatch):
    every_ball(monkeypatch, outcome.BallResult("Four", runs=4))
    state = new()
    give_innings(state, 100), give_innings(state, 99), give_innings(state, 2)
    T.start_innings(state)
    report = spell(state)
    assert report["innings_end"] == "won" and state["result"]["text"] == "Bravo win by 10 wickets"
    assert state["archive"][-1]["balls"] == 1


def test_a_draw_can_only_be_agreed_in_the_last_session():
    state, _ = opened()
    for clock, allowed in (({"day": 5, "pos": 19}, False), ({"day": 4, "pos": 29}, False),
                           ({"day": 5, "pos": 20}, True)):
        state["clock"] = clock
        assert T.can_shake(state) is allowed
    T.shake_hands(state)
    assert state["result"]["kind"] == M.DRAW
    with pytest.raises(ValueError):
        T.shake_hands(state)


@pytest.mark.parametrize("n", D.PACE)
def test_whole_matches_keep_an_honest_book(n):
    """Every run, wicket, ball and over of a few matches has to add up."""
    for seed in range(6):
        state = new(n, seed, sky=None)
        last = {}
        while not M.is_completed(state):
            view, before = state["view"], (state["innings_no"], (state["view"] or {}).get("last_bowler"))
            report = C.step(state)
            if report and report["overs"] and before[0] == report["innings"] and view:
                assert report["bowlers"][0] != before[1], "two overs running"
                assert len(report["overs"]) <= max(D.marks(n, 1)[0], n // 6 + 1)
            last = report or last
        for inn in state["archive"]:
            bat, bowl = inn["bat_stats"].values(), inn["bowl_stats"].values()
            assert sum(s["runs"] for s in bat) + inn["extras_total"] == inn["runs"]
            assert sum(s["balls"] for s in bowl) == inn["balls"]
            assert sum(inn["over_runs"]) == inn["runs"] and sum(inn["over_wkts"]) == inn["wickets"]
            assert len(inn["fow"]) == inn["wickets"] == sum(s["out"] for s in bat)
            assert sum(s["wickets"] for s in bowl) <= inn["wickets"] <= 10
            assert sum(p["runs"] for p in inn["partnership_history"]) == inn["runs"]
            assert all(s.get("dismissal") for s in bat if s["out"])
        bowled = sum(-(-inn["balls"] // 6) for inn in state["archive"])
        assert bowled + state["lost"] <= D.DAYS * n
        assert sum(s["overs"] for s in state["sessions"]) + state["session"]["overs"] == bowled
        assert state["result"]["text"]


def test_a_restart_at_any_moment_changes_nothing():
    whole, saved = new(40, 9, sky=None), new(40, 9, sky=None)
    list(C.play_out(whole))
    while not M.is_completed(saved):
        saved = json.loads(json.dumps(saved))
        if saved["view"] is not None and not C.should_declare(saved):
            T.set_field(saved, *C.field(saved))
            saved = json.loads(json.dumps(saved))      # between the two captains
            T.play_spell(saved, C.tempo(saved), night_watch=C.night_watch(saved))
        else:
            C.step(saved)
    assert json.dumps(saved, sort_keys=True) == json.dumps(whole, sort_keys=True)


# ── the field and the ball ───────────────────────────────────────────

def test_the_field_is_set_before_the_batting_side_answers():
    state, view = opened()
    with pytest.raises(ValueError):
        T.play_spell(state)
    pair = C.suggest_bowlers(state)
    for bad in ((pair[0], pair[0]), (pair[0], T._id(story.keeper(view))), (pair[0], "nobody")):
        with pytest.raises(ValueError):
            T.set_field(state, bad)
    with pytest.raises(ValueError):
        T.set_field(state, pair, "underarm")
    assert M.actor_idx(state) == 1
    T.set_field(state, pair, "attack")
    assert M.actor_idx(state) == 0
    with pytest.raises(ValueError):
        T.play_spell(state, "reverse sweep everything")
    T.play_spell(state, "steady")
    assert M.actor_idx(state) == 1 and view["field"] is None


def test_the_new_ball_is_offered_once_and_taken_when_asked(monkeypatch):
    every_ball(monkeypatch)
    state, view = opened(30)
    offers = 0
    while view["current_over"] < 40:
        report = spell(state)
        offers += report["stop"] == "new ball"
    assert offers == 1 and view["ball"]["number"] == 1 and T.new_ball_due(view)
    report = spell(state, new_ball=True)
    assert view["ball"]["number"] == 2 and not T.new_ball_due(view)
    assert report["events"][0]["text"] == "The new ball is taken"
    assert T.ball_overs(view) == len(report["overs"])


def test_the_new_ball_cannot_be_taken_early():
    state, view = opened()
    spell(state, new_ball=True)
    assert view["ball"]["number"] == 1


def test_a_no_ball_gives_no_free_hit_in_a_test(monkeypatch):
    seen, balls = [], iter([outcome.BallResult("Extras", extra_type="No Ball", extra_runs=1, legal=False)])

    def resolve(*args, **kwargs):
        seen.append(kwargs.get("free_hit", False))
        return next(balls, None) or outcome.BallResult("Dot")

    monkeypatch.setattr(outcome, "resolve", resolve)
    state, view = opened()
    spell(state)
    assert not any(seen) and view["extras_total"] == 1


def test_extras_and_the_strike(monkeypatch):
    ball = outcome.BallResult
    every_ball(monkeypatch,
               ball("Extras", extra_type="Wide", extra_runs=2, legal=False),            # they ran one
               ball("Extras", runs=1, extra_type="No Ball", extra_runs=1, legal=False),  # and back
               ball("Extras", extra_type="Leg Bye", extra_runs=1),
               ball("Three", runs=3))
    state, view = opened()
    first, second = (T._id(p) for p in view["batting_order"][:2])
    T.set_field(state, C.suggest_bowlers(state))
    bowler = view["field"]["bowlers"][0]
    T.play_spell(state)
    bat, bowl = view["bat_stats"], view["bowl_stats"][bowler]
    assert view["total_runs"] == 8 and view["extras_total"] == 4
    assert bat[second]["runs"] + bat[first]["runs"] == 4
    assert bowl["runs"] == 7, "leg byes are not the bowler's fault"


def test_fielders_stand_where_they_should():
    state, view = opened()
    rng, gloves = T.SimRng(3), T._id(story.keeper(view))
    for rid, spin in ((T._id(view["bowl_xi"][8]), False), (T._id(view["bowl_xi"][6]), True)):
        for plan in D.PLANS:
            for tempo in D.TEMPOS:
                for _ in range(60):
                    post, who = story.catch(view, rid, spin, plan, tempo, rng)
                    assert (T._id(who) == rid) == (post == "bowler")
                    assert (T._id(who) == gloves) == (post == "keeper")
                    assert 0 < story.drop_chance(post, who) < 0.5


def test_big_hitting_finds_the_deep_and_blocking_finds_the_close_catchers():
    state, view = opened()
    rid = T._id(view["bowl_xi"][8])
    deep = {}
    for tempo in D.TEMPOS:
        rng = T.SimRng("deep")
        posts = Counter(story.catch(view, rid, False, "balanced", tempo, rng)[0] for _ in range(1500))
        deep[tempo] = sum(posts[p] for p in story._DEEP) / 1500
    assert deep["dig"] < deep["steady"] < deep["positive"] < deep["attack"]


def test_reviews_run_out():
    state, view = opened()
    view["reviews"] = 0
    x, rng = T.setting(state), T.SimRng(1)
    rid = T._id(view["bowl_xi"][8])
    report = T._open_report(state, [rid], "balanced", "steady")
    fs = T.factors.compose(T.conditions(state, x), T.BallState(**view["ball"]), x.cfg, bowler=x.bowl[rid])
    for _ in range(80):
        out = T._dismissal(state, x, wicket("LBW"), rid, "balanced", "steady", fs, rng, "0.1", report)
        assert out and out["credit"]
    assert not report["events"] and view["reviews"] == 0


# ── choices matter ───────────────────────────────────────────────────

def _odds(state, plan, tempo, batter=0):
    x, view = T.setting(state), state["view"]
    bowler = x.bowl[T._id(view["bowl_xi"][8])]
    fs = T.factors.compose(T.conditions(state, x), T.BallState(**view["ball"]), x.cfg, bowler=bowler)
    return T.odds(x, fs, x.bat[T._id(view["batting_order"][batter])], bowler, plan, tempo)[0]


def test_tempo_and_plan_push_the_odds_the_way_they_say():
    state, _ = opened()
    by_tempo = [_odds(state, "balanced", t) for t in D.TEMPOS]
    for bucket in ("Wicket", "Four", "Six"):
        assert [o[bucket] for o in by_tempo] == sorted(o[bucket] for o in by_tempo)
    attack, balanced, contain = (_odds(state, p, "steady") for p in ("attack", "balanced", "contain"))
    assert attack["Wicket"] > balanced["Wicket"] > contain["Wicket"]
    assert attack["Four"] > balanced["Four"] > contain["Four"]
    # Swinging at a field on the rope is worse than at one in the slips.
    risk = lambda plan: _odds(state, plan, "attack")["Wicket"] / _odds(state, plan, "steady")["Wicket"]
    assert risk("contain") > risk("attack")


def test_confidence_decides_what_a_choice_is_worth():
    """Attack with a settled pair, dig in with a nervy one, and field to match."""
    state, view = opened()
    x = T.setting(state)
    bowler, batter = x.bowl[T._id(view["bowl_xi"][8])], x.bat[T._id(view["batting_order"][0])]
    fs = T.factors.compose(T.conditions(state, x), T.BallState(**view["ball"]), x.cfg, bowler=bowler)
    wickets = lambda plan, tempo, calm: T.odds(x, fs, batter, bowler, plan, tempo, calm)[0]["Wicket"]
    cost = lambda plan, tempo, calm: wickets(plan, tempo, calm) / wickets("balanced", "steady", calm)
    assert 1 < cost("balanced", "attack", 85) < cost("balanced", "attack", 45) < cost("balanced", "attack", 15)
    assert cost("balanced", "dig", 15) < cost("balanced", "dig", 45) < cost("balanced", "dig", 85) < 1
    assert cost("attack", "steady", 15) > cost("attack", "steady", 85) > 1
    assert cost("contain", "steady", 15) < cost("contain", "steady", 85) < 1


@pytest.mark.parametrize("pitch,low,high", [("Dusty", 1.3, 3.0), ("Dry", 1.1, 2.5), ("Even", 0.8, 1.3),
                                            ("Flat", 0.8, 1.3), ("Green", 0.3, 0.8)])
def test_no_pitch_makes_one_kind_of_bowler_unplayable(pitch, low, high):
    """Spin rules a dust bowl and pace a green top, but never by six to one."""
    for day in (1, 3, 5):
        state, view = opened(90, pitch_type=pitch)
        state["clock"], view["ball"]["overs_old"] = {"day": day, "pos": 15}, 30
        for player in view["bowl_xi"]:
            player["bowl_rating"] = 82
        scores = C.bowler_scores(state)
        spin = scores[T._id(view["bowl_xi"][6])]
        pace = (scores[T._id(view["bowl_xi"][7])] + scores[T._id(view["bowl_xi"][8])]) / 2
        assert low <= spin / pace <= high, (pitch, day, spin / pace)


def test_a_bowler_bowled_into_the_ground_is_no_use():
    state, view = opened()
    rid = T._id(view["bowl_xi"][8])
    sid = T._id(view["batting_order"][0])

    def chance(legs):
        view["mtest"]["stamina"] = {rid: legs}
        return T._with_form(view, dict.fromkeys(T.D.base_odds(30), 1.0), sid, rid)["Wicket"]

    assert chance(100) == chance(70) > chance(45) > chance(20) > chance(5) > 0
    assert chance(5) < 0.55 * chance(100)


def test_captains_rest_a_lone_spinner_even_on_a_dust_bowl():
    rested, legs = 0, []
    for seed in range(4):
        state = new(90, seed, pitch_type="Dusty")
        for team in state["teams"]:
            team["xi"][9]["bowl_style"] = "Right arm medium"       # one spinner left
        while not M.is_completed(state):
            view = state["view"]
            before = view and F.stamina(view, T._id(view["bowl_xi"][6]))
            report = C.step(state)
            if report and report["overs"]:
                bowled = T._id(view["bowl_xi"][6]) in report["bowlers"]
                rested += not bowled
                legs += [before] * bowled
    assert rested > 3 and min(legs) > 12 and len(legs) > 60


def test_bouncers_are_for_the_tail():
    state, _ = opened()
    gain = lambda i: _odds(state, "bouncers", "steady", i)["Wicket"] / _odds(state, "balanced", "steady", i)["Wicket"]
    assert gain(10) > gain(0) > 1


def test_a_spell_costs_a_quick_more_than_a_spinner_and_nights_give_some_back(monkeypatch):
    every_ball(monkeypatch)
    state, view = opened(60)
    quick, spinner = T._id(view["bowl_xi"][8]), T._id(view["bowl_xi"][6])
    assert not T.is_spin(view["bowl_xi"][8]) and T.is_spin(view["bowl_xi"][6])
    T.set_field(state, (quick, spinner))
    T.play_spell(state)
    legs = {rid: F.stamina(view, rid) for rid in (quick, spinner)}
    assert legs[quick] < legs[spinner] < 100
    T.set_field(state, (quick, spinner), "bouncers")
    T.play_spell(state)
    tired = F.stamina(view, quick)
    assert 100 - tired > 2 * (100 - legs[quick])
    while state["clock"]["day"] == 1:
        T.set_field(state, [T._id(p) for p in T.bowling_options(view) if T._id(p) not in (quick, spinner)][:2])
        T.play_spell(state)
    assert tired < F.stamina(view, quick) < 100


def test_an_attack_that_enforces_gets_no_rest():
    state = new()
    give_innings(state, 400)
    view = T.start_innings(state)
    legs = {T._id(p): 40.0 for p in T.bowling_options(view)}
    view["mtest"]["stamina"] = dict(legs)
    view.update(total_runs=100, total_wickets=10, current_over=30)
    T._end_innings(state, view)
    again = json.loads(json.dumps(state))
    M.choose_follow_on(again, True)
    assert T.start_innings(again)["mtest"]["stamina"] == legs
    M.choose_follow_on(state, False)
    batting = T.start_innings(state)
    batting.update(total_runs=150, total_wickets=10, current_over=35)
    T._end_innings(state, batting)
    assert min(T.start_innings(state)["mtest"]["stamina"].values()) > 70


# ── declaring, the nightwatchman, the weather ────────────────────────

def test_a_declaration_closes_the_innings_and_costs_the_changeover():
    state, view = opened(60)
    with pytest.raises(ValueError):
        T.declare(state)                                # not before a ball is bowled
    spell(state)
    before = state["clock"]["pos"]
    report = T.declare(state)
    assert report["innings_end"] == "declared" and state["declared"] == [1]
    assert state["archive"][0]["declared"] and state["clock"]["pos"] >= before + 2
    assert state["next_action"] == M.A_BREAK


def test_nobody_declares_the_third_innings_while_behind(monkeypatch):
    every_ball(monkeypatch)
    state = new()
    give_innings(state, 200), give_innings(state, 290)
    view = T.start_innings(state)
    spell(state)
    with pytest.raises(ValueError, match="still trail by 90"):
        T.declare(state)
    view["total_runs"] = 90
    assert T.can_declare(state)


def test_the_last_innings_cannot_be_declared(monkeypatch):
    every_ball(monkeypatch)
    state = new()
    give_innings(state, 100), give_innings(state, 90), give_innings(state, 100)
    T.start_innings(state)
    spell(state)
    assert not T.can_declare(state)


def test_a_nightwatchman_protects_the_next_batter_once_an_evening(monkeypatch):
    every_ball(monkeypatch, *[outcome.BallResult("Dot")] * 2, wicket(), outcome.BallResult("Dot"), wicket())
    state, view = opened(60)
    state["clock"]["pos"] = 50
    assert T.last_spell_of_day(state) and C.night_watch(state)
    team = [p["name"] for p in state["teams"][0]["xi"]]
    protected = view["batting_order"][2]
    report = spell(state, night_watch=True)
    names = [p["name"] for p in view["batting_order"]]
    assert [e["k"] for e in report["events"]].count("night") == 1
    assert float(view["batting_order"][2]["bat_rating"]) < D.NIGHTWATCH_BELOW
    assert view["batting_order"][3] is protected and sorted(names) == sorted(team)
    assert [p["name"] for p in state["teams"][0]["xi"]] == team, "next innings bats as picked"


def test_rain_takes_overs_and_a_dry_forecast_takes_none():
    wet = [new(40, s, sky=WET_SKY) for s in range(12)]
    dry = [new(40, s) for s in range(12)]
    for state in (*wet, *dry):
        for report in C.play_out(state):
            for stop in report["lost"]:
                assert 0 < stop["overs"] <= 40 and stop["kind"] in ("rain", "light")
                assert story.lost_line(stop).split(" ", 1)[1].startswith(("Rain", "Bad light"))
    assert all(s["lost"] == 0 for s in dry)
    assert sum(s["lost"] > 0 for s in wet) >= 9
    drawn = lambda group: sum(s["result"]["kind"] == M.DRAW for s in group)
    assert drawn(wet) >= drawn(dry)


def test_a_green_top_loses_its_grass_and_a_dust_bowl_gets_worse():
    assert [D.grass("Green", d) for d in (1, 2, 3, 5)] == ["Heavy", "Medium", "Little", "Little"]
    assert D.grass("Dry", 1) is None
    assert D.surface("Green", 1, spin=False) > D.surface("Green", 5, spin=False) > 0
    state, view = opened(pitch_type="Dusty")
    spinner, first = T._id(view["bowl_xi"][6]), None
    turn = []
    for day in (1, 3, 5):
        state["clock"] = {"day": day, "pos": 12}
        x = T.setting(state)
        turn.append(T.factors.compose(T.conditions(state, x), T.BallState(**view["ball"]), x.cfg,
                                      bowler=x.bowl[spinner])["spin"])
    assert turn == sorted(turn) and turn[-1] > turn[0]


# ── the captains ─────────────────────────────────────────────────────

def test_a_captain_shuts_up_shop_when_the_target_is_out_of_reach():
    state = new()
    give_innings(state, 300), give_innings(state, 250), give_innings(state, 250)
    view = T.start_innings(state)
    state["clock"] = {"day": 5, "pos": 12}
    assert C.tempo(state) == "dig"
    view["target"] = 40
    state["archive"][2]["runs"] = -10                  # target 41: a stroll
    assert C.tempo(state) == "steady"


def test_a_captain_declares_on_a_safe_lead_with_time_to_win():
    state = new()
    give_innings(state, 250), give_innings(state, 170)
    view = T.start_innings(state)
    state["clock"] = {"day": 4, "pos": 0}
    view.update(total_runs=20, current_over=9)
    assert not C.should_declare(state)
    view["total_runs"] = 220
    assert C.should_declare(state)
    state["clock"] = {"day": 5, "pos": 20}             # no time left to bowl them out
    assert not C.should_declare(state)


def test_captains_only_make_legal_choices():
    """A few hundred spells on every surface, checked by the engine itself."""
    seen = Counter()
    for seed, pitch in enumerate(D.SURFACE):
        state = new(30, seed, sky=None, pitch_type=pitch)
        for report in C.play_out(state):
            seen.update((report["plan"], report["tempo"]))
        assert M.is_completed(state)
    assert {"attack", "balanced", "contain", "steady", "positive"} <= set(seen)


def test_resting_a_tired_bowler_is_suggested():
    state, view = opened()
    best = C.suggest_bowlers(state)
    view["mtest"]["stamina"] = {best[0]: 5.0}
    assert best[0] not in C.suggest_bowlers(state)


def test_even_on_a_turner_a_spinner_cannot_bowl_one_end_all_match():
    """One end is half the overs. The best spinner should get close to it only now and then."""
    shares = []
    for seed in range(24):
        state = new(40, seed, sky=None, pitch_type="Dusty")
        list(C.play_out(state))
        shares += [max(b.get("balls", 0) for b in inn["bowl_stats"].values()) / inn["balls"]
                   for inn in state["archive"] if inn["balls"] >= 24 * 6]
    owned = sum(share > 0.44 for share in shares) / len(shares)
    assert len(shares) > 40 and owned < 0.35, (len(shares), owned)
    assert sum(shares) / len(shares) > 0.33            # but he is still the main man


# ── the win / draw / loss bar ────────────────────────────────────────

def stand_at(closed, day, pos, runs, wickets, per_day=40, **options):
    """A match with these innings done and this one going, at that point of the clock."""
    state = new(per_day, **options)
    for total in closed:
        if state["next_action"] == M.A_FOLLOW_ON:
            M.choose_follow_on(state, False)
        give_innings(state, total)
    if state["next_action"] == M.A_FOLLOW_ON:
        M.choose_follow_on(state, False)
    view = T.start_innings(state)
    view.update(total_runs=runs, total_wickets=wickets)
    state["clock"] = {"day": day, "pos": pos}
    return state


@pytest.mark.parametrize("n", D.PER_DAY)
def test_the_bar_adds_up_all_match_long(n):
    state = new(n, seed=n, sky=None)
    seen = set()
    while not M.is_completed(state):
        bar = mtest_forecast.forecast(state)
        if state["view"] is None:
            assert bar is None
        else:
            seen.add(state["innings_no"])
            assert sum(bar.values()) == 100 and min(bar.values()) >= 0
        C.step(state)
    assert mtest_forecast.forecast(state) is None
    assert seen == set(range(1, len(state["archive"]) + 1))


@pytest.mark.parametrize("n", D.PER_DAY)
def test_the_bar_knows_a_match_that_is_as_good_as_over(n):
    def bar(closed, day, left, runs, wickets):
        return mtest_forecast.forecast(stand_at(closed, day, n - left, runs, wickets, n))
    out_of_time = bar([200, 200, 149], 5, 1, 0, 2)
    assert out_of_time["bat"] == 0 and out_of_time["draw"] >= 97
    assert bar([200, 200, 149], 5, 20, 140, 0)["bat"] >= 95
    assert bar([200, 200, 199], 5, 25, 0, 9)["bowl"] >= 75
    # Ten and eleven at the crease, 60 short, two overs to survive. Played out they
    # last 61% of the time at 40 overs a day and 73% at 60.
    last_pair = stand_at([230, 215, 190], 5, n - 2, 146, 9, n)
    last_pair["view"].update(striker_idx=9, non_striker_idx=10, next_batsman_idx=11)
    assert 45 <= mtest_forecast.forecast(last_pair)["draw"] <= 85


@pytest.mark.parametrize("n", D.PER_DAY)
def test_the_bar_knows_how_few_runs_a_tail_has_in_it(n):
    """A day to go, a top-order batter with the tail, a few runs wanted. Next to each
    line: how often they got there in 300 matches played out from that position."""
    def chasing(short, down):
        state = stand_at([230, 215, 190], 5, 0, 206 - short, down, n)
        state["view"].update(striker_idx=3, non_striker_idx=down + 1, next_batsman_idx=down + 2)
        return mtest_forecast.forecast(state)["bat"]
    a_few, plenty = round(0.02 * 10 * D.PACE[n]["par"]), round(0.09 * 10 * D.PACE[n]["par"])
    assert chasing(a_few, 7) >= 93                         # 95 to 99%
    assert 82 <= chasing(a_few, 8) <= 94                   # 89 to 94%
    assert 57 <= chasing(a_few, 9) <= 77                   # 70 to 74%
    assert 42 <= chasing(plenty, 8) <= 56                  # 49 to 52%
    assert 13 <= chasing(plenty, 9) <= 25                  # 20 to 22%


def test_rain_on_the_way_makes_a_draw_likelier():
    dry = stand_at([200, 200], 3, 0, 80, 3)
    wet = json.loads(json.dumps(dry))
    for sky in wet["sky"][3:]:
        sky["rain_chance"] = 90
    assert mtest_forecast.forecast(wet)["draw"] > mtest_forecast.forecast(dry)["draw"]


# ── how it is told ───────────────────────────────────────────────────

def test_a_draw_says_how_close_it_was():
    def drawn(closed, runs, wickets):
        state = stand_at(closed, 5, 39, runs, wickets)
        T._time_up(state)
        return story.finish_line(state)
    chase = [200, 200, 149]
    assert drawn(chase, 100, 9) == "Nine down, and BRA's last pair hold out, 50 short"
    assert drawn(chase, 100, 7) == "BRA hang on with 3 wickets left, 50 short"
    assert drawn(chase, 100, 2) == "BRA finish 50 short with 8 wickets left"
    assert drawn([300, 200], 20, 4) == "ALP were 120 ahead when time ran out"
    assert drawn([300], 180, 4) == "BRA were 120 behind when time ran out"
    assert drawn([300], 300, 4) == "Scores were level when time ran out"


def test_shaking_hands_is_part_of_the_story():
    state = stand_at([200, 200, 149], 5, 34, 50, 4)
    T.shake_hands(state)
    assert story.finish_line(state) == (
        "BRA finish 100 short with 6 wickets left. Hands shaken with 6 overs to go")


def test_a_win_says_what_kind_it_was():
    def won(closed, runs, wickets, day=5, pos=20, follow_on=False):
        state = stand_at(closed, day, pos, runs, wickets)
        state["follow_on"] = follow_on
        T._end_innings(state, state["view"])
        return story.finish_line(state)
    chase = [200, 200, 149]
    assert won(chase, 150, 9) == "It does not get closer than that"          # by one wicket
    assert won(chase, 145, 10) == "It does not get closer than that"         # by four runs
    assert won(chase, 150, 3, pos=38) == "Won with 2 overs left in the match"
    assert won(chase, 150, 3, pos=40) == "Won in the last over of the match"
    assert won(chase, 150, 3, day=4) == "Won on day 4, with 60 overs to spare"
    assert won(chase, 150, 3, day=3) == "All over inside three days"
    level = stand_at(chase, 5, 20, 149, 10)
    T._end_innings(level, level["view"])
    assert story.finish_line(level) == "Four innings, five days, and nothing between them"


def test_winning_after_following_on_is_never_missed():
    state = new(40)
    give_innings(state, 400)
    give_innings(state, 200)
    M.choose_follow_on(state, True)
    give_innings(state, 350)
    view = T.start_innings(state)
    view.update(total_runs=50, total_wickets=10)
    T._end_innings(state, view)
    assert state["result"]["winner"] == 1
    assert "followed on, and won" in story.finish_line(state)


def test_a_forfeit_has_no_finish():
    state, _view = opened()
    M.forfeit(state, 0)
    assert story.finish_line(state) == ""


def test_the_day_goes_to_whoever_won_more_of_it():
    state = new()
    def day(*winners):
        state["sessions"] = [{"day": 1, "winner": w if w != "rain" else None, "washed": w == "rain"}
                             for w in winners] + [{"day": 2, "winner": 1, "washed": False}]
        return story.day_line(state, 1)
    assert day(0, 0, 1) == "ALP's day, 2 sessions to 1"
    assert day(1, None, "rain") == "BRA's day, 1 session to 0"
    assert day(0, 1, None) == day(None, None, None) == "An even day"
    assert day("rain", "rain", "rain") == "The weather won the day"


def test_not_out_batters_are_named_once_they_have_faced_a_ball():
    state, view = opened()
    assert story.not_out(view) == ""
    spell(state, "dig", "contain")
    pair = [view["batting_order"][view[k]] for k in ("striker_idx", "non_striker_idx")]
    for player in pair:
        assert f"{player['name']} {view['bat_stats'][str(player['roster_id'])]['runs']}*" in story.not_out(view)


def test_the_ball_moves_the_way_the_wicket_needs():
    """An outswinger finds the edge. It takes an inswinger to hit the pads."""
    class Movement(dict):
        reverse = False
    quick = SimpleNamespace(is_spin=False, pace=80)
    fast = SimpleNamespace(is_spin=False, pace=90)
    hooping, reverse = Movement(swing=1.6, seam=1), Movement(swing=1, seam=1)
    reverse.reverse = True
    seaming, plain = Movement(swing=1, seam=1.5), Movement(swing=1, seam=1)
    leaving = ("outswing", "away", "outside off", "climbed")
    coming_in = ("inswing", "back in", "back off", "reversed in", "full", "low")
    rng = T.SimRng(8)
    for fs, bowler in ((hooping, quick), (reverse, quick), (seaming, quick), (plain, fast), (plain, quick)):
        inward = {story.wicket_words(rng, kind, None, fs, bowler).lower()
                  for kind in ("Bowled", "LBW") for _ in range(120)}
        edged = {story.wicket_words(rng, "Caught", post, fs, bowler).lower()
                 for post in ("keeper", "second slip") for _ in range(120)}
        assert not [w for w in inward if any(sign in w for sign in leaving)]
        assert not [w for w in edged if any(sign in w for sign in coming_in)]
        assert any(sign in w for w in inward for sign in coming_in)
        assert any(sign in w for w in edged for sign in leaving)


@pytest.mark.parametrize("tempo, share", (("dig", D.NO_QUICK_SINGLE), ("steady", 0)))
def test_a_side_digging_in_is_rarely_run_out(monkeypatch, tempo, share):
    monkeypatch.setattr(outcome, "resolve", lambda *a, **k: wicket("Run Out"))
    hows = []
    for seed in range(120):
        state, view = opened(seed=seed)
        spell(state, tempo)
        hows += [s["dismissal"] for s in view["bat_stats"].values() if s.get("out")]
    run_out = sum(how.startswith("run out") for how in hows)
    assert len(hows) >= 240 and run_out + sum(how.startswith("b ") for how in hows) == len(hows)
    assert run_out / len(hows) == pytest.approx(1 - share, abs=0.07)


def said(state, view, overs, runs, *events, down=0, end=None):
    """The headline for a spell of ``overs`` overs, with these events."""
    view["total_wickets"] = down
    wickets = sum(e["k"] == "wicket" for e in events)
    return story.headline(state, view, {
        "bat": 0, "overs": [None] * overs, "runs": runs, "wickets": wickets, "events": list(events),
        "innings_end": end})


def test_the_headline_is_the_biggest_thing_that_happened():
    state, view = opened()
    who = view["batting_order"][3]
    out = lambda runs: story.event(view, "wicket", "gone", "9.1", T._id(who), runs)
    five = story.event(view, "five", "FIVE-FOR for P208, 5 for 40", "9.1")
    hundred = story.event(view, "hundred", "HUNDRED for P103, 101 from 190 balls", "9.1")
    view["total_runs"] = 142
    assert said(state, view, 5, 9, out(4), down=10, end="all out") == "ALP are bowled out for 142"
    view["total_runs"] = 73
    assert said(state, view, 5, 9, five, down=10, end="all out") == "ALP are skittled for 73"
    assert [said(state, view, 5, 9, down=n, end="won") for n in (2, 5, 9)] == [
        "ALP stroll home", "ALP get home", "ALP scramble home"]
    assert said(state, view, 5, 9, out(4), five, down=7) == "FIVE-FOR for P208"
    assert said(state, view, 5, 9, out(4), five, hundred, down=7) == "HUNDRED for P103"
    assert said(state, view, 5, 9, out(71), down=4) == f"The big one! {who['name']} is out for 71"
    assert said(state, view, 5, 9, out(3), out(50), down=4) == f"Two wickets, {who['name']} among them"
    assert "last pair" in said(state, view, 5, 9, down=9)
    assert said(state, view, 0, 0) == "No play"
    assert said(state, view, 0, 0, end="declared") == "ALP declare"


def test_the_same_kind_of_spell_is_not_told_the_same_way_twice_running():
    state, view = opened()
    out = lambda: story.event(view, "wicket", "gone", "9.1", "x", 4)
    for overs, wickets in ((5, 1), (2, 2), (5, 2)):
        told = [said(state, view, overs, 6, *(out() for _ in range(wickets)), down=down)
                for down in range(wickets, 10, wickets)]
        assert all(a != b for a, b in zip(told, told[1:])), told
    for runs in (0, 10, 16, 40):
        told = []
        for end in D.marks(30, 2):
            state["clock"] = {"day": 2, "pos": end}
            told.append(said(state, view, 5, runs, down=3))
        assert all(a != b for a, b in zip(told, told[1:])), told
    assert "quick" in " ".join(story._SAID["quick"]) and "quick" not in " ".join(story._SAID["two"])
