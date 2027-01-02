"""Real Series: a league and a real schedule become a playable event."""
from datetime import datetime, timedelta
import json

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import models_events  # noqa: F401
from database import Base
from models import User
from models_events import StudioAudit, StudioEvent, StudioFixture, StudioParticipant
from services import event_studio as studio, event_studio_competition as play, event_studio_series as series
from services.event_studio_schedule import utc_instant
from tests.test_event_studio_wizard_browser import _draft

NOW = datetime(2027, 1, 2, 6)


@pytest.fixture
def db(monkeypatch):
    for key in ("PUBLISH", "T20", "ODI", "LIVE", "MULTIPLAYER"):
        monkeypatch.setenv(f"EVENT_STUDIO_{key}", "1")
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


def _league(db):
    """What a Challenge League gives: four teams with squads."""
    config = studio.revision(db, db.get(StudioEvent, _draft(db))).config
    names = ("India", "Australia", "England", "Pakistan")
    teams = [{**team, "name": name, "short_name": name[:3].upper()} for team, name in zip(config["teams"], names)]
    return {"teams": teams, "home_country": "", "min_overseas": 0, "max_overseas": 11}


def _three_matches(**first):
    return [{"date": "2027-02-10", "time": "19:30", "home": "India", "away": "Australia", "stadium": "Wankhede Stadium", **first},
            {"date": "2027-02-12", "time": "19:30", "home": "AUS", "away": "ind", "stadium": "Little Village Ground"},
            {"date": "2027-02-15", "time": "7:30 PM", "home": "India", "away": "Australia", "stadium": "Eden Gardens"}]


def _make(db, rows, **more):
    return series.prepare(_league(db), json.dumps(rows), more.pop("fmt", "T20"), NOW, **more)


def _publish(db, config):
    event = studio.create(db, "Border Cup", "border-cup", "op", config)
    frozen, opens, closes, _ = studio.validate_publish(db, studio.revision(db, event).config, NOW)
    studio._publish_revision(db, event, frozen, opens, closes, "op", NOW)
    db.commit()
    return event


def _users(db, count):
    rows = [User(telegram_id=500 + n, first_name=f"Player {n}", needs_debut=False) for n in range(count)]
    db.add_all(rows)
    db.commit()
    return rows


def test_two_teams_and_dates_are_enough(db):
    config, rows, notes = _make(db, _three_matches())
    assert [team["name"] for team in config["teams"]] == ["India", "Australia"]
    assert [row["round"] for row in config["fixtures"]] == [1, 2, 3]
    assert [row["opens_at"] for row in config["fixtures"]] == [
        "2027-02-10T14:00:00+00:00", "2027-02-12T14:00:00+00:00", "2027-02-15T14:00:00+00:00"]
    # Open until half an hour before the next match, and the last one for two days.
    assert [row["deadline"][:16] for row in config["fixtures"]] == ["2027-02-12T13:30", "2027-02-15T13:30", "2027-02-17T14:00"]
    assert config["fixtures"][1]["venue"] == "Little Village Ground" and notes["unknown_stadiums"] == ["Little Village Ground"]
    assert config["fixtures"][0]["venue"].startswith("Wankhede")
    shown = series.summary(config, rows, notes)
    assert shown["matches"][0]["teams"] == "India v Australia" and shown["matches"][0]["opens"] == "Wed 10 Feb 2027, 19:30"
    assert studio.publish_problems(db, studio.normalize(config), NOW) == []


def test_many_teams_play_by_match_day_and_a_final_follows_the_table(db):
    rows = [{"Date": "10-02-2027", "Time": "15:30", "match": "India vs Australia", "Venue": "Eden Gardens"},
            {"Date": "10 Feb 2027", "Time": "19:30", "match": "England v Pakistan"},
            {"date": "2027-02-11T19:30", "team1": "India", "team2": "England"},
            {"date": "2027-02-11 15:30", "team1": "Australia", "team2": "Pakistan"},
            {"date": "2027-02-13", "home": "1st", "away": "4th", "name": "Semi-final 1"},
            {"date": "2027-02-14", "home": "2nd", "away": "3rd", "name": "Semi-final 2"},
            {"date": "2027-02-17", "home": "winner of semi-final 1", "away": "Winner of 6", "name": "Final"}]
    config, parsed, notes = _make(db, rows)
    assert [(row["round"], row["stage"]) for row in config["fixtures"]] == [
        (1, "league"), (1, "league"), (2, "league"), (2, "league"), (3, "playoff"), (4, "playoff"), (5, "playoff")]
    final = config["fixtures"][-1]
    assert (final["home"], final["away"]) == ("winner:match-5", "winner:match-6")
    assert series.summary(config, parsed, notes)["matches"][-1]["teams"] == "Winner of Semi-final 1 v Winner of Semi-final 2"
    assert studio.publish_problems(db, studio.normalize(config), NOW) == []


