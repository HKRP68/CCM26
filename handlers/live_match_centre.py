"""Opponent-only lookup and refresh of the shared match centre pin."""
import asyncio

from database import get_session
from services import live_match_centre as centre
from telegram import InlineKeyboardButton, InlineKeyboardMarkup


def _match_ids(chat_id,requested):
    from models import Match
    session=get_session()
    try:
        query=session.query(Match.id).filter(Match.chat_id==chat_id,
            Match.status.in_(("active","playing","in_progress")))
        if requested is not None:
            query=query.filter(Match.id==requested)
        return [r[0] for r in query.order_by(Match.id.desc()).limit(100)]
    finally:
        session.close()


async def livematch_handler(update,context):
    from handlers import cipl_play as cp
    message=update.effective_message
    chat=update.effective_chat
    owner=update.effective_user.id
    args=context.args or []
    if len(args)>1 or args and (not args[0].isdigit() or int(args[0])<=0):
        await message.reply_text("Use /livematch or /livematch MATCH_ID.")
        return
    requested=int(args[0]) if args else None
    ids=await asyncio.to_thread(_match_ids,chat.id,requested)
    matches=[]
    for mid in ids:
        state=await cp._gs(context,mid)
        if (centre.eligible(state) and state.get("chat_id")==chat.id and
                owner in (state.get("bat_user_tg"),state.get("bowl_user_tg")) and
                state.get("pinned_msg_id")):
            matches.append(state)
    if not matches:
        await message.reply_text("No pinned live tournament centre for your match in this chat.")
        return
    if len(matches)>1:
        await message.reply_text("Choose your match by ID:\n"+"\n".join(
            f"/livematch {s['match_id']} — {s.get('bat_team_name','')} v {s.get('bowl_team_name','')}"
            for s in matches[:10]))
        return
    state=matches[0]
    centre.schedule(context,state)
    pin=int(state["pinned_msg_id"])
    # Do not publish a second centre. Jump to the original message when the
    # chat supports message links; otherwise reply to that exact pin.
    url=None
    if chat.username:
        url=f"https://t.me/{chat.username}/{pin}"
    elif str(chat.id).startswith("-100"):
        url=f"https://t.me/c/{str(chat.id)[4:]}/{pin}"
    if url:
        await message.reply_text("Your complete Live Match Centre is pinned and refresh requested.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Open pinned centre",url=url)]]))
    else:
        await message.reply_text("Refresh requested for your pinned Live Match Centre.",
                                 reply_to_message_id=pin)
