"""What Stats HQ posts by itself once a tournament match is over.

The points table, who holds the Orange and the Purple Cap, and, when there are
any, season milestones, the playoff bracket and the champions. They go to the
group the tournament's news goes to, or where ``STATS_POST_CHAT`` says, so the
main bot has nothing to draw or send.

Every way of recording a result ends in a completed ``TournamentMatch``, so a
small question every few seconds finds them all and no other code has to call
this. What was posted is noted in ``tournament_channel_posts``: the only thing
Stats HQ ever writes. The notes carry states of their own (``hq_...``), which
the main bot's channel sender leaves alone. They keep a restart, or two copies
running during a deploy, from posting twice, and they tell the main bot that
these graphics are taken care of (``handled``).
"""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape
import io
import json
import logging
import time
from types import SimpleNamespace

logger = logging.getLogger(__name__)

KIND = "stats_hq"
GROUP = "group"                     # stands for the tournament's own group
SENDING, SENT, FAILED = "hq_sending", "hq_sent", "hq_failed"
EVERY = 20                          # seconds between looks
# A result rests this long. The match chat goes first, several at once make one post, and PostgreSQL,
# which may report a write 10 seconds late, has told ``dbcache`` that what it remembers is old.
SETTLE = 25
WINDOW = timedelta(hours=6)         # after a sleep or a deploy, older results stay unposted
STUCK = timedelta(minutes=10)       # a sender that died is replaced after this
LOOKED_AFTER = timedelta(days=14)
RETRY = (60, 120, 300, 900)


# ── The notes ────────────────────────────────────────────────────────

def _notes():
    from models import TournamentChannelPost
    return TournamentChannelPost.__table__


def _claim(engine, tournament_id, key, chat):
    """Take one post for ourselves. None when it is out already, or someone else is sending it."""
    from sqlalchemy.exc import IntegrityError
    notes, now = _notes(), datetime.utcnow()
    try:
        with engine.begin() as db:
            return db.execute(notes.insert().values(
                tournament_id=tournament_id, event_key=key, chat_id=chat, kind=KIND, caption="", photo=b"",
                status=SENDING, attempts=1, claimed_at=now)).inserted_primary_key[0]
    except IntegrityError:
        pass
    mine = (notes.c.tournament_id == tournament_id) & (notes.c.event_key == key) & (notes.c.chat_id == chat)
    free = (notes.c.status == FAILED) | ((notes.c.status == SENDING) & (notes.c.claimed_at < now - STUCK))
    with engine.begin() as db:
        taken = db.execute(notes.update().where(mine & free).values(status=SENDING, claimed_at=now, attempts=notes.c.attempts + 1)).rowcount
        return db.execute(notes.select().with_only_columns(notes.c.id).where(mine)).scalar() if taken else None


def _finish(engine, note, caption="", messages=(), error=None):
    notes = _notes()
    with engine.begin() as db:
        db.execute(notes.update().where(notes.c.id == note).values(
            status=FAILED if error else SENT, last_error=error and str(error)[:500], caption=caption,
            sent_at=None if error else datetime.utcnow(), message_ids_json=json.dumps(list(messages))))


def _posted(engine, tournament_id, chat):
    notes = _notes()
    with engine.connect() as db:
        return {key for key, in db.execute(notes.select().with_only_columns(notes.c.event_key).where(
            (notes.c.tournament_id == tournament_id) & (notes.c.chat_id == chat) & (notes.c.kind == KIND) & (notes.c.status == SENT)))}


