from dataclasses import replace
import time

from engine.context_commentary import Line
from services import commentary_ai as ai


def lines():
    return (Line(1, 2, 1, 4, 0, "partnership", "Earlier recorded fact."),
            Line(2, 2, 2, 10, 0, "chase", "12 needed from 11 legal balls."))


def test_disabled_and_missing_worker(monkeypatch, tmp_path):
    monkeypatch.delenv("CMU_AI_COMMENTARY", raising=False)
    assert ai.request_recap(lines()) is None
    monkeypatch.setenv("CMU_AI_COMMENTARY", "1")
    monkeypatch.setenv("CMU_COMMENTARY_QUEUE_PATH", str(tmp_path / "missing.db"))
    assert ai.request_recap(lines()) is None


def test_queue_dedup_selection_and_cache(monkeypatch, tmp_path):
    path = str(tmp_path / "worker.db")
    monkeypatch.setenv("CMU_AI_COMMENTARY", "1")
    monkeypatch.setenv("CMU_COMMENTARY_QUEUE_PATH", path)
    ai.initialize(path)
    assert ai.request_recap(lines()) is None
    assert ai.request_recap(lines()) is None
    key, facts = ai.claim(path, int(time.time()))
    assert "text" not in facts[0]
    assert ai.claim(path, int(time.time())) is None
    assert ai.finish(path, key, facts, {"angle": 0, "earlier": 0})
    result = ai.request_recap(lines())
    assert result["seq"] == 2 and result["score"] == "10/0"
    assert result["text"] == "12 needed from 11 legal balls. Earlier: Earlier recorded fact."
    assert ai.request_recap((lines()[0], replace(lines()[1], runs=11))) is None


def test_reject_untrusted_output():
    _, facts = ai._facts(lines())
    for bad in (None, {"angle": 10, "earlier": None}, {"angle": True, "earlier": None},
                {"angle": 0, "earlier": 1}, {"angle": 0, "earlier": None, "text": "fake 200"}):
        assert not ai.validate(facts, bad)
    assert ai.validate(facts, {"angle": 0, "earlier": None})


def test_worker_failure_keeps_deterministic_feed(monkeypatch, tmp_path):
    path = str(tmp_path / "worker.db")
    monkeypatch.setenv("CMU_AI_COMMENTARY", "1")
    monkeypatch.setenv("CMU_COMMENTARY_QUEUE_PATH", path)
    ai.initialize(path)
    assert ai.payload(lines())["aiRecap"] is None
    key, facts = ai.claim(path, int(time.time()))
    assert not ai.finish(path, key, facts, {"angle": "fake", "earlier": 0})
    data = ai.payload(lines())
    assert len(data["lines"]) == 2 and data["aiRecap"] is None
