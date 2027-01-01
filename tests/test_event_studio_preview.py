"""The player preview shows the real screen and saves nothing."""
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import models_events
from database import Base
from models_events import StudioEvent
from services import event_studio as studio, event_studio_preview as preview
from tests.test_event_studio_rerun import NOW, _draft


@pytest.fixture
def db(tmp_path, monkeypatch):
    for key in ("PUBLISH", "T20", "LIVE", "MULTIPLAYER"):
        monkeypatch.setenv(f"EVENT_STUDIO_{key}", "1")
    # A file, read back through a second connection: a stray commit would show.
    engine = create_engine(f"sqlite:///{tmp_path}/studio.db")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


def _saved(db):
    with sessionmaker(bind=db.get_bind())() as other:
        events = other.execute(select(StudioEvent.id, StudioEvent.status, StudioEvent.draft_number,
                                      StudioEvent.published_number, StudioEvent.command_id, StudioEvent.opens_at)).all()
        sizes = {table.name: other.scalar(select(func.count()).select_from(table))
                 for table in Base.metadata.sorted_tables if table.name.startswith("studio_")}
        return [tuple(row) for row in events], sizes


def test_a_tournament_draft_shows_as_joinable_and_stays_a_draft(db):
    event = db.get(StudioEvent, _draft(db))
    db.commit()
    before = _saved(db)
    view = preview.build(db, event, NOW)
    page = view["page"]["competition"]
    assert (page["name"], page["joined"], page["registration_open"]) == ("Summer Cup", False, True)
    assert page["places"] == {"limit": 500, "left": 500, "full": False}
    assert page["command"] == "/event_summercup" and len(page["teams"]) == 4
    assert view["list"]["events"][0]["availability"] == "live"
    assert _saved(db) == before
    assert db.get(StudioEvent, event.id).status == "draft"
    assert preview.build(db, event, NOW)["page"] == view["page"]


def test_a_personal_campaign_uses_its_own_screen(db):
    event = db.get(StudioEvent, _draft(db))
    config = {**studio.revision(db, event).config, "objective_scope": "fixture", "tournament_objectives": [],
              "generation": {}}
    studio.save(db, event, event.draft_number, studio.generate(studio.normalize(config), "objectives", overwrite=True), "op")
    db.commit()
    before = _saved(db)
    page = preview.build(db, event, NOW)["page"]["event"]
    assert page["can_join"] and page["modes"] == ["tournament_team"] and page["places"]["left"] == 500
    assert _saved(db) == before


def test_a_draft_with_problems_is_refused_and_untouched(db):
    event = studio.create(db, "Blank", "blank", "op")
    db.commit()
    before = _saved(db)
    with pytest.raises(ValueError):
        preview.build(db, event, NOW)
    assert _saved(db) == before
    assert models_events.StudioAnnouncement.__tablename__ in before[1]
