"""Match-local confidence carryover. No persistent card edits or forced results."""
from collections import Counter
import math

VERSION = "so-tactics-v4"
NEUTRAL = 60.0
FORM_VERSION = "so-confidence-v1"


def clamp(v, low, high):
    return max(low,min(high,v))


def number(value):
    try:
        v=float(value or 0)
        return v if math.isfinite(v) else 0.0
    except (ValueError,TypeError):
        return 0.0


def key(player):
    rid=player.get("roster_id")
    return "r:"+str(rid) if rid is not None else "n:"+str(player.get("name") or "")


def empty():
    return {"bat":{},"bowl":{}}


def neutral():
    return dict(score=NEUTRAL,source="no_evidence",line="No recorded performance",balls=0)


def profile(stat, role, baseline=1.5):
    """Sample-size shrinkage toward neutral; baseline is actual innings rate."""
    if not isinstance(stat,dict):
        return neutral()
    b=max(0,number(stat.get("balls")))
    r=max(0,number(stat.get("runs")))
    if not b:
        return neutral()
    base=clamp(number(baseline),.7,2.4)
    if role=="bat":
        fours=max(0,number(stat.get("fours")))
        sixes=max(0,number(stat.get("sixes")))
        rate=r/b
        volume=min(24,r*.32)
        tempo=clamp(42*(rate/base-1),-35,30)
        boundary=min(9,9*(4*fours+6*sixes)/max(1,r))
        raw=tempo+volume+boundary
        # A duck or very short dismissal has limited, not decisive, evidence.
        if stat.get("out") and r<10:
            raw-=8
        score=NEUTRAL+raw*b/(b+8)
        line=f"{int(r)} ({int(b)})"
    else:
        w=max(0,number(stat.get("wickets")))
        econ=r/b
        raw=clamp(40*(1-econ/base),-35,28)+min(36,13*w)
        # Dots and last spell are used only where actually recorded.
        if "dots" in stat:
            raw+=clamp((number(stat["dots"])/b-.30)*18,-6,8)
        if "last_over_wickets" in stat:
            raw+=min(6,3*max(0,number(stat["last_over_wickets"])))
        score=NEUTRAL+raw*b/(b+8)
        line=f"{int(b)//6}.{int(b)%6}-{int(r)}-{int(w)}"
    return dict(score=round(clamp(score,20,100),2),source="regulation",
                line=line,balls=int(b),baseline=round(base,3))


def _build(players, stats, role, *, object_ids=False):
    """Roster keys for live state; sim stats are indexed by adapted object ID.
    No name-only match if the roster lacks IDs and names are ambiguous.
    """
    if not isinstance(stats,dict):
        return {}
    players=[p for p in (players or []) if isinstance(p,dict)]
    counts=Counter(key(p) for p in players)
    rows=[]
    for p in players:
        k=key(p)
        if counts[k]!=1 or k=="n:":
            continue
        lookup=id(p) if object_ids else p.get("roster_id")
        if lookup is None:
            continue
        st=stats.get(lookup,stats.get(str(lookup)))
        if isinstance(st,dict):
            rows.append((k,st))
    total_b=sum(max(0,number(st.get("balls"))) for _,st in rows)
    total_r=sum(max(0,number(st.get("runs"))) for _,st in rows)
    baseline=total_r/total_b if total_b else 1.5
    return {k:profile(st,role,baseline) for k,st in rows}


def from_state(state):
    """Freeze real regulation scorecard fields; standalone is always neutral."""
    a,b=state.get("bat_team_id"),state.get("bowl_team_id")
    result={str(a):empty(),str(b):empty()}
    if state.get("standalone_super_over") or state.get("innings")!=2 or a is None or b is None or a==b:
        return result
    for uid,role,xi,stats in (
        (b,"bat","inn1_bat_xi","inn1_bat_stats"),
        (a,"bowl","inn1_bowl_xi","inn1_bowl_stats"),
        (a,"bat","bat_xi","bat_stats"),
        (b,"bowl","bowl_xi","bowl_stats")):
        result[str(uid)][role]=_build(state.get(xi),state.get(stats),role)
    return result


