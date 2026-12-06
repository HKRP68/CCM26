"""One free fan preference per viewer and completed fixture."""

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from models import TournamentFanVote as Vote, TournamentMatch, TournamentTeam
from services import tournament_intelligence as intel


def ballot(session, tour, fixture_id=None):
    query = intel.fixtures_query(session, tour).filter(
        TournamentMatch.status == "completed", TournamentMatch.team1_id.isnot(None),
        TournamentMatch.team2_id.isnot(None))
    fixture = (query.filter_by(id=fixture_id).first() if fixture_id else
               query.order_by(TournamentMatch.completed_at.desc().nullslast(), TournamentMatch.id.desc()).first())
    if not fixture or fixture.team1_id == fixture.team2_id:
        raise ValueError("No completed fixture is available for voting.")
    ids = (fixture.team1_id, fixture.team2_id)
    teams = {team.id: team.name for team in session.query(TournamentTeam).filter(
        TournamentTeam.tournament_id == tour.id, TournamentTeam.id.in_(ids))}
    if set(teams) != set(ids):
        raise ValueError("The teams in this vote are unavailable.")
    votes = dict(session.query(Vote.team_id, func.count()).filter(
        Vote.fixture_id == fixture.id, Vote.fixture_created_at == fixture.created_at,
        Vote.team_id.in_(ids)).group_by(Vote.team_id))
    return fixture.id, [(key, teams[key], votes.get(key, 0)) for key in ids]


def vote(session, tour, actor, fixture_id, team_id):
    _, teams = ballot(session, tour, fixture_id)
    fixture = session.get(TournamentMatch, fixture_id)
    if team_id not in {row[0] for row in teams}:
        raise ValueError("Select a team in this fixture.")
    row = session.get(Vote, (fixture_id, actor))
    if row is None:
        try:
            with session.begin_nested():
                row = Vote(fixture_id=fixture_id, telegram_id=actor, team_id=team_id)
                session.add(row)
                session.flush()
        except IntegrityError:
            row = session.get(Vote, (fixture_id, actor))
    row.fixture_created_at = fixture.created_at
    row.team_id = team_id
