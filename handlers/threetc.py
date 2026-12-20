"""3-Team Cricket (3TC) — lobby, squad source and Playing XI selection.

Three captains, one match. This module gets three players into a draft, settles
where their squads come from, lets each pick a franchise team and a Playing XI,
and hands the finished draft to :mod:`handlers.threetc_play`, which plays it
over by over.

Join order determines franchise picks. Standard CMU games bat in that
order. 3TC Classic draws the opening order after all three eights lock in.

Reuse: the Challenge League selection helpers in :mod:`handlers.challenge` are
side-generic (see ``_side_team_name`` there), so the squad loading, the XI
keyboard, the XI card and the league rulebook are shared verbatim with ``/cipl``
rather than reimplemented. Only the things that are two-team *by nature* — the
readiness check, the status card, the turn pointer — are written here.
"""

import asyncio
import logging
import os
import random
from datetime import datetime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from database import get_session
from services import xi_rules
from services.ranked_service import MIN_RANKED_OVERS
from services.match_constants import PITCH_TYPES
from services.telegram_user_service import sync_telegram_user
from services.xi_memory_service import load_last_xi

from handlers import challenge as ch
from handlers.match import (
    _active_cric_match_in_chat,
    _active_match_for_user,
    _active_match_in_chat,
    _chat_busy_message,
    _mention,
    _user_busy_message,
    _user_label,
)

logger = logging.getLogger(__name__)

# ── Format ──────────────────────────────────────────────────────────
SIDES = ("p1", "p2", "p3")
NUM_TEAMS = len(SIDES)

DEFAULT_OVERS = 6          # 6 per innings = an 18-over CMU match
MIN_OVERS = 1
MAX_OVERS = 20

DRAFT_EXPIRE = int(os.getenv("THREETC_DRAFT_EXPIRE_SECONDS", "900"))

SRC_LEAGUE = "league"
SRC_ROSTER = "roster"

PHASE_LOBBY = "lobby"      # waiting for three captains
PHASE_SOURCE = "source"    # host choosing where squads come from
PHASE_LEAGUE = "league"    # host chooses a shared Challenge League
PHASE_TEAM = "team"        # turn-based franchise pick (league mode only)
PHASE_XI = "xi"            # each captain picks eleven
PHASE_PITCH = "pitch"      # host picks the pitch
PHASE_READY = "ready"      # Start Match
PHASE_DONE = "done"        # handed to threetc_play


# ════════════════════════════════════════════════════════════════════
# Draft storage
# ════════════════════════════════════════════════════════════════════

def _draft_key(draft_id):
    return f"tc_draft_{draft_id}"


def _chat_key(chat_id):
    return f"tc_draft_chat_{chat_id}"


def get_draft(ctx, draft_id):
    return ctx.bot_data.get(_draft_key(draft_id))


def active_draft_in_chat(ctx, chat_id):
    """The live 3TC draft in this chat, if any (and tidy a stale pointer)."""
    draft_id = ctx.bot_data.get(_chat_key(chat_id))
    if not draft_id:
        return None
    draft = ctx.bot_data.get(_draft_key(draft_id))
    if draft is None:
        ctx.bot_data.pop(_chat_key(chat_id), None)
    return draft


def _release(ctx, draft):
    """Drop the draft and its per-chat lock."""
    if not draft:
        return
    ctx.bot_data.pop(_draft_key(draft["draft_id"]), None)
    chat_key = _chat_key(draft["chat_id"])
    if ctx.bot_data.get(chat_key) == draft["draft_id"]:
        ctx.bot_data.pop(chat_key, None)


def _track_msg(draft, message):
    """Remember a setup message so the launch can clear the chatter."""
    if message is None:
        return
    try:
        draft.setdefault("setup_msg_ids", []).append(message.message_id)
    except Exception:
        pass


# ════════════════════════════════════════════════════════════════════
# Participants
# ════════════════════════════════════════════════════════════════════

def filled_sides(draft):
    """Side keys that have a captain, in batting order."""
    return [s for s in SIDES if (draft.get(s) or {}).get("tg_id") is not None]


def is_full(draft):
    return len(filled_sides(draft)) == NUM_TEAMS


def side_for_user(draft, tg_id):
    """Which side this Telegram id captains, or None."""
    for side in SIDES:
        if (draft.get(side) or {}).get("tg_id") == tg_id:
            return side
    return None


def _next_free_side(draft):
    for side in SIDES:
        if (draft.get(side) or {}).get("tg_id") is None:
            return side
    return None


def side_label(draft, side):
    return (draft.get(side) or {}).get("name") or side.upper()


def _side_mention(draft, side):
    info = draft.get(side) or {}
    return _mention(info.get("tg_id"), ch._esc(info.get("name") or side.upper()))


# ════════════════════════════════════════════════════════════════════
# Readiness (three-sided — cannot reuse the two-sided helpers)
# ════════════════════════════════════════════════════════════════════

def teams_chosen(draft):
    """True when every captain has a franchise (league mode)."""
    return all(draft.get(f"{s}_team") for s in SIDES)


def xi_ready(draft):
    """True when all three XIs are confirmed."""
    sel = draft.get("xi_selections") or {}
    return all(sel.get(s, {}).get("confirmed") for s in SIDES)


def _turn_side(draft):
    return draft.get("turn")


def _advance_turn(draft):
    """Move the pick to the next captain; None once everyone has picked."""
    order = filled_sides(draft)
    cur = draft.get("turn")
    if cur in order:
        idx = order.index(cur) + 1
        draft["turn"] = order[idx] if idx < len(order) else None
    else:
        draft["turn"] = None
    return draft["turn"]


# ════════════════════════════════════════════════════════════════════
# Cards
# ════════════════════════════════════════════════════════════════════

def _size(draft):
    return 8 if draft.get("classic") else 11


def _overs_line(draft):
    if draft.get("classic"):
        return "3TC Classic · 6 + 6 overs each · 36 overs · Ranked eligible"
    overs = draft["overs"]
    label = "Ranked eligible" if overs >= MIN_RANKED_OVERS else "Unranked"
    return (f"{overs} over{'s' if overs != 1 else ''} each · "
            f"{overs * NUM_TEAMS} overs total · {label}")


