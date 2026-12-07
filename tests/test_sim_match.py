"""Tests for the auto-simulated match engine (services/sim_match.py)."""
import logging
import random

logging.disable(logging.CRITICAL)

from services.sim_match import (
    simulate_match, simulate_innings, _build_bowling_plan, _new_bowl_stat,
    _select_ai_bowler, render_innings_card, render_result,
)


def _make_xi(prefix, base):
    cats = ["Batsman"] * 4 + ["Wicket Keeper"] + ["All-rounder"] * 2 + ["Bowler"] * 4
    bowl_styles = ["Fast", "Leg Spinner", "Off Spinner", "Medium Pacer"]
    xi, bi = [], 0
    for i, c in enumerate(cats):
        if c == "Bowler":
            style = bowl_styles[bi % len(bowl_styles)]; bi += 1; bowl_r = base + 5
        elif c == "All-rounder":
            style = "Medium Pacer"; bowl_r = base
        else:
            style = "Medium Pacer"; bowl_r = 10
        xi.append({
            "name": f"{prefix}{i+1}", "rating": base,
            "bat_rating": base if c != "Bowler" else base - 15,
            "bowl_rating": bowl_r, "category": c,
            "bowl_style": style, "bowl_hand": "Right", "bat_hand": "Right",
        })
    return xi


def test_full_match_runs_and_is_consistent():
    random.seed(7)
    home, away = _make_xi("H", 80), _make_xi("A", 78)
    m = simulate_match(home, away, 20, "Flat", "Alpha", "Bravo")
    i1, i2 = m["innings1"], m["innings2"]

    # Scores in a sane T20 range, second innings can't exceed its allotted balls.
    assert 60 <= i1["runs"] <= 320
    assert i1["wickets"] <= 10 and i2["wickets"] <= 10
    assert i2["balls"] <= 20 * 6
    assert m["target"] == i1["runs"] + 1
    assert m["result"]["text"]
    assert m["potm"]
    # Commentary feed has one entry per delivery event.
    assert len(m["commentary_feed"]) > 50


def test_batting_order_is_descending_by_bat_rating():
    random.seed(1)
    home, away = _make_xi("H", 75), _make_xi("A", 75)
    inn = simulate_innings(home, away, 10, "Hard", 1, "H", "A")
    brs = [p["bat_rating"] for p in inn["order"]]
    assert brs == sorted(brs, reverse=True)


def test_only_bowlers_and_allrounders_bowl_no_consecutive_and_capped():
    random.seed(3)
    xi = _make_xi("A", 80)
    overs = 20
    plan = _build_bowling_plan(xi, overs)
    names = [b["name"] for b in plan]
    assert len(names) == overs
    # eligibility: every bowler is a Bowler or All-rounder
    by_name = {p["name"]: p for p in xi}
    assert all(by_name[n]["category"] in ("Bowler", "All-rounder") for n in names)
    # no bowler bowls two overs in a row
    assert all(names[i] != names[i + 1] for i in range(len(names) - 1))
    # 20% quota: nobody bowls more than 4 in a 20-over innings
    from collections import Counter
    assert max(Counter(names).values()) <= 4


def test_ai_bowler_selection_uses_match_form_for_death_overs():
    death_specialist = {
        "name": "Death Specialist", "rating": 90, "bat_rating": 20,
        "bowl_rating": 88, "category": "Bowler",
    }
    expensive_star = {
        "name": "Expensive Star", "rating": 95, "bat_rating": 20,
        "bowl_rating": 95, "category": "Bowler",
    }
    allrounder = {
        "name": "Support AR", "rating": 80, "bat_rating": 75,
        "bowl_rating": 80, "category": "All-rounder",
    }
    bowlers = [death_specialist, expensive_star, allrounder]
    stats = {id(p): _new_bowl_stat() for p in bowlers}
    stats[id(death_specialist)].update({"balls": 12, "runs": 10, "wickets": 2})
    stats[id(expensive_star)].update({"balls": 12, "runs": 32, "wickets": 0})
    stats[id(allrounder)].update({"balls": 12, "runs": 18, "wickets": 1})

    picked = _select_ai_bowler(
        bowlers, stats, over_idx=16, total_overs=20,
        prev_bowler_id=id(allrounder), max_bowler_overs=4,
    )

    assert picked is death_specialist


def test_result_branches():
    random.seed(99)
    home, away = _make_xi("H", 90), _make_xi("A", 60)  # lopsided
    m = simulate_match(home, away, 10, "Green", "Strong", "Weak")
    assert m["result"]["margin_type"] in ("runs", "wickets", "tie")
    if m["result"]["margin_type"] != "tie":
        assert m["result"]["winner"] in ("Strong", "Weak")


def test_renderers_produce_html():
    random.seed(11)
    home, away = _make_xi("H", 80), _make_xi("A", 80)
    m = simulate_match(home, away, 5, "Dry", "Alpha", "Bravo")
    card = render_innings_card(m["innings1"])
    assert "BATTING" in card and "BOWLING" in card and "TOTAL" in card
    res = render_result(m)
    assert "MATCH RESULT" in res and "Player of the Match" in res
    # Telegram message size guard
    assert len(card) < 4096


