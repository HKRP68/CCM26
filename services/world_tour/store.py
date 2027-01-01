"""World Tour progress and saved matches.

A move is three steps: read the match, play it with no database open, save it only
if nobody saved in between. The coins of a finished match are paid in the same
transaction that closes it, so they are paid once or not at all.
"""
from datetime import datetime, timezone
import json
import logging

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from database import get_session
from models import Pack, User
from models_world_tour import (WorldTourCaptain as Captain, WorldTourGame as Game,
                               WorldTourReminder as Reminder, WorldTourResult as Result)
from services.world_tour import badges, boss, daily, game as G, habits, heritage, moments, rewards as W, teams as T
from services.world_tour.game import RuleError

logger = logging.getLogger(__name__)
SLOTS = ("t20", "odi", "test", "daily", "moment", "boss", "duel", "throne", "heritage")
PAGE = 10


class Moved(RuleError):
    """The button is older than the match."""


def run(fn, *args):
    """One short transaction, on a worker thread. Show nothing before it commits."""
    try:
        with get_session() as db, db.begin():
            return fn(db, *args)
    except (StaleDataError, IntegrityError) as exc:
        raise Moved("That was already played. Here is your match now.") from exc


def _utc():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _today():
    return datetime.now(daily.IST).date().isoformat()


def user(db, tg):
    row = db.scalar(select(User).where(User.telegram_id == tg, User.is_banned.is_(False),
                                       User.needs_debut.isnot(True)))
    if row is None:
        raise RuleError("Send /debut first to get your squad. Then the tour can start.")
    return row


def label(row):
    """How a captain is called on a board."""
    name = row.team_name or row.first_name or row.username or "Captain"
    return " ".join(name.split())[:28] or "Captain"


def progress(db, uid):
    row = db.get(Captain, uid)
    return json.loads(row.progress_json) if row else W.blank()


# ════════════════════════════════════════════════════════════════════
# Matches
# ════════════════════════════════════════════════════════════════════

def _saved(db, uid, slot):
    return db.scalar(select(Game).where(Game.user_id == uid, Game.slot == slot))


def _view(row, g=None):
    return dict(slot=row.slot, revision=row.revision, status=row.status, uid=row.user_id,
                game=g or json.loads(row.state_json))


def _put(db, uid, slot, g):
    row = _saved(db, uid, slot)
    if row is None:
        row = Game(user_id=uid, slot=slot)
        db.add(row)
    row.status, row.state_json, row.changed_at = "live", json.dumps(g), _utc()
    db.flush()
    return _view(row, g)


def resume(db, tg, slot):
    row = _saved(db, user(db, tg).id, slot)
    if row is None:
        raise RuleError("No saved match here. Pick a side on the ladder.")
    return _view(row)


def my_xi(db, uid):
    """The captain's own eleven, in the order /xi has it, ready for the engine."""
    from handlers.letsplay import _xi_bench_for_side, _xi_to_engine
    pairs, _bench, errors = _xi_bench_for_side(db, uid)
    if not pairs:
        raise RuleError("Your XI can't play yet: " + "; ".join(errors)[:140] + ". Fix it in /xi.")
    return _xi_to_engine(db, pairs)


def start(db, tg, stage_id, level):
    stage = T.BY_ID.get(stage_id)
    u = user(db, tg)
    if stage is None or not W.stage_open(progress(db, u.id), stage, level):
        raise RuleError("Beat the side before this one first.")
    row = _saved(db, u.id, stage.fmt)
    if row is not None and row.status == "live":
        return _view(row)               # one match a format: back to the one in progress
    return _put(db, u.id, stage.fmt,
                G.new_match(stage, level, u.team_name or label(u), my_xi(db, u.id)))


def start_heritage(db, tg, sid):
    u = user(db, tg)
    if not heritage.is_open(progress(db, u.id), sid):
        raise RuleError("Beat the champions of the season before first.")
    row = _saved(db, u.id, "heritage")
    if row is not None and row.status == "live":
        return _view(row)
    return _put(db, u.id, "heritage",
                G.new_match(heritage.BY_ID[sid].stage, 0, u.team_name or label(u), my_xi(db, u.id)))


def start_daily(db, tg, now=None):
    u, day = user(db, tg), daily.number(now)
    if day < 1:
        raise RuleError("The daily chase has not started yet.")
    row = _saved(db, u.id, "daily")
    mine = db.scalar(select(Result).where(Result.user_id == u.id, Result.day == day))
    if mine is not None:
        if row is None:
            raise RuleError("You have played today's chase.")
        return _view(row)
    # The attempt is used here, before the first ball. Leaving can not buy another.
    db.add(Result(user_id=u.id, at=_utc(), fmt="daily", day=day))
    g = G.new_chase(daily.chase(day), f"tour-{day}")
    g["day"] = day
    return _put(db, u.id, "daily", g)


