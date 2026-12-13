"""HitFest 2.0 — migration & backward compatibility (Topic 44).

HitFest shipped a *preview* before 2.0. The preview modelled each manager as a
single-aggregate batter (no per-batsman ``innings``) and ran a THREE-wicket round;
2.0 uses a three-batsman innings with strike rotation and a TWO-wicket round. The
two models are structurally incompatible: a preview battle cannot be "continued"
under the 2.0 engine without reinterpreting its ruleset, which the contract
forbids ("Never reinterpret a historical three-wicket battle as a two-wicket
Super Over").

The persistent discriminator is the schema version pinned in ``state_json``:

  * ``v`` missing or ``v < 2``  → a LEGACY (preview) record.
  * ``v >= 2``                  → a HitFest 2.0 record (``create`` sets v=2,
                                  ``engine.start`` sets v=SCHEMA_VERSION and pins
                                  an explicit ``wicket_limit``/``legal_balls``).

Policy (all honoured here and by the sweeper):

  * **Completed legacy battles are preserved untouched.** Their ``state_json`` is
    never rewritten. Their MANAGER totals are imported from committed evidence —
    only the trustworthy aggregates (credited runs, sixes/fours/nines,
    boundaries, wins, podiums, best over). Delivery/round-derived ADVANCED stats
    (raw batting runs, strike rate, boundary %) are marked UNAVAILABLE for them
    (``has_rounds = 0`` on the fact row), never estimated. Missing shots, player
    identities and deliveries are never invented.
  * **In-flight legacy battles are safely cancelled**, never driven under 2.0
    rules. The sweeper does this autonomously (``handlers.hitfest._sweep_one``);
    this module exposes the same policy as an explicit, dry-runnable operation for
    an operator and for the admin dashboard, with a recovery-event audit row per
    cancellation.
  * **Classic / Street / experimental (modified) records are distinguished** by
    the fact table's existing ``mode`` and ``modified`` columns — this module
    reports the split so an operator can verify it.

This module only READS committed evidence and, for the cancel path, performs the
same safe terminal transition the lifecycle already allows. It writes no battle
state and fabricates nothing.
"""
import logging

from database import get_session
from models_hitfest import HitFestBattle, HitFestManagerStat
from services import hitfest_engine as E
from services import hitfest_service as S
from services import hitfest_recovery as RECV

logger = logging.getLogger(__name__)

# Statuses that mean a battle is still in live play (not a terminal record and not
# the async reward/award tail). A legacy battle in one of these is cancellable;
# a completed legacy record (terminal) is preserved.
_LIVE_PLAY = (
    "setup", "registration", "reg_closed", "allocation", "ready_check",
    "prediction", "batting_order", "active", "round_done",
    "interrupted", "recovery",
)


def is_legacy(state):
    """True when a battle's committed state predates HitFest 2.0 (schema v<2)."""
    try:
        return int((state or {}).get("v", 1) or 1) < 2
    except (TypeError, ValueError):
        return True            # unparseable version → treat as legacy, never drive


def legacy_inflight(chat=None):
    """Snapshots of LEGACY (v<2) battles still in live play. These are the records
    the migration must cancel (they cannot run under 2.0 rules). ``chat`` narrows
    to one group; omitted scans all. Read-only."""
    s = get_session()
    try:
        q = s.query(HitFestBattle).filter(HitFestBattle.status.in_(_LIVE_PLAY))
        if chat is not None:
            q = q.filter(HitFestBattle.chat_id == chat)
        out = []
        for row in q.all():
            snap = S.snapshot(row)
            if is_legacy(snap["state"]):
                out.append(snap)
        return out
    finally:
        s.close()


def cancel_legacy_inflight(chat=None, *, dry_run=False):
    """Safely cancel every in-flight legacy battle (never reinterpreting its
    ruleset), recording a recovery-event audit row for each. With ``dry_run`` the
    candidates are only listed, nothing is changed.

    Returns a report dict::

        {"dry_run": bool, "candidates": [ids], "cancelled": [ids],
         "failed": [ids]}
    """
    candidates = legacy_inflight(chat)
    report = {"dry_run": bool(dry_run),
              "candidates": [b["id"] for b in candidates],
              "cancelled": [], "failed": [], "audit_failed": []}
    if dry_run:
        return report
    for b in candidates:
        try:
            if S.save(b, "cancelled", 0):
                event = RECV.record("cancelled_stale", b,
                            f"legacy pre-2.0 ruleset migration "
                            f"(v={b['state'].get('v')}, {b['status']})")
                if event is None:
                    report["audit_failed"].append(b["id"])
                report["cancelled"].append(b["id"])
            else:
                report["failed"].append(b["id"])          # lost a revision race
        except Exception:
            logger.exception("hitfest_migration: cancel failed for battle %s", b["id"])
            report["failed"].append(b["id"])
    return report


def import_completed(chat):
    """Import trustworthy manager totals for every completed battle in a chat into
    the fact table (idempotent). Reuses ``hitfest_service.backfill`` — the same
    materialiser used going forward — so legacy completed records contribute their
    aggregate totals while their advanced (delivery-derived) stats stay marked
    unavailable (``has_rounds = 0``). Returns the number of fact rows written."""
    return S.backfill(chat)


def classify(chat=None):
    """Distinguish Classic / Street / experimental (modified) completed records in
    the fact table. ``chat`` narrows to one group; omitted counts all. Read-only.

    Returns a report dict::

        {"classic": n, "street": n, "modified": n, "legacy": n, "total": n}

    where ``modified`` counts experimental power-card rows (``modified = 1``),
    ``classic``/``street`` split the STANDARD rows by ``mode``, and ``legacy``
    counts standard rows that carry no ball evidence (``has_rounds = 0``)."""
    s = get_session()
    try:
        from sqlalchemy import func
        M = HitFestManagerStat
        q = s.query(M.mode, M.modified, M.has_rounds, func.count().label("n"))
        if chat is not None:
            q = q.filter(M.chat_id == chat)
        q = q.group_by(M.mode, M.modified, M.has_rounds)
        rep = {"classic": 0, "street": 0, "modified": 0, "legacy": 0, "total": 0}
        for mode, modified, has_rounds, n in q.all():
            n = int(n)
            rep["total"] += n
            if int(modified or 0):
                rep["modified"] += n
                continue
            if not int(has_rounds or 0):
                rep["legacy"] += n
            if (mode or "") == "street":
                rep["street"] += n
            else:
                rep["classic"] += n
        return rep
    finally:
        s.close()


def report(chat=None):
    """A read-only migration overview for an operator / the admin dashboard: the
    in-flight legacy battles that WOULD be cancelled, and the Classic/Street/
    experimental/legacy split of imported records. Changes nothing."""
    return {"legacy_inflight": [b["id"] for b in legacy_inflight(chat)],
            "records": classify(chat)}
