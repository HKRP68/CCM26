"""Review, settle, remove and restore an Event Studio edition."""

from sqlalchemy import delete, func, or_, select, text, update

from models import AdminLog, User
import models_events as records
from models_universe import (CompetitionCatalogueLink, CompetitionCollectible, CompetitionProjection,
                             CompetitionRatingEvent, CompetitionRotation)
from services import (competition_sources, event_studio as studio, event_studio_competition as competitions,
                      event_studio_operations as operations, event_studio_play as play)
from services.economy_transactions import lock_user_for_update
from services.event_studio_worker import settle_xp


ACTIVE = ("scheduled", "live", "paused", "closing")
DELETED = "deleted"


class EventRows:
    """Scopes for tables whose edition key is held by a parent record."""

    def __init__(self, event_id):
        self.event_id = event_id
        self.enrollments = select(records.StudioEnrollment.id).where(records.StudioEnrollment.event_id == event_id)
        self.rooms = select(records.StudioCompetition.id).where(records.StudioCompetition.event_id == event_id)
        self.members = select(records.StudioParticipant.id).where(records.StudioParticipant.event_id == event_id)
        self.games = select(records.StudioGame.id).where(records.StudioGame.enrollment_id.in_(self.enrollments))
        self.fixtures = select(records.StudioFixture.id).where(records.StudioFixture.competition_id.in_(self.rooms))
        self.rewards = select(records.StudioCompetitionReward.id).where(
            records.StudioCompetitionReward.participant_id.in_(self.members))

    def match_filter(self, table):
        kinds = ("competition", *competitions.SETUP_PICKERS) if table is records.StudioMatchPicker else ("competition",)
        return or_((table.match_kind == "campaign") & table.match_id.in_(self.games),
                   table.match_kind.in_(kinds) & table.match_id.in_(self.fixtures))


def review(db, event, now):
    rows = EventRows(event.id)
    impact = operations.impact(db, event)
    published = studio.revision(db, event, published=True) if event.published_number else None
    impact.update(status=event.status, event_id=event.id, revision=event.draft_number,
                  dashboard_status=operations.label(event, published.config if published else {}, now),
                  competitions=db.scalar(select(func.count()).select_from(rows.rooms.subquery())))
    if event.status not in ACTIVE:
        impact.update(coins_refund=0, gems_refund=0)
    rewards = ((records.StudioEntitlement, records.StudioEntitlement.enrollment_id.in_(rows.enrollments)),
               (records.StudioCompetitionReward, records.StudioCompetitionReward.id.in_(rows.rewards)))
    impact["earned_rewards"] = sum(db.scalar(select(func.count()).select_from(table).where(
        scope, table.claimed_at.is_(None), table.expires_at > now)) for table, scope in rewards)
    impact["earned_star_claims"] = db.scalar(select(func.count()).select_from(records.StudioStarClaim).where(
        records.StudioStarClaim.participant_id.in_(rows.members), records.StudioStarClaim.claimed_at.is_(None),
        records.StudioStarClaim.expires_at > now))
    impact["results"] = sum(db.scalar(select(func.count()).select_from(table).where(scope)) for table, scope in (
        (records.StudioResult, records.StudioResult.game_id.in_(rows.games)),
        (records.StudioFixtureResult, records.StudioFixtureResult.fixture_id.in_(rows.fixtures)),
    ))
    revision = records.StudioRevision
    impact["linked_events"] = db.scalar(select(func.count()).select_from(records.StudioEvent).join(
        revision, (revision.event_id == records.StudioEvent.id) & (revision.number == records.StudioEvent.published_number)
    ).where(records.StudioEvent.id != event.id, or_(
        revision.config["chapter_requirement"]["event_id"].as_integer() == event.id,
        revision.config["previous_edition"]["id"].as_integer() == event.id,
    )))
    return impact


