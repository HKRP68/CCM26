"""The coach draft in the chats: it watches the clock, and tells what happens.

The Draft-auction bot runs this (``CoachDesk``, and ``pitch_desk``). Every few seconds: a pick whose time is up is made from the club's list, or
passed (``club_coaches.tick``). Then the group gets one message with what is new
and whose turn it is, with the buttons to pick, and that club's owner gets the
same in private, and once more shortly before a long pick is over.

Stats HQ runs what comes after (``ClubDesk``): it tells of free coaches who are
signed later, and after the final every owner gets their club's season report.

What was posted is noted like the posts after a match (``after_match``), so a
restart or two copies during a deploy never post twice.
"""
import asyncio
from datetime import datetime, timedelta
from html import escape
import logging
import time
from types import SimpleNamespace

from services import club_coaches as C, draft_bot
from services.stats_hub import after_match as A, club

logger = logging.getLogger(__name__)
EVERY = 3
CLUBS_EVERY = 20                # seconds between looks for coaches signed after the draft
REPORTS = 60                    # seconds between looks for a finished final
KIND, PRIVATE = "hq_coach", "hq_coach_dm"
WINDOW = timedelta(hours=6)     # signings after the draft that are older stay untold
AGAIN = 60                      # seconds before a post that failed is tried again


def _named(coach):
    return f"<b>{escape(coach.name)}</b> {C.stars(coach.stars)}"


def _team(w, team_id):
    found = w.clubs.get(team_id)
    return escape(found.team.name) if found else "A club"


def _born(w):
    """Tells this draft from an earlier one of the tournament, which was switched off since."""
    return f"{w.draft.created_at:%y%m%d%H%M%S%f}"


def _mark(w):
    """What the group knows after a post: ``hq:coach:DRAFT:REV:STATUS:TURN``, and ``:PICK-LAKH`` with a coach on the table."""
    return f"hq:coach:{_born(w)}:{w.draft.rev}:{w.draft.status}:{w.draft.turn}{_table(w) and ':' + _table(w)}"


def _table(w):
    return f"{w.bid.n}-{w.bid.p // C.LAKH}" if w.bid else ""


def _last(posted, w):
    """``(rev, status, turn, coach on the table)`` the group heard last of this draft, or None."""
    marks = [[*key.split(":"), ""] for key in posted if key.startswith("hq:coach:")]
    return max(((int(m[3]), m[4], int(m[5]), m[6]) for m in marks if m[2] == _born(w)), default=None)


def clock(w, names=None):
    """Whose turn it is, for the group, or what can be offered for the coach on the table. ``names``: how to call the people of that club."""
    if w.bid:
        return offer(w)
    team_id, n = C.on_turn(w), len(w.order)
    left = max(0, round((w.draft.ends_at - datetime.utcnow()).total_seconds())) if w.draft.ends_at else w.draft.seconds
    own = next((c.name.split()[-1] for c in C.options(w, team_id) if C.contested(w, c)), None)
    after = [_team(w, i) for i in (C.on_turn(w, w.draft.turn + k) for k in (1, 2, 3)) if i]
    what = "Pick your Head Coach." if any(c.kind == "head" for c in C.options(w, team_id)) else "Pick any other coach, one of each kind."
    return "\n".join(filter(None, [
        f"⏱ <b>{_team(w, team_id)}</b>, it's your turn!" + (f" {names}" if names else ""),
        f"Round {w.draft.turn // n + 1} of {C.ROUNDS}, pick {w.draft.turn % n + 1} · {C.span(left)}{C.until(w.draft.ends_at)} · purse {C.money(w.clubs[team_id].purse)}",
        what, f"Others can offer more for the coach you pick. To name a higher price at once: /sign {escape(own)} 5.5" if own else None, f"Next: {', '.join(after)}" if after else None]))


