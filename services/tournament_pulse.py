"""Generate progress and media from committed results, outside match processing."""

import asyncio
from collections import Counter
from datetime import datetime, timedelta
import logging

from sqlalchemy import func

from models import Tournament, TournamentChallenge, TournamentChannelPost, TournamentIntelligenceSettings, TournamentMatch
from services import standings, tournament_channels, tournament_intelligence as intel, tournament_service as ts, tournament_studio

logger = logging.getLogger(__name__)


def report(session, tour, rows=None):
    rows = intel.fixtures(session, tour) if rows is None else rows
    progress = intel.progress(tour, rows, tournament_studio.stages(session, tour.id))
    recent = sorted((row for row in rows if row.status == "completed" and intel.confirmed(row)),
                    key=intel.newest, reverse=True)[:3]
    names = {team.id: team.name for team in tour.teams}
    recent = [row for row in recent if row.team1_id in names and row.team2_id in names]
    lines = [tour.name, f"{progress['stage']} · {progress['completed']} of {progress['confirmed']} confirmed fixtures completed"]
    if progress["unresolved"]:
        lines.append(f"{progress['unresolved']} bracket slots still need opponents")
    for row in recent:
        result = row.result_text or ("No result" if row.result_type == "no_result" else
                                     f"{names.get(row.winner_team_id, 'Winner unavailable')} won"
                                     if row.winner_team_id else "Tied")
        lines.append(f"{names[row.team1_id]} v {names[row.team2_id]} · {result}")
    for table in intel.tables(session, tour):
        if table["teams"]:
            lead = table["teams"][0]
            lines.append(f"{table['name']} leader · {lead['name']} ({lead['points']} pts)")
    for board, leaders in intel.leaders(session, tour).items():
        if leaders:
            lines.append(f"{leaders[0]['name']} leads with {leaders[0]['value']} {board}")
    return {"title": f"CMU Insider · {tour.name}", "lines": lines, "progress": progress,
            "result_cards": [{"id": row.id, "teams": f"{names[row.team1_id]} v {names[row.team2_id]}"}
                             for row in recent if row.result_type != "no_result"
                             and row.inn1_balls is not None and row.inn2_balls is not None
                             and row.inn1_runs is not None and row.inn2_runs is not None]}


def result_card_payload(session, tour, fixture_id):
    """Build a branded scorecard from the current verified result."""
    import json
    from services.tournament_webapp import overs

    fixture = intel.fixtures_query(session, tour).filter_by(id=fixture_id, status="completed").first()
    if (not fixture or not intel.confirmed(fixture) or fixture.result_type == "no_result"
            or any(value is None for value in (fixture.inn1_runs, fixture.inn2_runs,
                                                fixture.inn1_balls, fixture.inn2_balls))):
        return None
    teams = {team.id: team.name for team in tour.teams}
    if not {fixture.team1_id, fixture.team2_id}.issubset(teams):
        return None
    try:
        lines = json.loads(fixture.scorecard_json or "[]")
        award = next((line["match_potm"] for line in lines if isinstance(line, dict)
                      and isinstance(line.get("match_potm"), dict)), {})
    except (TypeError, ValueError):
        award = {}
    win = teams.get(fixture.winner_team_id, "Match tied" if fixture.winner_team_id is None else "Winner unavailable")
    return {"tournament_id": tour.id, "match_date": fixture.completed_at, "match_no": fixture.match_no,
            "inn1_tournament_team_id": fixture.team1_id, "inn2_tournament_team_id": fixture.team2_id,
            "inn1_team": teams[fixture.team1_id], "inn2_team": teams[fixture.team2_id],
            "inn1_runs": fixture.inn1_runs, "inn2_runs": fixture.inn2_runs,
            "inn1_wickets": fixture.inn1_wickets or 0, "inn2_wickets": fixture.inn2_wickets or 0,
            "inn1_overs": overs(fixture.inn1_balls), "inn2_overs": overs(fixture.inn2_balls),
            "winner_name": win, "win_margin_text": fixture.result_text or "",
            "overs_total": tour.overs, "stadium": fixture.venue, "pitch_type": fixture.pitch_type,
            "potm_player_id": award.get("player_id"), "potm_name": award.get("name")}


STAMP_FORMAT = "%Y%m%d%H%M%S%f"


