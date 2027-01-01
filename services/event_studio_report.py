"""What happened in an event, for the operator: numbers, matches and who got how far."""

from datetime import timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import defer

from models import User
from models_events import (StudioCompetition, StudioCompetitionReward, StudioContribution, StudioEnrollment,
                           StudioEntitlement, StudioFixture, StudioFixtureResult, StudioGame, StudioParticipant,
                           StudioResult)
from services import event_studio_rules as rules
from services.event_studio_play import PENDING

PAGE = 50
VIEWS = {"stuck": "Stuck", "open": "Still to play", "done": "Finished", "all": "All"}
STATUSES = {"locked": "Waiting for teams", "scheduled": "Not started", "in_progress": "Being played",
            "simulating": "Being simulated", "no_result": "No result", "technical_void": "Voided"}
PLAYED = ("completed", "success", "failed")


def slot(config, key):
    """A team's name, or how a playoff place is filled while its team is unknown."""
    team = next((row for row in config["teams"] if row["key"] == key), None)
    if team:
        return team["name"]
    kind, _, target = str(key or "").partition(":")
    if kind == "rank":
        return f"Rank {target}"
    if kind == "group_rank":
        group, _, rank = target.partition(":")
        return f"Group {group.upper()} rank {rank}"
    if kind in ("winner", "loser"):
        return f"{kind.title()} of {match_name(target)}"
    return str(key) if key else "To be decided"


def match_name(key):
    return str(key).replace("-", " ").replace("_", " ").capitalize()


def local(value, zone, style="%d %b %Y, %H:%M"):
    """A saved UTC time on the event's own clock."""
    if isinstance(value, str):
        from services.event_studio_schedule import utc_instant
        value = utc_instant(value, zone)
    return value.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone)).strftime(style) if value else ""


def schedule_rows(config):
    """The published fixture list with names and local times."""
    zone = config["timezone"]
    rows = []
    for row in config["fixtures"]:
        ground = {**row, **(config["fixture_overrides"].get(row["key"]) or {})}
        rows.append({"name": match_name(row["key"]), "round": row["round"],
                     "home": slot(config, row["home"]), "away": slot(config, row["away"]),
                     "opens": local(row["opens_at"], zone), "deadline": local(row["deadline"], zone),
                     **{field: ground.get(field) or config[field] or "—" for field in ("pitch", "venue", "weather")}})
    return rows


def _stuck(table):
    return and_(table.failure_at.is_not(None), table.status.in_(PENDING))


def overview(db, event_ids):
    """Players, stuck matches and rewards of many events, in a fixed number of queries."""
    totals = {key: {"players": 0, "stuck": 0, "rewards": 0, "claimed": 0} for key in event_ids}
    if not totals:
        return totals
    keys = list(totals)
    campaigns = StudioEnrollment.event_id
    shared = StudioParticipant.event_id
    queries = (
        ("players", select(campaigns, func.count()).where(campaigns.in_(keys)).group_by(campaigns)),
        ("players", select(shared, func.count()).where(shared.in_(keys), StudioParticipant.user_id.is_not(None))
         .group_by(shared)),
        ("stuck", select(campaigns, func.count()).join(StudioGame, StudioGame.enrollment_id == StudioEnrollment.id)
         .where(campaigns.in_(keys), _stuck(StudioGame)).group_by(campaigns)),
        ("stuck", select(StudioCompetition.event_id, func.count())
         .join(StudioFixture, StudioFixture.competition_id == StudioCompetition.id)
         .where(StudioCompetition.event_id.in_(keys), _stuck(StudioFixture)).group_by(StudioCompetition.event_id)),
    )
    for field, query in queries:
        for key, count in db.execute(query):
            totals[key][field] += count
    for query in (
            select(campaigns, func.count(), func.count(StudioEntitlement.claimed_at))
            .join(StudioEntitlement, StudioEntitlement.enrollment_id == StudioEnrollment.id)
            .where(campaigns.in_(keys)).group_by(campaigns),
            select(shared, func.count(), func.count(StudioCompetitionReward.claimed_at))
            .join(StudioCompetitionReward, StudioCompetitionReward.participant_id == StudioParticipant.id)
            .where(shared.in_(keys)).group_by(shared)):
        for key, earned, claimed in db.execute(query):
            totals[key]["rewards"] += earned
            totals[key]["claimed"] += claimed
    return totals


