"""Match days: a tournament's calendar, on top of its rounds.

Rounds stay what they were, the fair order of who meets whom. Days say when
those rounds are played: with two rounds a day every team has two matches a
day, against two different opponents.

* A day opens at its time, or as soon as every match up to the day before is
  played (``open_early``). Opening early moves no deadline: each day still ends
  when the calendar says. Nothing of an earlier day ever locks again.
* A match left unplayed is carried over for ``match_carry_days`` days. After
  that the admins are told. They decide it; nothing is simulated by itself.
* An optional rest day after every few playing days opens no new matches.
* Playoff matches get their own days as soon as the bracket exists.

The calendar lives in ``TournamentMatchDay``; each fixture carries a copy of its
day's opening time in ``opens_at``, which is what the fixture lock reads
(``league_schedule_service.is_round_locked`` and ``_open_round_filter``).
All times are UTC in the database and IST on screen.
"""
from datetime import datetime, timedelta
from html import escape
import json
import logging

from models import Tournament, TournamentMatch, TournamentMatchDay as Day, TournamentStrictDay, TournamentTeam
from services import league_schedule_service as lss
from utils.tournament_time import IST_OFFSET, format_ist

logger = logging.getLogger(__name__)

DAY = timedelta(hours=24)
REMIND_BEFORE = timedelta(hours=4)
# A day that ended long ago (the bot was off, or paused) gets no late card.
STALE = timedelta(hours=12)
DONE = ("completed", "cancelled")
LIMITS = {"rounds_per_day": (1, 10), "rest_every": (0, 30), "carry_days": (0, 7), "playoffs_per_day": (1, 8)}


def enabled(tour):
    return tour is not None and lss.release_mode(tour) == lss.MATCHDAY


def label(fx):
    return f"Day {fx.match_day}" if getattr(fx, "match_day", None) else ""


def days(session, tour):
    return session.query(Day).filter_by(tournament_id=tour.id).order_by(Day.day_no).all()


def current(rows, now):
    """The day being played, or None before the first one opens."""
    return next((d for d in reversed(rows) if d.opens_at <= now), None)


def fixtures(session, tour, *filters):
    from sqlalchemy.orm import defer
    return (session.query(TournamentMatch).options(defer(TournamentMatch.scorecard_json))
            .filter(TournamentMatch.tournament_id == tour.id, *filters)
            .order_by(TournamentMatch.match_day, TournamentMatch.match_no, TournamentMatch.id).all())


def open_round(session, tour, now=None):
    """The latest league round with a match that may be played (0 before day 1)."""
    from sqlalchemy import func, or_
    return (session.query(func.max(TournamentMatch.round_no))
            .filter(TournamentMatch.tournament_id == tour.id,
                    lss._active_round_scope(session, tour.id), lss._round_fixture_type(),
                    or_(TournamentMatch.opens_at <= (now or datetime.utcnow()),
                        TournamentMatch.status != "scheduled")).scalar()) or 0


def due_at(rows, tour, day_no):
    """When a match of this day is overdue: its day's end plus the carry-over."""
    if not rows:
        return None
    last = min(day_no + int(tour.match_carry_days or 0), rows[-1].day_no)
    row = next(d for d in rows if d.day_no == last)
    return row.closes_at + (day_no + int(tour.match_carry_days or 0) - last) * DAY


# ── Building the calendar ────────────────────────────────────────────

def _is_playoff(fx):
    return (fx.stage or "") not in lss.LEAGUE_STAGES


def _next_open(rows, now):
    """The first opening time still to come, at the calendar's time of day."""
    at = rows[-1].closes_at
    while at <= now:
        at += DAY
    return at


def _add_day(session, tour, rows, kind, opens):
    if rows:
        rows[-1].closes_at = opens
    row = Day(tournament_id=tour.id, day_no=rows[-1].day_no + 1 if rows else 1,
              kind=kind, opens_at=opens, closes_at=opens + DAY)
    session.add(row)
    rows.append(row)
    return row


def _put(fx, day):
    fx.match_day, fx.opens_at = day.day_no, day.opens_at


