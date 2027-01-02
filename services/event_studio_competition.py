"""Canonical Live Event tournaments and their registration, fixtures and claims."""

from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest, digest as hmac_digest
import re
from secrets import token_hex, randbelow
import os
from types import SimpleNamespace

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import defer

from models import User
from models_events import (
    StudioAudit, StudioAwardMedia, StudioCompetition, StudioCompetitionNotice, StudioCompetitionReward, StudioCompetitionXP,
    StudioContribution, StudioEnrollment, StudioEvent, StudioFixture, StudioFixtureResult,
    StudioHonourSnapshot, StudioLobbyCard, StudioLobbyPolicy, StudioMatchPicker, StudioParticipant, StudioRevision,
    StudioStarClaim, StudioTeamPerformance,
)
from services import competition_ai, event_studio_brackets as brackets
from services import event_studio_broadcast as broadcast
from services import cipl_picks as picks, event_studio as studio, event_studio_cricket as cricket
from services import event_studio_group as group, event_studio_insights as insights, event_studio_manager as manager
from services import event_studio_dressing as dressing, event_studio_items as inventory, event_studio_predictor as predictor
from services import event_studio_awards as awards, event_studio_entry as paid_entry
from services import event_studio_participation as participation, event_studio_seats as event_seats
from services import event_studio_commands as commands, event_studio_series as real_series
from services import event_studio_star_shop as star_shop, event_studio_stats as cricket_stats
from services import event_studio_objectives as goals, event_studio_pass as event_pass, event_studio_play as legacy
from services import event_studio_progress as progression, event_studio_rules as rules, event_studio_schedule as schedule
from services.activity_service import log_activity
from services.economy_transactions import lock_user_for_update
from services.match_state_store import A_INNINGS_BREAK
from services.subscription_service import get_tier

PENDING = ("locked", "scheduled", "in_progress", "simulating")
FIRST_FIXTURE_BUFFER = timedelta(minutes=30)
SETUP_PICKERS = ("setup_home", "setup_away")
LINEUP_ACTIONS = frozenset(("xi", "select", "edit", "toggle", "numbers", "swap", "clear", "captain", "default", "confirm"))
FIXTURE_TYPES = ("automatic", "ciplbot", "cipl")


class CompetitionUnavailable(ValueError):
    """A saved link or worker item points to something removed from play."""


def mode_enabled(config, mode):
    if not goals.tournament(config) or mode not in config["competition"]["modes"]:
        return False
    return mode == "solo" or (studio.flag("MULTIPLAYER") and
                              (config["format"] != "ODI" or studio.flag("MULTIPLAYER_ODI")))


def mode_reason(config, mode):
    name = "Solo" if mode == "solo" else "Multiplayer"
    if mode not in config["competition"]["modes"]:
        return f"{name} is disabled in this event’s published settings."
    missing = studio.missing_rollout("live", config["format"])
    if mode == "multi":
        missing.extend(f"EVENT_STUDIO_{key}" for key in
                       (("MULTIPLAYER", "MULTIPLAYER_ODI") if config["format"] == "ODI" else ("MULTIPLAYER",))
                       if not studio.flag(key))
        if config["schedule"]["preset"] == "survival":
            return "Survival League is available in Solo."
    return f"{name} is unavailable until {', '.join(missing)} is enabled." if missing else None


def _human_capacity(config):
    teams = len(config["snapshot"])
    limit = event_seats.limit(config)
    return min(teams if limit is None else limit, teams, config["competition"].get("max_humans") or teams)


def _audit(db, event_id, actor, action, now, **detail):
    db.add(StudioAudit(event_id=event_id, actor=str(actor), action=action,
                       detail=detail, created_at=now))


def membership(db, event, user_id):
    return db.scalar(select(StudioParticipant).filter_by(event_id=event.id,
                     revision=event.published_number, user_id=user_id))


def _config(db, competition):
    return db.get(StudioRevision, (competition.event_id, competition.revision)).config


def _entries(db, competition):
    return db.scalars(select(StudioParticipant).filter_by(competition_id=competition.id)
                      .order_by(StudioParticipant.id)).all()


def _human_side(db, competition, user_id):
    return db.scalar(select(StudioParticipant).filter_by(competition_id=competition.id, user_id=user_id))


def _event(db, event_id, *, lock=False, include_deleted=False):
    event = studio.lock(db, StudioEvent, event_id) if lock else db.get(StudioEvent, event_id)
    if not event or not event.published_number or event.status == "deleted" and not include_deleted:
        raise CompetitionUnavailable("Live Event is unavailable.")
    return event


def _registration_open(event, config, now):
    return (event.status in studio.OPEN_STATUSES and event.opens_at <= now < legacy._cutoff(event, config)
            and studio.allowed("live", config["format"]))


def _entrant(user):
    if not user or user.is_banned or user.needs_debut:
        raise ValueError("Complete /debut with an active account to join.")


def _reserve(db, event, config, competition, user, team, now, *, consent=False):
    _entrant(user)
    if not _registration_open(event, config, now):
        raise ValueError("Enrollment is closed.")
    if db.scalar(select(StudioEnrollment.id).filter_by(event_id=event.id, user_id=user.id)):
        raise studio.Conflict("You already have a legacy entry in this event.")
    prior = membership(db, event, user.id)
    if prior and prior.competition_id != competition.id:
        raise studio.Conflict("You already have an entry in this event.")
    template = config["schedule"].get("template")
    if template == "mystery":
        if team is not None or consent is not True:
            raise ValueError("Confirm that the server will assign your Mystery franchise.")
        if prior:
            return prior
        occupied_teams = set(db.scalars(select(StudioParticipant.team_key).filter_by(competition_id=competition.id)))
        seats = set(config["snapshot"]) - occupied_teams
        if not seats:
            raise ValueError("No Mystery franchise seats are available.")
        secret = bytes.fromhex(config["mystery_seed"])
        team = min(seats, key=lambda key: hmac_digest(secret, f"{user.id}:{key}".encode(), "sha256"))
    if template == "champions" and config.get("previous_edition"):
        if not manager.is_champion(db, user.id, config["previous_edition"]["id"]):
            raise ValueError("Entry requires a verified trophy from the listed Champions League qualifier.")
    if team not in config["snapshot"] or (config["schedule"]["preset"] == "survival"
                                           and team != config["teams"][0]["key"]):
        raise ValueError("Choose an available franchise.")
    if prior and prior.team_key == team:
        return prior
    occupied = db.scalar(select(StudioParticipant.id).filter_by(competition_id=competition.id, team_key=team))
    if occupied:
        raise studio.Conflict("Another manager has claimed that franchise.")
    if prior:
        prior.team_key = team
        return prior
    if competition.kind == "multi" and len(_entries(db, competition)) >= _human_capacity(event_seats.current(db, event, config)):
        raise ValueError("This lobby has reached its human manager capacity.")
    event_seats.check(db, event, config)
    user = participation.check(db, user, event.id, now)
    # The last thing before the seat exists: a refused membership or an unaffordable
    # fee raises here, and switching franchises above never charges twice.
    paid_entry.admit(db, user, config, event.id, now)
    entry = StudioParticipant(competition_id=competition.id, event_id=event.id, revision=competition.revision,
                              user_id=user.id, team_key=team, joined_at=now)
    db.add(entry)
    db.flush()
    return entry


def create(db, user, event_id, mode, team, now, *, chat_id=None, visibility=None, consent=False, clock=None):
    event = _event(db, event_id, lock=True)
    now = clock() if clock else now
    config = studio.revision(db, event, published=True).config
    _entrant(user)
    prior = membership(db, event, user.id)
    if prior:
        competition = db.get(StudioCompetition, prior.competition_id)
        if competition.kind == mode:
            return competition
        raise studio.Conflict("You already have an entry in this event.")
    if db.scalar(select(StudioEnrollment.id).filter_by(event_id=event.id, user_id=user.id)):
        raise studio.Conflict("You already have a legacy entry in this event.")
    if mode not in ("solo", "multi") or not goals.tournament(config):
        raise ValueError("Choose a participation mode for this Live Event.")
    reason = mode_reason(config, mode)
    if reason or not _registration_open(event, config, now):
        raise ValueError(reason or "Enrollment is closed.")
    user = participation.check(db, user, event.id, now)
    until = _registration_until(event, config, now) if mode == "multi" else now
    if mode == "multi" and until + FIRST_FIXTURE_BUFFER > legacy._cutoff(event, config):
        raise ValueError("There is not enough time for the full registration hour and first fixture.")
    use_policy = mode == "multi" and config["competition"].get("lobby_v2")
    if visibility is not None and (not use_policy or visibility not in ("public", "private")):
        raise ValueError("Choose a supported lobby visibility.")
    default_visibility = config["competition"].get("lobby_visibility", "context")
    visibility = visibility or (default_visibility if default_visibility != "context" else
                                "public" if chat_id is not None and mode == "multi" else "private")
    if use_policy and visibility == "private":
        chat_id = None
    competition = StudioCompetition(event_id=event.id, revision=event.published_number,
                                    kind=mode, host_id=user.id, chat_id=chat_id,
                                    invite=token_hex(12) if mode == "multi" else None,
                                    created_at=now, join_until=until)
    db.add(competition)
    db.flush()
    commands.assign_instance(db, competition, event)
    if use_policy:
        policy = StudioLobbyPolicy(competition_id=competition.id, visibility=visibility, invite_nonce=token_hex(12))
        competition.invite = _invite_hash(_lobby_code(policy))
        db.add(policy)
    if competition.chat_id is not None and mode == "multi":
        db.add(StudioLobbyCard(competition_id=competition.id, due_at=now))
    entry = _reserve(db, event, config, competition, user, team, now, consent=consent)
    _audit(db, event.id, user.id, "competition_created", now, competition=competition.id, mode=mode, team=entry.team_key)
    if mode == "solo":
        _start(db, competition, event, config, now)
    return competition


def _room(db, room_id, *, write=False):
    row = db.get(StudioCompetition, room_id)
    if not row:
        raise CompetitionUnavailable("Competition is unavailable.")
    event = _event(db, row.event_id, lock=write)
    if write:
        row = studio.lock(db, StudioCompetition, row.id)
        if row.kind == "multi" and row.chat_id and row.status == "lobby" and not db.get(StudioLobbyCard, row.id):
            db.add(StudioLobbyCard(competition_id=row.id, due_at=row.created_at))
    return row, event, _config(db, row)


def _registration_until(event, config, now):
    """When a new lobby stops waiting for friends. A longer wait ends when the first match opens."""
    hour = now + timedelta(minutes=60)
    wanted = now + timedelta(minutes=config["competition"]["registration_minutes"])
    if wanted <= hour:
        return wanted
    first = min(schedule.utc_instant(row["opens_at"], config["timezone"]) for row in config["fixtures"])
    return min(wanted, max(hour, first + timedelta(seconds=event.delay_seconds)))


def _invite_hash(code):
    return sha256(code.encode()).hexdigest()[:32]


def _lobby_code(policy):
    from config import BOT_TOKEN

    return hmac_digest(BOT_TOKEN.encode(), f"live-event:{policy.invite_nonce}".encode(), "sha256").hex()[:24]


