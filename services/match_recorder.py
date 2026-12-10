"""Opt-in tournament mirror outbox. No Telegram requests on gameplay paths.

The worker uses a different Telegram token. Only whitelisted scorecard
evidence leaves the database, never raw state, future picks or RNG seeds.
"""
import hashlib
import json
import logging
import os
import zlib
from datetime import datetime
from io import BytesIO

logger = logging.getLogger(__name__)
MAX_RAW = 12 * 1024 * 1024
MAX_COMPRESSED = 2 * 1024 * 1024


def enabled():
    return os.getenv("MATCH_RECORDER_ENABLED", "").lower() in ("1", "true", "yes", "on")


def _flag(name,default=True):
    return os.getenv(name,"1" if default else "0").lower() in ("1","true","yes","on")


def eligible(state, *, event=False):
    if not enabled() or not isinstance(state,dict):
        return False
    if event:
        return _flag("RECORDER_LIVE_EVENTS")
    if state.get("is_spectator") or state.get("is_bot_vs_bot") or state.get("is_vsbot") or state.get("bot_user_id"):
        if not _flag("RECORDER_BOT_MATCHES"):
            return False
    if int(state.get("chat_id") or 0) >= 0 and not _flag("RECORDER_PRIVATE_MATCHES",False):
        return False
    if state.get("tournament_id"):
        return _flag("RECORDER_TOURNAMENT")
    if state.get("mode")=="cipl_approach":
        return _flag("RECORDER_CIPL")
    return _flag("RECORDER_PLAYMATCH")


def latest_over(state):
    if not isinstance(state, dict):
        return None
    innings = state.get("innings")
    if innings not in (1, 2):
        return None
    if state.get("mode")=="cipl_approach" or "approach_log" in state:
        log=state.get("approach_log") or []
        expected=innings
        if not log and innings==2:
            log=state.get("inn1_approach_log") or []
            expected=1
        if not isinstance(log,list) or not log or not isinstance(log[-1],dict):
            return None
        last=log[-1]
        over=last.get("over")
        inn=last.get("innings")
        if inn!=expected or not isinstance(over,int) or over<=0:
            return None
        return inn,over
    # Regular ball-by-ball engine: an over is complete only after the
    # persisted pointer advances, or the innings ends part-way through it.
    if not all(k in state for k in ("current_over","current_ball","overs","total_runs","total_wickets","bat_stats","bowl_stats")):
        return None
    from services.match_engine import is_innings_over
    current,ball=int(state["current_over"]),int(state["current_ball"])
    if is_innings_over(state) and ball>0:
        return innings,current
    completed=current-1
    return (innings,completed) if completed>0 else None


def _insert(session, mid, state, key, kind, extra=None):
    """Idempotent per over/kind. Store a durable copy, not a mutable live pointer."""
    from models import MatchRecorderJob as Job
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    raw = json.dumps({"state": state, **(extra or {})}, ensure_ascii=False, default=str).encode("utf-8")
    if len(raw) > MAX_RAW:
        raise ValueError("Recorder checkpoint too large")
    compressed = zlib.compress(raw, 1)
    if len(compressed) > MAX_COMPRESSED:
        raise ValueError("Recorder compressed checkpoint too large")
    insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}.get(session.get_bind().dialect.name)
    if insert is None:
        raise ValueError("Unsupported recorder database")
    now = datetime.utcnow()
    session.execute(insert(Job).values(match_id=mid,event_key=key,
        tournament_id=int(state.get("tournament_id") or 0),kind=kind,payload=compressed,
        digest=hashlib.sha256(raw).hexdigest(),created_at=now,due_at=now,
        status="pending",attempts=0).on_conflict_do_nothing(index_elements=["match_id","event_key"]))


def capture_over(session, mid, state, previous=None):
    if not enabled():
        return
    try:
        if not eligible(state) or str(state.get("match_id"))!=str(mid):
            return
        marker = latest_over(state)
        if marker is None or marker == latest_over(previous):
            return
        innings, over = marker
        with session.begin_nested():
            _insert(session, mid, state, f"I{innings}-O{over}", "over",
                    {"innings": innings, "over": over})
    except Exception:
        logger.exception("Master recorder over enqueue failed match=%s", mid)


