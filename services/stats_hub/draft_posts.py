"""Franchise draft graphics that Stats HQ posts to the main channel.

Trades and retentions before the draft, the start, a summary after every round,
each squad when it is finished, and the final squads. Every step of a draft is
in ``auction_events`` already, so a small question every few seconds finds what
is new and the bots that run the draft don't have to call this.

A post waits ``SETTLE`` seconds: an organiser who undoes a wrong pick at once
never sees it in the channel. ``franchise_draft_posts`` notes what went out, so
a restart, or two copies running during a deploy, never posts twice.
"""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape
import io
import json
import logging
import re
import time

from services.stats_hub.after_match import RETRY, STUCK, _maybe_sent

logger = logging.getLogger(__name__)

EVERY = 15                          # seconds between looks
SETTLE = timedelta(seconds=40)
WINDOW = timedelta(hours=3)         # after a sleep or a deploy, older news stays unposted
ALBUM = 10
SENDING, SENT, FAILED = "sending", "sent", "failed"
ASKED = "fd_graphics_requested"     # an organiser wants the retention graphics now


@dataclass
class Post:
    key: str
    at: datetime        # when it became true
    make: object        # () -> (picture, words)
    album: str = ""     # posts of one album go out together


# ── What there is to post ────────────────────────────────────────────

