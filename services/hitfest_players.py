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
    """A plain, JSON-safe snapshot of a Player for HitFest state and the engine.

    This snapshot is persisted in the battle's ``state_json`` at allocation, so a
    later database rating/attribute edit can never change a historical record.
    ``base_id`` is the canonical real-cricketer identity (``parent_player_id`` of
    a version card, else the card's own id — the convention used by
    ``auction_intel._identity_from_card``), used to forbid two versions of the
    same cricketer inside one trio. No invented names/ratings/styles/traits — all
    fields are copied straight from the real card.
    """
    return dict(
        pid=row.id,
        base_id=(row.parent_player_id or row.id),
        name=row.name,
        version=row.version or "Base",
        gender=row.gender or "",
        rating=int(row.rating or 0),
        bat_rating=int(row.bat_rating or 0),
        bowl_rating=int(row.bowl_rating or 0),
        bowl_style=row.bowl_style or "Medium Pacer",
        bat_hand=row.bat_hand or "Right",
        bowl_hand=row.bowl_hand or "Right",
        category=row.category or "Batsman",
        country=row.country or "",
        # Real attributes (for specialization/commentary only — never a fabricated
        # permanent trait, which in CMU belongs to an owned roster card, not a
        # bare Player).
        attrs=dict(power=int(row.attr_power or 0), technique=int(row.attr_technique or 0),
                   timing=int(row.attr_timing or 0), composure=int(row.attr_composure or 0),
                   pace=int(row.attr_pace or 0), accuracy=int(row.attr_accuracy or 0),
                   swing=int(row.attr_swing or 0), variation=int(row.attr_variation or 0)),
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


def _draw_distinct_identity(pool, n, seed):
    """Pick up to ``n`` cards with **distinct ``base_id``** deterministically.

    No two versions of the same real cricketer (same ``base_id``) can appear
    together — used for a manager's batting trio.
    """
    rng = random.Random(seed)
    ordered = sorted(pool, key=lambda c: c["pid"])
    rng.shuffle(ordered)
    picks, seen = [], set()
    for c in ordered:
        if c["base_id"] in seen:
            continue
        seen.add(c["base_id"])
        picks.append(c)
        if len(picks) >= n:
            break
    return picks


TRIO_SIZE = 3


def pick_trios(n_managers, seed):
    """``(trios, shortfall)`` — a batting trio of three real 92+ cricketers for
    each manager (striker, non-striker, reserve).

    Within one trio the three cards have **distinct ``base_id``** (never two
    versions of the same cricketer); different managers may draw the same
    cricketer. ``shortfall`` is 0 when every manager got a full trio, else how
    many more *distinct* 92+ batting cricketers the database needs — the binding
    constraint is the number of distinct identities in the pool, since trios may
    reuse cricketers across managers. Never raises on an empty pool; the caller
    blocks and reports rather than allocating below 92.
    """
    pool = _pool(BAT_CATEGORIES)
    distinct = len({c["base_id"] for c in pool})
    shortfall = max(0, TRIO_SIZE - distinct)
    if shortfall:
        logger.warning("HitFest trio pool short: %d distinct 92+ batting "
                       "cricketers, need %d", distinct, TRIO_SIZE)
        return [], shortfall
    trios = [_draw_distinct_identity(pool, TRIO_SIZE, f"{seed}:trio:{i}")
             for i in range(max(0, n_managers))]
    return trios, 0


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


def _bias_pool(pool, role_bias):
    """The subset of a 92+ bowling pool matching a condition's bowler bias
    (Topic 34): ``pace`` (seamers), ``spin`` (spinners) or ``death`` (the most
    accurate/varied seamers — death-over specialists). Returns the full pool for
    an unknown/empty bias. Never changes the 92+ requirement — it only reorders
    *which* 92+ bowlers are preferred."""
    if not role_bias:
        return pool
    from services.bowling_service import is_spinner
    if role_bias == "spin":
        return [c for c in pool if is_spinner(c.get("bowl_style"))]
    pace = [c for c in pool if not is_spinner(c.get("bowl_style"))]
    if role_bias == "pace":
        return pace
    if role_bias == "death":
        # Death specialists: the most accurate + variation-rich seamers. Keep a
        # small elite subset (still every one a genuine 92+ card) so the bias is
        # meaningful; the caller tops up from the full pool if it is too small.
        ranked = sorted(pace, key=lambda c: (c.get("attrs", {}).get("accuracy", 0)
                                              + c.get("attrs", {}).get("variation", 0)),
                        reverse=True)
        return ranked[:max(1, (len(ranked) + 1) // 2)]
    return pool


def pick_bowlers(n, seed, role_bias=None):
    """``(players, shortfall)`` — up to ``n`` distinct 92+ AI bowlers.

    Prefers genuine bowling cards; the engine still treats their rating with
    minimal influence. An optional ``role_bias`` (Topic 34 battle conditions —
    ``pace``/``spin``/``death``) steers *which* 92+ bowlers are picked, but never
    relaxes the 92+ rule and never causes a shortfall on its own: if the biased
    subset cannot fill ``n``, the rest is topped up from the full 92+ pool (so
    ``shortfall`` reflects the true 92+ pool, not the bias). Never raises.
    """
    eligible = _pool(BOWL_CATEGORIES)
    preferred = [c for c in eligible if c["bowl_rating"] >= MIN_OVR]
    full = preferred if len(preferred) >= n else eligible
    if role_bias:
        biased = _bias_pool(full, role_bias)
        picks = _draw(biased, n, f"{seed}:bowl:{role_bias}")
        if len(picks) < n:                       # top up — never block on a bias
            seen = {c["pid"] for c in picks}
            picks += _draw([c for c in full if c["pid"] not in seen],
                           n - len(picks), f"{seed}:bowl:top")
    else:
        picks = _draw(full, n, f"{seed}:bowl")
    shortfall = max(0, n - len(picks))
    if shortfall:
        logger.warning("HitFest bowler pool short by %d (have %d of %d 92+)",
                       shortfall, len(full), n)
    return picks, shortfall
