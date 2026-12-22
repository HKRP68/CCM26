"""Integration with official fixture finalization and the existing wallet ledger."""
from sqlalchemy import select

from models import User
from models_events import StudioEntitlement, StudioGame
from services import event_studio as studio, event_studio_cricket as cricket, event_studio_play as play
from services import match_recorder
from tests.test_event_studio import sessions, _seed, _publish, _join, NOW, CLOCK


def test_campaign_mission_wallet_once(sessions, monkeypatch):
    with sessions() as db:
        config = _seed(db)
        config.update(mode=["tournament_team"], generation={}, rewards={},
                      event_missions=[{"id":"test-win","key":"win_streak","target":1,"reward":{"coins":99}}])
        event = _publish(db, studio.normalize(config))
        user = db.scalar(select(User).order_by(User.id))
        entry = _join(db, event, user)
        game_id = db.scalar(select(StudioGame.id).filter_by(enrollment_id=entry.id))
        game = play.start_fixture(db, user, game_id, None, CLOCK)
        published = studio.revision(db, event, published=True).config
        monkeypatch.setattr(cricket, "match_result", lambda state: (entry.team_key, {"innings":[]}))
        monkeypatch.setattr(cricket, "objectives", lambda *args: {"stars":3,"objectives":[]})
        monkeypatch.setattr(play.progress, "contribution", lambda *args: [])
        monkeypatch.setattr(match_recorder, "capture_event", lambda *args, **kwargs: None)
        play._finish(db, game, entry, published, "completed", NOW)
        db.flush()
        play._finish(db, game, entry, published, "completed", NOW)
        db.commit()
        assert play.detail(db, user, event.id, NOW)["event_missions"][0]["met"]
        entitlements = db.scalars(select(StudioEntitlement).where(StudioEntitlement.enrollment_id == entry.id)).all()
        assert [x.source for x in entitlements] == ["mission:test-win"]
        play.claim(db, user, event.id, None, NOW)
        db.commit()
        play.claim(db, user, event.id, None, NOW)
        db.commit()
        assert user.total_coins == 99
