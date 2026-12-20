"""Restart-safe Studio V3 publishing. One bounded step per scheduler tick.

The ledger lives in the existing SQLAlchemy database (Neon in production).
No transaction is held across Telegram requests. Only complete verified sets
are synced to the V2 registry. Uploaded file IDs are durable, not public emoji IDs.
"""
import asyncio
from copy import deepcopy
import logging
import math
import time
from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from telegram import InputFile, InputSticker
from telegram.error import BadRequest, RetryAfter, TelegramError, NetworkError

from services import cmu_emoji_pack as legacy, cmu_emoji_studio as studio
from services.cmu_emoji_catalog import PACKS, FORMATS

logger = logging.getLogger(__name__)
ART_VERSION = 1  # Bump when built-in artwork generators change.
LEASE_SECONDS = 360
STEP_TIMEOUT = 240
STEP_SPACING = 10
MAX_JOBS = 40
MAX_FAILURES = 5
TERMINAL = {"done", "failed", "cancelled"}


def now():
    return math.ceil(time.time())


def _row(session, bot_id):
    from models_cmu_emoji import CMUEmojiQueue
    row = session.get(CMUEmojiQueue, bot_id, with_for_update=True)
    if row is None:
        row = CMUEmojiQueue(bot_id=bot_id, jobs=[], paused=False,
                           cooldown_until=0, lease_until=0)
        session.add(row)
        session.flush()
    return row


def _mutate(bot_id, fn):
    from database import get_session
    for attempt in range(2):
        try:
            with get_session() as session:
                row = _row(session, bot_id)
                result = fn(session, row)
                session.commit()
                return result
        except IntegrityError:
            if attempt:
                raise


def enqueue(bot_id, owner, slug, fmt, mode):
    if slug not in PACKS or fmt not in FORMATS or mode not in {"queued", "direct"}:
        raise ValueError("Unknown pack, format or publishing mode.")
    def change(session, row):
        jobs = deepcopy(row.jobs)
        for job in jobs:
            if job["slug"] == slug and job["fmt"] == fmt and job["status"] not in TERMINAL:
                return job["id"], False
        while len(jobs) >= MAX_JOBS:
            old = next((j for j in jobs if j["status"] in TERMINAL), None)
            if old is None:
                raise ValueError("Queue is full.")
            jobs.remove(old)
        job = {"id": uuid4().hex[:12], "owner": owner, "slug": slug, "fmt": fmt,
               "mode": mode, "art_version": ART_VERSION, "files": {},
               "phase": "lookup", "status": "queued", "due": now(),
               "failures": 0, "detail": ""}
        jobs.append(job)
        row.jobs = jobs
        return job["id"], True
    return _mutate(bot_id, change)


def snapshot(bot_id):
    from database import get_session
    from models_cmu_emoji import CMUEmojiQueue
    with get_session() as session:
        row = session.get(CMUEmojiQueue, bot_id)
        if row is None:
            return False, 0, []
        return row.paused, row.cooldown_until, deepcopy(row.jobs)


def set_paused(bot_id, paused):
    def change(session, row):
        row.paused = bool(paused)
    _mutate(bot_id, change)


def retry(bot_id, job_id, owner):
    def change(session, row):
        jobs = deepcopy(row.jobs)
        job = next((j for j in jobs if j["id"] == job_id), None)
        if job is None or job["status"] != "failed":
            raise ValueError("Only a failed job can be retried.")
        if job["owner"] != owner:
            raise ValueError("Only the requesting manager can retry this job.")
        if job["art_version"] != ART_VERSION:
            raise ValueError("Artwork version changed. Queue a new job instead.")
        job.update(status="queued", due=now(), failures=0, detail="", phase="lookup")
        row.jobs = jobs
    _mutate(bot_id, change)


