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



class CMUEmojiQueue(Base):
    """Durable per-bot work ledger; one lease serializes Telegram mutations."""
    __tablename__ = "cmu_emoji_queue_v3"

    bot_id = Column(BigInteger, primary_key=True, autoincrement=False)
    jobs = Column(JSON, nullable=False, default=list)
    paused = Column(Boolean, nullable=False, default=False)
    cooldown_until = Column(BigInteger, nullable=False, default=0)
    lease_token = Column(String(36), nullable=True)
    lease_until = Column(BigInteger, nullable=False, default=0)


class CMUEmojiImports(Base):
    """Imported inventories and explicit semantic overrides, independent of V2."""
    __tablename__ = "cmu_emoji_imports_v3"

    bot_id = Column(BigInteger, primary_key=True, autoincrement=False)
    inventories = Column(JSON, nullable=False, default=dict)
    mappings = Column(JSON, nullable=False, default=dict)

    history = Column(JSON, nullable=False, default=list)
