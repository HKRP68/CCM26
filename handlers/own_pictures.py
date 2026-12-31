"""Main bot: the admins approve the pictures owners chose for their players (services/own_pictures.py)."""
import asyncio
import io
import logging
import time
from html import escape

from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup as Keys

from services.admin_ids import configured_reviewer_ids, is_reviewer

logger = logging.getLogger(__name__)
PATTERN = r"^ownpic:(ok|as|no|back|r):\d{1,9}(:[a-z]+)?$"
AGAIN = 1800            # seconds before nobody reached is tried again
_later = {}


def _read(view):
    from database import get_session
    session = get_session()
    try:
        return view(session)
    finally:
        session.rollback()
        session.close()


def _keys(picture_id, kind):
    lines = [[Button("✅ Approve", callback_data=f"ownpic:ok:{picture_id}"), Button("❌ Reject", callback_data=f"ownpic:no:{picture_id}")]]
    if kind == "drawing":
        lines.append([Button("📷 It is a real photo: approve without jersey", callback_data=f"ownpic:as:{picture_id}")])
    return Keys(lines)


def _why(picture_id):
    from services.own_pictures import REASONS
    keys = [Button(label, callback_data=f"ownpic:r:{picture_id}:{key}") for key, (label, _said) in REASONS.items()]
    return Keys([keys[i:i + 2] for i in range(0, len(keys), 2)] + [[Button("« Back", callback_data=f"ownpic:back:{picture_id}")]])


def _words(row):
    from services.own_pictures import DRAWING, KINDS
    return (f"🖼 <b>{escape(row.player_name)}</b>, {escape(row.team or '')}\nSent by {escape(row.sent_name or str(row.sent_by))} as: <b>{KINDS[row.kind]}</b>\n\n"
            + ("Approve it only when it really is a drawing. " if row.kind == DRAWING else "") + "It goes on the cards of this team when you approve it.")


async def review_job(context):
    """New pictures go to every admin, once."""
    from services import own_pictures as P
    try:
        rows = await asyncio.to_thread(_read, lambda session: P.listed(session, P.WAITING, unasked=True))
        for row in rows[:10]:
            if _later.get(row.id, 0) > time.monotonic():
                continue
            card, reached = await asyncio.to_thread(_read, lambda session: P.preview(session, row.id)), 0
            for admin in sorted(configured_reviewer_ids()) if card else ():
                try:
                    await context.bot.send_photo(admin, io.BytesIO(card), caption=_words(row), parse_mode="HTML", reply_markup=_keys(row.id, row.kind))
                    reached += 1
                except Exception as exc:
                    logger.info("a player's picture did not reach admin %s (%s)", admin, type(exc).__name__)
            if reached:
                await asyncio.to_thread(P.mark, row.id, "asked")
            else:                           # the website shows it meanwhile
                _later[row.id] = time.monotonic() + AGAIN
    except Exception:
        logger.exception("the players' pictures could not be sent to the admins")


async def pressed(update, _context):
    from services import own_pictures as P
    query = update.callback_query
    if not is_reviewer(query.from_user.id):
        return await query.answer("These buttons are for bot admins and approval reviewers.", show_alert=True)
    _, act, picture_id, *more = query.data.split(":")
    picture_id = int(picture_id)
    try:
        if act == "no":
            await query.answer()
            return await query.edit_message_reply_markup(_why(picture_id))
        if act == "back":
            row = next((r for r in await asyncio.to_thread(_read, lambda session: P.listed(session, P.WAITING)) if r.id == picture_id), None)
            await query.answer(None if row else "That picture was decided already.")
            return await query.edit_message_reply_markup(_keys(row.id, row.kind) if row else None)
        yes, reason = act != "r", P.REASONS.get(more[0] if more else "")
        if not yes and reason is None:
            return await query.answer()
        row = await asyncio.to_thread(P.decide, picture_id, yes, by=query.from_user.full_name, kind=P.PHOTO if act == "as" else None, reason=reason and reason[1])
        if row is None:
            await query.answer("That picture was decided already, or the owner sent a newer one.", show_alert=True)
            return await query.edit_message_reply_markup(None)
        await query.answer("Approved." if yes else "Rejected.")
        await query.edit_message_caption(f"{'✅ Approved' if yes else '❌ Rejected: ' + escape(reason[0])}\n<b>{escape(row.player_name)}</b>. Stats HQ tells the owner.", parse_mode="HTML")
    except Exception:
        logger.exception("a button under a player's picture failed")
        try:
            await query.answer("That did not work. Try again, or decide on the website.", show_alert=True)
        except Exception:
            pass
