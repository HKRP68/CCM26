"""Additive, independent daily-career records; no economy or roster writes."""
from sqlalchemy import BigInteger, Column, Index, Integer, String, Text
from database import Base


class HitSixDailyAttempt(Base):
    __tablename__ = "hitsix_daily_attempts"
    # One official result per Telegram identity per UTC calendar day, globally.
    tg_id = Column(BigInteger, primary_key=True, autoincrement=False)
    day = Column(String(10), primary_key=True)
    chat_id = Column(BigInteger, nullable=False)
    name = Column(String(100), nullable=False)
    approach = Column(String(16), nullable=False)
    rules_version = Column(Integer, nullable=False)
    created_at = Column(BigInteger, nullable=False)
    runs = Column(Integer, nullable=False)
    balls = Column(Integer, nullable=False)
    wickets = Column(Integer, nullable=False)
    sixes = Column(Integer, nullable=False)
    fours = Column(Integer, nullable=False)
    deliveries_json = Column(Text, nullable=False)
    __table_args__ = (
        Index("ix_hitsix_daily_chat_day_score", "chat_id", "day", "runs"),
    )


class HitSixTournament(Base):
    """Versioned local tournament with durable fixture/delivery evidence."""
    __tablename__ = "hitsix_tournaments"
    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, nullable=False, index=True)
    active_slot = Column(BigInteger, unique=True, nullable=True)
    status = Column(String(16), nullable=False, index=True)
    revision = Column(Integer, nullable=False, default=0)
    deadline = Column(BigInteger, nullable=False, default=0, index=True)
    state_json = Column(Text, nullable=False)


class HitSixTournamentAction(Base):
    """Website requests executed by the bot; no Telegram calls from Flask."""
    __tablename__ = "hitsix_tournament_actions"
    id = Column(Integer, primary_key=True, autoincrement=True)
    event_id = Column(Integer, nullable=True, index=True)
    chat_id = Column(BigInteger, nullable=False)
    action = Column(String(24), nullable=False)
    expected_revision = Column(Integer, nullable=True)
    params_json = Column(Text, nullable=False)
    status = Column(String(16), nullable=False, index=True)
    created_at = Column(BigInteger, nullable=False)
    claimed_at = Column(BigInteger, nullable=True)
    result = Column(Text, nullable=True)
