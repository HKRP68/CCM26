import json
import hashlib
import zlib
import pytest
from services.match_recorder import latest_over,decode,render_text


def test_over_identity_survives_advance():
    state={"innings":1,"current_over":8,"approach_log":[{"innings":1,"over":7}]}
    assert latest_over(state)==(1,7)
    assert latest_over(dict(state,innings=2)) is None


def test_checkpoint_digest():
    raw=json.dumps({"state":{"match_id":25045}}).encode()
    assert decode(zlib.compress(raw),hashlib.sha256(raw).hexdigest())["state"]["match_id"]==25045
    with pytest.raises(ValueError):
        decode(zlib.compress(raw),"bad")


def test_public_file_does_not_emit_hidden_plans(monkeypatch):
    from services import match_webapp_service as web
    monkeypatch.setattr(web,"approach_scorecard",lambda s:{"innings":[]})
    monkeypatch.setattr(web,"_build_text_scorecard",lambda *a,**kw:"Scorecard")
    state={"match_id":25045,"tournament_id":18,"rng_seed":"SECRET_SEED",
           "batting_approach":"SECRET_PLAN","record_deliveries":[{"seq":1,"team_runs":4,"secret":"SECRET_DELIVERY"}]}
    txt=render_text(25045,"over",{"state":state,"innings":1,"over":1})
    assert "team_runs=4" in txt and "SECRET_" not in txt


def test_regular_over_boundary():
    s=dict(innings=1,current_over=3,current_ball=0,overs=20,total_runs=12,total_wickets=0,bat_stats={},bowl_stats={})
    assert latest_over(s)==(1,2)
    assert latest_over(dict(s,current_ball=3))==(1,2)
    assert latest_over(dict(s,current_ball=3,total_wickets=10))==(1,3)


def test_private_requires_explicit_opt_in(monkeypatch):
    from services.match_recorder import eligible
    monkeypatch.setenv("MATCH_RECORDER_ENABLED","1")
    monkeypatch.delenv("RECORDER_PRIVATE_MATCHES",raising=False)
    assert eligible({"chat_id":-100,"mode":"cipl_approach"})
    assert not eligible({"chat_id":101,"mode":"cipl_approach"})
    monkeypatch.setenv("RECORDER_PRIVATE_MATCHES","1")
    assert eligible({"chat_id":101,"mode":"cipl_approach"})


def test_first_innings_archive_after_event_transition():
    state={"mode":"cipl_approach","innings":2,"approach_log":[],"inn1_approach_log":[{"innings":1,"over":20}]}
    assert latest_over(state)==(1,20)
