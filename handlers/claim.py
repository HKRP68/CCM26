"""Handler for /claim — keeps session open through entire flow.

The photo, player details and decisions share one native rich media card.
Retain, release, replacement and timer outcomes edit that same message.
Bot API 10.4 block renderings keep HTML twins for older servers —
the player's attributes as a real table behind a collapsible ``details``, rather
than a ``<blockquote expandable>`` of ``key: value`` lines — and
``services/rich_message.py`` sends the HTML whenever the rich send is refused.
See ``docs/rich-text-messages.md``.
"""

import io
import logging
from datetime import datetime
from html import escape
from types import SimpleNamespace
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

from database import get_session
from models import User, Player, UserRoster, UserStats
from utils.idempotency import claim_once, release
from services.player_service import get_random_player_by_rarity, get_player_values
from services.cooldown_service import check_cooldown, format_remaining
from services.card_generator import generate_card
from services.activity_service import log_activity
from services.economy_transactions import lock_user_for_update
from services.flags import get_flag
from services.fancy_text import compact_value
from services import rich_message as R
from config import CLAIM_COOLDOWN, CLAIM_COINS, MAX_ROSTER, get_sell_value, get_buy_value

logger = logging.getLogger(__name__)
AUTO_TIMEOUT = 60
# Claim/retain/release/replace are TERMINAL one-shot decisions coordinated
# between the inline buttons and the 60s auto-decide timer. They share a key
# (claim_<user>_<player>) so whichever fires first blocks the rest. Guard them
# well beyond the auto-decide window (and beyond the default 30s) so a delayed
# duplicate callback can't replay a terminal decision and double-credit coins.
CLAIM_GUARD_TTL = 3600.0


def _claim_done(key):
    """True if this terminal claim decision was already taken (long-lived guard)."""
    return not claim_once(key, ttl=CLAIM_GUARD_TTL)


def _cancel_timer(context, user_id):
    try:
        if context.job_queue:
            for job in context.job_queue.get_jobs_by_name(f"claim_{user_id}"):
                job.schedule_removal()
    except Exception:
        pass


def _build_card_text(p, coin_reward=0, mention=None):
    """Build the stylised /claim caption from a dict (not ORM object)."""
    flag = get_flag(p["country"])
    buy = compact_value(get_buy_value(p["rating"]))
    sell = compact_value(get_sell_value(p["rating"]))
    bat_hand = f"{escape(p['bat_hand'])} Hand Batsman" if p.get("bat_hand") else "—"

    lines = [
        f"<blockquote>👤 <b>{escape(p['name'])}</b>  {flag}</blockquote>",
        f"⭐{p['rating']} 🏏{p['bat_rating']} 🎯{p['bowl_rating']}",
        f"| {escape(p['category'] or '—')} | {bat_hand} | {escape(p['bowl_style'] or '—')}",
        f"🎴 {escape(p.get('version') or 'Base')}",
        "",
        f"|💰 B:{buy} | S:{sell} 🪙",
    ]
    if coin_reward:
        lines.append(f"|💰 +{coin_reward:,} Coin Added")
    lines.append("")
    who = escape(mention or "You")
    lines.append(f"{who} Click 🟢 to retain or 🔴 to release")
    return "\n".join(lines)


# ── Block renderings ─────────────────────────────────────────────────
# Each one is the twin of the HTML message built at its call site: same facts,
# same order, the parts that are really a table rendered as one. A builder that
# raises hands back None, which rich_message reads as "send the HTML".


def _card_details(rows, summary="📇 Card details"):
    """A player's attributes as a collapsed table.

    Replaces the ``<blockquote expandable>`` the HTML uses: the same tap to
    open, but the values line up in their own column instead of drifting with
    the length of each label.
    """
    return R.details(R.bold(summary),
                     [R.table([[R.cell(R.bold(label)), R.cell(str(value))]
                               for label, value in rows],
                              bordered=True, compact=True)])