def _room_access(db, row, user, *, invite=None, chat_id=None, now):
    _entrant(user)
    actor = _human_side(db, row, user.id)
    policy = db.get(StudioLobbyPolicy, row.id)
    if actor:
        return actor
    credential = _invite_hash(invite) if policy and isinstance(invite, str) else invite
    if row.status == "lobby" and (not policy or now < row.join_until) and (policy and policy.visibility == "public"
                                  or chat_id is not None and chat_id == row.chat_id
                                  or isinstance(credential, str) and row.invite and compare_digest(credential, row.invite)):
        return None
    raise ValueError("Use a valid lobby invitation or open the lobby in its hosting group.")


def _by_invite(db, invite):
    if not isinstance(invite, str) or not re.fullmatch(r"[a-f0-9]{24}", invite):
        raise ValueError("Enter a valid lobby code.")
    key = db.scalar(select(StudioCompetition.id).where(StudioCompetition.status == "lobby",
                           StudioCompetition.invite.in_((invite, _invite_hash(invite)))))
    if key is None:
        raise ValueError("Lobby invitation is unavailable.")
    return key


def public_lobbies(db, user, now):
    _entrant(user)
    rows = db.execute(select(StudioCompetition, StudioEvent).join(StudioLobbyPolicy)
        .join(StudioEvent, StudioEvent.id == StudioCompetition.event_id)
        .where(StudioLobbyPolicy.visibility == "public", StudioCompetition.status == "lobby",
               StudioCompetition.join_until > now, StudioEvent.status.in_(studio.OPEN_STATUSES))
        .order_by(StudioCompetition.join_until, StudioCompetition.id).limit(30)).all()
    return [{"id": room.id, "event_id": event.id, "name": event.name, "closes_at": schedule.utc_text(room.join_until)}
            for room, event in rows if _registration_open(event, _config(db, room), now)]


def lobby(db, user, room_id=None, *, invite=None, chat_id=None, now):
    row, event, config = _room(db, room_id if room_id is not None else _by_invite(db, invite))
    actor = _room_access(db, row, user, invite=invite, chat_id=chat_id, now=now)
    return _lobby_view(db, row, event, config, actor, user, now)


def _lobby_view(db, row, event, config, actor, user, now):
    entries = {p.team_key: p for p in _entries(db, row)}
    names = {user_id: (f"@{handle}" if row.started_at and handle else first_name or handle or "Manager")
             for user_id, first_name, handle in db.execute(
        select(User.id, User.first_name, User.username)
        .where(User.id.in_([p.user_id for p in entries.values() if p.user_id])))}
    policy = db.get(StudioLobbyPolicy, row.id)
    ready = set(policy.ready) if policy else set()
    invite = (_lobby_code(policy) if policy else row.invite) if (
        row.status == "lobby" and (user.id == row.host_id or policy and policy.visibility == "public")) else None
    username = os.getenv("BOT_USERNAME", "").strip().lstrip("@")
    return {"id": row.id, "event_id": event.id, "name": event.name, "kind": row.kind, "status": row.status,
            "invite_url": f"https://t.me/{username}?start=eventlobby_{invite}" if invite and username else None,
            "version": row.version, "invite": invite, "maximum": _human_capacity(event_seats.current(db, event, config)),
            "entry_fee": paid_entry.fee(config), "entry_requirement": paid_entry.describe(config),
            "ai_fill": config["competition"].get("ai_fill", True),
            "features": {"ready": bool(policy), "visibility": policy.visibility if policy else None,
                         "ready_count": len(ready), "host": names.get(row.host_id),
                         "mystery": config["schedule"].get("template") == "mystery",
                         "transfer_pending": bool(policy and actor and policy.transfer_to == actor.team_key)},
            "join_until": schedule.utc_text(row.join_until), "timezone": config["timezone"],
            "is_host": row.host_id == user.id, "my_team": actor.team_key if actor else None,
            "can_join": row.status == "lobby" and now < row.join_until and _registration_open(event, config, now)
                        and mode_enabled(config, "multi"),
            "early_start": config["competition"]["early_start"], "minimum": config["competition"]["min_humans"],
            "ai_count": len(config["snapshot"]) - sum(bool(p.user_id) for p in entries.values()),
            "teams": [{"key": key, "name": team["name"], "owner": names.get(entries[key].user_id) if key in entries else None,
                       "ready": key in ready}
                      for key, team in config["snapshot"].items()]}


def change_lobby(db, user, room_id, action, now, *, team=None, invite=None, chat_id=None, version=None, consent=False, clock=None):
    row, event, config = _room(db, room_id, write=True)
    now = clock() if clock else now
    actor = _room_access(db, row, user, invite=invite, chat_id=chat_id, now=now)
    policy = db.get(StudioLobbyPolicy, row.id)
    if row.status != "lobby":
        if action == "claim" and actor or action == "start" and row.host_id == user.id and row.started_at:
            return _lobby_view(db, row, event, config, actor, user, now)
        raise studio.Conflict("Registration has ended.")
    if action == "claim" and not mode_enabled(config, "multi"):
        raise ValueError(mode_reason(config, "multi"))
    if action != "cancel" and (now >= row.join_until or not _registration_open(event, config, now)):
        raise ValueError("Registration is no longer open.")
    if action not in ("claim", "release") and version != row.version:
        raise studio.Conflict("The lobby changed. Review its latest seats before confirming.")
    if action == "claim":
        if actor and actor.team_key == team:
            return _lobby_view(db, row, event, config, actor, user, now)
        prior_team = actor.team_key if actor else None
        actor = _reserve(db, event, config, row, user, team, now, consent=consent)
        if policy and prior_team:
            policy.ready = [key for key in policy.ready if key != prior_team]
            if policy.transfer_to == prior_team:
                policy.transfer_to = None
        if config["competition"].get("auto_start_full", True) and len(_entries(db, row)) == len(config["snapshot"]):
            _start(db, row, event, config, now)
    elif action == "release":
        if config["schedule"].get("template") == "mystery":
            raise ValueError("Mystery franchise assignments stay fixed through registration.")
        if row.host_id == user.id:
            raise ValueError("The host can close the lobby before it starts.")
        if not actor:
            return _lobby_view(db, row, event, config, actor, user, now)
        if policy:
            policy.ready = [key for key in policy.ready if key != actor.team_key]
            if policy.transfer_to == actor.team_key:
                policy.transfer_to = None
        from services.event_studio_operations import refund
        refund(db, event, now, user_ids={user.id})
        db.delete(actor)
        db.flush()
        actor = None
    elif action in ("ready", "unready", "offer_host", "accept_host"):
        if not policy or not actor:
            raise ValueError("Join this lobby before changing its settings.")
        if action in ("ready", "unready"):
            keys = set(policy.ready)
            keys.discard(actor.team_key)
            if action == "ready":
                keys.add(actor.team_key)
            policy.ready = sorted(keys)
        elif action == "offer_host":
            if row.host_id != user.id or team == actor.team_key or team not in {p.team_key for p in _entries(db, row)}:
                raise ValueError("The host can offer transfer to a registered manager.")
            policy.transfer_to = team
        elif policy.transfer_to == actor.team_key:
            row.host_id, policy.transfer_to = user.id, None
        else:
            raise ValueError("There is no pending host transfer for you.")
    elif action in ("start", "cancel"):
        if row.host_id != user.id:
            raise ValueError("Only the lobby host can do that.")
        if action == "start":
            if not config["competition"]["early_start"]:
                raise ValueError("The lobby starts when registration closes.")
            _start(db, row, event, config, now)
        else:
            _cancel(db, row, now)
            group.enqueue(db, row, config, "lobby:cancelled", f"{event.name}: lobby closed.", now)
            actor = None
    else:
        raise ValueError("Unknown lobby action.")
    row.version += 1
    _audit(db, event.id, user.id, f"lobby_{action}", now, competition=row.id, team=team)
    return _lobby_view(db, row, event, config, actor, user, now)


def _cancel(db, row, now):
    from services.event_studio_operations import refund

    participants = {seat.user_id for seat in _entries(db, row) if seat.user_id}
    if participants:
        refund(db, db.get(StudioEvent, row.event_id), now, user_ids=participants)
    row.status = "cancelled"
    row.closed_at = now
    row.version += 1
    db.execute(delete(StudioParticipant).where(StudioParticipant.competition_id == row.id))


def _start(db, row, event, config, now):
    if row.status != "lobby":
        return
    if event.status not in studio.OPEN_STATUSES or now >= legacy._cutoff(event, config):
        raise ValueError("The event has closed registration.")
    humans = _entries(db, row)
    minimum = config["competition"]["min_humans"] if row.kind == "multi" else 1
    if len(humans) < minimum or not any(p.user_id == row.host_id for p in humans):
        raise ValueError(f"At least {minimum} human franchise manager(s), including the host, must claim seats.")
    owned = {part.team_key for part in humans}
    ai_teams = config["snapshot"].keys() - owned
    if row.kind == "multi" and ai_teams and not config["competition"].get("ai_fill", True):
        raise ValueError("AI filling is disabled. Start after all franchises are claimed.")
    competition_ai.assign(db, row, config, ai_teams)
    for key in ai_teams:
        db.add(StudioParticipant(competition_id=row.id, event_id=event.id, revision=row.revision,
                                 team_key=key, joined_at=now))
    commands.assign_instance(db, row, event)
    taken = commands._league_commands(db)
    for number, template in enumerate(config["fixtures"], 1):
        home, away = template["home"], template["away"]
        locked = ":" in home or ":" in away
        shift = timedelta(seconds=event.delay_seconds)
        opens = schedule.utc_instant(template["opens_at"], config["timezone"]) + shift
        deadline = schedule.utc_instant(template["deadline"], config["timezone"]) + shift
        fixture = StudioFixture(competition_id=row.id, fixture_key=template["key"], opens_at=opens, deadline=deadline,
                             due_at=opens if locked or not ({home, away} & owned) else deadline,
                             home=None if locked else home, away=None if locked else away,
                             status="locked" if locked else "scheduled", seed=token_hex(32), match_number=number)
        commands.assign_fixture(db, fixture, row, owned, taken=taken)
        db.add(fixture)
    row.status = "running"
    row.started_at = now
    row.version += 1
    predictor.invalidate(db, row, config, now)
    if row.kind == "multi" and config["notifications"]["enabled"]:
        db.add_all([StudioCompetitionNotice(competition_id=row.id, user_id=p.user_id, created_at=now) for p in humans])
    group.enqueue(db, row, config, "lobby:started",
                  f"{event.name} has started with {len(humans)} human managers and "
                  f"{len(config['snapshot']) - len(humans)} AI managers.", now)
    _audit(db, event.id, "system", "competition_started", now, competition=row.id, humans=len(humans))
    db.flush()
    if row.kind == "multi" and row.chat_id and config["competition"].get("group_engagement"):
        for fixture, _ in _rows(db, row):
            if fixture.home in owned and fixture.away in owned:
                group.schedule_fixture(db, row, fixture, config, event, now)


