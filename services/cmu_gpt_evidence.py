"""Authorized read-only evidence for CMU GPT modes."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import re
import json

def norm(s):
    return " ".join(str(s or "").casefold().split())

def exact_named(question, names):
    q=norm(question)
    return [n for n in names if n and norm(n) and norm(n) in q]

def rules(db,tour):
    from services import tournament_service as ts
    overseas=ts.tournament_overseas_rule(db,tour)
    return [f"Configured format: {tour.format}; overs per innings {tour.overs}; league format {tour.league_format}.",
            f"Points: win {tour.points_win}, tie {tour.points_tie}, loss {tour.points_loss}, no result {tour.points_no_result}.",
            f"Effective overseas mode {overseas.overseas_rule_mode}; numeric limits {overseas.limits}.",
            "Configured rating constraints: "+json.dumps(ts.rating_rules(tour),ensure_ascii=False,default=str),
            "Configured knockout type: "+str(tour.knockout_type or "not specified"),
            f"Leaderboard minimums: {tour.min_balls_for_sr} batting balls, {tour.min_balls_for_econ} bowling balls.",
            "These are selected configuration fields, not the complete rulebook or an eligibility ruling."]

def pitch_facts(fixtures):
    groups=defaultdict(list)
    for f in fixtures:
        if f.get("status")!="completed" or f.get("simulated") or not f.get("pitch"):
            continue
        a,b=f.get("runs1"),f.get("runs2")
        if type(a)is int and type(b)is int and a>=0 and b>=0:
            groups[str(f["pitch"])].append((a,b))
    return [f"Observed pitch {pitch}: {len(rows)} completed non-administrative fixtures with both scores; "
            f"mean first innings {sum(a for a,b in rows)/len(rows):.2f}; mean second innings {sum(b for a,b in rows)/len(rows):.2f}."
            for pitch,rows in sorted(groups.items())]

def week_bounds(now=None):
    today=(now or datetime.now(timezone.utc)).date()
    end=today-timedelta(days=today.weekday())
    return end-timedelta(days=7),end

def weekly_candidates(matches,fixtures,now=None,roles=()):
    start,end=week_bounds(now)
    accepted={str(f.get("id")) for f in fixtures if f.get("status")=="completed" and not f.get("simulated")
              and f.get("date") and start.isoformat()<=str(f["date"])[:10]<end.isoformat()}
    totals=defaultdict(lambda:[0,0,0,0,0])
    missing=defaultdict(set)
    seen=set()
    covered=set()
    for m in matches:
        fid=str(m.get("fixture_id"))
        if fid not in accepted:
            continue
        for p in m.get("players",[]):
            if not p.get("name") or not p.get("team_name"):
                continue
            key=(str(p["name"]),str(p["team_name"]))
            if (fid,key) in seen: continue
            seen.add((fid,key))
            covered.add(fid)
            a=totals[key]
            for i,k in enumerate(("bat_runs","bat_balls","bowl_wickets","bowl_balls","bowl_runs")):
                if type(p.get(k))is int and p[k]>=0: a[i]+=p[k]
                else: missing[key].add(i)
    bat=sorted(((k,a) for k,a in totals.items() if a[1] and not missing[k].intersection((0,1))),key=lambda x:(-x[1][0],x[0]))[:12]
    bowl=sorted(((k,a) for k,a in totals.items() if a[3] and a[2] and not missing[k].intersection((2,3,4))),key=lambda x:(-x[1][2],x[1][4],x[0]))[:12]
    facts=[f"Previous closed UTC week: {start} through {end-timedelta(days=1)}; {len(covered)} of {len(accepted)} selected completed fixtures with named player rows. Candidates are observed scorecard rows, not official awards."]
    # Only use roles explicitly recorded in the corresponding squad. Skip
    # ambiguous same-name identities rather than merging their performances.
    by_role=defaultdict(list)
    for r in roles:
        by_role[(norm(r.get("name")),norm(r.get("team")))].append(r.get("role"))
    eligible={}
    for k,a in totals.items():
        rr=by_role.get((norm(k[0]),norm(k[1])),[])
        if len(rr)!=1 or rr[0] not in ("Wicket Keeper","Batsman","Bowler","All-rounder"):
            continue
        if not missing[k].intersection((0,1,2,3,4)):
            eligible[k]=(a,rr[0])
    picks=[]
    used=set()
    def choose(pool,n,rank):
        for k in sorted(pool,key=rank):
            if norm(k[0]) in used: continue
            picks.append(k);used.add(norm(k[0]));n-=1
            if n==0:break
        return n==0
    bat_rank=lambda k:(-eligible[k][0][0],-eligible[k][0][1],k)
    bowl_rank=lambda k:(-eligible[k][0][2],eligible[k][0][4]/eligible[k][0][3],-eligible[k][0][3],k)
    keep=[k for k,(a,r) in eligible.items() if r=="Wicket Keeper" and a[1]>0]
    bowling=[k for k,(a,r) in eligible.items() if r in ("Bowler","All-rounder") and a[3]>0]
    batting=[k for k,(a,r) in eligible.items() if a[1]>0]
    if choose(keep,1,bat_rank) and choose(bowling,5,bowl_rank) and choose(batting,5,bat_rank) and len(picks)==11:
        facts.append("Editorial Team of the Week XI: one keeper by runs, five recorded bowling options by wickets then economy, five remaining players by runs. Distinct names; no official franchise eligibility or award is implied.")
        for k in picks:
            a,r=eligible[k]
            facts.append(f"Editorial XI: {k[0]}, {k[1]}, {r}, {a[0]} runs from {a[1]} balls; {a[2]} wickets for {a[4]} runs from {a[3]} balls.")
    else:
        facts.append("Insufficient unambiguous role/scorecard coverage for an editorial XI; provide a shortlist, not invented selections.")
    facts.extend(f"Weekly batting candidate: {n}, {t}, {a[0]} runs from {a[1]} balls." for (n,t),a in bat)
    facts.extend(f"Weekly bowling candidate: {n}, {t}, {a[2]} wickets for {a[4]} runs from {a[3]} balls." for (n,t),a in bowl)
    return facts

def recorded_roles(db,tour):
    from models import ChallengePlayer,TournamentTeam
    from services.xi_rules import challenge_player_category
    rows=db.query(TournamentTeam).filter_by(tournament_id=tour.id).all()
    teams={r.challenge_team_id:r.name for r in rows if r.challenge_team_id}
    if not teams:return []
    return [{"name":p.name,"team":teams[p.team_id],"role":challenge_player_category(p)}
            for p in db.query(ChallengePlayer).filter(ChallengePlayer.team_id.in_(teams))]

def published_tournament(db,tid):
    """Same publication boundary as the existing public league records portal."""
    from models import LeagueSeason,LeagueSeries
    return db.query(LeagueSeason.id).join(LeagueSeries,LeagueSeries.id==LeagueSeason.series_id).filter(
        LeagueSeries.is_active.is_(True),LeagueSeason.tournament_id==tid).first() is not None


def authorized(db,mode,tid,actor,chat_id,group,team_id=None):
    from models import Tournament
    from services import tournament_director as D,tournament_franchise as F,tournament_intelligence as I
    from services.admin_ids import is_bot_admin
    from services.cmu_gpt import OWNER,ADMIN,PUBLIC
    if not actor or mode not in PUBLIC|OWNER|ADMIN:
        return None,None
    if mode in OWNER|ADMIN and group:
        return None,None
    if mode in ADMIN and not is_bot_admin(actor):
        return None,None
    tour=db.get(Tournament,tid)
    if D.scope_status(tour)!="active":
        return None,None
    if mode in OWNER:
        team=F.owned_team(db,tour,team_id,actor) if team_id else None
        return (tour,team) if team else (None,None)
    if mode in ADMIN:
        return tour,None
    # Public modes are public in both group and private chat when the
    # competition is published. Unpublished competitions retain their
    # existing official-chat boundary; owner/admin access to them is DM-only.
    if group:
        if tour.announce_chat_id is not None and tour.announce_chat_id==chat_id:
            return tour,None
        return (tour,None) if published_tournament(db,tid) else (None,None)
    if published_tournament(db,tid) or is_bot_admin(actor) or I.owned_team_ids(db,tour,actor):
        return tour,None
    return None,None

def resolve(db,mode,actor,chat_id,group,tid=None,team_id=None):
    from models import Tournament
    from services import tournament_intelligence as I
    from services.cmu_gpt import OWNER,PUBLIC
    rows=db.query(Tournament).filter(Tournament.is_active.is_(True),Tournament.status=="active")
    if tid is not None: rows=rows.filter(Tournament.id==tid)
    choices=[]
    for tour in rows.order_by(Tournament.id):
        if mode in OWNER:
            for team in sorted(I.owned_team_ids(db,tour,actor)):
                if team_id is None or team_id==team:
                    a,b=authorized(db,mode,tour.id,actor,chat_id,group,team)
                    if a is not None: choices.append((a,b))
        else:
            a,b=authorized(db,mode,tour.id,actor,chat_id,group)
            if a is not None: choices.append((a,b))
    # Prefer the actual tournament group, so another published league does
    # not cause an unnecessary selection prompt during a tournament match.
    if tid is None and group and mode in PUBLIC:
        local=[(t,x) for t,x in choices if t.announce_chat_id==chat_id]
        if local:
            return local
    return choices


def latest_press_choice(db,choices,question):
    """Resolve the default latest-match request across authorized scopes only."""
    from models import TournamentMatch
    # Explicit fixture/team selection and other questions retain the existing
    # disambiguation prompt rather than silently selecting a different league.
    if norm(question).rstrip(".!?") not in (
        "create a fictional interview about the latest recorded match",
        "latest recorded match","latest match","latest"):
        return None
    ids=[t.id for t,_ in choices]
    if not ids:
        return None
    f=(db.query(TournamentMatch.tournament_id)
       .filter(TournamentMatch.tournament_id.in_(ids),
               TournamentMatch.status=="completed",
               TournamentMatch.team1_id.isnot(None),TournamentMatch.team2_id.isnot(None),
               TournamentMatch.completed_at.isnot(None))
       .order_by(TournamentMatch.completed_at.desc(),TournamentMatch.id.desc()).first())
    if f:
        return next(((t,x) for t,x in choices if t.id==f[0]),None)
    return None


def owner_facts(db,tour,team,mode):
    from services import tournament_franchise as F,league_season_service as LS
    report=F.report(db,tour,team)
    out=[f"Authorized franchise: {team.name}.",
         "Available role depth: "+str(report["role_depth"]),
         "Last five recorded results: "+str(report["form"])]
    # Never export report.note, user IDs, roster IDs or unpublished captain choices.
    if report["suggestion"]:
        out.append("Existing rules-validated XI: "+", ".join(p["name"] for p in report["suggestion"]))
    else:
        out.append("Existing XI builder did not return a verified legal selection.")
    for p in report["squad"]:
        out.append(f"Own squad player: {p['name']}, role {p['role']}, OVR {p['rating']}, overseas {p['overseas']}, available {p['available']}.")
    out.extend(f"Visible opponent: {r['name']}, points {r['points']}, NRR {r['nrr']}, form {r['form']}." for r in report["opponents"][:8])
    out.extend(f"Visible fixture {f['match_no']}: {' v '.join(f['teams'])}, {f['status']}." for f in report["fixtures"][:8])
    for c in report["auction_value"][:12]:
        out.append(f"Own recorded contract: {c.get('name') or c.get('player_name') or 'player name unavailable'}, price {c.get('price_lakh')} lakh, appearances {c.get('appearances')}, runs {c.get('runs')}, wickets {c.get('wickets')}.")
    if mode=="transfer":
        season=LS.season_for_tournament(db,tour.id)
        auction=LS.season_auction(db,season) if season else None
        if auction:
            from services import auction_trade_service as T
            phase,reason=T.trade_phase(db,auction)
            out.insert(1,f"Existing trade window: enabled {T.trades_switched_on(auction)}, phase {phase}, reason {reason}. No trade validation or execution performed.")
    return out+rules(db,tour)

def db_facts(db,tour,team,mode,question):
    from models import TournamentMatch,TournamentTeam,TournamentPlayerStats,Match
    from services import tournament_intelligence as I,tournament_director_sources as S
    from services import tournament_editorial_evidence as V
    from services.cmu_gpt import OWNER,ADMIN
    from sqlalchemy.orm import defer
    facts=[f"Selected official CMU simulation tournament: {tour.name}."]
    if mode in OWNER:
        facts.extend(owner_facts(db,tour,team,mode))
    if mode=="rules": facts.extend(rules(db,tour))
    teams=db.query(TournamentTeam).filter_by(tournament_id=tour.id).all()
    names={t.id:t.name for t in teams}
    selected=exact_named(question,names.values())
    if team and team.name not in selected: selected.insert(0,team.name)
    fixtures=db.query(TournamentMatch).options(defer(TournamentMatch.scorecard_json)).filter_by(tournament_id=tour.id).all()
    completed=S._complete([f for f in fixtures if I.confirmed(f)])
    facts.append(f"Confirmed completed {len(completed)} of {sum(I.confirmed(f) for f in fixtures)}; count excludes unresolved slots.")
    if mode in ADMIN:
        counts=Counter(f.status for f in fixtures)
        facts.append("Fixture state counts: "+str(dict(counts)))
        issues=Counter()
        for f in fixtures:
            if f.team1_id is not None and f.team1_id==f.team2_id: issues["same team on both sides"]+=1
            if f.status=="completed" and f.winner_team_id is not None and f.winner_team_id not in (f.team1_id,f.team2_id): issues["winner outside fixture"]+=1
            if f.status=="completed" and not f.completed_at: issues["completion timestamp missing"]+=1
            if f.status=="completed" and f.result_type=="win" and f.winner_team_id is None: issues["win without winner"]+=1
        facts.append("Read-only fixture consistency checks: "+str(dict(issues))+"; this is not evidence of cheating.")
        for t in teams:
            left=sum(I.confirmed(f) and f.status!="completed" and t.id in (f.team1_id,f.team2_id) for f in fixtures)
            facts.append(f"Schedule progress {t.name}: {left} confirmed unfinished fixtures.")
        if mode=="developer":
            facts.append("Only sanitized counts are supplied. No raw application logs, stack traces, secret configuration or source files are available.")
    if mode=="pitch":
        actual=dict(db.query(Match.id,Match.pitch_type).filter(Match.tournament_id==tour.id))
        facts.extend(pitch_facts([dict(status=f.status,simulated=f.is_simulated,pitch=actual.get(f.match_id) or f.pitch_type,
                        runs1=f.inn1_runs,runs2=f.inn2_runs) for f in completed]))
    if mode=="teamweek":
        start,end=week_bounds()
        games=[f for f in completed if f.completed_at and start<=f.completed_at.date()<end and not f.is_simulated]
        facts.extend(weekly_candidates([dict(fixture_id=f.id,players=V.scorecard(f)) for f in games],
                 [dict(id=f.id,status="completed",date=f.completed_at.isoformat(),simulated=False) for f in games],roles=recorded_roles(db,tour)))
    if mode=="history":
        facts.extend(S.award_facts(db,tour))
        if len(selected)>=2 and (tour.kind or "challenge")=="challenge":
            from services import franchise_rivalry as R
            try:
                h=R.compare(db,tour,selected[0],selected[1])
                facts.append(f"Linked-season rivalry: {h['team_a']} {h['wins_a']} wins, {h['team_b']} {h['wins_b']} wins; {h['ties']} ties, {h['no_results']} no results, {h['available_seasons']} available seasons.")
            except ValueError:
                facts.append("No unique linked-season franchise identity.")
    if mode in ("tactical","press","studio"):
        match=re.search(r"\bfixture\s+(\d+)\b",question,re.I)
        pool=[f for f in completed if f.id==int(match.group(1))] if match else [f for f in completed if not selected or any(names.get(t) in selected for t in (f.team1_id,f.team2_id))][-1:]
        if len(pool)==1:
            f=pool[0]
            facts.append(f"Recorded fixture {f.id}: "+S._result(f,names))
            facts.extend(V.match_facts(f))
        elif match: facts.append("Requested fixture ID is unavailable in this tournament.")
        else: facts.append("No confirmed completed match is recorded in this tournament; do not invent an interview about an actual result.")
    if mode=="scout":
        from services import auction_intel as A,auction_scouting as SC,league_season_service as LS
        from html import unescape
        name=question.split("|",1)[0].strip()
        if len(name)<=100:
            identity=A.resolve(db,name)
            season=LS.season_for_tournament(db,tour.id)
            auction=LS.season_auction(db,season) if season else None
            if identity.status=="ok" and auction and auction.published_at:
                block=SC.scout_block(db,auction,identity.identity)
                facts.extend(unescape(re.sub(r"<[^>]*>","",line)) for line in block.splitlines() if line.strip())
            elif identity.status=="ambiguous":
                facts.append("Player identity ambiguous; use exact name. No valuation selected.")
    for table in I.tables(db,tour):
        for rank,r in enumerate(table["teams"],1):
            facts.append(f"{table['name']} rank {rank}: {r['name']}, {r['played']} played, {r['points']} points, NRR {r['nrr']}.")
    rows=db.query(TournamentPlayerStats).filter_by(tournament_id=tour.id).all()
    chosen=[r for r in rows if r.name and (norm(r.name) in norm(question) or r.team_name in selected)]
    chosen=chosen[:24]+sorted(rows,key=lambda r:-(r.bat_runs or 0))[:8]+sorted(rows,key=lambda r:-(r.bowl_wickets or 0))[:8]
    seen=set()
    for r in chosen:
        if r.id in seen or not r.name: continue
        seen.add(r.id)
        facts.append(f"Recorded player row: {r.name}, {r.team_name}, {r.matches} matches, {r.bat_runs} runs from {r.bat_balls} balls, {r.bowl_wickets} wickets for {r.bowl_runs} runs from {r.bowl_balls} balls.")
    related=[f for f in completed if not selected or any(names.get(t) in selected for t in (f.team1_id,f.team2_id))]
    facts.extend(f"Fixture {f.id}: "+S._result(f,names) for f in related[-10:])
    if mode in ("opposition","coach","studio","admin"):
        visible=I.fixture_list(db,tour,"pending",0)
        facts.extend(f"Visible unfinished fixture {f['id']}: {' v '.join(f['teams'])}, {f['status']}." for f in visible["fixtures"][:8])
    return facts


def player_line(p):
    return f"Published player aggregate: {p.get('name')}, team {p.get('team') or 'not recorded'} — "+", ".join(
        f"{k} {p[k]}" for k in ("matches","runs","balls","average","sr","wickets","bowled","conceded","economy","fifties","hundreds") if type(p.get(k)) in (int,float))

def fixture_line(f):
    return f"Fixture ID {f.get('id')}, {f.get('season') or 'selected season'}, {f.get('stage') or 'stage unknown'}: {f.get('team1')} v {f.get('team2')}; {f.get('result') or f.get('status') or 'result unavailable'}"+(" (administrative simulation)" if f.get("simulated") else "")

def public_facts(series,season,mode,question):
    """Use only the server-side published export, never client-supplied facts."""
    fixtures=[f for f in series.get("fixtures",[]) if f.get("season_id")==season["id"]]
    matches=[m for m in series.get("matches",[]) if m.get("season_id")==season["id"]]
    completed=[f for f in fixtures if f.get("status")=="completed"]
    completed.sort(key=lambda f:(str(f.get("date") or ""),str(f.get("id") or "")),reverse=True)
    facts=[f"Selected published CMU simulation competition {series['name']}, {season.get('name','season')}.",
           f"Snapshot coverage: {len(completed)} completed of {len(fixtures)} published fixture rows, including unresolved slots if present."]
    names=[r.get("name") for r in season.get("standings",[]) if r.get("name")]
    selected=exact_named(question,names)
    players=[p for p in season.get("players",[]) if p.get("name") and not p.get("ambiguous_identity")]
    if mode=="rules":
        facts.extend(season.get("ai_rules") or ["Full configured rulebook not exported."])
    if mode=="pitch":
        facts.extend(pitch_facts(fixtures))
    if mode=="teamweek":
        facts.extend(weekly_candidates(matches,fixtures,roles=season.get("ai_roles",[])))
    if mode in ("history","opposition") and len(selected)>=2:
        a,b=selected[:2]
        pool=series.get("fixtures",[]) if mode=="history" else completed
        meetings=[f for f in pool if f.get("status")=="completed" and {norm(f.get("team1")),norm(f.get("team2"))}=={norm(a),norm(b)}]
        wins=Counter(f.get("winner") for f in meetings if f.get("winner"))
        facts.append(f"Recorded meetings in {'published series' if mode=='history' else 'selected season'}: {a} versus {b}, {len(meetings)} completed, {a} wins {wins[a]}, {b} wins {wins[b]}.")
        facts.extend(fixture_line(f) for f in meetings[-10:])
    if mode=="history":
        facts.extend("Published season: "+str(s.get("name"))+"; "+str(s.get("status")) for s in series.get("seasons",[])[-10:])
        for s in series.get("seasons",[])[-10:]:
            facts.extend(s.get("ai_honours",[])[:5])
    if mode in ("tactical","press","studio"):
        match=re.search(r"\bfixture\s+(\d+)\b",question,re.I)
        requested=[m for m in matches if str(m.get("fixture_id"))==match.group(1)] if match else []
        if not requested and not match:
            candidates=[m for m in matches if not selected or any(n in (m.get("team1"),m.get("team2")) for n in selected)]
            requested=sorted(candidates,key=lambda m:str(m.get("date") or ""),reverse=True)[:1]
        if len(requested)==1:
            m=requested[0]
            facts.append(f"Selected fixture {m.get('fixture_id')}: {m.get('team1')} v {m.get('team2')} — {m.get('result')}.")
            for p in m.get("players",[])[:24]:
                facts.append(f"Recorded scorecard: {p.get('name')}, {p.get('team_name')}, "+", ".join(f"{k}={p[k]}" for k in ("bat_runs","bat_balls","bowl_wickets","bowl_runs","bowl_balls") if type(p.get(k)) is int))
            facts.extend(str(e.get("text")) for e in m.get("commentary",[])[:12] if e.get("text"))
        elif match:
            facts.append("The requested fixture ID has no unique published scorecard.")
    for row in season.get("standings",[])[:20]:
        facts.append(f"Published table: {row.get('name')}, played {row.get('played')}, points {row.get('points')}, NRR {row.get('nrr')}.")
    relevant=[p for p in players if norm(p["name"]) in norm(question) or any(norm(n)==norm(p.get("team")) or n in (p.get("teams") or []) for n in selected)]
    leaders=sorted(players,key=lambda p:-(p.get("runs") if type(p.get("runs"))is int else -1))[:8]+sorted(players,key=lambda p:-(p.get("wickets") if type(p.get("wickets"))is int else -1))[:8]
    facts.extend(player_line(p) for p in relevant[:24]+leaders)
    own=[f for f in completed if not selected or any(n in (f.get("team1"),f.get("team2")) for n in selected)]
    facts.extend(fixture_line(f) for f in own[:10])
    if mode=="studio":
        facts.extend("Published newsroom headline: "+s["headline"] for s in season.get("editorial",[])[:5] if s.get("headline"))
    facts.append("Only the supplied published sample supports CMU claims. Missing phase splits, auction prices, fantasy scoring, and causal comparisons remain unknown.")
    return facts
