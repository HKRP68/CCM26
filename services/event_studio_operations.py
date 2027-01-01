"""Administrative changes on top of Event Studio's versioned publications."""

from copy import deepcopy
from datetime import timedelta

from sqlalchemy import func, select

from models import ActivityLog, User
from models_events import (StudioAdminState, StudioAudit, StudioCompetition, StudioCompetitionReward,
                           StudioEnrollment, StudioEntitlement, StudioEntryReceipt, StudioEvent, StudioFixture,
                           StudioGame, StudioLifecycleNotice, StudioParticipant, StudioRevision)
from services import event_studio as studio, event_studio_schedule as schedule

STEPS = {
    "event": ("kind", "challenge_style", "format", "banner_url", "featured", "description", "teams",
              "min_overseas", "max_overseas", "home_country", "gender"),
    "timing": ("timezone", "opens_at", "closes_at", "claim_days", "notifications", "rotation"),
    "schedule": ("schedule",),
    "participation": ("entry", "mode", "max_users", "unlimited_players", "competition.modes", "competition.registration_minutes",
                      "competition.min_humans", "competition.max_humans", "competition.ai_fill",
                      "competition.early_start", "competition.auto_start_full", "competition.lobby_v2",
                      "competition.lobby_visibility"),
    "match": ("difficulty", "impact_player", "attempts", "points", "ai_managers", "moment", "chapter",
              "competition.double_no_show_points"),
    "objectives": ("objective_scope", "objective_preset", "objectives_locked", "ladder_generator",
                   "objective_ladders", "tournament_objectives", "objectives", "event_missions", "mode", "generation.objectives"),
    "rewards": ("budget", "max_users", "unlimited_players", "rewards", "reward_locks", "awards", "awards_exclusive",
                "competition.event_pass", "pass_inventory", "milestones", "competition.star_shop", "star_shop",
                "community", "generation.rewards"),
    "features": tuple("competition." + key for key in (
        "event_pass", "lobby_v2", "dressing_room", "news", "manager_profile", "competitive_rating",
        "qualification", "honour_board", "group_engagement", "world_rankings", "analytics", "collection_book",
        "management_cap", "news_upset_gap", "manager_xp_cap", "predictor_samples", "rating_k", "match_rewards",
        "manager_xp_weights", "management_weights")),
    "advanced": (),
    "publish": (),
}

STEP_TITLES = {
    "event": "Event & league", "timing": "Dates", "schedule": "Schedule", "participation": "Participation",
    "match": "Match rules", "objectives": "Objectives", "rewards": "Rewards", "features": "Features",
    "advanced": "Advanced", "publish": "Review",
}

STATUS_LABELS = {
    "draft": "Draft", "scheduled": "Scheduled", "registration": "Registration Open",
    "live": "Running", "paused": "Paused", "closing": "Completed", "completed": "Completed",
    "cancelled": "Cancelled", "archived": "Archived",
}
PRESENTATION = ("description", "banner_url", "featured")


def state(db, event, *, create=False):
    saved = db.get(StudioAdminState, event.id)
    if saved is None and create:
        saved = StudioAdminState(event_id=event.id, completed=[], incomplete={}, presentation={})
        db.add(saved)
        db.flush()
    return saved


def public_config(db, event, config):
    saved = state(db, event)
    return {**config, **(saved.presentation or {})} if saved else config


def label(event, config, now):
    if (event.status in studio.OPEN_STATUSES and event.opens_at <= now < event.closes_at
            and now < studio.enrollment_closes(config) + timedelta(seconds=event.delay_seconds)):
        return "registration"
    if event.status == "scheduled" and event.opens_at <= now < event.closes_at:
        return "live"
    if event.status in studio.OPEN_STATUSES and event.closes_at <= now:
        return "closing"
    return event.status