def expire_lobby(db, room_id, now, *, clock=None):
    try:
        row, event, config = _room(db, room_id, write=True)
    except CompetitionUnavailable:
        return
    now = clock() if clock else now
    if row.status != "lobby" or now < row.join_until or event.status == "paused":
        return
    humans = len(_entries(db, row))
    if (event.status not in studio.OPEN_STATUSES or now >= legacy._cutoff(event, config)
            or humans < config["competition"]["min_humans"]
            or not config["competition"].get("ai_fill", True) and humans < len(config["snapshot"])):
        _cancel(db, row, now)
        group.enqueue(db, row, config, "lobby:cancelled", f"{event.name}: registration closed without a start.", now)
        _audit(db, event.id, "system", "registration_expired", now, competition=row.id)
    else:
        _start(db, row, event, config, now)


def save_lobby_message(db, room_id, chat_id, message_id):
    row = studio.lock(db, StudioCompetition, room_id)
    if row and row.chat_id == chat_id:
        row.message_id = message_id


def _rows(db, room):
    return db.execute(select(StudioFixture, StudioFixtureResult)
                      .options(defer(StudioFixture.state), defer(StudioFixture.seed))
                      .outerjoin(StudioFixtureResult, StudioFixtureResult.fixture_id == StudioFixture.id)
                      .where(StudioFixture.competition_id == room.id)
                      .order_by(StudioFixture.opens_at, StudioFixture.id)).all()


def _fixture(db, fixture_id, *, write=False):
    # SQLite reserves the database writer before any fixture reads. Otherwise a
    # parallel worker can read while the first settles and fail upgrading its
    # read lock. Row-locking databases retain the event → room → fixture order.
    sqlite_write = write and db.get_bind().dialect.name == "sqlite"
    row = studio.lock(db, StudioFixture, fixture_id) if sqlite_write else db.get(StudioFixture, fixture_id)
    if not row:
        raise CompetitionUnavailable("Fixture is unavailable.")
    room, event, config = _room(db, row.competition_id, write=write)
    if write and not sqlite_write:
        row = studio.lock(db, StudioFixture, fixture_id)
    return row, room, event, config


def _managers(db, room, row):
    return {p.team_key: p for p in _entries(db, room) if p.user_id is not None and p.team_key in (row.home, row.away)}


def _fixture_player(db, room, row, user):
    _entrant(user)
    actor = _human_side(db, room, user.id)
    if not actor or actor.team_key not in (row.home, row.away):
        raise ValueError("Only a captain in this fixture can play.")
    return actor


def _round_open(db, room, row, config):
    template = rules.fixture_rows(config)
    round_no = template[row.fixture_key]["round"]
    return all(result is not None for other, result in _rows(db, room) if template[other.fixture_key]["round"] < round_no)


def _window(event, row, now):
    return event.status in studio.OPEN_STATUSES and row.opens_at <= now < row.deadline


def team_cards(config, team_key):
    team = config["snapshot"][team_key]
    return {"key": team_key, "name": team["name"], "crest": team.get("logo_url"),
            "eligible": config["schedule"]["preset"] != "survival" or config["teams"][0]["key"] == team_key,
            "venue": team.get("home_venue") or next((r.get("venue") for r in config["fixtures"] if r["home"] == team_key), None),
            "ovr": round(sum(p["rating"] for p in team["default_xi"]) / len(team["default_xi"]), 1),
            "squad": [{key: p.get(key) for key in ("name", "version", "category", "rating", "roster_id", "is_overseas")}
                      for p in team["squad"]]}


def _setup_view(db, room, event, row, config, actor, managers):
    state = row.setup
    team = actor.team_key
    cards = team_cards(config, team)
    opponent = row.away if team == row.home else row.home
    pins = competition_ai.pins(db, room, sides=(opponent,)) if config.get("ai_manager_seed") else {}
    toss = state.get("toss")
    number, template = next((i, item) for i, item in enumerate(config["fixtures"], 1)
                            if item["key"] == row.fixture_key)
    conditions = rules.fixture_rules(config, row.fixture_key)
    accounts = {key: db.get(User, manager.user_id) for key, manager in managers.items()}
    sides = []
    for key in (row.home, row.away):
        account = accounts.get(key)
        automatic = account is None
        username = f"@{account.username}" if account and account.username else None
        sides.append({"key": key, "name": config["snapshot"][key]["name"],
                      "manager": "(BOT)" if automatic else username or account.first_name or "Manager",
                      "telegram_id": account.telegram_id if account else None,
                      "ready": automatic or key in state.get("ready", ()),
                      "confirmed": automatic or key in state.get("xis", {})})
    result = db.get(StudioFixtureResult, row.id) if row.status not in PENDING else None
    bot_xi = []
    if opponent not in managers:
        lineup = legacy._opponent_xi(config["snapshot"][opponent], conditions, "tournament_team")
        bot_xi = [p["name"] for p in _ai_order(db, room, config, {opponent: lineup})[opponent]]
    return {"id": row.id, "version": row.version, "status": row.status,
            "event_id": event.id, "tournament": event.name, "timezone": config["timezone"],
            "match_number": row.match_number or number,
            "round": template["round"], "sides": sides, "result": result.kind if result else None,
            "match_type": FIXTURE_TYPES[len(managers)],
            "host": state.get("host") or (row.home if row.home in managers else row.away),
            "caller": state.get("caller"),
            "ready": team in state.get("ready", ()), "all_ready": set(managers) <= set(state.get("ready", ())),
            "can_call": state.get("caller") == team, "toss": toss, "won_toss": bool(toss and toss["winner"] == team),
            "confirmed_xi": state.get("xis", {}).get(team), "all_confirmed": set(managers) <= set(state.get("xis", {})),
            "draft_xi": state.get("draft_xis", {}).get(team, []),
            "xi_open": team in state.get("xi_open", ()) or team in state.get("draft_xis", {}),
            "captain": state.get("captains", {}).get(team) or next(iter(state.get("xis", {}).get(team, ())), None),
            "team": cards, "fixed_xi": "xi" in config["snapshot"][team],
            "default_xi": [p["roster_id"] for p in config["snapshot"][team]["default_xi"]],
            "opponent": config["snapshot"][opponent]["name"],
            "format": config["format"], "pitch": conditions.get("pitch"), "venue": conditions.get("venue"),
            "weather": conditions.get("weather"),
            "conditions": cricket.fixture_conditions(conditions, row.seed),
            "overseas_limits": [config["min_overseas"], config["max_overseas"]],
            "bot_xi": bot_xi,
            "difficulty": cricket.difficulty(conditions, "tournament_team"),
            "toss_winner_name": config["snapshot"][toss["winner"]]["name"] if toss else None,
            "ai_manager": competition_ai.public(*pins[opponent]) if opponent in pins else None,
            "manager_count": len(managers), "deadline": schedule.utc_text(row.deadline)}


def _watch_setup(db, room, row, managers, chat_id):
    # One picker per captain in a shared group, or one in each captain's DM.
    # These receipts also let the bot worker deliver Mini App changes after
    # commit and recover an interrupted refresh after a restart.
    group = room.chat_id if chat_id is None else chat_id if chat_id < 0 else None
    for kind, side in zip(SETUP_PICKERS, (row.home, row.away)):
        if side not in managers:
            continue
        account = db.get(User, managers[side].user_id)
        destination = group or (account.telegram_id if chat_id == account.telegram_id or not account.dm_blocked else None)
        if destination and not db.get(StudioMatchPicker, (kind, row.id, destination)):
            db.add(StudioMatchPicker(match_kind=kind, match_id=row.id, chat_id=destination, version=-1))


