"""Transactional local tournament persistence. No HT or CMU rewards."""
import json
import secrets
import time
from sqlalchemy.exc import IntegrityError
from database import get_session
from models_hitsix import HitSixTournament as Row
from services import hitsix_tournament as E

# Set by Application.start after polling startup, not by module import.
READY_AT=None


def mark_ready():
    global READY_AT
    READY_AT=time.time()


def snapshot(row,s=None):
    return dict(id=row.id,chat=row.chat_id,status=row.status,deadline=row.deadline,
                revision=row.revision,state=E.public(s if s is not None else json.loads(row.state_json)))


def load(chat,event_id=None):
    with get_session() as db:
        q=db.query(Row).filter_by(chat_id=chat)
        row=q.filter_by(id=event_id).first() if event_id is not None else q.order_by(Row.id.desc()).first()
        return snapshot(row) if row else None


def load_by_id(event_id):
    with get_session() as db:
        row=db.get(Row,event_id)
        return snapshot(row) if row else None


def create(chat,owner,mode,size,count, *, title=None, registration_minutes=15, manual_release=False):
    from handlers.hitfest import protected
    from services.hitfest_lock import active_battle_in_chat, lock_chat_slot
    s=E.new(mode,size,count,owner)
    s["seed"]=secrets.token_hex(16)
    if not 1<=registration_minutes<=1440:
        raise E.RuleError("Registration must be 1–1440 minutes")
    s.update(title=(title or mode.title())[:100],manual_release=bool(manual_release),team_names={})
    if protected(chat):
        raise E.RuleError("Finish the current protected match first")
    with get_session() as db:
        lock_chat_slot(db,chat)
        if active_battle_in_chat(db,chat):
            raise E.RuleError("An event is already active in this group")
        row=Row(chat_id=chat,active_slot=chat,status="registration",revision=0,
                deadline=int(time.time())+registration_minutes*60,state_json=json.dumps(s))
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise E.RuleError("An event is already active")
        return snapshot(row,s)


