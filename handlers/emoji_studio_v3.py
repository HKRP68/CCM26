"""V3 private owner-only emoji mapping and publishing controls."""
import asyncio
from html import escape
from io import BytesIO
import json
import logging
from time import monotonic
from uuid import uuid4

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ForceReply
from telegram.error import BadRequest, TelegramError
from telegram.ext import CommandHandler, MessageHandler, filters

from services import cmu_emoji_imports as I, cmu_emoji_queue as Q
from services import cmu_emoji_studio as S, cmu_emoji_pack as legacy
from services.cmu_emoji_catalog import PACKS, FORMATS

logger=logging.getLogger(__name__)
# Pending confirmations are private, expire, and are lost safely on restart.
_PENDING={}
_PROMPTS={}
TTL=600
PAGE=8


def button(label,action):
    data=f"emojipack:v3:{action}"
    if len(data.encode())>64:
        raise ValueError("Callback is too long.")
    return InlineKeyboardButton(label,callback_data=data)


def keyboard(rows):
    return InlineKeyboardMarkup(rows)


def owner_key(update,context):
    return context.bot.id,update.effective_user.id


def slots(group):
    if group=="delivery":
        return list(legacy.BY_KEY.values())
    if group not in PACKS:
        raise ValueError("Unknown group.")
    return list(PACKS[group].items)


def _token(update,context,operation,data):
    key=owner_key(update,context)
    token=uuid4().hex[:12]
    _PENDING[key]=(token,monotonic()+TTL,operation,data)
    return token


def _consume(update,context,token):
    key=owner_key(update,context)
    val=_PENDING.get(key)
    if not val or val[0]!=token or val[1]<monotonic():
        raise ValueError("Confirmation expired. Open the editor again.")
    _PENDING.pop(key,None)
    return val[2:]


async def dashboard(message):
    await message.reply_text(
        "<b>CMU Emoji Studio V3</b>\n\n"
        "Change any semantic slot using your Telegram Premium keyboard.\n"
        "Import packs without uploading; publish exclusive artwork via the durable queue.\n"
        "Existing packs are never replaced. Overrides apply to supported gameplay displays.",
        parse_mode="HTML",reply_markup=keyboard([
            [button("🎨 Change emojis","map"),button("📥 Import help","import")],
            [button("📦 Publish packs","publish"),button("📋 Queue","queue")],
            [button("History / restore","history"),button("Reset all overrides","resetall")],
            [InlineKeyboardButton("Studio V2",callback_data="emojipack:studio:home")]]))


async def map_home(message):
    groups=[("delivery","Cricket deliveries")]+[(k,v.title) for k,v in PACKS.items()]
    await message.reply_text("Choose an emoji category.",reply_markup=keyboard(
        [[button(title,f"group:{slug}:0")] for slug,title in groups]+[[button("Back","home")]]))