def _settle(db, event, rows, now):
    for job, entry in db.execute(select(records.StudioXPJob, records.StudioEnrollment)
            .join(records.StudioEnrollment).where(records.StudioEnrollment.event_id == event.id,
                                                  records.StudioXPJob.processed_at.is_(None))):
        settle_xp(db, job, entry.user_id, f"studio:{entry.id}:{job.source}", now)
    for job, user_id in db.execute(select(records.StudioCompetitionXP, records.StudioParticipant.user_id)
            .join(records.StudioParticipant).where(records.StudioParticipant.event_id == event.id,
                                                   records.StudioCompetitionXP.processed_at.is_(None))):
        settle_xp(db, job, user_id, f"studio-competition:{job.fixture_id}", now, skip_banned=True)

    reward = records.StudioEntitlement
    users = db.scalars(select(records.StudioEnrollment.user_id).where(
        records.StudioEnrollment.event_id == event.id,
        records.StudioEnrollment.id.in_(select(reward.enrollment_id).where(
            reward.claimed_at.is_(None), reward.expires_at > now))).order_by(records.StudioEnrollment.user_id)).all()
    for user_id in users:
        try:
            play.settle_rewards(db, db.get(User, user_id), event.id, None, now)
        except ValueError as exc:
            raise ValueError(f"Could not settle rewards for user {user_id}. {exc}") from exc

    star = records.StudioStarClaim
    prize = records.StudioCompetitionReward
    scoped = select(records.StudioParticipant).where(
        records.StudioParticipant.id.in_(rows.members), records.StudioParticipant.user_id.is_not(None),
        or_(records.StudioParticipant.id.in_(select(star.participant_id).where(
                star.claimed_at.is_(None), star.expires_at > now)),
            records.StudioParticipant.id.in_(select(prize.participant_id).where(
                prize.claimed_at.is_(None), prize.expires_at > now))))
    for entrant in db.scalars(scoped.order_by(records.StudioParticipant.user_id, records.StudioParticipant.id)).all():
        room = db.get(records.StudioCompetition, entrant.competition_id)
        config = competitions._config(db, room)
        account = db.get(User, entrant.user_id)
        try:
            competitions.settle_claims(db, account, event, entrant, config, now)
            competitions.settle_claims(db, account, event, entrant, config, now, wallet=True,
                                       allow_inventory_overflow=True)
        except ValueError as exc:
            raise ValueError(f"Could not settle rewards for user {account.id}. {exc}") from exc


def _stop_jobs(db, rows, now):
    notice = records.StudioNotice
    db.execute(update(notice).where(notice.game_id.in_(rows.games), notice.completed_at.is_(None))
               .values(completed_at=now, outcome="event_deleted", lease_until=None))
    group = records.StudioGroupNotice
    db.execute(update(group).where(group.competition_id.in_(rows.rooms), group.sent_at.is_(None))
               .values(failed_at=now))
    broadcast = records.StudioMatchBroadcast
    db.execute(update(broadcast).where(rows.match_filter(broadcast), broadcast.delivered_at.is_(None))
               .values(failure="event_deleted"))
    lifecycle = records.StudioLifecycleNotice
    db.execute(delete(lifecycle).where(lifecycle.event_id == rows.event_id, lifecycle.sent_at.is_(None)))
    launch = records.StudioAnnouncement
    db.execute(update(launch).where(launch.event_id == rows.event_id, launch.status == "queued")
               .values(status="cancelled"))
    lobby = records.StudioLobbyCard
    db.execute(update(lobby).where(lobby.competition_id.in_(rows.rooms)).values(failure="event_deleted"))
    predictor = records.StudioQualificationJob
    db.execute(update(predictor).where(predictor.competition_id.in_(rows.rooms))
               .values(computed_version=predictor.result_version))
    from services.event_studio_award_media import MAX_ATTEMPTS
    art = records.StudioAwardMedia
    db.execute(update(art).where(art.competition_id.in_(rows.rooms), art.generated_at.is_(None))
               .values(attempts=MAX_ATTEMPTS))
    db.execute(update(CompetitionRotation).where(CompetitionRotation.template_id == rows.event_id,
                                                CompetitionRotation.status.in_(("queued", "failed")))
               .values(status="cancelled"))


