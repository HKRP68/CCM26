"""World Tour records. Kept apart from Match, ranked play and career stats."""
from sqlalchemy import (BigInteger, Boolean, Column, DateTime, ForeignKey, Index, Integer,
                        String, Text, UniqueConstraint)

from database import Base


class WorldTourCaptain(Base):
    """One captain's tour: the ladder in JSON, and what the world table sorts by."""
    __tablename__ = "world_tour_captains"
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True, autoincrement=False)
    stars = Column(Integer, nullable=False, default=0)
    titles = Column(Integer, nullable=False, default=0)
    played = Column(Integer, nullable=False, default=0)
    won = Column(Integer, nullable=False, default=0)
    crown = Column(Boolean, nullable=False, default=False)
    # When the last star was won: of two captains level on stars, the first there leads.
    starred_at = Column(DateTime, nullable=True)
    progress_json = Column(Text, nullable=False, default="{}")
    revision = Column(Integer, nullable=False)
    __mapper_args__ = {"version_id_col": revision}
    __table_args__ = (Index("ix_world_tour_table", "stars", "titles"),)


class WorldTourGame(Base):
    """The saved match of a captain in one slot: t20, odi, test or daily.

    The row is used again for the next match, so the table never grows past four
    rows a captain, and ``revision`` never goes back: a button of an old match can
    not touch a new one.
    """
    __tablename__ = "world_tour_games"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    slot = Column(String(8), nullable=False)
    status = Column(String(8), nullable=False)          # live or done
    state_json = Column(Text, nullable=False)
    changed_at = Column(DateTime, nullable=False)
    revision = Column(Integer, nullable=False)
    __mapper_args__ = {"version_id_col": revision}
    __table_args__ = (UniqueConstraint("user_id", "slot", name="uq_world_tour_slot"),)


class WorldTourResult(Base):
    """One line for each match. A daily chase writes its line when it starts."""
    __tablename__ = "world_tour_results"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    at = Column(DateTime, nullable=False)
    fmt = Column(String(8), nullable=False)
    stage = Column(String(16), nullable=True)
    level = Column(Integer, nullable=False, default=0)
    day = Column(Integer, nullable=True)                # the number of a daily chase
    outcome = Column(String(8), nullable=True)          # null while a daily is being played
    detail = Column(String(120), nullable=True)
    metric = Column(Integer, nullable=True)             # daily: balls left, or runs short
    stars = Column(Integer, nullable=False, default=0)
    coins = Column(Integer, nullable=False, default=0)
    top_name = Column(String(80), nullable=True)
    top_runs = Column(Integer, nullable=True)
    top_balls = Column(Integer, nullable=True)
    best_name = Column(String(80), nullable=True)
    best_wickets = Column(Integer, nullable=True)
    best_runs = Column(Integer, nullable=True)
    __table_args__ = (
        UniqueConstraint("user_id", "day", name="uq_world_tour_day"),
        Index("ix_world_tour_history", "user_id", "at"),
        Index("ix_world_tour_daily", "day", "metric"),
        Index("ix_world_tour_bat", "fmt", "top_runs"),
        Index("ix_world_tour_bowl", "fmt", "best_wickets"),
    )
