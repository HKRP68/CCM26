"""``/isplrank`` — the ISPL street-cricket ladder.

A ladder of its own, beside `/rank`'s all-formats one: street T10 is a
different game, and being good at it is a separate skill. The ratings and the
street figures live in ``services/ispl_rank_service.py``.

With no argument the command shows **your** card; with `board` (or `top`) the
season's board. Like `/rank` and `/h2h`, names are rendered plain — looking at
a ladder never pings the people on it.
"""

import html
import logging

from telegram import Update
from telegram.ext import ContextTypes

from database import get_session
from models import User
from services import ispl_rank_service as IR
from services.telegram_user_service import resolve_command_target

logger = logging.getLogger(__name__)

BOARD_WORDS = {"board", "top", "ladder", "leaderboard", "table"}
CHAMPION_WORDS = {"champions", "champs", "history", "past", "winners",
                  "championship"}


def _plain(user):
    if user is None:
        return "Player"
    return html.escape((user.first_name or "").strip()
                       or (user.team_name or "").strip()
                       or (user.username or "Player"))


def _me(session, tg):
    return session.query(User).filter(User.telegram_id == tg.id).first()


def _success_line(row):
    """The 50-50 record, or None when the captain has never called one."""
    called = row.fifty50_called or 0
    if not called:
        return None
    won = row.fifty50_won or 0
    return (f"🎲 50-50 overs: {won}/{called} hit "
            f"({round(100.0 * won / called)}%)")


def render_card(user, row, rank):
    """The ``/isplrank`` card for ``user``; ``row`` may be None (never played)."""
    lines = [f"🎾 <b>ISPL STREET LADDER — {_plain(user)}</b>",
             "━━━━━━━━━━━━━━━"]
    if row is None or not row.played:
        rating = row.rating if row is not None else IR.START_RATING
        div, emoji = IR.division_for(rating)
        lines += [f"{emoji} <b>{div}</b> · {rating} rating",
                  "No ranked street matches this season yet.",
                  "",
                  "<i>Play /ispl or /cispl against another captain to climb. "
                  "/isplbot and /sim ISPL are practice — they never rate.</i>",
                  f"<i>Three ranked street matches put you on the board.</i>"]
        return "\n".join(lines)

    div, emoji = IR.division_for(row.rating)
    lines.append(f"{emoji} <b>{div}</b> · <b>{row.rating}</b> rating"
                 + (f" · #{rank} this season" if rank else ""))
    lines.append(f"📊 {row.played} played · {row.wins}W {row.losses}L"
                 + (f" {row.draws}T" if row.draws else ""))
    lines.append(f"⛰️ Season peak {row.peak_rating} · career best {row.career_peak}")
    if row.nines:
        lines.append(f"9️⃣ {row.nines} street run{'s' if row.nines != 1 else ''} "
                     f"into the crowd")
    fifty = _success_line(row)
    if fifty:
        lines.append(fifty)
    nxt = IR.next_division(row.rating)
    if nxt:
        lines.append(f"⬆️ {nxt[2]} points to {nxt[1]} {nxt[0]}")
    if not rank:
        need = IR.MIN_GAMES_FOR_BOARD - row.played
        lines.append(f"🧭 {need} more match{'es' if need != 1 else ''} to reach "
                     f"the board")
    lines += ["", "<i>A forced over-8 50-50 is not counted as a call — only "
              "the challenges you chose to make.</i>",
              "<i>ISPL matches also count for /rank. Street cricket just gets "
              "its own table.</i>"]
    return "\n".join(lines)


def render_board(rows, season_key, me_line=None):
    lines = [f"🎾 <b>ISPL STREET LADDER</b> · {html.escape(season_key)}",
             "━━━━━━━━━━━━━━━"]
    if not rows:
        lines.append("Nobody has reached the board this season yet — "
                     f"{IR.MIN_GAMES_FOR_BOARD} ranked street matches puts you on it.")
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    for rank, row, user in rows:
        _div, emoji = IR.division_for(row.rating)
        tail = f" · {row.nines}×9️⃣" if row.nines else ""
        lines.append(f"{medals.get(rank, f'{rank}.')} {_plain(user)} — "
                     f"<b>{row.rating}</b> {emoji} · {row.wins}W {row.losses}L{tail}")
    if me_line:
        lines += ["", me_line]
    lines += ["", "<i>Divisions: 🥉 Street Rookie · 🥈 Gully Regular 1050 · "
              "🥇 Street Smart 1150 · 🔷 Tape Ball Pro 1250 · "
              "🎾 Gully Master 1350 · 👑 Street Legend 1450</i>",
              "<i>/ispl and /cispl rate. Bot matches and /sim ISPL do not.</i>",
              "<i>This table is the Monthly Street Cricket Championship — "
              "whoever tops it when the month ends is the champion. "
              "/isplrank champions for past months.</i>"]
    return "\n".join(lines)