def images_enabled():
    return _flag("MATCH_RECORDER_IMAGES")


def _queue_final(session, mid, state, extra):
    """Final evidence and image are independent of gameplay Telegram sends."""
    _insert(session, mid, state, "FINAL-TXT", "final", extra)
    if images_enabled():
        _insert(session, mid, state, "FINAL-IMAGE", "image", extra)


def capture_final(session, mid, state, result, result_text, potm):
    """Called inside the ordinary official CIPL finalization transaction."""
    if not enabled():
        return
    try:
        if not eligible(state) or str(state.get("match_id"))!=str(mid):
            return
        extra = dict(result=result,result_text=result_text,potm=potm)
        with session.begin_nested():
            _queue_final(session,mid,state,extra)
    except Exception:
        logger.exception("Master recorder final enqueue failed match=%s",mid)


def decode(payload,digest):
    obj=zlib.decompressobj()
    raw=obj.decompress(payload,MAX_RAW+1)
    if len(raw)>MAX_RAW or obj.unconsumed_tail or not obj.eof or hashlib.sha256(raw).hexdigest()!=digest:
        raise ValueError("Recorder checkpoint integrity failure")
    data=json.loads(raw)
    if not isinstance(data,dict) or not isinstance(data.get("state"),dict):
        raise ValueError("Invalid recorder checkpoint")
    return data


def _rows(rows,fields):
    if not isinstance(rows,list):
        return []
    return [" | ".join(f"{key}={row[key]}" for key in fields if key in row)
            for row in rows if isinstance(row,dict)]


def render_text(mid,kind,data):
    state=data["state"]
    final=kind=="final"
    if final:
        header="CMU MASTER MATCH RECORDER — OFFICIAL RESULT SNAPSHOT"
    elif kind=="super_over":
        header="CMU MASTER MATCH RECORDER — SUPER OVER INNINGS EVIDENCE"
    else:
        header=f"CMU MASTER MATCH RECORDER — LIVE EVIDENCE (innings {data['innings']}, over {data['over']})"
    identity=data.get("identity") or f"Match #{mid}"
    lines=[header,f"{identity} | Tournament #{state.get('tournament_id') or 'N/A'} | Fixture row #{state.get('reserved_fixture_id','unknown')}",
           "This file records committed gameplay; live snapshots are not official results." if not final else
           "Recorded when the official match transaction committed. Later corrections may supersede this file."]
    try:
        from services.match_webapp_service import approach_scorecard,_build_text_scorecard
        card=data.get("card") or approach_scorecard(state)
        lines.append(_build_text_scorecard(mid,card["innings"],data.get("result_text") if final else None,
                            card.get("super_over"),state=state,potm=data.get("potm") if final else None))
    except Exception:
        # A renderer failure must not erase the only independent copy of the score.
        logger.exception("Master recorder scorecard renderer failed match=%s",mid)
        lines+=["PARTIAL SCORECARD — normal renderer failed."]
        if state.get("innings")==2:
            lines.append(f"Innings 1: {state.get('inn1_team','Unknown')} {state.get('inn1_runs','Unknown')}/{state.get('inn1_wickets','Unknown')} ({state.get('inn1_overs','Unknown')})")
        lines.append(f"Current innings: {state.get('bat_team_name','Unknown')} {state.get('total_runs','Unknown')}/{state.get('total_wickets','Unknown')}")
        for prefix in ("inn1_",""):
            for side in ("bat","bowl"):
                players=state.get(prefix+side+"_xi") or []
                stats=state.get(prefix+side+"_stats") or {}
                if isinstance(players,list) and isinstance(stats,dict):
                    for player in players:
                        if not isinstance(player,dict):
                            continue
                        row=stats.get(str(player.get("roster_id"))) or {}
                        if isinstance(row,dict) and row:
                            lines += _rows([{"name":player.get("name"),**{k:v for k,v in row.items() if k in ("runs","balls","fours","sixes","out","how_out","wickets","maidens","overs_done")}}],
                                ("name","runs","balls","fours","sixes","out","how_out","wickets","maidens","overs_done"))
    for inning in (data.get("card") or {}).get("innings",[]):
        if isinstance(inning,dict) and inning.get("super_over"):
            lines += ["",f"SUPER OVER ROUND {inning.get('round','?')} — {inning.get('bat_team','Unknown')}",
                      *_rows(inning.get("deliveries"),("ball","over","runs","wicket","commentary","text","batter","bowler","eventKey"))]
    lines += ["", "PLAYING XI (recorded names)"]
    for key in ("inn1_bat_xi","inn1_bowl_xi","bat_xi","bowl_xi"):
        players=state.get(key)
        if isinstance(players,list):
            lines.append(key+": "+", ".join(str(p.get("name","Unknown")) for p in players if isinstance(p,dict)))
    lines += ["", "RECORDED BALL-BY-BALL EVIDENCE (no reconstructed deliveries)"]
    lines += _rows(state.get("record_deliveries"),("seq","innings","phase","batter","bowler","legal","team_runs","bat_runs","extra_type","wicket","how","fielder","dropped_catch","drop_fielder")) or ["Unavailable"]
    lines += ["", "OVER HISTORY"]
    for key in ("inn1_approach_log","approach_log"):
        lines += _rows(state.get(key),("innings","over","bowler","runs","wickets","balls","timeline"))
    lines += ["", "Missing information is not zero. Raw gameplay state and hidden tactical choices are not included."]
    return "\n".join(lines)+"\n"