def offer(w):
    bid = w.bid
    coach, least = w.coaches[bid.c], C.least(bid)
    first = f"🧢 <b>{_team(w, bid.o)}</b> want {_named(coach)}, {C.KINDS[coach.kind][0]}, for <b>{C.money(bid.p)}</b>{' (from their list)' if bid.w == 'list' else ''}."
    if bid.q:
        first = f"🔥 <b>{_team(w, bid.t)}</b> offer <b>{C.money(bid.p)}</b> for {_named(coach)}!"
    return f"{first}\n⏱ {C.span(w.draft.counter_seconds)} to offer more{C.until(w.draft.ends_at)}: /counter {least / C.CRORE:g}" + (f"\n{_team(w, bid.o)} can answer too." if bid.t != bid.o else "")


def news(w, last):
    """What to tell a group that heard ``last``: ``(lines, the coach to draw, first post, over)``, or None."""
    d = w.draft
    since = last[0] if last else -1
    fresh = [e for e in w.log if e["r"] > since]
    done_by_ai = _ai(w)
    if d.status == "setup" or last is None and d.status == "done" and not done_by_ai or last and last[1:] == (d.status, d.turn, _table(w)) and not fresh:
        return None
    lines, shown, skipped = [], None, []
    if last is None and d.status == "done":     # the AI did all of it before the group heard anything
        fresh = [done_by_ai]
    elif last is None:
        lines.append(f"🧢 <b>The coach draft is on!</b>\n{len(w.order)} clubs, {C.ROUNDS} rounds. The smallest purse picks first, and every round turns round."
                     + (" Coaches from last season stay with their club, so it picks only for its free places." if any(deal.what == "keep" for deal in w.deals) else ""))
    elif d.turn < last[2] or any(e["n"] < last[2] for e in fresh):
        lines.append("↩️ The picks at the end were taken back." if last[1] == "done" and last[2] - d.turn > 1 else "↩️ The last pick was taken back.")
    elif last[3] and not w.bid and not fresh:
        lines.append("↩️ That pick was called off.")
    elif last[1] == "paused" and d.status == "live" and not fresh:
        lines.append("▶️ The coach draft goes on.")
    for e in fresh:
        coach = w.coaches.get(e.get("c"))
        price = e.get("p") or (coach.price if coach else 0)
        if e["w"] == "ai":
            n = len(e["k"])
            lines.append(f"🤖 <b>The AI finished the draft</b> and signed {n} {'coach' if n == 1 else 'coaches'}, by what each club needs and what is left in its purse.")
        elif e["w"] == "counter" and coach:
            shown = (e["t"], coach, None, price)
            lines.append(f"💥 <b>{_team(w, e['t'])}</b> take {_named(coach)} from {_team(w, e['o'])} for {C.money(price)}! {_team(w, e['o'])} pick again.")
        elif e["w"] in ("sign", "list") and coach:
            shown = (e["t"], coach, e["n"], price)
            lines.append(f"✅ <b>{_team(w, e['t'])}</b> sign {_named(coach)}, {C.KINDS[coach.kind][0]}, for {C.money(price)}" + (" (from their list)" if e["w"] == "list" else ""))
        elif e["w"] == "skip":
            skipped.append(e["t"])
        else:
            lines.append(f"{_team(w, e['t'])} " + ("pass." if e["w"] == "pass" else "ran out of time."))
    if skipped:
        lines.append(f"Passed over, with no owner or no coach to sign: {', '.join(dict.fromkeys(_team(w, i) for i in skipped))}.")
    if d.status == "paused":
        lines.append("⏸ The draft is paused.")
    if d.status == "done":
        lines.append("🏁 <b>The coach draft is over.</b> Coaches who are left can still be signed in Stats HQ." + (f"\n💰 Every club starts the season with <b>{C.money(d.season_purse)}</b>." if _same(w) else ""))
    return lines, shown, last is None and d.status != "done", d.status == "done"


def _same(w):
    """The draft is over and every club has the same purse."""
    return bool(w.draft.season_purse and w.draft.season_at)


