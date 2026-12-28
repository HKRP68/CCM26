"""Read-only daily fixture projection, using the same snapshot as discipline."""
from datetime import datetime

from models import TournamentMatch, TournamentStrictDay, TournamentTeam
from services import tournament_strict_days as daily, tournament_intelligence as intel
from services import tournament_service as ts, league_schedule_service as schedule, tournament_studio
from services import match_reminder_service as reminders
from utils.tournament_time import format_ist

PAGE_SIZE = 6


def fixture_state(tour, team_id, fx, row, boundary, active_stage_id):
    """What a stored fixture means now, not a new obligation."""
    if fx is None or team_id not in (fx.team1_id, fx.team2_id):
        return "withdrawn"
    if fx.status == "completed":
        if daily.human_result(fx) and row.opened_at <= fx.completed_at < row.deadline_at:
            return "played today"
        return "resolved" if not daily.human_result(fx) or fx.completed_at < row.opened_at else "completed"
    if fx.status == "cancelled":
        return "withdrawn"
    if fx.status == "live":
        return "live"
    if active_stage_id is not None and fx.tournament_stage_id != active_stage_id:
        return "unavailable"
    return intel.fixture_status(tour, fx, boundary, active_stage_id)


def load(session, tour, team, viewer, now=None):
    now = now or datetime.utcnow()
    if not daily.enabled(tour) or not tour.is_active or team.tournament_id != tour.id:
        raise ValueError("This strict tournament or team is no longer available.")
    day, _, _ = daily.window_for(session, tour, now)
    row = session.get(TournamentStrictDay, (tour.id, team.id, day))
    from services import match_days
    data = dict(tid=tour.id, team_id=team.id, tour=tour.name, team=team.name,
                day=day, status="not opened", target=0, done=0, deadline=None,
                fixtures=[], manager=ts.is_team_member(team, viewer),
                group_id=tour.announce_chat_id, command=ts.start_command(session, tour),
                active=tour.status == "active", by_day=match_days.enabled(tour))
    from services.tournament_daily_notices import deadline_lines
    data["deadline_lines"] = deadline_lines(session, tour, row, now)
    if match_days.waiting(session, tour, now):
        # Before the first match day: nothing is due yet. Show what comes first.
        first = [fx for fx in match_days.fixtures(session, tour, TournamentMatch.match_day == 1) if team.id in (fx.team1_id, fx.team2_id)]
        names = dict(session.query(TournamentTeam.id, TournamentTeam.name).filter_by(tournament_id=tour.id))
        rivals = [fx.team2_id if fx.team1_id == team.id else fx.team1_id for fx in first]
        data.update(status="before", fixtures=[dict(id=fx.id, match=fx.match_no or fx.id, round=fx.round_no, rival_id=rival, rival=names.get(rival, "—"), status="day 1", required=False)
                                               for fx, rival in zip(first, rivals)])
        return data
    if row is None:
        return data
    result = daily.decision(session, row, now)
    data["status"] = result.status if row.status in ("pending", "review") else row.status
    # A closed/exempted row can still have open optional fixtures; the target
    # is only a displayed daily obligation, never an invented penalty.
    ids, fixtures = daily._due_rows(session, row)
    boundary = schedule.open_round(session, tour.id)
    stage = tournament_studio.active_stage(session, tour.id)
    names = {t.id: t for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
    by_day = data["by_day"]
    extra = match_days.playable(session, tour, team.id, now) if by_day else []
    fixtures.update({fx.id: fx for fx in extra})
    for fid in list(dict.fromkeys(ids + [fx.id for fx in extra])):
        fx = fixtures.get(fid)
        status = fixture_state(tour, team.id, fx, row, boundary, stage.id if stage else None)
        rival = None
        if fx is not None and team.id in (fx.team1_id, fx.team2_id):
            rival = names.get(fx.team2_id if fx.team1_id == team.id else fx.team1_id)
        data["fixtures"].append(dict(id=fid, match=(fx.match_no or fx.id) if fx is not None else fid,
                     round=fx.round_no if fx is not None else 0,
                     rival_id=rival.id if rival else None,
                     rival=rival.name if rival else "—", status=status,
                     required=by_day and fid in ids))
    data["fixtures"].sort(key=lambda f: ({"open":0,"live":1,"played today":2}.get(f["status"],3),
                                         f["round"], f["match"], f["id"]))
    data["target"] = 0 if data["status"] in ("bye", "excused", "protected") else (
        (row.target or 1) if by_day and ids else int(bool(ids)))
    played = sum(f["status"] == "played today" and f["id"] in ids for f in data["fixtures"])
    data["done"] = played if by_day else int(bool(played))
    data["deadline"] = format_ist(row.deadline_at, "%d %b, %H:%M")
    return data


def tag_payload(session, tour, team, viewer, fixture_id, day, chat_id, now=None):
    """Current authorization and eligibility checked again on every tag."""
    data = load(session, tour, team, viewer, now)
    if not data["manager"] or not data["active"] or not data["group_id"] or data["group_id"] != chat_id:
        raise ValueError("Only this franchise's managers can tag opponents in the tournament group.")
    if data["day"] != day:
        raise ValueError("This matchday ended. Refresh /cttoday.")
    entry = next((f for f in data["fixtures"] if f["id"] == fixture_id and f["status"] == "open"), None)
    if entry is None or entry["rival_id"] is None:
        raise ValueError("That fixture is no longer available today.")
    rival = session.get(TournamentTeam, entry["rival_id"])
    if rival is None or rival.tournament_id != tour.id:
        raise ValueError("Opponent unavailable.")
    contacts = [(uid, name, username) for uid, name, username in reminders.team_contact_names(session, rival)
                if uid != viewer]
    if not contacts:
        raise ValueError("No other registered opponent managers to tag.")
    return data, entry, contacts
