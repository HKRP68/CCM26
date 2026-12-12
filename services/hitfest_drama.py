"""HitFest 2.0 — drama / achievement engine (Topic 20).

Pure: no Telegram, no database, no state mutation, and — the critical contract —
**no probability influence**. This module only READS committed deliveries and
round summaries to announce achievements and compute a displayed momentum badge.
Nothing here is fed back to the ball engine, so the minimal-rating design and the
~70% attacking-shot boundary calibration (Topics 10/11) are preserved exactly;
``hitfest_ball`` still receives ``so_confidence=None`` and empty trait lists.

Every announcement is supported by committed delivery evidence — no fabricated
drama. Achievements that would need information the committed record does not
carry unambiguously (Comeback King, Giant Slayer, Record Breaker — which need a
defined "poor start" window, cross-player seeding, or verified career records)
are intentionally **omitted** rather than guessed at.

Lead changes are provisional: ``round_achievements`` reconstructs them from the
completed round summaries, and the renderer never declares a final winner before
every eligible manager has batted.
"""

BOUNDARIES = ("4", "6", "9")


def _legal(over):
    return [d for d in (over or []) if d.get("legal")]


def _trailing(outcomes, pred):
    """Length of the contiguous run at the END of ``outcomes`` satisfying ``pred``."""
    n = 0
    for o in reversed(outcomes):
        if pred(o):
            n += 1
        else:
            break
    return n


def over_achievements(over):
    """Evidence-based achievements from ONE over's committed legal deliveries.

    Returns a list of ``{kind, label}`` for the live card. Only the strongest
    streak is announced (a six hat-trick supersedes a generic on-fire streak).
    """
    legal = _legal(over)
    outcomes = [d.get("outcome") for d in legal]
    found = []
    six_streak = _trailing(outcomes, lambda o: o == "6")
    boundary_streak = _trailing(outcomes, lambda o: o in BOUNDARIES)
    if six_streak >= 3:
        found.append(dict(kind="six_hat_trick", label="🎩 SIX HAT-TRICK"))
    elif boundary_streak >= 3:
        found.append(dict(kind="on_fire", label="🔥 ON FIRE"))
    if len(legal) == 6 and all(o == "6" for o in outcomes):
        found.append(dict(kind="total_destruction", label="💣 TOTAL DESTRUCTION — 6 sixes!"))
    if len(legal) == 6 and outcomes[-1] in BOUNDARIES:
        found.append(dict(kind="ice_cold", label="🧊 ICE COLD — boundary off the last ball"))
    return found


def momentum(over):
    """Bounded, display-only momentum from the last few committed legal balls.

    Every manager starts **neutral** (no deliveries → neutral). The score is
    clamped to a small band and mapped to a label; it is never passed to the ball
    engine and changes no probability.
    """
    legal = _legal(over)[-4:]
    if not legal:
        return dict(level=0, label="▶ Neutral")
    score = 0
    for d in legal:
        o = d.get("outcome")
        if o in BOUNDARIES:
            score += 2
        elif o == "wicket":
            score -= 2
        elif d.get("legal") and d.get("runs", 0) == 0:
            score -= 1
        else:
            score += 1
    score = max(-4, min(6, score))              # bounded confidence (display only)
    if score >= 4:
        return dict(level=2, label="🔥 On Fire")
    if score >= 2:
        return dict(level=1, label="📈 Heating up")
    if score <= -2:
        return dict(level=-1, label="❄️ Ice Cold")
    return dict(level=0, label="▶ Neutral")


def round_achievements(state):
    """Evidence-backed achievements across every COMPLETED round summary.

    Reconstructs cumulative totals round-by-round (in play order) so lead changes
    and personal bests are detected only from committed results. Returns a list of
    ``{kind, tg, who, round, label}``; the renderer shows the tail as highlights.
    """
    players = state.get("players") or []
    overs = int(state.get("overs", 1))
    out = []
    cum = {p["tg"]: 0 for p in players}
    best_round = {p["tg"]: 0 for p in players}
    prev_leader = None
    for rnd in range(overs):
        batted_this_round = False
        for p in players:
            r = next((x for x in (p.get("rounds") or []) if x.get("round") == rnd), None)
            if r is None:
                continue
            batted_this_round = True
            runs, wkts = r.get("runs", 0), r.get("wkts", 0)
            # Personal best: beats this manager's OWN previous best round (only
            # once a prior non-zero best exists, so the first round never counts).
            if best_round[p["tg"]] > 0 and runs > best_round[p["tg"]]:
                out.append(dict(kind="personal_best", tg=p["tg"], who=p["name"], round=rnd,
                                label=f'⭐ PERSONAL BEST — {p["name"]} {runs}'))
            best_round[p["tg"]] = max(best_round[p["tg"]], runs)
            # Untouchable: completed the round-innings without losing a wicket.
            if wkts == 0:
                out.append(dict(kind="untouchable", tg=p["tg"], who=p["name"], round=rnd,
                                label=f'🛡 UNTOUCHABLE — {p["name"]} (no wicket)'))
            # Double Disaster: lost both wickets in the round.
            if wkts >= 2:
                out.append(dict(kind="double_disaster", tg=p["tg"], who=p["name"], round=rnd,
                                label=f'💀 DOUBLE DISASTER — {p["name"]} (both out)'))
            cum[p["tg"]] += runs
        if not batted_this_round:
            continue
        # New Leader: the cumulative leader after this round differs from the
        # previously established leader. Provisional until all rounds complete.
        leader = max(players, key=lambda q: cum[q["tg"]], default=None)
        if leader is not None and cum[leader["tg"]] > 0:
            if prev_leader is not None and leader["tg"] != prev_leader:
                out.append(dict(kind="new_leader", tg=leader["tg"], who=leader["name"], round=rnd,
                                label=f'👑 NEW LEADER — {leader["name"]}'))
            prev_leader = leader["tg"]
    return out