def _claim_blocks(p, roster_count, coin_reward, mention_text, mention_tg_id):
    """The initial claim decision, with all player facts and the real manager."""
    rows = [
        [
            R.cell("⭐ Overall", header=True),
            R.cell("🏏 Batting", header=True),
            R.cell("🎯 Bowling", header=True),
        ],
        [
            R.cell(R.bold(str(p["rating"])), align="center"),
            R.cell(str(p["bat_rating"]), align="center"),
            R.cell(str(p["bowl_rating"]), align="center"),
        ],
    ]
    blocks = [
        R.heading("🎴 PLAYER CLAIM", 2),
        R.pullquote(
            R.bold(p["name"]), caption=f"{get_flag(p['country'])} {p['country']}"
        ),
        R.table(rows, bordered=True, compact=True),
        R.table(
            [
                [R.cell(label), R.cell(str(value or "—"))]
                for label, value in (
                    ("Role", p["category"]),
                    ("Version", p.get("version")),
                    ("Batting hand", p.get("bat_hand")),
                    ("Bowling style", p.get("bowl_style")),
                    ("Buy value", compact_value(get_buy_value(p["rating"]))),
                    ("Sell value", compact_value(get_sell_value(p["rating"]))),
                    ("Your squad", f"{roster_count}/{MAX_ROSTER}"),
                )
            ],
            compact=True,
            striped=True,
        ),
        R.paragraph(
            [
                R.mention(mention_text, mention_tg_id),
                ", choose whether to retain or release this player.",
            ]
        ),
    ]
    if coin_reward:
        blocks.append(
            R.paragraph(["💰 ", R.bold(f"+{coin_reward:,}"), " coins added."])
        )
    if roster_count >= MAX_ROSTER:
        blocks.append(
            R.paragraph(
                "Your squad is full. Choose Replace to make room for this player."
            )
        )
    blocks.append(
        R.footer(
            f"⏱ Decide within {AUTO_TIMEOUT} seconds. A free slot auto-retains; a full squad auto-releases."
        )
    )
    return blocks


async def _send_claim_card(
    *, bot, chat_id, player, p, text, blocks, keyboard, reply_to_message_id, session
):
    from services.card_sender import send_player_card

    return await send_player_card(
        bot=bot,
        chat_id=chat_id,
        player=player,
        caption=text,
        reply_markup=keyboard,
        reply_to_message_id=reply_to_message_id,
        session=session,
        rich_blocks=blocks,
    )


async def _update_claim(context, chat_id, message_id, blocks, text, *, original=None,
                        media=None, legacy_photo=False):
    from services import rich_media
    updated = await rich_media.edit(context.bot, chat_id, message_id, blocks, text,
        original=original, media=media, legacy_photo=legacy_photo)
    if not updated:
        logger.warning('Claim outcome saved, but card %s could not be edited', message_id)
    return updated


def _retained_blocks(name, category, rating, bat_rating, bowl_rating,
                     bat_hand, bowl_style, squad_size, mention_text,
                     mention_tg_id):
    """"X joined your squad" — the ✅ Retain outcome."""
    try:
        who = (R.mention(mention_text, mention_tg_id) if mention_text
               else "your squad")
        return [
            R.heading(f"🏏 {name} joins the squad", size=3),
            R.paragraph(["Signed by ", who, "."]),
            _card_details([
                ("👤 Category", category or "—"),
                ("⭐ Rating", rating),
                ("📊 Bat rating", bat_rating),
                ("📊 Bowl rating", bowl_rating),
                ("🏏 Bats", bat_hand or "—"),
                ("🎯 Bowls", bowl_style or "—"),
            ]),
            R.footer(["✅ Squad size: ",
                      R.bold(f"{squad_size}/{MAX_ROSTER}")]),
        ]
    except Exception:
        logger.exception("claim retained blocks failed to build")
        return None


