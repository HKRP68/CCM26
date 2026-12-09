from services.intelligence_lab import app, answer, scope
from services.intelligence_lab_export import atomic_write, project


def sample():
    return dict(schema=1, generated_at=100, series=[dict(id=1, name="CMU", players=[dict(name="X", runs=42)],
        live=[], fixtures=[], seasons=[dict(id=2, players=[dict(name="X", runs=8)])])])


def test_lab_answer_scoped_and_unavailable():
    series, selected = scope(sample(), 1, 2)
    assert "X — 8" in answer(series, selected, "most runs")["answer"]
    assert "Supported questions" in answer(series, selected, "who wins tomorrow")["answer"]


def test_snapshot_is_atomic_and_website_needs_no_db(monkeypatch, tmp_path):
    p = tmp_path / "snapshot.json"
    monkeypatch.setenv("CMU_LAB_SNAPSHOT", str(p))
    with app.test_client() as client:
        assert client.get("/api/snapshot").status_code == 503
        atomic_write(p, sample())
        assert client.get("/api/snapshot").json["stale"] is True
        assert client.get("/").status_code == 200
        assert client.post("/api/ask", json={"series":1,"season":2,"question":"most runs"}).status_code == 200
        assert client.post("/api/ask", json={"series":1,"season":3,"question":"most runs"}).status_code == 400
    assert project({"name":"X","user_id":99,"record_detail":{}}, ("name",)) == {"name":"X"}


def test_qualification_uses_published_standings_only():
    s, selected = scope(sample(), 1, 2)
    selected["standings"] = [dict(name="A", points=10, nrr=0.25)]
    reply = answer(s, selected, "Can A qualify?")
    assert "10 points" in reply["answer"] and "exact qualification scenarios" in reply["answer"]


def test_unsupported_splits_are_not_renamed_total_stats():
    s, selected = scope(sample(), 1, 2)
    assert answer(s, selected, "best death-over bowler")["source"] == "Coverage limitation"
    assert answer(s, selected, "best death-over bowler", intent="wickets")["source"] == "Coverage limitation"
    assert "X — 8" in answer(s, selected, "who leads the scoring chart?", intent="runs")["answer"]


def test_optional_ai_router_validates_and_uses_separate_cache(monkeypatch, tmp_path):
    from services import intelligence_lab_ai as A, commentary_ai as Q
    import time
    p = str(tmp_path / "lab.db")
    monkeypatch.setenv("CMU_LAB_AI", "1")
    monkeypatch.setenv("CMU_LAB_AI_QUEUE_PATH", p)
    Q.initialize(p)
    assert A.request_intent("who leads the scoring chart?") == ("pending", None)
    job, facts = Q.claim(p, int(time.time()), max_hour=20)
    assert facts["question"] == "who leads the scoring chart?"
    assert not A.valid({"intent": "runs", "answer": "fake"})
    A.finish(p, job, {"intent": "runs"})
    assert A.request_intent("who leads the scoring chart?") == ("ready", "runs")
