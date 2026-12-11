import math
import random
import pytest
from engine import super_over_boundaries as v3

BASE={"dot":20.0,"1":30.0,"2":10.0,"3":1.0,"4":20.0,"6":10.0,"W":5.0,
      "wide":2.0,"noball":1.0,"legbye":1.0}

def apply(p,**kw):
    args=dict(shot="Drive",pitch="Even",tactical_score=2,bat_rating=90,
              bowl_rating=90,duel_state="contained")
    args.update(kw)
    return v3.apply(p,**args)

def test_reference_target_and_preserved_mass():
    p=BASE.copy()
    info=apply(p)
    assert info["target"]==60
    assert p["4"]+p["6"]==pytest.approx(60)
    assert info["transfer"]==30
    assert sum(p.values())==pytest.approx(100)
    for k in ("3","W","wide","noball","legbye"):
        assert p[k]==BASE[k]
    assert all(x>0 for x in p.values())

def test_shot_pitch_duel_and_rating_dependence():
    def rate(**kw):
        p=BASE.copy()
        apply(p,**kw)
        return p["4"]+p["6"]
    assert rate(pitch="Flat")>rate(pitch="Even")>rate(pitch="Dusty")
    assert rate(duel_state="punished")>rate()>rate(duel_state="beaten")
    assert rate(bat_rating=99)>rate()>rate(bat_rating=70)
    assert rate(tactical_score=2)>rate(tactical_score=0)>rate(tactical_score=-2)
    assert rate(shot="Defend")==30
    assert rate(shot="Slog",tactical_score=-3)==30
    assert rate(free_hit=True)>rate()
    loft,drive=BASE.copy(),BASE.copy()
    apply(loft,shot="Loft")
    apply(drive,shot="Drive")
    assert loft["6"]>drive["6"]
    assert drive["4"]>loft["4"]

def test_never_forces_target_or_reduces_existing_boundaries():
    p={"dot":1.0,"1":1.0,"2":1.0,"3":1.0,"4":40.0,"6":40.0,
       "W":13.0,"wide":1.0,"noball":1.0,"legbye":1.0}
    original=p.copy()
    assert apply(p)["transfer"]==0 and p==original
    p={"dot":1.0,"1":1.0,"2":1.0,"3":1.0,"4":3.0,"6":2.0,
       "W":80.0,"wide":5.0,"noball":3.0,"legbye":3.0}
    apply(p)
    assert p["4"]+p["6"]<60 and p["W"]==80

def test_randomized_mass_invariants():
    rng=random.Random(25192)
    for _ in range(10000):
        p={k:rng.uniform(.01,100) for k in BASE}
        s=sum(p.values())
        p={k:v*100/s for k,v in p.items()}
        old=p.copy()
        apply(p,shot=rng.choice(list(v3.SHOT_SHIFT)+["Defend"]),
              pitch=rng.choice(list(v3.PITCH_SHIFT)),tactical_score=rng.uniform(-3,3),
              bat_rating=rng.randint(30,99),bowl_rating=rng.randint(30,99),
              duel_state=rng.choice(list(v3.DUEL_SHIFT)),free_hit=rng.choice([True,False]))
        assert math.isclose(sum(p.values()),100,abs_tol=1e-10)
        assert all(v>0 and math.isfinite(v) for v in p.values())
        assert all(p[k]==old[k] for k in ("3","W","wide","noball","legbye"))
        assert p["4"]>=old["4"] and p["6"]>=old["6"]
        assert all(p[k]>=old[k]*(1-cap)-1e-10 for k,cap in v3.DONOR_CAP.items())

def test_probability_engine_versioned_integration(monkeypatch):
    from services import probability_engine as pe, config_service as cfg
    monkeypatch.setitem(cfg._CACHE,"data",dict(cfg.DEFAULTS))
    monkeypatch.setitem(pe._SHOT_MODS_CACHE,"data",{})
    args=("Fast","Right","Seam Up","Full","Even",19,20,"Drive",95,95)
    def draw(**kwargs):
        random.seed(25192)
        return pe.calculate_outcome(*args,bat_hand="Right",balls_faced=0,batter_runs=0,**kwargs)
    assert draw(super_over=False)==draw(super_over=False,tactical_super_over=v3.VERSION)
    old=draw(super_over=True,tactical_super_over="so-tactics-v2")["tactical_matchup"]
    new=draw(super_over=True,tactical_super_over=v3.VERSION)["tactical_matchup"]
    assert old["version"]=="so-tactics-v2" and "boundaryBoost" not in old
    assert new["version"]==v3.VERSION
    assert new["postV2"]==old["post"]
    assert new["post"]["4"]+new["post"]["6"]>=old["post"]["4"]+old["post"]["6"]
    for k in ("W","3","wide","noball","legbye"):
        assert new["post"][k]==new["postV2"][k]
