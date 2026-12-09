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
