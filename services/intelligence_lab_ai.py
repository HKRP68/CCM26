"""Optional independent, budget-capped AI intent router for the public Lab.

The model sees only the question, not database records or private match state.
It selects a supported query intent, never writes the statistical answer.
Uses a separate queue file and worker from the commentary worker.
"""
from contextlib import closing
import hashlib
import json
import logging
import os
import sqlite3
import time

from services import commentary_ai as queue

logger = logging.getLogger(__name__)
INTENTS = ("runs", "wickets", "live", "standings", "players", "fixture", "unsupported")
MAX_ROWS = 64
MAX_HOUR = 20
TTL = 1800


def enabled():
    # Paid calls are reserved exclusively for tournament death-over commentary.
    return False


def path():
    return os.getenv("CMU_LAB_AI_QUEUE_PATH", "")


def valid(value):
    return isinstance(value, dict) and set(value) == {"intent"} and value["intent"] in INTENTS


def request_intent(question):
    """Local lookup/enqueue. Never calls a provider in the HTTP request."""
    if not enabled() or not path():
        return "disabled", None
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 300:
        return "unavailable", None
    key = hashlib.sha256(("lab-intent-v1:" + question).encode()).hexdigest()
    now = int(time.time())
    encoded = json.dumps({"question": question}, ensure_ascii=False)
    try:
        with closing(queue._connect(path())) as db, db:
            row = db.execute("SELECT status,selection,created FROM jobs WHERE key=?", (key,)).fetchone()
            if row:
                if now-row[2] > TTL:
                    return "unavailable", None
                if row[0] == "done":
                    selection = json.loads(row[1])
                    if valid(selection):
                        return "ready", selection["intent"]
                    return "unavailable", None
                return ("unavailable" if row[0] == "failed" else "pending"), None
            changed = db.execute("""INSERT OR IGNORE INTO jobs(key,created,facts)
                SELECT ?,?,? WHERE (SELECT COUNT(*) FROM jobs) < ?""",
                (key, now, encoded, MAX_ROWS)).rowcount
            return ("pending" if changed else "unavailable"), None
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return "unavailable", None


def choose(question, key, model):
    raise RuntimeError("External Lab AI is disabled by the tournament-only policy")


def finish(db_path, job_key, value):
    with closing(queue._connect(db_path)) as db, db:
        db.execute("UPDATE jobs SET status=?,selection=?,facts=? WHERE key=? AND status='running'",
                   ("done" if valid(value) else "failed", json.dumps(value) if valid(value) else None,
                    "{}", job_key))


def run():
    db_path, key, model = path(), os.getenv("OPENAI_API_KEY"), os.getenv("CMU_COMMENTARY_MODEL")
    if not enabled() or not all((db_path, key, model)):
        raise SystemExit("Set CMU_LAB_AI=1, CMU_LAB_AI_QUEUE_PATH, OPENAI_API_KEY, CMU_COMMENTARY_MODEL")
    if queue._path() and os.path.realpath(db_path) == os.path.realpath(queue._path()):
        raise SystemExit("Lab and commentary must have separate queue files")
    queue.initialize(db_path)
    while True:
        try:
            job = queue.claim(db_path, int(time.time()), max_hour=MAX_HOUR)
            if job:
                job_key, facts = job
                try:
                    value = choose(facts["question"], key, model)
                except Exception:
                    logger.warning("Lab AI intent unavailable")
                    value = None
                finish(db_path, job_key, value)
        except (OSError, sqlite3.Error, TypeError, ValueError):
            logger.warning("Lab AI queue unavailable")
        time.sleep(2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run()