def start_moment(db, tg, mid):
    u, m = user(db, tg), moments.BY_ID.get(mid)
    if m is None:
        raise RuleError("That moment is not on the list any more.")
    row = _saved(db, u.id, "moment")
    if row is not None and row.status == "live":
        return _view(row)
    return _put(db, u.id, "moment", G.new_moment(m))


def start_boss(db, tg, now=None):
    u, week = user(db, tg), boss.number(now)
    row = _saved(db, u.id, "boss")
    if row is not None and row.status == "live":
        return _view(row)
    line = db.scalar(select(Result).where(Result.user_id == u.id, Result.week == week))
    if line is None:
        line = Result(user_id=u.id, at=_utc(), fmt="boss", stage=boss.of(week).id, week=week, tries=0)
        db.add(line)
    if line.tries >= boss.TRIES:
        raise RuleError(f"You have used all {boss.TRIES} attempts. A new boss comes on Monday.")
    xi = my_xi(db, u.id)
    line.tries += 1                     # used before the first ball, like the daily
    foe = boss.of(week)
    g = G.new_short("boss", u.team_name or label(u), xi, foe, T.build_xi(foe), boss.OVERS,
                    f"boss-{week}")
    g["week"] = week
    return _put(db, u.id, "boss", g)


def act(tg, slot, revision, move):
    """Play one button. Call on a worker thread; it opens its own transactions."""
    view = run(resume, tg, slot)
    if view["revision"] != revision or view["status"] != "live":
        raise Moved("That button is from an earlier moment. Here is your match now.")
    G.play(view["game"], move)
    return run(_save, tg, slot, revision, view["game"])


def give_up(db, tg, slot, revision):
    """Leave a match for good. It counts as a defeat, and nothing is paid."""
    # The match first and a throne after it, as when a match ends: two taps can not block each other.
    row = db.scalar(select(Game).where(Game.user_id == user(db, tg).id, Game.slot == slot).with_for_update())
    if row is None or row.revision != revision or row.status != "live" or slot in ("daily", "duel"):
        raise Moved("That button is from an earlier moment. Here is your match now.")
    g = json.loads(row.state_json)
    left = {k: g.get(k) for k in ("kind", "fmt", "stage", "level", "moment", "week", "owner", "names")}
    if g["kind"] == "throne":
        from services.world_tour import champions
        champions.give_up(db, db.get(User, row.user_id), g)
    if g["kind"] == "tour" and g["phase"] == "live":
        cap = _captain(db, row.user_id)
        cap.played += 1
        db.add(Result(user_id=row.user_id, at=_utc(), fmt=g["fmt"], stage=g["stage"],
                      level=g["level"], outcome="lost", detail="Given up"))
    if g["kind"] == "heritage" and g["phase"] == "live":
        db.add(Result(user_id=row.user_id, at=_utc(), fmt="heritage", stage=g["stage"], outcome="lost",
                      detail="Given up"))
    row.status, row.changed_at = "done", _utc()
    # The row stays, for its revision. The scorecard does not.
    row.state_json = json.dumps(dict(left, phase="left"))
    db.flush()
    return left


def _save(db, tg, slot, revision, g):
    u = user(db, tg)
    row = _saved(db, u.id, slot)
    if row is None or row.revision != revision or row.status != "live":
        raise Moved("That was already played. Here is your match now.")
    if g["phase"] == "done":
        row.status = "done"
        g["reward"] = _settle(db, u, g)
    row.state_json, row.changed_at = json.dumps(g), _utc()
    db.flush()                          # the revision is checked here
    return _view(row, g)


# ════════════════════════════════════════════════════════════════════
# Rewards
# ════════════════════════════════════════════════════════════════════

def _captain(db, uid):
    row = db.get(Captain, uid)
    if row is None:
        row = Captain(user_id=uid, progress_json=json.dumps(W.blank()), stars=0, titles=0,
                      played=0, won=0, crown=False)
        db.add(row)
        db.flush()
    return row


