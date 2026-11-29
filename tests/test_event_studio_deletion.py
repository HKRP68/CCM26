"""Deletion through the real Event Studio database and player services."""

from datetime import timedelta

import pytest
from sqlalchemy import select, text

import models_events as records
from models import ActivityLog, AdminLog, Pack, Player, Tournament, UnopenedPack, User, UserRoster
from models_universe import CompetitionRotation
from services import (event_studio as studio, event_studio_competition as competitions,
                      event_studio_deletion as deletion, event_studio_operations as operations, event_studio_play as play,
                      event_studio_stats as stats)
from tests.test_event_competitions import _new, _users
from tests.test_event_studio import NOW, sessions  # noqa: F401


def remove(db, event, mode):
    deletion.remove(db, event, mode, "operator", NOW, expected=event.draft_number,
                    reviewed=studio.digest(deletion.review(db, event, NOW)),
                    confirmation="DELETE" if mode == "permanent" else "yes")


@pytest.mark.parametrize(("status", "dashboard_status"), [
    ("draft", "draft"), ("scheduled", "scheduled"), ("scheduled", "registration"), ("live", "live"),
    ("paused", "paused"), ("closing", "closing"), ("completed", "completed"),
    ("cancelled", "cancelled"), ("archived", "archived"),
])
@pytest.mark.parametrize("mode", ["soft", "permanent"])
def test_delete_every_status_and_restore_soft(sessions, status, dashboard_status, mode):
    with sessions() as db:
        if db.get_bind().dialect.name == "sqlite":
            db.execute(text("PRAGMA foreign_keys = ON"))
        event = studio.create(db, "To remove", "to-remove", "operator")
        other = studio.create(db, "Other edition", "other-edition", "operator")
        revision = studio.revision(db, event)
        if status != "draft":
            event.published_number = event.draft_number
            event.opens_at = NOW + timedelta(hours=1) if dashboard_status == "scheduled" else NOW - timedelta(hours=1)
            event.closes_at = NOW + timedelta(days=2)
            cutoff = NOW - timedelta(minutes=10) if dashboard_status == "live" else NOW + timedelta(hours=1)
            revision.config = {**revision.config, "fixtures": [{"deadline": cutoff.isoformat() + "Z"}]}
        event.status = status
        assert operations.label(event, revision.config, NOW) == dashboard_status
        db.commit()
        event_id, other_id = event.id, other.id
        remove(db, event, mode)
        db.commit()

    with sessions() as db:
        event = db.get(records.StudioEvent, event_id)
        assert db.get(records.StudioEvent, other_id).status == "draft"
        assert db.scalar(select(AdminLog).filter_by(target_id=event_id, action=f"event_studio_delete_{mode}"))
        if mode == "soft":
            assert event.status == "deleted"
            assert db.get(records.StudioRemovedEvent, event_id).previous_status == status
            assert db.get(records.StudioRemovedEvent, event_id).previous_label == dashboard_status
            assert db.get(records.StudioRevision, (event_id, 1))
            deletion.restore(db, event, event.draft_number, "operator", NOW)
            db.commit()
            assert event.status == ("cancelled" if status in deletion.ACTIVE else status)
            assert db.get(records.StudioRemovedEvent, event_id) is None
            # A restored event also remains eligible for permanent deletion.
            remove(db, event, "permanent")
            db.commit()
        assert db.get(records.StudioEvent, event_id) is None
        assert db.get(records.StudioRevision, (event_id, 1)) is None