def current_publication(session, tour, row):
    config = intel.settings(session, tour)
    feature = "pulse" if row.kind == "intel_progress" else "activity_reminders"
    if not intel.enabled(config, feature):
        return False
    try:
        start = datetime.fromisoformat(config["pulse_started_at"]) if feature == "pulse" else tour.created_at
    except (KeyError, TypeError, ValueError):
        return False
    if start is None:
        return False
    generation = start.strftime(STAMP_FORMAT)
    return all(part.split(":")[2:3] == [generation] for part in row.event_key.split("|"))


def _progress(session, tour, config, rows, now):
    since = config.get("pulse_started_at")
    if not since:
        return
    since = datetime.fromisoformat(since)
    base = [row for row in rows if row.status == "completed" and intel.confirmed(row)
            and row.completed_at is not None and row.completed_at >= since]
    if not base:
        return
    denominator = sum(intel.confirmed(row) for row in rows)
    if not denominator:
        return
    keys = set()
    every = config.get("pulse_every", 5)
    period = len(base) // every
    if period and config.get("pulse_counts", True):
        keys.add(f"intel:count:{since:{STAMP_FORMAT}}:{period}")
    if config.get("pulse_percentages", True) and (tour.schedule_generated or tour.knockout_generated):
        # Use the known league schedule where present. Bracket growth cannot
        # silently shrink that denominator or trigger past thresholds again.
        stages = tournament_studio.stages(session, tour.id)
        selected = next((stage for stage in reversed(stages)
                         if stage.state in ("active", "completed", "archived")), None)
        if selected:
            tracked = [row for row in rows if row.tournament_stage_id == selected.id]
        else:
            tracked = [row for row in rows if row.stage in intel.LEAGUE_STAGES] or rows
        total_tracked = len(tracked)
        done_tracked = sum(row.status == "completed" and intel.confirmed(row) for row in tracked)
        baseline = done_tracked - sum(row in base for row in tracked)
        thresholds = [value for value in config.get("pulse_thresholds", [25, 50, 75, 90])
                      if 100 * baseline < total_tracked * value <= 100 * done_tracked]
        if thresholds:
            scope = f"{selected.id}." if selected else ""
            keys.add(f"intel:threshold:{since:{STAMP_FORMAT}}:{scope}{max(thresholds)}")
    if not keys:
        return
    q = session.query(TournamentChannelPost).filter_by(tournament_id=tour.id, kind="intel_progress")
    recent = q.filter(TournamentChannelPost.status.in_(("pending", "sending"))).first()
    if recent or q.filter(TournamentChannelPost.sent_at > now - timedelta(
            minutes=config.get("pulse_cooldown", 30))).first():
        return
    prior = {event for event, in q.with_entities(TournamentChannelPost.event_key)}
    candidates = keys - prior
    # Send one combined report at a time; when count and percentage coincide,
    # use a stable combined key and treat its component events as delivered.
    delivered = {event for key in prior for event in key.split("|")}
    candidates -= delivered
    if not candidates:
        return
    # A higher reached milestone supersedes any lower ones on subsequent scans.
    key = "|".join(sorted(candidates))
    article = report(session, tour, rows)
    tournament_channels.queue(session, tour, key, "intel_progress", "\n".join(article["lines"]), None)


def _reminder(session, tour, config, rows, now):
    if tour.status != ts.PLAYABLE_STATUS or not tour.is_active:
        return
    hours = config.get("inactivity_hours", 72)
    latest = {}
    open_teams = set()
    boundary = intel.schedule.open_round(session, tour.id)
    stage = tournament_studio.active_stage(session, tour.id)
    for row in rows:
        sides = (row.team1_id, row.team2_id)
        if row.status == "completed" and row.completed_at:
            for team_id in sides:
                old = latest.get(team_id)
                latest[team_id] = max(old, row.completed_at) if old else row.completed_at
        if intel.fixture_status(tour, row, boundary, stage.id if stage else None) == "open":
            open_teams.update(sides)
    since = now - timedelta(hours=hours)
    idle = [team.name for team in tour.teams if team.id in open_teams
            and (latest.get(team.id) or tour.activated_at or now) <= since]
    if not idle:
        return
    date = now.date().isoformat()
    if not tour.created_at:
        return
    key = f"intel:inactivity:{tour.created_at:{STAMP_FORMAT}}:{date}"
    query = session.query(TournamentChannelPost).filter_by(tournament_id=tour.id, kind="intel_reminder")
    if query.filter(TournamentChannelPost.event_key == key).first() or query.filter(
            TournamentChannelPost.status.in_(("pending", "sending"))).first():
        return
    if query.filter(TournamentChannelPost.sent_at > now - timedelta(hours=24)).first():
        return
    message = [tour.name, f"Open fixtures · {hours}+ hours since the last recorded result",
               ", ".join(idle[:12]) + (f" and {len(idle) - 12} more" if len(idle) > 12 else ""),
               "Open the tournament schedule for the current fixtures."]
    if tour.round_deadline_at:
        message.append(f"Existing round deadline · {tour.round_deadline_at:%Y-%m-%d %H:%M} UTC")
    tournament_channels.queue(session, tour, key, "intel_reminder", "\n".join(message), None)


