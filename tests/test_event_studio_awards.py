"""Tournament awards are decided by the honour snapshot and paid exactly once."""

import pytest
from sqlalchemy import func, select

from models import User
from models_events import StudioCompetitionReward, StudioFixture
from services import event_studio as studio, event_studio_awards as awards
from services import event_studio_competition as play
from tests.test_event_studio import NOW, _publish, _seed, sessions  # noqa: F401
from tests.test_live_event_expansion import _users


def _config(db, teams=2, **award_rows):
    config = _seed(db, teams)
    config.update(objective_scope="tournament", objective_preset="custom", mode=["tournament_team"],
                  objectives=[], milestones=[], tournament_objectives=[
                      {"id": "played", "metric": "played_matches", "target": 1, "stars": 4}])
    config["competition"].update(match_rewards=False, honour_board=True, modes=["solo"])
    config["awards"] = dict(award_rows)
    return config


def _run_to_completion(db, room, event):
    """Forfeit every fixture to the first side, so the room finishes with a champion."""
    config = play._config(db, room)
    for fixture, result in play._rows(db, room):
        if result is not None:
            continue
        sides = play.legacy._resolve(config, play.rules.fixture_rows(config)[fixture.fixture_key],
                                     play._rows(db, room))
        fixture.home, fixture.away = sides
        play._finish(db, fixture, room, event, config, "forfeited", fixture.deadline,
                     winner=sides[0], reason="deadline", offender=sides[1])
    db.flush()
    return config


def _rewards(db, participant_id):
    return {row.source: row.assets for row in db.scalars(
        select(StudioCompetitionReward).filter_by(participant_id=participant_id))}


def test_the_champion_award_pays_the_winning_manager_once(sessions):
    with sessions() as db:
        config = _config(db, champion={"free": {"coins": 5000}, "diamond": {"coins": 9000, "gems": 20}})
        event = _publish(db, studio.generate(studio.normalize(config), "all"))
        user = _users(db)[0]
        room = play.create(db, user, event.id, "solo", "team-0", NOW)
        published = _run_to_completion(db, room, event)
        entrant = play._human_side(db, room, user.id)
        paid = _rewards(db, entrant.id)
        assert paid["award:champion"] == {"coins": 5000}, paid
        # Finalizing again must not pay a second time.
        before = db.scalar(select(func.count(StudioCompetitionReward.id)))
        play._settle_awards(db, event, room, published, {"champion": "team-0", "runner_up_key": "team-1",
                                                         "awards": {}}, play._rows(db, room), NOW)
        db.flush()
        assert db.scalar(select(func.count(StudioCompetitionReward.id))) == before


def test_a_runner_up_is_paid_its_own_award_not_the_champions(sessions):
    with sessions() as db:
        config = _config(db, champion={"free": {"coins": 5000}, "diamond": {"coins": 5000}},
                         runner_up={"free": {"coins": 1000}, "diamond": {"coins": 1000}})
        event = _publish(db, studio.generate(studio.normalize(config), "all"))
        user = _users(db)[0]
        # Take the side that loses every fixture, so this manager finishes second.
        room = play.create(db, user, event.id, "solo", "team-1", NOW)
        _run_to_completion(db, room, event)
        entrant = play._human_side(db, room, user.id)
        paid = _rewards(db, entrant.id)
        assert "award:champion" not in paid
        assert paid["award:runner_up"] == {"coins": 1000}, paid


def test_an_exclusive_event_pays_only_the_most_senior_award(sessions):
    with sessions() as db:
        config = _config(db, champion={"free": {"coins": 5000}, "diamond": {"coins": 5000}},
                         completion={"free": {"coins": 100}, "diamond": {"coins": 100}})
        config["awards_exclusive"] = True
        event = _publish(db, studio.generate(studio.normalize(config), "all"))
        user = _users(db)[0]
        room = play.create(db, user, event.id, "solo", "team-0", NOW)
        _run_to_completion(db, room, event)
        entrant = play._human_side(db, room, user.id)
        assert sorted(_rewards(db, entrant.id)) == ["award:champion"]


def test_a_cumulative_event_pays_every_award_won(sessions):
    with sessions() as db:
        config = _config(db, champion={"free": {"coins": 5000}, "diamond": {"coins": 5000}},
                         completion={"free": {"coins": 100}, "diamond": {"coins": 100}})
        event = _publish(db, studio.generate(studio.normalize(config), "all"))
        user = _users(db)[0]
        room = play.create(db, user, event.id, "solo", "team-0", NOW)
        _run_to_completion(db, room, event)
        entrant = play._human_side(db, room, user.id)
        assert sorted(_rewards(db, entrant.id)) == ["award:champion", "award:completion"]


def test_fair_play_is_withheld_from_a_manager_who_forfeited(sessions):
    with sessions() as db:
        config = _config(db, fair_play={"free": {"coins": 250}, "diamond": {"coins": 250}})
        event = _publish(db, studio.generate(studio.normalize(config), "all"))
        user = _users(db)[0]
        # team-1 is the offender on every forfeit below.
        room = play.create(db, user, event.id, "solo", "team-1", NOW)
        _run_to_completion(db, room, event)
        entrant = play._human_side(db, room, user.id)
        assert "award:fair_play" not in _rewards(db, entrant.id)


def test_player_awards_pay_the_manager_whose_franchise_fielded_the_player():
    config = {"snapshot": {"team-0": {"name": "North"}, "team-1": {"name": "South"}}}
    snapshot = {"champion": "team-0", "runner_up_key": "team-1",
                "awards": {"runs": [{"team": "South", "name": "A Batter"}],
                           "wickets": [{"team": "North", "name": "A Bowler"}],
                           "player_of_tournament": [{"team": "South", "name": "A Batter"}]}}
    credited = awards._player_winners(config, snapshot)
    assert credited["orange_cap"] == {"team-1"}
    assert credited["purple_cap"] == {"team-0"}
    assert credited["mvp"] == {"team-1"}
    assert credited["most_sixes"] == set()


def test_awards_without_the_honour_board_are_refused():
    config = studio.defaults()
    config.update(kind="live", objective_scope="tournament", opens_at="2026-12-01T09:00",
                  closes_at="2026-12-24T07:00", teams=[])
    config["awards"] = {"champion": {"free": {"coins": 1}, "diamond": {"coins": 1}}}
    with pytest.raises(ValueError, match="Honour Board"):
        studio.normalize(config)
