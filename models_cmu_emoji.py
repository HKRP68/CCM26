"""Persistent per-bot delivery custom emoji registry (additive table)."""
from sqlalchemy import BigInteger, Boolean, Column, JSON, String
from database import Base


class CMUEmojiPack(Base):
    __tablename__ = "cmu_emoji_packs"

    bot_id = Column(BigInteger, primary_key=True, autoincrement=False)
    name = Column(String(64), nullable=False)
    ids = Column(JSON, nullable=False)



class CMUStudioPack(Base):
    """One selected published variant per bot and catalog pack."""
    __tablename__ = "cmu_studio_packs"

    bot_id = Column(BigInteger, primary_key=True, autoincrement=False)
    slug = Column(String(32), primary_key=True)
    name = Column(String(64), nullable=False)
    format = Column(String(12), nullable=False)
    ids = Column(JSON, nullable=False)
    enabled = Column(Boolean, nullable=False, default=False)
