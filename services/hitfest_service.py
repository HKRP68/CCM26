"""Durable optimistic transitions; no network I/O inside database transactions."""
import json
import time
from sqlalchemy.exc import IntegrityError
from database import get_session
from models_hitfest import HitFestBattle
from services import hitfest_engine as E


def snapshot(row):
    return dict(id=row.id, chat=row.chat_id, status=row.status, revision=row.revision,
                deadline=row.deadline, state=json.loads(row.state_json), score=row.score_message,
                control=row.control_message, rendered=row.rendered_revision)


def load(battle_id=None, chat=None):
    s = get_session()
    try:
        row = s.get(HitFestBattle, battle_id) if battle_id is not None else s.query(HitFestBattle).filter_by(active_slot=chat).first()
        return snapshot(row) if row else None
    finally:
        s.close()


def create(chat, owner, creator=None):
    s = get_session()
    try:
        # Auto-enrol the creator as the first participant so the host holds the
        # global match-protection claim from the moment the lobby exists.
        players = [creator] if creator else []
        row = HitFestBattle(chat_id=chat, active_slot=chat, status="setup", revision=0,
                            deadline=int(time.time())+60,
                            state_json=json.dumps(dict(owner=owner, players=players, v=2)))
        s.add(row)
        s.commit()
        return snapshot(row)
    except IntegrityError:
        s.rollback()
        return None
    finally:
        s.close()


def save(b, status=None, deadline=None):
    s = get_session()
    try:
        status = status or b["status"]
        deadline = b["deadline"] if deadline is None else deadline
        # Topic 17: when a battle first enters a terminal status while its
        # canonical message is still pinned, schedule the pin cleanup by reusing
        # the deadline column (no schema change). Completed battles keep the
        # result pinned for the configured retain window; a cancelled/expired
        # lobby is unpinned promptly. ``due()`` keeps terminal+deadline>0 battles
        # sweepable; the handler's async sweep does the targeted unpin.
        pin = (b["state"] or {}).get("pin")
        if (status in E.TERMINAL and pin and pin.get("pinned")
                and not pin.get("cleaned") and not pin.get("cleanup_at")):
            now = int(time.time())
            retain = 0 if status in ("cancelled", "expired") else int(pin.get("retain") or 0)
            pin["cleanup_at"] = now + retain
            deadline = pin["cleanup_at"] if retain > 0 else now + 1
        values = dict(status=status, revision=b["revision"]+1, deadline=deadline,
                      state_json=json.dumps(b["state"]))
        # Free the one-live-battle-per-group slot (which gates global match
        # protection) once competitive play is over, so normal CMU / Community
        # Arena can resume while the async reward/award tail still runs by id.
        if status in E.COMPETITIVE_DONE or status in ("cancelled", "expired"):
            values["active_slot"] = None
        count = s.query(HitFestBattle).filter_by(id=b["id"], revision=b["revision"]).update(values, synchronize_session=False)
        s.commit()
        return bool(count)
    finally:
        s.close()


def transition(b, to, deadline=None):
    """Validated, persistent, idempotent lifecycle move. Rejects undeclared
    transitions (returns False without writing); an idempotent self-stay and any
    declared move go through the optimistic revision lock in ``save``."""
    if not E.can_transition(b["status"], to):
        return False
    return save(b, to, deadline)


def message_ids(b, **values):
    s = get_session()
    try:
        count = s.query(HitFestBattle).filter_by(id=b["id"], revision=b["revision"]).update(values, synchronize_session=False)
        s.commit()
        return bool(count)
    finally:
        s.close()


def due():
    s = get_session()
    try:
        from sqlalchemy import or_, and_
        # The async reward/award tail (results → rewarding → awards) must keep
        # being swept after the slot is freed, so match on those statuses too.
        # A terminal battle with a scheduled pin cleanup (deadline > 0, Topic 17)
        # also stays sweepable until its pin is retired.
        return [r[0] for r in s.query(HitFestBattle.id).filter(or_(
            HitFestBattle.active_slot.isnot(None),
            HitFestBattle.rendered_revision < HitFestBattle.revision,
            HitFestBattle.status.in_(E.ASYNC_TAIL),
            and_(HitFestBattle.status.in_(E.TERMINAL),
                 HitFestBattle.deadline > 0))).all()]
    finally:
        s.close()