def setup(db, user, fixture_id, now, *, action=None, version=None, value=None, source="app", chat_id=None, clock=None):
    row, room, event, config = _fixture(db, fixture_id, write=action is not None)
    now = clock() if clock else now
    actor = _fixture_player(db, room, row, user)
    managers = _managers(db, room, row)

    def view():
        return _setup_view(db, room, event, row, config, actor, managers)

    if row.status not in ("scheduled", "locked"):
        return view()
    if row.failure_at:
        raise studio.ExecutionUnavailable("The fixture is awaiting technical review.")
    if row.status != "scheduled" or not _window(event, row, now) or not _round_open(db, room, row, config):
        raise ValueError("This fixture is waiting for its opening window or earlier fixtures.")
    if not action:
        return view()
    if action not in LINEUP_ACTIONS and action not in ("open", "ready", "coin", "elect", "start"):
        raise ValueError("Unknown fixture setup action.")
    _watch_setup(db, room, row, managers, chat_id)
    team = actor.team_key
    settings = deepcopy(row.setup)
    if action in LINEUP_ACTIONS:
        # A callback can survive any number of changes to the opponent's XI.
        # The toss decision and this captain's own last change bound what it
        # may safely apply, so a duplicate toggle cannot undo its first tap.
        since = max(settings.get("xi_since", row.version), settings.get("xi_versions", {}).get(team, 0))
        if type(version) is not int or not since <= version <= row.version:
            return view()
    elif action not in ("open", "ready", "coin", "elect", "start") and (type(version) is not int or version != row.version):
        # Toss (coin/elect) and start are guarded by their own authoritative state
        # checks below, so a button rendered before the opponent's independent change
        # stays usable instead of silently no-opping on a stale shared version.
        return view()
    ready = settings.setdefault("ready", [])
    if action == "open" and not ready and not settings.get("toss"):
        settings["host"] = team
        ready.append(team)
        settings["caller"] = next((key for key in managers if key != team), team)
    elif action == "ready":
        if team not in ready:
            ready.append(team)
        settings.setdefault("caller", row.home if row.home in managers else row.away)
    elif action == "open":
        return view()
    elif set(managers) - set(ready):
        raise ValueError("All human captains must mark ready first.")
    elif action == "coin":
        if team != settings["caller"] or value not in ("heads", "tails"):
            raise ValueError("Only the calling captain can choose Heads or Tails.")
        if not settings.get("toss"):
            coin = ("heads", "tails")[randbelow(2)]
            other = row.away if team == row.home else row.home
            winner = team if coin == value else other
            from services.bot_captain import elect_toss_decision
            settings["toss"] = {"coin": coin, "call": value, "winner": winner,
                                "decision": None if winner in managers else elect_toss_decision()}
            if settings["toss"]["decision"]:
                settings["xi_since"] = row.version + 1
    elif action == "elect":
        toss = settings.get("toss")
        if not toss or toss["winner"] != team or value not in ("bat", "bowl"):
            raise ValueError("Only the toss winner may choose the innings order once.")
        if toss["decision"] is None:
            toss["decision"] = value
            settings["xi_since"] = row.version + 1
        # Once decided, a stale re-tap falls through to view() as a safe no-op.
    elif action in LINEUP_ACTIONS:
        if not (settings.get("toss") or {}).get("decision"):
            raise ValueError("Finish the toss before choosing the Playing XI.")
        xis = settings.setdefault("xis", {})
        cards = config["snapshot"][team]
        legal_ids = {p["roster_id"]: p for p in cards["squad"]}
        drafts = settings.setdefault("draft_xis", {})
        captains = settings.setdefault("captains", {})
        if action == "select":
            opened = settings.setdefault("xi_open", [])
            if team not in opened and team not in xis:
                opened.append(team)
            else:
                return view()
        elif action == "edit":
            if team not in xis or "xi" in cards:
                return view()
            drafts[team] = xis.pop(team)
        elif action == "captain":
            if type(value) is not int or value not in xis.get(team, ()):
                raise ValueError("Choose a captain from your confirmed Playing XI.")
            captains[team] = value
        elif action == "swap":
            from services.xi_rules import change_xi_slots

            if not isinstance(value, list) or len(value) != 2 or any(type(n) is not int for n in value):
                raise ValueError("Give two player numbers to change your Playing XI.")
            if "xi" in cards:
                raise ValueError("This franchise has a fixed Playing XI.")
            selected = xis.get(team) or drafts.get(team, [])
            if len(selected) != 11:
                raise ValueError("Pick your full Playing XI first, then use /change.")
            updated = change_xi_slots(selected, list(legal_ids), *value)
            studio.validate_xi([legal_ids[pid] for pid in updated], config)
            if team in xis:
                xis[team] = updated
                if captains.get(team) not in updated:
                    captains[team] = updated[0]
            else:
                drafts[team] = updated
        elif team in xis:
            return view()
        elif action == "numbers":
            if "xi" in cards:
                return view()
            if not isinstance(value, list) or not 2 <= len(value) <= 11:
                raise ValueError("Pick between 2 and 11 player numbers.")
            if any(type(n) is not int or not 1 <= n <= len(legal_ids) for n in value):
                raise ValueError(f"Use player numbers 1–{len(legal_ids)}.")
            if len(set(value)) != len(value):
                raise ValueError("No duplicates — pick different players.")
            roster = list(legal_ids)
            selected = [roster[n - 1] for n in value]
            if len(selected) == 11:
                studio.validate_xi([legal_ids[pid] for pid in selected], config)
            drafts[team] = selected
        elif action in ("toggle", "clear"):
            if "xi" in cards:
                return view()
            selected = drafts.setdefault(team, [])
            if action == "clear":
                selected.clear()
            elif type(value) is not int or value not in legal_ids:
                raise ValueError("Choose a player from your franchise.")
            elif value in selected:
                selected.remove(value)
            elif len(selected) < 11:
                selected.append(value)
        else:
            if action == "default":
                value = [p["roster_id"] for p in cards["default_xi"]]
            elif action == "confirm":
                value = drafts.get(team)
            if (not isinstance(value, list) or len(value) != 11
                    or any(type(pid) is not int or pid not in legal_ids for pid in value)):
                raise ValueError("Choose 11 cards from your published franchise squad.")
            if "xi" in cards and value != [p["roster_id"] for p in cards["default_xi"]]:
                raise ValueError("This franchise has a fixed Playing XI.")
            studio.validate_xi([legal_ids[pid] for pid in value], config)
            xis[team] = value
            drafts.pop(team, None)
            if captains.get(team) not in value:
                captains[team] = value[0]
    elif action == "start":
        # A stale Start button can arrive after the opponent re-opened their XI.
        # Re-check the same preconditions _launch enforces; if they no longer hold,
        # re-render the current stage rather than raising, so the captain simply sees
        # the latest valid setup screen.
        toss = settings.get("toss") or {}
        if not toss.get("decision") or set(managers) - settings.get("xis", {}).keys():
            return view()
        try:
            _launch(db, row, room, event, config, managers, now, source)
        except ValueError as exc:
            from engine.realism.odi import ODIUnavailable
            if not isinstance(exc, ODIUnavailable):
                raise
            note_failure(db, row.id, now, exc)
            raise studio.ExecutionUnavailable("The fixture is awaiting technical review.") from exc
        except RuntimeError as exc:
            note_failure(db, row.id, now, exc)
            raise studio.ExecutionUnavailable("The fixture is awaiting technical review.") from exc
        return view()
    if settings != row.setup:
        if action in LINEUP_ACTIONS:
            settings.setdefault("xi_since", row.version)
            settings.setdefault("xi_versions", {})[team] = row.version + 1
        row.setup = settings
        row.version += 1
    return view()


def _launch(db, row, room, event, config, managers, now, source):
    settings = row.setup
    toss = settings.get("toss") or {}
    if not toss.get("decision") or set(managers) - settings.get("xis", {}).keys():
        raise ValueError("All captains must confirm a legal Playing XI before starting.")
    users = {}
    for participant in sorted(managers.values(), key=lambda p: p.user_id):
        player = lock_user_for_update(db, db.get(User, participant.user_id))
        _entrant(player)
        users[participant.team_key] = player
    active = (select(StudioFixture.id).join(StudioParticipant, and_(
        StudioFixture.competition_id == StudioParticipant.competition_id,
        or_(StudioFixture.home == StudioParticipant.team_key, StudioFixture.away == StudioParticipant.team_key)))
        .where(StudioFixture.status == "in_progress", StudioParticipant.user_id.in_([p.id for p in users.values()])))
    if db.scalar(active.limit(1)):
        raise ValueError("A captain already has an active Event fixture.")
    effective = rules.fixture_rules(config, row.fixture_key)
    xis, benches = {}, {}
    for side in (row.home, row.away):
        team = config["snapshot"][side]
        ids = settings["xis"].get(side)
        if ids:
            by_id = {p["roster_id"]: p for p in team["squad"]}
            xis[side] = [by_id[pid] for pid in ids]
        else:
            xis[side] = legacy._opponent_xi(team, effective, "tournament_team")
        if effective.get("impact_player"):
            selected = {p["roster_id"] for p in xis[side]}
            benches[side] = [p for p in team["squad"] if p["roster_id"] not in selected]
    winner = toss["winner"]
    other = row.home if winner == row.away else row.away
    batting = winner if toss["decision"] == "bat" else other
    row.seed = row.seed or token_hex(32)
    human = next(iter(managers))
    xis = _ai_order(db, room, config, xis)
    xis, benches, management = dressing.ratings(db, config, room, xis, benches, now)
    state = cricket.build_state(effective, row.id, row.home, row.away, xis, row.seed, human=human,
                                batting=batting, toss_winner=winner, toss_decision=toss["decision"], benches=benches)
    _pin_lineups(state, xis, management)
    state["event_captains"].update(settings.get("captains", {}))
    _pin_ai(db, row, room, config, state)
    if len(managers) == 2:
        state.update(is_bot_match=False, is_vsbot=False, bot_user_id=None, event_pvp=True)
    state.update(event_match_key=f"competition-{row.id}", event_human_teams=list(managers), play_mode=source,
                 event_super_over_allowed=True,
                 is_private=room.chat_id is None, event_broadcast=True,
                 user_names={str(p.telegram_id): p.first_name or p.username or "Captain" for p in users.values()})
    state["bat_user_tg"] = users[state["bat_team_id"]].telegram_id if state["bat_team_id"] in users else None
    state["bowl_user_tg"] = users[state["bowl_team_id"]].telegram_id if state["bowl_team_id"] in users else None
    cricket.prepare_pick(state, row.seed, row.step, human)
    broadcast.introduction(state, event.name)
    _queue_cards(db, row, room, state, now)
    row.state, row.started_at, row.status = state, now, "in_progress"
    row.due_at = min(event.closes_at, row.deadline + legacy._grace(config, row.fixture_key))
    row.version += 1
    _audit(db, event.id, "system", "fixture_started", now, competition=room.id, fixture=row.id, humans=len(managers))


def _ai_order(db, room, config, xis):
    if not config.get("ai_manager_seed") or not config["ai_managers"]["blend"]:
        return xis
    managers = competition_ai.pins(db, room, sides=tuple(xis))
    return {team: competition_ai.order_xi(xi, managers.get(team)) if "xi" not in config["snapshot"][team] else xi
            for team, xi in xis.items()}


def _pin_ai(db, row, room, config, state):
    if config.get("ai_manager_seed"):
        state["event_ai_managers"] = competition_ai.pins(db, room, sides=(row.home, row.away))
        state["event_ai_blend"] = config["ai_managers"]["blend"]


def _pin_lineups(state, xis, management):
    state["event_lineups"] = {team: [card["roster_id"] for card in xi] for team, xi in xis.items()}
    state["event_captains"] = {team: xi[0]["roster_id"] for team, xi in xis.items()}
    if management:
        state["event_management"] = management


def _actor(state):
    stage = state["event_next_action"]
    if stage == A_INNINGS_BREAK:
        return None
    return state["bat_team_id"] if stage in (picks.PICK_ACTION[picks.PICK_BAT_APPROACH],
                                              picks.PICK_ACTION[picks.PICK_NEW_BATSMAN]) else state["bowl_team_id"]


def fixture_chats(db, row, room, accounts):
    ids = [account.telegram_id for account in accounts]
    subscribed = db.scalars(select(StudioMatchPicker.chat_id).where(
        StudioMatchPicker.match_id == row.id, StudioMatchPicker.match_kind.in_(SETUP_PICKERS),
        or_(StudioMatchPicker.chat_id < 0, StudioMatchPicker.chat_id.in_(ids)))).all()
    if room.chat_id:
        # Deliver only to the surfaces the fixture is actually played on (each
        # captain's setup receipt). A fixture opened in managers' DMs stays in
        # those DMs; the registration group is not a passive spectator feed and
        # only takes part when setup/play happened there. Fall back to the group
        # if no receipt exists yet.
        return set(subscribed) or {room.chat_id}
    return {*subscribed, *(account.telegram_id for account in accounts if not account.dm_blocked)}


def _queue_cards(db, row, room, state, now):
    if state.get("_event_broadcasts"):
        ids = [manager.user_id for manager in _managers(db, room, row).values()]
        accounts = db.scalars(select(User).where(User.id.in_(ids), User.is_banned.is_(False))).all()
        broadcast.enqueue(db, "competition", row.id, state, fixture_chats(db, row, room, accounts), now)


def _apply(db, row, room, event, config, state, kind, value, now):
    human = state["event_human_teams"][0]
    state["event_broadcast"] = True
    state["event_super_over_allowed"] = True
    stage = state["event_next_action"]
    if kind == "continue":
        if stage != A_INNINGS_BREAK:
            raise ValueError("The innings break is already over.")
        selected = None
    else:
        selected = picks.validate(state, stage, kind, value)
    try:
        if kind == "continue":
            cricket.prepare_pick(state, row.seed, row.step, human)
            terminal = None
        else:
            terminal = cricket.apply_pick(state, row.seed, row.step, human, kind, selected)
            if state["event_next_action"] == A_INNINGS_BREAK and state["play_mode"] == "chat":
                cricket.prepare_pick(state, row.seed, row.step + 1, human)
    except Exception as exc:
        row.failure_at, row.failure_type = now, type(exc).__name__
        row.next_pick_at = None
        _audit(db, event.id, "system", "fixture_engine_failure", now, fixture=row.id, error=type(exc).__name__)
        raise studio.ExecutionUnavailable("The verified engine failure preserved this fixture checkpoint.") from exc
    bowled = kind not in (picks.PICK_BOWLER, "continue") and not (
        kind == picks.PICK_BOWL_APPROACH and state.get("event_pvp"))
    advance = int(bowled and (terminal is not None or
                            state["event_next_action"] != picks.PICK_ACTION[picks.PICK_NEW_BATSMAN]))
    from services.match_recorder import capture_event
    if terminal:
        try:
            with db.begin_nested():
                _queue_cards(db, row, room, state, now)
                capture_event(db,"competition",row.id,state)
                row.state = state
                row.failure_at = row.failure_type = None
                row.step += advance
                _finish(db, row, room, event, config, terminal, now)
        except Exception as exc:
            note_failure(db, row.id, now, exc)
            raise studio.ExecutionUnavailable("The result could not be recorded. The previous turn is saved.") from exc
    else:
        _queue_cards(db, row, room, state, now)
        capture_event(db,"competition",row.id,state)
        row.state = state
        row.failure_at = row.failure_type = None
        row.step += advance
        row.version += 1
        legacy._schedule_pick(row, state, now)


