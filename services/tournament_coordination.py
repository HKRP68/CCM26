"""Voluntary readiness and invitations. Fixture state is read-only here."""

from datetime import datetime, timedelta
from secrets import token_hex

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from models import TournamentAvailability as Availability, TournamentChallenge as Challenge, TournamentMatch, User
from services import league_schedule_service as schedule, tournament_intelligence as intel, tournament_service as ts, tournament_studio

INVITE_COOLDOWN = timedelta(seconds=60)
INVITE_LIFETIME = timedelta(minutes=10)


def _active(session, tour, chat_id, now):
    return session.query(Availability).filter_by(tournament_id=tour.id, chat_id=chat_id,
                                                 tournament_created_at=tour.created_at).filter(Availability.expires_at > now)


def set_ready(session, tour, actor, chat_id, config, ready, now=None):
    now = now or datetime.utcnow()
    if chat_id != tour.announce_chat_id or not intel.owned_team_ids(session, tour, actor):
        raise ValueError("Availability is for tournament participants in its announcement group.")
    if ready and (tour.status != ts.PLAYABLE_STATUS or not tour.is_active):
        raise ValueError("Availability opens when the tournament is active.")
    expires = now + timedelta(minutes=config.get("availability_minutes", 60)) if ready else now
    key = (tour.id, actor)
    row = session.get(Availability, key)
    if row is None:
        try:
            with session.begin_nested():
                row = Availability(tournament_id=tour.id, telegram_id=actor, chat_id=chat_id, expires_at=expires)
                session.add(row)
                session.flush()
        except IntegrityError:
            row = session.get(Availability, key)
    if row.tournament_created_at != tour.created_at:
        row.last_invited_at = None
    row.tournament_created_at = tour.created_at
    row.chat_id, row.expires_at = chat_id, expires
    return expires


def _team_ids(team, tour):
    if ts.tournament_kind(tour) == ts.KIND_LETSPLAY:
        return {team.user_tg_id} if team.user_tg_id else set()
    return set(ts.team_member_ids(team)) if team.challenge_team_id else set()


def _open_pairs(session, tour):
    if tour.status != ts.PLAYABLE_STATUS or not tour.is_active:
        return []
    boundary = schedule.open_round(session, tour.id)
    stage = tournament_studio.active_stage(session, tour.id)
    seen, pairs = set(), []
    rows = (intel.fixtures_query(session, tour)
            .filter(TournamentMatch.status == "scheduled", TournamentMatch.team1_id.isnot(None),
                    TournamentMatch.team2_id.isnot(None))
            .order_by(TournamentMatch.round_no, TournamentMatch.match_no, TournamentMatch.id))
    for row in rows:
        key = frozenset((row.team1_id, row.team2_id))
        if len(key) == 2 and key not in seen and intel.fixture_status(tour, row, boundary, stage.id if stage else None) == "open":
            seen.add(key)
            pairs.append(row)
    return pairs


def eligible(session, tour, actor, chat_id, now=None):
    if chat_id is None or chat_id != tour.announce_chat_id:
        return []
    now = now or datetime.utcnow()
    teams = {team.id: team for team in tour.teams}
    memberships = {key: _team_ids(team, tour) for key, team in teams.items()}
    active = {row.telegram_id for row in _active(session, tour, chat_id, now)}
    result = []
    for fx in _open_pairs(session, tour):
        for own, other in ((fx.team1_id, fx.team2_id), (fx.team2_id, fx.team1_id)):
            if actor in memberships.get(own, set()):
                for rival in sorted(memberships.get(other, set()) & active - {actor}):
                    result.append((fx, teams[own], teams[other], rival))
    return result


def invite(session, tour, actor, chat_id, fixture_id, opponent, now=None):
    now = now or datetime.utcnow()
    pairings = [entry for entry in eligible(session, tour, actor, chat_id, now)
                if entry[0].id == fixture_id and entry[3] == opponent]
    if not pairings:
        raise ValueError("This fixture or opponent is unavailable.")
    if len(pairings) > 1:
        raise ValueError("Both players can represent either team. Use the tournament play command to choose your sides.")
    match = pairings[0]
    guest = session.query(User).filter_by(telegram_id=opponent).first()
    if guest is None or guest.needs_debut or guest.is_banned:
        raise ValueError("The opponent needs to complete debut before playing.")
    if not _active(session, tour, chat_id, now).filter_by(telegram_id=actor).filter(
            or_(Availability.last_invited_at.is_(None), Availability.last_invited_at <= now - INVITE_COOLDOWN)
    ).update({Availability.last_invited_at: now}, synchronize_session=False):
        raise ValueError("Opt in with /tready and wait a minute between requests.")
    token = token_hex(8)
    created_at = match[0].created_at
    values = dict(requester_id=actor, recipient_id=opponent, chat_id=chat_id,
                  token=token, status="pending", expires_at=now + INVITE_LIFETIME,
                  fixture_created_at=created_at)
    updated = (session.query(Challenge).filter_by(fixture_id=fixture_id)
               .filter(or_(Challenge.expires_at <= now, Challenge.fixture_created_at.is_distinct_from(created_at)))
               .update(values, synchronize_session=False))
    if not updated:
        try:
            with session.begin_nested():
                session.add(Challenge(fixture_id=fixture_id, **values))
                session.flush()
        except IntegrityError as exc:
            raise ValueError("A recent challenge already covers this fixture.") from exc
    return token, match[2].name


def respond(session, tour, actor, chat_id, fixture_id, token, accept, now=None):
    now = now or datetime.utcnow()
    if chat_id != tour.announce_chat_id:
        raise ValueError("This challenge belongs to another group.")
    fixture = session.get(TournamentMatch, fixture_id) if 0 < fixture_id < 2**31 else None
    if not fixture or fixture.tournament_id != tour.id:
        raise ValueError("This challenge is stale.")
    q = session.query(Challenge).filter_by(fixture_id=fixture_id, token=token, fixture_created_at=fixture.created_at,
                                           chat_id=chat_id, recipient_id=actor, status="pending")
    q = q.filter(Challenge.expires_at > now)
    row = q.first()
    if not row:
        raise ValueError("This challenge is stale or belongs to another player.")
    match = None
    if accept:
        matches = [entry for entry in eligible(session, tour, row.requester_id, chat_id, now)
                   if entry[0].id == fixture_id and entry[3] == actor]
        if len(matches) != 1 or not _active(session, tour, chat_id, now).filter_by(telegram_id=row.requester_id).first():
            raise ValueError("This fixture or player is no longer available.")
        match = (*matches[0][:3], row.requester_id)
    if not q.update({Challenge.status: "accepted" if accept else "declined"}, synchronize_session=False):
        raise ValueError("This challenge has already been answered.")
    return match
