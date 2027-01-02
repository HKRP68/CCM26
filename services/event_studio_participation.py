"""One active Live Event per account, derived from official seats and results."""

from sqlalchemy import select

from models_events import (StudioCompetition, StudioEnrollment, StudioEvent, StudioFixture,
                           StudioFixtureResult, StudioGame, StudioParticipant, StudioResult, StudioRevision)
from services import event_studio_insights as insights
from services.economy_transactions import lock_user_for_update


class AlreadyParticipating(ValueError):
    def __init__(self, current):
        self.current = current
        super().__init__(f"You are already participating in {current['event']}. "
                         "Complete that Live Event before joining another.")


def _remaining(config, rows, team):
    from services.event_studio_play import table, _resolve

    pending = [fixture for fixture, result in rows if result is None]
    if any(team in (fixture.home, fixture.away) for fixture in pending):
        return True
    locked = [fixture for fixture in pending if not (fixture.home and fixture.away)]
    if not locked:
        return False
    definitions = {fixture['key']: fixture for fixture in config['fixtures']}
    by_key = {fixture.fixture_key: (fixture, result) for fixture, result in rows}
    board = table(config, rows)
    qualification = {row['group']: row['status'] for row in
                     insights.qualification(config, rows, board) or [] if row['team'] == team}

    def possible(key, seen):
        fixture, _ = by_key[key]
        if fixture.home and fixture.away:
            return team in (fixture.home, fixture.away)
        if key in seen:
            return True
        definition = definitions[key]
        try:
            sides = _resolve(config, definition, rows)
        except (KeyError, ValueError, IndexError, TypeError):
            sides = None
        if sides:
            return team in sides
        for slot in (definition['home'], definition['away']):
            kind, _, dependency = slot.partition(':')
            if not dependency:
                if slot == team:
                    return True
            elif kind in ('rank', 'group_rank'):
                group = dependency.split(':')[0] if kind == 'group_rank' else ''
                if group and team not in config['schedule']['groups'][group]:
                    continue
                if qualification.get(group) != 'eliminated':
                    return True
            else:
                feeder = by_key.get(dependency)
                if feeder and feeder[1] and feeder[1].winner:
                    match, result = feeder
                    if kind == 'winner' and result.winner == team:
                        return True
                    if kind == 'loser' and team in (match.home, match.away) and result.winner != team:
                        return True
                elif not feeder or possible(dependency, seen | {key}):
                    return True
        return False

    return any(possible(fixture.fixture_key, set()) for fixture in locked)


def active(db, user_id, now):
    """Return every active entry, including historical conflicts, by CMU ID."""
    terminal = ('cancelled', 'completed', 'archived', 'deleted')
    shared = db.execute(select(StudioParticipant, StudioCompetition, StudioEvent)
                        .join(StudioCompetition, StudioCompetition.id == StudioParticipant.competition_id)
                        .join(StudioEvent, StudioEvent.id == StudioParticipant.event_id)
                        .where(StudioParticipant.user_id == user_id, StudioEvent.status.notin_(terminal),
                               StudioCompetition.status.in_(('lobby', 'running', 'paused'))))
    entries = []
    for seat, room, event in shared:
        config = db.get(StudioRevision, (seat.event_id, seat.revision)).config
        rows = [] if room.status == 'lobby' else db.execute(select(StudioFixture, StudioFixtureResult)
            .outerjoin(StudioFixtureResult, StudioFixtureResult.fixture_id == StudioFixture.id)
            .where(StudioFixture.competition_id == room.id)).all()
        if room.status == 'lobby' and room.join_until <= now and event.status != 'paused':
            # The worker may start this lobby as soon as its registration window closes.
            continue_if_empty = db.scalar(select(StudioParticipant.id).where(
                StudioParticipant.competition_id == room.id, StudioParticipant.user_id == room.host_id)) is None
            if continue_if_empty:
                continue
        points = {**config['points'], 'no_result': config['competition']['double_no_show_points']}
        if room.status == 'lobby' or not rows or _remaining({**config, 'points': points}, rows, seat.team_key):
            entries.append(_summary(event, config, seat, rows, room=room))
    legacy = db.execute(select(StudioEnrollment, StudioEvent).join(StudioEvent)
                        .where(StudioEnrollment.user_id == user_id, StudioEvent.status.notin_(terminal)))
    for seat, event in legacy:
        config = db.get(StudioRevision, (seat.event_id, seat.revision)).config
        if config['kind'] != 'live':
            continue
        rows = db.execute(select(StudioGame, StudioResult)
            .outerjoin(StudioResult, StudioResult.game_id == StudioGame.id)
            .where(StudioGame.enrollment_id == seat.id)).all()
        if not rows or _remaining(config, rows, seat.team_key):
            entries.append(_summary(event, config, seat, rows))
    return sorted(entries, key=lambda row: row['event_id'])


def _summary(event, config, seat, rows, *, room=None):
    fixtures = [result for fixture, result in rows if seat.team_key in (fixture.home, fixture.away)]
    return {'event': event.name, 'event_id': event.id, 'team': config['snapshot'][seat.team_key]['name'],
            'mode': ('Play with Friends' if room.kind == 'multi' else 'Solo Tournament') if room else
                    ('Own Roster' if seat.mode == 'own_roster' else 'Live Event'),
            'status': 'Paused' if event.status == 'paused' else
                      ('Registration' if room and room.status == 'lobby' else 'Active'),
            'played': sum(result is not None for result in fixtures), 'total': len(fixtures),
            'lobby': room.id if room and room.status == 'lobby' else None}


def check(db, user, event_id, now):
    """Serialize eligibility, seat creation and wallet changes across services."""
    user = lock_user_for_update(db, user)
    blocked = next((entry for entry in active(db, user.id, now) if entry['event_id'] != event_id), None)
    if blocked:
        raise AlreadyParticipating(blocked)
    return user
