"""Standalone public Intelligence Lab, serving only exported snapshots."""
import json
import os
from pathlib import Path
import time
from flask import Flask, jsonify, render_template, request

app = Flask(__name__, template_folder="../templates")
app.config["MAX_CONTENT_LENGTH"] = 8192
MAX_BYTES = 20 * 1024 * 1024


def snapshot():
    path = Path(os.environ["CMU_LAB_SNAPSHOT"])
    with path.open("rb") as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Snapshot too large")
    obj = json.loads(raw)
    if obj.get("schema") != 1 or not isinstance(obj.get("series"), list):
        raise ValueError("Unsupported snapshot")
    return obj


def scope(data, series_id, season_id=None):
    series = next((x for x in data["series"] if str(x["id"]) == str(series_id)), None)
    if series is None:
        raise ValueError("Unknown series")
    if season_id in (None, "", "all"):
        return series, series
    season = next((s for s in series["seasons"] if str(s["id"]) == str(season_id)), None)
    if season is None:
        raise ValueError("Unknown season")
    return series, season


def answer(series, selected, question):
    """Bounded grounded analyst intents, not a general LLM or causal model."""
    q = question.casefold().strip()
    players = selected["players"]
    if any(w in q for w in ("top", "most", "leading", "best")):
        metric = "wickets" if any(w in q for w in ("wicket", "bowler", "bowling")) else "runs" if any(w in q for w in ("run", "batter", "batting")) else None
        if metric is not None:
            available = [p for p in players if type(p.get(metric)) is int]
            ranked = sorted(available, key=lambda p: (-p[metric], p["name"]))[:5]
            return {"answer": "Recorded leaders by " + metric + ": " + ("; ".join(f"{p['name']} — {p[metric]}" for p in ranked) or "No recorded evidence."),
                    "source": "Published player aggregates", "coverage": selected.get("coverage")}
    if "chase" in q or "live" in q:
        matches = series["live"]
        if selected is not series:
            ids = {f.get("match_id") for f in series["fixtures"] if f.get("season_id") == selected["id"]}
            matches = [m for m in matches if m["id"] in ids]
        texts = []
        for m in matches:
            body = f"{m['batting_team']} {m['runs']}/{m['wickets']}."
            if m.get("target") is not None:
                body += f" Need {max(0,m['target']-m['runs'])} from {max(0,m['overs']*m['balls_per_over']-m['balls'])} legal balls."
            texts.append(body)
        return {"answer": " ".join(texts) or "No published live matches in this snapshot.", "source": "Exported live score snapshots"}
    found = [p for p in players if p.get("name") and p["name"].casefold() in q]
    if found:
        found = sorted(found, key=lambda p: -len(p["name"]))[:2]
        text = []
        for p in found:
            if p.get("ambiguous_identity"):
                text.append(p["name"] + ": ambiguous player identity; inspect source records.")
                continue
            text.append(p["name"] + " — " + ", ".join(f"{k}: {p[k] if p.get(k) is not None else 'unavailable'}" for k in ("runs","average","sr","wickets","economy")))
        return {"answer": "; ".join(text), "source": "Published player aggregates", "coverage": selected.get("coverage")}
    return {"answer": "Supported questions: most runs, most wickets, live chase equation, or exact player names (including comparison). Other questions need additional recorded evidence and analyst intents.", "source": "Coverage limitation"}


@app.after_request
def secure(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def index():
    return render_template("intelligence_lab.html")


@app.get("/api/snapshot")
def get_snapshot():
    try:
        data = snapshot()
        return jsonify(dict(data, stale=time.time()-data["generated_at"] > 180))
    except (OSError, ValueError, KeyError, TypeError):
        return jsonify(error="No published snapshot available"), 503


@app.post("/api/ask")
def ask():
    try:
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return jsonify(error="Invalid question request"), 400
        q = body.get("question")
        if not isinstance(q, str) or not 1 <= len(q.strip()) <= 300:
            return jsonify(error="Enter a question of 1–300 characters"), 400
        data = snapshot()
        series, selected = scope(data, body.get("series"), body.get("season"))
        return jsonify(dict(answer(series, selected, q), generated_at=data["generated_at"]))
    except (ValueError, KeyError, TypeError):
        return jsonify(error="Unknown scope or unavailable evidence"), 400
    except OSError:
        return jsonify(error="No published snapshot available"), 503
