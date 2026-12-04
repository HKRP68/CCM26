"""ODI V2 captaincy uses expected delivery returns and legal allocations."""

from math import exp, tanh

from engine.realism import odi, odi_v2
from services import odi_approach

_HORIZON = {"easy": 1, "normal": 3, "hard": 5}
_TEMPERATURE = {"easy": 1.20, "normal": 0.68, "hard": 0.33}


def choose(options, scores, difficulty, rng):
    top = max(scores)
    temp = _TEMPERATURE.get(difficulty, _TEMPERATURE["normal"])
    return rng.choices(options, [exp((score - top) / temp) for score in scores])[0]


def tactic_scores(model, *, batting, difficulty, opposition=None):
    """Rank one-over choices against a short, resource-priced continuation."""
    ctx, cfg, *_ = model
    hand = 10 - ctx.wickets
    left = ctx.balls_remaining / 6
    unit = odi_v2.window(ctx.balls_bowled, ctx.innings_balls)
    req = ctx.required_rate
    cap = min(left, _HORIZON.get(difficulty, 3))
    deep = ctx.extra["bat_depth"]
    # The next wicket is costlier when it exposes the tail or breaks a
    # settled stand. With little time left, preserving resources matters less.
    price = (3.0 + 0.30 * min(25, left) + 1.4 * odi_v2.confidence(ctx))
    price *= (1 + 0.15 * max(0, 6 - hand) + max(0, (62 - deep) / 90))
    price *= min(1, 0.50 + left / 13)
    pressure = max(0, min(2, ((req or 5.6) - 5.6) / 2.2))
    price /= 1 + pressure * min(0.75, 4 / max(1, left))
    goals = ("balanced", "mixed", "variation") if batting else ("balanced", "rotate", "aggressive")
    weights = opposition or {key: (0.50, 0.25, 0.25)[i] for i, key in enumerate(goals)}
    if difficulty == "easy":
        weights = {"balanced": 1}
    elif difficulty == "normal" and opposition is None:
        recent = ctx.extra.get("last_bowl" if batting else "last_bat")
        weights = {"balanced": 0.6, recent: 0.4} if recent and recent != "balanced" else {"balanced": 1}
    options = odi_v2.BAT if batting else odi_v2.BOWL
    scores = []
    near = min(1, left)
    for choice in options:
        er = ew = 0.0
        for other, weight in weights.items():
            if weight <= 0:
                continue
            pair = (choice, other) if batting else (other, choice)
            distribution = odi_approach.probabilities(model, *pair)
            runs, wickets = odi.expectations(distribution, ctx, cfg)
            er += runs * 6 * near * weight
            ew += wickets * 6 * near * weight
        value = er - ew * price
        if cap > 1:
            incoming = max(0, min(0.8, (ctx.bat_rating - deep) / 60))
            later = max(0, cap - 1)
            upcoming = max(0, min(2, unit + later * 10 / max(1, ctx.innings_balls / 6) - 6))
            value -= later * ew * (incoming + 0.30 * upcoming)
            if ctx.target:
                ahead = er - min(req, 14) * near
                value += 0.52 * tanh(ahead / max(1, later + 1))
        if ctx.target and ctx.target - ctx.runs <= 18:
            # Value making the required runs this over rather than treating
            # a six and a single as equally valuable in a one-run chase.
            value -= 0.25 * max(0, er - (ctx.target - ctx.runs))
        scores.append(value if batting else -value)
    return options, scores


def bowling_scores(state, options, difficulty):
    from services import cipl_match as cm
    from services import impact_player

    xi = impact_player.active_players(state["bowl_xi"])
    positions = {str(p["roster_id"]): i for i, p in enumerate(xi)}
    quotas = tuple(cm.overs_left(state, p) for p in xi)
    length = odi_approach.innings_overs(state)
    over = state["current_over"] - 1
    left = length - over
    snapshots = []
    # The eligible list already proves a legal completion exists. Strategic
    # reserve weighs legal specialist capacity, including alternating ends.
    for player in options:
        model = odi_approach.delivery_model(state, player)
        ctx, cfg, *_ = model
        er, ew = odi.expectations(odi_approach.probabilities(model), ctx, cfg)
        price = 7 + 0.25 * min(25, left) + min(6, state["total_wickets"])
        if ctx.required_rate is not None:
            price *= 1 + 0.08 * max(-3, min(3, 5.5 - ctx.required_rate))
        index = positions[str(player["roster_id"])]
        snapshots.append((index, -6 * er + price * ew * 6, ctx))
    depth = min(left, _HORIZON.get(difficulty, 3))
    if depth <= 1:
        return [score for _, score, _ in snapshots]
    death = max(1, round(length * 0.20))
    demand = min(death, left - 1) if left > death else 0
    if snapshots[0][2].target and snapshots[0][2].required_rate < 5:
        demand = min(demand, max(0, int((snapshots[0][2].target - state["total_runs"]) / 5) - (left - death)))
    preferred = tuple(sorted(range(len(xi)), key=lambda i: (-_death_value(xi[i]), i))[:3])
    cap = max(1, cm.max_bowler_overs(state) // 2)
    pool = sorted(((idx, score) for idx, score, _ in snapshots), key=lambda x: (-x[1], x[0]))[:4]
    results = []
    for idx, immediate, ctx in snapshots:
        after = quotas[:idx] + (quotas[idx] - 1,) + quotas[idx + 1:]
        reserve = odi_approach._reserve_score(quotas, idx, left - 1, preferred, demand, cap)
        options_ahead = [value for other, value in pool if other != idx and after[other]
                         and odi_approach.can_allocate(after[:other] + (after[other] - 1,) + after[other + 1:],
                                                       other, left - 2)]
        continuation = (0.12 * (depth - 1) * max(options_ahead, default=immediate))
        # Shorter spells keep options available for a later attacking burst.
        effort = 0.06 * (depth - 1) * ctx.extra["workload"].spell_overs
        results.append(immediate + continuation + 0.34 * reserve - effort)
    return results


def _death_value(player):
    from engine.realism.styles import bowling_family

    base = float(player.get("bowl_rating") or 0)
    pace = bowling_family(player.get("bowl_style")) == "pace"
    traits = {str(t.get("effect_key", "") if isinstance(t, dict) else t) for t in (player.get("traits") or [])}
    return base + (2 if pace else 0) + (5 if player.get("is_death_specialist") or
                                          traits & {"death_specialist", "yorker_specialist"} else 0)