def change(chat,event_id,actor,action,*args, admin=False, expected_revision=None):
    from services.hitfest_service import _captain_busy
    with get_session() as db:
        # Acquire manager lock before event row on joins, consistent with the
        # existing HitFest admission path; no network calls while locked.
        if action in ("join","cupjoin","accept_invite"):
            p=args[0]
            if p["tg"]!=actor or _captain_busy(db,p["user"]):
                raise E.RuleError("Finish your current game before joining")
        row=db.query(Row).filter_by(chat_id=chat,id=event_id).with_for_update().first()
        if not row or row.active_slot is None:
            raise E.RuleError("No active event")
        if expected_revision is not None and row.revision!=expected_revision:
            raise E.RuleError("Tournament changed; refresh the page and retry")
        s=json.loads(row.state_json)
        now=int(time.time())
        previous=s["seq"]
        previous_fixture=s["fixture_no"]
        previous_round=s["round"]
        if action=="tick":
            if now<row.deadline:
                return None
            if s["status"] in ("registration","draft"):
                s.update(status="cancelled",note="Registration or draft expired")
            elif s["status"]=="paused":
                if not s.get("resume_at"):
                    return None
                s.update(status="active",resume_at=0)
                row.deadline=now+E.CLOCK
            elif READY_AT is not None and row.deadline <= READY_AT:
                # An active clock that expired before readiness gets one fresh clock.
                row.deadline=now+E.CLOCK
            else:
                E.timeout(s)
        elif action=="cancel":
            if not admin and actor!=s["owner"]:
                raise E.RuleError("Only the host can cancel")
            s.update(status="cancelled",note="Website commissioner cancelled" if admin else "Host cancelled",pending={})
        elif admin and action in ("pause","resume","schedule","extend","rename","remove","move","rules","refresh","order","invite","revoke_invite","plan_fixture","unplan_fixture"):
            if action=="refresh":
                return snapshot(row,s)
            if action=="pause":
                if s["status"]!="active":
                    raise E.RuleError("Only active gameplay can be paused")
                s.update(status="paused",resume_at=0)
                row.deadline=0
            elif action in ("plan_fixture","unplan_fixture"):
                if s["mode"]=="survival":
                    raise E.RuleError("Schedule Survival rounds individually after they pause")
                no=int(args[0])
                # The engine may create additional replay/tiebreak fixtures.
                # Plans target sequential fixture numbers, not team pairings.
                if no<=s["fixture_no"] or no>s["fixture_no"]+100:
                    raise E.RuleError("Choose a future fixture number (within next 100)")
                plan=s.setdefault("fixture_plan",{})
                if action=="unplan_fixture":
                    plan.pop(str(no),None)
                else:
                    at=int(args[1])
                    if not now<at<=now+366*86400:
                        raise E.RuleError("Choose a future UTC time within one year")
                    plan[str(no)]=at
            elif action in ("resume","schedule"):
                if s["status"]!="paused":
                    raise E.RuleError("Pause gameplay before releasing or scheduling")
                if action=="resume":
                    s.update(status="active",resume_at=0)
                    row.deadline=now+E.CLOCK
                else:
                    at=int(args[0])
                    if not now<at<=now+366*86400:
                        raise E.RuleError("Choose a future UTC time within one year")
                    s["resume_at"]=at
                    row.deadline=at
            else:
                if s["status"]!="registration" or now>=row.deadline:
                    raise E.RuleError("Registration must be open")
                if action=="extend":
                    minutes=int(args[0])
                    if not 1<=minutes<=1440:
                        raise E.RuleError("Use 1–1440 minutes")
                    row.deadline=now+minutes*60
                elif action=="invite":
                    tg,team,label=args
                    if s["mode"]=="worldcup":
                        raise E.RuleError("World Cup entrants must register from their own group")
                    if any(p["tg"]==tg for p in s["players"]):
                        raise E.RuleError("Manager is already registered")
                    if s["mode"]=="survival":
                        team=0
                    elif s["mode"]=="franchise":
                        if not 0<=team<=s["count"]:
                            raise E.RuleError("Use 0 for draft pool or a franchise number")
                    elif not 1<=team<=s["count"]:
                        raise E.RuleError("Invalid team")
                    invites=s.setdefault("invites",{})
                    if len(invites)>=128 and str(tg) not in invites:
                        raise E.RuleError("Invitation limit reached; revoke unused invitations")
                    invites[str(tg)]=dict(team=team,label=str(label)[:60],token=secrets.token_hex(5))
                elif action=="revoke_invite":
                    if str(args[0]) not in s.get("invites",{}):
                        raise E.RuleError("Invitation not found")
                    del s["invites"][str(args[0])]
                elif action=="rename":
                    team_id,label=args
                    label=str(label).strip()[:50]
                    if s["mode"] in ("survival","worldcup") or not 1<=team_id<=s["count"] or not label:
                        raise E.RuleError("Invalid team name")
                    s.setdefault("team_names",{})[str(team_id)]=label
                elif action=="remove":
                    if not any(p["tg"]==args[0] for p in s["players"]):
                        raise E.RuleError("Manager is not registered")
                    E.leave(s,args[0])
                elif action=="move":
                    tg,team=args
                    if s["mode"] in ("survival","franchise","worldcup"):
                        raise E.RuleError("Team assignment is locked to the registration format")
                    p=next((x for x in s["players"] if x["tg"]==tg),None)
                    if p is None or not 1<=team<=s["count"] or len(E.roster(s,team))>=s["size"]:
                        raise E.RuleError("Invalid manager or full team")
                    p["team"]=team
                elif action=="order":
                    team,ids=args
                    if s["mode"] in ("survival","franchise","worldcup") or not 1<=team<=s["count"]:
                        raise E.RuleError("Ordering is unavailable for this format")
                    current=E.roster(s,team)
                    if sorted(ids)!=sorted(current) or len(ids)!=len(set(ids)):
                        raise E.RuleError("Order must contain each registered team member exactly once")
                    by_id={p["tg"]:p for p in s["players"]}
                    s["players"]=[p for p in s["players"] if p["team"]!=team]+[by_id[i] for i in ids]
                elif action=="rules":
                    # Rules can only change before the first registration.
                    if s["players"] or s.get("invites"):
                        raise E.RuleError("Rules are frozen once managers register or invitations are issued")
                    mode,size,count,title,manual=args
                    revised=E.new(mode,size,count,s["owner"])
                    revised.update(seed=s["seed"],title=str(title)[:100],
                                   manual_release=bool(manual),team_names={})
                    s=revised
        else:
            if now>=row.deadline:
                raise E.RuleError("Clock expired; wait for automatic processing")
            if action=="join":
                if s["mode"]=="worldcup":
                    raise E.RuleError("Use /htcupjoin from the group you represent")
                E.join(s,p,args[1])
            elif action=="accept_invite":
                if s["status"]!="registration":
                    raise E.RuleError("Registration closed")
                invite=s.get("invites",{}).get(str(actor))
                if not invite or invite["token"]!=args[1]:
                    raise E.RuleError("Invitation expired or replaced")
                E.join(s,p,invite["team"])
                del s["invites"][str(actor)]
            elif action=="cupjoin":
                E.cup_join(s,p,*args[1:])
            elif action=="pick":
                if admin:
                    if s["status"]!="draft":
                        raise E.RuleError("Draft not active")
                    # Audited website commissioner pick, not a player callback.
                    actor=s["captains"][str(s["draft_queue"][0])]
                    s.setdefault("commissioner_picks",[]).append(dict(team=s["draft_queue"][0],target=args[0],at=now))
                E.draft_pick(s,actor,args[0])
            elif action=="leave":
                E.leave(s,actor)
            elif action=="cupleave":
                if s["mode"]!="worldcup" or not any(p["tg"]==actor for p in s["players"]):
                    raise E.RuleError("You are not registered in this World Cup")
                E.leave(s,actor)
            elif action=="start":
                if not admin and actor!=s["owner"]:
                    raise E.RuleError("Only the host can start")
                if s["mode"]=="worldcup" and (not args or args[0]!=row.revision):
                    raise E.RuleError("Roster changed during membership verification; retry start")
                E.start(s)
            elif action=="select":
                E.select(s,actor,*args)
            else:
                raise E.RuleError("Unknown action")
        if s["status"]=="active" and (
                s["fixture_no"]!=previous_fixture or
                (s["mode"]=="survival" and s["round"]!=previous_round)):
            planned=s.get("fixture_plan",{}).get(str(s["fixture_no"])) if s["fixture_no"]!=previous_fixture else None
            if planned or s.get("manual_release"):
                # If an earlier match overruns, wait for organizer rather than
                # starting a new fixture with an already expired clock.
                release=planned if planned and planned>now else 0
                s.update(status="paused",resume_at=release)
                row.deadline=release
        if s["status"] in ("cancelled","completed"):
            row.active_slot=None
            row.deadline=0
        elif s["seq"]!=previous and s["status"]!="paused":
            row.deadline=now+(120 if s["status"]=="draft" else E.CLOCK)
        row.status=s["status"]
        row.revision+=1
        row.state_json=json.dumps(s)
        db.commit()
        return snapshot(row,s)


def due():
    with get_session() as db:
        return [(c,i) for c,i in db.query(Row.chat_id,Row.id).filter(
            Row.active_slot.isnot(None),Row.deadline>0,Row.deadline<=int(time.time())).limit(30).all()]
