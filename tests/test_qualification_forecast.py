"""Regression tests for the separate read-only forecasting engine."""
import numpy as np
import pytest

from services import qualification_forecast as F
from services import qualification_forecast_rich as V
from handlers import qualification_race as H


def stage(base,fixtures,cutoff,records=None,previous=None,published=None,revision="test"):
    ids=sorted(base)
    table=[dict(id=t,name=f"Team {t}",short_name=f"T{t}",rank=i,points=base[t],
                remaining=sum(t in (a,b) for _,a,b in fixtures),nrr=0.0,
                played=0,won=0,lost=0,tied=0,no_result=0,max_points=base[t]+2*sum(t in (a,b) for _,a,b in fixtures))
           for i,t in enumerate(sorted(ids,key=lambda t:-base[t]),1)]
    return dict(available=True,supported=True,tournament_id=710,stage_id=22,
                revision=revision,name="CMU",stage="League",base=tuple(sorted(base.items())),
                fixtures=tuple(fixtures),points=(2,1,0,1),published=published or {},
                forecast_records=tuple(records or [(t,0,0,0,0) for t in ids]),
                forecast_previous=previous,cutoffs=[("Super 8",cutoff)],table=table,
                fixture_rows=[dict(id=f,team1=a,team2=b,match_no=f,status="scheduled") for f,a,b in fixtures],
                updated="2026-12-08T15:00:00+00:00")


def by_team(result,tid):
    return next(x["cutoffs"][0] for x in result["teams"] if x["id"]==tid)


def test_joint_results_points_and_tie_share():
    args=((1,2),((1,0),(2,0)),((5,1,2),),(2,1,0,1),
          ((1,0,0,0,0),(2,0,0,0,0)),(1,),"neutral",30000)
    ids,p,w,events,results=F._simulate(*args)
    assert np.all(p.sum(axis=1)==2)
    assert np.all(w.sum(axis=1)==1)
    assert np.array_equal(p[:,0]==2,events[0]==0)
    assert np.allclose(results[1][1].sum(axis=1),1)
    assert F._simulate(*args)[1] is p
    # Tied points unresolved: each team shares half a slot.
    args=((1,2),((1,0),(2,0)),(),(2,1,0,1),
          ((1,0,0,0,0),(2,0,0,0,0)),(1,),"neutral",1000)
    _,_,_,_,results=F._simulate(*args)
    assert np.all(results[1][0]==False)
    assert np.all(results[1][1]==0.5)
    assert np.all(results[1][2]==True)


def test_two_team_conditional_results_and_no_false_clinch():
    data=stage({1:0,2:0},[(1,1,2)],1)
    result=F.forecast(data,1)
    entry=by_team(result,1)
    assert 48<entry["chance"]<52
    assert entry["proof"] not in ("Qualified","Eliminated")
    detail=result["detail"][0]
    assert detail["wins"][0]["chance"]==0
    assert detail["wins"][1]["chance"]==100
    assert detail["target"]["wins"]==1
    assert detail["impacts"][0]["support"]=="team1"
    assert detail["impacts"][0]["cases"][1]["chance"]==0
    assert detail["impacts"][0]["cases"][2]["chance"] is None
    assert V.chance(detail["wins"][1])==">99.9%"


def test_cmuseason6_165_fixtures_22_per_team_rare_wins():
    ids=list(range(1,16))
    pairs=[(a,b) for a in ids for b in ids if a<b]
    pairs += [(a,((a-1+offset)%15)+1) for a in ids for offset in range(1,5)]
    fixtures=[(i+1,a,b) for i,(a,b) in enumerate(pairs)]
    assert len(fixtures)==165
    data=stage(dict.fromkeys(ids,0),fixtures,8,revision="s6")
    assert all(r["remaining"]==22 for r in data["table"])
    output=F.forecast(data,1)
    assert output["samples"]==30000
    assert abs(sum(by_team(output,t)["chance"] for t in ids)-800)<2
    assert all(50<by_team(output,t)["chance"]<57 for t in ids)
    wins=output["detail"][0]["wins"]
    assert len(wins)==23
    assert wins[0]["points_min"]==wins[0]["points_max"]==0
    assert wins[22]["points_min"]==wins[22]["points_max"]==44
    assert wins[0]["sampling"]=="conditional" and wins[22]["sampling"]=="conditional"
    assert wins[22]["chance"]==100 and wins[0]["chance"]==0
    assert output["detail"][0]["target"] is not None
    assert len(output["detail"][0]["impacts"])==165
    assert all(r["lower"]<=r["chance"]<=r["upper"] for r in wins if r["chance"] is not None)


def test_model_strength_and_reconstructed_final_trend():
    records=[(1,10,1,0,0),(2,1,10,0,0)]
    data=stage({1:0,2:0},[(1,1,2)],1,records=records,revision="strength")
    assert by_team(F.forecast(data,model="strength"),1)["chance"]>80
    assert 48<by_team(F.forecast(data),1)["chance"]<52
    prior=dict(base=((1,0),(2,0)),fixtures=((1,1,2),),
               records=((1,0,0,0,0),(2,0,0,0,0)),match_no=1)
    data=stage({1:2,2:0},[],1,records=[(1,1,0,0,0),(2,0,1,0,0)],
               previous=prior,revision="final")
    output=F.forecast(data)
    assert output["trend_fixture"]==1
    assert by_team(output,1)["status"]=="Qualified"
    assert by_team(output,2)["status"]=="Eliminated"
    assert by_team(output,1)["trend"]>48
    assert by_team(output,2)["trend"]<-48


def test_published_tiebreak_overrides_simulation_and_unsupported_stage():
    data=stage({1:4,2:4},[],1,published={"Super 8":{2}},revision="published")
    output=F.forecast(data)
    assert by_team(output,1)["chance"]==0 and by_team(output,2)["chance"]==100
    assert by_team(output,2)["proof"]=="Qualified"
    assert not F.forecast({**data,"supported":False})["available"]


@pytest.mark.parametrize("query,expected",[
    ("TRC 2wins",("trc","neutral","w2",None)),
    ("TRC vs RAJ strength",("trc","strength","overview","raj")),
    ("live",("","neutral","live",None)),
    ("cutoff strength",("","strength","cutoff",None)),
    ("trends",("","neutral","trends",None)),
    ("TRC",("trc","neutral","overview",None)),
])
def test_command_parser(query,expected):
    assert H._parse_query(query)==expected


def test_compact_forecast_native_and_html():
    data=stage({1:0,2:0},[(1,1,2)],1)
    data["forecast"]=F.forecast(data)
    blocks=V.blocks(data)
    assert "Road to Super 8" in str(blocks)
    assert "CHANCE" in str(blocks) and "Still open" not in str(blocks)
    assert len(V.html(data))<3500
    assert not any(b["type"]=="buttons" for b in blocks)