def _detail(event):
    try:
        found = json.loads(event.detail_json or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def enabled(draft):
    """The switch on the website: Draft Settings, Main channel graphics."""
    try:
        return json.loads(draft.settings_json or "{}").get("channel_graphics", True) is not False
    except (AttributeError, ValueError):
        return True


class Book:
    """One draft as the cards need it, read once for each look."""

    def __init__(self, session, season):
        from models import AuctionEvent, FranchiseDraftPick
        from services import auction_service as A, franchise_draft as D
        self.session, self.season, self.A, self.D = session, season, A, D
        self.draft = D.get_draft(session, season)
        self.teams = D._ordered_teams(session, season) or A.franchises(session, season.id)
        self.by_id = {team.id: team for team in self.teams}
        self.lots = {lot.id: lot for lot in A.lots(session, season.id)}
        self.events = (session.query(AuctionEvent).filter(AuctionEvent.season_id == season.id, AuctionEvent.kind.like("fd_%"))
                       .order_by(AuctionEvent.id).all())
        # An undone pick leaves the journal, its event stays.
        signed = {event.lot_id: event for event in self.events if event.kind == "fd_picked" and event.lot_id}
        self.picks = []
        for pick in session.query(FranchiseDraftPick).filter_by(season_id=season.id).order_by(FranchiseDraftPick.overall_no):
            said = _detail(signed[pick.lot_id]) if pick.lot_id in signed else {}
            if pick.lot_id in self.lots and pick.franchise_id in self.by_id:
                self.picks.append(dict(no=pick.overall_no, team=self.by_id[pick.franchise_id], lot=self.lots[pick.lot_id], price=int(pick.price_lakh),
                                       round="late" if said.get("catch_up") else said.get("round_no"), batch=bool(said.get("batch_id")), at=pick.created_at))
        self.over = season.status == A.STATUS_COMPLETED
        self.seven = _is_seven(season.name)

    def side(self, team):
        from services.s7 import link
        return link.side(self.session, team.name, code=team.short_name)

    def kept(self, team):
        return [lot for lot in self.squad(team) if lot.acquisition == self.A.ACQ_RETAINED]

    def squad(self, team):
        return sorted((lot for lot in self.lots.values() if lot.sold_to_id == team.id and lot.status == self.A.LOT_SOLD
                       and lot.acquisition in (self.A.ACQ_RETAINED, self.A.ACQ_DRAFTED)), key=lambda lot: (-lot.rating, lot.name))


def _is_seven(name):
    numbers = re.findall(r"(?:season|\bs)\s*#?\s*(\d+)", name or "", re.I)
    return not numbers or "7" in numbers


def cr(lakh):
    """Display letters only: the season's fonts have no rupee sign."""
    return f"{lakh / 100:.2f}".rstrip("0").rstrip(".") + " CR"


def _money(lakh):
    return "₹" + cr(lakh).replace("CR", "Cr")


def _under(book, *more):
    from services.s7 import brand
    return "  ·  ".join((brand.latin(book.season.name, "CMU Franchise Draft"), *more)).upper()


def _jpeg(image):
    from services.s7 import brand
    return brand.jpeg(image)


def _count(number, word):
    return f"{number} {word}{'' if number == 1 else 's'}"


def _best(picks):
    """The most expensive signing; ties go to the better, then the earlier player."""
    return max(picks, key=lambda p: (p["price"], p["lot"].rating, -p["no"]))


def _named(lot):
    from services.s7 import brand
    return brand.latin(lot.name, "Player")


def _pick_facts(book, picks):
    """The dearest and the best-rated of ``picks``."""
    dear, top = _best(picks), max(picks, key=lambda p: (p["lot"].rating, -p["no"]))
    return [("BIGGEST BUY", _named(dear["lot"]), f"{cr(dear['price'])}  ·  {book.side(dear['team']).name}"),
            ("HIGHEST RATED", _named(top["lot"]), f"{top['lot'].rating} OVR  ·  {book.side(top['team']).name}")]


def _round(book, number, picks):
    from services.s7 import draft as cards
    dear = _best(picks)
    title = "SKIPPED PICKS" if number == "late" else f"ROUND {number}"
    left = book.draft.rounds - number if number != "late" else 0
    spent = sum(p["price"] for p in picks)
    # The purse as it was after each signing, worked back from today's.
    purse = {team.id: int(team.purse_remaining_lakh or 0) for team in book.teams}
    after = {}
    for p in reversed(book.picks):
        after[p["no"]] = purse[p["team"].id]
        purse[p["team"].id] += p["price"]
    view = dict(title=title, under=_under(book), seven=book.seven, right=(f"{_count(left, 'ROUND')} TO GO".replace("ROUNDs", "ROUNDS") if left else "LAST ROUND" if number != "late" else ""),
                facts=[("SIGNINGS", len(picks), ""), ("SPENT", cr(spent), ""), *_pick_facts(book, picks)],
                rows=[dict(no=p["no"], who=book.side(p["team"]), name=_named(p["lot"]), rating=p["lot"].rating, role=p["lot"].category,
                           price=cr(p["price"]), left=cr(after[p["no"]]), best=p is dear and len(picks) > 1) for p in picks])
    words = [f"🏏 <b>{'Skipped picks' if number == 'late' else f'Round {number}'} complete</b>", escape(book.season.name), "",
             f"{_count(len(picks), 'signing')} for {_money(spent)}",
             f"💰 Biggest buy: <b>{escape(dear['lot'].name)}</b> to {escape(dear['team'].name)}, {_money(dear['price'])}"]
    return _jpeg(cards.round_card(view)), "\n".join(words)


def _groups(squad, tag=True):
    from services.auction_service import ACQ_RETAINED
    return [(title, [dict(name=_named(lot), rating=lot.rating, price=cr(lot.sold_price_lakh) if lot.sold_price_lakh else "FREE",
                          kept=tag and lot.acquisition == ACQ_RETAINED) for lot in squad if lot.category == role])
            for title, role in (("Batters", "Batsman"), ("Wicket keepers", "Wicket Keeper"), ("All-rounders", "All-rounder"), ("Bowlers", "Bowler"))]


def _squad(book, team):
    from services.s7 import draft as cards
    squad, kept = book.squad(team), book.kept(team)
    spent = sum(int(lot.sold_price_lakh or 0) for lot in squad)
    average = sum(lot.rating for lot in squad) / len(squad)
    groups = _groups(squad)
    who, left = book.side(team), int(team.purse_remaining_lakh or 0)
    view = dict(who=who, seven=book.seven, under=f"{who.lines[0]}  ·  SQUAD COMPLETE".lstrip(" ·"), right=f"{len(squad)} PLAYERS", groups=groups,
                facts=[("DRAFTED", len(squad) - len(kept), ""), ("RETAINED", len(kept), ""), ("SPENT", cr(spent), f"{cr(left)} left"), ("AVERAGE RATING", f"{average:.1f}", "")])
    dear = max(squad, key=lambda lot: (int(lot.sold_price_lakh or 0), lot.rating))
    words = [f"✅ <b>{escape(team.name)}: squad complete</b>", escape(book.season.name), "",
             f"{_count(len(squad), 'player')} · average {average:.1f} · {_money(left)} left"]
    if dear.sold_price_lakh:
        words.append(f"💰 Biggest buy: <b>{escape(dear.name)}</b>, {_money(int(dear.sold_price_lakh))}")
    return _jpeg(cards.squad_card(view)), "\n".join(words)


def _final(book):
    from services.s7 import draft as cards
    rows = []
    for team in book.teams:
        squad = book.squad(team)
        if squad:
            rows.append((sum(lot.rating for lot in squad) / len(squad), sum(int(lot.sold_price_lakh or 0) for lot in squad), len(squad), team))
    rows.sort(key=lambda row: (-row[0], row[3].name))
    spent = sum(row[1] for row in rows)
    view = dict(under=_under(book), seven=book.seven, right=f"{len(rows)} SQUADS",
                facts=[("SIGNINGS", len(book.picks), ""), ("SPENT", cr(spent), ""), *_pick_facts(book, book.picks)],
                rows=[dict(who=book.side(team), players=size, rating=f"{average:.1f}", spent=cr(paid), left=cr(int(team.purse_remaining_lakh or 0)))
                      for average, paid, size, team in rows])
    top = sorted(book.picks, key=lambda p: (-p["price"], -p["lot"].rating, p["no"]))[:5]
    words = [f"🏆 <b>The draft is complete</b>", escape(book.season.name), "", "<b>Biggest buys</b>",
             *(f"{n}. {escape(p['lot'].name)} to {escape(p['team'].name)}, {_money(p['price'])}" for n, p in enumerate(top, 1))]
    return _jpeg(cards.final_card(view)), "\n".join(words)


def _start(book):
    from services.s7 import draft as cards
    seconds = book.D.timer_seconds(book.draft)
    order = book.D.round_order(book.session, book.season, 1)
    pool = sum(lot.status == book.A.LOT_QUEUED for lot in book.lots.values()) + len(book.picks)
    clock = "NO LIMIT" if not seconds else f"{seconds // 60} MIN" if seconds % 60 == 0 else f"{seconds} SEC"
    purses = {int(team.purse_total_lakh or 0) for team in book.teams}
    facts = [("ROUNDS", book.draft.rounds, ""), ("PLAYERS IN THE POOL", pool, "")]
    if len(purses) == 1:
        facts.append(("PURSE", cr(purses.pop()), ""))
    facts.append(("TIME PER PICK", clock, ""))
    view = dict(under=_under(book), seven=book.seven, right=f"{len(order)} TEAMS", sides=[book.side(team) for team in order], facts=facts)
    words = [f"🏏 <b>The draft is on!</b>", escape(book.season.name), "", f"{escape(order[0].name)} pick first. {book.draft.rounds} rounds, {pool} players in the pool."]
    return _jpeg(cards.start_card(view)), "\n".join(words)


def _retained(book):
    from services.s7 import draft as cards
    kept = {team.id: book.kept(team) for team in book.teams}
    everyone = [(lot, team) for team in book.teams for lot in kept[team.id]]
    cost = lambda team: sum(int(lot.sold_price_lakh or 0) for lot in kept[team.id])
    top, holder = max(everyone, key=lambda pair: (pair[0].rating, int(pair[0].sold_price_lakh or 0)))
    most = max(book.teams, key=lambda team: len(kept[team.id]))
    view = dict(under=_under(book), seven=book.seven, right=f"{len(everyone)} KEPT", counts=[len(kept[team.id]) for team in book.teams],
                facts=[("RETAINED", len(everyone), ""), ("COST", cr(sum(map(cost, book.teams))), ""),
                       ("HIGHEST RATED", _named(top), f"{top.rating} OVR  ·  {book.side(holder).name}"), ("MOST KEPT", len(kept[most.id]), book.side(most).name)],
                rows=[(book.side(team), [f"{_named(lot)} {lot.rating}" for lot in kept[team.id]], cr(cost(team)) if cost(team) else "FREE" if kept[team.id] else "–") for team in book.teams])
    words = [f"🔒 <b>Retained players</b>", escape(book.season.name), "", f"{_count(len(everyone), 'player')} kept by {_count(sum(bool(v) for v in kept.values()), 'team')}. Everyone else goes into the draft."]
    return _jpeg(cards.retained_card(view)), "\n".join(words)


def _kept_card(book, team):
    from services.s7 import draft as cards
    kept, who = sorted(book.kept(team), key=lambda lot: (-lot.rating, lot.name)), book.side(team)
    spent, left = sum(int(lot.sold_price_lakh or 0) for lot in kept), int(team.purse_remaining_lakh or 0)
    places = book.draft.rounds - len(book.squad(team))
    # Everybody on this card was kept, so nobody needs the tag.
    view = dict(who=who, seven=book.seven, under=f"{who.lines[0]}  ·  RETAINED PLAYERS".lstrip(" ·"), right=f"{len(kept)} KEPT", groups=_groups(kept, tag=False),
                facts=[("RETAINED", len(kept), ""), ("SPENT", cr(spent) if spent else "FREE", ""), ("PURSE LEFT", cr(left), ""), ("PLACES TO FILL", places, "")])
    # The names are on the card; a caption has a limit.
    words = [f"🔒 <b>{escape(team.name)}: retained players</b>", escape(book.season.name), "",
             f"{_count(len(kept), 'player')} kept for {_money(spent) if spent else 'free'}. {_money(left)} left for {_count(places, 'place')}."]
    return _jpeg(cards.squad_card(view)), "\n".join(words)


def _trade(book, trade):
    from services.s7 import draft as cards, link
    a, b, out, incoming = book.by_id[trade["a"]], book.by_id[trade["b"]], book.lots[trade["out"]], book.lots[trade["incoming"]]
    view = dict(seven=book.seven, sides=[dict(who=book.side(team), name=_named(lot), rating=lot.rating, role=lot.category,
                                              face=link.portrait(book.session, player_id=lot.player_id, name=lot.name)) for team, lot in ((a, incoming), (b, out))])
    words = [f"🔄 <b>Trade</b>", escape(book.season.name), "", f"{escape(a.name)} get <b>{escape(incoming.name)}</b> ({incoming.rating})",
             f"{escape(b.name)} get <b>{escape(out.name)}</b> ({out.rating})"]
    return _jpeg(cards.trade_card(view)), "\n".join(words)


def retention_call(season, draft, events):
    """``(event, key suffix)``: what calls for the retention graphics last, or ``(None, "")``.

    That is the closing of the window, the start of the draft, or a request.
    Every call has keys of its own, so each is posted once.
    """
    begun = next((event for event in events if event.kind == "fd_started"), None)
    closings = [event for event in events if event.kind == "fd_preseason_closed"]
    closed = closings[-1] if closings else None
    asked = next((event for event in reversed(events) if event.kind == ASKED), None)
    if asked is not None and (closed is None or asked.id > closed.id):
        return asked, f":{asked.id}"
    try:
        window = season.status == "setup" and json.loads(draft.settings_json or "{}").get("preseason_v1", {}).get("open")
    except ValueError:
        window = False
    if window:
        return None, ""
    # Opened and closed again: the channel gets the new state too.
    return closed or begun, f":{closed.id}" if len(closings) > 1 else ""


def due(book):
    """Everything this draft has called for so far, in the order it goes out."""
    A, D, posts = book.A, book.D, []
    for event in book.events:
        if event.kind == "fd_rights_trade":
            trade = _detail(event).get("trade")
            if trade and {trade["a"], trade["b"]} <= set(book.by_id) and {trade["out"], trade["incoming"]} <= set(book.lots):
                posts.append(Post(f"trade:{event.id}", event.created_at, lambda trade=trade: _trade(book, trade)))
    begun = next((event for event in book.events if event.kind == "fd_started"), None)
    call, again = retention_call(book.season, book.draft, book.events)
    if call and any(map(book.kept, book.teams)):
        # A request is meant: nothing to wait for.
        at = call.created_at - (SETTLE if call.kind == ASKED else timedelta(0))
        posts.append(Post(f"retained{again}", at, lambda: _retained(book)))
        posts += [Post(f"kept:{team.id}{again}", at, lambda team=team: _kept_card(book, team), album="kept") for team in book.teams if book.kept(team)]
    if begun is None:
        return posts
    posts.append(Post("start", begun.created_at, lambda: _start(book)))
    info = D.turn_info(book.session, book.season)
    end = max((event.created_at for event in book.events if event.kind in ("fd_completed", "fd_autofill_completed")), default=begun.created_at) if book.over else None

    def when(moment, closing=False):
        """The last signings and the end are one moment; ``closing``: the end is what completed it."""
        return end if end and (closing or end - moment < timedelta(seconds=10)) else moment
    # Filled by Auto Draft in one go: the final squads say it all.
    rounds = {}
    for p in book.picks:
        rounds.setdefault(p["round"], []).append(p)
    for n, (number, picks) in enumerate(rounds.items(), 1):
        if number is None or all(p["batch"] for p in picks):
            continue
        if number == "late":
            finished = book.over
        else:
            finished = book.over or info["catch_up"] or (info["round_no"] or 0) > number
        if finished:
            tag = f"{len(picks)}-{picks[-1]['lot'].id}"
            # The last one may be closed by the organiser, long after its last signing.
            at = when(max(p["at"] for p in picks), n == len(rounds))
            posts.append(Post(f"round:{number}:{tag}", at, lambda number=number, picks=picks: _round(book, number, picks)))
    last = {p["team"].id: p for p in book.picks}
    left = {event.franchise_id: event.created_at for event in book.events if event.kind == "fd_left"}
    for team in book.teams:
        if (book.over or not D.is_drafting(book.session, book.season, team)) and book.squad(team):
            pick = last.get(team.id)
            full = len(book.squad(team)) >= book.draft.rounds or D.has_left(book.session, book.season, team)
            at = when(max(filter(None, (begun.created_at, pick and pick["at"], left.get(team.id)))), not full)
            posts.append(Post(f"squad:{team.id}:{pick['lot'].id if pick else 0}", at, lambda team=team: _squad(book, team), album="squads"))
    if book.over and book.picks:
        posts.append(Post(f"final:{book.picks[-1]['lot'].id}", end, lambda: _final(book)))
    # Stable: things that became true together keep the order above.
    return sorted(posts, key=lambda post: post.at)


# ── The notes ────────────────────────────────────────────────────────

def _notes():
    from models import FranchiseDraftPost
    return FranchiseDraftPost.__table__


def _claim(engine, season_id, key, chat, now=None):
    """Take one post for ourselves. None when it is out, or another copy is sending it."""
    from sqlalchemy.exc import IntegrityError
    notes, now = _notes(), now or datetime.utcnow()
    try:
        with engine.begin() as db:
            return db.execute(notes.insert().values(season_id=season_id, event_key=key, chat_id=chat, status=SENDING, attempts=1, claimed_at=now)).inserted_primary_key[0]
    except IntegrityError:
        pass
    mine = (notes.c.season_id == season_id) & (notes.c.event_key == key) & (notes.c.chat_id == chat)
    free = (notes.c.status == FAILED) | ((notes.c.status == SENDING) & (notes.c.claimed_at < now - STUCK))
    with engine.begin() as db:
        taken = db.execute(notes.update().where(mine & free).values(status=SENDING, claimed_at=now, attempts=notes.c.attempts + 1)).rowcount
        return db.execute(notes.select().with_only_columns(notes.c.id).where(mine)).scalar() if taken else None


def _finish(engine, note, message_id=None, error=None):
    notes = _notes()
    with engine.begin() as db:
        db.execute(notes.update().where(notes.c.id == note).values(status=FAILED if error else SENT, last_error=error and str(error)[:500],
                                                                   sent_at=None if error else datetime.utcnow(), message_id=message_id))


def _posted(engine, season_id, chat):
    notes = _notes()
    with engine.connect() as db:
        return {key for key, in db.execute(notes.select().with_only_columns(notes.c.event_key).where(
            (notes.c.season_id == season_id) & (notes.c.chat_id == chat) & (notes.c.status == SENT)))}


def moving(engine, now=None):
    """``{season id: newest event}`` of the drafts where something happened lately."""
    from sqlalchemy import func, select
    from models import AuctionEvent
    E = AuctionEvent.__table__
    with engine.connect() as db:
        return dict(db.execute(select(E.c.season_id, func.max(E.c.id)).where(
            E.c.kind.like("fd_%"), E.c.created_at > (now or datetime.utcnow()) - WINDOW).group_by(E.c.season_id)).all())


# ── Sending ──────────────────────────────────────────────────────────

class DraftDesk:
    """Looks for draft news and posts it to the main channel."""

    def __init__(self, chats, clock=time.monotonic, now=datetime.utcnow):
        self.chats, self.clock, self.now = tuple(chats), clock, now
        self.done, self.wait, self.told = {}, {}, None

    async def look(self, context):
        """The job. Never raises: the next look tries again."""
        import database
        try:
            found = await asyncio.to_thread(moving, database.engine, self.now())
        except Exception as exc:
            self._say(f"Drafts could not be looked up ({type(exc).__name__}).")
            return
        for held in (self.done, self.wait):
            for sid in set(held) - set(found):
                del held[sid]
        for sid, mark in found.items():
            if self.done.get(sid) == mark or self.clock() < self.wait.get(sid, (0, 0))[0]:
                continue
            try:
                settled = True
                for chat in self.chats:
                    settled = await self.post(context, sid, chat) and settled
                self.wait.pop(sid, None)
                if settled:
                    self.done[sid] = mark
            except Exception as exc:
                tries = self.wait.get(sid, (0, 0))[1]
                self.wait[sid] = (self.clock() + RETRY[min(tries, len(RETRY) - 1)], tries + 1)
                self._say(f"Draft graphics could not be posted ({type(exc).__name__}: {exc}). The Stats HQ bot must be an admin of the channel and allowed to post.")

    def _say(self, words):
        """The same trouble is logged once, not every few seconds."""
        if words != self.told:
            logger.warning("%s", words)
            self.told = words

    async def post(self, context, season_id, chat):
        """Send what is missing. True when nothing is waiting; raises when Telegram refuses."""
        import database
        engine = database.engine
        waiting, groups = await asyncio.to_thread(self._keys, engine, season_id, chat)
        for keys in groups:
            made = await asyncio.to_thread(self._make, season_id, keys)
            held = []
            for key, picture, words in made:
                note = await asyncio.to_thread(_claim, engine, season_id, key, chat, self.now())
                if note is not None:
                    held.append((note, picture, words))
            if not held:
                continue
            try:
                sent, error = await self._send(context.bot, chat, held), None
            except Exception as exc:
                # A slow answer to an upload usually means it arrived.
                sent, error = [None] * len(held), None if _maybe_sent(exc) else exc
            for n, (note, _picture, _words) in enumerate(held):
                await asyncio.to_thread(_finish, engine, note, sent[n] if n < len(sent) else None, error and f"{type(error).__name__}: {error}")
            if error:
                raise error
            self.told = None
        return not waiting

    @staticmethod
    async def _send(bot, chat, held):
        from telegram import InputMediaPhoto
        chat = int(chat) if chat.startswith("-") else chat
        if len(held) == 1:
            _note, picture, words = held[0]
            return [(await bot.send_photo(chat, io.BytesIO(picture), caption=words, parse_mode="HTML")).message_id]
        sent = await bot.send_media_group(chat, [InputMediaPhoto(io.BytesIO(picture), caption=words, parse_mode="HTML") for _note, picture, words in held])
        return [message.message_id for message in sent]

    @staticmethod
    def _open(season_id, view, nothing):
        from database import get_session
        from models import AuctionSeason
        from services import franchise_draft as D
        from services.stats_hub import dbcache
        from services.tg_storage_service import local_assets_only
        if dbcache.ACTIVE is not None:
            dbcache.ACTIVE.check()
        session = get_session()
        try:
            season = session.get(AuctionSeason, season_id)
            draft = D.get_draft(session, season) if season is not None else None
            # A draft without a group is still being tried out.
            if draft is None or not season.chat_id or season.status == "cancelled" or not enabled(draft):
                return nothing
            with local_assets_only():
                return view(Book(session, season))
        finally:
            session.rollback()
            session.close()

    def _keys(self, engine, season_id, chat):
        out, now = _posted(engine, season_id, chat), self.now()

        def view(book):
            fresh = [post for post in due(book) if post.key not in out and post.at > now - WINDOW]
            ready = [post for post in fresh if post.at <= now - SETTLE]
            groups = []
            for post in ready:
                if groups and post.album and groups[-1][0] == post.album and len(groups[-1][1]) < ALBUM:
                    groups[-1][1].append(post.key)
                else:
                    groups.append((post.album, [post.key]))
            return len(fresh) > len(ready), [keys for _album, keys in groups]
        return self._open(season_id, view, (False, []))

    def _make(self, season_id, keys):
        def view(book):
            made = []
            for post in due(book):
                if post.key in keys:
                    try:
                        made.append((post.key, *post.make()))
                    except Exception:
                        logger.exception("%s could not be drawn", post.key)
            return made
        return self._open(season_id, view, [])
