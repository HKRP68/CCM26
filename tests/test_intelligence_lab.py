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


def test_external_lab_ai_is_disabled_even_if_old_flag_is_set(monkeypatch):
    from services import intelligence_lab_ai as A
    monkeypatch.setenv("CMU_LAB_AI", "1")
    assert A.request_intent("who leads the scoring chart?") == ("disabled", None)


def test_tournament_stats_full_ai_and_scope(monkeypatch, tmp_path):
    import time
    from unittest.mock import patch
    data = sample()
    data["generated_at"] = int(time.time())
    data["series"][0]["seasons"][0].update(tournament_id=6,tournament_active=True)
    p=tmp_path/"snapshot.json"
    atomic_write(p,data)
    monkeypatch.setenv("CMU_LAB_SNAPSHOT",str(p))
    with app.test_client() as client, patch("services.tournament_director.request_analysis",
            return_value=("ready",{"answer":"X leads with 8 runs","source":"AI","evidence":["X 8 runs"]})) as route:
        local=client.post("/api/ask",json={"series":1,"season":2,"question":"most runs"}).json
        assert "X — 8" in local["answer"]
        route.assert_not_called()
        result=client.post("/api/ask",json={"series":1,"season":2,"question":"most runs","ai":True}).json
        assert result["ai_status"]=="ready" and "8 runs" in result["answer"]
        assert route.call_args.args[:2]==(6,"most runs")
        assert any("X" in f for f in route.call_args.args[2])
        route.reset_mock()
        client.post("/api/ask",json={"series":1,"season":"all","question":"most runs","ai":True})
        route.assert_not_called()
