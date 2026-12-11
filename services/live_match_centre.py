"""Public, read-only tournament match centre data and native Rich Text.

Only recorded scorecard fields are rendered. No private plans, model internals,
future balls or gameplay decisions are exposed. Points and NRR projections use
the same read-only Projection as the qualification Mini App.
"""
from html import escape
from collections import OrderedDict
from threading import RLock
import logging

from services import rich_message as R

logger = logging.getLogger(__name__)
_RANK_CACHE = OrderedDict()
_RANK_LOCK = RLock()
_RANK_LIMIT = 12


def eligible(state):
    return bool(state and state.get("tournament_id") and state.get("match_id")
                and not state.get("is_bot_match") and not state.get("official_event")
                and not state.get("stats_disabled"))


def _overs(balls):
    return f"{balls//6}.{balls%6}"


def _table(headers, rows, right=()):
    return R.table([[R.cell(R.bold(h),header=True,align="right" if i in right else "left")
                     for i,h in enumerate(headers)]]+
                   [[R.cell(str(v),align="right" if i in right else "left")
                     for i,v in enumerate(row)] for row in rows],
                   bordered=True,striped=True,compact=True)


def _mapping(session,state):
    from models import TournamentTeam
    from services.tournament_service import tournament_team_for_challenge_team
    result={}
    tid=int(state["tournament_id"])
    direct=state.get("tournament_tteam_by_user") or {}
    challenge=state.get("tournament_team_by_user") or {}
    for key in ("bat_team_id","bowl_team_id"):
        uid=state.get(key)
        if uid is None:
            continue
        rowid=direct.get(str(uid)) or direct.get(uid)
        cid=challenge.get(str(uid)) or challenge.get(uid)
        row=session.get(TournamentTeam,int(rowid)) if rowid else (
            tournament_team_for_challenge_team(session,tid,cid) if cid else None)
        if row and row.tournament_id==tid:
            result[key]=row.id
    return result


def capture(state, final=None):
    """Detach public facts synchronously; do not copy private approach state."""
    from services.match_webapp_service import approach_scorecard
    from services.tournament_service import _legal_balls, _collect_player_lines
    from copy import deepcopy
    card=approach_scorecard(state)
    # Only public scoreboard fields, NOT the record-detail / hidden plan data.
    innings=deepcopy(card["innings"])
    keys=("match_id","chat_id","tournament_id","tournament_name","reserved_fixture_id",
          "bat_team_id","bowl_team_id","bat_team_name","bowl_team_name","bat_user_tg","bowl_user_tg","innings",
          "overs","ball_format","target","dls_target","stadium","pitch_type",
          "partnership_runs","partnership_balls","total_runs","total_wickets",
          "inn1_runs","inn1_wickets","pinned_msg_id")
    data={k:state.get(k) for k in keys}
    for k in ("tournament_tteam_by_user","tournament_team_by_user"):
        data[k]=dict(state.get(k) or {})
    order=state.get("batting_order") or []
    data["partnership_names"]=[str(order[i].get("name","Player")) for i in
        (state.get("striker_idx"),state.get("non_striker_idx")) if isinstance(i,int) and 0<=i<len(order) and isinstance(order[i],dict)]
    data.update(innings_cards=innings,final=final,live_balls=_legal_balls(state.get("bowl_stats")),
                first_balls=_legal_balls(state.get("inn1_bowl_stats")),
                player_lines=deepcopy(_collect_player_lines(state)))
    from engine import context_commentary
    if context_commentary.enabled():
        # Bounded deterministic read of the existing recorded stream. Do not
        # publish private state or depend on an external commentary provider.
        try:
            from services.record_telemetry import detail
            quota = 100 if data.get("ball_format") == "The100" else int(data.get("overs") or 0) * 6
            data["context_commentary"] = context_commentary.build_feed(
                detail(state), innings=data.get("innings"), runs=data.get("total_runs"),
                wickets=data.get("total_wickets"), legal_balls=data["live_balls"],
                target=None if final else data.get("target"), quota=quota)
            from services.tournament_commentary import decorate
            data["context_commentary"] = decorate(data["context_commentary"], state)
        except Exception:
            logger.debug("Context commentary unavailable", exc_info=True)
    return data


def _fixture(session,data):
    from models import TournamentMatch
    q=session.query(TournamentMatch).filter_by(tournament_id=int(data["tournament_id"]),
                                               match_id=int(data["match_id"]))
    # The actual bound fixture wins. Never use another fixture of the same pair.
    return q.one_or_none()


def _points_preview(rows, fixture, team, points):
    win,tie,loss,nr=points
    other=fixture.team2_id if fixture.team1_id==team else fixture.team1_id
    pts={r["id"]:r["points"]+(win if r["id"]==team else loss if r["id"]==other else 0)
         for r in rows}
    return pts,1+sum(v>pts[team] for t,v in pts.items() if t!=team),1+sum(v>=pts[team] for t,v in pts.items() if t!=team)


def _ranges(values):
    runs=[]
    for v in values:
        if runs and runs[-1][-1]==v-1:
            runs[-1][-1]=v
        else:
            runs.append([v,v])
    return tuple(tuple(r) for r in runs)


