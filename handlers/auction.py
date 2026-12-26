"""The Franchise Auction's Telegram surface — ``/bid`` and everything around it.

Shaped like ``handlers/draft.py``, because an auction is the draft's sibling and
a room that has run one should not have to learn a second set of habits: the
event is bound to one group, the commands refuse anywhere else, and the admin
gate answers the person who typed it rather than pretending the command does
not exist.

Three things here are deliberately different from the draft.

**Nothing in this module announces.** Every mutating call writes an
``AuctionEvent`` and commits; ``services/auction_scheduler`` drains that log and
says it out loud. That is what lets the website drive the same auction without
reaching across the Flask/PTB boundary — and it makes the ``/pick`` invariant
(never let a Telegram failure roll back a committed action) hold here by
construction, since there is no Telegram call after the commit at all. The
two exceptions are replies by nature: ``/acall`` is itself the message (it
tags every owner), and ``/aretain`` answers with the offer card the franchise
presses Accept on.

**A successful ``/bid`` gets no reply.** Forty bids inside one lot would be
forty messages into a room that is already reading a live board; the bid is
acknowledged with a reaction on the bidder's own message, and the board carries
the price within a tick. A *refused* bid always answers, and always says what
would have worked instead — on a thirty-second clock, "invalid bid" is useless.

**The quick-bid buttons are shared, not owner-locked.** They ride on the pinned
board that every franchise is watching; a board the second franchise cannot
touch is not an auction. Each press is authorised against the franchise the
presser actually owns, and the exact price is baked into the callback data so a
stale button can never bid a number nobody meant.
"""

import asyncio
import html
import logging

from sqlalchemy.exc import OperationalError

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from database import get_session
from services import auction_antispam as SPAM
from services import auction_analytics as AN
from services import auction_spectator as SP
from services import auction_postauction as PA
from services import auction_dashboard as D
from services import auction_intel as AI
from services import auction_management as M
from services import auction_rich as AR
from services import auction_scouting as S
from services import auction_service as A
from services import auction_smart_chat as SC
from services.auction_async import run_db, run_session, AuctionWorkerBusy, BUSY_MESSAGE
from services.admin_ids import is_bot_admin
from services.auction_service import AuctionError

logger = logging.getLogger(__name__)

GROUP_CHAT_TYPES = ("group", "supergroup")

NOT_ADMIN = "⛔ Only auction admins (Auction Managers) can manage an auction. Team users can bid and view; spectators can watch."
NOT_BOT_ADMIN = "⛔ Only bot admins can choose who runs auctions."
GROUP_ONLY = ("❌ Auction commands only work in the group the auction is bound "
              "to.\nAn admin binds one with <code>/abind</code>.")
NO_AUCTION = ("❌ No auction is running in this chat.\n"
              "An admin can create one with <code>/anew &lt;name&gt;</code> and "
              "bind it here with <code>/abind</code>.")
NO_AUCTION_DM = ("❌ You do not have a franchise in any auction that is "
                 "running.\nAsk in the auction's group — every one of these "
                 "views works there.")
NOT_YOURS = ("⛔ Only a franchise's owner or a co-owner can bid for it.\n"
             "Admins deliberately cannot bid on someone's behalf — an admin "
             "who must act for an absent owner uses the auction console, which "
             "records the bid as an admin's.")

BID_CB = AR.BID_CB
RTM_CB = AR.RTM_CB
INFO_CB = AR.INFO_CB
RET_CB = "au_ret_"
# The /awithdraw chooser. When a name matches two players — a base card and a
# special version share a name but not a player_id — the admin is shown one
# button per candidate instead of a silent guess; the chosen lot's id rides in
# the callback data (owner-tagged, because a withdrawal is an admin action).
WD_CB = "au_wd_"


# ════════════════════════════════════════════════════════════════════
# Shared plumbing
# ════════════════════════════════════════════════════════════════════

async def _reply(update, text, *, tag=True, **kwargs):
    """Reply to the person's own message — and, in a group, tag them.

    The reply quotes their message, but an auction group moves fast: the tag
    is what makes sure the person answered actually gets the notification.
    DMs need no tag (it is their chat).
    """
    msg = update.effective_message
    if msg is None:
        return None
    chat = update.effective_chat
    user = update.effective_user
    if (tag and user is not None and getattr(user, "id", None)
            and chat is not None and getattr(chat, "type", "") in GROUP_CHAT_TYPES
            and kwargs.get("parse_mode", "HTML") == "HTML"):
        text = f"{_tag_user(user)}, {text}"
    kwargs.setdefault("parse_mode", "HTML")
    kwargs.setdefault("disable_web_page_preview", True)
    return await msg.reply_text(text, **kwargs)


async def _reply_card(update, text, **kwargs):
    """A command's own answer, with a ❌ Close only its author can press.

    Admin answers are cards like any other: an auction group is a room reading
    a live board, and "⏱ A lot now runs for 45s" is one more message on top of
    it once it has been read. The button is owner-tagged, so the admin who
    typed the command is the one who can take the answer away — and a caller
    that wants a keyboard of its own passes one, which this adds the Close row
    to rather than replacing.
    """
    user = update.effective_user
    kwargs["reply_markup"] = AR.with_close(kwargs.get("reply_markup"),
                                           user.id if user else None)
    return await _reply(update, text, **kwargs)


def _arg_text(context):
    return " ".join(context.args or []).strip()


def _is_auction_admin(user_id):
    """A bot admin, or an auction admin — who may run every auction command.

    Opens its own short session: the gate runs before the command's own
    session exists, and a bot admin never needs the query at all.
    """
    if user_id is None:
        return False
    if is_bot_admin(user_id):
        return True
    session = get_session()
    try:
        return A.is_auction_admin(session, user_id)
    finally:
        session.close()


async def _require_admin(update):
    query = getattr(update, 'callback_query', None)
    if getattr(query, 'data', None) is None:
        query = None
    user = getattr(query, 'from_user', None) or getattr(update, 'effective_user', None)
    if not user or not await asyncio.to_thread(_is_auction_admin, user.id):
        if query is not None:
            await query.answer("Only Auction Managers can manage the auction.", show_alert=True)
        else:
            await _reply(update, NOT_ADMIN)
        return False
    return True


async def _require_bot_admin(update):
    user = update.effective_user
    if not user or not await asyncio.to_thread(is_bot_admin, user.id):
        await _reply(update, NOT_BOT_ADMIN)
        return False
    return True


async def _reply_rich(update, context, blocks, html_text, *, reply_markup=None):
    """Answer with a rich message, falling back to the HTML rendering.

    Quotes the command in a group, the way ``/pxi`` does, so the answer is
    attached to whoever asked for it in a busy auction chat.
    """
    chat = update.effective_chat
    bot = getattr(context, "bot", None)
    if chat is not None and bot is not None and getattr(bot, "_post", None):
        quote = None
        message = update.effective_message
        if chat.type in GROUP_CHAT_TYPES and message is not None:
            quote = getattr(message, "message_id", None)
        try:
            return await AR.send(bot, chat.id, blocks, html_text,
                                 reply_markup=reply_markup,
                                 reply_to_message_id=quote)
        except Exception:
            logger.warning("auction rich reply failed; replying in HTML",
                           exc_info=True)
    parts = AR.html_parts(html_text)
    sent = None
    for index, part in enumerate(parts):
        sent = await _reply(update, part,
                            reply_markup=reply_markup if index == len(parts) - 1 else None)
    return sent


def _no_auction(update):
    """"No auction" written for where it is being said."""
    chat = update.effective_chat
    if chat is not None and chat.type not in GROUP_CHAT_TYPES:
        return NO_AUCTION_DM
    return NO_AUCTION


def _season_for(session, update):
    chat = update.effective_chat
    if chat is None:
        return None
    return A.season_for_chat(session, chat.id)


def _read_season(session, update):
    """The auction a **read-only** view should answer about.

    This chat's, whenever one is bound here. Failing that — and only in a DM —
    the auction this user has a team in.

    Bidding stays in the group for the reason ``AuctionSeason.chat_id`` gives:
    a bid nobody in the room saw is how a price gets disputed. Reading carries
    none of that, and before the auction starts it is the other way round:
    working out what your purse can reach, what the sets hold and what
    retention already cost you is homework, done the night before, and making
    somebody do it in the group means either not doing it or doing it in front
    of the people they are about to bid against.
    """
    season = _season_for(session, update)
    if season is not None:
        return season
    chat = update.effective_chat
    if chat is not None and chat.type in GROUP_CHAT_TYPES:
        # A group with no auction bound to it is not somebody's DM, and
        # answering with the auction they own elsewhere would put one room's
        # numbers in another room.
        return None
    user = update.effective_user
    return A.season_for_actor(session, user.id) if user else None


async def _with_auction(update, work, *, admin=False, allow_dm=False,
                        context=None):
    """Run ``work(session, season)`` against this chat's auction.

    Centralises the group gate, the admin check, finding the bound auction,
    turning an ``AuctionError`` into a plain reply, and closing the session.
    ``work`` returns the reply text and may mutate; the commit happens here,
    and only if ``work`` returns without raising.
    """
    chat = update.effective_chat
    if not allow_dm and (chat is None or chat.type not in GROUP_CHAT_TYPES):
        await _reply(update, GROUP_ONLY)
        return
    if admin and not await _require_admin(update):
        return
    def transact(session):
        season = _season_for(session, update)
        if season is None:
            return NO_AUCTION
        return work(session, season)
    return await _session_reply(update, transact)


async def _session_reply(update, work):
    """Commit and close a worker transaction before sending its reply."""
    try:
        text = await run_session(get_session, work, commit=True)
    except AuctionWorkerBusy:
        await _reply(update, BUSY_MESSAGE)
        return
    except AuctionError as exc:
        await _reply(update, f"⚠️ {html.escape(str(exc))}")
        return
    except Exception:
        logger.exception("Auction command failed")
        await _reply(update, "⚠️ Something went wrong. Try again.")
        return
    if text:
        if isinstance(text, tuple):
            await _reply(update, text[0], reply_markup=text[1])
        else:
            for part in (text if isinstance(text, list) else [text]):
                await _reply_card(update, part)
    return True


def bid_keyboard(season, lot):
    """Quick-bid buttons (or the RTM holder's answers) for this lot.

    Lives in ``services.auction_rich`` so the sweeper can put the same buttons
    on the pinned board without importing a handler module.
    """
    return AR.bid_keyboard(season, lot)


# ════════════════════════════════════════════════════════════════════
# /bid — the whole point
# ════════════════════════════════════════════════════════════════════

# How long a refused typed bid stays in the room before it tidies itself away.
# The person who typed it has read it by then, and a bidding war must not bury
# the board under a column of "someone got there first".
REFUSAL_TTL = 8


def _antispam_verdict(chat_id, user_id, *, revision=None, session=None):
    """The flood guard's verdict, with auction admins waved through.

    The admin lookup is only made for somebody the guard would hold back, so
    the ordinary bid costs no query at all.
    """
    verdict = SPAM.check_bid(chat_id, user_id, revision=revision)
    admin = (A.is_auction_admin(session, user_id) if session is not None
             else _is_auction_admin(user_id)) if not verdict.allowed else False
    if not verdict.allowed and admin:
        return SPAM.Verdict(SPAM.OK)
    return verdict


async def _delete_later(context, chat_id, message_id, delay=REFUSAL_TTL):
    """Best-effort: take a short-lived reply out of the room after ``delay``."""
    queue = getattr(context, "job_queue", None)
    if queue is None or not chat_id or not message_id:
        return

    async def _drop(ctx):
        try:
            await ctx.bot.delete_message(chat_id=chat_id, message_id=message_id)
        except Exception:
            logger.debug("auction: could not tidy a refusal", exc_info=True)

    try:
        queue.run_once(_drop, delay, name=f"au_tidy_{chat_id}_{message_id}")
    except Exception:
        logger.debug("auction: could not schedule a tidy-up", exc_info=True)


async def _refuse(update, context, text, lot_id=0):
    """Answer a refused typed bid — once, briefly, and then tidy it away.

    The same refusal to the same person on the same lot is said once per few
    seconds (a thumb on /bid does not get a column of replies), and in a group
    the reply deletes itself after ``REFUSAL_TTL`` seconds.
    """
    chat = update.effective_chat
    user = update.effective_user
    if not SPAM.should_say(getattr(chat, "id", 0), getattr(user, "id", 0),
                           lot_id, text):
        return None
    sent = await _reply(update, text)
    if chat is not None and chat.type in GROUP_CHAT_TYPES:
        await _delete_later(context, chat.id, getattr(sent, "message_id", None))
    return sent


def _tag_user(user):
    """A clickable mention of the person being answered.

    The reply already quotes their message, but in a group racing through a
    lot the tag is what makes sure they actually get the notification.
    """
    name = (getattr(user, "first_name", None) or getattr(user, "username", None)
            or "you")
    return f'<a href="tg://user?id={int(user.id)}">{html.escape(str(name))}</a>'


def _display_name(user):
    """A plain (unescaped) name to snapshot for a leaderboard, or None."""
    if user is None:
        return None
    full = getattr(user, "full_name", None)
    return (full or getattr(user, "first_name", None)
            or getattr(user, "username", None) or None)


def _beaten_text(session, season, lot):
    """"You were beaten to it" — who holds him now, and what beats that."""
    symbol = season.currency_label or "₹"
    if lot is None or lot.current_bid_lakh is None:
        return "💨 The price moved — tap again."
    from models import AuctionFranchise
    holder = (session.query(AuctionFranchise)
              .filter(AuctionFranchise.id == lot.current_bidder_id).first())
    who = holder.name if holder is not None else "another team"
    return (f"💨 Beaten to it — {who} now lead at "
            f"{A.render_money(lot.current_bid_lakh, symbol)}. "
            f"Next bid: {A.render_money(A.next_min_bid(season, lot), symbol)}.")


def _submit_room_bid(chat_id, user_id, *, raw='', lot_id=None, amount=None):
    """Own the entire bid transaction in one worker, without Telegram I/O.

    A slow/dead database must not freeze the event loop and auction clock.
    Only primitive receipt values leave the worker; its session is always
    closed before a reaction, toast or refusal is sent.
    """
    session = get_session()
    target_lot_id = lot_id or 0
    try:
        season = A.season_for_chat(session, chat_id)
        if season is None:
            raise AuctionError('No auction is running in this chat. An admin can bind one with /abind.')
        franchise = A.franchise_for_actor(session, season.id, user_id)
        if franchise is None:
            raise AuctionError(NOT_YOURS)
        lot = A.current_lot(session, season)
        if lot is None:
            raise AuctionError('Nothing is on the block right now.')
        if lot_id is not None and lot.id != lot_id:
            raise AuctionError('That button is for an older player. Check the current board.')
        target_lot_id = lot.id
        stage = lot.rtm_stage
        verdict = _antispam_verdict(chat_id, user_id, session=session,
                                   revision=SPAM.bid_revision(lot, franchise))
        if not verdict.allowed:
            raise SPAM.RateLimited(verdict)
        if raw and not A.direct_bids_on(season):
            minimum = A.render_money(A.next_min_bid(season, lot),
                                     season.currency_label or "₹")
            raise AuctionError('Direct bids are off in this auction. Send /bid '
                               f'on its own or tap the board to bid {minimum}.')
        source = 'button' if lot_id is not None else 'tg'
        if raw or amount is not None:
            amount = A.parse_amount(raw) if raw else amount
            A.place_bid(session, season, lot, franchise, amount,
                        by_tg_id=user_id, source=source)
        else:
            # A bare /bid means the next step. Retry one lost price race,
            # while explicit amounts and priced buttons keep their price.
            amount = A.next_min_bid(season, lot)
            try:
                A.place_bid(session, season, lot, franchise, amount,
                            by_tg_id=user_id, source=source)
            except A.PriceMoved:
                session.rollback()
                session.expire_all()
                season = A.season_for_chat(session, chat_id)
                lot = A.current_lot(session, season) if season else None
                if lot is None or lot.id != target_lot_id or lot.rtm_stage != stage:
                    raise
                franchise = A.franchise_for_actor(session, season.id, user_id)
                if franchise is None:
                    raise AuctionError(NOT_YOURS)
                amount = A.next_min_bid(season, lot)
                A.place_bid(session, season, lot, franchise, amount,
                            by_tg_id=user_id, source=source)
        currency = season.currency_label or '₹'
        session.commit()
        return amount, currency
    except A.PriceMoved:
        session.rollback()
        session.expire_all()
        try:
            season = A.season_for_chat(session, chat_id)
            lot = A.current_lot(session, season) if season else None
            text = _beaten_text(session, season, lot)
        except Exception:
            text = "💨 The price moved — tap again."
        error = A.PriceMoved(text)
        error.lot_id = target_lot_id
        raise error from None
    except (AuctionError, SPAM.RateLimited) as exc:
        exc.lot_id = target_lot_id
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


async def _bid_accepted(update, context, amount, currency):
    """Fallback when reactions/callback acknowledgements are unavailable."""
    try:
        sent = await _reply(update, f'✅ Bid accepted: {html.escape(A.render_money(amount, currency))}.')
        await _delete_later(context, update.effective_chat.id,
                            getattr(sent, 'message_id', None))
    except Exception:
        logger.warning('Auction bid committed; acknowledgement unavailable', exc_info=True)


async def bid_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat, user = update.effective_chat, update.effective_user
    if chat is None or chat.type not in GROUP_CHAT_TYPES:
        await _reply(update, GROUP_ONLY)
        return
    if user is None:
        return
    try:
        amount, currency = await asyncio.to_thread(_submit_room_bid, chat.id, user.id,
                                                   raw=_arg_text(context))
    except SPAM.RateLimited as exc:
        if exc.verdict.state != SPAM.MUTED or exc.verdict.warn:
            await _refuse(update, context, html.escape(str(exc)), getattr(exc, 'lot_id', 0))
        return
    except AuctionError as exc:
        await _refuse(update, context, html.escape(str(exc)), getattr(exc, 'lot_id', 0))
        return
    except OperationalError:
        logger.warning('/bid database unavailable', exc_info=True)
        await _reply(update, '⚠️ Could not confirm your bid. Check the board before trying again.')
        return
    except Exception:
        logger.exception('/bid failed')
        await _reply(update, '⚠️ Could not confirm your bid. Check the board before trying again.')
        return
    if not await _react(context, update):
        await _bid_accepted(update, context, amount, currency)


async def artm_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """The RTM holder answers without blocking other updates."""
    user = update.effective_user
    raw = _arg_text(context).strip().lower()
    yes, no = ("yes", "y", "use", "match", "rtm"), ("no", "n", "pass", "decline")
    def work(session, season):
        lot = A.current_lot(session, season)
        if lot is None or lot.status != A.LOT_RTM_OFFERED:
            raise AuctionError("There is no Right To Match to answer right now.")
        franchise = A.franchise_for_actor(session, season.id, user.id) if user else None
        if franchise is None:
            raise AuctionError("Only a franchise's owner or co-owner can answer for it.")
        if raw not in yes + no:
            holder = A.rtm_holder(session, lot)
            price = A.render_money(A.rtm_price(season, lot), season.currency_label)
            question = "use your Right To Match?" if lot.rtm_stage == A.RTM_INTENT else f"match at {price}?"
            return (f"🪪 {html.escape(holder.name) if holder else ''} — {question}\n"
                    "Answer <code>/artm yes</code> or <code>/artm no</code>.")
        if lot.rtm_stage == A.RTM_INTENT:
            A.rtm_intent(session, season, lot, franchise, raw in yes, by_tg_id=user.id)
        elif lot.rtm_stage == A.RTM_DECISION:
            A.rtm_decide(session, season, lot, franchise, raw in yes, by_tg_id=user.id)
        else:
            raise AuctionError("It is the top bidder's turn — they have one final raise.")
    if await _with_auction(update, work, context=context) and raw in yes + no:
        await _react(context, update)


async def rtm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """The board's RTM buttons, with the transaction off the bot loop."""
    query = update.callback_query
    if query is None:
        return
    user = update.effective_user
    try:
        lot_id, stage, answer = (query.data or "")[len(RTM_CB):].split("_", 2)
        lot_id = int(lot_id)
        if answer not in ("yes", "no"):
            raise ValueError
    except (ValueError, AttributeError):
        await query.answer("That button is from an older auction.", show_alert=True)
        return
    def work(session):
        season = A.season_for_chat(session, update.effective_chat.id)
        if season is None:
            raise AuctionError("No auction is running here.")
        lot = A.current_lot(session, season)
        if lot is None or lot.status != A.LOT_RTM_OFFERED or lot.id != lot_id:
            raise AuctionError("That Right To Match has been answered.")
        if lot.rtm_stage != stage:
            raise AuctionError("That window has closed — check the board for what is being asked now.")
        franchise = A.franchise_for_actor(session, season.id, user.id) if user else None
        if franchise is None:
            raise AuctionError("Only the franchise that held this player can answer.")
        if lot.rtm_stage == A.RTM_INTENT:
            A.rtm_intent(session, season, lot, franchise, answer == "yes", by_tg_id=user.id)
        elif lot.rtm_stage == A.RTM_DECISION:
            A.rtm_decide(session, season, lot, franchise, answer == "yes", by_tg_id=user.id)
        else:
            raise AuctionError("It is the top bidder's turn.")
    try:
        await run_session(get_session, work, commit=True)
        await query.answer("Noted." if answer == "yes" else "Passed.")
    except AuctionWorkerBusy:
        await query.answer(BUSY_MESSAGE, show_alert=True)
    except AuctionError as exc:
        await query.answer(str(exc)[:190], show_alert=True)
    except Exception:
        logger.exception("auction rtm button failed")
        await query.answer("That did not land — try again.", show_alert=True)


async def _react(context, update):
    try:
        from telegram import ReactionTypeEmoji
        message = update.effective_message
        result = await context.bot.set_message_reaction(
            chat_id=update.effective_chat.id, message_id=message.message_id,
            reaction=[ReactionTypeEmoji("👍")])
        return result is not False
    except Exception:
        logger.debug("auction: could not react to the bid", exc_info=True)
        return False


async def bid_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """A quick-bid button. Shared by the room, authorised per press."""
    query = update.callback_query
    if query is None:
        return
    user = update.effective_user
    if user is None:
        return
    try:
        rest = (query.data or "")[len(BID_CB):]
        lot_id, amount = rest.split("_", 1)
        lot_id, amount = int(lot_id), int(amount)
    except (ValueError, AttributeError):
        await query.answer("That button is from an older auction.", show_alert=True)
        return

    try:
        amount, currency = await asyncio.to_thread(
            _submit_room_bid, getattr(update.effective_chat, 'id', 0), user.id,
            lot_id=lot_id, amount=amount)
    except SPAM.RateLimited as exc:
        await query.answer(str(exc)[:190], show_alert=exc.verdict.warn)
        return
    except AuctionError as exc:
        await query.answer(str(exc)[:190], show_alert=True)
        return
    except Exception:
        logger.exception("auction quick-bid failed")
        await query.answer('Could not confirm your bid. Check the board before trying again.', show_alert=True)
        return
    # Telegram may expire the callback while a database request is in flight.
    # That cannot roll back or report failure for a bid already committed.
    try:
        await query.answer(f"✅ Bid {A.render_money(amount, currency)}")
    except Exception:
        await _bid_accepted(update, context, amount, currency)


