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


def claim():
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
        row=due.filter(Job.attempts<MAX_ATTEMPTS).order_by(Job.created_at,Job.match_id,Job.event_key).with_for_update(skip_locked=True).first()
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
    from handlers.cipl_play import _build_cipl_summary_image
    return _build_cipl_summary_image(data["state"],data["result"])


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
        msg=await bot.send_photo(chat_id,photo=png,caption=caption,**kwargs)
        return msg.message_id,msg.photo[-1].file_id
    content=await asyncio.to_thread(render_text,mid,job["kind"],data)
    filename=f"{identity}_{key}.txt"
    msg=await bot.send_document(chat_id,document=BytesIO(content.encode("utf-8")),
        filename=filename,caption=caption,**kwargs)
    return msg.message_id,msg.document.file_id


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
        while True:
            try:
                job=await asyncio.to_thread(claim)
                if not job:
                    await asyncio.sleep(5)
                    continue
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