def sync(session, tour, now=None, *, start=None):
    """Give every unplayed match without a day one, after the days already set.

    Called whenever fixtures may have been added: after generating a schedule or
    a bracket, and by the watch. Changes nothing when everything has its day.
    """
    if not enabled(tour):
        return 0
    now = now or datetime.utcnow()
    session.flush()
    rows = days(session, tour)
    if not rows and start is None:
        return 0
    new = fixtures(session, tour, TournamentMatch.match_day.is_(None),
                   TournamentMatch.status == "scheduled")
    if not new:
        return 0
    if rows:
        # Later days left empty (a bracket or stage made again) are used again.
        start = start or rows[0].opens_at
        used = {no for no, in session.query(TournamentMatch.match_day).filter(
            TournamentMatch.tournament_id == tour.id, TournamentMatch.match_day.isnot(None)).distinct()}
        while rows and (rows[-1].planned_at or rows[-1].opens_at) > now and rows[-1].day_no not in used:
            session.delete(rows.pop())
        session.flush()

    def opening():
        return _next_open(rows, now) if rows else start

    # A match added to a round that already has its day joins that day.
    placed = {(f.tournament_stage_id, f.round_no): f.match_day for f in fixtures(
        session, tour, TournamentMatch.match_day.isnot(None)) if f.round_no and not _is_playoff(f)}
    by_no = {d.day_no: d for d in rows}
    rounds, playoffs = {}, []
    for fx in sorted(new, key=lambda f: (f.match_no or 0, f.id)):
        key = (fx.tournament_stage_id, fx.round_no)
        if _is_playoff(fx):
            playoffs.append(fx)
        elif placed.get(key) in by_no:
            _put(fx, by_no[placed[key]])
        else:
            rounds.setdefault((fx.tournament_stage_id or 0, fx.round_no or 10 ** 6), []).append(fx)
    order = [rounds[key] for key in sorted(rounds)]
    size, rest = max(1, tour.match_rounds_per_day or 1), int(tour.match_rest_every or 0)
    for i in range(0, len(order), size):
        if rest:
            run = 0
            for d in reversed(rows):
                if d.kind != "play":
                    break
                run += 1
            if run >= rest:
                _add_day(session, tour, rows, "rest", opening())
        day = _add_day(session, tour, rows, "play", opening())
        for fx in (fx for matches in order[i:i + size] for fx in matches):
            _put(fx, day)
    playoffs.sort(key=lambda f: (f.tournament_stage_id or 0, f.round_no or 0, f.match_no or 0, f.id))
    size, today = max(1, tour.match_playoffs_per_day or 1), []
    day = None
    for fx in playoffs:
        # Never on the same day as the match that decides who plays in it.
        fed = any(fx.id in (f.feeds_winner_to_id, f.feeds_loser_to_id) for f in today)
        if day is None or len(today) >= size or fed:
            day, today = _add_day(session, tour, rows, "playoff", opening()), []
        _put(fx, day)
        today.append(fx)
    session.flush()
    return len(new)


def _number(name, value):
    low, high = LIMITS[name]
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"Enter a whole number for {name.replace('_', ' ')}.") from None
    if not low <= value <= high:
        raise ValueError(f"{name.replace('_', ' ').capitalize()} must be between {low} and {high}.")
    return value