def lobby_text(draft):
    """The join card: who is in, who is missing, and the rules in brief."""
    lines = [
        "🏏 <b>3-TEAM CRICKET (3TC)</b>",
        "",
        f"🎯 <b>Format:</b> {_overs_line(draft)}",
        "• Each team bats <b>one innings</b>. The other two <b>share the "
        "bowling</b>, alternating overs.",
        "• <b>Most runs wins</b> — ties break on fewer wickets, then fewer balls.",
        "• Batting order = the order you join.",
        "",
        "<b>Captains</b>",
    ]
    if draft.get("classic"):
        lines = [
            "🏏 <b>3TC CLASSIC · SOLIDARITY CUP</b>", "",
            "3 teams of 8 · 36 overs · Ranked eligible",
            "• A draw sets the first batting, bowling and dugout roles.",
            "• Bat six overs against each opponent. Keep your score and wickets.",
            "• The half-time leader bats first after the break.",
            "• Three overs per bowler. The last batter scores in pairs.",
            "", "<b>Captains</b>"]
    else:
        lines.insert(-1, "South African format · /3tcclassic\n")
    for idx, side in enumerate(SIDES, start=1):
        info = draft.get(side) or {}
        if info.get("tg_id") is not None:
            slot = "" if draft.get("classic") else f" — bats #{idx}"
            lines.append(f"{idx}. {_side_mention(draft, side)}{slot}")
        else:
            lines.append(f"{idx}. <i>open slot</i>")
    missing = NUM_TEAMS - len(filled_sides(draft))
    if missing:
        reserved = draft.get("reserved") or []
        who = (" (reserved for " + ", ".join(_mention(t, "player") for t in reserved) + ")"
               if reserved else "")
        lines += ["", f"⏳ Waiting for <b>{missing}</b> more captain"
                      f"{'s' if missing != 1 else ''}{who} — tap <b>Join</b>."]
    return "\n".join(lines)


def lobby_keyboard(draft):
    rows = []
    if not is_full(draft):
        rows.append([InlineKeyboardButton(
            "➕ Join", callback_data=f"tc_join_{draft['draft_id']}")])
    rows.append([InlineKeyboardButton(
        "❌ Cancel", callback_data=f"tc_cancel_{draft['draft_id']}")])
    return InlineKeyboardMarkup(rows)


def source_keyboard(draft):
    did = draft["draft_id"]
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🏆 League teams",
                              callback_data=f"tc_source_{did}_{SRC_LEAGUE}")],
        [InlineKeyboardButton("👤 Our own squads",
                              callback_data=f"tc_source_{did}_{SRC_ROSTER}")],
        [InlineKeyboardButton("❌ Cancel", callback_data=f"tc_cancel_{did}")],
    ])


def source_text(draft):
    if draft.get("classic"):
        return ("🏏 <b>3TC Classic · Choose squads</b>\n\n"
                "Pick a different franchise each or bring your own rosters. "
                "All three captains select eight players in batting order.")
    return (
        "🏏 <b>3TC — squad source</b>\n\n"
        f"{_side_mention(draft, 'p1')}, choose what the three teams play with:\n\n"
        "🏆 <b>League teams</b> — each captain picks a franchise and an XI from "
        "its squad (no card traits).\n"
        "👤 <b>Our own squads</b> — each captain brings their own Playing XI, "
        "traits included."
    )


def _league_options(team_size=11):
    """Fetch actual Challenge Data, including stable IDs, in one query.

    A built-in name, a fantasy league, or a team with too few
    assignments cannot fill the Challenge XI picker.
    """
    from sqlalchemy import func
    from models import ChallengeLeague as League, ChallengeTeam as Team, ChallengePlayer

    session = get_session()
    try:
        sizes = (session.query(ChallengePlayer.team_id)
                 .group_by(ChallengePlayer.team_id)
                 .having(func.count(ChallengePlayer.id) >= team_size).subquery())
        rows = (session.query(League, Team)
                .join(Team, Team.league_id == League.id)
                .join(sizes, sizes.c.team_id == Team.id)
                .filter(League.is_active.is_(True), Team.is_active.is_(True))
                .order_by(League.sort_order, League.name, League.id,
                          Team.sort_order, Team.name))
        options = {}
        for league, team in rows:
            if not team.name.strip():
                continue
            if league.id not in options:
                rule = xi_rules.resolve_overseas_rule(league)
                if team_size == 8 and not rule.disabled and rule.limits[0] > 8:
                    continue
                key = ch.normalize_challenge_league(league.short_code or league.name)
                options[league.id] = dict(
                    league_key=key, league_id=league.id, league_name=league.name.strip(),
                    command=ch.normalize_challenge_league(league.command),
                    teams=[], team_codes={}, team_ids={})
                if team_size == 8:
                    options[league.id].update(ch._league_rule_config(rule))
            item = options[league.id]
            item["teams"].append(team.name)
            item["team_ids"][team.name] = team.id
            item["team_codes"][team.name] = (
                (team.short_name or "").strip().upper() or ch._team_short_code(team.name))
        return {k: v for k, v in options.items() if len(v["teams"]) >= NUM_TEAMS}
    finally:
        session.close()


_LEAGUES_PER_PAGE = 10


def league_keyboard(draft):
    did = draft["draft_id"]
    options = list(draft["league_options"].items())
    start = draft["league_page"] * _LEAGUES_PER_PAGE
    rows = [[InlineKeyboardButton(f"{name[:48]} · {count} teams",
                                 callback_data=f"tc_league_{did}_{lid}")]
            for lid, (name, count) in options[start:start + _LEAGUES_PER_PAGE]]
    nav = []
    if start:
        nav.append(InlineKeyboardButton("‹ Previous", callback_data=f"tc_league_{did}_prev"))
    if start + _LEAGUES_PER_PAGE < len(options):
        nav.append(InlineKeyboardButton("Next ›", callback_data=f"tc_league_{did}_next"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton("‹ Squads", callback_data=f"tc_league_{did}_squads"),
                 InlineKeyboardButton("❌ Cancel", callback_data=f"tc_cancel_{did}")])
    return InlineKeyboardMarkup(rows)


def team_keyboard(draft):
    """Franchise picker for the captain whose turn it is (3TC callbacks)."""
    did = draft["draft_id"]
    taken = {draft.get(f"{s}_team") for s in SIDES if draft.get(f"{s}_team")}
    codes = draft.get("team_codes") or {}
    rows, row = [], []
    for team in draft.get("teams") or []:
        if team in taken:
            continue          # a franchise can only be used once in a 3TC match
        data = f"tc_team_{did}_{draft['league_id']}_{draft['team_ids'][team]}"
        row.append(InlineKeyboardButton(codes.get(team) or team, callback_data=data))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if not taken:
        rows.append([InlineKeyboardButton("‹ Leagues", callback_data=f"tc_league_{did}_back")])
    rows.append([InlineKeyboardButton("❌ Cancel", callback_data=f"tc_cancel_{did}")])
    return InlineKeyboardMarkup(rows)


def team_prompt(draft):
    side = _turn_side(draft)
    picked = [f"{ch._esc(draft[f'{s}_team'])} — {_side_mention(draft, s)}"
              for s in SIDES if draft.get(f"{s}_team")]
    lines = [f"🏆 <b>3TC — {ch._esc(draft.get('league_name') or 'League')} team selection</b>", ""]
    if picked:
        lines += ["<b>Taken</b>"] + [f"• {p}" for p in picked] + [""]
    if side:
        order = filled_sides(draft).index(side) + 1
        when = "A draw decides batting order." if draft.get("classic") else f"You bat <b>#{order}</b>."
        lines.append(f"{_side_mention(draft, side)}, pick your franchise. {when}")
    return "\n".join(lines)


