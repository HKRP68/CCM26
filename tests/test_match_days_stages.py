"""Match days across the stages of a Tournament Studio tournament."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from services import league_schedule_service as lss
from services import match_days as md
from services import tournament_studio as studio
from tests.test_tournament_studio import result, setup_tour


@pytest.fixture
def session(tmp_path):
    from models import Base
    engine = create_engine(f"sqlite:///{tmp_path / 'days.sqlite'}")
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False) as opened:
        yield opened
    engine.dispose()


def go_to(session, tour, day_no):
    now = datetime.utcnow()
    rows = md.days(session, tour)
    by = now - timedelta(hours=1) - next(d for d in rows if d.day_no == day_no).opens_at
    for d in rows:
        d.opens_at += by
        d.closes_at += by
    md._restamp(session, tour, rows, now)
    session.flush()


def test_the_calendar_goes_on_from_stage_to_stage(session):
    from models import TournamentMatch as Match
    plan = studio.preset()
    plan[1]["automatic"] = plan[2]["automatic"] = True
    tour = setup_tour(session, plan=plan)
    studio.publish(session, tour.id, 1)
    now = datetime.utcnow()
    md.configure(session, tour, now + timedelta(hours=1), now=now)
    league = len(md.days(session, tour))
    assert not md.fixtures(session, tour, Match.match_day.is_(None))

    day_no, kinds = 1, []
    while True:
        go_to(session, tour, day_no)
        today = md.fixtures(session, tour, Match.match_day == day_no)
        assert today
        for fx in today:
            assert lss.fixture_in_open_round(session, fx), (day_no, fx.stage, fx.round_no)
        later = md.fixtures(session, tour, Match.match_day > day_no)
        assert not any(lss.fixture_in_open_round(session, fx) for fx in later)
        assert f"Day {day_no} of" in md.banner(session, tour)
        kinds.append(session.get(md.Day, (tour.id, day_no)).kind)
        for fx in today:
            result(session, fx)
        assert md.enabled(tour)
        md.sync(session, tour)
        if tour.status == "completed" or not md.fixtures(session, tour, Match.status != "completed"):
            break
        day_no += 1
    # Fifteen teams twice round, eight teams once round, then four playoffs.
    assert league == 15
    assert kinds == ["play"] * 19 + ["playoff"] * 4


def test_leaving_the_calendar_and_coming_back(session):
    from models import TournamentMatch as Match
    plan = studio.preset()
    plan[1]["automatic"] = plan[2]["automatic"] = True
    tour = setup_tour(session, plan=plan)
    studio.publish(session, tour.id, 1)
    now = datetime.utcnow()
    md.configure(session, tour, now + timedelta(hours=1), now=now)
    before = md.days(session, tour)[0].opens_at
    lss.configure_release(session, tour, "batch", 2)
    assert not md.days(session, tour) and not md.fixtures(session, tour, Match.opens_at.isnot(None))
    md.configure(session, tour, before, now=now)
    assert md.days(session, tour)[0].opens_at == before