def configure(session, tour, start, *, rounds_per_day=2, rest_every=0, carry_days=1,
              playoffs_per_day=1, cards=True, early=True, now=None):
    """Turn match days on, or save new settings. Caller commits.

    Before the first day the whole calendar is built from ``start``. Once it is
    running, days that have opened stay as they are and ``start`` is when the
    next one opens.
    """
    now = now or datetime.utcnow()
    values = dict(match_rounds_per_day=_number("rounds_per_day", rounds_per_day),
                  match_rest_every=_number("rest_every", rest_every),
                  match_carry_days=_number("carry_days", carry_days),
                  match_playoffs_per_day=_number("playoffs_per_day", playoffs_per_day),
                  match_day_cards=bool(cards), match_day_early=bool(early))
    session.query(Tournament).filter_by(id=tour.id).with_for_update().one()
    rows = days(session, tour) if enabled(tour) else []
    running = current(rows, now)
    if start is None:
        raise ValueError("Choose when the next day opens." if running else "Choose the start date and time.")
    if start <= now - (timedelta(0) if running else DAY):
        raise ValueError("Choose a time that is still to come.")
    if not rows and not fixtures(session, tour, TournamentMatch.status == "scheduled"):
        raise ValueError("Generate the schedule first, then turn match days on.")
    if not enabled(tour):
        lss.configure_release(session, tour, "rolling", 1)
        lss.clear_phased_release(tour)
        _wipe(session, tour)
    for key, value in values.items():
        setattr(tour, key, value)
    tour.fixtures_all_at_once = False
    tour.fixture_release_mode = lss.MATCHDAY
    tour.fixture_open_through, tour.fixture_next_release_at = 0, None
    for row in rows:
        if running is None or row.day_no > running.day_no:
            session.delete(row)
    for fx in fixtures(session, tour, TournamentMatch.match_day.isnot(None),
                       TournamentMatch.status == "scheduled"):
        if running is None or fx.match_day > running.day_no:
            fx.match_day = fx.opens_at = None
    if running is not None:
        running.closes_at = start
    session.flush()
    sync(session, tour, now, start=start)
    _duties(session, tour, days(session, tour), now)
    _clock(session, tour, now)
    return tour


def _wipe(session, tour):
    session.query(Day).filter_by(tournament_id=tour.id).delete(synchronize_session="fetch")
    (session.query(TournamentMatch).filter_by(tournament_id=tour.id)
     .update({TournamentMatch.match_day: None, TournamentMatch.opens_at: None},
             synchronize_session="fetch"))
    session.flush()


def clear(session, tour):
    """Turn match days off: every lock and date of the calendar goes, and the
    daily duties that were counted by it. Caller commits."""
    _wipe(session, tour)
    session.query(TournamentStrictDay).filter_by(tournament_id=tour.id, status="pending").delete(synchronize_session="fetch")
    tour.fixture_release_mode = "rolling"
    tour.fixture_round_window, tour.fixture_open_through = 1, 0
    tour.round_deadline_at, tour.round_tracked, tour.round_reminder_stage = None, 0, 0
    session.flush()


def restart(session, tour, now=None):
    """A new schedule or a reset: build the calendar again. No-op when off.

    It keeps its start while that is still to come, and otherwise begins at the
    next opening time.
    """
    if not enabled(tour):
        return
    now = now or datetime.utcnow()
    rows = days(session, tour)
    if not rows:
        return
    start = rows[0].opens_at
    while start <= now:
        start += DAY
    _wipe(session, tour)
    sync(session, tour, now, start=start)
    _duties(session, tour, days(session, tour), now)
    _clock(session, tour, now)


def _restamp(session, tour, rows, now):
    """Copy the days' opening times to their fixtures and to today's obligations."""
    session.flush()
    for row in rows:
        (session.query(TournamentMatch)
         .filter(TournamentMatch.tournament_id == tour.id, TournamentMatch.match_day == row.day_no,
                 TournamentMatch.status == "scheduled")
         .update({TournamentMatch.opens_at: row.opens_at}, synchronize_session="fetch"))
    _duties(session, tour, rows, now)
    _clock(session, tour, now)


def waiting(session, tour, now):
    """"Day 1 opens …" while a calendar waits for its first day, else None."""
    return banner(session, tour, now) if enabled(tour) and strict_window(session, tour, now) is None else None


def drop_early_duties(session, tour, now):
    """Before the first match day nobody can play, so nobody owes a match.

    Duties from before the calendar was made would count as missed the moment
    their own day ends. A match that was played keeps its row, and so do real
    misses from matches played before the calendar.
    """
    from services import tournament_strict_days as daily
    rows = (session.query(TournamentStrictDay).filter_by(tournament_id=tour.id, decided_at=None)
            .filter(TournamentStrictDay.status.in_(("pending", "review"))).with_for_update().all())
    if not rows:
        return
    begun = session.query(TournamentMatch.id).filter(
        TournamentMatch.tournament_id == tour.id, TournamentMatch.status.in_(("live", "completed"))).first() is not None
    for row in rows:
        if not begun or row.status == "pending" and daily.decision(session, row, now).status == "pending":
            session.delete(row)
    session.flush()


