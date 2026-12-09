from services import hitfest_engine as E


def test_double_trouble_threshold():
    assert E.double_adjustment(9) == -5
    assert E.double_adjustment(10) == 10
    assert E.double_adjustment(0) == 0


def test_round_rotation_and_skip():
    s = dict(players=[E.participant(i,i,str(i)) for i in range(3)], index=0,
             round=0, overs=2, over=[], double=False)
    assert E.finish_turn(s) and s["index"] == 1
    s["players"][2]["wickets"] = 3
    assert E.finish_turn(s) and (s["round"],s["index"]) == (1,0)
    assert E.finish_turn(s) and s["index"] == 1
    assert not E.finish_turn(s)


def test_tied_rewards_and_manual_threshold():
    a,b,c = [E.participant(i,i,str(i)) for i in range(3)]
    for p in (a,b,c):
        p.update(runs=30,balls=6,manual=3)
    c["manual"]=2
    assert E.reward_plan(dict(players=[a,b,c])) == {0:63,1:63}


def test_mode_over_schedule():
    s = dict(mode="street",overs=5,round=0)
    assert E.over_kind(s) == "Powerplay"
    s["round"]=1
    assert E.over_kind(s) == "Swing Ball"
    s["round"]=4
    assert E.over_kind(s) == "Normal"