def action(db, user, fixture_id, version, name, value, now, *, source, surface=None):
    """Apply one captain action to a fixture under its version compare-and-swap.

    ``source`` is where the request came from ("chat" or "app") and is checked
    against the surface the match is being played on. ``surface`` is where a
    ``switch`` should move it to; it defaults to ``source`` so the Mini App,
    which switches to wherever it is calling from, needs no change — but a
    ``/playapp`` typed in Telegram can now ask for the Mini App.
    """
    row, room, event, config = _fixture(db, fixture_id, write=True)
    actor = _fixture_player(db, room, row, user)
    if row.status != "in_progress" or type(version) is not int or row.version != version:
        raise studio.Conflict("The fixture changed. Reload the current turn.")
    if row.failure_at:
        raise studio.ExecutionUnavailable("The fixture is awaiting technical review.")
    if event.status not in (*studio.OPEN_STATUSES, "closing"):
        raise ValueError("The event is paused or closed.")
    if now > row.due_at:
        raise ValueError("The fixture deadline has passed.")
    state = deepcopy(row.state)
    if name == "abandon":
        winner = row.away if actor.team_key == row.home else row.home
        _finish(db, row, room, event, config, "forfeited", now, winner=winner,
                reason="abandoned", offender=actor.team_key)
    elif name in ("switch", "resume", "pause"):
        if name == "pause" and state["play_mode"] != source:
            raise ValueError("Pause the match from its active surface.")
        # Both participants retain access to the same checkpoint. A captain may
        # only switch the shared surface while it is their turn.
        if _actor(state) not in (None, actor.team_key):
            raise ValueError("Wait for your turn before changing the match controls.")
        moved = (surface or source) if name == "switch" else source
        if moved not in ("chat", "app"):
            raise ValueError("Choose the chat or the Mini App.")
        state.update(play_mode=moved, event_paused=name == "pause")
        row.state = state
        row.version += 1
        if name == "pause":
            row.next_pick_at = None
        else:
            legacy._schedule_pick(row, state, now)
    else:
        if state.get("event_paused") or state["play_mode"] != source:
            raise ValueError("Resume the fixture on the active play surface.")
        if name == "impact":
            from services import impact_player
            if not state.get("event_impact"):
                raise ValueError("Impact Player is disabled.")
            ok, message, _ = impact_player.cipl_use(state, actor.team_key, value.get("inRosterId"),
                                                    value.get("outRosterId"), state["event_next_action"],
                                                    value.get("batPosition"))
            if not ok:
                raise ValueError(message)
            row.state = state
            row.version += 1
        else:
            if _actor(state) not in (None, actor.team_key):
                raise ValueError("It is the other captain's turn.")
            if name in ("retire_batsman", "live_batting_order"):
                from services import live_batting
                stage = state["event_next_action"]
                if actor.team_key != state["bat_team_id"]:
                    raise ValueError("Only the batting captain can manage batting.")
                if name == "retire_batsman":
                    live_batting.retire(state, stage, value.get("outRosterId"), value.get("inRosterId"), value.get("token"))
                else:
                    live_batting.reorder(state, stage, value.get("rosterIds"), value.get("token"))
                row.state = state
                row.version += 1
            else:
                _apply(db, row, room, event, config, state, name, value, now)
    return row


def _contributions(db, entrant):
    return db.scalars(select(StudioContribution).join(
        StudioFixtureResult, StudioFixtureResult.fixture_id == StudioContribution.fixture_id)
        .where(StudioContribution.participant_id == entrant.id)
        .order_by(StudioFixtureResult.recorded_at, StudioContribution.fixture_id)).all()


def _tier(db, entrant):
    if not entrant.reward_tier:
        user = db.get(User, entrant.user_id)
        entrant.reward_tier = "diamond" if get_tier(user) == "diamond" else "free"
    return entrant.reward_tier


def _reward(db, entrant, source, assets, expires, *, tier=None):
    assets = {key: amount for key, amount in assets.items() if amount}
    if assets:
        db.add(StudioCompetitionReward(participant_id=entrant.id, source=source,
                                       tier=tier or entrant.reward_tier, assets=assets, expires_at=expires))


def _settle_awards(db, event, room, config, snapshot, rows, now):
    """Pay every configured tournament award once, from the published snapshot.

    Each award has its own reward source, so the uniqueness already on
    studio_competition_rewards makes a repeated finalization a no-op rather than a
    second payout.
    """
    expires = event.closes_at + timedelta(days=config["claim_days"])
    for entrant in _entries(db, room):
        if entrant.user_id is None:
            continue
        tier = _tier(db, entrant)
        # Skip what this participant already holds rather than letting the unique
        # constraint raise: a second settlement must change nothing, not abort.
        already = set(db.scalars(select(StudioCompetitionReward.source)
                                 .filter_by(participant_id=entrant.id)))

        def pay(name, assets, paid_tier, *, held=already, member=entrant):
            if name not in held:
                held.add(name)
                _reward(db, member, name, assets, expires, tier=paid_tier)

        earned = awards.settle(db, config, entrant, snapshot, rows, tier, pay)
        if earned:
            _audit(db, event.id, "system", "awards_settled", now,
                   participant=entrant.id, awards=earned, tier=tier)


def _finish(db, row, room, event, config, kind, now, *, winner=None, reason=None, offender=None):
    if db.get(StudioFixtureResult, row.id):
        return
    detail = {"reason": reason, "offender": offender} if reason else {}
    if kind == "completed":
        winner, detail = cricket.match_result(row.state)
        managers = _managers(db, room, row)
        scorecard = cricket_stats.capture(row.state, row.home, row.away, winner, detail, managers)
        if scorecard is None:
            raise ValueError("The terminal fixture scorecard could not be verified.")
        detail["scorecard"] = scorecard
        if config["competition"].get("news"):
            detail["news_facts"] = cricket.news_facts(row.state)
        from services.competition_analytics import extract
        detail["universe_telemetry"] = extract(row.state)
    if kind=="completed":
        from services.match_recorder import capture_event
        capture_event(db,"competition",row.id,row.state,final=True,
                      result_text=f"Recorded winner: {winner}" if winner else "Recorded tie/no winner")
    db.add(StudioFixtureResult(fixture_id=row.id, kind=kind, winner=winner, detail=detail, recorded_at=now))
    row.status, row.next_pick_at = kind, None
    row.version += 1
    db.flush()
    final_key = brackets.effective_final(config, ()) if not brackets.is_double(config) else brackets.FINAL
    if brackets.is_double(config):
        reset = db.scalar(select(StudioFixture).filter_by(competition_id=room.id, fixture_key=brackets.RESET))
        if row.fixture_key == brackets.RESET:
            final_key = brackets.RESET
        elif row.fixture_key == brackets.FINAL and reset:
            # The undefeated upper finalist is the home slot. On a tie or
            # no-result the ordinary published seed rule decides advancement.
            advancing = winner or min((row.home, row.away), key=list(config["snapshot"]).index)
            if advancing == row.home:
                reset.status = "cancelled"
                reset.version += 1
                db.add(StudioFixtureResult(fixture_id=reset.id, kind="cancelled",
                                           detail={"reason": "grand_final_reset_not_needed"}, recorded_at=now))
            else:
                final_key = brackets.RESET
    if kind == "completed":
        final = row.fixture_key == final_key
        deadline = event.closes_at + timedelta(days=config["claim_days"])
        stage = rules.fixture_rows(config)[row.fixture_key]["stage"]
        settings = config["competition"]
        performances = {team: progression.contribution(row.state, team) for team in (row.home, row.away)}
        for team, performance in performances.items():
            xi = row.state.get("event_lineups", {}).get(team, row.setup.get("xis", {}).get(team, ()))
            captain_roster = row.state.get("event_captains", {}).get(team)
            captain = next((card["player_id"] for card in config["snapshot"][team]["squad"]
                            if card["roster_id"] == captain_roster), None)
            db.add(StudioTeamPerformance(fixture_id=row.id, team_key=team,
                detail={"players": performance, "xi": xi, "captain": captain}))
        if settings.get("group_engagement"):
            highlights = []
            if settings.get("news"):
                highlights += [f'{item["name"]}: hat-trick' for item in detail["news_facts"]["hat_tricks"]]
            for performance in performances.values():
                for player in performance:
                    if player["batting"]["runs"] >= 100:
                        highlights.append(f'{player["name"]}: {player["batting"]["runs"]} runs')
                    if player["bowling"]["wickets"] >= 5:
                        highlights.append(f'{player["name"]}: {player["bowling"]["wickets"]} wickets')
            if highlights:
                group.enqueue(db, room, config, f"fixture:{row.id}:highlights",
                              f"{event.name} · " + " · ".join(highlights[:4]), now)
        manager.settle(db, config, room, row, managers, winner, now)
        for team, entrant in managers.items():
            performance = performances[team]
            db.add(StudioContribution(fixture_id=row.id, participant_id=entrant.id, stage=stage,
                                      metrics=goals.fixture_metrics(row.state, team, winner, performance, stage=stage, final=final),
                                      performance=performance))
            db.flush()
            all_samples = _contributions(db, entrant)
            earned = set(db.scalars(select(StudioStarClaim.objective_id).filter_by(participant_id=entrant.id)))
            for objective in goals.active_rows(config):
                if objective["id"] not in earned and goals.measure(objective, all_samples)[1]:
                    if not event_pass.enabled(config):
                        _tier(db, entrant)
                    db.add(StudioStarClaim(participant_id=entrant.id, objective_id=objective["id"],
                                           fixture_id=row.id, stars=objective["stars"], earned_at=now,
                                           expires_at=deadline))
            if config["community"]["completion_xp"]:
                db.add(StudioCompetitionXP(fixture_id=row.id, participant_id=entrant.id,
                                           amount=config["community"]["completion_xp"],
                                           daily_limit=config["community"]["daily_limit"], due_at=now))
            if config["competition"]["match_rewards"]:
                tier = _tier(db, entrant)
                outcome = ("win" if winner == team else "loss") if winner else "tie"
                assets = rules.fixture_rules(config, row.fixture_key)["rewards"].get(tier, {}).get(outcome, {})
                _reward(db, entrant, f"fixture:{row.id}", assets, deadline)
    if config["schedule"]["preset"] == "survival" and row.home and row.away:
        solo = next((p.team_key for p in _entries(db, room) if p.user_id), None)
        if solo in (row.home, row.away) and winner != solo:
            for future, outcome in _rows(db, room):
                if outcome is None:
                    future.status = "cancelled"
                    db.add(StudioFixtureResult(fixture_id=future.id, kind="cancelled",
                                               detail={"reason": "eliminated"}, recorded_at=now))
    db.flush()
    if config["competition"].get("group_engagement") and room.chat_id:
        templates = rules.fixture_rows(config)
        if templates[row.fixture_key]["stage"] == "league":
            rows = _rows(db, room)
            league = [outcome for fixture, outcome in rows if templates[fixture.fixture_key]["stage"] == "league"]
            if league and all(outcome and outcome.kind != "cancelled" for outcome in league):
                table_config = _table_config(config)
                board = legacy.table(table_config, rows)
                qualified = [team["name"] for team in insights.qualification(table_config, rows, board) or []
                             if team["status"] == "clinched"]
                if qualified:
                    group.enqueue(db, room, config, "league:qualifiers",
                                  f"{event.name} · Qualified: " + ", ".join(qualified), now)
    outstanding = db.scalar(select(StudioFixture.id).where(
        StudioFixture.competition_id == room.id, StudioFixture.status.in_(PENDING)).limit(1))
    if not outstanding:
        room.status, room.closed_at = "completed", now
        room.version += 1
        settings = config["competition"]
        finale = f"{event.name} has finished. View the final standings."
        if settings.get("honour_board") or settings.get("manager_profile"):
            rows = _rows(db, room)
            board = legacy.table(_table_config(config), rows)
            if settings.get("honour_board"):
                snapshot = insights.finalize_honours(db, room, config, rows, board, now)
                if snapshot and snapshot["champion_name"]:
                    finale = f'{event.name} has finished. Champion: {snapshot["champion_name"]}.'
                if snapshot and awards.enabled(config):
                    _settle_awards(db, event, room, config, snapshot, rows, now)
            if settings.get("manager_profile"):
                for entry in _entries(db, room):
                    if entry.user_id is None or not _contributions(db, entry):
                        continue
                    title = progression.trophy(config, entry, rows, board)
                    completion_xp = manager.xp_weight(config, "completion")
                    if title:
                        completion_xp += manager.xp_weight(config, "title")
                    manager.add(db, entry, config, "title" if title else "completion", completion_xp, now)
        group.enqueue(db, room, config, "competition:finished", finale, now)
    predictor.invalidate(db, room, config, now)
    _audit(db, event.id, "system", "fixture_result", now, fixture=row.id, winner=winner, kind=kind, reason=reason)