def _health():
    from database import get_session
    from models import MatchRecorderJob as Job
    from sqlalchemy import func
    session=get_session()
    try:
        counts=dict(session.query(Job.status,func.count()).group_by(Job.status).all())
        recent=session.query(Job).filter_by(status="sent").order_by(Job.created_at.desc()).first()
        failed=session.query(Job).filter_by(status="failed").order_by(Job.created_at.desc()).limit(5).all()
        return counts, (f"#{recent.match_id} {recent.event_key}" if recent else "None"), [(j.match_id,j.event_key,j.last_error) for j in failed]
    finally:
        session.close()


def _image_health():
    from database import get_session
    from models import MatchRecorderJob as Job
    from sqlalchemy import func
    session = get_session()
    try:
        counts = dict(session.query(Job.status, func.count()).filter_by(kind="image")
                      .group_by(Job.status).all())
        return ", ".join(f"{key}={value}" for key,value in sorted(counts.items())) or "none queued"
    finally:
        session.close()


async def health_handler(update,context):
    import asyncio
    from services.admin_ids import is_bot_admin
    if not update.effective_user or not is_bot_admin(update.effective_user.id):
        return
    try:
        counts,recent,failed=await asyncio.to_thread(_health)
        lines=["CMU MASTER RECORDER",f"Capture enabled: {enabled()}",
               "Queue: "+(", ".join(f"{k}={v}" for k,v in sorted(counts.items())) or "empty"),
               f"Latest mirrored event: {recent}"]
        lines += [f"#{m} {key}: {err}" for m,key,err in failed]
        lines.append("Final images: " + await asyncio.to_thread(_image_health))
        from services.recorder_control import worker_health
        try:
            health = await asyncio.to_thread(worker_health)
            lines.append(f"Worker heartbeats online: {health['online']}")
            lines.append(f"Verified backup receipts: {health['backup_receipts'] if health['backup_receipts'] is not None else 'unavailable'}")
        except Exception:
            lines.append("Worker heartbeat status unavailable.")
        lines += ["Worker runs as a separate service. Pending rows require a running worker."]
        await update.effective_message.reply_text("\n".join(lines))
    except Exception:
        logger.exception("Recorder health failed")
        await update.effective_message.reply_text("Recorder health unavailable. Check schema and worker logs.")


def capture_serialized(session,mid,raw,previous=None):
    """Recorder-only adapter, called even for non-tournament saves."""
    if not enabled():
        return
    try:
        state=json.loads(raw)
        old=json.loads(previous) if previous else None
        capture_over(session,mid,state,old)
    except Exception:
        logger.exception("Recorder state adapter failed match=%s",mid)


def capture_card(session,mid,state,innings,result_text,super_over=None,potm=None):
    """Shared final scorecard seam, including Super Over innings."""
    if not enabled():
        return
    try:
        if not isinstance(state,dict) or not eligible(state):
            return
        if super_over and not _flag("RECORDER_SUPER_OVER"):
            return
        state=dict(state,match_id=mid)
        with session.begin_nested():
            _queue_final(session,mid,state,
                         dict(card={"innings":innings,"super_over":super_over},result_text=result_text,potm=potm))
    except Exception:
        logger.exception("Recorder final card failed match=%s",mid)