def handled(session, tournament_id):
    """For the main bot: does Stats HQ post this tournament's graphics?

    Only once it really has, lately, and its last try worked, and only while a
    result is fresh enough for it to look. Otherwise the main bot goes on posting
    them, so nothing is lost while Stats HQ is off.
    """
    from models import TournamentChannelPost as Note, TournamentMatch as M
    fresh = datetime.utcnow() - WINDOW + STUCK
    if not session.query(M.id).filter(M.tournament_id == tournament_id, M.status == "completed", M.completed_at > fresh).first():
        return False
    last = (session.query(Note.status, Note.claimed_at).filter(Note.tournament_id == tournament_id, Note.kind == KIND)
            .order_by(Note.claimed_at.desc(), Note.id.desc()).first())
    return bool(last and last.status != FAILED and last.claimed_at and last.claimed_at > datetime.utcnow() - LOOKED_AFTER)


# ── What there is to post ────────────────────────────────────────────

@dataclass
class Post:
    key: str
    make: object        # () -> (pictures, words, path in the Mini App) or None


def finished(engine, now=None):
    """``{tournament id: mark}`` of those with a result lately. The mark changes with every result."""
    from sqlalchemy import select
    from models import Tournament, TournamentMatch
    M, T = TournamentMatch.__table__, Tournament.__table__
    from services.stats_hub.book import VISIBLE
    found = {}
    with engine.connect() as db:
        for tid, seeded, fid, at in db.execute(
                select(T.c.id, T.c.knockout_generated, M.c.id, M.c.completed_at).join(M, M.c.tournament_id == T.c.id)
                .where(T.c.status.in_(VISIBLE), M.c.status == "completed", M.c.completed_at > (now or datetime.utcnow()) - WINDOW)
                .order_by(M.c.completed_at, M.c.id)):
            found.setdefault(tid, [bool(seeded)]).append((fid, at))
    return {tid: tuple(mark) for tid, mark in found.items()}


def _when(fixture):
    from services.bracket_image import STAGE_LABEL
    if fixture.stage in STAGE_LABEL:
        return "after the final" if fixture.stage == "final" else f"after {STAGE_LABEL[fixture.stage]}"
    return f"after Match {fixture.match_no}" if fixture.match_no else "after the latest match"


def _words(title, tour, fixture):
    return "\n".join(filter(None, (title, escape(fixture.result_text or ""), escape(tour.name))))


def _table(session, tour, fixture):
    from handlers.stats_bot import table_card
    from services.stats_hub import graphics
    card = table_card(session, tour)
    blocks = card.picture()
    if not blocks:
        return None
    drawn = graphics.picture(session, blocks, tour.id)
    words = _words(f"📊 <b>Points table</b> {_when(fixture)}", tour, fixture)
    return ([drawn], words, card.path) if drawn else ([], card.html(), card.path)


def _caps(session, tour, fixture, over):
    """One card for each cap, sent together."""
    from services.s7 import brand, caps, link
    standing = caps.standing(session, tour.id)
    said, drawn = [], []
    for cap, mark, name, unit in (("orange", "🟠", "Orange Cap", "run"), ("purple", "🟣", "Purple Cap", "wicket")):
        rows = standing.get(cap)
        if not rows:
            continue
        figure, heads, others = caps.CAPS[cap][3], caps.CAPS[cap][5], caps.CAPS[cap][6]
        best, value = rows[0], getattr(rows[0], figure)
        said.append(f"{mark} <b>{name}:</b> {escape(best.name or 'Player')}{f' ({escape(best.team_name)})' if best.team_name else ''}, {value} {unit}{'' if value == 1 else 's'}")
        if link.enabled(tour):
            drawn.append(brand.jpeg(caps.draw(caps.view_of(session, tour, cap, rows, when=_when(fixture)))))
        else:
            from handlers.stats_bot import Card
            from services.stats_hub import graphics
            card = Card(f"{tour.name}: {name}, {_when(fixture)}", "")
            short = {"MATCHES": "M", "AVERAGE": "AVG", "STRIKE RATE": "SR", "ECONOMY": "ECON", "WICKETS": "WKTS"}
            names = [short.get(h, h) for h in (heads[-1], *heads[:-1])]
            card.draw(["#", "PLAYER", "TEAM", *names], [[i, r.name, r.team_name or "", getattr(r, figure), *others(r)] for i, r in enumerate(rows, 1)])
            drawn.append(graphics.picture(session, card.picture(), tour.id))
    if not said:
        return None
    title = "Cap winners" if over else "Cap holders"
    return [d for d in drawn if d], "\n".join([f"<b>{title}</b> {_when(fixture)}", "", *said, "", escape(tour.name)]), f"/t/{tour.id}/stats"


