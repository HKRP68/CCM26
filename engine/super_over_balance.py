"""Versioned Super Over-only balance adjustments.

No RNG, score targets, forced outcomes, or change to the original tactical
matrix. Values are conservative design candidates, not fitted estimates.
"""
VERSION = "so-tactics-v2"
DUEL_STRENGTH = .55
SETTLING_STRENGTH = .50
LENGTH_ALIAS = {"Good Length":"Good","Full Length":"Full"}


def soften_duel(mults):
    """Keep the original execution state but soften conditional extremes."""
    return {k: (v if k=="extras" else 1 + DUEL_STRENGTH*(v-1))
            for k,v in mults.items()}


def settling(probs, original, balls_faced, batter_runs):
    """Half the first-six-ball penalty, preserving set-batter confidence."""
    before=dict(probs)
    original(probs,balls_faced,None)
    for k in probs:
        probs[k]=before[k]+SETTLING_STRENGTH*(probs[k]-before[k])
    original(probs,None,batter_runs)


def pattern(history, variation, length):
    """Read committed deliveries, including wides/no-balls.

    Same pace length counts even when variation changes. For spin, use
    actual named variation (unknown Surprise is never treated as known).
    No cross-innings carry; no mutation; survives JSON serialization.
    """
    def key(v,l):
        if l and l!="N/A":
            return "length",LENGTH_ALIAS.get(l,l)
        if v and v!="Surprise":
            return "spin",v
        return None
    current=key(variation,length)
    if current is None:
        return dict(kind=None,value=None,consecutive=0,recent=0,strength=0)
    previous=[key(x.get("variation"),x.get("length")) for x in history[-5:]
              if isinstance(x,dict)]
    consecutive=1
    for p in reversed(previous):
        if p!=current:
            break
        consecutive+=1
    recent=1+sum(p==current for p in previous)
    # Starts with third consecutive or fourth in the last six. Alternate
    # delivery variations do not reset a length. Caps at four steps.
    strength=min(4,max(0,consecutive-2,recent-3))
    return dict(kind=current[0],value=current[1],consecutive=consecutive,
                recent=recent,strength=strength)


def apply_predictability(probs, info, shot, tactical_score, *, free_hit=False):
    """Only redistribute ordinary dot/wicket mass into singles and doubles.

    Repetition lets a batter anticipate contact, not guarantee a boundary.
    A mismatched attacking shot gets only a quarter of the benefit; defence
    gets no scoring reward. Free-hit wicket and all extra mass unchanged.
    """
    strength=max(0,min(4,int(info.get("strength") or 0)))
    fit=.25 if tactical_score<-.75 else .65 if tactical_score<.75 else 1.0
    if shot=="Defend":
        fit=0.0
    dot=probs["dot"]*.045*strength*fit
    wicket=0 if free_hit else probs["W"]*.025*strength*fit
    probs["dot"]-=dot
    probs["W"]-=wicket
    probs["1"]+=(dot+wicket)*.72
    probs["2"]+=(dot+wicket)*.28
    return dict(info,fit_factor=fit,dot_shift=round(dot,5),wicket_shift=round(wicket,5))


def commentary(oc, batter, bowler, shot):
    """Evidence-only commentary: distinguish attempted stroke and outcome."""
    stroke=shot or "shot"
    attempt=f"{batter} attempts the {stroke}"
    r=int(oc.get("runs") or 0)
    extra=oc.get("extra_type")
    out=bool(oc.get("batter_out") or oc.get("type")=="wicket")
    if out:
        how=oc.get("wicket_type") or oc.get("how") or "out"
        if how=="Run Out":
            suffix=(f" {r} completed run(s)." if r else "")
            if extra=="No Ball":
                suffix+=" One no-ball penalty; free hit next."
            elif extra=="Wide":
                suffix+=" Wide penalty counts."
            return f"RUN OUT! {batter} is out of the crease.{suffix} No bowler wicket."
        return f"OUT! {attempt} and is dismissed ({how}) by {bowler}."
    if oc.get("disallowed_wicket"):
        reason="NO BALL" if extra=="No Ball" else "FREE HIT"
        suffix=f" {r} run(s) off the bat." if r else ""
        if extra=="No Ball":
            suffix+=" One penalty run; free hit next."
        return f"{attempt}: {oc['disallowed_wicket']}, but {reason}! No wicket.{suffix}"
    if extra=="Wide":
        return f"WIDE from {bowler}. {r+1} extra run(s); delivery must be re-bowled."
    if extra=="No Ball":
        suffix=f"{r} run(s) off the bat." if r not in (4,6) else ("FOUR off the bat!" if r==4 else "SIX off the bat!")
        return f"NO BALL! {attempt}. {suffix} {r+1} total run(s); free hit next."
    if extra:
        return f"{extra}: {r} extra run(s)."
    if oc.get("dropped_catch"):
        return f"DROPPED! {attempt}; {batter} survives and scores {r}."
    if oc.get("misfield"):
        return f"{attempt}; a misfield allows {r} run(s)."
    if r==0:
        return f"{attempt}, but no run." if shot!="Defend" else f"{batter} defends. Dot ball."
    if r==4:
        return f"FOUR! {batter} scores a boundary with the {stroke}."
    if r==6:
        return f"SIX! {batter} clears the rope with the {stroke}."
    return f"{attempt} and takes {r} run(s)."
