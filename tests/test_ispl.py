import json
from unittest.mock import patch

import pytest

from services import cipl_match as cm, ispl
from test_threetc_engine import _mk_xi


def match():
    state = cm.build_cipl_state(42, 10, 1, 2, 101, 102, _mk_xi("A", 10),
                                _mk_xi("B", 30), "Alpha", "Bravo", 777, rng_seed=123)
    ispl.enable(state)
    return state


def bowl(s, runs):
    s.update(current_bowler=cm.eligible_bowlers(s)[0],
             batting_approach="Balanced", bowling_approach="Balanced")
    with patch.object(cm, "calculate_outcome",
                      side_effect=[dict(type="runs", runs=r) for r in runs]):
        return cm.simulate_over(s)


@pytest.mark.parametrize("runs,net", [(0, 0), (1, 0), (13, 7), (16, 24), (21, 31)])
def test_settle(runs, net):
    s = match()
    s.update(current_over=6, total_runs=runs)
    ispl.call(s, 6, 16, ispl.candidates(s, 6)[0]["roster_id"])
    ispl.settle(s, runs)
    ispl.settle(s, runs)
    assert (s["total_runs"], s["extras_total"]) == (net, net-runs)


@pytest.mark.parametrize("runs,net,won", [([4, 4, 4, 1, 0, 0], 7, False), ([4]*4+[0]*2, 24, True)])
def test_chase(runs, net, won):
    s = match()
    cm.end_first_innings(s)
    s.update(current_over=6, target=10)
    ispl.call(s, 6, 16, ispl.candidates(s, 6)[0]["roster_id"])
    summary = bowl(s, runs)
    assert len(summary["over_timeline"]) == 6
    assert summary["over_runs"] == s["total_runs"] == net
    assert sum(p["runs"] for p in s["bat_stats"].values()) == sum(runs)
    assert sum(p["runs"] for p in s["bowl_stats"].values()) == sum(runs)
    assert cm.is_innings_over(s) == won


def test_nine():
    s = match()
    with patch.object(ispl, "CROWD_SHARE", 1):
        bowl(s, [6, 4, 0, 0, 0, 0])
    batter = s["bat_stats"]["10"]
    assert (batter["runs"], batter["nines"], batter["sixes"]) == (13, 1, 0)
    assert ispl.innings(s)["nines"] == 1


def test_full_match():
    s = match()
    for i in [1, 2]:
        for n in range(1, 11):
            assert s["current_over"] == n
            if n == 3 and i == 1:
                ispl.activate(s, True)
                ispl.activate(s, False)
            if n == 6:
                rid = ispl.candidates(s, 7)[0]["roster_id"]
                with pytest.raises(ValueError):
                    ispl.call(s, 7, 15, rid)
                ispl.call(s, 7, 16, rid)
                assert rid not in [p["roster_id"] for p in cm.eligible_bowlers(s)]
            if n == 7:
                assert [p["roster_id"] for p in cm.eligible_bowlers(s)] == [rid]
                assert not ispl.available(s, False)
            assert (cm.approach_phase(s) == "powerplay") == (n in (1, 2, 3 if i == 1 else 9))
            bowl(s, [0]*6)
            s = json.loads(json.dumps(s))
        assert ispl.innings(s)["tape"] == ([3] if i == 1 else [10])
        assert max(p["balls"] for p in s["bowl_stats"].values()) <= 12
        if i == 1:
            cm.end_first_innings(s)


def test_saved_mid_over_and_default():
    s = match()
    s.update(current_over=6)
    bowl(s, [0]*6)
    assert ispl.innings(s)["challenge"]["over"] == 8
    bowl(s, [0]*6)
    s.update(current_bowler=cm.eligible_bowlers(s)[0])
    with patch.object(cm, "calculate_outcome", return_value={"type": "runs", "runs": 4}):
        cm.simulate_over(s, pause_after_delivery=True)
        assert s["total_runs"] == 4 and ispl.pending(s)
        s = json.loads(json.dumps(s))
        cm.simulate_over(s)
    assert s["total_runs"] == 36


def test_live_engine():
    s = match()
    for i in [1, 2]:
        while not cm.is_innings_over(s):
            s.update(current_bowler=cm.eligible_bowlers(s)[0],
                     batting_approach="Balanced", bowling_approach="Balanced")
            cm.simulate_over(s)
        assert sum(b["runs"] for b in s["bat_stats"].values()) + s["extras_total"] == s["total_runs"]
        if i == 1:
            cm.end_first_innings(s)
