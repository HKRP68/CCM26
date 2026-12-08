"""Read-only, deterministic Monte Carlo points forecast.

Each simulated fixture awards both teams from ONE outcome. Equal-point cutoff
ties give a pessimistic/optimistic envelope and a clearly labelled uniform
tie-share estimate; no invented NRR scores or official rank probabilities.
"""
import hashlib
import logging
from functools import lru_cache
from threading import RLock

logger = logging.getLogger(__name__)
SAMPLES = 30000
MIN_CONDITIONAL = 100
MODELS = ("neutral", "strength")
_LOCK = RLock()


def _seed(scope, fid):
    return int.from_bytes(hashlib.sha256(repr((scope, fid)).encode()).digest()[:8], "big")


def _status(chance, proof):
    if proof in ("Qualified", "Eliminated"):
        return proof
    if chance >= 85:
        return "Strong position"
    if chance >= 65:
        return "On track"
    if chance >= 35:
        return "In contention"
    if chance >= 15:
        return "In danger"
    return "Long shot"


@lru_cache(maxsize=4)
def _simulate(scope, base, fixtures, points, records, cutoffs, model, samples):
    import numpy as np
    ids = tuple(t for t, _ in base)
    pos = {t: i for i,t in enumerate(ids)}
    n = len(ids)
    p = np.tile(np.array([v for _,v in base], dtype=np.float64), (samples,1))
    w = np.zeros((samples,n), dtype=np.int16)
    outcomes = np.empty((len(fixtures),samples), dtype=np.uint8)
    stats = {t:(won,lost,tied,nr) for t,won,lost,tied,nr in records}
    total = sum(sum(r) for r in stats.values()) / 2
    # Stage empirical tie/NR frequencies; weak prior of 20 decisive fixtures.
    tie = sum(r[2] for r in stats.values()) / 2 / (total+20)
    nr = sum(r[3] for r in stats.values()) / 2 / (total+20)
    odds = {t:(r[0]+5)/(r[1]+5) for t,r in stats.items()}
    for j,(fid,a,b) in enumerate(fixtures):
        x,y = pos[a],pos[b]
        share = 0.5 if model == "neutral" else odds[a]/(odds[a]+odds[b])
        pa = (1-tie-nr)*share
        pb = (1-tie-nr)*(1-share)
        u = np.random.default_rng(_seed(scope,fid)).random(samples)
        o = np.where(u<pa,0,np.where(u<pa+pb,1,np.where(u<pa+pb+tie,2,3)))
        outcomes[j] = o
        win,draw,loss,no_result = points
        p[:,x] += np.choose(o,[win,loss,draw,no_result])
        p[:,y] += np.choose(o,[loss,win,draw,no_result])
        w[:,x] += o==0
        w[:,y] += o==1
    sorted_points = np.sort(p,axis=1)
    # A share of available places, conditional on equal-points teams being
    # exchangeable; official NRR, H2H and priority may disagree.
    results = {}
    for cutoff in cutoffs:
        threshold = sorted_points[:,-cutoff]
        higher = (p>threshold[:,None]).sum(axis=1)
        equal = (p==threshold[:,None]).sum(axis=1)
        share = (cutoff-higher)/equal
        lower = (p>threshold[:,None]) | ((p==threshold[:,None]) & (share[:,None]==1))
        upper = p>=threshold[:,None]
        estimate = np.where(lower,1.,np.where(upper,share[:,None],0.))
        results[cutoff] = (lower,estimate,upper,threshold)
    return ids,p,w,outcomes,results


def _pct(x):
    return round(float(x)*100,1)


def _summary(result, col, mask=None):
    lo,mid,hi,_ = result
    if mask is None:
        count = len(mid)
        values = [a[:,col].mean() for a in (lo,mid,hi)]
    else:
        count = int(mask.sum())
        if count < MIN_CONDITIONAL:
            return dict(samples=count, chance=None, lower=None, upper=None)
        values = [a[mask,col].mean() for a in (lo,mid,hi)]
    return dict(samples=count, lower=_pct(values[0]),chance=_pct(values[1]),upper=_pct(values[2]))


def _inputs(data, model):
    return ((data["tournament_id"],data["stage_id"]), tuple(data["base"]),
            tuple(data["fixtures"]),tuple(data["points"]),tuple(data["forecast_records"]),
            tuple(sorted({n for _,n in data["cutoffs"]})),model,SAMPLES)


def _run(args):
    with _LOCK:
        return _simulate(*args)


