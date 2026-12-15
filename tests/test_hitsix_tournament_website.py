"""Website management parsing, public evidence, and durable action queue tests."""
from datetime import datetime, timezone
from types import SimpleNamespace
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from services import hitsix_tournament as E
from services import hitsix_tournament_admin as A
from services import hitsix_tournament_service as S
from models_hitsix import HitSixTournamentAction, HitSixTournament


def test_admin_queue_claim_once(monkeypatch):
    engine=create_engine("sqlite://")
    HitSixTournamentAction.__table__.create(engine)
    monkeypatch.setattr(A,"get_session",sessionmaker(bind=engine))
    aid=A.enqueue(-100,5,3,"pause",{"args":[]})
    row=A.claim()
    assert row["id"]==aid and row["revision"]==3
    assert A.claim() is None
    A.finish(aid,"done","Saved",5)
    with A.get_session() as db:
        assert db.get(HitSixTournamentAction,aid).status=="done"


def test_website_clock_release_and_stale_guard(monkeypatch):
    import json
    from services import hitfest_service
    engine=create_engine("sqlite://")
    HitSixTournament.__table__.create(engine)
    factory=sessionmaker(bind=engine)
    monkeypatch.setattr(S,"get_session",factory)
    s=E.new("pvp",2,2,1)
    s.update(seed="seed",manual_release=True)
    for i in range(4):
        E.join(s,dict(tg=i+1,user=i+1,name=str(i+1)),i//2+1)
    with factory() as db:
        r=HitSixTournament(chat_id=-100,active_slot=-100,status="registration",
            revision=0,deadline=9999999999,state_json=json.dumps(s))
        db.add(r);db.commit();eid=r.id
    b=S.change(-100,eid,0,"start",admin=True,expected_revision=0)
    assert b["status"]=="paused" and b["deadline"]==0
    with pytest.raises(E.RuleError):
        S.change(-100,eid,0,"resume",admin=True,expected_revision=0)
    b=S.change(-100,eid,0,"resume",admin=True,expected_revision=b["revision"])
    assert b["status"]=="active" and b["deadline"]>0
    b=S.change(-100,eid,0,"pause",admin=True,expected_revision=b["revision"])
    assert b["status"]=="paused" and S.due()==[]
    assert "pending" not in b["state"]


def test_web_rules_and_schedule_parse():
    from admin_hitsix_tournaments import rules,parse_action
    assert rules(dict(mode="survival",size="11",count="16",title="Arena"))[:3]==("survival",1,16)
    with pytest.raises(E.RuleError):
        rules(dict(mode="pvp",size="3",count="3",title="Invalid"))
    assert parse_action("plan_fixture",dict(fixture="4",at="2027-01-01T12:00"))==[
        4,int(datetime(2027,1,1,12,tzinfo=timezone.utc).timestamp())]



def test_readiness_grace_only_for_deadline_before_ready(monkeypatch):
    import json
    engine=create_engine("sqlite://")
    HitSixTournament.__table__.create(engine)
    factory=sessionmaker(bind=engine)
    monkeypatch.setattr(S,"get_session",factory)
    s=E.new("pvp",2,2,1)
    s["seed"]="fixed"
    for i in range(4):
        E.join(s,dict(tg=i+1,user=i+1,name=str(i+1)),i//2+1)
    E.start(s)
    with factory() as db:
        r=HitSixTournament(chat_id=-100,active_slot=-100,status="active",
            revision=0,deadline=190,state_json=json.dumps(s))
        db.add(r);db.commit();eid=r.id
    monkeypatch.setattr(S,"READY_AT",200.0)
    monkeypatch.setattr(S.time,"time",lambda:210)
    b=S.change(-100,eid,None,"tick")
    assert b["deadline"]==250 and not b["state"]["records"]
    assert b["state"]["auto"]=={}
    monkeypatch.setattr(S.time,"time",lambda:251)
    b=S.change(-100,eid,None,"tick")
    assert len(b["state"]["records"])==1
    assert b["state"]["auto"]=={"1":1,"3":1}


def test_cross_table_sqlite_admission(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from models_hitfest import HitFestBattle
    from services import hitfest_service as H
    from handlers import hitfest
    engine=create_engine(f"sqlite:///{tmp_path/'admission.db'}",connect_args={"timeout":10})
    HitFestBattle.__table__.create(engine)
    HitSixTournament.__table__.create(engine)
    factory=sessionmaker(bind=engine)
    monkeypatch.setattr(H,"get_session",factory)
    monkeypatch.setattr(S,"get_session",factory)
    monkeypatch.setattr(hitfest,"protected",lambda chat:False)
    gate=Barrier(2)
    def hitfest_create():
        gate.wait()
        return H.create(-101,1)
    def hitsix_create():
        gate.wait()
        try:
            return S.create(-101,1,"pvp",2,2)
        except E.RuleError:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(hitfest_create)
        b=pool.submit(hitsix_create)
        results=(a.result(timeout=15),b.result(timeout=15))
    with factory() as db:
        hf=db.query(HitFestBattle).filter_by(active_slot=-101).count()
        hx=db.query(HitSixTournament).filter_by(active_slot=-101).count()
        assert hf+hx==1
    if hx:
        assert results[0] is H.TOURNAMENT_SLOT_BUSY
        assert H.create(-101,2) is H.TOURNAMENT_SLOT_BUSY
    else:
        assert results[1] is None
        assert H.create(-101,2) is None