def buy_star_reward(db, user, event_id, entry_id, now, *, clock=None, expected_purchases=None):
    """Spend claimed stars on one Star Shop reward.

    Runs under the same event and participant locks the star claim path takes, so a
    player's balance and an entry's stock cannot be read stale between the check and
    the write. The reward itself is an ordinary competition reward, claimed afterwards
    through the usual wallet path with its usual roster and pack capacity checks.
    """
    event = _event(db, event_id, lock=True)
    entrant = membership(db, event, user.id)
    if not entrant:
        raise ValueError("Your tournament entry is unavailable.")
    room = studio.lock(db, StudioCompetition, entrant.competition_id)
    entrant = studio.lock(db, StudioParticipant, entrant.id)
    now = clock() if clock else now
    config = _config(db, room)
    expires = event.closes_at + timedelta(days=config["claim_days"])
    if expires <= now:
        raise ValueError("The reward claim window for this event has closed.")
    if expected_purchases is not None and star_shop.bought(db, entrant.id, entry_id) != expected_purchases:
        raise ValueError("This confirmation has already been used. Open the Star Shop to continue.")
    tier = _tier(db, entrant)
    row = star_shop.purchase(db, config, entrant, entry_id, tier, now,
                             grant=lambda name, assets, paid_tier:
                                 _reward(db, entrant, name, assets, expires, tier=paid_tier))
    reward = db.scalar(select(StudioCompetitionReward).filter_by(
        participant_id=entrant.id, source=star_shop.source(entry_id, row.sequence)))
    if reward is not None:
        row.reward_id = reward.id
    _audit(db, event.id, user.id, "star_purchase", now, participant=entrant.id,
           entry=entry_id, stars=row.stars, reward=row.reward_id)
    return {"purchase": row.id, "reward": row.reward_id, "stars": row.stars,
            **star_shop.view(db, config, entrant, tier)}


def claim(db, user, event_id, now, *, objective_id=None, reward_id=None, wallet=False, clock=None):
    _entrant(user)
    event = _event(db, event_id, lock=True)
    entrant = membership(db, event, user.id)
    if not entrant:
        raise ValueError("Your tournament entry is unavailable.")
    room = studio.lock(db, StudioCompetition, entrant.competition_id)
    entrant = studio.lock(db, StudioParticipant, entrant.id)
    now = clock() if clock else now
    config = _config(db, room)
    return settle_claims(db, user, event, entrant, config, now, objective_id=objective_id,
                         reward_id=reward_id, wallet=wallet)


def settle_claims(db, user, event, entrant, config, now, *, objective_id=None, reward_id=None, wallet=False,
                  allow_inventory_overflow=False):
    """Settle the published rewards while the owning event is locked."""
    event_id = event.id
    if not wallet:
        stmt = select(StudioStarClaim).filter_by(participant_id=entrant.id)
        if objective_id is not None:
            stmt = stmt.where(StudioStarClaim.objective_id == objective_id)
        rows = db.scalars(stmt.order_by(StudioStarClaim.id)).all()
        if objective_id is not None and (not rows or not rows[0].claimed_at and rows[0].expires_at <= now):
            raise ValueError("This objective is unavailable or its claim expired.")
        before = entrant.claimed_stars
        for row in rows:
            if row.claimed_at is None and row.expires_at > now:
                entrant.claimed_stars += row.stars
                row.claimed_at = now
                row.total_at_claim = entrant.claimed_stars
                manager.add(db, entrant, config, f"stars:{row.objective_id}", manager.xp_weight(config, "star") * row.stars, now)
                _audit(db, event.id, user.id, "stars_claimed", now,
                       participant=entrant.id, objective=row.objective_id, stars=row.stars)
        if entrant.claimed_stars > before:
            expires = event.closes_at + timedelta(days=config["claim_days"])
            for milestone in config["milestones"]:
                if before < milestone["stars"] <= entrant.claimed_stars:
                    if event_pass.enabled(config):
                        account = lock_user_for_update(db, user)
                        tier = "diamond" if get_tier(account) == "diamond" else "free"
                        _reward(db, entrant, event_pass.source(milestone), inventory.bundle(config, entrant, milestone, tier), expires, tier=tier)
                    else:
                        _reward(db, entrant, f'stars:{milestone["stars"]}', milestone.get(_tier(db, entrant), {}), expires)
        return {"claimed_stars": entrant.claimed_stars, "receipts": [
            {"objective_id": p.objective_id, "stars": p.stars, "total": p.total_at_claim,
             "claimed_at": schedule.utc_text(p.claimed_at)} for p in rows if p.claimed_at]}
    account = lock_user_for_update(db, user)
    stmt = select(StudioCompetitionReward).filter_by(participant_id=entrant.id)
    if reward_id is not None:
        stmt = stmt.where(StudioCompetitionReward.id == reward_id)
    rows = db.scalars(stmt.order_by(StudioCompetitionReward.id)).all()
    if reward_id is not None and (not rows or not rows[0].claimed_at and rows[0].expires_at <= now):
        raise ValueError("Reward is unavailable or expired.")
    for reward in rows:
        if reward.claimed_at or reward.expires_at <= now:
            continue
        inventory.grant(db, account, reward, now, allow_overflow=allow_inventory_overflow)
        for asset, field in rules.ASSETS.items():
            amount = reward.assets.get(asset, 0)
            if not amount:
                continue
            total = (getattr(account, field) or 0) + amount
            if total > 2_147_483_647:
                raise ValueError("This reward would exceed wallet capacity.")
            setattr(account, field, total)
        receipt = log_activity(db, account.id, "event_reward",
                               f"Live Event {event_id}, competition reward {reward.id}, Quest Points +{reward.assets.get('quest_points', 0)}",
                               coins_change=reward.assets.get("coins", 0), gems_change=reward.assets.get("gems", 0))
        db.flush()
        reward.claimed_at, reward.ledger_id = now, receipt.id
        _audit(db, event.id, user.id, "competition_reward_claim", now, reward=reward.id, receipt=receipt.id)
    result = {"receipts": [r.id for r in rows if r.claimed_at]}
    if event_pass.enabled(config):
        result["wallet_receipts"] = [r.ledger_id for r in rows if r.claimed_at]
        result["items"] = inventory.receipts(db, result["receipts"])
        result["balances"] = {asset: getattr(account, field) or 0 for asset, field in rules.ASSETS.items()}
    return result


def _table_config(config):
    return {**config, "points": {**config["points"], "no_result": config["competition"]["double_no_show_points"]}}


def _finish_at_deadline(db, row, room, event, config, now, budget):
    state = deepcopy(row.state)
    state['event_broadcast'] = False
    state['event_paused'] = False
    state['event_super_over_allowed'] = True
    for _ in range(budget):
        if cricket.match.needs_new_batsman(state):
            cricket.match.bring_in_batsman(state)
        terminal = (cricket.resolve_over(state, row.seed, row.step) if state.get('over_in_progress')
                    else cricket.advance(state, row.seed, row.step))
        from services.match_recorder import capture_event
        capture_event(db,"competition",row.id,state)
        row.step += 1
        if terminal:
            row.state = state
            _finish(db, row, room, event, config, terminal, now)
            return
    row.state = state
    row.next_pick_at = None
    row.version += 1