def _ai(w):
    """The run of the AI that ended this draft a short while ago, or None."""
    from services import coach_ai
    e = coach_ai.last(w)
    return e if e and w.draft.status == "done" and time.time() - e["a"] < WINDOW.total_seconds() else None


def picked_for(w, team_id, e):
    """For a club's owner: whom the AI signed for them. None when it was nobody."""
    club_ = w.clubs[team_id]
    new = [s for s in C._sorted(club_.staff) if s.id in e["k"]]
    if not new:
        return None
    return "\n".join([f"🤖 <b>The AI picked your coaches</b>, {_team(w, team_id)}", *(f"{C.KINDS[s.kind][0]}: {_named(s)}, {C.money(s.price)}" for s in new),
                      f"{'Every club starts the season with' if _same(w) else 'Purse left:'} <b>{C.money(w.draft.season_purse if _same(w) else club_.purse)}</b>. All your coaches together cost {C.money(sum(s.fee for s in club_.staff))} a home match."])


# ── Pictures ─────────────────────────────────────────────────────────

def _side(session, w, team_id):
    from services.s7 import link
    team = w.clubs[team_id].team
    return link.side(session, team.name, code=team.short_name, tournament_team_id=team_id, tournament_id=w.draft.tournament_id)


def _short(rupees):
    value, unit = C.money(rupees).split()
    return f"{value} {'CR' if unit == 'Cr' else 'L'}"


def _frame(tour, right):
    from services.s7 import brand, link
    return dict(under=f"{brand.latin(tour.name, 'Tournament')}  ·  COACH DRAFT".upper(), seven=link.enabled(tour), right=right)


def signed_picture(session, tour, w, team_id, coach, turn=None, price=None):
    from services.s7 import brand, coach as cards
    club_ = w.clubs[team_id]
    right = f"ROUND {turn // len(w.order) + 1}, PICK {turn % len(w.order) + 1}" if turn is not None and w.order else "AFTER THE DRAFT" if price is None else "WON WITH A COUNTER"
    return brand.jpeg(cards.signed_card(dict(
        _frame(tour, right), who=_side(session, w, team_id), name=brand.latin(coach.name, "Coach"), kind=C.KINDS[coach.kind][0], stars=coach.stars,
        facts=[("PRICE", _short(price or coach.price), ""), ("FEE, HOME MATCH", _short(coach.fee), ""), ("PURSE LEFT", _short(club_.purse), ""), ("COACHES", f"{len(club_.staff)} / {C.ROUNDS}", "")])))


def _brief(seconds):
    value, unit = C.in_units(seconds)
    return f"{value} {({3600: 'HOUR' if value == 1 else 'HOURS', 60: 'MIN', 1: 'SEC'})[unit]}"


def start_picture(session, tour, w):
    from services.s7 import brand, draft as cards
    clubs = [w.clubs[i] for i in w.order]
    view = dict(_frame(tour, f"{len(clubs)} CLUBS"), sides=[_side(session, w, i) for i in w.order],
                facts=[("ROUNDS", C.ROUNDS, ""), ("COACHES", len(w.coaches), ""), ("PURSES", _short(max(c.opening for c in clubs)), f"from {_short(min(c.opening for c in clubs))}"), ("TIME PER PICK", _brief(w.draft.seconds), "")])
    return brand.jpeg(cards.start_card(view))


SHORT = (("head", "HEAD"), ("bat", "BATTING"), ("pace", "PACE"), ("spin", "SPIN"), ("field", "FIELDING"), ("mental", "MENTAL"))


