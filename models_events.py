"""Additive storage for official Events Studio campaigns."""

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, UniqueConstraint
from sqlalchemy import event as sqlalchemy_event, func, select, update

from database import Base


class StudioTelegramTutorial(Base):
    __tablename__ = "studio_telegram_tutorials"

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True,
                     autoincrement=False)
    completed_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class StudioEvent(Base):
    __tablename__ = "studio_events"

    id = Column(Integer, primary_key=True)
    slug = Column(String(80), unique=True, nullable=False)
    command_id = Column(String(20), unique=True)
    name = Column(String(120), nullable=False)
    status = Column(String(20), nullable=False, default="draft")
    draft_number = Column(Integer, nullable=False, default=1)
    published_number = Column(Integer)
    opens_at = Column(DateTime)
    closes_at = Column(DateTime)
    paused_at = Column(DateTime)
    delay_seconds = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (Index("ix_studio_events_availability", "status", "opens_at", "closes_at"),)


class StudioAdminState(Base):
    """Wizard progress and public presentation kept outside pinned game rules."""
    __tablename__ = "studio_admin_state"

    event_id = Column(Integer, ForeignKey("studio_events.id"), primary_key=True, autoincrement=False)
    last_step = Column(String(20))
    resume_step = Column(String(20))
    completed = Column(JSON, nullable=False, default=list)
    incomplete = Column(JSON, nullable=False, default=dict)
    presentation = Column(JSON, nullable=False, default=dict)


class StudioSwitch(Base):
    """One Event Studio on/off switch set on the website."""
    __tablename__ = "studio_switches"

    key = Column(String(40), primary_key=True)
    enabled = Column(Boolean, nullable=False)
    changed_by = Column(String(100), nullable=False)
    changed_at = Column(DateTime, nullable=False)


class StudioRemovedEvent(Base):
    __tablename__ = "studio_removed_events"

    event_id = Column(Integer, ForeignKey("studio_events.id"), primary_key=True, autoincrement=False)
    previous_status = Column(String(20), nullable=False)
    previous_label = Column(String(20), nullable=False)
    removed_at = Column(DateTime, nullable=False, index=True)
    removed_by = Column(String(100), nullable=False)


class StudioIdFloor(Base):
    """Preserve SQLite IDs used by saved links, queued jobs and wallet receipts."""
    __tablename__ = "studio_id_floors"

    table_name = Column(String(64), primary_key=True)
    last_id = Column(Integer, nullable=False)