def _released_blocks(name, rating, mention_text, mention_tg_id, coins=None):
    """"X has been released" — the 🔴 Release outcome."""
    try:
        who = (R.mention(mention_text, mention_tg_id) if mention_text
               else "their manager")
        blocks = [R.heading(f"🏏 {name} released", size=3),
                  R.paragraph(["Released by ", who, "."]),
                  R.table([[R.cell(R.bold("⭐ Rating")),
                            R.cell(str(rating), align="right")]],
                          bordered=True, compact=True)]
        if coins:
            blocks.append(R.footer(["💰 ", R.bold(f"+{coins:,}"),
                                    " coins added"]))
        return blocks
    except Exception:
        logger.exception("claim released blocks failed to build")
        return None


def _replaced_blocks(old_name, new_name, squad_size, traits_returned):
    """"Out, in" — the ⚪ Replace outcome, as the two-row swap it is."""
    try:
        blocks = [R.heading("🔁 Player replaced", size=3),
                  R.table([
                      [R.cell("⬅"), R.cell(R.bold("Removed")),
                       R.cell(old_name, align="right")],
                      [R.cell("➡"), R.cell(R.bold("Added")),
                       R.cell(new_name, align="right")],
                  ], bordered=True, striped=True, compact=True),
                  R.paragraph(["✅ Squad updated: ",
                               R.bold(f"{squad_size}/{MAX_ROSTER}")])]
        if traits_returned:
            blocks.append(R.footer(
                f"💎 {traits_returned} trait(s) returned to inventory."))
        return blocks
    except Exception:
        logger.exception("claim replaced blocks failed to build")
        return None


def _auto_decide_blocks(title, name, rating, *, coins=None, note=None):
    """The timeout outcome — auto-retained, or auto-released for coins."""
    try:
        rows = [[R.cell(R.bold("🏏 Player")), R.cell(name)],
                [R.cell(R.bold("⭐ Rating")), R.cell(f"{rating} OVR")]]
        if coins:
            rows.append([R.cell(R.bold("💰 Coins")),
                         R.cell(R.bold(f"+{coins:,}"))])
        blocks = [R.heading(f"⏱ {title}", size=3),
                  R.table(rows, bordered=True, compact=True)]
        if note:
            blocks.append(R.footer(R.italic(note)))
        return blocks
    except Exception:
        logger.exception("claim auto-decide blocks failed to build")
        return None


def _player_to_dict(player):
    """Convert ORM player to plain dict while session is open."""
    return {
        "id": player.id, "name": player.name, "rating": player.rating,
        "category": player.category, "country": player.country,
        "bat_hand": player.bat_hand, "bowl_hand": player.bowl_hand,
        "bowl_style": player.bowl_style, "bat_rating": player.bat_rating,
        "bowl_rating": player.bowl_rating, "version": player.version,
        # Needed by the card renderer/sender so the snapshot draws the player's
        # portrait cutout (image_url) and honours an admin /setcardid pin.
        "image_url": player.image_url, "card_file_id": player.card_file_id,
    }


# ── Auto decide after 60s — auto-retain if space, auto-release if full ──

