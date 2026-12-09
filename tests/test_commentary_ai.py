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


def test_legacy_recap_never_queues(monkeypatch, tmp_path):
    path = str(tmp_path / "worker.db")
    monkeypatch.setenv("CMU_AI_COMMENTARY", "1")
    monkeypatch.setenv("CMU_COMMENTARY_QUEUE_PATH", path)
    ai.initialize(path)
    assert ai.request_recap(lines()) is None
    assert ai.claim(path, int(time.time())) is None
    assert ai.payload(lines())["aiRecap"] is None


def test_reject_untrusted_output():
    _, facts = ai._facts(lines())
    for bad in (None, {"angle": 10, "earlier": None}, {"angle": True, "earlier": None},
                {"angle": 0, "earlier": 1}, {"angle": 0, "earlier": None, "text": "fake 200"}):
        assert not ai.validate(facts, bad)
    assert ai.validate(facts, {"angle": 0, "earlier": None})