def _settle(db, u, g):
    """Close a finished match: its line, the progress and the coins, in one transaction."""
    from services.economy_transactions import lock_user_for_update
    from services.match_rewards import record_active_day
    from services.world_tour import champions, duels
    # The wallet first: it is the lock that puts two finishing matches in a row.
    u = lock_user_for_update(db, u)
    cap = _captain(db, u.id)
    db.refresh(cap)
    p = json.loads(cap.progress_json)
    seen = G.facts(g)
    prize = _SETTLE[g["kind"]](db, u, cap, p, g, seen)
    g["stars_won"] = G.stars(g)
    habits.learn(p, g)
    prize["badges"] = badges.give(p, badges.earned(p, g, seen, duels.won(db, u.id),
                                                   champions.unbeaten(db, u.id)), _today())
    record_active_day(u)
    if prize["coins"] or prize["gems"]:
        from services.activity_service import log_activity
        u.total_coins = (u.total_coins or 0) + prize["coins"]
        u.total_gems = (u.total_gems or 0) + prize["gems"]
        log_activity(db, u.id, "world_tour", ", ".join(why for why, _ in prize["lines"]),
                     coins_change=prize["coins"], gems_change=prize["gems"])
    _hand_over(db, u, p)
    cap.progress_json = json.dumps(p)
    return prize


def _close(row, g, prize):
    row.at, row.outcome = _utc(), g["result"]["outcome"]
    row.coins = (row.coins or 0) + prize["coins"]


def _settle_tour(db, u, cap, p, g, seen):
    stage, outcome = T.BY_ID[g["stage"]], g["result"]["outcome"]
    prize = W.settle(p, stage, g["level"], outcome, G.stars(g), _today())
    row = Result(user_id=u.id, fmt=g["fmt"], stage=stage.id, level=g["level"],
                 detail=g["result"]["text"][:120], stars=sum(G.stars(g)))
    db.add(row)
    W.keep_book(p, g["fmt"], outcome, seen)
    cap.played += 1
    cap.won += outcome == "won"
    if prize["new_stars"]:
        cap.starred_at = _utc()
    cap.stars, cap.titles = W.star_count(p), W.titles(p)
    cap.crown = cap.crown or prize["crown"]
    for key, fact in (("top_name", "top_name"), ("top_runs", "top_runs"),
                      ("top_balls", "top_balls"), ("best_name", "best_name"),
                      ("best_wickets", "top_wickets"), ("best_runs", "best_runs")):
        setattr(row, key, seen[fact])
    _close(row, g, prize)
    return prize


def _settle_daily(db, u, cap, p, g, seen):
    row = db.scalar(select(Result).where(Result.user_id == u.id, Result.day == g["day"]))
    chase, won, prize = g["chase"], g["result"]["outcome"] == "won", W.prize()
    W.add(prize, "Chase won" if won else "Chase played", W.DAILY_WIN if won else W.DAILY_PLAY)
    W.keep_streak(p, g["day"], prize)
    spare, left = chase["overs"] * 6 - seen["balls"], chase["wickets"] - seen["wickets_lost"]
    # Winners by balls to spare, then wickets in hand. The others by runs.
    row.metric = 10_000 + 10 * spare + left if won else seen["mine"]
    row.detail = (f"Won with {spare} ball{'s' * (spare != 1)} left" if won
                  else f"{seen['mine']}/{seen['wickets_lost']}, chasing {chase['target']}")
    row.top_name, row.top_runs, row.top_balls = (seen["top_name"], seen["top_runs"],
                                                 seen["top_balls"])
    _close(row, g, prize)
    return prize


def _settle_moment(db, u, cap, p, g, seen):
    prize, wins = W.prize(), p.setdefault("moments", {})
    if g["result"]["outcome"] == "won":
        wins[g["moment"]] = wins.get(g["moment"], 0) + 1
        if wins[g["moment"]] == 1:
            W.add(prize, "First win", W.MOMENT_WIN)
    row = Result(user_id=u.id, fmt="moment", stage=g["moment"], detail=g["result"]["text"][:120])
    db.add(row)
    _close(row, g, prize)
    return prize


def short_score(g):
    """``(what a board sorts by, the line on it)`` of ten overs each."""
    outcome, seen = g["result"]["outcome"], G.facts(g)
    if outcome == "won":
        n = seen["by_runs"]
        return 1000 + n, f"Won by {n} run{'s' * (n != 1)} ({seen['mine']} v {seen['theirs']})"
    if outcome == "drawn":
        return 600, f"Tied on {seen['mine']}"
    left = 6 * g["overs"] - g["innings"][-1]["legal_balls"]
    return 500 - left, f"Lost with {left} ball{'s' * (left != 1)} left ({seen['mine']} made)"


