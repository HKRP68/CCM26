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


def create(chat, owner):
    s = get_session()
    try:
        row = HitFestBattle(chat_id=chat, active_slot=chat, status="setup", revision=0,
                            deadline=int(time.time())+60,
                            state_json=json.dumps(dict(owner=owner, players=[])))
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
        values = dict(status=status, revision=b["revision"]+1, deadline=deadline,
                      state_json=json.dumps(b["state"]))
        if status in ("completed", "cancelled"):
            values["active_slot"] = None
        count = s.query(HitFestBattle).filter_by(id=b["id"], revision=b["revision"]).update(values, synchronize_session=False)
        s.commit()
        return bool(count)
    finally:
        s.close()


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
        from sqlalchemy import or_
        return [r[0] for r in s.query(HitFestBattle.id).filter(or_(
            HitFestBattle.active_slot.isnot(None),
            HitFestBattle.rendered_revision < HitFestBattle.revision,
            HitFestBattle.status == "rewarding")).all()]
    finally:
        s.close()


def history(chat):
    s = get_session()
    try:
        return [snapshot(r) for r in s.query(HitFestBattle).filter_by(chat_id=chat,status="completed").order_by(HitFestBattle.id.desc()).all()]
    finally:
        s.close()


def advance(b, now):
    if E.finish_turn(b["state"]):
        return save(b, "active", now + E.TURN_SECONDS)
    return save(b, "rewarding", 0)


def award(b):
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
    return save(b, "completed", 0)