def staff_picture(session, tour, w):
    from services.s7 import brand, coach as cards
    signed = [s for c in w.clubs.values() for s in c.staff]
    dear = max(signed, key=lambda s: (s.price, s.stars))
    order = sorted(w.clubs, key=lambda i: (-sum(s.stars for s in w.clubs[i].staff), w.clubs[i].team.name))
    view = dict(_frame(tour, f"{len(signed)} COACHES"), kinds=SHORT, last="FEES" if _same(w) else "LEFT",
                facts=[("SIGNED", len(signed), ""), ("SPENT", _short(sum(s.price for s in signed if not s.kept)), ""), ("TOP PRICE", brand.latin(dear.name).upper(), _short(dear.price))],
                rows=[dict(who=_side(session, w, i), left=_short(sum(s.fee for s in w.clubs[i].staff) if _same(w) else w.clubs[i].purse), staff={s.kind: (brand.latin(s.name), s.stars) for s in w.clubs[i].staff}) for i in order])
    return brand.jpeg(cards.staff_card(view))


# ── The job ──────────────────────────────────────────────────────────

def _drafts(engine):
    """``[(tournament, (draft, rev), status, end of the pick, whether the team on the clock was removed, seconds for a pick)]``"""
    from models import TournamentCoachDraft
    d = TournamentCoachDraft.__table__
    with engine.connect() as db:
        rows = db.execute(d.select().with_only_columns(d.c.tournament_id, d.c.created_at, d.c.rev, d.c.status, d.c.ends_at, d.c.seconds).where(d.c.status != "setup")).all()
        return [(r.tournament_id, (r.created_at, r.rev), r.status, r.ends_at, r.status == "live" and C.on_turn(C.world(db, r.tournament_id)) is None, r.seconds) for r in rows]


def _look(tournament_id, view):
    """``view(session, tour, w)`` with the tournament as it is this moment, never from memory."""
    import database
    with database.engine.connect() as db:
        w = C.world(db, tournament_id)
    return A.Desk._open(tournament_id, lambda session, tour: view(session, tour, w)) if w else None


def _finals(engine):
    """``[(tournament, mark of its final, [(team, person)])]`` of the clubs whose season has just ended."""
    from sqlalchemy import select
    t = C._tables()
    m, now = t.match, datetime.utcnow()
    with engine.connect() as db:
        rows = db.execute(select(m.c.id, m.c.tournament_id, m.c.completed_at).join(t.draft, t.draft.c.tournament_id == m.c.tournament_id).where(
            m.c.stage == "final", m.c.status == "completed", m.c.winner_team_id.isnot(None), m.c.completed_at > now - WINDOW, m.c.completed_at < now - timedelta(seconds=A.SETTLE))).all()
        return [(f.tournament_id, A.mark_of(f), [(team.id, person) for team in db.execute(select(t.team).where(t.team.c.tournament_id == f.tournament_id)) for person in club.people(team)]) for f in rows]


