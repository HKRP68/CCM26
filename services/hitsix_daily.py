"""Daily HitSix career, phase 1. No HT, CXP, RP or CMU currency integration."""
import json
import secrets
from datetime import datetime, timezone, timedelta

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from models_hitsix import HitSixDailyAttempt as Attempt

RULES_VERSION = 1
# Six legal deliveries or two wickets. Integer weights sum to 100.
OUTCOMES = ("0", "1", "2", "3", "4", "6", "W")
APPROACHES = {
    "anchor": (15, 22, 18, 5, 25, 10, 5),
    "balanced": (12, 12, 10, 3, 30, 25, 8),
    "aggressive": (10, 7, 5, 2, 28, 35, 13),
    "destruction": (8, 4, 3, 1, 21, 43, 20),
}


def utc_now():
    return datetime.now(timezone.utc)


def day_key(now):
    if now.tzinfo is None:
        raise ValueError("Timezone-aware server time required")
    return now.astimezone(timezone.utc).date().isoformat()


def simulate(approach, rng=None):
    """Server-side randomness; no client-supplied result or seed in production."""
    if approach not in APPROACHES:
        raise ValueError("Unknown batting approach")
    rng = rng if rng is not None else secrets.SystemRandom()
    deliveries = []
    for _ in range(6):
        ball = rng.choices(OUTCOMES, weights=APPROACHES[approach], k=1)[0]
        deliveries.append(ball)
        if deliveries.count("W") == 2:
            break
    return dict(runs=sum(int(x) for x in deliveries if x != "W"),
                balls=len(deliveries), wickets=deliveries.count("W"),
                sixes=deliveries.count("6"), fours=deliveries.count("4"),
                deliveries=deliveries)


def view(row):
    return dict(tg_id=row.tg_id, name=row.name, day=row.day, chat_id=row.chat_id,
                approach=row.approach, runs=row.runs, balls=row.balls,
                wickets=row.wickets, sixes=row.sixes, fours=row.fours,
                deliveries=json.loads(row.deliveries_json))


def official_attempt(session, tg_id, chat_id, name, approach="balanced", *, now=None):
    """Unique PK is the final cross-process guard, not a local mutex.
    Concurrent retries return the committed result; no rerolls or double credit.
    This owns its dedicated transaction. Never pass a shared dirty session.
    """
    now = now if now is not None else utc_now()
    day = day_key(now)
    if approach not in APPROACHES:
        raise ValueError("Unknown batting approach")
    existing = session.get(Attempt, (tg_id, day))
    if existing is not None:
        return view(existing), False
    result = simulate(approach)
    row = Attempt(tg_id=tg_id, day=day, chat_id=chat_id, name=name[:100],
                  approach=approach, rules_version=RULES_VERSION,
                  created_at=int(now.timestamp()), runs=result["runs"],
                  balls=result["balls"], wickets=result["wickets"],
                  sixes=result["sixes"], fours=result["fours"],
                  deliveries_json=json.dumps(result["deliveries"]))
    session.add(row)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        existing = session.get(Attempt, (tg_id, day))
        if existing is None:
            raise
        return view(existing), False
    return view(row), True


def career(session, tg_id, *, now=None):
    now = now if now is not None else utc_now()
    row = session.query(func.count(Attempt.day), func.coalesce(func.sum(Attempt.runs), 0),
                        func.coalesce(func.max(Attempt.runs), 0),
                        func.coalesce(func.sum(Attempt.sixes), 0),
                        func.coalesce(func.sum(Attempt.fours), 0),
                        func.coalesce(func.sum(Attempt.balls), 0),
                        func.coalesce(func.sum(Attempt.wickets), 0)).filter(
                            Attempt.tg_id == tg_id).one()
    days = [datetime.fromisoformat(d).date() for (d,) in session.query(Attempt.day)
            .filter(Attempt.tg_id == tg_id).order_by(Attempt.day.desc()).all()]
    today = now.astimezone(timezone.utc).date()
    expected = today if days and days[0] == today else today - timedelta(days=1)
    streak = 0
    for d in days:
        if d != expected:
            break
        streak += 1
        expected -= timedelta(days=1)
    return dict(zip(("days", "runs", "best", "sixes", "fours", "balls", "wickets"),
                    map(int, row)), streak=streak)


def daily_top(session, chat_id, *, now=None, limit=10):
    day = day_key(now if now is not None else utc_now())
    rows = session.query(Attempt).filter_by(chat_id=chat_id, day=day).order_by(
        Attempt.runs.desc(), Attempt.tg_id.asc()).limit(limit).all()
    return [view(r) for r in rows]


def career_top(session, chat_id, limit=10):
    # Credit each attempt ONLY to its originating group. Same official attempt
    # shown in another group cannot count there as well.
    total = func.sum(Attempt.runs)
    rows = session.query(Attempt.tg_id, total, func.count(Attempt.day)).filter_by(
        chat_id=chat_id).group_by(Attempt.tg_id).order_by(
            total.desc(), Attempt.tg_id.asc()).limit(limit).all()
    result = []
    for tg, runs, days in rows:
        last = session.query(Attempt.name).filter_by(tg_id=tg).order_by(Attempt.day.desc()).first()
        result.append(dict(tg_id=tg, name=last[0], runs=int(runs), days=int(days)))
    return result
