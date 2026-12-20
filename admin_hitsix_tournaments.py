"""CIPL-style HitSix tournament overview and management.
All POST operations are CSRF-protected admin requests, never direct bot calls.
"""
from datetime import datetime, timezone
from flask import abort, flash, redirect, render_template, request, url_for
from database import get_session
from models import BotChat, User
from models_hitsix import HitSixTournament as Row, HitSixTournamentAction as Action
from services import hitsix_tournament as E, hitsix_tournament_admin as A
from services import hitsix_tournament_service as S

LABELS={
    "survival":"Survival Arena","pvp":"Team PvP","relay":"Team Relay",
    "king":"King of the Arena","triple":"Triple Threat","swiss":"Swiss Championship",
    "league":"Premier League","knockout":"Knockout Cup",
    "franchise":"Franchise League","worldcup":"Group World Cup",
}


def rules(form):
    mode=form.get("mode","")
    size=1 if mode=="survival" else int(form.get("size",0))
    count=int(form.get("count",0))
    title=form.get("title","").strip()
    if not title or len(title)>100:
        raise E.RuleError("Tournament name must be 1–100 characters")
    E.new(mode,size,count,1)
    return mode,size,count,title,form.get("manual")=="1"


def parse_action(action,form):
    if action in ("start","cancel","pause","resume","refresh"):
        return []
    if action=="rules":
        return list(rules(form))
    if action in ("schedule","plan_fixture"):
        at=datetime.fromisoformat(form["at"])
        if at.tzinfo is None:
            at=at.replace(tzinfo=timezone.utc)
        epoch=int(at.timestamp())
        return [int(form["fixture"]),epoch] if action=="plan_fixture" else [epoch]
    if action=="unplan_fixture":
        return [int(form["fixture"])]
    if action=="extend":
        return [int(form["minutes"])]
    if action=="rename":
        return [int(form["team"]),form["label"]]
    if action in ("remove","pick","revoke_invite"):
        return [int(form["tg"])]
    if action=="invite":
        tg=int(form["tg"])
        with get_session() as db:
            user=db.query(User).filter_by(telegram_id=tg).first()
            if user is None:
                raise E.RuleError("Manager is not registered")
            label=user.username or user.first_name or str(tg)
        return [tg,int(form.get("team",0)),label]
    if action=="move":
        return [int(form["tg"]),int(form["team"])]
    if action=="order":
        return [int(form["team"]),[int(x.strip()) for x in form["ids"].split(",") if x.strip()]]
    raise E.RuleError("Unknown action")


def view(b):
    s=b["state"]
    names={p["tg"]:p["name"] for p in s["players"]}
    def team(t):
        if s["mode"]=="survival":
            return names.get(int(t),str(t))
        return s.get("origins",{}).get(str(t),{}).get("name") or s.get("team_names",{}).get(str(t)) or f"Team {t}"
    standings=[dict(team=team(t),**s["table"][t]) for t in E.rank_teams(s)]
    fixtures=[dict(no=f["no"],teams=" / ".join(team(t) for t in f["teams"]),
                   scores=" / ".join(str(f["scores"][t]) for t in f["teams"]),
                   winners=", ".join(team(t) for t in f["winners"])) for f in s["fixtures"]]
    stats={tg:dict(name=n,runs=0,balls=0,sixes=0,wickets=0,bowled=0,conceded=0,auto=0)
           for tg,n in names.items()}
    for d in s["records"]:
        r=0 if d["outcome"]=="W" else int(d["outcome"])
        x=stats[d["batter"]]
        x["runs"]+=r
        x["balls"]+=1
        x["sixes"]+=int(r==6)
        if "bat" in d["auto"]:
            x["auto"]+=1
        if d["bowler"] is not None:
            y=stats[d["bowler"]]
            y["bowled"]+=1
            y["conceded"]+=r
            y["wickets"]+=int(d["outcome"]=="W")
            if "bowl" in d["auto"]:
                y["auto"]+=1
    current=[]
    if s.get("match"):
        m=s["match"]
        live=s["status"] in ("active","paused")
        active_team=str(E.player(s,s["batter"])["team"]) if live else None
        for t,r in m["scores"].items():
            w=m["wickets"][t]
            if t==active_team:
                r+=sum(int(x) for x in s["over"] if x!="W")
                w+=s["over"].count("W")
            current.append(dict(team=team(t),runs=r,wickets=w))
    return dict(b=b,s=s,names=names,team=team,standings=standings,fixtures=fixtures,
                stats=sorted(stats.values(),key=lambda x:-x["runs"]),current=current,
                upcoming=[[team(t) for t in pair] for pair in s.get("schedule",[])],
                winners=[team(t) for t in s["winner"]],
                release_text=datetime.fromtimestamp(s["resume_at"],timezone.utc).strftime("%d %b %Y %H:%M UTC") if s.get("resume_at") else None,
                plans=[dict(no=int(n),at=datetime.fromtimestamp(t,timezone.utc).strftime("%d %b %Y %H:%M UTC")) for n,t in sorted(s.get("fixture_plan",{}).items(),key=lambda item:int(item[0])) if int(n)>s["fixture_no"]])