def _view(table, view):
    return {"stuck": [_stuck(table)], "open": [table.status.in_(PENDING)],
            "done": [table.status.not_in(PENDING)]}.get(view, [])


def _people(search):
    """A filter on players for what was typed: a name, an @username or a Telegram ID."""
    text = search.lstrip("@")
    found = [User.first_name.icontains(text, autoescape=True), User.username.icontains(text, autoescape=True)]
    if text.isdigit() and len(text) < 19:
        found.append(User.telegram_id == int(text))
    return or_(*found)


def _person(first_name, username):
    return first_name or (f"@{username}" if username else "Player")


def matches(db, event, config, view, search, now):
    """One page of the event's matches, stuck ones first, with what can be done to each."""
    zone, search = config["timezone"], (search or "").strip()[:60]
    number = int(search) if search.isdigit() and len(search) < 10 else None
    live = config["kind"] == "live"

    personal = (select(StudioGame, User.first_name, User.username)
                .join(StudioEnrollment, StudioEnrollment.id == StudioGame.enrollment_id)
                .join(User, User.id == StudioEnrollment.user_id)
                .where(StudioEnrollment.event_id == event.id, *_view(StudioGame, view)))
    if live:
        # A campaign also stores the matches between two other teams.
        personal = personal.where(or_(_stuck(StudioGame), StudioGame.home == StudioEnrollment.team_key,
                                      StudioGame.away == StudioEnrollment.team_key))
    shared = (select(StudioFixture, StudioCompetition.id)
              .join(StudioCompetition, StudioCompetition.id == StudioFixture.competition_id)
              .where(StudioCompetition.event_id == event.id, *_view(StudioFixture, view)))
    if search:
        personal = personal.where(or_(_people(search), StudioGame.id == number) if number is not None else _people(search))
        rooms = (select(StudioParticipant.competition_id).join(User, User.id == StudioParticipant.user_id)
                 .where(StudioParticipant.event_id == event.id, _people(search)))
        found = StudioFixture.competition_id.in_(rooms)
        shared = shared.where(or_(found, StudioFixture.id == number) if number is not None else found)
    total = sum(db.scalar(select(func.count()).select_from(query.order_by(None).subquery("found")))
                for query in (personal.with_only_columns(StudioGame.id), shared.with_only_columns(StudioFixture.id)))

    rows = []
    def add(scope, match, who):
        pending, started = match.status in PENDING, match.started_at is not None
        stuck = pending and match.failure_at is not None
        rows.append({
            "scope": scope, "id": match.id, "version": match.version, "who": who,
            "name": match_name(match.fixture_key),
            "teams": f"{slot(config, match.home)} v {slot(config, match.away)}" if live else "",
            "status": STATUSES.get(match.status, match.status.capitalize()), "stuck": stuck,
            "failure": match.failure_type if stuck else None,
            "opens": local(match.opens_at, zone), "deadline": local(match.deadline, zone),
            "opens_value": local(match.opens_at, zone, "%Y-%m-%dT%H:%M"),
            "deadline_value": local(match.deadline, zone, "%Y-%m-%dT%H:%M"),
            "can_move": live and match.status in ("locked", "scheduled") and not started
            and event.status in ("scheduled", "live", "paused"),
            "can_extend": started and match.status == "in_progress" and event.status in (
                ("scheduled", "live", "paused") if scope == "campaign" else ("scheduled", "live", "paused", "closing")),
            "can_repair": stuck and event.status in ("scheduled", "live", "paused", "closing")
            and (scope == "competition" or match.status in ("in_progress", "simulating")),
        })

    for game, first, username in db.execute(
            personal.options(defer(StudioGame.state)).order_by(_stuck(StudioGame).desc(), StudioGame.deadline, StudioGame.id).limit(PAGE)):
        add("campaign", game, _person(first, username))
    for fixture, room in db.execute(
            shared.options(defer(StudioFixture.state), defer(StudioFixture.setup)).order_by(_stuck(StudioFixture).desc(), StudioFixture.deadline, StudioFixture.id).limit(PAGE)):
        add("competition", fixture, f"Room {room}")
    rows.sort(key=lambda row: not row["stuck"])
    return {"rows": rows[:PAGE], "total": total, "view": view, "search": search, "views": VIEWS}


