"""Isolated HitFest persistence; nullable unique slot reserves one live game per chat."""
from sqlalchemy import BigInteger, Column, Float, Index, Integer, String, Text, UniqueConstraint
from database import Base


class HitFestBattle(Base):
    __tablename__ = "hitfest_battles"
    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, nullable=False, index=True)
    active_slot = Column(BigInteger, unique=True, nullable=True)
    status = Column(String(16), nullable=False, index=True)
    revision = Column(Integer, nullable=False, default=0)
    deadline = Column(BigInteger, nullable=False, default=0)
    state_json = Column(Text, nullable=False)
    score_message = Column(BigInteger, nullable=True)
    control_message = Column(BigInteger, nullable=True)
    rendered_revision = Column(Integer, nullable=False, default=-1)
    progression_pending = Column(Integer, nullable=False, default=0)


class HitFestManagerStat(Base):
    """One row per (battle, manager) materialised idempotently when a battle
    completes (Topic 25). Records belong to the MANAGER (stable internal
    ``User.id``), never the randomly-allocated cricketers. Derived purely from the
    battle's committed ``state_json`` — the battle rows remain the source of
    truth — so a rules change can re-materialise without corrupting history.

    Leaderboards (Topic 26) are indexed ``GROUP BY manager_id`` aggregates over
    this table with ``LIMIT``/``OFFSET`` pagination; they never load battle JSON.
    Per-manager detail (Topics 27/28) uses the ``manager_id`` index to find only
    that manager's battle ids, then loads just those battles for ball-by-ball
    analysis. Isolated from every CMU statistics table.
    """
    __tablename__ = "hitfest_manager_stats"
    id = Column(Integer, primary_key=True, autoincrement=True)
    battle_id = Column(Integer, nullable=False, index=True)
    manager_id = Column(Integer, nullable=False, index=True)   # internal User.id
    tg_id = Column(BigInteger, nullable=False)                 # Telegram id (display/mention)
    name = Column(String(64), nullable=False)                  # name AT THE TIME of the battle
    chat_id = Column(BigInteger, nullable=False)
    completed_at = Column(BigInteger, nullable=False, default=0)  # epoch secs (approx for old rows)
    season_key = Column(String(7), nullable=True)              # 'YYYY-MM'
    # ── dimensions (filters) ──
    mode = Column(String(8), nullable=True)                    # classic / street
    format = Column(String(24), nullable=True)                 # mode key (super_over, …)
    ranked = Column(Integer, nullable=False, default=0)        # 0/1
    engine = Column(String(8), nullable=True)                  # v4 / legacy
    manual_ok = Column(Integer, nullable=False, default=0)     # met the manual-play fraction
    n_players = Column(Integer, nullable=False, default=0)
    # ── batting measures (this battle) ──
    raw_runs = Column(Integer, nullable=False, default=0)      # off-bat only (no extras, no Street mult)
    credited_runs = Column(Integer, nullable=False, default=0) # total(p) incl Street bonus
    extras_team = Column(Integer, nullable=False, default=0)   # team extras, separate from batter runs
    street_bonus = Column(Integer, nullable=False, default=0)  # Street multiplier delta, separable
    balls_faced = Column(Integer, nullable=False, default=0)   # legal batter balls (wides excluded)
    sixes = Column(Integer, nullable=False, default=0)
    fours = Column(Integer, nullable=False, default=0)
    nines = Column(Integer, nullable=False, default=0)
    boundaries = Column(Integer, nullable=False, default=0)    # 4s + 6s + 9s
    boundary_runs = Column(Integer, nullable=False, default=0) # runs from boundaries (power efficiency)
    dots = Column(Integer, nullable=False, default=0)
    dismissals = Column(Integer, nullable=False, default=0)    # times out (for average)
    best_over = Column(Integer, nullable=False, default=0)     # best single-round runs
    over30 = Column(Integer, nullable=False, default=0)        # 30+ run overs
    over36 = Column(Integer, nullable=False, default=0)        # 36-RUN overs (any composition)
    six_sixes_overs = Column(Integer, nullable=False, default=0)  # six ACTUAL sixes (≠ 36 runs)
    wicketless_overs = Column(Integer, nullable=False, default=0)
    longest_six_streak = Column(Integer, nullable=False, default=0)
    longest_boundary_streak = Column(Integer, nullable=False, default=0)
    free_hit_balls = Column(Integer, nullable=False, default=0)
    free_hit_runs = Column(Integer, nullable=False, default=0)
    final_ball_runs = Column(Integer, nullable=False, default=0)
    final_ball_win = Column(Integer, nullable=False, default=0)  # outright win sealed on the final ball (Ice Cold)
    # ── competitive measures ──
    rank = Column(Integer, nullable=False, default=0)
    medal = Column(Integer, nullable=False, default=0)         # 1 gold / 2 silver / 3 bronze / 0 none
    outright_win = Column(Integer, nullable=False, default=0)  # rank 1 AND sole occupant
    shared_top = Column(Integer, nullable=False, default=0)    # rank 1 shared
    podium = Column(Integer, nullable=False, default=0)        # rank ≤ 3
    cxp = Column(Integer, nullable=False, default=0)           # actually-credited CXP
    victory_margin = Column(Integer, nullable=False, default=0)  # outright winner only
    # Topic 35: 1 when any Arcade power card was used in the battle — these rows
    # are MODIFIED gameplay and are quarantined from every standard/ranked record.
    modified = Column(Integer, nullable=False, default=0)
    # Topic 44: 1 when per-round (ball-by-ball) evidence backed this row — a 2.0
    # battle. A legacy (preview) completed record carries only trustworthy
    # aggregate totals, so its delivery/round-derived advanced stats are
    # UNAVAILABLE, never estimated: metrics that need ball evidence (raw batting
    # runs, strike rate, boundary %) exclude has_rounds = 0 rows.
    has_rounds = Column(Integer, nullable=False, default=1)
    v = Column(Integer, nullable=False, default=1)             # extraction schema version

    __table_args__ = (
        UniqueConstraint("battle_id", "manager_id", name="uq_hitfest_stat_battle_manager"),
        Index("ix_hitfest_stat_chat_time", "chat_id", "completed_at"),
        Index("ix_hitfest_stat_mgr_time", "manager_id", "completed_at"),
    )


