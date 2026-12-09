"""Isolated HitFest persistence; nullable unique slot reserves one live game per chat."""
from sqlalchemy import BigInteger, Column, Integer, String, Text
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