def _rank_candidates(projection,fixture,chaser,defender,r1,b1,w1):
    """Reuse the fixed first-innings equations until official standings change."""
    quota=projection.quota
    scope=projection.data
    key=(scope["tournament_id"],scope["stage_id"],scope["revision"],fixture.id,
         chaser,defender,r1,b1,w1,quota)
    with _RANK_LOCK:
        if key in _RANK_CACHE:
            _RANK_CACHE.move_to_end(key)
            return _RANK_CACHE[key]
    result={}
    for team in (chaser,defender):
        outcome="team1" if team==fixture.team1_id else "team2"
        rows=[]
        for value in (range(1,quota+1) if team==chaser else range(r1)):
            spec=dict(fixture_id=fixture.id,outcome=outcome,scorecard=dict(
                batting_first=defender,runs1=r1,balls1=b1,wickets1=w1,
                runs2=r1+1 if team==chaser else value,
                balls2=value if team==chaser else quota,wickets2=0))
            ranks={r["id"]:r["rank"] for r in projection.project([spec])["table"]}
            rows.append((value,ranks))
        result[team]=rows
    with _RANK_LOCK:
        _RANK_CACHE[key]=result
        _RANK_CACHE.move_to_end(key)
        while len(_RANK_CACHE)>_RANK_LIMIT:
            _RANK_CACHE.popitem(last=False)
    return result


def _candidate_targets(projection, fixture, data, chaser, defender, rows):
    """Conditional positions and overtakes, not mathematical clinches.

    Chase assumes the exact minimum winning score; defend assumes a full-quota
    second innings. First innings actual eligible balls are preserved, including
    all-outs. Other live fixtures remain at official points.
    """
    quota=projection.quota
    if (data.get("ball_format") not in (None,"T20","ODI") or not 1<=quota<=300 or
        data.get("dls_target") is not None or data.get("innings")!=2 or
        int(data.get("overs") or 0)*6!=quota):
        return None
    r1=int(data.get("inn1_runs") or 0)
    b1=int(data.get("first_balls") or 0)
    w1=int(data.get("inn1_wickets") or 0)
    runs=int(data.get("total_runs") or 0)
    balls=int(data.get("live_balls") or 0)
    if (r1<1 or r1>999 or data.get("target")!=r1+1 or not 1<=b1<=quota or
        (b1<quota and w1!=10) or not 0<=balls<=quota or runs>r1 or
        int(data.get("total_wickets") or 0)>=10):
        return None
    outcomes={}
    candidate_ranks=_rank_candidates(projection,fixture,chaser,defender,r1,b1,w1)
    for team in (chaser,defender):
        points,lo,hi=_points_preview(rows,fixture,team,projection.points)
        # Only ranks above/equal current rank and actual stage cutoff positions.
        current=next(r["rank"] for r in rows if r["id"]==team)
        rivals=[r for r in rows if r["id"]!=team and r["rank"]<current and points[r["id"]]==points[team]]
        cutoffs=[n for _,n in projection.data["cutoffs"]]
        rank_goals=sorted(set(list(range(lo,min(current,hi)+1))+cutoffs+[lo,hi]))
        rank_goals=[r for r in rank_goals if 1<=r<=len(rows)]
        # Evaluate all possible candidate values under the stated assumptions.
        by_rank={rank:[] for rank in rank_goals}
        by_rival={r["id"]:[] for r in rivals}
        minimum=max(1,balls) if team==chaser else runs
        for value,ranks in candidate_ranks[team]:
            if value<minimum:
                continue
            for rank in rank_goals:
                if ranks[team]<=rank:
                    by_rank[rank].append(value)
            for rival in by_rival:
                if ranks[team]<ranks[rival]:
                    by_rival[rival].append(value)
        def entry(values):
            return dict(ranges=_ranges(values),maximum=max(values) if values else None,
                        mode="chase" if team==chaser else "defend")
        outcomes[team]=dict(rank=[dict(rank=rank,**entry(values)) for rank,values in by_rank.items()],
                            rivals=[dict(id=rival,**entry(values)) for rival,values in by_rival.items()],
                            target=r1+1,balls=balls,runs=runs,quota=quota)
    return outcomes


# Cache small public conditional summaries by official revision, not live balls.
from collections import OrderedDict as _ForecastOrderedDict
from threading import RLock as _ForecastRLock
_CONDITIONAL_CACHE = _ForecastOrderedDict()
_CONDITIONAL_LOCK = _ForecastRLock()