def claim(bot_id):
    """Claim one step with a database lease; expired leases recover on restart."""
    def change(session, row):
        t = now()
        if row.paused or row.cooldown_until > t or row.lease_until > t:
            return None
        jobs = deepcopy(row.jobs)
        job = next((j for j in jobs if j["status"] not in TERMINAL and j["due"] <= t), None)
        if job is None:
            return None
        # A previous worker could have died after calling create. Never blindly
        # replay a create step without checking Telegram for the deterministic set.
        if job["status"] == "running" and job["phase"] == "create":
            job["phase"] = "recover_create"
        token = str(uuid4())
        row.lease_token, row.lease_until = token, t + LEASE_SECONDS
        job["status"] = "running"
        row.jobs = jobs
        return token, deepcopy(job)
    from database import get_session
    from models_cmu_emoji import CMUEmojiQueue
    with get_session() as session:
        row=session.get(CMUEmojiQueue,bot_id)
        if row is None or row.paused or row.cooldown_until>now() or row.lease_until>now():
            return None
        if not any(j["status"] not in TERMINAL and j["due"]<=now() for j in row.jobs):
            return None
    return _mutate(bot_id, change)


def finish(bot_id, token, job, *, registry=None, cooldown=0):
    """Fenced update; sync the finished pack and ledger in one transaction."""
    def change(session, row):
        if row.lease_token != token or row.lease_until <= now():
            return False
        jobs = deepcopy(row.jobs)
        idx = next((i for i,j in enumerate(jobs) if j["id"] == job["id"]), None)
        if idx is None:
            return False
        if registry is not None:
            from models_cmu_emoji import CMUStudioPack
            name, ids = registry
            selected = session.get(CMUStudioPack, (bot_id,job["slug"]), with_for_update=True)
            if selected is None:
                selected = CMUStudioPack(bot_id=bot_id,slug=job["slug"],enabled=False)
                session.add(selected)
            selected.name,selected.format,selected.ids = name,job["fmt"],dict(ids)
        jobs[idx] = deepcopy(job)
        row.jobs = jobs
        row.cooldown_until = max(row.cooldown_until, cooldown)
        row.lease_token, row.lease_until = None, 0
        return True
    committed = _mutate(bot_id, change)
    if committed and registry is not None:
        studio._CACHE.pop(bot_id, None)
    return committed


def _asset(item, fmt):
    factory = {"static": legacy.artwork, "animated": studio.tgs_art,
               "video": studio.webm_art}[fmt]
    return studio.validate_asset(factory(item), fmt)


def _ready(job, phase):
    job.update(phase=phase, status="queued", due=now()+STEP_SPACING,
               failures=0, detail="")
    return job, None, 0


def _failed(job, detail):
    job.update(status="failed", detail=detail)
    return job, None, 0


def _synced(job, name, spec, sticker_set):
    ids=studio.sync_ids(sticker_set,spec,name,job["fmt"])
    job.update(status="done", detail="Published and synced", files={})
    return job, (name,ids), 0


