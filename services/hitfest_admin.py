"""HitFest 2.0 — admin-action queue (Topic 38).

The web dashboard never calls Telegram and never releases an active match lock.
Instead it **enqueues** rows here; the bot sweeper is the EXCLUSIVE executor of
the Telegram side, draining the queue with an **atomic claim** so two workers can
never run the same action. Each action records the battle ``revision`` it was
requested against (revision validation), bounds retries (``attempts`` /
``max_attempts``), and carries an execution ``status``.

This module is DB-only: ``apply`` performs the battle-state mutation and returns
the Telegram side-effects the handler must perform (stop a poll, unpin, re-render)
— so the service stays unit-testable with no bot. Every operation is idempotent:
re-running a claimed action whose intended end-state already holds is a no-op
success, never a double-apply.
"""
import json
import logging
import time

from database import get_session
from models_hitfest import HitFestAdminAction
from services import hitfest_service as S
from services import hitfest_engine as E

logger = logging.getLogger(__name__)

VALID_ACTIONS = ("cancel", "recover", "rebuild", "close_poll", "reconcile_lock")
MAX_ATTEMPTS_DEFAULT = 3


def _snap(row):
    return dict(id=row.id, chat_id=row.chat_id, battle_id=row.battle_id,
                action=row.action, params=json.loads(row.params_json or "{}"),
                status=row.status, revision=row.revision, attempts=row.attempts,
                max_attempts=row.max_attempts, claimed_at=row.claimed_at,
                executed_at=row.executed_at, result=row.result,
                requested_by=row.requested_by, created_at=row.created_at)


def enqueue(chat_id, battle_id, action, *, params=None, revision=-1,
            requested_by=0, max_attempts=MAX_ATTEMPTS_DEFAULT):
    """Queue an admin action (web side). Returns the new action id, or None when
    the action name is not recognised (never a silent bad enqueue)."""
    if action not in VALID_ACTIONS:
        return None
    s = get_session()
    try:
        row = HitFestAdminAction(
            chat_id=int(chat_id), battle_id=int(battle_id), action=action,
            params_json=json.dumps(params or {}), status="queued",
            revision=int(revision), attempts=0, max_attempts=int(max_attempts),
            requested_by=int(requested_by or 0), created_at=int(time.time()))
        s.add(row)
        s.commit()
        return row.id
    finally:
        s.close()


def claim_next(now=None):
    """Atomically claim the oldest queued action (bot side). The conditional
    ``status='queued' → 'claimed'`` UPDATE guarded by id means two concurrent
    workers never claim the same row — the loser falls through to the next. Skips
    rows that have already exhausted their retry budget (marks them failed).
    Returns the claimed action snapshot, or None when the queue is empty."""
    now = now or int(time.time())
    s = get_session()
    try:
        # Recover abandoned claims after a bot restart. Attempts stay bounded.
        s.query(HitFestAdminAction).filter(
            HitFestAdminAction.status == "claimed",
            HitFestAdminAction.claimed_at <= now - 300
        ).update(dict(status="queued"), synchronize_session=False)
        s.commit()
        while True:
            row = (s.query(HitFestAdminAction).filter_by(status="queued")
                   .order_by(HitFestAdminAction.id).first())
            if not row:
                return None
            if row.attempts >= row.max_attempts:
                s.query(HitFestAdminAction).filter_by(id=row.id, status="queued").update(
                    dict(status="failed", result="max attempts exhausted",
                         executed_at=now), synchronize_session=False)
                s.commit()
                continue
            upd = s.query(HitFestAdminAction).filter_by(id=row.id, status="queued").update(
                dict(status="claimed", claimed_at=now,
                     attempts=HitFestAdminAction.attempts + 1),
                synchronize_session=False)
            s.commit()
            if upd:
                return _snap(s.get(HitFestAdminAction, row.id))
            # Lost the race for this row; try the next queued one.
    finally:
        s.close()


def record(action_id, status, result="", attempt=None):
    """Record a terminal execution status (done/failed)."""
    s = get_session()
    try:
        q = s.query(HitFestAdminAction).filter_by(id=action_id, status="claimed")
        if attempt is not None:
            q = q.filter_by(attempts=attempt)
        q.update(
            dict(status=status, executed_at=int(time.time()), result=str(result)[:2000]),
            synchronize_session=False)
        s.commit()
    finally:
        s.close()


def requeue(action_id, result="", attempt=None):
    """Re-queue a transiently-failed action, or mark it failed once the bounded
    retry budget is spent. Returns the new status."""
    s = get_session()
    try:
        row = s.get(HitFestAdminAction, action_id)
        if not row:
            return None
        new = "failed" if row.attempts >= row.max_attempts else "queued"
        q = s.query(HitFestAdminAction).filter_by(id=action_id, status="claimed")
        if attempt is not None:
            q = q.filter_by(attempts=attempt)
        q.update(
            dict(status=new, result=str(result)[:2000],
                 executed_at=int(time.time()) if new == "failed" else 0),
            synchronize_session=False)
        s.commit()
        return new
    finally:
        s.close()


