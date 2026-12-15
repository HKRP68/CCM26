"""Global one-game match protection for HitFest (Topic 8).

HitFest and every CMU gameplay mode are mutually exclusive: **one manager, one
active game**. HitFest keeps no separate reservation table — a manager is
"locked" exactly while they are a participant of a battle that still holds its
group slot (``HitFestBattle.active_slot`` is non-null from create through live
play and is freed at ``results``, i.e. the moment competitive play ends, so the
asynchronous reward/award tail holds no lock). HitFest may run in many groups,
with a unique ``active_slot`` per chat. User-level checks scan live battles across
all groups; chat-level checks use the unique slot. Captain row locks serialize
HitFest admission across chats on PostgreSQL.

This module is the *only* sanctioned coupling between HitFest and the core match
code. Every lookup **fails open**: an error reading HitFest state must never
lock a manager out of normal CMU gameplay, so on any exception we behave as if
no HitFest battle were live.
"""
from contextlib import nullcontext
import json
import logging
from types import SimpleNamespace

logger = logging.getLogger(__name__)

# Statuses that still hold the group slot (a manager in one of these is locked).
# Kept in sync with hitfest_engine: everything from create up to — but not
# including — results, which frees the slot. Terminal/async-tail states never
# lock. We additionally require active_slot to be set, so this list is only a
# clarity guard, not the source of truth.
LOCKED_STATUSES = ("setup", "registration", "reg_closed", "allocation",
                   "ready_check", "prediction", "batting_order", "active",
                   "round_done", "interrupted", "recovery")


def _optional_read(session):
    # PostgreSQL aborts a transaction after a failed SELECT. A connection
    # savepoint isolates the optional read without flushing pending ORM work.
    if session.get_bind().dialect.name == "postgresql":
        return session.connection().begin_nested()
    return nullcontext()


def lock_captains(session, ids):
    """Use the same lock order for admission and saved-match restoration."""
    from models import User
    session.query(User.id).filter(User.id.in_(ids)).order_by(User.id).with_for_update().all()


def lock_chat_slot(session, chat_id):
    """Serialize group admission through commit/rollback on both databases.

    SQLite must acquire its write reservation before any admission reads.
    Call once, on a fresh transaction, before checking the two slot tables.
    """
    dialect = session.get_bind().dialect.name
    if dialect == "sqlite":
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
    elif dialect == "postgresql":
        import hashlib
        from sqlalchemy import text
        key = int.from_bytes(hashlib.blake2b(
            f"cmu:hitfest-chat:{chat_id}".encode(), digest_size=8).digest(),
            "big", signed=True)
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def _live_battles(session):
    """Rows still holding a group slot, across all groups."""
    from models_hitfest import HitFestBattle
    return (session.query(HitFestBattle)
            .filter(HitFestBattle.active_slot.isnot(None))
            .all())


def _participant_ids(row):
    try:
        state = json.loads(row.state_json)
    except (TypeError, ValueError):
        return ()
    return tuple(p.get("user") for p in state.get("players", []) if p.get("user"))


def active_battle_for_user(session, user_id):
    """The live HitFest battle this manager is a participant of, else ``None``.

    Fails open (returns ``None``) on any error so a HitFest read problem can
    never block normal CMU gameplay.
    """
    if not user_id:
        return None
    try:
        with session.no_autoflush, _optional_read(session):
            for row in _live_battles(session):
                if user_id in _participant_ids(row):
                    return row
            from models_hitsix import HitSixTournament
            for row in session.query(HitSixTournament).filter(
                    HitSixTournament.active_slot.isnot(None)).all():
                if user_id in _participant_ids(row):
                    return row
    except Exception:
        logger.exception("hitfest lock: user lookup failed for %s", user_id)
    return None


def active_battle_in_chat(session, chat_id):
    """The live HitFest battle hosted in ``chat_id``, else ``None``. Fails open."""
    if not chat_id:
        return None
    try:
        from models_hitfest import HitFestBattle
        with session.no_autoflush, _optional_read(session):
            row = session.query(HitFestBattle).filter_by(active_slot=chat_id).first()
            if row is not None:
                return row
            from models_hitsix import HitSixTournament
            return session.query(HitSixTournament).filter_by(active_slot=chat_id).first()
    except Exception:
        logger.exception("hitfest lock: chat lookup failed for %s", chat_id)
        return None


def busy_shim(row):
    """A ``Match``-shaped stand-in so the core start-gates treat a HitFest
    participant as busy. Mirrors ``handlers.match._event_busy_shim``: truthy,
    with an ``id`` and ``status``; the ``hitfest`` attribute lets the busy
    messages name it. Returns ``None`` for a falsy row."""
    if not row:
        return None
    return SimpleNamespace(
        id=f"HitFest #{row.id}", status=(row.status or "active"),
        user1_id=None, user2_id=None, chat_id=row.chat_id,
        tournament_id=None, live_event=None, hitfest=row.id)


def diagnostics(session):
    """Admin/diagnostic view of every live HitFest lock (for the deferred
    ``/hitdebug``). Never raises."""
    out = []
    try:
        for row in _live_battles(session):
            try:
                state = json.loads(row.state_json)
            except (TypeError, ValueError):
                state = {}
            out.append(dict(
                battle_id=row.id, chat_id=row.chat_id, status=row.status,
                owner=state.get("owner"),
                participants=[dict(user=p.get("user"), name=p.get("name"),
                                   joined_at=p.get("joined_at"))
                              for p in state.get("players", [])]))
    except Exception:
        logger.exception("hitfest lock: diagnostics failed")
    return out