def _duties(session, tour, rows, now):
    """Fit the strict obligations still running to the calendar as it is now.

    The open day's end is their deadline, and a match that now has a later last
    chance is no longer owed. When the next day is opened early, the teams keep
    the time they were promised for the day before.
    """
    window = _window(rows, tour, now)
    if window is None:
        drop_early_duties(session, tour, now)
        return
    pending = session.query(TournamentStrictDay).filter_by(tournament_id=tour.id, status="pending").with_for_update().all()
    if not pending:
        return
    day_of = dict(session.query(TournamentMatch.id, TournamentMatch.match_day).filter(
        TournamentMatch.tournament_id == tour.id, TournamentMatch.status == "scheduled", TournamentMatch.match_day.isnot(None)))
    for row in pending:
        if row.day_key == window[0]:
            row.deadline_at = window[2]
        ids = json.loads(row.due_json)
        left = [i for i in ids if i not in day_of or due_at(rows, tour, day_of[i]) <= row.deadline_at]
        if left != ids:
            row.due_json, row.target = json.dumps(left), len(left) or 1
            if not left:
                row.status = "bye"
    session.flush()


def postpone(session, tour, hours, now=None):
    """Move every day still to come, and today's end, back. Caller commits."""
    now = now or datetime.utcnow()
    hours = int(hours)
    if not enabled(tour) or not 1 <= hours <= 24 * 60:
        raise ValueError("Choose between 1 hour and 60 days.")
    rows, by = days(session, tour), timedelta(hours=hours)
    if not rows:
        raise ValueError("There is no calendar yet.")
    for row in rows:
        if row.opens_at > now:
            row.opens_at += by
        if row.closes_at > now or row is rows[-1]:
            row.closes_at += by
    _restamp(session, tour, rows, now)
    return rows


def open_next(session, tour, now=None):
    """Open the next day now; the days after it keep their times. Caller commits."""
    now = now or datetime.utcnow()
    rows = days(session, tour) if enabled(tour) else []
    row = next((d for d in rows if d.opens_at > now), None)
    if row is None:
        raise ValueError("There is no later day to open.")
    before = current(rows, now)
    if before is not None:
        before.closes_at = now
    row.opens_at = now
    _restamp(session, tour, rows, now)
    return row


def open_early(session, tour, rows, now):
    """Open the next day because everything so far is played. True when it did.

    No end moves, also not that of the day just finished. A rest day is never
    cut short or skipped, a match still open from an earlier day holds the next
    one back until its time, and a playoff waits until its teams are known.
    """
    day = current(rows, now)
    after = next((d for d in rows if d.opens_at > now), None)
    if not tour.match_day_early or day is None or after is None or "rest" in (day.kind, after.kind):
        return False
    far = fixtures(session, tour, TournamentMatch.match_day <= after.day_no)
    coming = [f for f in far if f.match_day == after.day_no]
    if (not any(f.match_day == day.day_no for f in far)
            or any(f.status not in DONE for f in far if f.match_day <= day.day_no)
            or not coming or any(f.status == "scheduled" and not (f.team1_id and f.team2_id) for f in coming)):
        return False
    after.planned_at, after.opens_at = after.planned_at or after.opens_at, now
    _restamp(session, tour, rows, now)
    return True


def opens_words(session, tour, fx):
    """When a locked match can be played."""
    text = f"It opens {format_ist(fx.opens_at)}"
    row = session.get(Day, (tour.id, fx.match_day)) if tour.match_day_early and fx.match_day else None
    return text + (", or earlier if every match before that day is played." if row and row.day_no > 1 and row.kind != "rest" else ".")