def _milestones(session, tour, fixture):
    from services.s7 import season
    items = season.reached(session, fixture.match_id)[1]
    return ([season.picture(session, tour, i) for i in items], "\n".join(season.caption(tour, i) for i in items), f"/t/{tour.id}/stats") if items else None


def _bracket(session, tour):
    from services import bracket_image
    drawn = bracket_image.render(session, tour)
    return ([drawn], f"🏆 <b>Playoffs</b>\n{escape(tour.name)}", f"/t/{tour.id}/table") if drawn else None


def _champions(session, tour):
    from services.s7 import playoffs
    made = playoffs.champions(session, tour)
    return ([made[0]], made[1], f"/t/{tour.id}") if made else None


def due(session, tour, now=None):
    """Everything the results of the last hours call for, in the order it goes out."""
    from models import TournamentMatch as M
    from services import bracket_image
    from services.knockout_service import KNOCKOUT_STAGES
    from services.s7 import link
    recent = (session.query(M).filter(M.tournament_id == tour.id, M.status == "completed", M.completed_at > (now or datetime.utcnow()) - WINDOW)
              .order_by(M.completed_at, M.id).all())
    if not recent:
        return []
    # A replayed or corrected result has a new time, and so a new post.
    tag = lambda fixture: f"{fixture.id}:{fixture.completed_at:%y%m%d%H%M%S}"
    last, posts, seven = recent[-1], [], link.enabled(tour)
    over = tour.status == "completed" or last.stage == "final"
    if seven:
        posts += [Post(f"hq:milestones:{tag(f)}", lambda f=f: _milestones(session, tour, f)) for f in recent if f.match_id]
    # In the playoffs the table is settled and the bracket is what moves.
    if last.stage not in KNOCKOUT_STAGES:
        posts.append(Post(f"hq:table:{tag(last)}", lambda: _table(session, tour, last)))
    key = bracket_image.state_key(session, tour.id)
    if key:
        posts.append(Post(f"hq:bracket:{key}", lambda: _bracket(session, tour)))
    posts.append(Post(f"hq:caps:{tag(last)}", lambda: _caps(session, tour, last, over)))
    if seven and last.stage == "final":
        posts.append(Post(f"hq:champions:{tag(last)}", lambda: _champions(session, tour)))
    return posts


# ── Sending ──────────────────────────────────────────────────────────

def _maybe_sent(exc):
    """A slow answer to an upload usually means it arrived; posting again would double it."""
    from telegram.error import TimedOut
    return isinstance(exc, TimedOut) and type(exc.__cause__).__name__ not in ("ConnectTimeout", "PoolTimeout")


async def _send(bot, chat, made, button, quiet):
    from telegram import InlineKeyboardMarkup, InputMediaPhoto
    pictures, words, _path = made
    chat = int(chat) if chat.startswith("-") else chat
    markup = InlineKeyboardMarkup([[button]]) if button else None
    if not pictures:
        return [await bot.send_message(chat, words[:4000], parse_mode="HTML", reply_markup=markup, disable_notification=quiet)]
    if len(pictures) == 1:
        return [await bot.send_photo(chat, io.BytesIO(pictures[0]), caption=words, parse_mode="HTML", reply_markup=markup, disable_notification=quiet)]
    return await bot.send_media_group(chat, [InputMediaPhoto(io.BytesIO(p), caption=words if not n else None, parse_mode="HTML") for n, p in enumerate(pictures[:10])],
                                      disable_notification=quiet)


