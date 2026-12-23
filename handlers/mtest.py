"""/test, /ctest, /mtest and /cmtest: Test cricket in CMU.

Two innings a side. Classic Tests (``services.fiveday_rules``) last five days and
are played a spell at a time, Mini Tests (``services.mtest_rules``) over by over:

  /test [30|40|50|60] @user   Classic Test with your own roster
  /ctest [30|40|50|60] @user  Classic Test with league teams
  /mtest [5|10|20] @user      Mini Test with your own roster
  /cmtest [5|10|20] @user     Mini Test with league teams
  /mtest final                the month's Grand Final, for the top two only

Own rosters use the /letsplay lobby and league teams the /cispl one. The match
itself is ``handlers.mtest_play``; the table is ``handlers.mtc``.
"""

import logging

from telegram import Update
from telegram.ext import ContextTypes

from database import get_session
from services import fiveday_rules as D
from services import mtest_rules as R

logger = logging.getLogger(__name__)

_LINKS = "Table: /mtctable · Ladder: /mtcrank · Stats: /mtcstats · Honours: /mtchonours"

USAGE = (
    "🏏 <b>CMU Mini Test Championship</b>\n"
    "Two innings each. Reply to your opponent or tag them:\n\n"
    + "\n".join(f"• <code>/mtest {f['overs']} @user</code> · {f['label']}, {f['overs']} overs "
                f"and {f['wickets']} wickets an innings" for f in R.FORMATS.values())
    + "\n• <code>/cmtest @user</code> · the same three with league teams\n"
    "• <code>/mtest final</code> · the Grand Final, for the month's top two\n\n"
    "Five days of Test cricket: /test\n" + _LINKS)

CLASSIC_USAGE = (
    "🏏 <b>CMU Classic Test</b>\n"
    "Five days, two innings each, 10 wickets, a real draw. Reply to your opponent or tag "
    "them, and choose the overs in a day:\n\n"
    + "\n".join(f"• <code>/test {n} @user</code> · {n} overs a day"
                + (" (the usual)" if n == D.DEFAULT_PER_DAY else "") for n in D.PER_DAY)
    + "\n• <code>/ctest 40 @user</code> · the same four with league teams\n\n"
    "You play a spell at a time: two bowlers and a secret plan against a batting tempo. "
    "Watch the clock, the weather and the pitch.\n\n"
    "Shorter Tests: /mtest · Instant one: <code>/sim Test 40</code>\n" + _LINKS)

#: The ten-over Test was called Classic before the five-day one took the name.
_WORDS = {"mini": "mini", "major": "classic", "classic": "classic", "grand": "grand",
          **{str(f["overs"]): key for key, f in R.FORMATS.items()}}
_WRONG_LENGTH = "A Test is 5, 10 or 20 overs an innings.\n\n" + USAGE
_WRONG_DAY = "A day is 30, 40, 50 or 60 overs.\n\n" + CLASSIC_USAGE


def usage(fmt):
    return CLASSIC_USAGE if D.is_fiveday(fmt) else USAGE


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


def parse_day(words):
    """:func:`parse_format` for a Classic Test: the number is the overs in a day."""
    words, usual = list(words or []), D.key_for(D.DEFAULT_PER_DAY)
    if not words or not words[0].isdigit() or len(words[0]) > 2:
        return usual, words
    n = int(words[0])
    return (D.key_for(n) if n in D.PER_DAY else None), words[1:]


async def test_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/test [30|40|50|60] @user``."""
    from handlers.letsplay import letsplay_handler
    fmt, context.args = parse_day(context.args)
    if fmt is None:
        await update.effective_message.reply_text(_WRONG_DAY, parse_mode="HTML")
        return
    await letsplay_handler(update, context, test={"fmt": fmt})


async def mtest_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/mtest [5|10|20|final] @user``."""
    from handlers.letsplay import letsplay_handler
    fmt, context.args = parse_format(context.args)
    if fmt is None:
        await update.effective_message.reply_text(_WRONG_LENGTH, parse_mode="HTML")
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


async def ctest_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/ctest [30|40|50|60] @user``."""
    fmt, words = parse_day(context.args)
    if fmt is None:
        await update.effective_message.reply_text(_WRONG_DAY, parse_mode="HTML")
        return
    await _league_test(update, context, fmt, words, "ctest", "Classic Test")


async def cmtest_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/cmtest [5|10|20] @user``."""
    fmt, words = parse_format(context.args)
    if fmt in (None, "final"):
        await update.effective_message.reply_text(
            "The Grand Final is played with your own team: /mtest final." if fmt else
            _WRONG_LENGTH, parse_mode="HTML")
        return
    await _league_test(update, context, fmt, words, "cmtest", "CMU Test")


async def _league_test(update, context, fmt, words, command, title):
    """The host picks a league, then each captain picks one of its teams."""
    from handlers import challenge as ch
    message = update.effective_message
    session = get_session()
    try:
        target = ch._challenge_target_user(session, update, words, command)
        problem = {ch._CHALLENGE_TARGET_IS_BOT: "Bot accounts cannot be challenged.",
                   ch._CHALLENGE_TARGET_IS_SELF: "You cannot challenge yourself.",
                   ch._CHALLENGE_TARGET_NOT_FOUND:
                       "User not found. They need to use /debut first."}.get(target)
        if target is None or problem:
            await message.reply_text(f"❌ {problem}" if problem else usage(fmt),
                                     parse_mode="HTML")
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
            update, context, challenger=challenger, target=target, league_key=command,
            league_name=title, league_record=None, teams=[], session=session,
            overs=R.side_overs(fmt), ball_format="T20", multi_leagues=leagues,
            host_picks_league=True, mtest=fmt)
    except Exception:
        logger.exception("/%s failed", command)
        await message.reply_text("⚠️ Couldn't start the match. Try again.")
    finally:
        session.close()
