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
