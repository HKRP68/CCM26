"""Read-only additions to the offline HTML report. Outcomes describe recorded
performance, never an estimated causal benefit of a captain's choice."""
from collections import defaultdict
from html import escape
import math


def e(value):
    return escape(str(value if value is not None else ""), quote=True)


def num(value):
    try:
        v=float(value)
        return v if math.isfinite(v) else None
    except (ValueError,TypeError):
        return None


def balls(value,bpu):
    """Scorecard overs are cricket notation, not decimal numbers."""
    if value is None:
        return None
    if isinstance(value,str) and value.endswith((" balls","b")):
        return num(value.split()[0].rstrip("b"))
    a, separator, b = str(value).partition(".")
    # The Hundred progress is a count of legal deliveries, not five-ball sets.
    if bpu == 5 and not separator:
        count = num(a)
        return int(count) if count is not None and count >= 0 and count.is_integer() else None
    full, part = num(a), num(b or 0)
    if full is None or part is None or full<0 or not 0<=part<bpu or not full.is_integer() or not part.is_integer():
        return None
    return int(full)*bpu+int(part)


def _table(headers, rows):
    return ("<div class='scroll'><table><thead><tr>"
        + "".join(f"<th>{e(h)}</th>" for h in headers)
        + "</tr></thead><tbody>"
        + "".join("<tr>"+"".join(f"<td>{e(v)}</td>" for v in row)+"</tr>" for row in rows)
        + "</tbody></table></div>")


def performance_summary(views, chase_history):
    """Selected events based on recorded numbers, not invented outcomes."""
    events=[]
    for v in views:
        runs=[(i,r) for i,x in enumerate(v.get("over_runs",[]),1) if (r:=num(x)) is not None]
        if runs:
            i,r=max(runs,key=lambda entry:entry[1])
            events.append((v["team"],f"{v['unit']} {i}",f"Highest scoring {v['unit'].lower()}: {r:g} runs"))
        wickets=v.get("wkt_by_over",{})
        if wickets:
            i,w=max(wickets.items(),key=lambda entry:entry[1])
            if w:
                events.append((v["team"],f"{v['unit']} {i}",f"Most wickets in one {v['unit'].lower()}: {w}"))
    trace=[]
    for item in chase_history or []:
        if isinstance(item,dict):
            index, chance=num(item.get("over")),num(item.get("chasing"))
            if index is not None and chance is not None and 0<=chance<=100:
                trace.append((index,chance))
    swings=[(b[0], a[1], b[1]) for a,b in zip(trace,trace[1:]) if b[0]==a[0]+1]
    if swings:
        i,a,b=max(swings,key=lambda x:abs(x[2]-x[1]))
        if a!=b:
            events.append(("Chase",f"{views[-1]['unit']} {i:g}",f"Largest recorded probability swing: {a:g}% → {b:g}% ({b-a:+g} pp)"))
    return _table(("Side","Period","Recorded highlight"),events) if events else ""


def captaincy_outcomes(views):
    from engine.approach_modifiers import batting_label,bowling_label
    sections=[]
    for view in views:
        groups=defaultdict(lambda:[0,0,0])
        for over in view.get("approaches",[]):
            if not isinstance(over,dict):
                continue
            r,w=num(over.get("runs")),num(over.get("wickets"))
            if r is None or w is None:
                continue
            for role, field, label in (("Batting","bat",batting_label),("Bowling","bowl",bowling_label)):
                if not over.get(field):
                    continue
                tally=groups[(role,label(over[field]))]
                tally[0]+=1;tally[1]+=r;tally[2]+=w
        if groups:
            rows=[(role,label,n,f"{r:g}",f"{w:g}",f"{r/n:.2f}")
                  for (role,label),(n,r,w) in sorted(groups.items())]
            sections.append(f"<h3>Batting innings: {e(view['team'])}</h3>"+
                _table(("Role","Approach","Recorded units","Runs","Wickets","Runs/unit"),rows))
    if sections:
        return "".join(sections)+("<p class='note'>Batting and bowling choices describe the same deliveries; "
            "runs and wickets are outcomes, not proof of tactical causation. Partial units count once.</p>")
    return ""


def player_impact(scorecard, bpu=6):
    """Transparent descriptive score: batting runs + 20 per wicket +
    runs saved against that innings' rate (when legal balls are recorded).
    Clamp bowling subtotal at zero; normalize highest observed impact to 10.
    Keep team+name identities separate, do not rank unplayed players."""
    if not scorecard or not scorecard.get("ok"):
        return ""
    totals=defaultdict(lambda:[0,0,0.0,False])
    for inn in scorecard.get("innings",[]):
        bat_team, bowl_team=inn.get("bat_team"),inn.get("bowl_team")
        inn_balls=balls(inn.get("overs"),bpu)
        inn_runs=num(inn.get("runs"))
        rate=inn_runs/inn_balls if inn_runs is not None and inn_balls else None
        for b in inn.get("batting",[]):
            r,faced=num(b.get("runs")),num(b.get("balls"))
            if bat_team and b.get("name") and r is not None and (r>0 or faced or b.get("out") is True):
                totals[(bat_team,b["name"])][0]+=r
        for b in inn.get("bowling",[]):
            w,r=num(b.get("wickets")),num(b.get("runs"))
            bowled=balls(b.get("overs"),bpu)
            if not (bowl_team and b.get("name") and w is not None and (bowled or w)):
                continue
            cell=totals[(bowl_team,b["name"])]
            cell[1]+=w
            if bowled and r is not None and rate is not None:
                cell[2]+=rate*bowled-r
                cell[3]=True
    if not totals:
        return ""
    ranked=[]
    for (team,name),(runs,wickets,saved,covered) in totals.items():
        raw=max(0,runs)+max(0,20*wickets+saved)
        ranked.append((raw,team,name,runs,wickets,saved,covered))
    ranked.sort(key=lambda x:(-x[0],x[1],x[2]))
    top=ranked[0][0]
    if top<=0:
        return ""
    rows=[(name,team,f"{r:g}",f"{w:g}",f"{s:+.1f}" if cov else "—",f"{10*raw/top:.1f}")
          for raw,team,name,r,w,s,cov in ranked]
    return _table(("Player","Team","Runs","Wickets","Runs saved*","Impact /10"),rows)+(
        "<p class='note'>Descriptive impact = batting runs + max(0, 20 × wickets + runs saved). "
        "Runs saved is the innings run rate per legal ball × balls bowled minus runs conceded; "
        "unavailable data is omitted. Highest observed total is 10. Fielding and unrecorded extras "
        "are not independently valued; this is not the official POTM or a rating change.</p>")