def _conditional_forecast(snap, fixture, ids, team_ids, events, results, forecast):
    key = (snap["tournament_id"], snap["stage_id"], snap["revision"], fixture.id, tuple(sorted(ids)))
    with _CONDITIONAL_LOCK:
        cached = _CONDITIONAL_CACHE.get(key)
        if cached is not None:
            _CONDITIONAL_CACHE.move_to_end(key)
            return cached
        out = {}
        index=next(i for i,f in enumerate(snap["fixtures"]) if f[0]==fixture.id)
        out["forecast"]={}
        for t in ids:
            col=team_ids.index(t)
            outcome=0 if t==fixture.team1_id else 1
            entries=[]
            for label,cutoff in snap["cutoffs"]:
                entries.append((label,forecast._summary(results[cutoff],col,events[index]==outcome),
                                forecast._summary(results[cutoff],col,events[index]==1-outcome)))
            out["forecast"][t]=entries
        out["rivals"]=[]
        names={r["id"]:r["short_name"] for r in snap["table"]}
        for j,(fid,a,b) in enumerate(snap["fixtures"]):
            if fid==fixture.id:
                continue
            for t in ids:
                if t in (a,b):
                    continue
                col=team_ids.index(t)
                label,cut=snap["cutoffs"][0]
                first=forecast._summary(results[cut],col,events[j]==0)
                second=forecast._summary(results[cut],col,events[j]==1)
                if first["chance"] is None or second["chance"] is None:
                    continue
                swing=first["chance"]-second["chance"]
                if abs(swing)>=1:
                    out["rivals"].append(dict(id=fid,team=names[t],fixture=f"{names[a]} v {names[b]}",
                        support=names[a] if swing>0 else names[b],swing=abs(swing)))
        out["rivals"].sort(key=lambda x:-x["swing"])
        out["rivals"]=out["rivals"][:8]
        _CONDITIONAL_CACHE[key] = out
        while len(_CONDITIONAL_CACHE) > 24:
            _CONDITIONAL_CACHE.popitem(last=False)
        return out


def tournament_data(data):
    from database import get_session
    from models import Tournament, TournamentPlayerStats
    from services import qualification_race as race, qualification_forecast as forecast
    from services.qualification_race_scenarios import Projection
    session=get_session()
    try:
        tour=session.get(Tournament,int(data["tournament_id"]))
        if not tour:
            return {}
        fixture=_fixture(session,data)
        mapping=_mapping(session,data)
        result={"name":tour.name,"sides":mapping}
        # Official caps use the same per-user player identity as stat persistence.
        stats=session.query(TournamentPlayerStats).filter_by(tournament_id=tour.id).all()
        def key(p):
            return (p.user_id,("p",p.player_id) if p.player_id is not None else ("r",p.roster_id))
        official={key(p):p for p in stats}
        leaders={}
        for field in ("bat_runs","bowl_wickets"):
            ordered=sorted(stats,key=lambda r:-(getattr(r,field) or 0))
            leaders[field]=[(p.name or "Player",getattr(p,field) or 0) for p in ordered[:3]]
        if fixture and fixture.status!="completed":
            provisional=[]
            for p in data["player_lines"]:
                identity=(p["user_id"],("p",p["player_id"]) if p["player_id"] is not None else ("r",p["roster_id"]))
                old=official.get(identity)
                for field in ("bat_runs","bowl_wickets"):
                    value=p[field]+(getattr(old,field,0) or 0)
                    top=leaders[field][0][1] if leaders[field] else 0
                    if p[field]>0 and value>=max(1,top-25 if field=="bat_runs" else top-2):
                        provisional.append((p["name"],field,value,max(0,top+1-value)))
            result["cap_watch"]=provisional[:8]
        result["leaders"]=leaders
        result["record_score"]=max((p.highest_score or 0 for p in stats),default=0)
        result["record_wickets"]=max((p.best_bowl_wickets or 0 for p in stats),default=0)
        result["record_evidence"]=bool(stats)
        if not fixture:
            return result
        result["match_no"]=fixture.match_no
        result["recorded"]=fixture.status=="completed"
        result["result_text"]=fixture.result_text if result["recorded"] else None
        snap=race.snapshot(session,tour)
        if not snap.get("available"):
            return result
        result["stage"]=snap["stage"]
        result["stage_id"]=snap["stage_id"]
        result["rows"]=snap["table"]
        result["cutoffs"]=snap["cutoffs"]
        ids=set(mapping.values())
        if ids!={fixture.team1_id,fixture.team2_id} or not ids<=set(r["id"] for r in snap["table"]):
            result["scope_note"]="This fixture is outside the current published table."
            return result
        if fixture.status=="completed":
            # Never add this result twice, including after stage advancement.
            result["official_final"]=True
            return result
        if not snap["supported"] or fixture.id not in {f[0] for f in snap["fixtures"]}:
            result["scope_note"]="No supported points/NRR projection for this fixture."
            return result
        if data.get("final"):
            return result
        result["point_preview"]={t:_points_preview(snap["table"],fixture,t,snap["points"]) for t in ids}
        try:
            if len(snap["fixtures"])>400 or len(snap["table"])>32:
                raise ValueError("Forecast exceeds interactive limits")
            # One shared neutral sample, not the expensive per-team rare-win
            # analysis. Conditional final outcomes, not current win predictions.
            args=forecast._inputs(snap,"neutral")
            team_ids,_,_,events,results=forecast._run(args)
            index=next(i for i,f in enumerate(snap["fixtures"]) if f[0]==fixture.id)
            result.update(_conditional_forecast(snap, fixture, ids, team_ids, events, results, forecast))
        except Exception:
            logger.debug("Live centre forecast unavailable",exc_info=True)
        if (data.get("innings")==2 and not data.get("decider") and
                len(snap["fixtures"])<=400 and len(snap["table"])<=32):
            try:
                projection=Projection(session,tour,snap)
                result["targets"]=_candidate_targets(projection,fixture,data,mapping["bat_team_id"],
                                                      mapping["bowl_team_id"],snap["table"])
            except (ValueError,KeyError):
                result["targets"]=None
        # Other live scorecards: no recursive match centre lookup.
        result["live_rivals"]=[r for r in race.live_scores(session,tour,snap) if r["fixture_id"]!=fixture.id][:4]
        return result
    finally:
        session.close()


