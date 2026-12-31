"""The World Tour match and its rewards, with no database and no Telegram."""
import json
from pathlib import Path
import random

import pytest

from services.world_tour import daily, game as G, rewards as W, teams as T
from services.world_tour.game import RuleError


def own(level=88):
    return T.build_xi(T.BY_ID["t20-aus21"], base_id=1, target=level)


def begin(stage_id, seed=1, level=0, choice="bat", mine=88):
    rng = random.Random(seed)
    g = G.new_match(T.BY_ID[stage_id], level, "Riders", own(mine), rng)
    G.play(g, "toss.heads", rng)
    if G.turn(g) == "choose":
        G.play(g, f"elect.{choice}", rng)
    return g


def finish(g, pace):
    for _ in range(900):
        if G.turn(g) == "done":
            return g
        if G.turn(g) == "follow_on":
            G.play(g, "follow.yes")
            continue
        if g["pace"] != pace and G.turn(g) in ("bat", "bowl"):
            G.play(g, f"pace.{pace}")
        G.play(g, "coach")
        json.dumps(g)
    pytest.fail("the match does not end")


def test_every_side_is_a_legal_eleven():
    grounds = Path("data/stadiums.json").read_text(encoding="utf-8")
    assert [len(T.ladder(f)) for f in T.FORMATS] == [10, 8, 7]
    for stage in T.STAGES:
        xi = T.build_xi(stage)
        assert len({p["name"] for p in xi}) == 11, stage.id
        assert sum(p["category"] == "Wicket Keeper" for p in xi) == 1, stage.id
        assert sum(p["category"] in ("Bowler", "All-rounder") for p in xi) >= 5, stage.id
        assert f'"{stage.ground}"' in grounds, stage.id
        assert all(T.goal_text(goal) for goal in stage.stars)
        assert max(p["rating"] for p in T.build_xi(stage, T.MAX_LEVEL)) <= 99


def test_a_ladder_only_gets_harder():
    for fmt in T.FORMATS:
        levels = [s.level for s in T.ladder(fmt)]
        assert levels == sorted(levels) and T.ladder(fmt)[-1].boss


@pytest.mark.parametrize("stage,pace", [("t20-ned09", "1"), ("t20-ind24", "w"),
                                        ("odi-pak92", "5"), ("test-zim98", "d")])
def test_a_match_ends_and_its_record_adds_up(stage, pace):
    g = finish(begin(stage), pace)
    seen, res = G.facts(g), g["result"]
    main = [i for i in g["innings"] if not i["super"]]
    assert seen["mine"] == sum(i["runs"] for i in main if i["mine"])
    assert sum(p["wickets"] for p in seen["bowl"]) <= sum(i["wickets"] for i in main if not i["mine"])
    assert res["outcome"] in ("won", "lost", "drawn") and res["text"]
    assert G.stars(g)[0] == (res["outcome"] == "won")
    assert "live" not in g and len(json.dumps(g)) < 60_000
    with pytest.raises(RuleError):
        G.play(g, "coach")


def test_five_overs_a_tap_stops_at_two_wickets():
    for seed in range(6):
        g = begin("t20-ind24", seed)
        G.play(g, "pace.5")
        before = g["live"]["innings"]
        G.play(g, "bat.ultra" if G.turn(g) == "bat" else "bowl.aggressive")
        assert 1 <= len(g["last"]) <= 5
        if g["live"]["innings"] == before and len(g["last"]) < 5:
            assert sum(o["wickets"] for o in g["last"]) >= 2


def test_ball_by_ball_is_one_over_and_keeps_its_bowler():
    g = next(g for g in (begin("t20-ned09", s, choice="bowl") for s in range(20))
             if G.turn(g) == "bowl")
    G.play(g, "pace.b")
    name = g["live"]["current_bowler"]["name"]
    for n in range(1, 4):
        G.play(g, "bowl.balanced")
        assert len(g["last"][0]["balls"]) == n and g["last"][0]["going"]
        g = json.loads(json.dumps(g))
    with pytest.raises(RuleError, match="finish"):
        G.play(g, "bowler.1")
    G.play(g, "pace.1")                     # and the rest of it in one go
    G.play(g, "bowl.balanced")
    assert g["last"][0]["bowler"] == name and not g["last"][0]["going"]
    assert g["live"]["current_over"] == 2 or G.turn(g) == "bat"


