"""Persistent per-bot delivery custom emoji registry (additive table)."""
from sqlalchemy import BigInteger, Column, JSON, String
from database import Base


class CMUEmojiPack(Base):
    __tablename__ = "cmu_emoji_packs"

    bot_id = Column(BigInteger, primary_key=True, autoincrement=False)
    name = Column(String(64), nullable=False)
    ids = Column(JSON, nullable=False)
