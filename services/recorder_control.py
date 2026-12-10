"""Read-only operations registry and guarded recorder queue controls.

No gameplay or settlement writes. All timestamps are UTC. A stale snapshot
is a review candidate, not proof of a stalled match.
"""
import json
from datetime import datetime, timedelta
from sqlalchemy import (MetaData, Table, Column, String, DateTime, Integer,
                        select, func, and_, or_)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

ACTIVE = ("active", "playing", "in_progress")
metadata = MetaData()
workers = Table("cmu_recorder_workers", metadata,
    Column("worker_id", String(64), primary_key=True),
    Column("seen_at", DateTime, nullable=False),
    Column("status", String(32), nullable=False),
    Column("backup_status", String(40), nullable=False))
backup_receipts = Table("cmu_recorder_backup_receipts", metadata,
    Column("match_id", Integer, primary_key=True),
    Column("event_key", String(48), primary_key=True),
    Column("digest", String(64), primary_key=True),
    Column("object_key", String(300), nullable=False),
    Column("cipher_sha256", String(64), nullable=False),
    Column("verified_at", DateTime, nullable=False))


backup_attempts = Table("cmu_recorder_backup_attempts", metadata,
    Column("match_id", Integer, primary_key=True),
    Column("event_key", String(48), primary_key=True),
    Column("digest", String(64), primary_key=True),
    Column("attempts", Integer, nullable=False),
    Column("next_attempt_at", DateTime, nullable=False),
    Column("error", String(100), nullable=False))

audit_receipts = Table("cmu_recorder_audit_receipts", metadata,
    Column("match_id", Integer, primary_key=True),
    Column("digest", String(64), nullable=False),
    Column("checked_at", DateTime, nullable=False),
    Column("issue_count", Integer, nullable=False),
    Column("issues_json", String(4000), nullable=False))


def initialize():
    from database import engine
    # Worker-owned additive tables, without altering gameplay schema.
    with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            from sqlalchemy import text
            conn.execute(text("SELECT pg_advisory_xact_lock(684321902)"))
        metadata.create_all(conn)


def upsert(conn, table, values, keys):
    insert = pg_insert if conn.dialect.name == "postgresql" else sqlite_insert
    stmt = insert(table).values(**values)
    conn.execute(stmt.on_conflict_do_update(index_elements=keys,
        set_={k: v for k, v in values.items() if k not in keys}))


def beat(worker_id, status, backup_status):
    from database import engine
    with engine.begin() as conn:
        upsert(conn, workers, dict(worker_id=worker_id, seen_at=datetime.utcnow(),
            status=status, backup_status=backup_status), ["worker_id"])


def worker_health():
    from database import engine
    from sqlalchemy import inspect
    with engine.connect() as conn:
        if not inspect(conn).has_table(workers.name):
            return {"online": 0, "workers": [], "backup_receipts": None}
        now = datetime.utcnow()
        rows = [dict(r) for r in conn.execute(select(workers).where(
            workers.c.seen_at >= now - timedelta(minutes=10))).mappings()]
        for row in rows:
            row["age_seconds"] = max(0, int((now-row.pop("seen_at")).total_seconds()))
            row["online"] = row["age_seconds"] <= 45 and row["status"] != "stopped"
        count = conn.execute(select(func.count()).select_from(backup_receipts)).scalar_one()
        return {"online": sum(r["online"] for r in rows), "workers": rows,
                "backup_receipts": count}


def _state(raw):
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}


def classify(status, state, last_modified, now, has_state):
    if status not in ACTIVE:
        return status or "unknown"
    if not has_state:
        return "missing_checkpoint"
    if state.get("recovery_quarantine"):
        return "quarantined"
    if not state:
        return "invalid_checkpoint"
    if state.get("prompt_delivered") is False:
        return "delivery_unconfirmed"
    if last_modified is None or now-last_modified > timedelta(minutes=5):
        return "review_stale"
    return "live"


def registry(limit=100, *, before=None, active_only=True):
    from database import get_session
    from models import Match, MatchState, SavedMatch
    db = get_session()
    try:
        q = db.query(Match, MatchState.state_json, MatchState.last_modified,
                     SavedMatch.status).outerjoin(MatchState, MatchState.match_id == Match.id
                     ).outerjoin(SavedMatch, SavedMatch.match_id == Match.id)
        if active_only:
            q = q.filter(or_(Match.status.in_(ACTIVE + ("paused",)),
                             SavedMatch.status == "saved"))
        if before is not None:
            q = q.filter(Match.id < before)
        now = datetime.utcnow()
        output = []
        for m, raw, modified, saved in q.order_by(Match.id.desc()).limit(min(200, max(1, limit))):
            state = _state(raw)
            status = classify(m.status, state, modified, now, raw is not None)
            output.append(dict(id=m.id, status=status, db_status=m.status,
                mode=m.match_type or state.get("mode") or "unknown",
                tournament=m.tournament_id, saved=saved,
                team=str(state.get("bat_team_name") or "")[:100],
                runs=state.get("total_runs"), wickets=state.get("total_wickets"),
                last_modified=modified.isoformat() if modified else None,
                end_reason=m.end_reason))
        return output
    finally:
        db.close()