def xi_stage_text(draft):
    """The 'everyone pick your XI' card."""
    sel = draft.get("xi_selections") or {}
    classic = draft.get("classic")
    lines = ["🏏 <b>3TC Classic · Select eight</b>" if classic else
             "🏏 <b>3TC — Playing XI selection</b>", ""]
    for idx, side in enumerate(SIDES, start=1):
        team = draft.get(f"{side}_team") or "own squad"
        state = sel.get(side) or {}
        if state.get("confirmed"):
            mark = "✅ confirmed"
        elif state.get("player_ids"):
            mark = f"⏳ {len(state['player_ids'])}/{_size(draft)} picked"
        else:
            mark = "⏳ not started"
        lines.append(f"{idx}. {_side_mention(draft, side)} · "
                     f"<b>{ch._esc(team)}</b> — {mark}" + ("" if classic else f"  (bats #{idx})"))
    if classic:
        return "\n".join(lines + ["", "Tap your button to choose eight in batting order."])
    lines += ["", "Each captain taps <b>Select XI</b> and confirms eleven."]
    return "\n".join(lines)


def xi_stage_keyboard(draft):
    did = draft["draft_id"]
    sel = draft.get("xi_selections") or {}
    rows = []
    for side in SIDES:
        if (sel.get(side) or {}).get("confirmed"):
            continue
        rows.append([InlineKeyboardButton(
            f"📋 {side_label(draft, side)} — Select {'eight' if draft.get('classic') else 'XI'}",
            callback_data=f"tc_xi_{did}_{side}")])
    rows.append([InlineKeyboardButton("❌ Cancel", callback_data=f"tc_cancel_{did}")])
    return InlineKeyboardMarkup(rows)


def pitch_keyboard(draft):
    did = draft["draft_id"]
    rows, row = [], []
    for pitch in PITCH_TYPES:
        row.append(InlineKeyboardButton(pitch, callback_data=f"tc_pitch_{did}_{pitch}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("❌ Cancel", callback_data=f"tc_cancel_{did}")])
    return InlineKeyboardMarkup(rows)


def ready_text(draft):
    lines = [
        "🏏 <b>3TC — MATCH READY!</b>", "",
        f"🎯 <b>Format:</b> {_overs_line(draft)}",
        f"🌱 <b>Pitch:</b> {ch._esc(draft.get('pitch_type') or 'Balanced')}",
    ]
    if draft.get("league_name"):
        lines.append(f"🏆 <b>League:</b> {ch._esc(draft['league_name'])}")
    lines += ["", "<b>Teams</b>" if draft.get("classic") else "<b>Batting order</b>"]
    for idx, side in enumerate(SIDES, start=1):
        team = draft.get(f"{side}_team") or "own squad"
        lines.append(f"{idx}. <b>{ch._esc(team)}</b> — {_side_mention(draft, side)}")
    lines += ["",
              ("Start to draw the first-half order." if draft.get("classic")
               else "Each side bats once. The other two share the bowling."),
              f"🟢 {_side_mention(draft, 'p1')}, tap <b>Start Match</b>."]
    return "\n".join(lines)


def ready_keyboard(draft):
    did = draft["draft_id"]
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🟢 Start Match", callback_data=f"tc_start_{did}")],
        [InlineKeyboardButton("❌ Cancel", callback_data=f"tc_cancel_{did}")],
    ])


# ════════════════════════════════════════════════════════════════════
# Posting / refreshing the setup card
# ════════════════════════════════════════════════════════════════════

async def _render(context, draft, message_obj=None, *, edit_query=None):
    """Show the card for the draft's current phase.

    ``edit_query`` edits the tapped message in place; otherwise a new message is
    posted as a reply to ``message_obj``.
    """
    phase = draft["phase"]
    if phase == PHASE_LOBBY:
        text, kb = lobby_text(draft), lobby_keyboard(draft)
    elif phase == PHASE_SOURCE:
        text, kb = source_text(draft), source_keyboard(draft)
    elif phase == PHASE_LEAGUE:
        text = ("🏆 <b>3TC · Challenge Leagues</b>\n\n"
                f"{_side_mention(draft, 'p1')}, choose one league for all three captains. "
                "Each captain picks a different franchise.")
        kb = league_keyboard(draft)
    elif phase == PHASE_TEAM:
        text, kb = team_prompt(draft), team_keyboard(draft)
    elif phase == PHASE_XI:
        text, kb = xi_stage_text(draft), xi_stage_keyboard(draft)
    elif phase == PHASE_PITCH:
        text, kb = (f"🌱 <b>3TC — pitch</b>\n\n{_side_mention(draft, 'p1')}, "
                    "choose the pitch:"), pitch_keyboard(draft)
    elif phase == PHASE_READY:
        text, kb = ready_text(draft), ready_keyboard(draft)
    else:
        return None
    try:
        if edit_query is not None:
            await edit_query.edit_message_text(text, parse_mode="HTML",
                                               reply_markup=kb,
                                               disable_web_page_preview=True)
            return edit_query.message
        sent = await message_obj.reply_text(text, parse_mode="HTML",
                                           reply_markup=kb,
                                           disable_web_page_preview=True)
        _track_msg(draft, sent)
        return sent
    except Exception:
        logger.exception("3TC: could not render phase %s for draft %s",
                         phase, draft.get("draft_id"))
        return None


async def _expire_draft(ctx):
    """Free an abandoned draft (and its chat lock) so the group isn't stuck."""
    data = ctx.job.data or {}
    draft = ctx.bot_data.get(_draft_key(data.get("draft_id")))
    if not draft or draft.get("phase") == PHASE_DONE:
        return
    _release(ctx, draft)
    try:
        await ctx.bot.send_message(
            data.get("chat_id"),
            "⌛ The 3-Team Cricket setup expired — nobody finished choosing. "
            "Start again with /3tc.")
    except Exception:
        pass


def _arm_expiry(context, draft):
    try:
        if context.job_queue:
            context.job_queue.run_once(
                _expire_draft, DRAFT_EXPIRE,
                name=f"tc_draft_{draft['draft_id']}",
                data={"draft_id": draft["draft_id"], "chat_id": draft["chat_id"]})
    except Exception:
        logger.exception("3TC: could not schedule draft expiry")


# ════════════════════════════════════════════════════════════════════
# /3tc
# ════════════════════════════════════════════════════════════════════

def _resolve_mentions(session, names, host_tg):
    """``(telegram_ids, unknown_names)`` for ``@username`` arguments.

    Case-insensitive, because Telegram usernames are, and the host is dropped:
    they already hold slot p1.
    """
    from sqlalchemy import func
    from models import User

    found, unknown = [], []
    for name in names:
        user = (session.query(User)
                .filter(func.lower(User.username) == name)
                .first())
        if user is None:
            unknown.append(name)
        elif user.telegram_id != host_tg and user.telegram_id not in found:
            found.append(user.telegram_id)
    return found, unknown


def _split_mention_args(args):
    """``(mentions, words)`` — the ``@username`` arguments, and the rest.

    ``/3tc @ana @bo`` is the documented way to reserve the two open slots, but
    the mentions arrive in ``context.args`` alongside the overs and the league
    key. Left in, the first was read as a league key and the second rejected
    ("Name one league"), so the advertised invitation never opened a lobby.
    Usernames come back lowercased and without the ``@``.
    """
    mentions, words = [], []
    for raw in (args or []):
        token = (raw or "").strip()
        if token.startswith("@") and len(token) > 1:
            name = token[1:].lower()
            if name not in mentions:
                mentions.append(name)
        elif token:
            words.append(token)
    return mentions, words