async def step(bot, job):
    """Advance exactly one phase; RetryAfter becomes a durable not-before time."""
    from services.admin_ids import configured_owner_ids, env_admin_ids
    owner = job["owner"]
    if owner not in (configured_owner_ids() or env_admin_ids()):
        return _failed(job, "Requesting manager is no longer authorized.")
    if job["art_version"] != ART_VERSION:
        return _failed(job, "Artwork version changed; queue a new job.")
    spec, fmt = PACKS[job["slug"]], job["fmt"]
    name = studio.name_for(bot.username,spec.slug,fmt)
    phase = job["phase"]
    try:
        if phase in {"lookup", "verify", "recover_create"}:
            existing = await legacy.fetch_pack(bot,name)
            if existing is not None:
                return _synced(job,name,spec,existing)
            if phase != "lookup":
                # Creation may have succeeded but the set is not readable yet.
                # Retry lookup only, never issue a second create automatically.
                job["failures"] += 1
                if job["failures"] >= MAX_FAILURES:
                    return _failed(job,"Set not readable after create; inspect and retry explicitly.")
                job.update(status="queued",due=now()+60,detail="Waiting for set verification")
                return job,None,0
            next_phase = "create" if fmt=="static" or job["mode"]=="direct" or len(job["files"])==len(spec.items) else "upload"
            return _ready(job,next_phase)
        if phase == "upload":
            item=next((d for d in spec.items if d.key not in job["files"]),None)
            if item is None:
                return _ready(job,"create")
            blob=await asyncio.to_thread(_asset,item,fmt)
            uploaded=await bot.upload_sticker_file(user_id=owner,
                sticker=InputFile(blob,filename=f"{item.key}.{FORMATS[fmt]}"),
                sticker_format=fmt,read_timeout=60,write_timeout=60)
            file_id=getattr(uploaded,"file_id",None)
            if not isinstance(file_id,str) or not file_id:
                return _failed(job,"Upload did not return a file ID.")
            job["files"][item.key]=file_id
            return _ready(job,"create" if len(job["files"])==len(spec.items) else "upload")
        if phase == "create":
            existing=await legacy.fetch_pack(bot,name)
            if existing is not None:
                return _synced(job,name,spec,existing)
            if fmt=="static" or job["mode"]=="direct":
                assets=await asyncio.to_thread(studio.build_assets,spec,fmt)
                stickers=[InputSticker(sticker=InputFile(assets[d.key],
                    filename=f"{d.key}.{FORMATS[fmt]}",attach=True),
                    emoji_list=[d.anchor],format=fmt) for d in spec.items]
            else:
                if set(job["files"])!={d.key for d in spec.items}:
                    return _failed(job,"Incomplete upload checkpoint.")
                stickers=[InputSticker(sticker=job["files"][d.key],emoji_list=[d.anchor],format=fmt)
                          for d in spec.items]
            ok=await bot.create_new_sticker_set(user_id=owner,name=name,title=studio.title_for(spec,fmt),
                stickers=stickers,sticker_type="custom_emoji",read_timeout=120,write_timeout=120)
            if not ok:
                return _ready(job,"recover_create")
            return _ready(job,"verify")
        return _failed(job,"Unknown publishing phase.")
    except RetryAfter as exc:
        delay=studio._retry_seconds(exc)
        deadline=now()+delay
        job.update(status="cooldown",due=deadline,detail=f"Telegram RetryAfter: {delay}s")
        return job,None,deadline
    except BadRequest as exc:
        code=studio.safe_telegram_reason(exc)
        if phase=="create" and code=="STICKERSET_NAME_OCCUPIED":
            return _ready(job,"recover_create")
        if phase=="create" and code in {"STICKER_INVALID","STICKER_FILE_INVALID"} and job["files"]:
            # Allow an explicit retry to upload fresh file IDs, not stale ones.
            job["files"]={}
        return _failed(job,code)
    except (NetworkError, asyncio.TimeoutError):
        if phase=="create":
            return _ready(job,"recover_create")
        job["failures"]+=1
        if job["failures"]>=MAX_FAILURES:
            return _failed(job,"Network retry limit reached.")
        job.update(status="queued",due=now()+min(300,30*job["failures"]),detail="Network retry")
        return job,None,0
    except TelegramError as exc:
        return _failed(job,studio.safe_telegram_reason(exc))
    except ValueError as exc:
        # Only local validation errors, never raw request URLs.
        return _failed(job,"Artwork or pack validation failed.")


async def worker(context):
    """PTB job; pauses between steps without holding a gameplay lock."""
    from handlers.emojipack import _LOCKS
    bot=context.bot
    lock=_LOCKS.setdefault(bot.id,asyncio.Lock())
    if lock.locked():
        return
    async with lock:
        try:
            claimed=await asyncio.to_thread(claim,bot.id)
            if not claimed:
                return
            token, job=claimed
            try:
                result, registry, cooldown=await asyncio.wait_for(step(bot,job),STEP_TIMEOUT)
            except asyncio.TimeoutError:
                # The request may have been accepted; only verify after create.
                if job["phase"]=="create":
                    result,registry,cooldown=_ready(job,"recover_create")
                else:
                    job["failures"]+=1
                    if job["failures"]>=MAX_FAILURES:
                        result,registry,cooldown=_failed(job,"Step timeout limit reached.")
                    else:
                        job.update(status="queued",due=now()+60,detail="Step timed out")
                        result,registry,cooldown=job,None,0
            await asyncio.to_thread(finish,bot.id,token,result,registry=registry,cooldown=cooldown)
        except Exception as exc:
            # Leave the lease to expire: never guess whether a create succeeded.
            logger.warning("Emoji queue step failed (%s)",type(exc).__name__)
