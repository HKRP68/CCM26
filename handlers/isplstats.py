"""``/isplstats`` — the ISPL street leaderboards.

Three boards, because street cricket has three things no ordinary scorecard
records: nines hit into the crowd, 50-50 overs defended, and tape-ball spells.
The figures are collected per match by ``services/ispl_stats_service.py``.

    /isplstats            the street-runs board
    /isplstats fifty50    the 50-50 board (also `5050`, `50`)
    /isplstats tape       the tape-ball board
    /isplstats mine       your own squads only
    /isplstats <name>     one cricketer's street card
"""

import html
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from database import get_session
from models import User
from services import ispl_stats_service as IS

logger = logging.getLogger(__name__)

#: What a player may type for each board.
BOARD_WORDS = {
    "nines": {"nines", "nine", "9", "9s", "street", "streetruns", "runs"},
    "fifty50": {"fifty50", "5050", "50", "50-50", "fifty", "challenge"},
    "tape": {"tape", "tapeball", "tape-ball", "specialists", "bowling"},
}
MINE_WORDS = {"mine", "me", "my", "squad", "mysquad"}

BOARD_BLURB = {
    "nines": "9️⃣ Balls hit clean over the fence into the crowd — 9 runs each.",
    "fifty50": ("🎲 50-50 overs where the bowler held the batting side under "
                "the target. Ranked on how many, not on a percentage: "
                "defending your only one proves nothing."),
    "tape": ("🎾 Tape-ball spells. Ranked on wickets, then on runs conceded — "
             "the ball skids, so the ones who master it stand out."),
}


def _esc(text):
    return html.escape(str(text or ""))


def _board_kind(word):
    word = (word or "").lower()
    for kind, words in BOARD_WORDS.items():
        if word in words:
            return kind
    return None


def _rows_keyboard(active, mine):
    """Tabs across the three boards, the active one marked."""
    suffix = "_mine" if mine else ""
    row = []
    for kind, label in IS.BOARDS.items():
        mark = "• " if kind == active else ""
        short = {"nines": "9️⃣ Nines", "fifty50": "🎲 50-50",
                 "tape": "🎾 Tape ball"}[kind]
        row.append(InlineKeyboardButton(f"{mark}{short}",
                                        callback_data=f"isplst_{kind}{suffix}"))
    return InlineKeyboardMarkup([row])


def render_board(kind, rows, mine=False):
    scope = " · your squads" if mine else ""
    lines = [f"🎾 <b>ISPL — {_esc(IS.BOARDS[kind]).upper()}</b>{scope}",
             "━━━━━━━━━━━━━━━"]
    if not rows:
        lines += ["Nothing on this board yet.",
                  "",
                  "<i>Play /ispl or /cispl — street figures are recorded from "
                  "every completed ISPL match.</i>"]
        return "\n".join(lines)

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    for place, row in enumerate(rows, start=1):
        head = medals.get(place, f"{place}.")
        name = _esc(row["name"])
        if kind == "nines":
            figure = (f"<b>{row['nines']}</b>×9️⃣ "
                      f"<i>({row['matches']} match"
                      f"{'es' if row['matches'] != 1 else ''})</i>")
        elif kind == "fifty50":
            rate = IS.fifty50_rate(row)
            figure = (f"<b>{row['fifty50_defended']}</b>/"
                      f"{row['fifty50_bowled']} defended"
                      + (f" <i>({rate}%)</i>" if rate is not None else ""))
        else:
            economy = IS.tape_economy(row)
            figure = (f"<b>{row['tape_wickets']}</b>w in {row['tape_overs']} "
                      f"tape over{'s' if row['tape_overs'] != 1 else ''}"
                      + (f" <i>({economy} rpo)</i>" if economy is not None else ""))
        lines.append(f"{head} {name} — {figure}")

    lines += ["", f"<i>{BOARD_BLURB[kind]}</i>"]
    if not mine:
        lines.append("<i>/isplstats mine for your own squads only.</i>")
    return "\n".join(lines)


