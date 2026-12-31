"""Become the boss: a cup winner's XI plays on without them, and anybody may take it on.

The side is the captain's own cards at their own ratings, on a pitch they choose, and it
makes its choices the way they do (``habits.py``). A challenger brings their own XI and
bats first for ten overs, once a day against each champion. A tie keeps the throne.

The captain of a throne earns no coins from it, because a second account could lose to it
all day. For the same reason a challenger is paid for one win a day.
"""
from datetime import datetime
import json

from sqlalchemy import func, select

from models import User
from models_world_tour import (WorldTourResult as Result, WorldTourSiege as Siege,
                               WorldTourThrone as Throne)
from services.world_tour import game as G, habits as H, rewards as W, store as S, teams as T
from services.world_tour.daily import IST
from services.world_tour.game import RuleError

OVERS, SHOWN = 10, 5
#: The pitches of the tour, each with the ground where it was met first.
HOMES = {}
for _stage in T.STAGES:
    HOMES.setdefault(_stage.pitch, _stage.ground)
PITCHES = tuple(HOMES)
GONE = "This champion XI is not on its throne any more."


def today():
    return datetime.now(IST).date().toordinal()


def level(xi):
    """What the level of a tour side says too: its best six batters and five bowlers."""
    best = lambda key, n: sum(sorted((p[key] for p in xi), reverse=True)[:n]) / n
    return round((best("bat_rating", 6) + best("bowl_rating", 5)) / 2)


def _throne(db, uid, lock=False):
    q = select(Throne).where(Throne.user_id == uid).execution_options(populate_existing=True)
    return db.scalar(q.with_for_update() if lock else q)


def _record(t):
    met = t.defended + t.lost
    return dict(met=met, defended=t.defended, lost=t.lost, streak=t.streak, best=t.best,
                rate=100 * t.defended / met if met else None)


# ── Your own throne ──────────────────────────────────────────────────

def mine(db, tg):
    """The captain's own page."""
    u = S.user(db, tg)
    p, t = S.progress(db, u.id), _throne(db, u.id)
    out = dict(champion=W.titles(p) > 0, habits=p.get("habits") or {}, name=S.label(u), throne=None)
    if t is not None:
        rows = db.execute(select(Siege, *S._WHO).join(User, User.id == Siege.user_id)
                          .where(Siege.owner_id == u.id, Siege.outcome.isnot(None))
                          .order_by(Siege.at.desc(), Siege.id.desc()).limit(SHOWN)).all()
        xi = json.loads(t.xi_json)
        out["throne"] = dict(_record(t), active=t.active, pitch=t.pitch, xi=xi, level=level(xi),
                             last=[(S.label(r), r[0].outcome, r[0].detail) for r in rows])
    return out


def put(db, tg, pitch):
    """Put today's XI on the throne, or change the XI and the pitch. The record stays."""
    u = S.user(db, tg)
    if pitch not in HOMES:
        raise RuleError("Pick one of the pitches on the card.")
    if not W.titles(S.progress(db, u.id)):
        raise RuleError("Win a World Tour cup first. Then your XI becomes a champion XI.")
    xi, t = S.my_xi(db, u.id), _throne(db, u.id, lock=True)
    if t is None:
        t = Throne(user_id=u.id, defended=0, lost=0, streak=0, best=0, told=0)
        db.add(t)
    t.at, t.active, t.pitch, t.xi_json = S._utc(), True, pitch, json.dumps(xi)
    db.flush()


def leave(db, tg):
    t = _throne(db, S.user(db, tg).id, lock=True)
    if t is not None:
        t.active = False
        db.flush()


# ── The others ───────────────────────────────────────────────────────

def board(db, page=0):
    """A page of champions, and one more row when there is a next page."""
    rows = db.execute(select(Throne, *S._WHO).join(User, User.id == Throne.user_id)
                      .where(Throne.active.is_(True), *S._REAL)
                      .order_by(Throne.streak.desc(), Throne.defended.desc(), Throne.lost.asc(),
                                Throne.at.asc(), Throne.user_id.asc())
                      .offset(page * S.PAGE).limit(S.PAGE + 1)).all()
    return [dict(_record(r[0]), uid=r[0].user_id, name=S.label(r)) for r in rows]


def _open(db, owner):
    """``(captain, throne)`` of a champion that can be challenged."""
    row = db.execute(select(User, Throne).join(Throne, Throne.user_id == User.id)
                     .where(User.id == owner, Throne.active.is_(True), *S._REAL)).first()
    if row is None:
        raise RuleError(GONE)
    return row


