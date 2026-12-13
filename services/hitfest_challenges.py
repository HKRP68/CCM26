"""HitFest 2.0 — daily & weekly challenges (Topic 31).

Pure, DB-free. Declarative challenge definitions plus a deterministic rotating
selection per period. Progress is driven ONLY by committed battle evidence: the
service passes a per-manager ``metrics`` dict (built from the battle's fact row +
committed player state) to each active challenge's ``measure`` — so nothing is
fabricated or credited for incomplete work. Rewards are small, go through the
capped idempotent ``community_xp_service.award_xp`` path, and are keyed per
(period, challenge, manager), so a re-run credits nothing new.
"""
import hashlib

# Each challenge: key → dict(label, kind, target, reward, measure).
#   ``measure(metrics) -> int`` is this battle's contribution toward the target.
# metrics keys (all from committed evidence): sixes, fours, nines, boundaries,
# wins (outright), podium, over30, over36, best_over, boundary_streak,
# six_streak, no_auto (1 when the manager played every ball themselves), balls.

def _c(label, kind, target, reward, measure):
    return dict(label=label, kind=kind, target=target, reward=reward, measure=measure)


CHALLENGES = {
    # ── Daily ──────────────────────────────────────────────────────────────
    "d_sixes":    _c("Hit 15 sixes today", "daily", 15, 15, lambda m: m["sixes"]),
    "d_wins":     _c("Win 3 battles today", "daily", 3, 20, lambda m: m["wins"]),
    "d_big_over": _c("Score 30+ in a single over", "daily", 1, 10,
                     lambda m: 1 if m["over30"] else 0),
    "d_streak":   _c("Hit 5 boundaries in a row", "daily", 1, 10,
                     lambda m: 1 if m["boundary_streak"] >= 5 else 0),
    "d_podium":   _c("Finish top-3 three times", "daily", 3, 15, lambda m: m["podium"]),
    "d_no_auto":  _c("Finish a battle with no auto-play", "daily", 1, 10,
                     lambda m: 1 if m["no_auto"] else 0),
    # ── Weekly ─────────────────────────────────────────────────────────────
    "w_sixes":    _c("Hit 60 sixes this week", "weekly", 60, 60, lambda m: m["sixes"]),
    "w_wins":     _c("Win 10 battles this week", "weekly", 10, 80, lambda m: m["wins"]),
    "w_boundaries": _c("Hit 100 boundaries this week", "weekly", 100, 60,
                       lambda m: m["boundaries"]),
    "w_perfect_over": _c("Score a 36-run over this week", "weekly", 1, 40,
                         lambda m: 1 if m["over36"] else 0),
    "w_podiums":  _c("Reach the podium 15 times this week", "weekly", 15, 50,
                     lambda m: m["podium"]),
    "w_big_overs": _c("Score 30+ in an over five times this week", "weekly", 5, 40,
                      lambda m: m["over30"]),
}

DAILY_ORDER = ["d_sixes", "d_wins", "d_big_over", "d_streak", "d_podium", "d_no_auto"]
WEEKLY_ORDER = ["w_sixes", "w_wins", "w_boundaries", "w_perfect_over",
                "w_podiums", "w_big_overs"]
ACTIVE_DAILY = 3
ACTIVE_WEEKLY = 3


def label(key):
    c = CHALLENGES.get(key)
    return c["label"] if c else key


def target(key):
    c = CHALLENGES.get(key)
    return c["target"] if c else 1


def reward(key):
    c = CHALLENGES.get(key)
    return c["reward"] if c else 0


def measure(key, metrics):
    c = CHALLENGES.get(key)
    if not c:
        return 0
    try:
        return max(0, int(c["measure"](metrics)))
    except Exception:
        return 0


def current_keys(kind, period_key, count=None):
    """A deterministic rotating subset of challenges active for one period.

    The subset changes every period (seeded by ``period_key``) but is stable
    within it, so a day's/week's goals are fixed once chosen."""
    order = DAILY_ORDER if kind == "daily" else WEEKLY_ORDER
    n = count if count is not None else (ACTIVE_DAILY if kind == "daily" else ACTIVE_WEEKLY)
    n = max(1, min(n, len(order)))
    seed = int(hashlib.sha256((kind + "|" + str(period_key)).encode()).hexdigest(), 16)
    r = seed % len(order)
    rotated = order[r:] + order[:r]
    return rotated[:n]


def metrics_from(fact_row, player):
    """Build the committed-evidence metrics dict for one manager in one battle.

    ``fact_row`` is a ``hitfest_stats.extract`` row; ``player`` is the committed
    participant (for the fully-manual signal). Pure."""
    balls = int(player.get("balls") or 0)
    manual = int(player.get("manual") or 0)
    # Legal-ball counters miss auto-played extras. Older logs omit source.
    fully_manual = all(
        d["source"] == "manual" if "source" in d
        else d.get("manual", not d.get("auto"))
        for d in player.get("deliveries") or []
    )
    return dict(
        sixes=int(fact_row.get("sixes") or 0),
        fours=int(fact_row.get("fours") or 0),
        nines=int(fact_row.get("nines") or 0),
        boundaries=int(fact_row.get("boundaries") or 0),
        wins=int(fact_row.get("outright_win") or 0),
        podium=int(fact_row.get("podium") or 0),
        over30=int(fact_row.get("over30") or 0),
        over36=int(fact_row.get("over36") or 0),
        best_over=int(fact_row.get("best_over") or 0),
        boundary_streak=int(fact_row.get("longest_boundary_streak") or 0),
        six_streak=int(fact_row.get("longest_six_streak") or 0),
        no_auto=int(balls > 0 and manual >= balls and fully_manual),
        balls=int(fact_row.get("balls_faced") or 0))
