"""HitFest 2.0 — manager-based statistics (Topic 25).

Pure, DB-free extraction of per-battle, per-manager facts from a completed
battle's committed ``state_json``, plus the leaderboard-metric registry the
indexed query layer (``hitfest_service``) builds its aggregates from.

Records belong to the MANAGER — the stable internal ``User.id`` (``p["user"]``),
never the randomly-allocated cricketers — so cricketer allocation never affects
career continuity. Every figure is read from stored evidence; nothing is
fabricated, and unsupported competitive records (ranked points, career rank,
championships, title defenses) are intentionally absent here so the UI can show
an honest "not yet tracked" state instead of inventing them.

Accuracy rules honoured (Topic 25):
  * only ``status == "completed"`` battles are extracted (cancelled/incomplete
    excluded from competitive totals);
  * wides never count as batter balls faced (``balls_faced`` reads the stored
    legal batter balls, which exclude them);
  * team extras are separated from batter runs (``extras_team`` vs ``raw_runs``);
  * Street multipliers are separated from raw batting (``street_bonus`` =
    ``credited_runs - raw_runs - extras_team`` carried explicitly);
  * a 36-RUN over (``over36``) is distinct from six ACTUAL sixes
    (``six_sixes_overs``);
  * outright battle wins (``outright_win``) are distinct from finishing top in a
    shared rank (``shared_top``);
  * zero-dismissal averages are handled by the aggregation layer (average = runs
    when there are no dismissals).
"""
from services import hitfest_engine as E
from services import hitfest_powercards as _PC

SCHEMA = 6                      # extraction schema; bump to force re-materialise
#   v2: + final_ball_win (outright win sealed by a final-ball boundary — Ice Cold)
#   v3: + modified (Topic 35 — a power-card battle; quarantined from standard records)
#   v4: + has_rounds (Topic 44 — 1 when ball-by-ball evidence backs the row; a
#       legacy/preview record has only trustworthy aggregate totals, so its
#       delivery-derived advanced stats are unavailable, never estimated)


def _is_boundary(outcome):
    return outcome in ("4", "6", "9")


def _season_key(epoch):
    if not epoch:
        return None
    import datetime as _dt
    try:
        return _dt.datetime.utcfromtimestamp(int(epoch)).strftime("%Y-%m")
    except (ValueError, OverflowError, OSError):
        return None


def _streaks(deliveries):
    """Longest consecutive-six and consecutive-boundary runs across legal balls.
    Extras (non-legal) neither extend nor break a streak; a dot or wicket breaks
    it."""
    six = bnd = best_six = best_bnd = 0
    for d in deliveries:
        if not d.get("legal"):
            continue                       # a wide/no-ball is not a ball faced
        if d.get("outcome") == "6":
            six += 1
        else:
            six = 0
        if _is_boundary(d.get("outcome")):
            bnd += 1
        else:
            bnd = 0
        best_six = max(best_six, six)
        best_bnd = max(best_bnd, bnd)
    return best_six, best_bnd


def _free_hit(deliveries):
    """Balls played on a free hit (the legal ball immediately after a no-ball in
    the same round) and the runs scored off them — reconstructed from the ordered
    log, since deliveries carry no explicit free-hit flag."""
    balls = runs = 0
    prev_noball = False
    prev_round = None
    for d in deliveries:
        rnd = d.get("round")
        if rnd != prev_round:
            prev_noball = False            # a no-ball cannot leak across rounds
            prev_round = rnd
        if prev_noball and d.get("legal"):
            balls += 1
            runs += int(d.get("runs") or 0)
        if d.get("legal") or d.get("outcome") == "noball":
            prev_noball = not d.get("legal")
    return balls, runs


def _final_ball_runs(deliveries, rounds_count):
    """Runs off the last legal ball of each round (final-ball performance)."""
    last_by_round = {}
    for d in deliveries:
        if d.get("legal"):
            last_by_round[d.get("round")] = int(d.get("runs") or 0)
    return sum(last_by_round.values())


