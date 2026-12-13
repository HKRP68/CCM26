"""HitFest 2.0 — recovery-evidence log (Topic 42).

A thin, append-only writer over ``HitFestRecoveryEvent``. The sweeper records
every autonomous restart/recovery decision it takes — a verified-downtime grace,
a route to ``interrupted``, a resume to ``active``, a stale-lobby close, a
missed-ball auto-play — so there is a persistent audit trail, isolated from the
admin-action queue (admin-initiated ops) and from the user economy ledger.

DB-only and best-effort: a write failure is logged and swallowed so recording
evidence can never block or crash the sweeper's recovery path. Bounded (one short
row per decision) and additive (never mutates a battle).
"""
import logging
import time

from database import get_session
from models_hitfest import HitFestRecoveryEvent

logger = logging.getLogger(__name__)

KINDS = ("boot_grace", "interrupted", "recovered", "cancelled_stale", "auto_timeout")


def record(kind, battle, detail="", *, now=None):
    """Append one recovery-evidence row for ``battle`` (a loaded battle dict with
    ``id``/``chat``/``revision``). Unknown kinds are rejected (returns None) so a
    typo never writes a meaningless audit row; a DB error is swallowed."""
    if kind not in KINDS:
        return None
    try:
        s = get_session()
    except Exception:
        logger.exception("hitfest_recovery: no session for %s", kind)
        return None
    try:
        row = HitFestRecoveryEvent(
            chat_id=int(battle.get("chat") or 0),
            battle_id=int(battle.get("id") or 0),
            kind=kind,
            detail=str(detail or "")[:255],
            revision=int(battle.get("revision") if battle.get("revision") is not None else -1),
            created_at=int(now if now is not None else time.time()),
        )
        s.add(row)
        s.commit()
        return row.id
    except Exception:
        logger.exception("hitfest_recovery: failed to record %s", kind)
        try:
            s.rollback()
        except Exception:
            pass
        return None
    finally:
        try:
            s.close()
        except Exception:
            pass


def recent(battle_id, limit=50):
    """The recovery events recorded for one battle, newest first (monitoring)."""
    try:
        s = get_session()
    except Exception:
        return []
    try:
        rows = (s.query(HitFestRecoveryEvent)
                .filter_by(battle_id=int(battle_id))
                .order_by(HitFestRecoveryEvent.id.desc())
                .limit(int(limit)).all())
        return [dict(id=r.id, chat_id=r.chat_id, battle_id=r.battle_id,
                     kind=r.kind, detail=r.detail, revision=r.revision,
                     created_at=r.created_at) for r in rows]
    except Exception:
        logger.exception("hitfest_recovery: recent failed for %s", battle_id)
        return []
    finally:
        try:
            s.close()
        except Exception:
            pass
