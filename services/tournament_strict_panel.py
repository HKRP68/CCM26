"""Shared read model for the Telegram and website strict discipline panels."""
from datetime import datetime
from collections import Counter

from sqlalchemy import or_

from models import TournamentStrictDay, TournamentTeam, User
from services import tournament_strict_days as daily, tournament_service as ts

VIEWS = ("review", "warnings", "restricted", "today")
PAGE_SIZE = 6
FAULT_REASONS = {
    "no_show": "Verified no-show at an agreed playing time",
    "refusal": "Verified refusal to play an available fixture",
    "avoidance": "Verified deliberate avoidance of an available fixture",
}
EXCUSE_REASONS = {
    "opponent": "Verified opponent unavailable",
    "leave": "Approved leave / emergency",
    "technical": "Verified technical problem",
    "correction": "Administrative correction / other verified exemption",
}


def decision_note(action, reason):
    choices = FAULT_REASONS if action == "confirm" else EXCUSE_REASONS if action == "excuse" else {}
    if reason not in choices:
        raise ValueError("Choose a valid reason.")
    return "Admin attestation (independently checked): " + choices[reason]


def panel_data(session, tour, view="review", page=0, now=None):
    now = now or datetime.utcnow()
    if view not in VIEWS:
        raise ValueError("Unknown panel view.")
    today = daily.window_for(session, tour, now)[0]
    rows = (session.query(TournamentStrictDay, TournamentTeam)
            .join(TournamentTeam, TournamentTeam.id == TournamentStrictDay.team_id)
            .filter(TournamentStrictDay.tournament_id == tour.id,
                    TournamentTeam.tournament_id == tour.id,
                    or_(TournamentStrictDay.day_key == today,
                        TournamentStrictDay.status.in_(("review", "pending", "missed"))))
            .order_by(TournamentStrictDay.day_key.desc(), TournamentTeam.name,
                      TournamentTeam.id).all())
    groups = {key: [] for key in VIEWS}
    for row, team in rows:
        status = (daily.decision(session, row, now).status
                  if row.status in ("pending", "review") else row.status)
        restricted = daily.row_restricted(session, row, now) if row.card == "tournament_only" else False
        entry = dict(team_id=team.id, team=team.name, day=row.day_key, status=status,
                     card=row.card, restricted=restricted, version=daily.row_version(row))
        if row.day_key == today:
            groups["today"].append(entry)
        if status == "review" and row.decided_at is None:
            groups["review"].append(entry)
        if row.status == "missed":
            if restricted:
                groups["restricted"].append(entry)
            else:
                groups["warnings"].append(entry)
    selected = groups[view]
    last = max(0, (len(selected) - 1) // PAGE_SIZE)
    page = max(0, min(int(page), last))
    return dict(view=view, page=page, pages=last + 1,
                counts={key: len(rows) for key, rows in groups.items()},
                entries=selected[page * PAGE_SIZE:(page + 1) * PAGE_SIZE])


def case_data(session, tour, day, team_id, now=None):
    now = now or datetime.utcnow()
    row = session.get(TournamentStrictDay, (tour.id, team_id, day))
    team = session.get(TournamentTeam, team_id)
    if row is None or team is None or team.tournament_id != tour.id:
        raise ValueError("No matching obligation. Refresh the panel.")
    status = daily.decision(session, row, now).status if row.status in ("pending", "review") else row.status
    member_ids = ts.team_member_ids(team)
    users = {u.telegram_id: u for u in session.query(User).filter(User.telegram_id.in_(member_ids)).all()} if member_ids else {}
    managers = []
    for i, tg_id in enumerate(member_ids):
        u = users.get(tg_id)
        role = "Owner" if tg_id == team.owner_tg_id else "Co-owner"
        label = ("@" + u.username if u and u.username else
                 u.first_name if u and u.first_name else f"{role} {i+1}")
        managers.append(dict(id=tg_id, name=label, role=role))
    ids, fixtures = daily._due_rows(session, row)
    names = {t.id: t.name for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}
    schedule = []
    for fid in ids:
        fx = fixtures.get(fid)
        if fx is None or team.id not in (fx.team1_id, fx.team2_id):
            schedule.append(dict(name="Withdrawn fixture", status="withdrawn"))
        else:
            rival = fx.team2_id if fx.team1_id == team.id else fx.team1_id
            state = "admin result" if fx.is_simulated else fx.status
            schedule.append(dict(name=f"M{fx.match_no or fx.id} · {names.get(rival, 'Opponent')}", status=state))
    prior = session.query(TournamentStrictDay).filter_by(tournament_id=tour.id,
              team_id=team_id, status="missed").count()
    can_confirm = bool(status == "review" and row.decided_at is None and managers
                       and tour.is_active and tour.status == "active")
    return dict(team=team.name, team_id=team.id, day=day, status=status,
                card=row.card, prior=prior, managers=managers, fixtures=schedule,
                version=daily.row_version(row), can_confirm=can_confirm,
                can_excuse=status in ("pending", "review", "missed"),
                restricted=daily.row_restricted(session, row, now))
