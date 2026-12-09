"""Optional external AI commentary: local queue/cache, no HTTP on web/bot paths.

Only a separate worker calls the provider. It chooses a narrative heading
and optional earlier recorded moment, never supplies display text or numbers.
The application renders the selection against the exact verified facts.
"""
from contextlib import closing
from dataclasses import asdict
from services import commentary_narration
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import time

logger = logging.getLogger(__name__)
TTL = 1800
MAX_ROWS = 128
MAX_HOUR = 60
ANGLES = {
    "chase": ("Chase equation", "Closing stages"),
    "target_reached": ("Target reached", "Closing moment"),
    "collapse": ("Wicket sequence", "Batting setback"),
    "stand_broken": ("Partnership broken", "Breakthrough"),
    "milestone": ("Batting milestone", "Innings landmark"),
    "five_for": ("Bowling milestone", "Five-wicket haul"),
    "drop": ("Missed chance", "Fielding moment"),
    "partnership": ("Partnership milestone", "Building a stand"),
    "response": ("Batting response", "Boundary after a wicket"),
    "boundary_streak": ("Boundary sequence", "Scoring burst"),
    "dot_pressure": ("Dot-ball sequence", "Bowling pressure"),
}


def configured():
    """Deployment permission, independent of the runtime pause."""
    return os.getenv("CMU_AI_COMMENTARY", "").strip().lower() in ("1", "true", "yes")


def enabled():
    from services import ai_control
    return configured() and ai_control.allowed(_path())


def _path():
    return os.getenv("CMU_COMMENTARY_QUEUE_PATH", "")


def _connect(path, *, create=False):
    uri = Path(path).resolve().as_uri() + ("?mode=rwc" if create else "?mode=rw")
    return sqlite3.connect(uri, uri=True, timeout=0.02)


def initialize(path):
    """Run only on the worker, not during gameplay or API serialization."""
    with closing(_connect(path, create=True)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            key TEXT PRIMARY KEY, created INTEGER NOT NULL, facts TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', selection TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS attempts (at INTEGER NOT NULL)""")


def _facts(lines):
    # The latest meaningful event can survive a routine delivery at the end of
    # an over. The recap is explicitly dated to that event, not the live score.
    focus = next((i for i in range(len(lines)-1, -1, -1)
                  if lines[i].topic in ANGLES), None)
    if focus is None:
        return None
    selected = lines[max(0, focus-5):focus+1]
    # No player names, user IDs, match IDs, chat IDs, credentials or text
    # leave the process. The model sees only public event categories and counts.
    facts = [{"topic": x.topic, "runs": x.runs, "wickets": x.wickets,
              "legal_balls": x.legal_balls} for x in selected]
    if commentary_narration.active():
        facts[-1]["narration_style"] = commentary_narration.style()
    return selected, facts


def validate(facts, selection):
    if not isinstance(selection, dict) or set(selection) not in ({"angle", "earlier"}, {"angle", "earlier", "narration"}):
        return False
    angle, earlier = selection["angle"], selection["earlier"]
    options = ANGLES.get(facts[-1]["topic"], ())
    core = (type(angle) is int and 0 <= angle < len(options)
            and (earlier is None or (type(earlier) is int and 0 <= earlier < len(facts)-1
                 and facts[earlier]["topic"] in ANGLES)))
    selected_style = facts[-1].get("narration_style")
    return core and (("narration" not in selection and selected_style is None) or
                     ("narration" in selection and commentary_narration.valid(selection["narration"], earlier, selected_style)))


def _render(selected, facts, choice):
    if not validate(facts, choice):
        return None
    focus = selected[-1]
    earlier = choice["earlier"]
    text = focus.text
    if "narration" in choice:
        text = commentary_narration.render(focus.text, selected[earlier].text if earlier is not None else None, choice["narration"])
    elif earlier is not None:
        text += " Earlier: " + selected[earlier].text
    return dict(seq=focus.seq, innings=focus.innings, legalBalls=focus.legal_balls,
                score=f"{focus.runs}/{focus.wickets}",
                heading=ANGLES[focus.topic][choice["angle"]], text=text)


def request_recap(lines):
    """Legacy per-event paid requests are intentionally disabled."""
    return None


def payload(lines):
    # Evidence hashes are internal cache keys, not public UI data.
    return {"lines": [{k: v for k, v in asdict(line).items() if k not in ("evidence", "broadcast")} for line in lines], "aiRecap": None}


def claim(path, now, *, max_hour=MAX_HOUR):
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM jobs WHERE created < ?", (now-TTL,))
        db.execute("DELETE FROM attempts WHERE at < ?", (now-3600,))
        if db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] >= max_hour:
            return None
        last = db.execute("SELECT MAX(at) FROM attempts").fetchone()[0]
        if last is not None and now-last < 10:
            return None
        row = db.execute("SELECT key,facts FROM jobs WHERE status='pending' ORDER BY created DESC LIMIT 1").fetchone()
        if row is None:
            return None
        db.execute("UPDATE jobs SET status='running' WHERE key=?", (row[0],))
        db.execute("INSERT INTO attempts(at) VALUES(?)", (now,))
        return row[0], json.loads(row[1])


def finish(path, key, facts, selection):
    valid = validate(facts, selection)
    with closing(_connect(path)) as db, db:
        db.execute("UPDATE jobs SET status=?,selection=? WHERE key=? AND status='running'",
                   ("done" if valid else "failed", json.dumps(selection) if valid else None, key))
    return valid


def choose_with_ai(facts, *, api_key, model):
    raise RuntimeError("Legacy per-event AI is disabled; use tournament over batches")


def run_worker():
    from services.tournament_commentary import run_worker as run_tournament_worker
    run_tournament_worker()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_worker()