def _chance(value):
    v=value.get("chance")
    if v is None:
        return "—"
    if v<=0.05:
        return "<0.1%"
    if v>=99.95:
        return ">99.9%"
    return f"{v:.1f}%"


def _target_text(item,context):
    val=item["maximum"]
    if val is None:
        return "No solution in this scenario"
    if item["mode"]=="chase":
        if item["ranges"]==((max(1,context["balls"]),context["quota"]),):
            return "Win at assumed score"
        if len(item["ranges"])==1:
            return f"Chase by {_overs(val)}"
        return "Chase in "+", ".join(_overs(a)+"–"+_overs(b) for a,b in item["ranges"][:5])
    if len(item["ranges"])==1 and item["ranges"][0][0]==context["runs"]:
        return f"Win by {context['target']-1-val}+ runs"
    return "Restrict to "+", ".join(f"{a}–{b}" for a,b in item["ranges"][:5])


def _ipl_decider(so):
    """Public facts only; never expose pending shot/delivery or hidden plans."""
    from handlers.super_over import _capture_innings_detail, _name
    from copy import deepcopy
    rows = deepcopy(so.get("so_all_innings") or [])
    inn = so.get("inn") or {}
    n = so.get("so_number", 1)
    if inn and not any(d.get("round") == n and d.get("team_uid") == so["bat_uid"]
                       for d in rows):
        rows.append(_capture_innings_detail(so, inn, so["bat_uid"], so["bowl_uid"]))
    return dict(ipl=True, round=n, innings=so["innings_no"],
        teams=[so["teams"][u]["name"] for u in (so["first_bat_uid"],
               next(u for u in so["teams"] if u != so["first_bat_uid"]))],
        team=so["teams"][so["bat_uid"]]["name"], runs=inn.get("runs", 0),
        wickets=inn.get("wickets", 0), legal=inn.get("legal", 0),
        target=so.get("target"), free_hit=bool(inn.get("free_hit")),
        striker=_name(so, so["bat_uid"], inn["striker"]) if inn else None,
        bowler=_name(so, so["bowl_uid"], inn["bowler_rid"]) if inn else None,
        notice=so.get("next_round_notice"), interruption=so.get("interruption"),
        rows=rows)


def _ipl_lines(d):
    lines = [f"⚡ SUPER OVER {d['round']} · " + " vs ".join(d["teams"])]
    current = [r for r in d["rows"] if r.get("round") == d["round"]]
    if current:
        lines.append(" · ".join(f"{r['team']} {r['runs']}/{r['wickets']} "
            f"({sum(b.get('balls', 0) for b in r.get('bowlers', []))} balls)" for r in current))
    if d.get("target") is not None:
        lines.append(f"🎯 Target {d['target']} · Need {max(0,d['target']-d['runs'])} off "
                     f"{max(0,6-d['legal'])} · {max(0,2-d['wickets'])} wickets left")
    if d.get("striker"):
        lines.append(f"🏏 {d['striker']} · 🎳 {d['bowler']}"
                     + (" · FREE HIT" if d["free_hit"] else ""))
    elif not d.get("interruption"):
        lines.append(f"{d['team']} to bat · Selecting players")
    if d.get("notice"):
        lines.append(d["notice"])
    if d.get("interruption"):
        lines.append(d["interruption"])
    return lines


def _ipl_sections(d):
    current, previous = [], []
    for row in d["rows"]:
        title = f"SO {row['round']} · {row['team']} {row['runs']}/{row['wickets']}"
        balls = " ".join(str(b.get("symbol", "•")) for b in row.get("deliveries_log", []))
        sub = [R.paragraph(balls or "No deliveries recorded.")]
        sub.extend(R.paragraph(f"{b.get('ball')} · {b.get('symbol')} · {b.get('batter')}: "
                               f"{b.get('scoreRuns')}/{b.get('scoreWickets')}")
                   for b in row.get("deliveries_log", []))
        (current if row["round"] == d["round"] else previous).append(R.details(R.bold(title),sub))
    expanded=d.get("expanded") or ()
    return [R.details(R.bold("Ball-by-ball"), current or [R.paragraph("Awaiting deliveries.")],
                      is_open="balls" in expanded),
            R.details(R.bold("Previous Super Overs"), previous or [R.paragraph("No previous rounds.")],
                      is_open="history" in expanded)]


