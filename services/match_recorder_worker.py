"""Run separately: python -m services.match_recorder_worker.

Shares only the database queue, not the gameplay event loop or bot token.
No getUpdates polling, no webhook, no gameplay commands. One worker per group.
"""
import asyncio
import logging
import os
from datetime import datetime,timedelta
from io import BytesIO
from uuid import uuid4

from services.match_recorder import decode, render_text
logger=logging.getLogger(__name__)
LEASE_SECONDS=600
MAX_ATTEMPTS=12


def claim(prefer_final=True):
    from database import get_session
    from models import MatchRecorderJob as Job
    session=get_session()
    now=datetime.utcnow()
    try:
        if session.get_bind().dialect.name=="sqlite":
            from sqlalchemy import text
            session.execute(text("BEGIN IMMEDIATE"))
        due=session.query(Job).filter(Job.status.in_(("pending","sending")),Job.due_at<=now)
        due.filter(Job.attempts>=MAX_ATTEMPTS).update({"status":"failed","last_error":"RetryLimit","lease":None},synchronize_session=False)
        from sqlalchemy import case
        # Final artifacts outrank live snapshots, but every fifth claim can
        # service the oldest due job to avoid starving over evidence.
        ordering = [Job.created_at, Job.match_id, Job.event_key]
        if prefer_final:
            ordering.insert(0, case((Job.kind == "image", 0), (Job.kind == "final", 1), else_=2))
        row=due.filter(Job.attempts<MAX_ATTEMPTS).order_by(*ordering).with_for_update(skip_locked=True).first()
        if not row:
            session.commit()
            return None
        row.status="sending";row.attempts+=1;row.lease=uuid4().hex
        row.due_at=now+timedelta(seconds=LEASE_SECONDS)
        job=dict(mid=row.match_id,key=row.event_key,kind=row.kind,payload=row.payload,digest=row.digest,
                 lease=row.lease,attempts=row.attempts)
        session.commit()
        return job
    finally:
        session.close()


def backfill_final_images(limit=100, *, event_key='FINAL-IMAGE', kind='image'):
    """Reuse immutable final TXT payloads, never replay gameplay or accounting."""
    from database import get_session
    from models import MatchRecorderJob as Job
    from services.match_recorder import images_enabled
    from sqlalchemy.orm import aliased
    from sqlalchemy import exists, select, literal
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    if kind == 'image' and not images_enabled():
        return 0
    if kind == 'bundle' and os.getenv('RECORDER_ARCHIVE_BUNDLE','1').lower() not in ('1','true','yes','on'):
        return 0
    session = get_session()
    try:
        other = aliased(Job)
        missing = ~exists().where(other.match_id == Job.match_id,
                                   other.event_key == event_key)
        now = datetime.utcnow()
        source = (select(Job.match_id, literal(event_key), Job.tournament_id,
                         literal(kind), Job.payload, Job.digest, literal(now),
                         literal(now), literal("pending"), literal(0))
                  .where(Job.event_key == "FINAL-TXT", Job.kind == "final", missing)
                  .order_by(Job.created_at, Job.match_id).limit(limit))
        insert = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
        result = session.execute(insert(Job).from_select(
            ["match_id", "event_key", "tournament_id", "kind", "payload", "digest",
             "created_at", "due_at", "status", "attempts"], source
        ).on_conflict_do_nothing(index_elements=["match_id", "event_key"]))
        session.commit()
        return result.rowcount
    finally:
        session.close()


def finish(job,chat_id,message_id=None,file_id=None,error=None,delay=None):
    from database import get_session
    from models import MatchRecorderJob as Job
    session=get_session()
    try:
        row=session.get(Job,(job["mid"],job["key"]),with_for_update=True)
        if not row or row.lease!=job["lease"]:
            return
        row.lease=None
        if error:
            row.last_error=error[:100]
            row.status="failed" if row.attempts>=MAX_ATTEMPTS else "pending"
            row.due_at=datetime.utcnow()+timedelta(seconds=delay or min(900,5*2**row.attempts))
        else:
            row.status="sent";row.last_error=None
            row.telegram_message_id=message_id;row.telegram_file_id=file_id
            row.destination_chat_id=chat_id
        session.commit()
    finally:
        session.close()


def _image(data):
    from services.recorder_summary_image import render_summary
    return render_summary(data)


async def deliver(bot,chat_id,topic,job):
    data=await asyncio.to_thread(decode,job["payload"],job["digest"])
    state=data["state"];mid=job["mid"];key=job["key"]
    if str(state.get("match_id"))!=str(mid):
        raise ValueError("Checkpoint identity mismatch")
    identity=data.get("identity") or f"MatchNo{mid}"
    caption=(f"CMU {identity} · T{state.get('tournament_id') or 'N/A'} · {key}\n"
             f"{state.get('bat_team_name','Batting')} {state.get('total_runs','?')}/{state.get('total_wickets','?')} "
             f"vs {state.get('bowl_team_name','Bowling')}")[:1024]
    kwargs={"message_thread_id":topic} if topic else {}
    if job["kind"]=="image":
        png=await asyncio.to_thread(_image,data)
        if not png:
            raise RuntimeError("SummaryRendererUnavailable")
        result_line = str(data.get("result_text") or "")
        if result_line:
            caption = (caption + "\n" + result_line)[:1024]
        msg=await bot.send_photo(chat_id,photo=png,caption=caption,**kwargs)
        return msg.message_id,msg.photo[-1].file_id
    if job["kind"] == "bundle":
        from services.recorder_archive import build_package
        archive = await asyncio.to_thread(build_package, mid, data)
        msg = await bot.send_document(chat_id, document=BytesIO(archive),
                                      filename=f"{identity}_archive.zip", caption=caption, **kwargs)
        return msg.message_id, msg.document.file_id
    content=await asyncio.to_thread(render_text,mid,job["kind"],data)
    filename=f"{identity}_{key}.txt"
    msg=await bot.send_document(chat_id,document=BytesIO(content.encode("utf-8")),
        filename=filename,caption=caption,**kwargs)
    return msg.message_id,msg.document.file_id