# ── HitFest 2.0 progression & competition layer (Topics 29–33) ────────────────
# Six isolated tables on top of the fact table. All records belong to the stable
# internal MANAGER id (User.id) — never the randomly-allocated cricketers — and
# everything is derived from committed battles so it can be rebuilt. No CMU table
# is touched; HitFest's only sanctioned coupling remains global match protection
# (and the idempotent, capped community_xp_service.award_xp reward path).


class HitFestManagerProfile(Base):
    """A manager's HitFest ranked account (Topic 29): ranking points, peak, and
    the equipped cosmetic title (Topic 30). RP is independent of CMU ranking and
    of career batting statistics; it is driven only by the idempotent
    ``HitFestRankedEvent`` ledger, so re-processing a battle never double-counts.
    Provisional until the manager has played enough ranked battles (larger rating
    swings while provisional, then an established, steadier rating)."""
    __tablename__ = "hitfest_manager_profiles"
    id = Column(Integer, primary_key=True, autoincrement=True)
    manager_id = Column(Integer, nullable=False, index=True)   # internal User.id
    chat_id = Column(BigInteger, nullable=False)
    rp = Column(Integer, nullable=False, default=0)            # ranking points (floored at 0)
    peak_rp = Column(Integer, nullable=False, default=0)
    ranked_battles = Column(Integer, nullable=False, default=0)
    provisional = Column(Integer, nullable=False, default=1)   # 0/1
    equipped_title = Column(String(48), nullable=True)         # a cosmetic achievement title
    updated_at = Column(BigInteger, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("manager_id", "chat_id", name="uq_hitfest_profile_mgr_chat"),
    )


