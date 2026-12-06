"""Opt-in tournament views shared by Telegram and the Mini App."""

import json
import re
from collections import Counter
from datetime import datetime
from unicodedata import normalize

from sqlalchemy.orm import defer

from models import Tournament, TournamentIntelligenceSettings, TournamentMatch, TournamentTeam
from services import league_schedule_service as schedule, tournament_service as ts, tournament_studio

FEATURES = {
    "hub": "Tournament Hub",
    "availability": "Availability and challenges",
    "history": "Historical player statistics",
    "analytics": "Advanced scorecard analytics",
    "qualification": "Qualification scenarios",
    "smart_chat": "Telegram smart queries",
    "franchise": "Private franchise dashboard",
    "pulse": "Progress announcements",
    "media": "Media and CMU Insider reports",
    "spectator": "Spectator fan voting",
    "admin_activity": "Admin activity and reconciliation",
    "activity_reminders": "Open-fixture inactivity reminders",
    "legacy": "Legacy archive",
}
LEAGUE_STAGES = ("league", "group")
VISIBLE_STATUSES = ("active", "paused", "completed")


def words(value):
    return " ".join(re.findall(r"[^\W_]+", normalize("NFKC", value or "").casefold()))


def options(row, tour):
    if row is None or row.tournament_created_at != tour.created_at:
        return {}
    try:
        data = json.loads(row.options_json or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def settings(session, tour):
    return options(session.get(TournamentIntelligenceSettings, tour.id), tour)


def enabled(config, key):
    return config.get(key) is True


def owned_team_ids(session, tour, tg_id):
    return {team.id for team in session.query(TournamentTeam).filter_by(tournament_id=tour.id)
            if team.user_tg_id == tg_id or ts.is_team_member(team, tg_id)}


def can_view(session, tour, tg_id, *, chat_id=None, group=False):
    if not tour or not tg_id or tour.status not in VISIBLE_STATUSES:
        return False
    if group:
        return tour.announce_chat_id is not None and chat_id == tour.announce_chat_id
    return bool(owned_team_ids(session, tour, tg_id))


def resolve_telegram(session, tg_id, chat_id, group, tournament_id=None):
    if tournament_id is not None:
        tour = session.get(Tournament, tournament_id)
        return (tour, []) if can_view(session, tour, tg_id, chat_id=chat_id, group=group) else (None, [])
    query = session.query(Tournament).filter(Tournament.status.in_(("active", "paused")),
                                             Tournament.is_active.is_(True))
    if group:
        query = query.filter(Tournament.announce_chat_id == chat_id)
    tours = [tour for tour in query.order_by(Tournament.id)
             if can_view(session, tour, tg_id, chat_id=chat_id, group=group)
             and any(enabled(settings(session, tour), key) for key in FEATURES)]
    return (tours[0], []) if len(tours) == 1 else (None, tours)


def fixtures_query(session, tour):
    return session.query(TournamentMatch).options(defer(TournamentMatch.scorecard_json)).filter_by(tournament_id=tour.id)


def fixtures(session, tour):
    return fixtures_query(session, tour).order_by(TournamentMatch.match_no, TournamentMatch.id).all()


def confirmed(fixture):
    return bool(fixture.team1_id and fixture.team2_id)


def fixture_status(tour, fixture, open_round, active_stage_id=None):
    if fixture.status in ("completed", "live"):
        return fixture.status
    if fixture.status != "scheduled":
        return "unavailable"
    if not confirmed(fixture):
        return "awaiting opponents"
    if (not tour.is_active or tour.status != ts.PLAYABLE_STATUS
            or (fixture.tournament_stage_id is not None and fixture.tournament_stage_id != active_stage_id)):
        return "unavailable"
    if schedule.is_round_locked(fixture, open_round):
        return "pending release"
    return "open"


def fixture_view(tour, fixture, teams, open_round, active_stage_id=None):
    return {
        "id": fixture.id, "match_no": fixture.match_no, "stage": fixture.stage,
        "teams": [teams.get(fixture.team1_id, fixture.slot1_label or "TBD"),
                  teams.get(fixture.team2_id, fixture.slot2_label or "TBD")],
        "status": fixture_status(tour, fixture, open_round, active_stage_id),
        "result": fixture.result_text if fixture.status == "completed" else None,
    }


def newest(row):
    return row.completed_at or row.created_at or datetime.min, row.id


def progress(tour, rows, stages=()):
    counts = Counter(row.status for row in rows if confirmed(row))
    league = [row for row in rows if row.stage in LEAGUE_STAGES]
    playoff = [row for row in rows if row.stage not in LEAGUE_STAGES]
    active = next((item for item in stages if item.state == "active"), None)
    if tour.status == "completed":
        stage = "Completed"
    elif active:
        stage = active.name
    elif stages:
        stage = "Awaiting stage publication"
    elif playoff and (not league or all(row.status == "completed" for row in league)):
        stage = "Knockout"
    elif league or tour.schedule_generated:
        stage = "Group stage" if tour.league_format == "groups" else "League stage"
    else:
        stage = "Awaiting fixtures"
    total = sum(counts.values())
    return {
        "stage": stage, "completed": counts["completed"], "live": counts["live"],
        "remaining": total - counts["completed"], "confirmed": total,
        "unresolved": sum(not confirmed(row) for row in rows),
        "schedule_open_ended": not (stages or tour.schedule_generated or tour.knockout_generated),
        "playoffs_unseeded": (any(item.config.get("format") in tournament_studio.BRACKET_FORMATS
                                  and item.state in ("draft", "ready", "awaiting qualification") for item in stages)
                              if stages else bool(tour.knockout_type and not tour.knockout_generated)),
    }


def _fixture_list(tour, view, rows, boundary, mine, active_stage_id):
    filtered = []
    hidden = 0
    for row in rows:
        if view == "mine" and not mine.intersection((row.team1_id, row.team2_id)):
            continue
        if view == "live" and row.status != "live":
            continue
        if view == "pending" and row.status == "completed":
            continue
        if view == "results" and row.status != "completed":
            continue
        if schedule.is_round_locked(row, boundary):
            hidden += 1
        else:
            filtered.append(row)
    if view == "results":
        filtered.sort(key=newest, reverse=True)
    names = {team.id: team.name for team in tour.teams}
    return {"fixtures": [fixture_view(tour, row, names, boundary, active_stage_id) for row in filtered[:20]],
            "total": len(filtered), "locked": hidden}


def fixture_list(session, tour, view, tg_id):
    stage = tournament_studio.active_stage(session, tour.id)
    return _fixture_list(tour, view, fixtures(session, tour), schedule.open_round(session, tour.id),
                         owned_team_ids(session, tour, tg_id) if view == "mine" else set(),
                         stage.id if stage else None)


def tables(session, tour):
    stage = tournament_studio.current_table_stage(session, tour.id)
    if stage:
        rows = tournament_studio.stage_table(session, stage)
        grouped = {}
        separate = (stage.config.get("standings_mode") != "combined"
                    and len({row["group_no"] for row in rows}) > 1)
        for row in rows:
            label = f"{stage.name} · Group {row['group_no']}" if separate else stage.name
            grouped.setdefault(label, []).append({"id": row["id"], "name": row["name"],
                                                 "points": row["points"], "played": row["played"], "nrr": row["nrr"]})
        return [{"name": label, "teams": teams} for label, teams in grouped.items()]
    return [{"name": group.name if group else "Points table",
             "teams": [{"id": row.id, "name": row.name, "points": row.points or 0,
                        "played": row.played or 0, "nrr": row._nrr} for row in rows]}
            for group, rows in ts.standings_tables(session, tour)]


def leaders(session, tour):
    from models import TournamentPlayerStats as Stats
    rows = session.query(Stats).filter_by(tournament_id=tour.id)
    orders = {"runs": (Stats.bat_runs.desc(), Stats.bat_sixes.desc()),
              "wickets": (Stats.bowl_wickets.desc(), Stats.bowl_runs.asc())}
    return {key: [{"name": row.name, "team": row.team_name,
                   "value": row.bat_runs if key == "runs" else row.bowl_wickets}
                  for row in rows.order_by(*order, Stats.id).limit(5)
                  if (row.bat_runs if key == "runs" else row.bowl_wickets)]
            for key, order in orders.items()}


def hub(session, tour, tg_id):
    rows = fixtures(session, tour)
    boundary = schedule.open_round(session, tour.id)
    mine = owned_team_ids(session, tour, tg_id)
    stages = tournament_studio.stages(session, tour.id)
    stage_id = next((item.id for item in stages if item.state == "active"), None)
    return {"name": tour.name, "progress": progress(tour, rows, stages),
            "tables": tables(session, tour), "leaders": leaders(session, tour),
            **{view: _fixture_list(tour, view, rows, boundary, mine, stage_id)
               for view in ("live", "results", "mine")}}
