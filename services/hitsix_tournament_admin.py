"""Durable website command queue; bot is exclusive Telegram executor.

A claim is never blindly retried after a crash. An uncertain receipt requires
an operator to inspect current event state, then issue a fresh revision-bound
request. This avoids creating a second event or applying a stale mutation.
"""
import json
import time
from database import get_session
from models_hitsix import HitSixTournamentAction as Action
from services import hitsix_tournament as E

ACTIONS=frozenset(("create","start","cancel","pause","resume","schedule","extend",
                   "rename","remove","move","order","rules","refresh","pick","invite","revoke_invite","plan_fixture","unplan_fixture"))


def enqueue(chat,event_id,revision,action,params):
    if action not in ACTIONS or chat>=0 or (action!="create" and (event_id is None or revision is None)):
        raise E.RuleError("Invalid website request")
    with get_session() as db:
        row=Action(chat_id=chat,event_id=event_id,expected_revision=revision,
                   action=action,params_json=json.dumps(params),status="queued",
                   created_at=int(time.time()))
        db.add(row)
        db.commit()
        return row.id


def claim():
    now=int(time.time())
    with get_session() as db:
        db.query(Action).filter(Action.status=="claimed",Action.claimed_at<now-900).update(
            dict(status="uncertain",result="Worker interrupted; inspect event before retrying"),
            synchronize_session=False)
        db.commit()
        row=db.query(Action).filter_by(status="queued").order_by(Action.id).first()
        if row is None:
            return None
        aid=row.id
        count=db.query(Action).filter_by(id=aid,status="queued").update(
            dict(status="claimed",claimed_at=now),synchronize_session=False)
        db.commit()
        if count!=1:
            return None
        row=db.get(Action,aid)
        return dict(id=aid,chat=row.chat_id,event_id=row.event_id,revision=row.expected_revision,
                    action=row.action,params=json.loads(row.params_json))


def finish(aid,status,result,event_id=None):
    if status not in ("done","failed","uncertain"):
        raise ValueError("Invalid receipt status")
    with get_session() as db:
        values=dict(status=status,result=str(result)[:1000])
        if event_id is not None:
            values["event_id"]=event_id
        db.query(Action).filter_by(id=aid,status="claimed").update(values,synchronize_session=False)
        db.commit()
