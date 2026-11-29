"""/app command — opens the Telegram Mini App for the user.

The Mini App URL is set via the WEBAPP_URL environment variable. If not
set, the command tells the admin to configure it.

Telegram only opens https URLs as Mini Apps. Render.com gives you HTTPS
out of the box; for local dev use a tunnel like ngrok.
"""

import logging
import os
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import ContextTypes

logger = logging.getLogger(__name__)


async def _open_live_match(update, ctx, is_private):
    """Offer the caller's live match, or ``False`` to show the hub home.

    The match in this chat wins; a Live Event fixture is the fallback, so a
    player in one gets their fixture without typing its id. Never raises: /app
    must still open the Mini App if any of this fails.
    """
    chat = update.effective_chat
    user = update.effective_user
    if chat is None or user is None:
        return False
    try:
        from handlers.cipl_play import _display_match_id, _find_cipl_match_in_chat
        from services.match_broadcast import play_match_keyboard

        mid, state = await _find_cipl_match_in_chat(ctx, chat.id)
        token = _display_match_id(state) if mid is not None else None
        if token is None:
            from services import match_resolver

            ref = await match_resolver.aevent_fallback(
                user.id, chat_id=chat.id, with_state=False)
            token = ref.token if ref else None
        if token is None:
            return False
        markup = play_match_keyboard(str(token), chat_id=chat.id,
                                     is_private=is_private,
                                     label="🎮 Play in Mini App")
        if markup is None:
            return False
        await update.message.reply_text(
            "🏏 <b>Your match is live.</b>\n\n"
            "Open it in the Mini App for the full board — scorecard, "
            "commentary and your picks.",
            parse_mode="HTML", reply_markup=markup)
        return True
    except Exception:
        logger.exception("/app could not target the live match (non-fatal)")
        return False


async def app_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    webapp_url = os.getenv("WEBAPP_URL", "").strip()
    if not webapp_url:
        await update.message.reply_text(
            "⚠️ <b>Mini App not configured.</b>\n\n"
            "<i>Admin: set the <code>WEBAPP_URL</code> env var to your "
            "deployed URL ending in <code>/webapp</code>.</i>",
            parse_mode="HTML",
        )
        return
    if not webapp_url.startswith("https://"):
        await update.message.reply_text(
            "⚠️ Mini App URL must be HTTPS. Current: " + webapp_url[:80],
            parse_mode="HTML",
        )
        return

    # WebApp buttons only work in PRIVATE chats. In groups, fall back to a
    # url= deep link.
    chat_type = (update.effective_chat.type
                 if update.effective_chat else "private")
    is_private = (chat_type == "private")

    # Open ON the live match when there is one, instead of the hub home. The
    # match-aware button already understands every match namespace
    # (match_broadcast._cricket_webapp_url maps "competition-7" and "event-12"
    # to the Arena's own query parameters), so this needs no new URL plumbing.
    if await _open_live_match(update, ctx, is_private):
        return

    text = ("🚨 <b>Your rewards are getting away!</b>\n\n"
            "Open the <b>CricMaster Mini App</b> now, complete your quests, "
            "and grab coins, gems, packs, and squad upgrades before the daily "
            "reset wipes your easy progress.\n\n"
            "🎯 <b>Quest hack:</b> check the Mini App first, claim what is ready, "
            "then finish the fastest missions to flex a stronger XI.\n\n"
            "<i>📺 Bonus: quick ads can unlock extra spins and daily rewards.</i>")

    if is_private:
        button = InlineKeyboardButton(
            "🎯 Open Mini App + Quests",
            web_app=WebAppInfo(url=webapp_url),
        )
    else:
        # Group chat — must use a named-Mini-App deep link. Do not fall back to
        # t.me/<bot>?startapp=..., as bots without a Main Mini App send users
        # to the bot DM instead of opening the requested app.
        from services.miniapp_buttons import miniapp_deep_link
        # Encode the origin group so Mini App actions echo back into this chat.
        _chat_id = update.effective_chat.id if update.effective_chat else None
        # Also persist the origin server-side now, so activity echoes work even
        # if Telegram drops the start_param from the signed initData / caches the
        # Mini App page.
        if _chat_id is not None and update.effective_user:
            try:
                from services.telegram_user_service import record_miniapp_origin
                record_miniapp_origin(update.effective_user.id, _chat_id)
            except Exception:
                pass
        deep_link = miniapp_deep_link("home", origin_chat_id=_chat_id)
        if not deep_link:
            await update.message.reply_text(
                "⚠️ Group Mini App links are not configured.\n\n"
                "<i>Admin: set both BOT_USERNAME and MINIAPP_NAME to the "
                "named Mini App configured in BotFather.</i>",
                parse_mode="HTML",
            )
            return
        button = InlineKeyboardButton("🎯 Open Mini App + Quests", url=deep_link)

    kb = InlineKeyboardMarkup([[button]])
    await update.message.reply_text(text, parse_mode="HTML", reply_markup=kb)
