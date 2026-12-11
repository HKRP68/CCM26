from engine import match_random
from engine.pitch_registry import PITCHES
from services.bowling_service import get_delivery_options, AVAILABLE_SHOTS, BOWLER_PROFILES
from services.super_over_auto_choices import choose_delivery, choose_shot
import random


def test_auto_choices_registered_and_seeded():
    def draws():
        out=[]
        with match_random.use(random.Random(25192)):
            for pitch in PITCHES:
                for style in BOWLER_PROFILES:
                    for hand in ("Right","Left"):
                        opts=get_delivery_options(style,hand)
                        history=[]
                        for ball in range(6):
                            v,l=choose_delivery(style,hand,pitch,history,balls=ball)
                            if opts["is_spinner"]:
                                assert v in opts["deliveries"] and l is None
                            else:
                                assert v in opts["variations"] and l in opts["lengths"]
                            shot=choose_shot(pitch,style,target=10,runs=ball,balls=ball)
                            assert shot in AVAILABLE_SHOTS
                            history.append(dict(variation=v,length=l))
                            out.append((v,l,shot))
        return out
    assert draws()==draws()


def test_automatic_resolver_passes_real_choices_and_individual_context(monkeypatch):
    from services import match_dynamics as md
    seen=[]
    def ball(*args,**kw):
        seen.append((args,kw))
        return {"type":"runs","runs":1}
    monkeypatch.setattr(md,"calculate_outcome",ball)
    xi=[dict(name=f"P{i}",bat_rating=90-i,bowl_rating=80+i,
             category="All-rounder",bowl_style="Medium Pacer",bowl_hand="Right",
             bat_hand="Right") for i in range(3)]
    result=md.simulate_super_over_innings(xi,xi,"Dry")
    assert result["runs"]==6 and result["balls"]==6 and result["wickets"]==0
    assert result["tactical_model"]=="so-tactics-v3-drama"
    assert len(result["delivery_log"])==6
    assert [kw["balls_faced"] for _,kw in seen]==[0,0,1,1,2,2]
    assert [kw["batter_runs"] for _,kw in seen]==[0,0,1,1,2,2]
    assert all(kw["tactical_super_over"]=="so-tactics-v3-drama" and args[2] and args[3]
               for args,kw in seen)
    assert all(row["selectionSource"]=="auto" for row in result["delivery_log"])
