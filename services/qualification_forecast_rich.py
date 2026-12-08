"""Compact forecast-first Rich Text / HTML views. No embedded buttons."""
from html import escape
from services import rich_message as R, qualification_race_rich as old

ICONS={"Qualified":"✅","Eliminated":"❌","Strong position":"🔵","On track":"🟢",
       "In contention":"🟡","In danger":"🟠","Long shot":"🔴"}

def chance(row):
    x=row.get("chance")
    if x is None:
        return "—"
    if row.get("proof") not in ("Qualified","Eliminated"):
        if x>=99.95: return ">99.9%"
        if x<=0.05: return "<0.1%"
    return f"{x:.1f}%"

def interval(row):
    if row.get("lower") is None:
        return f"Low sample ({row.get('samples',0)})"
    return f"{row['lower']:.1f}–{row['upper']:.1f}%"

def trend(value):
    return "—" if value is None else f"{value:+.1f}pp"

def header(data):
    f=data["forecast"]
    return [R.heading(f"🏁 Road to {f['primary']}",size=2),
            R.paragraph([R.bold(data["name"])," · ",data["stage"]]),
            R.footer(f"{f['samples']:,} simulations · {f['model'].title()} model")]

def _lookup(data):
    return {r["id"]:r for r in data["table"]}, {r["id"]:r["cutoffs"][0] for r in data["forecast"]["teams"]}

def _fixture(data, fid):
    return next((f for f in data["fixture_rows"] if f["id"]==fid),None)

def _outcome(data,fid,o):
    f=_fixture(data,fid)
    return old._outcome(f,o,old._names(data)) if f else o

def _match(data,fid):
    f=_fixture(data,fid)
    names=old._names(data)
    return f"M{f['match_no']} · {names.get(f['team1'],'TBD')} v {names.get(f['team2'],'TBD')}" if f else "Fixture"

def _impact(data, item):
    sub=[R.paragraph(R.bold(_match(data,item["fixture_id"])))]
    if item["support"]:
        sub.append(R.paragraph([R.bold("Helpful: "),_outcome(data,item["fixture_id"],item["support"]),
                                f" · {item['swing']:.1f}pp swing"]))
    sub.append(old._table(("RESULT","CHANCE","TIE RANGE"),
        [[_outcome(data,item["fixture_id"],c["outcome"]),chance(c),interval(c)] for c in item["cases"]],
        right=(1,2)))
    return sub

def _win_table(rows):
    return old._table(("WINS","PTS*","CHANCE","TIE RANGE"),
        [[str(r["wins"]), "—" if r["points_min"] is None else
          f"{r['points_min']:g}" if r["points_min"]==r["points_max"] else
          f"{r['points_min']:g}–{r['points_max']:g}",chance(r),interval(r)] for r in rows],right=(0,1,2,3))