def _parse_args(words):
    """``(overs, league_key, error)`` from the command's arguments.

    Accepts them in any order: a bare number is the per-innings over count, any
    other word is a league key (``cipl``, ``cbbl`` …).
    """
    overs, league = None, None
    for word in words:
        token = (word or "").strip().lstrip("/")
        if not token:
            continue
        if token.isdigit():
            if overs is not None:
                return None, None, "Give the over count once."
            value = int(token)
            if not MIN_OVERS <= value <= MAX_OVERS:
                return None, None, (f"3TC runs from {MIN_OVERS} to {MAX_OVERS} "
                                    f"overs per team.")
            overs = value
        else:
            if league is not None:
                return None, None, "Name one league."
            league = ch.normalize_challenge_league(token)
    return overs, league, None


async def threetc_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/3tc [overs] [league]`` — open a three-captain match lobby.

    Group-only: 3TC needs three people in one place. Mentioning two players
    reserves the open slots for them; with no mentions the first two takers in
    the group fill them.
    """
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    if chat.type == "private":
        await message.reply_text(
            "👥 3-Team Cricket is played in a group — three captains take part. "
            "Start it in the group with /3tc.")
        return

    mention_names, words = _split_mention_args(context.args)
    command = (message.text or "/3tc").split()[0].split("@")[0].lower()
    classic = command == "/3tcclassic" or any(word.lower() == "classic" for word in words)
    if classic:
        words = [word for word in words if word.lower() != "classic"]
    overs, league_key, error = _parse_args(words)
    if classic and overs not in (None, 6, 12):
        error = "3TC Classic is fixed at six overs per half. Use /3tc for custom lengths."
    if error:
        await message.reply_text(f"⚠️ {error}")
        return

    if active_draft_in_chat(context, chat.id):
        await message.reply_text(
            "⚠️ A 3-Team Cricket setup is already running in this chat. "
            "Finish or cancel it first.")
        return

    session = get_session()
    try:
        host = sync_telegram_user(session, update.effective_user)
        if host is None:
            await message.reply_text(
                "❌ You need an account first — send /debut in a private chat "
                "with the bot.")
            return
        chat_busy = (_active_match_in_chat(session, chat.id)
                     or _active_cric_match_in_chat(session, chat.id))
        if chat_busy:
            await message.reply_text(_chat_busy_message(chat_busy), parse_mode="HTML")
            return
        host_busy = _active_match_for_user(session, host.id, include_events=True)
        if host_busy:
            await message.reply_text(_user_busy_message(host_busy),
                                     parse_mode="HTML",
                                     disable_web_page_preview=True)
            return
        host_name = _user_label(host)
        host_uid, host_tg = host.id, host.telegram_id
        # ``@username`` arrives as a plain string: Telegram only attaches a user
        # to a ``text_mention`` (someone with no username, mentioned by name), so
        # the ordinary form has to be looked up here.
        named, unknown = _resolve_mentions(session, mention_names, host_tg)
    finally:
        session.close()

    # Mentioned users reserve the two open slots. Both forms count: a
    # ``text_mention`` carries its user, an ``@username`` was resolved above.
    reserved = list(named)
    for ent in (message.entities or []):
        if ent.type == "text_mention" and ent.user and ent.user.id != host_tg:
            if ent.user.id not in reserved:
                reserved.append(ent.user.id)
    reserved = reserved[:NUM_TEAMS - 1]
    if unknown:
        # Say so rather than quietly opening an unreserved lobby: the host asked
        # for specific people.
        await message.reply_text(
            "⚠️ I don't know " + ", ".join(f"@{ch._esc(n)}" for n in unknown)
            + " yet — they need to send /debut once. "
            "Opening the lobby for anyone in the group to join.",
            parse_mode="HTML")

    draft_id = random.randint(100000, 999999)
    while context.bot_data.get(_draft_key(draft_id)):
        draft_id = random.randint(100000, 999999)

    draft = {
        "draft_id": draft_id,
        "chat_id": chat.id,
        "created_at": datetime.utcnow().isoformat(),
        "phase": PHASE_LOBBY,
        "classic": classic,
        "overs": 12 if classic else overs or DEFAULT_OVERS,
        "squad_source": None,
        "league_key": league_key,
        "reserved": reserved,
        "turn": None,
        "xi_selections": {},
        "setup_msg_ids": [],
        # p1 is the host: first to join, first to pick, first to bat.
        "p1": {"user_id": host_uid, "tg_id": host_tg, "name": host_name},
    }
    context.bot_data[_draft_key(draft_id)] = draft
    context.bot_data[_chat_key(chat.id)] = draft_id
    await _render(context, draft, message)
    _arm_expiry(context, draft)


# ════════════════════════════════════════════════════════════════════
# Callback plumbing
# ════════════════════════════════════════════════════════════════════

def _parse_cb(data, _parts=None):
    """Split ``tc_<action>_<draft_id>[_<extra>…]``; returns (draft_id, extras)."""
    # bits[0] == "tc", bits[1] == action, bits[2] == draft_id, rest = extras
    bits = data.split("_")
    if len(bits) < 3:
        raise ValueError(data)
    return int(bits[2]), bits[3:]


async def _draft_for_cb(query, context, *, phases=None, actor_must_be=None):
    """Resolve + validate the draft behind a callback.

    Returns ``(draft, extras)`` or ``(None, None)`` having already answered the
    query with the reason. ``actor_must_be`` is a side key (or "turn") the
    tapping user has to be.
    """
    try:
        draft_id, extras = _parse_cb(query.data)
    except Exception:
        await query.answer("Invalid 3TC button.", show_alert=True)
        return None, None
    draft = get_draft(context, draft_id)
    if not draft or draft.get("phase") == PHASE_DONE:
        await query.answer("This 3TC setup is no longer active.", show_alert=True)
        return None, None
    if phases and draft["phase"] not in phases:
        await query.answer("That step is already done.", show_alert=True)
        return None, None
    if actor_must_be is not None:
        want = _turn_side(draft) if actor_must_be == "turn" else actor_must_be
        expected = (draft.get(want) or {}).get("tg_id") if want else None
        if expected is None or query.from_user.id != expected:
            await query.answer("It isn't your turn.", show_alert=True)
            return None, None
    return draft, extras


async def tc_cancel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Any participant may abandon the setup."""
    query = update.callback_query
    draft, _ = await _draft_for_cb(query, context)
    if not draft:
        return
    if side_for_user(draft, query.from_user.id) is None:
        await query.answer("Only a captain in this match can cancel it.",
                           show_alert=True)
        return
    _release(context, draft)
    await query.answer("Cancelled.")
    try:
        await query.edit_message_text("❌ The 3-Team Cricket setup was cancelled.")
    except Exception:
        pass