def run_fixture(db, fixture_id, now, *, budget=6):
    try:
        row, room, event, config = _fixture(db, fixture_id, write=True)
    except CompetitionUnavailable:
        return
    if (room.status != "running" or event.status not in (*studio.OPEN_STATUSES, "closing")
            or row.status not in PENDING):
        return
    if row.status == "locked":
        if row.opens_at > now:
            return
        resolved = legacy._resolve(_table_config(config), rules.fixture_rows(config)[row.fixture_key], _rows(db, room))
        if resolved is None:
            row.due_at = now + timedelta(seconds=20)
            return
        row.home, row.away = resolved
        commands.assign_fixture(db, row, room, _managers(db, room, row))
        row.status = "scheduled"
        row.due_at = row.deadline if _managers(db, room, row) else row.opens_at
        row.version += 1
        if len(_managers(db, room, row)) == 2:
            group.schedule_fixture(db, room, row, config, event, now)
    if row.status in ("scheduled", "simulating") and (now < row.opens_at or not _round_open(db, room, row, config)):
        if row.due_at <= now:
            row.due_at = now + timedelta(seconds=20)
        return
    managers = _managers(db, room, row)
    if managers:
        if row.failure_at:
            return
        if now > (row.due_at if row.status == "in_progress" else row.deadline):
            if row.status == "in_progress" and row.state:
                _finish_at_deadline(db, row, room, event, config, now, budget)
                return
            ready = row.setup.get("ready", ())
            ready_sides = set(ready) & managers.keys()
            if len(managers) == 1:
                loser = next(iter(managers))
                winner = row.away if loser == row.home else row.home
            elif row.status == "scheduled" and len(ready_sides) == 1:
                winner = next(iter(ready_sides))
                loser = row.away if winner == row.home else row.home
            else:
                winner = loser = None
            _finish(db, row, room, event, config, "forfeited" if winner else "no_result", now,
                    winner=winner, reason="deadline", offender=loser)
        elif row.status == "in_progress" and row.next_pick_at and row.next_pick_at <= now:
            state = deepcopy(row.state)
            if not state.get("event_paused"):
                if state["event_next_action"] == A_INNINGS_BREAK:
                    kind, value = "continue", 0
                else:
                    kind = picks.PICK_NEW_BATSMAN
                    value = cricket.match.available_batsmen(state)[0]["roster_id"]
                _apply(db, row, room, event, config, state, kind, value, now)
                if state["play_mode"] == "chat":
                    return row.id
        return
    if row.due_at > now:
        return
    effective = rules.fixture_rules(config, row.fixture_key)
    if row.status == "scheduled":
        row.seed = row.seed or token_hex(32)
        xis = {side: legacy._opponent_xi(config["snapshot"][side], effective, "tournament_team")
               for side in (row.home, row.away)}
        xis = _ai_order(db, room, config, xis)
        xis, _, management = dressing.ratings(db, config, room, xis, {}, now)
        state = cricket.build_state(effective, row.id, row.home, row.away, xis, row.seed)
        _pin_lineups(state, xis, management)
        _pin_ai(db, row, room, config, state)
    else:
        state = deepcopy(row.state)
    state["event_super_over_allowed"] = True
    for _ in range(budget):
        terminal = cricket.advance(state, row.seed, row.step)
        from services.match_recorder import capture_event
        capture_event(db,"competition",row.id,state)
        row.step += 1
        if terminal:
            row.state = state
            row.failure_at = row.failure_type = None
            _finish(db, row, room, event, config, terminal, now)
            return
    row.state, row.status, row.due_at = state, "simulating", now
    row.version += 1


def due_work(db, now, limit=24):
    rooms = db.scalars(select(StudioCompetition.id).join(StudioEvent, StudioEvent.id == StudioCompetition.event_id)
                       .where(StudioCompetition.status == "lobby", StudioCompetition.join_until <= now,
                              StudioEvent.status.notin_(("paused", "deleted")))
                       .order_by(StudioCompetition.join_until).limit(limit)).all()
    fixtures = db.scalars(select(StudioFixture.id).join(
        StudioCompetition, StudioCompetition.id == StudioFixture.competition_id)
        .join(StudioEvent, StudioEvent.id == StudioCompetition.event_id)
        .where(StudioFixture.status.in_(PENDING), StudioFixture.failure_at.is_(None),
               StudioEvent.status.in_((*studio.OPEN_STATUSES, "closing")),
               or_(StudioFixture.due_at <= now, StudioFixture.next_pick_at <= now))
        .order_by(StudioFixture.due_at, StudioFixture.id).limit(limit)).all()
    return rooms, fixtures


def note_failure(db, fixture_id, now, error):
    try:
        row, room, event, _ = _fixture(db, fixture_id, write=True)
    except CompetitionUnavailable:
        return
    if row.status in PENDING and not row.failure_at:
        row.failure_at = now
        row.failure_type = type(error).__name__
        _audit(db, event.id, "system", "fixture_engine_failure", now, fixture=row.id, error=row.failure_type)


def _fixture_view(row, result, entrant, config, now, event, round_open, *, managers=None):
    template = rules.fixture_rows(config)[row.fixture_key]
    conditions = rules.fixture_rules(config, row.fixture_key, {row.fixture_key: template})
    team = entrant.team_key
    names = config["snapshot"]
    personal = team in (row.home, row.away)
    status = "under_review" if row.failure_at else row.status
    return {"id": row.id, "key": row.fixture_key, "version": row.version, "status": status,
            "match_number": row.match_number, "command": f"/{row.telegram_command}" if row.telegram_command else None,
            "home": names[row.home]["name"] if row.home else None, "away": names[row.away]["name"] if row.away else None,
            "home_key": row.home, "away_key": row.away, "round": template["round"], "stage": template["stage"],
            "venue": conditions.get("venue"), "pitch": conditions.get("pitch"),
            "dependencies": [template["home"], template["away"]] if template["stage"] == "playoff" else [],
            "personal": personal, "opens_at": schedule.utc_text(row.opens_at),
            "deadline": schedule.utc_text(row.deadline), "cutoff": schedule.utc_text(row.due_at if row.started_at else row.deadline),
            "can_start": personal and status == "scheduled" and round_open and _window(event, row, now),
            "managers": managers, "match_type": FIXTURE_TYPES[sum(name is not None for name in managers.values())]
            if managers is not None and row.home and row.away else None,
            "result": {"kind": result.kind, "winner": names[result.winner]["name"] if result.winner else None,
                       **{key: value for key, value in result.detail.items() if key != "scorecard"}} if result else None}


def next_fixture(view):
    pending = (row for row in view.get("fixtures", ()) if row["personal"] and row["result"] is None)
    return min(pending, key=lambda row: (row["status"] != "in_progress", not row["can_start"], row["opens_at"]),
               default=None)


def _progress(db, entrant, config, now):
    claims = {row.objective_id: row for row in db.scalars(select(StudioStarClaim).filter_by(participant_id=entrant.id))}
    samples = _contributions(db, entrant)
    entries = []
    for obj in goals.active_rows(config):
        measured, _ = goals.measure(obj, samples)
        receipt = claims.get(obj["id"])
        threshold = float(obj["target"])
        progress = min(1, measured / threshold) if obj.get("comparator") != "<=" else (
            min(1, threshold / measured) if measured else 0)
        if receipt:
            progress = 1.0
            status = "claimed" if receipt.claimed_at else "expired" if receipt.expires_at <= now else "ready"
        else:
            status = "in_progress" if samples else "locked"
        entries.append({**obj, "title": obj.get("title") or goals.METRICS[obj["metric"]],
                        "measured": measured, "progress": progress, "status": status,
                        "expires_at": schedule.utc_text(receipt.expires_at) if receipt else None})
    return {"objectives": entries, "maximum": goals.max_stars(config), "claimed": entrant.claimed_stars,
            "earned": sum(row.stars for row in claims.values()),
            "unclaimed": sum(row.stars for row in claims.values() if not row.claimed_at and row.expires_at > now)}


def dashboard(db, user, event_id, now, *, news_page=0, news_limit=20):
    event = _event(db, event_id)
    config = studio.revision(db, event, published=True).config
    _entrant(user)
    if not goals.tournament(config):
        raise ValueError("This event uses its existing campaign dashboard.")
    entrant = membership(db, event, user.id)
    from services.event_studio_operations import public_config
    presentation = public_config(db, event, config)
    max_stars = goals.max_stars(config)
    places = event_seats.view(db, event, config)
    full = bool(places and places["full"] and not entrant)
    view = {"id": event.id, "name": event.name, "joined": bool(entrant), "format": config["format"],
            "command": f"/event_{event.command_id.lower()}" if event.command_id else None,
            "timezone": config["timezone"], "banner": presentation["banner_url"], "description": presentation["description"],
            "open": schedule.utc_text(event.opens_at), "close": schedule.utc_text(event.closes_at),
            "enroll_until": schedule.utc_text(legacy._cutoff(event, config)), "fixture_count": len(config["fixtures"]),
            "difficulty": config.get("difficulty") or "hard", "maximum": max_stars,
            "entry_fee": paid_entry.fee(config), "entry_requirement": paid_entry.describe(config),
            "registration_open": _registration_open(event, config, now) and not full,
            "places": places, "join_reason": event_seats.full_message(places) if full else None,
            "lobby_v2": config["competition"].get("lobby_v2", False),
            "template": config["schedule"].get("template") or None,
            "previous_edition": config.get("previous_edition"),
            "progressive_objectives": bool(config.get("objective_ladders")),
            "modes": [mode for mode in config["competition"]["modes"] if mode_enabled(config, mode)],
            "mode_reasons": {mode: mode_reason(config, mode) for mode in ("solo", "multi")},
            "lobby_visibility": config["competition"].get("lobby_visibility", "context"),
            "objectives": [{**obj, "title": obj.get("title") or goals.METRICS[obj["metric"]]}
                           for obj in goals.active_rows(config)],
            "milestones": sorted(config["milestones"], key=lambda m: m["stars"]),
            "teams": [team_cards(config, key) for key in config["snapshot"]]}
    if entrant is None:
        view["calendar"] = real_series.calendar(config, presentation.get("real_results"))
        view["participation_block"] = next((entry for entry in participation.active(db, user.id, now)
                                           if entry["event_id"] != event.id), None)
        return view
    room = db.get(StudioCompetition, entrant.competition_id)
    view.update(room=_lobby_view(db, room, event, config, entrant, user, now), team=entrant.team_key,
                instance_code=room.command_code,
                tier=entrant.reward_tier, claim_days=config["claim_days"])
    if room.status == "lobby":
        return view
    rows = _rows(db, room)
    board = legacy.table(_table_config(config), rows)
    unresolved = [rules.fixture_rows(config)[fixture.fixture_key]["round"] for fixture, res in rows if not res]
    current_round = min(unresolved, default=0)
    managers = {team["key"]: team["owner"] for team in view["room"]["teams"]}
    for standing in board:
        standing["manager"] = managers[standing["team"]] or "BOT"
    ai = competition_ai.pins(db, room) if config.get("ai_manager_seed") else {}
    if ai:
        records = competition_ai.scouting(rows, ai)
        view["ai_managers"] = [{"team": config["snapshot"][team]["name"], **competition_ai.public(*pin),
                                **records[team]} for team, pin in ai.items() if competition_ai.public(*pin)]
    view["fixtures"] = [_fixture_view(fixture, res, entrant, config, now, event,
                                      rules.fixture_rows(config)[fixture.fixture_key]["round"] <= current_round,
                                      managers={key: managers[key] for key in (fixture.home, fixture.away) if key})
                        for fixture, res in rows]
    history = real_series.history(config, presentation.get("real_results"), view["fixtures"])
    if history:
        view["history"] = history
    view["standings"] = board
    view["my_standing"] = next(item for item in board if item["team"] == entrant.team_key)
    view["remaining"] = sum(item["personal"] and item["result"] is None for item in view["fixtures"])
    recent = [res for fixture, res in rows if res and entrant.team_key in (fixture.home, fixture.away)]
    view["form"] = [("W" if res.winner == entrant.team_key else "L" if res.winner else
                     "T" if res.kind == "completed" else "NR") for res in recent[-5:]]
    view["trophy"] = progression.trophy(config, entrant, rows, board)
    series = progression.world_tour(_table_config(config), rows)
    if series:
        view["tour_series"] = series
    if not view["trophy"] and room.status == "completed":
        playoffs = [item for item in config["fixtures"] if item["stage"] == "playoff" and item["key"] != "third-place"]
        if playoffs:
            final_key = brackets.effective_final(config, rows)
            fixture, outcome = next((f, res) for f, res in rows if f.fixture_key == final_key)
            if outcome and outcome.kind == "no_result" and fixture.home and fixture.away:
                seed_order = [side["team"] for side in board] if any(
                    f["stage"] == "league" for f in config["fixtures"]) else list(config["snapshot"])
                if entrant.team_key == min((fixture.home, fixture.away), key=seed_order.index):
                    view["trophy"] = "Tournament champion · advanced by seed"
    view["stars"] = _progress(db, entrant, config, now)
    view["rewards"] = [_reward_view(row, now) for row in db.scalars(
        select(StudioCompetitionReward).filter_by(participant_id=entrant.id).order_by(StudioCompetitionReward.id))]
    if event_pass.enabled(config):
        view["event_pass"] = event_pass.view(config, entrant, view["rewards"],
                                              event.closes_at + timedelta(days=config["claim_days"]), now)
    if star_shop.enabled(config):
        view["star_shop"] = star_shop.view(db, config, entrant, _tier(db, entrant))
    settings = config["competition"]
    from services import competition_sources as universe
    view["universe_analytics"] = universe.enabled(universe.LIVE) and universe.flag("ANALYTICS")
    if settings.get("dressing_room"):
        view["dressing_room"] = insights.dressing_room(config, entrant.team_key,
            insights.performances(db, room.id, team=entrant.team_key), now)
        view["dressing_room"]["informational"] = room.kind != "solo" or not settings.get("management_cap")
    if settings.get("qualification") and room.status != "cancelled":
        table_config = _table_config(config)
        view["qualification"] = insights.qualification(table_config, rows, board)
        view["qualification_scenario"] = insights.win_out_scenario(
            table_config, rows, board, view["qualification"], entrant.team_key)
        if view["qualification"] and settings.get("predictor_samples"):
            view["qualification_estimate"] = predictor.cached(db, room)
    if settings.get("news"):
        view["news"] = insights.match_news(_table_config(config), rows, insights.performances(db, room.id),
                                           limit=news_limit, offset=news_page * news_limit)
    if config["schedule"].get("template") == "dynasty":
        view["dynasty_history"] = manager.dynasty_history(db, user, entrant, config)
    if settings.get("manager_profile"):
        view["manager"] = manager.profile(db, user)
    if settings.get("honour_board"):
        view["trophies"] = manager.trophies(db, user)
    if settings.get("honour_board"):
        snapshot = db.get(StudioHonourSnapshot, (room.id, 1))
        current = snapshot and snapshot.detail.get("rules_version") == 3
        honours = snapshot.detail if current else (
            insights.honour(_table_config(config), rows, board, cricket_stats.completed(
                db, config, rows, {entry.team_key for entry in _entries(db, room) if entry.user_id is not None}))
            if room.status == "completed" else None)
        view["honour_board"] = dict(honours or {"awards": {}, "champion_name": None})
        art = db.scalar(select(StudioAwardMedia.generated_at).filter_by(competition_id=room.id)) if current else None
        view["honour_board"]["media_ready"] = art is not None
    view["leaderboard"] = leaderboard(db, event, entrant, room.kind)
    return view