def render(data, tour=None):
    """Return one native rich card and compact legacy HTML twin."""
    tour=tour or {}
    cards=data["innings_cards"]
    now=cards[-1]
    result=data.get("final") or tour.get("result_text")
    title=("⏸ MATCH PAUSED" if data.get("final") and str(data["final"]).startswith("Match paused") else
           "🏁 MATCH IMPACT" if result else "🔴 LIVE MATCH CENTRE")
    blocks=[R.heading(title,2),R.paragraph([R.bold(tour.get("name") or data.get("tournament_name") or "CMU Tournament"),
             f" · M{tour['match_no']}" if tour.get("match_no") else f" · #{data['match_id']}"])]
    if data.get("stadium") or data.get("pitch_type"):
        blocks.append(R.paragraph(f"{data.get('stadium') or 'Venue unspecified'} · {data.get('pitch_type') or 'Pitch unspecified'}"))
    if result:
        blocks.append(R.paragraph(R.bold(str(result))))
    if len(cards)==1:
        blocks.append(R.paragraph(f"{data.get('bat_team_name') or cards[0]['bat_team']} v {data.get('bowl_team_name') or cards[0]['bowl_team']}"))
    blocks.append(_table(("TEAM","SCORE","OVERS"),[(i["bat_team"],f"{i['runs']}/{i['wickets']}",i["overs"]) for i in cards],right=(1,2)))
    if (data.get("decider") or {}).get("ipl"):
        d=data["decider"]
        lines=_ipl_lines(d)
        blocks.extend([R.heading(lines[0],3)] + [R.paragraph(line) for line in lines[1:]])
        blocks.extend(_ipl_sections(d))
        text=[f"<b>{escape(title)}</b>",escape(tour.get("name") or data.get("tournament_name") or "CMU Tournament"),
              *[f"{escape(str(i['bat_team']))} {i['runs']}/{i['wickets']} ({escape(str(i['overs']))})" for i in cards],
              *[escape(line) for line in lines]]
        if result:
            text.append(escape(str(result)))
        for row in d["rows"]:
            current = row["round"] == d["round"]
            if ("balls" if current else "history") not in (d.get("expanded") or ()):
                continue
            line = f"SO {row['round']} · {row['team']} {row['runs']}/{row['wickets']}: " + " ".join(
                str(b.get("symbol", "•")) for b in row.get("deliveries_log", []))
            if sum(len(x) for x in text) + len(line) > 3300:
                text.append("More deliveries in View Match.")
                break
            text.append(escape(line))
        text.append("Use View Match for full scorecard.")
        return blocks,"\n".join(text)
    if data.get("decider"):
        d=data["decider"]
        blocks.append(R.heading(f"⚡ Super Over {d['round']} · innings {d['innings']}",3))
        if d["team"]:
            blocks.append(R.paragraph(R.bold(f"{d['team']} {d['runs']}/{d['wickets']} ({d['legal']} legal balls)")))
        else:
            blocks.append(R.paragraph("Selecting players for the decider."))
        if d["target"] is not None:
            blocks.append(R.paragraph(f"Target {d['target']}"))
    balls=data["live_balls"]
    quota=int(data.get("overs") or 0)*6 if data.get("ball_format")!="The100" else 100
    left=max(0,quota-balls)
    rate=(now["runs"]*6/balls) if balls else 0
    equation=f"CRR {rate:.2f}"
    if data.get("innings")==2 and data.get("target") is not None and not result:
        need=max(0,int(data["target"])-now["runs"])
        equation=f"Need {need} runs from {left} legal balls · CRR {rate:.2f}"
        if left:
            equation+=f" · RRR {need*6/left:.2f}"
    if not result and not data.get("decider"):
        blocks.append(R.paragraph(R.bold(equation)))
    def section(title,sub):
        blocks.append(R.details(R.bold(title),sub or [R.paragraph("Not available from recorded match evidence.")]))
    commentary = data.get("context_commentary") or ()
    if commentary and not data.get("decider"):
        blocks.append(R.paragraph([R.bold("🎙 Match story: "), commentary[-1].text]))
        sub = [R.paragraph([R.bold(line.heading + ": ") if line.heading else "", line.text]) for line in commentary]
        from services.commentary_context import tournament_story
        sub.extend(R.paragraph(line) for line in tournament_story(tour))
        recap = data.get("context_ai_recap")
        if recap:
            sub.insert(0, R.paragraph([R.bold("AI-selected analysis · " + recap["heading"] + ": "), recap["score"] + " · " + str(recap["legalBalls"]) + " legal balls — " + recap["text"]]))
        section("🎙 Recent commentary", sub)
    rows=tour.get("rows") or []
    names={r["id"]:r["short_name"] for r in rows}
    current=[r for r in rows if r["id"] in set(tour.get("sides",{}).values())]
    standings_rows=[(r["rank"],r["short_name"],f"{r['points']:g}",f"{r['nrr']:+.3f}") for r in current]
    race=[]
    if standings_rows:
        race.append(_table(("#","TEAM","PTS","NRR"),standings_rows,right=(0,2,3)))
    for team,(pts,best,worst) in tour.get("point_preview",{}).items():
        race.append(R.paragraph([R.bold(names[team]),f" · win gives {best}–{worst} on points before tiebreaks."]))
        current_rank=next(r["rank"] for r in rows if r["id"]==team)
        overtakes=[(r["short_name"],"Win the match" if pts[team]>pts[r["id"]] else
                    "NRR / tiebreak required" if pts[team]==pts[r["id"]] else "Not on points this match")
                    for r in rows if r["rank"]<current_rank]
        if overtakes:
            race.append(_table(("RIVAL","IF WE WIN"),overtakes))
    if tour.get("scope_note"):
        race.append(R.paragraph(tour["scope_note"]))
    if tour.get("official_final"):
        race.append(R.footer("Current official positions after the recorded result."))
    if tour.get("impact"):
        race.append(_table(("TEAM","POS","PTS","NRR"),tour["impact"]))
    section("📊 Live Position Race",race)
    targets=tour.get("targets") or {}
    sub=[]
    for team,ctx in targets.items():
        sub.append(R.heading(names[team],4))
        sub.append(_table(("POSITION / RIVAL","REQUIREMENT"),
            [(f"Top {r['rank']}",_target_text(r,ctx)) for r in ctx["rank"]]+
            [(f"Overtake {names[r['id']]}",_target_text(r,ctx)) for r in ctx["rivals"]]))
        sub.append(R.footer(f"Chase assumes winning score {ctx['target']}; defend assumes opponent uses full quota. Other fixtures excluded. Early all-outs and winning overshoot may change the equation."))
    # Show the most immediate equal-point overtaking target without expanding
    # the whole section. Both teams see the same symmetric public information.
    headlines=[]
    for team,ctx in targets.items():
        valid=[x for x in ctx["rivals"] if x["maximum"] is not None]
        if valid:
            row=valid[-1]
            line=f"{names[team]} → {names[row['id']]}: {_target_text(row,ctx)}"
            if row["mode"]=="chase" and row["maximum"] is not None:
                line+=f" ({max(0,ctx['target']-ctx['runs'])} runs from {max(0,row['maximum']-ctx['balls'])} legal balls)"
            headlines.append(line)
    if headlines:
        blocks.append(R.paragraph([R.bold("🎯 Position target: "), " · ".join(headlines)]))
    section("🎯 NRR Equation",sub or [R.paragraph("Exact conditional equation available in the chase for supported equal-quota formats.")])
    qual=[]
    for team,entries in tour.get("forecast",{}).items():
        qual.append(R.heading(names[team],4))
        qual.append(_table(("CUTOFF","IF WIN","IF LOSE"),[(label,_chance(w),_chance(l)) for label,w,l in entries],right=(1,2)))
    if qual:
        qual.append(R.footer("30,000 neutral joint-fixture simulations; equal-point ties unresolved. Conditional estimates, not live win probability."))
    section("🏁 Qualification Impact",qual)
    sub=[]
    for i in cards:
        sub.append(R.heading(i["bat_team"],4))
        sub.append(_table(("BATTER","R(B)","SR"),
            [(p["name"]+("" if p["out"] else "*"),f"{p['runs']}({p['balls']})",p["sr"]) for p in i["batting"]],right=(1,2)))
        sub.append(_table(("BOWLER","O","R","W"),
            [(p["name"],p["overs"],p["runs"],p["wickets"]) for p in i["bowling"]],right=(1,2,3)))
    section("🏏 Batting & Bowling Analysis",sub)
    rival=[]
    for l in tour.get("live_rivals",[]):
        rival.append(R.paragraph(f"● {l['batting']} {l['runs']}/{l['wickets']} ({l['overs']})"))
    for r in tour.get("rivals",[])[:5]:
        rival.append(R.paragraph(f"{r['team']}: support {r['support']} in {r['fixture']} · {r['swing']:.1f}pp outcome swing"))
    section("👀 Around the Grounds",rival)
    milestones=[]
    for p in now["batting"]:
        if p["out"]:
            continue
        threshold=next((x for x in (50,100,150,200) if x>p["runs"]),None)
        if threshold is not None and threshold-p["runs"]<=20:
            milestones.append(R.paragraph(f"{p['name']} · {threshold-p['runs']} to {threshold}"))
        record=tour.get("record_score",0)
        if not result and tour.get("record_evidence") and record and 0<=record-p["runs"]<25:
            milestones.append(R.paragraph(f"{p['name']} · {record+1-p['runs']} to new recorded tournament high score"))
    for p in now["bowling"]:
        if 2<=p["wickets"]<5:
            milestones.append(R.paragraph(f"{p['name']} · {5-p['wickets']} to five-for"))
    section("🏆 Milestones & Records",milestones)
    caps=[]
    for field,label in (("bat_runs","Orange Cap"),("bowl_wickets","Purple Cap")):
        leaders=tour.get("leaders",{}).get(field,[])
        if leaders:
            caps.append(R.heading(label+" · official",4))
            caps.append(_table(("PLAYER","TOTAL"),leaders,right=(1,)))
    for name,field,value,gap in tour.get("cap_watch",[]):
        caps.append(R.paragraph(f"{name} · provisional {value} {'runs' if field=='bat_runs' else 'wickets'} · {gap} to exceed official leader" if gap else f"{name} · provisional lead over recorded leader; not official"))
    section("🟠 Orange & Purple Cap Race",caps)
    # An explicit, observable pressure indicator, not hidden Drama Engine data.
    pressure=[]
    if not result and not data.get("decider") and data.get("innings")==2 and left and data.get("target") is not None:
        need=max(0,int(data["target"])-now["runs"])
        pressure=[R.paragraph(f"Required rate {need*6/left:.2f} · current rate {rate:.2f}"),
                  R.paragraph(f"{left} legal balls · {max(0,10-now['wickets'])} nominal wickets in hand"),
                  R.footer("Scoreboard context only; no gameplay modifier or calibrated pressure score.")]
    section("🔥 Match Pressure",pressure)
    partnership=[]
    if data.get("partnership_names"):
        partnership.append(R.paragraph(R.bold(" & ".join(data["partnership_names"]))))
    partnership.append(R.paragraph(f"{data.get('partnership_runs') or 0} runs from {data.get('partnership_balls') or 0} recorded partnership balls"))
    section("🤝 Partnership Tracker",partnership)
    blocks.append(R.footer("Final score snapshot · see official standings." if result else
                           "Recorded score snapshot · auto-edited after overs. Projections are conditional."))
    # Old clients: same compact score and useful summary, not a second message.
    text=[f"<b>{escape(title)}</b>",escape(tour.get("name") or data.get("tournament_name") or "CMU Tournament"),
          *[f"{escape(str(i['bat_team']))} {i['runs']}/{i['wickets']} ({escape(str(i['overs']))})" for i in cards],
          escape(str(result)) if result else ("Super Over in progress" if data.get("decider") else escape(equation))]
    for team,ctx in targets.items():
        top=[f"{names[r['id']]}: {_target_text(r,ctx)}" for r in ctx["rivals"][:3]]
        if top:
            text.append(escape(names[team]+": "+" · ".join(top)))
    if commentary and not data.get("decider"):
        text.append(escape("Match story: " + commentary[-1].text))
    text.append("Use the existing View Match button for the full scorecard.")
    return blocks,"\n".join(text)


