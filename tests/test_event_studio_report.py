"""The events list numbers, the match list and the event report."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, event as sql_event, select
from sqlalchemy.orm import sessionmaker

import models_events  # noqa: F401
from database import Base
from models import User
from models_events import (StudioAudit, StudioCompetition, StudioCompetitionReward, StudioContribution,
                           StudioEnrollment, StudioEntitlement, StudioEvent, StudioFixture, StudioFixtureResult,
                           StudioGame, StudioParticipant, StudioResult, StudioRevision)
from services import event_studio as studio, event_studio_play as play, event_studio_report as reports

NOW = datetime(2026, 12, 5, 12)
NAMES = ("Asha", "Bilal", "Chloe", "Dev")


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


def _seed(db, slug="cup"):
    """Asha and Bilal play campaigns, Chloe and Dev share a tournament."""
    config = studio.defaults()
    config.update(teams=[{"key": "a", "name": "Alpha", "players": []}, {"key": "b", "name": "Beta", "players": []}],
                  opens_at="2026-12-01T09:00", closes_at="2026-12-09T17:30",
                  budget={"coins": 1000, "gems": 10, "quest_points": 0},
                  fixtures=[{"key": "league-1", "round": 1, "home": "a", "away": "b", "stage": "league", "grace": 30,
                             "opens_at": "2026-12-01T09:00", "deadline": "2026-12-02T09:00"},
                            {"key": "final", "round": 2, "home": "rank:1", "away": "winner:semi-final-1", "stage": "playoff",
                             "grace": 30, "opens_at": "2026-12-03T03:30:00+00:00", "deadline": "2026-12-04T09:00"}])
    config["snapshot"] = {row["key"]: row for row in config["teams"]}
    event = StudioEvent(name=slug.title(), slug=slug, status="live", draft_number=1, published_number=1,
                        opens_at=NOW - timedelta(days=4), closes_at=NOW + timedelta(days=4))
    db.add(event)
    db.flush()
    db.add(StudioRevision(event_id=event.id, number=1, config=config, actor="op", action="publish", digest="x"))
    users = list(db.scalars(select(User).order_by(User.id))) or [
        User(telegram_id=5000 + n, first_name=name) for n, name in enumerate(NAMES)]
    db.add_all(users)
    db.flush()
    window = dict(opens_at=NOW - timedelta(days=1), deadline=NOW + timedelta(hours=6), due_at=NOW)
    games = []
    for user, states in zip(users[:2], (("completed", "completed"), ("completed", "in_progress"))):
        entry = StudioEnrollment(event_id=event.id, user_id=user.id, team_key="a", mode="tournament_team",
                                 revision=1, roster=[])
        db.add(entry)
        db.flush()
        for n, state in enumerate(states):
            games.append(StudioGame(enrollment_id=entry.id, fixture_key=f"league-{n + 1}", status=state, home="a", away="b",
                                    started_at=NOW, **window))
        # Two other teams: stored for the table, and not this player's match.
        games.append(StudioGame(enrollment_id=entry.id, fixture_key="league-9", status="scheduled", home="b", away="c", **window))
    db.add_all(games)
    db.flush()
    games[4].failure_at, games[4].failure_type, games[4].retry_at = NOW, "KeyError", NOW + timedelta(hours=1)
    db.add_all(StudioResult(game_id=games[n].id, kind="completed", winner="a", detail={}, recorded_at=NOW) for n in (0, 3))
    db.flush()
    db.add(StudioEntitlement(enrollment_id=games[0].enrollment_id, source="x", game_id=games[0].id, tier="free",
                             assets={"coins": 120}, expires_at=NOW, claimed_at=NOW))
    db.add(StudioEntitlement(enrollment_id=games[3].enrollment_id, source="x", game_id=games[3].id, tier="free",
                             assets={"coins": 50}, expires_at=NOW))
    room = StudioCompetition(event_id=event.id, revision=1, kind="multi", status="running", host_id=users[2].id,
                             created_at=NOW, join_until=NOW)
    db.add(room)
    db.flush()
    seats = [StudioParticipant(event_id=event.id, competition_id=room.id, revision=1, user_id=user.id if user else None,
                               team_key=team, joined_at=NOW) for user, team in ((users[2], "a"), (users[3], "b"), (None, "c"))]
    fixtures = [StudioFixture(competition_id=room.id, fixture_key=f"league-{n}", status=state, home="a", away="b", **window)
                for n, state in ((1, "completed"), (2, "forfeited"))]
    db.add_all([*seats, *fixtures])
    db.flush()
    db.add_all([StudioFixtureResult(fixture_id=fixtures[0].id, kind="completed", winner="a", detail={}, recorded_at=NOW),
                StudioFixtureResult(fixture_id=fixtures[1].id, kind="forfeited", winner="a", detail={}, recorded_at=NOW)])
    db.flush()
    db.add_all([StudioContribution(fixture_id=fixtures[0].id, participant_id=seat.id, stage="league", metrics={}, performance={})
                for seat in seats[:2]])
    db.add(StudioCompetitionReward(participant_id=seats[0].id, source="y", tier="free",
                                   assets={"gems": 4, "items": [{"label": "Pack"}]}, expires_at=NOW, claimed_at=NOW))
    db.commit()
    return event, config, games


def test_the_list_counts_every_event_without_a_query_each(db):
    first, *_ = _seed(db)
    second, *_ = _seed(db, "plate")
    keys, queries = [first.id, second.id], []
    sql_event.listen(db.get_bind(), "before_cursor_execute", lambda *args: queries.append(args[2]))
    totals = reports.overview(db, keys)
    assert len(queries) == 6
    assert totals[keys[0]] == {"players": 4, "stuck": 1, "rewards": 3, "claimed": 2} == totals[keys[1]]
    assert reports.overview(db, []) == {}


def test_matches_are_found_by_state_and_player(db):
    event, config, games = _seed(db)

    def found(view, search=""):
        return reports.matches(db, event, config, view, search, NOW)

    stuck = found("stuck")
    assert [row["id"] for row in stuck["rows"]] == [games[4].id] and stuck["total"] == 1
    row = stuck["rows"][0]
    assert (row["who"], row["teams"], row["status"]) == ("Bilal", "Alpha v Beta", "Being played")
    assert row["can_repair"] and row["can_extend"] and not row["can_move"]
    assert row["deadline"] == "05 Dec 2026, 23:30" and row["deadline_value"] == "2026-12-05T23:30"  # Kolkata
    assert found("all")["total"] == 6  # Four of the players' own campaign matches and two shared ones.
    assert {row["who"] for row in found("all", "asha")["rows"]} == {"Asha"}
    assert {row["scope"] for row in found("all", "5003")["rows"]} == {"competition"}
    assert found("all", "nobody")["rows"] == []
    assert found("done")["total"] == 5


def test_a_stuck_match_can_be_tried_again_on_its_own(db):
    event, _, games = _seed(db)
    with pytest.raises(ValueError, match="not stuck"):
        play.retry_game(db, event, games[0].id, "op", "Fixed", NOW)
    with pytest.raises(ValueError, match="outside"):
        play.retry_game(db, event, 999, "op", "Fixed", NOW)
    play.retry_game(db, event, games[4].id, "op", "Engine fixed", NOW)
    db.commit()
    assert (games[4].failure_at, games[4].retry_at, games[4].status) == (None, None, "in_progress")
    assert reports.overview(db, [event.id])[event.id]["stuck"] == 0
    assert db.scalar(select(StudioAudit).filter_by(action="retry_match")).detail["failure_type"] == "KeyError"


def test_the_report_counts_players_once_and_only_what_was_claimed(db):
    event, config, _ = _seed(db)
    data = reports.report(db, event, config)
    assert [(row["label"], row["count"], row["share"]) for row in data["steps"]] == [
        ("Joined", 4, 100), ("Played a match", 4, 100),
        # Bilal has a match left and Dev gave one up.
        ("Played every match", 2, 50), ("Earned a reward", 3, 75), ("Claimed a reward", 2, 50)]
    assert [(row["name"], row["paid"], row["budget"]) for row in data["paid"]] == [
        ("Coins", 120, 1000), ("Gems", 4, 10), ("Quest Points", 0, 0)]
    assert data["extras"] == 1
    empty = StudioEvent(name="Empty", slug="empty", status="live", draft_number=1, published_number=1)
    db.add(empty)
    db.flush()
    assert reports.report(db, empty, config)["steps"][0] == {"label": "Joined", "count": 0, "share": None}


def test_the_schedule_reads_in_names_and_local_time(db):
    _, config, _ = _seed(db)
    first, final = reports.schedule_rows(config)
    assert (first["name"], first["home"], first["away"], first["opens"]) == ("League 1", "Alpha", "Beta", "01 Dec 2026, 09:00")
    assert (final["home"], final["away"], final["opens"]) == ("Rank 1", "Winner of Semi final 1", "03 Dec 2026, 09:00")
    assert reports.slot(config, "group_rank:a:2") == "Group A rank 2"