def blocks(data,picker=False,view="overview"):
    f=data.get("forecast") or {}
    if not f.get("available"):
        return old.blocks(data,picker)
    teams,stats=_lookup(data)
    out=header(data)
    detail=data.get("detail")
    if view=="cutoff":
        out.append(R.heading("Projected qualification points",size=3))
        out.append(old._table(("STAGE","10th pct","Median","90th pct"),
            [[r["label"],f"{r['low']:g}",f"{r['median']:g}",f"{r['high']:g}"] for r in f["cutoffs"]],right=(1,2,3)))
        out.append(R.paragraph("The cutoff is the simulated points of the last qualifying place. Matching it may require a tiebreak."))
    elif view=="trends":
        out.append(R.heading("Qualification movers",size=3))
        if f["trend_fixture"] is None:
            out.append(R.paragraph("No reliable previous-result snapshot is available."))
        else:
            out.append(R.paragraph(f"Reconstructed before/after M{f['trend_fixture']} · percentage points"))
            order=sorted(teams,key=lambda t:-(stats[t]["trend"] or 0))
            out.append(old._table(("TEAM","CHANCE","CHANGE"),
                [[old._short(teams[t]),chance(stats[t]),trend(stats[t]["trend"])] for t in order],right=(1,2)))
    elif view=="live" and not detail:
        out.append(R.heading("Live qualification impact",size=3))
        scores={l["fixture_id"]:l for l in data.get("live",[])}
        for match in f.get("live",[])[:5]:
            fid=match["fixture_id"]
            out.append(R.paragraph(R.bold(_match(data,fid))))
            l=scores.get(fid)
            if l:
                out.append(R.paragraph(f"{l['batting']} {l['runs']}/{l['wickets']} · {l['overs']} overs" +
                           (f" · {l['legal_balls_remaining']} balls left" if l["legal_balls_remaining"] is not None else "")))
            out.append(old._table(("TEAM",_outcome(data,fid,"team1"),_outcome(data,fid,"team2")),
                [[old._short(teams[r["id"]]),chance(r["team1"]),chance(r["team2"])] for r in match["impacts"]],right=(1,2)))
        if not f.get("live"):
            out.append(R.paragraph("No live fixtures in this stage."))
        out.append(R.footer("Conditional final outcomes, not a live chase win predictor."))
    elif detail and f.get("detail"):
        team=detail["team"]
        t=team["id"]
        out.append(R.heading(team["name"],size=3))
        out.append(R.paragraph(f"#{team['rank']} · {team['points']:g} pts · {team['remaining']} left · NRR {team['nrr']:+.3f}"))
        for entry,d in zip(next(x["cutoffs"] for x in f["teams"] if x["id"]==t),f["detail"]):
            out.append(R.heading(f"{ICONS[entry['status']]} {chance(entry)} · {entry['status']}",size=3))
            out.append(R.paragraph(f"{entry['label']} · Tiebreak range {interval(entry)} · Change {trend(entry['trend'])}"))
            target=d["target"]
            if entry["proof"] in ("Qualified","Eliminated"):
                out.append(R.paragraph(R.bold("Mathematically "+entry["proof"].lower()+".")))
            elif target:
                out.append(R.paragraph([R.bold(f"Target: {target['wins']} more wins")," · at least 80% of sampled finishes clear the cutoff even on adverse points ties."]))
            else:
                out.append(R.paragraph("No sampled win count reaches the 80% conservative target."))
            if view.startswith("w") and view[1:].isdigit():
                selected=int(view[1:])
                out.append(_win_table([r for r in d["wins"] if r["wins"]==selected]) if selected<=team["remaining"] else R.paragraph("Win count exceeds remaining matches."))
            elif view.startswith("v") and view[1:].isdigit():
                opponent=int(view[1:])
                matches=[x for x in d["impacts"] if x["own"] and opponent in
                         (_fixture(data,x["fixture_id"])["team1"],_fixture(data,x["fixture_id"])["team2"])]
                for item in matches[:10]:
                    out.extend(_impact(data,item))
                if not matches: out.append(R.paragraph("No remaining fixture against that opponent."))
            else:
                out.append(R.details(R.bold("🎯 What if we win?"),[_win_table(d["wins"]),
                    R.footer("PTS* = sampled final points range for exactly this many wins.")],is_open=True))
                rivals=[x for x in d["impacts"] if not x["own"] and x["support"]]
                if rivals:
                    sub=[]
                    for x in rivals[:4]: sub.extend(_impact(data,x))
                    out.append(R.details(R.bold("🤝 Who to support"),sub))
                else: out.append(R.paragraph("No decisive rival swing of at least 1 percentage point found."))
                own=[x for x in d["impacts"] if x["own"]]
                if own:
                    sub=[]
                    for x in own[:5]: sub.extend(_impact(data,x))
                    out.append(R.details(R.bold("🏏 Key remaining fixtures"),sub))
        out.append(R.details(R.bold("📐 NRR & mathematical possibilities"),
            [R.paragraph(f["nrr_note"]),*old._expanded(data)]))
    else:
        out.append(old._table(("#","TEAM","PTS","CHANCE","Δ pp"),
            [[str(r["rank"]),f"{ICONS[stats[r['id']]['status']]} {old._short(r)}",
              f"{r['points']:g}",R.bold(chance(stats[r["id"]])),trend(stats[r["id"]]["trend"])]
             for r in data["table"][:32]],right=(2,3,4),center=(0,)))
        primary=f["cutoffs"][0]
        out.append(R.paragraph([R.bold(f"Projected cutoff: {primary['median']:g} pts"),
                                 f" · middle 80%: {primary['low']:g}–{primary['high']:g}"]))
        out.append(R.paragraph("Select a matching team below." if picker else "Tap a team for target wins and rival impacts."))
    out.append(R.footer("Estimated only · ✅/❌ are mathematical proofs. Equal-point ties split remaining places."))
    out.append(R.footer(f["assumption"]))
    out.append(R.footer(f"Official snapshot · {data['updated'][:19]} UTC"))
    return out

def html(data,picker=False,view="overview"):
    """Compact fallback, including main forecast data; no duplicate messages."""
    f=data.get("forecast") or {}
    if not f.get("available"):
        return None
    # Flatten native blocks into the legacy HTML supported by Telegram.
    # Compact enough for one message: collapse secondary sections to summaries.
    def plain(v):
        if isinstance(v,list): return "".join(plain(x) for x in v)
        if isinstance(v,dict): return plain(v.get("text",v.get("summary","")))
        return str(v or "")
    lines=[]
    for b in blocks(data,picker,view):
        kind=b["type"]
        if kind=="table":
            for row in b["cells"]:
                lines.append(escape(" · ".join(plain(c.get("text")) for c in row)))
        elif kind=="details":
            if b.get("is_open"):
                lines.append("<b>"+escape(plain(b["summary"]))+"</b>")
                for child in b["blocks"]:
                    if child["type"]=="table":
                        for row in child["cells"]:
                            lines.append(escape(" · ".join(plain(c.get("text")) for c in row)))
            else:
                lines.append(escape(plain(b["summary"]))+" · see Mini App")
        else:
            v=escape(plain(b.get("text")))
            lines.append("<b>"+v+"</b>" if kind=="heading" else v)
    result=[]
    length=0
    for line in lines:
        if length+len(line)>3450:
            result.append("More detail in the Mini App.")
            break
        result.append(line)
        length+=len(line)+1
    return "\n".join(result)
