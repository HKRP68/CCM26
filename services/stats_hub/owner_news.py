"""Private messages to the people who run a team, sent by Stats HQ.

After each match: the result, the team's place and what it still needs, what
moved in the dressing room and why, who is injured, and the next match. Also
once when a team is through to the playoffs or can no longer make them, when
another team's result decided it.

The notes are those of ``after_match`` (one for each person, team and result),
so nothing is sent twice, also not after a restart. Telegram lets a bot write
only to people who have started it: a refusal is remembered under
``dm:<telegram id>`` in ``stats_hq_notes`` until they do. The same note holds
their own choice (``/teamnews off``), and ``owners:<tournament>`` the website's.
"""
import asyncio
from datetime import datetime
from html import escape
import logging
import time

from services.stats_hub import after_match as A, club

logger = logging.getLogger(__name__)
KIND = "hq_owner"
ON, OFF, BLOCKED = "on", "off", "blocked"
PAUSE = .05             # Telegram takes about thirty messages a second
MOST = 8                # results told one by one; earlier ones are counted
NIGHT = range(0, 7)     # hours in India when a message makes no sound


# ── Who wants it ─────────────────────────────────────────────────────

def _notes():
    from models import StatsHubNote
    return StatsHubNote.__table__


def _engine():
    import database
    return database.engine


def _get(key):
    notes = _notes()
    with _engine().connect() as db:
        return db.execute(notes.select().with_only_columns(notes.c.value).where(notes.c.key == key)).scalar()


def _set(key, value):
    from sqlalchemy.exc import IntegrityError
    notes, now = _notes(), datetime.utcnow()
    for _try in range(2):
        with _engine().begin() as db:
            if db.execute(notes.update().where(notes.c.key == key).values(value=value, at=now)).rowcount:
                return
        try:
            with _engine().begin() as db:
                db.execute(notes.insert().values(key=key, value=value, at=now))
            return
        except IntegrityError:
            continue


def wants(telegram_id):
    """``on`` unless they said ``off``, or Telegram refused (``blocked``)."""
    return _get(f"dm:{int(telegram_id)}") or ON


def choose(telegram_id, value):
    _set(f"dm:{int(telegram_id)}", value)


def _blocked(telegram_id):
    """Telegram refused. Their own ``off``, said meanwhile, stays."""
    from sqlalchemy.exc import IntegrityError
    notes, key, now = _notes(), f"dm:{int(telegram_id)}", datetime.utcnow()
    try:
        with _engine().begin() as db:
            if not db.execute(notes.update().where((notes.c.key == key) & (notes.c.value == ON)).values(value=BLOCKED, at=now)).rowcount:
                if db.execute(notes.select().where(notes.c.key == key)).first() is None:
                    db.execute(notes.insert().values(key=key, value=BLOCKED, at=now))
    except IntegrityError:
        pass        # they chose at this very moment


def _choices():
    """Changes whenever a person or the website changes who gets messages."""
    from sqlalchemy import func, select
    notes = _notes()
    with _engine().connect() as db:
        return tuple(db.execute(select(func.count(), func.max(notes.c.at)).where(notes.c.key.like("dm:%") | notes.c.key.like("owners:%"))).one())


def _may(tournament_id, team_id, person):
    """Asked again just before each message: the team, their choice and the website's switch may have changed."""
    from models import TournamentTeam
    table = TournamentTeam.__table__
    with _engine().connect() as db:
        team = db.execute(table.select().where(table.c.id == team_id)).first()
    return bool(team) and person in club.people(team) and wants(person) == ON and tournament_on(tournament_id)


def reached(telegram_id):
    """They wrote to the bot, so it may write to them again. Returns their choice;
    None when it can't be read, which must never cost them the answer they asked for."""
    try:
        if wants(telegram_id) == BLOCKED:
            choose(telegram_id, ON)
        return wants(telegram_id)
    except Exception as exc:
        logger.warning("Team news settings could not be read (%s).", type(exc).__name__)
        return None


def tournament_on(tournament_id):
    return _get(f"owners:{int(tournament_id)}") != OFF


def switch_tournament(tournament_id, on):
    """For the website."""
    _set(f"owners:{int(tournament_id)}", ON if on else OFF)


def audience(session, tour):
    """For the website: ``[(team, [(name or id, told | off | blocked | new)])]``."""
    from models import StatsHubNote, TournamentChannelPost as Post, TournamentTeam, User
    teams = session.query(TournamentTeam).filter_by(tournament_id=tour.id).order_by(TournamentTeam.sort_order, TournamentTeam.id).all()
    ids = {i for t in teams for i in club.people(t)}
    names = dict(session.query(User.telegram_id, User.first_name).filter(User.telegram_id.in_(ids))) if ids else {}
    said = dict(session.query(StatsHubNote.key, StatsHubNote.value).filter(StatsHubNote.key.in_([f"dm:{i}" for i in ids]))) if ids else {}
    told = {i for i, in session.query(Post.chat_id).filter_by(tournament_id=tour.id, kind=KIND, status=A.SENT)}

    def state(person):
        choice = said.get(f"dm:{person}", ON)
        return choice if choice != ON else "told" if str(person) in told else "new"
    return [(t, [(names.get(i) or str(i), state(i)) for i in club.people(t)]) for t in teams]


