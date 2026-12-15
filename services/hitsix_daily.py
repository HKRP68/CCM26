"""Daily HitSix career. No HT, CXP, RP or CMU currency integration."""
import hashlib
import json
import secrets
from datetime import datetime, timezone, timedelta

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from models_hitsix import HitSixDailyAttempt as Attempt

RULES_VERSION = 2
LEGACY_RULES_VERSION = 1
# Six legal deliveries or two wickets. Integer weights sum to 100.
OUTCOMES = ("0", "1", "2", "3", "4", "6", "W")
APPROACHES = {
    "anchor": (15, 22, 18, 5, 25, 10, 5),
    "balanced": (12, 12, 10, 3, 30, 25, 8),
    "aggressive": (10, 7, 5, 2, 28, 35, 13),
    "destruction": (8, 4, 3, 1, 21, 43, 20),
}

# Version 2 constants are immutable for historical reconstruction. Any balance
# patch must create a new rules version, not mutate these published conditions.
# Each delta is zero-sum; approach-specific adjustments retain genuine tradeoffs.
CONDITIONS = {
    "flat": ("Flat Track", "True bounce · full lengths", {
        "anchor": (0, -2, -2, 0, 3, 2, -1),
        "balanced": (-2, -2, -1, 0, 3, 3, -1),
        "aggressive": (-2, -1, -1, 0, 2, 4, -2),
        "destruction": (-1, -1, -1, 0, 1, 5, -3)}),
    "swing": ("Swing Assault", "Green pitch · late movement", {
        "anchor": (2, 2, 0, 0, -1, -2, -1),
        "balanced": (3, 1, 0, 0, -2, -4, 2),
        "aggressive": (4, 0, 0, 0, -3, -6, 5),
        "destruction": (4, 0, 0, 0, -3, -9, 8)}),
    "spin": ("Spin Trap", "Dusty surface · turn and grip", {
        "anchor": (1, 2, 2, 0, -3, -3, 1),
        "balanced": (1, 1, 2, 0, -1, -3, 0),
        "aggressive": (2, 1, 0, 0, -2, -4, 3),
        "destruction": (3, 0, 0, 0, -3, -6, 6)}),
    "short": ("Short-Ball Storm", "Hard pitch · steep bounce", {
        "anchor": (3, 1, -1, 0, -1, -2, 0),
        "balanced": (2, 0, -1, 0, 1, -3, 1),
        "aggressive": (1, -1, -1, 0, 1, 2, -2),
        "destruction": (2, 0, -1, 0, 0, 1, -2)}),
    "death": ("Yorker Lockdown", "Death bowling · blockhole lengths", {
        "anchor": (2, 2, 2, 0, -3, -3, 0),
        "balanced": (2, 2, 1, 0, -2, -4, 1),
        "aggressive": (3, 1, 0, 0, -3, -5, 4),
        "destruction": (4, 0, 0, 0, -4, -8, 8)}),
    "dew": ("Under the Lights", "Dew · skidding deliveries", {
        "anchor": (-1, -1, -1, 0, 2, 1, 0),
        "balanced": (-2, -1, -1, 0, 2, 3, -1),
        "aggressive": (-2, -1, -1, 0, 2, 3, -1),
        "destruction": (-1, -1, -1, 0, 1, 4, -2)}),
}
# Deliberate fixed order; do not rely on Python's salted hash().
CONDITION_ORDER = ("flat", "swing", "spin", "short", "death", "dew")


def challenge_for(day, version=RULES_VERSION):
    if version == LEGACY_RULES_VERSION:
        return dict(day=day, version=version, key="classic",
                    label="Classic", description="Standard Phase 1 bowling")
    if version != RULES_VERSION:
        raise ValueError("Unsupported daily rules version")
    digest = hashlib.sha256(("hitsix:daily:v2:" + day).encode("ascii")).digest()
    key = CONDITION_ORDER[int.from_bytes(digest[:4], "big") % len(CONDITION_ORDER)]
    label, description, _ = CONDITIONS[key]
    return dict(day=day, version=version, key=key, label=label, description=description)