async def _maintenance(worker_id):
    from services import recorder_control as control, recorder_backup as backup
    import time
    task = None
    next_backup = 0.0
    next_audit = 0.0
    audit_task = None
    status = "not_configured"
    try:
        while True:
            if task is not None and task.done():
                try:
                    task.result()
                    status = "batch_ok"
                    next_backup = time.monotonic() + 30
                except Exception as exc:
                    logger.warning("Recorder backup batch failed: %s", type(exc).__name__)
                    status = "error"
                    next_backup = time.monotonic() + 120
                task = None
            if backup.configured() and task is None and time.monotonic() >= next_backup:
                status = "running"
                task = asyncio.create_task(asyncio.to_thread(backup.backup_batch))
            if audit_task is not None and audit_task.done():
                try:
                    audit_task.result()
                except Exception as exc:
                    logger.warning("Recorder integrity audit failed: %s", type(exc).__name__)
                audit_task = None
                next_audit = time.monotonic() + 120
            if audit_task is None and time.monotonic() >= next_audit:
                audit_task = asyncio.create_task(asyncio.to_thread(control.audit_batch))
            try:
                await asyncio.to_thread(control.beat, worker_id, "online", status)
            except Exception as exc:
                logger.warning("Recorder heartbeat failed: %s", type(exc).__name__)
            await asyncio.sleep(15)
    finally:
        if task is not None:
            task.cancel()
        if audit_task is not None:
            audit_task.cancel()
        try:
            await asyncio.to_thread(control.beat, worker_id, "stopped", status)
        except Exception:
            pass


async def run():
    from telegram import Bot
    from telegram.error import RetryAfter
    from services.match_recorder import enabled
    token=os.getenv("MATCH_RECORDER_BOT_TOKEN","").strip()
    if not enabled() or not token or token==os.getenv("BOT_TOKEN","").strip():
        raise RuntimeError("Enable recorder and configure its own separate bot token.")
    chat_id=int(os.environ["MATCH_RECORDER_CHAT_ID"])
    if chat_id>=0:
        raise RuntimeError("Recorder destination must be a private archive group/channel.")
    topic=int(os.getenv("MATCH_RECORDER_THREAD_ID","0") or "0")
    # Only the main application initializes/migrates the database.
    async with Bot(token=token) as bot:
        destination=await bot.get_chat(chat_id)
        if getattr(destination,"username",None):
            raise RuntimeError("Refusing to mirror matches into a public chat.")
        logger.info("Master recorder started for private archive destination")
        from services import recorder_control
        await asyncio.to_thread(recorder_control.initialize)
        maintenance = asyncio.create_task(_maintenance(uuid4().hex))
        try:
            await _delivery_loop(bot, chat_id, topic)
        finally:
            maintenance.cancel()
            await asyncio.gather(maintenance, return_exceptions=True)


async def _delivery_loop(bot, chat_id, topic):
        from telegram.error import RetryAfter
        next_backfill = 0.0
        claims = 0
        while True:
            try:
                import time
                if time.monotonic() >= next_backfill:
                    try:
                        added = await asyncio.to_thread(backfill_final_images)
                        bundles = await asyncio.to_thread(backfill_final_images, event_key="FINAL-BUNDLE", kind="bundle")
                        if bundles > 0:
                            logger.info("Recorder queued %s final archive packages", bundles)
                        if added > 0:
                            logger.info("Recorder queued %s missing final images from archived evidence", added)
                    except Exception as exc:
                        logger.warning("Recorder image reconciliation failed: %s", type(exc).__name__)
                    next_backfill = time.monotonic() + 60
                job=await asyncio.to_thread(claim, claims % 5 != 4)
                if not job:
                    await asyncio.sleep(5)
                    continue
                claims += 1
                try:
                    mid,fid=await asyncio.wait_for(deliver(bot,chat_id,topic,job),timeout=120)
                except RetryAfter as exc:
                    delay=exc.retry_after
                    if hasattr(delay,"total_seconds"):
                        delay=delay.total_seconds()
                    delay=max(5,int(delay)+1)
                    await asyncio.to_thread(finish,job,chat_id,error="RetryAfter",delay=delay)
                    await asyncio.sleep(delay)
                except Exception as exc:
                    # Do not log request URLs or tokens.
                    logger.warning("Recorder delivery failed match=%s event=%s type=%s",job["mid"],job["key"],type(exc).__name__)
                    await asyncio.to_thread(finish,job,chat_id,error=type(exc).__name__)
                else:
                    await asyncio.to_thread(finish,job,chat_id,message_id=mid,file_id=fid)
                # Private group sustained flood limit is roughly 20 messages/min.
                await asyncio.sleep(3.2)
            except Exception as exc:
                logger.warning("Recorder queue operation failed: %s",type(exc).__name__)
                await asyncio.sleep(10)


if __name__=="__main__":
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(run())
