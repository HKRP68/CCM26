"""The Draft-auction bot (``franchise_bot.py``) runs the coach draft and the pitch draft.

It notes once a minute that it is running, in the same table Stats HQ uses, so
the website and Stats HQ can say where the drafts are, and warn when nobody is
there to watch their clock.
"""
from datetime import datetime, timedelta
import logging
import os
import re

logger = logging.getLogger(__name__)
KEY = "draft_bot"
BEAT, LEASE = 60, timedelta(minutes=4)


def _notes():
    from models import StatsHubNote
    return StatsHubNote.__table__


def beat(username):
    """The bot: say that we are running, and as whom."""
    from sqlalchemy.exc import IntegrityError
    import database
    notes, said = _notes(), dict(value=str(username or ""), at=datetime.utcnow())
    with database.engine.begin() as db:
        known = db.execute(notes.update().where(notes.c.key == KEY).values(**said)).rowcount
    if not known:
        try:
            with database.engine.begin() as db:
                db.execute(notes.insert().values(key=KEY, **said))
        except IntegrityError:
            pass        # another copy just did


def _said():
    import database
    notes = _notes()
    try:
        with database.engine.connect() as db:
            return db.execute(notes.select().where(notes.c.key == KEY)).first()
    except Exception as exc:
        logger.warning("The Draft-auction bot could not be looked up (%s).", type(exc).__name__)
        return None


def name():
    """Its username, or None when it was never seen."""
    found = _said()
    known = found.value if found else os.getenv("FRANCHISE_AUCTION_BOT_USERNAME", "").strip().lstrip("@")
    return known if re.fullmatch(r"[A-Za-z0-9_]{5,32}", known or "") else None


def running():
    found = _said()
    return found is not None and found.at > datetime.utcnow() - LEASE


def link(page):
    """Opens that draft in the bot's private chat, or None."""
    known = name()
    return f"https://t.me/{known}?start={page}" if known else None


def group_of(session, tour):
    """The chat where a tournament's drafts are told: its own group, else the group of its player auction or draft."""
    if tour.announce_chat_id:
        return str(tour.announce_chat_id)
    from models import AuctionSeason
    from services.club_coaches import auction_of
    season = session.get(AuctionSeason, auction_of(session, tour) or 0)
    return str(season.chat_id) if season is not None and season.chat_id else None


def website(session, tour):
    """For the tournament's page: is the bot there, and did its last post reach the group?"""
    from models import TournamentChannelPost as Post
    failed = session.query(Post.id).filter(Post.tournament_id == tour.id, Post.status == "hq_failed", Post.event_key.like("hq:coach:%") | Post.event_key.like("hq:pitch:%")).first()
    return dict(name=name(), running=running(), group=group_of(session, tour), failed=failed is not None)