async def tc_join_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Take an open captain slot. Join order fixes the batting order."""
    query = update.callback_query
    draft, _ = await _draft_for_cb(query, context, phases=(PHASE_LOBBY,))
    if not draft:
        return
    tg_id = query.from_user.id
    if side_for_user(draft, tg_id) is not None:
        await query.answer("You are already in this match.", show_alert=True)
        return
    reserved = draft.get("reserved") or []
    if reserved and tg_id not in reserved:
        await query.answer(
            "The open slots are reserved for the players the host mentioned.",
            show_alert=True)
        return
    side = _next_free_side(draft)
    if side is None:
        await query.answer("This match is already full.", show_alert=True)
        return

    session = get_session()
    try:
        user = sync_telegram_user(session, query.from_user)
        if user is None:
            await query.answer(
                "You need an account first — send /debut to the bot in private.",
                show_alert=True)
            return
        busy = _active_match_for_user(session, user.id, include_events=True)
        if busy:
            await query.answer(
                f"You are already in an active match (#{busy.id}). "
                "Finish it first.", show_alert=True)
            return
        draft[side] = {"user_id": user.id, "tg_id": user.telegram_id,
                       "name": _user_label(user)}
    finally:
        session.close()

    if reserved and tg_id in reserved:
        draft["reserved"] = [t for t in reserved if t != tg_id]

    await query.answer("You're in! The draw decides batting order." if draft.get("classic")
                       else f"You're in — you bat #{filled_sides(draft).index(side) + 1}.")
    if is_full(draft):
        draft["phase"] = PHASE_SOURCE
    await _render(context, draft, edit_query=query)


async def tc_source_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Host chooses league franchises or the captains' own squads."""
    query = update.callback_query
    draft, extras = await _draft_for_cb(query, context, phases=(PHASE_SOURCE,),
                                        actor_must_be="p1")
    if not draft:
        return
    source = extras[0] if extras else ""
    if source not in (SRC_LEAGUE, SRC_ROSTER):
        await query.answer("Invalid choice.", show_alert=True)
        return
    if source == SRC_ROSTER:
        ok, problem = _load_roster_squads(draft)
        if not ok:
            await query.answer(problem, show_alert=True)
            return
        draft["squad_source"] = source
        draft["league_key"] = None
        draft["phase"] = PHASE_XI if draft.get("classic") else PHASE_PITCH
        await query.answer("Own squads it is.")
        await _render(context, draft, edit_query=query)
        return

    await _choose_league(context, query, draft, shortcut=draft.get("league_key"))


async def tc_league_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    draft, extras = await _draft_for_cb(query, context, phases=(PHASE_LEAGUE, PHASE_TEAM),
                                        actor_must_be="p1")
    if not draft:
        return
    choice = extras[0] if len(extras) == 1 else ""
    if draft["phase"] == PHASE_TEAM:
        if choice != "back" or draft.get("p1_team"):
            await query.answer("League selection has closed.", show_alert=True)
            return
        await _choose_league(context, query, draft)
        return
    if choice == "squads":
        draft.update(phase=PHASE_SOURCE, squad_source=None, league_key=None)
    elif choice in ("prev", "next"):
        page = draft["league_page"] + (1 if choice == "next" else -1)
        if not 0 <= page * _LEAGUES_PER_PAGE < len(draft["league_options"]):
            await query.answer("Page unavailable.")
            return
        draft["league_page"] = page
    elif choice.isdecimal() and int(choice) in draft["league_options"]:
        await _choose_league(context, query, draft, selected=int(choice))
        return
    else:
        await query.answer("Invalid league.", show_alert=True)
        return
    await query.answer()
    await _render(context, draft, edit_query=query)


async def _choose_league(context, query, draft, *, shortcut=None, selected=None):
    phase = draft["phase"]
    try:
        options = await asyncio.to_thread(_league_options, _size(draft))
    except Exception:
        logger.exception("3TC: failed to load Challenge Leagues")
        await query.answer("Could not load leagues. Tap again to retry.", show_alert=True)
        return
    # Another tap, a first franchise pick or a cancellation may have won the race.
    if (get_draft(context, draft["draft_id"]) is not draft or draft["phase"] != phase
            or draft.get("p1_team")):
        await query.answer("This step has closed.")
        return
    if not options:
        await query.answer("3TC needs an active Challenge League with three active "
                           f"teams of at least {_size(draft)} players each.", show_alert=True)
        return
    if shortcut:
        matches = [lid for lid, opt in options.items()
                   if shortcut in (opt["league_key"], opt["command"],
                                   "c" + opt["league_key"], "challenge" + opt["league_key"])]
        if len(matches) == 1:
            selected = matches[0]
    draft["squad_source"] = SRC_LEAGUE
    if selected in options:
        opt = options[selected]
        draft.update({k: v for k, v in opt.items() if k != "command"})
        draft.update(phase=PHASE_TEAM, turn="p1")
        await query.answer("Pick your franchises.")
    else:
        for key in ("league_name", "league_id", "teams", "team_codes", "team_ids"):
            draft.pop(key, None)
        draft.update(phase=PHASE_LEAGUE, league_key=None, turn=None, league_page=0,
                     league_options={lid: (v["league_name"], len(v["teams"]))
                                     for lid, v in options.items()})
        await query.answer("Choose an available league." if shortcut or selected else "Choose a league.")
    await _render(context, draft, edit_query=query)


async def tc_team_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Claim a franchise. Classic draws the batting order at launch."""
    query = update.callback_query
    draft, extras = await _draft_for_cb(query, context, phases=(PHASE_TEAM,),
                                        actor_must_be="turn")
    if not draft:
        return
    side = _turn_side(draft)
    # A tap from before the host switched leagues may arrive after the new list.
    team = None
    if len(extras) == 2 and extras[0] == str(draft["league_id"]):
        team = next((name for name, tid in draft["team_ids"].items()
                     if str(tid) == extras[1]), None)
    if team is None:
        await query.answer("That team button has expired. Use the current list.", show_alert=True)
        return
    if team in {draft.get(f"{s}_team") for s in SIDES}:
        await query.answer("That franchise is taken — pick another.",
                           show_alert=True)
        return

    # Claim the franchise AND hand on the turn in one synchronous step, before
    # the first await. Advancing after ``query.answer`` left a window in which a
    # second tap still read ``side`` as the current picker: it could overwrite
    # the franchise just chosen, and each tap then advanced the turn once, so
    # the captain after them lost their pick entirely.
    draft[f"{side}_team"] = team
    if _advance_turn(draft) is None:
        draft["phase"] = PHASE_XI
    draft[f"{side}_team_id"] = draft["team_ids"][team]
    draft[f"{side}_league_id"] = draft["league_id"]

    await query.answer(f"{team} selected.")
    await _render(context, draft, edit_query=query)


# ════════════════════════════════════════════════════════════════════
# Own-squad mode — each captain brings their current Playing XI
# ════════════════════════════════════════════════════════════════════

def _load_roster_squads(draft):
    """Snapshot all three captains' own XIs onto the draft.

    Returns ``(True, None)`` or ``(False, reason)``. Converted here, at
    selection time, with ``handlers.letsplay._xi_to_engine`` so traits ride
    along exactly as they do in /letsplay.
    """
    from handlers.letsplay import _xi_to_engine
    from handlers.lineup import _get_ordered_roster, validate_xi

    session = get_session()
    try:
        squads, benches = {}, {}
        for side in SIDES:
            info = draft.get(side) or {}
            roster = _get_ordered_roster(session, info["user_id"])
            if draft.get("classic"):
                if len(roster) < 8:
                    return False, f"{info.get('name')} needs eight players for 3TC Classic."
                squads[side] = _xi_to_engine(session, roster)
                draft[f"{side}_team"] = f"{info['name']}'s eight"
                continue
            if len(roster) < 11:
                return False, (f"{info.get('name')} has only {len(roster)} "
                               "players — they need 11. Try /autobuild.")
            valid, errors = validate_xi(roster)
            if not valid:
                first = errors[0] if errors else "the XI is not legal"
                return False, f"{info.get('name')}'s XI is invalid: {first}"
            xi = roster[:11]
            squads[side] = _xi_to_engine(session, xi)
            benches[side] = _xi_to_engine(session, roster[11:])
        draft["roster_xi"] = squads
        draft["roster_bench"] = benches
        if draft.get("classic"):
            return True, None
        # Standard own squads need no picker, so mark every side confirmed.
        for side in SIDES:
            ch._challenge_xi_selection(draft, side)["confirmed"] = True
    except Exception:
        logger.exception("3TC: could not load own squads")
        return False, "Could not read the squads just now — try again."
    finally:
        session.close()
    return True, None


# ════════════════════════════════════════════════════════════════════
# League mode — the manual eleven-player picker
# ════════════════════════════════════════════════════════════════════

def _xi_button(draft_id, side):
    """Button factory matching handlers.challenge's, with 3TC callback data."""
    def button(label, action, *values):
        suffix = "".join(f"_{value}" for value in values)
        return InlineKeyboardButton(
            label, callback_data=f"tc_{action}_{draft_id}_{side}{suffix}")
    return button


