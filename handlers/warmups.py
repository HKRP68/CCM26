"""/warmup: the warm-up matches of a tournament, and starting one (``services.warmups``)."""
from html import escape
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from database import get_session
from models import ChallengeLeague, Tournament, TournamentTeam, TournamentWarmup, User
from services import warmups
from services.telegram_user_service import sync_telegram_user
from services.tournament_service import is_team_member, team_member_ids

logger = logging.getLogger(__name__)
PREFIX = "wu:"


def _may(team, person):
    """Its owner or a co-owner; anybody when nobody runs it, as in the tournament itself."""
    return is_team_member(team, person) or not team_member_ids(team)


def _person(tg, name):
    return f'<a href="tg://user?id={int(tg)}">{escape(name or "Owner")}</a>'


async def warmup_handler(update, context):
    message, private = update.effective_message, update.effective_chat.type == "private"
    session = get_session()
    try:
        tours = warmups.running(session)
        here = [t for t in tours if t.announce_chat_id == update.effective_chat.id] or tours
        if not here:
            await message.reply_text("🔥 No warm-up matches yet. An admin draws them on the website, under Match days.")
            return
        for tour in here[:3]:
            warmups.heal(session, tour.id)
            session.commit()
            left = [w for w in warmups.rows(session, tour.id) if w.status == "scheduled"]
            buttons = [InlineKeyboardButton(f"▶️ Play W{w.no}", callback_data=f"{PREFIX}ask:{w.id}") for w in left]
            keyboard = InlineKeyboardMarkup([buttons[i:i + 3] for i in range(0, len(buttons), 3)]) if buttons and not private else None
            text = warmups.words(session, tour)
            if left:
                text += "\n\n" + ("Send /warmup in the tournament group to play yours." if private else "Both owners here? Press your match.")
            await message.reply_text(text, parse_mode="HTML", reply_markup=keyboard)
    finally:
        session.close()


async def warmup_callback(update, context):
    """``wu:ask:{id}``: I am ready. ``wu:go:{id}:{who asked}``: so am I, start it."""
    query = update.callback_query
    try:
        _, action, warmup_id, *rest = query.data.split(":")
        warmup_id, asked = int(warmup_id), int(rest[0]) if rest else None
    except (ValueError, IndexError):
        await query.answer()
        return
    session = get_session()
    try:
        warmups.heal(session)
        session.commit()
        w = session.get(TournamentWarmup, warmup_id)
        if w is None or w.status != "scheduled":
            await query.answer("This warm-up match has been played, is on now, or was removed. Send /warmup for the list.", show_alert=True)
            return
        teams = [session.get(TournamentTeam, i) for i in (w.team1_id, w.team2_id)]
        if None in teams:
            await query.answer("One of the teams isn't in the tournament any more.", show_alert=True)
            return
        me = query.from_user
        if action == "ask":
            await _ask(query, session, w, teams, me)
        elif action == "go" and asked:
            await _go(query, context, session, w, teams, me, asked)
        else:
            await query.answer()
    finally:
        session.close()


async def _ask(query, session, w, teams, me):
    own = next((t for t in teams if is_team_member(t, me.id)), None) or next((t for t in teams if _may(t, me.id)), None)
    if own is None:
        await query.answer("Only the owners of these two teams can start it.", show_alert=True)
        return
    if sync_telegram_user(session, me) is None:
        await query.answer("Use /debut first.", show_alert=True)
        return
    session.commit()
    other = teams[1] if own is teams[0] else teams[0]
    names = dict(session.query(User.telegram_id, User.first_name).filter(User.telegram_id.in_(team_member_ids(other) or [0])))
    called = ", ".join(_person(tg, names.get(tg)) for tg in team_member_ids(other)) or f"Whoever plays {escape(other.name)}"
    await query.answer()
    await query.message.reply_text(
        f"🔥 <b>Warm-up match {w.no}</b>\n{escape(teams[0].name)} v {escape(teams[1].name)}\n\n✅ {_person(me.id, me.first_name)} is ready for {escape(own.name)}.\n"
        f"{called}: press the button when you are ready too.", parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"✅ Play for {other.name}"[:60], callback_data=f"{PREFIX}go:{w.id}:{me.id}")]]))


async def _go(query, context, session, w, teams, me, asked):
    from handlers import challenge
    if me.id == asked:
        await query.answer("Now the other team's owner has to press it.", show_alert=True)
        return
    first = next((t for t in teams if is_team_member(t, asked)), None)
    mine = next((t for t in teams if t is not first and is_team_member(t, me.id)), None) or next((t for t in teams if t is not first and _may(t, me.id)), None)
    first = first or next((t for t in teams if t is not mine and _may(t, asked)), None)
    if mine is None or first is None:
        await query.answer("Only the other team's owner or co-owner can press this.", show_alert=True)
        return
    host, target = session.query(User).filter_by(telegram_id=asked).first(), sync_telegram_user(session, me)
    if host is None or target is None:
        await query.answer("Use /debut first.", show_alert=True)
        return
    session.commit()
    if w.home_team_id == mine.id:
        host, target = target, host
    await query.answer("The warm-up match is starting.")
    try:
        tour = session.get(Tournament, w.tournament_id)
        league, tag = session.get(ChallengeLeague, tour.league_id), warmups.tag_for(session, w)
        ok, error = await challenge.launch_cl_tour_match(
            context, message_obj=query.message, chat_id=query.message.chat_id, host=host, target=target,
            league_key=challenge.normalize_challenge_league(league.short_code or league.name), league_name=league.name, league_record=league,
            host_team=tag["names"][0], target_team=tag["names"][1], session=session, warmup=tag)
    except (warmups.Refused, ValueError) as no:
        ok, error = False, escape(str(no))
    if not ok:
        await query.message.reply_text(error, parse_mode="HTML", disable_web_page_preview=True)
        return
    try:
        await query.edit_message_reply_markup(None)
    except Exception:
        logger.debug("warm-up button not removed", exc_info=True)