class Desk:
    """Looks for finished matches and posts what they call for."""

    def __init__(self, chats, clock=time.monotonic):
        self.chats, self.clock = tuple(chats), clock
        self.seen, self.done, self.wait = {}, {}, {}

    async def look(self, context):
        """The job. Never raises: the next look tries again."""
        import database
        try:
            found = await asyncio.to_thread(finished, database.engine)
        except Exception as exc:
            logger.warning("Finished matches could not be looked up (%s).", type(exc).__name__)
            return
        for held in (self.seen, self.done, self.wait):
            for tid in set(held) - set(found):
                del held[tid]
        for tid, mark in found.items():
            now = self.clock()
            if self.seen.get(tid, (None,))[0] != mark:
                self.seen[tid] = (mark, now)
                self.wait.pop(tid, None)
            if self.done.get(tid) == mark or now - self.seen[tid][1] < SETTLE or now < self.wait.get(tid, (0, 0))[0]:
                continue
            try:
                fine = await self.post(context, tid)
            except Exception:
                logger.exception("the posts after a match failed for tournament %s", tid)
                fine = False
            if fine:
                self.done[tid] = mark
                self.wait.pop(tid, None)
            else:
                tries = self.wait.get(tid, (0, 0))[1]
                self.wait[tid] = (self.clock() + RETRY[min(tries, len(RETRY) - 1)], tries + 1)

    async def post(self, context, tournament_id):
        """Send what is still missing. True when nothing is left to try again."""
        import database
        engine, fine, first = database.engine, True, True
        for chat in await asyncio.to_thread(self._places, tournament_id):
            for key in await asyncio.to_thread(self._keys, engine, tournament_id, chat):
                try:
                    made = await asyncio.to_thread(self._make, tournament_id, key)
                except Exception:
                    logger.exception("%s could not be drawn", key)
                    fine = False
                    continue
                if not made:
                    continue
                note = await asyncio.to_thread(_claim, engine, tournament_id, key, chat)
                if note is None:
                    continue
                error, sent = None, ()
                try:
                    from handlers.stats_bot import link_button
                    button = link_button(context, SimpleNamespace(type="channel"), "Open in Stats HQ", made[2])
                    # One sound a match is enough.
                    sent = await _send(context.bot, chat, made, button, quiet=not first)
                    first = False
                except Exception as exc:
                    if not _maybe_sent(exc):
                        error, fine = f"{type(exc).__name__}: {exc}", False
                        logger.error("Could not post to %s (%s). This bot must be in that chat and allowed to send photos; in a channel it must be an admin.", chat, error)
                await asyncio.to_thread(_finish, engine, note, made[1], [m.message_id for m in sent], error)
                if error:
                    break  # the rest would fail the same way
        return fine

    @staticmethod
    def _open(tournament_id, view):
        from database import get_session
        from services.stats_hub import dbcache
        from services.stats_hub.book import visible
        from services.tg_storage_service import local_assets_only
        if dbcache.ACTIVE is not None:
            dbcache.ACTIVE.check()      # never a table from before the match
        session = get_session()
        try:
            tour = visible(session, tournament_id)
            with local_assets_only():
                return view(session, tour) if tour is not None else None
        finally:
            session.rollback()
            session.close()

    def _places(self, tournament_id):
        """The chats for this tournament. None while it has no group yet."""
        group = self._open(tournament_id, lambda session, tour: tour.announce_chat_id) if GROUP in self.chats else None
        return list(dict.fromkeys(filter(None, (str(group or "") if chat == GROUP else chat for chat in self.chats))))

    def _keys(self, engine, tournament_id, chat):
        out = _posted(engine, tournament_id, chat)
        return self._open(tournament_id, lambda session, tour: [p.key for p in due(session, tour) if p.key not in out]) or []

    def _make(self, tournament_id, key):
        def view(session, tour):
            post = next((p for p in due(session, tour) if p.key == key), None)
            return post.make() if post else None
        return self._open(tournament_id, view)
