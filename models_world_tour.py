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
    """The saved match of a captain in one slot (``store.SLOTS``).

    The row is used again for the next match, so the table never grows past one
    row a slot, and ``revision`` never goes back: a button of an old match can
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
    """One line for each match. A daily and a boss write theirs when they start; the
    attempts of a boss week share one line, which keeps the best."""
    __tablename__ = "world_tour_results"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    at = Column(DateTime, nullable=False)
    fmt = Column(String(8), nullable=False)
    stage = Column(String(16), nullable=True)
    level = Column(Integer, nullable=False, default=0)
    day = Column(Integer, nullable=True)                # the number of a daily chase
    week = Column(Integer, nullable=True)               # the number of a weekly boss
    tries = Column(Integer, nullable=False, default=0)  # boss: attempts started this week
    outcome = Column(String(8), nullable=True)          # null until a daily or boss is finished
    detail = Column(String(120), nullable=True)
    metric = Column(Integer, nullable=True)             # what a board sorts by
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
        UniqueConstraint("user_id", "week", name="uq_world_tour_week"),
        Index("ix_world_tour_daily", "day", "metric"),
        Index("ix_world_tour_boss", "week", "metric"),
        Index("ix_world_tour_bat", "fmt", "top_runs"),
        Index("ix_world_tour_bowl", "fmt", "best_wickets"),
    )


class WorldTourReminder(Base):
    """A captain who asked for a message in the evening, and the last day it was sent."""
    __tablename__ = "world_tour_reminders"
    tg = Column(BigInteger, primary_key=True, autoincrement=False)
    sent = Column(Integer, nullable=False, default=0)


class WorldTourDuel(Base):
    """Two captains, the same ten overs, one attempt each. The bigger result wins."""
    __tablename__ = "world_tour_duels"
    id = Column(Integer, primary_key=True)
    token = Column(String(16), nullable=False, unique=True)     # in links, so not to be guessed
    stage = Column(String(16), nullable=False)
    lent = Column(Boolean, nullable=False, default=False)       # both play the same given side
    host_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    guest_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    at = Column(DateTime, nullable=False)                       # made, then accepted
    status = Column(String(8), nullable=False, default="open")  # open, won, tied or over
    winner_id = Column(Integer, nullable=True)
    host_started = Column(Boolean, nullable=False, default=False)
    guest_started = Column(Boolean, nullable=False, default=False)
    host_metric = Column(Integer, nullable=True)
    guest_metric = Column(Integer, nullable=True)
    host_detail = Column(String(120), nullable=True)
    guest_detail = Column(String(120), nullable=True)
    revision = Column(Integer, nullable=False)
    __mapper_args__ = {"version_id_col": revision}


class WorldTourThrone(Base):
    """A cup winner's XI that other captains may challenge, and how it has done."""
    __tablename__ = "world_tour_thrones"
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True, autoincrement=False)
    at = Column(DateTime, nullable=False)                       # the XI was named
    active = Column(Boolean, nullable=False, default=True)
    pitch = Column(String(16), nullable=False)
    xi_json = Column(Text, nullable=False)
    defended = Column(Integer, nullable=False, default=0)
    lost = Column(Integer, nullable=False, default=0)
    streak = Column(Integer, nullable=False, default=0)         # unbeaten now
    best = Column(Integer, nullable=False, default=0)
    told = Column(Integer, nullable=False, default=0)           # the last day its captain got a message
    __table_args__ = (Index("ix_world_tour_thrones", "active", "streak", "defended"),)


class WorldTourSiege(Base):
    """One attempt at a champion XI: one a day for each captain and champion."""
    __tablename__ = "world_tour_sieges"
    id = Column(Integer, primary_key=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    day = Column(Integer, nullable=False)
    at = Column(DateTime, nullable=False)
    outcome = Column(String(8), nullable=True)                  # the challenger's; null while it is played
    detail = Column(String(120), nullable=True)
    __table_args__ = (UniqueConstraint("owner_id", "user_id", "day", name="uq_world_tour_siege"),
                      Index("ix_world_tour_siege_owner", "owner_id", "at"))