def _purse_popup(session, season, franchise):
    """💼 My Purse, as a popup: what this franchise can do right now."""
    symbol = season.currency_label or "₹"
    lines = [f"🏏 {franchise.name}",
             f"💰 Purse {A.render_money(franchise.purse_remaining_lakh, symbol)}"
             f" · 🎯 Max bid "
             f"{A.render_money(max(0, A.max_bid_now(season, franchise)), symbol)}",
             f"👥 Squad {franchise.squad_size}/{season.max_squad_size}"
             f" · ✈️ {A.overseas_count(session, franchise.id)}/"
             f"{season.max_overseas}"]
    if A.rtm_configured(season):
        lines.append(f"🪪 RTM cards left: {A.rtm_cards_left(franchise)}")
    purse = A.purse_summary(season, franchise, A.current_lot(session, season))
    if purse['standing_bid_lakh']:
        lines.append(f"🔨 Standing bid {A.render_money(purse['standing_bid_lakh'], symbol)}"
                     f" · after winning {A.render_money(purse['after_bid_lakh'], symbol)}")
    return "\n".join(lines)


def _lot_popup(session, season, lot, franchise=None):
    """📊 Status, as a popup: the lot, who leads, the clock, the next bid."""
    symbol = season.currency_label or "₹"
    if lot is None:
        return "Nothing is on the block right now."
    lines = [f"🔨 Lot {lot.lot_no} · {lot.name}"[:60]]
    if lot.current_bid_lakh is None:
        lines.append(f"💰 No bids — opens at "
                     f"{A.render_money(lot.base_price_lakh, symbol)}")
    else:
        from models import AuctionFranchise
        holder = (session.query(AuctionFranchise)
                  .filter(AuctionFranchise.id == lot.current_bidder_id).first())
        name = holder.name if holder else "?"
        if franchise is not None and holder is not None and holder.id == franchise.id:
            name += " (you)"
        lines.append(f"💰 {A.render_money(lot.current_bid_lakh, symbol)} — {name}")
    left = A.seconds_left(lot)
    if season.status == A.STATUS_PAUSED:
        lines.append("⏸ Paused")
    elif left is not None:
        lines.append(f"⏳ {A.format_clock(left)} left")
    if lot.status == A.LOT_ON_BLOCK:
        lines.append(f"➡️ Next bid {A.render_money(A.next_min_bid(season, lot), symbol)}")
    return "\n".join(lines)


async def me_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Private purse / lot popup, with no database I/O on the bot loop."""
    query = update.callback_query
    if query is None:
        return
    what = (query.data or "")[len(AR.ME_CB):]
    user = update.effective_user
    def read(session):
        season = _read_season(session, update)
        if season is None:
            return "No auction is running here."
        franchise = A.franchise_for_actor(session, season.id, user.id) if user else None
        if what == "lot":
            return _lot_popup(session, season, A.current_lot(session, season), franchise)
        if franchise is None:
            return "You don't own a franchise in this auction.\n/apurse shows every team's purse."
        return _purse_popup(session, season, franchise)
    try:
        text = await run_session(get_session, read)
        await query.answer(text[:199], show_alert=True)
    except AuctionWorkerBusy:
        await query.answer(BUSY_MESSAGE, show_alert=True)
    except Exception:
        logger.exception("auction popup failed")
        await query.answer("That did not work — try /apurse.", show_alert=True)


# ════════════════════════════════════════════════════════════════════
# Reading the room — open to anyone
# ════════════════════════════════════════════════════════════════════

async def aboard_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """A personal board, built off-loop and sent after the session closes."""
    def build(session, season):
        lot = A.current_lot(session, season)
        chat = update.effective_chat
        in_room = chat is not None and season.chat_id == chat.id
        return (AR.board_blocks(session, season, lot),
                AR.board_html(session, season, lot),
                bid_keyboard(season, lot) if in_room else None)
    await _view(update, context, build)


async def apurse_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/apurse [franchise]</code> — every purse, or one franchise's squad."""
    name = _arg_text(context)

    def build(session, season):
        if name:
            return AR.squad_view(session, season,
                                 _find_franchise(session, season, name))
        return AR.purses_view(session, season)

    await _view(update, context, build)


def _find_franchise(session, season, name):
    """Find a franchise the way somebody types it — never guess between two."""
    wanted = (name or "").strip().lower()
    field = A.franchises(session, season.id)
    exact = [f for f in field if (f.name or "").lower() == wanted
             or (f.short_name or "").lower() == wanted]
    if exact:
        return exact[0]
    hits = [f for f in field if (f.name or "").lower().startswith(wanted)]
    if not hits and len(wanted) >= 3:
        # "Archers" is how a room says "Prayagraj Archers".
        hits = [f for f in field if wanted in (f.name or "").lower()]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        raise AuctionError("That could be " +
                           ", ".join(f.name for f in hits[:5]) +
                           " — type more of the name.")
    raise AuctionError(f"No franchise here is called “{name}”.")


# ════════════════════════════════════════════════════════════════════
# Auction Intelligence — historical CMU player stats (flag-gated)
# ════════════════════════════════════════════════════════════════════
#
# /astats /aform /acompare /ahistory and the 📊 CMU Stats board button. All
# read-only, all routed through services.auction_intel, and all gated on
# A.intel_enabled(season, "historical_stats") — with the module off every one
# of these says so and changes nothing else, and the board carries no stats
# line or button, so the auction is byte-identical to before.

INTEL_OFF = ("🔒 Historical player stats are off for this auction.\n"
             "An auction admin can switch them on in the auction's "
             "🧠 Intelligence settings.")

SCOUT_OFF = ("🔒 Scouting & valuation are off for this auction.\n"
             "An auction admin can switch them on in the auction's "
             "🧠 Intelligence settings.")

DASH_OFF = ("🔒 The franchise dashboard is off for this auction.\n"
            "An auction admin can switch it on in the auction's "
            "🧠 Intelligence settings.")

NO_FRANCHISE = ("You do not own a franchise in this auction, so there is no "
                "dashboard to show. This is a private owner view.")

STRAT_OFF = ("🔒 The strategy room is off for this auction.\n"
             "An auction admin can switch it on in the auction's "
             "🧠 Intelligence settings.")

SPECTATOR_OFF = ("🔒 Spectator predictions are off for this auction.\n"
                 "An auction admin can switch them on in the auction's "
                 "🧠 Intelligence settings.")

PREDICT_USAGE = ("Guess what the lot on the block will sell for:\n"
                 "<code>/apredict 2</code> (₹2 Cr) or <code>/apredict 75L</code>.\n"
                 "Just for fun — it never affects the auction.")

POSTAUCTION_OFF = ("🔒 The post-auction report is off for this auction.\n"
                   "An auction admin can switch it on in the auction's "
                   "🧠 Intelligence settings.")

ANALYTICS_OFF = ("🔒 Auction analytics are off for this auction.\n"
                 "An auction admin can switch them on in the auction's "
                 "🧠 Intelligence settings.")

NO_FRANCHISE_STRAT = ("You do not own a franchise in this auction. Private "
                      "targets are an owner-only view.")

TARGET_USAGE = ("🎯 <b>Private targets</b> — your own planning notes; they never "
                "bid or feed the auto-pick shortlist.\n"
                "<code>/atarget</code> — list\n"
                "<code>/atarget add &lt;player&gt;</code>\n"
                "<code>/atarget remove &lt;player&gt;</code>\n"
                "<code>/atarget note &lt;player&gt; | &lt;text&gt;</code>\n"
                "<code>/atarget max &lt;player&gt; | &lt;lakh&gt;</code>\n"
                "<code>/atarget clear</code>")

STAT_CB = AR.STAT_CB
# command view → the one-letter key carried in a callback (f = form has no
# board button; it is reachable only from /aform, so it is not in the nav).
_VIEW_KEY = {"career": "c", "seasons": "s", "history": "h", "form": "f"}
_KEY_VIEW = {"c": "career", "s": "seasons", "h": "history"}


def _ident_suffix(ident):
    """The stable ``P<base_id>`` a stat card's nav buttons point back to, or
    None for a snapshot-only player (deleted card) that has no stable id."""
    return f"P{ident.base_id}" if ident and ident.base_id else None


def _stat_view(session, ident, view, season_query=None, refs=None):
    """A stat view as ``(blocks, html)``: career and seasons render as native
    rich tables (featured competitions applied via ``refs``) with an HTML
    fallback; form and history stay plain HTML. Any failure building the rich
    tables degrades to ``(None, html)`` so a view can never break a chat."""
    if view == "career":
        try:
            return AI.career_card(session, ident, refs=refs)
        except Exception:
            logger.warning("auction_intel: career_card failed", exc_info=True)
            return (None, AI.career_block(session, ident))
    if view == "seasons":
        try:
            return AI.seasons_card(session, ident, refs=refs,
                                   season_query=season_query)
        except Exception:
            logger.warning("auction_intel: seasons_card failed", exc_info=True)
            return (None, AI.seasons_block(session, ident, season_query, refs=refs))
    if view == "form":
        return (None, AI.form_block(session, ident))
    if view == "history":
        return (None, AI.history_block(session, ident))
    try:
        return AI.career_card(session, ident, refs=refs)
    except Exception:
        logger.warning("auction_intel: career_card failed", exc_info=True)
        return (None, AI.career_block(session, ident))


def _resolve_identity(session, season, name, update):
    """``(kind, payload)``: ('ok', Identity) | ('ambig', [Identity]) |
    ('err', message). Empty name selects the player on the block."""
    if not name:
        lot = A.current_lot(session, season)
        if lot is None:
            return ("err", "No player is on the block right now — name one, "
                            "e.g. <code>/astats Kohli</code>.")
        return ("ok", AI.resolve_for_lot(session, lot))
    r = AI.resolve(session, name)
    if r.status == "ok":
        return ("ok", r.identity)
    if r.status == "ambiguous":
        return ("ambig", r.candidates)
    return ("err", f"No player called “{html.escape(name)}” — check the spelling.")


def _ambiguous_markup(candidates, vkey):
    rows = []
    for c in candidates[:6]:
        if not c.base_id:
            continue
        tail = f" · ⭐{c.rating}" if c.rating else ""
        if c.version and str(c.version).lower() != "base":
            tail += f" · {c.version}"
        rows.append([InlineKeyboardButton(
            f"{c.name}{tail}", callback_data=f"{STAT_CB}{vkey}_P{c.base_id}")])
    return InlineKeyboardMarkup(rows) if rows else None


async def _stat_command(update, context, view):
    raw = _arg_text(context)
    name, season_query = raw, None
    if view in ("career", "seasons") and "," in raw:
        name, season_query = (p.strip() for p in raw.split(",", 1))
        if season_query:
            view = "seasons"

    def build(session, season):
        if not A.intel_enabled(season, "historical_stats"):
            return INTEL_OFF
        kind, payload = _resolve_identity(session, season, name, update)
        if kind == "err":
            return "⚠️ " + payload
        if kind == "ambig":
            markup = _ambiguous_markup(payload, _VIEW_KEY[view])
            if markup is None:
                return f"“{html.escape(name)}” matches more than one player."
            return (None, f"Which <b>{html.escape(name)}</b>? Tap one:", markup)
        ident = payload
        blocks, html_text = _stat_view(session, ident, view, season_query,
                                       A.featured_seasons(season))
        suffix = _ident_suffix(ident)
        if suffix is None:
            return (blocks, html_text)
        return (blocks, html_text, AR.stat_nav(suffix, _VIEW_KEY[view]))

    await _view(update, context, build)


async def astats_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/astats [player][, season]</code> — historical CMU statistics.

    No name uses the player on the block. A season after a comma
    (<code>/astats Kohli, Season 5</code>) shows that season's line.
    """
    await _stat_command(update, context, "career")


async def aform_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aform [player]</code> — the player's most recent performances."""
    await _stat_command(update, context, "form")


async def ahistory_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/ahistory [player]</code> — previous auction prices / franchises."""
    await _stat_command(update, context, "history")


# ════════════════════════════════════════════════════════════════════
# Auction Intelligence — scouting & valuation (flag-gated: "scouting")
# ════════════════════════════════════════════════════════════════════
# Read-only decision support over the same verified records; advisory only,
# never a bid instruction. Mirrors the historical-stats command shape: gate,
# resolve (empty name ⇒ player on the block), post via _view with ❌ Close.

async def _scout_command(update, context, builder):
    """Shared body for the scouting commands. ``builder(session, ident)`` is a
    ``services.auction_scouting`` block function taking a resolved identity."""
    name = _arg_text(context)

    def build(session, season):
        if not A.intel_enabled(season, "scouting"):
            return SCOUT_OFF
        kind, payload = _resolve_identity(session, season, name, update)
        if kind == "err":
            return "⚠️ " + payload
        if kind == "ambig":
            return (f"⚠️ “{html.escape(name)}” matches more than one player "
                    "— add the version or more of the name.")
        return (None, builder(session, season, payload))

    await _view(update, context, build)


async def ascout_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/ascout [player]</code> — scouting read: value, form, risk, gem."""
    await _scout_command(update, context, S.scout_block)


async def avaluation_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/avaluation [player]</code> — fair-value estimate + past sales."""
    await _scout_command(update, context, S.valuation_block)


async def aalternatives_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aalternatives [player]</code> — similar players, available first."""
    await _scout_command(update, context, S.alternatives_block)


# ════════════════════════════════════════════════════════════════════
# Auction Intelligence — franchise dashboard (flag-gated: "dashboard")
# ════════════════════════════════════════════════════════════════════
# A private "where do I stand" read for a franchise's owner/co-owners. Read-only,
# composes existing auction_service helpers (purse/max-bid/squad/warnings) — no
# new bidding logic. Each card is scoped to the actor's own franchise.

async def _dash_command(update, context, builder):
    """Shared body for the dashboard commands. ``builder(session, season,
    franchise)`` is a ``services.auction_dashboard`` block function. Resolves the
    actor's own franchise; a non-owner gets a clear private-view note."""
    user = update.effective_user

    def build(session, season):
        if not A.intel_enabled(season, "dashboard"):
            return DASH_OFF
        franchise = (A.franchise_for_actor(session, season.id, user.id)
                     if user else None)
        if franchise is None:
            return NO_FRANCHISE
        return builder(session, season, franchise)

    await _view(update, context, build)


async def myauction_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/myauction</code> — your franchise dashboard: purse, max legal bid,
    squad shape and the top need."""
    await _dash_command(update, context, D.dashboard_block)


async def aneed_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aneed</code> — every outstanding mandatory need and role shape."""
    await _dash_command(update, context, D.needs_block)


async def abestxi_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/abestxi</code> — the top XI by OVR from your current squad."""
    await _dash_command(update, context, D.bestxi_block)


# ════════════════════════════════════════════════════════════════════
# Auction Intelligence — strategy room (flag-gated: "strategy_room")
# ════════════════════════════════════════════════════════════════════
# A franchise's PRIVATE targets/notes. Read + write, but engine-invisible: it
# never drives the auto-pick shortlist (that is /ashortlist) or a bid. Each
# read/write is scoped to the actor's own franchise.

def _resolve_target(session, name):
    """``(identity, None)`` or ``(None, error_html)`` for a typed target name."""
    r = AI.resolve(session, name)
    if r.status == "ok":
        if not getattr(r.identity, "base_id", None):
            return None, f"⚠️ “{html.escape(name)}” has no stable card to target."
        return r.identity, None
    if r.status == "ambiguous":
        return None, (f"⚠️ “{html.escape(name)}” matches more than one player "
                      "— add the version or more of the name.")
    return None, f"⚠️ No player called “{html.escape(name)}”."


def _apply_target_action(session, season, franchise, raw):
    """Run one /atarget sub-command. Returns an HTML string to reply with
    (error/usage), or None to fall through to the refreshed target list."""
    from services import auction_strategy as STR
    if not raw:
        return None
    verb, _, rest = raw.partition(" ")
    verb = verb.lower().strip()
    rest = rest.strip()
    if verb == "clear":
        n = STR.clear(session, season, franchise)
        return None if n else "🎯 No targets to clear."
    if verb in ("add", "remove", "rm", "del", "delete", "note", "max"):
        if verb in ("note", "max"):
            name, sep, tail = rest.partition("|")
            name, tail = name.strip(), tail.strip()
        else:
            name, tail = rest, ""
        if not name:
            return TARGET_USAGE
        identity, err = _resolve_target(session, name)
        if err:
            return err
        if verb == "add":
            STR.add(session, season, franchise, identity)
        elif verb in ("remove", "rm", "del", "delete"):
            if not STR.remove(session, season, franchise, identity):
                return f"🎯 {html.escape(identity.name)} was not on your list."
        elif verb == "note":
            STR.set_note(session, season, franchise, identity, tail)
        elif verb == "max":
            try:
                lakh = int(tail.replace(",", "").split()[0])
            except (ValueError, IndexError):
                return "⚠️ Give the hint as a number of lakh, e.g. /atarget max Kohli | 250"
            STR.set_max_hint(session, season, franchise, identity, lakh)
        return None
    return TARGET_USAGE


async def atarget_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/atarget</code> — your private target list (owner-only).

    <code>/atarget add|remove|note|max|clear …</code> manage it; bare lists it.
    Purely informational — it never bids or feeds the auto-pick shortlist.
    """
    from services import auction_strategy as STR
    user = update.effective_user
    owner_id = getattr(user, "id", None)
    raw = _arg_text(context).strip()

    def work(session):
        season = _read_season(session, update)
        if season is None:
            return _no_auction(update)
        if not A.intel_enabled(season, "strategy_room"):
            return STRAT_OFF
        franchise = (A.franchise_for_actor(session, season.id, owner_id)
                     if owner_id else None)
        if franchise is None:
            return NO_FRANCHISE_STRAT
        notice = _apply_target_action(session, season, franchise, raw)
        if isinstance(notice, str):
            return notice
        return STR.targets_block(session, season, franchise)

    try:
        result = await run_session(get_session, work, commit=True)
        if isinstance(result, str):
            await _reply(update, result)
            return
        blocks, html_text = result
        await _reply_rich(update, context, blocks, html_text,
                          reply_markup=AR.with_close(None, owner_id))
    except AuctionWorkerBusy:
        await _reply(update, BUSY_MESSAGE)
    except AuctionError as exc:
        await _reply(update, f"⚠️ {html.escape(str(exc))}")
    except Exception:
        logger.exception("atarget failed")
        await _reply(update, "⚠️ Something went wrong. Try again.")


# ════════════════════════════════════════════════════════════════════
# Auction Intelligence — smart chat (flag-gated: "smart_chat")
# ════════════════════════════════════════════════════════════════════
# A low-priority group listener that answers strict informational questions
# ("stats X", "compare X and Y", "who bought X", "who is next", "my squad/purse")
# by routing to the read-only readers. It NEVER bids or writes, and it stays
# silent unless the chat has an auction bound and the flag is on — so ordinary
# conversation is untouched.

async def smart_chat_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    if message is None or not message.text:
        return
    routed = SC.route(message.text)
    if routed is None:
        return
    user = update.effective_user
    owner_id = getattr(user, "id", None)
    chat_id = message.chat_id

    def work(session):
        season = A.season_for_chat(session, chat_id) if chat_id is not None else None
        if season is None or not A.intel_enabled(season, "smart_chat"):
            return None
        return SC.answer(session, season, owner_id, routed)

    try:
        result = await run_session(get_session, work)
    except AuctionWorkerBusy:
        return  # ambient feature: never nag the group when busy
    except Exception:
        logger.exception("smart_chat failed (non-fatal)")
        return
    if result is None:
        return
    if isinstance(result, str):
        await _reply(update, result, tag=False)
        return
    blocks, html_text = result
    await _reply_rich(update, context, blocks, html_text,
                      reply_markup=AR.with_close(None, owner_id))


# ════════════════════════════════════════════════════════════════════
# Auction Intelligence — analytics (flag-gated: "analytics")
# ════════════════════════════════════════════════════════════════════
# Read-only market/records views derived from the auction's own sale and bid
# logs. Public auction info (no per-franchise authz); command-only, Telegram.

async def _analytics_command(update, context, builder):
    def build(session, season):
        if not A.intel_enabled(season, "analytics"):
            return ANALYTICS_OFF
        return builder(session, season)
    await _view(update, context, build)


async def aanalytics_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aanalytics</code> — spend leaderboard, priciest buys, price by role."""
    await _analytics_command(update, context, AN.analytics_block)


async def arecords_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/arecords</code> — most-contested lots and best-value buys."""
    await _analytics_command(update, context, AN.records_block)


# ════════════════════════════════════════════════════════════════════
# Auction Intelligence — spectator predictions (flag-gated: "spectator")
# ════════════════════════════════════════════════════════════════════
# A free, non-redeemable guessing game. Guesses live only in their own table and
# never touch a purse, a bid or a lot outcome — a spectator can play, a bidder
# gains nothing. Scoring is pulled lazily when the leaderboard is viewed.

async def apredict_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/apredict &lt;amount&gt;</code> — guess the on-block lot's price."""
    user = update.effective_user
    owner_id = getattr(user, "id", None)
    name = _display_name(user)
    raw = _arg_text(context).strip()
    if not raw:
        await _reply(update, PREDICT_USAGE)
        return

    def work(session):
        season = _read_season(session, update)
        if season is None:
            return _no_auction(update)
        if not A.intel_enabled(season, "spectator"):
            return SPECTATOR_OFF
        if owner_id is None:
            return "⚠️ I couldn't tell who you are — try again."
        guess = A.parse_amount(raw)
        lot = A.current_lot(session, season)
        SP.predict(session, season, lot, owner_id, guess, user_name=name)
        return (f"🔮 Guess locked in: <b>{html.escape(lot.name)}</b> for "
                f"{html.escape(A.render_money(guess, season.currency_label))}. "
                f"Points land when it sells — just for fun.")

    try:
        text = await run_session(get_session, work, commit=True)
        await _reply(update, text)
    except AuctionWorkerBusy:
        await _reply(update, BUSY_MESSAGE)
    except AuctionError as exc:
        await _reply(update, f"⚠️ {html.escape(str(exc))}")
    except Exception:
        logger.exception("apredict failed")
        await _reply(update, "⚠️ Something went wrong. Try again.")


async def apredictors_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/apredictors</code> — the spectator prediction leaderboard."""
    owner_id = getattr(update.effective_user, "id", None)

    def work(session):
        season = _read_season(session, update)
        if season is None:
            return _no_auction(update)
        if not A.intel_enabled(season, "spectator"):
            return SPECTATOR_OFF
        SP.score_pending(session, season)      # pull-score any closed lots
        return SP.leaderboard_block(session, season)

    try:
        result = await run_session(get_session, work, commit=True)
        if isinstance(result, str):
            await _reply(update, result)
            return
        blocks, html_text = result
        await _reply_rich(update, context, blocks, html_text,
                          reply_markup=AR.with_close(None, owner_id))
    except AuctionWorkerBusy:
        await _reply(update, BUSY_MESSAGE)
    except Exception:
        logger.exception("apredictors failed")
        await _reply(update, "⚠️ Something went wrong. Try again.")


# ════════════════════════════════════════════════════════════════════
# Auction Intelligence — post-auction report (flag-gated: "post_auction")
# ════════════════════════════════════════════════════════════════════
# Read-only wrap-up once the auction has finished: analytical A–F franchise
# grades and a season recap, composed from the squad report and the analytics
# reads. Public auction info; meaningful only when the season is completed.

async def _postauction_command(update, context, builder):
    def build(session, season):
        if not A.intel_enabled(season, "post_auction"):
            return POSTAUCTION_OFF
        return builder(session, season)
    await _view(update, context, build)


async def agrades_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/agrades</code> — an analytical A–F grade per franchise."""
    await _postauction_command(update, context, PA.grades_block)


