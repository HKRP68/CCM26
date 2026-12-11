"""Reopen a live fixture without deleting its original schedule or evidence."""
from datetime import datetime

from models import AdminLog, Match, TournamentMatch, TournamentStage

RESET_ACTION = "tournament_live_fixture_reset"


def was_reset_attempt(session, fixture_id, match_id):
    """Fence late completions/releases from attempts predating an admin reset."""
    if not fixture_id:
        return False
    events = (session.query(AdminLog)
              .filter_by(action=RESET_ACTION, target_type="tournament_fixture",
                         target_id=int(fixture_id))
              .order_by(AdminLog.timestamp.desc(), AdminLog.id.desc()).all())
    if not events:
        return False
    if not match_id:
        return True
    match_id = int(match_id)
    if any(event.detail == f"old_match_id={match_id}" for event in events):
        return True
    match = session.get(Match, match_id)
    return bool(match is None or match.created_at is None
                or match.created_at <= events[0].timestamp)


def reset_live_fixture(session, tournament_id, fixture_id, expected_match_id):
    """Reopen only a live fixture; callers commit or roll back atomically."""
    fx = session.get(TournamentMatch, int(fixture_id))
    if fx is None or fx.tournament_id != int(tournament_id):
        raise ValueError("Fixture not found in this tournament.")
    match = (session.get(Match, expected_match_id, with_for_update=True)
             if expected_match_id else None)
    if fx.tournament_stage_id is not None:
        from services import tournament_studio
        tournament_studio._lock(session, fx.tournament_id)
    session.refresh(fx, with_for_update=True)
    if fx.status != "live" or fx.match_id != expected_match_id:
        raise ValueError("Fixture changed. Refresh the schedule and try again.")
    if not fx.match_no:
        raise ValueError("Only numbered scheduled fixtures can be reopened.")
    if fx.tournament_stage_id is not None:
        stage = session.get(TournamentStage, fx.tournament_stage_id)
        if stage is None or stage.state != "active":
            raise ValueError("Only fixtures in an active stage can be reopened.")
    if match is not None:
        if match.tournament_id not in (None, fx.tournament_id):
            raise ValueError("The linked match belongs to another tournament.")
        if match.status == "completed" and (match.winner_id is not None
                                            or match.loser_id is not None
                                            or match.margin_type):
            raise ValueError("A finished result exists. Use result recovery or review it first.")
        match.tournament_id = None
    session.add(AdminLog(action=RESET_ACTION, target_type="tournament_fixture",
                         target_id=fx.id, target_name=f"Match {fx.match_no}",
                         detail=f"old_match_id={fx.match_id or 0}",
                         timestamp=datetime.utcnow()))
    fx.status = "scheduled"
    fx.match_id = None
    fx.season_number = None
    fx.is_simulated = False
    fx.replay_claimed_at = None
    fx.winner_team_id = None
    fx.result_type = fx.result_text = None
    fx.inn1_runs = fx.inn1_wickets = fx.inn1_balls = None
    fx.inn2_runs = fx.inn2_wickets = fx.inn2_balls = None
    fx.host_user_id = fx.target_user_id = None
    fx.scorecard_json = None
    fx.completed_at = None
    session.flush()
    return fx
