"""One tournament editorial queue, shared with the existing commentary ledger.

AI selects verified fact references and a safe editorial angle; it never
supplies a score, ranking, award, player name, or factual sentence. No request
from a game turn, a render, or a cache read. No retries after an attempted call.
"""
from contextlib import closing
import hashlib
import json
import logging
import os
import sqlite3
import time

from services import commentary_ai as queue
from services import ai_control
from services import tournament_editorial as E

logger = logging.getLogger(__name__)
RESERVE = 20000
MAX_PENDING = 120
MAX_HOUR = 30
STATS_PER_DAY = 40
MAX_BODY = 18500
MAX_FACTS = 64
TTL = 1800
INTENTS = ("runs", "wickets", "live", "standings", "players", "fixture", "unsupported")
ANGLES = ("The key talking points", "What the recorded numbers show", "The tournament story")
KINDS = {"preview", "review", "news", "weekly", "awards", "documentary", "stats", "hub"}


SCOPE_TTL = 180


def enabled():
    """Automatically inherit existing commentary master configuration."""
    from engine import context_commentary as C
    return (C.enabled() and queue.configured() and ai_control.allowed(queue._path(), "director")
            and os.getenv("CMU_AI_TOURNAMENT_DIRECTOR", "1").strip().lower() in ("1", "true", "yes"))


def ids():
    """Previously discovered tournaments, including completed seasons."""
    if not enabled():
        return set()
    try:
        with closing(queue._connect(queue._path())) as db:
            return {r[0] for r in db.execute("SELECT tournament_id FROM director_scope")}
    except (OSError, sqlite3.Error):
        return set()


def scope_status(tour, *, known=False):
    """Only currently selected official tournaments and their observed finals."""
    if tour is None or (tour.kind or "challenge") not in ("challenge", "letsplay"):
        return "disabled"
    if tour.is_active and tour.status in ("active", "paused"):
        return tour.status
    if known and tour.status == "completed":
        return "completed"
    return "disabled"


def remember(tid, status):
    """Called only by trusted discovery or a verified match lifecycle hook."""
    if not enabled() or type(tid) is not int or tid <= 0:
        return False
    if status not in ("active", "paused", "completed", "disabled"):
        return False
    try:
        with closing(queue._connect(queue._path())) as db, db:
            db.execute("""INSERT INTO director_scope(tournament_id,status,observed)
                VALUES(?,?,?) ON CONFLICT(tournament_id) DO UPDATE SET
                status=excluded.status,observed=excluded.observed""", (tid, status, int(time.time())))
        return status != "disabled"
    except (OSError, sqlite3.Error):
        return False


def _registered(db, tid, *, kind=None, now=None):
    if type(tid) is not int or tid <= 0:
        return False
    row = db.execute("SELECT status,observed FROM director_scope WHERE tournament_id=?", (tid,)).fetchone()
    if not row:
        return False
    states = ("active",) if kind in ("preview", "stats", "hub") else ("active", "paused", "completed")
    return row[0] in states and (int(time.time()) if now is None else now)-row[1] <= SCOPE_TTL


