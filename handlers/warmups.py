"""Warm-up matches (``services.warmups``): /warmup lists them. One is started with the tournament's command and the word
warmup, as a reply to the other owner, or with the buttons under the list."""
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
        args = getattr(context, "args", None) or []
        if args or getattr(message, "reply_to_message", None) is not None and not private:      # /warmup as a reply is the match itself
            await play_handler(update, context, session, None, args, "warmup")
            return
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
                text += "\n\n" + (f"To play yours: in the group, reply to the other owner with {warmups.how(session, tour)}." + ("" if private else " Or press your match."))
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
        elif action == "pick" and len(rest) == 2 and rest[1].isdigit():
            await _pick(query, context, session, w, asked, int(rest[1]))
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
    await query.answer("The warm-up match is starting.")
    if not await _start(context, session, w, query.message, *((target, host) if w.home_team_id == mine.id else (host, target))):
        return
    try:
        await query.edit_message_reply_markup(None)
    except Exception:
        logger.debug("warm-up button not removed", exc_info=True)


async def _start(context, session, w, message, home, away):
    """Open the setup of this match, the home team's person as host. Says why not, and returns False, when it can't."""
    from handlers import challenge
    try:
        tour = session.get(Tournament, w.tournament_id)
        league, tag = session.get(ChallengeLeague, tour.league_id), warmups.tag_for(session, w)
        ok, error = await challenge.launch_cl_tour_match(
            context, message_obj=message, chat_id=message.chat_id, host=home, target=away,
            league_key=challenge.normalize_challenge_league(league.short_code or league.name), league_name=league.name, league_record=league,
            host_team=tag["names"][0], target_team=tag["names"][1], session=session, warmup=tag)
    except (warmups.Refused, ValueError) as no:
        ok, error = False, escape(str(no))
    if not ok:
        await message.reply_text(error, parse_mode="HTML", disable_web_page_preview=True)
    return ok


# ── The tournament's own command with the word warmup ────────────────

def is_word(text):
    return (text or "").lower().replace("-", "") in ("warmup", "warmups")


def _between(session, tour, one, two):
    """The matches still to play that these two people can play now: ``[(match, whether the first of them is at home)]``."""
    from services.tournament_service import owner_enforced
    left, found = [w for w in warmups.rows(session, tour.id) if w.status == "scheduled"], []
    for w in left:
        home, away = (session.get(TournamentTeam, i) for i in (w.home_team_id, w.team2_id if w.home_team_id == w.team1_id else w.team1_id))
        if home is None or away is None:
            continue
        ways = [(sum(is_team_member(t, p) for t, p in pair), at_home) for at_home, pair in ((True, ((home, one), (away, two))), (False, ((home, two), (away, one)))) if all(_may(t, p) for t, p in pair)]
        if ways:
            sure, at_home = max(ways)
            found.append((sure, w, at_home))
    best = max((sure for sure, _w, _h in found), default=0)      # their own teams before teams that nobody runs
    if found:
        return [(w, at_home) for sure, w, at_home in found if sure == best]
    # Two owners play their own teams only. Without the owner lock, others may take any match, as in the tournament.
    teams = warmups.teams_of(session, tour.id).values()
    owners = all(any(is_team_member(t, person) for t in teams) for person in (one, two))
    return [] if owners or owner_enforced(tour) else [(w, True) for w in left]


async def play_handler(update, context, session, league, args, command):
    """``/thecommand warmup`` as a reply to the other owner, just as a tournament match is started."""
    from handlers import challenge
    message = update.effective_message
    tour = next((t for t in warmups.running(session) if league is None or t.league_id == league.id), None)
    if tour is None:
        await message.reply_text("🔥 No warm-up matches yet. An admin draws them on the website, under Match days.")
        return
    if update.effective_chat.type == "private":
        await message.reply_text("Send this in the tournament group, as a reply to the other team's owner.")
        return
    target = challenge._challenge_target_user(session, update, [a for a in args if not is_word(a)], command)
    said = {challenge._CHALLENGE_TARGET_IS_BOT: "❌ Bot accounts cannot be challenged.", challenge._CHALLENGE_TARGET_IS_SELF: "❌ You cannot challenge yourself.",
            challenge._CHALLENGE_TARGET_NOT_FOUND: "❌ User not found. They need to use /debut first."}
    if target is None or target in said:
        await message.reply_text(said.get(target) or f"🔥 Reply to the other team's owner with /{command}{'' if is_word(command) else ' warmup'}.")
        return
    me = sync_telegram_user(session, update.effective_user)
    if me is None:
        await message.reply_text("❌ Use /debut first.")
        return
    session.commit()
    warmups.heal(session, tour.id)
    session.commit()
    found = _between(session, tour, me.telegram_id, target.telegram_id)
    if not found:
        teams = warmups.teams_of(session, tour.id)
        own = [warmups.line(w, teams) for w in warmups.rows(session, tour.id) if any(i in teams and is_team_member(teams[i], me.telegram_id) for i in (w.team1_id, w.team2_id))]
        await message.reply_text("🔥 You two have no warm-up match left to play."
                                 + ("\n\n<b>Yours</b>\n" + "\n".join(own) if own else "\nSend /warmup to see all of them."), parse_mode="HTML")
        return
    if len(found) == 1:
        w, at_home = found[0]
        await _start(context, session, w, message, *((me, target) if at_home else (target, me)))
        return
    teams = warmups.teams_of(session, tour.id)
    name = lambda i: teams[i].short_name or teams[i].name
    await message.reply_text("🔥 <b>Which warm-up match?</b>", parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton(f"W{w.no} {name(w.team1_id)} v {name(w.team2_id)}"[:60], callback_data=f"{PREFIX}pick:{w.id}:{me.telegram_id}:{target.telegram_id}")] for w, _h in found]))


async def _pick(query, context, session, w, one, two):
    if query.from_user.id != one:
        await query.answer("The one who sent the command chooses.", show_alert=True)
        return
    at_home = next((h for other, h in _between(session, session.get(Tournament, w.tournament_id), one, two) if other.id == w.id), None)
    people = [session.query(User).filter_by(telegram_id=i).first() for i in (one, two)]
    if at_home is None or None in people:
        await query.answer("You two can't play this one any more.", show_alert=True)
        return
    await query.answer()
    if await _start(context, session, w, query.message, *(people if at_home else people[::-1])):
        try:
            await query.edit_message_reply_markup(None)
        except Exception:
            logger.debug("warm-up button not removed", exc_info=True)