def _purge(db, event, rows):
    if db.get_bind().dialect.name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert

        for table in records.STUDIO_EXTERNAL_IDS:
            maximum = db.scalar(select(func.max(table.id)))
            if maximum is not None:
                statement = insert(records.StudioIdFloor).values(table_name=table.__tablename__, last_id=maximum)
                db.execute(statement.on_conflict_do_update(index_elements=[records.StudioIdFloor.table_name],
                    set_={"last_id": func.max(records.StudioIdFloor.last_id, statement.excluded.last_id)}))
    # Children precede their parents. Only tables keyed to this edition are removed.
    for table, scope in (
        (records.StudioStarPurchase, records.StudioStarPurchase.event_id == event.id),
        (records.StudioRewardItem, records.StudioRewardItem.reward_id.in_(rows.rewards)),
        (records.StudioCompetitionReward, records.StudioCompetitionReward.id.in_(rows.rewards)),
        (records.StudioStarClaim, records.StudioStarClaim.participant_id.in_(rows.members)),
        (records.StudioCompetitionXP, records.StudioCompetitionXP.participant_id.in_(rows.members)),
        (records.StudioContribution, records.StudioContribution.participant_id.in_(rows.members)),
        (records.StudioManagerEntry, records.StudioManagerEntry.participant_id.in_(rows.members)),
        (records.StudioTeamPerformance, records.StudioTeamPerformance.fixture_id.in_(rows.fixtures)),
        (records.StudioGroupNotice, records.StudioGroupNotice.competition_id.in_(rows.rooms)),
        (records.StudioFixtureResult, records.StudioFixtureResult.fixture_id.in_(rows.fixtures)),
        (records.StudioCompetitionNotice, records.StudioCompetitionNotice.competition_id.in_(rows.rooms)),
        (records.StudioHonourSnapshot, records.StudioHonourSnapshot.competition_id.in_(rows.rooms)),
        (records.StudioLobbyPolicy, records.StudioLobbyPolicy.competition_id.in_(rows.rooms)),
        (records.StudioQualificationJob, records.StudioQualificationJob.competition_id.in_(rows.rooms)),
        (records.StudioAwardMedia, records.StudioAwardMedia.competition_id.in_(rows.rooms)),
        (records.StudioAIManager, records.StudioAIManager.competition_id.in_(rows.rooms)),
        (records.StudioLobbyCard, records.StudioLobbyCard.competition_id.in_(rows.rooms)),
        (records.StudioEntitlement, records.StudioEntitlement.enrollment_id.in_(rows.enrollments)),
        (records.StudioXPJob, records.StudioXPJob.enrollment_id.in_(rows.enrollments)),
        (records.StudioNotice, records.StudioNotice.game_id.in_(rows.games)),
        (records.StudioMatchBroadcast, rows.match_filter(records.StudioMatchBroadcast)),
        (records.StudioMatchPicker, rows.match_filter(records.StudioMatchPicker)),
        (records.StudioResult, records.StudioResult.game_id.in_(rows.games)),
        (records.StudioGame, records.StudioGame.enrollment_id.in_(rows.enrollments)),
        (records.StudioFixture, records.StudioFixture.competition_id.in_(rows.rooms)),
        (records.StudioParticipant, records.StudioParticipant.event_id == event.id),
    ):
        db.execute(delete(table).where(scope).execution_options(synchronize_session=False))

    if db.get_bind().dialect.name == "postgresql":
        # Same order as the rankings and collection writers.
        db.execute(text("SELECT pg_advisory_xact_lock(76460261), pg_advisory_xact_lock(76460262)"))
    live = competition_sources.LIVE
    rating = CompetitionRatingEvent
    db.execute(delete(rating).where(rating.source == live, rating.instance_id.in_(rows.rooms)))
    db.execute(update(CompetitionProjection).where(CompetitionProjection.id.in_((1, 2))).values(computed_at=None))
    collectible = CompetitionCollectible
    db.execute(delete(collectible).where(collectible.source == live, collectible.instance_id.in_(rows.rooms)))
    link = CompetitionCatalogueLink
    db.execute(delete(link).where(link.source == live, link.edition_id == event.id))
    db.execute(delete(CompetitionRotation).where(CompetitionRotation.template_id == event.id))
    db.execute(update(CompetitionRotation).where(CompetitionRotation.draft_id == event.id).values(draft_id=None))
    for table in (records.StudioCompetition, records.StudioEnrollment, records.StudioRemovedEvent,
                  records.StudioAdminState, records.StudioAudit, records.StudioRevision,
                  records.StudioEntryReceipt, records.StudioLifecycleNotice, records.StudioAnnouncement,
                  records.StudioClaimNotice):
        db.execute(delete(table).where(table.event_id == event.id).execution_options(synchronize_session=False))
    db.delete(event)


