"""Super Over drama: committed evidence, not scripted results.

V3 boundaries, wickets and extras remain exactly unchanged. Small, capped
rotation shifts respond to real same-innings momentum and execution. The
chase equation is used for presentation, not a close-finish steering hook.
"""
VERSION = "so-tactics-v3-drama"
DRAMA_VERSION = "so-drama-v1"
MAX_SHIFT = 2.0  # percentage points, shared per delivery
ROTATION = ("dot","1","2")


def _boundary(row):
    return bool(row.get("legal") and not row.get("wicket")
                and not row.get("extra") and row.get("runs") in (4,6))


def _quiet(row):
    return bool(row.get("legal") and (row.get("wicket") or
                (not row.get("extra") and row.get("runs")==0)))


def context(history, *, legal, runs, wickets, target=None, free_hit=False,
            striker=None):
    """Use only the committed delivery log and the current score."""
    left=max(0,6-int(legal))
    need=None if target is None else max(0,int(target)-int(runs))
    prior=[row for row in history if isinstance(row,dict) and row.get("legal")][-2:]
    # A new batter does not inherit their partner's hot hand.
    flow=(len(prior)==2 and striker is not None and
          all(_boundary(row) and row.get("batter")==striker for row in prior))
    control=len(prior)==2 and all(_quiet(row) for row in prior)
    momentum="batting" if flow else "bowling" if control else "neutral"
    if left==0 or wickets>=2 or (need is not None and need==0):
        stage="complete"
    elif left==1:
        stage="final_ball"
    elif left==2:
        stage="clutch"
    elif wickets==1:
        stage="last_wicket"
    elif legal==0:
        stage="opening"
    else:
        stage="middle"
    return dict(version=DRAMA_VERSION,stage=stage,momentum=momentum,
                ballsLeft=left,runsNeeded=need,wicketsLeft=max(0,2-int(wickets)),
                freeHit=bool(free_hit),priorLegal=len(prior))


def apply(probs, ctx, *, shot, tactical_score, duel_state):
    """One bounded, conserved transfer. No dependence on required runs.

    Positive shifts reward controlled rotation after a real hot hand or
    good late execution. Negative shifts reflect bowling control only if
    the shot is mismatched and the duel is beaten. No boundary/wicket boost,
    no special winning-ball probability and no post-sampling replacement.
    """
    info=dict(ctx or {})
    info.update(version=DRAMA_VERSION,shift=0.0,reason="none")
    if not ctx or ctx.get("stage")=="complete" or tactical_score is None or shot=="Defend":
        return info
    delta=0.0
    reasons=[]
    suitable=tactical_score>=.75 and shot in ("Drive","Flick","Cut","Pull","Sweep")
    if ctx.get("momentum")=="batting" and suitable and duel_state in ("contained","punished"):
        delta+=1.25
        reasons.append("batting_flow")
    if ctx.get("momentum")=="bowling" and tactical_score<=-.75 and duel_state=="beaten":
        delta-=1.0
        reasons.append("bowling_control")
    # Identical finishing-phase rule in setting and chasing innings. The
    # actual target, winner, team name and chance of a tie are never inputs.
    if ctx.get("stage") in ("clutch","final_ball"):
        if suitable and duel_state=="punished":
            delta+=.75
            reasons.append("late_execution")
        elif tactical_score<=-.75 and duel_state=="beaten":
            delta-=.50
            reasons.append("late_mistiming")
    delta=max(-MAX_SHIFT,min(MAX_SHIFT,delta))
    if delta>0:
        moved=min(delta,probs["dot"]*.20)
        probs["dot"]-=moved
        probs["1"]+=moved*.70
        probs["2"]+=moved*.30
    elif delta<0:
        moved=-min(-delta,probs["1"]*.12)
        probs["1"]+=moved
        probs["dot"]-=moved
    else:
        moved=0.0
    info["shift"]=round(moved,5)
    info["reason"]="+".join(reasons) if moved else "none"
    return info


def headline(ctx):
    """Factual pre-ball match situation; no claim about future outcomes."""
    if ctx["stage"]=="complete":
        return "Innings complete"
    left=ctx["ballsLeft"]
    need=ctx["runsNeeded"]
    if need is None:
        text="Final delivery to set the target" if left==1 else f"{left} legal balls to set the target"
    else:
        text=f"{need} to win from {left} legal ball" + ("" if left==1 else "s")
        if left==1 and need>1:
            text+=f" · {need-1} to tie"
    if ctx["wicketsLeft"]==1:
        text+=" · last wicket"
    if ctx["freeHit"]:
        text+=" · free hit"
    return text


def highlight(history, *, target=None):
    """Label actual committed events, including winning extras and ties."""
    if not history:
        return None
    last=history[-1]
    score=last.get("scoreRuns",0)
    legal=last.get("legalBalls",0)
    wickets=last.get("scoreWickets",0)
    if target is not None and score>=target:
        return "CHASE COMPLETE — winning boundary!" if _boundary(last) else "CHASE COMPLETE — winning run(s)!"
    if target is not None and score==target-1 and (legal>=6 or wickets>=2):
        return "SCORES LEVEL — Super Over tied."
    if wickets>=2:
        return "SECOND WICKET — innings over."
    if last.get("wicket"):
        return ("WICKET ON THE FINAL BALL — innings over."
                if legal>=6 else "BIG WICKET — one wicket remaining.")
    if last.get("extra")=="No Ball":
        return "NO BALL — the next legal delivery is a free hit."
    if last.get("extra")=="Wide":
        return "EXTRA DELIVERY — the wide must be re-bowled."
    prior=[b for b in history[:-1] if b.get("legal")][-2:]
    if _boundary(last) and len(prior)==2 and all(_quiet(b) for b in prior):
        return "BREAKTHROUGH BOUNDARY — after two quiet deliveries."
    if _boundary(last) and prior and _boundary(prior[-1]):
        return "BACK-TO-BACK BOUNDARIES!"
    if legal==6:
        return "SIX LEGAL BALLS — innings complete."
    return None
