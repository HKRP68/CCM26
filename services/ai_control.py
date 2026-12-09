"""Persistent paid-AI modes in the shared commentary ledger.

0=off, 1=all (original switch values), 2=last-two-over commentary only.
No game-state or budget reset. Read failures deny provider use.
"""
from contextlib import closing
import json
import logging
import sqlite3
import time

logger = logging.getLogger(__name__)
OFF, ALL, COMMENTARY = 0, 1, 2
MODES = {"off": OFF, "on": ALL, "commentary": COMMENTARY}
NAMES = {value: name for name, value in MODES.items()}


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS ai_runtime_control (
        id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL,
        changed_at INTEGER, changed_by INTEGER)""")
    db.execute("INSERT OR IGNORE INTO ai_runtime_control(id,enabled) VALUES(1,1)")


def mode_in(db):
    row = db.execute("SELECT enabled FROM ai_runtime_control WHERE id=1").fetchone()
    return row[0] if row and row[0] in NAMES else OFF


def mode(path):
    if not path:
        return OFF
    from services import commentary_ai as Q
    try:
        with closing(Q._connect(path)) as db:
            return mode_in(db)
    except (OSError, sqlite3.Error, ValueError):
        return OFF


def allowed_in(db, feature="commentary"):
    value = mode_in(db)
    return value == ALL or (value == COMMENTARY and feature == "commentary")


def allowed(path, feature="commentary"):
    value = mode(path)
    return value == ALL or (value == COMMENTARY and feature == "commentary")


def covers(value, batch):
    """Paid window only; local commentary is never restricted by this policy."""
    if value not in (ALL, COMMENTARY) or not isinstance(batch, dict):
        return False
    quota, over = batch.get("quota"), batch.get("over")
    if type(quota) is not int or type(over) is not int or not 1 <= quota <= 50:
        return False
    return max(1, quota - (1 if value == COMMENTARY else 5)) <= over <= quota


def status(path):
    from services import commentary_ai as Q
    if not path:
        raise ValueError("AI queue is not configured")
    with closing(Q._connect(path)) as db:
        row = db.execute("SELECT enabled,changed_at,changed_by FROM ai_runtime_control WHERE id=1").fetchone()
        if row is None or row[0] not in NAMES:
            raise ValueError("AI control is not initialized or has an invalid mode")
        return {"enabled": row[0] != OFF, "mode": NAMES[row[0]], "changed_at": row[1], "changed_by": row[2]}


def set_enabled(path, enabled, actor):
    """Compatibility for the original boolean runtime API."""
    return set_mode(path, "on" if enabled else "off", actor)


def set_mode(path, name, actor):
    """Atomically switch modes and retire disallowed work, retaining charges."""
    from services import commentary_ai as Q
    if not path or name not in MODES:
        raise ValueError("AI queue or mode is not configured")
    value = MODES[name]
    with closing(Q._connect(path)) as db, db:
        db.execute("PRAGMA busy_timeout=2000")
        db.execute("BEGIN IMMEDIATE")
        initialize(db)
        db.execute("UPDATE ai_runtime_control SET enabled=?,changed_at=?,changed_by=? WHERE id=1",
                   (value, int(time.time()), int(actor)))
        cancelled = 0
        if value == OFF:
            cancelled += db.execute("""UPDATE death_overs SET status='expired',selection=NULL
                WHERE status IN ('pending','running')""").rowcount
        elif value == COMMENTARY:
            rows = db.execute("""SELECT match_id,innings,over_no,payload FROM death_overs
                WHERE status IN ('pending','running')""").fetchall()
            for match_id, innings, over, raw in rows:
                try:
                    keep = covers(value, json.loads(raw))
                except (ValueError, TypeError):
                    keep = False
                if not keep:
                    cancelled += db.execute("""UPDATE death_overs SET status='expired',selection=NULL
                        WHERE match_id=? AND innings=? AND over_no=?""", (match_id, innings, over)).rowcount
        if value != ALL:
            cancelled += db.execute("""UPDATE director_jobs SET status='expired',selection=NULL,
                payload=CASE WHEN kind IN ('hub','stats') THEN '{}' ELSE payload END
                WHERE status IN ('pending','running')""").rowcount
    logger.info("Paid AI runtime switch: mode=%s actor=%s retired=%s", name, actor, cancelled)
    return cancelled


def commentary_dispatch(path, batch, key=None):
    """Last outbound check also rejects retired jobs after a rapid off/on."""
    from services import commentary_ai as Q
    try:
        with closing(Q._connect(path)) as db:
            if not covers(mode_in(db), batch):
                return False
            if key is None:
                return True
            row = db.execute("""SELECT status FROM death_overs
                WHERE match_id=? AND innings=? AND over_no=?""", key).fetchone()
            return bool(row and row[0] == "running")
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return False


def director_dispatch(path, key=None):
    from services import commentary_ai as Q
    try:
        with closing(Q._connect(path)) as db:
            if not allowed_in(db, "director"):
                return False
            if key is None:
                return True
            row = db.execute("SELECT status FROM director_jobs WHERE key=?", (key,)).fetchone()
            return bool(row and row[0] == "running")
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return False