class HitFestRankedEvent(Base):
    """The idempotent RP ledger (Topic 29): one row per ranked battle × manager,
    recording the RP delta applied and the resulting rating. The unique
    ``(battle_id, manager_id)`` constraint makes ranked processing re-runnable
    (a retry inserts nothing new) and gives an auditable RP history that
    anti-exploit / long-term-behaviour checks read."""
    __tablename__ = "hitfest_ranked_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    battle_id = Column(Integer, nullable=False, index=True)
    manager_id = Column(Integer, nullable=False, index=True)   # internal User.id
    chat_id = Column(BigInteger, nullable=False)
    delta = Column(Integer, nullable=False, default=0)
    rp_after = Column(Integer, nullable=False, default=0)
    created_at = Column(BigInteger, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("battle_id", "manager_id", name="uq_hitfest_ranked_battle_manager"),
    )


class HitFestAchievement(Base):
    """A permanent cosmetic achievement unlock (Topic 30). Unlocks exactly once
    per manager (unique ``(manager_id, key)``); titles grant NO gameplay
    advantage and are purely for display/equipping. Derived from committed career
    evidence only — never fabricated."""
    __tablename__ = "hitfest_achievements"
    id = Column(Integer, primary_key=True, autoincrement=True)
    manager_id = Column(Integer, nullable=False, index=True)   # internal User.id
    chat_id = Column(BigInteger, nullable=False)
    key = Column(String(32), nullable=False)
    unlocked_at = Column(BigInteger, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("manager_id", "key", name="uq_hitfest_achievement_mgr_key"),
    )


class HitFestChallenge(Base):
    """A manager's progress on one daily/weekly challenge for one period (Topic
    31). Progress is driven only by committed battle events; ``applied_battles``
    (a JSON id list) makes each battle contribute at most once, so re-running the
    completion hook never double-counts. Rewards go through the capped, idempotent
    CXP path; ``claimed`` guards manual-claim idempotency."""
    __tablename__ = "hitfest_challenges"
    id = Column(Integer, primary_key=True, autoincrement=True)
    manager_id = Column(Integer, nullable=False, index=True)   # internal User.id
    chat_id = Column(BigInteger, nullable=False)
    period_key = Column(String(24), nullable=False)            # e.g. 'd:2026-12-12' / 'w:2026-W50'
    kind = Column(String(8), nullable=False)                   # daily / weekly
    challenge_key = Column(String(32), nullable=False)
    progress = Column(Integer, nullable=False, default=0)
    target = Column(Integer, nullable=False, default=1)
    claimed = Column(Integer, nullable=False, default=0)       # 0/1 (reward credited)
    applied_battles = Column(Text, nullable=False, default="[]")  # JSON battle-id list (idempotency)
    updated_at = Column(BigInteger, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("manager_id", "period_key", "challenge_key",
                         name="uq_hitfest_challenge_mgr_period_key"),
        Index("ix_hitfest_challenge_mgr_period", "manager_id", "period_key"),
    )


class HitFestPrediction(Base):
    """One spectator's winner prediction for one battle (Topic 33). Recorded from
    non-anonymous ``poll_answer`` updates on the HitFest prediction poll; the LAST
    vote before the poll closes wins (multiple changes = one prediction). Resolved
    at battle completion against the actual champion — cancelled/void battles
    never reach completion, so their predictions stay unresolved and are excluded.
    ``unpopular`` marks a battle whose real winner was NOT the crowd favourite
    (for the correct-unpopular-winner statistic). No wagering/entry fee anywhere."""
    __tablename__ = "hitfest_predictions"
    id = Column(Integer, primary_key=True, autoincrement=True)
    poll_id = Column(String(64), nullable=False, index=True)
    voter_tg = Column(BigInteger, nullable=False)              # Telegram id of the spectator
    predicted_tg = Column(BigInteger, nullable=False)          # manager Telegram id voted for
    battle_id = Column(Integer, nullable=False, index=True)
    chat_id = Column(BigInteger, nullable=False)
    correct = Column(Integer, nullable=False, default=0)       # 0/1 (only meaningful when resolved)
    resolved = Column(Integer, nullable=False, default=0)      # 0/1
    unpopular = Column(Integer, nullable=False, default=0)     # winner ≠ crowd favourite
    created_at = Column(BigInteger, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("poll_id", "voter_tg", name="uq_hitfest_prediction_poll_voter"),
        Index("ix_hitfest_prediction_voter", "voter_tg"),
    )


