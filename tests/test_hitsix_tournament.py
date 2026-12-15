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
    assert s["status"] in ("completed","cancelled")
    assert s["records"]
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