def waiting(db, tg):
    """Whether this captain has a match against a champion to finish, even one who has left."""
    row = S._saved(db, S.user(db, tg).id, "throne")
    return row is not None and row.status == "live"


def show(db, tg, owner):
    u = S.user(db, tg)
    o, t = _open(db, owner)
    xi = json.loads(t.xi_json)
    tried = db.scalar(select(Siege).where(Siege.owner_id == owner, Siege.user_id == u.id, Siege.day == today()))
    row = S._saved(db, u.id, "throne")
    live = json.loads(row.state_json).get("owner") if row is not None and row.status == "live" else None
    return dict(_record(t), uid=owner, name=S.label(o), own=owner == u.id, pitch=t.pitch, xi=xi, level=level(xi),
                habits=S.progress(db, owner).get("habits") or {}, live=live,
                paid=(S.progress(db, u.id).get("champions") or {}).get("paid") == S._today(),
                tried=None if tried is None else tried.outcome or "playing")


def start(db, tg, owner):
    u = S.user(db, tg)
    row = S._saved(db, u.id, "throne")
    if row is not None and row.status == "live":
        return S._view(row)             # one at a time: back to the one in progress
    o, t = _open(db, owner)
    if o.id == u.id:
        raise RuleError("This is your own champion XI. Others have to beat it.")
    day = today()
    if db.scalar(select(Siege.id).where(Siege.owner_id == owner, Siege.user_id == u.id, Siege.day == day)):
        raise RuleError("You have faced this champion today. Come back tomorrow, or pick another one.")
    xi, style = S.my_xi(db, u.id), S.progress(db, owner).get("habits") or {}
    siege = Siege(owner_id=owner, user_id=u.id, day=day, at=S._utc())
    db.add(siege)                       # used before the first ball, like the daily
    db.flush()
    foe = T.Stage("throne", "t20", S.label(o), "XI", 0, t.pitch, HOMES[t.pitch], H.persona(style), "hard", "", (), ())
    theirs = [dict(p, roster_id=900_000 + i) for i, p in enumerate(json.loads(t.xi_json))]
    g = G.new_short("throne", u.team_name or S.label(u), xi, foe, theirs, OVERS, f"throne-{owner}-{t.pitch}")
    g.update(owner=owner, siege=siege.id, habits=style)
    return S._put(db, u.id, "throne", g)


def close(db, u, g, outcome, detail):
    """Write an attempt into the record of the throne. Returns what the result card needs."""
    from services.world_tour import duels
    siege, t = db.get(Siege, g["siege"]), _throne(db, g["owner"], lock=True)
    out = dict(owner=g["owner"], name=g["names"][1], streak=0, tell=None)
    if t is None or siege is None or (siege.owner_id, siege.user_id) != (g["owner"], u.id):
        # That account was reset in the meantime, and the number may belong to somebody else now.
        return out
    siege.outcome, siege.detail, siege.at = outcome, detail[:120], S._utc()
    if outcome != "won":
        t.defended += 1
        t.streak += 1
        t.best = max(t.best, t.streak)
        out["streak"] = t.streak
    else:
        theirs = _throne(db, u.id)
        out.update(ended=t.streak, back=u.id if theirs is not None and theirs.active else None)
        t.streak = 0
        t.lost += 1
        if t.told != today():           # one message a day, however busy the throne is
            out["tell"] = duels.reachable(db, g["owner"]) if t.active else None
            t.told = today() if out["tell"] else t.told
    db.flush()
    return out


def settle(db, u, p, g):
    outcome, prize = g["result"]["outcome"], W.prize()
    detail = S.short_score(g)[1]
    if outcome == "won":
        mine = p.setdefault("champions", {"ids": [], "paid": None})
        if g["owner"] not in mine["ids"]:
            mine["ids"] = (mine["ids"] + [g["owner"]])[-200:]
        if mine["paid"] != S._today():
            mine["paid"] = S._today()
            W.add(prize, "A champion XI is beaten", W.CHAMPION_WIN)
    prize["throne"] = close(db, u, g, outcome, detail)
    row = Result(user_id=u.id, fmt="throne", detail=f"{g['names'][1]}: {detail}"[:120])
    db.add(row)
    S._close(row, g, prize)
    return prize


def give_up(db, u, g):
    """Leaving is a defeat, so a throne can not be robbed of a defence."""
    close(db, u, g, "lost", "Gave up")
    db.add(Result(user_id=u.id, at=S._utc(), fmt="throne", outcome="lost",
                  detail=f"{g['names'][1]}: gave up"[:120]))


def unbeaten(db, uid):
    """The longest run of a captain's own throne, for the badge."""
    return db.scalar(select(func.max(Throne.best)).where(Throne.user_id == uid)) or 0
