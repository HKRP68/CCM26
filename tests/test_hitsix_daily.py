"""Phase 1 contract: UTC global claim, retry safety, isolated practice."""
from datetime import datetime, timezone, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from models_hitsix import HitSixDailyAttempt as Attempt
from services import hitsix_daily as D


def test_daily_attempt_global_and_utc_rollover():
    engine = create_engine("sqlite://")
    Attempt.__table__.create(engine)
    now = datetime(2026, 12, 15, 23, 59, tzinfo=timezone.utc)
    with Session(engine) as s:
        first, fresh = D.official_attempt(s, 1, -100, "A", now=now)
        assert fresh
        replay, fresh = D.official_attempt(s, 1, -200, "A", "destruction", now=now)
        assert not fresh and replay == first
        assert D.career(s, 1, now=now)["runs"] == first["runs"]
        assert D.daily_top(s, -200, now=now) == []
        assert len(D.daily_top(s, -100, now=now)) == 1
        second, fresh = D.official_attempt(s, 1, -200, "A", now=now+timedelta(minutes=1))
        assert fresh and second["day"] != first["day"]
        assert D.career(s, 1, now=now+timedelta(minutes=1))["streak"] == 2
        assert s.query(Attempt).count() == 2
        D.simulate("anchor")
        assert s.query(Attempt).count() == 2


def test_two_wickets_end_over():
    class Wickets:
        def choices(self, *args, **kwargs):
            return ["W"]
    result = D.simulate("balanced", Wickets())
    assert result["deliveries"] == ["W", "W"]
    assert result["balls"] == 2 and result["runs"] == 0


def test_six_sixes():
    class Sixes:
        def choices(self, *args, **kwargs):
            return ["6"]
    result = D.simulate("destruction", Sixes())
    assert result["runs"] == 36 and result["balls"] == 6 and result["sixes"] == 6


def test_daily_enabled_by_default(monkeypatch):
    from handlers import hitsix
    monkeypatch.delenv("HITSIX_DAILY_ENABLED", raising=False)
    assert hitsix._enabled()
    monkeypatch.setenv("HITSIX_DAILY_ENABLED", "0")
    assert not hitsix._enabled()
