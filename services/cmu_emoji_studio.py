"""Bulk publish and select CMU cosmetic packs. No scoring writes."""
import asyncio
import gzip
import hashlib
from html import escape
from io import BytesIO
import json
import math
import re
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path
from time import monotonic
from zipfile import ZipFile, BadZipFile

from PIL import Image, ImageDraw, ImageFont
from telegram import InputFile, InputSticker
from telegram.error import BadRequest, TelegramError, RetryAfter, TimedOut, NetworkError
from sqlalchemy.exc import IntegrityError

from services import cmu_emoji_pack as legacy
from services.cmu_emoji_catalog import PACKS, FORMATS

MAX_ZIP = 16 * 1024 * 1024
LIMITS = {"static": 128 * 1024, "animated": 64 * 1024, "video": 256 * 1024}
_CACHE = {}


def name_for(username, slug, fmt):
    name = f"cmu2_{slug}_{FORMATS[fmt]}_by_{username}"
    if not username or len(name) > 64 or "__" in name or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
        raise ValueError("Invalid pack name for this bot.")
    return name


def title_for(spec, fmt):
    return f"CMU {spec.title} · {FORMATS[fmt].upper()}"


def _prop(v):
    return {"a": 0, "k": v}


def tgs_art(item):
    """Small vector-only Lottie loop: rounded badge and pixel-outline label.

    Glyphs are authored as vector rectangles, not a Lottie text/image layer.
    """
    def rect(x, y, w, h, radius=0):
        return {"ty": "rc", "p": _prop([x, y]), "s": _prop([w, h]), "r": _prop(radius)}
    def fill(rgb):
        return {"ty": "fl", "c": _prop([*rgb, 1]), "o": _prop(100), "r": 1}
    rgb = [int(item.color[i:i+2], 16)/255 for i in (1, 3, 5)]
    # Rasterize a tiny label then translate its occupied pixels into vectors.
    # This avoids prohibited TGS text layers or embedded images.
    font = ImageFont.load_default(size=20)
    box = font.getbbox(item.label)
    mask = Image.new("L", (max(1, box[2]-box[0]), max(1, box[3]-box[1])))
    ImageDraw.Draw(mask).text((-box[0], -box[1]), item.label, font=font, fill=255)
    mask.thumbnail((38, 12), Image.Resampling.LANCZOS)
    px = min(320 / mask.width, 190 / mask.height)
    glyphs = []
    for y in range(mask.height):
        x = 0
        while x < mask.width:
            if mask.getpixel((x, y)) < 110:
                x += 1
                continue
            start = x
            while x < mask.width and mask.getpixel((x, y)) >= 110:
                x += 1
            glyphs.append(rect(((start+x)/2-mask.width/2)*px,
                               (y+0.5-mask.height/2)*px, (x-start)*px, px))
    transform = {"ty": "tr", "p": _prop([0, 0]), "a": _prop([0, 0]),
                 "s": _prop([100, 100]), "r": _prop(0), "o": _prop(100)}
    def group(shapes):
        return {"ty": "gr", "it": [*shapes, dict(transform)]}
    keys = [{"t": t, "s": [v,v,100], "i": {"x": [0.67]*3,"y":[1]*3},
             "o": {"x":[0.33]*3,"y":[0]*3}} for t,v in ((0,86),(18,100),(40,89),(70,86),(90,86))]
    layer = {"ddd": 0, "ind": 1, "ty": 4, "nm": item.key, "sr": 1,
             "ks": {"o": _prop(100), "r": _prop(0), "p": _prop([256,256,0]),
                    "a": _prop([0,0,0]), "s": {"a":1,"k":keys}},
             "ao": 0, "shapes": [
                 group([*glyphs, fill([1,1,1])]),
                 group([rect(0,0,440,440,90), fill(rgb)]),
                 group([rect(0,0,460,460,100), fill([0.85,0.89,0.95])]),
             ], "ip":0,"op":90,"st":0,"bm":0}
    doc = {"v":"5.7.4","fr":60,"ip":0,"op":90,"w":512,"h":512,"nm":item.key,
           "ddd":0,"assets":[],"layers":[layer],"tgs":1}
    return gzip.compress(json.dumps(doc,separators=(",",":")).encode(), mtime=0)


