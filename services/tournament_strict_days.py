"""Persistent daily participation monitoring for Challenge League only.

IST is the existing tournament admin clock. The snapshot is taken once per day,
with at least six hours to play. Late releases become tomorrow's obligations.
No synthetic scorecard is counted as a human appearance. No automated fault
inference is made; bot admins must confirm a responsible manager and evidence.
"""
from datetime import datetime, timedelta
from html import escape
import json
from hashlib import sha256

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from models import Tournament, TournamentMatch, TournamentStrictDay, TournamentTeam, AdminLog
from services.tournament_strict_policy import evaluate_day
from utils.tournament_time import IST_OFFSET


def enabled(tour):
    return bool(tour and getattr(tour, "strict_daily_enabled", False)
                and (tour.kind or "challenge") == "challenge")


def window(now):
    local = now + IST_OFFSET
    start = local.replace(hour=0, minute=0, second=0, microsecond=0) - IST_OFFSET
    return local.date().isoformat(), start, start + timedelta(days=1)


def human_result(fx):
    return (fx.status == "completed" and not fx.is_simulated
            and fx.match_id is not None and fx.completed_at is not None
            and fx.host_user_id is not None and fx.target_user_id is not None
            and bool(fx.scorecard_json))


def _due_rows(session, row):
    ids = json.loads(row.due_json)
    fixtures = {f.id: f for f in session.query(TournamentMatch)
                .filter(TournamentMatch.tournament_id == row.tournament_id,
                        TournamentMatch.id.in_(ids)).all()}
    return ids, fixtures


def decision(session, row, now):
    ids, fixtures = _due_rows(session, row)
    completed, excused = [], []
    for fid in ids:
        fx = fixtures.get(fid)
        if (fx is None or row.team_id not in (fx.team1_id, fx.team2_id)
                or fx.status == "cancelled"):
            excused.append(fid)
        elif human_result(fx):
            if row.opened_at <= fx.completed_at < row.deadline_at:
                completed.append(fid)
            elif fx.completed_at < row.opened_at:
                excused.append(fid)
        elif fx.status == "completed":
            excused.append(fid)
    return evaluate_day(due_ids=ids, completed_ids=completed, verified_excused_ids=excused,
                        closed=now >= row.deadline_at)