class CoachDesk:
    """``chats``: where the posts go, as for the posts after a match. Without any, only owners hear of it."""

    def __init__(self, chats=(), private=True, clock=time.monotonic):
        self.chats, self.private, self.clock = tuple(chats), private, clock
        self.done, self.wait, self.hurried = {}, {}, {}

    #: What the pitch draft does its own way (``pitch_desk``).
    rules, page, button, last = C, "coaches", "All coaches and my list", "coachlast"
    bot = "Draft-auction bot"
    drafts, find = staticmethod(_drafts), staticmethod(_look)

    @staticmethod
    def rows(w):
        from handlers import stats_coaches
        return stats_coaches.turn_rows(w)

    @staticmethod
    def ask(w):
        """``(key, words)`` for the people whose turn it is."""
        return f"hq:coachturn:{_born(w)}:{w.draft.turn}:{w.draft.ends_at:%y%m%d%H%M%S}{_table(w) and ':' + _table(w)}", clock(w)

    @staticmethod
    def hurry(w):
        """The words shortly before a long pick is over."""
        team_id = C.on_turn(w)
        after = "the bot picks the best coach on your list you can afford" if C.wishes(w.clubs[team_id].team) else "you pick nobody this round"
        return f"⏳ <b>{C.span((w.draft.ends_at - datetime.utcnow()).total_seconds())} left</b>\nPick a coach for {_team(w, team_id)} now. When the time is up, {after}."

    @staticmethod
    def link(context, chat, text, path):
        """The Mini App with every coach is in Stats HQ, another bot: a link to it."""
        from handlers.stats_bot import token_for
        from services.stats_hub import shared_commands
        from telegram import InlineKeyboardButton
        hub = shared_commands.running()
        return InlineKeyboardButton(text, url=f"https://t.me/{hub['name']}?{'startapp' if hub.get('app') else 'start'}={token_for(path)}") if hub else None

    home = staticmethod(draft_bot.group_of)

    async def look(self, context):
        """The job. Never raises: the next look tries again."""
        import database
        try:
            drafts = await asyncio.to_thread(self.drafts, database.engine)
        except Exception as exc:
            logger.warning("Coach drafts could not be looked up (%s).", type(exc).__name__)
            return
        for tid, rev, status, ends_at, gone, seconds in drafts:
            try:
                if (gone or status == "live" and ends_at and ends_at <= datetime.utcnow()) and await asyncio.to_thread(self.rules.tick, tid):
                    rev = None
                elif status == "live" and ends_at and self.private and self.hurried.get(tid) != ends_at and ends_at - datetime.utcnow() <= timedelta(seconds=C.last_call(seconds)):
                    if await self._hurry(context, tid):
                        self.hurried[tid] = ends_at
                if rev is not None and self.done.get(tid) == rev or self.clock() < self.wait.get(tid, 0):
                    continue
                told = await self.post(context, tid)
                if told is None:
                    self.wait[tid] = self.clock() + AGAIN
                else:
                    self.done[tid] = told
            except Exception:
                logger.exception("the coach draft of tournament %s could not be told", tid)
                self.wait[tid] = self.clock() + AGAIN

    async def _hurry(self, context, tid):
        """Tell the owners on the clock that a long pick is nearly over. True when that is done."""
        import database
        w = await asyncio.to_thread(self.find, tid, lambda session, tour, w: w)
        team_id = self.rules.on_turn(w) if w and w.draft.status == "live" else None
        if team_id is None or getattr(w, "bid", None):
            return True         # nobody to hurry; whoever comes next has a time of their own
        if w.draft.ends_at - datetime.utcnow() > timedelta(seconds=C.last_call(w.draft.seconds)):
            return False
        return await self._owners(context, database.engine, tid, w, f"hq:{self.last}:{_born(w)}:{w.draft.turn}:{w.draft.ends_at:%y%m%d%H%M%S}", self.hurry(w))

    async def _wants(self, tid, person):
        """The Draft-auction bot asks its owners to pick unless the website turned messages to owners off."""
        from services.stats_hub import owner_news
        return await asyncio.to_thread(owner_news.tournament_on, tid)

    async def _mine(self, engine, tid, key, person):
        """``(note, told)`` for a private message. Without a note: they want none or it went out, or (not ``told``) someone is sending it."""
        if not await self._wants(tid, person):
            return None, True
        note = await asyncio.to_thread(A._claim, engine, tid, key, str(person), PRIVATE)
        return note, note is not None or key in await asyncio.to_thread(A._posted, engine, tid, str(person))

    @staticmethod
    def _unreached(person):
        """The website lists who has not started the Draft-auction bot."""
        from database import get_session
        from services import franchise_draft_alerts
        session = get_session()
        try:
            franchise_draft_alerts._note(session, person, False, datetime.utcnow())
            session.commit()
        finally:
            session.close()

    async def _failed(self, person, exc):
        """What to note about a message that didn't go; None when it probably did."""
        from services.stats_hub import owner_news
        if owner_news._refused(exc):
            await asyncio.to_thread(self._unreached, person)
            return f"They have not started the {self.bot}."
        return None if A._maybe_sent(exc) else type(exc).__name__

    async def post(self, context, tid):
        """Tell what is new. Returns the ``(draft, rev)`` that everyone now knows, or None to try again."""
        import database
        engine, fine = database.engine, True
        found = await asyncio.to_thread(self.find, tid, lambda session, tour, w: (w, self.home(session, tour)))
        if not found:
            return -1
        w, group = found
        if w.draft.status == "live" and self.rules.on_turn(w) is None:
            return None         # removed this moment: the next look moves on
        if w.draft.status == "live" and self.private:
            fine = await self._owners(context, engine, tid, w)
        for team_id, key, words in self._letters(w) if self.private else ():
            fine = await self._owners(context, engine, tid, w, key, words, team_id) and fine
        for chat in A._places(self.chats, group):
            out = await asyncio.to_thread(A._posted, engine, tid, chat)
            for key, make in self._due(tid, w, out):
                note = await asyncio.to_thread(A._claim, engine, tid, key, chat, KIND)
                if note is None:        # out already, or someone is sending it: then make sure later that it went
                    fine = fine and key in await asyncio.to_thread(A._posted, engine, tid, chat)
                    continue
                error = None
                try:
                    pictures, words, turn = await asyncio.to_thread(make)
                    await self._send(context, chat, pictures, words, tid, w if turn else None)
                except Exception as exc:
                    if not A._maybe_sent(exc):
                        error, fine = f"{type(exc).__name__}: {exc}", False
                        logger.error("The coach draft could not be posted to %s (%s).", chat, error)
                await asyncio.to_thread(A._finish, engine, note, "", (), error)
        return (w.draft.created_at, w.draft.rev) if fine else None

    @staticmethod
    def _letters(w):
        """``[(club, key, words)]`` for owners when the draft ends in one go."""
        e = _ai(w)
        return [(i, f"hq:coachai:{_born(w)}:{e['r']}", words) for i in w.clubs if (words := picked_for(w, i, e))] if e else []

    def _due(self, tid, w, out):
        said = news(w, _last(out, w))
        if said:
            yield _mark(w), lambda: self._make(tid, w, *said)

    @staticmethod
    def _picture(tid, draw):
        try:
            return [A.Desk._open(tid, draw)]
        except Exception:
            logger.exception("a coach card could not be drawn")
            return []       # the words matter more

    def _make(self, tid, w, lines, shown, first, over):
        live = w.draft.status == "live"
        pictures = []
        if first and not shown:
            pictures = self._picture(tid, lambda session, tour: start_picture(session, tour, w))
        elif over and w.hired:
            pictures = self._picture(tid, lambda session, tour: staff_picture(session, tour, w))
        elif shown and shown[0] in w.clubs:
            pictures = self._picture(tid, lambda session, tour: signed_picture(session, tour, w, *shown))
        words = "\n".join(lines[-12:])
        if live and w.bid:
            words += "\n\n" * bool(words) + offer(w)
        elif live:
            person = next(iter(club.people(w.clubs[C.on_turn(w)].team)), None)
            words += "\n\n" * bool(words) + clock(w, person and f'<a href="tg://user?id={person}">Owner</a>')
        return pictures, words, live

    async def _send(self, context, chat, pictures, words, tid, w):
        """``w``: with the buttons of the turn."""
        import io
        from telegram import InlineKeyboardMarkup
        rows = self.rows(w) if w else ()
        button = await asyncio.to_thread(self.link, context, SimpleNamespace(type="private" if str(chat).isdigit() else "channel"), self.button, f"/t/{tid}/{self.page}")
        markup = InlineKeyboardMarkup([*rows, *([[button]] if button else [])]) if rows or button else None
        chat = int(chat) if str(chat).lstrip("-").isdigit() else chat
        if pictures:
            await context.bot.send_photo(chat, io.BytesIO(pictures[0]), caption=A._fit(words), parse_mode="HTML", reply_markup=markup)
        else:
            await context.bot.send_message(chat, words[:4000], parse_mode="HTML", reply_markup=markup)

    async def _owners(self, context, engine, tid, w, key=None, words=None, team_id=None):
        """The people whose turn it is, or whose offer was just beaten, each once. ``key``, ``words``: something else to tell them, or the people of ``team_id``."""
        fine = True
        if key is None:
            key, words = self.ask(w)
        asked = team_id or (w.bid.q if getattr(w, "bid", None) else self.rules.on_turn(w))
        for person in club.people(w.clubs[asked].team) if asked in w.clubs else ():
            note, told = await self._mine(engine, tid, key, person)
            fine = fine and told
            if note is None:
                continue
            error = None
            try:
                await self._send(context, str(person), [], words, tid, None if team_id else w)
            except Exception as exc:
                error = await self._failed(person, exc)
                fine = fine and (error is None or "started" in error)
            await asyncio.to_thread(A._finish, engine, note, "", (), error)
        return fine