def _postselect_keyboard(draft_id, side, confirmed, *, classic=False):
    if confirmed:
        return InlineKeyboardMarkup([[InlineKeyboardButton(
            "✏️ Edit eight" if classic else "✏️ Edit XI", callback_data=f"tc_edit_{draft_id}_{side}")]])
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirm XI",
                             callback_data=f"tc_confirm_{draft_id}_{side}"),
        InlineKeyboardButton("✏️ Edit", callback_data=f"tc_edit_{draft_id}_{side}"),
    ]])


async def _xi_side_from_cb(query, context):
    """Resolve ``(draft, side, extras)`` for an XI callback, or Nones."""
    draft, extras = await _draft_for_cb(query, context, phases=(PHASE_XI,))
    if not draft:
        return None, None, None
    side = extras[0] if extras else None
    if side not in SIDES:
        await query.answer("Invalid Playing XI button.", show_alert=True)
        return None, None, None
    expected = (draft.get(side) or {}).get("tg_id")
    if expected is None or query.from_user.id != expected:
        await query.answer("This XI selection is not for you.", show_alert=True)
        return None, None, None
    return draft, side, extras[1:]


def _load_squad(draft, side):
    """``(players, team_id)`` for a side's franchise. Raises on a DB failure."""
    if draft.get("classic") and draft["squad_source"] == SRC_ROSTER:
        from types import SimpleNamespace
        return [SimpleNamespace(id=p["roster_id"], name=p["name"], category=p["category"])
                for p in draft["roster_xi"][side]], None
    session = get_session()
    try:
        players = ch._query_team_players(session, draft, side)
        team_id = ch._side_team_id(draft, side) or ch._resolve_team_id(
            session, draft, side)
        cfg = ch._league_xi_config(session, draft, side)
        if cfg:
            ch._apply_league_xi_config(draft, side, cfg)
        return players, team_id
    finally:
        session.close()


def _validate_selection(draft, side, ordered):
    if not draft.get("classic"):
        return xi_rules.validate_challenge_xi(ordered, *ch._challenge_xi_args(draft, side))
    if len(ordered) != 8 or len({p.id for p in ordered}) != 8:
        return False, "Select eight different players from your current squad."
    if draft["squad_source"] == SRC_LEAGUE:
        rule = ch._challenge_overseas_rule(draft, side)
        if not rule.disabled:
            count = sum(xi_rules.challenge_is_overseas(p) for p in ordered)
            low, high = rule.limits
            if not low <= count <= high:
                return False, f"League overseas limit is {low}–{high}. You picked {count}."
    return True, ""


def _selection_text(draft, side, team, players, picked, *, confirmed=False):
    if not draft.get("classic"):
        render = ch._challenge_xi_confirmed_text if confirmed else ch._challenge_xi_text
        return render(draft, side, team, players, picked)
    title = "Eight confirmed" if confirmed else f"{len(picked)}/8 selected"
    lines = [f"🏏 <b>3TC Classic · {ch._esc(team)}</b>", f"{_side_mention(draft, side)} · {title}"]
    if not confirmed:
        lines += ["", "Choose eight in batting order. Tap names or type eight squad numbers.",
                  "Aim for a keeper and four bowling options. Each bowler gets three overs."]
        if draft["squad_source"] == SRC_LEAGUE:
            rule = ch._challenge_overseas_rule(draft, side)
            if not rule.disabled:
                lines.append(f"Overseas players · {rule.limits[0]}–{min(8, rule.limits[1])}")
    by_id = {p.id: p for p in players}
    for pos, pid in enumerate(picked, 1):
        player = by_id[pid]
        role = (player.category if draft["squad_source"] == SRC_ROSTER
                else xi_rules.challenge_player_category(player))
        lines.append(f"{pos}. {ch._esc(player.name)} · {ch._esc(role)}")
    return "\n".join(lines)


async def _show_picker(context, query, draft, side):
    """Render the eleven-player picker for one captain."""
    team_name = draft.get(f"{side}_team") or "Squad"
    try:
        players, team_id = _load_squad(draft, side)
    except Exception:
        logger.exception("3TC: squad load failed for %s", side)
        await query.answer("⚠️ Couldn't load the squad. Tap your selection button again.",
                           show_alert=True)
        return
    if not players:
        await query.answer(f"No players are configured for {team_name} yet.",
                           show_alert=True)
        return

    selection = ch._challenge_xi_selection(draft, side)
    selected_ids = ch._valid_saved_subset(selection.get("player_ids") or [], players)
    selection["player_ids"] = selected_ids
    if len(selected_ids) != _size(draft):
        selection["confirmed"] = False
    saved = (ch._valid_saved_subset(load_last_xi(query.from_user.id, team_id), players)
             if team_id and not draft.get("classic") else [])
    draft.setdefault("saved_xi", {})[side] = saved
    code = ch._team_short_code(team_name, ch._side_league_key(draft, side))
    try:
        sent = await query.message.reply_text(
            _selection_text(draft, side, team_name, players, selected_ids),
            parse_mode="HTML", disable_web_page_preview=True,
            reply_markup=ch._challenge_xi_player_keyboard(
                draft["draft_id"], side, players, selected_ids,
                saved_available=bool(saved), team_code=code,
                team_size=_size(draft), button=_xi_button(draft["draft_id"], side)))
        ch._store_xi_message_ref(selection, sent)
        _track_msg(draft, sent)
    except Exception:
        logger.exception("3TC: could not send the XI picker")


