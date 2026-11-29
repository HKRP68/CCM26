"""Paid entry and membership gating charge once, atomically, and refuse cleanly."""

import os
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from database import Base
from models import ActivityLog, Player, User
from models_events import StudioEnrollment
from services import event_studio as studio, event_studio_entry as entry, event_studio_play as play

NOW = datetime(2026, 12, 1, 6)


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / f'entry-{uuid4().hex}.db'}")
    Base.metadata.create_all(engine)
    for flag in ("PUBLISH", "T20", "ODI", "LIVE", "MOMENTS", "BOSSES", "HARD_PLUS"):
        monkeypatch.setenv("EVENT_STUDIO_" + flag, "1")
    factory = sessionmaker(bind=engine, autoflush=False)
    yield factory
    engine.dispose()


def _seed(db, *, fee=None, membership="", coins=0, gems=0, tier=None):
    config = studio.defaults()
    config.update(kind="live", opens_at="2026-12-01T09:00", closes_at="2026-12-24T07:00",
                  mode=list(studio.TRACKS), max_users=4,
                  budget={"coins": 100_000, "gems": 10_000, "quest_points": 10_000},
                  teams=[{"key": f"team-{n}", "name": f"Team {n}", "players": []} for n in range(2)])
    config["schedule"].update(legs=1, playoffs="none")
    config["entry"] = {"coins": 0, "gems": 0, "membership": membership, **(fee or {})}
    db.add(User(telegram_id=5000, total_coins=coins, total_gems=gems, quest_points=0,
                subscription_tier=tier,
                subscription_expires_at=datetime(2027, 1, 1) if tier else None))
    for team in config["teams"]:
        for index in range(11):
            role = "Wicketkeeper" if index == 0 else "Batsman" if index < 6 else "Bowler"
            card = Player(name=f'{team["name"]} P{index}', category=role, country="India",
                          bowl_style="Fast", bat_hand="Right", bowl_hand="Right", rating=75,
                          bat_rating=76 if index < 6 else 45, bowl_rating=80 if index >= 6 else 35)
            db.add(card)
            db.flush()
            team["players"].append(card.id)
    built = studio.generate(studio.normalize(config), "all")
    event = studio.create(db, "Paid Cup", f"paid-cup-{uuid4().hex[:8]}", "operator", built)
    studio.publish(db, event, 1, "operator", NOW)
    db.commit()
    return event, db.scalar(select(User))


def test_a_free_event_charges_nothing_and_keeps_the_wallet(sessions):
    with sessions() as db:
        event, user = _seed(db, coins=1000)
        play.join(db, user, event.id, "team-0", "tournament_team", NOW)
        db.commit()
        assert user.total_coins == 1000
        assert db.scalar(select(func.count(ActivityLog.id)).filter_by(action="event_entry_fee")) == 0


def test_an_entry_fee_is_charged_once_and_receipted(sessions):
    with sessions() as db:
        event, user = _seed(db, fee={"coins": 400, "gems": 2}, coins=1000, gems=5)
        play.join(db, user, event.id, "team-0", "tournament_team", NOW)
        db.commit()
        assert (user.total_coins, user.total_gems) == (600, 3)
        receipt = db.scalar(select(ActivityLog).filter_by(action="event_entry_fee"))
        assert (receipt.coins_change, receipt.gems_change) == (-400, -2)
        # Joining again returns the existing entry rather than charging a second time.
        play.join(db, user, event.id, "team-0", "tournament_team", NOW)
        db.commit()
        assert (user.total_coins, user.total_gems) == (600, 3)
        assert db.scalar(select(func.count(ActivityLog.id)).filter_by(action="event_entry_fee")) == 1


def test_a_wallet_short_of_the_fee_pays_nothing_and_gets_no_entry(sessions):
    with sessions() as db:
        event, user = _seed(db, fee={"coins": 400, "gems": 9}, coins=1000, gems=5)
        with pytest.raises(ValueError, match="enough"):
            play.join(db, user, event.id, "team-0", "tournament_team", NOW)
        db.rollback()
        assert (user.total_coins, user.total_gems) == (1000, 5)
        assert db.scalar(select(func.count(StudioEnrollment.id))) == 0


