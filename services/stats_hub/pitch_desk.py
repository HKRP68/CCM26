"""The pitch draft in the chats: its clock, its posts and the words to the owner whose turn it is.

The job and the way posts are noted are the coach draft's (``coach_desk``).
"""
from datetime import datetime
from html import escape

from services import club_coaches as C, home_ground as G, pitch_draft as P
from services.stats_hub import after_match as A, club, coach_desk

HOW = {"pick": "take", "time": "ran out of time and get", "auto": "get"}


def _team(w, team_id):
    return escape(w.clubs[team_id].team.name) if team_id in w.clubs else "A team"


def _mark(w):
    """What the group knows after a post: ``hq:pitch:DRAFT:REV:STATUS:TURN``."""
    return f"hq:pitch:{coach_desk._born(w)}:{w.draft.rev}:{w.draft.status}:{w.draft.turn}"


def _last(posted, w):
    """``(rev, status, turn)`` the group heard last of this draft, or None."""
    marks = [key.split(":") for key in posted if key.startswith("hq:pitch:")]
    return max(((int(m[3]), m[4], int(m[5])) for m in marks if m[2] == coach_desk._born(w)), default=None)


def clock(w, names=None):
    team_id, n = P.on_turn(w), len(w.order)
    left = max(0, round((w.draft.ends_at - datetime.utcnow()).total_seconds())) if w.draft.ends_at else w.draft.seconds
    has, after = w.clubs[team_id].kinds, [_team(w, i) for i in (P.on_turn(w, w.draft.turn + k) for k in (1, 2, 3)) if i]
    return "\n".join(filter(None, [
        f"⏱ <b>{_team(w, team_id)}</b>, pick a pitch!" + (f" {names}" if names else ""),
        f"Round {w.draft.turn // n + 1} of {G.PITCHES}, pick {w.draft.turn % n + 1} · {C.span(left)}{C.until(w.draft.ends_at)}" + (f" · you have {' and '.join(has)}" if has else ""),
        "Spare: " + ", ".join(f"{k} {w.left[k]}" for k in P.options(w, team_id)), f"Next: {', '.join(after)}" if after else None]))


def news(w, last):
    """The lines a group that heard ``last`` hasn't seen, or None when there is nothing new."""
    d, lines = w.draft, []
    new = [e for e in w.log if last is None or e["r"] > last[0]]
    if last and last[1:] == (d.status, d.turn) and not new:
        return None
    since = last[2] if last else 0
    if last is None:
        lines.append(f"🏟 <b>The pitch draft {'is on' if d.status != 'done' else 'is over'}!</b> {d.copies} pitches of each type, three different ones for every team.")
    elif d.turn < since or any(e["n"] < since for e in new):
        lines.append("↩️ The last pick was taken back.")
    elif last[1] == "paused" and d.status == "live" and d.turn == since:
        lines.append("▶️ The pitch draft goes on.")
    lines += [f"🏟 <b>{_team(w, e['t'])}</b> {HOW[e['w']]} <b>{e['k']}</b>." for e in new]
    if d.status == "paused":
        lines.append("⏸ The pitch draft is paused.")
    elif d.status == "done" and last:
        lines.append("🏁 <b>The pitch draft is over.</b> Owners choose one of their pitches for each home match in Stats HQ: /ground")
    return lines


def picture(session, tour, w):
    """Every team with its three pitches."""
    from services.s7 import brand, link, pitch_draft as cards
    view = dict(under=f"{brand.latin(tour.name, 'Tournament')}  ·  PITCH DRAFT".upper(), seven=link.enabled(tour), right=f"{len(w.clubs)} GROUNDS",
                rows=[(coach_desk._side(session, w, i), w.clubs[i].kinds) for i in [*(i for i in w.order if i in w.clubs), *(i for i in w.clubs if i not in w.order)]])
    return brand.jpeg(cards.grounds_card(view))


def _drafts(engine):
    """As ``coach_desk._drafts``."""
    d = P._draft()
    with engine.connect() as db:
        rows = db.execute(d.select().with_only_columns(d.c.tournament_id, d.c.created_at, d.c.rev, d.c.status, d.c.ends_at, d.c.seconds)).all()
        return [(r.tournament_id, (r.created_at, r.rev), r.status, r.ends_at, r.status == "live" and P.on_turn(P.world(db, r.tournament_id)) is None, r.seconds) for r in rows]


def _look(tournament_id, view):
    import database
    with database.engine.connect() as db:
        w = P.world(db, tournament_id)
    return A.Desk._open(tournament_id, lambda session, tour: view(session, tour, w)) if w else None


class PitchDesk(coach_desk.CoachDesk):
    rules, page, button, last = P, "pitches", "Every team's pitches", "pitchlast"
    drafts, find = staticmethod(_drafts), staticmethod(_look)

    @staticmethod
    def rows(w):
        from handlers import stats_pitches
        return stats_pitches.turn_rows(w)

    @staticmethod
    def ask(w):
        return f"hq:pitchturn:{coach_desk._born(w)}:{w.draft.turn}:{w.draft.ends_at:%y%m%d%H%M%S}", clock(w)

    @staticmethod
    def hurry(w):
        return f"⏳ <b>{C.span((w.draft.ends_at - datetime.utcnow()).total_seconds())} left</b>\nPick a pitch for {_team(w, P.on_turn(w))} now. When the time is up, the bot picks one for you."

    @staticmethod
    def _letters(_w):
        return []

    def _due(self, tid, w, out):
        lines = news(w, _last(out, w))
        if lines is not None:
            yield _mark(w), lambda: self._told(tid, w, lines)

    def _told(self, tid, w, lines):
        live, words = w.draft.status == "live", "\n".join(lines[-12:])
        if live:
            person = next(iter(club.people(w.clubs[P.on_turn(w)].team)), None)
            words += "\n\n" * bool(words) + clock(w, person and f'<a href="tg://user?id={person}">Owner</a>')
        return self._picture(tid, lambda session, tour: picture(session, tour, w)) if w.draft.status == "done" else [], words, live
