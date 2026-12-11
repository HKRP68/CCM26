from engine import super_over_confidence as c
import pytest
import json

def p(rid,name="Player"):
    return dict(roster_id=rid,name=name)

def test_form_sample_and_role_independence():
    hot=c.profile(dict(runs=95,balls=48,fours=8,sixes=5), "bat",1.5)
    cold=c.profile(dict(runs=2,balls=9,out=True),"bat",1.5)
    cameo=c.profile(dict(runs=6,balls=1,sixes=1),"bat",1.5)
    assert hot["score"]>=90 and cold["score"]<60
    assert cameo["score"]<hot["score"]
    assert c.profile(dict(runs=0,balls=0),"bat")["score"]==60
    good=c.profile(dict(runs=19,balls=24,wickets=3,dots=12),"bowl",1.5)
    bad=c.profile(dict(runs=52,balls=24,wickets=0),"bowl",1.5)
    assert good["score"]>90 and bad["score"]<60

def test_correct_innings_side_and_json_keys():
    state=dict(innings=2,bat_team_id=2,bowl_team_id=1,
        inn1_bat_xi=[p(1)],inn1_bowl_xi=[p(2)],bat_xi=[p(2)],bowl_xi=[p(1)],
        inn1_bat_stats={1:dict(runs=90,balls=45)},
        inn1_bowl_stats={"2":dict(runs=20,balls=24,wickets=3)},
        bat_stats={"2":dict(runs=2,balls=9)},bowl_stats={1:dict(runs=50,balls=24)})
    result=c.from_state(json.loads(json.dumps(state)))
    assert result["1"]["bat"]["r:1"]["line"]=="90 (45)"
    assert result["2"]["bowl"]["r:2"]["line"]=="4.0-20-3"
    assert result["2"]["bat"]["r:2"]["line"]=="2 (9)"
    assert result["1"]["bowl"]["r:1"]["line"]=="4.0-50-0"
    assert c.from_state(dict(state,standalone_super_over=True))["1"]==c.empty()

def test_replay_dynamic_identity_and_bounded_execution():
    base=dict(score=95,source="regulation",line="95 (48)",balls=48)
    rows=[dict(batterRosterId=1,round=1,legal=True,runs=6),
          dict(batterRosterId=2,round=1,legal=True,runs=6)]
    current=c.effective(base,"bat",p(1),rows,1)
    replay=c.effective(base,"bat",p(1),rows,2)
    assert current["liveDelta"]==3 and replay["liveDelta"]==2.4
    assert replay["score"]<current["score"]
    assert c.effective(base,"bat",p(1),rows*100)["liveDelta"]==12
    e=c.execution(dict(bat=base,bowl=base))
    assert e["settlingScale"]<.1 and e["readShift"]==e["executeShift"]==.105
    assert c.execution(None)["settlingScale"]==.5
    assert c.execution(None)["readShift"]==0

def test_matchup_evidence_required():
    a,b=p(1),p(2)
    row=dict(batter=dict(roster_id=1,team="A"),bowler=dict(roster_id=2,team="B"),
             legal_balls=6,runs=24,dismissals=0)
    assert c.matchup([row],a,b,"A","B")>0
    assert c.matchup([dict(row,legal_balls=5)],a,b,"A","B")==0
    assert c.matchup([row],a,b,"B","A")==0

def test_duel_neutral_preserves_rng_and_favored_read():
    from engine.rating_duel import resolve_duel
    class Rng:
        def __init__(self):self.it=iter([.9,.65])
        def random(self):return next(self.it)
    assert resolve_duel(90,90,rng=Rng())==resolve_duel(90,90,rng=Rng(),read_shift=0,execute_shift=0)
    assert resolve_duel(90,90,rng=Rng())[0]=="scrappy"
    assert resolve_duel(90,90,rng=Rng(),read_shift=.12)[0]=="punished"


def test_real_probability_engine_neutral_v4_preserves_v3_weights(monkeypatch):
    from services import probability_engine as pe, config_service as cfg
    import random
    monkeypatch.setitem(cfg._CACHE,"data",dict(cfg.DEFAULTS))
    monkeypatch.setitem(pe._SHOT_MODS_CACHE,"data",{})
    args=("Fast","Right","Seam Up","Full","Even",19,20,"Drive",95,95)
    def draw(version,confidence=None):
        random.seed(25192)
        return pe.calculate_outcome(*args,bat_hand="Right",balls_faced=0,batter_runs=0,
                                    super_over=True,tactical_super_over=version,
                                    so_confidence=confidence)["tactical_matchup"]
    old=draw("so-tactics-v3-drama")
    new=draw(c.VERSION)
    assert old["post"]==new["post"]
    assert new["confidence"]["readShift"]==new["confidence"]["executeShift"]==0
    hot=draw(c.VERSION,{"bat":c.profile(dict(runs=95,balls=48,fours=8,sixes=5),"bat",1.5)})
    assert hot["confidence"]["readShift"]>0
    assert hot["confidence"]["settlingScale"]<.1


def test_sim_profiles_keep_both_sides_separate():
    a,b=p(1,"A"),p(2,"B")
    i1=dict(order=[a],bat_stats={id(a):dict(runs=95,balls=48)},
            bowl_plan=[b,b],bowl_stats={id(b):dict(runs=19,balls=24,wickets=3)})
    i2=dict(order=[b],bat_stats={id(b):dict(runs=2,balls=9)},
            bowl_plan=[a],bowl_stats={id(a):dict(runs=52,balls=24,wickets=0)})
    fa,fb=c.from_sim(i1,i2)
    assert fa["bat"]["r:1"]["line"]=="95 (48)"
    assert fa["bowl"]["r:1"]["line"]=="4.0-52-0"
    assert fb["bat"]["r:2"]["line"]=="2 (9)"
    assert fb["bowl"]["r:2"]["line"]=="4.0-19-3"