def from_sim(inn1,inn2):
    """Sim's adapted object IDs are used only against its original objects."""
    def batting(inn):
        return _build(inn.get("order"),inn.get("bat_stats"),"bat",object_ids=True)
    def bowling(inn):
        # The same bowler appears once per over in bowl_plan, dedupe by ID.
        players=list({id(p):p for p in inn.get("bowl_plan",[]) if isinstance(p,dict)}.values())
        return _build(players,inn.get("bowl_stats"),"bowl",object_ids=True)
    return (dict(bat=batting(inn1),bowl=bowling(inn2)),
            dict(bat=batting(inn2),bowl=bowling(inn1)))


def lookup(form, role, player):
    return (form or {}).get(role,{}).get(key(player),neutral())


def _row_key(row,role):
    side="batter" if role=="bat" else "bowler"
    explicit=row.get(side+"ConfidenceKey")
    if explicit:
        return explicit
    rid=row.get(side+"RosterId")
    return "r:"+str(rid) if rid is not None else None


def effective(base,role,player,history=(),round_no=1):
    """Rebuild from committed evidence, not mutable increments. Replay-safe."""
    raw=number(base.get("score",NEUTRAL))
    decay=.85**max(0,int(round_no)-1)
    carry=NEUTRAL+(raw-NEUTRAL)*decay
    delta=0.0
    for row in history:
        if _row_key(row,role)!=key(player):
            continue
        extra=row.get("extra")
        legal=bool(row.get("legal"))
        wicket=bool(row.get("wicket"))
        run=number(row.get("runs"))
        if role=="bat":
            if wicket:
                event=-7
            elif not legal or extra:
                event=0
            elif run in (4,6):
                event=3
            elif run==0:
                event=-2
            else:
                event=.5
        else:
            if wicket and str(row.get("wicketType") or "").lower().replace(" ","")!="runout":
                event=6
            elif extra in ("Wide","No Ball"):
                event=-2
            elif legal and not extra and run in (4,6):
                event=-3
            elif legal and not extra and run==0:
                event=2
            else:
                event=0
        delta+=event*.8**max(0,int(round_no)-int(row.get("round") or round_no))
    delta=clamp(delta,-12,12)
    return dict(base,score=round(clamp(carry+delta,20,100),2),
                regulationScore=raw,liveDelta=round(delta,2),round=int(round_no))


def matchup(rows,bat,bowl,bat_team,bowl_team):
    """Only recorded regulation encounters with a minimum six legal balls."""
    if bat.get("roster_id") is None or bowl.get("roster_id") is None:
        return 0.0
    balls=runs=outs=0.0
    for row in rows or []:
        if not isinstance(row,dict):
            continue
        a,z=row.get("batter") or {},row.get("bowler") or {}
        if not isinstance(a,dict) or not isinstance(z,dict):
            continue
        if (str(a.get("roster_id"))==str(bat["roster_id"]) and
            str(z.get("roster_id"))==str(bowl["roster_id"]) and
            a.get("team")==bat_team and z.get("team")==bowl_team):
            balls+=number(row.get("legal_balls"))
            runs+=number(row.get("runs"))
            outs+=number(row.get("dismissals"))
    if balls<6:
        return 0.0
    return round(clamp(.012*(runs/balls-1.5)-.012*outs,-.03,.03)*balls/(balls+6),5)


def execution(ctx):
    """Temporary read/execute probability adjustments, not OVR increases."""
    ctx=ctx or {}
    bat=number((ctx.get("bat") or {}).get("score",NEUTRAL))
    bowl=number((ctx.get("bowl") or {}).get("score",NEUTRAL))
    return dict(version=FORM_VERSION,bat=ctx.get("bat") or neutral(),
                bowl=ctx.get("bowl") or neutral(),
                readShift=round(clamp((bat-NEUTRAL)*.003,-.12,.12)+clamp(number(ctx.get("matchup")),-.03,.03),5),
                executeShift=round(clamp((bowl-NEUTRAL)*.003,-.12,.12),5),
                settlingScale=round(clamp(.50-(bat-NEUTRAL)*.0125,0,.75),5),
                matchup=number(ctx.get("matchup")))


def settling(probs,original,balls_faced,batter_runs,scale):
    before=dict(probs)
    original(probs,balls_faced,None)
    for k in probs:
        probs[k]=before[k]+scale*(probs[k]-before[k])
    original(probs,None,batter_runs)


def label(p):
    score=p.get("score",NEUTRAL)
    return ("🔥" if score>=90 else "⚡" if score>=75 else
            "●" if score>=50 else "⚠" if score>=30 else "▼")