async def _auto_decide(context: ContextTypes.DEFAULT_TYPE):
    """Called by job queue. If user didn't click within timeout:
       - Roster has space  → AUTO-RETAIN (add to roster, keep player)
       - Roster is full    → AUTO-RELEASE (sell back, get coins)
    """
    d = context.job.data
    key = f"claim_{d['user_id']}_{d['player_id']}"
    if _claim_done(key):
        return

    action_blocks = None
    session = get_session()
    try:
        user = session.get(User, d["user_id"])
        player = session.get(Player, d["player_id"])
        if not user or not player:
            return

        sell_val = d["sell_val"]
        roster_full = user.roster_count >= MAX_ROSTER

        if not roster_full:
            # AUTO-RETAIN
            try:
                entry = UserRoster(user_id=user.id, player_id=player.id,
                                   order_position=user.roster_count + 1,
                                   acquired_date=datetime.utcnow())
                session.add(entry)
                user.roster_count += 1
                log_activity(session, user.id, "auto_retain",
                             f"Auto-retained {player.name} (timeout)",
                             player_name=player.name, player_rating=player.rating)
                try:
                    from services.quest_service import safe_track
                    safe_track(session, user.id, "claim", 1)
                except Exception:
                    pass
                session.commit()
                action_msg = (f"⏱ <b>Time Expired — Auto-Retained</b>\n\n"
                              f"🏏 {player.name} ({player.rating} OVR) added to your roster.")
                action_blocks = _auto_decide_blocks(
                    "Time expired — auto-retained", player.name, player.rating,
                    note="Nobody answered in time, so the card was kept.")
            except Exception:
                session.rollback()
                logger.exception("Auto-retain failed, falling back to auto-release")
                user = session.get(User, d["user_id"])
                user.total_coins += sell_val
                log_activity(session, user.id, "auto_release",
                             f"Auto-released {player.name} (retain failed)",
                             coins_change=sell_val, player_name=player.name,
                             player_rating=player.rating)
                session.commit()
                action_msg = (f"⏱ <b>Time Expired — Auto-Released</b>\n\n"
                              f"🏏 {player.name} ({player.rating} OVR)\n"
                              f"💰 +{sell_val:,} coins added")
                action_blocks = _auto_decide_blocks(
                    "Time expired — auto-released", player.name, player.rating,
                    coins=sell_val)
        else:
            # AUTO-RELEASE (roster full, can't retain without picking who to drop)
            user.total_coins += sell_val
            log_activity(session, user.id, "auto_release",
                         f"Auto-released {player.name} (roster full, timeout)",
                         coins_change=sell_val, player_name=player.name,
                         player_rating=player.rating)
            session.commit()
            action_msg = (f"⏱ <b>Time Expired — Roster Full</b>\n\n"
                          f"🏏 {player.name} ({player.rating} OVR) auto-released.\n"
                          f"💰 +{sell_val:,} coins added")
            action_blocks = _auto_decide_blocks(
                "Time expired — roster full", player.name, player.rating,
                coins=sell_val,
                note=f"Your squad was already at {MAX_ROSTER}, so the card "
                     "was sold back.")

        await _update_claim(context, d['chat_id'], d['message_id'], action_blocks,
                            action_msg, media=d.get('media'), legacy_photo=d.get('legacy_photo', False))
    except Exception:
        session.rollback()
        logger.exception("_auto_decide error")
    finally:
        session.close()


# Keep the old name pointed at the new function for any leftover references
_auto_release = _auto_decide


# ── /claim ───────────────────────────────────────────────────────────