class StudioEntryReceipt(Base):
    """Permanent record of each entry charge and its optional cancellation refund."""
    __tablename__ = "studio_entry_receipts"

    ledger_id = Column(Integer, primary_key=True, autoincrement=False)
    event_id = Column(Integer, ForeignKey("studio_events.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    assets = Column(JSON, nullable=False)
    refund_on_cancel = Column(Integer, nullable=False)
    refunded_at = Column(DateTime)
    refund_ledger_id = Column(Integer)


class StudioLifecycleNotice(Base):
    __tablename__ = "studio_lifecycle_notices"

    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("studio_events.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    notice = Column(String(300), nullable=False)
    due_at = Column(DateTime, nullable=False)
    sent_at = Column(DateTime)
    attempts = Column(Integer, nullable=False, default=0)


class StudioRevision(Base):
    __tablename__ = "studio_event_revisions"

    event_id = Column(Integer, ForeignKey("studio_events.id"), primary_key=True)
    number = Column(Integer, primary_key=True)
    config = Column(JSON, nullable=False)
    actor = Column(String(100), nullable=False)
    action = Column(String(30), nullable=False)
    digest = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class StudioEnrollment(Base):
    __tablename__ = "studio_event_enrollments"

    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("studio_events.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    revision = Column(Integer, nullable=False)
    team_key = Column(String(40), nullable=False)
    mode = Column(String(25), nullable=False)
    roster = Column(JSON, nullable=False)
    match_setup = Column(JSON)
    joined_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("event_id", "user_id"),)


class StudioGame(Base):
    __tablename__ = "studio_event_games"

    id = Column(Integer, primary_key=True)
    enrollment_id = Column(Integer, ForeignKey("studio_event_enrollments.id"), nullable=False)
    fixture_key = Column(String(40), nullable=False)
    attempt = Column(Integer, nullable=False, default=1)
    status = Column(String(20), nullable=False, default="scheduled")
    version = Column(Integer, nullable=False, default=0)
    opens_at = Column(DateTime, nullable=False)
    deadline = Column(DateTime, nullable=False)
    due_at = Column(DateTime, nullable=False)
    started_at = Column(DateTime)
    retry_at = Column(DateTime)
    next_pick_at = Column(DateTime, index=True)
    failure_at = Column(DateTime)
    failure_type = Column(String(90))
    seed = Column(String(64))
    step = Column(Integer, nullable=False, default=0)
    home = Column(String(40))
    away = Column(String(40))
    tier = Column(String(15))
    state = Column(JSON)

    __table_args__ = (
        UniqueConstraint("enrollment_id", "fixture_key", "attempt"),
        Index("ix_studio_games_due", "status", "due_at", "id"),
    )


class StudioResult(Base):
    __tablename__ = "studio_event_results"

    game_id = Column(Integer, ForeignKey("studio_event_games.id"), primary_key=True)
    kind = Column(String(20), nullable=False)
    winner = Column(String(40))
    detail = Column(JSON, nullable=False)
    recorded_at = Column(DateTime, nullable=False)


class StudioEntitlement(Base):
    __tablename__ = "studio_event_entitlements"

    id = Column(Integer, primary_key=True)
    enrollment_id = Column(Integer, ForeignKey("studio_event_enrollments.id"), nullable=False)
    source = Column(String(80), nullable=False)
    game_id = Column(Integer, ForeignKey("studio_event_results.game_id"), nullable=False)
    tier = Column(String(15), nullable=False)
    assets = Column(JSON, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    claimed_at = Column(DateTime)
    # The shared ActivityLog archives old rows out of the database. The
    # entitlement is the permanent receipt and the archived entry stays linkable.
    ledger_id = Column(Integer)

    __table_args__ = (UniqueConstraint("enrollment_id", "source"),)


class StudioAudit(Base):
    __tablename__ = "studio_event_audit"

    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("studio_events.id"), nullable=False, index=True)
    actor = Column(String(100), nullable=False)
    action = Column(String(30), nullable=False)
    detail = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class StudioXPJob(Base):
    __tablename__ = "studio_event_xp_jobs"

    id = Column(Integer, primary_key=True)
    game_id = Column(Integer, ForeignKey("studio_event_results.game_id"), nullable=False)
    enrollment_id = Column(Integer, ForeignKey("studio_event_enrollments.id"), nullable=False)
    source = Column(String(40), nullable=False)
    amount = Column(Integer, nullable=False)
    daily_limit = Column(Integer, nullable=False)
    due_at = Column(DateTime, nullable=False)
    processed_at = Column(DateTime)
    outcome = Column(String(30))
    attempts = Column(Integer, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("enrollment_id", "source"),
        Index("ix_studio_cxp_due", "processed_at", "due_at", "id"),
    )


class StudioNotice(Base):
    __tablename__ = "studio_event_notices"

    id = Column(Integer, primary_key=True)
    game_id = Column(Integer, ForeignKey("studio_event_games.id"), nullable=False)
    kind = Column(String(20), nullable=False)
    offset_hours = Column(Integer, nullable=False, default=0)
    due_at = Column(DateTime, nullable=False)
    lease_until = Column(DateTime)
    completed_at = Column(DateTime)
    outcome = Column(String(20))
    attempts = Column(Integer, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("game_id", "kind", "offset_hours"),
        Index("ix_studio_notices_due", "completed_at", "due_at", "lease_until"),
    )


class StudioCompetition(Base):
    """A versioned lobby becomes the competition atomically at launch."""
    __tablename__ = "studio_competitions"

    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("studio_events.id"), nullable=False, index=True)
    revision = Column(Integer, nullable=False)
    kind = Column(String(8), nullable=False)
    command_code = Column(String(26), unique=True)
    status = Column(String(20), nullable=False, default="lobby")
    host_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    chat_id = Column(BigInteger)
    message_id = Column(BigInteger)
    invite = Column(String(32), unique=True)
    created_at = Column(DateTime, nullable=False)
    join_until = Column(DateTime, nullable=False)
    started_at = Column(DateTime)
    closed_at = Column(DateTime)
    version = Column(Integer, nullable=False, default=1)

    __table_args__ = (Index("ix_studio_competitions_due", "status", "join_until"),)


class StudioParticipant(Base):
    """Human rows reserve an event entry. AI rows have no account or wallet."""
    __tablename__ = "studio_participants"

    id = Column(Integer, primary_key=True)
    competition_id = Column(Integer, ForeignKey("studio_competitions.id"), nullable=False)
    event_id = Column(Integer, ForeignKey("studio_events.id"), nullable=False)
    revision = Column(Integer, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    team_key = Column(String(40), nullable=False)
    claimed_stars = Column(Integer, nullable=False, default=0)
    reward_tier = Column(String(15))
    joined_at = Column(DateTime, nullable=False)

    __table_args__ = (
        UniqueConstraint("competition_id", "team_key"),
        UniqueConstraint("event_id", "revision", "user_id"),
    )


class StudioFixture(Base):
    __tablename__ = "studio_fixtures"

    id = Column(Integer, primary_key=True)
    competition_id = Column(Integer, ForeignKey("studio_competitions.id"), nullable=False)
    fixture_key = Column(String(40), nullable=False)
    match_number = Column(Integer)
    telegram_command = Column(String(32), unique=True)
    home = Column(String(40))
    away = Column(String(40))
    status = Column(String(20), nullable=False)
    version = Column(Integer, nullable=False, default=0)
    opens_at = Column(DateTime, nullable=False)
    deadline = Column(DateTime, nullable=False)
    due_at = Column(DateTime, nullable=False)
    next_pick_at = Column(DateTime)
    started_at = Column(DateTime)
    failure_at = Column(DateTime)
    failure_type = Column(String(90))
    seed = Column(String(64))
    step = Column(Integer, nullable=False, default=0)
    setup = Column(JSON, nullable=False, default=dict)
    state = Column(JSON)

    __table_args__ = (
        UniqueConstraint("competition_id", "fixture_key"),
        Index("ix_studio_fixtures_due", "status", "due_at", "next_pick_at"),
    )


class StudioFixtureResult(Base):
    __tablename__ = "studio_fixture_results"

    fixture_id = Column(Integer, ForeignKey("studio_fixtures.id"), primary_key=True)
    kind = Column(String(20), nullable=False)
    winner = Column(String(40))
    detail = Column(JSON, nullable=False)
    recorded_at = Column(DateTime, nullable=False)


class StudioContribution(Base):
    __tablename__ = "studio_contributions"

    fixture_id = Column(Integer, ForeignKey("studio_fixture_results.fixture_id"), primary_key=True)
    participant_id = Column(Integer, ForeignKey("studio_participants.id"), primary_key=True, index=True)
    stage = Column(String(20), nullable=False)
    metrics = Column(JSON, nullable=False)
    performance = Column(JSON, nullable=False)


class StudioStarClaim(Base):
    """The entitlement is also the permanent receipt after claiming."""
    __tablename__ = "studio_star_claims"

    id = Column(Integer, primary_key=True)
    participant_id = Column(Integer, ForeignKey("studio_participants.id"), nullable=False)
    objective_id = Column(String(40), nullable=False)
    fixture_id = Column(Integer, ForeignKey("studio_fixture_results.fixture_id"), nullable=False)
    stars = Column(Integer, nullable=False)
    earned_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    claimed_at = Column(DateTime)
    total_at_claim = Column(Integer)

    __table_args__ = (UniqueConstraint("participant_id", "objective_id"),)


class StudioCompetitionReward(Base):
    __tablename__ = "studio_competition_rewards"

    id = Column(Integer, primary_key=True)
    participant_id = Column(Integer, ForeignKey("studio_participants.id"), nullable=False)
    source = Column(String(80), nullable=False)
    tier = Column(String(15), nullable=False)
    assets = Column(JSON, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    claimed_at = Column(DateTime)
    ledger_id = Column(Integer)

    __table_args__ = (UniqueConstraint("participant_id", "source"),)


class StudioCompetitionNotice(Base):
    __tablename__ = "studio_competition_notices"

    competition_id = Column(Integer, ForeignKey("studio_competitions.id"), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    created_at = Column(DateTime, nullable=False)
    sent_at = Column(DateTime)


class StudioFixtureNotice(Base):
    __tablename__ = "studio_fixture_notices"

    id = Column(Integer, primary_key=True)
    fixture_id = Column(Integer, ForeignKey("studio_fixtures.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    offset_hours = Column(Integer, nullable=False)
    next_attempt = Column(DateTime)
    attempts = Column(Integer, nullable=False, default=0)
    completed_at = Column(DateTime)

    __table_args__ = (UniqueConstraint("fixture_id", "user_id", "offset_hours"),)


class StudioCompetitionXP(Base):
    __tablename__ = "studio_competition_xp"

    fixture_id = Column(Integer, ForeignKey("studio_fixture_results.fixture_id"), primary_key=True)
    participant_id = Column(Integer, ForeignKey("studio_participants.id"), primary_key=True)
    amount = Column(Integer, nullable=False)
    daily_limit = Column(Integer, nullable=False)
    due_at = Column(DateTime, nullable=False)
    processed_at = Column(DateTime)
    outcome = Column(String(30))
    attempts = Column(Integer, nullable=False, default=0)

    __table_args__ = (Index("ix_studio_competition_xp_due", "processed_at", "due_at"),)


class StudioTeamPerformance(Base):
    __tablename__ = "studio_team_performance"

    fixture_id = Column(Integer, ForeignKey("studio_fixture_results.fixture_id"), primary_key=True)
    team_key = Column(String(40), primary_key=True)
    detail = Column(JSON, nullable=False)


class StudioHonourSnapshot(Base):
    __tablename__ = "studio_honour_snapshots"

    competition_id = Column(Integer, ForeignKey("studio_competitions.id"), primary_key=True)
    version = Column(Integer, primary_key=True)
    detail = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False)


class StudioManagerEntry(Base):
    __tablename__ = "studio_manager_entries"

    id = Column(Integer, primary_key=True)
    participant_id = Column(Integer, ForeignKey("studio_participants.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    source = Column(String(64), nullable=False)
    xp = Column(Integer, nullable=False)
    rating = Column(JSON)
    created_at = Column(DateTime, nullable=False)

    __table_args__ = (UniqueConstraint("participant_id", "source"),)


class StudioLobbyPolicy(Base):
    __tablename__ = "studio_lobby_policies"

    competition_id = Column(Integer, ForeignKey("studio_competitions.id"), primary_key=True)
    visibility = Column(String(12), nullable=False)
    invite_nonce = Column(String(24), nullable=False)
    ready = Column(JSON, nullable=False, default=list)
    transfer_to = Column(String(40))


class StudioGroupNotice(Base):
    __tablename__ = "studio_group_notices"

    id = Column(Integer, primary_key=True)
    competition_id = Column(Integer, ForeignKey("studio_competitions.id"), nullable=False)
    chat_id = Column(BigInteger, nullable=False)
    source = Column(String(80), nullable=False)
    text = Column(String(500), nullable=False)
    due_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    leased_at = Column(DateTime)
    sent_at = Column(DateTime)
    telegram_message_id = Column(BigInteger)
    fixture_id = Column(Integer, ForeignKey("studio_fixtures.id"))
    lead_hours = Column(Integer)
    failed_at = Column(DateTime)
    attempts = Column(Integer, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("competition_id", "source", "chat_id"),
        Index("ix_studio_group_notices_due", "sent_at", "failed_at", "due_at"),
        Index("ix_studio_group_notices_chat", "chat_id", "leased_at"),
    )


class StudioQualificationJob(Base):
    __tablename__ = "studio_qualification_jobs"

    competition_id = Column(Integer, ForeignKey("studio_competitions.id"), primary_key=True)
    result_version = Column(Integer, nullable=False, default=1)
    computed_version = Column(Integer, nullable=False, default=0)
    due_at = Column(DateTime, nullable=False)
    calculated_at = Column(DateTime)
    estimate = Column(JSON)

    __table_args__ = (Index("ix_studio_qualification_jobs_due", "due_at"),)


class StudioRewardItem(Base):
    __tablename__ = "studio_reward_items"

    reward_id = Column(Integer, ForeignKey("studio_competition_rewards.id"), primary_key=True)
    position = Column(Integer, primary_key=True)
    detail = Column(JSON, nullable=False)
    granted_at = Column(DateTime, nullable=False)


class StudioAwardMedia(Base):
    __tablename__ = "studio_award_media"

    competition_id = Column(Integer, ForeignKey("studio_competitions.id"), primary_key=True)
    due_at = Column(DateTime, nullable=False, index=True)
    attempts = Column(Integer, nullable=False, default=0)
    generated_at = Column(DateTime)
    images = Column(JSON)


class StudioAIManager(Base):
    __tablename__ = "studio_ai_managers"

    competition_id = Column(Integer, ForeignKey("studio_competitions.id"), primary_key=True)
    team_key = Column(String(40), primary_key=True)
    profile_key = Column(String(30), nullable=False)
    profile_version = Column(Integer, nullable=False)
    assignment_seed = Column(String(64), nullable=False)


class StudioStarPurchase(Base):
    """One Star Shop purchase, and the permanent receipt for the stars it spent.

    ``StudioParticipant.claimed_stars`` is never reduced: it is the historical record
    the Event Pass and the leaderboard read. Spending is counted here instead, and the
    available balance is the difference.
    """
    __tablename__ = "studio_star_purchases"

    id = Column(Integer, primary_key=True)
    participant_id = Column(Integer, ForeignKey("studio_participants.id"), nullable=False, index=True)
    event_id = Column(Integer, ForeignKey("studio_events.id"), nullable=False, index=True)
    entry_id = Column(String(40), nullable=False)
    sequence = Column(Integer, nullable=False)
    stars = Column(Integer, nullable=False)
    reward_id = Column(Integer, ForeignKey("studio_competition_rewards.id"))
    created_at = Column(DateTime, nullable=False)

    # One row per purchase of an entry by a participant, so a retried request can
    # never buy the same thing twice.
    __table_args__ = (UniqueConstraint("participant_id", "entry_id", "sequence"),)


class StudioMatchBroadcast(Base):
    """A committed CIPL card or highlight, delivered independently of the picker."""
    __tablename__ = "studio_match_broadcasts"

    id = Column(Integer, primary_key=True)
    match_kind = Column(String(12), nullable=False)
    match_id = Column(Integer, nullable=False)
    source = Column(String(48), nullable=False)
    chat_id = Column(BigInteger, nullable=False)
    payload = Column(JSON, nullable=False)
    due_at = Column(DateTime, nullable=False)
    leased_until = Column(DateTime)
    delivered_at = Column(DateTime)
    message_id = Column(BigInteger)
    attempts = Column(Integer, nullable=False, default=0)
    failure = Column(String(60))

    __table_args__ = (
        UniqueConstraint("match_kind", "match_id", "source", "chat_id"),
        Index("ix_studio_match_broadcast_due", "delivered_at", "failure", "due_at"),
    )


class StudioMatchPicker(Base):
    """Telegram picker receipt per match and chat, including each captain's setup.

    Setup receipts start at version -1 and use over_key="closed" after the setup
    controls have been replaced with the link to the live match or scorecard.
    """
    __tablename__ = "studio_match_pickers"

    match_kind = Column(String(12), primary_key=True)
    match_id = Column(Integer, primary_key=True)
    chat_id = Column(BigInteger, primary_key=True)
    version = Column(Integer, nullable=False)
    message_id = Column(BigInteger)
    over_key = Column(String(24))


class StudioLobbyCard(Base):
    """A group message reflecting the last delivered version of a shared lobby."""
    __tablename__ = "studio_lobby_cards"

    competition_id = Column(Integer, ForeignKey("studio_competitions.id"), primary_key=True)
    delivered_version = Column(Integer, nullable=False, default=0)
    due_at = Column(DateTime, nullable=False, index=True)
    leased_until = Column(DateTime)
    attempts = Column(Integer, nullable=False, default=0)
    failure = Column(String(60))


STUDIO_EXTERNAL_IDS = (StudioEvent, StudioEnrollment, StudioGame, StudioCompetition, StudioParticipant,
                       StudioFixture, StudioEntitlement, StudioCompetitionReward, StudioNotice,
                       StudioLifecycleNotice, StudioGroupNotice, StudioMatchBroadcast)


def _assign_sqlite_id(mapper, connection, row):
    if connection.dialect.name != "sqlite" or row.id is not None:
        return
    table = mapper.local_table
    key = StudioIdFloor.table_name == table.name
    # Once an ID has been purged, automatic SQLite row IDs can reuse it. Keep
    # assigning above both the saved high-water mark and all current rows.
    result = connection.execute(update(StudioIdFloor).where(key).values(last_id=func.max(
        StudioIdFloor.last_id, select(func.coalesce(func.max(table.c.id), 0)).scalar_subquery()) + 1))
    if result.rowcount:
        row.id = connection.scalar(select(StudioIdFloor.last_id).where(key))


for _model in STUDIO_EXTERNAL_IDS:
    sqlalchemy_event.listen(_model, "before_insert", _assign_sqlite_id)


class StudioAnnouncement(Base):
    """The one launch post of an event. The website queues it and the bot sends it."""
    __tablename__ = "studio_announcements"

    event_id = Column(Integer, ForeignKey("studio_events.id"), primary_key=True, autoincrement=False)
    status = Column(String(12), nullable=False, default="queued")  # queued, sending, sent, failed, cancelled
    at_open = Column(Integer, nullable=False, default=0)
    due_at = Column(DateTime, nullable=False, index=True)
    leased_until = Column(DateTime)
    attempts = Column(Integer, nullable=False, default=0)
    chat_id = Column(BigInteger)
    message_id = Column(BigInteger)
    failure = Column(String(40))
    requested_by = Column(String(100), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    sent_at = Column(DateTime)


class StudioClaimNotice(Base):
    """One "your rewards expire soon" message per player and event."""
    __tablename__ = "studio_claim_notices"

    event_id = Column(Integer, ForeignKey("studio_events.id"), primary_key=True, autoincrement=False)
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True, autoincrement=False)
    due_at = Column(DateTime, nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    completed_at = Column(DateTime)
    outcome = Column(String(12))
