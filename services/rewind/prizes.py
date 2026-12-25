"""Frozen overall Rewind standings and exactly-once pack grants."""
import asyncio
from datetime import datetime, timedelta
import logging
import os

from sqlalchemy import case, func, select, update

from models import Pack, User
from models_rewind import (RewindEntry as Entry, RewindGame as Game,
                           RewindPrize as Prize, RewindPrizeSettlement as Settlement)
from services import pack_service
from services.rewind import game as G, store as S

logger = logging.getLogger(__name__)
GRACE = timedelta(minutes=5)
TIERS = ((1, 3, "Ultimate Legend Pack"), (4, 8, "Legend Pack"), (9, 10, "Mixed Pack"))


def pack_name(rank):
    return next(name for first, last, name in TIERS if first <= rank <= last)


def enabled():
    return (os.getenv("CMU_REWIND_ENABLED", "1") == "1"
            and os.getenv("CMU_REWIND_PRIZES_ENABLED", "1") == "1")


def standings(db):
    """Only 10/10 finishers. Wins, successful finale target, earliest full finish."""
    wins = func.sum(case((Entry.outcome == "Won", 1), else_=0)).label("wins")
    target = func.max(case((Entry.day == 10, func.coalesce(Entry.metric, 0)), else_=0)).label("target")
    finished = func.max(Game.changed_at).label("finished")
    return db.execute(
        select(Entry.tg, func.max(case((Entry.day == 10, Entry.name), else_="")).label("name"),
               wins, target, finished)
        .join(Game, Game.id == Entry.game_id)
        .join(User, User.telegram_id == Entry.tg)
        .where(Entry.outcome.isnot(None), Entry.day.between(1, 10), Game.status == "done",
               Game.changed_at < int(G.END.timestamp()),
               Entry.tg > 0, User.is_banned.is_(False), User.needs_debut.isnot(True))
        .group_by(Entry.tg).having(func.count(Entry.day) == 10)
        .order_by(wins.desc(), target.desc(), finished.asc(), Entry.tg.asc()).limit(10)
    ).all()


def board(db):
    if db.get(Settlement, 1):
        rows = db.scalars(select(Prize).order_by(Prize.rank)).all()
        return True, [(r.rank, r.name, r.wins, r.target, r.pack_name, r.paid_at is not None) for r in rows]
    return False, [(i, r.name, r.wins, r.target, pack_name(i), False)
                   for i, r in enumerate(standings(db), 1)]


def settle(db, now):
    if now < G.END + GRACE:
        return []
    # Serialize freeze and payout across workers. The INSERT also acquires a
    # SQLite writer lock before any reads. PG's unique constraint resolves
    # a race on first start; the following update takes the row lock thereafter.
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    created = db.execute(insert(Settlement).values(id=1, frozen_at=int(now.timestamp()))
                         .on_conflict_do_nothing(index_elements=["id"])).rowcount == 1
    db.execute(update(Settlement).where(Settlement.id == 1)
               .values(frozen_at=Settlement.frozen_at))
    if created:
        # Close every unfinished game first. A turn already being saved either
        # commits before this update returns and is ranked below, or loses its
        # revision check and is refused; it can never land after the freeze.
        db.execute(update(Game).where(Game.status != "done")
                   .values(revision=Game.revision + 1)
                   .execution_options(synchronize_session=False))
        for i, row in enumerate(standings(db), 1):
            db.add(Prize(rank=i, tg=row.tg, name=row.name, wins=row.wins,
                         target=row.target, pack_name=pack_name(i)))
        db.flush()

    pending = db.scalars(select(Prize).where(Prize.paid_at.is_(None)).order_by(Prize.rank)).all()
    if not pending:
        return []
    catalogue = {}
    # Locked until commit, so a pack cannot be renamed, switched off or deleted
    # between matching its name and granting it.
    for p in db.scalars(select(Pack).where(Pack.is_active.is_(True)).order_by(Pack.id)
                        .with_for_update(read=True)):
        catalogue.setdefault(p.name.strip().casefold(), []).append(p)
    paid = []
    for prize in pending:
        choices = catalogue.get(prize.pack_name.casefold(), [])
        if len(choices) != 1:
            # Mixed Pack may be a custom catalogue entry. Leave only this
            # prize pending if missing/ambiguous; never substitute a pack.
            logger.warning("Rewind prize %s needs exactly one active %s", prize.rank, prize.pack_name)
            continue
        account = db.scalar(select(User).where(User.telegram_id == prize.tg,
                                               User.is_banned.is_(False),
                                               User.needs_debut.isnot(True))
                            .with_for_update().execution_options(populate_existing=True))
        if not account:
            # Banned or reset after the freeze: the prize waits for the captain
            # to be unbanned or to /debut again. It never moves to another rank.
            continue
        inv = pack_service.grant_pack(db, account.id, choices[0].id, source="rewind_2026")
        db.flush()
        prize.inventory_id = inv.id
        prize.paid_at = int(now.timestamp())
        paid.append(prize.rank)
    return paid


def settled(db):
    return (db.get(Settlement, 1) is not None
            and db.scalar(select(Prize.rank).where(Prize.paid_at.is_(None)).limit(1)) is None)


async def tick(context):
    if not enabled():
        return
    now = datetime.now(G.IST)
    if now < G.END + GRACE:
        return
    try:
        paid = await asyncio.to_thread(S.run, settle, now)
        if paid:
            logger.info("Rewind 2026 paid prize ranks %s", paid)
        if await asyncio.to_thread(S.run, settled):
            # Nothing left to award; avoid an indefinite periodic DB query.
            context.job.schedule_removal()
    except Exception as exc:
        logger.error("Rewind prize settlement failed (%s)", type(exc).__name__)