def test_chase_stops_at_target():
    random.seed(5)
    home, away = _make_xi("H", 70), _make_xi("A", 95)  # chasers much stronger
    m = simulate_match(home, away, 10, "Flat", "Def", "Chase")
    i2 = m["innings2"]
    if i2["runs"] >= m["target"]:
        # won by wickets — must not have used all 10 wickets unnecessarily nor
        # exceeded the over limit
        assert i2["balls"] <= 10 * 6


def test_chase_stops_immediately_when_wide_reaches_target(monkeypatch):
    home, away = _make_xi("H", 70), _make_xi("A", 70)

    monkeypatch.setattr(
        "services.sim_match.calculate_outcome",
        lambda *args, **kwargs: {"type": "wide"},
    )

    inn = simulate_innings(home, away, 1, "Flat", 2, "Chase", "Def", target=1)

    assert inn["runs"] == 1
    assert inn["balls"] == 0
    assert inn["timeline"] == ["[1↔️]"]


def test_chase_stops_immediately_when_no_ball_reaches_target(monkeypatch):
    home, away = _make_xi("H", 70), _make_xi("A", 70)

    monkeypatch.setattr(
        "services.sim_match.calculate_outcome",
        lambda *args, **kwargs: {"type": "noball", "runs": 0},
    )

    inn = simulate_innings(home, away, 1, "Flat", 2, "Chase", "Def", target=1)

    assert inn["runs"] == 1
    assert inn["balls"] == 0
    assert inn["timeline"] == ["[1 🅽🅱 ]"]


def test_short_sim_free_hit_is_used_up_by_leg_byes(monkeypatch):
    home, away = _make_xi("H", 70), _make_xi("A", 70)
    deliveries = iter([{"type": "noball"}, {"type": "wide"}, {"type": "legbye"}])
    seen = []

    def resolve(*args, free_hit, **kwargs):
        seen.append(free_hit)
        return next(deliveries, {"type": "runs", "runs": 0})

    monkeypatch.setattr("services.sim_match.calculate_outcome", resolve)
    inn = simulate_innings(home, away, 1, "Flat", 1, "Home", "Away")

    assert seen == [False, True, True, False, False, False, False, False]
    assert inn["timeline"][:3] == ["[1 🅽🅱 ]", "[1↔️]", "LB"]


def test_player_of_match_counts_each_bowler_wicket_impact_once_per_innings():
    from services.sim_match import _player_of_the_match

    batter = {"name": "Match-winning Batter"}
    bowler = {"name": "Repeated Bowler"}
    inn1 = {
        "order": [batter],
        "bat_stats": {id(batter): {"runs": 60}},
        "bowl_plan": [bowler, bowler, bowler, bowler],
        "bowl_stats": {id(bowler): {"wickets": 2}},
    }
    inn2 = {
        "order": [],
        "bat_stats": {},
        "bowl_plan": [],
        "bowl_stats": {},
    }

    assert _player_of_the_match(inn1, inn2, {}) == "Match-winning Batter"


def test_json_feed_includes_ball_roles_and_over_summaries():
    random.seed(21)
    home, away = _make_xi("H", 82), _make_xi("A", 80)
    m = simulate_match(home, away, 2, "Flat", "Alpha", "Bravo")

    ball_events = [e for e in m["commentary_feed"] if e.get("event") != "end_of_over"]
    over_events = [e for e in m["commentary_feed"] if e.get("event") == "end_of_over"]

    assert ball_events
    assert all(e.get("striker") and e.get("bowler") for e in ball_events)
    assert over_events
    assert all(e.get("team_score") and e.get("batsmen_score") for e in over_events)
    assert all("over_timeline" in e for e in over_events)
    assert m["innings1"]["over_summaries"]
    assert m["innings1"]["over_summaries"][0]["team_score"]


def test_toss_winner_can_elect_to_bowl_and_json_intro_names_openers():
    random.seed(33)
    home, away = _make_xi("CSK", 82), _make_xi("DC", 80)

    m = simulate_match(
        home,
        away,
        2,
        "Flat",
        "CSK",
        "DC",
        toss_winner="DC",
        toss_decision="bowl",
    )

    assert m["toss"] == {
        "winner": "DC",
        "decision": "bowl",
        "text": "DC won the toss and elected to Bowl first",
    }
    assert m["innings1"]["batting_team"] == "CSK"
    assert m["innings1"]["bowling_team"] == "DC"
    assert m["innings1"]["openers"] == ["CSK1", "CSK2"]
    assert m["innings1"]["opening_striker"] == "CSK1"
    assert m["innings1"]["opening_bowler"].startswith("DC")
    assert m["innings1"]["innings_intro"][:3] == [
        "INNINGS 1",
        "Batting CSK",
        "Bowling DC",
    ]
    assert m["innings1"]["innings_intro"][3] == (
        "CSK1 and CSK2 will open the batting for CSK. CSK1 is on strike."
    )
    assert m["innings1"]["innings_intro"][4].endswith(
        "will bowl the opening over for DC"
    )
