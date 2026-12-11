from engine import super_over_balance as v2
import math
import pytest

def test_yorker_pattern_from_25192_and_reset():
    history=[]
    variations=["Off Cutter","Cross Seam","Leg Cutter","Cross Seam","Cross Seam","Cross Seam"]
    steps=[]
    for variation in variations:
        p=v2.pattern(history,variation,"Yorker")
        steps.append(p["strength"])
        history.append(dict(variation=variation,length="Yorker"))
    assert steps==[0,0,1,2,3,4]
    assert v2.pattern(history,"Cross Seam","Full Length")["strength"]==0
    assert v2.pattern([],"Cross Seam","Yorker")["strength"]==0
    assert v2.pattern([dict(variation="Off Break",length=None)]*5,"Surprise",None)["strength"]==0

@pytest.mark.parametrize("shot,fit",[("Flick",1),("Loft",-2),("Defend",2),("Drive",0)])
@pytest.mark.parametrize("free_hit",[False,True])
def test_repeat_mass_and_risk(shot,fit,free_hit):
    p={"dot":35.0,"1":30.0,"2":10.0,"3":1.0,"4":10.0,"6":6.0,"W":5.0,
       "wide":1.0,"noball":1.0,"legbye":1.0}
    original=p.copy()
    info=v2.apply_predictability(p,{"strength":4},shot,fit,free_hit=free_hit)
    assert math.isclose(sum(p.values()),sum(original.values()))
    for k in ("4","6","3","wide","noball","legbye"):
        assert p[k]==original[k]
    assert p["W"]<=original["W"] and p["dot"]<=original["dot"]
    if free_hit:
        assert p["W"]==original["W"]
    if shot=="Defend":
        assert p==original
    else:
        assert p["1"]>original["1"]
    assert all(x>0 for x in p.values())

def test_duel_softening_keeps_sign_and_extras():
    for m in ({"dot":1.9,"four":.3,"six":.2,"wicket":2.1,"extras":.7},
              {"dot":.35,"four":2.15,"six":2.35,"wicket":.35,"extras":.9}):
        s=v2.soften_duel(m)
        for k in m:
            if k=="extras":
                assert s[k]==m[k]
            else:
                assert min(1,m[k])<=s[k]<=max(1,m[k])
                assert abs(s[k]-1)<abs(m[k]-1)

def test_half_settling_keeps_confidence():
    from services.probability_engine import _apply_batter_context
    p={"W":10,"4":10,"6":10,"dot":10}
    v2.settling(p,_apply_batter_context,0,0)
    assert p==pytest.approx({"W":11.5,"4":9,"6":8.5,"dot":11.25})
    p={"W":10,"4":10,"6":10,"dot":10}
    v2.settling(p,_apply_batter_context,6,50)
    assert p==pytest.approx({"W":9,"4":11.2,"6":11.2,"dot":10})

def test_shot_aware_commentary():
    for shot in ("Loft","Slog","Pull","Drive"):
        msg=v2.commentary({"type":"run","runs":0},"Smith","Schutt",shot)
        assert shot in msg and "no run" in msg and "defen" not in msg.lower()
    assert "LBW" in v2.commentary({"type":"wicket","wicket_type":"LBW","runs":0},"Smith","Schutt","Slog")
    assert "5 total" in v2.commentary({"type":"extra","extra_type":"No Ball","runs":4},"Smith","Schutt","Drive")
    assert "No bowler wicket" in v2.commentary({"type":"wicket","wicket_type":"Run Out","runs":1},"Smith","Schutt","Flick")
    assert "No wicket" in v2.commentary({"type":"run","runs":0,"disallowed_wicket":"Caught"},"Smith","Schutt","Loft")

def test_actual_engine_v2_version_and_scope(monkeypatch):
    from services import probability_engine as pe, config_service as cfg
    import random
    monkeypatch.setitem(cfg._CACHE,"data",dict(cfg.DEFAULTS))
    monkeypatch.setitem(pe._SHOT_MODS_CACHE,"data",{})
    args=("Medium Pacer","Right","Cross Seam","Yorker","Dry",19,20,"Loft",94,92)
    kw=dict(bat_hand="Right",balls_faced=0,batter_runs=0)
    def draw(**extra):
        random.seed(123)
        return pe.calculate_outcome(*args,**kw,**extra)
    assert draw(super_over=False)==draw(super_over=False,tactical_super_over=v2.VERSION)
    old=draw(super_over=True,tactical_super_over="so-tactics-v1")
    assert old["tactical_matchup"]["version"]=="so-tactics-v1"
    new=draw(super_over=True,tactical_super_over=v2.VERSION,so_pattern={"strength":4})
    t=new["tactical_matchup"]
    assert t["version"]==v2.VERSION
    assert t["predictability"]["strength"]==4
    for k in ("wide","noball","legbye","4","6"):
        assert t["post"][k]==t["postTactics"][k]