async def arecap_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/arecap</code> — the season wrap-up: spend and headline buys."""
    await _postauction_command(update, context, PA.recap_block)


def _split_two(raw):
    for sep in (",", " vs ", " VS ", " v ", " and "):
        if sep in raw:
            a, b = raw.split(sep, 1)
            if a.strip() and b.strip():
                return a.strip(), b.strip()
    return None


async def acompare_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/acompare player1, player2</code> — side-by-side career comparison."""
    raw = _arg_text(context)

    def build(session, season):
        if not A.intel_enabled(season, "historical_stats"):
            return INTEL_OFF
        pair = _split_two(raw)
        if pair is None:
            return "⚠️ Name two players: <code>/acompare Kohli, Rohit</code>."
        a_name, b_name = pair
        ra, rb = AI.resolve(session, a_name), AI.resolve(session, b_name)
        for who, res in ((a_name, ra), (b_name, rb)):
            if res.status == "not_found":
                return f"⚠️ No player called “{html.escape(who)}”."
            if res.status == "ambiguous":
                return (f"⚠️ “{html.escape(who)}” matches more than one player "
                        "— add the version or more of the name.")
        return (None, AI.compare_block(session, ra.identity, rb.identity))

    await _view(update, context, build)


async def stat_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """The 📊 CMU Stats board button and the nav on a stat card.

    ``au_stat_<view>_<suffix>`` where view is c/s/h and suffix is ``L<lot_id>``
    (the lot on the block) or ``P<base_id>`` (a named player). Posts a fresh,
    presser-owned card the way /ainfo does; the live board is left untouched.
    """
    query = update.callback_query
    if query is None:
        return
    body = (query.data or "")[len(STAT_CB):]
    try:
        vkey, suffix = body.split("_", 1)
    except ValueError:
        await query.answer()
        return
    view = _KEY_VIEW.get(vkey)
    if view is None:
        await query.answer("That button is from an older auction.",
                           show_alert=True)
        return
    presser = getattr(getattr(query, "from_user", None), "id", None)

    def read(session):
        season = _read_season(session, update)
        if season is None:
            raise AuctionError("No auction is running here.")
        if not A.intel_enabled(season, "historical_stats"):
            raise AuctionError("Historical stats are off for this auction.")
        ident = _ident_from_suffix(session, season, suffix)
        if ident is None:
            raise AuctionError("That player is no longer available.")
        return _stat_view(session, ident, view, None, A.featured_seasons(season))

    try:
        blocks, html_text = await run_session(get_session, read)
        await query.answer()
        await AR.send(context.bot, update.effective_chat.id, blocks, html_text,
                      reply_markup=AR.with_close(AR.stat_nav(suffix, vkey), presser))
    except AuctionWorkerBusy:
        await query.answer(BUSY_MESSAGE, show_alert=True)
    except AuctionError as exc:
        await query.answer(str(exc)[:190], show_alert=True)
    except Exception:
        logger.exception("auction stat button failed")
        await query.answer("That did not work — try /astats instead.",
                           show_alert=True)


def _ident_from_suffix(session, season, suffix):
    """Resolve a callback suffix (``L<lot_id>`` / ``P<base_id>``) to an Identity."""
    if not suffix:
        return None
    tag, raw = suffix[0], suffix[1:]
    if tag == "L":
        try:
            from models import AuctionLot
            lot = session.get(AuctionLot, int(raw))
        except Exception:
            return None
        return AI.resolve_for_lot(session, lot) if lot is not None else None
    if tag == "P":
        return AI.identity_from_base(session, raw)
    return None


# ════════════════════════════════════════════════════════════════════
# Admin
# ════════════════════════════════════════════════════════════════════

async def aadmin_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/adminhelp</code> (and <code>/ahelp</code>) — the auction command guide.

    Open to auction admins as well as bot admins; the section on appointing
    auction admins is shown only to the bot admins who can use it.
    """
    if not await _require_admin(update):
        return
    user = update.effective_user
    blocks, html_text = AR.admin_help(bot_admin=bool(user and await asyncio.to_thread(is_bot_admin, user.id)))
    await _reply_rich(update, context, blocks, html_text,
                      reply_markup=AR.with_close(
                          None, user.id if user else None))


async def anew_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat is None or chat.type not in GROUP_CHAT_TYPES:
        await _reply(update, GROUP_ONLY)
        return
    if not await _require_admin(update):
        return
    name = _arg_text(context)
    if not name:
        await _reply(update, "Usage: <code>/anew Season 2</code>")
        return
    def work(session):
        season = A.create_season(session, name)
        A.apply_staged_defaults(season)
        A.bind_chat(session, season, chat.id)
        dedicated = bool(getattr(context, 'bot_data', {}).get('franchise_dedicated'))
        next_step = ("Use <code>/auction</code> for franchise setup, player imports and rules, then <code>/astart</code>. "
                     if dedicated else "Build the pool and the franchises on the website, then <code>/astart</code>. ")
        return (f"🔨 <b>{html.escape(season.name)}</b> created and bound to this group.\n"
                + next_step +
                "<code>/auction</code> lists every command.")
    await _session_reply(update, work)


async def abind_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat is None or chat.type not in GROUP_CHAT_TYPES:
        await _reply(update, GROUP_ONLY)
        return
    if not await _require_admin(update):
        return
    name = _arg_text(context)
    if not name:
        await _reply(update, "Usage: <code>/abind Season 2</code>")
        return
    def work(session):
        from models import AuctionSeason
        from sqlalchemy import func as _func
        season = session.query(AuctionSeason).filter(_func.lower(AuctionSeason.name) == name.lower()).first()
        if season is None:
            raise AuctionError(f"No auction called “{name}”.")
        A.bind_chat(session, season, chat.id)
        return f"🔗 <b>{html.escape(season.name)}</b> is now bound to this group."
    await _session_reply(update, work)


async def astart_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    def work(session, season):
        A.start(session, season, by_tg_id=user.id if user else None)
        return None      # the sweeper announces it, within a tick

    await _with_auction(update, work, admin=True, context=context)


async def apause_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    def work(session, season):
        A.pause(session, season, by_tg_id=user.id if user else None)
        return None

    await _with_auction(update, work, admin=True, context=context)


async def anext_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    def work(session, season):
        A.open_next_lot(session, season)
        return None

    await _with_auction(update, work, admin=True, context=context)


async def aextend_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    seconds = _arg_text(context)

    def work(session, season):
        lot = A.current_lot(session, season)
        A.extend_timer(session, season, lot, seconds,
                       by_tg_id=user.id if user else None)
        return None

    await _with_auction(update, work, admin=True, context=context)


async def asold_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    def work(session, season):
        lot = A.current_lot(session, season)
        A.sell_lot(session, season, lot, by_tg_id=user.id if user else None,
                   by_admin=True)
        return None

    await _with_auction(update, work, admin=True, context=context)


async def aunsold_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Bare: pass the lot on the block. With a list: send those players unsold.

    <code>/aunsold 67, 88, 89, 53</code> takes lot numbers, names, or a mix.
    Only a player who is on no squad and has no standing bid goes; the answer
    names every one that did not, and why, rather than refusing the batch.
    """
    user = update.effective_user
    raw = _arg_text(context)

    def work(session, season):
        by = user.id if user else None
        if not raw:
            lot = A.current_lot(session, season)
            A.pass_lot(session, season, lot, by_tg_id=by, by_admin=True)
            return None
        found, misses = A.find_lots(session, season, raw)
        done, skipped = (A.mark_unsold(session, season, found, by_tg_id=by)
                         if found else ([], []))
        return _batch_report("❌ Marked unsold", done, skipped, misses)

    await _with_auction(update, work, admin=True, context=context)


def _batch_report(title, done, skipped, misses):
    """What a list command did, player by player."""
    lines = []
    if done:
        lines.append(f"<b>{title}</b> — {len(done)}: " +
                     ", ".join(f"#{lot.lot_no} {html.escape(lot.name)}"
                               for lot in done))
    for lot, why in skipped:
        lines.append(f"⏭ #{lot.lot_no} {html.escape(lot.name)} "
                     f"{html.escape(why)}")
    for token, why in misses:
        lines.append(f"❓ “{html.escape(token)}” {html.escape(why)}")
    return "\n".join(lines) or "Nothing to do."


async def areinstate_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/areinstate &lt;player | lot no&gt;, …</code> — /awithdraw's opposite.

    A withdrawn (or unsold) player goes back to the tail of the queue. For the
    front of it, <code>/aforce</code>.
    """
    user = update.effective_user
    raw = _arg_text(context)

    def work(session, season):
        if not raw:
            raise AuctionError("Usage: /areinstate <player or lot no> — "
                               "several at once with commas")
        found, misses = A.find_lots(session, season, raw)
        done, skipped = [], []
        for lot in found:
            if lot.status == A.LOT_QUEUED:
                skipped.append((lot, "is already waiting in the queue"))
            elif lot.status in A.LOT_LIVE:
                skipped.append((lot, "is on the block right now"))
            elif lot.status == A.LOT_SOLD:
                buyer = lot.sold_to
                skipped.append((lot, "is already in " +
                                (buyer.name if buyer else "a squad")))
            else:
                done.append(A.reinstate_lot(
                    session, season, lot, by_tg_id=user.id if user else None))
        return _batch_report("↩️ Back in the pool", done, skipped, misses)

    await _with_auction(update, work, admin=True, context=context)


async def aforce_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aforce &lt;player | lot no&gt;</code> — this player, next.

    Live with nothing on the block: he opens now. Otherwise he is first in
    the queue and opens the moment the current lot resolves. A withdrawn or
    unsold player is brought back on the way.
    """
    user = update.effective_user
    raw = _arg_text(context)

    def work(session, season):
        if not raw:
            raise AuctionError("Usage: /aforce <player name or lot no>, e.g. "
                               "/aforce Tilak Varma")
        lot = A.find_one_lot(session, season, raw)
        A.force_next(session, season, lot,
                     by_tg_id=user.id if user else None)
        return None      # the sweeper announces it, within a tick

    await _with_auction(update, work, admin=True, context=context)


async def arecall_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/arecall &lt;player | lot no&gt;</code> — take a sold player back.

    The buyer gets the price back in their purse, the player leaves their
    squad, and he is the next lot — auctioned afresh from his base price.
    """
    user = update.effective_user
    raw = _arg_text(context)

    def work(session, season):
        if not raw:
            raise AuctionError("Usage: /arecall <player name or lot no>, e.g. "
                               "/arecall Tilak Varma")
        lot = A.find_one_lot(session, season, raw)
        A.recall_sale(session, season, lot,
                      by_tg_id=user.id if user else None)
        return None      # the sweeper announces it, within a tick

    await _with_auction(update, work, admin=True, context=context)


async def aincrement_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aincrement 2:10L, 5:20L, 10:25L, 50L</code> — the bid ladder.

    Bare reads it back; <code>reset</code> restores the default. Applies from
    the next raise — no bid already made moves.
    """
    user = update.effective_user
    raw = _arg_text(context)

    def work(session, season):
        usage = ("Change it with <code>/aincrement 2:10L, 5:20L, 10:25L, "
                 "50L</code> — <i>under ₹2 Cr the least raise is ₹10 L … and "
                 "₹50 L above ₹10 Cr</i>. One amount is a flat step "
                 "(<code>/aincrement 25L</code>); <code>/aincrement "
                 "reset</code> restores the default.")
        if not raw:
            return (f"📈 <b>Bid increments</b>\n"
                    f"{html.escape(A.render_increment_rules(season))}\n\n"
                    f"{usage}")
        if raw.strip().lower() in ("reset", "default"):
            rules = None
        else:
            rules = A.parse_increment_rules(raw)
        A.set_increment_rules(session, season, rules,
                              by_tg_id=user.id if user else None)
        return (f"📈 <b>Bid increments saved</b>\n"
                f"{html.escape(A.render_increment_rules(season))}")

    await _with_auction(update, work, admin=True, context=context)


async def aundobid_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    def work(session, season):
        lot = A.current_lot(session, season)
        A.undo_last_bid(session, season, lot,
                        by_tg_id=user.id if user else None)
        return None

    await _with_auction(update, work, admin=True, context=context)


_LOT_STATE = {
    A.LOT_QUEUED: "in the queue",
    A.LOT_ON_BLOCK: "on the block now",
    A.LOT_RTM_OFFERED: "mid-RTM",
    A.LOT_UNSOLD: "unsold",
    A.LOT_WITHDRAWN: "already withdrawn",
    A.LOT_SOLD: "sold",
}


def _lot_tag(lot):
    """A short label that tells one pooled lot from another of the same name.

    Two Sophie Devines look identical by name; what separates them on the card
    is the rating and the version, so those are what the chooser shows.
    """
    bits = [f"#{lot.lot_no}"]
    if lot.rating:
        bits.append(f"⭐{lot.rating}")
    version = (lot.version or "").strip()
    if version and version.lower() != "base":
        bits.append(version)
    elif lot.category:
        bits.append(lot.category)
    state = _LOT_STATE.get(lot.status)
    if state and lot.status != A.LOT_QUEUED:
        bits.append(state)
    return " · ".join(bits)


def _withdraw_picker(lots, owner_id):
    """One 🚫 button per candidate, plus a ❌ Close — all owned by the admin."""
    from services.button_access import tag_owner
    tagged = tag_owner(WD_CB, owner_id)
    sep = "_" if tagged != WD_CB else ""
    rows = []
    for lot in lots[:8]:
        label = f"🚫 {lot.name} — {_lot_tag(lot)}"
        rows.append([InlineKeyboardButton(
            label[:64], callback_data=f"{tagged}{sep}{lot.id}")])
    return AR.with_close(InlineKeyboardMarkup(rows), owner_id)


def _withdraw_prompt(name, lots):
    lines = [f"🤔 <b>{len(lots)}</b> players match “{html.escape(name)}” — "
             f"which one leaves the auction?"]
    for lot in lots[:8]:
        lines.append(f"• <b>{html.escape(lot.name)}</b> "
                     f"<i>{html.escape(_lot_tag(lot))}</i>")
    return "\n".join(lines)


def _withdrawn_card(lot):
    """The confirmation an admin gets once a player is out of the auction."""
    return (f"🚫 <b>{html.escape(lot.name)}</b> (#{lot.lot_no}) is out of the "
            f"auction.\n"
            f"<i>↩️ Bring him back any time with</i> "
            f"<code>/areinstate {lot.lot_no}</code>")


async def awithdraw_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/awithdraw &lt;player name&gt;</code> — pull a player out of the auction.

    Confirms what left, and points at <code>/areinstate</code> to undo it. When
    the name matches two players — a base card and a special version share a
    name but not an id — it never guesses: it shows one button per candidate
    (rating and version tell them apart) and withdraws only the one pressed.
    """
    user = update.effective_user
    name = _arg_text(context)
    owner_id = user.id if user else None

    def work(session, season):
        if not name:
            raise AuctionError("Usage: /awithdraw <player name>")
        candidates = A.withdraw_candidates(session, season, name)
        if not candidates:
            raise AuctionError(f"“{name}” is not in this auction's pool.")
        if len(candidates) > 1:
            # Two players share this name — ask, never guess.
            return (_withdraw_prompt(name, candidates),
                    _withdraw_picker(candidates, owner_id))
        lot = candidates[0]
        A.withdraw_lot(session, season, lot, by_tg_id=owner_id)
        return _withdrawn_card(lot)

    await _with_auction(update, work, admin=True, context=context)


async def withdraw_pick_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """A /awithdraw chooser button — pull the one duplicate the admin picked.

    Owner-tagged, so ``button_access_guard`` has already turned away anyone but
    the admin who typed the command; the admin check here covers the restart
    case and keeps the rule explicit.
    """
    if not await _require_admin(update):
        return
    query = update.callback_query
    if query is None:
        return
    user = getattr(query, "from_user", None) or update.effective_user
    from services.button_access import split_owner
    _owner, rest = split_owner(WD_CB, query.data or "", separator="_")
    if not rest:
        rest = (query.data or "")[len(WD_CB):].lstrip("_")
    try:
        lot_id = int(rest)
    except (TypeError, ValueError):
        await query.answer("That button is from an older auction.",
                           show_alert=True)
        return

    session = get_session()
    try:
        from models import AuctionLot
        lot = (session.query(AuctionLot)
               .filter(AuctionLot.id == lot_id).first())
        season = _season_for(session, update) if lot is not None else None
        chat = update.effective_chat
        if (lot is None or season is None or lot.season_id != season.id
                or chat is None or chat.id != season.chat_id):
            await query.answer("That player is not in this auction any more.",
                               show_alert=True)
            return
        A.withdraw_lot(session, season, lot,
                       by_tg_id=user.id if user else None)
        session.commit()
        await query.answer(f"{lot.name} withdrawn.")
        try:
            await query.edit_message_text(
                _withdrawn_card(lot), parse_mode="HTML",
                disable_web_page_preview=True)
        except Exception:
            logger.debug("auction: could not update the withdraw card",
                         exc_info=True)
    except AuctionError as exc:
        session.rollback()
        await query.answer(str(exc)[:190], show_alert=True)
    except Exception:
        session.rollback()
        logger.exception("auction withdraw button failed")
        await query.answer("That did not land — try again.", show_alert=True)
    finally:
        session.close()


def _find_lot(session, season, name):
    """Find a pooled player by name. Never guesses between two."""
    from models import AuctionLot
    wanted = (name or "").strip().lower()
    rows = (session.query(AuctionLot)
            .filter(AuctionLot.season_id == season.id).all())
    exact = [lot for lot in rows if (lot.name or "").lower() == wanted]
    if exact:
        return exact[0]
    hits = [lot for lot in rows if wanted in (lot.name or "").lower()]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        raise AuctionError("That could be " +
                           ", ".join(lot.name for lot in hits[:5]) +
                           " — type more of the name.")
    raise AuctionError(f"“{name}” is not in this auction's pool.")


def _find_squad_lot(session, franchise, name):
    """Find a player on a franchise's signed squad. Never guesses between two."""
    wanted = (name or "").strip().lower()
    rows = A.squad(session, franchise.id)
    exact = [lot for lot in rows if (lot.name or "").lower() == wanted]
    if exact:
        return exact[0]
    hits = [lot for lot in rows if wanted in (lot.name or "").lower()]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        raise AuctionError("That could be " +
                           ", ".join(lot.name for lot in hits[:5]) +
                           " — type more of the name.")
    raise AuctionError(f"{franchise.name} has no player called “{name}”.")


def _timer_readout(season):
    staged = A.staged_clock(season)
    if staged is None:
        return (f"⏱ <b>Classic clock</b> — a lot runs for "
                f"<b>{season.bid_seconds}s</b> (anti-snipe: /asnipe).\n"
                f"Switch to the staged clock with "
                f"<code>/atimer 60 40 20 10 5</code>.")
    open_s, reset, warn1, warn2, count = staged
    return ("⏱ <b>Staged clock</b>\n<blockquote>"
            f"🟢 A lot opens with <b>{open_s}s</b>\n"
            f"🔄 A bid with less than <b>{reset}s</b> left puts it back to "
            f"<b>{reset}s</b>\n"
            f"⚠️ 1st warning at <b>{warn1}s</b> — “Selling X to Team”\n"
            f"⚠️⚠️ 2nd warning at <b>{warn2}s</b>\n"
            + (f"⏳ Final count <b>{count}</b> → 1, then SOLD"
               if count else "⏳ No final count — SOLD at 0")
            + "</blockquote>\n"
            "Change: <code>/atimer 60 40 20 10 5</code> · no count: "
            "<code>/atimer 60 40 20 10 off</code> · back to classic: "
            "<code>/atimer classic</code>")


async def atimer_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/atimer 60 40 20 10 5</code> — the staged lot clock.

    Open with 60s; a bid with under 40s left resets to 40s; warnings at 20s
    and 10s ("Selling X to Team for ₹…"); the last 5 counted down in one
    message. <code>/atimer 45</code> is the classic one-number clock, and
    <code>/atimer classic</code> goes back to it.
    """
    raw = _arg_text(context)

    def work(session, season):
        if raw:
            A.set_timer(session, season, raw)
        return _timer_readout(season)

    await _with_auction(update, work, admin=True, context=context)


async def acountdown_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/acountdown 3</code> — the hammer countdown, in seconds, or off.

    Before a lot is sold or passed the room gets new messages: "Selling X to
    Team for ₹…" with the first number, then one number a second, then SOLD.
    Bare reads it back, the way bare <code>/atimer</code> does.
    """
    raw = _arg_text(context)

    def work(session, season):
        if not raw:
            seconds = A.countdown_seconds(season)
            state = (f"counts <b>{seconds}</b> before the hammer" if seconds
                     else "is <b>off</b>")
            return (f"⏳ The countdown {state}.\n"
                    f"Change it with <code>/acountdown 5</code>, or "
                    f"<code>/acountdown off</code>.")
        seconds = A.set_countdown(session, season, raw)
        if not seconds:
            return "⏳ Countdown <b>off</b> — lots resolve without one."
        return (f"⏳ Countdown set: <b>{seconds}</b> before every sold or "
                f"unsold lot.")

    await _with_auction(update, work, admin=True, context=context)


async def abidgap_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/abidgap 3</code> — the quiet gap after every bid, or off.

    For that many seconds after a bid no franchise may bid again; a bid that
    tries is told who holds the lot. Nothing on the board shows it.
    """
    raw = _arg_text(context)

    def work(session, season):
        if not raw:
            gap = A.bid_gap_seconds(season)
            state = (f"is <b>{gap}s</b>" if gap else "is <b>off</b>")
            return (f"🤫 The gap after every bid {state}.\n"
                    f"Change it with <code>/abidgap 5</code>, or "
                    f"<code>/abidgap off</code>.")
        gap = A.set_bid_gap(session, season, raw)
        if not gap:
            return "🤫 Gap after a bid <b>off</b> — any team may answer at once."
        return (f"🤫 After every bid, nobody may bid again for <b>{gap}s</b>.")

    await _with_auction(update, work, admin=True, context=context)


ARESTART_WARNING = (
    "🔄 <b>Restart the auction from the first player?</b>\n"
    "<blockquote>Every sale, Right To Match, unsold player and bid is wiped. "
    "Each franchise gets back everything it spent in the auction, its squad "
    "count and its RTM cards, and the pool goes back to the order the "
    "auction opened in. Retained players and expansion picks stay "
    "signed.</blockquote>\n"
    "This cannot be undone. Type <code>/arestart confirm</code> to go ahead.")


async def arestart_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/arestart confirm</code> — the whole auction again, from lot one.

    Bare <code>/arestart</code> only explains what it would do: wiping every
    sale is not something a stray tap should manage.
    """
    user = update.effective_user
    raw = (_arg_text(context) or "").strip().lower()

    def work(session, season):
        if raw not in ("confirm", "yes"):
            return ARESTART_WARNING
        A.restart_auction(session, season,
                          by_tg_id=user.id if user else None)
        from services import auction_scheduler as S
        S.cancel_countdown(season.id)
        return None      # the sweeper announces it, within a tick

    await _with_auction(update, work, admin=True, context=context)


