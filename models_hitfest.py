"""Isolated HitFest persistence; nullable unique slot reserves one live game per chat."""
from sqlalchemy import BigInteger, Column, Index, Integer, String, Text, UniqueConstraint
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
    # ── competitive measures ──
    rank = Column(Integer, nullable=False, default=0)
    medal = Column(Integer, nullable=False, default=0)         # 1 gold / 2 silver / 3 bronze / 0 none
    outright_win = Column(Integer, nullable=False, default=0)  # rank 1 AND sole occupant
    shared_top = Column(Integer, nullable=False, default=0)    # rank 1 shared
    podium = Column(Integer, nullable=False, default=0)        # rank ≤ 3
    cxp = Column(Integer, nullable=False, default=0)           # actually-credited CXP
    victory_margin = Column(Integer, nullable=False, default=0)  # outright winner only
    v = Column(Integer, nullable=False, default=1)             # extraction schema version

    __table_args__ = (
        UniqueConstraint("battle_id", "manager_id", name="uq_hitfest_stat_battle_manager"),
        Index("ix_hitfest_stat_chat_time", "chat_id", "completed_at"),
        Index("ix_hitfest_stat_mgr_time", "manager_id", "completed_at"),
    )
