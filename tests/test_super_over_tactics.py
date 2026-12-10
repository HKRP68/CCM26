"""Pure matrix coverage and probability invariants; no live DB required."""
import math
import pytest
from engine import super_over_tactics as t
from engine.pitch_registry import PITCHES
from services.bowling_service import AVAILABLE_SHOTS, BOWLER_PROFILES, get_delivery_options

BASE={"dot":20.0,"1":30.0,"2":10.0,"3":1.0,"4":20.0,"6":10.0,"W":5.0,
      "wide":2.0,"noball":1.0,"legbye":1.0}

def choice(shot,variation,length,pitch="Even",style="Fast",bh="Right",ah="Right"):
    return dict(shot=shot,variation=variation,length=length,pitch=pitch,
                bowl_style=style,bowl_hand=bh,bat_hand=ah)

def test_all_registered_choices_across_every_pitch_and_handedness():
    assert tuple(AVAILABLE_SHOTS)==t.SHOTS
    for style in BOWLER_PROFILES:
        for bh in ("Right","Left"):
            opts=get_delivery_options(style,bh)
            pairs=([(v,None) for v in opts["deliveries"]] if opts["is_spinner"] else
                   [(v,l) for v in opts["variations"] for l in opts["lengths"]])
            for v,l in pairs:
                for p in PITCHES:
                    for ah in ("Right","Left"):
                        for s in AVAILABLE_SHOTS:
                            for fh in (False,True):
                                args=choice(s,v,l,p,style,bh,ah)
                                weights=BASE.copy()
                                result=t.apply(weights,**args,free_hit=fh)
                                assert result is not None, args
                                assert -3<=result["score"]<=3
                                assert all(math.isfinite(x) and x>0 for x in weights.values())
                                assert math.isclose(sum(weights.values()),100,abs_tol=1e-10)
                                assert all(weights[k]==BASE[k] for k in ("wide","noball","legbye"))
                                if fh:
                                    assert weights["W"]==BASE["W"]
                                assert result==t.apply(BASE.copy(),**args,free_hit=fh)

def test_yorker_full_short_and_pitch_specific_fits():
    score=lambda *a,**k:t.evaluate(**choice(*a,**k))["score"]
    assert score("Drive","Seam Up","Full")>score("Drive","Seam Up","Bouncer")
    assert score("Pull","Seam Up","Bouncer")>score("Pull","Seam Up","Yorker")
    assert score("Loft","Slower","Good","Dry")<score("Loft","Slower","Good","Even")
    assert score("Drive","Seam Up","Good","Green")<score("Drive","Seam Up","Good","Even")
    assert score("Pull","Seam Up","Bouncer","Bouncy")<score("Pull","Seam Up","Bouncer","Even")
    assert score("Drive","Seam Up","Full","Hard")>=score("Drive","Seam Up","Full","Even")
    assert score("Pull","Cross Seam","Short of Length","Dead","Medium Pacer")<score("Pull","Cross Seam","Short of Length","Even","Medium Pacer")

def test_spin_direction_and_skid():
    a=t.evaluate(**choice("Flick","Off Break",None,"Dusty","Off Spinner"))
    b=t.evaluate(**choice("Flick","Off Break",None,"Dusty","Off Spinner",ah="Left"))
    assert a["expected_spin_turn"]=="in" and b["expected_spin_turn"]=="away"
    assert a["score"]>b["score"]
    g=t.evaluate(**choice("Flick","Googly",None,"Even","Leg Spinner"))
    l=t.evaluate(**choice("Flick","Leg Break",None,"Even","Leg Spinner"))
    assert g["expected_spin_turn"]=="in" and l["expected_spin_turn"]=="away"
    f=t.evaluate(**choice("Pull","Flipper",None,"Dry","Leg Spinner"))
    assert f["score"]<0

def test_probability_changes_not_deterministic_and_defend_does_not_boost_boundaries():
    good,bad=BASE.copy(),BASE.copy()
    t.apply(good,**choice("Drive","Seam Up","Full"))
    t.apply(bad,**choice("Drive","Seam Up","Bouncer"))
    assert good["4"]+good["6"]>BASE["4"]+BASE["6"]>bad["4"]+bad["6"]
    assert good["W"]<BASE["W"]<bad["W"]
    safe=BASE.copy()
    t.apply(safe,**choice("Defend","Seam Up","Yorker"))
    assert safe["W"]<BASE["W"] and safe["4"]==BASE["4"] and safe["6"]==BASE["6"]

def test_unknown_inputs_and_surprise_neutral():
    for args in (choice("Drive","Stock Ball","Good"),choice("Drive","Seam Up","Full Length"),
                 choice("Drive","Off Break","Full",style="Off Spinner")):
        weights=BASE.copy()
        assert t.apply(weights,**args) is None
        assert weights==BASE
    weights=BASE.copy()
    info=t.apply(weights,**choice("Slog","Surprise",None,"Dusty","Leg Spinner"))
    assert info["score"]==0 and weights==BASE
