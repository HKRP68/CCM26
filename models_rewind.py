"""Additive, independent Rewind records. Never part of a Match or a roster."""
from sqlalchemy import BigInteger, Boolean, Column, ForeignKey, Index, Integer, String, Text
from database import Base


class RewindGame(Base):
    __tablename__ = "rewind_2026_games"
    id = Column(Integer, primary_key=True)
    day = Column(Integer, nullable=False)
    chat_id = Column(BigInteger, nullable=False)
    status = Column(String(12), nullable=False, index=True)
    changed_at = Column(BigInteger, nullable=False)
    state_json = Column(Text, nullable=False)
    revision = Column(Integer, nullable=False)
    # SQLAlchemy includes the loaded revision in every UPDATE predicate.
    __mapper_args__ = {"version_id_col": revision}


class RewindEntry(Base):
    __tablename__ = "rewind_2026_entries"
    tg = Column(BigInteger, primary_key=True, autoincrement=False)
    day = Column(Integer, primary_key=True, autoincrement=False)
    game_id = Column(Integer, ForeignKey("rewind_2026_games.id"), nullable=False, index=True)
    name = Column(String(80), nullable=False)
    # A null outcome is a reservation, never a medal or leaderboard entry.
    outcome = Column(String(8))
    runs = Column(Integer)
    balls = Column(Integer)
    wickets = Column(Integer)
    fours = Column(Integer)
    sixes = Column(Integer)
    last_ball = Column(Boolean)
    metric = Column(Integer)
    __table_args__ = (Index("ix_rewind_2026_daily", "day", "metric"),)


class RewindNote(Base):
    # Kept out of all game, summary, graphic and leaderboard queries.
    __tablename__ = "rewind_2026_notes"
    tg = Column(BigInteger, primary_key=True, autoincrement=False)
    message = Column(String(180), nullable=False)


class RewindClock(Base):
    """Only edit a countdown explicitly requested in this chat."""
    __tablename__ = "rewind_2026_clocks"
    chat_id = Column(BigInteger, primary_key=True, autoincrement=False)
    message_id = Column(BigInteger, nullable=False)
    remaining = Column(Integer, nullable=False)


class RewindReminder(Base):
    """One durable delivery reservation per captain, chapter date and slot."""
    __tablename__ = "rewind_2026_reminders"
    tg = Column(BigInteger, primary_key=True, autoincrement=False)
    day = Column(Integer, primary_key=True, autoincrement=False)
    slot = Column(Integer, primary_key=True, autoincrement=False)


class RewindPrizeSettlement(Base):
    """Single transaction marker for the frozen overall standings."""
    __tablename__ = "rewind_2026_prize_settlement"
    id = Column(Integer, primary_key=True, autoincrement=False)
    frozen_at = Column(BigInteger, nullable=False)


class RewindPrize(Base):
    """The award survives opening the pack, so it can never be granted twice."""
    __tablename__ = "rewind_2026_prizes"
    rank = Column(Integer, primary_key=True, autoincrement=False)
    tg = Column(BigInteger, nullable=False, unique=True)
    name = Column(String(80), nullable=False)
    wins = Column(Integer, nullable=False)
    target = Column(Integer, nullable=False)
    pack_name = Column(String(100), nullable=False)
    inventory_id = Column(Integer, nullable=True)
    paid_at = Column(BigInteger, nullable=True)