def render_player(row):
    """One cricketer's street card."""
    if not row:
        return None
    lines = [f"🎾 <b>{_esc(row['name'])} — ISPL STREET RECORD</b>",
             "━━━━━━━━━━━━━━━",
             f"📊 {row['matches']} ISPL match"
             f"{'es' if row['matches'] != 1 else ''} with a street figure"]
    if row["nines"]:
        lines.append(f"9️⃣ {row['nines']} street run"
                     f"{'s' if row['nines'] != 1 else ''} into the crowd")
    if row["fifty50_bowled"]:
        rate = IS.fifty50_rate(row)
        lines.append(f"🎲 50-50 overs: {row['fifty50_defended']} defended of "
                     f"{row['fifty50_bowled']} bowled ({rate}%)")
    if row["tape_overs"]:
        economy = IS.tape_economy(row)
        lines.append(f"🎾 Tape ball: {row['tape_overs']} over"
                     f"{'s' if row['tape_overs'] != 1 else ''}, "
                     f"{row['tape_wickets']}w for {row['tape_runs']} "
                     f"({economy} rpo)")
    lines += ["", "<i>Only street figures are here — ordinary batting and "
              "bowling is on /playerstats.</i>"]
    return "\n".join(lines)


async def isplstats_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/isplstats [board|mine|<player name>]``."""
    args = list(context.args or [])
    words = [a.lower() for a in args]
    mine = any(word in MINE_WORDS for word in words)
    kind = next((k for k in (_board_kind(w) for w in words) if k), None)

    # Anything left that is not a board word or "mine" is a player's name.
    leftover = [a for a, w in zip(args, words)
                if w not in MINE_WORDS and _board_kind(w) is None]
    if leftover and kind is None and not mine:
        await _player(update, context, " ".join(leftover))
        return

    await _board(update, context, kind or "nines", mine)


async def _board(update, context, kind, mine, query=None):
    session = get_session()
    try:
        user_id = None
        if mine:
            tg = update.effective_user
            me = session.query(User).filter(User.telegram_id == tg.id).first()
            if me is None:
                await (query.answer("Use /debut to start first.", show_alert=True)
                       if query else
                       update.message.reply_text("❌ Use /debut to start first."))
                return
            user_id = me.id
        rows = IS.board(session, kind, user_id=user_id)
        text = render_board(kind, rows, mine=mine)
        markup = _rows_keyboard(kind, mine)
        if query is not None:
            await query.edit_message_text(text, parse_mode="HTML",
                                          reply_markup=markup)
        else:
            await update.message.reply_text(text, parse_mode="HTML",
                                            reply_markup=markup)
    except Exception:
        logger.exception("/isplstats board failed")
        message = "❌ Couldn't load the street boards."
        if query is not None:
            await query.answer(message, show_alert=True)
        else:
            await update.message.reply_text(message)
    finally:
        session.close()


async def _player(update, context, name):
    session = get_session()
    try:
        from services import player_cache
        matches = player_cache.search_by_name(name, limit=1)
        if not matches:
            await update.message.reply_text(
                f"❌ No player matched “{_esc(name)}”.", parse_mode="HTML")
            return
        row = IS.player_card(session, matches[0]["id"])
        if not row:
            await update.message.reply_text(
                f"🎾 <b>{_esc(matches[0]['name'])}</b> has no ISPL street "
                "record yet — no nines, no tape-ball overs, no 50-50 overs.",
                parse_mode="HTML")
            return
        await update.message.reply_text(render_player(row), parse_mode="HTML")
    except Exception:
        logger.exception("/isplstats player failed")
        await update.message.reply_text("❌ Couldn't load that street record.")
    finally:
        session.close()


async def isplstats_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``isplst_<kind>[_mine]`` — switch boards in place."""
    query = update.callback_query
    await query.answer()
    data = (query.data or "")[len("isplst_"):]
    mine = data.endswith("_mine")
    kind = data[:-len("_mine")] if mine else data
    await _board(update, context, kind if kind in IS.BOARDS else "nines",
                 mine, query=query)
