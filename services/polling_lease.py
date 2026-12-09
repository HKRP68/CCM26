"""Single polling owner per bot token, shared across processes using one DB.

A renewable DB lease works with transaction poolers. A watchdog fails closed
if ownership cannot be renewed, rather than keep accepting Telegram updates.
Never log the token; the lease key is its SHA-256 digest.
"""
import hashlib
import logging
import os
import threading
import time
import uuid

from sqlalchemy import text

logger = logging.getLogger(__name__)
TTL = 90
RENEW = 10


class PollingLease:
    def __init__(self, token, engine):
        self.engine = engine
        self.key = hashlib.sha256(token.encode()).hexdigest()
        self.owner = uuid.uuid4().hex
        self.stop = threading.Event()
        self.thread = None

    def _now(self):
        if self.engine.dialect.name == "postgresql":
            return "EXTRACT(EPOCH FROM clock_timestamp())"
        if self.engine.dialect.name == "sqlite":
            return "CAST(strftime('%s','now') AS INTEGER)"
        raise RuntimeError("Unsupported polling lease database")

    def acquire(self, wait=120):
        now = self._now()
        deadline = time.monotonic() + wait
        with self.engine.begin() as conn:
            if self.engine.dialect.name == "postgresql":
                conn.execute(text("SELECT pg_advisory_xact_lock(684321901)"))
            conn.execute(text("CREATE TABLE IF NOT EXISTS cmu_polling_leases "
                              "(token_key VARCHAR(64) PRIMARY KEY, owner VARCHAR(32) NOT NULL, "
                              "expires_at DOUBLE PRECISION NOT NULL)"))
        while True:
            with self.engine.begin() as conn:
                result = conn.execute(text(
                    f"INSERT INTO cmu_polling_leases(token_key,owner,expires_at) "
                    f"VALUES(:key,:owner,{now}+:ttl) "
                    f"ON CONFLICT(token_key) DO UPDATE SET owner=excluded.owner, "
                    f"expires_at=excluded.expires_at WHERE cmu_polling_leases.expires_at <= {now}"),
                    dict(key=self.key, owner=self.owner, ttl=TTL))
                acquired = result.rowcount == 1
            if acquired:
                self.thread = threading.Thread(target=self._watch, daemon=True,
                                               name="polling-lease")
                self.thread.start()
                logger.info("Telegram polling lease acquired")
                return True
            if time.monotonic() >= deadline:
                return False
            self.stop.wait(2)

    def renew(self):
        now = self._now()
        with self.engine.begin() as conn:
            result = conn.execute(text(
                f"UPDATE cmu_polling_leases SET expires_at={now}+:ttl "
                f"WHERE token_key=:key AND owner=:owner AND expires_at>{now}"),
                dict(key=self.key, owner=self.owner, ttl=TTL))
            return result.rowcount == 1

    def _watch(self):
        while not self.stop.wait(RENEW):
            # A separate deadline timer covers a stalled database call as well.
            killer = threading.Timer(45, self._lost)
            killer.daemon = True
            killer.start()
            try:
                if not self.renew():
                    self._lost()
            except Exception:
                logger.error("Polling lease renewal failed; stopping this process")
                self._lost()
            finally:
                killer.cancel()

    def _lost(self):
        if not self.stop.is_set():
            logger.critical("Telegram polling ownership lost; fail-closed shutdown")
            os._exit(1)

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=5)
        try:
            with self.engine.begin() as conn:
                conn.execute(text("DELETE FROM cmu_polling_leases WHERE token_key=:key AND owner=:owner"),
                             dict(key=self.key, owner=self.owner))
        except Exception:
            logger.warning("Polling lease release failed; it will expire")


async def telegram_error_handler(update, context):
    from telegram.error import Conflict
    error = context.error
    if isinstance(error, Conflict):
        logger.critical("Telegram polling conflict: another process is using this bot token; stopping polling")
        context.application.stop_running()
    else:
        logger.error("Unhandled Telegram application error: %s", type(error).__name__,
                     exc_info=(type(error), error, error.__traceback__) if error else None)