@pytest.mark.parametrize("change, message", [
    ({"home": "Indai"}, "Match 1: “Indai” is not a team in this league. The teams are India, Australia"),
    ({"date": "soon"}, "Match 1: “soon” is not a date"),
    ({"time": "late"}, "“late” is not a time"),
    ({"away": "India"}, "a team can not play itself"),
    ({"city": "Mumbai"}, "“city” is not a known field"),
    ({"winner": "England"}, "did not play this match"),
    ({"date": "2026-02-10"}, "too soon or already over"),
    ({"date": "2027-02-12", "time": "18:00"}, "Leave at least two hours"),
])
def test_a_mistake_is_named_in_plain_words(db, change, message):
    with pytest.raises(ValueError) as error:
        _make(db, _three_matches(**change))
    assert message in str(error.value)


@pytest.mark.parametrize("raw", ["", "{", "[]", "[1]", '{"matches": 4}', "[[1,2]]", '[{"date": []}]'])
def test_broken_json_is_refused(db, raw):
    with pytest.raises(ValueError):
        series.prepare(_league(db), raw, "T20", NOW)


def test_an_old_series_moves_to_new_dates_and_keeps_its_gaps(db):
    old = _three_matches(date="2024-02-10", winner="India")
    old[1].update(date="2024-02-12", winner="tie")
    old[2].update(date="2024-02-15")
    config, _, _ = _make(db, old, first_day="2027-03-01")
    assert [row["opens_at"][:16] for row in config["fixtures"]] == ["2027-03-01T14:00", "2027-03-03T14:00", "2027-03-06T14:00"]
    assert config["real_results"] == {"match-1": "team-0", "match-2": "tie"}


def test_play_solo_against_ai(db):
    event = _publish(db, _make(db, _three_matches())[0])
    user = _users(db, 1)[0]
    room = play.create(db, user, event.id, "solo", "team-1", NOW)
    db.commit()
    view = play.dashboard(db, user, event.id, NOW)
    assert room.status == "running" and len(view["fixtures"]) == 3
    assert not view["fixtures"][0]["can_start"]
    first_day = datetime(2027, 2, 10, 14, 1)
    assert play.dashboard(db, user, event.id, first_day)["fixtures"][0]["can_start"]


def test_a_friend_can_take_the_other_team_until_the_first_match(db):
    event = _publish(db, _make(db, _three_matches())[0])
    host, friend = _users(db, 2)
    start = datetime(2027, 2, 9)
    room = play.create(db, host, event.id, "multi", "team-0", start)
    db.commit()
    assert room.join_until == datetime(2027, 2, 10, 14)   # not one hour, but the first match
    invite = play.lobby(db, host, room.id, now=start)["invite"]
    later = start + timedelta(hours=20)
    view = play.change_lobby(db, friend, room.id, "claim", later, team="team-1", invite=invite)
    db.commit()
    assert view["status"] == "running" and view["ai_count"] == 0
    owners = set(db.scalars(select(StudioParticipant.user_id).filter_by(competition_id=room.id)))
    assert owners == {host.id, friend.id}


def test_a_lobby_waits_a_week_at_most_and_an_hour_at_least(db):
    event = _publish(db, _make(db, _three_matches())[0])
    config = studio.revision(db, event, published=True).config
    assert play._registration_until(event, config, NOW) == NOW + timedelta(days=7)
    near = datetime(2027, 2, 10, 13, 50)
    assert play._registration_until(event, config, near) == near + timedelta(hours=1)
    usual = {**config, "competition": {**config["competition"], "registration_minutes": 60}}
    assert play._registration_until(event, usual, NOW) == NOW + timedelta(hours=1)