def allowed(tid, *, kind=None):
    if not enabled() or type(tid) is not int or tid <= 0:
        return False
    try:
        with closing(queue._connect(queue._path())) as db:
            return _registered(db, tid, kind=kind)
    except (OSError, sqlite3.Error):
        return False


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS director_jobs (
        key TEXT PRIMARY KEY, tournament_id INTEGER NOT NULL, kind TEXT NOT NULL,
        created INTEGER NOT NULL, attempted INTEGER, payload TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', charged INTEGER NOT NULL DEFAULT 0,
        selection TEXT, published INTEGER NOT NULL DEFAULT 0)""")
    db.execute("CREATE INDEX IF NOT EXISTS director_pending ON director_jobs(status,created)")
    db.execute("""CREATE TABLE IF NOT EXISTS director_progress (
        tournament_id INTEGER PRIMARY KEY, baseline INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS director_scope (
        tournament_id INTEGER PRIMARY KEY, status TEXT NOT NULL, observed INTEGER NOT NULL)""")


def usage(db):
    return (db.execute("SELECT COALESCE(SUM(charged),0) FROM death_overs").fetchone()[0]
            + db.execute("SELECT COALESCE(SUM(charged),0) FROM director_jobs").fetchone()[0])


def hourly(db, now):
    return (db.execute("SELECT COUNT(*) FROM death_overs WHERE charged>0 AND created>=?", (now-3600,)).fetchone()[0]
            + db.execute("SELECT COUNT(*) FROM director_jobs WHERE attempted>=?", (now-3600,)).fetchone()[0])


def stable_key(tid, kind, event):
    return f"director:{tid}:{kind}:{event}"


def clean(text, maximum=320):
    return " ".join(str(text or "").split())[:maximum]


def article(title, facts):
    # Source-supplied values only. Keep an ordered prefix of facts and drop
    # excess context rather than expanding the provider prompt without bound.
    rows = []
    for fact in facts:
        fact = clean(fact)
        if fact and fact not in rows:
            rows.append(fact)
    return {"title": clean(title, 150), "facts": rows[:MAX_FACTS]}


def valid_payload(kind, value):
    if kind=="hub":
        from services import cmu_gpt as H
        return H.valid_payload(value)
    if kind == "stats" and isinstance(value, dict) and set(value) == {"question"}:
        return isinstance(value["question"], str) and 1 <= len(value["question"]) <= 200
    if kind == "stats" and (not isinstance(value, dict) or not isinstance(value.get("question"), str)
                            or not 1 <= len(value["question"]) <= 300):
        return False
    keys = {"title", "facts", "question"} if kind == "stats" else {"title", "facts"}
    return (kind in KINDS and isinstance(value, dict) and set(value) == keys
            and isinstance(value["title"], str) and 0 < len(value["title"]) <= 150
            and isinstance(value["facts"], list) and 1 <= len(value["facts"]) <= MAX_FACTS
            and all(isinstance(s, str) and 0 < len(s) <= 320 for s in value["facts"]))


def valid_selection(kind, payload, value):
    if not valid_payload(kind, payload) or not isinstance(value, dict):
        return False
    if kind=="hub":
        from services import cmu_gpt as H
        return H.valid_answer(payload,value)
    if "sections" in value:
        return E.valid(kind, payload, value)
    if kind == "stats":
        return set(payload) == {"question"} and set(value) == {"intent"} and value["intent"] in INTENTS
    if set(value) != {"angle", "order"}:
        return False
    order = value["order"]
    return (type(value["angle"]) is int and 0 <= value["angle"] < len(ANGLES)
            and isinstance(order, list) and 1 <= len(order) <= min(8, len(payload["facts"]))
            and all(type(i) is int and 0 <= i < len(payload["facts"]) for i in order)
            and len(set(order)) == len(order))


def _general(tid,kind,payload):
    # General GPT questions may run without tournament evidence.
    return (type(tid)is int and tid==0 and kind=="hub" and isinstance(payload,dict)
            and payload.get("mode")=="gpt" and payload.get("audience")=="public"
            and payload.get("facts")==[])


def enqueue(tid, kind, event, payload):
    if not enabled() or not (allowed(tid,kind=kind) or _general(tid,kind,payload)) or not valid_payload(kind,payload):
        return None
    key = stable_key(tid, kind, event)
    now = int(time.time())
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    # Store all verified facts. Only the provider prompt is compacted.
    if len(encoded.encode("utf-8")) > MAX_BODY - 3000:
        return None
    from services import tournament_commentary as T
    try:
        with closing(queue._connect(queue._path())) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not ai_control.allowed_in(db, "director"):
                return None
            if db.execute("SELECT 1 FROM director_jobs WHERE key=?", (key,)).fetchone():
                return key
            if (usage(db) + RESERVE > T.budget() or
                    db.execute("SELECT COUNT(*) FROM director_jobs WHERE status='pending'").fetchone()[0] >= MAX_PENDING):
                return None
            if kind=="hub":
                from services import cmu_gpt as H
                if db.execute("SELECT COUNT(*) FROM director_jobs WHERE kind='hub' AND created>=?",(now-86400,)).fetchone()[0]>=H.DAILY:
                    return None
            if kind == "stats" and db.execute(
                    "SELECT COUNT(*) FROM director_jobs WHERE kind='stats' AND created>=?", (now-86400,)
                    ).fetchone()[0] >= STATS_PER_DAY:
                return None
            db.execute("""INSERT INTO director_jobs(key,tournament_id,kind,created,payload)
                        VALUES(?,?,?,?,?)""", (key, tid, kind, now, encoded))
            return key
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return None


def read(key):
    if not key or not queue._path():
        return None
    try:
        with closing(queue._connect(queue._path())) as db:
            row = db.execute("SELECT tournament_id,kind,status,payload,selection FROM director_jobs WHERE key=?", (key,)).fetchone()
        if not row:
            return None
        data=json.loads(row[3])
        if not enabled() or not (allowed(row[0]) or _general(row[0],row[1],data)):
            return None
        return row[1],row[2],data,json.loads(row[4]) if row[4] else None
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return None


def render(kind, payload, selection=None):
    if not valid_payload(kind, payload):
        return []
    if E.valid(kind, payload, selection):
        return E.render(kind, payload, selection)
    if kind == "stats":
        return []
    if not valid_selection(kind, payload, selection):
        return payload["facts"]
    # Keep every selected claim verbatim. Do not let the model create facts.
    order = selection["order"] + [i for i in range(len(payload["facts"])) if i not in selection["order"]]
    return [ANGLES[selection["angle"]]] + [payload["facts"][i] for i in order]


def claim(path, now):
    from services import tournament_commentary as T
    if not enabled():
        return None
    with closing(queue._connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if not ai_control.allowed_in(db, "director"):
            return None
        db.execute("UPDATE director_jobs SET status='expired' WHERE status='pending' AND created<?", (now-TTL,))
        # Keep charges and attempt history; discard question, answer and private
        # evidence after the short delivery window. Stuck running jobs retain
        # their conservative reservation, never automatically retry.
        db.execute("""UPDATE director_jobs SET payload='{}',selection=NULL,status='expired'
            WHERE kind='hub' AND created<? AND status<>'expired'""",(now-TTL,))
        db.execute("UPDATE director_jobs SET payload='{}',selection=NULL WHERE kind='hub' AND status='expired' AND payload<>'{}'")
        db.execute("UPDATE director_jobs SET payload=? WHERE kind='stats' AND status IN ('failed','expired') AND payload<>?",
                   ('{"question":"[processed]"}', '{"question":"[processed]"}'))
        if hourly(db, now) >= T.MAX_HOUR or usage(db) + RESERVE > T.budget():
            return None
        if db.execute("SELECT COUNT(*) FROM director_jobs WHERE attempted>=?", (now-3600,)).fetchone()[0] >= MAX_HOUR:
            return None
        rows = db.execute("""SELECT key,tournament_id,kind,payload FROM director_jobs
            WHERE status='pending' ORDER BY CASE kind WHEN 'preview' THEN 0 WHEN 'review' THEN 1 WHEN 'stats' THEN 3 WHEN 'hub' THEN 4 ELSE 2 END,created LIMIT 80""").fetchall()
        for key, tid, kind, raw in rows:
            payload = json.loads(raw)
            if not (_registered(db,tid,kind=kind,now=now) or _general(tid,kind,payload)) or not valid_payload(kind,payload):
                db.execute("UPDATE director_jobs SET status='failed' WHERE key=?", (key,))
                continue
            db.execute("UPDATE director_jobs SET status='running',charged=?,attempted=? WHERE key=?", (RESERVE, now, key))
            return key, kind, payload
    return None


def finish(path, key, kind, payload, value, reported):
    charge = reported if type(reported) is int and reported > 0 else RESERVE
    ok = valid_selection(kind, payload, value)
    with closing(queue._connect(path)) as db, db:
        if not ai_control.allowed_in(db, "director"):
            ok = False
        stored = dict(payload, question="[processed]") if kind in ("stats","hub") else payload
        changed = db.execute("""UPDATE director_jobs SET status=?,charged=?,selection=?,payload=? WHERE key=? AND status='running'""",
                   ("done" if ok else "failed", charge, json.dumps(value) if ok else None,
                    json.dumps(stored, ensure_ascii=False), key)).rowcount
    return ok and changed == 1


def choose(kind, payload, api_key, model, *, job_key=None):
    import requests
    from services.tournament_commentary import completion_url
    if kind=="hub":
        from services import cmu_gpt as H
        instruction,wire,cap=H.choose_prompt(payload)
    elif kind == "stats" and set(payload) == {"question"}:
        instruction = ("Classify the cricket question into one intent: runs, wickets, live, standings, "
                       "players, fixture, unsupported. Return JSON with only intent.")
        wire, cap = payload, 180
    else:
        instruction, wire = E.prompt(kind, payload)
        cap = E.CAPS[kind]
    body = {"model": model, "messages": [{"role":"system","content":instruction},
            {"role":"user","content":json.dumps(wire, ensure_ascii=False,separators=(",",":"))}],
            "response_format":{"type":"json_object"}, "max_completion_tokens":cap}
    if len(json.dumps(body, ensure_ascii=False,separators=(",",":")).encode()) > MAX_BODY:
        return None, None
    if not enabled() or not ai_control.director_dispatch(queue._path(), job_key):
        return None, None
    response = requests.post(completion_url(), headers={"Authorization":"Bearer "+api_key},
                             json=body, timeout=(3,65), allow_redirects=False)
    if 300 <= response.status_code < 400:
        raise RuntimeError("AI endpoint redirects not permitted")
    response.raise_for_status()
    data = response.json()
    reported = (data.get("usage") or {}).get("total_tokens")
    try:
        value = json.loads(data["choices"][0]["message"]["content"])
        if kind=="hub":
            from services import cmu_gpt as H
            if not H.valid_answer(payload,value):
                return None,reported
        elif set(payload) != {"question"} and not E.valid(kind, payload, value):
            logger.warning("Director %s response rejected: editorial length, evidence or structure", kind)
            return None, reported
        return value, reported
    except (KeyError, IndexError, TypeError, ValueError):
        return None, reported


def step(path, key, model):
    job = claim(path, int(time.time()))
    if job is None:
        return
    job_key, kind, payload = job
    try:
        value, reported = choose(kind, payload, key, model, job_key=job_key)
    except Exception:
        logger.warning("Tournament director provider unavailable")
        value, reported = None, None
    ok = finish(path, job_key, kind, payload, value, reported)
    logger.info("Director %s %s: tokens=%s", kind, "ready" if ok else "local fallback",
                reported if type(reported) is int else "unknown")


def stats_enabled():
    return enabled() and os.getenv("CMU_AI_TOURNAMENT_STATS", "1").strip().lower() in ("1", "true", "yes")


def reserve_preview_delivery(key):
    if not key:
        return True
    try:
        with closing(queue._connect(queue._path())) as db, db:
            return db.execute("UPDATE director_jobs SET published=1 WHERE key=? AND kind='preview' AND published=0",
                              (key,)).rowcount == 1
    except (OSError, sqlite3.Error):
        return False


def request_intent(tid, question):
    if not stats_enabled() or not allowed(tid, kind="stats"):
        return "disabled", None
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 200:
        return "unavailable", None
    question = clean(question, 200)
    if not question:
        return "unavailable", None
    event = hashlib.sha256(question.encode()).hexdigest()[:32]
    key = enqueue(tid, "stats", event, {"question": question})
    result = read(key)
    if result is None:
        return "unavailable", None
    kind, status, payload, value = result
    if status == "done" and valid_selection(kind, payload, value):
        return "ready", value["intent"]
    return ("pending" if status in ("pending", "running") else "unavailable"), None


def request_analysis(tid, question, facts):
    """One cached full written answer per question and evidence revision."""
    if not stats_enabled() or not allowed(tid,kind="stats"):
        return "disabled",None
    if not isinstance(question,str) or not 1<=len(question.strip())<=300:
        return "unavailable",None
    payload=article("Published tournament statistics",facts)
    payload["question"]=clean(question,300)
    # Stable evidence revisions prevent stale answers being presented as current.
    event="prose-"+hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:32]
    key=enqueue(tid,"stats",event,payload)
    result=read(key)
    if result is None:
        return "unavailable",None
    kind,status,stored,value=result
    if status=="done" and E.valid(kind,stored,value):
        parts=E.parts(kind,stored,value)
        used=sorted({i for _,_,refs in parts for i in refs})
        return "ready",{"answer":"\n\n".join(E.render(kind,stored,value)),
                         "source":"AI interpretation of published tournament statistics",
                         "evidence":[stored["facts"][i] for i in used]}
    return ("pending" if status in ("pending","running") else "unavailable"),None
