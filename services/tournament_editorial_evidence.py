"""Recorded scorecard and delivery evidence for tournament editorials."""
from collections import defaultdict
import json

def scorecard(fixture):
    try:
        rows=json.loads(fixture.scorecard_json or "[]")
        return [r for r in rows if isinstance(r,dict)] if isinstance(rows,list) else []
    except (ValueError,TypeError):
        return []

def nonnegative(v):
    return type(v) is int and v>=0

def player_facts(rows, per_team=4):
    grouped=defaultdict(list)
    for r in rows:
        if isinstance(r.get("name"),str) and isinstance(r.get("team_name"),str):
            grouped[r["team_name"]].append(r)
    facts=[]
    for team, players in grouped.items():
        bat=sorted((r for r in players if nonnegative(r.get("bat_runs")) and nonnegative(r.get("bat_balls")) and r["bat_balls"]>0),
                   key=lambda r:(-r["bat_runs"],r["bat_balls"],r["name"]))[:per_team]
        bowl=sorted((r for r in players if nonnegative(r.get("bowl_wickets")) and nonnegative(r.get("bowl_runs"))
                     and nonnegative(r.get("bowl_balls")) and r["bowl_balls"]>0),
                    key=lambda r:(-r["bowl_wickets"],r["bowl_runs"]/r["bowl_balls"],r["name"]))[:per_team]
        for r in bat:
            facts.append(f"{team} batting: {r['name']} {r['bat_runs']} runs off {r['bat_balls']} balls, strike rate {100*r['bat_runs']/r['bat_balls']:.2f}."
                         + (f" {r['bat_fours']} fours, {r['bat_sixes']} sixes." if nonnegative(r.get("bat_fours")) and nonnegative(r.get("bat_sixes")) else ""))
        for r in bowl:
            facts.append(f"{team} bowling: {r['name']} {r['bowl_wickets']} wickets for {r['bowl_runs']} runs in {r['bowl_balls']} legal balls.")
    return facts

def match_facts(fixture):
    """Use exact totals, then replay each observed innings before phase claims."""
    from engine.context_commentary import build_feed,MAX_EVENTS
    rows=scorecard(fixture)
    facts=[]
    detail=next((r.get("record_detail") for r in rows if isinstance(r.get("record_detail"),dict)),None)
    for i in (1,2):
        runs,wickets,balls=(getattr(fixture,f"inn{i}_{key}",None) for key in ("runs","wickets","balls"))
        if all(nonnegative(x) for x in (runs,wickets,balls)):
            facts.append(f"Recorded innings {i}: {runs}/{wickets} in {balls} legal balls.")
        if detail is None or not all(nonnegative(x) for x in (runs,wickets,balls)):
            continue
        feed=build_feed(detail,innings=i,runs=runs,wickets=wickets,legal_balls=balls,limit=MAX_EVENTS)
        if not feed:
            facts.append(f"Innings {i}: ball-by-ball evidence unavailable or unreconciled; no phase analysis.")
            continue
        events=[e for e in detail["deliveries"] if e["innings"]==i]
        totals=defaultdict(lambda:[0,0,0,0])
        stands=defaultdict(lambda:[0,0])
        overs=defaultdict(lambda:[0,0])
        for row,event in zip(feed,events):
            phase=event.get("phase")
            if phase in ("powerplay","middle","death"):
                a=totals[phase];a[0]+=event["team_runs"];a[1]+=int(event["wicket"])
                a[2]+=int(event["legal"]);a[3]+=int(event["legal"] and event["team_runs"]==0 and not event["wicket"])
            a=overs[row.over_number];a[0]+=event["team_runs"];a[1]+=int(event["wicket"])
            pair=event.get("pair")
            if isinstance(pair,list) and len(pair)==2 and all(isinstance(p,dict) and p.get("rid") is not None and p.get("name") for p in pair):
                names=tuple(sorted((str(p["rid"]),str(p["name"])) for p in pair))
                if names[0][0]!=names[1][0]:
                    a=stands[(event["wicket_number"],names)];a[0]+=event["team_runs"];a[1]+=int(event["legal"])
        team=next((e.get("team") for e in events if e.get("team")),f"Innings {i}")
        for phase in ("powerplay","middle","death"):
            if phase in totals:
                r,w,b,d=totals[phase];facts.append(f"Innings {i}, {team}, {phase}: {r} runs, {w} wickets lost, {b} legal balls, {d} non-wicket dot balls.")
        for (wk,names),(r,b) in sorted(stands.items(),key=lambda x:-x[1][0])[:2]:
            if r>0:
                facts.append(f"Innings {i}: {names[0][1]} and {names[1][1]} added {r} runs in {b} legal balls for wicket {wk}.")
        for over,(r,w) in sorted(overs.items(),key=lambda x:(-x[1][0],x[0]))[:2]:
            facts.append(f"Innings {i} over {over}: {r} runs, {w} wickets lost.")
    if nonnegative(getattr(fixture,"inn1_runs",None)) and nonnegative(getattr(fixture,"inn2_runs",None)):
        facts.append(f"Difference between recorded innings totals: {abs(fixture.inn1_runs-fixture.inn2_runs)} runs (not necessarily official winning margin).")
    facts.extend(player_facts(rows))
    return facts

def recent_performers(fixtures, max_rows=10):
    rows=[]
    for f in fixtures:
        if not getattr(f,"is_simulated",False):
            rows.extend(scorecard(f))
    totals=defaultdict(lambda:[0,0,0,0,0])
    incomplete=defaultdict(set)
    for r in rows:
        if not r.get("name") or not r.get("team_name"): continue
        # Aggregate only matching player identity within the team.
        k=(str(r.get("player_id") or r["name"]),str(r["name"]),str(r["team_name"]))
        a=totals[k]
        for i,k2 in enumerate(("bat_runs","bat_balls","bowl_wickets","bowl_balls","bowl_runs")):
            if nonnegative(r.get(k2)):
                a[i]+=r[k2]
            else:
                incomplete[k].add(i)
    facts=[]
    batting=[(k,a) for k,a in totals.items() if a[1]>0 and not incomplete[k].intersection((0,1))]
    bowling=[(k,a) for k,a in totals.items() if a[3]>0 and a[2]>0 and not incomplete[k].intersection((2,3,4))]
    for (_,name,team),a in sorted(batting,key=lambda x:(-x[1][0],x[0]))[:max_rows//2]:
        facts.append(f"Recorded batting in selected fixtures: {name}, {team}, {a[0]} runs from {a[1]} balls.")
    for (_,name,team),a in sorted(bowling,key=lambda x:(-x[1][2],x[1][4],x[0]))[:max_rows//2]:
        facts.append(f"Recorded bowling in selected fixtures: {name}, {team}, {a[2]} wickets for {a[4]} runs in {a[3]} balls.")
    return facts
