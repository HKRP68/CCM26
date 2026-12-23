"""Regression coverage for the conservative restore policy."""
import json
from datetime import datetime, timedelta
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
import pytest
from services import blackbox_restore as restore
from services.match_black_box import capture

@pytest.fixture
def db(tmp_path):
    from models import Base
    engine=create_engine(f"sqlite:///{tmp_path/'restore.sqlite'}")
    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()

def test_missing_checkpoint_refuses_restore(db):
    from models import User, Tournament, Match
    with Session(db) as session:
        a,b=User(telegram_id=101),User(telegram_id=102)
        tour=Tournament(name="Cup",status="active")
        session.add_all([a,b,tour]);session.flush()
        m=Match(user1_id=a.id,user2_id=b.id,tournament_id=tour.id,status="paused",chat_id=-100)
        session.add(m);session.flush()
        with pytest.raises(restore.RestoreError,match="No Black Box"):
            restore._validate(session,m.id)

def test_existing_settlement_blocks_restore(db):
    from models import User,Tournament,Match,MatchRewardSettlement
    with Session(db) as session:
        a,b=User(telegram_id=101),User(telegram_id=102)
        tour=Tournament(name="Cup",status="active")
        session.add_all([a,b,tour]);session.flush()
        m=Match(user1_id=a.id,user2_id=b.id,tournament_id=tour.id,status="paused",chat_id=-100)
        session.add(m);session.flush()
        session.add(MatchRewardSettlement(match_id=m.id));session.flush()
        with pytest.raises(restore.RestoreError,match="settlement"):
            restore._validate(session,m.id)

def test_restore_never_replaces_live_state(db):
    from models import User,Tournament,Match,MatchState
    with Session(db) as session:
        a,b=User(telegram_id=101),User(telegram_id=102)
        tour=Tournament(name="Cup",status="active")
        session.add_all([a,b,tour]);session.flush()
        m=Match(user1_id=a.id,user2_id=b.id,tournament_id=tour.id,status="active",chat_id=-100)
        session.add(m);session.flush()
        session.add(MatchState(match_id=m.id,state_json="{}",next_action="PICK_CIPL_BOWLER"));session.flush()
        with pytest.raises(restore.RestoreError,match="live state"):
            restore._validate(session,m.id)


@pytest.mark.parametrize("action,bowler", [
    ("PICK_CIPL_BOWLER", None),
    # ISPL's own turns can be the one a match stopped on.
    ("PICK_F50_OVER", None),
    ("PICK_TAPE_OVER", {"roster_id": 2}),
])
def test_prepare_preserves_original_fixture_and_telemetry(db, monkeypatch, action, bowler):
    from database import get_session
    import database
    from sqlalchemy.orm import sessionmaker
    from models import User,Tournament,TournamentTeam,TournamentMatch,Match,SavedMatch,MatchBlackBoxCheckpoint,AdminLog
    sessions=sessionmaker(bind=db,autoflush=False)
    monkeypatch.setattr(database,"get_session",sessions)
    with sessions() as session:
        a,b=User(telegram_id=101),User(telegram_id=102)
        tour=Tournament(name="Cup",status="active")
        session.add_all([a,b,tour]);session.flush()
        ta=TournamentTeam(tournament_id=tour.id,user_tg_id=101,name="A")
        tb=TournamentTeam(tournament_id=tour.id,user_tg_id=102,name="B")
        session.add_all([ta,tb]);session.flush()
        m=Match(user1_id=a.id,user2_id=b.id,tournament_id=tour.id,status="paused",chat_id=-100)
        fx=TournamentMatch(tournament_id=tour.id,team1_id=ta.id,team2_id=tb.id,status="scheduled",match_no=93)
        session.add_all([m,fx]);session.flush()
        mid,tid,fxid=m.id,tour.id,fx.id
        events=[{"seq":1,"innings":1,"team_runs":1,"legal":True}]
        state=dict(mode="cipl_approach",match_id=mid,tournament_id=tid,reserved_fixture_id=fxid,
                   chat_id=-100,innings=1,bat_team_id=a.id,bowl_team_id=b.id,
                   bat_user_tg=101,bowl_user_tg=102,bat_team_name="A",bowl_team_name="B",
                   tournament_tteam_by_user={str(a.id):ta.id,str(b.id):tb.id},
                   bat_xi=[{"roster_id":1}],bowl_xi=[{"roster_id":2}],batting_order=[{"roster_id":1}],
                   bat_stats={},bowl_stats={},striker_idx=0,non_striker_idx=0,
                   current_over=2,current_ball=0,total_runs=1,total_wickets=0,
                   overs=20,_na=action,current_bowler=bowler,record_deliveries=events)
        capture(session,mid,json.dumps(state),1)
        session.commit()
    assert restore.resolve_fixture(tid,93)==mid
    preview=restore.preview(mid)
    with pytest.raises(restore.RestoreError,match="changed"):
        restore.prepare(mid,"wrong",101)
    saved=restore.prepare(mid,preview["digest"],101)
    assert saved["match_id"]==mid and saved["next_action"]==action
    assert json.loads(saved["state_json"])["record_deliveries"]==events
    with sessions() as session:
        assert session.get(TournamentMatch,fxid).match_id==mid
        assert session.get(TournamentMatch,fxid).status=="live"
        assert session.query(MatchBlackBoxCheckpoint).filter_by(match_id=mid).count()==1
        assert session.query(AdminLog).filter_by(action="blackbox_restore",target_id=mid).count()==1
    with pytest.raises(restore.RestoreError,match="resumable save"):
        restore.prepare(mid,preview["digest"],101)
