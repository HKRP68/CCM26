"""Daily schedule and targeted notices using persisted strict obligations.

Bookkeeping follows the existing watch's commit-before-send behavior. This is
at-most-once scheduling, not a guaranteed delivery receipt; a failed DM does
not change a matchday or become evidence of responsibility.
"""
from collections import defaultdict
from datetime import timedelta
from html import escape

from models import TournamentStrictDay, TournamentTeam
from services import tournament_strict_days as daily, league_schedule_service as lss
from services import match_reminder_service as mrs
from utils.tournament_time import format_ist


def deadline_lines(session, tour, row, now, include_round=True):
    from services.tournament_watch import fmt_left
    from services import match_days
    lines, waits = [], match_days.waiting(session, tour, now)
    if waits and (row is None or row.deadline_at > now):
        return [waits] if include_round else []     # nobody can play before the first match day
    if row is not None:
        lines.append(f"Daily deadline: {format_ist(row.deadline_at)} ({fmt_left(row.deadline_at-now)})")
    else:
        lines.append("Daily deadline: no recorded matchday yet.")
    if include_round and match_days.enabled(tour):
        lines.append(match_days.banner(session, tour, now))
    elif include_round:
        rnd = lss.deadline_round(session, tour)
        if rnd is not None and tour.round_tracked == rnd and tour.round_deadline_at:
            scope = f"Batch through R{rnd}" if lss.release_mode(tour) in lss.BATCH_RELEASE_MODES else f"Round {rnd}"
            lines.append(f"{scope} deadline: {format_ist(tour.round_deadline_at)} ({fmt_left(tour.round_deadline_at-now)})")
        else:
            lines.append("Round/batch deadline: not set for the current round.")
    return lines


def current_deadline_lines(session, tour, now):
    row = (session.query(TournamentStrictDay).filter_by(tournament_id=tour.id,
              day_key=daily.window_for(session, tour, now)[0]).first())
    return deadline_lines(session, tour, row, now)


def notice_stage(row, status, now):
    """Choose one notification per tick, never backfill obsolete reminders."""
    left = row.deadline_at - now
    if left <= timedelta(0):
        return None
    if row.schedule_sent_at is None:
        return "schedule"
    if status != "pending":
        return None
    if left <= timedelta(hours=2) and row.reminder_sent_at is None:
        return "urgent"
    if timedelta(hours=2) < left <= timedelta(hours=6) and row.early_reminder_sent_at is None:
        return "early"
    return None


def mark(row, stage, now):
    if stage == "schedule":
        row.schedule_sent_at = now
        # The opening alert is enough when strict mode is enabled late.
        if row.deadline_at-now <= timedelta(hours=6):
            row.early_reminder_sent_at = now
        if row.deadline_at-now <= timedelta(hours=2):
            row.reminder_sent_at = now
    elif stage == "early":
        row.early_reminder_sent_at = now
    else:
        row.reminder_sent_at = now


def snapshot(session, tour, now):
    from services import match_days, tournament_today
    if match_days.waiting(session, tour, now):
        return []
    day = daily.window_for(session, tour, now)[0]
    rows = daily.rows_for_day(session, tour, day)
    return [(row, team, tournament_today.load(session, tour, team, None, now))
            for row, team in rows]


def fixture_label(f):
    return f"M{f['match']}" + (f" R{f['round']}" if f["round"] else "") + f" vs {f['rival']}"


def team_line(data):
    choices = [fixture_label(f) for f in data["fixtures"] if f["status"] in ("open", "live")]
    # Schedule lists every team, with the full fixture list available on demand.
    suffix = " · ".join(choices[:2])
    if len(choices)>2:
        suffix += f" · +{len(choices)-2} more"
    progress = f"{data['done']}/{data['target']}" if data["target"] else "not required"
    return f"{data['team']} — {progress}" + (f" · {suffix}" if suffix else "")


def _mention(contact):
    uid, name, username = contact
    return f'<a href="tg://user?id={uid}">{escape("@"+username if username else name)}</a>'


def tick(session, tour, now):
    from services.tournament_watch import Post
    if not daily.enabled(tour) or not tour.is_active or tour.status != "active" or not tour.announce_chat_id:
        return []
    from services import match_days
    if match_days.enabled(tour):
        return []  # the day's own card and reminder name every match to play
    day = daily.window(now)[0]
    rows = (session.query(TournamentStrictDay).filter_by(tournament_id=tour.id, day_key=day)
            .order_by(TournamentStrictDay.team_id).with_for_update().all())
    if not rows:
        return []
    from services import tournament_today
    groups = defaultdict(list)
    for row in rows:
        # Cheap persisted-state/time check first. Most watch ticks need no
        # fixture or roster queries at all.
        if not notice_stage(row, row.status, now):
            continue
        team = session.get(TournamentTeam, row.team_id)
        if team is None:
            continue
        data = tournament_today.load(session, tour, team, None, now)
        stage = notice_stage(row, data["status"], now)
        if not stage:
            continue
        mark(row, stage, now)
        groups[stage].append((team, data))
    posts = []
    for stage, entries in groups.items():
        labels = {"schedule":"📅 DAILY MATCHDAY SCHEDULE",
                  "early":"⏰ DAILY MATCH REMINDER",
                  "urgent":"🚨 FINAL DAILY MATCH REMINDER"}
        head = f"<b>{labels[stage]} · {escape(tour.name)}</b>\n{day} IST\n" + "\n".join(
            escape(line) for line in deadline_lines(session, tour, rows[0], now))
        foot = f"\n\nComplete any one eligible fixture. /cttoday #{tour.id} · /ctschedule #{tour.id}"
        group_lines, dm_lines = [], defaultdict(list)
        tagged = set()
        for team, data in entries:
            line = escape(team_line(data)) + f" · {escape(data['status'])}"
            contacts = mrs.team_contact_names(session, team) if data["status"] == "pending" else []
            # Do not tag teams that already fulfilled the quota or have a bye.
            tags = []
            for contact in contacts:
                if contact[0] not in tagged:
                    tags.append(_mention(contact))
                    tagged.add(contact[0])
                dm_lines[contact[0]].append(line)
            group_lines.append(line + ("\n" + " ".join(tags) if tags else ""))
        # Individual lines are bounded by team names and at most two fixtures;
        # small chunks avoid Telegram length and entity limits.
        chunks = [group_lines[i:i+5] for i in range(0,len(group_lines),5)]
        for i, chunk in enumerate(chunks):
            dms = [(uid, head+"\n\n"+"\n".join(lines)+foot) for uid, lines in dm_lines.items()] if i == 0 else []
            posts.append(Post(chat_id=tour.announce_chat_id,
                              text=head+"\n\n"+"\n\n".join(chunk)+foot,
                              dms=dms, kind="strict_"+stage))
    return posts