def forecast(data, team_id=None, model="neutral"):
    if model not in MODELS:
        raise ValueError("Choose neutral or strength forecast.")
    if not data.get("supported") or not data.get("forecast_records"):
        return dict(available=False, reason="Forecast unavailable for this stage.")
    if len(data["fixtures"])>400 or len(data["table"])>32:
        return dict(available=False, reason="Schedule exceeds the interactive forecast limit.")
    from services import qualification_race as race
    try:
        import numpy as np
    except ImportError:
        return dict(available=False, reason="Forecast runtime unavailable; mathematical race remains available.")
    if any(n<1 or n>len(data["table"]) for _,n in data["cutoffs"]):
        return dict(available=False,reason="Invalid cutoff.")
    args = _inputs(data,model)
    ids,p,w,outcomes,results = _run(args)
    primary_label,primary = data["cutoffs"][0]
    prior = data.get("forecast_previous")
    previous = None
    if prior and data["fixtures"] and not data["published"]:
        prev_args = list(args)
        prev_args[1:3] = [tuple(prior["base"]),tuple(prior["fixtures"])]
        prev_args[4] = tuple(prior["records"])
        previous = _run(tuple(prev_args))[4]
    rows = {r["id"]:r for r in data["table"]}
    output = dict(available=True,model=model,samples=SAMPLES,primary=primary_label,
                  assumption="Neutral decisive results 50/50" if model=="neutral" else
                  "Stage win/loss strength with a 5-win/5-loss prior; not calibrated",
                  tie_assumption="Tie/no-result rates from stage results with 20 decisive prior fixtures.",
                  nrr_note="Equal-point cutoff ties are unresolved: chance splits available places equally; lower–upper shows all possible tiebreak allocations. Not an NRR forecast.",
                  cutoffs=[],teams=[],trend_fixture=prior["match_no"] if previous is not None else None)
    for label,cutoff in data["cutoffs"]:
        result = results[cutoff]
        threshold = result[3]
        q = np.quantile(threshold,[.1,.5,.9],method="nearest")
        output["cutoffs"].append(dict(label=label,cutoff=cutoff,low=float(q[0]),median=float(q[1]),high=float(q[2])))
    for col,t in enumerate(ids):
        entries=[]
        for label,cutoff in data["cutoffs"]:
            result=results[cutoff]
            if label in data["published"]:
                proof="Qualified" if t in data["published"][label] else "Eliminated"
            elif not data["fixtures"]:
                proof="Qualified" if rows[t]["rank"]<=cutoff else "Eliminated"
            else:
                best,worst,wins,_=race._solve(data["base"],data["fixtures"],data["points"],t,cutoff,
                    scope=(data["tournament_id"],data["stage_id"],data["revision"]))
                proof=race._status(best,worst,wins,cutoff)
            entry=_summary(result,col)
            if proof in ("Qualified","Eliminated"):
                value=100. if proof=="Qualified" else 0.
                entry.update(chance=value,lower=value,upper=value)
            # A finite sample of zero or all successes is not a clinch proof.
            entry.update(label=label,cutoff=cutoff,proof=proof,status=_status(entry["chance"],proof))
            if previous is not None:
                entry["trend"]=round(entry["chance"]-_summary(previous[cutoff],col)["chance"],1)
            else:
                entry["trend"]=None
            entries.append(entry)
        output["teams"].append(dict(id=t,cutoffs=entries))
    if team_id is None:
        # Live command gets the most impacted teams across actual live fixtures.
        live_ids={f["id"] for f in data["fixture_rows"] if f["status"]=="live"}
        output["live"]=[]
        for j,(fid,a,b) in enumerate(data["fixtures"]):
            if fid not in live_ids:
                continue
            impacts=[]
            for col,t in enumerate(ids):
                first=_summary(results[primary],col,outcomes[j]==0)
                second=_summary(results[primary],col,outcomes[j]==1)
                if first["chance"] is not None and second["chance"] is not None:
                    impacts.append(dict(id=t,team1=first,team2=second,
                                        swing=round(abs(first["chance"]-second["chance"]),1)))
            output["live"].append(dict(fixture_id=fid,impacts=sorted(impacts,key=lambda r:-r["swing"])[:5]))
        return output

    col=ids.index(team_id)
    team=rows[team_id]
    own=[j for j,(_,a,b) in enumerate(data["fixtures"]) if team_id in (a,b)]
    own_set=set(own)
    detail=[]
    for label,cutoff in data["cutoffs"]:
        result=results[cutoff]
        entry=next(x for x in output["teams"] if x["id"]==team_id)["cutoffs"]
        proof=next(x["proof"] for x in entry if x["label"]==label)
        def summarise(mask):
            value=_summary(result,col,mask)
            if proof in ("Qualified","Eliminated") and value["chance"] is not None:
                v=100. if proof=="Qualified" else 0.
                value.update(chance=v,lower=v,upper=v)
            return value
        scenarios=[]
        for count in range(len(own)+1):
            row=summarise(w[:,col]==count)
            if row["samples"] == 0:
                min_pts=max_pts=None
            else:
                selected=p[w[:,col]==count,col]
                min_pts,max_pts=float(selected.min()),float(selected.max())
            scenarios.append(dict(wins=count,points_min=min_pts,points_max=max_pts,**row))
        target=next((x for x in scenarios if x["lower"] is not None and x["lower"]>=80),None)
        impacts=[]
        for j,(fid,a,b) in enumerate(data["fixtures"]):
            cases=[dict(outcome=o,**summarise(outcomes[j]==k))
                   for k,o in enumerate(race.OUTCOMES)]
            decisive=[c for c in cases[:2] if c["chance"] is not None]
            swing=round(abs(decisive[0]["chance"]-decisive[1]["chance"]),1) if len(decisive)==2 else None
            support=max(decisive,key=lambda c:c["chance"])["outcome"] if swing is not None and swing>=1 else None
            impacts.append(dict(fixture_id=fid,own=j in own_set,cases=cases,swing=swing,support=support))
        impacts.sort(key=lambda i:(-(i["swing"] if i["swing"] is not None else -1),i["fixture_id"]))
        detail.append(dict(label=label,cutoff=cutoff,wins=scenarios,target=target,impacts=impacts))
    output["detail"]=detail
    return output