def register(app,*,login_required,log_admin):
    def audit(action,aid,event_id):
        with get_session() as db:
            log_admin(db,"hitsix_"+action,target_type="hitsix_tournament",
                      target_id=event_id,detail=f"Website request #{aid}")
            db.commit()

    @app.route("/hitsix-tournaments",methods=["GET","POST"])
    @login_required
    def admin_hitsix_list():
        if request.method=="POST":
            try:
                mode,size,count,title,manual=rules(request.form)
                chat=int(request.form["chat"])
                owner=int(request.form["owner"])
                minutes=int(request.form.get("minutes",15))
                if owner<=0 or not 1<=minutes<=1440:
                    raise E.RuleError("Invalid host or registration duration")
                with get_session() as db:
                    if not db.query(BotChat.id).filter_by(chat_id=chat,is_active=True).filter(
                            BotChat.chat_type.in_(("group","supergroup"))).first():
                        raise E.RuleError("Choose a known active group")
                    if not db.query(User.id).filter_by(telegram_id=owner).first():
                        raise E.RuleError("Host must be a registered manager")
                aid=A.enqueue(chat,None,None,"create",dict(mode=mode,size=size,count=count,
                              title=title,manual=manual,owner=owner,minutes=minutes))
                audit("create",aid,None)
                flash(f"Creation queued (request #{aid}). Refresh to see the result.","success")
            except (ValueError,KeyError) as exc:
                flash(str(exc),"error")
            return redirect(url_for("admin_hitsix_list"))
        with get_session() as db:
            rows=db.query(Row).order_by(Row.id.desc()).limit(100).all()
            events=[S.snapshot(r) for r in rows]
            groups=db.query(BotChat).filter_by(is_active=True).filter(
                BotChat.chat_type.in_(("group","supergroup"))).order_by(BotChat.title).all()
            group_list=[dict(id=g.chat_id,title=g.title or str(g.chat_id)) for g in groups]
            receipts=db.query(Action).order_by(Action.id.desc()).limit(25).all()
            return render_template("admin_hitsix_tournaments.html",events=events,groups=group_list,
                                   receipts=receipts,labels=LABELS)

    @app.route("/hitsix-tournaments/<int:event_id>",methods=["GET","POST"])
    @login_required
    def admin_hitsix_detail(event_id):
        b=S.load_by_id(event_id)
        if b is None:
            abort(404)
        if request.method=="POST":
            try:
                action=request.form["action"]
                revision=int(request.form["revision"])
                if revision!=b["revision"]:
                    raise E.RuleError("Tournament changed; refresh the page")
                args=parse_action(action,request.form)
                aid=A.enqueue(b["chat"],event_id,revision,action,dict(args=args))
                audit(action,aid,event_id)
                flash(f"Queued {action} (request #{aid}). Refresh for receipt.","success")
            except (ValueError,KeyError) as exc:
                flash(str(exc),"error")
            return redirect(url_for("admin_hitsix_detail",event_id=event_id))
        with get_session() as db:
            receipts=db.query(Action).filter_by(event_id=event_id).order_by(Action.id.desc()).limit(30).all()
            return render_template("admin_hitsix_tournament_detail.html",**view(b),labels=LABELS,
                                   receipts=receipts)