# Presentation delivery is isolated from turn timers and state persistence.
# A single latest-wins worker per match edits the exact existing pin. The
# caller never awaits forecast work during a normal over.
import asyncio
from telegram import InlineKeyboardMarkup, InlineKeyboardButton

_PENDING = "live_centre_pending_"
_TASK = "live_centre_task_"
_ACTIVE = "live_centre_active_"


def markup(state, *, final=False, decider=None):
    from handlers import cipl_play as cp
    rows=list((cp._miniapp_row(state) if final else cp._view_and_impact_rows(state)) or [])
    if decider and decider.get("ipl"):
        mid=state["match_id"]
        opened=decider.get("expanded") or ()
        rows.append([InlineKeyboardButton("Ball-by-ball " + ("▴" if "balls" in opened else "▾"),
                                         callback_data=f"so_view_{mid}_balls"),
                     InlineKeyboardButton("Previous Super Overs " + ("▴" if "history" in opened else "▾"),
                                         callback_data=f"so_view_{mid}_history")])
    return InlineKeyboardMarkup(rows) if rows else None


async def super_over_view_callback(update, context):
    """Spectator-safe presentation only; never change nominations or deliveries."""
    q=update.callback_query
    try:
        _,_,mid,section=q.data.split("_")
        mid=int(mid)
    except (ValueError, AttributeError):
        await q.answer("Invalid view.")
        return
    so=context.bot_data.get(f"so_{mid}")
    state=(so or {}).get("main_state") or {}
    if (not so or not so.get("tournament_ipl") or section not in ("balls","history")
            or getattr(q.message,"chat_id",None)!=state.get("chat_id")
            or getattr(q.message,"message_id",None)!=state.get("pinned_msg_id")):
        await q.answer("This live centre is no longer active.",show_alert=True)
        return
    opened=context.bot_data.setdefault(f"so_view_sections_{mid}",set())
    if section in opened:
        opened.remove(section)
    else:
        opened.add(section)
    schedule(context,state)
    await q.answer()


