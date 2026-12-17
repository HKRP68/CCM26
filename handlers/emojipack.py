"""Private, explicitly owner-only CMU emoji pack manager."""
import asyncio
from html import escape
from io import BytesIO
import json
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, TelegramError
from telegram.ext import CallbackQueryHandler, CommandHandler

from services.admin_ids import configured_owner_ids, env_admin_ids
from services import cmu_emoji_pack as pack

logger = logging.getLogger(__name__)
_LOCKS = {}


def authorized(update):
    user, chat = update.effective_user, update.effective_chat
    if not (user and chat and chat.type == "private" and chat.id == user.id):
        return False
    owners = configured_owner_ids()
    return user.id in (owners if owners else env_admin_ids())


def menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎨 Emoji Studio V3", callback_data="emojipack:v3:home")],
        [InlineKeyboardButton("Emoji Studio V2", callback_data="emojipack:studio:home")],
        [InlineKeyboardButton("Publish all 33", callback_data="emojipack:publish")],
        [InlineKeyboardButton("Preview", callback_data="emojipack:preview"),
         InlineKeyboardButton("Sync IDs", callback_data="emojipack:sync")],
        [InlineKeyboardButton("Export emoji IDs", callback_data="emojipack:export")],
    ])


async def panel(message, bot):
    name, ids = await asyncio.to_thread(pack.load_registry, bot.id)
    text = ("<b>CMU Emoji Manager</b>\n\n"
            "33 static cricket delivery emojis · 100 × 100\n"
            f"Synced: {len(ids)}/33\n"
            "Publishing does not change match gameplay.\n\n"
            "To use the original artwork, send the 33-emoji ZIP as a file, "
            "then reply to it with /emojipack publish confirm. "
            "Otherwise the button uses built-in artwork.")
    if name:
        text += f'\n\n<a href="https://t.me/addemoji/{escape(name, quote=True)}">Open emoji pack</a>'
    await message.reply_text(text, parse_mode="HTML", reply_markup=menu(),
                             disable_web_page_preview=True)


async def _reply_preview(message, registry):
    if registry:
        try:
            await message.reply_text(pack.preview_text(registry), parse_mode="HTML")
        except BadRequest:
            await message.reply_text(pack.preview_text(custom=False), parse_mode="HTML")
    else:
        await message.reply_photo(await asyncio.to_thread(pack.preview_image),
                                  caption="Built-in artwork · 25 core + 8 extended ODI emojis")


async def _archive_from_reply(message, bot):
    reply = message.reply_to_message
    if not reply:
        return None
    document = reply.document
    if not document or not document.file_name or not document.file_name.lower().endswith(".zip"):
        raise ValueError("Reply to the original emoji ZIP file, or send the command without a reply.")
    if not document.file_size or document.file_size > pack.MAX_ARCHIVE:
        raise ValueError("Emoji ZIP must be under 2 MB.")
    file = await bot.get_file(document.file_id)
    blob = await file.download_as_bytearray()
    return await asyncio.to_thread(pack.archive_artwork, bytes(blob))