def _ffmpeg(args, *, input=None):
    try:
        return subprocess.run(args, input=input, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=15, check=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("WEBM requires ffmpeg/ffprobe with VP9 support; use TGS or install ffmpeg.") from exc


def webm_art(item):
    source = Image.open(BytesIO(legacy.artwork(item))).convert("RGBA")
    frames = bytearray()
    for i in range(36):
        size = round(86 + 14 * (1-math.cos(2*math.pi*i/36))/2)
        frame = Image.new("RGBA",(100,100))
        frame.paste(source.resize((size,size),Image.Resampling.LANCZOS),((100-size)//2,(100-size)//2))
        frames.extend(frame.tobytes())
    return _ffmpeg(["ffmpeg","-v","error","-f","rawvideo","-pix_fmt","rgba","-s","100x100",
                    "-r","24","-i","pipe:0","-an","-c:v","libvpx-vp9","-pix_fmt","yuva420p",
                    "-b:v","0","-crf","32","-auto-alt-ref","0","-f","webm","pipe:1"],
                   input=bytes(frames))


def validate_asset(blob, fmt):
    if not blob or len(blob) > LIMITS[fmt]:
        raise ValueError("Emoji file exceeds the format size limit.")
    if fmt == "static":
        return legacy._validated_png(blob)
    if fmt == "animated":
        try:
            with gzip.GzipFile(fileobj=BytesIO(blob)) as stream:
                raw = stream.read(1024*1024+1)
            if len(raw) > 1024*1024:
                raise ValueError("TGS expands beyond limit.")
            doc = json.loads(raw)
            if not isinstance(doc, dict):
                raise ValueError("TGS must contain a vector animation object.")
            duration = (float(doc["op"])-float(doc["ip"]))/60
            if (doc["w"],doc["h"],doc["fr"]) != (512,512,60) or not 0 < duration <= 3:
                raise ValueError("TGS must be 512×512, 60 FPS and at most 3 seconds.")
            if doc.get("assets") or any(layer.get("ty") != 4 for layer in doc["layers"]):
                raise ValueError("Only self-contained vector TGS layers are accepted.")
        except (OSError, EOFError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid TGS animation.") from exc
    else:
        with TemporaryDirectory() as directory:
            path = Path(directory)/"emoji.webm"
            path.write_bytes(blob)
            info = json.loads(_ffmpeg(["ffprobe","-v","error","-show_streams","-show_format",
                                       "-of","json",str(path)]))
            streams = info.get("streams",[])
            if len(streams) != 1:
                raise ValueError("WEBM must contain one video stream and no audio.")
            v = streams[0]
            try:
                num, den = map(int,v["avg_frame_rate"].split("/"))
                raw_duration = info["format"].get("duration") or v.get("duration") or 0
                duration = 0 if raw_duration == "N/A" else float(raw_duration)
                # Piped WebM may omit segment duration. Inspect frame timestamps.
                if duration <= 0:
                    packets = json.loads(_ffmpeg(["ffprobe","-v","error","-select_streams","v:0",
                        "-show_entries","packet=pts_time,duration_time","-of","json",str(path)]))["packets"]
                    duration = max(float(p["pts_time"])+float(p.get("duration_time") or den/num)
                                   for p in packets)
                if (v["codec_name"] != "vp9" or v["codec_type"] != "video" or
                    (v["width"],v["height"]) != (100,100) or not 0 < num/den <= 30 or
                    not 0 < duration <= 3.01 or "webm" not in info["format"]["format_name"]):
                    raise ValueError("WEBM must be VP9, 100×100, ≤30 FPS, ≤3 seconds, no audio.")
            except (KeyError, ZeroDivisionError, TypeError, OverflowError) as exc:
                raise ValueError("Invalid WEBM metadata.") from exc
    return blob


def build_assets(spec, fmt):
    factory = {"static": legacy.artwork, "animated": tgs_art, "video": webm_art}[fmt]
    return {d.key: validate_asset(factory(d), fmt) for d in spec.items}


def read_zip(blob, spec, fmt):
    if len(blob)>MAX_ZIP:
        raise ValueError("ZIP exceeds 16 MB.")
    try:
        with ZipFile(BytesIO(blob)) as archive:
            entries = archive.infolist()
            if len(entries)>100 or len({e.filename for e in entries}) != len(entries):
                raise ValueError("Duplicate or too many ZIP entries.")
            result = {}
            for d in spec.items:
                e = archive.getinfo(f"{d.key}.{FORMATS[fmt]}")
                if e.file_size > LIMITS[fmt] or e.flag_bits & 1:
                    raise ValueError("Oversized or encrypted asset.")
                result[d.key] = validate_asset(archive.read(e), fmt)
            return result
    except (BadZipFile, KeyError, OSError, RuntimeError) as exc:
        raise ValueError("ZIP must contain the exact catalog key filenames at its root.") from exc


def sync_ids(sticker_set, spec, name, fmt):
    if (sticker_set.name.lower()!=name.lower() or sticker_set.title!=title_for(spec,fmt) or
        sticker_set.sticker_type!="custom_emoji" or len(sticker_set.stickers)!=len(spec.items)):
        raise ValueError("Existing pack does not match the catalog; not overwritten.")
    anchors = {legacy._anchor(d.anchor): d.key for d in spec.items}
    if len(anchors)!=len(spec.items):
        raise ValueError("Duplicate catalog emoji anchors.")
    ids = {}
    for sticker in sticker_set.stickers:
        key = anchors.get(legacy._anchor(sticker.emoji))
        value = str(sticker.custom_emoji_id or "")
        if (key is None or key in ids or value in ids.values() or
            not re.fullmatch(r"[0-9]{1,24}",value) or
            bool(sticker.is_animated)!=(fmt=="animated") or bool(sticker.is_video)!=(fmt=="video")):
            raise ValueError("Pack format or emoji identity mismatch.")
        ids[key]=value
    return ids


class StudioTelegramError(TelegramError):
    """Sanitized diagnostic scoped to the current pack and API phase."""

    def __init__(self, phase, cause, retry_after=None):
        self.phase = phase
        self.code = safe_telegram_reason(cause)
        self.retry_after = retry_after
        if self.retry_after is None and isinstance(cause, RetryAfter):
            self.retry_after = _retry_seconds(cause)
        detail = f" (retry after {self.retry_after}s)" if self.retry_after is not None else ""
        super().__init__(f"{phase}: {self.code}{detail}")


def safe_telegram_reason(exc):
    # Never echo HTTP request URLs, headers, tokens or arbitrary exception
    # bodies. Recognize known Telegram validation codes/messages instead.
    if isinstance(exc, RetryAfter):
        return "RATE_LIMITED"
    if isinstance(exc, TimedOut):
        return "TIMED_OUT"
    if isinstance(exc, BadRequest):
        raw = str(exc).casefold()
        for code, patterns in (
            ("STICKER_TGS_NOTGS", ("sticker_tgs_notgs", "invalid tgs", "not a tgs", "invalid animation")),
            ("STICKER_TGS_NODOC", ("sticker_tgs_nodoc", "send the animated sticker as a document")),
            ("STICKER_VIDEO_NOWEBM", ("sticker_video_nowebm", "not in webm format", "invalid webm")),
            ("STICKER_INVALID", ("sticker_invalid", "sticker invalid", "invalid sticker")),
            ("STICKER_FILE_INVALID", ("sticker_file_invalid", "wrong file identifier", "file_id_invalid", "wrong file id")),
            ("STICKER_FILE_TOO_BIG", ("sticker_file_too_big", "file is too big", "file too big", "file is too large")),
            ("STICKER_EMOJI_INVALID", ("sticker_emoji_invalid", "emoji_invalid", "invalid emoji", "emoji is invalid")),
            ("STICKERSET_INVALID", ("stickerset_invalid", "sticker set invalid", "stickerset not found", "sticker set not found")),
            ("STICKERSET_NAME_OCCUPIED", ("stickerset_name_occupied", "sticker set name is already occupied", "name is already occupied")),
            ("STICKERSET_NAME_INVALID", ("stickerset_name_invalid", "invalid sticker set name", "name is invalid")),
            ("STICKERSET_TITLE_INVALID", ("stickerset_title_invalid", "title is invalid", "invalid title")),
            ("USER_ID_INVALID", ("user_id_invalid", "user not found", "invalid user id")),
            ("STICKER_FORMAT_INVALID", ("sticker_format_invalid", "invalid sticker format", "wrong sticker format")),
            ("PREMIUM_REQUIRED", ("premium_required", "premium required", "premium is required")),
            ("FILE_MISSING", ("file must be non-empty", "there is no sticker", "file not found", "no file")),
        ):
            if any(pattern in raw for pattern in patterns):
                return code
        # Some server validation errors are machine-readable uppercase codes.
        # Return only a single short code from the sticker/emoji namespace.
        match = re.fullmatch(r"(?:bad request:\s*)?((?:STICKER(?:SET)?|EMOJI)_[A-Z_]{1,48})",
                             str(exc).strip(), re.IGNORECASE | re.ASCII)
        return match.group(1).upper() if match else "BAD_REQUEST_UNCLASSIFIED"
    if isinstance(exc, NetworkError):
        return "NETWORK_ERROR"
    return type(exc).__name__


# Studio-only flood protection; no gameplay lock is held during waits.
# Bounded, process-local cache of uploaded Telegram file IDs.
# Telegram can return five-minute flood waits during normal pack creation.
# Permit several such waits in one publish, without unbounded retry loops.
_MAX_AUTO_WAIT = 30 * 60
_MAX_RATE_RETRIES = 12
_UPLOAD_TTL = 24 * 3600
_UPLOAD_LIMIT = 1024
_UPLOADED = {}
_COOLDOWN = {}


def _retry_seconds(exc):
    delay = exc.retry_after
    if hasattr(delay, "total_seconds"):
        delay = delay.total_seconds()
    return max(1, math.ceil(float(delay))) + 1


def _bot_scope(bot):
    return bot.username.casefold()


class _RateBudget:
    def __init__(self, bot, on_wait=None):
        self.scope = _bot_scope(bot)
        self.remaining = _MAX_AUTO_WAIT
        self.on_wait = on_wait

    async def wait(self, phase):
        until = _COOLDOWN.get(self.scope, 0)
        delay = max(0, math.ceil(until - monotonic()))
        if not delay:
            _COOLDOWN.pop(self.scope, None)
            return
        if delay > self.remaining:
            raise StudioTelegramError(phase, RetryAfter(delay), retry_after=delay)
        self.remaining -= delay
        if self.on_wait:
            try:
                await self.on_wait(phase, delay)
            except TelegramError:
                pass
        # Status editing may consume part of the wait. Recheck the deadline
        # rather than sleeping twice, and honor any extension to the cooldown.
        paid_until = until
        while True:
            deadline = _COOLDOWN.get(self.scope, 0)
            left = max(0, math.ceil(deadline - monotonic()))
            if not left:
                _COOLDOWN.pop(self.scope, None)
                break
            if deadline > paid_until:
                extra = math.ceil(deadline - paid_until)
                if extra > self.remaining:
                    raise StudioTelegramError(phase, RetryAfter(left), retry_after=left)
                self.remaining -= extra
                paid_until = deadline
            await asyncio.sleep(left)

    def limited(self, exc):
        until = monotonic() + _retry_seconds(exc)
        _COOLDOWN[self.scope] = max(until, _COOLDOWN.get(self.scope, 0))


async def _telegram_call(phase, method, *args, rate=None, **kwargs):
    retries = 0
    while True:
        if rate:
            await rate.wait(phase)
        try:
            return await method(*args, **kwargs)
        except RetryAfter as exc:
            if not rate:
                raise StudioTelegramError(phase, exc) from None
            rate.limited(exc)
            if retries >= _MAX_RATE_RETRIES:
                raise StudioTelegramError(phase, exc) from None
            retries += 1
        except TelegramError as exc:
            # Never retry ambiguous timeouts or invalid content automatically.
            raise StudioTelegramError(phase, exc) from None


def _upload_key(bot, owner, spec, fmt, item, data):
    return (_bot_scope(bot), owner, spec.slug, fmt, item.key,
            hashlib.sha256(data).hexdigest())


def _cached_upload(key):
    value = _UPLOADED.get(key)
    if value and value[0] > monotonic():
        return value[1]
    _UPLOADED.pop(key, None)
    return None


def _remember_upload(key, file_id):
    now = monotonic()
    for expired in [k for k, v in _UPLOADED.items() if v[0] <= now]:
        _UPLOADED.pop(expired, None)
    if len(_UPLOADED) >= _UPLOAD_LIMIT:
        _UPLOADED.pop(next(iter(_UPLOADED)))
    _UPLOADED[key] = (now + _UPLOAD_TTL, file_id)


def _forget_pack_uploads(bot, owner, spec, fmt):
    prefix = (_bot_scope(bot), owner, spec.slug, fmt)
    for key in [k for k in _UPLOADED if k[:4] == prefix]:
        _UPLOADED.pop(key, None)


async def _prepare_stickers(bot, owner, spec, fmt, assets, progress=None, rate=None):
    """Upload animated assets before set creation; obtain reusable file IDs.

    Sequential uploads are deliberate: Telegram errors identify the exact
    manifest key and we do not create a partially populated set.
    """
    stickers = []
    for index, d in enumerate(spec.items, 1):
        phase = f"{spec.slug}/{fmt} upload {index}/{len(spec.items)} ({d.key})"
        if fmt == "static":
            source = InputFile(assets[d.key], filename=f"{d.key}.{FORMATS[fmt]}", attach=True)
        else:
            key = _upload_key(bot, owner, spec, fmt, d, assets[d.key])
            source = _cached_upload(key)
            if source is None:
                uploaded = await _telegram_call(
                    phase, bot.upload_sticker_file, user_id=owner,
                    sticker=InputFile(assets[d.key], filename=f"{d.key}.{FORMATS[fmt]}"),
                    sticker_format=fmt, write_timeout=60, read_timeout=60, rate=rate)
                source = getattr(uploaded, "file_id", None)
                if not isinstance(source, str) or not source:
                    raise ValueError(f"{phase}: Telegram returned no file ID.")
                _remember_upload(key, source)
            if progress and (index == 1 or index % 5 == 0 or index == len(spec.items)):
                try:
                    await progress(index, len(spec.items))
                except TelegramError:
                    pass
        stickers.append(InputSticker(sticker=source, emoji_list=[d.anchor], format=fmt))
    return stickers


async def publish(bot, owner, slug, fmt, *, create=False, assets=None, progress=None, on_wait=None):
    spec = PACKS[slug]
    name = name_for(bot.username,slug,fmt)
    rate = _RateBudget(bot, on_wait)
    sticker_set = await _telegram_call(f"{slug}/{fmt} lookup", legacy.fetch_pack, bot, name, rate=rate)
    created = False
    if sticker_set is None:
        if not create:
            raise ValueError("Pack not published.")
        if assets is None:
            assets = await asyncio.to_thread(build_assets,spec,fmt)
        if set(assets)!={d.key for d in spec.items}:
            raise ValueError("Incomplete artwork.")
        stickers = await _prepare_stickers(bot, owner, spec, fmt, assets, progress, rate)
        try:
            ok = await _telegram_call(f"{slug}/{fmt} create set", bot.create_new_sticker_set,
                    user_id=owner,name=name,title=title_for(spec,fmt),
                    stickers=stickers,sticker_type="custom_emoji",write_timeout=120,read_timeout=120,
                    rate=rate)
        except StudioTelegramError as exc:
            if exc.code in {"STICKER_FILE_INVALID", "STICKER_INVALID"}:
                _forget_pack_uploads(bot, owner, spec, fmt)
            raise
        if not ok:
            raise ValueError("Telegram did not confirm publication; sync before retrying.")
        created = True
        sticker_set = await _telegram_call(f"{slug}/{fmt} verify set", legacy.fetch_pack, bot, name, rate=rate)
        if sticker_set is None:
            raise ValueError("Pack not readable yet; sync before retrying.")
    return name,sync_ids(sticker_set,spec,name,fmt),created


def load(bot_id):
    from database import get_session
    from models_cmu_emoji import CMUStudioPack
    with get_session() as session:
        return {r.slug: {"name":r.name,"format":r.format,"ids":dict(r.ids),"enabled":r.enabled}
                for r in session.query(CMUStudioPack).filter_by(bot_id=bot_id).all()}


def save(bot_id,slug,name,fmt,ids):
    from database import get_session
    from models_cmu_emoji import CMUStudioPack
    if set(ids)!={d.key for d in PACKS[slug].items} or len(set(ids.values()))!=len(ids) or any(
            not re.fullmatch(r"[0-9]{1,24}",str(v)) for v in ids.values()):
        raise ValueError("Incomplete or invalid registry.")
    for attempt in range(2):
        try:
            with get_session() as session:
                row=session.get(CMUStudioPack,(bot_id,slug),with_for_update=True)
                if row is None:
                    row=CMUStudioPack(bot_id=bot_id,slug=slug,enabled=False)
                    session.add(row)
                row.name,row.format,row.ids=name,fmt,dict(ids)
                session.commit()
            _CACHE.pop(bot_id,None)
            return
        except IntegrityError:
            if attempt:
                raise


def enable(bot_id,slug,enabled):
    from database import get_session
    from models_cmu_emoji import CMUStudioPack
    with get_session() as session:
        row=session.get(CMUStudioPack,(bot_id,slug),with_for_update=True)
        if row is None:
            raise ValueError("Publish or sync this pack first.")
        row.enabled=enabled
        session.commit()
    _CACHE.pop(bot_id,None)


def gameplay_registry(bot_id):
    """Existing delivery pack stays active; enabled event IDs override only exact delivery keys."""
    base=legacy.cached_registry(bot_id)
    now=monotonic()
    cached=_CACHE.get(bot_id)
    if not cached or now>=cached[0]:
        try:
            rows=load(bot_id)
        except Exception:
            return base
        _CACHE[bot_id]=(now+30,rows)
    else:
        rows=cached[1]
    result=dict(base)
    for slug,row in rows.items():
        if not row["enabled"] or slug not in PACKS:
            continue
        result.update({f"{slug}:{k}":v for k,v in row["ids"].items()})
        if slug=="events":
            result.update({k:v for k,v in row["ids"].items() if k in legacy.BY_KEY})
    from services.cmu_emoji_imports import overlay
    return overlay(bot_id,result)


def node(slug,key,registry,fallback):
    emoji_id=str((registry or {}).get(f"{slug}:{key}") or "")
    item=next((d for d in PACKS[slug].items if d.key==key),None)
    if item and re.fullmatch(r"[0-9]{1,24}",emoji_id):
        return {"type":"custom_emoji","custom_emoji_id":emoji_id,"alternative_text":(registry or {}).get("__anchor__:"+f"{slug}:{key}",item.anchor)}
    return fallback


def preview(spec, row=None):
    ids=(row or {}).get("ids",{})
    lines=[f"<b>{escape(spec.title)} · {len(spec.items)}</b>"]
    for i in range(0,len(spec.items),4):
        parts=[]
        for d in spec.items[i:i+4]:
            value=str(ids.get(d.key,""))
            prefix=f'<tg-emoji emoji-id="{value}">{d.anchor}</tg-emoji> ' if re.fullmatch(r"[0-9]{1,24}",value) else ""
            parts.append(prefix+escape(d.label))
        lines.append("   ".join(parts))
    return "\n".join(lines)


def approach_button(button, key, label, registry):
    """Preserve callback data; only style when tactics pack is enabled."""
    from telegram import InlineKeyboardButton
    value=node("tactics",key,registry,None)
    if value is None or not isinstance(button,InlineKeyboardButton):
        return button
    style="success" if key=="defensive" else "danger" if key in {"aggressive","ultra"} else "primary"
    # api_kwargs works with older PTB releases as well as native style fields.
    return InlineKeyboardButton(label,callback_data=button.callback_data,
        api_kwargs={"style":style,"icon_custom_emoji_id":value["custom_emoji_id"]})


def plain_markup(markup):
    """Strip only the optional Studio presentation fields, never callback ownership."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    if markup is None:
        return markup
    changed = False
    rows = []
    for row in markup.inline_keyboard:
        out = []
        for b in row:
            data = b.to_dict()
            if "style" in data and "icon_custom_emoji_id" in data and b.callback_data is not None:
                data.pop("style", None)
                data.pop("icon_custom_emoji_id", None)
                out.append(InlineKeyboardButton.de_json(data, None))
                changed = True
            else:
                out.append(b)
        rows.append(out)
    return InlineKeyboardMarkup(rows) if changed else markup