async def claim_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tg_user = update.effective_user
    chat_id = update.effective_chat.id

    session = get_session()
    try:
        # Check enabled flag
        from services.command_config_service import (
            is_command_enabled, get_disabled_message, get_user_cooldown,
            get_coin_amount,
        )
        if not is_command_enabled(session, "claim"):
            await update.message.reply_text(
                get_disabled_message(session, "claim"), parse_mode="HTML")
            return

        user = session.query(User).filter(User.telegram_id == tg_user.id).first()
        if not user:
            from services.message_service import get_msg
            await update.message.reply_text(get_msg("not_debuted"))
            return

        stats = session.query(UserStats).filter(UserStats.user_id == user.id).first()
        effective_cooldown = get_user_cooldown(session, user, "claim", CLAIM_COOLDOWN)
        ready, remaining = check_cooldown(stats, "last_claim", effective_cooldown)
        if not ready:
            from services.message_service import get_msg
            await update.message.reply_text(
                get_msg("claim_cooldown", remaining=format_remaining(remaining)),
                parse_mode="HTML")
            return

        player = get_random_player_by_rarity(session)
        if not player:
            from services.message_service import get_msg
            await update.message.reply_text(get_msg("claim_no_players"))
            return

        # Save to plain data WHILE session is open.  SQLAlchemy expires ORM
        # objects on commit; sending from a snapshot avoids lazy reloads during
        # image generation and keeps /claim responsive.
        p = _player_to_dict(player)
        player_snapshot = SimpleNamespace(**p)
        buy_val, sell_val = get_player_values(p["rating"])
        roster_count = user.roster_count
        user_id = user.id

        # DB updates — use admin-configurable claim coin amount
        coin_reward = get_coin_amount(session, "claim", CLAIM_COINS)
        user.total_coins += coin_reward
        stats.last_claim = datetime.utcnow()
        log_activity(session, user_id, "claim", f"Claimed {p['name']} ({p['rating']})",
                     coins_change=coin_reward, player_name=p["name"], player_rating=p["rating"])
        session.commit()

        # CMU Community Arena: award Community XP for a successful claim in the
        # Official GC (only after the claim transaction above has committed).
        # Isolated + best-effort; never affects the claim.
        try:
            from services.community_hooks import on_claim_success
            on_claim_success(user_id, update.effective_chat.id,
                             claim_seq=f"{p['id']}:{int(datetime.utcnow().timestamp())}")
        except Exception:
            logger.debug("community claim hook failed (non-fatal)", exc_info=True)

        # Build text from dict (safe after commit)
        mention = f"@{tg_user.username}" if tg_user.username else (tg_user.first_name or "You")
        text = _build_card_text(p, coin_reward=coin_reward, mention=mention)

        # Build buttons
        buttons = [
            [InlineKeyboardButton("🟢 Retain", callback_data=f"retain_{p['id']}_{user_id}_{sell_val}")],
            [InlineKeyboardButton("🔴 Release", callback_data=f"release_{p['id']}_{user_id}_{sell_val}")],
        ]
        if roster_count >= MAX_ROSTER:
            buttons.append([
                InlineKeyboardButton("⚪ Replace", callback_data=f"replace_{p['id']}_{user_id}_{sell_val}")
            ])
        keyboard = InlineKeyboardMarkup(buttons)

        blocks = _claim_blocks(p, roster_count, coin_reward, mention, tg_user.id)
        msg = await _send_claim_card(
            bot=context.bot,
            chat_id=update.effective_chat.id,
            player=player_snapshot,
            p=p, text=text, blocks=blocks, keyboard=keyboard,
            reply_to_message_id=update.message.message_id,
            session=session,
        )

        # Schedule auto-release timer (optional)
        if msg:
            try:
                _cancel_timer(context, user_id)
                if context.job_queue:
                    from services.rich_media import media_from_message
                    context.job_queue.run_once(
                        _auto_decide, AUTO_TIMEOUT, name=f"claim_{user_id}",
                        data={"player_id": p["id"], "user_id": user_id, "sell_val": sell_val,
                              "chat_id": chat_id, "message_id": msg.message_id,
                              "media": media_from_message(msg),
                              "legacy_photo": bool(getattr(msg, 'photo', None)) and not getattr(msg, 'api_kwargs', {}).get('rich_message')})
            except Exception:
                logger.warning("Job queue unavailable — no auto-release timer")

    except Exception:
        session.rollback()
        logger.exception("Claim error")
        try:
            await update.message.reply_text("⚠️ Error. Try again.")
        except Exception:
            pass
    finally:
        session.close()


# ── 🟢 Retain ────────────────────────────────────────────────────────

