import random
import pytest
from services import hitsix_tournament as E


def make(mode,size,count):
    s=E.new(mode,size,count,1)
    s["seed"]="fixed"
    for i in range(size*count):
        E.join(s,dict(tg=i+1,user=i+1,name=f"P{i+1}"),i//size+1)
    E.start(s)
    return s


@pytest.mark.parametrize("mode,size,count",[
    ("survival",1,16),("pvp",2,2),("pvp",11,2),("relay",3,2),
    ("king",2,4),("triple",2,3),("swiss",2,8),("league",2,4),("knockout",2,4)])
def test_formats_terminate(mode,size,count):
    s=make(mode,size,count)
    rng=random.Random(5)
    for _ in range(15000):
        if s["status"]!="active":
            break
        seq=s["seq"]
        E.select(s,s["batter"],seq,"bat",rng.randrange(len(E.SHOTS)),rng)
        if s["status"]=="active" and s["seq"]==seq:
            E.select(s,s["bowler"],seq,"bowl",rng.randrange(len(E.BOWLS)),rng)
    assert s["status"] == "completed"
    assert s["winner"] and s["records"]
    assert len({r["seq"] for r in s["records"]})==len(s["records"])


def test_hidden_choices_and_stale_callbacks():
    s=make("pvp",2,2)
    seq=s["seq"]
    batter,bowler=s["batter"],s["bowler"]
    E.select(s,batter,seq,"bat",3)
    assert "pending" not in E.public(s)
    assert "seed" not in E.public(s)
    assert E.public(s)["locked"]==["bat"]
    with pytest.raises(E.RuleError):
        E.select(s,batter,seq,"bat",4)
    with pytest.raises(E.RuleError):
        E.select(s,batter,seq,"bowl",1)
    E.select(s,bowler,seq,"bowl",1,random.Random(1))
    with pytest.raises(E.RuleError):
        E.select(s,batter,seq,"bat",4)


def test_timeout_limit():
    s=make("pvp",2,2)
    s["auto"][str(s["batter"])]=E.MAX_AUTO
    E.timeout(s,random.Random(1))
    assert s["status"]=="cancelled" and not s["records"]


def test_swiss_no_repeat():
    pairs=E.swiss_pairs(["1","2","3","4"],[["1","2"],["3","4"]])
    assert {frozenset(x) for x in pairs}.isdisjoint({frozenset(("1","2")),frozenset(("3","4"))})



def test_franchise_consent_snake_draft():
    s=E.new("franchise",3,4,1)
    s["seed"]="fixed"
    for i in range(1,13):
        E.join(s,dict(tg=i,user=i,name=f"P{i}"),i if i<=4 else 0)
    E.start(s)
    assert s["status"]=="draft"
    assert s["draft_queue"]==[1,2,3,4,4,3,2,1]
    with pytest.raises(E.RuleError):
        E.draft_pick(s,2,5)
    for i,team in enumerate([1,2,3,4,4,3,2,1],5):
        E.draft_pick(s,team,i)
    assert s["status"]=="active"
    assert all(len(E.roster(s,t))==3 for t in range(1,5))


def test_worldcup_only_one_team_per_group_and_admin_first():
    s=E.new("worldcup",2,3,1)
    p=lambda i:dict(tg=i,user=i,name=f"P{i}")
    with pytest.raises(E.RuleError):
        E.cup_join(s,p(1),-10,"Group A",False)
    for i in range(3):
        E.cup_join(s,p(2*i+1),-10-i,f"Group {i}",True)
        E.cup_join(s,p(2*i+2),-10-i,f"Group {i}",False)
    assert len(s["origins"])==3
    assert all(len(E.roster(s,t))==2 for t in range(1,4))
    E.start(s)
    assert s["status"]=="active"
