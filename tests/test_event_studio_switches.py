"""Event Studio is switched on and off on the website."""
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import database
import models_events  # noqa: F401
from database import Base
from models_events import StudioSwitch
from services import event_studio as studio, event_studio_competition as play, event_studio_switches as switches


@pytest.fixture
def factory(tmp_path, monkeypatch):
    for key in switches.NAMES:
        monkeypatch.delenv(f"EVENT_STUDIO_{key}", raising=False)
    engine = create_engine(f"sqlite:///{tmp_path}/switches.db")
    Base.metadata.create_all(engine)
    made = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "get_session", made)
    monkeypatch.setattr(switches, "_cache", {"at": None, "saved": {}})
    yield made
    engine.dispose()


def _save(factory, *keys):
    with factory() as db:
        switches.save(db, set(keys), "op", datetime(2027, 1, 2))
        db.commit()
    switches.reload()


def test_the_website_wins_over_the_server_setting(factory, monkeypatch):
    monkeypatch.setenv("EVENT_STUDIO_T20", "1")
    assert switches.on("T20") and not switches.on("LIVE")      # nothing saved yet
    _save(factory, "PUBLISH", "LIVE")
    assert switches.on("LIVE") and not switches.on("T20")
    assert not studio.allowed("live", "T20")
    _save(factory, "PUBLISH", "LIVE", "T20")
    assert studio.allowed("live", "T20")
    with factory() as db:
        assert db.query(StudioSwitch).count() == len(switches.SWITCHES)


def test_another_process_sees_a_change_after_a_few_seconds(factory, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(switches, "monotonic", lambda: clock[0])
    assert not switches.on("LIVE")
    with factory() as db:
        switches.save(db, {"LIVE"}, "op", datetime(2027, 1, 2))
        db.commit()
    assert not switches.on("LIVE")
    clock[0] += switches.TTL
    assert switches.on("LIVE")


def test_a_database_outage_keeps_the_last_switches(factory, monkeypatch):
    from sqlalchemy.exc import OperationalError

    _save(factory, "LIVE")
    assert switches.on("LIVE")

    def broken():
        raise OperationalError("select", {}, Exception("down"))
    monkeypatch.setattr(database, "get_session", broken)
    switches.reload()
    assert switches.on("LIVE") and not switches.on("T20")


def test_players_and_operators_read_plain_names(factory):
    config = {**studio.defaults(), "kind": "live", "format": "T20"}
    config["competition"] = {**config["competition"], "modes": ["solo", "multi"]}
    _save(factory, "PUBLISH", "LIVE", "T20")
    assert play.mode_reason(config, "solo") is None
    assert play.mode_reason(config, "multi") == "Turned off: Play with friends."
    assert play.mode_reason({**config, "format": "ODI"}, "multi") == (
        "Turned off: ODI matches, Play with friends, Play with friends in ODI.")
    with pytest.raises(ValueError, match="Turned off: ODI matches. Open Settings"):
        studio.check_publication_rollout({**config, "format": "ODI"})


def test_the_settings_form_saves(factory, monkeypatch):
    import admin

    monkeypatch.setattr("services.event_studio_admin.get_session", factory)
    monkeypatch.setattr(admin, "get_session", factory)
    monkeypatch.setitem(admin.app.config, "TESTING", True)
    monkeypatch.setitem(admin.app.config, "WTF_CSRF_ENABLED", False)
    client = admin.app.test_client()
    client.post("/events/studio/settings", data={"on": ["LIVE"]})
    assert not switches.on("LIVE")                              # not signed in
    with client.session_transaction() as login:
        login["admin"] = True
    assert client.post("/events/studio/settings", data={"on": ["PUBLISH", "MULTIPLAYER", "NOT_A_SWITCH"]}).status_code == 302
    assert [row["key"] for row in switches.rows() if row["on"]] == ["PUBLISH", "MULTIPLAYER"]
    page = client.get("/events/studio").get_data(as_text=True)
    assert 'value="MULTIPLAYER" checked' in page and 'value="LIVE">' in page