def capture_regular_result(session,mid,state,result_text,potm=None):
    """Legacy chat finalization does not always create a MatchScorecard."""
    if not enabled():
        return
    try:
        if not eligible(state):
            return
        with session.begin_nested():
            _queue_final(session,mid,dict(state,match_id=mid),dict(result_text=result_text,potm=potm))
    except Exception:
        logger.exception("Recorder regular result failed match=%s",mid)


def capture_event(session,namespace,event_id,original_state,*,final=False,result_text=None):
    """Event campaign and competition have independent numeric ID spaces.
    Use disjoint negative queue keys; filenames explicitly name the namespace.
    Never mutate the event's live state. Only called in its own transaction.
    """
    if not enabled() or not _flag("RECORDER_LIVE_EVENTS"):
        return
    try:
        if not isinstance(original_state,dict) or not original_state.get("bat_stats"):
            return
        raw_id=int(event_id)
        if not 0<raw_id<1073741823 or namespace not in ("campaign","competition"):
            return
        mid=-(2*raw_id+(1 if namespace=="campaign" else 0))
        state=dict(original_state,match_id=mid)
        identity=f"Event-{namespace}-{raw_id}"
        marker=latest_over(state)
        # On the regulation -> Super Over transition, the engine replaces
        # state in place. Its pinned regulation snapshot still has the last over.
        round_no=int(state.get("event_super_over_round") or 0)
        prefix=f"SO{round_no}-" if round_no else ""
        regulation=state.get("event_regulation")
        with session.begin_nested():
            if round_no==1 and isinstance(regulation,dict) and not marker:
                reg=dict(regulation,match_id=mid)
                mark=latest_over(reg)
                if mark:
                    inn,over=mark
                    _insert(session,mid,reg,f"I{inn}-O{over}","over",
                            dict(innings=inn,over=over,identity=identity))
            if marker and (not round_no or _flag("RECORDER_SUPER_OVER")):
                inn,over=marker
                _insert(session,mid,state,f"{prefix}I{inn}-O{over}","over",
                        dict(innings=inn,over=over,identity=identity))
            if final:
                extra=dict(identity=identity,result_text=result_text)
                # Retain decided event Super Over innings in final archive.
                super_over=state.get("event_super_over")
                if isinstance(super_over,dict):
                    from services.match_webapp_service import approach_scorecard
                    card=approach_scorecard(state)
                    extra["card"]=dict(innings=list(card.get("innings") or [])+list(super_over.get("innings") or []),
                                       super_over=super_over)
                _queue_final(session,mid,state,extra)
    except Exception:
        logger.exception("Event recorder enqueue failed namespace=%s id=%s",namespace,event_id)


def capture_super_over_innings(mid,chat_id,innings,round_no,innings_no):
    """The standalone SO engine has no per-over MatchState save. Queue a
    cumulative public card at its existing completed-innings boundary.
    No raw SO state, Telegram calls, or change to match settlement.
    """
    if not enabled() or not _flag("RECORDER_SUPER_OVER"):
        return
    try:
        if int(chat_id or 0)>=0 and not _flag("RECORDER_PRIVATE_MATCHES",False):
            return
        from database import get_session
        from models import Match
        session=get_session()
        try:
            match=session.get(Match,mid)
            if not match or not innings:
                return
            state=dict(match_id=mid,chat_id=chat_id,tournament_id=match.tournament_id,
                       mode="super_over",bat_team_name=innings[-1].get("bat_team"),
                       bowl_team_name=innings[-1].get("bowl_team"),total_runs=innings[-1].get("runs"),
                       total_wickets=innings[-1].get("wickets"))
            if not eligible(state):
                return
            _insert(session,mid,state,f"SO{round_no}-I{innings_no}","super_over",
                    dict(card={"innings":innings},innings=innings_no,over=1))
            session.commit()
        finally:
            session.close()
    except Exception:
        logger.exception("Recorder Super Over evidence enqueue failed match=%s",mid)