async def retain_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    tg_user = query.from_user
    chat_id = query.message.chat_id

    parts = query.data.split("_")
    player_id, user_id = int(parts[1]), int(parts[2])
    sell_val = int(parts[3]) if len(parts) > 3 else 0

    key = f"claim_{user_id}_{player_id}"
    if _claim_done(key):
        await query.answer("Already processed!")
        return
    await query.answer()

    session = get_session()
    try:
        user = session.get(User, user_id)
        if not user or user.telegram_id != tg_user.id:
            # Not the owner — don't mutate the card UI or cancel their timer.
            release(key)
            return

        player = session.get(Player, player_id)
        if not player:
            release(key)
            return

        if user.roster_count >= MAX_ROSTER:
            release(key)
            await query.answer(f'Your squad is full ({MAX_ROSTER}/{MAX_ROSTER}). Use Replace.', show_alert=True)
            return

        # Owner confirmed — now it's safe to consume the card UI + timer.
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        _cancel_timer(context, user_id)

        # Add to roster
        entry = UserRoster(user_id=user.id, player_id=player_id,
                           order_position=user.roster_count + 1,
                           acquired_date=datetime.utcnow())
        session.add(entry)
        user.roster_count += 1
        new_count = user.roster_count

        # Track quest progress
        try:
            from services.quest_service import safe_track
            safe_track(session, user.id, "claim", 1)
        except Exception:
            pass

        # Read player data while session is open
        name = player.name
        category = player.category
        rating = player.rating
        bat_rating = player.bat_rating
        bowl_rating = player.bowl_rating
        bat_hand = player.bat_hand
        bowl_style = player.bowl_style

        log_activity(session, user.id, "retain", f"Retained {name}", player_name=name)
        session.commit()

        mention = f"@{tg_user.username}" if tg_user.username else (tg_user.first_name or "")
        await _update_claim(
            context, chat_id, query.message.message_id,
            _retained_blocks(name, category, rating, bat_rating, bowl_rating,
                             bat_hand, bowl_style, new_count,
                             mention or "you", tg_user.id),
            (f"🏏 {escape(name)} has been added to your squad. {escape(mention)}\n"
             f"━━━━━━━━━━━━━━\n"
             f"<blockquote expandable>"
             f"👤 Category: {escape(str(category or '—'))}\n"
             f"⭐ Rating: {rating}\n"
             f"📊 Bat Rating: {bat_rating}\n"
             f"📊 Bowl Rating: {bowl_rating}\n"
             f"🏏 Bat: {escape(str(bat_hand or '—'))}\n"
             f"🎯 Bowl: {escape(str(bowl_style or '—'))}"
             f"</blockquote>\n"
             f"━━━━━━━━━━━━━━\n"
             f"✅ Your Squad Size: {new_count}/{MAX_ROSTER}"), original=query.message)

        # Achievement check (post-commit so it sees fresh roster_count)
        try:
            from services.achievement_service import check_and_notify
            await check_and_notify(context, chat_id, session, user.id)
        except Exception:
            pass

    except Exception:
        # Keep the claim (may be post-commit) so a stale tap can't replay it.
        session.rollback()
        logger.exception("Retain error")
    finally:
        session.close()


# ── 🔴 Release ───────────────────────────────────────────────────────

async def release_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    tg_user = query.from_user
    chat_id = query.message.chat_id

    parts = query.data.split("_")
    player_id, user_id, sell_val = int(parts[1]), int(parts[2]), int(parts[3])

    key = f"claim_{user_id}_{player_id}"
    if _claim_done(key):
        await query.answer("Already processed!")
        return
    await query.answer()

    session = get_session()
    try:
        user = session.get(User, user_id)
        if not user or user.telegram_id != tg_user.id:
            # Not the owner — don't mutate the card UI or cancel their timer.
            release(key)
            return

        # Owner confirmed — now consume the card UI + timer.
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        _cancel_timer(context, user_id)

        player = session.get(Player, player_id)
        name = player.name if player else "Unknown"
        rating = player.rating if player else 0
        mention = f'@{tg_user.username}' if tg_user.username else (tg_user.first_name or 'Owner')

        # Another release can commit while Telegram edits the card.
        user = lock_user_for_update(session, user)
        user.total_coins += sell_val
        log_activity(session, user.id, "release", f"Released {name} for {sell_val:,}",
                     coins_change=sell_val, player_name=name)
        session.commit()

        await _update_claim(
            context, chat_id, query.message.message_id,
            _released_blocks(name, rating, mention, tg_user.id,
                             coins=sell_val),
            (f"🏏 {escape(name)} has been released by {escape(mention)}\n\n"
             f"{escape(name)}, {rating} OVR\n💰 +{sell_val:,} coins"), original=query.message)

    except Exception:
        # Keep the claim (may be post-commit) so a stale tap can't re-credit.
        session.rollback()
        logger.exception("Release error")
    finally:
        session.close()