def initial(state):
    data=capture(state)
    blocks,text=render(data)
    return blocks,text,markup(state)


def _live_status(data):
    from database import get_session
    from models import Match, MatchState
    session=get_session()
    try:
        row=session.get(Match,int(data["match_id"]))
        return bool(row and row.chat_id==data["chat_id"] and
                    row.status in ("active","playing","in_progress") and
                    session.query(MatchState).filter_by(match_id=row.id).first() is not None)
    finally:
        session.close()


def _prepare(data, before=None):
    try:
        tournament=tournament_data(data)
    except Exception:
        logger.exception("Live centre tournament data unavailable")
        tournament={}
    if data.get("final") and tournament.get("official_final") and before and before[0]==tournament.get("stage_id"):
        previous={r["id"]:r for r in before[1]}
        tournament["impact"]=[(r["short_name"],f"{previous[r['id']]['rank']} → {r['rank']}",
             f"{previous[r['id']]['points']:g} → {r['points']:g}",
             f"{previous[r['id']]['nrr']:+.3f} → {r['nrr']:+.3f}")
             for r in tournament.get("rows",[]) if r["id"] in previous and r["id"] in tournament.get("sides",{}).values()]
    blocks,text=render(data,tournament)
    if tournament.get("impact"):
        blocks.append(R.footer("Changes since the last rendered live snapshot; concurrent results may also contribute."))
    return blocks,text,(tournament.get("stage_id"),tournament.get("rows",[]))


async def _edit(context,data,keyboard,*,terminal=False):
    try:
        before=context.bot_data.get("live_centre_before_"+str(data["match_id"]))
        blocks,text,official=await asyncio.to_thread(_prepare,data,before)
        if not terminal and not await asyncio.to_thread(_live_status,data):
            return False
        # edit_rich_message has no send fallback; keep exactly the one pin.
        ok=await R.edit_rich_message(context.bot,data["chat_id"],data["pinned_msg_id"],
                                    blocks,reply_markup=keyboard,fallback_text=text)
        if ok:
            if not terminal and official[1]:
                context.bot_data["live_centre_before_"+str(data["match_id"])]=official
            return True
        with R.legacy_delivery():
            try:
                await context.bot.edit_message_text(chat_id=data["chat_id"],
                    message_id=data["pinned_msg_id"],text=text,parse_mode="HTML",
                    disable_web_page_preview=True,reply_markup=keyboard)
            except Exception as exc:
                if "not modified" not in str(exc).lower():
                    raise
        if not terminal and official[1]:
            context.bot_data["live_centre_before_"+str(data["match_id"])]=official
        return True
    except Exception:
        logger.debug("Live centre edit failed for match %s",data.get("match_id"),exc_info=True)
        return False