def _merge_fields(base, incoming, paths):
    merged = deepcopy(base)
    for path in paths:
        key, sep, field = path.partition(".")
        if sep:
            section = incoming.get(key, {})
            if isinstance(section, dict) and field in section:
                merged.setdefault(key, {})[field] = section[field]
        elif key in incoming:
            merged[key] = incoming[key]
    return merged


def step_problems(raw):
    """Which steps hold fields that can not be saved, every step tried on its own.

    A step can depend on a later one (awards need the Honour Board from Features), so
    the ones that fail are tried again until no more of them fit.
    """
    good, problems = studio.defaults(), {}
    groups = [(step, paths) for step, paths in STEPS.items() if paths]
    known = {path.partition(".")[0] for _, paths in groups for path in paths}
    groups += [("schedule", ("fixtures",)), ("advanced", tuple(sorted(set(good) - known - {"fixtures"})))]
    while groups:
        waiting, problems = [], {}
        for step, paths in groups:
            try:
                good = studio.normalize(_merge_fields(good, raw, paths))
            except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
                waiting.append((step, paths))
                problems.setdefault(step, str(exc) if isinstance(exc, ValueError)
                                    else "Complete the required fields in this step.")
        if len(waiting) == len(groups):
            break
        groups = waiting
    found = [{"step": step, "message": message} for step, message in problems.items()] if groups else []
    if not found:
        try:
            studio.normalize(raw)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            found.append({"step": "advanced", "message": str(exc) if isinstance(exc, ValueError)
                          else "Complete the required fields in this step."})
    return found


def save_step(db, event, expected, incoming, step, actor, invalid=None):
    saved = state(db, event, create=True)
    saved.resume_step = step
    old = {key: value for key, value in studio.revision(db, event).config.items() if key in studio.defaults()}
    allowed = STEPS[step]
    if step == "advanced":
        # The full configuration is editable, while replacing the fixture list
        # remains its own Save Schedule operation.
        allowed = tuple(set(studio.defaults()) - {"fixtures", "generation"}) + ("generation.objectives", "generation.rewards")
    patch = _merge_fields(old, incoming, allowed)
    if step == "event" and patch["kind"] != "live":
        patch.update(objective_scope="fixture", tournament_objectives=[])
    issues = None
    try:
        if invalid:
            raise ValueError("Correct the incomplete fields to finish this step.")
        normalized = studio.normalize(patch)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        issues = str(exc) if isinstance(exc, ValueError) else "Complete the required fields in this step."
        saved.incomplete = {**(saved.incomplete or {}), step: {"config": patch, "fields": invalid or {}}}
        saved.completed = [name for name in (saved.completed or []) if name != step]
        if saved.last_step == step:
            saved.last_step = (saved.completed or [None])[-1]
        studio.save(db, event, expected, old, actor, "save_incomplete")
        return issues
    studio.save(db, event, expected, normalized, actor, "save_step")
    saved.incomplete = {key: value for key, value in (saved.incomplete or {}).items() if key != step}
    if step == "timing":
        try:
            start = schedule.utc_instant(patch["opens_at"], patch["timezone"])
            end = schedule.utc_instant(patch["closes_at"], patch["timezone"])
            if end <= start:
                raise ValueError("The end date must follow the start date.")
        except ValueError as exc:
            issues = str(exc)
    if issues:
        saved.completed = [name for name in (saved.completed or []) if name != step]
        if saved.last_step == step:
            saved.last_step = (saved.completed or [None])[-1]
    else:
        saved.completed = list(dict.fromkeys([*(saved.completed or []), step]))
        saved.last_step = step
    return issues