async def map_group(message,bot,group,page):
    items=slots(group)
    page=max(0,min(page,(len(items)-1)//PAGE))
    _,mapping=await asyncio.to_thread(I.read,bot.id)
    rows=[]
    for d in items[page*PAGE:(page+1)*PAGE]:
        key=f"{group}:{d.key}"
        marker="✏️" if key in mapping else "▫️"
        rows.append([button(f"{marker} {d.key.replace(chr(95),chr(32)).title()} · {d.label}",f"slot:{key}")])
    nav=[]
    if page: nav.append(button("‹ Previous",f"group:{group}:{page-1}"))
    if (page+1)*PAGE<len(items): nav.append(button("Next ›",f"group:{group}:{page+1}"))
    if nav: rows.append(nav)
    rows.append([button("Categories","map")])
    await message.reply_text(f"{group} · Page {page+1}/{(len(items)+PAGE-1)//PAGE}\n✏️ = custom override",
                             reply_markup=keyboard(rows))


async def show_slot(message,bot,slot):
    slot=I.slot_key(slot)
    group,key=slot.split(":",1)
    item=next(d for d in slots(group) if d.key==key)
    registry=await asyncio.to_thread(S.gameplay_registry,bot.id)
    _,mapping=await asyncio.to_thread(I.read,bot.id)
    registry_key=key if group=="delivery" else slot
    current=registry.get(registry_key)
    anchor=registry.get("__anchor__:"+registry_key,item.anchor)
    visual=I.display({"id":current,"anchor":anchor}) if current else escape(anchor)
    text=f"<b>{escape(key.replace(chr(95),chr(32)).title())} · {escape(item.label)}</b>\nCurrent: {visual}\nSlot: <code>{escape(slot)}</code>\n"
    text+= "Custom override active." if slot in mapping else "Using current pack/default."
    rows=[[button("Change emoji",f"change:{slot}"),button("Restore default",f"reset:{slot}")],
          [button("History","history"),button("Back",f"group:{group}:0")]]
    try:
        await message.reply_text(text,parse_mode="HTML",reply_markup=keyboard(rows))
    except BadRequest:
        await message.reply_text(f"{item.label}\nCurrent ID: {current or 'default'}\n{slot}",reply_markup=keyboard(rows))


async def prompt(update,context,slot):
    slot=I.slot_key(slot)
    msg=await update.effective_message.reply_text(
        f"Reply to this message with ONE custom emoji for {slot}. "
        "Use your Telegram Premium emoji keyboard, not an ordinary emoji. "
        "Or reply to an existing emoji using /emojimap "+slot,
        reply_markup=ForceReply(selective=True))
    _PROMPTS[owner_key(update,context)]=(msg.message_id,monotonic()+TTL,slot)


async def propose(update,context,slot,record):
    slot=I.slot_key(slot)
    token=_token(update,context,"assign",(slot,record))
    text=f"<b>Apply replacement?</b>\n{escape(slot)} → {I.display(record)}\nID: <code>{record['id']}</code>\nNo sticker upload required."
    markup=keyboard([[button("Save & apply",f"ok:{token}"),button("Cancel","cancel")]])
    try:
        await update.effective_message.reply_text(text,parse_mode="HTML",reply_markup=markup)
    except BadRequest:
        await update.effective_message.reply_text(f"{slot} → ID {record['id']}\nPreview not supported by Telegram.",
                                                  reply_markup=markup)


async def capture_reply(update,context):
    from handlers.emojipack import authorized
    if not authorized(update):
        return
    msg=update.effective_message
    key=owner_key(update,context)
    p=_PROMPTS.get(key)
    if not p or not msg.reply_to_message or msg.reply_to_message.message_id!=p[0]:
        return
    if p[1]<monotonic():
        _PROMPTS.pop(key,None)
        return
    ids=I.capture_ids(msg)
    if len(ids)!=1:
        await msg.reply_text("Please reply with exactly one custom emoji.")
        return
    try:
        record=await I.verify_id(context.bot,ids[0])
        _PROMPTS.pop(key,None)
        await propose(update,context,p[2],record)
    except (ValueError,TelegramError):
        await msg.reply_text("Could not verify the custom emoji. Try another one.")


async def queue_view(message,bot):
    paused,cooldown,jobs=await asyncio.to_thread(Q.snapshot,bot.id)
    lines=["<b>CMU publishing queue</b>",f"{'Paused' if paused else 'Running'} · {len(jobs)} jobs"]
    if cooldown>Q.now():
        lines.append(f"Telegram cooldown: {cooldown-Q.now()}s remaining")
    rows=[]
    for j in jobs[-12:]:
        spec=PACKS[j["slug"]]
        count=len(j["files"])
        progress=f"{count}/{len(spec.items)} uploaded" if j["mode"]=="queued" and j["fmt"]!="static" and j["status"]!="done" else j["phase"]
        lines.append(f"{escape(spec.title)} · {escape(j['fmt'])} · {escape(j['status'])}\n  {escape(progress)} · {escape(j['detail'])} · <code>{j['id']}</code>")
        if j["status"]=="failed":
            rows.append([button(f"Retry {j['slug']} {j['fmt']}",f"retry:{j['id']}")])
    rows.extend([[button("Resume" if paused else "Pause","resume" if paused else "pause"),
                  button("Refresh","queue")],[button("Back","home")]])
    await message.reply_text("\n".join(lines),parse_mode="HTML",reply_markup=keyboard(rows))


async def publish_home(message):
    await message.reply_text("Choose a built-in pack. V3 uses durable uploads; direct mode creates the full set in one request.",
        reply_markup=keyboard([[button(spec.title,f"pub:{slug}")] for slug,spec in PACKS.items()]+
                              [[button("Queue all default packs","allask")],[button("Back","home")]]))


async def history_view(message,bot):
    history=await asyncio.to_thread(I.history,bot.id)
    rows=[]
    lines=["<b>Mapping history</b>"]
    for entry in reversed(history[-10:]):
        lines.append(f"{escape(entry['slot'])} · {escape(entry['action'])}")
        rows.append([button(f"Restore {entry['slot']}",f"undo:{entry['id']}")])
    rows.append([button("Back","home")])
    await message.reply_text("\n".join(lines),parse_mode="HTML",reply_markup=keyboard(rows))


async def run(update,context,action):
    from handlers.emojipack import authorized
    if not authorized(update):
        return
    msg,bot=update.effective_message,context.bot
    uid=update.effective_user.id
    try:
        if action=="cancel":
            _PENDING.pop(owner_key(update,context),None)
            _PROMPTS.pop(owner_key(update,context),None)
            return await dashboard(msg)
        if action=="home": return await dashboard(msg)
        if action=="map": return await map_home(msg)
        if action=="queue": return await queue_view(msg,bot)
        if action=="publish": return await publish_home(msg)
        if action=="history": return await history_view(msg,bot)
        if action=="import":
            return await msg.reply_text("Send /emojiimport https://t.me/addemoji/PACK\n"
                "Reply to one custom emoji with /emojiimport capture to get its ID.\n"
                "Reply to it with /emojimap SLOT to assign it. /emojimap opens the editor.")
        if action.startswith("group:"):
            _,group,page=action.split(":")
            return await map_group(msg,bot,group,int(page))
        if action.startswith("slot:"): return await show_slot(msg,bot,action[5:])
        if action.startswith("change:"): return await prompt(update,context,action[7:])
        if action.startswith("reset:") or action=="resetall":
            slot=I.slot_key(action[6:]) if action!="resetall" else None
            token=_token(update,context,"reset",slot)
            return await msg.reply_text("Restore current pack defaults? This does not delete any pack.",
                reply_markup=keyboard([[button("Confirm reset",f"ok:{token}"),button("Cancel","cancel")]]))
        if action.startswith("undo:"):
            token=_token(update,context,"undo",action[5:])
            return await msg.reply_text("Restore the previous override from this history entry?",
                reply_markup=keyboard([[button("Confirm restore",f"ok:{token}"),button("Cancel","cancel")]]))
        if action in {"pause","resume"}:
            await asyncio.to_thread(Q.set_paused,bot.id,action=="pause")
            return await queue_view(msg,bot)
        if action.startswith("retry:"):
            await asyncio.to_thread(Q.retry,bot.id,action[6:],uid)
            return await queue_view(msg,bot)
        if action.startswith("pub:"):
            slug=action[4:]
            if slug not in PACKS: raise ValueError("Unknown pack.")
            return await msg.reply_text("Choose format and mode. Queued mode is recommended for animations.",
                reply_markup=keyboard([[button(f"Queue {ext.upper()}",f"ask:{slug}:{fmt}:queued"),
                                        button(f"Direct {ext.upper()}",f"ask:{slug}:{fmt}:direct")]
                                       for fmt,ext in FORMATS.items()]+[[button("Back","publish")]]))
        if action.startswith("ask:") or action=="allask":
            jobs=[(slug,spec.default_format,"queued") for slug,spec in PACKS.items()] if action=="allask" else [tuple(action.split(":")[1:])]
            token=_token(update,context,"queue",jobs)
            return await msg.reply_text(f"Confirm publication of {len(jobs)} pack(s) using built-in artwork?",
                reply_markup=keyboard([[button("Confirm",f"ok:{token}"),button("Cancel","cancel")]]))
        if action.startswith("ok:"):
            op,data=_consume(update,context,action[3:])
            if op=="assign":
                slot,record=data
                # Revalidate at confirmation, since the prompt may be stale.
                record=await I.verify_id(bot,record["id"])
                await asyncio.to_thread(I.assign,bot.id,slot,record)
                await msg.reply_text("Saved. Supported gameplay will use the replacement.")
                return await show_slot(msg,bot,slot)
            if op=="reset":
                await asyncio.to_thread(I.reset,bot.id,data)
                await msg.reply_text("Restored current pack defaults.")
                return await map_home(msg)
            if op=="undo":
                await asyncio.to_thread(I.undo,bot.id,data)
                return await history_view(msg,bot)
            if op=="queue":
                for slug,fmt,mode in data:
                    await asyncio.to_thread(Q.enqueue,bot.id,uid,slug,fmt,mode)
                return await queue_view(msg,bot)
        raise ValueError("Unknown Studio action.")
    except ValueError as exc:
        await msg.reply_text(str(exc))
    except TelegramError as exc:
        await msg.reply_text("Telegram could not complete the action: "+S.safe_telegram_reason(exc))
    except Exception as exc:
        logger.warning("Studio V3 action failed (%s)",type(exc).__name__)
        await msg.reply_text("Studio action failed safely. Check the queue or try again.")


async def command(update,context):
    from handlers.emojipack import authorized
    if not authorized(update): return
    msg,bot=update.effective_message,context.bot
    cmd=msg.text.split()[0].split("@")[0].lower()
    args=context.args
    try:
        if cmd=="/emojistudio": return await run(update,context,"home")
        if cmd=="/emojiqueue": return await run(update,context,"queue")
        if cmd=="/emojipause": return await run(update,context,"pause")
        if cmd=="/emojiresume": return await run(update,context,"resume")
        if cmd=="/emojihistory": return await run(update,context,"history")
        if cmd=="/emojireset": return await run(update,context,"reset:"+args[0] if args else "resetall")
        if cmd=="/emojiimport":
            if not args: return await run(update,context,"import")
            if args[0]=="capture":
                ids=I.capture_ids(msg.reply_to_message)
                if len(ids)!=1: raise ValueError("Reply to exactly one custom emoji.")
                rec=await I.verify_id(bot,ids[0])
                return await msg.reply_text(f"Custom emoji ID: {rec['id']}\nUse /emojimap SLOT {rec['id']} to assign.")
            if args[0]=="remove" and len(args)==2:
                await asyncio.to_thread(I.remove_inventory,bot.id,args[1])
                return await msg.reply_text("Inventory removed. Active assignments are unchanged.")
            if args[0]=="list":
                inventory,_=await asyncio.to_thread(I.read,bot.id)
                return await msg.reply_text("\n".join(f"{n}: {len(v)} emojis" for n,v in inventory.items()) or "No imported packs.")
            name,records=await I.fetch_inventory(bot,args[0])
            await asyncio.to_thread(I.store_inventory,bot.id,name,records)
            data=BytesIO(json.dumps(records,ensure_ascii=False,indent=2).encode())
            data.name="emoji_import.json"
            return await msg.reply_document(data,caption=f"Imported {len(records)} IDs. Assign any ID using /emojimap SLOT ID.")
        if cmd=="/emojimap":
            if not args or args[0]=="slots": return await run(update,context,"map")
            if len(args)>2: raise ValueError("Usage: /emojimap SLOT [ID]")
            slot=I.slot_key(args[0])
            ids=[args[1]] if len(args)==2 else I.capture_ids(msg.reply_to_message)
            if not ids: return await prompt(update,context,slot)
            if len(ids)!=1: raise ValueError("Choose exactly one custom emoji.")
            return await propose(update,context,slot,await I.verify_id(bot,ids[0]))
        if cmd=="/emojitest":
            if not args: return await run(update,context,"map")
            return await show_slot(msg,bot,I.slot_key(args[0]))
    except ValueError as exc:
        await msg.reply_text(str(exc))
    except TelegramError as exc:
        await msg.reply_text("Telegram could not complete the action: "+S.safe_telegram_reason(exc))
    except Exception as exc:
        logger.warning("Studio V3 command failed (%s)",type(exc).__name__)
        await msg.reply_text("Studio action failed safely.")


def register(app):
    app.add_handler(CommandHandler(["emojistudio","emojimap","emojiimport","emojiqueue",
        "emojipause","emojiresume","emojireset","emojihistory","emojitest"],command,block=False))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & ~filters.COMMAND &
        (filters.TEXT | filters.Sticker.ALL),capture_reply,block=False),group=25)
    if app.job_queue:
        app.job_queue.run_repeating(Q.worker,interval=10,first=10,name="cmu_emoji_queue_v3",
            job_kwargs={"max_instances":1,"coalesce":True})