async def tc_xi_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``tc_xi_{draft}_{side}`` — open this captain's eleven-player picker."""
    query = update.callback_query
    draft, side, _ = await _xi_side_from_cb(query, context)
    if not draft:
        return
    await query.answer(f"Select {_size(draft)} players in batting order.")
    await _show_picker(context, query, draft, side)


async def tc_pick_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``tc_pick_{draft}_{side}_{player_id}`` — toggle one player in the XI."""
    query = update.callback_query
    draft, side, extras = await _xi_side_from_cb(query, context)
    if not draft:
        return
    try:
        player_id = int(extras[0])
    except Exception:
        await query.answer("Invalid player button.", show_alert=True)
        return
    try:
        players, _ = _load_squad(draft, side)
    except Exception:
        await query.answer("⚠️ Couldn't load the squad — try again.", show_alert=True)
        return
    valid_ids = {int(getattr(p, "id")) for p in players}
    if player_id not in valid_ids:
        await query.answer("That player isn't in this squad.", show_alert=True)
        return

    selection = ch._challenge_xi_selection(draft, side)
    picked = [int(p) for p in (selection.get("player_ids") or []) if int(p) in valid_ids]
    if player_id in picked:
        picked.remove(player_id)
    elif len(picked) >= _size(draft):
        await query.answer(f"Your {_size(draft)} players are selected. Remove one first.",
                           show_alert=True)
        return
    else:
        picked.append(player_id)          # append → selection order IS batting order
    selection["player_ids"] = picked
    selection["confirmed"] = False

    team_name = draft.get(f"{side}_team") or "Squad"
    code = ch._team_short_code(team_name, ch._side_league_key(draft, side))
    await query.answer(f"{len(picked)}/{_size(draft)}")
    try:
        await query.edit_message_text(
            _selection_text(draft, side, team_name, players, picked),
            parse_mode="HTML", disable_web_page_preview=True,
            reply_markup=ch._challenge_xi_player_keyboard(
                draft["draft_id"], side, players, picked,
                saved_available=bool((draft.get("saved_xi") or {}).get(side))
                and not picked,
                team_code=code, team_size=_size(draft), button=_xi_button(draft["draft_id"], side)))
    except Exception:
        logger.debug("3TC: XI picker edit failed", exc_info=True)


async def tc_useprev_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``tc_useprev_{draft}_{side}`` — load this captain's last XI for the team."""
    query = update.callback_query
    draft, side, _ = await _xi_side_from_cb(query, context)
    if not draft:
        return
    saved = (draft.get("saved_xi") or {}).get(side) or []
    if not saved:
        await query.answer("No saved XI for this team.", show_alert=True)
        return
    selection = ch._challenge_xi_selection(draft, side)
    selection["player_ids"] = [int(p) for p in saved]
    selection["confirmed"] = False
    await query.answer(f"Loaded {len(saved)} players.")
    await _finish_or_refresh(context, query, draft, side)


async def tc_clear_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``tc_clear_{draft}_{side}`` — empty this captain's selection."""
    query = update.callback_query
    draft, side, _ = await _xi_side_from_cb(query, context)
    if not draft:
        return
    selection = ch._challenge_xi_selection(draft, side)
    selection["player_ids"] = []
    selection["confirmed"] = False
    await query.answer("Cleared.")
    await _finish_or_refresh(context, query, draft, side)


async def tc_edit_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``tc_edit_{draft}_{side}`` — reopen the picker after confirming."""
    query = update.callback_query
    draft, side, _ = await _xi_side_from_cb(query, context)
    if not draft:
        return
    ch._challenge_xi_selection(draft, side)["confirmed"] = False
    await query.answer("Edit your eight." if draft.get("classic") else "Edit your XI.")
    await _finish_or_refresh(context, query, draft, side)


async def _finish_or_refresh(context, query, draft, side):
    """Re-render the picker in place after a selection change."""
    team_name = draft.get(f"{side}_team") or "Squad"
    try:
        players, _ = _load_squad(draft, side)
    except Exception:
        return
    selection = ch._challenge_xi_selection(draft, side)
    picked = selection.get("player_ids") or []
    code = ch._team_short_code(team_name, ch._side_league_key(draft, side))
    try:
        await query.edit_message_text(
            _selection_text(draft, side, team_name, players, picked),
            parse_mode="HTML", disable_web_page_preview=True,
            reply_markup=ch._challenge_xi_player_keyboard(
                draft["draft_id"], side, players, picked,
                saved_available=bool((draft.get("saved_xi") or {}).get(side))
                and not picked,
                team_code=code, team_size=_size(draft), button=_xi_button(draft["draft_id"], side)))
    except Exception:
        logger.debug("3TC: picker refresh failed", exc_info=True)


async def tc_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``tc_confirm_{draft}_{side}`` — lock eleven in, after the league rules."""
    query = update.callback_query
    draft, side, _ = await _xi_side_from_cb(query, context)
    if not draft:
        return
    try:
        players, team_id = _load_squad(draft, side)
    except Exception:
        await query.answer("⚠️ Couldn't load the squad — try again.", show_alert=True)
        return
    selection = ch._challenge_xi_selection(draft, side)
    picked = [int(p) for p in (selection.get("player_ids") or [])]
    if len(picked) != _size(draft):
        required = "eight" if draft.get("classic") else "eleven"
        await query.answer(f"Pick exactly {required} — you have {len(picked)}.",
                           show_alert=True)
        return
    by_id = {int(getattr(p, "id")): p for p in players}
    ordered = [by_id[pid] for pid in picked if pid in by_id]
    valid, error = _validate_selection(draft, side, ordered)
    if not valid:
        await query.answer(f"❌ {error}", show_alert=True)
        return

    selection["confirmed"] = True
    try:
        from services.xi_memory_service import save_last_xi
        if team_id and not draft.get("classic"):
            save_last_xi(query.from_user.id, team_id, picked)
    except Exception:
        logger.debug("3TC: could not save the last XI", exc_info=True)

    await query.answer("Eight confirmed." if draft.get("classic") else "XI confirmed.")
    try:
        await query.edit_message_text(
            _selection_text(
                draft, side, draft.get(f"{side}_team") or "Squad", players, picked, confirmed=True),
            parse_mode="HTML", disable_web_page_preview=True,
            reply_markup=_postselect_keyboard(draft["draft_id"], side, True, classic=draft.get("classic")))
    except Exception:
        logger.debug("3TC: confirmed-card edit failed", exc_info=True)

    if xi_ready(draft):
        draft["phase"] = PHASE_PITCH
    try:
        sent = await query.message.reply_text(
            xi_stage_text(draft) if draft["phase"] == PHASE_XI else
            (f"🌱 <b>3TC — pitch</b>\n\n{_side_mention(draft, 'p1')}, "
             "choose the pitch:"),
            parse_mode="HTML", disable_web_page_preview=True,
            reply_markup=(xi_stage_keyboard(draft) if draft["phase"] == PHASE_XI
                          else pitch_keyboard(draft)))
        _track_msg(draft, sent)
    except Exception:
        logger.exception("3TC: could not advance after an XI confirm")