@pytest.mark.parametrize("stage", ["t20-ind07", "test-ind21"])
def test_the_star_tracker_follows_the_match(stage):
    g = begin(stage)
    while G.turn(g) != "done":
        seen = G.facts_now(g)
        marks = [T.goal_now(goal, seen) for goal in T.BY_ID[stage].stars]
        assert all(mark in "★☆✖" and text for mark, text in marks)
        G.play(g, "follow.yes" if G.turn(g) == "follow_on" else "coach")
    end = G.facts(g)
    assert end["sixes"] >= seen["sixes"] and end["mine"] >= seen["mine"]
    for goal, (mark, _) in zip(T.BY_ID[stage].stars, marks):
        if mark == "✖":                     # out of reach is never won after all
            assert not T.goal_met(goal, end)


def test_the_chance_in_a_chase_does_not_hang_on_who_holds_the_ball():
    g = begin("t20-ind07", 7)
    while g["live"]["innings"] == 1:
        G.play(g, "coach")
    s = g["live"]
    s["target"] = 170
    seen = set()
    for bowler in G.bowlers(g):
        s["current_bowler"] = bowler
        seen.add(G.my_chance(s))
    assert max(seen) - min(seen) <= 3


def test_a_wrong_button_changes_nothing():
    g = begin("t20-ned09")
    was = json.dumps(g)
    for move in ("toss.heads", "elect.bat", "bat.nonsense", "bowl.nonsense", "bowler.99",
                 "bowler.x", "declare", "pace.d", "", "follow.yes",
                 "bowl.balanced" if G.turn(g) == "bat" else "bat.balanced"):
        with pytest.raises(RuleError):
            G.play(g, move)
    assert json.dumps(g) == was


def test_you_choose_the_bowler_and_he_bowls():
    g = next(g for g in (begin("t20-ned09", s, choice="bowl") for s in range(20))
             if G.turn(g) == "bowl")
    pick = G.bowlers(g)[2]["name"]
    G.play(g, "bowler.2")
    G.play(g, "bowl.balanced")
    assert g["last"][0]["bowler"] == pick


def test_a_tie_goes_to_a_super_over_and_somebody_wins():
    g = begin("t20-ned09", 3)
    while g["live"]["innings"] == 1:
        G.play(g, "coach")
    s = g["live"]                           # one short of the target and all out
    s["target"], s["inn1_runs"] = s["total_runs"] + 1, s["total_runs"]
    s["total_wickets"] = s["wicket_limit"]
    G._innings_over(g)
    assert g["super"] == 1 and G.turn(g) in ("bat", "bowl")
    finish(g, "1")
    assert g["result"]["outcome"] in ("won", "lost")
    assert "Super Over" in g["result"]["text"]
    # The Super Over is on the card, and not in anybody's figures.
    assert len(G.result_card(g)["innings"]) == 2


def test_an_odi_needs_five_bowlers():
    xi = own()
    for p in xi:
        p.update(category="Batsman", bowl_rating=20)
    with pytest.raises(RuleError, match="50 overs"):
        G.new_match(T.BY_ID["odi-ken03"], 0, "Riders", xi)


def test_two_sides_never_share_a_name():
    g = G.new_match(T.BY_ID["t20-ind07"], 0, "india 2007", own())
    assert len(set(n.casefold() for n in g["names"])) == 2


# ── the daily chase ─────────────────────────────────────────────────

def test_the_daily_is_the_same_match_for_everybody():
    for day in range(len(daily.CHASES)):
        starts = [G.new_chase(daily.chase(day), f"tour-{day}") for _ in range(4)]
        # The luck of each ball is a captain's own, so no winning set of taps can be copied.
        assert len({g["live"].pop("rng_seed") for g in starts}) == 4
        assert len({json.dumps(g) for g in starts}) == 1 and G.turn(starts[0]) == "bat"


