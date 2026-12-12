"""Real 92+ OVR CMU cricketer selection for HitFest 2.0.

Every real batting and bowling player used by HitFest must be a genuine, active,
non-career CMU cricketer rated 92 OVR or higher. Gameplay ratings have *minimal*
influence on outcomes (the ball engine compresses them); the 92+ rule is about
identity and prestige, not advantage.

Selection is deterministic per battle (seeded), so allocation survives recovery
and re-render without reshuffling. If the database cannot supply enough 92+
players the functions report a shortfall instead of raising, letting the caller
decide whether to proceed on a safe fallback and surface the dependency.
"""
import logging
import random

MIN_OVR = 92
# Roles that can be allocated as a batting superstar / an AI bowler.
BAT_CATEGORIES = ("Batsman", "Wicket Keeper", "All-rounder")
BOWL_CATEGORIES = ("Bowler", "All-rounder")

logger = logging.getLogger(__name__)


def _card(row):
    """A plain, JSON-safe snapshot of a Player for HitFest state and the engine."""
    return dict(
        pid=row.id,
        name=row.name,
        version=row.version,
        rating=int(row.rating or 0),
        bat_rating=int(row.bat_rating or 0),
        bowl_rating=int(row.bowl_rating or 0),
        bowl_style=row.bowl_style or "Medium Pacer",
        bat_hand=row.bat_hand or "Right",
        bowl_hand=row.bowl_hand or "Right",
        category=row.category or "Batsman",
        country=row.country or "",
    )


def _pool(categories):
    """Active, non-career players rated 92+ in the given roles, as plain cards."""
    from database import get_session
    from models import Player
    s = get_session()
    try:
        rows = (s.query(Player)
                .filter(Player.rating >= MIN_OVR,
                        Player.is_career.is_(False),
                        Player.is_active.is_(True),
                        Player.category.in_(categories))
                .all())
        return [_card(r) for r in rows]
    finally:
        s.close()


def _draw(pool, n, seed):
    """Pick up to ``n`` distinct players deterministically for ``seed``."""
    rng = random.Random(seed)
    ordered = sorted(pool, key=lambda c: c["pid"])
    rng.shuffle(ordered)
    return ordered[:max(0, n)]


def pick_batters(n, seed):
    """``(players, shortfall)`` — up to ``n`` distinct 92+ batting superstars.

    ``shortfall`` is 0 when the pool satisfied the request, else how many more
    92+ batters the database would need. Never raises on an empty pool.
    """
    pool = _pool(BAT_CATEGORIES)
    picks = _draw(pool, n, f"{seed}:bat")
    shortfall = max(0, n - len(picks))
    if shortfall:
        logger.warning("HitFest batter pool short by %d (have %d of %d 92+)",
                       shortfall, len(pool), n)
    return picks, shortfall


def pick_bowlers(n, seed):
    """``(players, shortfall)`` — up to ``n`` distinct 92+ AI bowlers.

    Prefers genuine bowling cards; the engine still treats their rating with
    minimal influence. Never raises on an empty pool.
    """
    pool = [c for c in _pool(BOWL_CATEGORIES) if c["bowl_rating"] >= MIN_OVR] \
        or _pool(BOWL_CATEGORIES)
    picks = _draw(pool, n, f"{seed}:bowl")
    shortfall = max(0, n - len(picks))
    if shortfall:
        logger.warning("HitFest bowler pool short by %d (have %d of %d 92+)",
                       shortfall, len(pool), n)
    return picks, shortfall