async def isplrank_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/isplrank [@user|board]`` — a street card, or the season's board."""
    args = [a.lower() for a in (context.args or [])]
    if args and args[0] in CHAMPION_WORDS:
        await _champions(update, context)
        return
    if args and args[0] in BOARD_WORDS:
        await _board(update, context)
        return

    session = get_session()
    try:
        me = _me(session, update.effective_user)
        target = None
        if context.args or (update.message and update.message.reply_to_message):
            target, _reason = resolve_command_target(session, update, context,
                                                     "isplrank")
            if target is None and context.args:
                await update.message.reply_text("❌ I couldn't find that player.")
                return
        user = target or me
        if user is None:
            await update.message.reply_text("❌ Use /debut to start first.")
            return
        row = IR.get_row(session, user.id, create=False)
        rank = IR.rank_of(session, row)
        # A lazy season roll-over may have touched the row.
        session.commit()
        await update.message.reply_text(render_card(user, row, rank),
                                        parse_mode="HTML")
    except Exception:
        session.rollback()
        logger.exception("/isplrank failed")
        await update.message.reply_text("❌ Couldn't load the street ladder card.")
    finally:
        session.close()


async def _board(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = get_session()
    try:
        from services.season_service import current_season_key
        rows = IR.leaderboard(session, limit=15)
        users = {u.id: u for u in session.query(User).filter(
            User.id.in_([r.user_id for r in rows]))} if rows else {}
        ranked = [(i, row, users.get(row.user_id))
                  for i, row in enumerate(rows, start=1)]

        me_line = None
        me = _me(session, update.effective_user)
        if me is not None and me.id not in users:
            mine = IR.get_row(session, me.id, create=False)
            if mine is not None and mine.played:
                place = IR.rank_of(session, mine)
                _div, emoji = IR.division_for(mine.rating)
                me_line = (f"You: <b>{mine.rating}</b> {emoji}"
                           + (f" · #{place}" if place
                              else f" · {IR.MIN_GAMES_FOR_BOARD - mine.played} "
                                   f"more to reach the board"))
        session.commit()
        await update.message.reply_text(
            render_board(ranked, current_season_key(), me_line),
            parse_mode="HTML")
    except Exception:
        session.rollback()
        logger.exception("/isplrank board failed")
        await update.message.reply_text("❌ Couldn't load the street ladder.")
    finally:
        session.close()


def render_champions(rows, month_name=None):
    """Past months' street champions, most recent first."""
    lines = ["🏆 <b>MONTHLY STREET CRICKET CHAMPIONSHIP</b>",
             "━━━━━━━━━━━━━━━"]
    if not rows:
        lines += ["No month has finished yet.",
                  "",
                  "<i>Whoever tops the street ladder when the month ends is "
                  "that month's champion. /isplrank board for the table as it "
                  "stands.</i>"]
        return "\n".join(lines)
    for season_key, row, user in rows:
        name = _plain(user)
        _div, emoji = IR.division_for(row.rating)
        tail = f" · {row.nines}×9️⃣" if row.nines else ""
        lines.append(f"👑 <b>{html.escape(season_key)}</b> — {name} "
                     f"({row.rating} {emoji}, {row.wins}W of {row.played}){tail}")
    lines += ["", "<i>/isplrank board for this month's table — it is the one "
              "the next title is decided on.</i>"]
    return "\n".join(lines)


async def _champions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = get_session()
    try:
        pairs = IR.champions(session)
        users = {u.id: u for u in session.query(User).filter(
            User.id.in_([row.user_id for _key, row in pairs]))} if pairs else {}
        rows = [(key, row, users.get(row.user_id)) for key, row in pairs]
        session.commit()
        await update.message.reply_text(render_champions(rows),
                                        parse_mode="HTML")
    except Exception:
        session.rollback()
        logger.exception("/isplrank champions failed")
        await update.message.reply_text("❌ Couldn't load the championship history.")
    finally:
        session.close()