@pytest.mark.parametrize("day", range(len(daily.CHASES)))
def test_every_daily_chase_can_be_played(day):
    g = finish(G.new_chase(daily.chase(day), f"tour-{day}"), "1")
    assert g["result"]["outcome"] in ("won", "lost")
    assert len(g["innings"]) == 1


def test_a_day_turns_at_midnight_in_india():
    from datetime import datetime, timezone
    assert daily.number(datetime(2026, 12, 30, 18, 29, tzinfo=timezone.utc)) == 0
    assert daily.number(datetime(2026, 12, 30, 18, 30, tzinfo=timezone.utc)) == 1
    with pytest.raises(ValueError):
        daily.number(datetime(2026, 12, 31))


# ── rewards ─────────────────────────────────────────────────────────

def win_all(p, fmt, level=0, stars=(True, True, True)):
    return [W.settle(p, s, level, "won", list(stars), "d") for s in T.ladder(fmt)]


def test_the_next_side_opens_with_a_win_and_not_before():
    p, (a, b, *_) = W.blank(), T.ladder("t20")
    assert W.stage_open(p, a, 0) and not W.stage_open(p, b, 0) and not W.stage_open(p, a, 1)
    W.settle(p, a, 0, "lost", [False] * 3, "d")
    W.settle(p, a, 0, "drawn", [False] * 3, "d")
    assert not W.stage_open(p, b, 0)
    out = W.settle(p, a, 0, "won", [True, False, True], "d")
    assert out["coins"] == 3000 + 2 * 1000 and W.stage_open(p, b, 0)
    # A star is paid once, and the missing one can be won another day.
    again = W.settle(p, a, 0, "won", [True, True, False], "d2")
    assert again["coins"] == 1500 + 1000 and W.star_count(p) == 3


def test_repeat_wins_are_paid_three_times_a_day():
    p, a = W.blank(), T.ladder("odi")[0]
    W.settle(p, a, 0, "won", [True] * 3, "mon")
    assert [W.settle(p, a, 0, "won", [True] * 3, "mon")["coins"] for _ in range(4)] == [2500] * 3 + [0]
    assert W.settle(p, a, 0, "won", [True] * 3, "tue")["coins"] == 2500


def test_cups_packs_and_the_triple_crown_come_once():
    p = W.blank()
    last = [win_all(p, fmt)[-1] for fmt in T.FORMATS]
    assert [x["title"] for x in last] == [True] * 3 and [x["crown"] for x in last] == [False, False, True]
    assert last[0]["gems"] == W.TROPHY_GEMS + W.ALL_STARS_GEMS
    packs = [name for name, _ in p["owed"]]
    assert packs.count("Star Pack") == 1 and packs.count("Silver Pack") == 3 and packs.count("Bronze Pack") == 3
    assert W.star_count(p) == 75 and W.titles(p) == 3
    for fmt in T.FORMATS:
        win_all(p, fmt)
    assert len(p["owed"]) == len(packs)


def test_a_defence_pays_half_and_the_last_one_is_the_last():
    p = W.blank()
    win_all(p, "t20")
    assert W.top_level(p, "t20") == 1
    out = win_all(p, "t20", 1)
    assert out[0]["coins"] == 1500 and out[-1]["title"] and p["owed"][-1][0] == W.DEFENCE_PACK
    for level in range(2, T.MAX_LEVEL + 1):
        win_all(p, "t20", level)
    assert W.top_level(p, "t20") == T.MAX_LEVEL and W.titles(p) == 1 + T.MAX_LEVEL


def test_the_follow_on_question_has_a_screen():
    """No innings is open then, so nothing on the card may ask for one."""
    from services.world_tour import views
    for seed in range(40):
        g = begin(T.ladder("test")[0].id, seed)
        while G.turn(g) not in ("follow_on", "done"):
            G.play(g, "coach")
        if G.turn(g) == "follow_on":
            break
    assert G.turn(g) == "follow_on"
    assert G.facts_now(g)["days"] >= 1
    card = views.match(100, dict(slot="test", revision=1, status="live", uid=1, game=g))
    assert "Send them in again?" in str(card.html)