def _settle_boss(db, u, cap, p, g, seen):
    row = db.scalar(select(Result).where(Result.user_id == u.id, Result.week == g["week"]))
    prize, (metric, detail) = W.prize(), short_score(g)
    if g["result"]["outcome"] == "won" and row.outcome != "won":
        W.add(prize, "The boss is beaten", W.BOSS_WIN)
        p["bosses"] = p.get("bosses", 0) + 1
    if row.outcome is None or metric > row.metric:
        row.metric, row.detail = metric, detail
        _close(row, g, prize)
    prize["tries"], prize["best"] = boss.TRIES - row.tries, row.detail
    return prize


def _settle_duel(db, u, cap, p, g, seen):
    from services.world_tour import duels
    return dict(W.prize(), duel=duels.settle(db, u, g))


def _settle_heritage(db, u, cap, p, g, seen):
    stars = G.stars(g)
    step = heritage.STAGES.index(heritage.BY_ID[g["stage"]].stage)
    prize = W.settle_heritage(p, step, len(heritage.STAGES), g["stage"], g["result"]["outcome"], stars, _today())
    row = Result(user_id=u.id, fmt="heritage", stage=g["stage"], detail=g["result"]["text"][:120], stars=sum(stars))
    db.add(row)
    _close(row, g, prize)
    return prize


def _settle_throne(db, u, cap, p, g, seen):
    from services.world_tour import champions
    return champions.settle(db, u, p, g)


_SETTLE = {"tour": _settle_tour, "daily": _settle_daily, "moment": _settle_moment,
           "boss": _settle_boss, "duel": _settle_duel, "throne": _settle_throne, "heritage": _settle_heritage}


def _hand_over(db, u, p):
    """Give the packs that are owed. One the shop does not have waits; none is swapped."""
    if not p["owed"]:
        return
    from services.pack_service import grant_pack
    shop = {}
    for pack in db.scalars(select(Pack).where(Pack.is_active.is_(True)).order_by(Pack.id)):
        shop.setdefault(pack.name.strip().casefold(), []).append(pack.id)
    waiting = []
    for name, why in p["owed"]:
        ids = shop.get(name.casefold(), [])
        if len(ids) == 1:
            grant_pack(db, u.id, ids[0], source="world_tour")
        else:
            logger.warning("World Tour needs exactly one active %s, found %d", name, len(ids))
            waiting.append([name, why])
    p["owed"] = waiting


def home(db, tg, now=None):
    from services.economy_transactions import lock_user_for_update
    from services.world_tour import champions, duels
    u = user(db, tg)
    p = progress(db, u.id)
    if p["owed"]:
        u = lock_user_for_update(db, u)
        cap = db.get(Captain, u.id, populate_existing=True)
        p = json.loads(cap.progress_json)
        _hand_over(db, u, p)
        cap.progress_json = json.dumps(p)
    live = {row.slot for row in db.scalars(select(Game).where(Game.user_id == u.id,
                                                             Game.status == "live"))}
    day = daily.number(now)
    today = db.scalar(select(Result).where(Result.user_id == u.id, Result.day == day))
    week = boss.number(now)
    line = db.scalar(select(Result).where(Result.user_id == u.id, Result.week == week))
    return dict(progress=p, live=live, rank=rank(db, u.id), day=day,
                daily=None if today is None else today.outcome or "playing",
                streak=W.streak_now(p, day), remind=db.get(Reminder, tg) is not None,
                throne=champions.mine(db, tg)["throne"], duels=duels.to_play(db, u.id), week=week, tries=boss.TRIES - (line.tries if line else 0),
                boss=line.detail if line and line.outcome else None,
                beaten=bool(line and line.outcome == "won"))


def remind(db, tg):
    """Turn the evening message on or off. Returns whether it is on now."""
    user(db, tg)
    row = db.get(Reminder, tg)
    if row is not None:
        db.delete(row)
        return False
    db.add(Reminder(tg=tg, sent=0))
    return True


def ladder(db, tg, fmt):
    u = user(db, tg)
    row = _saved(db, u.id, fmt)
    live = row is not None and row.status == "live" and json.loads(row.state_json)
    return progress(db, u.id), (live["stage"], live["level"]) if live else None


# ════════════════════════════════════════════════════════════════════
# Boards
# ════════════════════════════════════════════════════════════════════

_REAL = (User.is_banned.is_(False), User.needs_debut.isnot(True))
_ORDER = (Captain.stars.desc(), Captain.titles.desc(), Captain.starred_at.asc(),
          Captain.user_id.asc())
_WHO = (User.team_name, User.first_name, User.username)


def table(db, page=0):
    """A page of the world table, and one more row when there is a next page."""
    rows = db.execute(select(Captain, *_WHO).join(User, User.id == Captain.user_id)
                      .where(Captain.stars > 0, *_REAL).order_by(*_ORDER)
                      .offset(page * PAGE).limit(PAGE + 1)).all()
    return [dict(name=label(r), stars=r[0].stars, titles=r[0].titles, crown=r[0].crown)
            for r in rows]