async def perform(update, context, action):
    message, bot = update.effective_message, context.bot
    if not authorized(update):
        return
    try:
        if action == "menu":
            await panel(message, bot)
        elif action == "preview":
            _, registry = await asyncio.to_thread(pack.load_registry, bot.id)
            await _reply_preview(message, registry)
        elif action == "export":
            name, registry = await asyncio.to_thread(pack.load_registry, bot.id)
            if not registry:
                await message.reply_text("No synced IDs yet. Publish or sync first.")
                return
            data = BytesIO(json.dumps({"pack": name, "ids": registry}, indent=2).encode())
            data.name = "cmu_custom_emoji_ids.json"
            await message.reply_document(data)
        elif action == "publish":
            await message.reply_text(
                "Create the 33-emoji pack with the built-in artwork? "
                "Existing packs are never replaced. For the original ZIP use the reply command.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("Confirm publish", callback_data="emojipack:confirm")],
                    [InlineKeyboardButton("Cancel", callback_data="emojipack:menu")],
                ]),
            )
        elif action in {"confirm", "sync"}:
            if action=="confirm":
                from services.cmu_emoji_queue import snapshot, TERMINAL, now
                _,cooldown,jobs=await asyncio.to_thread(snapshot,bot.id)
                if cooldown>now() or any(j["status"] not in TERMINAL for j in jobs):
                    raise ValueError("V3 publishing queue is active. Use /emojiqueue instead.")
            lock = _LOCKS.setdefault(bot.id, asyncio.Lock())
            if lock.locked():
                await message.reply_text("An emoji operation is already running. Use Sync IDs afterward.")
                return
            async with lock:
                # The ZIP reply is accepted only from the typed, explicitly confirmed command.
                images = (await _archive_from_reply(message, bot)
                          if action == "confirm" and update.callback_query is None else None)
                await message.reply_text("Publishing / syncing emoji IDs…")
                name, registry, created = await pack.publish_or_sync(
                    bot, update.effective_user.id, publish=action == "confirm", images=images)
                await asyncio.to_thread(pack.store_registry, bot.id, name, registry)
                verb = "Published" if created else "Existing pack synced (artwork unchanged)"
                await message.reply_text(
                    f"<b>{verb}</b> · {len(registry)}/33 IDs\n"
                    f'<a href="https://t.me/addemoji/{escape(name, quote=True)}">Add CMU emoji pack</a>',
                    parse_mode="HTML", reply_markup=menu(), disable_web_page_preview=True)
                await _reply_preview(message, registry)
    except ValueError as exc:
        await message.reply_text(str(exc))
    except TelegramError:
        # Never echo HTTP request URLs or tokens. A timeout may occur after
        # Telegram created the pack; the deterministic name makes sync safe.
        await message.reply_text(
            "Telegram could not complete the request. Check the bot's permissions "
            "and Premium eligibility, then use Sync IDs before retrying.")
    except Exception as exc:
        logger.error("Emoji manager failed (%s)", type(exc).__name__)
        await message.reply_text("Emoji manager failed. Existing gameplay is unchanged; try Sync IDs.")


async def command(update, context):
    if not authorized(update):
        if update.effective_chat and update.effective_chat.type == "private":
            await update.effective_message.reply_text("This command is restricted to configured bot owners.")
        return
    args = [arg.lower() for arg in context.args]
    if args == ["v3"]:
        from handlers import emoji_studio_v3
        return await emoji_studio_v3.run(update,context,"home")
    if args and args[0] == "studio":
        from handlers import emoji_studio
        if len(args) == 1:
            studio_action = "home"
        elif len(args) == 5 and args[1] == "publish" and args[4] == "confirm":
            studio_action = f"confirm:{args[2]}:{args[3]}"
        else:
            await update.effective_message.reply_text(
                "Usage: /emojipack studio OR reply to a ZIP: /emojipack studio publish PACK FORMAT confirm")
            return
        await emoji_studio.perform(update, context, studio_action,
                                   _LOCKS.setdefault(context.bot.id, asyncio.Lock()))
        return
    if not args:
        action = "menu"
    elif args == ["publish", "confirm"]:
        action = "confirm"
    elif len(args) == 1 and args[0] in {"preview", "publish", "sync", "export"}:
        action = args[0]
    else:
        await update.effective_message.reply_text(
            "Usage: /emojipack [preview | publish | publish confirm | sync | export]")
        return
    await perform(update, context, action)


async def callback(update, context):
    query = update.callback_query
    if not authorized(update):
        await query.answer("Owner-only private command.", show_alert=True)
        return
    action = (query.data or "").partition(":")[2]
    if action.startswith("v3:"):
        from handlers import emoji_studio_v3
        await query.answer()
        return await emoji_studio_v3.run(update,context,action[3:])
    if action.startswith("studio:"):
        from handlers import emoji_studio
        await query.answer()
        await emoji_studio.perform(update, context, action[len("studio:"):],
                                   _LOCKS.setdefault(context.bot.id, asyncio.Lock()))
        return
    if action not in {"menu", "preview", "publish", "confirm", "sync", "export"}:
        await query.answer("Invalid action.", show_alert=True)
        return
    await query.answer()
    await perform(update, context, action)


def register(app):
    app.add_handler(CommandHandler("emojipack", command, block=False))
    app.add_handler(CallbackQueryHandler(callback, pattern=r"^emojipack:", block=False))
    from handlers import emoji_studio_v3
    emoji_studio_v3.register(app)
