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
    monkeypatch.setenv("CMU_COMMENTARY_TOKEN_BUDGET",str(T.RESERVE))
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
    assert all("scoreboard keeps moving" in line.text and not line.ai_assisted for line in T.decorate(lines,s))
    T.enqueue(path,100,b)
    assert not T.claim(path,int(time.time()))  # 500 used + reserve exceeds budget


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
            import json
            reactions = ["The batting side keeps the scoreboard moving with useful running. That is a sensible way to maintain some rhythm and keep the innings progressing rather than letting scoring opportunities slip away.", "The scoring effort remains steady as the batter adds to the total. It is the accumulation of these contributions that can make the difference when the innings enters its closing stages.", "The batter makes another useful contribution without a dramatic scoring moment. There is value in keeping the innings moving and leaving the next delivery as another opportunity to add to the total.", "The runs continue to come in measured fashion for the batting side. Keeping the scoreboard active is a useful foundation from which the innings can build a more substantial finish.", "The batting side finds another way to keep the total progressing. The focus remains on taking available scoring opportunities and making productive use of the deliveries that remain in the innings.", "The innings keeps gathering runs through another contribution from the batter. The scoring effort is sustained, and the next delivery offers a fresh chance to build further on that work."]
            return {"choices": [{"message": {"content": json.dumps({"lines": reactions})}}],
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


def test_full_broadcast_and_generated_cache(monkeypatch, tmp_path):
    p = str(tmp_path / "rich.sqlite")
    monkeypatch.setenv("CMU_COMMENTARY_QUEUE_PATH",p)
    monkeypatch.setenv("CMU_CONTEXT_COMMENTARY_V2","1")
    monkeypatch.setenv("CMU_AI_COMMENTARY","1")
    T.initialize(p)
    s = state(innings=2)
    s["target"] = 150
    b = T.batches(s)[0]
    assert len(b["context"]) == 6 and len(b["topics"]) == 6
    from services.record_telemetry import detail
    rows = build_feed(detail(s),innings=2,runs=90,wickets=0,legal_balls=90)
    local = T.decorate(rows,s)
    assert all(not x.ai_assisted for x in local)
    assert "60 needed from 30 balls" in local[-1].text
    assert len(local[-1].text) > len(rows[-1].text)
    T.enqueue(p,99,b)
    key, job = T.claim(p,int(time.time()))
    reactions = ["The batting side keeps the scoreboard moving with useful running. That is a sensible way to maintain some rhythm and keep the innings progressing rather than letting scoring opportunities slip away.", "The scoring effort remains steady as the batter adds to the total. It is the accumulation of these contributions that can make the difference when the innings enters its closing stages.", "The batter makes another useful contribution without a dramatic scoring moment. There is value in keeping the innings moving and leaving the next delivery as another opportunity to add to the total.", "The runs continue to come in measured fashion for the batting side. Keeping the scoreboard active is a useful foundation from which the innings can build a more substantial finish.", "The batting side finds another way to keep the total progressing. The focus remains on taking available scoring opportunities and making productive use of the deliveries that remain in the innings.", "The innings keeps gathering runs through another contribution from the batter. The scoring effort is sustained, and the next delivery offers a fresh chance to build further on that work."]
    value = {"lines": reactions}
    assert T.valid_selection(job,value)
    assert T.finish(p,key,job,value,900)
    enriched = T.decorate(rows,s)
    assert all(x.ai_assisted for x in enriched)
    assert reactions[-1] in enriched[-1].text
    assert "60 needed from 30 balls" in enriched[-1].text
    assert not T.claim(p,int(time.time()))
    # A changed target must not reuse the stale provider reaction.
    assert not any(x.ai_assisted for x in T.decorate(rows,dict(s,target=151)))


def test_generated_response_validation():
    batch = T.batches(state())[0]
    phrases = ["The batting side keeps the scoreboard moving with useful running. That is a sensible way to maintain some rhythm and keep the innings progressing rather than letting scoring opportunities slip away.", "The scoring effort remains steady as the batter adds to the total. It is the accumulation of these contributions that can make the difference when the innings enters its closing stages.", "The batter makes another useful contribution without a dramatic scoring moment. There is value in keeping the innings moving and leaving the next delivery as another opportunity to add to the total.", "The runs continue to come in measured fashion for the batting side. Keeping the scoreboard active is a useful foundation from which the innings can build a more substantial finish.", "The batting side finds another way to keep the total progressing. The focus remains on taking available scoring opportunities and making productive use of the deliveries that remain in the innings.", "The innings keeps gathering runs through another contribution from the batter. The scoring effort is sustained, and the next delivery offers a fresh chance to build further on that work."]
    assert T.valid_selection(batch,{"lines":phrases})
    for bad in ("A huge six changes the match.", "The total reaches 150 runs.",
                "A yorker beats the batter.", "<b>Incredible ball for everyone.</b>"):
        assert not T.valid_selection(batch,{"lines":[bad]+phrases[1:]})
    assert not T.valid_selection(batch,{"lines":phrases[:-1]})
    assert not T.valid_selection(batch,{"lines":[phrases[0]]*6})


def test_invalid_generated_delivery_does_not_discard_good_ones():
    from services import commentary_broadcast as B
    b=T.batches(state())[0]
    reaction="The batter keeps the scoring effort moving with another contribution. This allows the innings to continue building, and the next delivery brings a fresh chance to make that progress count."
    value=B.normalize_lines(b,{"lines":[reaction,"Too short.",reaction,None,None,None]})
    assert value["lines"][0]==reaction
    assert value["lines"][1:]==[None]*5
    assert T.valid_selection(b,value)
    assert B.normalize_lines(b,{"lines":[reaction]}) is None


def test_live_final_batches_distinguish_extras_and_no_future_context():
    s=state(balls=115)
    first=T.final_batches(s)
    assert len(first)==1 and first[0]["individual"] and first[0]["over"]==20
    assert first[0]["facts"][0][3]==115
    s2=state(balls=116)
    s2["record_deliveries"][-1].update(legal=False,extra_type="wide",bat_runs=0)
    s2["bowl_stats"]["b"]["balls"]=115
    later=T.final_batches(s2)
    assert len(later)==2 and later[0]==first[0]
    assert later[1]["facts"][0][0]=="extra"
    assert later[0]["evidence"][0][0]!=later[1]["evidence"][0][0]
    assert not T.final_batches(state(balls=114))
    assert not T.final_batches(dict(s,tournament_id=None))


def test_final_delivery_priority_and_shared_ledger(monkeypatch,tmp_path):
    from services import tournament_director as D
    from contextlib import closing
    p=str(tmp_path/"live.sqlite")
    monkeypatch.setenv("CMU_COMMENTARY_QUEUE_PATH",p)
    monkeypatch.setenv("CMU_CONTEXT_COMMENTARY_V2","1")
    monkeypatch.setenv("CMU_AI_COMMENTARY","1")
    T.initialize(p)
    s=state(balls=115)
    batch=T.final_batches(s)[0]
    assert T.enqueue(p,99,T.batches(s)[0])
    assert T.enqueue(p,99,batch)
    assert not T.enqueue(p,99,batch)
    key,job=T.claim(p,int(time.time()))
    assert len(key)==4 and job["individual"]
    with closing(Q._connect(p)) as db:
        assert D.usage(db)==T.FINAL_RESERVE
    line="The batting side takes another useful opportunity to keep the scoring effort moving. Every contribution matters in the closing over, and the next delivery brings a fresh chance to build on that progress."
    assert T.finish(p,key,job,{"lines":[line]},444)
    assert line in T.decorate(T.final_lines(s),s)[0].text
    assert T.decorate(T.final_lines(s),s)[0].ai_assisted
    assert not T.enqueue(p,99,T.batches(state(balls=120))[-1])
    key2,job2=T.claim(p,int(time.time()))
    assert len(key2)==3 and job2["over"]==15


def test_legacy_final_batch_prevents_duplicate_live_spend(tmp_path):
    p=str(tmp_path/"legacy.sqlite")
    T.initialize(p)
    s=state(balls=120)
    assert T.enqueue(p,99,T.batches(s)[-1])
    assert not T.enqueue(p,99,T.final_batches(s)[0])