def _decisive_boundary(p, standings):
    """Would this winner still have led outright without the last delivery?"""
    log = p.get("deliveries") or []
    if not log or len(standings) < 2:
        return False
    last = log[-1]
    if not last.get("legal") or not _is_boundary(last.get("outcome")):
        return False
    # Only the last manager to bat can seal the battle on its final ball.
    seq = last.get("seq")
    rivals = [q for _, q in standings if q is not p]
    if not seq or any(not q.get("deliveries") or
                      not q["deliveries"][-1].get("seq") or
                      q["deliveries"][-1]["seq"] >= seq for q in rivals):
        return False
    runs = last["runs"]
    before = dict(p, runs=p["runs"] - runs,
                  sixes=p["sixes"] - int(last["outcome"] == "6"))
    # Street Double Trouble can cross its doubling threshold on this ball.
    final_round = (p.get("rounds") or [{}])[-1]
    adjustment = final_round.get("adjustment", 0)
    if adjustment:
        before["bonus"] += E.double_adjustment(final_round["runs"] - runs) - adjustment
    return E.ranking_key(before) >= min(E.ranking_key(q) for q in rivals)


def _manager_row(battle, p, standings, rewards, completed_at):
    rounds = p.get("rounds") or []
    deliveries = p.get("deliveries") or []
    state = battle["state"]

    # ── batting, strictly from stored evidence ──
    raw_runs = sum(e["runs"] for r in rounds for e in r["bat"])
    extras_team = sum(int(r.get("extras") or 0) for r in rounds)
    credited = E.total(p)                               # runs + Street bonus
    street_bonus = int(p.get("bonus") or 0)
    # balls_faced = legal batter balls (wides already excluded upstream); v1/v2
    # records without per-batsman rounds fall back to the manager aggregate.
    balls_faced = sum(e["balls"] for r in rounds for e in r["bat"]) if rounds else int(p.get("balls") or 0)
    sixes, fours, nines = int(p["sixes"]), int(p["fours"]), int(p["nines"])
    # Count boundary deliveries on the same legal-ball basis as balls_faced.
    boundaries = sixes + fours + nines - sum(
        1 for d in deliveries if not d.get("legal") and d.get("bat_runs") in (4, 6))
    boundary_runs = 6 * sixes + 4 * fours + 9 * nines
    dots = sum(1 for d in deliveries
               if d.get("legal") and not int(d.get("runs") or 0) and d.get("outcome") != "wicket")
    dismissals = int(p.get("wickets") or 0)

    over30 = sum(1 for r in rounds if int(r.get("runs") or 0) >= 30)
    over36 = sum(1 for r in rounds if int(r.get("runs") or 0) == 36)
    six_sixes = sum(1 for r in rounds if sum(e["sixes"] for e in r["bat"]) == 6)
    wicketless = sum(1 for r in rounds if not int(r.get("wkts") or 0))
    best_over = int(p.get("best_over") or 0) or (max((int(r.get("runs") or 0) for r in rounds), default=0))
    longest_six, longest_bnd = _streaks(deliveries)
    fh_balls, fh_runs = _free_hit(deliveries)
    final_runs = _final_ball_runs(deliveries, len(rounds))

    # ── competitive placement ──
    rank = next((rk for rk, q in standings if q is p), 0)
    group = [q for rk, q in standings if rk == rank]
    outright = int(rank == 1 and len(group) == 1)
    shared_top = int(rank == 1 and len(group) > 1)
    podium = int(1 <= rank <= 3)
    medal = rank if 1 <= rank <= 3 else 0
    margin = 0
    if outright:
        runner = next((E.total(q) for rk, q in standings if rk > 1), 0)
        margin = max(0, credited - runner)
    cxp = int((rewards or {}).get(str(p.get("user")), 0) or 0)

    return dict(
        battle_id=battle["id"], manager_id=p["user"], tg_id=p["tg"],
        name=(p.get("name") or "")[:64], chat_id=battle["chat"],
        completed_at=int(completed_at or 0), season_key=_season_key(completed_at),
        mode=state.get("mode"), format=state.get("format"),
        ranked=int(bool(state.get("ranked"))), engine=state.get("engine"),
        manual_ok=int(E.manual_ok(p)), n_players=len(state.get("players") or []),
        raw_runs=raw_runs, credited_runs=credited, extras_team=extras_team,
        street_bonus=street_bonus, balls_faced=balls_faced,
        sixes=sixes, fours=fours, nines=nines, boundaries=boundaries,
        boundary_runs=boundary_runs, dots=dots, dismissals=dismissals,
        best_over=best_over, over30=over30, over36=over36,
        six_sixes_overs=six_sixes, wicketless_overs=wicketless,
        longest_six_streak=longest_six, longest_boundary_streak=longest_bnd,
        free_hit_balls=fh_balls, free_hit_runs=fh_runs, final_ball_runs=final_runs,
        final_ball_win=int(bool(outright) and _decisive_boundary(p, standings)),
        rank=rank, medal=medal, outright_win=outright, shared_top=shared_top,
        podium=podium, cxp=cxp, victory_margin=margin,
        # Topic 35: a battle in which any power card was used is MODIFIED — every
        # row of it is flagged so standard/ranked/championship queries exclude it.
        modified=int(_PC.battle_used_any(state)),
        # Topic 44: ball-by-ball evidence present? A 2.0 battle stores per-round
        # scorecards (rounds) and deliveries; a legacy/preview completed record
        # has only aggregate totals, so raw batting runs, strike rate and
        # boundary % are UNAVAILABLE for it (not fabricated) and those metrics
        # exclude has_rounds = 0 rows. Trustworthy aggregates (credited runs,
        # sixes/fours/nines, boundaries, wins, podiums, best over) still import.
        has_rounds=int(bool(rounds)), v=SCHEMA)


