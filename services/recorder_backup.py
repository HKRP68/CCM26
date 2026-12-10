"""Optional independent encrypted S3-compatible backup of recorder evidence.

The main bot never performs network backup I/O. Back up immutable outbox
payloads independently of Telegram delivery, including already sent jobs.
Credentials are deployment secrets; raw checkpoints never enter Telegram.
"""
import base64
import hashlib
import json
import os
from datetime import datetime, timedelta
from sqlalchemy import select, exists, or_, and_, delete
from services.recorder_control import backup_receipts, backup_attempts, upsert


def configured():
    return bool(os.getenv("RECORDER_BACKUP_BUCKET") and os.getenv("RECORDER_BACKUP_KEY"))


def _client():
    import boto3
    from botocore.config import Config
    return boto3.client("s3", endpoint_url=os.getenv("RECORDER_BACKUP_ENDPOINT") or None,
                        config=Config(connect_timeout=5, read_timeout=15,
                                      retries={"max_attempts": 2, "mode": "standard"}))


def backup_batch(limit=10):
    if not configured():
        return 0
    from cryptography.fernet import Fernet
    from database import engine, get_session
    from models import MatchRecorderJob as Job
    from services.match_recorder import decode
    cipher = Fernet(os.environ["RECORDER_BACKUP_KEY"].encode("ascii"))
    bucket = os.environ["RECORDER_BACKUP_BUCKET"]
    prefix = os.getenv("RECORDER_BACKUP_PREFIX", "cmu-recorder").strip("/")
    client = _client()
    db = get_session()
    try:
        missing = ~exists().where(backup_receipts.c.match_id == Job.match_id,
            backup_receipts.c.event_key == Job.event_key, backup_receipts.c.digest == Job.digest)
        identity = and_(backup_attempts.c.match_id == Job.match_id,
                        backup_attempts.c.event_key == Job.event_key,
                        backup_attempts.c.digest == Job.digest)
        rows = db.execute(select(Job.match_id, Job.event_key, Job.digest, Job.payload,
                                 Job.kind, Job.tournament_id, backup_attempts.c.attempts)
                          .outerjoin(backup_attempts, identity)
                          .where(missing, or_(backup_attempts.c.next_attempt_at.is_(None),
                                             backup_attempts.c.next_attempt_at <= datetime.utcnow()))
                          .order_by(Job.created_at, Job.match_id).limit(limit)).all()
    finally:
        db.close()
    count = 0
    errors = 0
    for mid, key, digest, payload, kind, tid, previous_attempts in rows:
        try:
            data = decode(payload, digest)
            if str(data["state"].get("match_id")) != str(mid):
                raise ValueError("identity mismatch")
            envelope = json.dumps(dict(version=1, match_id=mid, event_key=key,
                kind=kind, tournament_id=tid, digest=digest,
                payload=base64.b64encode(payload).decode("ascii")), separators=(",", ":")).encode()
            encrypted = cipher.encrypt(envelope)
            checksum = hashlib.sha256(encrypted).hexdigest()
            # Digest-derived paths and receipts are safe to retry. A crash
            # after put but before receipt may overwrite the same object.
            object_key = f"{prefix}/{mid}/{key}-{digest}.fernet"
            client.put_object(Bucket=bucket, Key=object_key, Body=encrypted,
                              ContentType="application/octet-stream",
                              Metadata={"cipher-sha256": checksum})
            response = client.get_object(Bucket=bucket, Key=object_key)
            body = response["Body"]
            try:
                downloaded = body.read(len(encrypted)+1)
            finally:
                body.close()
            if hashlib.sha256(downloaded).hexdigest() != checksum or cipher.decrypt(downloaded) != envelope:
                raise ValueError("remote backup verification failed")
            with engine.begin() as conn:
                upsert(conn, backup_receipts, dict(match_id=mid,event_key=key,digest=digest,
                    object_key=object_key,cipher_sha256=checksum,verified_at=datetime.utcnow()),
                    ["match_id","event_key","digest"])
                conn.execute(delete(backup_attempts).where(backup_attempts.c.match_id==mid,
                    backup_attempts.c.event_key==key, backup_attempts.c.digest==digest))
            count += 1
        except Exception as exc:
            # Don't expose URLs, credentials, or raw match evidence.
            import logging
            logging.getLogger(__name__).warning("Recorder backup failed match=%s event=%s type=%s",
                                                mid,key,type(exc).__name__)
            errors += 1
            attempts = (previous_attempts or 0) + 1
            delay = min(86400, 60 * 2 ** min(attempts, 11))
            with engine.begin() as conn:
                upsert(conn, backup_attempts, dict(match_id=mid,event_key=key,digest=digest,
                    attempts=attempts,next_attempt_at=datetime.utcnow()+timedelta(seconds=delay),
                    error=type(exc).__name__[:100]), ["match_id","event_key","digest"])
    if errors:
        raise RuntimeError("One or more backup records could not be verified")
    return count
