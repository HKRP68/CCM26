"""Use the actual CMU engines and round-trip JSON after every interaction."""
from datetime import timedelta, timezone
import json

import pytest

from services.rewind import game as G

HOST = {"tg": 101, "name": "Captain"}
PARTNER = {"tg": 202, "name": "Guest"}


def catalogue():
    return [dict(pid=i, base_id=i, player_id=i, roster_id=i, name=f"Player {i}",
                 rating=r, bat_rating=r, bowl_rating=r, bowl_style="Fast Bowler",
                 bat_hand="Right", bowl_hand="Right", version="Base",
                 category="Batsman" if i % 2 else "Bowler")
            for i, r in enumerate([80] * 16 + [96] * 16, 1)]


def start(day, second=G.AI, past=None):
    teams = G.draw(day, catalogue(), "test") if day != 10 else None
    return G.new_game(day, [HOST, second], teams, 100, past)


def finish(g):
    for _ in range(200):
        g = json.loads(json.dumps(g))
        if g["finished"]:
            return g
        index, role = G.turn(g)
        assert g["players"][index]["tg"]
        G.play(g, "Drive" if role == "shot" else "balanced")
    pytest.fail("stalled")


def test_dates_catch_up_and_close():
    tick = timedelta(microseconds=1)
    assert G.unlocked(G.START - tick) == 0
    assert G.unlocked(G.START.astimezone(timezone.utc)) == 1
    assert G.unlocked(G.END - tick) == 10
    for day in G.DAYS:
        G.check_day(day, G.END - tick)
        with pytest.raises(G.RuleError):
            G.check_day(day, G.START + timedelta(days=day - 1) - tick)
        with pytest.raises(G.RuleError):
            G.check_day(day, G.END)


@pytest.mark.parametrize("day", range(1, 10))
def test_play_through(day):
    g = finish(start(day))
    result = G.result(g, 0)
    assert len(g["innings"]) in ({3, 4} if day == 5 else {2} if day in (2, 4, 7, 8) else {1})
    for i in g["innings"]:
        assert i["balls"] <= G.DAYS[day].balls
        assert i["wickets"] <= G.DAYS[day].wickets
        assert i["overs"][-1] == [i["runs"], i["wickets"]]
        assert i["runs"] >= sum(b["runs"] for b in i["bat"])
    if day != 2:
        assert len({p["base_id"] for team in g["teams"] for p in team}) == 22
    if day == 1:
        assert result["outcome"] == "Set"
    if day in (3, 6, 9):
        assert (result["outcome"] == "Won") == (result["runs"] >= G.DAYS[day].target)
    if day == 4:
        assert g["teams"][0][0]["rating"] >= 95
        assert result["metric"] == g["innings"][0]["bat"][0]["runs"]
    if day == 5:
        assert result["runs"] == g["innings"][0]["runs"] + g["innings"][2]["runs"]
    if day == 8:
        assert max(p["rating"] for p in g["teams"][0]) <= 83
    with pytest.raises(G.RuleError):
        G.play(g, "balanced")


def test_replay_preserves_opening_even_when_first_day_was_missed():
    with pytest.raises(G.RuleError):
        start(10)
    past = finish(start(1))
    chase = start(10, past=past)
    assert chase["target"] == past["innings"][0]["runs"] + 1
    assert chase["ghost"] == past["innings"][0]["overs"]
    assert chase["teams"] == past["teams"] and chase["pitch"] == past["pitch"]
    assert not G.reveal(chase)
    while not chase["finished"]:
        s = chase["live"]
        idx = s["current_over"] - 1
        assert s["current_bowler"] == past["teams"][1][6 + idx]
        assert s["bowling_approach"] == past["plans"][idx]
        assert G.reveal(chase) == (idx == 4)
        G.play(chase, "aggressive")
    assert G.reveal(chase)
    assert (G.result(chase, 0)["outcome"] == "Won") == (
        chase["innings"][0]["runs"] >= chase["target"])


