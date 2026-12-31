"""Challenge a friend: the same ten overs against the same side, whoever does better.

Neither has to be online with the other. The first to finish sees only their own
score; the other captain is told that they have played, never how. There are no coins
in it, so a second account has nothing to win.
"""
from datetime import timedelta
import secrets

from sqlalchemy import func, or_, select, update

from models import User
from models_world_tour import WorldTourDuel as Duel
from services.world_tour import game as G, store as S, teams as T
from services.world_tour.game import RuleError

OVERS, DAYS, OPEN_LIMIT, SHOWN = 10, 7, 5, 8


def lent_side(foe):
    """The side both captains are given, moved to the level of the other one."""
    return T.BY_ID["t20-ind24" if foe.id != "t20-ind24" else "t20-aus21"]


def _judge(db, d):
    """Close a duel both have finished, or one whose week is over."""
    if d.status != "open":
        return d
    late = S._utc() > d.at + timedelta(days=DAYS)
    h, g = d.host_metric, d.guest_metric
    if h is not None and g is not None:
        d.status, d.winner_id = ("tied", None) if h == g else (
            "won", d.host_id if h > g else d.guest_id)
    elif late and d.guest_id and (h is not None or g is not None):
        d.status, d.winner_id = "won", d.host_id if h is not None else d.guest_id
    elif late:
        d.status = "over"
    db.flush()
    return d


def _get(db, token):
    d = db.scalar(select(Duel).where(Duel.token == token))
    if d is None:
        raise RuleError("This challenge does not exist any more.")
    return _judge(db, d)


def _role(d, u):
    role = "host" if d.host_id == u.id else "guest" if d.guest_id == u.id else None
    if role is None:
        raise RuleError("This challenge is between two other captains.")
    return role


def view(db, d, u):
    """One duel as ``u`` may see it."""
    me = _role(d, u)
    them = "guest" if me == "host" else "host"
    other = getattr(d, f"{them}_id")
    done = d.status != "open"
    side = lambda who: dict(
        played=getattr(d, f"{who}_metric") is not None, started=getattr(d, f"{who}_started"),
        detail=getattr(d, f"{who}_detail") if done or who == me else None)
    return dict(
        token=d.token, stage=d.stage, lent=d.lent, status=d.status, host=me == "host",
        won=d.winner_id == u.id, me=side(me), them=side(them),
        me_name=S.label(u), them_name=S.label(db.get(User, other)) if other else None,
        days=max(0, (d.at + timedelta(days=DAYS) - S._utc()).days))


def show(db, tg, token):
    return view(db, _get(db, token), S.user(db, tg))


def make(db, tg, stage_id, lent):
    u, stage = S.user(db, tg), T.BY_ID.get(stage_id)
    if stage is None or stage.fmt != "t20":
        raise RuleError("Pick a side of the T20 tour.")
    waiting = [_judge(db, d) for d in db.scalars(select(Duel).where(
        Duel.host_id == u.id, Duel.guest_id.is_(None), Duel.status == "open"))]
    if sum(d.status == "open" for d in waiting) >= OPEN_LIMIT:
        raise RuleError(f"You have {OPEN_LIMIT} challenges nobody has taken yet. Send one of those first.")
    if not lent:
        S.my_xi(db, u.id)               # say it now, not after a friend has accepted
    d = Duel(token=secrets.token_hex(6), stage=stage.id, lent=bool(lent), host_id=u.id, at=S._utc(),
             status="open", host_started=False, guest_started=False)
    db.add(d)
    db.flush()
    return view(db, d, u)


def accept(db, tg, token):
    """``(the duel for the guest, the host's Telegram id or None)``."""
    u, d = S.user(db, tg), _get(db, token)
    if u.id in (d.host_id, d.guest_id):
        return view(db, d, u), None
    if d.status != "open":
        raise RuleError("This challenge is over.")
    if db.execute(update(Duel).where(Duel.id == d.id, Duel.guest_id.is_(None))
                  .values(guest_id=u.id, at=S._utc(), revision=Duel.revision + 1)).rowcount != 1:
        raise RuleError("Another captain has already taken this challenge.")
    db.refresh(d)
    return view(db, d, u), reachable(db, d.host_id)