async def afocus_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/afocus on|off</code> — lock this group to auction commands, or don't.

    Bare <code>/afocus</code> is the readout, the way bare <code>/atimer</code>
    is: an admin checking whether the lock is the reason somebody's
    <code>/claim</code> was refused should not have to change it to find out.
    """
    raw = _arg_text(context).strip().lower()

    def work(session, season):
        on = A.focus_mode_on(season)
        if not raw:
            state = "🔒 <b>on</b>" if on else "🔓 <b>off</b>"
            says = ("While this auction is live or paused, only auction "
                    "commands work in this group — everything else works in a "
                    "DM with me." if on else
                    "Every other command works in this group, auction or no "
                    "auction.")
            return (f"🎯 Auction focus is {state}.\n{says}\n"
                    f"Change it with <code>/afocus on</code> or "
                    f"<code>/afocus off</code>.")
        if raw in ("on", "yes", "1", "lock"):
            want = True
        elif raw in ("off", "no", "0", "unlock"):
            want = False
        else:
            raise AuctionError("Usage: /afocus on  |  /afocus off")
        if want == on:
            return (f"🎯 Auction focus is already "
                    f"<b>{'on' if on else 'off'}</b>.")
        A.set_focus_mode(session, season, want,
                         by_tg_id=(update.effective_user.id
                                   if update.effective_user else None))
        return None      # the sweeper announces it, within a tick

    await _with_auction(update, work, admin=True, context=context)


async def adirect_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/adirect on|off</code> — may a bidder name their own number?

    Bare <code>/adirect</code> reads it back, the way bare <code>/atimer</code>
    does. Off leaves bare <code>/bid</code> and the board's quick-bid buttons
    working: the room can still bid, one step at a time.
    """
    raw = _arg_text(context).strip().lower()

    def work(session, season):
        on = A.direct_bids_on(season)
        if not raw:
            state = "🔢 <b>on</b>" if on else "🪜 <b>off</b>"
            says = ("A bidder may name their own number — <code>/bid 12</code> "
                    "— or send bare <code>/bid</code> for the next minimum."
                    if on else
                    "Every raise is one step: bare <code>/bid</code> and the "
                    "board's buttons only. A typed amount is refused.")
            return (f"🎚 Direct bids are {state}.\n{says}\n"
                    f"Change it with <code>/adirect on</code> or "
                    f"<code>/adirect off</code>.")
        if raw in ("on", "yes", "1", "free"):
            want = True
        elif raw in ("off", "no", "0", "ladder", "step"):
            want = False
        else:
            raise AuctionError("Usage: /adirect on  |  /adirect off")
        if want == on:
            return (f"🎚 Direct bids are already "
                    f"<b>{'on' if on else 'off'}</b>.")
        A.set_direct_bids(session, season, want,
                          by_tg_id=(update.effective_user.id
                                    if update.effective_user else None))
        return None      # the sweeper announces it, within a tick

    await _with_auction(update, work, admin=True, context=context)


async def asnipe_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = list(context.args or [])

    def work(session, season):
        staged = A.staged_clock(season)
        if staged is not None:
            return (f"🛡 This auction runs the <b>staged clock</b>: any bid "
                    f"with less than <b>{staged[1]}s</b> left puts the clock "
                    f"back to <b>{staged[1]}s</b>, as often as it takes — that "
                    f"replaces anti-snipe.\nChange it with "
                    f"<code>/atimer 60 40 20 10 5</code>, or "
                    f"<code>/atimer classic</code> to use /asnipe again.")
        if not args:
            return (f"🛡 <b>Anti-snipe</b>\n"
                    f"A bid inside the last <b>{season.snipe_window_seconds}s</b> "
                    f"pushes the clock to <b>{season.snipe_extend_seconds}s</b>, "
                    f"up to <b>{season.max_extensions}</b> times per lot.\n"
                    f"Change it with <code>/asnipe 10 10 5</code>.\n"
                    f"<i>Setting the window equal to the extension gives the "
                    f"rule most rooms want: any bid in the last N seconds gives "
                    f"everyone N more.</i>")
        if len(args) != 3:
            raise AuctionError("Usage: /asnipe <window> <extend> <max>, "
                               "e.g. /asnipe 10 10 5")
        window, extend, cap = A.set_anti_snipe(session, season, *args)
        return (f"🛡 A bid inside the last <b>{window}s</b> now pushes the clock "
                f"to <b>{extend}s</b>, up to <b>{cap}</b> times per lot.")

    await _with_auction(update, work, admin=True, context=context)


async def agrant_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    raw = _arg_text(context)

    def work(session, season):
        if "|" not in raw:
            raise AuctionError("Usage: /agrant <franchise> | <amount>  — for "
                               "example  /agrant Mumbai | -2  (take ₹2 Cr back) "
                               "or  /agrant Mumbai | 5  (add ₹5 Cr)")
        name, amount_text = [part.strip() for part in raw.split("|", 1)]
        franchise = _find_franchise(session, season, name)
        negative = amount_text.lstrip().startswith("-")
        amount = A.parse_amount(amount_text.lstrip().lstrip("-"))
        new_balance = A.correct_purse(session, season, franchise,
                                      -amount if negative else amount,
                                      note="Admin correction",
                                      by_tg_id=user.id if user else None)
        return (f"🧾 {html.escape(franchise.name)} now has "
                f"<b>{A.render_money(new_balance, season.currency_label)}</b>.")

    await _with_auction(update, work, admin=True, context=context)


async def afine_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    raw = _arg_text(context)

    def work(session, season):
        if "|" not in raw:
            raise AuctionError("Usage: /afine <franchise> | <amount> [| reason]"
                               "  — for example  /afine Mumbai | 2  "
                               "(dock ₹2 Cr)  or  /afine Mumbai | 50L | "
                               "Slow over-rate")
        parts = [part.strip() for part in raw.split("|")]
        name, amount_text = parts[0], parts[1]
        reason = parts[2][:200] if len(parts) > 2 and parts[2] else None
        franchise = _find_franchise(session, season, name)
        amount = A.parse_amount(amount_text.lstrip().lstrip("-"))
        new_balance = A.fine_franchise(session, season, franchise, amount,
                                       note=reason or "Admin fine",
                                       by_tg_id=user.id if user else None)
        tail = f"\n<i>{html.escape(reason)}</i>" if reason else ""
        return (f"⚖️ {html.escape(franchise.name)} fined "
                f"<b>{A.render_money(amount, season.currency_label)}</b> — "
                f"purse now "
                f"<b>{A.render_money(new_balance, season.currency_label)}</b>."
                f"{tail}")

    await _with_auction(update, work, admin=True, context=context)


async def aco_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = _arg_text(context)

    def work(session, season):
        if "|" not in raw:
            raise AuctionError("Usage: /aco <franchise> | <telegram id>")
        name, tg_id = [part.strip() for part in raw.split("|", 1)]
        franchise = _find_franchise(session, season, name)
        ids = A.add_co_owner(session, franchise, tg_id)
        return (f"🤝 {html.escape(franchise.name)} now has "
                f"<b>{len(ids)}</b> co-owner(s) who may bid.")

    await _with_auction(update, work, admin=True, context=context)


def _retention_args(session, season, raw, usage):
    """``(franchise, player or None, price)`` — the player from LAST SEASON'S
    squad only, which is why no edition ever has to be named. No player means
    "show me the list"."""
    from services import retention_negotiation as RN
    parts = [p.strip() for p in raw.split("|")]
    if not parts or not parts[0]:
        raise AuctionError(usage)
    franchise = _find_franchise(session, season, parts[0])
    if len(parts) < 2 or not parts[1]:
        return franchise, None, None
    player = RN.find_retention_player(session, season, franchise, parts[1])
    price = (A.parse_amount(parts[2])
             if len(parts) > 2 and parts[2] else None)
    return franchise, player, price


async def _send_picker(update, session, season, franchise, mode):
    """Post a franchise's last-season squad as tap-to-pick buttons."""
    text, markup = AR.retention_picker(session, season, franchise, mode)
    return await _reply(update, text, reply_markup=markup)


async def _post_offer(reply, session, season, franchise, player, price,
                      user_id, chat_id):
    """Create an /aretain offer and post its Accept card through ``reply``."""
    offer = A.offer_retention(session, season, franchise, player, price,
                              by_tg_id=user_id, chat_id=chat_id)
    session.commit()
    try:
        sent = await reply(AR.retention_offer_card(session, season, offer),
                           reply_markup=AR.retention_offer_keyboard(offer))
    except Exception:
        # The offer is committed but nobody can see its buttons. Withdraw
        # it rather than leave a pending offer that blocks the next one
        # for this player until somebody notices.
        session.rollback()
        A.cancel_retention_offer(session, season, offer)
        session.commit()
        raise
    message_id = getattr(sent, "message_id", None)
    if message_id:
        offer.message_id = message_id
        session.commit()
    return offer


async def aretain_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aretain Mumbai | Virat Kohli | 18</code> — offer a retention.

    Nothing is signed until the franchise answers: the reply carries Accept /
    Decline buttons only that franchise's owner or a co-owner can press.
    Left off, the price is the retention ladder's next slab *at the moment
    they accept*. <code>/aretainforce</code> is the team's owner-only instant path.
    """
    chat = update.effective_chat
    if chat is None or chat.type not in GROUP_CHAT_TYPES:
        await _reply(update, GROUP_ONLY)
        return
    if not await _require_admin(update):
        return
    user = update.effective_user
    raw = _arg_text(context)
    session = get_session()
    try:
        season = _season_for(session, update)
        if season is None:
            await _reply(update, NO_AUCTION)
            return
        franchise, player, price = _retention_args(
            session, season, raw,
            "Usage: /aretain <franchise> — pick from last season's squad, "
            "or /aretain <franchise> | <player> | [price]\n"
            "The franchise then accepts it with a button. The price is "
            "optional — leave it off and the retention ladder decides.")
        if player is None:
            await _send_picker(update, session, season, franchise, "o")
            return

        async def reply(text, **kwargs):
            return await _reply(update, text, **kwargs)

        await _post_offer(reply, session, season, franchise, player, price,
                          user.id if user else None, chat.id)
    except AuctionError as exc:
        session.rollback()
        await _reply(update, f"⚠️ {html.escape(str(exc))}")
    except Exception:
        session.rollback()
        logger.exception("/aretain failed")
        try:
            await _reply(update, "⚠️ Something went wrong. Try again.")
        except Exception:
            # The failure may well have been the chat refusing messages.
            logger.debug("/aretain: could not report the failure",
                         exc_info=True)
    finally:
        session.close()


async def aretainforce_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """An Auction Manager signs a retention for the selected franchise."""
    if not await _require_admin(update):
        return
    user = update.effective_user
    raw = _arg_text(context)
    session = get_session()
    try:
        chat = update.effective_chat
        if chat is None or chat.type not in GROUP_CHAT_TYPES:
            await _reply(update, GROUP_ONLY)
            return
        season = _season_for(session, update)
        if season is None:
            raise AuctionError(NO_AUCTION)
        franchise, player, price = _retention_args(session, season, raw,
            "Usage: /aretainforce <your team> | <your player> | [price]")
        if player is None:
            await _send_picker(update, session, season, franchise, 'o')
            return
        lot = A.retain(session, season, franchise, player, price, by_tg_id=user.id, by_admin=True)
        text = f"🔒 <b>{html.escape(franchise.name)}</b> retain {html.escape(lot.name)} for {A.render_money(lot.sold_price_lakh, season.currency_label)}."
        session.commit()
        await _reply(update, text)
    except AuctionError as exc:
        session.rollback()
        await _reply(update, f"⚠️ {html.escape(str(exc))}")
    except Exception:
        session.rollback()
        logger.exception("/aretainforce failed")
        await _reply(update, "⚠️ Something went wrong. Try again.")
    finally:
        session.close()


async def retention_offer_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Accept / Decline on a retention offer — that franchise's people only."""
    if not await _require_admin(update):
        return
    query = update.callback_query
    if query is None:
        return
    user = getattr(query, "from_user", None) or update.effective_user
    try:
        offer_id, answer = (query.data or "")[len(RET_CB):].split("_", 1)
        offer_id = int(offer_id)
    except (ValueError, AttributeError):
        await query.answer("That button is from an older auction.",
                           show_alert=True)
        return

    session = get_session()
    try:
        offer = A.retention_offer(session, offer_id)
        season = None
        if offer is not None:
            from models import AuctionSeason
            season = (session.query(AuctionSeason)
                      .filter(AuctionSeason.id == offer.season_id).first())
        if offer is None or season is None:
            await query.answer("That offer no longer exists.", show_alert=True)
            return
        chat = update.effective_chat
        if chat is None or chat.id != season.chat_id or answer not in ('yes', 'no'):
            raise AuctionError("That retention button is not valid for this auction group.")
        accept = answer == "yes"
        lot = A.answer_retention_offer(session, season, offer,
                                       user.id if user else None, accept)
        session.commit()
        if lot is not None:
            await query.answer(f"Retained for "
                               f"{A.render_money(lot.sold_price_lakh, season.currency_label)}.")
        else:
            await query.answer("Declined.")
        try:
            await query.edit_message_text(
                AR.retention_offer_card(session, season, offer),
                parse_mode="HTML", disable_web_page_preview=True)
        except Exception:
            logger.debug("auction: could not update the offer card",
                         exc_info=True)
    except AuctionError as exc:
        session.rollback()
        await query.answer(str(exc)[:190], show_alert=True)
    except Exception:
        session.rollback()
        logger.exception("auction retention offer button failed")
        await query.answer("That did not land — try again.", show_alert=True)
    finally:
        session.close()


async def aoffers_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aoffers</code> — retention offers still waiting on a franchise."""
    def work(session, season):
        offers = A.pending_retention_offers(session, season.id)
        from services import retention_negotiation as RN
        if RN.is_dynamic(season):
            talks = RN.open_talks(session, season.id)
            if not talks:
                return "🤝 No retention talks are open."
            names = {f.id: f.name for f in A.franchises(session, season.id)}
            lines = [f"🤝 <b>Retention talks open — {len(talks)}</b>"]
            for t in talks:
                last = (A.render_money(t.last_offer_lakh, season.currency_label)
                        if t.last_offer_lakh else "no offer yet")
                lines.append(f"· <b>{html.escape(t.player_name)}</b> ↔ "
                             f"{html.escape(names.get(t.franchise_id, '?'))} · "
                             f"{last} · {RN.chances_left(season, t)} left")
            lines.append("\n<i>Cancel one cleanly with</i> "
                         "<code>/aretcancel &lt;player&gt;</code>")
            return "\n".join(lines)
        if not offers:
            return "🔒 No retention offers are waiting."
        from models import AuctionFranchise
        lines = [f"🔒 <b>Retention offers waiting — {len(offers)}</b>"]
        for offer in offers:
            franchise = (session.query(AuctionFranchise)
                         .filter(AuctionFranchise.id == offer.franchise_id).first())
            price = A.offer_price(season, franchise, offer) if franchise else 0
            lines.append(f"· <b>{html.escape(offer.player_name)}</b> → "
                         f"{html.escape(franchise.name if franchise else '?')} · "
                         f"{A.render_money(price, season.currency_label)}")
        lines.append("\n<i>Withdraw one with</i> <code>/aretcancel &lt;player&gt;</code>")
        return "\n".join(lines)

    await _with_auction(update, work, admin=True, context=context)


async def aretcancel_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aretcancel Virat Kohli</code> — withdraw a waiting offer."""
    raw = _arg_text(context).strip().lower()

    def work(session, season):
        if not raw:
            raise AuctionError("Usage: /aretcancel <player>")
        from services import retention_negotiation as RN
        talks = [t for t in RN.open_talks(session, season.id)
                 if raw in (t.player_name or "").lower()]
        if len(talks) == 1:
            RN.withdraw_talk(session, season, talks[0], admin=True)
            return (f"🚫 Retention talks with "
                    f"{html.escape(talks[0].player_name)} are cancelled — "
                    f"nothing was signed.")
        offers = [o for o in A.pending_retention_offers(session, season.id)
                  if raw in (o.player_name or "").lower()]
        if not offers:
            raise AuctionError(f"No waiting offer matches “{raw}”.")
        if len(offers) > 1:
            raise AuctionError("That could be " + ", ".join(
                o.player_name for o in offers[:5]) + " — type more of the name.")
        A.cancel_retention_offer(session, season, offers[0])
        return (f"🚫 The retention offer for "
                f"{html.escape(offers[0].player_name)} is withdrawn.")

    await _with_auction(update, work, admin=True, context=context)


# ════════════════════════════════════════════════════════════════════
# Dynamic retention — /retain, and the admin knobs behind it
# ════════════════════════════════════════════════════════════════════

RTN_CB = "au_rtn_"


async def retain_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Retain a player with an optional explicit team: /retain Team | Player.

    Dynamic retention's owner command. The first call puts the negotiation
    card up — his slot, its starting price, the Demand Meter; each call with a
    price is an offer, and the player answers on a fresh card. Only a
    franchise's owner or a co-owner can negotiate for it, for the reason
    ``may_bid_for`` gives.
    """
    if not await _require_admin(update):
        return
    from services import retention_negotiation as RN
    chat = update.effective_chat
    if chat is None or chat.type not in GROUP_CHAT_TYPES:
        await _reply(update, GROUP_ONLY)
        return
    user = update.effective_user
    raw = _arg_text(context)
    session = get_session()
    try:
        season = _season_for(session, update)
        if season is None:
            await _reply(update, NO_AUCTION)
            return
        parts = [part.strip() for part in raw.split("|")]
        dynamic = RN.is_dynamic(season)
        price = None
        explicit_team = len(parts) > 1
        if dynamic and len(parts) == 2 and parts[1]:
            # Keep the existing /retain Player | Price negotiation syntax.
            try:
                price = A.parse_amount(parts[1])
                explicit_team = False
            except AuctionError:
                pass
        if explicit_team:
            usage = "Usage: /retain <your team> | <player>"
            if dynamic:
                usage += " | [offer price]"
            if len(parts) > (3 if dynamic else 2) or not all(parts[:2]):
                raise AuctionError(usage)
            franchise = _find_franchise(session, season, parts[0])
            A.require_retention_owner(session, season, franchise, user.id if user else None)
            player_name = parts[1]
            if dynamic and len(parts) == 3 and parts[2]:
                price = A.parse_amount(parts[2])
        else:
            franchise = (A.retention_franchise_for_actor(session, season, user.id)
                         if user else None)
            player_name = parts[0]
        if franchise is None:
            raise AuctionError("Only a franchise's owner or a co-owner can "
                               "negotiate a retention.")
        if not RN.is_dynamic(season):
            if not raw:
                pending = [offer for offer in A.pending_retention_offers(session, season.id)
                           if offer.franchise_id == franchise.id]
                for offer in pending:
                    await _reply(update, AR.retention_offer_card(session, season, offer),
                                 reply_markup=AR.retention_offer_keyboard(offer))
                await _send_picker(update, session, season, franchise, 'f')
                return
            player = RN.find_retention_player(session, season, franchise, player_name)
            pending = next((offer for offer in A.pending_retention_offers(session, season.id)
                            if offer.franchise_id == franchise.id and offer.player_id == player.id), None)
            lot = (A.answer_retention_offer(session, season, pending, user.id, True) if pending else
                   A.retain(session, season, franchise, player, by_tg_id=user.id))
            session.commit()
            await _reply(update, f"🔒 {html.escape(franchise.name)} retain {html.escape(lot.name)} for "
                         + A.render_money(lot.sold_price_lakh, season.currency_label))
            return
        if not raw:
            await _send_picker(update, session, season, franchise, 'r')
            return
        player = RN.find_retention_player(session, season, franchise, player_name)
        talk = RN.start_talk(session, season, franchise, player,
                             by_tg_id=user.id, chat_id=chat.id)
        if price is not None:
            RN.make_offer(session, season, talk, price, user.id)
        session.commit()
        text = AR.retention_talk_card(session, season, talk)
        sent = await _reply(update, text,
                            reply_markup=AR.retention_talk_keyboard(season, talk))
        message_id = getattr(sent, "message_id", None)
        if message_id:
            talk.message_id = message_id
            session.commit()
    except AuctionError as exc:
        session.rollback()
        await _reply(update, f"⚠️ {html.escape(str(exc))}")
    except Exception:
        session.rollback()
        logger.exception("/retain failed")
        try:
            await _reply(update, "⚠️ Something went wrong. Try again.")
        except Exception:
            logger.debug("/retain: could not report the failure",
                         exc_info=True)
    finally:
        session.close()


async def retention_talk_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Accept his ask / walk away — the negotiating franchise's people only."""
    if not await _require_admin(update):
        return
    from services import retention_negotiation as RN
    query = update.callback_query
    if query is None:
        return
    user = getattr(query, "from_user", None) or update.effective_user
    try:
        talk_id, answer = (query.data or "")[len(RTN_CB):].split("_", 1)
        talk_id = int(talk_id)
    except (ValueError, AttributeError):
        await query.answer("That button is from an older auction.",
                           show_alert=True)
        return
    session = get_session()
    try:
        talk = RN.talk(session, talk_id)
        season = None
        if talk is not None:
            from models import AuctionSeason
            season = (session.query(AuctionSeason)
                      .filter(AuctionSeason.id == talk.season_id).first())
        if talk is None or season is None:
            await query.answer("Those talks no longer exist.", show_alert=True)
            return
        tg_id = user.id if user else None
        if answer == "ask":
            lot = RN.accept_counter(session, season, talk, tg_id)
            session.commit()
            await query.answer(
                f"Retained for "
                f"{A.render_money(lot.sold_price_lakh, season.currency_label)}.")
        elif answer == "bye":
            RN.withdraw_talk(session, season, talk, tg_id)
            session.commit()
            await query.answer("Talks over." if talk.status == RN.TALK_FAILED
                               else "Talks cancelled.")
        else:
            await query.answer()
            return
        try:
            await query.edit_message_text(
                AR.retention_talk_card(session, season, talk),
                parse_mode="HTML", disable_web_page_preview=True)
        except Exception:
            logger.debug("auction: could not update the talks card",
                         exc_info=True)
    except AuctionError as exc:
        session.rollback()
        await query.answer(str(exc)[:190], show_alert=True)
    except Exception:
        session.rollback()
        logger.exception("auction retention talk button failed")
        await query.answer("That did not land — try again.", show_alert=True)
    finally:
        session.close()