def remove(db, event, mode, actor, now, *, expected, reviewed, confirmation):
    """Run after authentication and taking the event row lock."""
    if expected != event.draft_number:
        raise studio.Conflict("The event changed. Review the deletion impact again.")
    if (mode == "permanent" and confirmation != "DELETE") or (mode == "soft" and confirmation != "yes"):
        raise ValueError("Confirm the deletion to continue.")
    if mode == "soft" and event.status == DELETED:
        raise studio.Conflict("This event is already in Recently Deleted.")
    rows = EventRows(event.id)
    # Campaign execution locks a game before committing any result or reward.
    # Shared execution and new enrollments already take the event lock first.
    db.execute(rows.games.where(records.StudioGame.status.in_(play.PENDING))
               .order_by(records.StudioGame.id).with_for_update()).all()
    impact = review(db, event, now)
    if reviewed != studio.digest(impact):
        raise studio.Conflict("The deletion impact changed. Review it and confirm again.")

    previous = event.status
    if previous != DELETED:
        user_ids = operations.participants(db, event)
        user_ids.update(row.user_id for row in operations.fee_rows(db, event) if row.refund_on_cancel)
        # Wallet claims, refunds and XP may touch the same accounts across editions.
        for user_id in sorted(user_ids):
            lock_user_for_update(db, db.get(User, user_id))
        if previous in ACTIVE:
            play.operate(db, event, "cancel", actor, "Event deleted", now, notify=False)
        _settle(db, event, rows, now)
        db.flush()
        _stop_jobs(db, rows, now)
    action = "event_studio_delete_permanent" if mode == "permanent" else "event_studio_delete_soft"
    db.add(AdminLog(action=action, target_type="studio_event", target_id=event.id,
                    target_name=event.name, detail=f"{actor} | {previous} | {impact['participants']} participants | "
                                                  f"{impact['matches']} matches | {impact['earned_rewards']} reward claims",
                    timestamp=now))
    if mode == "permanent":
        # Flush credits and cancellation records before deleting their source rows.
        db.flush()
        _purge(db, event, rows)
    else:
        db.add(records.StudioRemovedEvent(event_id=event.id, previous_status=previous,
                                         previous_label=impact["dashboard_status"], removed_by=actor, removed_at=now))
        event.status = DELETED
        previous_config = studio.revision(db, event).config
        event.draft_number += 1
        studio._record(db, event, actor, "soft_delete", previous_config)


def restore(db, event, expected, actor, now):
    removed = db.get(records.StudioRemovedEvent, event.id)
    if event.status != DELETED or not removed or expected != event.draft_number:
        raise studio.Conflict("This event changed. Reload Recently Deleted.")
    event.status = "cancelled" if removed.previous_status in ACTIVE else removed.previous_status
    event.paused_at = None
    previous_config = studio.revision(db, event).config
    event.draft_number += 1
    studio._record(db, event, actor, "restore_event", previous_config)
    db.delete(removed)
    db.add(AdminLog(action="event_studio_restore", target_type="studio_event", target_id=event.id,
                    target_name=event.name, detail=f"{actor} | {event.status}", timestamp=now))