def website(session, tour):
    """What the tournament's page shows: the switch, whether Stats HQ runs, and whom it reaches."""
    from services.stats_hub import shared_commands
    try:
        return dict(on=tournament_on(tour.id), hub=shared_commands.running(), teams=audience(session, tour))
    except Exception as exc:
        logger.warning("The team news list could not be read (%s).", type(exc).__name__)
        return None


# ── What it says ─────────────────────────────────────────────────────

def _moved(was, now):
    return "▲" if now > was else "▼" if now < was else "•"


def _match_lines(session, team, fixture):
    from models import TournamentMatch as F
    from services.stats_hub.views import stage
    ours, theirs = ((fixture.inn1_runs, fixture.inn1_wickets), (fixture.inn2_runs, fixture.inn2_wickets))
    if fixture.team1_id != team.id:
        ours, theirs = theirs, ours
    won = "Won" if fixture.winner_team_id == team.id else "Lost" if fixture.winner_team_id else "No result" if fixture.result_type == "no_result" else "Tied"
    mark = {"Won": "🟢", "Lost": "🔴"}.get(won, "🟡")
    where = f"Match {fixture.match_no}" if fixture.stage in ("league", "group") and fixture.match_no else stage(fixture.stage)
    score = lambda s: f"{s[0]}/{s[1]}" if s[1] is not None else str(s[0])
    line = f"{mark} <b>{won}</b> v {escape(club.opponent(session, fixture, team.id))} · {where}"
    if ours[0] is not None and theirs[0] is not None:
        line += f"\n{score(ours)} against {score(theirs)}"
    out = [line]
    if fixture.stage == "final" and fixture.winner_team_id:
        out.append("🏆 <b>Champions!</b>" if fixture.winner_team_id == team.id else "🥈 Runners-up")
    return out


def _spirit(now, steps, latest=True):
    """What these matches did to the dressing room. ``latest``: nothing was counted after them."""
    out = ["🏟 <b>Dressing room</b>"]
    if steps:
        first, last = steps[0], steps[-1]
        for icon, name, key in (("🔥", "Morale", "morale"), ("🤝", "Unity", "unity")):
            out.append(f"{icon} {name} {first[key + '_was']} → <b>{last[key]}</b> {_moved(first[key + '_was'], last[key])} " + (now[key + '_word'] if latest else f"(now {now[key]})"))
        if last["captain"]:
            c = last["captain"]
            said = "great day" if c["score"] >= 65 else "bad day" if c["score"] <= 35 else "steady"
            out.append(f"👑 {escape(c['name'])}{': ' + c['line'] if c['line'] else ''}, {said}. Captain form {now['cpi']}")
        fans = sum(p["fans"] or 0 for p in steps)
        if now["fans"] is not None and (fans or any(p["fans"] is not None for p in steps)):
            out.append(f"📣 {now['fans']:,} fans" + (f" ({fans:+,})".replace("-", "−") if fans else "") + (f" · {now['tier']} club" if now["tier"] else ""))
        out.append(f"<i>{escape(', '.join(last['why']))}</i>")
    if not now["captain"]:
        out.append("⚠️ No captain is set, so your players get no captain bonus. Name one with /skipper")
    return out


def _table(session, tour, team, state, fixtures=()):
    if state["place"] is None:
        return []
    line = f"📊 <b>{club_place(state)}</b>"
    was = club.place_without(session, tour, team, fixtures) if fixtures else None
    if was and was != state["place"]:
        line += f" {'▲' if was > state['place'] else '▼'} from {ordinal(was)}"
    return [f"{line} · {state['points']} points · {state['won']} won, {state['lost']} lost"]


def ordinal(n):
    return f"{n}{'th' if n % 100 in (11, 12, 13) else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def club_place(state):
    return f"{ordinal(state['place'])} of {state['of']}" + (f" in {escape(state['group'])}" if state["group"] else "")


