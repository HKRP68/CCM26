"""/mtest and /cmtest: the CMU Mini Test Championship.

Two innings a side in three lengths (``services.mtest_rules``):

  /mtest [5|10|20] @user    your own roster, through the /letsplay lobby
  /cmtest [5|10|20] @user   league teams, through the /cispl lobby
  /mtest final              the month's Grand Final, for the top two only

The match itself is ``handlers.mtest_play``; the table is ``handlers.mtc``.
"""

import logging

from telegram import Update
from telegram.ext import ContextTypes

from database import get_session
from services import mtest_rules as R

logger = logging.getLogger(__name__)

USAGE = (
    "🏏 <b>CMU Mini Test Championship</b>\n"
    "Two innings each. Reply to your opponent or tag them:\n\n"
    "• <code>/mtest @user</code> · Mini, 5 overs and 5 wickets an innings\n"
    "• <code>/mtest 10 @user</code> · Classic, 10 overs and 7 wickets\n"
    "• <code>/mtest 20 @user</code> · Grand, 20 overs and 10 wickets\n"
    "• <code>/cmtest @user</code> · the same three with league teams\n"
    "• <code>/mtest final</code> · the Grand Final, for the month's top two\n\n"
    "Table: /mtctable · Ladder: /mtcrank · Stats: /mtcstats · Honours: /mtchonours")

_WORDS = {"mini": "mini", "classic": "classic", "grand": "grand",
          **{str(f["overs"]): key for key, f in R.FORMATS.items()}}


def parse_format(words):
    """``(format key or "final" or None, the other words)``. No format: Mini.

    ``None`` means a number was typed that is not a Test length.
    """
    words = list(words or [])
    if not words:
        return "mini", words
    first = words[0].lower()
    if first == "final":
        return "final", words[1:]
    if first in _WORDS:
        return _WORDS[first], words[1:]
    if first.isdigit() and len(first) <= 2:         # longer numbers are user ids
        return None, words[1:]
    return "mini", words


async def mtest_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/mtest [5|10|20|final] @user``."""
    from handlers.letsplay import letsplay_handler
    fmt, context.args = parse_format(context.args)
    if fmt is None:
        await update.effective_message.reply_text(
            "A Test is 5, 10 or 20 overs an innings.\n\n" + USAGE, parse_mode="HTML")
        return
    if fmt != "final":
        await letsplay_handler(update, context, test={"fmt": fmt})
        return
    final, why = _final_for(update.effective_user.id)
    if final is None:
        await update.effective_message.reply_text(why, parse_mode="HTML")
        return
    await letsplay_handler(update, context, test=final)


def _final_for(tg_id):
    """``(lobby options, None)`` for a finalist, else ``(None, why not)``."""
    from models import User
    from services import mtc_service
    session = get_session()
    try:
        user = session.query(User).filter(User.telegram_id == tg_id).first()
        if user is None:
            return None, "Do /debut first."
        mtc_service.roll(session)
        session.commit()
        season = mtc_service.pending_final(session, user.id)
        if season is None:
            return None, ("You have no Grand Final to play. The top two of each month's "
                          "table meet in one: see /mtctable.")
        other = season.runner_up_id if season.leader_id == user.id else season.leader_id
        return {"fmt": "grand", "final": season.season_key, "guest_user_id": other}, None
    finally:
        session.close()


async def cmtest_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/cmtest [5|10|20] @user``: the host picks a league, then each picks a team."""
    from handlers import challenge as ch
    message = update.effective_message
    fmt, words = parse_format(context.args)
    if fmt in (None, "final"):
        await message.reply_text(
            "The Grand Final is played with your own team: /mtest final." if fmt else
            "A Test is 5, 10 or 20 overs an innings.\n\n" + USAGE, parse_mode="HTML")
        return
    session = get_session()
    try:
        target = ch._challenge_target_user(session, update, words, "cmtest")
        problem = {ch._CHALLENGE_TARGET_IS_BOT: "Bot accounts cannot be challenged.",
                   ch._CHALLENGE_TARGET_IS_SELF: "You cannot challenge yourself.",
                   ch._CHALLENGE_TARGET_NOT_FOUND:
                       "User not found. They need to use /debut first."}.get(target)
        if target is None or problem:
            await message.reply_text(f"❌ {problem}" if problem else USAGE, parse_mode="HTML")
            return
        challenger = ch.sync_telegram_user(session, update.effective_user)
        if not challenger:
            await message.reply_text("❌ Use /debut first.")
            return
        leagues = ch._street_leagues(session)
        if not leagues:
            await message.reply_text("❌ No league has teams and players yet.")
            return
        await ch._send_league_team_picker(
            update, context, challenger=challenger, target=target, league_key="cmtest",
            league_name="CMU Test", league_record=None, teams=[], session=session,
            overs=2 * R.spec(fmt)["overs"], ball_format="T20", multi_leagues=leagues,
            host_picks_league=True, mtest=fmt)
    except Exception:
        logger.exception("/cmtest failed")
        await message.reply_text("⚠️ Couldn't start the match. Try again.")
    finally:
        session.close()
