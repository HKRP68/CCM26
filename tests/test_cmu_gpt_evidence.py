from services import cmu_gpt as H,cmu_gpt_evidence as E
from handlers.cmu_gpt import parse,chunks

def test_scope_and_chunk():
    assert parse("#12 team:4 हिंदी में बताओ")== (12,4,"हिंदी में बताओ")
    assert parse("Почему?")== (None,None,"Почему?")
    assert "".join(chunks("a"*8000))=="a"*8000

def test_pitch_excludes_simulated_and_missing():
    facts=E.pitch_facts([dict(status="completed",pitch="Green",runs1=100,runs2=150),
         dict(status="completed",pitch="Green",runs1=300,runs2=300,simulated=True),
         dict(status="completed",pitch="Green",runs1=None,runs2=150)])
    assert len(facts)==1 and "1 completed" in facts[0] and "100.00" in facts[0]

def test_general_scope_has_no_private_data():
    from services import tournament_director as D
    p=H.payload("gpt","what is cricket",[])
    assert D._general(0,"hub",p)
    assert not D._general(0,"hub",dict(p,facts=["secret"]))
    assert not D._general(0,"hub",dict(p,mode="coach"))

def test_public_capability_cannot_read_owner(monkeypatch):
    from services import tournament_director as D
    p=H.payload("coach","review",["squad"],"owner")
    monkeypatch.setattr(D,"read",lambda key:("hub","done",p,{"answer":"Private","refs":[0],"knowledge":"recorded"}))
    assert H.poll("director:2:hub:"+"a"*32,"public")=={"status":"unavailable"}
    assert H.poll("director:2:hub:"+"a"*32,"owner")["answer"]=="Private"
