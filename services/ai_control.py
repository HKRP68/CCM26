"""Persistent paid-AI runtime switch in the shared commentary ledger.

No game-state or budget reset. Read failures deny provider use. The worker
keeps running while paused so enabling does not require a bot restart.
"""
from contextlib import closing
import logging
import sqlite3
import time

logger = logging.getLogger(__name__)


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS ai_runtime_control (
        id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL,
        changed_at INTEGER, changed_by INTEGER)""")
    db.execute("INSERT OR IGNORE INTO ai_runtime_control(id,enabled) VALUES(1,1)")


def allowed_in(db):
    row = db.execute("SELECT enabled FROM ai_runtime_control WHERE id=1").fetchone()
    return row is not None and row[0] == 1


def allowed(path):
    if not path:
        return False
    from services import commentary_ai as Q
    try:
        with closing(Q._connect(path)) as db:
            return allowed_in(db)
    except (OSError, sqlite3.Error, ValueError):
        return False


def status(path):
    from services import commentary_ai as Q
    if not path:
        raise ValueError("AI queue is not configured")
    with closing(Q._connect(path)) as db:
        row = db.execute("SELECT enabled,changed_at,changed_by FROM ai_runtime_control WHERE id=1").fetchone()
        if row is None:
            raise ValueError("AI control is not initialized")
        return {"enabled": row[0] == 1, "changed_at": row[1], "changed_by": row[2]}


def set_enabled(path, enabled, actor):
    """Atomic switch + retire old work; preserve all recorded token charges."""
    from services import commentary_ai as Q
    if not path:
        raise ValueError("AI queue is not configured")
    with closing(Q._connect(path)) as db, db:
        db.execute("PRAGMA busy_timeout=2000")
        db.execute("BEGIN IMMEDIATE")
        initialize(db)
        db.execute("UPDATE ai_runtime_control SET enabled=?,changed_at=?,changed_by=? WHERE id=1",
                   (int(enabled), int(time.time()), int(actor)))
        cancelled = 0
        if not enabled:
            cancelled += db.execute("""UPDATE death_overs SET status='expired',selection=NULL
                WHERE status IN ('pending','running')""").rowcount
            cancelled += db.execute("""UPDATE director_jobs SET status='expired',selection=NULL,
                payload=CASE WHEN kind IN ('hub','stats') THEN '{}' ELSE payload END
                WHERE status IN ('pending','running')""").rowcount
    logger.info("Paid AI runtime switch: enabled=%s actor=%s retired=%s", enabled, actor, cancelled)
    return cancelled
