"""Running a published event again on new dates."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import models_events  # noqa: F401
from database import Base
from models_events import StudioEvent
from services import event_studio as studio, event_studio_rerun as rerun, event_studio_schedule as schedule
from tests.test_event_studio_wizard_browser import _draft

NOW = datetime(2026, 11, 20, 6)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


def _published(db, **changes):
    event = db.get(StudioEvent, _draft(db))
    config = {**studio.revision(db, event).config, **changes}
    studio.save(db, event, event.draft_number, config, "op")
    config = studio.revision(db, event).config
    studio._publish_revision(db, event, {**config, "snapshot": {}},
                             schedule.utc_instant(config["opens_at"], config["timezone"]),
                             schedule.utc_instant(config["closes_at"], config["timezone"]), "op", NOW)
    db.commit()
    return event


def test_every_match_moves_with_the_start_and_the_draft_is_ready(db):
    source = _published(db)
    old = studio.revision(db, source).config
    event = rerun.run_again(db, source, "Summer Cup 2", "2027-03-02T09:00", "op", NOW)
    db.commit()
    new = studio.revision(db, event).config
    assert (event.status, event.slug, event.published_number) == ("draft", "summer-cup-2", None)
    assert (new["opens_at"], new["closes_at"]) == ("2027-03-02T09:00", "2027-03-25T07:00")
    move = timedelta(days=91)
    for before, after in zip(old["fixtures"], new["fixtures"], strict=True):
        assert before["key"] == after["key"]
        for key in ("opens_at", "deadline"):
            assert schedule.utc_instant(after[key], "UTC") - schedule.utc_instant(before[key], "UTC") == move
    assert studio.stale(new) == [] and "schedule" in new["generation"]
    assert studio.publish_problems(db, new, NOW) == [] or all(
        row["step"] == "publish" for row in studio.publish_problems(db, new, NOW))
    # The first event is as it was.
    assert studio.revision(db, source).config == old


def test_a_match_keeps_its_time_of_day_over_a_clock_change(db):
    source = _published(db, timezone="Europe/London")
    event = rerun.run_again(db, source, "Cup", "2027-03-24T09:00", "op", NOW)
    new, old = studio.revision(db, event).config, studio.revision(db, source).config
    clock = [rerun._wall(row["opens_at"], "Europe/London").time() for row in new["fixtures"]]
    assert clock == [rerun._wall(row["opens_at"], "Europe/London").time() for row in old["fixtures"]]
    assert new["closes_at"] == "2027-04-16T07:00"


def test_past_days_without_matches_are_dropped_and_the_edition_chain_moves_on(db):
    source = _published(db)
    config = dict(studio.revision(db, source).config)
    config["schedule"] = {**config["schedule"], "blackouts": ["2026-12-25", "2027-03-10"]}
    studio.revision(db, source).config = config
    event = rerun.run_again(db, source, "Cup", "2027-03-02T09:00", "op", NOW)
    assert studio.revision(db, event).config["schedule"]["blackouts"] == ["2027-03-10"]


def test_it_refuses_a_past_start_and_a_draft(db):
    source = _published(db)
    for start in ("2026-11-01T09:00", "", "soon", "2027-03-02T09:00+00:00"):
        with pytest.raises(ValueError, match="start"):
            rerun.run_again(db, source, "Cup", start, "op", NOW)
    draft = studio.create(db, "Draft", "draft-x", "op")
    with pytest.raises(ValueError, match="published"):
        rerun.run_again(db, draft, "Cup", "2027-03-02T09:00", "op", NOW)


def test_the_form_offers_a_name_and_a_start_that_is_ahead(db):
    source = _published(db)
    config = studio.revision(db, source).config
    offer = rerun.suggestion(source, config, NOW)
    assert offer["name"] == "Summer Cup 2" and rerun.next_name("Cup 9") == "Cup 10"
    start = datetime.fromisoformat(offer["start"])
    assert start.weekday() == datetime(2026, 12, 1).weekday() and start.hour == 9
    assert start >= datetime(2026, 12, 24)
    first = rerun.run_again(db, source, "Summer Cup", offer["start"], "op", NOW)
    assert first.slug == "summer-cup-2"  # The same name is fine, the link is not shared.