def daily_challenge(session, *, now=None):
    """Preserve a legacy day's rules through a mid-day deployment.

    V1 rows created before deployment keep the whole UTC day on classic rules.
    Deploy with a single active bot worker (no overlapping old/new pollers).
    """
    day = day_key(now if now is not None else utc_now())
    legacy = session.query(Attempt.tg_id).filter(
        Attempt.day == day, Attempt.rules_version == LEGACY_RULES_VERSION).first()
    return challenge_for(day, LEGACY_RULES_VERSION if legacy else RULES_VERSION)


def weights_for(approach, challenge=None):
    if approach not in APPROACHES:
        raise ValueError("Unknown batting approach")
    base = APPROACHES[approach]
    if challenge is None or challenge["version"] == LEGACY_RULES_VERSION:
        return base
    if challenge["version"] != RULES_VERSION:
        raise ValueError("Unsupported daily rules version")
    deltas = CONDITIONS[challenge["key"]][2][approach]
    weights = tuple(a + b for a, b in zip(base, deltas))
    if min(weights) <= 0 or sum(weights) != 100:
        raise ValueError("Invalid daily probability configuration")
    return weights


def tactical_preview(challenge):
    """Exact expected score and early all-out probability, not a sampled forecast."""
    result = []
    for approach in APPROACHES:
        weights = weights_for(approach, challenge)
        # Expected runs before each live delivery, with 0 or 1 wickets.
        wicket = weights[-1] / 100
        per_ball = sum(int(o) * w for o, w in zip(OUTCOMES[:-1], weights[:-1])) / 100
        p0, p1, expected, early = 1.0, 0.0, 0.0, 0.0
        for ball in range(6):
            expected += (p0 + p1) * per_ball
            if ball < 5:
                early += p1 * wicket
            p0, p1 = p0 * (1-wicket), p1 * (1-wicket) + p0 * wicket
        result.append(dict(approach=approach, expected=expected,
                           boundary_pct=weights[4] + weights[5],
                           wicket_pct=weights[-1], early_pct=100*early))
    return result


def career_xp(*, days, runs, sixes, fours):
    """Pure career progression, retroactive to Phase 1. No spendable balance."""
    return 10 * days + runs + 2 * sixes + fours


def training_feedback(result, approach, challenge):
    row = next(r for r in tactical_preview(challenge) if r["approach"] == approach)
    if result["wickets"] == 2 and result["balls"] < 6:
        note = "Lost two wickets early. Try a safer approach in this condition."
    elif result["runs"] >= row["expected"]:
        note = "At or above this approach's expected score. One over is still a small sample."
    else:
        note = "Below this approach's expected score. Compare approaches; one over does not establish skill."
    return note


def utc_now():
    return datetime.now(timezone.utc)


def day_key(now):
    if now.tzinfo is None:
        raise ValueError("Timezone-aware server time required")
    return now.astimezone(timezone.utc).date().isoformat()


def simulate(approach, rng=None, *, challenge=None):
    """Server-side randomness; no client-supplied result or seed in production."""
    weights = weights_for(approach, challenge)
    rng = rng if rng is not None else secrets.SystemRandom()
    deliveries = []
    for _ in range(6):
        ball = rng.choices(OUTCOMES, weights=weights, k=1)[0]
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
                deliveries=json.loads(row.deliveries_json),
                challenge=challenge_for(row.day, row.rules_version),
                xp=career_xp(days=1, runs=row.runs, sixes=row.sixes, fours=row.fours))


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
    challenge = daily_challenge(session, now=now)
    result = simulate(approach, challenge=challenge)
    row = Attempt(tg_id=tg_id, day=day, chat_id=chat_id, name=name[:100],
                  approach=approach, rules_version=challenge["version"],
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
    stats = dict(zip(("days", "runs", "best", "sixes", "fours", "balls", "wickets"),
                     map(int, row)), streak=streak)
    stats["xp"] = career_xp(days=stats["days"], runs=stats["runs"],
                           sixes=stats["sixes"], fours=stats["fours"])
    return stats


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