@pytest.mark.parametrize("day", G.SHARED)
def test_two_human_controllers(day):
    g = start(day, PARTNER)
    if day == 2:
        assert G.turn(g) == (0, "shot")
        G.play(g, "Drive")
        assert len(g["hit"]["players"][0]["deliveries"]) == 1
        assert not g["hit"]["players"][1]["deliveries"]
    if day == 7:
        assert G.turn(g) == (1, "bowl")
        G.play(g, "mixed")
        assert G.turn(g) == (0, "bat")
        assert g["live"]["total_runs"] == 0
    if day == 9:
        g["target"] = g["live"]["target"] = 100
        G.play(g, "defensive")
        assert G.turn(g) == (0, "bat")
        G.play(g, "defensive")
        assert G.turn(g) == (1, "bat")
    g = finish(g)
    a, b = G.result(g, 0), G.result(g, 1)
    if day == 9:
        assert a == b
    else:
        assert sorted([a["outcome"], b["outcome"]]) in (["Lost", "Won"], ["Tied", "Tied"])


def test_refuse_insufficient_pool_and_invalid_picks():
    for day in [2, 4, 8]:
        with pytest.raises(G.RuleError):
            G.draw(day, catalogue()[12:18], "small")
    with pytest.raises(G.RuleError):
        G.play(start(2), "six")
    with pytest.raises(G.RuleError):
        G.play(start(1), "unknown")


def test_last_wicket_pressure_and_clock_are_both_ten_balls():
    g = start(6)
    assert G.cm.total_balls(g["live"]) == G.DAYS[6].balls == 10
    while not g["finished"]:
        before = G.cm.balls_bowled(g["live"])
        assert G.cm.chase(g["live"])["balls_remaining"] == 10 - before
        G.play(g, "balanced")
        after = g["innings"][0]["balls"] if g["finished"] else G.cm.balls_bowled(g["live"])
        assert after - before in (0, 1)


def test_boxing_day_sets_only_the_aggregate_target():
    g = start(5)
    g["innings"] = [dict(side=0, runs=42), dict(side=1, runs=35), dict(side=0, runs=28)]
    G._open_innings(g)
    assert g["live"]["target"] == 36
    g["innings"][1]["runs"] = 71
    G._open_innings(g)
    assert g["finished"]


def test_chase_on_the_last_ball_and_a_tie_without_a_win():
    g = start(3)
    g["innings"] = [dict(side=0, runs=42, balls=18, sixes=1, fours=4, wickets=1,
                          bat=[{"runs": 12}], target=42)]
    result = G.result(g, 0)
    assert result["last_ball"] and result["metric"] == 0
    g["innings"][0]["runs"] = 41
    assert G.result(g, 0)["outcome"] == "Lost"
    assert G.result(g, 0)["metric"] is None


def roled(cat, rating, start_id, count):
    return [dict(pid=i, base_id=i, player_id=i, roster_id=i, name=f"{cat} {i}",
                 rating=rating, bat_rating=rating, bowl_rating=rating,
                 bowl_style="Fast Bowler", bat_hand="Right", bowl_hand="Right",
                 version="Base", category=cat)
            for i in range(start_id, start_id + count)]


def test_all_rounders_are_reserved_for_the_role_that_lacks_specialists():
    # Exactly feasible: ten specialist Bowlers must form both attacks and the
    # five All-rounders must fill the batting that the seven Batsmen cannot.
    cards = (roled("All-rounder", 80, 1, 5)
             + roled("Batsman", 80, 100, 7)
             + roled("Bowler", 79, 200, 10))
    for seed in range(20):
        teams = G.draw(3, cards, f"regular-{seed}")
        assert [len(t) for t in teams] == [11, 11]
        ids = [c["base_id"] for t in teams for c in t]
        assert len(ids) == len(set(ids)) == 22


def test_day_two_keeps_a_bowler_when_the_only_bowler_is_an_all_rounder():
    # Three Batsmen and one All-rounder: the All-rounder must bowl so three
    # distinct batters remain for the trio.
    cards = roled("Batsman", 95, 1, 3) + roled("All-rounder", 95, 50, 1)
    for seed in range(20):
        (team,) = G.draw(2, cards, f"day2-{seed}")
        assert len(team) == 4
        assert team[3]["category"] == "All-rounder"
        assert [c["category"] for c in team[:3]] == ["Batsman"] * 3
