"""Admin preview/confirmation; captain consent remains in /continue."""
import asyncio
import html
import logging
import secrets
import time
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from services import blackbox_restore as svc
from services.match_state_store import get_match_lock, _mem_key
from services.admin_ids import is_bot_admin

logger=logging.getLogger(__name__)
TTL=300
KEY="blackbox_restore_previews"


def _id(token):
    token=token.removeprefix("#")
    if not token.isascii() or not token.isdigit() or len(token)>10 or not 0<int(token)<=2147483647:
        raise svc.RestoreError("Use /blackboxrestore #MatchID or /blackboxrestore TournamentID FixtureNo")
    return int(token)


def _requests(context):
    requests=context.bot_data.setdefault(KEY,{})
    now=time.monotonic()
    for token,row in list(requests.items()):
        if now>row["expires"]:
            requests.pop(token,None)
    return requests


async def preview(update,context,mid):
    msg,user,chat=update.effective_message,update.effective_user,update.effective_chat
    if not user or not msg or not chat or not is_bot_admin(user.id):
        return
    try:
        data=await asyncio.to_thread(svc.preview,mid)
        token=secrets.token_urlsafe(12)
        requests=_requests(context)
        if len(requests)>=64:
            requests.pop(next(iter(requests)))
        requests[token]=dict(data,owner=user.id,request_chat=chat.id,expires=time.monotonic()+TTL)
        kb=InlineKeyboardMarkup([[InlineKeyboardButton("Prepare & save",callback_data=f"bbr:{token}:yes"),
                                 InlineKeyboardButton("Cancel",callback_data=f"bbr:{token}:no")]])
        await msg.reply_text(
            f"<b>🛟 BLACK BOX RESTORE · #{mid}</b>\n"
            f"Tournament {data['tournament']} · Fixture {data['fixture']}\n"
            f"<blockquote>{html.escape(data['description'])}\n"
            f"Checkpoint: {html.escape(data['timestamp'])}\nRecorded deliveries: {data['deliveries']}\n"
            f"Saved action: {html.escape(data['action'])}</blockquote>\n"
            "Only committed progress is recoverable. Any newer unsaved balls cannot be guaranteed. "
            "Confirm only when both captains agree this score is correct and no other bot process is playing it.\n"
            "This prepares a saved match. A captain must use /continue in the original group.",
            parse_mode="HTML",reply_markup=kb)
    except svc.RestoreError as exc:
        await msg.reply_text(str(exc))
    except Exception:
        logger.exception("Black Box preview failed %s",mid)
        await msg.reply_text("Restore preview failed; no match was changed.")


async def restore_handler(update,context):
    if not update.effective_user or not is_bot_admin(update.effective_user.id):
        return
    try:
        args=list(getattr(context,"args",[]) or [])
        if len(args)==1:
            mid=_id(args[0])
        elif len(args)==2:
            mid=await asyncio.to_thread(svc.resolve_fixture,*map(_id,args))
        else:
            raise svc.RestoreError("Use /blackboxrestore #MatchID or /blackboxrestore TournamentID FixtureNo")
        await preview(update,context,mid)
    except svc.RestoreError as exc:
        await update.effective_message.reply_text(str(exc))
    except Exception:
        logger.exception("Black Box fixture lookup failed")
        await update.effective_message.reply_text("Restore lookup failed; no match was changed.")


async def restore_callback(update,context):
    q=update.callback_query
    if not q or not update.effective_chat:
        return
    _,token,action=q.data.split(":")
    requests=_requests(context)
    data=requests.get(token)
    if (not data or data["owner"]!=q.from_user.id or
            data["request_chat"]!=update.effective_chat.id or not is_bot_admin(q.from_user.id)):
        await q.answer("This restore request is expired or belongs to another admin.",show_alert=True)
        return
    if action not in ("yes","no"):
        await q.answer()
        return
    requests.pop(token,None)
    await q.answer()
    if action=="no":
        await q.edit_message_reply_markup(reply_markup=None)
        return
    mid=data["mid"]
    from handlers import cipl_play as cp
    lock=get_match_lock(mid)
    try:
        await asyncio.wait_for(lock.acquire(),timeout=5)
    except asyncio.TimeoutError:
        await q.message.reply_text("Match is busy. Open a new restore preview.")
        return
    try:
        # Even a stale in-memory copy may contain unsaved balls. Do not discard
        # it or overwrite a live row through a forced write.
        if (context.bot_data.get(_mem_key(mid)) or cp._is_dirty(context,mid)
                or cp._super_over_active(context,mid) or cp.timer_armed(context,mid)):
            raise svc.RestoreError("Runtime match data survives. Use /rcl or existing pause/recovery tools.")
        await asyncio.to_thread(svc.prepare,mid,data["digest"],q.from_user.id)
    except svc.RestoreError as exc:
        await q.message.reply_text(str(exc))
        return
    except Exception:
        logger.exception("Black Box restore failed %s",mid)
        await q.message.reply_text("Restore could not be verified. Inspect /saved before retrying.")
        return
    finally:
        lock.release()
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass
    text=f"✅ Match #{mid} restored as a saved match. Original fixture and recorded statistics preserved.\nEither captain can now use /continue #{mid} in the original tournament group."
    await q.message.reply_text(text)
    if update.effective_chat.id!=data["chat_id"]:
        try:
            await context.bot.send_message(data["chat_id"],text)
        except Exception:
            logger.warning("Restore notice could not reach original chat %s",mid,exc_info=True)
