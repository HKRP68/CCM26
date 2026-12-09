from types import SimpleNamespace
import pytest
from services import standings

def match(r1, b1, w1, r2, b2, w2, result="win"):
    return SimpleNamespace(team1_id=1, team2_id=2, winner_team_id=2,
        result_type=result, inn1_runs=r1, inn1_balls=b1, inn1_wickets=w1,
        inn2_runs=r2, inn2_balls=b2, inn2_wickets=w2)

def test_all_out_full_quota_and_chase_actual():
    m = match(100, 60, 10, 101, 90, 2)
    rows = standings.tally([(1,"Lions",0),(2,"Imperials",0)], [m], quota=120)
    assert rows[1].balls_for == 120
    assert rows[2].balls_for == 90
    assert standings.nrr(rows[1]) == pytest.approx(-1.7333333333)
    assert m.inn1_balls == 60

def test_match_93():
    m = match(81,120,9,82,71,1)
    rows = standings.tally([(1,"Lions",0),(2,"Imperials",0)], [m], quota=120)
    assert standings.nrr(rows[2]) == pytest.approx(82*6/71-81/20)

def test_both_all_out_and_no_result():
    m = match(90,60,10,100,80,10)
    nr = match(15,10,1,1,1,0,"no_result")
    rows = standings.tally([(1,"A",0),(2,"B",0)], [m,nr], quota=120)
    assert rows[1].balls_for == rows[1].balls_against == 120
    assert rows[1].no_result == 1

def test_missing_innings_does_not_distort_nrr():
    m = match(90,120,4,0,0,0)
    assert standings.innings_nrr(m,120) == (0,0,0,0)

def test_explicit_reduced_quota():
    m = match(90,40,10,91,55,1)
    m.inn1_quota = 60
    assert standings.innings_nrr(m,120) == (90,60,91,55)

def test_cumulative_not_average():
    m1 = match(100,60,10,101,90,2)
    m2 = match(160,120,5,161,119,4)
    rows = standings.tally([(1,"A",0),(2,"B",0)], [m1,m2], quota=120)
    assert standings.nrr(rows[1]) == pytest.approx(260*6/240 - 262*6/209)