@pytest.mark.parametrize("soft_first", [False, True])
def test_safely_remove_active_play_and_settle_rewards_and_refunds(sessions, soft_first):
    with sessions() as db:
        if db.get_bind().dialect.name == "sqlite":
            db.execute(text("PRAGMA foreign_keys = ON"))
        event = _new(db)
        host, guest = _users(db)
        db.add(Tournament(id=event.id, name="Unrelated Challenge League", kind="challenge", status="active"))
        room = competitions.create(db, host, event.id, "solo", "team-0", NOW)
        member = competitions.membership(db, event, host.id)
        active = db.scalar(select(records.StudioFixture).filter_by(competition_id=room.id))
        active.status, active.state, active.next_pick_at = "in_progress", {"checkpoint": "shared"}, NOW
        played = records.StudioFixture(competition_id=room.id, fixture_key="played", status="completed",
                                      opens_at=NOW, deadline=NOW, due_at=NOW)
        entry = records.StudioEnrollment(event_id=event.id, user_id=guest.id, revision=event.published_number,
                                         team_key="team-0", mode="tournament_team", roster=[])
        db.add_all([played, entry])
        db.flush()
        campaign = records.StudioGame(enrollment_id=entry.id, fixture_key="campaign", status="in_progress",
                                      opens_at=NOW, deadline=NOW, due_at=NOW, next_pick_at=NOW,
                                      state={"checkpoint": "campaign"})
        won = records.StudioGame(enrollment_id=entry.id, fixture_key="past", status="completed",
                                 opens_at=NOW, deadline=NOW, due_at=NOW)
        db.add_all([campaign, won])
        db.flush()
        db.add_all([
            records.StudioResult(game_id=won.id, kind="completed", detail={"record": "campaign"}, recorded_at=NOW),
            records.StudioFixtureResult(fixture_id=played.id, kind="completed", detail={"record": "shared"}, recorded_at=NOW),
        ])
        db.flush()
        card = db.scalar(select(Player).order_by(Player.id))
        pack = Pack(slot_number=1, name="Previously granted pack")
        db.add(pack)
        db.flush()
        granted_pack = UnopenedPack(user_id=guest.id, pack_id=pack.id, source="event_pass")
        claimed_roster = UserRoster(user_id=guest.id, player_id=card.id, order_position=1)
        db.add_all([
            claimed_roster, granted_pack,
            records.StudioEntitlement(enrollment_id=entry.id, game_id=won.id, source="won", tier="free",
                                      assets={"gems": 8}, expires_at=NOW + timedelta(days=1)),
            records.StudioStarClaim(participant_id=member.id, fixture_id=played.id, objective_id="matches",
                                    stars=4, earned_at=NOW, expires_at=NOW + timedelta(days=1)),
            records.StudioCompetitionReward(participant_id=member.id, source="card", tier="free",
                                            assets={"items": [{"kind": "player", "player_id": card.id}]},
                                            expires_at=NOW + timedelta(days=1)),
            records.StudioNotice(game_id=campaign.id, kind="deadline", due_at=NOW),
            records.StudioGroupNotice(competition_id=room.id, chat_id=-200, source="queued",
                                      text="Pending", due_at=NOW, expires_at=NOW + timedelta(days=1)),
            records.StudioMatchBroadcast(match_kind="competition", match_id=active.id, chat_id=-200,
                                         source="intro", payload={"text": "pending"}, due_at=NOW),
            records.StudioMatchPicker(match_kind="campaign", match_id=campaign.id, chat_id=31, version=1),
            records.StudioQualificationJob(competition_id=room.id, due_at=NOW),
            records.StudioAwardMedia(competition_id=room.id, due_at=NOW),
            CompetitionRotation(template_id=event.id, revision=event.published_number, opens_at=NOW + timedelta(days=5),
                                due_at=NOW, created_by="operator", reason="repeat"),
        ])
        charge = ActivityLog(user_id=host.id, action="event_entry_fee", detail=f"Live Event {event.id} entry fee",
                             coins_change=-10)
        db.add(charge)
        db.flush()
        db.add(records.StudioEntryReceipt(ledger_id=charge.id, event_id=event.id, user_id=host.id,
                                          assets={"coins": 10}, refund_on_cancel=1))
        db.flush()
        event_id, host_id, guest_id, card_id = event.id, host.id, guest.id, card.id
        active_id, campaign_id, played_id, room_id = active.id, campaign.id, played.id, room.id
        claimed_roster_id = claimed_roster.id
        granted_pack_id = granted_pack.id
        before = deletion.review(db, event, NOW)
        assert before["unresolved"] == 2
        assert before["earned_rewards"] == 2
        assert before["earned_star_claims"] == 1
        assert before["coins_refund"] == 10
        db.commit()

    with sessions() as db:
        remove(db, db.get(records.StudioEvent, event_id), "soft" if soft_first else "permanent")
        db.commit()

    with sessions() as db:
        host, guest = db.get(User, host_id), db.get(User, guest_id)
        assert not play.list_events(db, host, NOW)
        assert not competitions.browser(db, host, NOW)
        assert host.total_coins == 30
        assert guest.total_gems == 8
        assert db.get(UserRoster, claimed_roster_id)
        assert db.get(UnopenedPack, granted_pack_id)
        assert db.get(Player, card_id)
        assert db.get(Tournament, event_id).status == "active"
        assert db.scalar(select(UserRoster).filter_by(user_id=host_id, player_id=card_id))
        if soft_first:
            assert db.get(records.StudioCompetition, room_id).status == "cancelled"
            assert db.get(records.StudioFixture, active_id).state == {"checkpoint": "shared"}
            assert db.get(records.StudioGame, campaign_id).state == {"checkpoint": "campaign"}
            assert db.get(records.StudioFixtureResult, active_id).kind == "cancelled"
            assert db.get(records.StudioResult, campaign_id).kind == "cancelled"
            assert db.get(records.StudioFixtureResult, played_id).detail == {"record": "shared"}
            assert db.scalar(select(records.StudioEntitlement)).claimed_at == NOW
            assert stats.scope(db, host, event_id).room_id == room_id
            assert db.scalar(select(records.StudioNotice)).outcome == "event_deleted"
            assert db.scalar(select(records.StudioGroupNotice)).failed_at == NOW
            assert db.scalar(select(records.StudioMatchBroadcast)).failure == "event_deleted"
            assert db.scalar(select(CompetitionRotation)).status == "cancelled"
            assert play.due_ids(db, NOW + timedelta(days=1)) == []
            assert competitions.due_work(db, NOW + timedelta(days=1)) == ([], [])
            remove(db, db.get(records.StudioEvent, event_id), "permanent")
            db.commit()
        assert db.get(records.StudioEvent, event_id) is None
        assert db.get(records.StudioMatchPicker, ("campaign", campaign_id, 31)) is None
        assert db.scalar(select(CompetitionRotation)) is None
        assert competitions.run_fixture(db, active_id, NOW) is None
        assert play.run_due(db, campaign_id, NOW) is None
        assert db.scalar(select(ActivityLog).filter_by(action="event_entry_fee"))
        assert len(db.scalars(select(ActivityLog).filter_by(action="event_cancellation_refund")).all()) == 1
        assert len(db.scalars(select(ActivityLog).filter_by(action="event_reward")).all()) == 3
        assert db.get(User, host_id).total_coins == 30
        next_event = studio.create(db, "Replacement", "replacement", "operator")
        assert next_event.id > event_id