def pending(chat_id=None):
    """Queued or claimed actions (for the monitoring view)."""
    s = get_session()
    try:
        q = s.query(HitFestAdminAction).filter(
            HitFestAdminAction.status.in_(("queued", "claimed")))
        if chat_id is not None:
            q = q.filter_by(chat_id=int(chat_id))
        return [_snap(r) for r in q.order_by(HitFestAdminAction.id).all()]
    finally:
        s.close()


def recent(chat_id=None, limit=20):
    """Most-recent actions (audit / execution-status view)."""
    s = get_session()
    try:
        q = s.query(HitFestAdminAction)
        if chat_id is not None:
            q = q.filter_by(chat_id=int(chat_id))
        return [_snap(r) for r in q.order_by(HitFestAdminAction.id.desc()).limit(int(limit)).all()]
    finally:
        s.close()


def _poll_msg(state, params):
    """Resolve which poll message a close_poll action targets — an explicit param
    wins, else the first still-open HitFest poll in the battle state."""
    if params.get("poll_msg"):
        return params["poll_msg"]
    for key in ("prediction_poll", "post_poll", "format_poll"):
        p = state.get(key)
        if p and p.get("msg") and not p.get("closed") and not p.get("skipped"):
            return p["msg"]
    return None


def apply(action):
    """Execute a claimed action's battle-state mutation (DB only) and return
    ``(status, result, side_effects)``:

    - ``status`` is "done" (incl. idempotent no-ops), "failed" (invalidated /
      refused — not retried) or "retry" (transient — the caller re-queues within
      the bounded budget).
    - ``side_effects`` names the Telegram work the handler must perform:
      ``{"stop_poll": msg}``, ``{"unpin": msg}``, ``{"reshow": True}``.

    Revision validation: a state-changing action requested against a specific
    battle revision is marked failed (not retried) when the battle has since moved
    on, rather than being applied blindly. Idempotency is checked first, so an
    action whose end-state already holds succeeds as a no-op.
    """
    name = action["action"]
    params = action.get("params") or {}
    want_rev = action.get("revision", -1)
    b = S.load(battle_id=action["battle_id"])
    if not b:
        return "failed", "battle not found", {}
    state, status = b["state"], b["status"]
    fx = {}

    def rev_ok():
        return want_rev == -1 or want_rev == b["revision"]

    if name == "rebuild":
        # Re-render the canonical message from current state (idempotent).
        S.message_ids(b, rendered_revision=-1)
        return "done", "queued re-render", {"reshow": True}

    if name == "close_poll":
        msg = _poll_msg(state, params)
        if not msg:
            return "done", "no open poll", {}
        if not rev_ok():
            return "failed", "stale poll action", {}
        if not any((state.get(k) or {}).get("msg") == msg and not state[k].get("closed")
                   for k in ("prediction_poll", "post_poll", "format_poll")):
            return "done", "no matching open poll", {}
        return "done", f"closing poll {msg}", {"stop_poll": msg}

    if name == "cancel":
        if status in E.TERMINAL:
            fx = {"unpin": (state.get("pin") or {}).get("msg")} if (state.get("pin") or {}).get("pinned") else {}
            return "done", f"already {status}", fx
        if not rev_ok():
            return "failed", f"stale: battle now rev {b['revision']}", {}
        ok = S.save(b, "cancelled", 0)
        if not ok:
            return "retry", "save race", {}
        pin = state.get("pin") or {}
        if pin.get("pinned") and not pin.get("cleaned"):
            fx["unpin"] = pin.get("msg")
        return "done", "cancelled", {**fx, "reshow": True}

    if name == "recover":
        if status in ("recovery", "active"):
            return "done", f"already {status}", {}
        if status in E.TERMINAL:
            return "failed", f"battle already {status}", {}
        if status != "interrupted":
            return "failed", f"not interrupted (is {status})", {}
        if not rev_ok():
            return "failed", f"stale: battle now rev {b['revision']}", {}
        ok = S.transition(b, "recovery", 0)
        if not ok:
            return "retry", "transition race", {}
        return "done", "routed to recovery", {"reshow": True}

    if name == "reconcile_lock":
        if b["state"] is None:
            return "failed", "no state", {}
        released = S.release_slot(action["battle_id"])
        if released:
            return "done", "slot clear", {}
        return "failed", "refused: battle is live", {}

    return "failed", f"unknown action {name}", {}