def extract(battle):
    """Per-manager fact rows for one COMPLETED battle, else ``[]``. Pure.

    ``battle`` is a ``hitfest_service.snapshot``-shaped dict (``id``, ``chat``,
    ``status``, ``state`` …). Idempotent and deterministic — the same battle
    always yields the same rows, so re-materialising is safe.
    """
    if battle.get("status") != "completed":
        return []
    state = battle.get("state") or {}
    players = state.get("players") or []
    if not players:
        return []
    standings = E.standings(state)
    rewards = state.get("rewards") or {}
    completed_at = state.get("completed_at") or _approx_completed_at(state)
    return [_manager_row(battle, p, standings, rewards, completed_at) for p in players]


def _approx_completed_at(state):
    """Best-effort timestamp for a pre-Topic-25 battle that stored no
    ``completed_at``: the latest participant ``joined_at`` (lobby creation time).
    All-time views (the default) do not use it; time-window views treat such old
    rows approximately, which is documented and honest."""
    joins = [int(p.get("joined_at") or 0) for p in (state.get("players") or [])]
    return max(joins) if joins else 0


# ── Leaderboard-metric registry (Topic 26) ───────────────────────────────────
# Each metric declares how the indexed query layer aggregates the fact table.
#   agg:   "sum" | "max" | "avg_ratio" | "rate"
#   col:   the fact column to aggregate (sum/max)
#   num/den: for avg_ratio / rate metrics (numerator / denominator columns)
#   min_den: qualification threshold on the denominator (Topic 25 thresholds)
#   pct:   present the rate as a percentage
# Topic 44: ``requires_rounds`` metrics are derived from ball-by-ball evidence, so
# they exclude legacy/preview rows (``has_rounds == 0``) whose per-round batting is
# unavailable — rather than reading a fabricated 0 for them.
METRICS = {
    "runs":        dict(label="Most Runs", agg="sum", col="credited_runs"),
    "raw_runs":    dict(label="Raw Batting Runs", agg="sum", col="raw_runs",
                        requires_rounds=True),
    "sixes":       dict(label="Most Sixes", agg="sum", col="sixes"),
    "fours":       dict(label="Most Fours", agg="sum", col="fours"),
    "nines":       dict(label="Most Nines", agg="sum", col="nines"),
    "boundaries":  dict(label="Most Boundaries", agg="sum", col="boundaries"),
    "wins":        dict(label="Most Wins", agg="sum", col="outright_win"),
    "podiums":     dict(label="Most Podiums", agg="sum", col="podium"),
    "best_over":   dict(label="Best Over", agg="max", col="best_over"),
    "over36":      dict(label="36-Run Overs", agg="sum", col="over36"),
    "six_sixes":   dict(label="Six-Six Overs", agg="sum", col="six_sixes_overs"),
    "cxp":         dict(label="Most CXP", agg="sum", col="cxp"),
    "margin":      dict(label="Biggest Win Margin", agg="max", col="victory_margin"),
    "strike_rate": dict(label="Best Strike Rate", agg="rate", num="raw_runs",
                        den="balls_faced", min_den=60, pct=True, scale=100.0,
                        requires_rounds=True),
    "average":     dict(label="Best Average", agg="avg_ratio", num="raw_runs",
                        den="dismissals", min_innings=10, requires_rounds=True),
    "win_rate":    dict(label="Best Win Rate", agg="rate", num="outright_win",
                        den="_played", min_battles=10, pct=True, scale=100.0),
    "boundary_pct": dict(label="Boundary %", agg="rate", num="boundaries",
                         den="balls_faced", min_den=60, pct=True, scale=100.0,
                         requires_rounds=True),
}