def test_ai_takes_the_teams_nobody_wanted(db):
    rows = [{"date": "2027-02-10", "home": "India", "away": "Australia"}, {"date": "2027-02-11", "home": "England", "away": "India"}]
    event = _publish(db, _make(db, rows)[0])
    host = _users(db, 1)[0]
    room = play.create(db, host, event.id, "multi", "team-0", NOW)
    play.expire_lobby(db, room.id, room.join_until)
    db.commit()
    assert room.status == "running"
    assert db.query(StudioParticipant).filter_by(competition_id=room.id).count() == 3


def test_players_see_if_they_changed_history(db):
    event = _publish(db, _make(db, _three_matches(winner="India"))[0])
    user = _users(db, 1)[0]
    room = play.create(db, user, event.id, "solo", "team-1", NOW)
    db.flush()
    fixtures = {row.fixture_key: row for row in db.query(StudioFixture).filter_by(competition_id=room.id)}
    from models_events import StudioFixtureResult
    for key, winner in (("match-1", "team-1"), ("match-2", "team-0")):
        fixtures[key].status = "completed"
        db.add(StudioFixtureResult(fixture_id=fixtures[key].id, kind="completed", winner=winner, detail={"innings": []}, recorded_at=NOW))
    db.commit()
    config = studio.revision(db, event, published=True).config
    shown = [play._fixture_view(row, db.get(StudioFixtureResult, row.id), _entry(db, room), config, NOW, event, True)
             for row in fixtures.values()]
    told = series.history(config, config["real_results"], shown)
    assert (told["changed"], told["same"]) == (1, 0) and {"team": "India", "won": 1} in told["real"]
    assert shown[0]["real"] == "India won" and shown[0]["changed"] is True and "real" not in shown[1]

    series.save_results(db, event, {"match-1": "team-0", "match-2": "team-0", "match-3": ""}, "op", NOW)
    db.commit()
    from services.event_studio_operations import public_config
    results = public_config(db, event, config)["real_results"]
    told = series.history(config, results, shown)
    assert (told["changed"], told["same"]) == (1, 1)
    assert db.scalar(select(StudioAudit).filter_by(action="real_results")) is not None
    with pytest.raises(ValueError):
        series.save_results(db, event, {"match-1": "team-3"}, "op", NOW)
    with pytest.raises(ValueError):
        series.save_results(db, event, {"match-9": "tie"}, "op", NOW)
    assert studio.revision(db, event, published=True).config["real_results"] == {"match-1": "team-0"}


def _entry(db, room):
    return db.scalar(select(StudioParticipant).where(StudioParticipant.competition_id == room.id,
                                                     StudioParticipant.user_id.is_not(None)))


def test_the_champion_prize_and_odi(db):
    config, _, _ = _make(db, _three_matches(), fmt="ODI", prize=5000)
    assert config["awards"]["champion"] == {"free": {"coins": 5000}, "diamond": {"coins": 5000}}
    assert studio.publish_problems(db, studio.normalize(config), NOW) == []


def test_an_event_from_before_real_results_still_loads(db):
    config = {key: value for key, value in studio.defaults().items() if key != "real_results"}
    assert studio.normalize(config)["real_results"] == {}
    assert series.history(config, None, []) is None
    assert utc_instant("2027-02-10T19:30", "Asia/Kolkata") == datetime(2027, 2, 10, 14)


