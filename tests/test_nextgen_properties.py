"""Cross-system generated invariants using the existing ODI dev dependency."""
from types import SimpleNamespace
import random

import pytest

pytest.importorskip("hypothesis")
from hypothesis import given, settings, strategies as st

from engine.delivery_extras import additional_runs, extra_kind, extra_marker
from services.standings import nrr, order, tally
from services.competition_player_intelligence import add_observation, profiles


@settings(max_examples=150, deadline=None)
@given(st.lists(st.tuples(st.integers(0, 450), st.integers(1, 300),
                          st.integers(0, 450), st.integers(1, 300),
                          st.sampled_from([1, 2, None, "no_result"])), max_size=30),
       st.integers(-10, 10), st.integers(-10, 10))
def test_standings_conserve_results_and_nrr(fixtures, adj_a, adj_b):
    matches = [
        SimpleNamespace(team1_id=1, team2_id=2, inn1_runs=a, inn1_balls=ab,
                        inn2_runs=b, inn2_balls=bb,
                        winner_team_id=None if winner == "no_result" else winner,
                        result_type="no_result" if winner == "no_result" else "played")
        for a, ab, b, bb, winner in fixtures
    ]
    rows = tally([(1, "A", adj_a), (2, "B", adj_b)], matches)
    a, b = rows[1], rows[2]
    for row in (a, b):
        assert row.played == row.won + row.lost + row.tied + row.no_result
        assert row.played == len(fixtures)
    assert a.won == b.lost and b.won == a.lost
    assert a.runs_for == b.runs_against and a.balls_for == b.balls_against
    assert a.runs_against == b.runs_for and a.balls_against == b.balls_for
    assert nrr(a) == pytest.approx(-nrr(b))
    assert a.points + b.points == 2 * len(fixtures) + adj_a + adj_b
    for mode in ("nrr", "h2h", "nrr_wins_h2h"):
        ranked = order(rows.values(), tiebreak=mode, matches=matches)
        assert sorted(row.id for row in ranked) == [1, 2]
        assert ranked[0].points >= ranked[1].points


@given(st.integers(min_value=0, max_value=2**32-1), st.sampled_from(["Wide", "No Ball"]))
def test_illegal_delivery_seed_and_marker(seed, kind):
    first, second = random.Random(seed), random.Random(seed)
    possible = {0, 1, 2, 3, 4} if kind == "Wide" else {0, 1, 2, 3, 4, 6}
    expected = "WD" if kind == "Wide" else "NB"
    for _ in range(25):
        runs = additional_runs(kind, first)
        assert runs == additional_runs(kind, second)
        assert runs in possible
        label = extra_marker(kind, runs + 1)
        assert extra_kind(label) == extra_kind(label + "+W") == expected


@given(st.integers(30, 300), st.integers(120, 600), st.integers(0, 500))
def test_batting_residual_increases_with_runs(balls, peer_balls, runs):
    subject, peer = {"format": "ODI"}, {"format": "ODI"}
    add_observation(subject, {"bat_runs": runs, "bat_balls": balls})
    add_observation(peer, {"bat_runs": peer_balls, "bat_balls": peer_balls})
    original = profiles([subject, peer])[0]["batting"]["value"]
    improved = {"format": "ODI"}
    add_observation(improved, {"bat_runs": runs + 1, "bat_balls": balls})
    assert profiles([improved, peer])[0]["batting"]["value"] > original
