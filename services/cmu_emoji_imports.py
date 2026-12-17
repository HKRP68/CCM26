"""Import public custom emoji IDs and explicit semantic assignments."""
from copy import deepcopy
from uuid import uuid4
from time import time
from html import escape
import re
from time import monotonic
from urllib.parse import urlparse
from sqlalchemy.exc import IntegrityError
from services import cmu_emoji_pack as legacy
from services.cmu_emoji_catalog import PACKS

_CACHE={}
MAX_PACKS=20
MAX_ITEMS=200

def pack_short_name(value):
    value=value.strip()
    if "://" in value:
        url=urlparse(value)
        if url.scheme!="https" or url.netloc.lower() not in {"t.me","telegram.me"} or url.query or url.fragment:
            raise ValueError("Use a Telegram addemoji link or a pack short name.")
        parts=url.path.strip("/").split("/")
        if len(parts)!=2 or parts[0]!="addemoji":
            raise ValueError("Use a Telegram addemoji link.")
        value=parts[1]
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}",value):
        raise ValueError("Invalid emoji pack short name.")
    return value


def slot_key(value):
    slug, sep, key=value.lower().partition(":")
    if sep and slug=="delivery" and key in legacy.BY_KEY:
        return f"delivery:{key}"
    if sep and slug in PACKS and any(d.key==key for d in PACKS[slug].items):
        return f"{slug}:{key}"
    raise ValueError("Unknown semantic slot. Use /emojimap slots.")


def sticker_record(sticker):
    emoji_id=str(getattr(sticker,"custom_emoji_id","") or "")
    anchor=getattr(sticker,"emoji","") or ""
    if (getattr(sticker,"type",None)!="custom_emoji" or not re.fullmatch(r"[0-9]{1,24}",emoji_id)
            or not anchor or len(anchor)>32):
        raise ValueError("Telegram did not return a usable custom emoji.")
    return {"id":emoji_id,"anchor":anchor,"animated":bool(sticker.is_animated),
            "video":bool(sticker.is_video)}


async def fetch_inventory(bot, value):
    name=pack_short_name(value)
    sticker_set=await bot.get_sticker_set(name)
    if sticker_set.sticker_type!="custom_emoji" or len(sticker_set.stickers)>MAX_ITEMS:
        raise ValueError("Only custom emoji packs with up to 200 entries are supported.")
    records=[sticker_record(s) for s in sticker_set.stickers]
    return sticker_set.name, records


async def verify_id(bot, emoji_id):
    if not re.fullmatch(r"[0-9]{1,24}",str(emoji_id)):
        raise ValueError("Invalid numeric custom emoji ID.")
    values=await bot.get_custom_emoji_stickers([str(emoji_id)])
    if len(values)!=1:
        raise ValueError("Telegram did not find that custom emoji.")
    value=sticker_record(values[0])
    if value["id"]!=str(emoji_id):
        raise ValueError("Telegram returned a different custom emoji.")
    return value


def capture_ids(message):
    if message is None:
        return []
    entities=list(getattr(message,"entities",None) or [])+list(getattr(message,"caption_entities",None) or [])
    ids=[str(e.custom_emoji_id) for e in entities
         if e.type=="custom_emoji" and e.custom_emoji_id]
    sticker=getattr(message,"sticker",None)
    if sticker and getattr(sticker,"custom_emoji_id",None):
        ids.append(str(sticker.custom_emoji_id))
    return list(dict.fromkeys(ids))


def _edit(bot_id, fn):
    from database import get_session
    from models_cmu_emoji import CMUEmojiImports
    for attempt in range(2):
        try:
            with get_session() as session:
                row=session.get(CMUEmojiImports,bot_id,with_for_update=True)
                if row is None:
                    row=CMUEmojiImports(bot_id=bot_id,inventories={},mappings={},history=[])
                    session.add(row)
                result=fn(row)
                session.commit()
            _CACHE.pop(bot_id,None)
            return result
        except IntegrityError:
            if attempt:
                raise


def store_inventory(bot_id,name,records):
    def change(row):
        inventories=dict(row.inventories or {})
        key=name.lower()
        if key not in inventories and len(inventories)>=MAX_PACKS:
            raise ValueError("Import inventory is full; remove a pack first.")
        inventories[key]=records
        row.inventories=inventories
    _edit(bot_id,change)


def remove_inventory(bot_id,name):
    def change(row):
        inventories=dict(row.inventories or {})
        inventories.pop(pack_short_name(name).lower(),None)
        row.inventories=inventories
    _edit(bot_id,change)


def _apply(row,slot,record,action):
    mappings=dict(row.mappings or {})
    old=deepcopy(mappings.get(slot))
    if old==record:
        return
    if record is None:
        mappings.pop(slot,None)
    else:
        mappings[slot]=deepcopy(record)
    history=list(row.history or [])
    history.append({"id":uuid4().hex[:12],"slot":slot,"before":old,
                    "after":deepcopy(record),"action":action,"time":int(time())})
    row.history=history[-200:]
    row.mappings=mappings


def assign(bot_id,slot,record):
    slot=slot_key(slot)
    _edit(bot_id,lambda row:_apply(row,slot,record,"change"))


def reset(bot_id,slot=None):
    if slot is not None:
        slot=slot_key(slot)
    def change(row):
        keys=list(row.mappings or {}) if slot is None else [slot]
        for key in keys:
            _apply(row,key,None,"reset")
    _edit(bot_id,change)


def history(bot_id):
    from database import get_session
    from models_cmu_emoji import CMUEmojiImports
    with get_session() as session:
        row=session.get(CMUEmojiImports,bot_id)
        return deepcopy(row.history or []) if row else []


def undo(bot_id,entry_id):
    def change(row):
        entry=next((x for x in row.history or [] if x["id"]==entry_id),None)
        if not entry:
            raise ValueError("History entry expired.")
        _apply(row,slot_key(entry["slot"]),entry["before"],"restore")
    _edit(bot_id,change)


def read(bot_id):
    from database import get_session
    from models_cmu_emoji import CMUEmojiImports
    with get_session() as session:
        row=session.get(CMUEmojiImports,bot_id)
        return (deepcopy(row.inventories),deepcopy(row.mappings)) if row else ({},{})


def overlay(bot_id, registry):
    """Explicit overrides win; disabling/unmapping restores previous V2 IDs."""
    cached=_CACHE.get(bot_id)
    if not cached or monotonic()>=cached[0]:
        try:
            _,mappings=read(bot_id)
        except Exception:
            return registry
        cached=(monotonic()+30,mappings)
        _CACHE[bot_id]=cached
    result=dict(registry)
    for slot,record in cached[1].items():
        try:
            slot_key(slot)
            value=record["id"]
            anchor=record["anchor"]
            if not re.fullmatch(r"[0-9]{1,24}",value) or not anchor or len(anchor)>32:
                continue
            key=slot.removeprefix("delivery:")
            result[key]=value
            result["__anchor__:"+key]=anchor
            if slot.startswith("events:") and slot.split(":",1)[1] in legacy.BY_KEY:
                key=slot.split(":",1)[1]
                # Explicit delivery override takes precedence over event override.
                if "delivery:"+key not in cached[1]:
                    result[key]=value
                    result["__anchor__:"+key]=anchor
        except (ValueError,TypeError,KeyError):
            continue
    return result


def display(record):
    return f'<tg-emoji emoji-id="{record["id"]}">{escape(record["anchor"])}</tg-emoji>'