def reachable(db, uid):
    u = db.get(User, uid)
    ok = u and u.telegram_id > 0 and not u.dm_blocked and u.notifications_enabled is not False
    return u.telegram_id if ok else None


def start(db, tg, token):
    u, d = S.user(db, tg), _get(db, token)
    me, row = _role(d, u), S._saved(db, u.id, "duel")
    if row is not None and row.status == "live":
        saved = S._view(row)
        old = db.scalar(select(Duel).where(Duel.token == saved["game"]["duel"]))
        if old is not None and _judge(db, old).status == "open":
            return saved                # one at a time: back to the one in progress
    if d.status != "open":
        raise RuleError("This challenge is over.")
    if getattr(d, f"{me}_started"):
        raise RuleError("You have played your ten overs.")
    foe = T.BY_ID[d.stage]
    if d.lent:
        lent = lent_side(foe)
        name, xi = lent.name, T.build_xi(lent, base_id=800_000, target=foe.level)
    else:
        name, xi = u.team_name or S.label(u), S.my_xi(db, u.id)
    setattr(d, f"{me}_started", True)   # one attempt, used before the first ball
    g = G.new_short("duel", name, xi, foe, T.build_xi(foe), OVERS, f"duel-{d.token}")
    g.update(duel=d.token, lent=d.lent)
    return S._put(db, u.id, "duel", g)


def settle(db, u, g):
    """Write a finished attempt down. Returns what the result card and the handler need."""
    d = db.scalar(select(Duel).where(Duel.token == g["duel"]))
    if d is None:                       # the other account was reset in the meantime
        gone = dict(played=False, started=False, detail=None)
        return dict(token=g["duel"], status="over", won=False, them_name=None, me=gone, them=gone,
                    tell=None)
    _judge(db, d)
    if d.status == "open":
        me = _role(d, u)
        metric, detail = S.short_score(g)
        setattr(d, f"{me}_metric", metric)
        setattr(d, f"{me}_detail", detail)
        db.flush()
        _judge(db, d)
    out = view(db, d, u)
    other = d.guest_id if d.host_id == u.id else d.host_id
    out["tell"] = reachable(db, other) if other else None
    return out


def mine(db, tg):
    """The latest duels of a captain, their record, and how many wait for them."""
    u = S.user(db, tg)
    both = or_(Duel.host_id == u.id, Duel.guest_id == u.id)
    for d in db.scalars(select(Duel).where(both, Duel.status == "open")):
        _judge(db, d)
    rows = db.scalars(select(Duel).where(both).order_by(
        (Duel.status == "open").desc(), Duel.at.desc(), Duel.id.desc()).limit(SHOWN))
    return dict(record(db, u.id), rows=[view(db, d, u) for d in rows])


def won(db, uid):
    return db.scalar(select(func.count()).select_from(Duel).where(
        or_(Duel.host_id == uid, Duel.guest_id == uid), Duel.status == "won", Duel.winner_id == uid))


def record(db, uid):
    ended = dict(db.execute(select(Duel.status, func.count()).where(
        or_(Duel.host_id == uid, Duel.guest_id == uid)).group_by(Duel.status)).all())
    n = won(db, uid)
    return dict(won=n, tied=ended.get("tied", 0), lost=ended.get("won", 0) - n)


def to_play(db, uid):
    return db.scalar(select(func.count()).select_from(Duel).where(
        Duel.status == "open", Duel.at > S._utc() - timedelta(days=DAYS), or_(
            (Duel.host_id == uid) & Duel.host_metric.is_(None) & Duel.guest_id.isnot(None),
            (Duel.guest_id == uid) & Duel.guest_metric.is_(None))))