def save_schedule(db, event, expected, config, actor, confirmed, *, schedule_only=True):
    old = studio.revision(db, event).config
    if schedule_only:
        config = _merge_fields(studio.normalize(old), config, ("schedule", "fixtures", "generation.schedule"))
        if "schedule" in studio.stale(config):
            raise ValueError("Save Event and Dates, then regenerate the schedule using those saved settings.")
    if old["fixtures"] and old["fixtures"] != config["fixtures"] and not confirmed:
        raise ValueError("Confirm replacement of the existing saved schedule.")
    schedule.validate(config, config["fixtures"])
    studio.save(db, event, expected, config, actor, "save_schedule")
    saved = state(db, event, create=True)
    saved.completed = list(dict.fromkeys([*(saved.completed or []), "schedule"]))
    saved.incomplete = {key: value for key, value in (saved.incomplete or {}).items() if key != "schedule"}
    saved.last_step = "schedule"


def participants(db, event):
    existing = set(db.scalars(select(StudioEnrollment.user_id).where(StudioEnrollment.event_id == event.id)))
    existing.update(db.scalars(select(StudioParticipant.user_id).where(
        StudioParticipant.event_id == event.id, StudioParticipant.user_id.is_not(None))))
    return existing


def _rooms(event, db):
    return db.execute(select(StudioCompetition.id).where(StudioCompetition.event_id == event.id))


def _saved_fee_rows(db, event_id):
    return db.scalars(select(StudioEntryReceipt).where(StudioEntryReceipt.event_id == event_id)
                      .order_by(StudioEntryReceipt.user_id, StudioEntryReceipt.ledger_id)).all()


def fee_rows(db, event):
    from services.event_studio_entry import ASSETS

    saved = _saved_fee_rows(db, event.id)
    tracked = {row.ledger_id for row in saved}
    desc = f"Live Event {event.id} entry fee"
    # A charge written by the earlier release has an immutable balance-log
    # receipt but no cancellation policy. Preserve the terms from that release.
    prior = db.execute(select(ActivityLog.id, ActivityLog.user_id, ActivityLog.coins_change, ActivityLog.gems_change)
                       .where(ActivityLog.action == "event_entry_fee", ActivityLog.detail == desc))
    for ledger, user_id, coins, gems in prior:
        if ledger in tracked:
            continue
        amounts = {"coins": -(coins or 0), "gems": -(gems or 0)}
        saved.append(StudioEntryReceipt(ledger_id=ledger, event_id=event.id, user_id=user_id,
                                       assets={key: amounts[key] for key in ASSETS if amounts[key] > 0},
                                       refund_on_cancel=0))
    return saved


def impact(db, event):
    enrolled = select(StudioEnrollment.id).where(StudioEnrollment.event_id == event.id)
    rooms = select(StudioCompetition.id).where(StudioCompetition.event_id == event.id)
    humans = select(StudioParticipant.id).where(StudioParticipant.event_id == event.id)
    from services.event_studio_play import PENDING
    game_counts = db.execute(select(StudioGame.status, func.count()).where(
        StudioGame.enrollment_id.in_(enrolled)).group_by(StudioGame.status)).all()
    fixture_counts = db.execute(select(StudioFixture.status, func.count()).where(
        StudioFixture.competition_id.in_(rooms)).group_by(StudioFixture.status)).all()
    matches = sum(count for _, count in [*game_counts, *fixture_counts])
    unresolved = sum(count for status, count in [*game_counts, *fixture_counts] if status in PENDING)
    outstanding = (db.scalar(select(func.count(StudioEntitlement.id)).where(
                       StudioEntitlement.enrollment_id.in_(enrolled), StudioEntitlement.claimed_at.is_(None))) +
                   db.scalar(select(func.count(StudioCompetitionReward.id)).where(
                       StudioCompetitionReward.participant_id.in_(humans), StudioCompetitionReward.claimed_at.is_(None))))
    fees = fee_rows(db, event)
    return {"participants": len(participants(db, event)), "matches": matches, "unresolved": unresolved,
            "rewards": outstanding,
            "coins_paid": sum(row.assets.get("coins", 0) for row in fees),
            "gems_paid": sum(row.assets.get("gems", 0) for row in fees),
            "coins_refund": sum(row.assets.get("coins", 0) for row in fees if row.refund_on_cancel and not row.refunded_at),
            "gems_refund": sum(row.assets.get("gems", 0) for row in fees if row.refund_on_cancel and not row.refunded_at)}