def after(session, tour, team, fixtures, tell=False):
    """The message about ``fixtures``, this team's new results, oldest first.
    ``tell``: its fate has not been said yet, so it is said here."""
    state, last = club.progress(session, tour, team), fixtures[-1]
    league = last.stage in ("league", "group")
    parts = [[f"🏏 <b>{escape(team.name)}</b> · {escape(tour.name)}"], [*_earlier(team, fixtures[:-MOST]), *(line for f in fixtures[-MOST:] for line in _match_lines(session, team, f))]]
    standing = _table(session, tour, team, state, fixtures) if league else []
    fate = fates(session, tour).get(team.id)
    if fate and (tell or league or fate[0] == "out"):
        standing.append(fate[1])
    elif league and state["need"]:
        standing.append(f"🎯 {escape(state['need'])}")
    parts.append(standing)
    now = club.room(session, tour, team)
    if now:
        from services.tournament_dynamics_config import get_config
        whole, new = club.path(session, team, get_config(session)), {f.id for f in fixtures}
        parts.append(_spirit(now, [p for p in whole if p["match"] in new], not whole or whole[-1]["match"] in new))
    if state["hurt"]:
        parts.append(["🩹 Out: " + ", ".join(f"{escape(name or 'Player')} ({n} match{'' if n == 1 else 'es'})" for name, _what, n in state["hurt"][:6])])
    if state["next"]:
        parts.append([f"⏭ <b>Next</b> {escape(club.next_line(session, state['next'][0], team.id))}", *_sheet(session, tour, team)])
    parts.append(_ground(session, tour, team, fixtures))
    from services import club_coaches
    parts.append([escape(line) for line in club_coaches.after_match(session, tour, team, fixtures)])
    return "\n\n".join("\n".join(p) for p in parts if p)


def _earlier(team, fixtures):
    if not fixtures:
        return []
    won, lost = (sum(1 for f in fixtures if f.winner_team_id and (f.winner_team_id == team.id) is mine) for mine in (True, False))
    return [f"{len(fixtures)} earlier: {won} won, {lost} lost"]


def _sheet(session, tour, team):
    """Whether the team for the next match is saved."""
    now = club.sheet(session, tour.id, team.id)
    if not now:
        return []
    return [{"ready": "📋 Your Playing XI is saved.", "none": "📋 <b>No Playing XI is saved.</b> Set it with /teamsheet: nobody picks after the toss.",
             "fix": f"📋 <b>Your Playing XI needs a change.</b> {escape(now['words'])} /teamsheet"}[now["state"]]]


def _ground(session, tour, team, fixtures=None):
    """Pitches these matches wore out, and what there is to do at the ground."""
    from services import home_ground
    now = home_ground.standing(session, tour, team)
    if not now:
        return []
    said = [f"🏟 Pitch {p.slot + 1} ({p.type}) is now {home_ground.level(p.wear).lower()}: good for {home_ground.helps(p.type, p.wear, p.damp)}." for p in home_ground.turned(session, tour, team, fixtures)]
    return said + ([f"🏟 {escape(now[1])} /ground"] if now[0] != "ok" else [])


def fates(session, tour):
    """``{team id: (through | out, words)}`` for every team whose fate is settled."""
    from models import TournamentMatch as F, TournamentTeam
    from services import qualification
    from services.knockout_service import KNOCKOUT_STAGES
    marks, spots = qualification.table_marks(session, tour)
    said = {"Q": ("through", "✅ <b>Through to the playoffs</b>"), "E": ("out", f"⛔ Can no longer finish in the top {spots}")}
    out = {team: said[m.mark] for team, m in marks.items() if m.mark in said}
    if not tour.knockout_generated:
        return out
    games = session.query(F).filter(F.tournament_id == tour.id, F.stage.in_(KNOCKOUT_STAGES)).all()
    inside = {i for f in games for i in (f.team1_id, f.team2_id) if i}
    if not inside:
        return out
    waiting = {i for f in games if f.status != "completed" for i in (f.team1_id, f.team2_id) if i}
    beaten = {i for f in games if f.status == "completed" and f.winner_team_id and f.stage != "final" and not f.feeds_loser_to_id
              for i in (f.team1_id, f.team2_id) if i and i != f.winner_team_id}
    for team_id, in session.query(TournamentTeam.id).filter_by(tournament_id=tour.id):
        if team_id not in inside:
            out[team_id] = ("out", "⛔ The playoffs start without your team this time")
        elif team_id in waiting:
            out[team_id] = ("through", "✅ <b>Through to the playoffs</b>")
        elif team_id in beaten:
            out[team_id] = ("out", "⛔ Out of the playoffs")
    return out


def fate_letter(session, tour, team, fate):
    state = club.progress(session, tour, team)
    parts = [[f"🏏 <b>{escape(team.name)}</b> · {escape(tour.name)}"], [fate[1], *_table(session, tour, team, state)]]
    if state["next"]:
        parts.append([f"⏭ <b>Next</b> {escape(club.next_line(session, state['next'][0], team.id))}"])
    return "\n\n".join("\n".join(p) for p in parts)


