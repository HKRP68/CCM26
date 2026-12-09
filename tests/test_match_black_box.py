import json
from types import SimpleNamespace
import hashlib
import zlib
from services.match_black_box import _decode, _state, _progress, _score, _public_rows, DELIVERY

def state():
    return dict(mode="cipl_approach", match_id=12, tournament_id=18, innings=2,
                inn1_runs=81, inn1_wickets=9, total_runs=82, total_wickets=1,
                current_over=12, current_ball=5, record_deliveries=[])

def test_integrity_and_exact_identity():
    raw=json.dumps(state()).encode()
    row=SimpleNamespace(payload=zlib.compress(raw), digest=hashlib.sha256(raw).hexdigest())
    assert _decode(row,12)==state()
    assert _decode(row,13) is None
    row.digest="bad"
    assert _decode(row,12) is None

def test_prompt_change_not_scoring_progress():
    a=state()
    b=dict(a, action_msg_id=100, prompt_delivered=True)
    assert _progress(a)==_progress(b)
    assert _progress(a)!=_progress(dict(b,total_runs=83))
    assert _score(a)==(81,9,82,1)

def test_public_delivery_does_not_expose_hidden_state():
    result=list(_public_rows([{"seq":1,"team_runs":0,"secret":"no","rng_seed":9}], DELIVERY))
    assert result==["seq=1 | team_runs=0"]

def test_unknown_is_not_zero():
    assert list(_public_rows([{"seq":1,"team_runs":None}], DELIVERY))==["seq=1 | team_runs=Unavailable"]
