import time
from contextlib import closing
from unittest.mock import patch

from services import ai_control as A, commentary_ai as Q
from services import tournament_commentary as T, tournament_director as D


def setup(monkeypatch, tmp_path):
    path = str(tmp_path / "shared.sqlite")
    monkeypatch.setenv("CMU_COMMENTARY_QUEUE_PATH", path)
    monkeypatch.setenv("CMU_CONTEXT_COMMENTARY_V2", "1")
    monkeypatch.setenv("CMU_AI_COMMENTARY", "1")
    monkeypatch.setenv("CMU_AI_TOURNAMENT_DIRECTOR", "1")
    T.initialize(path)
    assert D.remember(6, "active")
    return path


def test_pause_persists_and_retires_both_queues(monkeypatch, tmp_path):
    path = setup(monkeypatch, tmp_path)
    now = int(time.time())
    key = D.enqueue(6, "review", 1, D.article("Review", ["A won"]))
    assert key
    with closing(Q._connect(path)) as db, db:
        db.execute("INSERT INTO death_overs(match_id,innings,over_no,created,payload,status,charged) VALUES('1',1,15,?,'{}','running',123)", (now,))
    assert A.set_enabled(path, False, 42) == 2
    T.initialize(path)
    assert not Q.enabled() and not D.enabled()
    assert not T.claim(path, now) and not D.claim(path, now)
    assert D.read(key) is None
    assert D.enqueue(6, "review", 2, D.article("Review", ["A won"])) is None
    with closing(Q._connect(path)) as db:
        assert db.execute("SELECT status,charged FROM death_overs").fetchone() == ("expired",123)
        assert db.execute("SELECT status FROM director_jobs").fetchone() == ("expired",)
    A.set_enabled(path, True, 42)
    assert Q.enabled() and D.enabled()
    assert not D.claim(path, now)
    assert A.status(path)["changed_by"] == 42


def test_provider_boundary_blocks_both_when_off(monkeypatch, tmp_path):
    path = setup(monkeypatch, tmp_path)
    A.set_enabled(path, False, 42)
    batch = {"innings":1,"over":15,"quota":20,"facts":[["runs",90,0,90]]}
    with patch("requests.post") as post:
        assert T.choose(batch, "mock", "model") == (None,None)
        assert D.choose("review", D.article("Review", ["A won"]), "mock", "model") == (None,None)
        post.assert_not_called()


def test_explicit_owner_or_admin_only(monkeypatch):
    from handlers.ai_control import authorized
    from services.admin_ids import ADMIN_ID_ENV_VARS, OWNER_ID_ENV_VARS
    for name in set(ADMIN_ID_ENV_VARS + OWNER_ID_ENV_VARS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BOT_ADMIN_IDS","123")
    assert authorized(123) and not authorized(456)
    monkeypatch.setenv("OWNER_IDS","456")
    assert authorized(456) and not authorized(123)


def test_missing_queue_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setenv("CMU_COMMENTARY_QUEUE_PATH", str(tmp_path / "missing.sqlite"))
    monkeypatch.setenv("CMU_AI_COMMENTARY", "1")
    assert not Q.enabled()


def test_commentary_only_preserves_last_two_and_blocks_director(monkeypatch, tmp_path):
    path = setup(monkeypatch, tmp_path)
    def batch(over):
        return {"innings":1,"over":over,"quota":20,"target":None,
                "facts":[["runs",over*6,0,over*6]],"evidence":[[over,"a"*64]]}
    batches = [batch(o) for o in range(15,21)]
    early, penultimate, last = batches[0], batches[-2], batches[-1]
    assert [early["over"], penultimate["over"], last["over"]] == [15,19,20]
    assert T.enqueue(path, 99, early)
    assert T.enqueue(path, 99, penultimate)
    director_key = D.enqueue(6, "review", 1, D.article("Review", ["A won"]))
    assert director_key
    assert A.set_mode(path, "commentary", 42) == 2
    T.initialize(path)
    assert A.status(path)["mode"] == "commentary"
    assert Q.enabled() and T.enabled() and not D.enabled()
    assert not T.enqueue(path, 100, early)
    assert T.enqueue(path, 99, last)
    assert D.read(director_key) is None
    assert D.enqueue(6, "review", 2, D.article("Review", ["A won"])) is None
    assert D.claim(path, int(time.time())) is None
    with closing(Q._connect(path)) as db:
        assert db.execute("SELECT over_no,status FROM death_overs ORDER BY over_no").fetchall() == [
            (15,"expired"), (19,"pending"), (20,"pending")]
    with patch("requests.post") as post:
        assert T.choose(early, "mock", "model") == (None,None)
        assert D.choose("review", D.article("Review", ["A won"]), "mock", "model") == (None,None)
        post.assert_not_called()
    job_key, batch = T.claim(path, int(time.time()))
    assert batch["over"] == 19
    assert A.commentary_dispatch(path,batch,job_key)
    A.set_mode(path, "off", 42)
    A.set_mode(path, "commentary", 42)
    assert not A.commentary_dispatch(path,batch,job_key)
    assert not D.enabled()


def test_commentary_window_for_other_quotas():
    for quota in (1, 2, 5, 10, 20, 50):
        assert [o for o in range(1,quota+1) if A.covers(A.COMMENTARY, {"quota":quota,"over":o})] == list(range(max(1,quota-1),quota+1))