def move(session, tour, fixture_id, day_no, now=None):
    """Put an unplayed match on another day. Caller commits."""
    now = now or datetime.utcnow()
    fx = session.get(TournamentMatch, int(fixture_id or 0))
    if not enabled(tour) or fx is None or fx.tournament_id != tour.id:
        raise ValueError("That match is not in this calendar.")
    if fx.status != "scheduled":
        raise ValueError("Only a match nobody has started can move.")
    row = session.get(Day, (tour.id, int(day_no or 0)))
    if row is None or row.closes_at <= now:
        raise ValueError("Choose today or a later day.")
    for f in fixtures(session, tour, TournamentMatch.match_day.isnot(None)):
        if (fx.id in (f.feeds_winner_to_id, f.feeds_loser_to_id) and f.match_day >= row.day_no
                and f.status != "completed"):
            raise ValueError("It must come after the match that decides who plays in it.")
        if f.id in (fx.feeds_winner_to_id, fx.feeds_loser_to_id) and f.match_day <= row.day_no:
            raise ValueError("It must come before the match its winner plays in.")
    if row.kind == "rest":
        # It is a playing day now, and is told as one, also if it has begun.
        row.kind, row.opened_posted_at = "playoff" if _is_playoff(fx) else "play", None
    _put(fx, row)
    session.flush()
    _duties(session, tour, days(session, tour), now)
    return fx


# ── What players read ────────────────────────────────────────────────

def _rounds_text(matches):
    rounds = sorted({f.round_no for f in matches if f.round_no and not _is_playoff(f)})
    if not rounds:
        return "Playoffs" if any(_is_playoff(f) for f in matches) else ""
    return f"Round {rounds[0]}" if len(rounds) == 1 else f"Rounds {rounds[0]}–{rounds[-1]}"


def banner(session, tour, now=None):
    now = now or datetime.utcnow()
    rows = days(session, tour)
    if not rows:
        return "Match days start once the schedule exists"
    day = current(rows, now)
    if day is None:
        return f"Day 1 opens {format_ist(rows[0].opens_at)}"
    from services.tournament_watch import fmt_left
    today = fixtures(session, tour, TournamentMatch.match_day == day.day_no)
    text = f"Day {day.day_no} of {rows[-1].day_no}"
    if day.kind == "rest":
        text += " · Catch-up day, no new matches"
    else:
        text += f" · {_rounds_text(today)} · {sum(f.status == 'completed' for f in today)}/{len(today)} played"
    if day.closes_at > now:
        text += f" · ⏳ until {format_ist(day.closes_at)} ({fmt_left(day.closes_at - now)})"
    return text


def _clock(session, tour, now):
    """Show the open day's end wherever the round deadline is shown."""
    day = current(days(session, tour), now)
    # Nothing to show once the last day has ended with matches still open.
    tour.round_deadline_at = day.closes_at if day is not None and day.closes_at > now else None
    tour.round_tracked = lss.deadline_round(session, tour) or (tour.round_tracked or 0)
    session.flush()


# ── Strict daily participation ───────────────────────────────────────

def _window(rows, tour, now):
    """``(key, start, end)`` of the open day. After the last one, the days its
    matches are carried over for. The key is the IST opening date: a day an admin
    opened early on another's date adds no second duty. One that opened early by
    itself keeps the date it was planned for, and so its own duty."""
    day = current(rows, now)
    if day is None:
        return None
    start, end = day.opens_at, day.closes_at
    if day is rows[-1] and end <= now:
        extra = (now - end) // DAY
        if extra < int(tour.match_carry_days or 0):
            start = end + extra * DAY
            end = start + DAY
    named = day.planned_at if day.planned_at and start == day.opens_at else start
    return (named + IST_OFFSET).date().isoformat(), start, end


def strict_window(session, tour, now):
    """``(key, start, end)`` of the open match day, or None before the first."""
    return _window(days(session, tour), tour, now)


def owed_today(session, tour, now):
    """``{fixture_id}`` whose last chance is the open day."""
    rows = days(session, tour)
    day = current(rows, now)
    if day is None:
        return set()
    end = _window(rows, tour, now)[2]
    return {f.id for f in fixtures(session, tour, TournamentMatch.match_day <= day.day_no)
            if due_at(rows, tour, f.match_day) <= end}