def _campaigns(db, event, live):
    """(player, matches played, matches left, matches given up) for personal campaigns."""
    own = or_(StudioGame.home == StudioEnrollment.team_key, StudioGame.away == StudioEnrollment.team_key)
    counts = [func.coalesce(func.sum(case((StudioGame.status.in_(group), 1), else_=0)), 0)
              for group in (PLAYED, PENDING, ("forfeited", "abandoned"))]
    joined = and_(StudioGame.enrollment_id == StudioEnrollment.id, own) if live else (
        StudioGame.enrollment_id == StudioEnrollment.id)
    return db.execute(select(StudioEnrollment.user_id, *counts).select_from(StudioEnrollment)
                      .outerjoin(StudioGame, joined).where(StudioEnrollment.event_id == event.id)
                      .group_by(StudioEnrollment.id, StudioEnrollment.user_id)).all()


def _tournaments(db, event):
    """The same for shared tournaments, where several managers can share one match."""
    people = (StudioParticipant.event_id == event.id, StudioParticipant.user_id.is_not(None))
    played = dict(db.execute(select(StudioContribution.participant_id, func.count())
                             .join(StudioParticipant, StudioParticipant.id == StudioContribution.participant_id)
                             .where(*people).group_by(StudioContribution.participant_id)).all())
    own = and_(StudioFixture.competition_id == StudioParticipant.competition_id,
               or_(StudioFixture.home == StudioParticipant.team_key, StudioFixture.away == StudioParticipant.team_key))
    lost = and_(StudioFixtureResult.kind == "forfeited", StudioFixtureResult.winner != StudioParticipant.team_key)
    rows = db.execute(select(StudioParticipant.id, StudioParticipant.user_id,
                             func.coalesce(func.sum(case((StudioFixture.status.in_(PENDING), 1), else_=0)), 0),
                             func.coalesce(func.sum(case((lost, 1), else_=0)), 0))
                      .select_from(StudioParticipant).outerjoin(StudioFixture, own)
                      .outerjoin(StudioFixtureResult, StudioFixtureResult.fixture_id == StudioFixture.id)
                      .where(*people).group_by(StudioParticipant.id, StudioParticipant.user_id))
    return [(user, played.get(key, 0), left, lost) for key, user, left, lost in rows]


def report(db, event, config):
    """How far the players got and what the event has paid."""
    live = config["kind"] == "live"
    people = [*_campaigns(db, event, live), *_tournaments(db, event)]
    joined = len({user for user, *_ in people})
    played = {user for user, count, *_ in people if count}
    finished = {user for user, count, left, gone in people if count and not gone and (not left or not live)}
    earned, claimed, paid = set(), set(), dict.fromkeys(rules.ASSETS, 0)
    extras = 0
    for query in (
            select(StudioEnrollment.user_id, StudioEntitlement.assets, StudioEntitlement.claimed_at)
            .join(StudioEntitlement, StudioEntitlement.enrollment_id == StudioEnrollment.id)
            .where(StudioEnrollment.event_id == event.id),
            select(StudioParticipant.user_id, StudioCompetitionReward.assets, StudioCompetitionReward.claimed_at)
            .join(StudioCompetitionReward, StudioCompetitionReward.participant_id == StudioParticipant.id)
            .where(StudioParticipant.event_id == event.id, StudioParticipant.user_id.is_not(None))):
        for user, assets, when in db.execute(query):
            if not assets:
                continue
            earned.add(user)
            if when:
                claimed.add(user)
                for asset in paid:
                    paid[asset] += assets.get(asset, 0) or 0
                extras += len(assets.get("items") or [])
    def step(label, count):
        return {"label": label, "count": count, "share": round(100 * count / joined) if joined else None}
    return {"steps": [step("Joined", joined), step("Played a match", len(played)),
                      step("Played every match" if live else "Finished without giving up", len(finished)),
                      step("Earned a reward", len(earned)), step("Claimed a reward", len(claimed))],
            "paid": [{"name": {"coins": "Coins", "gems": "Gems", "quest_points": "Quest Points"}[asset],
                      "paid": amount, "budget": config["budget"].get(asset, 0)} for asset, amount in paid.items()],
            "extras": extras}