# ════════════════════════════════════════════════════════════════════
# Pitch, then kickoff
# ════════════════════════════════════════════════════════════════════

async def tc_pitch_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``tc_pitch_{draft}_{pitch}`` — host settles the surface."""
    query = update.callback_query
    draft, extras = await _draft_for_cb(query, context, phases=(PHASE_PITCH,),
                                        actor_must_be="p1")
    if not draft:
        return
    pitch = "_".join(extras) if extras else ""
    if pitch not in PITCH_TYPES:
        await query.answer("Invalid pitch.", show_alert=True)
        return
    draft["pitch_type"] = pitch
    try:
        from services.pitch_report import generate_conditions
        draft["conditions"] = generate_conditions(pitch)
    except Exception:
        logger.exception("3TC: could not generate match conditions")
        draft["conditions"] = None
    draft["phase"] = PHASE_READY
    await query.answer(f"{pitch} pitch.")
    await _render(context, draft, edit_query=query)


def _launch_blocker(draft):
    """A message naming what stops this draft becoming a match, or None.

    Setup takes as long as three people take to pick three XIs, and nothing is
    held for them meanwhile: the guards read the ``matches`` table, and a
    ``tc_draft_*`` is not in it. So a captain can join a /cipl game — or another
    chat can start one — between opening this lobby and tapping Start. Checking
    only at /3tc and at join would then hand that captain a second active match
    and leave both wedged, since each blocks the other's commands.

    Runs on a worker thread: it is several DB reads.
    """
    session = get_session()
    try:
        chat_busy = (_active_match_in_chat(session, draft["chat_id"])
                     or _active_cric_match_in_chat(session, draft["chat_id"]))
        if chat_busy:
            return _chat_busy_message(chat_busy)
        for side in SIDES:
            who = draft.get(side) or {}
            uid = who.get("user_id")
            if uid is None:
                continue
            busy = _active_match_for_user(session, uid, include_events=True)
            if busy:
                name = ch._esc(who.get("name") or side_label(draft, side))
                return (f"🔒 <b>{name} is already in a match.</b>\n"
                        "3TC needs all three captains free. Finish that one "
                        "first, then tap Start Match again.")
        return None
    finally:
        session.close()


async def tc_start_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``tc_start_{draft}`` — create the match row and hand over to the play loop."""
    query = update.callback_query
    draft, _ = await _draft_for_cb(query, context, phases=(PHASE_READY,),
                                    actor_must_be="p1")
    if not draft:
        return
    # Claim the draft BEFORE the awaited checks below. _draft_for_cb has just
    # established the phase is READY, and leaving it READY across an await let a
    # second Start tap pass the same checks and launch a second match for the
    # same three captains. PHASE_DONE also stops the expiry job touching it; it
    # goes back to READY on every path that does not launch.
    draft["phase"] = PHASE_DONE
    # Everything from here to a successful launch is inside the try, and the
    # finally hands the draft back. PHASE_DONE is a claim, not a conclusion: a
    # draft left in it without a match is beyond rescue — Start is refused
    # ("that step is already done"), so is Cancel, and the expiry job skips it,
    # so the lobby sits in the chat for ever. query.answer and the availability
    # read below are both network/DB calls that can raise.
    launched = False
    try:
        # Re-check now, not just at /3tc and at join: setup is long and nothing
        # is reserved for this draft meanwhile. See _launch_blocker.
        blocker = await asyncio.to_thread(_launch_blocker, draft)
        if blocker:
            await query.answer("Someone is no longer free.", show_alert=True)
            await query.message.reply_text(blocker, parse_mode="HTML",
                                           disable_web_page_preview=True)
            return
        await query.answer("Starting…")
        from handlers import threetc_play
        await threetc_play.begin_threetc_match(context, draft, query.message)
        launched = True
    except Exception:
        logger.exception("3TC: launch failed for draft %s", draft.get("draft_id"))
        try:
            await query.message.reply_text(
                "⚠️ The 3TC match could not be started. Tap Start Match again, "
                "or /3tc to set up a fresh one.")
        except Exception:
            pass
        return
    finally:
        if not launched:
            draft["phase"] = PHASE_READY
    _release(context, draft)


# ════════════════════════════════════════════════════════════════════
# Typed quick-select — "1 4 5 7 …" sets an XI without tapping
# ════════════════════════════════════════════════════════════════════

async def tc_quickselect(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Let a captain type their squad numbers instead of tapping them.

    An O(1) no-op for any text that is not a live 3TC XI selection, because it
    shares a handler group with other text games.
    """
    message = update.effective_message
    if message is None or not message.text:
        return
    chat = update.effective_chat
    if chat is None:
        return
    draft = active_draft_in_chat(context, chat.id)
    if not draft or draft.get("phase") != PHASE_XI:
        return
    side = side_for_user(draft, update.effective_user.id)
    if side is None or (draft.get("squad_source") != SRC_LEAGUE and not draft.get("classic")):
        return
    if not draft.get(f"{side}_team"):
        return
    tokens = message.text.replace(",", " ").split()
    if len(tokens) != _size(draft) or not all(t.isdecimal() for t in tokens):
        return

    try:
        players, team_id = _load_squad(draft, side)
    except Exception:
        return
    numbers = [int(t) for t in tokens]
    if len(set(numbers)) != _size(draft) or any(not 1 <= n <= len(players) for n in numbers):
        await message.reply_text(
            f"⚠️ Use {_size(draft)} different numbers between 1 and {len(players)}.")
        return

    picked = [int(getattr(players[n - 1], "id")) for n in numbers]
    by_id = {int(getattr(p, "id")): p for p in players}
    ordered = [by_id[pid] for pid in picked]
    valid, error = _validate_selection(draft, side, ordered)
    if not valid:
        await message.reply_text(f"❌ {error}")
        return

    selection = ch._challenge_xi_selection(draft, side)
    selection["player_ids"] = picked
    selection["confirmed"] = True
    try:
        from services.xi_memory_service import save_last_xi
        if team_id and not draft.get("classic"):
            save_last_xi(update.effective_user.id, team_id, picked)
    except Exception:
        logger.debug("3TC: could not save the typed XI", exc_info=True)

    if xi_ready(draft):
        draft["phase"] = PHASE_PITCH
    sent = await message.reply_text(
        _selection_text(
            draft, side, draft.get(f"{side}_team") or "Squad", players, picked, confirmed=True),
        parse_mode="HTML", disable_web_page_preview=True)
    _track_msg(draft, sent)
    follow = await message.reply_text(
        xi_stage_text(draft) if draft["phase"] == PHASE_XI else
        (f"🌱 <b>3TC — pitch</b>\n\n{_side_mention(draft, 'p1')}, "
         "choose the pitch:"),
        parse_mode="HTML", disable_web_page_preview=True,
        reply_markup=(xi_stage_keyboard(draft) if draft["phase"] == PHASE_XI
                      else pitch_keyboard(draft)))
    _track_msg(draft, follow)