def playable(session, tour, team_id, now):
    """One team's matches of the open day, and earlier ones it still has to play."""
    day = current(days(session, tour), now)
    if day is None:
        return []
    return [f for f in fixtures(session, tour, TournamentMatch.match_day <= day.day_no)
            if team_id in (f.team1_id, f.team2_id) and (f.status != "completed" or f.match_day == day.day_no)]


# ── What the watch posts ─────────────────────────────────────────────

def _names(session, tour):
    return {t.id: t for t in session.query(TournamentTeam).filter_by(tournament_id=tour.id)}


def _versus(fx, teams):
    where = lambda tid: "" if not fx.home_team_id or tid not in teams else " 🏠" if tid == fx.home_team_id else " ✈️"
    side = lambda tid, text: escape((teams[tid].name if tid in teams else text) or "TBD") + where(tid)
    return f"{'🔥 ' if fx.rivalry else ''}{side(fx.team1_id, fx.slot1_label)} vs {side(fx.team2_id, fx.slot2_label)}"


def _picture(session, tour, day, kind):
    try:
        from services import match_day_card
        return match_day_card.render(session, tour, day, kind)
    except Exception:
        logger.exception("Match day card failed for tournament %s", tour.id)
        return None


def opening_post(session, tour, day, now, *, picture=True):
    from services.tournament_watch import Post, _fixtures_cmd
    today = fixtures(session, tour, TournamentMatch.match_day == day.day_no)
    if not today:       # a rest day, or its matches were moved away
        waiting = fixtures(session, tour, TournamentMatch.match_day < day.day_no,
                           TournamentMatch.status == "scheduled")
        text = (f"🛌 <b>Day {day.day_no}: catch-up day</b> · {escape(tour.name)}\nNo new matches today. "
                + (f"{len(waiting)} earlier match{'es' if len(waiting) != 1 else ''} can still be played."
                   if waiting else "Everybody is up to date."))
        return Post(chat_id=tour.news_chat, text=text, kind="match_day")
    state = "is open" if day.opens_at <= now else f"opens {format_ist(day.opens_at)}"
    text = (f"📅 <b>Day {day.day_no} {state}</b> · {escape(tour.name)}\n"
            f"{_rounds_text(today)} · {len(today)} match{'es' if len(today) != 1 else ''}\n"
            f"⏳ Until {format_ist(day.closes_at)}\n"
            + (f"⏩ Day {day.day_no - 1} is finished, so this day opened early. Its deadline has not changed.\n" if day.planned_at else "")
            + _fixtures_cmd(tour))
    png = _picture(session, tour, day, "open") if picture else None
    if png is None:
        teams = _names(session, tour)
        text += "\n\n" + "\n".join(f"<code>M{f.match_no}</code> {_versus(f, teams)}" for f in today)
    return Post(chat_id=tour.news_chat, text=text, photo=png, kind="match_day")


def closing_post(session, tour, day, now, *, picture=True):
    from services.tournament_watch import Post
    today = fixtures(session, tour, TournamentMatch.match_day == day.day_no)
    left = [f for f in today if f.status != "completed"]
    if left:
        text = f"🌙 <b>Day {day.day_no} has ended</b> · {len(today) - len(left)}/{len(today)} played"
        if tour.match_carry_days:
            due = due_at(days(session, tour), tour, day.day_no)
            text += f"\n{len(left)} can still be played until {format_ist(due)}."
    else:
        text = f"✅ <b>Day {day.day_no} complete</b> · {len(today)}/{len(today)} played"
    text += f"\n{escape(tour.name)}"
    return Post(chat_id=tour.news_chat, text=text, kind="match_day",
                photo=_picture(session, tour, day, "close") if picture else None)