def _text(value):
    """Every word on a Telegram screen, whatever the nesting."""
    if isinstance(value, dict):
        return " ".join(_text(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return " ".join(_text(item) for item in value)
    return str(value)


def test_telegram_shows_the_schedule_and_real_life(db):
    from handlers import event_competitions as screens

    event = _publish(db, _make(db, _three_matches(winner="India"))[0])
    user = _users(db, 1)[0]
    shown = _text(screens._browser(db, user, user.telegram_id, 0, NOW, True))
    assert "Schedule" in shown and "India v Australia" in shown and "Wankhede" in shown
    play.create(db, user, event.id, "solo", "team-1", NOW)
    db.commit()
    assert "In real life: India won" in _text(screens.event_panel(db, user, event.id, NOW, section="fixtures"))
    assert "You against history" in _text(screens.event_panel(db, user, event.id, NOW))


def test_the_invitation_names_the_team_that_is_left(db):
    from handlers import event_competitions as screens

    event = _publish(db, _make(db, _three_matches())[0])
    host = _users(db, 1)[0]
    room = play.create(db, host, event.id, "multi", "team-0", NOW)
    db.commit()
    lobby = play.lobby(db, host, room.id, now=NOW)
    assert screens._invitation(lobby) == "I am India in Border Cup. Take Australia and play me!"
    assert "7d 0h left" in _text(screens._lobby_panel(lobby, NOW, True))
    assert [screens._left(value) for value in (59, 7200, 200_000)] == ["0m 59s", "2h 0m", "2d 7h"]


def test_a_newcomer_sees_the_schedule_in_the_mini_app(db):
    event = _publish(db, _make(db, _three_matches(winner="India"))[0])
    user = _users(db, 1)[0]
    rows = play.dashboard(db, user, event.id, NOW)["calendar"]
    assert [row["home"] for row in rows] == ["India", "Australia", "India"]
    assert rows[0]["real"] == "India won" and rows[1]["real"] is None and rows[2]["venue"].startswith("Eden")


def test_the_admin_form_checks_then_creates_one_draft(tmp_path, monkeypatch):
    import admin
    from models import ChallengeLeague, ChallengeMode, ChallengePlayer, ChallengeTeam, Player

    for key in ("PUBLISH", "T20", "LIVE", "MULTIPLAYER"):
        monkeypatch.setenv(f"EVENT_STUDIO_{key}", "1")
    engine = create_engine(f"sqlite:///{tmp_path}/admin.db")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    with factory() as session:
        teams = _league(session)["teams"]
        mode = ChallengeMode(name="Main")
        session.add(mode)
        session.flush()
        league = ChallengeLeague(name="International", mode_id=mode.id)
        session.add(league)
        session.flush()
        for order, team in enumerate(teams):
            side = ChallengeTeam(league_id=league.id, name=team["name"], short_name=team["short_name"], sort_order=order)
            session.add(side)
            session.flush()
            session.add_all(ChallengePlayer(team_id=side.id, source_player_id=card, name=session.get(Player, card).name,
                                            sort_order=n) for n, card in enumerate(team["players"]))
        session.commit()
        league_id = league.id
    monkeypatch.setattr("services.event_studio_admin.get_session", factory)
    monkeypatch.setattr(admin, "get_session", factory)
    monkeypatch.setitem(admin.app.config, "TESTING", True)
    monkeypatch.setitem(admin.app.config, "WTF_CSRF_ENABLED", False)
    client = admin.app.test_client()
    assert client.post("/events/studio/series").status_code in (302, 401, 403)
    with client.session_transaction() as login:
        login["admin"] = True
    first = datetime.utcnow() + timedelta(days=3)
    rows = [{"date": f"{first + timedelta(days=n * 2):%Y-%m-%d}", "time": "19:30", "home": "India", "away": "Australia"}
            for n in range(3)]
    form = {"league": league_id, "format": "T20", "name": "Border Cup", "schedule": json.dumps(rows), "submission": "abc"}

    names = client.post("/events/studio/series", data={"action": "teams", "league": league_id}).get_json()
    assert [team["name"] for team in names["teams"]] == ["India", "Australia", "England", "Pakistan"]
    bad = client.post("/events/studio/series", data={**form, "action": "check", "schedule": "["})
    assert bad.status_code == 400 and "not valid JSON" in bad.get_json()["error"]
    checked = client.post("/events/studio/series", data={**form, "action": "check"}).get_json()
    assert len(checked["matches"]) == 3 and checked["teams"] == ["India", "Australia"]
    with factory() as session:
        before = session.query(StudioEvent).count()
    once = client.post("/events/studio/series", data={**form, "action": "create"}).get_json()
    again = client.post("/events/studio/series", data={**form, "action": "create"}).get_json()
    assert once == again and "step=publish" in once["url"]
    with factory() as session:
        assert session.query(StudioEvent).count() == before + 1
    assert b"Ready to publish" in client.get(once["url"]).data
    engine.dispose()