class HitFestChampionship(Base):
    """A finalized weekly-championship placement (Topic 32): permanent history and
    the Hall of Fame. Materialised lazily on the first access after a week
    boundary from the fact table (a read-only pass — career statistics are never
    erased), idempotent on ``(chat_id, week_key, manager_id)``. ``awards_json``
    carries the week's category winners (champion, Six Machine, best over, best
    predictor, People's Champion)."""
    __tablename__ = "hitfest_championships"
    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, nullable=False, index=True)
    week_key = Column(String(12), nullable=False)             # 'YYYY-Www'
    manager_id = Column(Integer, nullable=False)              # internal User.id
    tg_id = Column(BigInteger, nullable=False, default=0)
    name = Column(String(64), nullable=False, default="")
    score = Column(Float, nullable=False, default=0.0)        # normalized weekly score
    rank = Column(Integer, nullable=False, default=0)
    awards_json = Column(Text, nullable=False, default="{}")  # category winners for the week
    finalized_at = Column(BigInteger, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("chat_id", "week_key", "manager_id",
                         name="uq_hitfest_champ_chat_week_mgr"),
        Index("ix_hitfest_champ_chat_week", "chat_id", "week_key"),
    )


class HitFestAdminAction(Base):
    """A queued admin operation on a battle (Topic 38). The web dashboard only
    ever writes these rows; the bot sweeper is the EXCLUSIVE executor of the
    Telegram side, draining the queue with an atomic claim so two workers never
    run the same action. ``revision`` records the battle revision the request was
    made against (revision validation at execution time); ``attempts`` /
    ``max_attempts`` bound retries; ``status`` tracks execution.
    """
    __tablename__ = "hitfest_admin_actions"
    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, nullable=False, index=True)
    battle_id = Column(Integer, nullable=False, index=True)
    action = Column(String(32), nullable=False)        # cancel/recover/rebuild/close_poll/reconcile_lock
    params_json = Column(Text, nullable=False, default="{}")
    status = Column(String(16), nullable=False, default="queued", index=True)  # queued/claimed/done/failed
    revision = Column(Integer, nullable=False, default=-1)   # battle revision at request time (-1 = any)
    attempts = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=3)
    claimed_at = Column(BigInteger, nullable=False, default=0)
    executed_at = Column(BigInteger, nullable=False, default=0)
    result = Column(Text, nullable=False, default="")
    requested_by = Column(BigInteger, nullable=False, default=0)   # admin id (audit)
    created_at = Column(BigInteger, nullable=False, default=0)

    __table_args__ = (
        Index("ix_hitfest_admin_action_status", "status"),
        Index("ix_hitfest_admin_action_chat", "chat_id"),
    )


class HitFestRecoveryEvent(Base):
    """An append-only recovery-evidence log (Topic 42). Records restart/recovery
    decisions the bot takes autonomously — a verified-downtime grace, a route to
    interrupted/recovery, a stale-lobby close, a missed-ball auto-play — so there
    is a persistent audit trail separate from the admin-action queue (which is for
    admin-initiated operations) and the user economy ledger. Isolated, bounded,
    additive; never modifies a battle."""
    __tablename__ = "hitfest_recovery_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, nullable=False, default=0)
    battle_id = Column(Integer, nullable=False, index=True)
    kind = Column(String(24), nullable=False)          # boot_grace/interrupted/recovered/cancelled_stale/auto_timeout
    detail = Column(String(255), nullable=False, default="")
    revision = Column(Integer, nullable=False, default=-1)
    created_at = Column(BigInteger, nullable=False, default=0)

    __table_args__ = (
        Index("ix_hitfest_recovery_battle", "battle_id"),
    )