async def retention_pick_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """The last-season squad picker, and the last-season team buttons.

    ``au_rpk_<o|f|r>_<franchise>_<player>`` — offer / retain at once / talks.
    ``au_rpk_pg_<mode>_<franchise>_<page>`` — turn the page.
    ``au_rpk_tm_<franchise>_<team>`` — "this franchise was that team".

    Shared buttons, authorised on every press: an admin's modes need an
    auction admin; ``r`` and ``f`` need the franchise's own owner or co-owner.
    """
    if not await _require_admin(update):
        return
    from models import AuctionFranchise, Player
    from services import retention_negotiation as RN
    query = update.callback_query
    if query is None:
        return
    user = getattr(query, "from_user", None) or update.effective_user
    tg_id = user.id if user else None
    parts = (query.data or "")[len(AR.PICK_CB):].split("_")
    if parts == ["noop"]:
        await query.answer()
        return
    session = get_session()
    try:
        chat = update.effective_chat
        season = A.season_for_chat(session, chat.id) if chat else None
        if season is None:
            await query.answer("No auction is running here.", show_alert=True)
            return
        kind = parts[0]
        mode = parts[1] if kind == "pg" else kind
        numbers = [int(x) for x in parts[2 if kind == "pg" else 1:]]
        franchise = (session.query(AuctionFranchise)
                     .filter(AuctionFranchise.id == numbers[0],
                             AuctionFranchise.season_id == season.id).first())
        if franchise is None:
            await query.answer("That franchise is no longer in the auction.",
                               show_alert=True)
            return
        if mode in ('r', 'f'):
            A.require_retention_owner(session, season, franchise, tg_id)
        elif not _is_auction_admin(tg_id):
            await query.answer(NOT_ADMIN, show_alert=True)
            return

        async def reply(text, **kwargs):
            kwargs.setdefault("parse_mode", "HTML")
            kwargs.setdefault("disable_web_page_preview", True)
            return await query.message.reply_text(text, **kwargs)

        if kind == "tm":
            from models import ChallengeTeam
            team = (session.query(ChallengeTeam)
                    .filter(ChallengeTeam.id == numbers[1]).first())
            if team is None:
                raise AuctionError("That team no longer exists.")
            A.set_previous_team(session, season, franchise, str(team.id))
            session.commit()
            await query.answer(f"{franchise.name} was {team.name} last season.")
            text, markup = AR.previous_teams_view(session, season)
            await query.edit_message_text(text, parse_mode="HTML",
                                          reply_markup=markup,
                                          disable_web_page_preview=True)
            return
        if kind == "pg":
            text, markup = AR.retention_picker(session, season, franchise,
                                               mode, numbers[1])
            await query.answer()
            await query.edit_message_text(text, parse_mode="HTML",
                                          reply_markup=markup,
                                          disable_web_page_preview=True)
            return

        player = session.query(Player).filter(Player.id == numbers[1]).first()
        if player is None:
            raise AuctionError("That player is no longer in the catalogue.")
        RN.check_previous_holder(session, season, franchise, player)
        if kind == "o":
            await _post_offer(reply, session, season, franchise, player, None,
                              tg_id, chat.id)
            await query.answer(f"Offer posted for {player.name}.")
        elif kind == "f":
            pending = next((offer for offer in A.pending_retention_offers(session, season.id)
                            if offer.franchise_id == franchise.id and offer.player_id == player.id), None)
            lot = (A.answer_retention_offer(session, season, pending, tg_id, True) if pending else
                   A.retain(session, season, franchise, player, None, by_tg_id=tg_id))
            session.commit()
            await query.answer(
                f"{franchise.name} retain {lot.name} for "
                f"{A.render_money(lot.sold_price_lakh, season.currency_label)}.",
                show_alert=True)
        elif kind == "r":
            talk = RN.start_talk(session, season, franchise, player,
                                 by_tg_id=tg_id, chat_id=chat.id)
            session.commit()
            sent = await reply(AR.retention_talk_card(session, season, talk),
                               reply_markup=AR.retention_talk_keyboard(season, talk))
            if getattr(sent, "message_id", None):
                talk.message_id = sent.message_id
                session.commit()
            await query.answer(f"Talks open with {player.name}.")
        else:
            await query.answer()
            return
        try:
            text, markup = AR.retention_picker(session, season, franchise, mode)
            await query.edit_message_text(text, parse_mode="HTML",
                                          reply_markup=markup,
                                          disable_web_page_preview=True)
        except Exception:
            logger.debug("auction: could not refresh the picker", exc_info=True)
    except (ValueError, IndexError):
        await query.answer("That button is from an older auction.",
                           show_alert=True)
    except AuctionError as exc:
        session.rollback()
        await query.answer(str(exc)[:190], show_alert=True)
    except Exception:
        session.rollback()
        logger.exception("auction retention picker failed")
        await query.answer("That did not land — try again.", show_alert=True)
    finally:
        session.close()


def _find_league(session, text):
    """A ChallengeLeague by id or name. Never guesses between two."""
    from models import ChallengeLeague
    text = (text or "").strip()
    if text.isdigit():
        league = (session.query(ChallengeLeague)
                  .filter(ChallengeLeague.id == int(text)).first())
        if league is not None:
            return league
    wanted = text.lower()
    leagues = session.query(ChallengeLeague).all()
    exact = [l for l in leagues if (l.name or "").strip().lower() == wanted]
    partial = [l for l in leagues if wanted and wanted in (l.name or "").lower()]
    for pool in (exact, partial):
        if len(pool) == 1:
            return pool[0]
        if len(pool) > 1:
            raise AuctionError("That could be " + ", ".join(
                f"{l.name} (#{l.id})" for l in pool[:6])
                + " — type more of the name, or the #id.")
    raise AuctionError(f"No league called “{text}”.")


async def _previous_view_reply(update, session, season, prefix=""):
    text, markup = AR.previous_teams_view(session, season)
    await _reply(update, prefix + text, reply_markup=markup)