def _career_context(chat):
    """HitFest-career tallies from completed battles in this chat: per-manager
    cumulative sixes and personal-best total (keyed by str(tg) for JSON), plus
    the all-time best total. Pure read; isolated to HitFest records."""
    sixes, best, record = {}, {}, 0
    for hb in history(chat):
        for _, p in E.standings(hb["state"]):
            tg = str(p["tg"])
            sixes[tg] = sixes.get(tg, 0) + int(p.get("sixes") or 0)
            tot = E.total(p)
            best[tg] = max(best.get(tg, 0), tot)
            record = max(record, tot)
    return dict(sixes=sixes, best=best, record=record)


def history(chat):
    s = get_session()
    try:
        return [snapshot(r) for r in s.query(HitFestBattle).filter_by(chat_id=chat,status="completed").order_by(HitFestBattle.id.desc()).all()]
    finally:
        s.close()


def begin(b, now):
    """Close registration and enter the lifecycle (REGISTRATION → REGISTRATION
    CLOSED). The sweeper then drives allocation, ready check, prediction and
    batting order before live play."""
    return transition(b, "reg_closed", now)


def advance(b, now):
    """One live turn resolved. Stay in LIVE BATTLE while turns remain; otherwise
    reach competitive completion (FINAL RESULTS), which frees the global slot."""
    if E.finish_turn(b["state"]):
        return save(b, "active", 0)
    return transition(b, "results", 0)


def next_phase(b, now):
    """Advance one lifecycle phase. Each step does the minimal safe work and
    records it in state; richer behaviour arrives with each phase's own topic.
    Returns True when the phase moved on."""
    st, state = b["status"], b["state"]
    if st == "reg_closed":
        return transition(b, "allocation", now)
    if st == "allocation":
        E.allocate(state, seed=b["id"])            # real 92+ players only
        if E.alloc_blocked(state):
            # Elite pool can't supply a valid trio-per-manager + bowlers — report
            # the configuration problem and stop, never run below-92 players.
            state["blocked_reason"] = E.shortfall_report(state)
            return transition(b, "cancelled", 0)
        return transition(b, "ready_check", now + E.PHASE_SECONDS["ready_check"])
    if st == "ready_check":
        state["ready"] = True                      # PLACEHOLDER (ready-check topic)
        return transition(b, "prediction", now + E.PHASE_SECONDS["prediction"])
    if st == "prediction":
        state["prediction_closed"] = True          # close voting before play
        return transition(b, "batting_order", now)
    if st == "batting_order":
        E.set_batting_order(state)
        E.freeze(state)                            # freeze participants + ruleset
        # Topic 22: snapshot HitFest-career tallies (per-manager sixes/best + the
        # all-time best total) ONCE, before play, for the live-intelligence lines.
        # HitFest history only — HitFest stays isolated from CMU career data.
        state["career"] = _career_context(b["chat"])
        E.start(state, now)
        return transition(b, "active", 0)
    if st == "results":
        return transition(b, "rewarding", 0)
    if st == "rewarding":
        if not award(b):
            return False
        return transition(b, "awards", 0)
    if st == "awards":
        E.community_awards(state)
        return transition(b, "completed", 0)
    return False


def award(b):
    """Idempotent CXP distribution. Credits each eligible manager once via the
    ledger event key and records the credited amounts in state; does not write
    the battle row itself, so a retry after a revision conflict re-credits
    nothing (the ledger dedupes) and the caller persists the state."""
    from services.community_xp_service import award_xp
    from models import CommunityXPLedger
    rewards = {}
    for user, amount in E.reward_plan(b["state"]).items():
        key = f'hitfest:{b["id"]}:{user}'
        result = award_xp(user, "hitfest", amount, key, chat_id=b["chat"], activity_daily_limit=5)
        if result.get("duplicate"):
            s = get_session()
            try:
                entry = s.query(CommunityXPLedger).filter_by(event_key=key).first()
                rewards[str(user)] = entry.delta if entry else 0
            finally:
                s.close()
        elif result.get("reason") in ("error", "exception"):
            return False
        else:
            rewards[str(user)] = result["credited"]
    b["state"]["rewards"] = rewards
    return True