def tick(session, tour, now):
    if not enabled(tour) or not tour.is_active or tour.status != "active":
        return []
    day, start, deadline = window(now)
    posts = []
    # Close only days that were actually opened. No retroactive obligations.
    past = (session.query(TournamentStrictDay).filter_by(tournament_id=tour.id, status="pending")
            .filter(TournamentStrictDay.deadline_at <= now).with_for_update().all())
    for row in past:
        row.status = decision(session, row, now).status
    if past:
        review = sum(row.status == "review" for row in past)
        if review:
            posts.append(f"⚠️ <b>Daily participation review</b> · {escape(tour.name)}\n"
                         f"{review} missed obligation(s) need verified admin review. /ctactivity #{tour.id}")
    # A persisted reminder mark prevents repeated reminders on every watch tick.
    # Only current, still-unfulfilled obligations are listed; never infer fault.
    if tour.announce_chat_id and timedelta(0) < deadline - now <= timedelta(hours=2):
        waiting = (session.query(TournamentStrictDay)
                   .filter_by(tournament_id=tour.id, day_key=day, status="pending",
                              reminder_sent_at=None).with_for_update().all())
        names = {t.id: t.name for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
        due = []
        for row in waiting:
            if decision(session, row, now).status == "pending":
                row.reminder_sent_at = now
                due.append(names.get(row.team_id, "Team"))
        if due:
            for i in range(0, len(due), 15):
                roster = "\n".join(f"🕒 {escape(name)} — 0/1" for name in due[i:i+15])
                posts.append(f"⏰ <b>Daily match reminder</b> · {escape(tour.name)}\n"
                             f"Complete one released fixture before midnight IST.\n\n"
                             f"{roster}\n\n/cttoday #{tour.id} · /ctactivity #{tour.id}")
    existing = (session.query(TournamentStrictDay)
                .filter_by(tournament_id=tour.id, day_key=day).first())
    if existing is not None or deadline - now < timedelta(hours=6):
        return posts
    from services import league_schedule_service as schedule, tournament_intelligence as intel, tournament_studio
    boundary = schedule.open_round(session, tour.id)
    stage = tournament_studio.active_stage(session, tour.id)
    teams = {t.id: [] for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)
             if t.challenge_team_id}
    fixtures = session.query(TournamentMatch).filter_by(tournament_id=tour.id).filter(
        TournamentMatch.team1_id.isnot(None), TournamentMatch.team2_id.isnot(None)).all()
    for fx in fixtures:
        if fx.team1_id not in teams or fx.team2_id not in teams:
            continue
        if stage and fx.tournament_stage_id != stage.id:
            continue
        status = intel.fixture_status(tour, fx, boundary, stage.id if stage else None)
        if (status in ("open", "live") or
                (human_result(fx) and start <= fx.completed_at < deadline)):
            teams[fx.team1_id].append(fx.id)
            teams[fx.team2_id].append(fx.id)
    try:
        # Composite PK prevents two watch workers opening the same day twice.
        with session.begin_nested():
            for team_id, ids in sorted(teams.items()):
                session.add(TournamentStrictDay(tournament_id=tour.id, team_id=team_id,
                            day_key=day, due_json=json.dumps(sorted(set(ids))),
                            opened_at=start, deadline_at=deadline,
                            status="pending" if ids else "bye"))
            session.flush()
    except IntegrityError:
        return posts
    if teams:
        posts.append(f"🏏 <b>Strict matchday {day} · IST</b>\n{escape(tour.name)}\n"
                     f"{sum(bool(v) for v in teams.values())} teams have released fixtures. "
                     "Complete one today. /ctactivity #" + str(tour.id))
    return posts


def rows_for_day(session, tour, day):
    return (session.query(TournamentStrictDay, TournamentTeam)
            .join(TournamentTeam, TournamentTeam.id == TournamentStrictDay.team_id)
            .filter(TournamentStrictDay.tournament_id == tour.id,
                    TournamentStrictDay.day_key == day)
            .order_by(TournamentTeam.name).all())


def row_version(row):
    """Opaque optimistic revision for buttons/forms, not an authorization token."""
    values = (row.tournament_id, row.team_id, row.day_key, row.due_json,
              row.opened_at, row.deadline_at, row.status, row.card,
              row.offender_tg_id, row.decided_at, row.decided_by,
              getattr(row, "decided_by_web", None))
    return sha256(repr(values).encode()).hexdigest()[:24]