def refund(db, event, now, *, user_ids=None):
    from services.activity_service import log_activity
    from services.economy_transactions import lock_user_for_update

    for row in _saved_fee_rows(db, event.id):
        if user_ids is not None and row.user_id not in user_ids:
            continue
        if not row.refund_on_cancel or row.refunded_at:
            continue
        user = lock_user_for_update(db, db.get(User, row.user_id))
        coins, gems = row.assets.get("coins", 0), row.assets.get("gems", 0)
        if max((user.total_coins or 0) + coins, (user.total_gems or 0) + gems) > 2_147_483_647:
            raise ValueError(f"The refund for user {user.id} would exceed wallet capacity.")
        user.total_coins = (user.total_coins or 0) + coins
        user.total_gems = (user.total_gems or 0) + gems
        receipt = log_activity(db, user.id, "event_cancellation_refund",
                               f"Live Event {event.id} entry charge {row.ledger_id}",
                               coins_change=coins, gems_change=gems)
        db.flush()
        row.refunded_at, row.refund_ledger_id = now, receipt.id


def queue_notice(db, event, action, now, *, recipients=None):
    body = {"pause": "The event is paused. Your registration and match progress are saved.",
            "resume": "Play has resumed. Open the event for its updated deadlines.",
            "cancel": "The event has been cancelled. Your completed results and earned rewards remain available."}
    ids = recipients if recipients is not None else participants(db, event)
    db.add_all(StudioLifecycleNotice(event_id=event.id, user_id=user_id,
                                    notice=f"{event.name}: {body[action]}", due_at=now)
               for user_id in ids)


def edit_presentation(db, event, expected, config, name, actor, now):
    if not event.published_number or expected != event.draft_number:
        raise studio.Conflict("The event changed. Reload it before saving.")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
        raise ValueError("Enter an event name of up to 120 characters.")
    published = studio.revision(db, event, published=True).config
    edits = {field: config[field] for field in PRESENTATION}
    studio.normalize({**studio.defaults(), **edits})
    saved = state(db, event, create=True)
    before = {field: public_config(db, event, published).get(field) for field in PRESENTATION}
    before["name"] = event.name
    # The player limit lives beside these fields and has its own operation.
    saved.presentation = {**(saved.presentation or {}), **edits}
    event.name = name.strip()
    # Advance the admin version without moving any player's pinned rules.
    previous = studio.revision(db, event).config
    event.draft_number += 1
    studio._record(db, event, actor, "presentation", previous)
    db.add(StudioAudit(event_id=event.id, actor=actor, action="presentation",
                       detail={"before": before, "after": {**edits, "name": event.name}}, created_at=now))


def revise_publication(db, event, expected, config, actor, now, *, confirmed, reviewed, apply=False):
    if not event.published_number or expected != event.draft_number:
        raise studio.Conflict("The event changed. Reload it before recording the revision.")
    scope = impact(db, event)
    if not confirmed or reviewed != studio.digest(scope):
        raise ValueError("Review and confirm the current participant, fixture and reward impact.")
    published = studio.revision(db, event, published=True).config
    config = studio.normalize(config)
    modified = sorted(key for key in config if config[key] != published.get(key))
    if apply:
        if scope["participants"] or scope["matches"] or _rooms(event, db).first() or event.status not in studio.OPEN_STATUSES:
            raise ValueError("This change needs a new edition because the current event has entries, fixtures or history.")
        studio.check_publication_rollout(config)
        frozen, opens, closes, _ = studio.validate_publish(db, config, now)
        studio._publish_revision(db, event, frozen, opens, closes, actor, now)
        event.delay_seconds = 0
        saved = state(db, event)
        if saved and saved.presentation:
            # The new publication states its own limit.
            saved.presentation = {key: value for key, value in saved.presentation.items()
                                  if key not in ("max_users", "unlimited_players")}
    else:
        event.draft_number += 1
        studio._record(db, event, actor, "proposed_revision", config)
    db.add(StudioAudit(event_id=event.id, actor=actor, action="published_revision",
                       detail={"impact": scope, "changed": modified, "applied": apply}, created_at=now))


