import math
import random
import pytest
from engine import super_over_drama as d

BASE={"dot":15.0,"1":15.0,"2":5.0,"3":1.0,"4":35.0,"6":25.0,"W":2.0,
      "wide":1.0,"noball":.5,"legbye":.5}

def row(r, *, batter="A", legal=True, wicket=False, extra=None,
        balls=1, score=None, wickets=0):
    return dict(runs=r,batter=batter,legal=legal,wicket=wicket,extra=extra,
                legalBalls=balls,scoreRuns=r if score is None else score,
                scoreWickets=wickets)

def test_momentum_and_striker_identity():
    history=[row(4),row(6,balls=2)]
    assert d.context(history,legal=2,runs=10,wickets=0,striker="A")["momentum"]=="batting"
    assert d.context(history,legal=2,runs=10,wickets=0,striker="B")["momentum"]=="neutral"
    assert d.context([row(0),row(0,wicket=True)],legal=2,runs=0,wickets=1,striker="B")["momentum"]=="bowling"
    assert d.context([row(4),row(6,legal=False,extra="No Ball")],legal=1,runs=11,wickets=0,striker="A")["momentum"]=="neutral"

def test_last_ball_and_actual_events():
    c=d.context([],legal=5,runs=10,wickets=1,target=15,free_hit=True)
    assert c["stage"]=="final_ball"
    assert d.headline(c)=="5 to win from 1 legal ball · 4 to tie · last wicket · free hit"
    assert "tied" in d.highlight([row(4,balls=6,score=14)],target=15)
    assert "winning boundary" in d.highlight([row(6,balls=6,score=16)],target=15)
    assert "winning run" in d.highlight([row(1,legal=False,extra="Wide",score=15)],target=15)
    assert "SECOND WICKET" in d.highlight([row(0,wicket=True,wickets=2)])
    assert "innings over" in d.highlight([row(0,wicket=True,wickets=1,balls=6)])
    assert "BREAKTHROUGH" in d.highlight([row(0),row(0),row(4)])

def test_rotation_only_and_never_uses_chase_target():
    history=[row(4),row(6)]
    for target in (None,11,15,40):
        ctx=d.context(history,legal=4,runs=10,wickets=0,target=target,striker="A")
        p=BASE.copy()
        info=d.apply(p,ctx,shot="Drive",tactical_score=2,duel_state="punished")
        assert info["shift"]==2
        assert p["dot"]==13 and p["1"]==pytest.approx(16.4)
        assert p["2"]==pytest.approx(5.6)
        assert sum(p.values())==pytest.approx(100)
        for k in ("3","4","6","W","wide","noball","legbye"):
            assert p[k]==BASE[k]

def test_randomized_conservation_and_bounds():
    rng=random.Random(25192)
    for _ in range(5000):
        p={k:rng.uniform(.01,100) for k in BASE}
        total=sum(p.values())
        p={k:v*100/total for k,v in p.items()}
        old=p.copy()
        ctx=dict(stage=rng.choice(["opening","middle","clutch","final_ball","last_wicket"]),
                 momentum=rng.choice(["batting","bowling","neutral"]),runsNeeded=rng.randint(0,50))
        info=d.apply(p,ctx,shot=rng.choice(["Drive","Defend","Slog","Pull"]),
                     tactical_score=rng.uniform(-3,3),duel_state=rng.choice(["beaten","contained","punished","scrappy"]))
        assert math.isclose(sum(p.values()),100,abs_tol=1e-10)
        assert all(x>0 for x in p.values())
        assert all(p[k]==old[k] for k in ("3","4","6","W","wide","noball","legbye"))
        assert abs(info["shift"])<=2
        assert abs(p["dot"]-old["dot"])<=2+1e-10

def test_engine_version_and_protected_weights(monkeypatch):
    from services import probability_engine as pe, config_service as cfg
    monkeypatch.setitem(cfg._CACHE,"data",dict(cfg.DEFAULTS))
    monkeypatch.setitem(pe._SHOT_MODS_CACHE,"data",{})
    args=("Fast","Right","Seam Up","Full","Even",19,20,"Drive",95,95)
    def draw(**kw):
        random.seed(25192)
        return pe.calculate_outcome(*args,bat_hand="Right",balls_faced=0,batter_runs=0,**kw)
    assert draw(super_over=False)==draw(super_over=False,tactical_super_over=d.VERSION)
    old=draw(super_over=True,tactical_super_over="so-tactics-v3")["tactical_matchup"]
    ctx=d.context([row(4),row(6)],legal=4,runs=10,wickets=0,target=15,striker="A")
    new=draw(super_over=True,tactical_super_over=d.VERSION,so_drama_context=ctx)["tactical_matchup"]
    assert new["version"]==d.VERSION
    assert new["postV3"]==old["post"]
    assert new["drama"]["version"]==d.DRAMA_VERSION
    assert all(new["post"][k]==old["post"][k] for k in ("3","4","6","W","wide","noball","legbye"))