def _reminder(session, tour, day, now):
    from services import match_reminder_service as mrs
    from services.tournament_watch import Post, fmt_left
    waiting = [f for f in fixtures(session, tour, TournamentMatch.match_day <= day.day_no,
                                   TournamentMatch.status == "scheduled") if f.team1_id and f.team2_id]
    if not waiting:
        return []
    owed, teams = owed_today(session, tour, now), _names(session, tour)
    head = (f"⏰ <b>Day {day.day_no} ends in {fmt_left(day.closes_at - now)}</b> · {escape(tour.name)}\n"
            f"{format_ist(day.closes_at)}\n\n")
    group, private = [], {}
    for fx in waiting:
        line = f"<code>M{fx.match_no}</code> {_versus(fx, teams)}" + (
            " · <b>last chance</b>" if fx.id in owed else "")
        people = {tg: mention for tid in (fx.team1_id, fx.team2_id) if tid in teams
                  for tg, mention in mrs.team_contacts(session, teams[tid])}
        group.append(line + ("\n" + " ".join(people.values()) if people else ""))
        for tg in people:
            private.setdefault(tg, []).append(line)
    return [Post(chat_id=tour.news_chat, text=head + "\n\n".join(group), kind="match_day_reminder",
                 dms=[(tg, head + "\n".join(lines)) for tg, lines in private.items()])]


def _overdue(session, tour, rows, now):
    """Tell the admins once about each day whose last chance has passed."""
    from services.tournament_watch import Post, _admin_ids, sim_buttons
    posts = []
    for day in rows:
        if day.overdue_posted_at is not None or due_at(rows, tour, day.day_no) > now:
            continue
        day.overdue_posted_at = now
        waiting = [f for f in fixtures(session, tour, TournamentMatch.match_day == day.day_no,
                                       TournamentMatch.status == "scheduled") if f.team1_id and f.team2_id]
        if not waiting:
            continue
        teams = _names(session, tour)
        text = "\n".join(
            [f"⏰ <b>Day {day.day_no}: {len(waiting)} match{'es' if len(waiting) != 1 else ''} overdue</b>"
             f" · {escape(tour.name)}", ""]
            + [f"<code>M{f.match_no}</code> {_versus(f, teams)}" for f in waiting]
            + ["", "Nothing is simulated automatically. An admin can settle a match here or on the "
                   "website, or move it to another day. The teams can still play it."])
        posts.append(Post(chat_id=tour.news_chat, text=text, dm_buttons=True, kind="match_day_overdue",
                          buttons=sim_buttons(waiting, {i: t.name for i, t in teams.items()}),
                          dms=[(tg, text) for tg in _admin_ids()]))
    return posts


def _extra(session, tour, what, make):
    """What a day can do without: it fails alone."""
    try:
        with session.begin_nested():
            return make() or []
    except Exception:
        logger.exception("%s failed for tournament %s", what, tour.id)
        return []


def tick(session, tour, now):
    """Everything the calendar has due. The caller commits before sending."""
    if not enabled(tour):
        return []
    from services import rivals, team_of_day
    sync(session, tour, now)
    rows = days(session, tour)
    _extra(session, tour, "rivalries", lambda: rivals.tend(session, tour) and None)       # before Day 1 opens, so its pictures know
    open_early(session, tour, rows, now)
    _clock(session, tour, now)
    day = current(rows, now)
    if day is None:
        return []
    posts, cards = [], bool(tour.match_day_cards and tour.news_chat)
    for row in rows:
        if row.closed_posted_at is not None or row.opens_at > now:
            continue
        ended = row.closes_at <= now
        if row.kind == "rest" or not fixtures(session, tour, TournamentMatch.match_day == row.day_no):
            if ended:
                row.closed_posted_at = now
            continue
        if ended or not fixtures(session, tour, TournamentMatch.match_day == row.day_no,
                                 TournamentMatch.status != "completed"):
            row.closed_posted_at = now
            if cards and now - row.closes_at < STALE:
                posts.append(closing_post(session, tour, row, now))
                posts += _extra(session, tour, "Team of the Day", lambda: team_of_day.posts(session, tour, row))
    posts += _overdue(session, tour, rows, now)
    if day.opened_posted_at is None:
        day.opened_posted_at = now
        if cards and day.closes_at > now:
            posts.append(opening_post(session, tour, day, now))
            posts += _extra(session, tour, "rivalry posts", lambda: rivals.posts(session, tour, day))
    if day.reminded_at is None and timedelta(0) < day.closes_at - now <= REMIND_BEFORE:
        day.reminded_at = now
        posts += _reminder(session, tour, day, now)
    session.flush()
    return posts
