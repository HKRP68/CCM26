"""HitFest 2.0 — weekly championship scoring (Topic 32).

Pure, DB-free. Normalized per-performance scoring so a longer format can't
dominate simply by accumulating more total runs, plus weekly standings that take
each manager's BEST N eligible performances (default 10). Week boundaries,
eligibility filtering and persistence live in ``hitfest_service`` (lazy
finalization, idempotent, read-only over the fact table — career statistics are
never erased by a weekly reset).
"""

MAX_COUNTED_DEFAULT = 10        # best performances counted per manager per week

# Placement bonuses (format-length independent).
_WIN_BONUS = 5.0
_SHARED_TOP_BONUS = 2.5
_PODIUM_BONUS = 2.0
_RATE_WEIGHT = 6.0              # ~ runs-per-over equivalent from runs-per-ball


def normalized_score(row):
    """A single performance's championship score, normalized by balls faced so a
    longer format doesn't dominate, plus a placement bonus. Pure over a
    ``hitfest_stats`` fact row (or any dict with the same keys)."""
    runs = int(row.get("credited_runs") or 0)
    balls = int(row.get("balls_faced") or 0)
    rate = (runs / balls) if balls else 0.0
    score = _RATE_WEIGHT * rate
    if int(row.get("outright_win") or 0):
        score += _WIN_BONUS
    elif int(row.get("shared_top") or 0):
        score += _SHARED_TOP_BONUS
    if int(row.get("podium") or 0):
        score += _PODIUM_BONUS
    return round(score, 3)


def standings(rows, max_counted=MAX_COUNTED_DEFAULT):
    """Weekly standings from fact rows: each manager's best ``max_counted``
    performances summed. Returns ``[{manager_id, tg_id, name, score, counted,
    played}]`` sorted by score desc then manager_id. Pure."""
    by_mgr = {}
    for r in rows or []:
        mid = r.get("manager_id")
        if mid is None:
            continue
        by_mgr.setdefault(mid, []).append(r)
    out = []
    for mid, perfs in by_mgr.items():
        scored = sorted((normalized_score(r) for r in perfs), reverse=True)
        counted = scored[:max_counted]
        latest = max(perfs, key=lambda r: (r.get("completed_at") or 0,
                                           r.get("battle_id") or 0))
        out.append(dict(manager_id=mid, tg_id=latest.get("tg_id") or 0,
                        name=latest.get("name") or "?",
                        score=round(sum(counted), 3), counted=len(counted),
                        played=len(perfs)))
    out.sort(key=lambda d: (-d["score"], d["manager_id"]))
    return out


def category_awards(rows, *, best_predictor=None, peoples_champion=None):
    """The week's category winners from fact rows (champion is the standings
    leader, decided by the caller). ``best_predictor`` / ``peoples_champion`` are
    optional (Topic 33) and included only when supplied — never fabricated.
    Returns a dict of ``{category: {name, detail}}`` (omitting unsupported ones)."""
    awards = {}
    if not rows:
        return awards

    def _top(metric):
        best = max((int(r.get(metric) or 0) for r in rows), default=0)
        if best <= 0:
            return None
        who = [r for r in rows if int(r.get(metric) or 0) == best]
        who.sort(key=lambda r: -(r.get("credited_runs") or 0))
        return who[0], best

    sm = _top("sixes")
    if sm:
        awards["six_machine"] = dict(name=sm[0].get("name") or "?",
                                     detail=f'{sm[1]} sixes')
    bo = _top("best_over")
    if bo:
        awards["best_over"] = dict(name=bo[0].get("name") or "?",
                                   detail=f'{bo[1]} in an over')
    if best_predictor:
        awards["best_predictor"] = best_predictor
    if peoples_champion:
        awards["peoples_champion"] = peoples_champion
    return awards