def test_failed_settlement_rolls_back_deletion_and_can_be_retried(sessions):
    with sessions() as db:
        event = _new(db)
        host, _ = _users(db)
        host.total_coins = 2_147_483_647
        room = competitions.create(db, host, event.id, "solo", "team-0", NOW)
        member = competitions.membership(db, event, host.id)
        reward = records.StudioCompetitionReward(participant_id=member.id, source="played", tier="free",
                                                  assets={"coins": 20}, expires_at=NOW + timedelta(days=1))
        db.add(reward)
        db.flush()
        event_id, room_id, reward_id, host_id = event.id, room.id, reward.id, host.id
        db.commit()
        with pytest.raises(ValueError, match="exceed wallet capacity"):
            remove(db, studio.lock(db, records.StudioEvent, event_id), "permanent")
        db.rollback()

    with sessions() as db:
        event = db.get(records.StudioEvent, event_id)
        assert event.status in studio.OPEN_STATUSES
        assert db.get(records.StudioCompetition, room_id).status == "running"
        assert db.get(records.StudioCompetitionReward, reward_id).claimed_at is None
        db.get(User, host_id).total_coins = 0
        db.commit()
        remove(db, studio.lock(db, records.StudioEvent, event_id), "permanent")
        db.commit()
        assert db.get(records.StudioEvent, event_id) is None
        assert db.get(User, host_id).total_coins == 20
