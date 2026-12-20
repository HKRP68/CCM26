"""Studio menu and guarded actions; called only by the existing emoji manager."""
import asyncio
from html import escape
from io import BytesIO
import json
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, TelegramError
from services import cmu_emoji_studio as S, cmu_emoji_pack as legacy
from services.cmu_emoji_catalog import PACKS, FORMATS

logger=logging.getLogger(__name__)


def button(label, action):
    return InlineKeyboardButton(label,callback_data=f"emojipack:studio:{action}")


def keyboard(rows):
    return InlineKeyboardMarkup(rows)


async def show(message, bot):
    rows=await asyncio.to_thread(S.load,bot.id)
    _,old=await asyncio.to_thread(legacy.load_registry,bot.id)
    text=["<b>CMU Emoji Studio V2</b>","233 designs · 11 Telegram sets",
          f"Original deliveries: {len(old)}/33 synced"]
    buttons=[]
    for slug,spec in PACKS.items():
        row=rows.get(slug)
        status="🟢" if row and row["enabled"] else "🔵" if row else "⚪"
        text.append(f"{status} {escape(spec.title)} · {len(spec.items)} · "
                    f"{escape(row['format']) if row else 'not synced'}")
        buttons.append([button(f"{status} {spec.title}",f"open:{slug}")])
    buttons.extend([[button("Publish all packs","bulk"),button("Sync all","syncall")],
                    [button("Export IDs","export"),InlineKeyboardButton("Original delivery pack",callback_data="emojipack:menu")]])
    await message.reply_text("\n".join(text),parse_mode="HTML",reply_markup=keyboard(buttons))


async def show_pack(message,bot,slug):
    row=(await asyncio.to_thread(S.load,bot.id)).get(slug)
    spec=PACKS[slug]
    fmt=row["format"] if row else spec.default_format
    text=f"<b>{escape(spec.title)}</b> · {len(spec.items)}\n"
    if row:
        text+=f"Selected: {fmt} · {'enabled' if row['enabled'] else 'disabled'}\n"
        text+=f'<a href="https://t.me/addemoji/{escape(row["name"],quote=True)}">Open pack</a>\n'
    else:
        text+="Not published or synced.\n"
    text+="Choose PNG, TGS or WEBM. To supply artwork, reply to a ZIP with /emojipack studio publish PACK FORMAT confirm. New sets start disabled."
    controls=[[button("Preview selected","preview:"+slug),button("Export filenames","files:"+slug)],
              [button("PNG preview",f"visual:{slug}:static"),
               button("TGS preview",f"visual:{slug}:animated"),
               button("WEBM preview",f"visual:{slug}:video")]]
    for f,ext in FORMATS.items():
        controls.append([button("Publish "+ext.upper(),f"ask:{slug}:{f}"),
                         button("Sync "+ext.upper(),f"sync:{slug}:{f}")])
    if row:
        controls.append([button("Disable" if row["enabled"] else "Enable",
                                f"{'off' if row['enabled'] else 'on'}:{slug}")])
    controls.append([button("Back","home")])
    await message.reply_text(text,parse_mode="HTML",reply_markup=keyboard(controls),
                             disable_web_page_preview=True)


async def visual_preview(message,spec,fmt):
    """Show built-in assets, not a misleading list of bare labels."""
    from services.cmu_emoji_preview import render
    caption=(f"{spec.title} · {len(spec.items)} · {FORMATS[fmt].upper()}\n"
             "Built-in artwork preview. Not a published pack; imported artwork may differ.")
    try:
        # Keep CPU and large images away from the event loop.
        media=await asyncio.to_thread(render,spec,fmt)
        if fmt=="static":
            await message.reply_photo(media,caption=caption)
        else:
            await message.reply_animation(media,caption=caption+"\nLoop approximates the exported animation.")
    except BadRequest:
        # A client/server GIF rejection still leaves a visual contact sheet.
        media=await asyncio.to_thread(render,spec,"static")
        await message.reply_photo(media,caption=caption+"\nAnimation unavailable; static artwork shown.")


