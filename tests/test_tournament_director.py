from contextlib import closing
import time
from services import tournament_director as D, tournament_commentary as T, commentary_ai as Q


def setup(monkeypatch, tmp_path):
    p = str(tmp_path / "director.sqlite")
    monkeypatch.delenv("CMU_AI_TOURNAMENT_DIRECTOR", raising=False)
    monkeypatch.delenv("CMU_AI_TOURNAMENT_IDS", raising=False)
    monkeypatch.delenv("CMU_AI_TOURNAMENT_STATS", raising=False)
    monkeypatch.setenv("CMU_CONTEXT_COMMENTARY_V2", "1")
    monkeypatch.setenv("CMU_AI_COMMENTARY", "1")
    monkeypatch.setenv("CMU_COMMENTARY_QUEUE_PATH", p)
    T.initialize(p)
    assert D.remember(6, "active")
    return p


def test_scope_and_dedup(monkeypatch, tmp_path):
    p = setup(monkeypatch, tmp_path)
    payload = D.article("Preview", ["A won 3 matches", "B won 2 matches"])
    assert D.enqueue(7, "preview", 1, payload) is None
    key = D.enqueue(6, "preview", 1, payload)
    assert key and D.enqueue(6, "preview", 1, payload) == key
    assert D.claim(p, int(time.time()))[0] == key
    assert D.claim(p, int(time.time())) is None
    assert D.finish(p, key, "preview", payload, {"angle": 1, "order": [1, 0]}, 500)
    assert D.read(key)[1] == "done"
    assert D.render("preview", payload, {"angle":1,"order":[1,0]})[-2:] == payload["facts"][::-1]


def test_shared_budget(monkeypatch, tmp_path):
    p = setup(monkeypatch, tmp_path)
    monkeypatch.setenv("CMU_COMMENTARY_TOKEN_BUDGET", str(D.RESERVE))
    payload = D.article("Review", ["A won"])
    key = D.enqueue(6, "review", 1, payload)
    assert D.claim(p, int(time.time()))[0] == key
    assert D.enqueue(6, "preview", 2, payload) is None
    assert not D.finish(p,key,"review",payload,{"angle":0,"order":[99]},None)
    with closing(Q._connect(p)) as db:
        assert D.usage(db) == D.RESERVE
    assert T.claim(p, int(time.time())) is None


def test_provider_cannot_write_facts():
    p = D.article("Preview", ["Recorded fact"])
    assert not D.valid_selection("preview", p, {"angle":0,"order":[0],"text":"Invented"})
    assert not D.valid_selection("preview", p, {"angle":0,"order":[True]})
    assert not D.valid_selection("preview", p, {"angle":0,"order":[0,0]})
    assert D.render("preview",p,{"angle":99,"order":[0]}) == ["Recorded fact"]


def test_automatic_activation_and_lifecycle(monkeypatch, tmp_path):
    p = setup(monkeypatch, tmp_path)
    assert D.enabled() and D.stats_enabled()
    assert D.allowed(6, kind="stats")
    assert not D.allowed(7)
    assert D.remember(6, "completed")
    assert D.allowed(6, kind="awards")
    assert not D.allowed(6, kind="stats")
    assert not D.allowed(6, kind="preview")
    with closing(Q._connect(p)) as db, db:
        db.execute("UPDATE director_scope SET observed=0")
    assert not D.allowed(6, kind="awards")
    monkeypatch.setenv("CMU_AI_COMMENTARY", "0")
    assert not D.enabled() and not D.stats_enabled()


def test_explicit_stop_remains_optional(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    monkeypatch.setenv("CMU_AI_TOURNAMENT_DIRECTOR", "0")
    assert not D.enabled()