def _reward_view(row, now):
    return {"id": row.id, "source": row.source, "tier": row.tier, "assets": {k: v for k, v in row.assets.items() if k != "items"},
            "items": [item["label"] for item in row.assets.get("items", [])],
            "expires_at": schedule.utc_text(row.expires_at), "status": "claimed" if row.claimed_at else
            "expired" if row.expires_at <= now else "claimable", "receipt": row.ledger_id}


def leaderboard(db, event, entrant, mode):
    rows = db.execute(select(StudioParticipant.id, StudioParticipant.claimed_stars,
                             StudioParticipant.user_id, User.first_name, User.username)
        .select_from(StudioParticipant).join(StudioCompetition, StudioCompetition.id == StudioParticipant.competition_id)
        .join(User, User.id == StudioParticipant.user_id)
        .where(StudioParticipant.event_id == event.id, StudioParticipant.revision == entrant.revision,
               StudioCompetition.kind == mode, StudioCompetition.started_at.is_not(None))
        .order_by(StudioParticipant.claimed_stars.desc(), StudioParticipant.id).limit(25)).all()
    return [{"rank": i, "name": "You" if user_id == entrant.user_id else first or username or "Manager", "stars": stars}
            for i, (_, stars, user_id, first, username) in enumerate(rows, 1)]


def arena(db, user, fixture_id, now):
    from services.crickidex_arena import serialize_event_match
    from services.event_media_service import get_miniapp_event_gifs
    from services.event_sound_service import get_miniapp_event_sounds

    row, room, event, config = _fixture(db, fixture_id)
    entrant = _fixture_player(db, room, row, user)
    if not row.state:
        raise ValueError("This fixture has no live checkpoint.")
    result = db.get(StudioFixtureResult, row.id)
    view = _fixture_view(row, result, entrant, config, now, event, True)
    state = row.state
    opponent = next((p for key, p in _managers(db, room, row).items() if key != entrant.team_key), None)
    overlay = {**view, "name": event.name, "id": event.id, "game_id": row.id,
               "play_mode": state["play_mode"], "player_paused": bool(state.get("event_paused")),
               "event_paused": event.status == "paused", "venue": state.get("stadium"),
               "weather": (state.get("conditions") or {}).get("weather"),
               "super_over_round": state.get("event_super_over_round"),
               "difficulty": cricket.difficulty(rules.fixture_rules(config, row.fixture_key), "tournament_team"),
               "objectives": [], "competition_id": room.id,
               "reward_eligible": bool(db.scalar(select(StudioCompetitionReward.id).filter_by(
                   participant_id=entrant.id, source=f"fixture:{row.id}")))}
    payload = serialize_event_match(db, row, entrant, event, user, result, overlay, state=state,
                                    opponent_user=db.get(User, opponent.user_id) if opponent else None)
    payload.update(eventGifs=get_miniapp_event_gifs(db), eventSounds=get_miniapp_event_sounds(db))
    return payload


def operate(db, event, action, actor, reason, now, *, shift=None):
    rooms = db.scalars(select(StudioCompetition).filter_by(event_id=event.id)
                       .where(StudioCompetition.status.in_(("lobby", "running")))
                       .order_by(StudioCompetition.id).with_for_update()).all()
    for room in rooms:
        if room.status == "lobby" and action == "resume":
            room.join_until += shift
            room.version += 1
            card = db.get(StudioLobbyCard, room.id)
            if card:
                card.due_at = now
        if room.status == "lobby" and action == "cancel":
            room.status, room.closed_at = "cancelled", now
            room.version += 1
            group.enqueue(db, room, _config(db, room), "lobby:cancelled",
                          f"{event.name}: registration cancelled.", now)
        if room.status != "running":
            continue
        for fixture, result in _rows(db, room):
            if result:
                continue
            if action == "resume":
                fixture.opens_at += shift
                fixture.deadline += shift
                fixture.due_at += shift
                if fixture.next_pick_at:
                    fixture.next_pick_at += shift
                fixture.version += 1
            elif action == "cancel":
                fixture.status = "cancelled"
                fixture.version += 1
                fixture.next_pick_at = None
                db.add(StudioFixtureResult(fixture_id=fixture.id, kind="cancelled",
                                           detail={"reason": reason}, recorded_at=now))
        if action == "cancel":
            room.status, room.closed_at = "cancelled", now
            room.version += 1


def administer(db, event_id, actor, action, target, reason, now, *, deadline=None):
    reason = reason.strip() if isinstance(reason, str) else ""
    if not reason or len(reason) > 500:
        raise ValueError("Enter an operations reason.")
    if action == "close_lobby":
        room, event, config = _room(db, target, write=True)
        if event.id != event_id or room.status != "lobby":
            raise ValueError("Only a pre-start lobby can be closed.")
        _cancel(db, room, now)
        group.enqueue(db, room, config, "lobby:cancelled", f"{event.name}: lobby closed.", now)
        _audit(db, event.id, actor, action, now, competition=room.id, reason=reason)
        return
    row, room, event, config = _fixture(db, target, write=True)
    if event.id != event_id or row.status not in PENDING:
        raise ValueError("This fixture already has an official result or is unavailable.")
    if action == "extend":
        end = schedule.utc_instant(deadline, config["timezone"])
        if not max(now, row.deadline) < end or end + legacy._grace(config, row.fixture_key) > event.closes_at:
            raise ValueError("Extend within the event's published close and grace period.")
        row.deadline = end
        row.due_at = end + legacy._grace(config, row.fixture_key) if row.started_at else end
        row.version += 1
    elif action == "retry_fixture" and row.failure_at:
        if now > (row.due_at if row.started_at else row.deadline):
            raise ValueError("Extend the fixture within the event window before retrying its checkpoint.")
        row.failure_at = row.failure_type = None
        row.version += 1
    elif action == "void_fixture" and row.failure_at:
        _finish(db, row, room, event, config, "no_result", now, reason="verified_technical_incident")
    else:
        raise ValueError("That technical operation is unavailable.")
    _audit(db, event.id, actor, action, now, fixture=row.id, reason=reason, deadline=deadline)


def browser(db, user, now):
    rows = db.execute(select(StudioEvent, StudioRevision).join(StudioRevision, and_(
        StudioEvent.id == StudioRevision.event_id, StudioEvent.published_number == StudioRevision.number))
        .where(StudioEvent.status.in_(studio.OPEN_STATUSES), StudioEvent.opens_at <= now, StudioEvent.closes_at > now)).all()
    from services.event_studio_operations import public_config
    published = [(event, public_config(db, event, rev.config))
                 for event, rev in rows if rev.config["kind"] == "live"]
    return sorted(published, key=lambda pair: (not pair[1].get("featured"), pair[0].closes_at, pair[0].id))


def take_start_notices(db, now, limit=10):
    """Reserve each joined player's start notification once, before networking."""
    pending = db.execute(select(StudioCompetitionNotice.competition_id, StudioCompetitionNotice.user_id,
                                StudioCompetition.event_id, StudioEvent.name, User.telegram_id)
                         .join(StudioCompetition, StudioCompetition.id == StudioCompetitionNotice.competition_id)
                         .join(StudioEvent, StudioEvent.id == StudioCompetition.event_id)
                         .join(User, User.id == StudioCompetitionNotice.user_id)
                         .where(StudioCompetitionNotice.sent_at.is_(None), StudioCompetition.status == "running",
                                StudioEvent.status.in_(studio.OPEN_STATUSES), User.is_banned.is_(False),
                                User.dm_blocked.is_(False), User.notifications_enabled.is_(True))
                         .order_by(StudioCompetitionNotice.created_at).limit(limit)).all()
    sent = []
    for room_id, user_id, event_id, name, tg in pending:
        taken = db.execute(update(StudioCompetitionNotice).where(
            StudioCompetitionNotice.competition_id == room_id, StudioCompetitionNotice.user_id == user_id,
            StudioCompetitionNotice.sent_at.is_(None)).values(sent_at=now))
        if taken.rowcount:
            sent.append((tg, event_id, name))
    return sent