def schedule(context,state):
    """Call after a recorded over / innings transition, not during simulation."""
    if not eligible(state) or not state.get("pinned_msg_id"):
        return
    try:
        data=capture(state)
        mid=int(data["match_id"])
        so=context.bot_data.get(f"so_{mid}")
        if isinstance(so,dict) and so.get("tournament_ipl"):
            data["decider"] = _ipl_decider(so)
            data["decider"]["expanded"] = tuple(context.bot_data.get(f"so_view_sections_{mid}",()))
        elif isinstance(so,dict):
            inn=so.get("inn") or {}
            side=(so.get("teams") or {}).get(so.get("bat_uid")) or {}
            data["decider"]=dict(round=so.get("so_number",1),innings=so.get("innings_no",1),
                team=side.get("name") if inn else None,runs=inn.get("runs"),wickets=inn.get("wickets"),
                legal=inn.get("legal"),target=so.get("target") if so.get("innings_no")==2 else None)
        keyboard=markup(state,final=bool(data.get("decider")),decider=data.get("decider"))
        pending,task,active=(_PENDING+str(mid),_TASK+str(mid),_ACTIVE+str(mid))
        # Keep a detached public snapshot for a rival-result refresh. No task
        # has access to a mutable live game state or its private plans.
        context.bot_data[active]=(data,keyboard)
        context.bot_data[pending]=(data,keyboard)
        existing=context.bot_data.get(task)
        if existing and not existing.done():
            return
        async def worker():
            try:
                while pending in context.bot_data:
                    item=context.bot_data.pop(pending)
                    if not await _edit(context,*item):
                        # If the row is no longer live, remove the registry
                        # entry; a later resume will register a fresh pin.
                        if not await asyncio.to_thread(_live_status,item[0]):
                            context.bot_data.pop(active,None)
                            context.bot_data.pop("live_centre_before_"+str(mid),None)
                    if pending in context.bot_data:
                        await asyncio.sleep(1)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("Live centre worker failed",exc_info=True)
            finally:
                if context.bot_data.get(task) is asyncio.current_task():
                    context.bot_data.pop(task,None)
        context.bot_data[task]=asyncio.create_task(worker(),name=task)
    except Exception:
        logger.debug("Live centre scheduling failed",exc_info=True)


async def stop(context,mid):
    """Drain old edits before a final update, pause, or replacement pin."""
    key=str(mid)
    context.bot_data.pop(_PENDING+key,None)
    context.bot_data.pop(_ACTIVE+key,None)
    task=context.bot_data.get(_TASK+key)
    if task and task is not asyncio.current_task():
        try:
            await asyncio.wait_for(asyncio.shield(task),timeout=4)
        except (asyncio.TimeoutError,asyncio.CancelledError):
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)


async def finish(context,state,result):
    if not eligible(state) or not state.get("pinned_msg_id"):
        return
    try:
        await stop(context,state["match_id"])
        data=capture(state,final=result)
        so=context.bot_data.get(f"so_{state['match_id']}")
        if isinstance(so,dict) and so.get("tournament_ipl"):
            data["decider"] = _ipl_decider(so)
        await asyncio.wait_for(_edit(context,data,markup(state,final=True),terminal=True),timeout=8)
    except Exception:
        logger.debug("Live centre final edit failed",exc_info=True)
    finally:
        context.bot_data.pop("live_centre_before_"+str(state["match_id"]),None)
        context.bot_data.pop(f"so_view_sections_{state['match_id']}",None)


def refresh_rivals(context,tournament_id,finished_mid):
    """Refresh other pinned centres after a committed tournament result.

    Only recorded snapshots and identical tournament IDs can be reused.
    Cross-process updates appear on the next over/command refresh.
    """
    for key,item in list(context.bot_data.items()):
        if not isinstance(key,str) or not key.startswith(_ACTIVE):
            continue
        data,keyboard=item
        if data["tournament_id"]!=tournament_id or data["match_id"]==finished_mid:
            continue
        mid=str(data["match_id"])
        pending,task=_PENDING+mid,_TASK+mid
        context.bot_data[pending]=item
        existing=context.bot_data.get(task)
        if existing and not existing.done():
            continue
        async def worker(pending=pending,task=task,key=key):
            try:
                while pending in context.bot_data:
                    entry=context.bot_data.pop(pending)
                    if not await _edit(context,*entry):
                        if not await asyncio.to_thread(_live_status,entry[0]):
                            context.bot_data.pop(key,None)
                    if pending in context.bot_data:
                        await asyncio.sleep(1)
            except Exception:
                logger.debug("Rival refresh failed",exc_info=True)
            finally:
                if context.bot_data.get(task) is asyncio.current_task():
                    context.bot_data.pop(task,None)
        context.bot_data[task]=asyncio.create_task(worker(),name=task)
