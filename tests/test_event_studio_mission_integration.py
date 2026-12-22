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


def test_undefeated_entitlement_waits_for_nonpersonal_playoff_resolution(sessions, monkeypatch):
    from datetime import timedelta
    from models_events import StudioResult
    with sessions() as db:
        config = _seed(db, count=4)
        config["schedule"]["playoffs"] = "top4"
        config["event_missions"] = [{"id":"unbeaten","key":"undefeated","target":1,"reward":{"coins":99}}]
        event = _publish(db, studio.generate(studio.normalize(config), "all"))
        user = db.scalar(select(User).order_by(User.id))
        entry = _join(db, event, user)
        published = studio.revision(db, event, published=True).config
        games = db.scalars(select(StudioGame).filter_by(enrollment_id=entry.id)).all()
        locked = [game for game in games if game.status == "locked"]
        assert locked
        # Model completed league fixtures and resolved nonpersonal bracket games,
        # leaving one final slot unresolved.
        for game in games:
            if game in locked:
                continue
            game.status = "completed"
            game.tier = "free"
            winner = entry.team_key if entry.team_key in (game.home,game.away) else game.home
            db.add(StudioResult(game_id=game.id, kind="completed", winner=winner, detail={}, recorded_at=NOW))
        for game in locked[:-1]:
            game.home,game.away = "team-1","team-2"
            game.status = "completed"
            game.tier = "free"
            db.add(StudioResult(game_id=game.id, kind="completed", winner="team-1", detail={}, recorded_at=NOW))
        db.flush()
        expires = event.closes_at + timedelta(days=published["claim_days"])
        play._entitle_missions(db, entry, published, expires)
        db.flush()
        assert not db.scalars(select(StudioEntitlement)).all()
        final = locked[-1]
        monkeypatch.setattr(play, "_resolve", lambda *args: ("team-1","team-2"))
        # Resolve the fixture through the real worker without simulating its deliveries.
        monkeypatch.setattr(cricket, "build_state", lambda *args, **kwargs: {})
        play.run_due(db, final.id, final.due_at + timedelta(seconds=1), over_budget=0)
        db.flush()
        rewards = db.scalars(select(StudioEntitlement)).all()
        assert [x.source for x in rewards] == ["mission:unbeaten"]
        play._entitle_missions(db, entry, published, expires)
        db.flush()
        assert len(db.scalars(select(StudioEntitlement)).all()) == 1