def test_a_membership_requirement_admits_only_that_tier_and_above(sessions):
    with sessions() as db:
        event, user = _seed(db, membership="platinum", tier="silver")
        with pytest.raises(ValueError, match="Platinum|platinum"):
            play.join(db, user, event.id, "team-0", "tournament_team", NOW)
        db.rollback()
        assert db.scalar(select(func.count(StudioEnrollment.id))) == 0
        user.subscription_tier = "diamond"
        db.commit()
        play.join(db, user, event.id, "team-0", "tournament_team", NOW)
        db.commit()
        assert db.scalar(select(func.count(StudioEnrollment.id))) == 1


def test_an_expired_subscription_does_not_admit(sessions):
    with sessions() as db:
        event, user = _seed(db, membership="diamond", tier="diamond")
        user.subscription_expires_at = datetime(2020, 1, 1)
        db.commit()
        with pytest.raises(ValueError, match="members"):
            play.join(db, user, event.id, "team-0", "tournament_team", NOW)


def test_the_requirement_reads_back_for_the_event_browser(sessions):
    config = studio.defaults()
    config["entry"] = {"coins": 1500, "gems": 0, "membership": "diamond"}
    assert entry.paid(config)
    assert "1,500 coins" in entry.describe(config)
    assert "Diamond" in entry.describe(config)
    assert entry.describe(studio.defaults()) == ""


def test_telegram_own_roster_review_and_payment_use_the_published_campaign(sessions, monkeypatch):
    from handlers import event_competitions as chat
    from models import UserRoster
    from models_events import StudioCompetition, StudioEvent, StudioTelegramTutorial

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return NOW

    monkeypatch.setattr(chat, "get_session", sessions)
    monkeypatch.setattr(chat, "datetime", Clock)
    with sessions() as db:
        event, user = _seed(db, fee={"coins": 400, "gems": 2}, coins=1000, gems=5)
        tg, uid, event_id, status = user.telegram_id, user.id, event.id, event.status
        cards = db.scalars(select(Player).where(Player.name.like("Team 0 %")).order_by(Player.id)).all()
        for position, card in enumerate(cards, 1):
            db.add(UserRoster(user_id=uid, player_id=card.id, order_position=position))
        db.commit()

    def invoke(parts):
        return chat._dispatch(tg, tg, True, parts, {})

    def button(panel, label):
        return next(item.callback_data.split(":")[1:] for row in panel[1] for item in row if item.text == label)

    def tap(panel, label):
        return invoke(button(panel, label))

    browser = invoke(["browser", str(tg), "0"])
    assert "1/1" in browser[0]
    tutorial = tap(browser, "Join Event")
    tutorial = tap(tutorial, "Next")
    tutorial = tap(tutorial, "Back")
    assert "1/3" in tutorial[0]
    modes = tap(tutorial, "Skip")
    franchise = tap(modes, "Own Roster")
    assert "replace Team 0" in franchise[0]
    selected = tap(franchise, "Select Team")
    assert "Average squad rating" in tap(selected, "View Squad")[0]
    review = tap(selected, "Confirm Team")
    assert "400 coins and 2 gems" in review[0]
    assert "Hard++" in review[0]
    assert "Confirm Team" in [item.text for row in tap(review, "Back")[1] for item in row]
    confirmation = button(review, "Confirm & Pay")
    with sessions() as db:
        assert db.get(StudioTelegramTutorial, uid) is not None
        assert db.scalar(select(func.count(StudioEnrollment.id))) == 0
        assert db.scalar(select(func.count(StudioCompetition.id))) == 0
        assert db.get(User, uid).total_coins == 1000
        db.get(StudioEvent, event_id).status = "paused"
        db.commit()
    with pytest.raises(ValueError, match="closed"):
        invoke(confirmation)
    with sessions() as db:
        assert db.get(User, uid).total_coins == 1000
        db.get(StudioEvent, event_id).status = status
        db.commit()
    with pytest.raises(ValueError, match="terms changed"):
        invoke([*confirmation[:-1], "stale"])
    assert "Welcome, Team 0" in invoke(confirmation)[0]
    invoke(confirmation)
    with sessions() as db:
        manager = db.get(User, uid)
        assert (manager.total_coins, manager.total_gems) == (600, 3)
        enrollment = db.scalar(select(StudioEnrollment))
        assert enrollment.mode == "own_roster"
        assert len(enrollment.roster) == 11
    returned = invoke(["browser", str(tg), "0"])
    assert "Join Event" not in [item.text for row in returned[1] for item in row]
    assert "Continue Event" in [item.text for row in returned[1] for item in row]