# ── Sending ──────────────────────────────────────────────────────────

def letters(session, tour, now=None):
    """``[(team, people, {key: new result}, its fate, the fate's key)]`` that the last hours call for."""
    from sqlalchemy.orm import defer
    from models import TournamentMatch as M, TournamentTeam
    recent = (session.query(M).options(defer(M.scorecard_json)).filter(M.tournament_id == tour.id, M.status == "completed", M.completed_at > (now or datetime.utcnow()) - A.WINDOW)
              .order_by(M.completed_at, M.id).all())
    if not recent:
        return []
    settled = fates(session, tour)
    out = []
    for team in session.query(TournamentTeam).filter_by(tournament_id=tour.id).order_by(TournamentTeam.id):
        who = club.people(team)
        if not who:
            continue
        games = {f"own:{A.mark_of(f)}:{team.id}": f for f in recent if team.id in (f.team1_id, f.team2_id)}
        fate = settled.get(team.id)
        out.append((team, who, games, fate, f"own:{fate[0]}:{team.id}" if fate else None))
    return out


def _refused(exc):
    """They have not started this bot, or blocked it."""
    from telegram.error import BadRequest, Forbidden
    return isinstance(exc, Forbidden) or isinstance(exc, BadRequest) and "chat not found" in str(exc).lower()


class Letters(A.Desk):
    """The same looks as the group posts, with a message for each owner instead."""

    def __init__(self, clock=time.monotonic):
        super().__init__((), clock)
        self.choices = None

    async def look(self, context):
        """Someone pressed Start or switched messages on: what still waits for them is due again."""
        try:
            now = await asyncio.to_thread(_choices)
        except Exception as exc:
            logger.warning("Team news settings could not be read (%s).", type(exc).__name__)
            return
        if now != self.choices:
            self.choices = now
            self.done.clear()
        await super().look(context)

    def _todo(self, tournament_id):
        """``[(person, [keys], words, path, team id)]`` not sent yet."""
        def view(session, tour):
            if not tournament_on(tour.id):
                return []
            out = []
            choices, posted = {}, {}
            for team, who, games, fate, fate_key in letters(session, tour):
                words = {}
                for person in who:
                    choices.setdefault(person, wants(person))
                    if choices[person] != ON:
                        continue
                    posted.setdefault(person, A._posted(_engine(), tour.id, str(person)))
                    new = [k for k in games if k not in posted[person]]
                    tell = fate_key and fate_key not in posted[person]
                    if not new and not tell:
                        continue
                    keys = (*new, *([fate_key] if tell else ()))        # all of it is in the message
                    if keys not in words:
                        words[keys] = after(session, tour, team, [games[k] for k in new], bool(tell)) if new else fate_letter(session, tour, team, fate)
                    out.append((person, keys, words[keys], f"/t/{tour.id}/club/{team.id}", team.id))
            return out
        return self._open(tournament_id, view) or []

    async def post(self, context, tournament_id):
        fine = True
        for person, keys, words, path, team_id in await asyncio.to_thread(self._todo, tournament_id):
            if not await asyncio.to_thread(_may, tournament_id, team_id, person):
                continue
            notes = await asyncio.to_thread(self._claim_all, tournament_id, keys, str(person))
            if not notes:
                fine = False        # another copy is sending it: make sure later
                continue
            error = None
            try:
                await self._write(context, person, words, path)
            except Exception as exc:
                if _refused(exc):
                    error = "They have not started the Stats HQ bot."
                    await asyncio.to_thread(_blocked, person)
                elif not A._maybe_sent(exc):
                    error, fine = type(exc).__name__, False
                    logger.warning("Team news was not sent (%s).", error)
            for note in notes:
                await asyncio.to_thread(A._finish, _engine(), note, "", (), error)
            await asyncio.sleep(PAUSE)
        return fine

    @staticmethod
    def _claim_all(tournament_id, keys, chat):
        """The message is one, so all of it is ours or none."""
        notes = []
        for key in keys:
            note = A._claim(_engine(), tournament_id, key, chat, KIND)
            if note is None:
                for held in notes:
                    A._finish(_engine(), held, error="Another copy is sending a part of it.")
                return []
            notes.append(note)
        return notes

    @staticmethod
    async def _write(context, person, words, path):
        from types import SimpleNamespace
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        from handlers.stats_bot import link_button
        from utils.tournament_time import IST_OFFSET
        button = link_button(context, SimpleNamespace(type="private"), "Open my club", path)
        rows = [[button]] if button else []
        rows.append([InlineKeyboardButton("🔕 Stop these messages", callback_data="news:off")])
        await context.bot.send_message(person, words[:4000], parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows),
                                       disable_notification=(datetime.utcnow() + IST_OFFSET).hour in NIGHT)