def rank(db, uid):
    me = db.get(Captain, uid)
    if me is None or not me.stars:
        return None
    ahead = or_(
        Captain.stars > me.stars,
        and_(Captain.stars == me.stars, Captain.titles > me.titles),
        and_(Captain.stars == me.stars, Captain.titles == me.titles,
             Captain.starred_at < me.starred_at),
        and_(Captain.stars == me.stars, Captain.titles == me.titles,
             Captain.starred_at == me.starred_at, Captain.user_id < me.user_id))
    return 1 + db.scalar(select(func.count()).select_from(Captain)
                         .join(User, User.id == Captain.user_id).where(ahead, *_REAL))


def board(db, tg, kind, number):
    """The first ten of a ``day`` or a ``week``, and this captain's own place and line."""
    this = and_(getattr(Result, kind) == number, Result.outcome.isnot(None))
    rows = db.execute(select(Result, *_WHO).join(User, User.id == Result.user_id)
                      .where(this, *_REAL)
                      .order_by(Result.metric.desc(), Result.at.asc(), Result.id.asc())
                      .limit(PAGE)).all()
    me = db.scalar(select(Result).join(User, User.id == Result.user_id)
                   .where(this, User.telegram_id == tg))
    place = None
    if me is not None:
        ahead = or_(Result.metric > me.metric,
                    and_(Result.metric == me.metric, Result.at < me.at),
                    and_(Result.metric == me.metric, Result.at == me.at, Result.id < me.id))
        place = 1 + db.scalar(select(func.count()).select_from(Result)
                              .join(User, User.id == Result.user_id).where(this, ahead, *_REAL))
    return dict(number=number, rows=[(label(r), r[0].detail, r[0].outcome) for r in rows],
                place=place, mine=me.detail if me is not None else None)


def records(db):
    """The best innings and the best bowling of each format, by anybody."""
    out = {}
    for fmt in T.FORMATS:
        def best(*order):
            return db.execute(select(Result, *_WHO).join(User, User.id == Result.user_id)
                              .where(Result.fmt == fmt, *order[1:], *_REAL)
                              .order_by(*order[0], Result.at.asc()).limit(3)).all()
        bats = best((Result.top_runs.desc(), Result.top_balls.asc()), Result.top_runs > 0)
        bowls = best((Result.best_wickets.desc(), Result.best_runs.asc()), Result.best_wickets > 0)
        out[fmt] = (
            [(r[0].top_name, f"{r[0].top_runs} ({r[0].top_balls})", label(r)) for r in bats],
            [(r[0].best_name, f"{r[0].best_wickets}/{r[0].best_runs}", label(r)) for r in bowls])
    return out


def mine(db, tg):
    from services.world_tour import duels
    u = user(db, tg)
    best = lambda what, some, *order: (lambda r: r and tuple(r))(db.execute(
        select(*what).where(Result.user_id == u.id, Result.fmt.in_(T.FORMATS), some)
        .order_by(*order, Result.at.asc()).limit(1)).first())
    cap = db.get(Captain, u.id)
    days = db.execute(select(func.count(), func.sum(case((Result.outcome == "won", 1), else_=0))).where(
        Result.user_id == u.id, Result.day.isnot(None), Result.outcome.isnot(None))).first()
    coins = db.scalar(select(func.sum(Result.coins)).where(Result.user_id == u.id))
    return dict(name=label(u), progress=progress(db, u.id), rank=rank(db, u.id),
                crown=bool(cap and cap.crown), uid=u.id, duels=duels.record(db, u.id),
                best_bat=best((Result.top_name, Result.top_runs, Result.top_balls),
                              Result.top_runs > 0, Result.top_runs.desc(), Result.top_balls.asc()),
                best_bowl=best((Result.best_name, Result.best_wickets, Result.best_runs),
                               Result.best_wickets > 0, Result.best_wickets.desc(),
                               Result.best_runs.asc()), days=(days[0], int(days[1] or 0)),
                coins=int(coins or 0))


def history(db, tg, page=0):
    u = user(db, tg)
    return db.execute(select(Result.at, Result.fmt, Result.stage, Result.level, Result.day, Result.week,
                             Result.outcome, Result.detail, Result.stars, Result.coins)
                      .where(Result.user_id == u.id, Result.outcome.isnot(None))
                      .order_by(Result.at.desc(), Result.id.desc())
                      .offset(page * PAGE).limit(PAGE + 1)).all()
