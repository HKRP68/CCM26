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


def latest_over(state):
    if not isinstance(state, dict):
        return None
    innings = state.get("innings")
    if innings not in (1, 2):
        return None
    log = state.get("approach_log") or []
    if not isinstance(log, list) or not log:
        return None
    last = log[-1]
    if not isinstance(last, dict) or last.get("innings") != innings:
        return None
    over = last.get("over")
    if not isinstance(over, int) or over <= 0:
        return None
    return innings, over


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
        tournament_id=int(state["tournament_id"]),kind=kind,payload=compressed,
        digest=hashlib.sha256(raw).hexdigest(),created_at=now,due_at=now,
        status="pending",attempts=0).on_conflict_do_nothing(index_elements=["match_id","event_key"]))


def capture_over(session, mid, state, previous=None):
    if not enabled():
        return
    try:
        # Never mirror private chats or unsupported game types.
        if (state.get("mode") != "cipl_approach" or not state.get("tournament_id")
                or str(state.get("match_id")) != str(mid)
                or int(state.get("chat_id") or 0) >= 0):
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


def capture_final(session, mid, state, result, result_text, potm):
    """Called inside the ordinary official CIPL finalization transaction."""
    if not enabled():
        return
    try:
        if (not state.get("tournament_id") or str(state.get("match_id")) != str(mid)
                or int(state.get("chat_id") or 0) >= 0):
            return
        extra = dict(result=result,result_text=result_text,potm=potm)
        with session.begin_nested():
            _insert(session,mid,state,"FINAL-TXT","final",extra)
            if os.getenv("MATCH_RECORDER_IMAGES","1").lower() not in ("0","false","no","off"):
                _insert(session,mid,state,"FINAL-IMAGE","image",extra)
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
    else:
        header=f"CMU MASTER MATCH RECORDER — LIVE EVIDENCE (innings {data['innings']}, over {data['over']})"
    lines=[header,f"Match #{mid} | Tournament #{state.get('tournament_id')} | Fixture row #{state.get('reserved_fixture_id','unknown')}",
           "This file records committed gameplay; live snapshots are not official results." if not final else
           "Recorded when the official match transaction committed. Later corrections may supersede this file."]
    try:
        from services.match_webapp_service import approach_scorecard,_build_text_scorecard
        card=approach_scorecard(state)
        lines.append(_build_text_scorecard(mid,card["innings"],data.get("result_text") if final else None,
                            state=state,potm=data.get("potm") if final else None))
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
        lines += ["Worker runs as a separate service. Pending rows require a running worker."]
        await update.effective_message.reply_text("\n".join(lines))
    except Exception:
        logger.exception("Recorder health failed")
        await update.effective_message.reply_text("Recorder health unavailable. Check schema and worker logs.")
