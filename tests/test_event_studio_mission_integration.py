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


def test_undefeated_is_paid_once_the_playoffs_go_ahead_without_the_team(sessions, monkeypatch):
    with sessions() as db:
        config = _seed(db, 3)
        config.update(mode=["tournament_team"], generation={}, rewards={},
                      event_missions=[{"id":"clean","key":"undefeated","target":1,"reward":{"coins":50}}])
        config["schedule"]["playoffs"] = "top2"
        config = studio.generate(studio.normalize(config), "schedule")
        event = _publish(db, config)
        user = db.scalar(select(User).order_by(User.id))
        entry = _join(db, event, user)
        published = studio.revision(db, event, published=True).config
        monkeypatch.setattr(cricket, "objectives", lambda *args: {"stars":0,"objectives":[]})
        monkeypatch.setattr(play.progress, "contribution", lambda *args: [])
        monkeypatch.setattr(match_recorder, "capture_event", lambda *args, **kwargs: None)
        games = db.scalars(select(StudioGame).filter_by(enrollment_id=entry.id)).all()
        final = next(game for game in games if game.home is None)

        def paid():
            return db.scalars(select(StudioEntitlement.source).filter_by(enrollment_id=entry.id)).all()

        # Both of the team's matches are tied, so it is unbeaten when the league ends.
        for game in games:
            if game is not final:
                winner = None if entry.team_key in (game.home, game.away) else "team-1"
                monkeypatch.setattr(cricket, "match_result", lambda state, winner=winner: (winner, {"innings":[]}))
                game.state, game.tier = {}, "free"
                play._finish(db, game, entry, published, "completed", NOW)
        db.commit()
        assert paid() == []
        event.status = "live"
        monkeypatch.setattr(play, "_resolve", lambda *args: ("team-1", "team-2"))
        monkeypatch.setattr(cricket, "advance", lambda *args: None)
        for _ in range(2):
            play.run_due(db, final.id, final.opens_at.replace(year=2027))
            db.commit()
        assert paid() == ["mission:clean"]