class ClubDesk(CoachDesk):
    """Stats HQ, after the draft: coaches who are signed then, and the season reports."""
    button, bot = "Coaches in Stats HQ", "Stats HQ bot"

    def __init__(self, chats=(), private=True, clock=time.monotonic):
        super().__init__(chats, private, clock)
        self.reported = None

    @staticmethod
    def drafts(engine):
        return [row for row in _drafts(engine) if row[2] == "done"]

    @staticmethod
    def home(session, tour):
        return tour.announce_chat_id

    @staticmethod
    def link(context, chat, text, path):
        from handlers.stats_bot import link_button
        return link_button(context, chat, text, path)

    async def _wants(self, tid, person):
        from services.stats_hub import owner_news
        return await super()._wants(tid, person) and await asyncio.to_thread(owner_news.wants, person) == owner_news.ON

    @staticmethod
    def _unreached(person):
        from services.stats_hub import owner_news
        owner_news._blocked(person)

    async def look(self, context):
        await super().look(context)
        if self.private and (self.reported is None or self.clock() - self.reported >= REPORTS):
            self.reported = self.clock()
            try:
                await self.reports(context)
            except Exception:
                logger.exception("the season reports could not be sent")

    @staticmethod
    def _letters(_w):
        return []       # the Draft-auction bot sends them

    def _due(self, tid, w, out):
        for d in w.deals:
            key = f"hq:coachdeal:{d.id}"
            if d.what == "sign" and d.turn is None and key not in out and datetime.utcnow() - d.at < WINDOW and w.hired.get(d.coach_id) == d.tournament_team_id:
                yield key, lambda d=d: self._deal(tid, w, d)

    def _deal(self, tid, w, d):
        coach = w.coaches[d.coach_id]
        words = f"✍️ <b>{_team(w, d.tournament_team_id)}</b> sign {_named(coach)}, {C.KINDS[coach.kind][0]}, for {C.money(d.price)}."
        return self._picture(tid, lambda session, tour: signed_picture(session, tour, w, d.tournament_team_id, coach)), words, False

    async def reports(self, context):
        """After the final: each club's season on one picture, for its owners."""
        import database
        from handlers.stats_bot import link_button
        from telegram import InlineKeyboardMarkup
        import io
        engine = database.engine
        for tid, mark, teams in await asyncio.to_thread(_finals, engine):
            for team_id, person in teams:
                note, _told = await self._mine(engine, tid, f"hq:report:{mark}:{team_id}", person)
                if note is None:
                    continue
                error = None
                try:
                    from services.stats_hub import season_report
                    made = await asyncio.to_thread(A.Desk._open, tid, lambda session, tour: season_report.report(session, tour, team_id))
                    if made:
                        button = link_button(context, SimpleNamespace(type="private"), "Open my club", f"/t/{tid}/coaches/{team_id}")
                        await context.bot.send_photo(person, io.BytesIO(made[0]), caption=A._fit(made[1]), parse_mode="HTML", reply_markup=InlineKeyboardMarkup([[button]]) if button else None)
                except Exception as exc:
                    error = await self._failed(person, exc)
                await asyncio.to_thread(A._finish, engine, note, "", (), error)