def adjudicate(session, tour, day, team_id, actor, action, note, offender=None, now=None,
               *, expected_version=None, web_actor=None, expected_prior=None):
    """Record a bot-admin decision, once per team/day; exemption can reverse it."""
    from services import tournament_service as ts

    now = now or datetime.utcnow()
    if not enabled(tour) or not note.strip() or len(note) > 500:
        raise ValueError("Strict mode and an evidence/reason note (1–500 chars) are required.")
    # Serialize decisions within one tournament, including simultaneous reviews.
    tour = session.query(Tournament).filter_by(id=tour.id).populate_existing().with_for_update().one()
    if not enabled(tour):
        raise ValueError("Strict mode is disabled.")
    row = (session.query(TournamentStrictDay)
           .filter_by(tournament_id=tour.id, team_id=team_id, day_key=day)
           .populate_existing().with_for_update().one_or_none())
    team = (session.query(TournamentTeam).filter_by(id=team_id, tournament_id=tour.id)
            .populate_existing().with_for_update().one_or_none())
    if row is None or team is None:
        raise ValueError("No matching daily obligation.")
    if expected_version is not None and row_version(row) != expected_version:
        raise ValueError("This review changed. Refresh the panel and check it again.")
    if action == "excuse":
        if row.status not in ("pending", "review", "missed"):
            raise ValueError("This obligation is already resolved.")
        if row.status != "missed" and decision(session, row, now).status not in ("pending", "review"):
            raise ValueError("This obligation no longer needs an exemption.")
        row.status, row.card, row.offender_tg_id = "excused", "none", None
    elif action == "confirm":
        if (row.decided_at is not None or now < row.deadline_at
                or not tour.is_active or tour.status != "active"):
            raise ValueError("This obligation is not open for disciplinary review.")
        if decision(session, row, now).status != "review":
            raise ValueError("No unresolved missed obligation.")
        if offender not in ts.team_member_ids(team):
            raise ValueError("The responsible Telegram ID must belong to this franchise.")
        prior = (session.query(TournamentStrictDay).filter_by(tournament_id=tour.id,
                  team_id=team_id, status="missed").count())
        if expected_prior is not None and prior != expected_prior:
            raise ValueError("Offence count changed. Reopen this review.")
        row.status = "missed"
        row.card = ("yellow" if prior == 0 else "final_warning" if prior == 1
                    else "tournament_only" if prior == 2 else "admin_review")
        row.offender_tg_id = offender
    else:
        raise ValueError("Use confirm or excuse.")
    row.decided_at, row.decided_by, row.note = now, actor, note.strip()
    row.decided_by_web = str(web_actor)[:150] if web_actor is not None else None
    who = f"web:{row.decided_by_web}" if web_actor is not None else f"telegram:{actor}"
    session.add(AdminLog(action="strict_daily_" + action, target_type="tournament_team",
                         target_id=team_id, detail=f"{who} · {day} · {row.card} · {note}"[:500]))
    session.flush()
    return row


def active_restriction(session, telegram_id, now=None):
    """Independent derived restriction; never overwrite existing /touronly state.

    A real fixture after the missed deadline, or withdrawal of every outstanding
    due fixture, clears it. Pausing/disabling the tournament suspends it.
    """
    now = now or datetime.utcnow()
    rows = (session.query(TournamentStrictDay)
            .join(Tournament, Tournament.id == TournamentStrictDay.tournament_id)
            .filter(TournamentStrictDay.offender_tg_id == telegram_id,
                    TournamentStrictDay.status == "missed",
                    TournamentStrictDay.card == "tournament_only",
                    Tournament.strict_daily_enabled.is_(True),
                    Tournament.is_active.is_(True), Tournament.status == "active",
                    TournamentStrictDay.deadline_at <= now).all())
    return next((row for row in rows if row_restricted(session, row, now)), None)


def row_restricted(session, row, now=None):
    """Whether this specific red card is still enforcing a restriction."""
    from services.tournament_service import team_member_ids
    now = now or datetime.utcnow()
    if (row.status != "missed" or row.card != "tournament_only"
            or row.deadline_at > now or row.offender_tg_id is None):
        return False
    tour = session.get(Tournament, row.tournament_id)
    team = session.get(TournamentTeam, row.team_id)
    if (not enabled(tour) or not tour.is_active or tour.status != "active"
            or team is None or row.offender_tg_id not in team_member_ids(team)):
        return False
    later = (session.query(TournamentMatch).filter_by(tournament_id=row.tournament_id, status="completed")
             .filter(TournamentMatch.completed_at >= row.deadline_at,
                     TournamentMatch.completed_at <= now,
                     TournamentMatch.is_simulated.is_(False),
                     or_(TournamentMatch.team1_id == row.team_id,
                         TournamentMatch.team2_id == row.team_id)).all())
    if any(human_result(fx) for fx in later):
        return False
    ids, fixtures = _due_rows(session, row)
    return any(fid in fixtures and fixtures[fid].status in ("scheduled", "live")
               and row.team_id in (fixtures[fid].team1_id, fixtures[fid].team2_id)
               for fid in ids)