def edit_fixture_window(db, event, scope, identifier, version, opens, deadline, actor, reason, now):
    """Validate an unplayed fixture against its own campaign or room schedule."""
    from services import event_studio_competition as competitions, event_studio_play as play

    reason = reason.strip()
    if not reason or len(reason) > 500:
        raise ValueError("Enter an operations reason of up to 500 characters.")
    if event.status not in ("scheduled", "live", "paused"):
        raise ValueError("Fixture windows can be edited while the event is scheduled, running, or paused.")
    if scope == "competition":
        fixture, room, actual_event, config = competitions._fixture(db, identifier, write=True)
        if actual_event.id != event.id:
            raise ValueError("This fixture is outside the event.")
        siblings = [row for row, _ in competitions._rows(db, room)]
    elif scope == "campaign":
        entry = db.scalar(select(StudioEnrollment).join(StudioGame)
                          .where(StudioGame.id == identifier, StudioEnrollment.event_id == event.id))
        if entry is None:
            raise ValueError("This fixture is outside the event.")
        fixture = studio.lock(db, StudioGame, identifier)
        config = db.get(StudioRevision, (entry.event_id, entry.revision)).config
        siblings = list(db.scalars(select(StudioGame).where(StudioGame.enrollment_id == entry.id)))
    else:
        raise ValueError("Choose a valid fixture type.")
    if not fixture or fixture.version != version:
        raise studio.Conflict("The fixture changed. Review its latest window before saving.")
    if config["kind"] != "live" or fixture.status not in ("locked", "scheduled") or fixture.started_at:
        raise ValueError("Only unplayed Live Event fixtures can be edited.")
    zone = config["timezone"]
    new_open, new_deadline = schedule.utc_instant(opens, zone), schedule.utc_instant(deadline, zone)
    if new_deadline <= (event.paused_at or now):
        raise ValueError("The fixture deadline must be in the future.")
    windows = {row.fixture_key: (row.opens_at, row.deadline) for row in siblings}
    windows[fixture.fixture_key] = (new_open, new_deadline)
    shift = timedelta(seconds=event.delay_seconds)
    rows = []
    for original in config["fixtures"]:
        key = original["key"]
        start, end = windows.get(key, (schedule.utc_instant(original["opens_at"], zone) + shift,
                                      schedule.utc_instant(original["deadline"], zone) + shift))
        rows.append({**original, "opens_at": schedule.utc_text(start), "deadline": schedule.utc_text(end)})
    schedule.validate({**config, "opens_at": schedule.utc_text(event.opens_at),
                       "closes_at": schedule.utc_text(event.closes_at)}, rows)
    before = {"opens_at": schedule.utc_text(fixture.opens_at), "deadline": schedule.utc_text(fixture.deadline)}
    fixture.due_at = new_open if fixture.due_at == fixture.opens_at else new_deadline
    fixture.opens_at, fixture.deadline = new_open, new_deadline
    fixture.version += 1
    if scope == "campaign" and fixture.status != "locked" and entry.team_key in (fixture.home, fixture.away):
        play.notices.enqueue(db, fixture, config, now)
    db.add(StudioAudit(event_id=event.id, actor=actor, action="edit_fixture_window",
                       detail={"scope": scope, "fixture": identifier, "reason": reason, "before": before,
                               "after": {"opens_at": schedule.utc_text(new_open),
                                         "deadline": schedule.utc_text(new_deadline)}}, created_at=now))