# ── ⚪ Replace ───────────────────────────────────────────────────────

async def replace_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    tg_user = query.from_user

    parts = query.data.split("_")
    new_player_id, user_id, sell_val = int(parts[1]), int(parts[2]), int(parts[3])

    session = get_session()
    try:
        user = session.get(User, user_id)
        if not user or user.telegram_id != tg_user.id:
            return

        roster = (
            session.query(UserRoster, Player)
            .join(Player, UserRoster.player_id == Player.id)
            .filter(UserRoster.user_id == user.id)
            .order_by(Player.rating.asc())
            .limit(10)
            .all()
        )
        if not roster:
            return

        buttons = []
        for entry, player in roster:
            buttons.append([InlineKeyboardButton(
                f"🔄 {player.name} ({player.rating} OVR)",
                callback_data=f"repl_{new_player_id}_{entry.id}_{user_id}"
            )])
        buttons.append([InlineKeyboardButton(
            "❌ Cancel (Release instead)",
            callback_data=f"release_{new_player_id}_{user_id}_{sell_val}"
        )])

        try:
            await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(buttons))
        except Exception:
            pass

    except Exception:
        logger.exception("Replace error")
    finally:
        session.close()


async def replace_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    tg_user = query.from_user
    chat_id = query.message.chat_id

    parts = query.data.split("_")
    new_player_id, old_roster_id, user_id = int(parts[1]), int(parts[2]), int(parts[3])

    key = f"repl_{user_id}_{new_player_id}_{old_roster_id}"
    if _claim_done(key):
        await query.answer("Already processed!")
        return
    await query.answer()

    session = get_session()
    try:
        user = session.get(User, user_id)
        if not user or user.telegram_id != tg_user.id:
            release(key)
            return

        old_entry = session.query(UserRoster).filter(
            UserRoster.id == old_roster_id, UserRoster.user_id == user.id).first()
        if not old_entry:
            release(key)
            await query.answer('Player no longer in roster.', show_alert=True)
            return

        old_player = session.get(Player, old_entry.player_id)
        new_player = session.get(Player, new_player_id)
        if not new_player:
            release(key)
            return
        if _claim_done(f'claim_{user_id}_{new_player_id}'):
            release(key)
            await query.answer('Already processed!', show_alert=True)
            return
        _cancel_timer(context, user_id)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        old_name = old_player.name if old_player else "Unknown"
        new_name = new_player.name if new_player else "Unknown"
        count = user.roster_count

        # The roster slot is reused for the new player, so any traits equipped
        # on the outgoing player must come off first — otherwise they'd silently
        # transfer to a player the user never applied them to. They go back to
        # the inventory at their current level.
        traits_returned = 0
        try:
            from services.trait_service import return_traits_to_inventory
            traits_returned = return_traits_to_inventory(session, old_entry.id)
        except Exception:
            logger.exception("Trait return on replace failed (non-fatal)")

        old_entry.player_id = new_player_id
        old_entry.acquired_date = datetime.utcnow()

        log_activity(session, user.id, "replace", f"Replaced {old_name} with {new_name}",
                     player_name=new_name, player_rating=new_player.rating if new_player else 0)
        session.commit()

        traits_line = (f"\n💎 {traits_returned} trait(s) returned to inventory."
                       if traits_returned else "")
        await _update_claim(
            context, chat_id, query.message.message_id,
            _replaced_blocks(old_name, new_name, count, traits_returned),
            (f"🔁 <b>Player SUCCESSFULLY REPLACED!</b>\n\n"
             f"⬅ Removed: {escape(old_name)}\n"
             f"➡ Added: {escape(new_name)}\n\n"
             f"✅ Squad Updated: {count}/{MAX_ROSTER}{traits_line}"), original=query.message)

    except Exception:
        session.rollback()
        logger.exception("Replace confirm error")
    finally:
        session.close()
