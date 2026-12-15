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



def test_all_conditions_are_valid_and_tactics_differ():
    for key in D.CONDITIONS:
        challenge = dict(version=D.RULES_VERSION, key=key)
        for approach in D.APPROACHES:
            weights = D.weights_for(approach, challenge)
            assert sum(weights) == 100 and min(weights) > 0
        rows = D.tactical_preview(challenge)
        assert len(rows) == 4
        assert all(0 < r["expected"] < 36 and 0 < r["early_pct"] < 100 for r in rows)
    swing = dict(version=D.RULES_VERSION, key="swing")
    assert D.weights_for("anchor", swing)[-1] < D.weights_for("destruction", swing)[-1]


def test_daily_condition_and_xp_are_stable_across_retries():
    engine = create_engine("sqlite://")
    Attempt.__table__.create(engine)
    now = datetime(2026, 12, 16, 10, tzinfo=timezone.utc)
    with Session(engine) as s:
        challenge = D.daily_challenge(s, now=now)
        a, fresh = D.official_attempt(s, 1, -100, "A", now=now)
        assert fresh and a["challenge"] == challenge
        b, fresh = D.official_attempt(s, 2, -200, "B", "anchor", now=now)
        assert fresh and b["challenge"] == challenge
        replay, fresh = D.official_attempt(s, 1, -200, "A", "destruction", now=now)
        assert not fresh and replay == a
        expected = 10 + a["runs"] + 2*a["sixes"] + a["fours"]
        assert a["xp"] == expected == D.career(s, 1, now=now)["xp"]
        practice = D.simulate("anchor", challenge=challenge)
        assert D.training_feedback(practice, "anchor", challenge)
        assert D.career(s, 1, now=now)["xp"] == expected
        assert s.query(Attempt).count() == 2


def test_legacy_day_keeps_classic_rules_and_retroactive_xp():
    engine = create_engine("sqlite://")
    Attempt.__table__.create(engine)
    now = datetime(2026, 12, 15, 10, tzinfo=timezone.utc)
    with Session(engine) as s:
        s.add(Attempt(tg_id=1, day=D.day_key(now), chat_id=-100, name="A",
                      approach="balanced", rules_version=1, created_at=int(now.timestamp()),
                      runs=6, balls=6, wickets=0, sixes=1, fours=0,
                      deliveries_json='["6","0","0","0","0","0"]'))
        s.commit()
        assert D.daily_challenge(s, now=now)["version"] == 1
        a, fresh = D.official_attempt(s, 2, -200, "B", now=now)
        assert fresh and a["challenge"]["version"] == 1
        assert D.career(s, 1, now=now)["xp"] == 18
        assert D.daily_challenge(s, now=now+timedelta(days=1))["version"] == D.RULES_VERSION
