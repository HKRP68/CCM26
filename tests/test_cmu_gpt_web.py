from services import cmu_gpt_evidence as E,cmu_gpt as H
from services.intelligence_lab import app

def test_public_scope_only_selected_season():
    s={"id":1,"name":"S","fixtures":[{"id":5,"season_id":1,"team1":"A","team2":"B","status":"completed","result":"A won"},{"id":6,"season_id":2,"team1":"Private","team2":"B","status":"completed"}]}
    selected={"id":1,"name":"one","players":[],"standings":[]}
    facts=E.public_facts(s,selected,"gpt","who won")
    assert any("A won" in x for x in facts)
    assert not any("Private" in x for x in facts)

def test_web_private_modes_denied_and_consent_required(monkeypatch):
    def forbidden(*args,**kwargs): raise AssertionError("Should not submit")
    monkeypatch.setattr(H,"submit",forbidden)
    with app.test_client() as c:
        modes=c.get("/api/ai/modes").json["modes"]
        assert {m["id"] for m in modes}==H.PUBLIC
        assert c.post("/api/ai/submit",json={"mode":"coach","question":"review","consent":True}).status_code==400
        assert c.post("/api/ai/submit",json={"mode":"gpt","question":"hello"}).status_code==400

def test_general_public_web(monkeypatch):
    calls=[]
    def submit(*a): calls.append(a);return "director:0:hub:"+"a"*32
    monkeypatch.setattr(H,"submit",submit)
    with app.test_client() as c:
        r=c.post("/api/ai/submit",json={"mode":"gpt","question":"नमस्ते","season":"all","consent":True})
        assert r.status_code==202 and calls==[(0,"gpt","नमस्ते",[])]