def _publish(session, config_row, now):
    tour = session.get(Tournament, config_row.tournament_id)
    config = intel.options(config_row, tour) if tour else {}
    jobs = (("pulse", _progress), ("activity_reminders", _reminder))
    active = [job for key, job in jobs if intel.enabled(config, key)]
    if not active or not tour or tour.status not in intel.VISIBLE_STATUSES or not tournament_channels.channels(tour):
        return
    rows = intel.fixtures(session, tour)
    for job in active:
        try:
            with session.begin_nested():
                job(session, tour, config, rows, now)
        except Exception:
            logger.exception("Tournament intelligence action %s failed for %s", job.__name__, tour.id)


def scan(now=None):
    from database import get_session

    now = now or datetime.utcnow()
    with get_session() as session:
        ids = [row[0] for row in session.query(TournamentIntelligenceSettings.tournament_id)]
    for tid in ids:
        with get_session() as session:
            try:
                row = session.query(TournamentIntelligenceSettings).filter_by(tournament_id=tid).with_for_update().first()
                if row:
                    _publish(session, row, now)
                session.commit()
            except Exception:
                session.rollback()
                logger.exception("Tournament intelligence progress job failed for %s", tid)


async def job(context):
    try:
        await asyncio.to_thread(scan)
    except Exception:
        logger.exception("Tournament intelligence worker unavailable")


def activity(session, tour):
    rows = intel.fixtures(session, tour)
    teams = {team.id: {"id": team.id, "name": team.name, "completed": 0, "total": 0, "last": None}
             for team in tour.teams}
    duplicates, unverifiable = Counter(), 0
    completed = []
    for row in rows:
        if row.status == "completed" and row.match_id is not None:
            duplicates[row.match_id] += 1
        if row.status == "completed" and not row.scorecard_json:
            unverifiable += 1
        if not intel.confirmed(row):
            continue
        for side in (row.team1_id, row.team2_id):
            if side not in teams:
                continue
            info = teams[side]
            info["total"] += 1
            if row.status == "completed":
                info["completed"] += 1
                if row.completed_at and (info["last"] is None or row.completed_at > info["last"]):
                    info["last"] = row.completed_at
        if row.status == "completed" and row.stage in intel.LEAGUE_STAGES:
            completed.append(row)
    stages = tournament_studio.stages(session, tour.id)
    drift = []
    if not stages:
        projected = standings.tally([(team.id, team.name, team.points_adjust) for team in tour.teams],
                                    completed, tour.points_win or 0, tour.points_tie or 0,
                                    tour.points_loss or 0, tour.points_no_result or 0,
                                    quota=int(tour.overs or 0) * 6)
        drift = [team.name for team in tour.teams if (team.points or 0) != projected[team.id].points
                 or abs(standings.nrr(team) - standings.nrr(projected[team.id])) > 1e-8]
    inflight = (session.query(func.count(TournamentChallenge.fixture_id))
                .join(TournamentMatch, TournamentMatch.id == TournamentChallenge.fixture_id)
                .filter(TournamentMatch.tournament_id == tour.id, TournamentChallenge.status == "pending",
                        TournamentChallenge.fixture_created_at == TournamentMatch.created_at,
                        TournamentChallenge.expires_at > datetime.utcnow()).scalar())
    retry_count = (session.query(func.count(TournamentChannelPost.id))
                   .filter_by(tournament_id=tour.id, status="pending")
                   .filter(TournamentChannelPost.attempts > 0).scalar())
    return {"progress": intel.progress(tour, rows, stages), "teams": list(teams.values()), "drift": drift,
            "stage_scoped": bool(stages),
            "duplicate_match_ids": sorted(k for k, count in duplicates.items() if count > 1),
            "without_scorecard": unverifiable, "pending_challenges": inflight, "job_retries": retry_count,
            "deadline": tour.round_deadline_at}