def audit(mid):
    from database import get_session
    from models import Match, MatchState, MatchScorecard, TournamentMatch, MatchRecorderJob as Job
    from services.match_recorder import decode
    db = get_session()
    try:
        m = db.get(Match, mid) if mid > 0 else None
        state = db.query(MatchState).filter_by(match_id=mid).first() if m else None
        card = db.query(MatchScorecard).filter_by(match_id=mid).first() if m else None
        fixtures = db.query(TournamentMatch).filter_by(match_id=mid).all() if m else []
        # Bound decompression work to final evidence; other jobs are receipts.
        jobs = db.query(Job.event_key, Job.kind, Job.status, Job.attempts,
                        Job.last_error, Job.telegram_message_id, Job.destination_chat_id,
                        Job.digest).filter_by(match_id=mid).order_by(Job.created_at).all()
        final = db.get(Job, (mid, "FINAL-TXT"))
        issues = []
        final_valid = False
        if final:
            try:
                payload = decode(final.payload, final.digest)
                final_valid = str(payload["state"].get("match_id")) == str(mid)
            except Exception:
                pass
            if not final_valid:
                issues.append("Final archive integrity/identity failure")
        if m and m.status == "completed" and not final:
            issues.append("Final recorder evidence missing")
        if m and m.status == "completed" and m.tournament_id:
            if len(fixtures) != 1 or fixtures[0].tournament_id != m.tournament_id or fixtures[0].status != "completed":
                issues.append("Official fixture association requires review")
            if not card:
                issues.append("Official final scorecard missing")
        if final_valid and not any(j.event_key == "FINAL-IMAGE" for j in jobs):
            issues.append("Final image not queued (check configuration)")
        for j in jobs:
            if j.status == "sent" and not (j.telegram_message_id and j.destination_chat_id):
                issues.append("Incomplete delivery receipt: " + j.event_key)
        return dict(id=mid, exists=bool(m or jobs), status=m.status if m else "archive_only",
            tournament=m.tournament_id if m else None, state_present=bool(state),
            card_present=bool(card), final_valid=final_valid, issues=issues,
            fixtures=[dict(id=f.id,status=f.status) for f in fixtures],
            jobs=[dict(key=j.event_key,kind=j.kind,status=j.status,attempts=j.attempts,
                       error=j.last_error, message_id=j.telegram_message_id,
                       chat_id=j.destination_chat_id,digest=j.digest) for j in jobs])
    finally:
        db.close()


def retry_failed(mid, actor):
    from database import get_session
    from models import MatchRecorderJob as Job
    import logging
    db = get_session()
    try:
        rows = db.query(Job).filter_by(match_id=mid,status="failed").with_for_update().all()
        for row in rows:
            row.status, row.attempts, row.lease = "pending", 0, None
            row.due_at = datetime.utcnow()
            row.last_error = None
        db.commit()
        logging.getLogger(__name__).info("Recorder artifact retry match=%s actor=%s count=%s",mid,actor,len(rows))
        return len(rows)
    finally:
        db.close()


def queue_stats():
    from database import get_session
    from models import MatchRecorderJob as Job
    db = get_session()
    try:
        rows = db.query(Job.kind, Job.status, func.count()).group_by(Job.kind,Job.status).all()
        return [{"kind":k,"status":s,"count":n} for k,s,n in rows]
    finally:
        db.close()


def failed(limit=25):
    from database import get_session
    from models import MatchRecorderJob as Job
    db = get_session()
    try:
        return [dict(id=r.match_id,key=r.event_key,error=r.last_error,attempts=r.attempts)
                for r in db.query(Job).filter_by(status="failed").order_by(Job.due_at.desc()).limit(limit)]
    finally:
        db.close()


def audit_batch(limit=10):
    """Bounded automatic audit of final evidence; never repairs accounting."""
    from database import engine, get_session
    from models import MatchRecorderJob as Job
    db = get_session()
    try:
        # Revisit old checks slowly because official corrections and delivery
        # receipts may have changed without changing the immutable digest.
        rows = (db.query(Job.match_id, Job.digest)
                .outerjoin(audit_receipts, audit_receipts.c.match_id == Job.match_id)
                .filter(Job.event_key == "FINAL-TXT",
                    or_(audit_receipts.c.match_id.is_(None),
                        audit_receipts.c.digest != Job.digest,
                        audit_receipts.c.checked_at < datetime.utcnow()-timedelta(days=1)))
                .order_by(audit_receipts.c.checked_at.asc().nulls_first(), Job.created_at)
                .limit(limit).all())
    finally:
        db.close()
    for mid, digest in rows:
        result = audit(mid)
        with engine.begin() as conn:
            upsert(conn, audit_receipts, dict(match_id=mid, digest=digest,
                checked_at=datetime.utcnow(), issue_count=len(result["issues"]),
                issues_json=json.dumps(result["issues"][:15])[:4000]), ["match_id"])
    return len(rows)


def recent_audit_issues(limit=20):
    from database import engine
    from sqlalchemy import inspect
    with engine.connect() as conn:
        if not inspect(conn).has_table(audit_receipts.name):
            return []
        rows = conn.execute(select(audit_receipts).where(audit_receipts.c.issue_count > 0)
                .order_by(audit_receipts.c.checked_at.desc()).limit(limit)).mappings()
        return [dict(id=r["match_id"], count=r["issue_count"],
                     checked_at=r["checked_at"].isoformat()) for r in rows]
