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


def test_weekly_editorial_xi_requires_role_and_scorecard_coverage():
    from datetime import datetime, timezone
    roles=[];players=[]
    for i in range(11):
        name=f"P{i}"
        role="Wicket Keeper" if i==0 else "Bowler" if i<6 else "Batsman"
        roles.append({"name":name,"team":"A","role":role})
        players.append(dict(name=name,team_name="A",bat_runs=10+i,bat_balls=10,
                      bowl_wickets=2 if 0<i<6 else 0,bowl_balls=24 if 0<i<6 else 0,
                      bowl_runs=20 if 0<i<6 else 0))
    fixtures=[dict(id=1,status="completed",date="2026-12-03",simulated=False)]
    matches=[dict(fixture_id=1,players=players)]
    now=datetime(2026,12,9,tzinfo=timezone.utc)
    facts=E.weekly_candidates(matches,fixtures,now,roles=roles)
    assert sum(x.startswith("Editorial XI:") for x in facts)==11
    facts=E.weekly_candidates(matches,fixtures,now,roles=[])
    assert not any(x.startswith("Editorial XI:") for x in facts)


def test_public_access_across_groups_and_private_owner(tmp_path,monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from database import Base
    from models import Tournament,TournamentTeam,LeagueSeries,LeagueSeason,TournamentMatch
    from services import admin_ids
    from datetime import datetime
    monkeypatch.setattr(admin_ids,"is_bot_admin",lambda actor:actor==99)
    engine=create_engine("sqlite:///"+str(tmp_path/"ai-access.db"))
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        public=Tournament(name="Public Season",kind="challenge",status="active",is_active=True,announce_chat_id=-100)
        private=Tournament(name="Unpublished",kind="letsplay",status="active",is_active=True,announce_chat_id=-200)
        series=LeagueSeries(name="Published Series",is_active=True)
        db.add_all([public,private,series]);db.flush()
        db.add(LeagueSeason(series_id=series.id,season_no=1,tournament_id=public.id))
        a=TournamentTeam(tournament_id=public.id,name="A",owner_tg_id=1)
        b=TournamentTeam(tournament_id=public.id,name="B",owner_tg_id=2)
        c=TournamentTeam(tournament_id=private.id,name="C",user_tg_id=3)
        d=TournamentTeam(tournament_id=private.id,name="D",user_tg_id=4)
        db.add_all([a,b,c,d]);db.flush()
        # Public mode works in any group for a published season.
        assert E.authorized(db,"press",public.id,5,-300,True)[0] is public
        assert E.authorized(db,"studio",public.id,5,5,False)[0] is public
        # The private competition must never be exposed to unrelated groups.
        assert E.authorized(db,"press",private.id,3,-300,True)==(None,None)
        assert E.authorized(db,"press",private.id,5,5,False)==(None,None)
        assert E.authorized(db,"press",private.id,3,3,False)[0] is private
        assert E.authorized(db,"press",private.id,99,99,False)[0] is private
        assert E.authorized(db,"press",private.id,5,-200,True)[0] is private
        assert E.authorized(db,"coach",public.id,1,-100,True,a.id)==(None,None)
        assert E.authorized(db,"coach",public.id,1,1,False,b.id)==(None,None)
        assert E.authorized(db,"coach",public.id,1,1,False,a.id)==(public,a)
        assert E.authorized(db,"admin",public.id,5,5,False)==(None,None)
        assert E.authorized(db,"admin",public.id,99,-100,True)==(None,None)
        # When both are accessible, the official group remains the default.
        assert E.resolve(db,"press",5,-200,True)==[(private,None)]
        assert E.resolve(db,"press",5,-300,True)==[(public,None)]
        db.add_all([
            TournamentMatch(tournament_id=public.id,team1_id=a.id,team2_id=b.id,match_no=1,stage="league",status="completed",completed_at=datetime(2026,12,8)),
            TournamentMatch(tournament_id=private.id,team1_id=c.id,team2_id=d.id,match_no=1,stage="league",status="completed",completed_at=datetime(2026,12,9))
        ]);db.flush()
        q="Create a fictional interview about the latest recorded match."
        assert E.latest_press_choice(db,[(public,None),(private,None)],q)==(private,None)
        assert E.latest_press_choice(db,[(public,None)],q)==(public,None)
        assert E.latest_press_choice(db,[(public,None),(private,None)],"fixture 1") is None
        # Publication revocation is respected on the next access recheck.
        series.is_active=False;db.flush()
        assert E.authorized(db,"press",public.id,5,-300,True)==(None,None)
    engine.dispose()