async def _assets(message,bot,spec,fmt):
    reply=message.reply_to_message
    if not reply:
        return None
    doc=reply.document
    if not doc or not doc.file_name or not doc.file_name.lower().endswith(".zip"):
        raise ValueError("Reply to a ZIP document or send the command by itself.")
    if not doc.file_size or doc.file_size>S.MAX_ZIP:
        raise ValueError("ZIP must be under 16 MB.")
    file=await bot.get_file(doc.file_id)
    return await asyncio.to_thread(S.read_zip,bytes(await file.download_as_bytearray()),spec,fmt)


async def _one(bot,uid,slug,fmt,create,assets=None,progress=None,on_wait=None):
    name,ids,created=await S.publish(bot,uid,slug,fmt,create=create,assets=assets,progress=progress,on_wait=on_wait)
    await asyncio.to_thread(S.save,bot.id,slug,name,fmt,ids)
    return name,ids,created


async def perform(update,context,action,lock):
    # Recheck at every entry point, including confirmation callbacks.
    from handlers.emojipack import authorized
    if not authorized(update):
        return
    message,bot=update.effective_message,context.bot
    parts=action.split(":")
    op=parts[0]
    slug=parts[1] if len(parts)>1 else None
    fmt=parts[2] if len(parts)>2 else None
    try:
        if action=="home":
            return await show(message,bot)
        if action=="bulk":
            return await message.reply_text(
                "Create missing sets in their default formats (TGS for events, tactics and milestones). "
                "Existing sets are synced, never replaced. Newly published packs remain disabled.",
                reply_markup=keyboard([[button("Confirm publish all","bulkconfirm"),button("Cancel","home")]]))
        if action=="export":
            rows=await asyncio.to_thread(S.load,bot.id)
            name,ids=await asyncio.to_thread(legacy.load_registry,bot.id)
            data=BytesIO(json.dumps({"deliveries":{"name":name,"ids":ids},"packs":rows},
                                    indent=2,ensure_ascii=False).encode())
            data.name="cmu_studio_ids.json"
            return await message.reply_document(data)
        if slug in PACKS and len(parts)==2:
            spec=PACKS[slug]
            if op=="open":
                return await show_pack(message,bot,slug)
            if op=="preview":
                row=(await asyncio.to_thread(S.load,bot.id)).get(slug)
                if row and row.get("ids"):
                    try:
                        await message.reply_text(
                            S.preview(spec,row),parse_mode="HTML")
                        return
                    except BadRequest:
                        await message.reply_text(
                            "Telegram rejected the custom emoji preview. Showing built-in artwork instead.")
                return await visual_preview(message,spec,
                    row["format"] if row else spec.default_format)
            if op=="files":
                data=BytesIO(json.dumps({"pack":slug,"keys":[d.key for d in spec.items],
                    "formats":FORMATS},indent=2).encode())
                data.name=f"cmu_{slug}_manifest.json"
                return await message.reply_document(data)
        if op=="visual" and slug in PACKS and fmt in FORMATS and len(parts)==3:
            return await visual_preview(message,PACKS[slug],fmt)
        if op=="ask" and slug in PACKS and fmt in FORMATS and len(parts)==3:
            return await message.reply_text(f"Publish or sync {PACKS[slug].title} ({fmt})?",
                reply_markup=keyboard([[button("Confirm",f"confirm:{slug}:{fmt}"),
                                        button("Cancel",f"open:{slug}")]]))
        if not (action in {"bulkconfirm","syncall"} or
                (slug in PACKS and ((op in {"on","off"} and len(parts)==2) or
                (op in {"confirm","sync"} and fmt in FORMATS and len(parts)==3)))):
            raise ValueError("Unknown studio action.")
        if op=="confirm" or action=="bulkconfirm":
            from services.cmu_emoji_queue import snapshot, TERMINAL, now
            _,cooldown,jobs=await asyncio.to_thread(snapshot,bot.id)
            if cooldown>now() or any(j["status"] not in TERMINAL for j in jobs):
                raise ValueError("V3 publishing queue is active. Use /emojiqueue instead.")
        if lock.locked():
            raise ValueError("An emoji operation is already running. Sync after it finishes.")
        async with lock:
            if op in {"on","off"}:
                await asyncio.to_thread(S.enable,bot.id,slug,op=="on")
                return await show_pack(message,bot,slug)
            if action in {"bulkconfirm","syncall"}:
                create=action=="bulkconfirm"
                await message.reply_text("Processing sets sequentially. Existing gameplay is unaffected.")
                result=[]
                rows=await asyncio.to_thread(S.load,bot.id)
                try:
                    name,ids,_=await legacy.publish_or_sync(bot,update.effective_user.id,publish=create)
                    await asyncio.to_thread(legacy.store_registry,bot.id,name,ids)
                    result.append(f"Deliveries: {len(ids)}/33")
                except ValueError:
                    result.append("Deliveries: not synced")
                except TelegramError:
                    return await message.reply_text("Telegram stopped the bulk operation. Sync before retrying.")
                for slug,spec in PACKS.items():
                    fmt=rows.get(slug,{}).get("format",spec.default_format)
                    try:
                        _,ids,_=await _one(bot,update.effective_user.id,slug,fmt,create)
                        result.append(f"{spec.title}: {len(ids)}/{len(spec.items)}")
                    except ValueError:
                        result.append(f"{spec.title}: not synced")
                    except TelegramError as exc:
                        detail = str(exc) if isinstance(exc, S.StudioTelegramError) else S.safe_telegram_reason(exc)
                        result.append(f"{spec.title}: {detail}; remaining packs not attempted.")
                        logger.warning("Studio bulk stopped: %s", detail)
                        break
                return await message.reply_text("\n".join(result),reply_markup=keyboard([[button("Studio","home")]]))
            assets=await _assets(message,bot,PACKS[slug],fmt) if op=="confirm" and update.callback_query is None else None
            progress = on_wait = None
            if op == "confirm":
                try:
                    status = await message.reply_text(
                        f"Preparing {PACKS[slug].title} ({fmt})…")
                except TelegramError:
                    status = None
                if status is not None:
                    async def progress(done, total):
                        await status.edit_text(f"{PACKS[slug].title} · uploaded/reused {done}/{total}\nCreating the set only after every asset is accepted.")
                    async def on_wait(phase, delay):
                        await status.edit_text(
                            f"⏳ Telegram cooldown · {delay // 60}m {delay % 60}s\n{phase}\n"
                            "Uploads are retained. The bot will resume automatically after the required delay. "
                            "Do not tap Confirm again.")
            name,ids,created=await _one(bot,update.effective_user.id,slug,fmt,op=="confirm",assets,progress,on_wait)
            await message.reply_text(f"{'Published' if created else 'Synced'} {len(ids)} emojis. "
                                     f"https://t.me/addemoji/{name}")
            return await show_pack(message,bot,slug)
    except ValueError as exc:
        await message.reply_text(str(exc))
    except TelegramError as exc:
        detail = str(exc) if isinstance(exc,S.StudioTelegramError) else S.safe_telegram_reason(exc)
        logger.warning("Studio Telegram rejection: %s",detail)
        if isinstance(exc,S.StudioTelegramError) and exc.code=="RATE_LIMITED":
            hint = ("Retry the same format after the indicated delay. "
                    "The 30-minute automatic wait budget or retry limit was reached. "
                    "Successfully uploaded files are reused while this bot process stays running. "
                    "Switching formats will not resolve a rate limit.")
        else:
            hint = ("Sync the selected format before retrying. No existing set was overwritten. "
                    "If TGS is rejected as invalid, try Publish WEBM explicitly.")
        await message.reply_text(f"Telegram publishing failed.\nStage / reason: {detail}\n{hint}")
    except Exception as exc:
        logger.error("Emoji Studio operation failed (%s)",type(exc).__name__)
        await message.reply_text("Emoji Studio failed safely; existing gameplay is unchanged.")