# The compact 6-button grid the Records Centre shows first (Topic 26 example).
PRIMARY_METRICS = ["runs", "sixes", "fours", "wins", "best_over", "strike_rate"]
MORE_METRICS = ["nines", "boundaries", "podiums", "cxp", "over36", "six_sixes",
                "margin", "average", "win_rate", "boundary_pct", "raw_runs"]


def metric_label(metric):
    m = METRICS.get(metric)
    return m["label"] if m else metric


def _blank_split():
    return dict(runs=0, balls=0, boundaries=0, outs=0)


def _accumulate(bucket, delivery, bat_runs):
    bucket["runs"] += bat_runs
    bucket["balls"] += int(bool(delivery.get("legal")))
    bucket["boundaries"] += int(bat_runs in (4, 6, 9))
    bucket["outs"] += int(delivery.get("outcome") == "wicket")


def prediction_stats(rows):
    """Spectator prediction statistics (Topic 33) from a voter's RESOLVED
    predictions. Pure. ``rows`` = list of dicts with ``predicted_tg``,
    ``correct`` (0/1), ``unpopular`` (0/1), ``created_at``, ``battle_id``.

    Only final, resolved predictions are passed in (cancelled/void polls never
    resolve and are excluded upstream; multiple vote changes already collapsed to
    one row per poll). Returns totals, accuracy, current & best correct streaks,
    the most-supported manager tg, and correct unpopular-winner predictions.
    There is no wagering — these are accuracy statistics only."""
    ordered = sorted(rows or [], key=lambda r: (r.get("created_at") or 0,
                                                 r.get("battle_id") or 0))
    total = len(ordered)
    correct = sum(1 for r in ordered if r.get("correct"))
    unpopular_correct = sum(1 for r in ordered if r.get("correct") and r.get("unpopular"))
    best_streak = cur = 0
    for r in ordered:
        if r.get("correct"):
            cur += 1
            best_streak = max(best_streak, cur)
        else:
            cur = 0
    # current streak = trailing run of correct predictions (most recent first)
    current_streak = 0
    for r in reversed(ordered):
        if r.get("correct"):
            current_streak += 1
        else:
            break
    supported = {}
    for r in ordered:
        tg = r.get("predicted_tg")
        if tg is not None:
            supported[tg] = supported.get(tg, 0) + 1
    most_tg, most_n = (None, 0)
    if supported:
        most_tg, most_n = max(supported.items(), key=lambda kv: (kv[1], kv[0]))
    return dict(
        total=total, correct=correct, incorrect=total - correct,
        accuracy=(round(100.0 * correct / total, 1) if total else 0.0),
        current_streak=current_streak, best_streak=best_streak,
        unpopular_correct=unpopular_correct,
        most_supported_tg=most_tg, most_supported_count=most_n)


def tactical_splits(states, manager_id):
    """Shot-wise, pace-vs-spin, per-AI-bowler and manual-vs-auto batting splits for
    one manager across the given battle states (Topic 25 tactical records, Topic
    27 profile). Pure: only reads committed deliveries + the prepared schedule's
    bowler style. Loads only this manager's battles upstream (bounded)."""
    from services.bowling_service import is_spinner
    shots, by_bowler = {}, {}
    pace, spin = _blank_split(), _blank_split()
    manual, auto = _blank_split(), _blank_split()
    for state in states:
        players = (state or {}).get("players") or []
        p = next((q for q in players if q.get("user") == manager_id), None)
        if not p:
            continue
        sched = state.get("schedule") or []
        for d in (p.get("deliveries") or []):
            # Older deliveries stored team runs only. Never assign a
            # penalty or leg-bye to the batter when reconstructing those.
            fallback = d.get("runs") if d.get("legal") and d.get("outcome") != "lb" else 0
            bat_runs = int(d.get("bat_runs", fallback) or 0)
            if not d.get("legal") and not bat_runs:
                continue
            shot = shots.setdefault(d.get("shot") or "—", _blank_split())
            _accumulate(shot, d, bat_runs)
            _accumulate(manual if d.get("source") == "manual" else auto, d, bat_runs)
            if sched:
                leg = sched[d.get("round", 0) % len(sched)]
                style = leg.get("style") or "Medium Pacer"
                _accumulate(spin if is_spinner(style) else pace, d, bat_runs)
                bowler = by_bowler.setdefault(leg.get("name") or "AI Bowler", _blank_split())
                _accumulate(bowler, d, bat_runs)
    return dict(shots=shots, pace=pace, spin=spin, by_bowler=by_bowler,
                manual=manual, auto=auto)
