from types import SimpleNamespace
import time
from services import tournament_commentary as T, commentary_ai as Q
from engine.context_commentary import build_feed


def state(overs=20, innings=1, balls=90):
    rows = []
    for i in range(1, balls+1):
        rows.append(dict(seq=i, innings=innings, legal=True, wicket=False, bowler_wicket=False,
            wicket_number=1, team_runs=1, bat_runs=1, rid="a", bid="b", batter="Kane Williamson",
            bowler="Jasprit Bumrah", pair=[{"rid":"a"},{"rid":"c"}]))
    return dict(mode="cipl_approach", tournament_id=7, match_id=99, overs=overs,
        innings=innings, total_runs=balls, total_wickets=0, bowl_stats={"b":{"balls":balls}},
        record_deliveries=rows, record_innings_starts={str(innings):dict(complete=True,legal=0,runs=0)})


def test_t20_odi_and_shortened_window():
    assert not T.batches(state(balls=84))
    assert not T.batches(state(balls=89))
    assert [b["over"] for b in T.batches(state(balls=90))] == [15]
    assert [b["over"] for b in T.batches(state(balls=120))] == list(range(15,21))
    assert [b["over"] for b in T.batches(state(overs=50,balls=300))] == list(range(45,51))
    assert [b["over"] for b in T.batches(state(overs=10,balls=60))] == list(range(5,11))
    assert [b["over"] for b in T.batches(state(overs=5,balls=30))] == list(range(1,6))
    assert [b["over"] for b in T.batches(state(innings=2,balls=90))] == [15]
    assert T.batches(state(balls=85),terminal=True)[0]["over"] == 15


def test_outside_tournament_and_uncertain_format_no_batches():
    for changes in ({"tournament_id":None},{"is_bot_match":True},{"official_event":True},
                    {"ball_format":"The100"},{"rain":[{}]},{"scheduled_overs":22},{"stats_disabled":True}):
        s = dict(state(), **changes)
        assert not T.batches(s)
    s=state()
    s["total_runs"]+=1
    assert not T.batches(s)


def test_verified_heading_and_extra():
    s=state(balls=90)
    s["record_deliveries"][-1].update(legal=False,extra_type="wide",bat_runs=0)
    s["bowl_stats"]["b"]["balls"]=89
    from services.record_telemetry import detail
    lines=build_feed(detail(s),innings=1,runs=90,wickets=0,legal_balls=89)
    assert lines[-1].heading == "J Bumrah to K Williamson — 1 WD"
    assert lines[-1].over_number == 15


def test_persistent_dedup_budget_and_cache(monkeypatch,tmp_path):
    path=str(tmp_path/"queue.sqlite")
    monkeypatch.setenv("CMU_COMMENTARY_QUEUE_PATH",path)
    monkeypatch.setenv("CMU_CONTEXT_COMMENTARY_V2","1")
    monkeypatch.setenv("CMU_AI_COMMENTARY","1")
    monkeypatch.setenv("CMU_COMMENTARY_TOKEN_BUDGET","1800")
    T.initialize(path)
    s=state(balls=90)
    b=T.batches(s)[0]
    T.enqueue(path,99,b); T.enqueue(path,99,b)
    key, job=T.claim(path,int(time.time()))
    assert not T.claim(path,int(time.time()))
    assert T.finish(path,key,job,{"choices":[1]*6},500)
    T.enqueue(path,99,b)
    assert not T.claim(path,int(time.time()))
    from services.record_telemetry import detail
    lines=build_feed(detail(s),innings=1,runs=90,wickets=0,legal_balls=90)
    assert all("scoreboard keeps moving" in line.text for line in T.decorate(lines,s))
    T.enqueue(path,100,b)
    assert not T.claim(path,int(time.time()))  # 500 used + 1800 reserve > 1800


def test_invalid_response_unknown_usage_and_no_retry(monkeypatch,tmp_path):
    path=str(tmp_path/"queue.sqlite")
    T.initialize(path)
    b=T.batches(state())[0]
    T.enqueue(path,99,b)
    key, job=T.claim(path,int(time.time()))
    assert not T.finish(path,key,job,{"choices":[1]*5},None)
    T.enqueue(path,99,b)
    assert not T.claim(path,int(time.time()))
    with Q._connect(path) as db:
        assert db.execute("SELECT charged,status FROM death_overs").fetchone()==(T.RESERVE,"failed")


def test_analytical_choice_uses_exact_chase_equation():
    assert T.contextual_clause(["six",174,5,109],2,{"innings":2,"quota":20,"target":186}) == "The equation is now 12 from 11 legal balls."
    assert T.contextual_clause(["runs",186,5,110],2,{"innings":2,"quota":20,"target":186}) == "The recorded target has been reached."
    assert T.contextual_clause(["dot",174,5,109],0,{"innings":2,"quota":20,"target":186}) == ""

def test_api_base_url_default_and_gateway(monkeypatch):
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    assert T.completion_url() == "https://api.openai.com/v1/chat/completions"
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.tokenn.pro/v1/")
    assert T.completion_url() == "https://api.tokenn.pro/v1/chat/completions"


def test_invalid_api_base_never_falls_back(monkeypatch):
    import pytest
    for url in ("", "http://example.com/v1", "https://example.com/anthropic",
                "https://example.com/v1/chat/completions", "https://user:pass@example.com/v1",
                "https://example.com/v1?key=x", "https://example.com/v1#x",
                "https://example.com:8080/v1", "https://example.com/\\v1"):
        monkeypatch.setenv("OPENAI_BASE_URL", url)
        with pytest.raises(ValueError):
            T.completion_url()


def test_gateway_uses_one_request_and_keeps_budget_fields(monkeypatch):
    import requests
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.tokenn.pro/v1")
    calls = []

    class Response:
        status_code = 200
        def raise_for_status(self):
            pass
        def json(self):
            return {"choices": [{"message": {"content": '{"choices":[1,1,1,1,1,1]}'}}],
                    "usage": {"total_tokens": 321}}

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    monkeypatch.setattr(requests, "post", post)
    batch = T.batches(state())[0]
    value, usage = T.choose(batch, "mock-test-key", "mock-model")
    assert T.valid_selection(batch, value)
    assert usage == 321 and len(calls) == 1
    url, options = calls[0]
    assert url == "https://api.tokenn.pro/v1/chat/completions"
    assert options["headers"]["Authorization"] == "Bearer mock-test-key"
    assert options["allow_redirects"] is False
    assert options["json"]["model"] == "mock-model"
    assert options["json"]["max_completion_tokens"] == T.MAX_COMPLETION
    assert options["json"]["response_format"] == {"type": "json_object"}


def test_gateway_redirect_is_not_followed(monkeypatch):
    import pytest
    import requests
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.tokenn.pro/v1")
    calls = []

    def post(url, **kwargs):
        calls.append(url)
        assert kwargs["allow_redirects"] is False
        return SimpleNamespace(status_code=302)

    monkeypatch.setattr(requests, "post", post)
    with pytest.raises(RuntimeError, match="redirects"):
        T.choose(T.batches(state())[0], "mock-test-key", "mock-model")
    assert calls == ["https://api.tokenn.pro/v1/chat/completions"]