async def aprevious_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Link last season and show the franchise mappings."""
    raw = _arg_text(context)
    def work(session, season):
        prefix = ""
        if raw:
            league = _find_league(session, raw)
            A.link_previous_season(session, season, league.id)
            prefix = f"🔗 Linked to <b>{html.escape(league.name)}</b>.\n\n"
        text, markup = AR.previous_teams_view(session, season)
        return prefix + text, markup
    await _with_auction(update, work, admin=True, context=context)


async def aprevteam_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Map a renamed franchise to its previous team."""
    raw = _arg_text(context)
    def work(session, season):
        parts = [p.strip() for p in raw.split("|")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            raise AuctionError("Usage: /aprevteam <franchise> | <last season's team> (| none clears it)")
        franchise = _find_franchise(session, season, parts[0])
        team = A.set_previous_team(session, season, franchise, parts[1])
        prefix = (f"📌 <b>{html.escape(franchise.name)}</b> was <b>{html.escape(team.name)}</b> last season.\n\n"
                  if team is not None else
                  f"🧹 {html.escape(franchise.name)}'s last-season team is cleared.\n\n")
        text, markup = AR.previous_teams_view(session, season)
        return prefix + text, markup
    await _with_auction(update, work, admin=True, context=context)


async def aretmode_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aretmode classic|dynamic</code> — which retention system runs."""
    from services import retention_negotiation as RN
    user = update.effective_user
    arg = _arg_text(context).strip().lower()

    def work(session, season):
        if not arg:
            return (f"🔁 Retention is <b>{RN.mode(season)}</b>.\n"
                    f"<code>/aretmode dynamic</code> — owners negotiate, "
                    f"players decide.\n<code>/aretmode classic</code> — the "
                    f"slab ladder and an admin's offer.")
        RN.set_mode(session, season, arg, by_tg_id=user.id if user else None)
        if RN.is_dynamic(season):
            return ("🔁 Retention is now <b>dynamic</b>.\n\n"
                    + AR.retention_slots_text(season))
        return f"🔁 Retention is now <b>{html.escape(RN.mode(season))}</b>."

    await _with_auction(update, work, admin=True, context=context)


def _rating_span_arg(text):
    span = A.parse_rating_range(text)
    if span is None and (text or "").strip().lower() in ("any", "all"):
        span = (0, 999)
    if span is None:
        raise AuctionError("A range looks like 86-91, 90+ or any.")
    return span


def _slot_fields(text):
    """``range 86-91`` / ``price 20`` / ``name X`` / ``emoji 🥈`` → kwargs."""
    word, _, value = text.strip().partition(" ")
    word, value = word.lower(), value.strip()
    if not value:
        raise AuctionError("Say what to change: range 86-91, price 20, "
                           "name Premium or emoji 🥈.")
    if word in ("range", "rating", "ratings"):
        low, high = _rating_span_arg(value)
        return {"low": low, "high": high}
    if word in ("price", "floor", "start", "min"):
        return {"floor_lakh": A.parse_amount(value)}
    if word in ("name", "label"):
        return {"label": value}
    if word == "emoji":
        return {"emoji": value}
    raise AuctionError(f"“{word}” is not something a slot has — use range, "
                       f"price, name or emoji.")


async def aretslot_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Dynamic retention's slot table: list, add, edit, remove, move, preset."""
    from services import retention_negotiation as RN
    user = update.effective_user
    raw = _arg_text(context)
    by = user.id if user else None

    def work(session, season):
        verb, _, rest = raw.strip().partition(" ")
        verb = verb.lower()
        rest = rest.strip()
        if not verb or verb in ("list", "show"):
            return AR.retention_slots_text(season)
        if verb == "preset":
            RN.save_slots(session, season, RN.preset(A._as_int(rest, 3)),
                          by_tg_id=by)
        elif verb == "add":
            parts = [p.strip() for p in rest.split("|")]
            if len(parts) < 3:
                raise AuctionError("Usage: /aretslot add Name | 70-82 | 5 "
                                   "[| emoji] [| position]")
            low, high = _rating_span_arg(parts[1])
            RN.add_slot(session, season, parts[0], low, high,
                        A.parse_amount(parts[2]),
                        parts[3] if len(parts) > 3 and parts[3] else None,
                        position=(A._as_int(parts[4], None)
                                  if len(parts) > 4 and parts[4] else None),
                        by_tg_id=by)
        elif verb == "edit":
            parts = [p.strip() for p in rest.split("|")]
            if len(parts) < 2:
                raise AuctionError("Usage: /aretslot edit <slot> | range "
                                   "86-91 (or price 20, name X, emoji 🥈)")
            changes = {}
            for part in parts[1:]:
                changes.update(_slot_fields(part))
            RN.edit_slot(session, season, parts[0], by_tg_id=by, **changes)
        elif verb in ("remove", "delete", "rm"):
            if not rest:
                raise AuctionError("Usage: /aretslot remove <slot>")
            RN.remove_slot(session, season, rest, by_tg_id=by)
        elif verb == "move":
            name, _, pos = rest.rpartition(" ")
            if not name or not pos.strip().isdigit():
                raise AuctionError("Usage: /aretslot move <slot> <position>")
            RN.move_slot(session, season, name, int(pos), by_tg_id=by)
        else:
            raise AuctionError("Usage: /aretslot [add | edit | remove | move "
                               "| preset 3|2]")
        return "✅ Saved.\n\n" + AR.retention_slots_text(season)

    await _with_auction(update, work, admin=True, context=context)


def _on_off(value):
    value = (value or "").strip().lower()
    if value in ("on", "yes", "true", "1", "show"):
        return True
    if value in ("off", "no", "false", "0", "hide"):
        return False
    raise AuctionError("Say on or off.")


async def aretrule_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Dynamic retention's negotiation knobs. Bare shows them all."""
    from services import retention_negotiation as RN
    raw = _arg_text(context)

    def work(session, season):
        words = raw.split()
        if not words:
            return AR.retention_rules_text(season)
        key, args = words[0].lower(), words[1:]

        def need(n):
            if len(args) < n:
                raise AuctionError(f"/aretrule {key} needs {n} value(s) — "
                                   f"bare /aretrule shows examples.")

        if key == "reset":
            RN.reset_rules(session, season)
        elif key == "budget":
            need(1)
            RN.set_budget(session, season, A.parse_amount(args[0]))
        elif key in ("chances", "counter", "jitter", "superstar"):
            need(1)
            field = {"chances": "chances", "counter": "counter_pct",
                     "jitter": "jitter_pct",
                     "superstar": "superstar_min_rating"}[key]
            RN.update_rules(session, season, **{field: args[0]})
        elif key == "lowball":
            need(1)
            changes = {"lowball_pct": args[0]}
            if len(args) > 1:
                changes["lowball_penalty_pct"] = args[1]
            RN.update_rules(session, season, **changes)
        elif key == "loyal":
            need(1)
            changes = {"loyal_per_season_pct": args[0]}
            if len(args) > 1:
                changes["loyal_max_pct"] = args[1]
            RN.update_rules(session, season, **changes)
        elif key == "reveal":
            need(1)
            RN.update_rules(session, season, reveal_personality=_on_off(args[0]))
        elif key == "personality":
            need(2)
            name = args[0].lower().replace("-", "")
            name = {"moneyminded": "money"}.get(name, name)
            if name not in RN.PERSONALITY_ORDER:
                raise AuctionError("Personalities: " +
                                   ", ".join(RN.PERSONALITY_ORDER) + ".")
            conf = {}
            if args[1].lower() in ("on", "off"):
                conf["enabled"] = _on_off(args[1])
            else:
                conf["factor"] = args[1]
                conf["enabled"] = True
                if len(args) > 2:
                    conf["weight"] = args[2]
            RN.update_rules(session, season, personalities={name: conf})
        else:
            raise AuctionError(f"No rule called “{key}” — bare /aretrule "
                               f"lists them.")
        return "✅ Saved.\n\n" + AR.retention_rules_text(season)

    await _with_auction(update, work, admin=True, context=context)


async def aretdemand_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aretdemand 83=13-17 | 89=20-24 | 96=28-32</code> — in crore."""
    from services import retention_negotiation as RN
    raw = _arg_text(context)

    def work(session, season):
        if not raw.strip():
            return AR.retention_rules_text(season)
        RN.update_rules(session, season,
                        demand_curve=RN.parse_demand_curve(raw))
        return "✅ Demand curve saved.\n\n" + AR.retention_rules_text(season)

    await _with_auction(update, work, admin=True, context=context)


async def asetsexport_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/asetsexport [json|csv]</code> — every set, as a file."""
    import io
    from services import auction_sets_io as SIO
    chat = update.effective_chat
    if chat is None or chat.type not in GROUP_CHAT_TYPES:
        await _reply(update, GROUP_ONLY)
        return
    if not await _require_admin(update):
        return
    fmt = (_arg_text(context).strip().lower() or "json").lstrip(".")
    if fmt not in ("json", "csv"):
        await _reply(update, "⚠️ Say json or csv — /asetsexport csv")
        return
    def read(session):
        season = _season_for(session, update)
        if season is None:
            raise AuctionError("No auction is running in this chat.")
        blob = (SIO.export_sets_csv(session, season) if fmt == "csv"
                else SIO.export_sets_json(session, season))
        name = SIO.file_name(season, fmt)
        sets = len(A.list_sets(session, season))
        return blob, name, sets

    try:
        blob, name, sets = await run_session(get_session, read)
    except AuctionWorkerBusy:
        await _reply(update, BUSY_MESSAGE)
        return
    except AuctionError as exc:
        await _reply(update, f"⚠️ {html.escape(str(exc))}")
        return
    except Exception:
        logger.exception("/asetsexport failed")
        await _reply(update, "⚠️ Something went wrong. Try again.")
        return
    document = io.BytesIO(blob)
    document.name = name
    await update.effective_message.reply_document(
        document=document, filename=name,
        caption=(f"🗂 {sets} set(s). Edit it and send it back: reply to the "
                 f"file with /asetsimport (add “replace” to drop queued "
                 f"players it leaves out)."))


async def asetsimport_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Reply to a sets file with <code>/asetsimport</code> [replace]."""
    from services import auction_sets_io as SIO
    chat = update.effective_chat
    if chat is None or chat.type not in GROUP_CHAT_TYPES:
        await _reply(update, GROUP_ONLY)
        return
    if not await _require_admin(update):
        return
    message = update.effective_message
    replied = getattr(message, "reply_to_message", None)
    document = (getattr(replied, "document", None)
                or getattr(message, "document", None))
    if document is None:
        await _reply(update, "⚠️ Reply to a .json or .csv sets file with "
                             "/asetsimport — /asetsexport makes one.")
        return
    replace = _arg_text(context).strip().lower() == "replace"
    name = (getattr(document, "file_name", "") or "").lower()
    fmt = "csv" if name.endswith(".csv") else (
        "json" if name.endswith(".json") else None)
    if (getattr(document, "file_size", 0) or 0) > SIO.MAX_FILE_BYTES:
        await _reply(update, "⚠️ That file is over 5 MB.")
        return
    try:
        handle = await document.get_file()
        blob = bytes(await handle.download_as_bytearray())
    except Exception:
        logger.exception("/asetsimport: download failed")
        await _reply(update, "⚠️ Could not download that file. Try again.")
        return

    def work(session, season):
        groups = SIO.parse_sets_file(blob, fmt)
        result = SIO.import_sets(session, season, groups, replace=replace)
        return (f"📥 <b>Sets imported</b> — {len(groups)} set(s) in the file\n"
                + html.escape(SIO.summary_text(result)))

    await _with_auction(update, work, admin=True, context=context)


def _find_player(session, name, version=None):
    """A master card by name. Never guesses between two.

    Retaining the wrong card costs a franchise real money and an admin a
    release to undo, so an ambiguous name asks for more of it rather than
    picking the best match — the same call ``/pick`` makes in the draft.
    """
    from services import player_query
    wanted = (name or "").strip().lower()
    query = player_query.master_player_query(session, {"q": wanted})
    if version:
        from models import Player
        from sqlalchemy import func
        query = query.filter(func.lower(func.coalesce(Player.version, "Base")) == version.strip().lower())
    rows = player_query.ordered(query).limit(30).all()
    exact = [p for p in rows if (p.name or "").lower() == wanted]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        editions = sorted({p.version or "Base" for p in exact})
        if len(editions) > 1:
            raise AuctionError(f"There are {len(exact)} cards called “{name}” — "
                               f"choose an edition: " + ", ".join(editions)
                               + f". Use /apick Team | {name} | {editions[0]} "
                                 f"or /pick {name} | {editions[0]}.")
        raise AuctionError(
            f"There are {len(exact)} cards called “{name}”, all {editions[0]}. "
            f"Retain from the auction's setup page, where they can be told "
            f"apart.")
    if len(rows) == 1:
        return rows[0]
    if len(rows) > 1:
        raise AuctionError("That could be " +
                           ", ".join(p.name for p in rows[:5]) +
                           " — type more of the name.")
    raise AuctionError(f"No player called “{name}”" + (f" in version {version}." if version else "."))


async def aunretain_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Release a retained player back into the auction pool.

    An auction admin releases anybody's (``/aunretain <player>``). A
    franchise's owner or co-owner releases their OWN kept players — the mini
    auction's release window — by name, or bare ``/arelease`` for a list of
    buttons; that path also works in a DM, before the group is even bound. An
    admin who owns a team gets the owner's list from a bare command too.
    """
    if not await _require_admin(update):
        return
    user = update.effective_user
    name = _arg_text(context)
    admin = user is not None and await asyncio.to_thread(_is_auction_admin, user.id)
    if not admin or not name:
        handled = await _owner_release(update, name, quiet_if_not_owner=admin)
        if handled or not admin:
            return

    def work(session, season):
        if not name:
            raise AuctionError("Usage: /aunretain <player name>")
        lot = _find_lot(session, season, name)
        if (lot.acquisition or A.ACQ_AUCTION) != A.ACQ_RETAINED:
            raise AuctionError(f"{lot.name} is not retained.")
        from models import AuctionFranchise
        franchise = (session.query(AuctionFranchise)
                     .filter(AuctionFranchise.id == lot.sold_to_id).first())
        A.unretain(session, season, franchise, lot,
                   by_tg_id=user.id if user else None)
        return (f"🔓 {html.escape(lot.name)} released — back in the pool, and "
                f"{html.escape(franchise.name)} has "
                f"<b>{A.render_money(franchise.purse_remaining_lakh, season.currency_label)}</b>.")

    await _with_auction(update, work, admin=True, context=context)


# ── An owner's own release (the mini auction's release window) ────────

REL_CB = "au_rel_"


def _match_kept(kept, name):
    """The one kept player ``name`` means: exact, then a whole word, then a
    substring. Several matches are refused with their names."""
    want = " ".join((name or "").lower().split())
    exact = [lot for lot in kept if (lot.name or "").lower() == want]
    if exact:
        return exact[0]
    words = [lot for lot in kept if want in (lot.name or "").lower().split()]
    pool = words or [lot for lot in kept if want in (lot.name or "").lower()]
    if len(pool) == 1:
        return pool[0]
    if not pool:
        raise AuctionError(f"“{name}” is not one of your kept players.")
    raise AuctionError("Which one? " + ", ".join(lot.name for lot in pool[:8]))


def release_picker(session, season, franchise, note=None):
    """The franchise's kept players as buttons — tap one to release him."""
    kept = A.releasable_squad(session, season, franchise)
    paused = season.status == A.STATUS_PAUSED and season.published_at is None
    can_release = A.retention_open(season) or paused
    if paused:
        kept = [lot for lot in kept if lot.acquisition == A.ACQ_RETAINED]
    symbol = season.currency_label
    left = A.retention_seconds_left(season)
    lines = [f"🔁 <b>{html.escape(franchise.name)}</b> — retained players and squad rights",
             f"Purse: <b>{A.render_money(franchise.purse_remaining_lakh, symbol)}</b>"]
    if note:
        lines.insert(0, note)
    if season.status == A.STATUS_LIVE:
        lines.append("⏸ Ask an admin to /apause before releasing a retained player.")
    elif paused:
        lines.append("⏸ Auction paused. Releases refund the contract; RTM cards stay unchanged.")
    elif not can_release:
        lines.append("🔒 The release window is closed.")
    elif left is not None:
        hours = max(0, int(left // 3600))
        lines.append(f"⏰ Window closes in {hours}h {max(0, int(left % 3600) // 60)}m.")
    lines.append("Tap a player to release him into the auction — his price "
                 "comes back to your purse." if kept and can_release
                 else ("Nobody kept." if not kept else ""))
    if any(lot.acquisition == A.ACQ_TRADE_RIGHTS for lot in kept):
        lines.append("Unretained squad rights have no retention charge to refund.")
    rows = []
    if can_release:
        for lot in kept[:40]:
            rows.append([InlineKeyboardButton(
                f"🔓 {lot.name} · {A.render_money(lot.sold_price_lakh, symbol)}",
                callback_data=f"{REL_CB}p_{lot.id}")])
    return "\n".join(line for line in lines if line), (
        InlineKeyboardMarkup(rows) if rows else None)


async def _owner_release(update, name, *, quiet_if_not_owner=False):
    """``/arelease`` for an owner. Returns True when it answered."""
    user = update.effective_user
    if user is None:
        return False
    def transact():
        session = get_session()
        try:
            season = _read_season(session, update)
            if season is None:
                return (None, None) if quiet_if_not_owner else (_no_auction(update), None)
            franchise = A.franchise_for_actor(session, season.id, user.id)
            if franchise is None:
                if quiet_if_not_owner:
                    return None, None
                return ("⛔ Only a franchise's owner or a co-owner can release "
                        "its players (or an auction admin)."), None
            if not name:
                result = release_picker(session, season, franchise)
            else:
                lot = _match_kept(A.releasable_squad(session, season, franchise), name)
                A.release_by_owner(session, season, lot, user.id)
                session.flush()
                session.refresh(franchise)
                result = (f"🔓 {html.escape(lot.name)} released — back in "
                          f"the auction, and {html.escape(franchise.name)} "
                          f"has <b>{A.render_money(franchise.purse_remaining_lakh, season.currency_label)}</b>.", None)
            session.commit()
            return result
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()

    try:
        text, markup = await run_db(transact)
        if text is None:
            return False
        await _reply(update, text, reply_markup=markup)
        return True
    except AuctionWorkerBusy:
        await _reply(update, BUSY_MESSAGE)
        return True
    except AuctionError as exc:
        await _reply(update, f"⚠️ {html.escape(str(exc))}")
        return True
    except Exception:
        logger.exception("/arelease (owner) failed")
        await _reply(update, "⚠️ Something went wrong. Try again.")
        return True


async def release_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``au_rel_p_<lot>`` asks, ``au_rel_y_<lot>`` releases, ``au_rel_n_<lot>``
    keeps. Authorised on every press: the presser must own or co-own the
    franchise that kept the player, and the window must still be open."""
    if not await _require_admin(update):
        return
    from models import AuctionFranchise, AuctionLot, AuctionSeason
    query = update.callback_query
    if query is None:
        return
    user = update.effective_user
    try:
        step, lot_id = (query.data or "")[len(REL_CB):].split("_", 1)
        lot_id = int(lot_id)
    except (ValueError, AttributeError):
        await query.answer("That button is from an older list.", show_alert=True)
        return
    if step not in ("p", "y", "n"):
        await query.answer("That button is from an older list.", show_alert=True)
        return

    def transact():
        session = get_session()
        try:
            return prepare(session)
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()

    def prepare(session):
        lot = session.query(AuctionLot).filter(AuctionLot.id == lot_id).first()
        season = (session.query(AuctionSeason)
                  .filter(AuctionSeason.id == lot.season_id).first()
                  if lot is not None else None)
        franchise = (session.query(AuctionFranchise)
                     .filter(AuctionFranchise.id == lot.sold_to_id).first()
                     if lot is not None and lot.sold_to_id else None)
        if lot is None or season is None or franchise is None:
            raise AuctionError("That player is no longer kept.")
        if not A.may_bid_for(franchise, user.id if user else None):
            raise AuctionError(f"Only {franchise.name}'s owner or a co-owner can release its players.")
        symbol = season.currency_label
        if step == "p":
            markup = InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ Release", callback_data=f"{REL_CB}y_{lot.id}"),
                InlineKeyboardButton("✖ Keep", callback_data=f"{REL_CB}n_{lot.id}")]])
            return (None, f"🔓 Release <b>{html.escape(lot.name)}</b> into the auction? "
                f"{A.render_money(lot.sold_price_lakh, symbol)} comes back to "
                f"{html.escape(franchise.name)}'s purse.", markup)
        note = None
        if step == "y":
            A.release_by_owner(session, season, lot, user.id)
            session.flush()
            session.refresh(franchise)
            note = f"🔓 {html.escape(lot.name)} released."
            answer = f"{lot.name} released."
        else:
            answer = "Kept."
        text, markup = release_picker(session, season, franchise, note=note)
        session.commit()
        return answer, text, markup

    try:
        answer, text, markup = await run_db(transact)
    except AuctionWorkerBusy:
        await query.answer(BUSY_MESSAGE, show_alert=True)
        return
    except AuctionError as exc:
        await query.answer(str(exc)[:190], show_alert=True)
        return
    except Exception:
        logger.exception("auction release button failed")
        await query.answer("That did not land — try again.", show_alert=True)
        return
    try:
        await query.answer(answer)
    except Exception:
        logger.debug("auction release acknowledgement failed", exc_info=True)
    try:
        await query.edit_message_text(text, parse_mode="HTML", reply_markup=markup,
                                      disable_web_page_preview=True)
    except Exception:
        # The release was committed; a failed edit must never invite a retry.
        logger.warning("could not refresh the release list", exc_info=True)


async def aretlock_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Read status, or let an admin lock/unlock all teams or one team.

    The readout matters more than the switch, and to more people. The deadline
    is enforced lazily — nothing sweeps while an auction is in setup — so a
    window nobody can see only ever announces itself by refusing somebody; and
    what the rest of the room kept is what every franchise is about to bid
    against. So the readout is open, and only the switch takes an admin.
    """
    user = update.effective_user
    raw = _arg_text(context).strip()
    if not raw:
        await _view(update, context,
                    lambda s, season: AR.retention_view(s, season))
        return

    def work(session, season):
        parts = raw.split(None, 1)
        action = parts[0].lower()
        if action not in ("on", "close", "lock", "off", "open", "unlock"):
            raise AuctionError("Usage: /aretlock on|off [all or team name]")
        target = parts[1].strip().lstrip("|").strip() if len(parts) > 1 else "all"
        if not target:
            raise AuctionError("Usage: /aretlock on|off [all or team name]")
        franchise = None if target.lower() == "all" else _find_franchise(session, season, target)
        locked = action in ("on", "close", "lock")
        A.set_retention_lock(session, season, locked, franchise,
                             by_tg_id=user.id if user else None)
        if franchise is None:
            return "🔒 Retention is closed." if locked else "🔓 Retention reopened for all teams."
        return f"{'🔒' if locked else '🔓'} Retention {'locked' if locked else 'reopened'} for {html.escape(franchise.name)}."

    await _with_auction(update, work, admin=True, context=context)


async def aretained_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/aretained — every franchise's retained players, open to anyone.

    One tap-to-expand list per team, with its retention count and the Right
    To Match cards its unused spots became.
    """
    await _view(update, context,
                lambda s, season: AR.retained_view(s, season))


async def aratingrule_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """The squad rating rule: "at least N players rated X or lower".

    <code>/aratingrule 83 4</code> — every squad must end with at least 4
    players rated 83 or lower. <code>/aratingrule off 83</code> removes that
    rule, <code>/aratingrule clear</code> removes them all, and a bare
    <code>/aratingrule</code> lists what stands. Several rules may stand at
    once (e.g. ≤83 ×4 and ≤80 ×2); each is enforced on its own.
    """
    from services import rating_rules as RR
    args = list(context.args or [])

    def work(session, season):
        try:
            action, cap, need = RR.parse_command(args)
        except ValueError as exc:
            raise AuctionError(
                f"{exc}\nUsage: /aratingrule <max rating> <min players> · "
                f"/aratingrule off <max rating> · /aratingrule clear")
        rules = A.rating_rules(season)
        if action != "list":
            rules = A.set_rating_rules(
                session, season, RR.apply_command(rules, action, cap, need))
        if not rules:
            return ("⭐ <b>Rating rule</b> — none set.\n"
                    "Add one with <code>/aratingrule 83 4</code> — every squad "
                    "must end with at least 4 players rated 83 or lower.")
        lines = ["⭐ <b>Rating rule</b>"]
        lines += [f"· {html.escape(RR.describe(rule))}" for rule in rules]
        lines.append("")
        for franchise in A.franchises(session, season.id):
            progress = A.rating_progress_line(session, season, franchise)
            lines.append(f"<b>{html.escape(franchise.name)}</b> — "
                         f"{html.escape(progress)}")
        lines.append("")
        lines.append("<i>A bid is refused once a squad could no longer reach "
                     "a rule with the slots it has left.</i>")
        return "\n".join(lines)

    await _with_auction(update, work, admin=True, context=context)


def _retention_preview_html(data, season):
    money = lambda value: A.render_money(value, season.currency_label)
    lines = [f"🔒 <b>{html.escape(data['name'])} — retention preview</b>"]
    lines += [f"• {html.escape(p['name'])} ({p['rating']}) — {money(p['price_lakh'])}" for p in data['players']]
    if not data['players']:
        lines.append("No retained players — enter the auction without retentions. Retention minimums do not apply.")
    lines += [f"Range {r['min_rating']}-{r['max_rating']}: {r['count']} kept (min {r['min_count']}, max {r['max_count']})" for r in data['ranges']]
    lines += [f"Overall: {len(data['players'])} retained · max {int(season.max_retentions or 0)} · min {int(season.min_retentions or 0)} if retaining players.",
              f"Retention spend: <b>{money(data['spent_lakh'])}</b>",
              f"Remaining purse: <b>{money(data['purse_lakh'])}</b>",
              "Retention is already final." if data['finalized'] else "Confirm below to make these retentions final."]
    return "\n".join(lines)


async def retainlock_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _require_admin(update):
        return
    from services import auction_preseason as P
    user = update.effective_user
    if update.effective_chat is None or update.effective_chat.type not in GROUP_CHAT_TYPES:
        await _reply(update, GROUP_ONLY)
        return
    session = get_session()
    try:
        season = _season_for(session, update)
        if season is None:
            raise AuctionError(NO_AUCTION)
        franchise = A.retention_franchise_for_actor(session, season, user.id) if user else None
        if franchise is None:
            raise AuctionError("Only a team owner or co-owner can preview and finalize retention.")
        data = P.retention_preview(session, season, franchise)
        markup = None if data['finalized'] else InlineKeyboardMarkup([[InlineKeyboardButton(
            "Make retention final" if data['players'] else "Enter auction without retentions", callback_data=f"au_rfinal_{season.id}_{franchise.id}_{data['token']}")]])
        await _reply(update, _retention_preview_html(data, season), reply_markup=markup)
    except AuctionError as exc:
        await _reply(update, f"⚠️ {html.escape(str(exc))}")
    finally:
        session.close()


async def retention_final_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _require_admin(update):
        return
    from services import auction_preseason as P
    from models import AuctionFranchise
    query = update.callback_query
    if query is None:
        return
    session = get_session()
    try:
        _, _, sid, fid, token = query.data.split('_')
        season = _season_for(session, update)
        if season is None or season.id != int(sid):
            raise AuctionError("That preview belongs to a different auction.")
        franchise = session.query(AuctionFranchise).filter_by(id=int(fid), season_id=season.id).first()
        user = update.effective_user
        A.require_retention_owner(session, season, franchise, user.id if user else None)
        P.confirm_retention(session, season, franchise, token, by_tg_id=user.id)
        message = f"🔒 {html.escape(franchise.name)}: retention is final."
        session.commit()
    except (AuctionError, ValueError) as exc:
        session.rollback()
        await query.answer(str(exc)[:190], show_alert=True)
        return
    finally:
        session.close()
    await query.answer("Retention finalized")
    await query.edit_message_text(message, parse_mode="HTML", reply_markup=None)


async def aready_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from services import auction_preseason as P
    def work(session, season):
        data = P.readiness(session, season)
        lines = ["📋 <b>Retention and draft readiness</b>"]
        for team in data['teams']:
            state = f"New team · {team['picks_left']} picks left" if team['new'] else ("Final" if team['final'] else "Pending")
            lines.append(f"<b>{html.escape(team['name'])}</b> — {state} · retained {team['retained']} · spent {A.render_money(team['spent_lakh'], season.currency_label)} · purse {A.render_money(team['purse_lakh'], season.currency_label)}")
            lines += [f"  {r['min_rating']}-{r['max_rating']}: {r['count']} / max {r['max_count']} (min {r['min_count']})" for r in team['ranges']]
        lines.append("Next draft turn: " + html.escape(data['next_team'] or 'Waiting for retention / no picks remain'))
        if data['timer_seconds']:
            left = 'paused' if data['timer_paused'] else f"{data['seconds_left']}s left" if data['seconds_left'] is not None else 'waiting'
            lines.append(f"Clock: {left} · timeout: {data['timeout_action']}")
        return "\n".join(lines)
    await _with_auction(update, work, context=context)


async def apickclock_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from services import auction_preseason as P
    raw = _arg_text(context).strip().lower()
    def work(session, season):
        if raw in ('off', 'pause', 'resume'):
            P.set_clock(session, season, operation=raw)
        elif raw:
            parts = [x.strip() for x in raw.split('|')]
            P.set_clock(session, season, seconds=parts[0], action=parts[1] if len(parts)>1 else 'pause')
        data = P.readiness(session, season)
        return f"⏱ Draft clock: {data['timer_seconds']} seconds · timeout {data['timeout_action']} · {'paused' if data['timer_paused'] else 'running / waiting for retention'}.\nUse /apickclock 60 | pause, skip or shortlist; /apickclock pause, resume or off."
    await _with_auction(update, work, admin=True, context=context)


async def ashortlist_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from services import auction_preseason as P
    user = update.effective_user
    raw = _arg_text(context).strip()
    if raw and not await _require_admin(update):
        return
    def work(session, season):
        team = A.franchise_for_actor(session, season.id, user.id) if user else None
        if team is None:
            raise AuctionError("Only a team owner or co-owner can manage its shortlist.")
        if raw:
            action, _, name = raw.partition(' ')
            player = _find_player(session, name) if name else None
            P.edit_shortlist(session, season, team, action.lower(), player)
        rows = P.shortlist(session, season, team)
        return f"📝 <b>{html.escape(team.name)} shortlist</b> (priority order)\n" + ("\n".join(
            f"{i}. {html.escape(r['name'])} — " + (A.render_money(r['price_lakh'], season.currency_label) if r['eligible'] else 'currently unavailable')
            for i,r in enumerate(rows,1)) or 'Empty.') + "\n/ashortlist add Player · remove Player · clear\nOnly eligible shortlisted players can be picked automatically."
    await _with_auction(update, work, context=context)


async def aeligible_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from services import auction_preseason as P
    raw = _arg_text(context)
    user = update.effective_user
    def work(session, season):
        parts = [x.strip() for x in raw.split('|')]
        parts += [''] * (6-len(parts))
        team = (_find_franchise(session, season, parts[0]) if parts[0] else
                A.franchise_for_actor(session, season.id, user.id) if user else None)
        team = team or A.pick_turn(session, season)
        if team is None:
            raise AuctionError("Choose a drafting team: /aeligible Team | 91-96 | Bowler | India | 10 | 1")
        data = P.eligible_players(session, season, team, rating=parts[1], role=parts[2], country=parts[3],
                                  max_cost_lakh=A.parse_amount(parts[4]) if parts[4] else None,
                                  page=parts[5] or 1, limit=20)
        return f"🔎 <b>{html.escape(team.name)} — eligible draft players</b> (page {data['page']}/{data['pages']}, {data['total']} found)\n" + ("\n".join(
            f"{html.escape(p['name'])} · {p['rating']} · {html.escape(p['role'])} · {html.escape(p['country'])} · {A.render_money(p['price_lakh'], season.currency_label)}"
            for p in data['players']) or 'No eligible players match.') + "\n/aeligible Team | range | role | country | max cost (Cr) | page"
    await _with_auction(update, work, context=context)


async def aranges_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = (getattr(update.effective_message, "text", "") or "").split(maxsplit=1)
    command = message[0].split('@')[0].lower() if message else ''
    draft = command == "/apickranges"
    raw = message[1] if len(message) > 1 else _arg_text(context)
    def work(session, season):
        if raw:
            rows = A.parse_range_text(raw)
            A.set_range_rules(session, season, rows, draft=draft)
        rows = A.range_rules(season, draft=draft)
        heading = "Draft ranges" if draft else f"Retention ranges — overall min {int(season.min_retentions or 0)}, max {A.range_retention_maximum(season)}; zero retentions allowed"
        return heading + ":\n" + ("\n".join(
            f"{r['min_rating']}-{r['max_rating']}: min {r['min_count']}, max {r['max_count']}, "
            + A.render_money(r['price_lakh'], season.currency_label) + " each" for r in rows)
            or "Use: 94-96, 0, 2, 17; 90-93, 0, 3, 10")
    await _with_auction(update, work, admin=True, context=context)


async def aretlimits_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    import re
    raw = _arg_text(context)
    def work(session, season):
        if raw:
            fields = [value for value in re.split(r'[\s,|]+', raw.strip()) if value]
            if len(fields) != 2:
                raise AuctionError("Usage: /aretlimits <minimum> <maximum>, e.g. /aretlimits 1 5. Use auto for maximum to follow range totals.")
            A.set_range_retention_limits(session, season, fields[0], fields[1])
        return (f"Total range retention limits: min <b>{int(season.min_retentions or 0)}</b>, "
                f"max <b>{A.range_retention_maximum(season)}</b>.\n"
                "Minimums apply if retaining players. Keeping zero remains allowed.\n"
                "Use /aretlimits 1 5 or /aretlimits 0 auto.")
    await _with_auction(update, work, admin=True, context=context)


async def apickorder_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = _arg_text(context)
    def work(session, season):
        if raw:
            teams = [_find_franchise(session, season, name.strip()) for name in raw.split("|")]
            A.set_draft_order(session, season, [f.id for f in teams])
        return "Draft seats (snake order): " + " → ".join(html.escape(f.name) for f in A.pick_order(session, season))
    await _with_auction(update, work, admin=True, context=context)


async def auction_pick_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await _require_admin(update):
        return
    user = update.effective_user
    raw = _arg_text(context)
    def work(session, season):
        A._pick_window(session, season)
        franchise = A.franchise_for_actor(session, season.id, user.id) if user else None
        if franchise is None:
            raise AuctionError("Only a team owner or co-owner can draft for its team.")
        if not raw:
            raise AuctionError("Usage: /pick <player name> | [version]")
        parts = [part.strip() for part in raw.split('|')]
        if len(parts) > 2 or not all(parts):
            raise AuctionError("Usage: /pick <player name> | [version]")
        player = _find_player(session, parts[0], parts[1] if len(parts) == 2 else None)
        lot = A.draft_pick(session, season, franchise, player, by_tg_id=user.id)
        following = A.pick_turn(session, season)
        text = f"🆕 {html.escape(franchise.name)} draft {html.escape(lot.name)} for " + A.render_money(lot.sold_price_lakh, season.currency_label)
        return text + (f"\nNext: {html.escape(following.name)}" if following else "\nAll draft picks are complete.")
    await _with_auction(update, work, context=context)


async def apick_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/apick Gujarat | Hardik Pandya | 15</code> — the price is optional.

    An expansion side taking a player before the auction opens. Left off, the
    price is the retention ladder's rung for that side's next pick, which is
    the number an admin almost always wants and the one the reply prints back.
    """
    user = update.effective_user
    raw = _arg_text(context)

    def work(session, season):
        A._pick_window(session, season)
        parts = [p.strip() for p in raw.split("|")]
        if not 2 <= len(parts) <= 4 or not all(parts[:2]):
            turn = A.pick_turn(session, season)
            whose = (f"\nIt is <b>{html.escape(turn.name)}</b>'s pick."
                     if turn is not None else "")
            raise AuctionError(
                "Usage: /apick <franchise> | <player> | [version] | [price]\n"
                "The price is optional — leave it off and the retention "
                "ladder decides." + whose)
        franchise = _find_franchise(session, season, parts[0])
        version, price = None, None
        if len(parts) == 4:
            if not parts[2]:
                raise AuctionError("Name the version: /apick Team | Player | Version | [price]")
            version = parts[2]
            price = A.parse_amount(parts[3]) if parts[3] else None
        elif len(parts) == 3 and parts[2]:
            try:
                price = A.parse_amount(parts[2])
            except AuctionError:
                version = parts[2]
        player = _find_player(session, parts[1], version)
        lot = A.draft_pick(session, season, franchise, player, price,
                           by_tg_id=user.id if user else None)
        used = int(franchise.draft_picks_used or 0)
        following = A.pick_turn(session, season)
        nxt = (f"\n➡️ Next: <b>{html.escape(following.name)}</b>."
               if following is not None
               else "\n✅ That is every pick used — the auction can open.")
        return (f"🆕 <b>{html.escape(franchise.name)}</b> draft "
                f"{html.escape(lot.name)} for "
                f"<b>{A.render_money(lot.sold_price_lakh, season.currency_label)}</b> "
                f"({used}/{int(franchise.draft_picks_total or 0)}).\n"
                f"💰 {A.render_money(franchise.purse_remaining_lakh, season.currency_label)} "
                f"left to bid with." + nxt)

    await _with_auction(update, work, admin=True, context=context)


async def apicks_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/apicks</code> — the running order, whose turn, and what is taken.

    Open to the room. It is the *new* side that needs the order — their turn
    is the one coming up — and an auction where only the admin can see whose
    pick it is makes everybody else ask.
    """
    await _view(update, context, lambda s, season: AR.picks_view(s, season))


async def apickset_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/apickset 3</code> — picks for every new side.

    <code>/apickset Gujarat | 2</code> gives one side its own number, never
    below what it has already used.
    """
    raw = _arg_text(context).strip()

    def work(session, season):
        if not raw:
            raise AuctionError(
                "Usage: /apickset <n>, or /apickset <franchise> | <n>")
        if "|" in raw:
            name, _, count = raw.partition("|")
            franchise = _find_franchise(session, season, name.strip())
            A.set_franchise_picks(session, season, franchise, count.strip())
            return (f"🆕 {html.escape(franchise.name)} now holds "
                    f"<b>{A.picks_left(franchise)}</b> picks of "
                    f"{int(franchise.draft_picks_total or 0)}.")
        dealt = A.set_expansion_picks(session, season, raw)
        if not dealt:
            return ("🆕 Saved, but nobody is new this season so nobody got "
                    "picks.\n<i>A side is 'new' when last season's league "
                    "records nobody as theirs — check the auction follows "
                    "the right league.</i>")
        return (f"🆕 <b>{season.expansion_picks}</b> picks each to: "
                + ", ".join(html.escape(f.name) for f in dealt)
                + ".\nSee the order with <code>/apicks</code>.")

    await _with_auction(update, work, admin=True, context=context)


async def apickskip_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/apickskip</code> — burn the current turn without signing anyone."""
    user = update.effective_user
    raw = _arg_text(context).strip()

    def work(session, season):
        franchise = (_find_franchise(session, season, raw) if raw
                     else A.pick_turn(session, season))
        if franchise is None:
            raise AuctionError("There is no pick waiting to be made.")
        A.skip_pick(session, season, franchise,
                    by_tg_id=user.id if user else None)
        following = A.pick_turn(session, season)
        return (f"⏭ {html.escape(franchise.name)} pass."
                + (f"\n➡️ Next: <b>{html.escape(following.name)}</b>."
                   if following is not None
                   else "\n✅ That is every pick used."))

    await _with_auction(update, work, admin=True, context=context)


async def apickundo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/apickundo Hardik Pandya</code> — money and the pick both back."""
    user = update.effective_user
    raw = _arg_text(context).strip()

    def work(session, season):
        if not raw:
            raise AuctionError("Usage: /apickundo <player>")
        lot = _find_lot(session, season, raw)
        A.undo_pick(session, season, lot,
                    by_tg_id=user.id if user else None)
        return (f"↩️ The expansion pick on {html.escape(lot.name)} is undone — "
                f"the money and the pick are both back, and he is in the pool "
                f"again.")

    await _with_auction(update, work, admin=True, context=context)


async def aclone_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aclone Season 3</code> — start the next season from this one.

    Every rule and every franchise, owners included, carried over. Deliberately
    does <b>not</b> bind the new auction to this group: the old season's pinned
    board is still here, and stealing the group out from under it would leave
    that board answering for an auction nobody is running. /abind when the
    current one is finished.
    """
    user = update.effective_user
    raw = _arg_text(context).strip()

    def work(session, season):
        if not raw:
            raise AuctionError("Usage: /aclone <name>, e.g. /aclone Season 3")
        fresh = A.clone_season(session, season, raw,
                               by_tg_id=user.id if user else None)
        field = A.franchises(session, fresh.id)
        lines = [f"🌱 <b>{html.escape(fresh.name)}</b> starts from "
                 f"<b>{html.escape(season.name)}</b> — {len(field)} franchises "
                 f"and every rule carried over."]
        if fresh.previous_league_id:
            lines.append("It follows last season's published league, so "
                         "retention and Right To Match already know who held "
                         "whom.")
        else:
            lines.append(f"⚠️ {html.escape(season.name)} was never published, "
                         f"so there is no record of last season's squads yet. "
                         f"Publish it, then link the league on the new "
                         f"auction's setup page.")
        lines.append("")
        lines.append("Next: build the pool, then <code>/abind</code> in this "
                     "group once this auction is done.")
        return "\n".join(lines)

    await _with_auction(update, work, admin=True, context=context)


async def aaccel_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aaccel</code> — every unsold player back into the queue at once.

    With no arguments it reads out who would come back, because "re-list 43
    players" is not a thing to do from muscle memory at the end of a long
    auction. <code>/aaccel go</code> does it.
    """
    user = update.effective_user
    arg = _arg_text(context).strip().lower()

    def work(session, season):
        rows = A.unsold(session, season.id)
        if not rows:
            return "⚡ Nothing went unsold — there is nothing to re-list."
        if arg not in ("go", "yes", "confirm", "do"):
            symbol = season.currency_label
            names = "\n".join(
                f"   • {html.escape(lot.name)} · {lot.rating} · "
                f"{A.render_money(lot.base_price_lakh, symbol)}"
                for lot in rows[:15])
            more = (f"\n   …and {len(rows) - 15} more" if len(rows) > 15 else "")
            return (f"⚡ <b>Accelerated round</b> — {len(rows)} unsold "
                    f"{'player' if len(rows) == 1 else 'players'} would go back "
                    f"into the pool at the same base price:\n{names}{more}\n\n"
                    f"Confirm with <code>/aaccel go</code>.")
        back = A.relist_all(session, season,
                            by_tg_id=user.id if user else None)
        return (f"⚡ {len(back)} "
                f"{'player is' if len(back) == 1 else 'players are'} back in "
                f"the pool.")

    await _with_auction(update, work, admin=True, context=context)


async def afinish_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/afinish</code> (<code>/aend</code>, <code>/askip</code>) — end
    the auction now, simulating the rest.

    Bare, it reads out what would happen: a whole auction's worth of lots is
    not a thing to end from muscle memory. <code>/afinish go</code> runs it —
    every remaining lot through a simulated bidding war inside every rule,
    short squads topped up, the auction completed — and the room then watches
    it play out one lot per message. <code>/afinish go quick</code> puts five
    lots in a message.

    While the playback is still running the same command steers it:
    <code>/afinish quick</code> regroups the lots not yet shown five to a
    message, <code>/afinish slow</code> goes back to one per message,
    <code>/afinish mute</code> skips straight to the final summary, and a bare
    <code>/afinish</code> says how much is left. The results themselves are
    already final — only the telling changes.
    """
    from services import auction_scheduler as SCH
    from services import auction_simulator as S

    user = update.effective_user
    args = [a.lower() for a in (context.args or [])]
    quick = "quick" in args or "fast" in args
    slow = "slow" in args
    go = quick or bool({"go", "yes", "confirm", "do"} & set(args))

    def minutes(seconds):
        return f"~{max(1, round(seconds / 60))} min"

    def work(session, season):
        symbol = season.currency_label
        if "mute" in args or "stop" in args:
            skipped = S.mute_playback(session, season)
            return (f"🔇 Skipped {skipped} playback "
                    f"{'message' if skipped == 1 else 'messages'} — the final "
                    f"summary is next.")
        if S.playback_pending(session, season):
            # A simulation is already decided and being told: steer the
            # telling rather than trying to run a second one.
            if quick or slow:
                changed, left = S.set_playback_speed(session, season, quick)
                status = S.playback_status(session, season)
                if not changed:
                    return (f"⏩ The playback is already "
                            f"{'quick' if quick else 'as slow as it goes'} — "
                            f"{left} messages left "
                            f"({minutes(status['est_seconds'])}).")
                return (f"{'⏩ Switched to quick' if quick else '🐢 Switched to slow'}"
                        f" — {left} messages left "
                        f"({minutes(status['est_seconds'])}).")
            status = S.playback_status(session, season)
            head = ("⏩ A simulated finish is already playing"
                    if go else "⏩ <b>Simulated finish — playing back</b>")
            return (f"{head}: {status['left']} messages left, "
                    f"{status['mode']} mode "
                    f"({minutes(status['est_seconds'])}).\n"
                    f"<code>/afinish quick</code> five lots a message · "
                    f"<code>/afinish slow</code> one lot a message · "
                    f"<code>/afinish mute</code> straight to the summary.")
        if slow:
            raise AuctionError("Nothing is playing back. Use /afinish go to "
                               "simulate the rest of the auction.")
        if not go:
            info = S.preview(session, season)
            rows = []
            for team in info["teams"]:
                need = (f"needs {team['short']}" if team["short"]
                        else "minimum met")
                rows.append(f"   • <b>{html.escape(team['name'])}</b> — "
                            f"{team['size']}/{season.min_squad_size} ({need}) · "
                            f"{A.render_money(team['purse'], symbol)} · max bid "
                            f"{A.render_money(team['max_bid'], symbol)}")
            rules = [f"👥 Squads {season.min_squad_size}–{season.max_squad_size}"
                     f" · ✈️ max {season.max_overseas} overseas"]
            if A.role_rule_line(season):
                rules.append(f"🎭 {html.escape(A.role_rule_line(season))}")
            if A.rating_rule_line(season):
                rules.append(f"⭐ {html.escape(A.rating_rule_line(season))}")
            return (f"⏩ <b>Finish the auction now?</b>\n"
                    f"{info['remaining']} lots left"
                    + (f" and {info['unsold']} unsold" if info["unsold"] else "")
                    + " would be <b>simulated</b>: every team bids by its needs "
                      "and purse, inside every rule —\n"
                    + "\n".join(rules) + "\n\n" + "\n".join(rows) + "\n\n"
                    f"Squads still short at the end get unsold players free, "
                    f"then the auction completes. Playback takes about "
                    f"{max(1, round(info['est_seconds'] / 60))} min "
                    f"(~{max(1, round(info['est_seconds_quick'] / 60))} min "
                    f"quick).\n\n"
                    f"⚠️ This cannot be undone except by /arestart.\n"
                    f"Confirm with <code>/afinish go</code> "
                    f"(or <code>/afinish go quick</code>).")
        summary = S.simulate_finish(session, season,
                                    by_tg_id=user.id if user else None,
                                    quick=quick)
        SCH.cancel_countdown(season.id)
        sold = summary["sold"] + summary["accel_sold"] + summary["rtm"]
        return (f"⏩ Simulating the rest of the auction — {sold} players "
                f"signed{', ' + str(summary['autofilled']) + ' free' if summary['autofilled'] else ''}. "
                f"Watch the room; <code>/afinish quick</code> speeds it up, "
                f"<code>/afinish mute</code> skips to the end.")

    await _with_auction(update, work, admin=True, context=context)


async def artmset_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """The Right To Match rules: read them, or set them in one line.

    The card count is automatic: <b>RTM = retention spots − retentions
    used</b>, per franchise. <code>/artmset on</code> turns it on (30s
    window, no premium); <code>/artmset on 45 2</code> adds a 45s window and
    a ₹2 Cr premium on top of the final bid. <code>/artmset 2</code> still
    works — the number is the flat count used only when retention is off.
    <code>/artmset off</code> turns it off without touching the numbers.
    """
    args = list(context.args or [])

    def work(session, season):
        symbol = season.currency_label
        if args and args[0].lower() in ("off", "no", "none"):
            A.set_rtm_rules(session, season, enabled=False)
            return "🪪 Right To Match is off."
        if args:
            if len(args) > 3:
                raise AuctionError("Usage: /artmset on [seconds] [premium], "
                                   "e.g. /artmset on 30")
            per_team = None
            if args[0].lower() not in ("on", "yes", "auto"):
                per_team = args[0]
            seconds = args[1] if len(args) > 1 else None
            # The premium is money, so it is read the way every other amount
            # in this feature is: "2" means two crore, not two lakh.
            extra = A.parse_amount(args[2]) if len(args) > 2 else None
            A.set_rtm_rules(session, season, enabled=True, per_team=per_team,
                            window_seconds=seconds, extra_lakh=extra)

        if not A.rtm_configured(season):
            return ("🪪 Right To Match is <b>off</b>.\n"
                    "Turn it on with <code>/artmset on</code> — each "
                    "franchise gets its unused retention spots as cards.")
        spots = int(season.max_retentions or 0)
        if spots > 0:
            rule = (f"Automatic: <b>{spots} retention spots − retained</b> "
                    f"= cards per franchise")
        else:
            rule = (f"Retention is off, so a flat {season.rtm_per_team} "
                    f"card(s) each")
        lines = ["🪪 <b>Right To Match</b> — on",
                 rule,
                 f"⏱ {season.rtm_window_seconds}s to answer each question"
                 + (f" · premium {A.render_money(season.rtm_extra_lakh, symbol)}"
                    if season.rtm_extra_lakh else "")]
        lines.append("")
        for franchise in A.franchises(session, season.id):
            lines.append(f"<b>{html.escape(franchise.name)}</b> — "
                         f"{A.rtm_card_line(season, franchise)}")
        lines.append("")
        lines.append("<i>Override one franchise with "
                     "<code>/artmcards &lt;franchise&gt; &lt;n&gt;</code> "
                     "once the auction is live.</i>")
        return "\n".join(lines)

    await _with_auction(update, work, admin=True, context=context)


async def artmcards_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/artmcards Mumbai 3</code> — one franchise's own card count."""
    args = list(context.args or [])

    def work(session, season):
        if len(args) < 2:
            raise AuctionError("Usage: /artmcards <franchise> <cards>, "
                               "e.g. /artmcards Mumbai 2")
        franchise = _find_franchise(session, season, " ".join(args[:-1]))
        A.set_rtm_cards(session, season, franchise, args[-1])
        return (f"🪪 {html.escape(franchise.name)} now holds "
                f"<b>{A.rtm_cards_left(franchise)}</b> Right To Match of "
                f"{int(franchise.rtm_cards_total or 0)}.")

    await _with_auction(update, work, admin=True, context=context)


async def artmforce_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Answer the open RTM window on the franchise's behalf.

    For the owner whose phone died mid-window. It is the same three
    transitions the franchise itself would drive, so the announcement, the
    card and the ledger all read exactly as they would have — the audit log
    is where it shows that an admin did it.
    """
    user = update.effective_user
    raw = _arg_text(context).strip().lower()

    def work(session, season):
        lot = A.current_lot(session, season)
        if lot is None or lot.status != A.LOT_RTM_OFFERED:
            raise AuctionError("There is no Right To Match open right now.")
        by = user.id if user else None
        if lot.rtm_stage == A.RTM_FINAL_OFFER:
            if raw and raw not in ("stand", "no", "n"):
                raise AuctionError("At the final offer the only thing to "
                                   "force is standing pat: /artmforce stand. "
                                   "A raise has to be a real bid.")
            A.rtm_to_decision(session, season, lot)
            return "🪪 The final-offer window is closed — over to the holder."
        if raw in ("yes", "y", "use", "match"):
            wants = True
        elif raw in ("no", "n", "pass", "decline"):
            wants = False
        else:
            raise AuctionError("Usage: /artmforce yes|no")
        holder = A.rtm_holder(session, lot)
        if lot.rtm_stage == A.RTM_INTENT:
            A.rtm_intent(session, season, lot, holder, wants, by_tg_id=by)
        else:
            A.rtm_decide(session, season, lot, holder, wants, by_tg_id=by)
        return ("🪪 Answered on their behalf." if wants
                else "🪪 Declined on their behalf.")

    await _with_auction(update, work, admin=True, context=context)


async def artmundo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/artmundo Ashwin</code> — undo a match, card and money and all."""
    raw = _arg_text(context).strip()

    def work(session, season):
        if not raw:
            raise AuctionError("Usage: /artmundo <player>")
        lot = _find_lot(session, season, raw)
        if lot.acquisition != A.ACQ_RTM:
            raise AuctionError(f"{lot.name} was not signed with a Right To "
                               f"Match. Use /aundo for an auction sale.")
        A.undo_rtm(session, season, lot,
                   by_tg_id=update.effective_user.id if update.effective_user
                   else None)
        return (f"↩️ The Right To Match on {html.escape(lot.name)} is undone — "
                f"the money and the card are both back, and he is on the "
                f"block again.")

    await _with_auction(update, work, admin=True, context=context)


async def apublish_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    def work(session, season):
        league = A.publish_to_league(session, season)
        return (f"📤 Squads published to <b>{html.escape(league.name)}</b>. "
                f"They can play immediately.")

    await _with_auction(update, work, admin=True, context=context)


AUNPUBLISH_WARNING = (
    "♻️ <b>Undo the publish and reopen the auction?</b>\n"
    "<blockquote>The auction comes back <b>paused</b>, so you can add or "
    "remove players and correct purses again. The published Challenge League "
    "is left as it is — publishing is idempotent, so run <code>/apublish</code> "
    "again when the squads are right and it re-syncs the same league.</blockquote>\n"
    "Type <code>/aunpublish confirm</code> to go ahead.")


async def aunpublish_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aunpublish confirm</code> — undo a publish, auction back to editable.

    Bare <code>/aunpublish</code> only explains it: reopening a published
    auction is not something a stray tap should manage.
    """
    user = update.effective_user
    raw = (_arg_text(context) or "").strip().lower()

    def work(session, season):
        if season.published_at is None:
            raise AuctionError("This auction has not been published, so there "
                               "is nothing to undo.")
        if raw not in ("confirm", "yes"):
            return AUNPUBLISH_WARNING
        A.unpublish(session, season, by_tg_id=user.id if user else None)
        return None      # the sweeper announces it, within a tick

    await _with_auction(update, work, admin=True, context=context)


async def aaddplayer_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aaddplayer Mumbai | Virat Kohli | 12 [| reason]</code>.

    Sign any catalogue player onto any team at a price you set — the mirror of
    <code>/aremoveplayer</code>. The purse is charged and the signing is
    recorded in the ledger with your id. Works while the auction is paused or
    in setup; once squads are published, <code>/aunpublish</code> first.
    """
    user = update.effective_user
    raw = _arg_text(context)

    def work(session, season):
        parts = [p.strip() for p in raw.split("|")]
        if len(parts) < 3 or not parts[0] or not parts[1] or not parts[2]:
            raise AuctionError("Usage: /aaddplayer <team> | <player> | "
                               "<price> [| reason]  — e.g.  /aaddplayer "
                               "Mumbai | Virat Kohli | 12  (sign for ₹12 Cr)")
        franchise = _find_franchise(session, season, parts[0])
        player = _find_player(session, parts[1])
        price_lakh = A.parse_amount(parts[2])
        reason = (parts[3][:200] if len(parts) > 3 and parts[3]
                  else "Admin signing via Telegram")
        lot = M.assign_player(session, season, franchise, player.id,
                              price_lakh=price_lakh, note=reason,
                              by_tg_id=user.id if user else None)
        return (f"📝 {html.escape(lot.name)} signed to "
                f"<b>{html.escape(franchise.name)}</b> for "
                f"<b>{A.render_money(price_lakh, season.currency_label)}</b>.")

    await _with_auction(update, work, admin=True, context=context)


async def aremoveplayer_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aremoveplayer Mumbai | Virat Kohli [| reason]</code>.

    Take any player off any team. The signing price is refunded to the purse
    and the player returns to the pool — the mirror of <code>/aaddplayer</code>.
    Works while the auction is paused or in setup; once squads are published,
    <code>/aunpublish</code> first.
    """
    user = update.effective_user
    raw = _arg_text(context)

    def work(session, season):
        parts = [p.strip() for p in raw.split("|")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            raise AuctionError("Usage: /aremoveplayer <team> | <player> "
                               "[| reason]  — e.g.  /aremoveplayer Mumbai | "
                               "Virat Kohli")
        franchise = _find_franchise(session, season, parts[0])
        lot = _find_squad_lot(session, franchise, parts[1])
        reason = (parts[2][:200] if len(parts) > 2 and parts[2]
                  else "Admin removal via Telegram")
        refund = M.remove_player(session, season, franchise, lot, note=reason,
                                 by_tg_id=user.id if user else None)
        return (f"↩️ {html.escape(lot.name)} removed from "
                f"<b>{html.escape(franchise.name)}</b>; "
                f"<b>{A.render_money(refund, season.currency_label)}</b> "
                f"refunded. Player returned to the pool.")

    await _with_auction(update, work, admin=True, context=context)


async def acancel_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    def work(session, season):
        A.cancel(session, season, by_tg_id=user.id if user else None)
        return None

    await _with_auction(update, work, admin=True, context=context)


# ════════════════════════════════════════════════════════════════════
# Team views — sets, the next set and player, squads, sold and unsold
#
# Open to everyone in the auction's group (and in a DM, where there is no
# auction to find, they say so). None is in the group slash menu — both player
# scopes sit at Telegram's 100-command ceiling — so /ainfo puts every one of
# them behind a button, and the board's footer names them.
# ════════════════════════════════════════════════════════════════════

async def _view(update, context, build):
    """Run a read-only view against this chat's auction and send it.

    Every card this posts carries a ❌ Close button belonging to whoever asked
    for it. A read in a live auction group is a message on top of the board the
    room is trying to read, so the person who put it there is the one who
    should be able to take it away — and one funnel means no view can be added
    later that quietly has no way out.
    """
    user = update.effective_user
    owner_id = getattr(user, "id", None)
    def read():
        session = get_session()
        try:
            season = _read_season(session, update)
            if season is None:
                return _no_auction(update)
            return build(session, season)
        finally:
            session.close()

    try:
        result = await run_db(read)
        if isinstance(result, str):
            await _reply(update, result)
            return
        blocks, html_text, *markup = result
        await _reply_rich(update, context, blocks, html_text,
                          reply_markup=AR.with_close(
                              markup[0] if markup else None, owner_id))
    except AuctionWorkerBusy:
        await _reply(update, BUSY_MESSAGE)
    except AuctionError as exc:
        await _reply(update, f"⚠️ {html.escape(str(exc))}")
    except Exception:
        logger.exception("auction view failed")
        await _reply(update, "⚠️ Something went wrong. Try again.")


def _own_or_named_franchise(session, season, update, name):
    if name:
        return _find_franchise(session, season, name)
    user = update.effective_user
    franchise = (A.franchise_for_actor(session, season.id, user.id)
                 if user else None)
    if franchise is None:
        raise AuctionError("You do not own a franchise here — name one, e.g. "
                           "/asquad Mumbai")
    return franchise


async def ainfo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/ainfo</code> — where the auction stands, and a button per view."""
    user = update.effective_user

    def build(session, season):
        franchise = (A.franchise_for_actor(session, season.id, user.id)
                     if user else None)
        blocks, html_text = AR.info_menu(session, season, franchise)
        return blocks, html_text, AR.info_keyboard(
            season, owner_id=user.id if user else None)

    await _view(update, context, build)


async def arules_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/arules</code> — every number the auction will run by.

    Open to the room, and written for the hour before it starts: the purse, the
    squad and overseas caps, the reserve the max-bid rule holds back, the base
    prices, the bid ladder, the clock, retention, RTM and the picks. All of it
    lived on the admin's setup page, which is no use at all to the people who
    have to bid against it.
    """
    await _view(update, context, lambda s, season: AR.rules_view(s, season))


async def asets_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/asets [page]</code> — every set, in running order, with its players.

    Each set on the page opens with a tap for its first few, and a button per set
    shows the whole thing. <code>/asets 2</code> starts on the second page.
    """
    page = A._as_int(_arg_text(context), 1) or 1
    user = update.effective_user
    await _view(update, context,
                lambda s, season: AR.sets_view(
                    s, season, page=page,
                    owner_id=user.id if user else None))


async def anextset_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/anextset</code> — the next set's players.

    For an auction admin, <code>/anextset Marquee</code> or
    <code>/anextset 85-90</code> makes that set — or every queued player in
    that rating range — come next instead.
    """
    raw = _arg_text(context)
    if not raw:
        await _view(update, context, lambda s, season: AR.next_set_view(s, season))
        return
    user = update.effective_user

    def work(session, season):
        label, moved = A.bring_forward(session, season, raw,
                                       by_tg_id=user.id if user else None)
        return (f"⏭ <b>{html.escape(label)}</b> comes next — {len(moved)} "
                f"{'player' if len(moved) == 1 else 'players'}, starting with "
                f"<b>{html.escape(moved[0].name)}</b>."
                + ("\n<i>The lot on the block finishes first.</i>"
                   if A.current_lot(session, season) is not None else ""))

    await _with_auction(update, work, admin=True, context=context)


async def anextplayer_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/anextplayer [n]</code> — who comes to the block next."""
    raw = _arg_text(context)
    count = max(1, min(15, A._as_int(raw, 5))) if raw else 5
    await _view(update, context,
                lambda s, season: AR.next_players_view(s, season, count))


async def asquad_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/asquad [franchise]</code> — your squad, or any franchise's."""
    name = _arg_text(context)
    if name.lower() == 'all':
        await _view(update, context, lambda s, season: AR.teams_summary_view(s, season))
        return
    await _view(update, context, lambda s, season: AR.squad_view(
        s, season, _own_or_named_franchise(s, season, update, name)))


async def ateamsummary_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/ateamsummary [team]: every team's full squad, finances and limits."""
    name = _arg_text(context)
    await _view(update, context, lambda s, season: AR.teams_summary_view(
        s, season, _find_franchise(s, season, name) if name and name.lower() != 'all' else None))


async def asoldlist_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/asoldlist</code> — every player sold, set by set."""
    await _view(update, context, lambda s, season: AR.sold_view(s, season))


async def asearch_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/asearch Bumrah</code> — a player's auction result and set."""
    name = _arg_text(context)
    if not name:
        await _reply(update, "🔎 Search by player name, e.g. <code>/asearch Bumrah</code>.")
        return
    await _view(update, context, lambda s, season: AR.player_search_view(s, season, name))


async def aunsoldlist_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aunsoldlist</code> — the ⚡ Unsold / Accelerated set."""
    await _view(update, context, lambda s, season: AR.unsold_view(s, season))


async def aleaderboard_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aleaderboard</code> — who has spent most, with each one's top buy."""
    await _view(update, context,
                lambda session, season: AR.leaderboard_view(session, season))


async def amybids_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/amybids [franchise]</code> — every player bid on, won or lost."""
    name = _arg_text(context)
    await _view(update, context, lambda session, season: AR.mybids_view(
        session, season, _own_or_named_franchise(session, season, update, name)))


# ── Dot shortcuts ────────────────────────────────────────────────────
#
# ``.bid 2``, ``.purse``, ``.squad`` — TeleAuction's habit, and the quickest
# thing to type on a phone with a clock running. Plain text, so focus mode
# (which only gates commands and buttons) never touches it, and a no-op in any
# chat that has no auction bound — a sentence starting with a dot anywhere else
# is just a sentence.
DOT_COMMANDS = {
    "bid": "bid", "bd": "bid", "b": "bid",
    "purse": "purse", "bal": "purse", "balance": "purse", "apurse": "purse",
    "squad": "squad", "asquad": "squad", "mysquad": "squad",
    "board": "board", "status": "board", "aboard": "board",
    "rtm": "rtm", "artm": "rtm",
    "info": "info", "menu": "info", "ainfo": "info",
    "rules": "rules", "arules": "rules",
    "lb": "leaderboard", "leaderboard": "leaderboard",
    "mybids": "mybids", "bids": "mybids",
    "sold": "sold", "unsold": "unsold",
    "next": "nextplayer",
    "trade": "trade", "trades": "trades", "tradeblock": "tradeblock",
    "tradehelp": "tradehelp",
}


def _dot_target(name):
    handlers = {
        "bid": bid_handler, "purse": apurse_handler, "squad": asquad_handler,
        "board": aboard_handler, "rtm": artm_handler, "info": ainfo_handler,
        "rules": arules_handler, "leaderboard": aleaderboard_handler,
        "mybids": amybids_handler, "sold": asoldlist_handler,
        "unsold": aunsoldlist_handler, "nextplayer": anextplayer_handler,
    }
    key = DOT_COMMANDS.get(name)
    if key in ("trade", "trades", "tradeblock", "tradehelp"):
        # Imported here: handlers.auction_trade builds on this module.
        from handlers import auction_trade as AT
        return {"trade": AT.atrade_handler, "trades": AT.atrades_handler,
                "tradeblock": AT.atradeblock_handler,
                "tradehelp": AT.atradehelp_handler}[key]
    return handlers.get(key)


def parse_dot_command(text):
    """``(handler, args)`` for a dot shortcut, or ``(None, None)``."""
    raw = (text or "").strip()
    if len(raw) < 2 or raw[0] != "." or raw[1] in ". ":
        return None, None
    word, *args = raw[1:].split()
    word = word.lower().split("@", 1)[0]
    target = _dot_target(word)
    if target is None:
        return None, None
    return target, args


async def dot_command_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Route ``.bid 2cr`` and friends to the command they stand for."""
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None or chat.type not in GROUP_CHAT_TYPES:
        return
    target, args = parse_dot_command(getattr(message, "text", ""))
    if target is None:
        return
    try:
        bound = await run_session(get_session, lambda session:
                                  A.season_for_chat(session, chat.id) is not None)
    except Exception:
        bound = False
    if not bound:
        return
    context.args = list(args)
    await target(update, context)


async def info_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """A /ainfo button. Shared by the room; each press answers the presser."""
    query = update.callback_query
    if query is None:
        return
    from services.button_access import split_owner
    owner_id, key = split_owner(INFO_CB, query.data or "", separator="_")
    if owner_id is None:
        # A card posted before the buttons carried their owner. The registry
        # still guards it for as long as this process remembers the message.
        key = (query.data or "")[len(INFO_CB):]
    views = {
        "sets": lambda s, season: AR.sets_view(s, season, owner_id=owner_id),
        "nextset": lambda s, season: AR.next_set_view(s, season),
        "next": lambda s, season: AR.next_players_view(s, season),
        "squad": lambda s, season: AR.squad_view(
            s, season, _own_or_named_franchise(s, season, update, "")),
        "sold": lambda s, season: AR.sold_view(s, season),
        "unsold": lambda s, season: AR.unsold_view(s, season),
        "purse": lambda s, season: AR.purses_view(s, season),
        "leaderboard": lambda s, season: AR.leaderboard_view(s, season),
        "mybids": lambda s, season: AR.mybids_view(
            s, season, _own_or_named_franchise(s, season, update, "")),
        "rules": lambda s, season: AR.rules_view(s, season),
        "retention": lambda s, season: AR.retention_view(s, season),
        "retained": lambda s, season: AR.retained_view(s, season),
        "picks": lambda s, season: AR.picks_view(s, season),
    }
    build = views.get(key)
    if build is None:
        await query.answer("That button is from an older auction.",
                           show_alert=True)
        return
    def read(session):
        season = _read_season(session, update)
        if season is None:
            raise AuctionError("No auction is running here.")
        return build(session, season)

    try:
        # A view may hand back a keyboard of its own — the Sets card does, so
        # its pages and its per-set buttons work when reached from /ainfo too.
        blocks, html_text, *markup = await run_session(get_session, read)
        await query.answer()
        await AR.send(context.bot, update.effective_chat.id, blocks, html_text,
                      reply_markup=AR.with_close(
                          markup[0] if markup else None, owner_id))
    except AuctionWorkerBusy:
        await query.answer(BUSY_MESSAGE, show_alert=True)
    except AuctionError as exc:
        await query.answer(str(exc)[:190], show_alert=True)
    except Exception:
        logger.exception("auction info button failed")
        await query.answer("That did not work — try the command instead.",
                           show_alert=True)


async def close_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """❌ Close — take this card out of the room again.

    Deletes the message. A card an admin has deleted for everybody is the same
    outcome as one nobody posted, and in a group mid-lot that is worth more
    than the card was. Telegram refuses a delete after 48 hours and in some
    group setups, so the fallback edits the card down to one line rather than
    leaving a button that looks broken.
    """
    query = update.callback_query
    if query is None:
        return
    await query.answer()
    message = query.message
    if message is None:
        return
    try:
        await message.delete()
        return
    except Exception:
        logger.debug("auction card delete refused; editing instead",
                     exc_info=True)
    try:
        await message.edit_text("❌ <i>Closed.</i>", parse_mode="HTML")
    except Exception:
        logger.debug("auction card close edit failed", exc_info=True)


async def sets_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """A 🗂 Sets button: turn a page, or open a set.

    Edits the card in place rather than posting another one — a pool of thirty
    sets is a lot of paging, and a room that gets a fresh message per press
    cannot follow the auction it is there for. Read-only, so it answers whoever
    presses, like the /ainfo buttons it sits beside.
    """
    query = update.callback_query
    if query is None:
        return
    from services.button_access import split_owner
    owner_id, raw = split_owner(AR.SETS_CB, query.data or "", separator="_")
    if owner_id is None:
        raw = (query.data or "")[len(AR.SETS_CB):]
    if raw == "noop":
        await query.answer()
        return

    kind, _, rest = raw.partition("_")
    parts = rest.split("_")
    if kind == "p":
        page, expand, lot_page = A._as_int(parts[0], 1) or 1, None, 1
    elif kind == "x":
        expand = A._as_int(parts[0], 0)
        lot_page = A._as_int(parts[1], 1) if len(parts) > 1 else 1
        page = 1
    else:
        await query.answer("That button is from an older auction.",
                           show_alert=True)
        return

    def read(session):
        season = _read_season(session, update)
        if season is None:
            raise AuctionError("No auction is running here.")
        return AR.sets_view(session, season, page=page, expand=expand,
                            lot_page=lot_page, owner_id=owner_id)

    try:
        result = await run_session(get_session, read)
        if result is None:
            # The set finished and the numbers moved under the open card. Saying
            # so beats opening whichever set now holds that number.
            await query.answer("The sets have moved — press 🗂 Sets again.",
                               show_alert=True)
            return
        blocks, html_text, keyboard = result
        await query.answer()
        await AR.edit(context.bot, query.message.chat_id, query.message.message_id,
                      blocks, reply_markup=keyboard, html_text=html_text)
    except AuctionWorkerBusy:
        await query.answer(BUSY_MESSAGE, show_alert=True)
    except AuctionError as exc:
        await query.answer(str(exc)[:190], show_alert=True)
    except Exception:
        logger.exception("auction sets button failed")
        await query.answer("That did not work — try /asets instead.",
                           show_alert=True)


# ════════════════════════════════════════════════════════════════════
# Admin — the pool by rating range, and the order sets run in
# ════════════════════════════════════════════════════════════════════

async def aaddpl_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/aaddpl Player | Version, Player | Version — into existing matching sets."""
    from services.auction_pool_add import add_named_players

    def work(session, season):
        results = add_named_players(session, season, _arg_text(context))
        added = sum(row['added'] for row in results)
        head = f"🗂 {added} added · {len(results) - added} already in this auction"
        lines = []
        for row in results:
            player = row['player']
            lines.append(f"{'✅' if row['added'] else '↪️'} {html.escape(player.name)} | "
                         f"{html.escape(player.version or 'Base')} → set #{row['set_no']} "
                         f"<b>{html.escape(row['set'])}</b>")
        return AR.split_html(head, lines, limit=3400)

    await _with_auction(update, work, admin=True, context=context)


async def apool_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/apool 85-90 | Marquee</code> — a rating range into the pool as a set.

    The set name is optional (it defaults to the range, "85-90 OVR"). Base
    cards only unless a third part says <code>all</code>, because two editions
    of one cricketer in a pool is a squad with the same player twice. Sets run
    in the order they are added; /anextset and /asetorder change it.
    """
    raw = _arg_text(context)

    def work(session, season):
        parts = [p.strip() for p in raw.split("|")]
        band = A.parse_rating_range(parts[0]) if parts and parts[0] else None
        if band is None:
            raise AuctionError("Usage: /apool <min>-<max> | [set name] | [all]"
                               " — e.g. /apool 85-90 | Marquee")
        name = parts[1] if len(parts) > 1 and parts[1] else None
        editions = len(parts) > 2 and parts[2].lower() in ("all", "editions")
        added, skipped, label = A.add_rating_range_to_pool(
            session, season, *band, set_name=name, editions=editions)
        # The set's own number, not a count of queued sets: those two agree only
        # until one set finishes, and then every other surface says something
        # different from this message.
        entry = next((e for e in A.list_sets(session, season)
                      if e["name"] == label), None)
        position = entry["set_no"] if entry else "?"
        return (f"🗂 <b>{html.escape(label)}</b> — {added} "
                f"{'player' if added == 1 else 'players'} added"
                + (f", {skipped} already in the auction" if skipped else "")
                + f".\nIt is set <b>#{position}</b> in the queue — "
                  f"<code>/anextset {html.escape(label)}</code> brings it "
                  f"forward.")

    await _with_auction(update, work, admin=True, context=context)


async def aautosets_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aautosets [set size] [marquee] [min rating] [replace] [all] [| versions]</code>

    The whole pool as IPL-style sets in one go: the best <i>marquee</i> cards
    first, then role sets of <i>set size</i> rotating Batsmen → Bowlers →
    All-rounders → Wicket-keepers. Numbers are positional; <code>replace</code>
    drops queued players the builder did not pick, <code>all</code> includes
    special editions, and anything after a <code>|</code> names the card
    versions to build from: <code>/aautosets 10 10 | Base, Icon</code>.
    """
    from services import auction_auto_sets as AUTO
    head, _, tail = _arg_text(context).partition("|")
    versions = [v.strip() for v in tail.split(",") if v.strip()]
    words = head.lower().replace(",", " ").split()
    numbers = [w for w in words if w.isdigit()]
    unknown = [w for w in words if not w.isdigit()
               and w not in ("replace", "all", "editions")]

    def work(session, season):
        if unknown or len(numbers) > 3:
            raise AuctionError("Usage: /aautosets [set size] [marquee] "
                               "[min rating] [replace] [all] [| versions] — "
                               "e.g. /aautosets 8 12 75 replace | Base, Icon")
        options = dict(zip(("set_size", "marquee", "min_rating"), numbers))
        result = AUTO.auto_build_sets(
            session, season, replace="replace" in words,
            editions="all" in words or "editions" in words,
            versions=versions, **options)
        order = [f"#{e['set_no']} {html.escape(e['name'])}"
                 for e in A.queued_sets(session, season)]
        return ("⚡ <b>Auto sets built</b>\n"
                + html.escape(AUTO.SIO.summary_text(result))
                + "\n\n🗂 Queue: " + (", ".join(order[:15]) or "empty")
                + (" …" if len(order) > 15 else ""))

    await _with_auction(update, work, admin=True, context=context)


async def asetorder_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/asetorder Marquee, 85-90 OVR, Bowlers</code> — order the queue."""
    raw = _arg_text(context)
    user = update.effective_user

    def work(session, season):
        if not raw:
            entries = A.queued_sets(session, season)
            # Numbered, so the order named here and the Set No on the website
            # and in /asets are plainly the same thing.
            names = ", ".join(f"#{e['set_no']} {e['name']}"
                              for e in entries) or "none"
            raise AuctionError(f"Usage: /asetorder <set>, <set>, … — queued "
                               f"sets now: {names}")
        labels = A.set_order(session, season, raw.split(","),
                             by_tg_id=user.id if user else None)
        return ("🗂 The queue now runs: "
                + " → ".join(f"<b>{html.escape(l)}</b>" for l in labels)
                + ", then everything else as it was.")

    await _with_auction(update, work, admin=True, context=context)


async def aaccelmode_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aaccelmode on|off</code> — the automatic accelerated round."""
    arg = _arg_text(context).strip().lower()

    def work(session, season):
        if arg in ("on", "yes", "1"):
            season.auto_accelerated = 1
        elif arg in ("off", "no", "0"):
            season.auto_accelerated = 0
        elif arg:
            raise AuctionError("Usage: /aaccelmode on|off")
        on = bool(A._as_int(season.auto_accelerated, 1))
        done = bool(A._as_int(season.accelerated_done, 0))
        return ("⚡ Automatic accelerated round: <b>"
                + ("on" if on else "off") + "</b>"
                + (" — already run this auction." if on and done else
                   " — unsold players come back once, as the ⚡ Accelerated "
                   "set, when the main pool is done." if on else
                   " — unsold players stay unsold unless you run /aaccel go, "
                   "and short squads are only auto-filled after a round of "
                   "it."))

    await _with_auction(update, work, admin=True, context=context)


# ════════════════════════════════════════════════════════════════════
# Admin — the teams
# ════════════════════════════════════════════════════════════════════

async def _send_auction_call(bot, chat_id, parts, media=None, reply_markup=None, *, draft=False):
    """Keep photo captions within Telegram's limit and preserve long text."""
    remaining = list(parts)
    if media:
        kind, file_id = media
        caption = (remaining.pop(0) if len(remaining[0].encode("utf-16-le")) // 2 <= 1000
                   else "📣 Draft announcement" if draft else "📣 Auction announcement")
        kwargs = dict(chat_id=chat_id, caption=caption, parse_mode="HTML",
                      reply_markup=reply_markup if not remaining else None)
        if kind == "photo":
            await bot.send_photo(photo=file_id, **kwargs)
        else:
            await bot.send_document(document=file_id, **kwargs)
    for index, part in enumerate(remaining):
        await bot.send_message(chat_id=chat_id, text=part, parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=reply_markup if index == len(remaining) - 1 else None)


async def acall_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/acall [message]: group tags and DMs, including attached/replied images."""
    await _team_call(update, context)


async def _team_call(update, context, *, draft=False, session_factory=None):
    """Share call delivery while enforcing each competition's admin authority."""
    chat = update.effective_chat
    if chat is None or chat.type not in GROUP_CHAT_TYPES:
        await _reply(update, 'Use /dcall in the group bound to your draft. A Draft Admin can bind it with /dbind draftID.' if draft else GROUP_ONLY)
        return
    if not draft and not await _require_admin(update):
        return
    message = _arg_text(context)
    command = update.effective_message
    caption = getattr(command, "caption", None) or ""
    aliases = ('/dcall', '/dcallteams') if draft else ('/acall', '/acallteams')
    if caption and caption.split(None, 1)[0].split("@")[0].lower() in aliases:
        addressed_to = caption.split(None, 1)[0].partition("@")[2]
        if addressed_to and addressed_to.casefold() != (getattr(context.bot, "username", None) or "").casefold():
            return
        message = caption.split(None, 1)[1] if len(caption.split(None, 1)) > 1 else ""
    media = None
    for source in (command, getattr(command, "reply_to_message", None)):
        photos = getattr(source, "photo", None)
        document = getattr(source, "document", None)
        if photos:
            media = ("photo", photos[-1].file_id)
        elif document and (getattr(document, "mime_type", None) or "").startswith("image/"):
            media = ("document", document.file_id)
        if media:
            if not message and source is not command:
                message = getattr(source, "caption", None) or ""
            break
    def prepare(session):
        if draft:
            from services import franchise_draft as D
            D.require_draft_admin(session, update.effective_user.id if update.effective_user else None)
        season = _season_for(session, update)
        if season is None:
            raise AuctionError('No draft is bound to this group. Use /dbind draftID first.' if draft else 'No auction is running in this chat.')
        if draft and D.get_draft(session, season) is None:
            raise AuctionError('This group is bound to an auction. Use /acall here, or /dcall in your draft group.')
        teams = A.franchises(session, season.id)
        for team in teams:
            A.restore_retention_owners(session, season, team)
        recipients = sorted({uid for team in teams for uid in A.owner_ids(team)})
        parts = AR.call_html(session, season, message or None)
        return recipients, parts
    try:
        recipients, parts = await run_session(session_factory or get_session, prepare, commit=True)
    except AuctionWorkerBusy:
        await _reply(update, BUSY_MESSAGE)
        return
    except AuctionError as exc:
        await _reply(update, f"⚠️ {html.escape(str(exc))}")
        return
    except Exception:
        logger.exception("auction call preparation failed")
        await _reply(update, "⚠️ Something went wrong. Try again.")
        return
    user = update.effective_user
    await _send_auction_call(context.bot, chat.id, parts, media,
                              AR.with_close(None, user.id if user else None), draft=draft)
    delivered, failed = 0, 0
    for recipient in recipients:
        try:
            await _send_auction_call(context.bot, recipient, parts, media, draft=draft)
            delivered += 1
        except Exception:
            # A blocked/unstarted DM must not prevent the other teams' calls.
            failed += 1
            logger.info("auction call DM unavailable for %s", recipient)
    label = 'Team contact DMs' if draft else 'Team owner/co-owner DMs'
    await _reply(update, f"📨 {label}: {delivered} delivered, {failed} unavailable."
                 + (" Unavailable recipients need to start/unblock the bot." if failed else ""))


async def aremoveteam_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """<code>/aremoveteam Delhi</code> — what removing a team would do.

    <code>/aremoveteam Delhi | confirm</code> does it: the team's players go
    back into the pool as a set of their own, and its opening purse is shared
    equally among the teams that remain.
    """
    raw = _arg_text(context)
    user = update.effective_user

    def work(session, season):
        parts = [p.strip() for p in raw.split("|")]
        if not parts or not parts[0]:
            raise AuctionError("Usage: /aremoveteam <franchise> — then "
                               "/aremoveteam <franchise> | confirm")
        franchise = _find_franchise(session, season, parts[0])
        symbol = season.currency_label
        confirm = len(parts) > 1 and parts[1].lower() in ("confirm", "yes", "go")
        if not confirm:
            preview = A.removal_preview(session, season, franchise)
            names = ", ".join(html.escape(lot.name) for lot in preview["players"][:12])
            more = (f" …and {len(preview['players']) - 12} more"
                    if len(preview["players"]) > 12 else "")
            return (f"🚪 <b>Remove {html.escape(franchise.name)}?</b>\n"
                    f"<blockquote>👥 {len(preview['players'])} "
                    f"{'player goes' if len(preview['players']) == 1 else 'players go'} "
                    f"back into the auction"
                    + (f": {names}{more}" if names else "") + "\n"
                    f"💰 Their {A.render_money(preview['pot'], symbol)} purse is "
                    f"shared out — about "
                    f"{A.render_money(preview['share'], symbol)} to each of "
                    f"{len(preview['others'])} teams</blockquote>\n"
                    f"Confirm with <code>/aremoveteam "
                    f"{html.escape(franchise.name)} | confirm</code>")
        name = franchise.name
        released, shares = A.remove_franchise(
            session, season, franchise, by_tg_id=user.id if user else None)
        return (f"🚪 <b>{html.escape(name)}</b> removed. {len(released)} "
                f"{'player is' if len(released) == 1 else 'players are'} back "
                f"in the pool and {len(shares)} purses went up.")

    await _with_auction(update, work, admin=True, context=context)


# ════════════════════════════════════════════════════════════════════
# Auction admins — appointed by bot admins
# ════════════════════════════════════════════════════════════════════

def _admin_target(session, update, context):
    """``(tg_id, name)`` from a reply, a numeric id, or an @username."""
    message = update.effective_message
    replied = getattr(message, "reply_to_message", None)
    person = getattr(replied, "from_user", None) if replied is not None else None
    if person is not None and not context.args:
        name = (f"@{person.username}" if getattr(person, "username", None)
                else getattr(person, "first_name", None))
        return int(person.id), name
    raw = _arg_text(context).strip()
    if raw.lstrip("-").isdigit():
        return int(raw), None
    if raw:
        from services.telegram_user_service import resolve_command_target
        user, _reason = resolve_command_target(session, update, context,
                                               "aadminadd")
        if user is not None and getattr(user, "telegram_id", None):
            name = (f"@{user.username}" if user.username
                    else user.first_name)
            return int(user.telegram_id), name
        raise AuctionError(f"I do not know {raw} — use their numeric Telegram "
                           f"id, or reply to one of their messages.")
    raise AuctionError("Reply to their message, or give their Telegram id or "
                       "@username.")


async def aadminadd_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Let a bot admin appoint an auction admin."""
    if not await _require_bot_admin(update):
        return
    user = update.effective_user
    def work(session):
        tg_id, name = _admin_target(session, update, context)
        row = A.add_auction_admin(session, tg_id, name=name, by_tg_id=user.id if user else None)
        label = html.escape(row.name or str(row.tg_id))
        return (f'👮 <a href="tg://user?id={row.tg_id}">{label}</a> is now an '
                '<b>auction admin</b> — every auction command, and no other admin command. '
                '<code>/adminhelp</code> lists them.')
    await _session_reply(update, work)


async def aadminremove_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Let a bot admin revoke an auction admin's rights."""
    if not await _require_bot_admin(update):
        return
    def work(session):
        tg_id, _ = _admin_target(session, update, context)
        row = A.remove_auction_admin(session, tg_id, by_tg_id=update.effective_user.id)
        return f"👮 {html.escape(row.name or str(row.tg_id))} is no longer an auction admin."
    await _session_reply(update, work)


async def aadmins_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Everyone who may run auctions."""
    if not await _require_admin(update):
        return
    def work(session):
        rows = A.auction_admins(session)
        if not rows:
            return ("👮 <b>Auction admins</b>\n<i>None yet — bot admins can always run auctions. "
                    "Add one with </i><code>/aadminadd</code>.")
        lines = [f"👮 <b>Auction admins — {len(rows)}</b>", "<i>Plus every bot admin.</i>", ""]
        lines.extend(f"· {html.escape(row.name or 'Admin')} — <code>{row.tg_id}</code>" for row in rows)
        return "\n".join(lines)
    await _session_reply(update, work)
