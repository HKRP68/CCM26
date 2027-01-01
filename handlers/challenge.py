"""Two-player challenge mode using the Mini App match flow."""

import asyncio
import logging
import random
import os
import re
from datetime import datetime, timedelta
from html import escape as _esc

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from database import get_session
from models import ChallengeLeague, ChallengePlayer, ChallengeTeam, FantasyLeague, Match, User
from services import challenge_identity
from services import ispl_league
from services import match_rich
from services import challenge_rich as chr_
from services import rich_message as R
from services import xi_rules
from services.match_constants import MATCH_EXPIRE, PITCH_TYPES, random_match_settings
from services.match_outcome import TYPE_CHALLENGE
from services.telegram_user_service import resolve_command_target, sync_telegram_user
from services.xi_memory_service import load_last_xi, save_last_xi
from handlers.match import (
    _mention_parts,
    _active_cric_match_for_user,
    _active_cric_match_in_chat,
    _active_match_in_chat,
    _active_match_for_user,
    _chat_busy_message,
    _cric_lobby_for_user,
    _mention,
    _user_busy_message,
    _user_label,
)

logger = logging.getLogger(__name__)

CM_LOBBY_EXPIRE = 75

# League team/XI selection can take a while (two team picks, pitch, two XIs),
# so this expiry is generous — it only frees a draft that was clearly abandoned
# (never started), releasing the per-chat lock so the group isn't stuck.
CHALLENGE_DRAFT_EXPIRE = int(os.getenv("CHALLENGE_DRAFT_EXPIRE_SECONDS", "600"))

# Per-turn selection timeout. While a draft waits on a specific player (team
# pick, pitch, or Playing XI), they get a 5-minute window to choose; 30s before
# it elapses they get a mention reminder, and if they still haven't acted by the
# full window the challenge is simply cancelled (no penalty — fines only apply
# once a live match is underway). Each valid action resets the clock
# (inactivity-based), so an active setup is never killed.
CL_SELECT_WINDOW = int(os.getenv("CL_SELECT_WINDOW_SECONDS", "300"))
CL_SELECT_REMIND = int(os.getenv("CL_SELECT_REMIND_SECONDS", "270"))

CHALLENGE_REPLY_REQUIRED_MESSAGE = "Please reply to a user’s message to challenge them."
BUILT_IN_CHALLENGE_LEAGUES = {
    "ipl": "IPL",
    "bbl": "BBL",
    "int": "INT",
    # Street cricket (services/ispl_rules.py). Unlike the others its squads
    # ship with the game rather than being seeded by an operator — see
    # services/ispl_league.py for why, and for the franchises.
    ispl_league.LEAGUE_KEY: ispl_league.LEAGUE_NAME,
}

IPL_TEAM_NAMES = [
    "Mumbai Indians",
    "Chennai Super Kings",
    "Royal Challengers Bengaluru",
    "Kolkata Knight Riders",
    "Rajasthan Royals",
    "Sunrisers Hyderabad",
    "Delhi Capitals",
    "Gujarat Titans",
    "Punjab Kings",
    "Lucknow Super Giants",
]

BUILT_IN_CHALLENGE_TEAMS = {
    "ipl": IPL_TEAM_NAMES,
    ispl_league.LEAGUE_KEY: ispl_league.TEAM_NAMES,
}


IPL_TEAM_META = {
    "Mumbai Indians": ("MI", "🔵"),
    "Chennai Super Kings": ("CSK", "🟡"),
    "Royal Challengers Bengaluru": ("RCB", "🔴"),
    "Kolkata Knight Riders": ("KKR", "🟣"),
    "Rajasthan Royals": ("RR", "🩷"),
    "Sunrisers Hyderabad": ("SRH", "🟠"),
    "Delhi Capitals": ("DC", "🔷"),
    "Gujarat Titans": ("GT", "🔵"),
    "Punjab Kings": ("PBKS", "🔴"),
    "Lucknow Super Giants": ("LSG", "🔷"),
}


def _challenge_team_draft_key(draft_id):
    return f"challenge_team_draft_{draft_id}"


def _track_setup_msg(draft, message):
    """Record a setup message id on the draft so the over-by-over match can sweep
    all the pre-match chatter from the chat once play begins (keeping only the
    toss result). Safe no-op for a missing draft/message."""
    if not draft or message is None:
        return
    mid = getattr(message, "message_id", None)
    if mid is None:
        return
    ids = draft.setdefault("setup_msg_ids", [])
    if mid not in ids:
        ids.append(mid)


def _league_battle_title(league_name, mode=None):
    """The heading over a challenge's setup cards.

    A mode that is not a league (``/cdraft``) names itself: "League Battles ·
    Challenge Draft" would be announcing a league that does not exist.
    """
    if mode == "cdraft":
        return league_name or "Challenge Draft"
    if mode == "auction_league":
        return league_name or "Auction League"
    return f"League Battles · {league_name}" if league_name else "League Battles"


def normalize_challenge_league(value):
    """Return a command-safe league key using only letters and digits."""
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def _league_display_from_key(league_key, known_leagues=None):
    if known_leagues and league_key in known_leagues:
        return known_leagues[league_key]
    return BUILT_IN_CHALLENGE_LEAGUES.get(league_key, league_key.upper())


def _challenge_command_name(update):
    message = getattr(update, "effective_message", None) or getattr(update, "message", None)
    text = (getattr(message, "text", None) or getattr(message, "caption", None) or "").strip()
    if not text.startswith("/"):
        return ""
    token = text.split(maxsplit=1)[0][1:]
    return token.split("@", 1)[0].lower()


def _league_key_from_command(command_name):
    command = (command_name or "").lower()
    if command.startswith("challenge") and len(command) > len("challenge"):
        return normalize_challenge_league(command[len("challenge"):])
    if command.startswith("c") and len(command) > 1:
        return normalize_challenge_league(command[1:])
    return None


def _challenge_leagues(session):
    leagues = dict(BUILT_IN_CHALLENGE_LEAGUES)
    try:
        for league in (session.query(ChallengeLeague)
                       .filter(ChallengeLeague.is_active == True)
                       .all()):
            key = normalize_challenge_league(league.short_code or league.name)
            if key:
                leagues[key] = league.name.strip()
    except Exception:
        logger.exception("Failed to load admin challenge leagues")
    try:
        for name, in session.query(FantasyLeague.name).all():
            key = normalize_challenge_league(name)
            if key:
                leagues.setdefault(key, name.strip())
    except Exception:
        logger.exception("Failed to load fantasy challenge leagues")
    return leagues


def _challenge_league_command_aliases(session):
    """Return exact command aliases for admin-managed challenge leagues."""
    aliases = {}
    try:
        for league in (session.query(ChallengeLeague)
                       .filter(ChallengeLeague.is_active == True)
                       .all()):
            league_key = normalize_challenge_league(league.short_code or league.name)
            if not league_key:
                continue
            display_name = (league.name or league_key.upper()).strip()
            command = (league.command or "").strip().lower().lstrip("/").split("@", 1)[0]
            if command:
                aliases[command] = (league_key, display_name)
            short = normalize_challenge_league(league.short_code)
            if short:
                aliases.setdefault(f"c{short}", (league_key, display_name))
                aliases.setdefault(f"challenge{short}", (league_key, display_name))
    except Exception:
        logger.exception("Failed to load admin challenge command aliases")
    return aliases


def is_challenge_league_command(command_name, session):
    """Return ``(league_key, display_name)`` for supported challenge league commands."""
    command = (command_name or "").lower().lstrip("/")
    aliases = _challenge_league_command_aliases(session)
    if command in aliases:
        return aliases[command]
    league_key = _league_key_from_command(command)
    if not league_key:
        return None, None
    leagues = _challenge_leagues(session)
    if league_key not in leagues:
        return None, None
    return league_key, _league_display_from_key(league_key, leagues)


def is_super_over_league_command(command_name, session):
    """Resolve /s<league short code> without accepting unrelated commands."""
    command = (command_name or "").lower().lstrip("/")
    if not command.startswith("s") or len(command) < 2:
        return None, None
    league_key = command[1:]
    leagues = _challenge_leagues(session)
    if league_key not in leagues:
        return None, None
    return league_key, leagues[league_key]


def _tournament_command_map(session):
    """Return ``{command: ChallengeLeague}`` for every league's tournament command."""
    out = {}
    try:
        for league in (session.query(ChallengeLeague)
                       .filter(ChallengeLeague.is_active == True)  # noqa: E712
                       .all()):
            cmd = (league.tournament_command or "").strip().lower().lstrip("/").split("@", 1)[0]
            if cmd:
                out[cmd] = league
    except Exception:
        logger.exception("Failed to load tournament command map")
    return out


def _tournament_view_command_map(session):
    """Return ``{command: (ChallengeLeague, view)}`` for every league's
    tournament view commands — the names an admin set on the league, or the
    automatic ones (``tipl`` → ``tipltable``, ``tiplstats`` …)."""
    from services.tournament_service import league_view_commands
    out = {}
    try:
        for league in (session.query(ChallengeLeague)
                       .filter(ChallengeLeague.is_active == True)  # noqa: E712
                       .all()):
            for view, cmd, _label, _custom in league_view_commands(league):
                out.setdefault(cmd.lstrip("/"), (league, view))
    except Exception:
        logger.exception("Failed to load tournament view command map")
    return out


def is_tournament_view_command(command_name, session):
    """Return ``(ChallengeLeague, view)`` for a derived tournament view command, or None."""
    command = (command_name or "").lower().lstrip("/").split("@", 1)[0]
    if not command:
        return None
    return _tournament_view_command_map(session).get(command)


def is_tournament_command(command_name, session):
    """Return the ``ChallengeLeague`` whose tournament command matches, or None."""
    command = (command_name or "").lower().lstrip("/").split("@", 1)[0]
    if not command:
        return None
    return _tournament_command_map(session).get(command)


def _fixtures_command_map(session):
    """Return ``{command: ChallengeLeague}`` for every league's fixtures command.

    A league may publish its own alias for the public tournament hub (e.g.
    ``/iplfixtures``) so players don't have to remember a generic command. Unlike
    the tournament command this one starts nothing — it only opens a read-only
    card — so it is not gated.
    """
    out = {}
    try:
        for league in (session.query(ChallengeLeague)
                       .filter(ChallengeLeague.is_active == True)  # noqa: E712
                       .all()):
            cmd = (getattr(league, "fixtures_command", None) or "")
            cmd = cmd.strip().lower().lstrip("/").split("@", 1)[0]
            if cmd:
                out[cmd] = league
    except Exception:
        logger.exception("Failed to load tournament fixtures command map")
    return out


def is_fixtures_command(command_name, session):
    """Return the ``ChallengeLeague`` whose fixtures command matches, or None."""
    command = (command_name or "").lower().lstrip("/").split("@", 1)[0]
    if not command:
        return None
    return _fixtures_command_map(session).get(command)


def _active_tournament_command(session, tour):
    """Best-effort tournament command string for an active tournament."""
    if tour.league_id:
        lg = session.get(ChallengeLeague, tour.league_id)
        if lg and lg.tournament_command:
            return lg.tournament_command
    return tour.command_snapshot or ""


def _reply_target_telegram_user(update):
    message = getattr(update, "effective_message", None) or getattr(update, "message", None)
    reply = getattr(message, "reply_to_message", None) if message is not None else None
    return getattr(reply, "from_user", None) if reply is not None else None


# Why ``_challenge_target_user`` could not resolve an opponent. Sentinels rather
# than a (user, reason) pair so the existing call sites stay one-line checks.
_CHALLENGE_TARGET_IS_BOT = object()
_CHALLENGE_TARGET_IS_SELF = object()
_CHALLENGE_TARGET_NOT_FOUND = object()


def _challenge_target_user(session, update, args, command_name):
    """The opponent a league challenge names, by reply or by tag.

    A reply is still the primary form, but ``/cipl @someone`` and
    ``/cipl 50 @someone`` work too: ``args`` is what is left of the command's
    words once the over count has been taken out, so the @username, the
    numeric Telegram id or the tapped no-username mention is all that reaches
    the lookup. Returns the :class:`User`, ``None`` when nobody was named, or
    one of the ``_CHALLENGE_TARGET_*`` sentinels.
    """
    from services.telegram_user_service import resolve_command_target

    target_tg = _reply_target_telegram_user(update)
    if target_tg is not None:
        if getattr(target_tg, "is_bot", False):
            return _CHALLENGE_TARGET_IS_BOT
        sender = getattr(update, "effective_user", None)
        if sender is not None and target_tg.id == sender.id:
            return _CHALLENGE_TARGET_IS_SELF
        return sync_telegram_user(session, target_tg) or _CHALLENGE_TARGET_NOT_FOUND

    # No reply: read the tag. resolve_command_target reads context.args, so
    # hand it the words left over from the over-count parse.
    from types import SimpleNamespace
    target, reason = resolve_command_target(
        session, update, SimpleNamespace(args=list(args or [])), command_name)
    if target is None:
        return None if reason in ("missing", "not_mention") else _CHALLENGE_TARGET_NOT_FOUND
    sender = getattr(update, "effective_user", None)
    if sender is not None and target.telegram_id == sender.id:
        return _CHALLENGE_TARGET_IS_SELF
    return target



def _max_overs(session=None):
    """Return the website-configured challenge limit, clamped defensively."""
    from services.config_service import get_challenge_max_overs
    return get_challenge_max_overs(session)


def _cm_lobby_key(lobby_id):
    return f"cm_lobby_{lobby_id}"


def _cm_chat_key(chat_id):
    return f"cm_lobby_chat_{chat_id}"


def _challenge_draft_chat_key(chat_id):
    """Per-chat lock for a Challenge League team/XI selection draft.

    Only one league challenge setup may be in progress in a chat at a time, so
    a second user cannot start a fresh league challenge while another player's
    team/player selection is still under way in the same group.
    """
    return f"cl_draft_chat_{chat_id}"


def _active_draft_in_chat(bot_data, chat_id):
    """Return the live league draft for this chat, or None.

    Self-heals a stale chat→draft pointer (e.g. if the draft dict was already
    removed) so a chat is never permanently locked out of new challenges.
    """
    draft_id = bot_data.get(_challenge_draft_chat_key(chat_id))
    if draft_id is None:
        return None
    draft = bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft:
        bot_data.pop(_challenge_draft_chat_key(chat_id), None)
        return None
    return draft


def _release_draft_chat_lock(bot_data, draft):
    """Drop the per-chat draft lock once a draft ends or becomes a live match.

    Only releases the lock if it still points at *this* draft — a stale Deny
    Match button on an old draft must not pop a newer draft's chat lock.
    """
    if not draft:
        return
    chat_id = draft.get("chat_id")
    if chat_id is None:
        return
    if bot_data.get(_challenge_draft_chat_key(chat_id)) == draft.get("draft_id"):
        bot_data.pop(_challenge_draft_chat_key(chat_id), None)


def _waiting_cm_lobby_in_chat(bot_data, chat_id):
    """True only if an *unanswered* /cm invite is waiting in this chat.

    An accepted /cm lobby that stalled (e.g. the toss winner never pressed a
    button) keeps its ``_cm_chat_key`` entry with no expiry and can't be
    cancelled, so treating it as a blocker would lock every league challenge in
    the chat forever. Live-match concurrency is already covered by the DB
    active-match checks, so we only block on a lobby still awaiting a response.
    """
    lobby_id = bot_data.get(_cm_chat_key(chat_id))
    if lobby_id is None:
        return False
    lobby = bot_data.get(_cm_lobby_key(lobby_id))
    if not lobby:
        bot_data.pop(_cm_chat_key(chat_id), None)
        return False
    return not lobby.get("accepted")


def _cm_user_lobby(bot_data, user_id):
    return next((lobby for key, lobby in bot_data.items()
                 if key.startswith("cm_lobby_")
                 and isinstance(lobby, dict)
                 and user_id in (lobby.get("challenger_user_id"),
                                 lobby.get("target_user_id"))), None)


def _pop_lobby(context, lobby_id):
    key = _cm_lobby_key(lobby_id)
    lobby = context.bot_data.pop(key, None)
    if lobby:
        context.bot_data.pop(_cm_chat_key(lobby.get("chat_id")), None)
    return lobby


def _cancel_cm_timer(context, lobby_id):
    try:
        if context.job_queue:
            for job in context.job_queue.get_jobs_by_name(f"cm_lobby_{lobby_id}"):
                job.schedule_removal()
    except Exception:
        logger.exception("Failed to cancel /cm lobby timer")


def _xi_error(errors_or_count):
    if isinstance(errors_or_count, (list, tuple)):
        return "❌ Your playing XI is invalid. Use /xi to fix it:\n" + "\n".join(
            f"• {error}" for error in errors_or_count)
    if errors_or_count == 0:
        return "❌ You do not have a squad yet. Use /debut first, then accept the challenge again."
    return ("❌ You need a valid playing XI before accepting challenge mode. "
            f"You currently have {errors_or_count}/11 players. Use /autobuild or /xi after completing your squad.")


def _validate_user_xi(session, user_id):
    from handlers.lineup import validate_xi, _get_ordered_roster
    roster = _get_ordered_roster(session, user_id)
    valid, errors = validate_xi(roster)
    return valid, errors, len(roster)


def _league_has_players(session, league_id):
    """True if ``league_id`` has at least one player on an active team.

    Checks for ``ChallengePlayer`` rows (not just empty ``ChallengeTeam`` shells) so a
    duplicate league that has team names but no roster is not preferred over the league
    that actually holds the players. Lets DB errors propagate so the caller can tell a
    query failure apart from a genuinely empty league rather than guessing.
    """
    query = (session.query(ChallengePlayer.id)
             .join(ChallengeTeam, ChallengePlayer.team_id == ChallengeTeam.id)
             .filter(ChallengeTeam.league_id == league_id))
    if hasattr(ChallengeTeam, "is_active"):
        query = query.filter(ChallengeTeam.is_active)
    return query.first() is not None


def _get_challenge_league_record(session, league_key):
    if not league_key:
        return None
    try:
        # Order by id so the scan is deterministic. When two active leagues share a
        # key (a duplicate/leftover sharing a short_code or command), prefer the one
        # that actually has a populated roster — otherwise resolution could land on an
        # empty duplicate, the team picker would silently fall back to built-in names
        # that don't exist in that league, and the XI step would surface a spurious
        # "No players are configured for <team> yet." alert.
        candidates = []
        for league in (session.query(ChallengeLeague)
                       .filter(ChallengeLeague.is_active)
                       .order_by(ChallengeLeague.id)
                       .all()):
            if normalize_challenge_league(league.short_code or league.name) == league_key:
                candidates.append(league)
                continue
            command = (league.command or "").strip().lower().lstrip("/").split("@", 1)[0]
            if command and is_challenge_league_command(command, session)[0] == league_key:
                candidates.append(league)
        if not candidates:
            return None
        if len(candidates) == 1:
            # The overwhelmingly common case: a single matching league. Return it
            # directly so a transient roster-check error can never second-guess it.
            return candidates[0]
        # Multiple active leagues share this key. Prefer one with an actual roster so
        # the picker + XI step don't land on an empty shell. A roster check that errors
        # is treated as "unknown" (preferred over a *known*-empty league) so a transient
        # DB blip doesn't cause us to pin the empty duplicate.
        known_empty = None
        indeterminate = None
        for league in candidates:
            try:
                has_players = _league_has_players(session, league.id)
            except Exception:
                logger.exception("Roster check failed for league %s during resolution", league.id)
                if indeterminate is None:
                    indeterminate = league
                continue
            if has_players:
                return league
            if known_empty is None:
                known_empty = league
        return indeterminate or known_empty or candidates[0]
    except Exception:
        logger.exception("Failed to load challenge league record")
    return None


def _side_league_key(draft, side=None):
    """The league key ``side``'s team belongs to.

    A /cipl multi draft has no single league: each side picks its own, stored as
    ``host_league_key`` / ``target_league_key``. Every other draft falls back to
    the draft-wide ``league_key``.
    """
    draft = draft or {}
    if side and draft.get(f"{side}_league_key"):
        return draft[f"{side}_league_key"]
    return draft.get("league_key")


def is_street_draft(draft):
    """True when this challenge is an ISPL street-cricket match.

    A /cmulti draft lets each side pick its own league, so there may be no
    single league to read: street rules apply when the draft as a whole is
    ISPL, or when every side that has picked has picked ISPL. A draft with one
    ISPL side and one of another league is not an ISPL match — there is no
    single rulebook to play it under, so it plays as an ordinary one. A /cmtest
    or /ctest is a Test whichever league it borrows its teams from.
    """
    draft = draft or {}
    if draft.get("mtest"):
        return False
    if ispl_league.is_ispl_league(draft.get("league_key")):
        return True
    sides = [v for k, v in draft.items() if k.endswith("_league_key") and v]
    return bool(sides) and all(ispl_league.is_ispl_league(v) for v in sides)


def _resolve_draft_league(session, draft, side=None):
    """Resolve the ChallengeLeague for a draft (or for one ``side`` of it).

    Prefer the draft's pinned ``league_id`` (set for CL Tour matches) so the
    league is found by id even if it has been deactivated mid-tour; fall back to
    the active-only key lookup for normal /cipl drafts that carry no league_id.
    A /cipl multi draft pins one league per side (``host_league_id`` /
    ``target_league_id``), which wins when ``side`` is given.
    """
    league_id = None
    if side:
        league_id = (draft or {}).get(f"{side}_league_id")
    league_id = league_id or (draft or {}).get("league_id")
    if league_id:
        try:
            league = session.get(ChallengeLeague, int(league_id))
            if league is not None:
                return league
        except Exception:
            logger.exception("Failed to load draft league by id %s", league_id)
    return _get_challenge_league_record(session, _side_league_key(draft, side))


# ── /cipl multi — each side picks a league, then a team from it ─────────
MULTI_LEAGUE_KEY = "multi"
MULTI_LEAGUE_NAME = "Multi League"
MULTI_ARG = "multi"
# /cmulti — the short command for /cipl multi (which still works).
CMULTI_COMMAND = "cmulti"
# "100B" (any case), "100balls", "the100", "hundred" → The Hundred format.
_HUNDRED_TOKENS = {"100b", "100ball", "100balls", "the100", "hundred"}


def parse_multi_args(words):
    """Split ``/cipl multi …`` arguments into ``(is_multi, overs, ball_format, error)``.

    ``is_multi`` is False when the first word isn't ``multi`` (the caller then
    treats the command as an ordinary league challenge). Otherwise the rest may
    hold an over count (``10``, ``10ov``, ``T10``) or a Hundred token
    (``100B``) — not both. Pure, for tests.
    """
    words = list(words or [])
    if not words or str(words[0]).strip().lower() != MULTI_ARG:
        return False, None, None, None
    from services.match_formats import ball_format_for_overs, extract_overs_arg
    rest = words[1:]
    hundred = [w for w in rest if str(w).strip().lower() in _HUNDRED_TOKENS]
    rest = [w for w in rest if str(w).strip().lower() not in _HUNDRED_TOKENS]
    overs, _rest, error = extract_overs_arg(rest)
    if error:
        return True, None, None, error
    if hundred and overs:
        return True, None, None, (
            "The Hundred is always 100 balls — drop the over count.")
    # The over count owns the engine here too: `/cmulti 30` is an ODI.
    return True, overs, ("The100" if hundred else ball_format_for_overs(overs)), None


def _multi_leagues(session):
    """Leagues offered by /cipl multi: active, admin-enabled, with teams.

    Returns ``[{"key", "name", "id", "short"}]`` in the admin's sort order.
    """
    out, seen = [], set()
    try:
        leagues = (session.query(ChallengeLeague)
                   .filter(ChallengeLeague.is_active == True)
                   .order_by(ChallengeLeague.sort_order, ChallengeLeague.name)
                   .all())
    except Exception:
        logger.exception("Failed to load leagues for /cipl multi")
        return out
    for league in leagues:
        if not getattr(league, "multi_enabled", True):
            continue
        key = normalize_challenge_league(league.short_code or league.name)
        if not key or key in seen:
            continue
        # Same resolution every other path uses, so a duplicate league sharing
        # this key resolves to the one with a roster.
        record = _get_challenge_league_record(session, key) or league
        if not getattr(record, "multi_enabled", True):
            continue
        if not _league_teams(session, key, record):
            continue
        seen.add(key)
        out.append({
            "key": key,
            "name": (record.name or key.upper()).strip(),
            "id": record.id,
            "short": (record.short_code or "").strip().upper() or None,
        })
    return out


def _street_leagues(session):
    """Leagues the host of a /cispl may choose: every active Challenge Data
    league with players in it, in the admin's sort order.

    Same shape as :func:`_multi_leagues`. "Include in Multi" is not consulted:
    that switch is about cross-league matches, and this is a one-league match.
    """
    out, seen = [], set()
    leagues = (session.query(ChallengeLeague)
               .filter(ChallengeLeague.is_active)
               .order_by(ChallengeLeague.sort_order, ChallengeLeague.name).all())
    for league in leagues:
        key = normalize_challenge_league(league.short_code or league.name)
        if not key or key in seen:
            continue
        record = _get_challenge_league_record(session, key) or league
        if not _league_has_players(session, record.id):
            continue
        seen.add(key)
        out.append({"key": key, "name": (record.name or key.upper()).strip(),
                    "id": record.id,
                    "short": (record.short_code or "").strip().upper() or None})
    return out


def _multi_side_needs_league(draft, side):
    return bool(draft.get("multi")) and not draft.get(f"{side}_league_key")


def _multi_league_keyboard(draft_id, leagues):
    rows, row = [], []
    for idx, league in enumerate(leagues or []):
        label = league.get("short") or league.get("name") or "League"
        row.append(InlineKeyboardButton(label, callback_data=f"cl_mlg_{draft_id}_{idx}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([
        InlineKeyboardButton("❌ Cancel", callback_data=f"cl_cancel_{draft_id}"),
        InlineKeyboardButton("🚫 Deny Match", callback_data=f"cl_denymatch_{draft_id}"),
    ])
    return InlineKeyboardMarkup(rows)


def _league_image_url(league_record):
    return (getattr(league_record, "image_url", None) or "").strip() or None


def _tournament_league_teams(session, league_key, league_record=None):
    """Team names a tournament in this league may have entered.

    An ISPL tournament can have started on the built-in franchises before an
    admin gave the league its own teams. Its fixtures must still be playable.
    """
    teams = list(_league_teams(session, league_key, league_record))
    if ispl_league.is_ispl_league(league_key):
        teams += [t for t in ispl_league.TEAM_NAMES if t not in teams]
    return teams


def _league_teams(session, league_key, league_record=None):
    teams = []
    if league_record is not None:
        try:
            query = session.query(ChallengeTeam).filter(ChallengeTeam.league_id == league_record.id)
            if hasattr(ChallengeTeam, "is_active"):
                query = query.filter(ChallengeTeam.is_active == True)
            teams = [team.name for team in (query.order_by(ChallengeTeam.sort_order, ChallengeTeam.name).all())
                     if (team.name or "").strip()]
        except Exception:
            logger.exception("Failed to load challenge teams for league %s", league_key)
    if not teams:
        teams = BUILT_IN_CHALLENGE_TEAMS.get(league_key, [])
    return teams


def _team_keyboard(draft_id, teams, unavailable_teams=None, team_codes=None,
                   back_to_leagues=False):
    """Build the team-selection keyboard.

    Buttons show the team's short code (e.g. ``MI``, ``CSK``) rather than the
    long full name; ``team_codes`` maps full name → short code (precomputed at
    draft time so it stays consistent across re-renders). A Cancel button lets
    either participant abort the selection.
    """
    unavailable = {team for team in (unavailable_teams or []) if team}
    codes = team_codes or {}
    rows = []
    row = []
    for idx, team in enumerate(teams):
        if team in unavailable:
            continue
        label = codes.get(team) or team
        row.append(InlineKeyboardButton(label, callback_data=f"cl_team_{draft_id}_{idx}"))
        # Two teams per row for a more compact picker.
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if back_to_leagues:
        rows.append([InlineKeyboardButton(
            "◀ Leagues", callback_data=f"cl_mlg_{draft_id}_back")])
    # Cancel aborts the whole setup (either player); Deny Match lets the guest
    # refuse the challenge right here in Team Selection (validated in the handler).
    rows.append([
        InlineKeyboardButton("❌ Cancel", callback_data=f"cl_cancel_{draft_id}"),
        InlineKeyboardButton("🚫 Deny Match", callback_data=f"cl_denymatch_{draft_id}"),
    ])
    return InlineKeyboardMarkup(rows)


def _allowed_teams_for(draft, side):
    """The team names ``side`` ("host"/"target") may pick, or None for "any".

    Owner-locked tournaments restrict each participant to the teams they own or
    co-own (plus any team nobody runs — see ``_handle_tournament_command``).
    Everything else returns None so the picker behaves exactly as before.
    """
    if not draft.get("owner_locked"):
        return None
    key = "host_allowed_teams" if side == "host" else "target_allowed_teams"
    allowed = draft.get(key)
    return set(allowed) if allowed is not None else None


def _team_keyboard_for(draft, draft_id):
    """The team keyboard for whoever the draft is currently waiting on.

    Hides the teams the current picker may not choose: the host's team when the
    league forbids a mirror match, and — in an owner-locked tournament — every
    team they neither own nor co-own. Hiding is a convenience;
    ``challenge_team_callback`` re-checks both rules before accepting a pick.
    """
    teams = draft.get("teams") or []
    turn = draft.get("turn") or "host"
    side = "host" if turn == "host" else "target"
    multi = bool(draft.get("multi"))
    if multi and turn != "complete" and _multi_side_needs_league(draft, side):
        return _multi_league_keyboard(draft_id, draft.get("multi_leagues"))
    unavailable = set()
    # In /cipl multi the guest's team can only clash with the host's when both
    # picked the same league — a same-named team elsewhere is a different side.
    same_league = (not multi or draft.get("host_league_key")
                   == draft.get("target_league_key"))
    if turn != "host" and same_league and not _same_team_allowed_for_draft(draft):
        host_team = draft.get("host_team")
        if host_team:
            unavailable.add(host_team)
    allowed = _allowed_teams_for(draft, side)
    if allowed is not None:
        unavailable |= {t for t in teams if t not in allowed}
    codes = (draft.get(f"{side}_team_codes") if multi else None) \
        or draft.get("team_codes")
    return _team_keyboard(draft_id, teams, sorted(unavailable), team_codes=codes,
                          back_to_leagues=(multi and turn != "complete" and not (
                              side == "target" and draft.get("host_picks_league"))))


def _team_selection_status(draft):
    lines = []
    host_team = draft.get("host_team")
    target_team = draft.get("target_team")

    def _from(side):
        # /cipl multi: name the league too — the two teams come from different ones.
        name = draft.get(f"{side}_league_name") if draft.get("multi") else None
        return f" ({_esc(name)})" if name else ""

    if host_team:
        host = draft.get("host") or {}
        lines.append(
            f"✅ {_mention(host.get('tg_id'), host.get('name') or 'User 1')} "
            f"selected <b>{host_team}</b>{_from('host')}."
        )
    if target_team:
        target = draft.get("target") or {}
        lines.append(
            f"✅ {_mention(target.get('tg_id'), target.get('name') or 'User 2')} "
            f"selected <b>{target_team}</b>{_from('target')}."
        )
    return lines


# ── Pitch selection (host chooses the surface after teams are picked) ──
# Short, friendly one-liners shown beside each surface in the picker prompt.
_PITCH_DESC = {
    "Dry": "spin-friendly, tough to score",
    "Dusty": "big turn, spinners thrive",
    "Hard": "true bounce, balanced contest",
    "Flat": "batting paradise, run-fest",
    "Green": "seamers dominate, low scoring",
    "Bouncy": "extra carry, pace & bounce",
    "Even": "neutral, balanced T20 track",
}


def _pitch_desc(draft, pitch):
    """What a surface does, over the whole match if it is a Test."""
    if draft.get("mtest"):
        from services.mtest_rules import pitch_hints
        return pitch_hints(draft["mtest"]).get(pitch)
    return _PITCH_DESC.get(pitch)


def _pitch_keyboard(draft_id, allow_deny=True):
    """Pitch-selection keyboard: host picks a surface, guest may Deny the match.

    Two surfaces per row, with a guest-only Deny Match button on its own row at
    the bottom. challenge.py validates the clicker for each button. Pass
    ``allow_deny=False`` for CL-tour matches: the series is already agreed, so
    there is nothing to deny and the deny handler wouldn't free the tour slot.
    """
    rows, row = [], []
    for idx, pitch in enumerate(PITCH_TYPES):
        row.append(InlineKeyboardButton(
            pitch, callback_data=f"cl_pitch_{draft_id}_{idx}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if allow_deny:
        rows.append([InlineKeyboardButton(
            "❌ Deny Match", callback_data=f"cl_denymatch_{draft_id}")])
    return InlineKeyboardMarkup(rows)


def _deny_only_keyboard(draft_id):
    """Just the guest's Deny Match button.

    Used when a tournament fixture fixes the surface: there is no pitch to pick,
    but the guest must still be able to refuse the match, and the Deny button
    normally lives on the pitch prompt.
    """
    return InlineKeyboardMarkup([[InlineKeyboardButton(
        "❌ Deny Match", callback_data=f"cl_denymatch_{draft_id}")]])


def _pitch_prompt_blocks(draft):
    """The pitch menu as blocks — the twin of :func:`_pitch_prompt`."""
    return chr_.pitch_prompt_blocks(
        title=_league_battle_title(draft.get("league_name"), draft.get("mode")),
        host=draft.get("host") or {},
        host_team=draft.get("host_team") or "Host XI",
        target_team=draft.get("target_team") or "Guest XI",
        pitches=[(p, _pitch_desc(draft, p)) for p in PITCH_TYPES])


def _pitch_prompt(draft):
    host = draft.get("host") or {}
    mention = _mention(host.get("tg_id"), host.get("name") or "Host")
    lines = [
        f"🏆 <b>{_esc(_league_battle_title(draft.get('league_name'), draft.get('mode')))}</b>",
        "═════════════════════════════",
        f"🟢 {_esc(draft.get('host_team'))}  🆚  {_esc(draft.get('target_team'))}",
        "",
        "🌱 <b>Choose the pitch</b>",
    ]
    for pitch in PITCH_TYPES:
        desc = _pitch_desc(draft, pitch)
        lines.append(f"• <b>{pitch}</b>" + (f" — {desc}" if desc else ""))
    lines.append("")
    lines.append(f"{mention}, pick the surface you want to play on.")
    return "\n".join(lines)


def _challenge_created_blocks(draft, session=None):
    """The recap as blocks — the twin of :func:`_challenge_created_text`.

    The bot's XI goes behind a ``details`` here. In the HTML it has to be
    eleven more lines under the card, which pushes the thing the captains came
    for — their own Select XI buttons — off the bottom of a phone screen.
    """
    host_team = draft.get("host_team") or "Host XI"
    target_team = draft.get("target_team") or "Guest XI"
    title = (draft.get("league_name") or "IPL").upper()
    if draft.get("mode") not in INLINE_SQUAD_MODES:
        title = f"{title} — CHALLENGE"
    series = draft.get("fixture_line")
    if draft.get("cl_tour_id"):
        series = (f"CL Tour · Match {draft.get('cl_tour_match_no')}"
                  f"/{draft.get('cl_tour_match_count')}")
    if draft.get("overs") and not series:
        series = f"⏱️ {_draft_length_label(draft)}"
    bot_xi = None
    if draft.get("vs_bot"):
        names = draft.get("bot_xi_names") or []
        bot_xi = [f"{i}. {n}" for i, n in enumerate(names, 1)]
    return chr_.created_blocks(
        title=title, host=draft.get("host") or {},
        target=draft.get("target") or {},
        host_team=host_team, target_team=target_team,
        host_code=_team_short_code(host_team, _side_league_key(draft, "host"), session),
        target_code=_team_short_code(target_team, _side_league_key(draft, "target"),
                                     session),
        host_emoji=_team_emoji(host_team), target_emoji=_team_emoji(target_team),
        series=series, bot_xi=bot_xi, instruction=draft.get("created_instruction"))


async def _send_challenge_xi_prompt(context, draft, message_obj):
    """Send the 'challenge created' recap + Playing XI selection keyboard."""
    draft_id = draft.get("draft_id")
    session = get_session()
    try:
        created_message = _challenge_created_text(draft, session)
        blocks = _challenge_created_blocks(draft, session)
    finally:
        session.close()
    if draft.get("vs_bot"):
        # Show the bot's locked-in XI here — it has no "Select XI" button of its
        # own, so this is the only place the user gets to see what they're up
        # against before the match starts.
        created_message += "\n" + _bot_xi_recap(draft)
    if message_obj is None:
        return
    try:
        sent = await R.reply_rich(
            message_obj, blocks, created_message,
            reply_markup=_challenge_xi_keyboard(draft_id, draft))
        _track_setup_msg(draft, sent)
    except Exception:
        logger.exception("Failed to send challenge created Playing XI message")


def _apply_pitch(draft, pitch):
    """Fix ``pitch`` on the draft and return the confirmation card for the chat.

    Also generates this surface's dynamic conditions + Pitch Report. The same
    conditions dict is threaded into the live match (handlers/cipl_play.py) so
    the weather actually nudges ball outcomes — not just flavour text.
    """
    draft["pitch_type"] = pitch
    try:
        from services.fiveday_rules import day_or_night, is_fiveday
        from services.pitch_report import build_pitch_report
        report_text, conditions = build_pitch_report(
            pitch, day_night=draft.get("fixture_day_night") or day_or_night(draft.get("mtest")),
            test=is_fiveday(draft.get("mtest")), ground=draft.get("home_ground"))
        draft["conditions"] = conditions
    except Exception:
        logger.exception("Failed to build pitch report")
        report_text = None
    text, draft["_pitch_card_blocks"] = locked_pitch_card(draft, pitch, report_text)
    return text


def locked_pitch_card(draft, pitch, report_text=None):
    header = (
        f"🏆 <b>{_esc(_league_battle_title(draft.get('league_name'), draft.get('mode')))}</b>\n"
        "═════════════════════════════\n"
        f"🟢 {_esc(draft.get('host_team'))}  🆚  {_esc(draft.get('target_team'))}\n"
    )
    locked_note = ""
    if (draft.get("t20_championship") or {}).get("pitch_mode") == "random":
        locked_note = "\n🎲 <i>Random pitch for this fixture.</i>"
    elif draft.get("pitch_locked"):
        home = draft.get("home_team")
        ground = draft.get("home_ground")
        if ground:
            from services import home_ground
            locked_note = (f"\n🏟 <b>{_esc(home_ground.words(ground))}</b>\n{_esc(home_ground.meaning(ground))}"
                           f"\n🔒 <i>{_esc(ground['team'])} are at home. The pitch is the same for both teams and can't change now.</i>")
        else:
            locked_note = ("\n🔒 <i>Fixed by the tournament fixture"
                           + (f" — {_esc(home)} are at home" if home else "")
                           + ". Nobody picks the surface for this match.</i>")
    blocks = chr_.pitch_locked_blocks(
        title=_league_battle_title(draft.get("league_name"), draft.get("mode")),
        host_team=draft.get("host_team") or "Host XI",
        target_team=draft.get("target_team") or "Guest XI",
        pitch=pitch, description=_pitch_desc(draft, pitch),
        report=report_text, locked_note=locked_note)
    if report_text:
        return header + "\n" + report_text + locked_note, blocks
    desc = _pitch_desc(draft, pitch)
    return (header + f"🌱 <b>Pitch:</b> {pitch}"
            + (f" — {desc}" if desc else "") + locked_note), blocks


def _resolve_fixture_venue(draft):
    """``(pitch, home_team_name)`` fixed by this tournament fixture, or ``(None, None)``.

    Read at the moment both teams are known — the fixture itself is only
    *reserved* later, at the toss, so this looks up the pair's earliest open
    fixture. Anything unexpected (no tournament, no schedule, host-picked pitch)
    comes back empty and the host's pitch picker runs as it always has.

    Raises ``home_ground.Refused`` when the match has to wait: its home pitch is being picked.
    """
    if not draft.get("is_tournament") or not draft.get("tournament_id"):
        return None, None
    from services.home_ground import Refused
    session = get_session()
    try:
        from models import Tournament
        from services import league_schedule_service
        tour = session.get(Tournament, int(draft["tournament_id"]))
        fixture = league_schedule_service.fixture_for_pair(
            session, tour.id, draft.get("host_team"), draft.get("target_team")) if tour else None
        if fixture:
            from services.tournament_match_settings import fixture_period
            draft["fixture_day_night"] = fixture_period(session, fixture)
        return league_schedule_service.locked_pitch_for_pair(
            session, tour, draft.get("host_team"), draft.get("target_team"), draft)
    except Refused:
        raise
    except Exception:
        logger.exception("Failed to resolve the fixture's locked pitch")
        return None, None
    finally:
        session.close()


def toss_call_buttons(button):
    return [[button("Heads", "heads"), button("Tails", "tails")]]


def toss_decision_buttons(button):
    return [[button("🏏 Bat First", "bat"), button("🎳 Bowl First", "bowl")]]


def _toss_call_keyboard(draft_id):
    return InlineKeyboardMarkup(toss_call_buttons(
        lambda label, call: InlineKeyboardButton(label, callback_data=f"cipl_coin_{call}_{draft_id}")))


def _toss_caller_side(draft):
    """The guest calls the toss — vs the bot the guest IS the bot, so the host."""
    return "host" if draft.get("vs_bot") else "target"


def toss_prompt_card(caller, *, selection_label="Playing XIs"):
    label, tg_id = _mention_parts(caller.get("tg_id"), caller.get("name") or "Guest")
    hint = f"The toss comes first — you'll pick your {selection_label} once it's decided."
    text = f"🪙 <b>TOSS</b>\n{_mention(tg_id, _esc(label))}, call the coin:\n\n<i>{hint}</i>"
    blocks = [R.heading("🪙 TOSS", size=3), R.paragraph([R.mention(label, tg_id), ", call the coin:"]),
              R.paragraph(R.italic(hint))]
    return text, blocks


async def _send_toss_prompt(context, draft, message_obj):
    """Post the Heads/Tails toss call for this draft and arm its clock."""
    draft_id = draft.get("draft_id")
    caller_side = _toss_caller_side(draft)
    caller = draft.get(caller_side) or {}
    caller_tg = caller.get("tg_id") or draft.get(f"{caller_side}_tg_id")
    selection_label = "3 batters and 2 bowlers" if draft.get("standalone_super_over") else "Playing XIs"
    text, _ = toss_prompt_card({**caller, "tg_id": caller_tg}, selection_label=selection_label)
    keyboard = _toss_call_keyboard(draft_id)
    # A tournament side is named ahead of the match, so nothing is left to pick.
    from handlers import named_teams
    named = await named_teams.before_toss(draft)
    if named:
        text = text.partition("\n\n")[0] + "\n\n" + named[0]
        keyboard = InlineKeyboardMarkup([*keyboard.inline_keyboard, *named[1]])
    try:
        if message_obj is not None:
            sent = await message_obj.reply_text(
                text, parse_mode="HTML", reply_markup=keyboard)
        else:
            sent = await context.bot.send_message(
                draft.get("chat_id"), text, parse_mode="HTML",
                reply_markup=keyboard)
        _track_setup_msg(draft, sent)
    except Exception:
        logger.exception("Failed to send challenge toss prompt")
    await _arm_selection_timer(context, draft, [caller_tg], "toss")


async def _after_toss_decided(context, draft, draft_id, message_obj, decision):
    """The toss is settled: record it, then put both Playing XIs on the match.

    In a tournament both sides are already named (``handlers.named_teams``), so
    the elevens are posted at once. Elsewhere each captain picks now, knowing
    whether they bat or bowl first. The match launches later from the MATCH
    READY card's Start Match button with the stored decision.
    """
    draft["toss_decision"] = decision
    if draft.get("standalone_super_over"):
        from handlers.super_over_squad import send_squad_pickers
        await send_squad_pickers(context, draft, message_obj)
        return
    from handlers import named_teams
    if await named_teams.after_toss(context, draft, draft_id, message_obj):
        return
    await _send_challenge_xi_prompt(context, draft, message_obj)
    # Both players now pick their Playing XI — arm the clock on both sides (only
    # the human side exists in a bot match).
    waiting = [draft.get("host_tg_id")]
    if not draft.get("vs_bot"):
        waiting.append(draft.get("target_tg_id"))
    await _arm_selection_timer(context, draft, waiting, "xi")


def _toss_summary_html(draft):
    """'X won the toss and elected to BAT — X bats first.' (or "" if undecided)."""
    side = draft.get("toss_winner_side")
    decision = draft.get("toss_decision")
    if side not in ("host", "target") or decision not in ("bat", "bowl"):
        return ""
    other = "host" if side == "target" else "target"
    winner = draft.get(side) or {}
    loser = draft.get(other) or {}
    win_name = winner.get("name") or ("Host" if side == "host" else "Guest")
    lose_name = loser.get("name") or ("Host" if other == "host" else "Guest")
    batting = win_name if decision == "bat" else lose_name
    return (f"🪙 <b>Toss:</b> {_esc(win_name)} won and elected to "
            f"<b>{'BAT' if decision == 'bat' else 'BOWL'}</b> — "
            f"{_esc(batting)} bats first.")


def _dressing_room(draft):
    from models import Tournament
    from services import dressing_room
    session = get_session()
    try:
        tour = session.get(Tournament, int(draft["tournament_id"]))
        return dressing_room.brief(session, tour, draft.get("host_team"), draft.get("target_team")) if tour else None
    finally:
        session.close()


def _talk_text(draft):
    done = [_esc(str((draft.get(side) or {}).get("name") or side.title()))
            for side in ("host", "target") if str(draft.get(f"{side}_tg_id")) in (draft.get("team_talks") or {})]
    return draft["dressing_room"] + (f"\n\n✅ {' and '.join(done)} gave a team talk." if done else "")


async def _send_dressing_room(context, draft):
    """Morale, unity, captain and crowd of both sides, with a team talk to pick.

    Never holds up or breaks the toss: any trouble just leaves it out.
    """
    if (not draft.get("is_tournament") or not draft.get("tournament_id")
            or draft.get("standalone_super_over") or draft.get("vs_bot")):
        return
    try:
        made = await asyncio.to_thread(_dressing_room, draft)
        if not made:
            return
        from services.dressing_room import TALKS
        draft["dressing_room"], draft["team_talks"] = made[0], {}
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton(label, callback_data=f"cl_talk_{draft.get('draft_id')}_{key}")
            for key, (label, _what) in TALKS.items()]]) if made[1] else None
        sent = await context.bot.send_message(
            draft.get("chat_id"), _talk_text(draft), parse_mode="HTML", reply_markup=keyboard)
        _track_setup_msg(draft, sent)
    except Exception:
        logger.exception("Dressing room message failed for draft %s", draft.get("draft_id"))


async def challenge_talk_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """cl_talk_{draft_id}_{talk}: a captain's secret team talk, changeable until the start."""
    from services.dressing_room import TALKS
    query = update.callback_query
    draft_id, _, key = query.data[len("cl_talk_"):].partition("_")
    draft = context.bot_data.get(_challenge_team_draft_key(int(draft_id))) if draft_id.isdigit() else None
    if not draft or key not in TALKS or not draft.get("dressing_room"):
        await query.answer("The match has started, so it is too late for a team talk.", show_alert=True)
        return
    who = str(query.from_user.id)
    if who not in (str(draft.get("host_tg_id")), str(draft.get("target_tg_id"))):
        await query.answer("Only the two captains can give a team talk.", show_alert=True)
        return
    talks = draft.setdefault("team_talks", {})
    first, talks[who] = who not in talks, key
    await query.answer(f"{TALKS[key][0]} it is. You can still change it before the match starts.", show_alert=True)
    if first:
        try:
            await query.edit_message_text(_talk_text(draft), parse_mode="HTML", reply_markup=query.message.reply_markup)
        except Exception:
            logger.debug("team talk message not updated", exc_info=True)


async def _after_pitch_selected(context, draft, draft_id, message_obj):
    """Everything that follows the surface being settled: bot XI, then the toss.

    The toss now comes BEFORE the Playing XI selection; the XI prompts follow
    from :func:`_after_toss_decided` once the winner has elected.
    """
    # Vs the bot: lock in its Playing XI now so the only thing left is the
    # human's own XI selection, which runs exactly as it does in /cipl.
    if draft.get("vs_bot") and not _autoconfirm_bot_xi(draft):
        await _disarm_selection_timer(context, draft)
        _release_draft_chat_lock(context.bot_data, draft)
        context.bot_data.pop(_challenge_team_draft_key(draft_id), None)
        if message_obj is not None:
            try:
                await message_obj.reply_text(
                    f"❌ The bot's team ({draft.get('target_team')}) doesn't have a "
                    f"squad it can field an XI from. Try /ciplbot again.")
            except Exception:
                logger.exception("ciplbot: failed to report a missing bot squad")
        return

    from services.s7 import matchday
    await matchday.before_toss(context, draft)
    await _send_dressing_room(context, draft)
    await _send_toss_prompt(context, draft, message_obj)


async def challenge_pitch_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """cl_pitch_{draft_id}_{idx} — host selects the pitch, then the toss opens."""
    query = update.callback_query
    try:
        _, _, draft_id, pitch_idx = query.data.split("_")
        draft_id = int(draft_id)
        pitch_idx = int(pitch_idx)
    except Exception:
        await query.answer("Invalid pitch selection.", show_alert=True)
        return

    draft = context.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft:
        await query.answer("This challenge is no longer active.", show_alert=True)
        return
    if pitch_idx < 0 or pitch_idx >= len(PITCH_TYPES):
        await query.answer("Invalid pitch selection.", show_alert=True)
        return

    # Only the host chooses the pitch. The guest (and anyone else) is told this
    # is the host's call — the guest's button on this prompt is Deny Match.
    host_tg_id = (draft.get("host") or {}).get("tg_id") or draft.get("host_tg_id")
    if query.from_user.id != host_tg_id:
        await query.answer("Only the host can select the pitch.", show_alert=True)
        return
    if draft.get("pitch_type"):
        await query.answer("Pitch already chosen.", show_alert=True)
        return

    pitch = PITCH_TYPES[pitch_idx]
    await query.answer(f"Pitch: {pitch}")
    confirm = _apply_pitch(draft, pitch)
    blocks = draft.pop("_pitch_card_blocks", None)
    try:
        if not await R.edit_rich(query, blocks, confirm):
            raise RuntimeError("the pitch confirmation edit was refused")
    except Exception:
        try:
            await query.edit_message_caption(caption=confirm, parse_mode="HTML")
        except Exception:
            logger.exception("Failed to update pitch confirmation message")

    await _after_pitch_selected(context, draft, draft_id,
                                getattr(query, "message", None))


async def _call_off(context, draft, draft_id):
    """Take a challenge down: both players and the chat are free again."""
    draft["called_off"] = True
    await _disarm_selection_timer(context, draft)
    _release_draft_chat_lock(context.bot_data, draft)
    context.bot_data.pop(_challenge_team_draft_key(draft_id), None)


async def challenge_deny_match_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """cl_denymatch_{draft_id} — only the guest may deny the match.

    This button sits on the pitch-selection prompt next to the host's pitch
    buttons. The guest pressing it tears down the challenge; the host pressing it
    is told to use their own command; anyone else is ignored.
    """
    query = update.callback_query
    try:
        _, _, draft_id = query.data.split("_")
        draft_id = int(draft_id)
    except Exception:
        await query.answer("Invalid request.", show_alert=True)
        return

    draft = context.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft:
        await query.answer("This challenge is no longer active.", show_alert=True)
        return

    host_tg_id = (draft.get("host") or {}).get("tg_id") or draft.get("host_tg_id")
    target_tg_id = (draft.get("target") or {}).get("tg_id") or draft.get("target_tg_id")

    # Only the guest denies; the host has their own command, others aren't part
    # of this challenge.
    if query.from_user.id == host_tg_id:
        await query.answer(
            "This button is not for you. Please use your own command.",
            show_alert=True)
        return
    if query.from_user.id != target_tg_id:
        await query.answer("Only the guest can deny this match.", show_alert=True)
        return

    await _call_off(context, draft, draft_id)
    await query.answer("Match denied.")
    target = draft.get("target") or {}
    message = (
        "❌ <b>Match denied</b> by "
        f"{_mention(target.get('tg_id'), target.get('name') or 'Guest')}."
    )
    try:
        await query.edit_message_text(message, parse_mode="HTML")
    except Exception:
        try:
            await query.edit_message_caption(caption=message, parse_mode="HTML")
        except Exception:
            logger.exception("Failed to update denied pitch selection message")
    if draft.get("matchday_msg_id") and draft.get("chat_id") is not None:
        try:
            await context.bot.delete_message(draft["chat_id"], draft["matchday_msg_id"])
        except Exception:
            logger.debug("match-day card could not be removed", exc_info=True)


def _challenge_xi_keyboard(draft_id, draft):
    host_label = _team_button_label("Select", draft.get("host_team"))
    if draft.get("vs_bot"):
        # The bot's XI is already locked in — only the human picks one.
        return InlineKeyboardMarkup([[
            InlineKeyboardButton(host_label, callback_data=f"cl_xi_{draft_id}_host"),
        ]])
    target_label = _team_button_label("Select", draft.get("target_team"))
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(host_label, callback_data=f"cl_xi_{draft_id}_host"),
        InlineKeyboardButton(target_label, callback_data=f"cl_xi_{draft_id}_target"),
    ]])


def _team_button_label(prefix, team_name):
    code = _team_short_code(team_name)
    return f"{prefix} {code} XI" if code else f"{prefix} XI"


def _team_short_code(team_name, league_key=None, session=None, team_id=None):
    """Short code (branding) for a team, resolved strictly within its league.

    ``team_id`` is the authoritative identity when the caller has it. Otherwise
    the stored ``short_name`` is read only from a team resolved inside the given
    ``league_key``'s league — never from a global name scan, which would leak a
    same-named team's branding from another league. With no league context the
    code is derived from the name's initials instead.
    """
    team_name = (team_name or "").strip()
    if not team_id and not team_name:
        return ""
    if team_name in IPL_TEAM_META:
        return IPL_TEAM_META[team_name][0]
    if session is not None and (team_id or league_key):
        try:
            league = _get_challenge_league_record(session, league_key) if league_key else None
            team = challenge_identity.resolve_team(
                session, team_id=team_id, team_name=team_name,
                league_id=(league.id if league is not None else None))
            short = (getattr(team, "short_name", None) or "").strip() if team else ""
            if short:
                return short.upper()
        except Exception:
            logger.exception("Failed to load challenge team short code for %s", team_name)
    # After the stored code: Challenge Data may reuse a built-in franchise name.
    if team_name in ispl_league.TEAM_META:
        return ispl_league.team_code(team_name)
    words = re.findall(r"[A-Za-z0-9]+", team_name)
    if len(words) > 1:
        return "".join(word[0] for word in words[:4]).upper()
    return team_name[:4].upper()


def _team_emoji(team_name):
    name = (team_name or "").strip()
    if name in ispl_league.TEAM_META:
        return ispl_league.team_emoji(name)
    return IPL_TEAM_META.get(name, (None, "🏏"))[1]


def _draft_length_label(draft):
    """``"6-over match"``, or ``"50-over ODI"`` once ODI rules apply. A Test has
    two innings a side, so its overs say nothing about how long it is."""
    if draft.get("mtest"):
        from services.mtest_rules import describe
        return describe(draft["mtest"])
    overs = draft.get("overs")
    if draft.get("ball_format") == "ODI":
        return f"{overs}-over ODI"
    return f"{overs}-over match"


def _challenge_created_text(draft, session=None):
    host = draft.get("host") or {}
    target = draft.get("target") or {}
    host_team = draft.get("host_team") or "Host XI"
    target_team = draft.get("target_team") or "Guest XI"
    host_code = _team_short_code(host_team, _side_league_key(draft, "host"), session)
    target_code = _team_short_code(target_team, _side_league_key(draft, "target"), session)
    host_team_line = f"{_team_emoji(host_team)} <b>{_esc(host_team)}</b>" + (f" ({_esc(host_code)})" if host_code else "")
    target_team_line = f"{_team_emoji(target_team)} <b>{_esc(target_team)}</b>" + (f" ({_esc(target_code)})" if target_code else "")
    # A league is "IPL — CHALLENGE"; a mode that is not a league already says
    # what it is, so appending "— CHALLENGE" would only repeat itself.
    title = (draft.get("league_name") or "IPL").upper()
    if draft.get("mode") not in INLINE_SQUAD_MODES:
        title = f"{title} — CHALLENGE"
    lines = [f"🏏 <b>{_esc(title)}</b>"]
    # CL Tour matches show their series position right under the title.
    if draft.get("cl_tour_id"):
        lines.append(
            f"🏆 <i>CL Tour · Match {draft.get('cl_tour_match_no')}"
            f"/{draft.get('cl_tour_match_count')}</i>")
    elif draft.get("fixture_line"):
        lines.append(f"<i>{_esc(draft['fixture_line'])}</i>")
    elif draft.get("overs"):
        lines.append(f"⏱️ <i>{_draft_length_label(draft)}</i>")
    lines.extend([
        "═════════════════════════════",
        f"👑 <b>Host:</b>  {_mention(host.get('tg_id'), _esc(host.get('name') or 'User 1'))}",
        f"    {host_team_line}",
        "         ⚔️  <b>VS</b>  ⚔️",
        f"⚔️ <b>Guest:</b> {_mention(target.get('tg_id'), _esc(target.get('name') or 'User 2'))}",
        f"    {target_team_line}",
        "═════════════════════════════",
        "🔥 <b>The battle is set!</b>",
        "",
        (_esc(draft["created_instruction"]) if draft.get("created_instruction") else
         "🎽 Both captains — tap your team below to pick your <b>Playing XI</b>."),
    ])
    return "\n".join(lines)


def _side_team_name(draft, side):
    """The team NAME ``side`` picked, read by the draft's own side key.

    Spelled as ``{side}_team`` rather than a host/target branch so the same
    selection helpers serve a draft with more than two sides — 3-Team Cricket
    uses ``p1``/``p2``/``p3`` (see handlers/threetc.py). Identical for the
    two-sided drafts, whose keys literally are ``host_team`` / ``target_team``.
    """
    if not side:
        return None
    return (draft or {}).get(f"{side}_team")


def _side_team_id(draft, side):
    """The ChallengeTeam.id pinned on the draft for ``side`` at selection, or None.

    This is the authoritative identity: it is stored the moment a team is chosen
    (see ``_pin_team_identity``) and does not depend on re-resolving a name or a
    league key later, so a same-named team in another league can never be
    substituted downstream.
    """
    if not side:
        return None
    raw = (draft or {}).get(f"{side}_team_id")
    try:
        return int(raw) if raw else None
    except (TypeError, ValueError):
        return None


def _resolve_team_id(session, draft, side):
    """Return the ChallengeTeam.id for ``side``'s team in this draft, or None.

    Prefers the id pinned at selection time (``{side}_team_id``) — the stable,
    league-scoped identity. Falls back, for legacy drafts that predate pinned
    ids, to an exact league-scoped name lookup via the centralized strict
    resolver. Never performs an unscoped cross-league name lookup, so the same
    team name in two leagues maps to two distinct ids — the key used to remember
    a user's last XI per team.
    """
    team_name = _side_team_name(draft, side)
    # An Auction League squad shares its franchise's NAME with the league team
    # but not its players: remembering its XI against that team would
    # overwrite the captain's saved /cipl XI with eleven strangers.
    if draft.get("mode") in INLINE_SQUAD_MODES:
        return None
    pinned = _side_team_id(draft, side)
    if not pinned and not team_name:
        return None
    try:
        league = _resolve_draft_league(session, draft, side)
        league_id = league.id if league is not None else None
        team = challenge_identity.resolve_team(
            session, team_id=pinned, team_name=team_name, league_id=league_id)
        return team.id if team is not None else None
    except Exception:
        logger.exception("Failed to resolve challenge team id for XI memory")
        return None


def _pin_team_identity(draft, side, session=None):
    """Resolve ``side``'s selected team to its ChallengeTeam.id and pin it.

    Stores ``{side}_team_id`` and ``{side}_league_id`` on the draft the moment a
    team is chosen, so every later step (XI picker, saved XI, bot XI, scorecard,
    stats, match state) uses the stable id instead of re-resolving a name. Pins
    nothing for modes whose squads live on the draft (``INLINE_SQUAD_MODES``) —
    their "team" is not a league ``ChallengeTeam``. Best-effort: a resolution
    failure leaves the id unset (the legacy name path still applies) and never
    interrupts selection.
    """
    if not side:
        return None
    if draft.get("mode") in INLINE_SQUAD_MODES:
        return None
    team_name = _side_team_name(draft, side)
    if not team_name:
        return None
    own_session = session is None
    if own_session:
        session = get_session()
    try:
        league = _resolve_draft_league(session, draft, side)
        if league is None:
            return None
        team = challenge_identity.resolve_team(
            session, team_name=team_name, league_id=league.id)
        if team is None:
            return None
        draft[f"{side}_team_id"] = int(team.id)
        draft[f"{side}_league_id"] = int(league.id)
        return int(team.id)
    except Exception:
        logger.exception("Failed to pin challenge team identity for %s", side)
        return None
    finally:
        if own_session:
            session.close()


def _persist_last_xi(draft, side, tg_id, player_ids):
    """Remember ``player_ids`` as ``tg_id``'s last confirmed XI for this team.

    Best-effort — resolving the team or saving must never interrupt match flow.
    Shared by the confirm path and post-confirm /change so a swap or reorder made
    after confirming still updates the saved XI.
    """
    try:
        session = get_session()
        try:
            team_id = _resolve_team_id(session, draft, side)
        finally:
            session.close()
        if team_id:
            save_last_xi(tg_id, team_id, player_ids)
    except Exception:
        logger.exception("Failed to persist last XI")


def _valid_saved_subset(saved_ids, players):
    """Saved player ids that still exist in the team's current roster, in saved
    (batting) order. Drops any player removed since the XI was saved, so a stale
    saved XI degrades gracefully instead of being discarded."""
    if not saved_ids:
        return []
    current = {int(getattr(p, "id")) for p in players}
    return [int(pid) for pid in saved_ids if int(pid) in current]


# Modes whose squads live on the draft itself rather than in a league team's
# ChallengePlayer rows: /cdraft (drafted pick by pick) and the Auction League
# (bought at auction, see services.auction_league_service).
INLINE_SQUAD_MODES = ("cdraft", "auction_league")


def _ispl_team_in_challenge_data(session, draft, side):
    """Is ``side``'s ISPL team one the admin set up in Challenge Data?

    The answer is remembered per side and team. The two sources number their
    players differently, so an XI picked from one must never be read back from
    the other because an admin added a team half way through the setup.
    """
    if _side_team_id(draft, side):
        return True
    team_name = _side_team_name(draft, side)
    known = (draft.get("ispl_squad_source") or {}).get(side)
    if known and known[0] == team_name:
        return bool(known[1])
    if session is None or not team_name:
        return False
    league = _resolve_draft_league(session, draft, side)
    stored = league is not None and challenge_identity.resolve_team(
        session, team_name=team_name, league_id=league.id) is not None
    draft.setdefault("ispl_squad_source", {})[side] = [team_name, stored]
    return stored


def inline_squad_cards(draft, side, session=None):
    """``side``'s squad when it lives on the draft, else ``None``.

    The cards present a ``ChallengePlayer``'s surface, so the XI picker, the
    rulebook and the engine conversion never need to know where they came from.
    """
    mode = draft.get("mode")
    if mode == "cdraft":
        from services import cdraft_service
        return cdraft_service.squad_cards(draft.get("cdraft") or {}, side)
    if mode == "auction_league":
        from services import auction_league_service
        return auction_league_service.squad_cards(draft, side)
    if ispl_league.is_ispl_league(_side_league_key(draft, side)):
        # Challenge Data runs /cispl like any other league. Only a team that is
        # not in it falls back to the built-in franchises.
        if _ispl_team_in_challenge_data(session, draft, side):
            return None
        return ispl_league.squad_cards(draft, side)
    return None


def _inline_saved_order(draft, side, players):
    """The one-tap XI for an inline squad: the draft order, or the best XI."""
    if draft.get("mode") == "cdraft":
        from services import cdraft_service
        return _valid_saved_subset(
            cdraft_service.squad_in_batting_order(draft.get("cdraft") or {}, side),
            players)
    try:
        from services.bot_xi_builder import build_challenge_bot_xi
        xi = build_challenge_bot_xi(players, *_challenge_xi_args(draft, side))
        return [int(p.id) for p in xi]
    except Exception:
        logger.exception("auction league: could not build the best XI")
        return []


def _query_team_players(session, draft, side):
    """Load a team's players for ``side``. Returns a (possibly empty) list when the
    team genuinely has no roster, but lets DB errors propagate so the caller can tell
    a real "no players" apart from a transient load failure (see below)."""
    # A /cdraft squad was built pick by pick from the master card catalogue, not
    # loaded from a league team. The drafted cards already present a
    # ChallengePlayer's surface (see services.cdraft_service.DraftCard), so
    # everything above this function — the XI picker, the rulebook, the engine
    # conversion — is unchanged by where the eleven came from.
    inline = inline_squad_cards(draft, side, session)
    if inline is not None:
        return inline

    team_name = _side_team_name(draft, side)
    pinned = _side_team_id(draft, side)
    if not pinned and not team_name:
        return []
    # Strict, league-scoped identity: load by the pinned id when present,
    # otherwise an exact league-scoped name lookup. Never a cross-league name
    # scan — a team whose league cannot be resolved loads an empty roster rather
    # than borrowing a same-named team's players from another league.
    league = _resolve_draft_league(session, draft, side)
    league_id = league.id if league is not None else None
    team = challenge_identity.resolve_team(
        session, team_id=pinned, team_name=team_name, league_id=league_id)
    if not team:
        return []
    players = (session.query(ChallengePlayer)
               .filter(ChallengePlayer.team_id == team.id)
               .order_by(ChallengePlayer.sort_order, ChallengePlayer.name)
               .all())
    # Every selection path must use the same fit squad: opening the picker,
    # later button taps, typed numbers, saved XIs, /change and the bot captain.
    out_list = []
    if draft.get("is_tournament") and draft.get("tournament_id"):
        from models import Tournament
        from services import injury_service
        tour = session.get(Tournament, int(draft["tournament_id"]))
        hurt_ids, hurt_rows = injury_service.unavailable_for_team(
            session, tour, team.id)
        out_list = [
            {"name": r.player_name or "Player", "injury": r.injury_type,
             "matches": int(r.matches_remaining or 0)}
            for r in hurt_rows]
        players = [p for p in players if int(p.id) not in hurt_ids]
    draft.setdefault("injured_out", {})[side] = out_list
    return players


def _challenge_team_players(session, draft, side):
    """Backward-compatible loader that swallows errors into an empty list.

    Kept for the post-open callbacks (toggle/confirm/quick-select) that run only
    after the squad has already loaded once. The squad-open path uses
    ``_load_team_players_with_retry`` instead so a transient DB blip there is not
    mistaken for a genuinely empty team and shown as "No players are configured".
    """
    try:
        return _query_team_players(session, draft, side)
    except Exception:
        logger.exception("Failed to load challenge team players for XI selection")
        return []


class _TeamPlayersLoadError(Exception):
    """Raised when a team's players could not be loaded due to a transient DB error
    (connection recycled/killed, pool timeout, etc.) rather than the team being empty."""


def _load_team_players_with_retry(draft, side, attempts=2):
    """Load a team's players using a fresh session per attempt, retrying once on a
    transient DB error before giving up.

    Returns ``(players, team_id, league_cfg)`` where ``league_cfg`` is ``None`` or a
    dict of the league's overseas/format settings read while the session is open (so
    no detached-instance access happens after it closes), plus ``injured_out`` — the
    players this side is missing, already removed from ``players``. Raises
    ``_TeamPlayersLoadError`` only when every attempt failed with an error — never for
    a genuinely empty roster (which comes back as an empty ``players`` list). This lets
    the squad-open path show a "tap again" hint on a transient blip instead of a
    misleading "no players" alert.
    """
    last_exc = None
    for _ in range(max(1, attempts)):
        session = get_session()
        try:
            players = _query_team_players(session, draft, side)
            team_id = _resolve_team_id(session, draft, side)
            league_cfg = _league_xi_config(session, draft, side)
            league_cfg["injured_out"] = (
                (draft.get("injured_out") or {}).get(side) or [])
            return players, team_id, league_cfg
        except Exception as exc:  # transient DB failure — retry with a fresh session
            last_exc = exc
            logger.exception("Failed to load challenge XI squad; will retry if attempts remain")
        finally:
            session.close()
    raise _TeamPlayersLoadError() from last_exc




def _challenge_xi_selection(draft, side):
    selections = draft.setdefault("xi_selections", {})
    return selections.setdefault(side, {"player_ids": [], "confirmed": False})


def _challenge_xi_ready(draft):
    selections = draft.get("xi_selections") or {}
    return bool(
        selections.get("host", {}).get("confirmed")
        and selections.get("target", {}).get("confirmed")
    )


def _game_mode_label(draft):
    """What the ready card says is about to be played: for a Test, its length."""
    if draft.get("mtest"):
        return _draft_length_label(draft)
    return draft.get("game_mode") or "Classic Challenge"


#: Under Match Ready when both teams were saved before the toss (handlers/named_teams.py).
XI_STILL_OPEN = "Until then both captains can still change their XI with the numbers in the list above, like /change 2 13."


def _challenge_match_ready_text(draft):
    host = draft.get("host") or {}
    target = draft.get("target") or {}
    league_name = draft.get("league_name") or "IPL"
    host_team = draft.get("host_team") or "Host XI"
    target_team = draft.get("target_team") or "Guest XI"
    host_code = _team_short_code(host_team, _side_league_key(draft, "host")) or host_team
    target_code = _team_short_code(target_team, _side_league_key(draft, "target")) or target_team
    pitch_profile = draft.get("pitch_profile") or draft.get("pitch_type") or "Balanced Pitch"
    if pitch_profile and not str(pitch_profile).lower().endswith("pitch"):
        pitch_profile = f"{pitch_profile} Pitch"
    return (
        "🏏 <b>MATCH READY!</b>\n\n"
        f"⚔️ <b>Challenge Mode:</b> {_esc(league_name)}\n\n"
        f"{_team_emoji(host_team)} <b>Host Team:</b> {_esc(host_team)}\n"
        f"👤 <b>Host:</b> {_mention(host.get('tg_id'), _esc(host.get('name') or 'Host'))}\n\n"
        f"{_team_emoji(target_team)} <b>Guest Team:</b> {_esc(target_team)}\n"
        f"👤 <b>Guest:</b> {_mention(target.get('tg_id'), _esc(target.get('name') or 'Guest'))}\n\n"
        f"🎮 <b>Game Mode:</b> {_esc(_game_mode_label(draft))}\n"
        f"🌱 <b>Pitch Profile:</b> {_esc(pitch_profile)}\n"
        + (f"{_toss_summary_html(draft)}\n" if _toss_summary_html(draft) else "")
        + "\n"
        f"🔥 {_esc(host_code)} vs {_esc(target_code)} is ready to begin!\n"
        + ("🟢 Click on Start Match" if draft.get("either_can_start") else
           f"🟢 {_mention(host.get('tg_id'), _esc(host.get('name') or 'Host'))} Click on Start Match")
        + (f"\n\n✏️ {XI_STILL_OPEN}" if draft.get("named_teams") else "")
    )


def start_match_buttons(button):
    return [[button("Start Match")]]


def _challenge_start_match_keyboard(draft_id):
    return InlineKeyboardMarkup(start_match_buttons(
        lambda label: InlineKeyboardButton(label, callback_data=f"cl_start_{draft_id}")))


# The Challenge League XI rulebook lives in services/xi_rules.py so the bot's XI
# builder (and its tests) can apply the same rules without importing this whole
# Telegram handler module. These aliases keep every existing call site unchanged.
_challenge_player_details = xi_rules.challenge_player_details
_challenge_player_category = xi_rules.challenge_player_category
_challenge_player_rating = xi_rules.challenge_player_rating


def _challenge_side_for_user(draft, tg_id):
    """Return 'host'/'target' for this Telegram id, or None if not a participant."""
    for side in ("host", "target"):
        if (draft.get(side) or {}).get("tg_id") == tg_id:
            return side
    return None


def _store_xi_message_ref(selection, message):
    """Remember the XI message so /change can edit it in place. No-op if unknown."""
    if message is None:
        return
    try:
        selection["msg_id"] = message.message_id
        selection["msg_chat_id"] = getattr(message, "chat_id", None) or message.chat.id
    except Exception:
        pass


_challenge_is_wicket_keeper = xi_rules.challenge_is_wicket_keeper
_challenge_is_bowling_option = xi_rules.challenge_is_bowling_option
_challenge_is_overseas = xi_rules.challenge_is_overseas
_challenge_xi_validation = xi_rules.validate_challenge_xi


def _challenge_overseas_rule(draft, side=None):
    """Read the selected side's rule, including drafts saved before rule modes."""
    per_side = (draft.get("side_overseas") or {}).get(side)
    if isinstance(per_side, dict):
        return xi_rules.overseas_rule(per_side.get("overseas_rule_mode"),
                                      per_side.get("min_overseas"), per_side.get("max_overseas"))
    if per_side:
        return xi_rules.overseas_rule(None, *per_side)
    return xi_rules.overseas_rule(draft.get("overseas_rule_mode"),
                                  draft.get("overseas_min"), draft.get("overseas_max"))


def _league_rule_config(rule):
    return {"overseas_rule_mode": rule.overseas_rule_mode,
            "overseas_min": rule.min_overseas, "overseas_max": rule.max_overseas}


def _league_xi_config(session, draft, side):
    """Read league and tournament settings while the database session is open."""
    if draft.get("mode") in ("cdraft", "auction_league"):
        return {}
    league = _resolve_draft_league(session, draft, side)
    config = {}
    if league is not None:
        config["ball_format"] = getattr(league, "match_format", None) or "T20"
    if draft.get("is_tournament") and draft.get("tournament_id"):
        from models import Tournament
        from services import tournament_service

        tour = session.get(Tournament, int(draft["tournament_id"]))
        if tour is not None:
            rule = tournament_service.tournament_overseas_rule(session, tour, league)
            config.update(_league_rule_config(rule))
            config["rating_rules"] = tournament_service.rating_rules(tour)
            return config
    if league is not None:
        config.update(_league_rule_config(xi_rules.resolve_overseas_rule(league)))
    return config


def _apply_league_xi_config(draft, side, config):
    if "overseas_rule_mode" in config:
        if draft.get("multi"):
            rule = _challenge_overseas_rule(config)
            draft.setdefault("side_overseas", {})[side] = rule._asdict()
        else:
            for key in ("overseas_rule_mode", "overseas_min", "overseas_max"):
                draft[key] = config[key]
    if "ball_format" in config and not draft.get("ball_format_locked"):
        draft["ball_format"] = config["ball_format"]
    if "rating_rules" in config:
        draft["rating_rules"] = config["rating_rules"]


def refresh_challenge_xi_rules(session, draft, side):
    _apply_league_xi_config(draft, side, _league_xi_config(session, draft, side))


def _challenge_xi_args(draft, side=None):
    rule = _challenge_overseas_rule(draft, side)
    return (*rule.limits, draft.get("rating_rules"), rule.overseas_rule_mode)


def _rating_rule_checks(draft, picked):
    """``[(met, "⭐ Rated ≤83: 2/3")]`` — the tournament's rating rules as
    live checkboxes for the XI picker; empty when there are none."""
    from services import rating_rules as RR
    rules = draft.get("rating_rules") or []
    ratings = [xi_rules.challenge_rating_or_none(p) for p in picked]
    out = []
    for rule, have in RR.progress(rules, ratings):
        need = rule["min_players"]
        out.append((have >= need,
                    f"⭐ Rated ≤{rule['max_rating']}: {have}/{need} (min {need})"))
    return out


def _injury_note(draft, side):
    """Lines naming the players this side is missing, or [] when nobody is out.

    The injured are already gone from the squad list, so without this the
    captain just finds a shorter list of names and no explanation.
    """
    rows = (draft.get("injured_out") or {}).get(side) or []
    if not rows:
        return []
    out = ["", "🚑 <b>Unavailable (injured):</b>"]
    for row in rows:
        n = int(row.get("matches") or 0)
        span = "1 more match" if n == 1 else f"{n} more matches"
        out.append(f"• {_esc(row.get('name') or 'Player')} — "
                   f"{_esc(row.get('injury') or 'injured')}, out {span}")
    return out


def _challenge_rule_checkbox(passed):
    return "☑️" if passed else "☐"


def _challenge_player_rating_suffix(player):
    """Return ` · {rating}` for display, or "" when the player has no rating."""
    rating = _challenge_player_rating(player)
    return f" · {rating}" if rating is not None else ""


TELEGRAM_MSG_LIMIT = 4096


def _join_within_limit(lines, *, limit=TELEGRAM_MSG_LIMIT, notice="… (list trimmed — use the numbers above)"):
    """Join lines into one message, trimming trailing lines to stay under Telegram's
    4096-char limit. Admin teams can be bulk-loaded with very large rosters, so an
    unbounded roster could otherwise exceed the limit and the picker would fail to
    open/update. Trailing lines (the redundant batting-order block, then the highest
    squad numbers) drop first, keeping the lower numbers and their mapping intact."""
    text = "\n".join(lines)
    if len(text) <= limit:
        return text
    budget = limit - len(notice) - 1
    kept = []
    total = 0
    for line in lines:
        add = len(line) + (1 if kept else 0)
        if total + add > budget:
            break
        kept.append(line)
        total += add
    kept.append(notice)
    return "\n".join(kept)


def _challenge_xi_text(draft, side, team_name, players, selected_ids):
    """Build the picker view: rule status that updates as players are picked.

    The squad itself lives on the numbered name buttons, so the text stays
    concise — header, live rule checkboxes, and the current batting order.
    """
    owner = draft.get(side) or {}
    selected_ids = [int(pid) for pid in selected_ids]
    selected_set = set(selected_ids)
    selected_players = [player for player in players if int(getattr(player, "id")) in selected_set]
    selected_players.sort(key=lambda player: selected_ids.index(int(getattr(player, "id"))))
    keeper_count = sum(1 for player in selected_players if _challenge_is_wicket_keeper(player))
    bowling_options = sum(1 for player in selected_players if _challenge_is_bowling_option(player))
    rule = _challenge_overseas_rule(draft, side)
    min_overseas, max_overseas = rule.limits
    lines = [
        f"🏏 <b>{_esc(team_name)} Playing XI Selection</b>",
        f"{_mention(owner.get('tg_id'), _esc(owner.get('name') or 'Player'))}, select exactly 11 players.",
        "Tap a player to add/remove, or reply with their numbers "
        "(e.g. <code>1 2 3 4 5 6 7 8 9 10 11</code>).",
        "",
        f"<b>Selected:</b> {len(selected_ids)}/11",
        "",
        "<b>Rules:</b>",
        f"{_challenge_rule_checkbox(keeper_count >= 1)} 1 Wicket Keeper ({keeper_count}/1)",
        f"{_challenge_rule_checkbox(bowling_options >= 5)} At least 5 Bowling Options ({bowling_options}/5)",
    ]
    if rule.disabled:
        lines.append("Overseas Rule: Disabled")
    elif min_overseas > 0 or max_overseas < 11:
        overseas_count = sum(1 for player in selected_players if _challenge_is_overseas(player))
        overseas_ok = min_overseas <= overseas_count <= max_overseas
        lines.append(
            f"{_challenge_rule_checkbox(overseas_ok)} Overseas ✈️ {overseas_count} "
            f"(min {min_overseas} / max {max_overseas})"
        )
    for ok, text in _rating_rule_checks(draft, selected_players):
        lines.append(f"{_challenge_rule_checkbox(ok)} {text}")
    lines.append("• Selection order becomes batting order")
    lines.extend(_injury_note(draft, side))
    if selected_players:
        lines.extend(["", "<b>Batting order:</b>"])
        street = is_street_draft(draft)
        for idx, player in enumerate(selected_players, start=1):
            # In street cricket the XI that works in a T20 is not automatically
            # the XI for a tape ball, so each pick says how it suits the game.
            note = f" · {_street_note(player)}" if street else ""
            lines.append(f"{idx}. {_esc(player.name)} "
                         f"({_esc(_challenge_player_category(player))}){note}")
    return _join_within_limit(lines)


def _street_note(player):
    """``ispl_rules.street_profile`` for a ChallengePlayer-shaped squad member."""
    from services import ispl_rules
    details = xi_rules.challenge_player_details(player)
    return ispl_rules.street_profile({
        "bat_rating": details.get("bat_rating"),
        "bowl_style": details.get("bowl_style"),
    })


def _challenge_xi_confirmed_text(draft, side, team_name, players, selected_ids):
    """XI/bench view: 1-11 Playing XI (batting order), bench continuing from 12."""
    selected_ids = [int(pid) for pid in selected_ids]
    pid_map = {int(getattr(player, "id")): player for player in players}
    xi_players = [pid_map[pid] for pid in selected_ids if pid in pid_map]
    bench_players = [player for player in players if int(getattr(player, "id")) not in set(selected_ids)]
    lines = [f"✅ <b>{_esc(team_name)} Playing XI</b>", "", "<b>🏏 Playing XI</b>"]
    for idx, player in enumerate(xi_players, start=1):
        lines.append(f"{idx}. {_esc(player.name)} ({_esc(_challenge_player_category(player))}){_challenge_player_rating_suffix(player)}")
    if bench_players:
        lines.extend(["", "<b>🪑 Bench</b>"])
        for idx, player in enumerate(bench_players, start=12):
            lines.append(f"{idx}. {_esc(player.name)} ({_esc(_challenge_player_category(player))}){_challenge_player_rating_suffix(player)}")
    if not draft.get("fixed_xi"):
        lines.extend([
            "",
            "✏️ Swap a player with <code>/change &lt;out&gt; &lt;in&gt;</code> — e.g. <code>/change 2 13</code>",
        ])
    return _join_within_limit(lines)


# ── The XI, announced ────────────────────────────────────────────────
# A confirmed Playing XI is the one message in a Challenge League match that
# everybody reads twice: once to check the order, and again during the match to
# find out who is in next. The HTML version is a numbered list, which puts the
# role in brackets after a name of unpredictable length; the block version is
# ``services.match_rich.playing_xi_blocks`` — a native table with the number,
# the name and the role in their own columns, and the bench behind a collapsed
# ``details`` rather than a second list nobody scrolls to.


def _challenge_xi_confirmed_blocks(draft, side, team_name, players,
                                   selected_ids):
    """The confirmed XI as blocks — the twin of the text renderer above.

    Same 1-11 batting order and same 12.. bench numbering, because those are
    the numbers a captain types at ``/change``.
    """
    try:
        return _challenge_xi_confirmed_tree(draft, side, team_name, players,
                                            selected_ids)
    except Exception:
        # None sends the HTML twin; an XI announcement is never worth losing.
        logger.exception("challenge confirmed-XI blocks failed to build")
        return None


def _challenge_xi_confirmed_tree(draft, side, team_name, players, selected_ids):
    selected_ids = [int(pid) for pid in selected_ids]
    pid_map = {int(getattr(player, "id")): player for player in players}
    xi = [pid_map[pid] for pid in selected_ids if pid in pid_map]
    bench = [player for player in players
             if int(getattr(player, "id")) not in set(selected_ids)]
    owner = draft.get(side) or {}
    label, tg_id = _mention_parts(owner.get("tg_id"),
                                  owner.get("name") or "Captain")
    return match_rich.playing_xi_blocks(
        team_name, xi, bench=bench,
        subtitle=["👤 ", R.mention(R.bold(label), tg_id)],
        footer=None if draft.get("fixed_xi") else
        ["✏️ Swap a player with ", R.code("/change <out> <in>"), " — e.g. ", R.code("/change 2 13")],
        name_of=lambda player: player.name,
        detail_of=lambda player: (
            _challenge_player_category(player)
            + (_challenge_player_rating_suffix(player) or "")))


def _challenge_xi_picker_blocks(draft, side, team_name, players, selected_ids):
    """The live picker: the rule sheet as a real checklist, order underneath.

    The HTML renders each rule with a ☑️/☐ character it has to draw itself.
    A checkbox list is the block the API has for exactly this, so the ticks are
    the client's and the rules read as the conditions they are.
    """
    try:
        return _challenge_xi_picker_tree(draft, side, team_name, players,
                                         selected_ids)
    except Exception:
        logger.exception("challenge XI picker blocks failed to build")
        return None


def _challenge_xi_picker_tree(draft, side, team_name, players, selected_ids):
    owner = draft.get(side) or {}
    selected_ids = [int(pid) for pid in selected_ids]
    selected_set = set(selected_ids)
    picked = [p for p in players if int(getattr(p, "id")) in selected_set]
    picked.sort(key=lambda p: selected_ids.index(int(getattr(p, "id"))))
    keepers = sum(1 for p in picked if _challenge_is_wicket_keeper(p))
    bowling = sum(1 for p in picked if _challenge_is_bowling_option(p))
    rule = _challenge_overseas_rule(draft, side)
    lo, hi = rule.limits

    label, tg_id = _mention_parts(owner.get("tg_id"),
                                  owner.get("name") or "Player")
    rules = [(keepers >= 1, f"1 Wicket Keeper ({keepers}/1)"),
             (bowling >= 5, f"At least 5 Bowling Options ({bowling}/5)")]
    if not rule.disabled and (lo > 0 or hi < 11):
        overseas = sum(1 for p in picked if _challenge_is_overseas(p))
        rules.append((lo <= overseas <= hi,
                      f"Overseas ✈️ {overseas} (min {lo} / max {hi})"))
    rules.extend(_rating_rule_checks(draft, picked))

    blocks = [
        R.heading(f"🏏 {team_name} — Playing XI Selection", size=3),
        R.paragraph([R.mention(R.bold(label), tg_id),
                     ", select exactly 11 players."]),
        R.paragraph(["Tap a player to add/remove, or reply with their numbers "
                     "— e.g. ", R.code("1 2 3 4 5 6 7 8 9 10 11"), "."]),
        R.paragraph([R.bold("Selected: "),
                     R.bold(f"{len(selected_ids)}/11")]),
        R.checklist(rules),
    ]
    if rule.disabled:
        blocks.append(R.paragraph("Overseas Rule: Disabled"))
    blocks.append(R.paragraph(R.italic("Selection order becomes batting order.")))
    injured = (draft.get("injured_out") or {}).get(side) or []
    if injured:
        blocks.append(R.details(
            R.bold(f"🚑 Unavailable — injured ({len(injured)})"),
            [R.list_block([
                [R.bold(row.get("name") or "Player"), " — ",
                 row.get("injury") or "injured", ", out ",
                 ("1 more match" if int(row.get("matches") or 0) == 1
                  else f"{int(row.get('matches') or 0)} more matches")]
                for row in injured])]))
    if picked:
        blocks.append(R.table(
            [[R.cell(R.bold("#"), header=True, align="center"),
              R.cell(R.bold("PLAYER"), header=True),
              R.cell(R.bold("ROLE"), header=True, align="right")]]
            + [[R.cell(str(i), align="center"), R.cell(p.name),
                R.cell(_challenge_player_category(p), align="right")]
               for i, p in enumerate(picked, 1)],
            bordered=True, compact=True, caption=R.bold("Batting order")))
    return blocks


def _challenge_match_ready_blocks(draft):
    """The Match Ready card as blocks — the twin of the text renderer above."""
    try:
        host = draft.get("host") or {}
        target = draft.get("target") or {}
        host_team = draft.get("host_team") or "Host XI"
        target_team = draft.get("target_team") or "Guest XI"
        host_code = _team_short_code(host_team, _side_league_key(draft, "host")) or host_team
        target_code = _team_short_code(target_team, _side_league_key(draft, "target")) or target_team
        pitch_profile = (draft.get("pitch_profile") or draft.get("pitch_type")
                         or "Balanced Pitch")
        if pitch_profile and not str(pitch_profile).lower().endswith("pitch"):
            pitch_profile = f"{pitch_profile} Pitch"
        host_label, host_tg = _mention_parts(host.get("tg_id"),
                                             host.get("name") or "Host")
        guest_label, guest_tg = _mention_parts(target.get("tg_id"),
                                               target.get("name") or "Guest")
        return [
            R.heading("🏏 MATCH READY!", size=2),
            R.table([
                [R.cell(f"{_team_emoji(host_team)} Host"),
                 R.cell(R.bold(host_team)),
                 R.cell(R.mention(host_label, host_tg), align="right")],
                [R.cell(f"{_team_emoji(target_team)} Guest"),
                 R.cell(R.bold(target_team)),
                 R.cell(R.mention(guest_label, guest_tg), align="right")],
            ], bordered=True, striped=True, compact=True),
            R.table([
                [R.cell(R.bold("⚔️ Challenge Mode")),
                 R.cell(draft.get("league_name") or "IPL")],
                [R.cell(R.bold("🎮 Game Mode")),
                 R.cell(_game_mode_label(draft))],
                [R.cell(R.bold("🌱 Pitch Profile")), R.cell(pitch_profile)],
            ], bordered=True, compact=True),
            R.pullquote(R.bold(f"🔥 {host_code} vs {target_code}"),
                        caption="Ready to begin"),
            R.footer(["🟢 Tap ", R.bold("Start Match"), "."] if draft.get("either_can_start") else
                     ["🟢 ", R.mention(R.bold(host_label), host_tg), ", tap ", R.bold("Start Match"), "."]),
            *([R.paragraph(f"✏️ {XI_STILL_OPEN}")] if draft.get("named_teams") else ()),
        ]
    except Exception:
        logger.exception("challenge match-ready blocks failed to build")
        return None


def _challenge_xi_player_keyboard(draft_id, side, players, selected_ids,
                                  saved_available=False, team_code="",
                                  saved_label=None, *, button=None, team_size=11):
    """Numbered name buttons (2/row), e.g. "1. Dhoni". A ✅ marks picked players;
    the button text carries the roster number + name, the callback carries
    player_id so the toggle handler is unchanged. Confirm appears when the side is full.

    When ``saved_available`` is set and nothing is picked yet, a one-tap
    "⚡ Use my last {CODE} XI" button is shown on top — it loads (and, if fully
    valid, instantly confirms) the user's last saved XI for this team.
    ``saved_label`` overrides that wording where the one-tap XI is not a saved
    one — /cdraft offers the order the captain just drafted."""
    if button is None:
        def button(label, action, *values):
            suffix = "".join(f"_{value}" for value in values)
            return InlineKeyboardButton(label, callback_data=f"cl_{action}_{draft_id}_{side}{suffix}")
    selected_set = {int(pid) for pid in selected_ids}
    rows = []
    if saved_available and not selected_ids:
        label = saved_label or (f"⚡ Use my last {team_code} XI" if team_code
                                else "⚡ Use my last XI")
        rows.append([button(label, "useprev")])
    row = []
    for idx, player in enumerate(players, start=1):
        player_id = int(getattr(player, "id"))
        mark = "✅ " if player_id in selected_set else ""
        row.append(button(f"{mark}{idx}. {player.name}", "pick", player_id))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    control = []
    if len(selected_ids) == team_size:
        control.append(button("✅ Confirm eight" if team_size == 8 else "✅ Confirm XI", "confirm"))
    if selected_ids:
        control.append(button("🧹 Clear", "clear"))
    if control:
        rows.append(control)
    return InlineKeyboardMarkup(rows)


def _challenge_xi_postselect_keyboard(draft_id, side, confirmed):
    """Keyboard for the XI/bench view (after a full 11 is picked or confirmed)."""
    if confirmed:
        return InlineKeyboardMarkup([[
            InlineKeyboardButton("✏️ Edit XI", callback_data=f"cl_edit_{draft_id}_{side}"),
        ]])
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirm XI", callback_data=f"cl_confirm_{draft_id}_{side}"),
        InlineKeyboardButton("✏️ Edit", callback_data=f"cl_edit_{draft_id}_{side}"),
    ]])


def _same_team_challenge_enabled(session=None, league_key=None):
    try:
        if session is not None and league_key:
            league = _get_challenge_league_record(session, league_key)
            if league is not None and hasattr(league, "same_team_allowed"):
                return bool(league.same_team_allowed)
        from services.config_service import get_allow_same_team_challenge
        return bool(get_allow_same_team_challenge(session))
    except Exception:
        logger.exception("Failed to read same-team challenge config")
        return False


def _same_team_allowed_for_draft(draft):
    session = get_session()
    try:
        return _same_team_challenge_enabled(session, _side_league_key(draft, "target"))
    finally:
        session.close()


def _team_picker_blocks(draft, player_key):
    """The team picker as blocks — the twin of :func:`_team_picker_prompt`.

    Only used on the text path. Most leagues carry a banner image, and the
    picker then lives in that photo's caption — ``sendRichMessage`` does not
    replace a caption, so a league with a banner keeps the HTML and the two
    cards stay the same shape as each other.
    """
    return chr_.team_picker_blocks(
        title=_league_battle_title(draft.get("league_name")),
        player=draft.get(player_key) or {},
        league_name=_picker_league_name(draft, player_key),
        status_lines=(["⚡ UNRANKED SUPER OVER · 6 balls · 2 wickets"]
                      if draft.get("standalone_super_over") else [])
                     + _team_selection_status(draft),
        action=(", pick a league." if _multi_side_needs_league(draft, player_key)
                else None))


def _picker_league_name(draft, player_key):
    """The league ``player_key`` is picking a team from."""
    if draft.get("multi"):
        return draft.get(f"{player_key}_league_name") or draft.get("league_name")
    return draft.get("league_name")


def _team_picker_prompt(draft, player_key):
    league_name = draft.get("league_name")
    player = draft.get(player_key) or {}
    mention = _mention(player.get("tg_id"), player.get("name") or "Player")
    lines = [
        f"🏆 <b>{_league_battle_title(league_name)}</b>",
        "═════════════════════════════",
    ]
    if draft.get("standalone_super_over"):
        lines.append("⚡ <b>UNRANKED SUPER OVER · 6 balls · 2 wickets</b>")
    lines.extend(_team_selection_status(draft))
    if len(lines) > 2:
        lines.append("")
    if _multi_side_needs_league(draft, player_key):
        fmt = ("The Hundred (100 balls)" if draft.get("ball_format") == "The100"
               else f"{draft.get('overs') or 20} overs")
        if draft.get("mtest"):
            from handlers.letsplay import draft_format_label
            lines.append(f"🏏 <i>{draft_format_label(draft)}</i>")
        else:
            lines.append(f"🎾 <i>ISPL street rules · {fmt}</i>" if is_street_draft(draft)
                         else f"🔀 <i>Multi League · {fmt}</i>")
        lines.append(f"{mention}, please pick a league.")
    else:
        lines.append(f"{mention}, please select your "
                     f"{_esc(str(_picker_league_name(draft, player_key) or ''))} team.")
    return "\n".join(lines)


def _local_static_path(image_url):
    if not image_url or not image_url.startswith("/static/"):
        return None
    candidate = os.path.abspath(os.path.join(os.getcwd(), image_url.lstrip("/")))
    static_root = os.path.abspath(os.path.join(os.getcwd(), "static"))
    if candidate.startswith(static_root + os.sep) and os.path.exists(candidate):
        return candidate
    return None


async def _send_league_team_picker(update, context, *, challenger, target, league_key, league_name, league_record, teams, session=None, tournament_id=None, tournament_name=None, is_tournament=False, vs_bot=False, owner_locked=False, host_teams=None, guest_teams=None, overs=None, multi_leagues=None, ball_format=None, odi_settings=None, standalone_super_over=False, host_picks_league=False, mtest=None):
    # ``effective_message`` rather than ``update.message`` so this also works when
    # the picker is opened from a button (the /ciplbot Rematch), where
    # ``update.message`` is None.
    reply = update.effective_message
    if reply is None:
        logger.warning("league team picker: no message to reply to")
        return
    # One game per chat / one match per player (any game mode). Block early so a
    # Challenge League draft can't start on top of a live match in this chat or
    # while either player is already busy elsewhere.
    cid = update.effective_chat.id
    # One league setup per chat: block a second challenge while another player's
    # team/player selection is still under way in this group.
    if _active_draft_in_chat(context.bot_data, cid) or _waiting_cm_lobby_in_chat(context.bot_data, cid):
        await reply.reply_text(
            "⚠️ A Challenge League team selection is already in progress in this chat. "
            "Finish, cancel, or deny it before starting another.",
            parse_mode="HTML")
        return
    if session is not None:
        chat_busy = _active_match_in_chat(session, cid) or _active_cric_match_in_chat(session, cid)
        if chat_busy:
            await reply.reply_text(_chat_busy_message(chat_busy), parse_mode="HTML")
            return
        host_busy = _active_match_for_user(session, challenger.id, include_events=True)
        if host_busy:
            await reply.reply_text(_user_busy_message(host_busy), parse_mode="HTML",
                                            disable_web_page_preview=True)
            return
        # The bot opponent is one shared User row that sits in every concurrent
        # practice match, so checking it would block the second /ciplbot.
        guest_busy = None if vs_bot else _active_match_for_user(session, target.id, include_events=True)
        if guest_busy:
            await reply.reply_text(
                f"⚠️ {_user_label(target)} is already in an active match "
                f"(#{guest_busy.id}). They must finish it first.",
                parse_mode="HTML", disable_web_page_preview=True)
            return

    draft_id = random.randint(100000, 999999)
    while context.bot_data.get(_challenge_team_draft_key(draft_id)):
        draft_id = random.randint(100000, 999999)
    # Resolve short codes once (a session is in scope here) so button labels and
    # later re-renders in the callback stay consistent without re-querying.
    team_codes = {t: (_team_short_code(t, league_key, session) or t) for t in teams}
    context.bot_data[_challenge_team_draft_key(draft_id)] = {
        "draft_id": draft_id,
        "chat_id": update.effective_chat.id,
        "host_user_id": challenger.id,
        "host_tg_id": challenger.telegram_id,
        "target_user_id": target.id,
        "target_tg_id": target.telegram_id,
        "league_key": league_key,
        "league_name": league_name,
        # Official tournament match? The tournament id is carried through the
        # whole draft → toss → play flow so the result is recorded against it.
        "is_tournament": bool(is_tournament),
        "tournament_id": tournament_id,
        # The tournament's own name, so the live match card can announce the
        # competition instead of the league it is played under.
        "tournament_name": tournament_name,
        # Owner-locked tournament: the teams each side is allowed to pick,
        # resolved once here so the picker and its re-renders agree.
        "owner_locked": bool(owner_locked),
        "host_allowed_teams": list(host_teams) if host_teams is not None else None,
        "target_allowed_teams": list(guest_teams) if guest_teams is not None else None,
        # /ciplbot: the "target" is the AI opponent. It picks its own team and
        # Playing XI, calls nothing, and the match is unranked practice.
        "vs_bot": bool(vs_bot),
        "standalone_super_over": bool(standalone_super_over),
        # Custom length for a friendly (/cipl 6); None = the full 20. Never set
        # for a tournament match — see cipl_play._launch_after_toss.
        "overs": (int(overs) if overs and not is_tournament else None),
        "teams": teams,
        "team_codes": team_codes,
        # /cipl multi: each side picks a league (from this list), then a team.
        "multi": bool(multi_leagues),
        "multi_leagues": list(multi_leagues or []),
        # /cispl: one league for the match. The host picks it, and the guest
        # goes straight to that league's teams.
        "host_picks_league": bool(host_picks_league),
        # /cmtest and /ctest: the Test format key, or None.
        "mtest": mtest,
        "turn": "host",
        "host": {
            "user_id": challenger.id,
            "tg_id": challenger.telegram_id,
            "name": _user_label(challenger),
        },
        "target": {
            "user_id": target.id,
            "tg_id": target.telegram_id,
            # The AI opponent shows as "🤖 Bot" everywhere, not as the internal
            # username of the shared bot User row.
            "name": "🤖 Bot" if vs_bot else _user_label(target),
        },
        "created_at": datetime.utcnow().isoformat(),
    }
    # Lock this chat to the new draft so a concurrent league challenge is refused.
    context.bot_data[_challenge_draft_chat_key(update.effective_chat.id)] = draft_id
    draft = context.bot_data[_challenge_team_draft_key(draft_id)]
    # Pin the league by id (mirrors the CL-tour path) so roster/team resolution at
    # XI-selection time uses the exact league whose teams populated this picker.
    # Without this the XI step re-resolves the league from league_key alone, which
    # can land on a different active league sharing the same key/command — whose id
    # has no matching team — yielding a spurious "No players are configured" alert.
    if league_record is not None:
        draft["league_id"] = league_record.id
    if ball_format:
        # Chosen on the command (/cipl multi 100B, or an over count of 21+
        # which is an ODI) — the leagues' own formats must not override it at
        # XI selection.
        draft["ball_format"] = ball_format
        draft["ball_format_locked"] = True
    if odi_settings:
        # Verified when the command was typed, pinned here so the match plays
        # the tuning and measured reference that were current at that moment —
        # a later release cannot change a game already being set up.
        draft["odi_settings"] = odi_settings
    caption = _team_picker_prompt(draft, "host")
    markup = _team_keyboard_for(draft, draft_id)
    image_url = _league_image_url(league_record)
    local_path = _local_static_path(image_url)
    sent = None
    try:
        if image_url:
            try:
                if local_path:
                    with open(local_path, "rb") as photo:
                        sent = await reply.reply_photo(photo=photo, caption=caption, parse_mode="HTML", reply_markup=markup)
                else:
                    sent = await reply.reply_photo(photo=image_url, caption=caption, parse_mode="HTML", reply_markup=markup)
            except Exception:
                logger.exception("Failed to send league image for %s; falling back to text", league_key)
                sent = None
        if sent is None:
            sent = await R.reply_rich(reply, _team_picker_blocks(draft, "host"),
                                      caption, reply_markup=markup)
    except Exception:
        # The draft + chat lock were installed before this send; if we couldn't
        # post the picker at all, release them so the chat isn't locked with no
        # buttons and no expiry timer (there's no participant to cancel it).
        logger.exception("Failed to send league team picker; releasing draft lock")
        _release_draft_chat_lock(context.bot_data, draft)
        context.bot_data.pop(_challenge_team_draft_key(draft_id), None)
        return
    _track_setup_msg(draft, sent)

    # Free the chat lock if this draft is abandoned mid-selection (app crash,
    # network loss) and never started — mirrors the /cm lobby expiry.
    try:
        if context.job_queue:
            context.job_queue.run_once(
                _expire_challenge_draft, CHALLENGE_DRAFT_EXPIRE,
                name=f"cl_draft_{draft_id}",
                data={"draft_id": draft_id, "chat_id": cid,
                      "message_id": sent.message_id},
            )
    except Exception:
        logger.exception("Failed to schedule challenge draft expiry")

    # Start the per-turn selection clock on the host (they pick their team first).
    await _arm_selection_timer(context, draft, [draft.get("host_tg_id")], "team")


async def launch_cl_tour_match(context, *, message_obj, chat_id, host, target,
                              league_key, league_name, league_record,
                              host_team, target_team, session,
                              cl_tour_id=None, cl_tour_match_id=None, cl_tour_match_no=None,
                              cl_tour_match_count=None, championship=None, warmup=None):
    """Open a fixed-team Challenge League Tour, World T20 or warm-up fixture.

    The league and both teams are fixed at tour-creation time, so this builds a
    Challenge League draft that is already at the ``turn == "complete"`` state and
    jumps straight to the host's pitch-selection step. From there the regular
    /cipl flow (pitch → toss → Playing XI → over-by-over) runs unchanged. The
    ``cl_tour_*`` tags ride the draft → match state so the result is recorded
    back into the series (see handlers/cipl_play.py).

    Returns (ok, error_message). On a guard failure ok is False and the caller
    surfaces error_message.
    """
    # Same concurrency guards as a normal league challenge: one setup per chat,
    # one live match per chat, one live match per player.
    if _active_draft_in_chat(context.bot_data, chat_id) or _waiting_cm_lobby_in_chat(context.bot_data, chat_id):
        return False, ("⚠️ A Challenge League team selection is already in progress "
                       "in this chat. Finish, cancel, or deny it first.")
    if session is not None:
        chat_busy = _active_match_in_chat(session, chat_id) or _active_cric_match_in_chat(session, chat_id)
        if chat_busy:
            return False, _chat_busy_message(chat_busy)
        if _active_match_for_user(session, host.id, include_events=True):
            return False, _user_busy_message(_active_match_for_user(session, host.id, include_events=True))
        if _active_match_for_user(session, target.id, include_events=True):
            return False, (f"⚠️ {_user_label(target)} is already in an active match. "
                           "They must finish it first.")
        # Also block a live Mini-App cric match for either player (DB-backed).
        if _active_cric_match_for_user(session, host.id):
            return False, "⚠️ You already have an active match — finish it first."
        if _active_cric_match_for_user(session, target.id):
            return False, (f"⚠️ {_user_label(target)} already has an active match — "
                           "they must finish it first.")
    # Block if either player is tied up in an in-memory lobby (a /wpm cric lobby
    # or a /cm lobby) that hasn't produced a Match row yet — otherwise the second
    # flow to launch is only rejected later at toss, stranding this setup.
    if _cric_lobby_for_user(context.bot_data, host.id) or _cm_user_lobby(context.bot_data, host.id):
        return False, "⚠️ You already have a waiting match lobby — finish it first."
    if _cric_lobby_for_user(context.bot_data, target.id) or _cm_user_lobby(context.bot_data, target.id):
        return False, (f"⚠️ {_user_label(target)} already has a waiting match lobby — "
                       "they must finish it first.")

    draft_id = random.randint(100000, 999999)
    while context.bot_data.get(_challenge_team_draft_key(draft_id)):
        draft_id = random.randint(100000, 999999)

    teams = [host_team, target_team]
    team_codes = (championship["team_codes"] if championship else
                  {t: (_team_short_code(t, league_key, session) or t) for t in teams})
    context.bot_data[_challenge_team_draft_key(draft_id)] = {
        "draft_id": draft_id,
        "chat_id": chat_id,
        "host_user_id": host.id,
        "host_tg_id": host.telegram_id,
        "target_user_id": target.id,
        "target_tg_id": target.telegram_id,
        "league_key": league_key,
        "league_name": league_name,
        # A warm-up follows the tournament's rules until the first ball, and is
        # then taken out of it (services.warmups).
        "is_tournament": bool(warmup),
        "tournament_id": warmup["tournament_id"] if warmup else None,
        "teams": teams,
        "team_codes": team_codes,
        "turn": "complete",
        "host_team": host_team,
        "target_team": target_team,
        "host": {"user_id": host.id, "tg_id": host.telegram_id, "name": _user_label(host)},
        "target": {"user_id": target.id, "tg_id": target.telegram_id, "name": _user_label(target)},
        # CL Tour wiring — threaded through to the live match state for result
        # recording, and shown in the challenge-created recap.
        "cl_tour_id": cl_tour_id,
        "cl_tour_match_id": cl_tour_match_id,
        "cl_tour_match_no": cl_tour_match_no,
        "cl_tour_match_count": cl_tour_match_count,
        "created_at": datetime.utcnow().isoformat(),
    }
    context.bot_data[_challenge_draft_chat_key(chat_id)] = draft_id
    draft = context.bot_data[_challenge_team_draft_key(draft_id)]
    if championship:
        draft["t20_championship"] = championship
        draft["stadium"] = championship["stadium"]
        draft["tournament_name"] = league_name
        draft["tournament_team_by_user"] = dict(zip(championship["users"],
                                                     championship["challenge_teams"]))
    if warmup:
        draft["warmup"] = {**warmup, "by_user": dict(zip((str(host.id), str(target.id)), warmup["sides"]))}
        draft.update(tournament_name=warmup["name"], home_team=host_team, home_ground=warmup["ground"],
                     fixture_day_night=warmup["day_night"])
        if warmup["stadium"]:
            draft["stadium"] = warmup["stadium"]

    # Carry the league's format + overseas limits onto the draft up front so the
    # match uses the league's real format (T20/The100) and XI rules — the normal
    # /cipl flow sets these lazily when the XI picker opens, but pinning them here
    # removes any reliance on that and the toss-time `ball_format` fallback.
    if league_record is not None:
        # Pin the league by id so roster/format/overseas resolution doesn't rely on
        # active-only league_key matching — a league deactivated mid-tour still
        # resolves correctly (see _resolve_draft_league).
        draft["league_id"] = league_record.id
        draft["ball_format"] = getattr(league_record, "match_format", "T20") or "T20"
        draft.update(_league_rule_config(xi_rules.resolve_overseas_rule(league_record)))
    if warmup:
        from models import Tournament
        from services.tournament_match_settings import apply_format_to_draft
        try:
            apply_format_to_draft(session.get(Tournament, warmup["tournament_id"]), draft)
        except ValueError as exc:
            _release_draft_chat_lock(context.bot_data, draft)
            context.bot_data.pop(_challenge_team_draft_key(draft_id), None)
            return False, _esc(str(exc))

    # Both teams are already chosen for a CL Tour fixture: pin their stable
    # ChallengeTeam ids now so the whole match runs off ids, not names.
    _pin_team_identity(draft, "host", session)
    _pin_team_identity(draft, "target", session)

    # The teams are already set, so the next step is the host's pitch pick —
    # exactly the message the normal flow posts once both teams are chosen. Send
    # it to the tour chat (not wherever the Play button was tapped) so the whole
    # setup + match runs in the group the tour belongs to.
    sent = None
    fixed_pitch = (championship or warmup or {}).get("pitch")
    try:
        if fixed_pitch:
            draft["pitch_locked"] = True
            text = _apply_pitch(draft, fixed_pitch)
            blocks = draft.pop("_pitch_card_blocks", None)
            markup = _deny_only_keyboard(draft_id) if warmup else None
        else:
            blocks, text = _pitch_prompt_blocks(draft), _pitch_prompt(draft)
            markup = _pitch_keyboard(draft_id, allow_deny=False)
        if championship or warmup:
            stadium_line = (f"🏟 {championship['stadium']}" if championship else
                            f"🔥 Warm-up match {warmup['no']} · counts for nothing"
                            + (f" · 🏟 {warmup['stadium']}" if warmup["stadium"] else ""))
            text = f"<b>{_esc(stadium_line)}</b>\n{text}"
            if blocks:
                blocks.insert(1, R.paragraph(R.bold(stadium_line)))
        sent = await R.send_rich_message(context.bot, chat_id, blocks, text, reply_markup=markup)
    except Exception:
        logger.exception("Failed to send CL tour pitch prompt; releasing draft lock")
        _release_draft_chat_lock(context.bot_data, draft)
        context.bot_data.pop(_challenge_team_draft_key(draft_id), None)
        return False, "⚠️ Could not start the match. Try again."
    _track_setup_msg(draft, sent)

    try:
        if context.job_queue:
            context.job_queue.run_once(
                _expire_challenge_draft, CHALLENGE_DRAFT_EXPIRE,
                name=f"cl_draft_{draft_id}",
                data={"draft_id": draft_id, "chat_id": chat_id,
                      "message_id": sent.message_id})
    except Exception:
        logger.exception("Failed to schedule CL tour draft expiry")

    if fixed_pitch:
        if warmup:
            from handlers import named_teams
            await named_teams.pitch_report(context.bot, draft)
        await _after_pitch_selected(context, draft, draft_id, sent)
    else:
        await _arm_selection_timer(context, draft, [host.telegram_id], "pitch")
    return True, None


async def launch_auction_league_match(context, *, chat_id, host, opponent,
                                     league_record, league_key, league_name,
                                     host_team, target_team, host_squad,
                                     target_squad, tag, home_team=None,
                                     team_codes=None, session=None,
                                     pitch=None, venue=None, vs_bot=True,
                                     overseas_rule_mode="custom"):
    """Open a live Auction League fixture using both auction-built squads."""
    if _active_draft_in_chat(context.bot_data, chat_id) or _waiting_cm_lobby_in_chat(context.bot_data, chat_id):
        return False, ("⚠️ A match setup is already in progress in this chat. "
                       "Finish or cancel it first.")
    if session is not None:
        busy = _active_match_in_chat(session, chat_id) or _active_cric_match_in_chat(session, chat_id)
        if busy:
            return False, _chat_busy_message(busy)
        if any(_active_match_for_user(session, player.id, include_events=True) or _active_cric_match_for_user(session, player.id)
               for player in ((host,) if vs_bot else (host, opponent))):
            return False, "A manager is already playing another match. Try again when it ends."
    if any(_cric_lobby_for_user(context.bot_data, player.id) or _cm_user_lobby(context.bot_data, player.id)
           for player in ((host,) if vs_bot else (host, opponent))):
        return False, "A manager already has a match lobby. Close it before playing this fixture."

    draft_id = random.randint(100000, 999999)
    while context.bot_data.get(_challenge_team_draft_key(draft_id)):
        draft_id = random.randint(100000, 999999)
    draft = {
        "draft_id": draft_id,
        "chat_id": chat_id,
        "mode": "auction_league",
        "host_user_id": host.id,
        "host_tg_id": host.telegram_id,
        "target_user_id": opponent.id,
        "target_tg_id": opponent.telegram_id,
        "league_key": league_key,
        "league_name": league_name,
        "is_tournament": False,
        "tournament_id": None,
        "owner_locked": False,
        "host_allowed_teams": None,
        "target_allowed_teams": None,
        "vs_bot": vs_bot,
        "overs": None,
        "teams": [host_team, target_team],
        "team_codes": dict(team_codes or {}),
        "turn": "complete",
        "host_team": host_team,
        "target_team": target_team,
        "host": {"user_id": host.id, "tg_id": host.telegram_id,
                 "name": _user_label(host)},
        "target": {"user_id": opponent.id, "tg_id": opponent.telegram_id,
                   "name": "🤖 Bot" if vs_bot else _user_label(opponent)},
        "inline_squads": {"host": list(host_squad), "target": list(target_squad)},
        "auction_league": dict(tag),
        "overseas_min": 0,
        "overseas_max": 11,
        "ball_format": "T20",
        "created_at": datetime.utcnow().isoformat(),
    }
    if league_record is not None:
        draft["league_id"] = league_record.id
        draft["ball_format"] = getattr(league_record, "match_format", "T20") or "T20"
        min_raw = getattr(league_record, "min_overseas", None)
        max_raw = getattr(league_record, "max_overseas", None)
        draft["overseas_min"] = int(min_raw) if min_raw is not None else 0
        draft["overseas_max"] = int(max_raw) if max_raw is not None else 11
    draft["overseas_rule_mode"] = overseas_rule_mode
    context.bot_data[_challenge_team_draft_key(draft_id)] = draft
    context.bot_data[_challenge_draft_chat_key(chat_id)] = draft_id

    if venue:
        draft["stadium"] = venue
    try:
        draft["pitch_locked"] = True
        draft["home_team"] = home_team
        confirm = _apply_pitch(draft, pitch if pitch in PITCH_TYPES else random.choice(PITCH_TYPES))
        blocks = draft.pop("_pitch_card_blocks", None)
        if venue:
            confirm = f"🏟️ <b>{_esc(venue)}</b>\n" + confirm
            blocks = None    # the rich card has no venue line; the HTML does
        sent = await R.send_rich_message(context.bot, chat_id, blocks, confirm)
    except Exception:
        logger.exception("auction league: could not open the fixture; releasing the lock")
        _release_draft_chat_lock(context.bot_data, draft)
        context.bot_data.pop(_challenge_team_draft_key(draft_id), None)
        return False, "⚠️ Could not start the match. Try again."
    _track_setup_msg(draft, sent)

    try:
        if context.job_queue:
            context.job_queue.run_once(
                _expire_challenge_draft, CHALLENGE_DRAFT_EXPIRE,
                name=f"cl_draft_{draft_id}",
                data={"draft_id": draft_id, "chat_id": chat_id,
                      "message_id": sent.message_id})
    except Exception:
        logger.exception("auction league: could not schedule the setup expiry")

    await _after_pitch_selected(context, draft, draft_id, sent)
    return True, None


async def _start_challenge_lobby(update: Update, context: ContextTypes.DEFAULT_TYPE,
                                 target: User, league_key=None, league_name=None):
    """Create a targeted challenge lobby once host/guest validation has passed."""
    cid = update.effective_chat.id
    session = get_session()
    try:
        challenger = sync_telegram_user(session, update.effective_user)
        if not challenger:
            await update.message.reply_text("❌ Use /debut first.")
            return
        target = session.merge(target)
        if target.id == challenger.id:
            await update.message.reply_text("❌ You cannot challenge yourself.")
            return

        valid, errors, count = _validate_user_xi(session, challenger.id)
        if not valid:
            await update.message.reply_text(_xi_error(errors if errors else count), parse_mode="HTML")
            return

        existing = _active_match_in_chat(session, cid) or _active_cric_match_in_chat(session, cid)
        if existing:
            await update.message.reply_text(_chat_busy_message(existing), parse_mode="HTML")
            return
        if (_active_cric_match_for_user(session, challenger.id)
                or _cric_lobby_for_user(context.bot_data, challenger.id)
                or _cm_user_lobby(context.bot_data, challenger.id)):
            await update.message.reply_text("⚠️ You already have an active match or lobby!")
            return
        if context.bot_data.get(_cm_chat_key(cid)) or _active_draft_in_chat(context.bot_data, cid):
            await update.message.reply_text("⚠️ There is already a challenge waiting in this chat!")
            return

        league_key = normalize_challenge_league(league_key) if league_key else None
        league_name = (league_name or _league_display_from_key(league_key) if league_key else "Challenge Mode")
        lobby_title = f"{league_name} CHALLENGE MODE" if league_key else "CHALLENGE MODE LOBBY"
        lobby_id = random.randint(100000, 999999)
        while context.bot_data.get(_cm_lobby_key(lobby_id)):
            lobby_id = random.randint(100000, 999999)
        context.bot_data[_cm_lobby_key(lobby_id)] = {
            "lobby_id": lobby_id,
            "chat_id": cid,
            "original_lobby_chat_id": cid,
            "challenger_user_id": challenger.id,
            "challenger_tg_id": challenger.telegram_id,
            "target_user_id": target.id,
            "target_tg_id": target.telegram_id,
            "league_key": league_key,
            "league_name": league_name,
            "overs": min(_max_overs(session), 2),
            "created_at": datetime.utcnow().isoformat(),
        }
        context.bot_data[_cm_chat_key(cid)] = lobby_id
        msg = await update.message.reply_text(
            f"⚔️ <b>{lobby_title}</b>\n"
            "═════════════════════════════\n"
            f"• <b>Host:</b> {_user_label(challenger)}\n"
            f"• <b>Guest:</b> {_user_label(target)}\n"
            f"• <b>Rules:</b> 2 wickets per innings · up to {min(_max_overs(session), 2)} over(s)\n"
            "• <b>Flow:</b> fast /wpm-style Mini App gameplay with live spectating\n\n"
            "The guest accepts, toss winner chooses, then everyone opens the same live board.\n"
            f"⏳ <i>Expires in {CM_LOBBY_EXPIRE} seconds if unanswered.</i>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ Accept", callback_data=f"cm_accept_{lobby_id}_{target.id}"),
                InlineKeyboardButton("❌ Deny", callback_data=f"cm_deny_{lobby_id}_{target.id}"),
            ], [
                InlineKeyboardButton("❌ Cancel Lobby", callback_data=f"cm_cancel_{lobby_id}_{challenger.id}"),
            ]]),
        )
        context.bot_data[_cm_lobby_key(lobby_id)]["lobby_msg_id"] = msg.message_id
        try:
            if context.job_queue:
                context.job_queue.run_once(
                    _expire_cm_lobby, CM_LOBBY_EXPIRE,
                    name=f"cm_lobby_{lobby_id}",
                    data={"lobby_id": lobby_id, "chat_id": cid, "message_id": msg.message_id},
                )
        except Exception:
            logger.exception("Failed to schedule challenge lobby expiry")
    finally:
        session.close()


async def challenge_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Create a targeted /cm lobby, preserving legacy mention/reply targeting."""
    session = get_session()
    try:
        challenger = sync_telegram_user(session, update.effective_user)
        if not challenger:
            await update.message.reply_text("❌ Use /debut first.")
            return
        target, target_source = resolve_command_target(session, update, context, "cm")
        if not target:
            if target_source == "missing":
                await update.message.reply_text(
                    "Usage: <code>/cm @username</code>\n"
                    "Tip: for users without @username, reply to their message and run /cm.",
                    parse_mode="HTML")
            elif target_source == "not_mention":
                await update.message.reply_text(
                    "❌ Please reply to the user's message or use a real @username mention.",
                    parse_mode="HTML")
            else:
                await update.message.reply_text(
                    "❌ User not found. They need to use /debut first; if they changed or "
                    "don't have a username, reply to their message and run /cm.")
            return
        await _start_challenge_lobby(update, context, target)
    finally:
        session.close()


def _fixture_block_reason(tournament_id, name1, name2):
    """Why these two team names can't play a fixture now, or None if they can.

    Returns None (unrestricted) when the tournament has no generated schedule, so
    free-play tournaments behave exactly as before. A pair whose fixture sits in
    a league round that hasn't opened yet is told which round is being played.
    """
    if not tournament_id or not name1 or not name2:
        return None
    from services import league_schedule_service
    from models import Tournament, TournamentTeam
    session = get_session()
    try:
        tour = session.get(Tournament, int(tournament_id))
        if not tour or not league_schedule_service.requires_fixture(session, tour):
            return None
        opts = league_schedule_service.remaining_opponent_names(session, tournament_id, name1)
        if name2 in opts:
            from services import home_ground
            fixture = league_schedule_service.fixture_for_pair(session, tour.id, name1, name2) if home_ground.on(tour) else None
            return home_ground.closed(session, tour, fixture) if fixture else None
        ids = {r.name: r.id for r in session.query(TournamentTeam)
               .filter(TournamentTeam.tournament_id == int(tournament_id),
                       TournamentTeam.name.in_([name1, name2])).all()}
        if name1 in ids and name2 in ids:
            locked = league_schedule_service.round_lock_message(
                session, tournament_id, ids[name1], ids[name2])
            if locked:
                return locked
        return (f"No scheduled fixture left between {name1} and {name2}. "
                "Pick a team they're still scheduled to play.")
    finally:
        session.close()


async def _handle_tournament_command(update, context, session, league):
    """Gate + start a Challenge League Tournament match from a tournament command.

    Enforces the tournament command availability rules (spec §4): an active
    tournament must exist, the command must belong to its league, the tournament
    must not be completed/cancelled/paused, and both teams must be participants.
    """
    from services import tournament_service

    # One tournament may run per league, so this league's command always means
    # this league's tournament — others run in parallel under their own commands.
    active = tournament_service.get_active_tournament(session, league_id=league.id)
    if not active:
        others = tournament_service.get_active_tournaments(session)
        if not others:
            await update.message.reply_text(
                "❌ No Challenge League Tournament is currently active.")
            return
        await update.message.reply_text(
            f"❌ No tournament is active for {_esc(league.name or 'this league')}.\n\n"
            + tournament_service.running_commands_text(session, others),
            parse_mode="HTML")
        return

    if active.status == "completed":
        await update.message.reply_text("❌ This tournament has already been completed.")
        return
    if active.status == "cancelled":
        await update.message.reply_text("❌ This tournament has been cancelled.")
        return
    if active.status == "paused":
        await update.message.reply_text(
            "⏸️ This Challenge League Tournament is currently paused.")
        return
    if active.status != "active":
        await update.message.reply_text(
            "❌ No Challenge League Tournament is currently active.")
        return

    target_tg = _reply_target_telegram_user(update)
    if not target_tg:
        await update.message.reply_text(CHALLENGE_REPLY_REQUIRED_MESSAGE)
        return
    if getattr(target_tg, "is_bot", False):
        await update.message.reply_text("❌ Bot accounts cannot be challenged.")
        return
    if update.effective_user and target_tg.id == update.effective_user.id:
        await update.message.reply_text("❌ You cannot challenge yourself.")
        return

    target = sync_telegram_user(session, target_tg)
    if not target:
        await update.message.reply_text("❌ User not found. They need to use /debut first.")
        return
    challenger = sync_telegram_user(session, update.effective_user)
    if not challenger:
        await update.message.reply_text("❌ Use /debut first.")
        return

    league_key = normalize_challenge_league(league.short_code or league.name)
    league_name = (league.name or (league_key or "").upper()).strip()

    # Restrict the team picker to teams that are participating in the tournament.
    part_names = tournament_service.participating_team_names(session, active.id)
    teams = [t for t in _tournament_league_teams(session, league_key, league)
             if t in part_names]
    if len(teams) < 2:
        await update.message.reply_text(
            "❌ One or both teams are not participating in the active tournament.")
        return

    # Owner-locked tournaments: each side may only field a team they own or
    # co-own. Check it here, before a picker is even opened, so a player with no
    # team is told why rather than discovering it one tap later.
    owner_locked = tournament_service.owner_enforced(active)
    host_owned = guest_owned = None
    if owner_locked:
        claimed = tournament_service.team_owners(session, active.id)
        host_owned = tournament_service.owned_team_names(
            session, active.id, challenger.telegram_id) & set(teams)
        guest_owned = tournament_service.owned_team_names(
            session, active.id, target.telegram_id) & set(teams)
        # A team nobody runs stays open to anyone, so a half-assigned tournament
        # never locks its own players out.
        free = {t for t in teams if t not in claimed}
        host_owned |= free
        guest_owned |= free
        if not host_owned:
            await update.message.reply_text(
                "🔒 This tournament is owner-locked and you don't own or co-own "
                "a team in it.\n"
                "Ask an admin to add you — see /ctteams for the field.")
            return
        if not guest_owned:
            await update.message.reply_text(
                f"🔒 {_user_label(target)} doesn't own or co-own a team in this "
                "tournament, so they can't play it.")
            return

    await _send_league_team_picker(
        update, context, challenger=challenger, target=target,
        league_key=league_key, league_name=league_name,
        league_record=league, teams=teams, session=session,
        tournament_id=active.id, tournament_name=active.name, is_tournament=True,
        owner_locked=owner_locked,
        host_teams=sorted(host_owned) if host_owned is not None else None,
        guest_teams=sorted(guest_owned) if guest_owned is not None else None)


async def _resolve_challenge_pair(update, session, *, reply=None):
    """The ``(challenger, target)`` for a reply challenge, or ``(None, None)``
    after telling the user what is wrong."""
    reply = reply or update.message.reply_text
    target_tg = _reply_target_telegram_user(update)
    if not target_tg:
        await reply(CHALLENGE_REPLY_REQUIRED_MESSAGE)
        return None, None
    if getattr(target_tg, "is_bot", False):
        await reply("❌ Bot accounts cannot be challenged.")
        return None, None
    if update.effective_user and target_tg.id == update.effective_user.id:
        await reply("❌ You cannot challenge yourself.")
        return None, None
    target = sync_telegram_user(session, target_tg)
    if not target:
        await reply("❌ User not found. They need to use /debut first.")
        return None, None
    challenger = sync_telegram_user(session, update.effective_user)
    if not challenger:
        await reply("❌ Use /debut first.")
        return None, None
    return challenger, target


async def _start_multi_challenge(update, context, session, overs, ball_format):
    """/cipl multi — open the league picker for a cross-league friendly."""
    challenger, target = await _resolve_challenge_pair(update, session)
    if not challenger:
        return
    leagues = _multi_leagues(session)
    if not leagues:
        await update.message.reply_text(
            "❌ No leagues are enabled for Multi yet. An admin can tick "
            "“Include in Multi” on a league in the admin panel.")
        return
    odi_settings = None
    if ball_format == "ODI":
        # Verified and pinned before anyone picks a league, exactly as the
        # single-league path does.
        from engine.realism import odi as _odi
        if not _odi.enabled():
            await update.message.reply_text("ODI Approach is currently unavailable.")
            return
        try:
            odi_settings = _odi.new_settings()
        except _odi.ODIUnavailable as exc:
            await update.message.reply_text(str(exc))
            return
    await _send_league_team_picker(
        update, context, challenger=challenger, target=target,
        league_key=MULTI_LEAGUE_KEY, league_name=MULTI_LEAGUE_NAME,
        league_record=None, teams=[], session=session,
        overs=(overs if ball_format != "The100" else None),
        multi_leagues=leagues, ball_format=ball_format,
        odi_settings=odi_settings,
    )


async def challenge_league_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start built-in or admin-created league challenge commands from replies."""
    command_name = _challenge_command_name(update)
    session = get_session()
    try:
        # /cmulti [overs | 100B] — the short form of /cipl multi. Routed here
        # rather than through its own CommandHandler: this regex handler sees
        # every command, so a second handler would start the draft twice.
        if command_name == CMULTI_COMMAND:
            _msg = update.effective_message
            _words = ((getattr(_msg, "text", None) or "").split()[1:]
                      if getattr(context, "args", None) is None else context.args)
            _is_multi, m_overs, m_format, m_error = parse_multi_args(
                [MULTI_ARG, *_words])
            if m_error:
                await update.message.reply_text(
                    f"❌ {m_error}\nExample: reply to someone with "
                    f"<code>/cmulti 10</code> or <code>/cmulti 100B</code>",
                    parse_mode="HTML")
                return
            await _start_multi_challenge(update, context, session,
                                         m_overs, m_format)
            return

        # A "<league command>bot" alias (e.g. /cbblbot) starts a bot match in
        # that league. This is the only place dynamic league commands can be
        # routed — the regex handler that reaches here owns its handler group,
        # so a second one would never fire.
        from handlers.ciplbot import ciplbot_handler, league_key_from_bot_command
        bot_league_key, _bot_league_name = league_key_from_bot_command(
            command_name, session)
        if bot_league_key:
            session.close()
            session = None
            await ciplbot_handler(update, context)
            return

        # Official tournament command takes precedence over the casual league command.
        tournament_league = is_tournament_command(command_name, session)
        if tournament_league is not None:
            from handlers import warmups as warmup_matches
            typed = getattr(context, "args", None)
            typed = (update.effective_message.text or "").split()[1:] if typed is None else list(typed)
            if any(warmup_matches.is_word(word) for word in typed):
                await warmup_matches.play_handler(update, context, session, tournament_league, typed, command_name)
                return
            await _handle_tournament_command(update, context, session, tournament_league)
            return

        # A running tournament's own read-only commands (/tipltable, /tiplstats …).
        view_hit = is_tournament_view_command(command_name, session)
        if view_hit is not None:
            view_league, view = view_hit
            league_id = view_league.id
            session.close()
            session = None
            from services.stats_hub import shared_commands
            if view in shared_commands.VIEWS and await shared_commands.leave_to_stats_hq(update, context):
                return
            from handlers.cl_tournament import show_tournament_view
            await show_tournament_view(update, context, league_id, view)
            return

        # A league's public fixtures/info alias: read-only, open to everyone.
        fixtures_league = is_fixtures_command(command_name, session)
        if fixtures_league is not None:
            league_id = fixtures_league.id
            session.close()
            session = None
            from handlers.cl_tournament import show_tournament_view
            await show_tournament_view(update, context, league_id, "info")
            return

        league_key, league_name = is_challenge_league_command(command_name, session)
        standalone_super_over = False
        if not league_key:
            # Explicit bot commands (e.g. /stats) keep their existing meaning,
            # even if an admin creates a league with a colliding short code.
            application = getattr(context, "application", None)
            if application and any(
                command_name in getattr(handler, "commands", ())
                for group in application.handlers.values() for handler in group
            ):
                return
            league_key, league_name = is_super_over_league_command(command_name, session)
            if not league_key:
                from handlers.t20_championship import dispatch as championship_dispatch
                await championship_dispatch(update, context, session, command_name)
                return
            standalone_super_over = True
            if update.effective_chat.id > 0:
                await update.message.reply_text("Use this command in a group, replying to your opponent's message.")
                return

        # Custom length for a friendly: /cipl 6 (as a reply). Tournament and CL
        # Tour matches never come through here, so they stay full length.
        from services.match_formats import extract_overs_arg
        # League commands arrive through a MessageHandler regex, which leaves
        # context.args unset — read the words after the command instead.
        _msg = update.effective_message
        _words = ((getattr(_msg, "text", None) or "").split()[1:]
                  if getattr(context, "args", None) is None else context.args)
        if standalone_super_over and _words:
            await update.message.reply_text(
                f"Reply to your opponent with /{command_name}. "
                "A Super Over always has six legal balls and two wickets per innings.")
            return
        # /cipl multi [overs | 100B]: each side picks a league, then a team.
        is_multi, multi_overs, multi_format, multi_error = parse_multi_args(_words)
        if is_multi:
            if multi_error:
                await update.message.reply_text(
                    f"❌ {multi_error}\nExample: reply to someone with "
                    f"<code>/{_esc(command_name)} multi 10</code> or "
                    f"<code>/{_esc(command_name)} multi 100B</code>",
                    parse_mode="HTML")
                return
            await _start_multi_challenge(update, context, session,
                                         multi_overs, multi_format)
            return
        custom_overs, _rest, overs_error = extract_overs_arg(_words)
        if overs_error:
            await update.message.reply_text(
                f"❌ {overs_error}\nExample: reply to someone with "
                f"<code>/{_esc(command_name)} 6</code> or "
                f"<code>/{_esc(command_name)} 50 @username</code>",
                parse_mode="HTML")
            return

        street = (ispl_league.is_ispl_league(league_key)
                  and not standalone_super_over)
        if street and custom_overs and custom_overs != ispl_league.OVERS:
            await update.message.reply_text(
                f"❌ ISPL is always {ispl_league.OVERS} overs — "
                f"just reply to your opponent with /{_esc(command_name)}.")
            return

        # 21 overs or more is an ODI: the league match runs on the measured ODI
        # engine with its phases and ten-over quota scaled to the length asked
        # for. Verify the tuning before anyone picks a team, so a paused ODI
        # release fails here rather than at the toss.
        from services.match_formats import ball_format_for_overs, is_medium_format
        league_ball_format, odi_settings = None, None
        if is_medium_format(custom_overs):
            from engine.realism import odi as _odi
            if not _odi.enabled():
                await update.message.reply_text("ODI Approach is currently unavailable.")
                return
            try:
                odi_settings = _odi.new_settings()
            except _odi.ODIUnavailable as exc:
                await update.message.reply_text(str(exc))
                return
            league_ball_format = ball_format_for_overs(custom_overs)

        # The opponent: a reply, an @username, a numeric id or a tapped
        # no-username mention — the same resolution /letsplay uses, so a league
        # challenge can be sent by tagging someone instead of replying.
        target = _challenge_target_user(session, update, _rest, command_name)
        if target is _CHALLENGE_TARGET_IS_BOT:
            await update.message.reply_text("❌ Bot accounts cannot be challenged.")
            return
        if target is _CHALLENGE_TARGET_IS_SELF:
            await update.message.reply_text("❌ You cannot challenge yourself.")
            return
        if target is None:
            await update.message.reply_text(
                f"{CHALLENGE_REPLY_REQUIRED_MESSAGE}\n"
                f"You can also tag them: <code>/{_esc(command_name)} @username</code>",
                parse_mode="HTML")
            return
        if target is _CHALLENGE_TARGET_NOT_FOUND:
            await update.message.reply_text("❌ User not found. They need to use /debut first.")
            return

        challenger = sync_telegram_user(session, update.effective_user)
        if not challenger:
            await update.message.reply_text("❌ Use /debut first.")
            return

        if street:
            # ISPL is a way of playing, not a set of squads: the host picks any
            # Challenge Data league, then a team; the guest picks from the same
            # league. The draft stays keyed "ispl", which is what plays it under
            # the street rules.
            leagues = _street_leagues(session)
            if not leagues:
                await update.message.reply_text(
                    "❌ No league has teams and players yet. An admin can add "
                    "them under Challenge Data in the admin panel.")
                return
            await _send_league_team_picker(
                update, context, challenger=challenger, target=target,
                league_key=league_key, league_name=league_name,
                league_record=None, teams=[], session=session,
                overs=ispl_league.OVERS, ball_format="T20",
                multi_leagues=leagues, host_picks_league=True)
            return

        league_record = _get_challenge_league_record(session, league_key)
        teams = _league_teams(session, league_key, league_record)
        if not teams:
            await update.message.reply_text(f"❌ No teams configured for {league_name} yet.")
            return
        if custom_overs and (getattr(league_record, "match_format", "T20")
                             or "T20") != "T20":
            await update.message.reply_text(
                f"❌ {_esc(str(league_name))} has a fixed match length — "
                "custom overs are only for T20 leagues.", parse_mode="HTML")
            return
        await _send_league_team_picker(
            update, context, challenger=challenger, target=target,
            league_key=league_key, league_name=league_name,
            league_record=league_record, teams=teams, session=session,
            overs=custom_overs, ball_format=league_ball_format,
            odi_settings=odi_settings,
            standalone_super_over=standalone_super_over,
        )
    finally:
        # The bot-alias branch above closes and clears the session before
        # delegating, so it opens its own rather than sharing a closed one.
        if session is not None:
            session.close()


# ════════════════════════════════════════════════════════════════════
# /ciplbot — the AI opponent's automatic team and Playing XI
# ════════════════════════════════════════════════════════════════════

def _league_has_teams(session, draft):
    """Does this draft's league have an active team in Challenge Data?"""
    league = _resolve_draft_league(session, draft)
    return league is not None and (
        session.query(ChallengeTeam.id)
        .filter(ChallengeTeam.league_id == league.id, ChallengeTeam.is_active)
        .first()) is not None


def _league_squad_sizes(session, draft):
    """``{team name: squad size}`` for every team in this draft's league.

    One grouped COUNT rather than a query per team: picking the bot's opponent
    needs the size of all ten-or-so squads, and doing that one at a time inside
    an awaited callback stalls the event loop for the whole round trip.
    """
    from sqlalchemy import func

    built_in = {}
    if ispl_league.is_ispl_league(_side_league_key(draft)):
        # The built-in franchises are assembled, not stored, so without this
        # /ciplbot ispl reads every one of them as empty. A team that is in
        # Challenge Data is counted from there instead (below).
        if session is None or not _league_has_teams(session, draft):
            squads = ispl_league.squads_for_draft(draft) or {}
            built_in = {name: len(cards) for name, cards in squads.items()}
        if session is None:
            return built_in
    try:
        league = _resolve_draft_league(session, draft)
        if league is None:
            # No resolvable league → no league to size. Returning {} keeps bot
            # team selection inside a single league instead of counting (and
            # colliding) same-named teams from every league.
            return built_in
        query = (session.query(ChallengeTeam.name, func.count(ChallengePlayer.id))
                 .outerjoin(ChallengePlayer, ChallengePlayer.team_id == ChallengeTeam.id)
                 .filter(ChallengeTeam.league_id == league.id))
        stored = {name: count for name, count in query.group_by(ChallengeTeam.name).all()}
        return {**built_in, **stored}
    except Exception:
        logger.exception("ciplbot: reading league squad sizes failed")
        return built_in


def _pick_bot_league_team(draft, host_team):
    """Pick the bot's league team: any other team with a squad it can field.

    Returns None when no other team in the league has eleven players, which is
    a real configuration problem worth surfacing rather than papering over.
    """
    from services.bot_xi_builder import pick_bot_team

    session = get_session()
    try:
        sizes = _league_squad_sizes(session, draft)
        chosen = pick_bot_team(draft.get("teams") or [], (host_team,),
                               lambda name: sizes.get(name, 0))
        if chosen and sizes.get(chosen, 0) < 11:
            return None
        return chosen
    finally:
        session.close()


def _autoconfirm_bot_xi(draft):
    """Build and lock in the bot's Playing XI for this draft.

    Highest OVR first under the league's own rules (11 players, a keeper, five
    bowling options, the overseas min/max), via
    ``services.bot_xi_builder.build_challenge_bot_xi``. Returns True on success;
    on failure the caller should abandon the draft rather than start a match
    with a bot side that has no XI.
    """
    from services.bot_xi_builder import build_challenge_bot_xi

    session = get_session()
    try:
        players = _query_team_players(session, draft, "target")
        refresh_challenge_xi_rules(session, draft, "target")
        if draft.get("mode") == "auction_league":
            # The Auction League AI fields its own shape: 4 BAT · 1 WK · 3 AR
            # · 3 BOWL, batting order by batting rating.
            from services import auction_league_service as _als
            cards = (draft.get("inline_squads") or {}).get("target") or []
            rule = _challenge_overseas_rule(draft, "target")
            cap = None if rule.disabled else rule.max_overseas
            order = [int(c["id"]) for c in _als.ai_playing_xi(cards, cap, draft.get("pitch_type"))]
            by_id = {int(p.id): p for p in players}
            xi = [by_id[i] for i in order if i in by_id]
        else:
            xi = build_challenge_bot_xi(players, *_challenge_xi_args(draft, "target"))
        if len(xi) != 11:
            logger.error("ciplbot: could not build an XI for %s (%s players)",
                         draft.get("target_team"), len(players))
            return False
        selection = _challenge_xi_selection(draft, "target")
        selection["player_ids"] = [int(p.id) for p in xi]
        selection["confirmed"] = True
        # Cache the names so the recap can show the XI without another query.
        draft["bot_xi_names"] = [str(p.name or "Player") for p in xi]
        return True
    except Exception:
        logger.exception("ciplbot: bot XI generation failed")
        return False
    finally:
        session.close()


def _bot_xi_recap(draft):
    """The bot's locked-in XI, numbered, for the Playing-XI prompt."""
    names = draft.get("bot_xi_names") or []
    if not names:
        return ""
    lines = [f"\n🤖 <b>{_esc(draft.get('target_team') or 'Bot')}</b> "
             f"(bot XI — auto-picked, best available):"]
    lines.extend(f"{i:>2}. {_esc(n)}" for i, n in enumerate(names, 1))
    return "\n".join(lines)


async def challenge_team_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        _, _, draft_id, team_idx = query.data.split("_")
        draft_id = int(draft_id)
        team_idx = int(team_idx)
    except Exception:
        await query.answer("Invalid team selection.", show_alert=True)
        return

    draft = context.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft:
        await query.answer("This team selection is no longer active.", show_alert=True)
        return
    teams = draft.get("teams") or []
    if team_idx < 0 or team_idx >= len(teams):
        await query.answer("Invalid team selection.", show_alert=True)
        return

    turn = draft.get("turn") or "host"
    if turn == "complete":
        await query.answer("Team selection is already complete.", show_alert=True)
        return

    player_key = "host" if turn == "host" else "target"
    expected_tg_id = (draft.get(player_key) or {}).get("tg_id")
    if expected_tg_id is None:
        expected_tg_id = draft.get("host_tg_id") if turn == "host" else draft.get("target_tg_id")
    if query.from_user.id != expected_tg_id:
        await query.answer("This button is not for you. Please use your own command.", show_alert=True)
        return

    if _multi_side_needs_league(draft, player_key):
        await query.answer("Pick a league first.", show_alert=True)
        return

    selected_team = teams[team_idx]
    same_team_allowed = _same_team_allowed_for_draft(draft)
    if draft.get("multi") and draft.get("host_league_key") != draft.get("target_league_key"):
        same_team_allowed = True
    if turn == "target" and selected_team == draft.get("host_team") and not same_team_allowed:
        await query.answer("This team is already selected. Please choose another team.", show_alert=True)
        return

    # Owner lock. The keyboard already hides the teams this player can't use, but
    # a stale card (or a replayed callback) can still deliver one, so refuse it
    # here as well — this is the authoritative check.
    allowed = _allowed_teams_for(draft, player_key)
    if allowed is not None and selected_team not in allowed:
        await query.answer(
            f"🔒 {selected_team} isn't yours. In this tournament you can only "
            "play with a team you own or co-own.", show_alert=True)
        return

    # Schedule gating: in a tournament with a generated schedule, the two chosen
    # teams must still have an uncompleted scheduled fixture between them. This is
    # what enforces "a team can't play again once its match is done".
    if turn == "target" and draft.get("is_tournament") and draft.get("tournament_id"):
        host_team = draft.get("host_team")
        blocked = _fixture_block_reason(draft.get("tournament_id"), host_team, selected_team)
        if blocked:
            await query.answer(blocked[:200], show_alert=True)
            return

    if turn == "host" and draft.get("vs_bot"):
        # Vs the bot there is no second human to wait on: the bot takes one of
        # the remaining teams straight away and the draft moves to the pitch.
        draft["host_team"] = selected_team
        _pin_team_identity(draft, "host")
        bot_team = _pick_bot_league_team(draft, selected_team)
        if not bot_team:
            await query.answer(
                "No other team in this league has a full squad to play with.",
                show_alert=True)
            draft["host_team"] = None
            draft.pop("host_team_id", None)
            return
        draft["target_team"] = bot_team
        _pin_team_identity(draft, "target")
        draft["turn"] = "complete"
        await query.answer(f"Selected {selected_team} — bot takes {bot_team}")
        lines = [
            f"🤖 <b>{_league_battle_title(draft.get('league_name'))} vs BOT</b>",
            "═════════════════════════════",
        ]
        lines.extend(_team_selection_status(draft))
        lines.append("")
        lines.append("🎯 <i>Unranked practice — no stats, coins, gems or Win/Loss.</i>")
        message = "\n".join(lines)
    elif turn == "host":
        draft["host_team"] = selected_team
        _pin_team_identity(draft, "host")
        draft["turn"] = "target"
        await query.answer(f"Selected {selected_team}")
        message = _team_picker_prompt(draft, "target")
    else:
        draft["target_team"] = selected_team
        _pin_team_identity(draft, "target")
        draft["turn"] = "complete"
        await query.answer(f"Selected {selected_team}")
        lines = [
            f"🏆 <b>{_league_battle_title(draft.get('league_name'))}</b>",
            "═════════════════════════════",
        ]
        lines.extend(_team_selection_status(draft))
        message = "\n".join(lines)

    try:
        await query.edit_message_caption(
            caption=message,
            parse_mode="HTML",
            reply_markup=_team_keyboard_for(draft, draft_id),
        )
    except Exception:
        try:
            await query.edit_message_text(
                message,
                parse_mode="HTML",
                reply_markup=_team_keyboard_for(draft, draft_id),
            )
        except Exception:
            logger.exception("Failed to update league team picker message")

    if draft.get("turn") == "complete" and not draft.get("challenge_created_sent"):
        draft["challenge_created_sent"] = True
        message_obj = getattr(query, "message", None)
        # The team-picker message lives on as `query.message`; track it so the
        # match-start sweep removes it from the chat.
        if message_obj is not None:
            _track_setup_msg(draft, message_obj)
            # A tournament fixture can pin the surface this match must be played
            # on. When it does, nobody picks: the pitch is announced and setup
            # goes straight to the Playing XI.
            from services.home_ground import Refused
            try:
                locked_pitch, home_team = _resolve_fixture_venue(draft)
            except Refused as wait:         # a pitch draft began since the teams were checked
                await _call_off(context, draft, draft_id)
                await message_obj.reply_text(f"⏳ {wait}")
                return
            if locked_pitch:
                draft["pitch_locked"] = True
                draft["home_team"] = home_team
                confirm = _apply_pitch(draft, locked_pitch)
                try:
                    sent = await R.reply_rich(
                        message_obj, draft.pop("_pitch_card_blocks", None),
                        confirm,
                        # The guest's only say is still to refuse the match; the
                        # Deny button therefore moves onto this card.
                        reply_markup=(None if draft.get("vs_bot") else
                                      _deny_only_keyboard(draft_id)))
                    _track_setup_msg(draft, sent)
                except Exception:
                    logger.exception("Failed to announce the fixture's locked pitch")
                if draft.get("home_ground"):
                    from handlers import named_teams
                    report = asyncio.create_task(named_teams.pitch_report(context.bot, draft))
                    named_teams._waiting.add(report)
                    report.add_done_callback(named_teams._waiting.discard)
                await _after_pitch_selected(context, draft, draft_id, message_obj)
                return
            # Otherwise the host picks the pitch before Playing XI selection.
            # Vs the bot there is no guest who could deny the match.
            try:
                sent = await R.reply_rich(
                    message_obj, _pitch_prompt_blocks(draft),
                    _pitch_prompt(draft),
                    reply_markup=_pitch_keyboard(
                        draft_id, allow_deny=not draft.get("vs_bot")))
                _track_setup_msg(draft, sent)
            except Exception:
                logger.exception("Failed to send pitch selection message")

    # Reset the selection clock for whoever the draft now waits on.
    if draft.get("turn") == "target":
        await _arm_selection_timer(context, draft, [draft.get("target_tg_id")], "team")
    elif draft.get("turn") == "complete":
        # The guest's team is set; the host now picks the pitch.
        await _arm_selection_timer(context, draft, [draft.get("host_tg_id")], "pitch")


async def challenge_multi_league_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/cipl multi: the side whose turn it is picks a league (or goes back)."""
    query = update.callback_query
    try:
        _, _, draft_id, choice = query.data.split("_")
        draft_id = int(draft_id)
    except Exception:
        await query.answer("Invalid league selection.", show_alert=True)
        return
    draft = context.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft or not draft.get("multi"):
        await query.answer("This team selection is no longer active.", show_alert=True)
        return
    turn = draft.get("turn") or "host"
    if turn == "complete":
        await query.answer("Team selection is already complete.", show_alert=True)
        return
    side = "host" if turn == "host" else "target"
    expected_tg_id = (draft.get(side) or {}).get("tg_id")
    if query.from_user.id != expected_tg_id:
        await query.answer("This button is not for you. Please use your own command.", show_alert=True)
        return

    # /cispl plays one league, chosen by the host for both sides.
    sides = (side,)
    if draft.get("host_picks_league"):
        if side == "target":
            await query.answer("The host picks the league. Choose your team.", show_alert=True)
            return
        sides = ("host", "target")

    if choice == "back":
        for each in sides:
            for suffix in ("league_key", "league_id", "league_name", "team_codes", "team_id"):
                draft.pop(f"{each}_{suffix}", None)
            (draft.get("side_overseas") or {}).pop(each, None)
        draft["teams"] = []
        await query.answer("Pick a league.")
    else:
        leagues = draft.get("multi_leagues") or []
        try:
            league = leagues[int(choice)]
        except (ValueError, IndexError):
            await query.answer("Invalid league selection.", show_alert=True)
            return
        session = get_session()
        try:
            record = session.get(ChallengeLeague, int(league["id"]))
            teams = _league_teams(session, league["key"], record) if record else []
            codes = {t: (_team_short_code(t, league["key"], session) or t) for t in teams}
            overseas = xi_rules.resolve_overseas_rule(record)
        finally:
            session.close()
        if not teams:
            await query.answer(f"{league['name']} has no teams right now.", show_alert=True)
            return
        for each in sides:
            draft[f"{each}_league_key"] = league["key"]
            draft[f"{each}_league_id"] = league["id"]
            draft[f"{each}_league_name"] = league["name"]
            draft[f"{each}_team_codes"] = codes
            # Each side plays to its own league's overseas rule.
            draft.setdefault("side_overseas", {})[each] = overseas._asdict()
        draft["teams"] = teams
        await query.answer(f"Selected {league['name']}")

    message = _team_picker_prompt(draft, side)
    markup = _team_keyboard_for(draft, draft_id)
    try:
        await query.edit_message_caption(caption=message, parse_mode="HTML", reply_markup=markup)
    except Exception:
        try:
            await query.edit_message_text(message, parse_mode="HTML", reply_markup=markup)
        except Exception:
            logger.exception("Failed to update multi league picker message")
    await _touch_selection_timer(context, draft)


async def challenge_team_cancel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """cl_cancel_{draft_id} — either participant aborts team selection."""
    query = update.callback_query
    try:
        _, _, draft_id = query.data.split("_")
        draft_id = int(draft_id)
    except Exception:
        await query.answer("Invalid request.", show_alert=True)
        return

    draft = context.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft:
        await query.answer("This team selection is no longer active.", show_alert=True)
        return
    if draft.get("turn") == "complete":
        await query.answer("Team selection is already complete.", show_alert=True)
        return

    participants = {draft.get("host_tg_id"), draft.get("target_tg_id")}
    if query.from_user.id not in participants:
        await query.answer("Only the players in this challenge can cancel.", show_alert=True)
        return

    await _disarm_selection_timer(context, draft)
    _release_draft_chat_lock(context.bot_data, draft)
    context.bot_data.pop(_challenge_team_draft_key(draft_id), None)
    await query.answer("Cancelled.")
    message = "❌ <b>Team selection cancelled.</b>"
    try:
        await query.edit_message_caption(caption=message, parse_mode="HTML")
    except Exception:
        try:
            await query.edit_message_text(message, parse_mode="HTML")
        except Exception:
            logger.exception("Failed to update cancelled team picker message")


async def _expire_cm_lobby(ctx):
    lobby_id = ctx.job.data["lobby_id"]
    lobby = _pop_lobby(ctx, lobby_id)
    if not lobby or lobby.get("accepted"):
        return
    try:
        await ctx.bot.edit_message_text(
            "⏰ <b>Challenge expired</b> — no response.\nStart again with /cm @username.",
            chat_id=ctx.job.data["chat_id"], message_id=ctx.job.data["message_id"],
            parse_mode="HTML")
    except Exception:
        logger.exception("/cm lobby expiry message failed")


async def _expire_challenge_draft(ctx):
    """Free an abandoned league draft so its per-chat lock doesn't stick.

    Keys off ``match_launched`` (set only once the live Match row exists), so a
    draft abandoned at any pre-match step — team pick, pitch, XI, or even the
    toss — is cleaned up, while a launched match (which owns the chat through
    the active-match checks) is left untouched.
    """
    data = ctx.job.data
    draft_id = data["draft_id"]
    draft = ctx.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft or draft.get("match_launched") or draft.get("match_started"):
        return
    # This absolute-age backstop must not cancel an active selection window.
    # The generation-checked inactivity job owns its expiry instead.
    if draft.get("sel_awaiting") and draft.get("sel_generation") is not None:
        return
    from time import monotonic
    remaining = CHALLENGE_DRAFT_EXPIRE - (monotonic() - draft.get("sel_last_activity", 0))
    if remaining > 0 and getattr(ctx, "job_queue", None):
        ctx.job_queue.run_once(_expire_challenge_draft, remaining,
                               name=f"cl_draft_{draft_id}", data=data)
        return
    # A /cdraft in its picking phase is the one pre-match step that is not
    # "abandoned" just because it has run long: eleven slots at a minute each
    # outlast this backstop, and picking has its own per-slot clock (which ends
    # a draft whose captain has walked away). Tearing it down here would kill a
    # draft both captains are still playing, and every pick button would then
    # report the draft as gone.
    if draft.get("mode") == "cdraft" and draft.get("turn") == "draft":
        return
    _cancel_selection_jobs(ctx, draft_id)
    _release_draft_chat_lock(ctx.bot_data, draft)
    ctx.bot_data.pop(_challenge_team_draft_key(draft_id), None)
    text = "⏰ <b>Team selection expired</b> — start again when you're ready."
    try:
        await ctx.bot.edit_message_caption(
            chat_id=data["chat_id"], message_id=data["message_id"],
            caption=text, parse_mode="HTML")
    except Exception:
        try:
            await ctx.bot.edit_message_text(
                text, chat_id=data["chat_id"], message_id=data["message_id"],
                parse_mode="HTML")
        except Exception:
            logger.debug("challenge draft expiry message edit failed", exc_info=True)


# ── Per-turn selection timeout (team / pitch / Playing XI) ──────────────────
# While a draft waits on specific players, give them a 5-minute window with a
# reminder shortly before it elapses. Each valid action resets the clock; if a
# player never acts the challenge is cancelled (no fine during setup).

def _selection_phase_label(phase):
    return {"team": "team", "pitch": "pitch", "xi": "Playing XI",
            "players": "3 batters and 2 bowlers", "toss": "toss", "draft": "draft pick"}.get(phase, "selection")


def _mention_for_tg(draft, tg_id):
    for side in ("host", "target"):
        info = draft.get(side) or {}
        if info.get("tg_id") == tg_id:
            return _mention(tg_id, info.get("name") or "Player")
    return _mention(tg_id, "Player")


def _cancel_selection_jobs(context, draft_id):
    try:
        jq = getattr(context, "job_queue", None)
        if jq:
            for name in (f"cl_remind_{draft_id}", f"cl_forfeit_{draft_id}"):
                for job in jq.get_jobs_by_name(name):
                    job.schedule_removal()
    except Exception:
        logger.debug("cancel selection jobs failed", exc_info=True)


async def _clear_selection_reminder(context, draft):
    """Delete the last reminder ping for this draft, if any."""
    msg_id = draft.pop("sel_remind_msg_id", None)
    chat_id = draft.get("chat_id")
    if msg_id and chat_id is not None:
        try:
            await context.bot.delete_message(chat_id, msg_id)
        except Exception:
            pass


async def _arm_selection_timer(context, draft, awaiting, phase):
    """(Re)start the reminder + forfeit timers for the players in ``awaiting``."""
    draft_id = draft.get("draft_id")
    from time import monotonic
    generation = draft.get("sel_generation", 0) + 1
    draft["sel_generation"] = generation
    draft["sel_last_activity"] = monotonic()
    _cancel_selection_jobs(context, draft_id)
    awaiting = [tg for tg in (awaiting or []) if tg]
    draft["sel_awaiting"] = awaiting
    draft["sel_phase"] = phase
    await _clear_selection_reminder(context, draft)
    if draft.get("sel_generation") != generation:
        return
    jq = getattr(context, "job_queue", None)
    if not awaiting or not jq:
        return
    data = {"draft_id": draft_id, "generation": generation}
    try:
        jq.run_once(_selection_reminder, CL_SELECT_REMIND, name=f"cl_remind_{draft_id}", data=data)
        jq.run_once(_selection_forfeit, CL_SELECT_WINDOW, name=f"cl_forfeit_{draft_id}", data=data)
    except Exception:
        logger.exception("Failed to schedule selection timers")


async def _touch_selection_timer(context, draft):
    """Reset the inactivity clock after a valid action (same awaiting players)."""
    awaiting = draft.get("sel_awaiting")
    phase = draft.get("sel_phase")
    if awaiting and phase:
        await _arm_selection_timer(context, draft, awaiting, phase)


async def _disarm_selection_timer(context, draft):
    from time import monotonic
    draft["sel_generation"] = draft.get("sel_generation", 0) + 1
    draft["sel_last_activity"] = monotonic()
    draft["sel_awaiting"] = []
    _cancel_selection_jobs(context, draft.get("draft_id"))
    await _clear_selection_reminder(context, draft)


async def _selection_reminder(ctx):
    """Near the deadline: re-mention the awaited player(s) (delete the previous ping)."""
    draft_id = ctx.job.data["draft_id"]
    draft = ctx.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft or draft.get("match_launched") or draft.get("match_started"):
        return
    if ctx.job.data.get("generation") != draft.get("sel_generation"):
        return  # cancelled/replaced timer from a previous selection window
    awaiting = draft.get("sel_awaiting") or []
    chat_id = draft.get("chat_id")
    if not awaiting or chat_id is None:
        return
    prev = draft.pop("sel_remind_msg_id", None)
    if prev:
        try:
            await ctx.bot.delete_message(chat_id, prev)
        except Exception:
            pass
    if ctx.job.data.get("generation") != draft.get("sel_generation"):
        return
    mentions = ", ".join(_mention_for_tg(draft, tg) for tg in awaiting)
    secs = max(0, CL_SELECT_WINDOW - CL_SELECT_REMIND)
    text = (f"⏳ {mentions}, you have <b>{secs} seconds</b> to pick your "
            f"{_selection_phase_label(draft.get('sel_phase'))} — or the match "
            f"will be cancelled.")
    try:
        sent = await ctx.bot.send_message(chat_id, text, parse_mode="HTML")
        if ctx.job.data.get("generation") == draft.get("sel_generation"):
            draft["sel_remind_msg_id"] = sent.message_id
        else:
            try:
                await ctx.bot.delete_message(chat_id, sent.message_id)
            except Exception:
                pass
    except Exception:
        logger.exception("Failed to send selection reminder")


async def _delete_setup_messages(context, draft):
    """Delete the draft's tracked setup messages so their buttons disappear."""
    draft["called_off"] = True          # a match-day card still being drawn stays out
    chat_id = draft.get("chat_id")
    if chat_id is None:
        return
    for mid in [*(draft.get("setup_msg_ids") or []), draft.get("matchday_msg_id")]:
        if mid is None:
            continue
        try:
            await context.bot.delete_message(chat_id, mid)
        except Exception:
            pass


async def _selection_forfeit(ctx):
    """Window elapsed during setup: just cancel the match (no fine).

    Pre-match selection (team / pitch / Playing XI) carries no penalty — if a
    player doesn't pick in time the challenge is simply cancelled and its
    buttons removed. (Fines only apply once a live match is underway.)
    """
    draft_id = ctx.job.data["draft_id"]
    draft = ctx.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft or draft.get("match_launched") or draft.get("match_started"):
        return
    if ctx.job.data.get("generation") != draft.get("sel_generation"):
        return  # cancelled/replaced timer from a previous selection window
    if not (draft.get("sel_awaiting") or []):
        return
    _cancel_selection_jobs(ctx, draft_id)
    # Invalidate the expired draft before any Telegram await; a concurrent
    # callback cannot accept a selection while we are deleting its messages.
    _release_draft_chat_lock(ctx.bot_data, draft)
    ctx.bot_data.pop(_challenge_team_draft_key(draft_id), None)
    chat_id = draft.get("chat_id")
    prev = draft.pop("sel_remind_msg_id", None)
    if prev and chat_id is not None:
        try:
            await ctx.bot.delete_message(chat_id, prev)
        except Exception:
            pass
    # Remove the picker/prompt messages so their buttons disappear, then drop
    # the draft + per-chat lock so a fresh challenge can start.
    await _delete_setup_messages(ctx, draft)
    label = _selection_phase_label(draft.get("sel_phase"))
    if chat_id is None:
        return
    try:
        await ctx.bot.send_message(
            chat_id,
            f"⌛ <b>Challenge cancelled</b> — no {label} selection in time.",
            parse_mode="HTML")
    except Exception:
        logger.exception("Failed to announce selection cancel")


async def challenge_accept_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    _, _, lobby_id, invited_id = query.data.split("_")
    lobby_id = int(lobby_id)
    lobby = context.bot_data.get(_cm_lobby_key(lobby_id))
    if not lobby:
        await query.answer("This challenge is no longer active.", show_alert=True)
        return
    session = get_session()
    try:
        user = session.query(User).filter(User.telegram_id == query.from_user.id).first()
        if not user or user.id != int(invited_id) or user.id != lobby.get("target_user_id"):
            await query.answer("Only the invited player can accept.", show_alert=True)
            return
        if lobby.get("accepted"):
            await query.answer("Challenge already accepted — toss winner must choose.", show_alert=True)
            return
        valid, errors, count = _validate_user_xi(session, user.id)
        if not valid:
            await query.answer(_xi_error(errors if errors else count), show_alert=True)
            return
        challenger = session.get(User, lobby["challenger_user_id"])
        if not challenger:
            _pop_lobby(context, lobby_id)
            await query.answer("The challenger no longer exists.", show_alert=True)
            return
        if (_active_cric_match_for_user(session, user.id)
                or _active_cric_match_for_user(session, challenger.id)
                or _cric_lobby_for_user(context.bot_data, user.id)
                or _cric_lobby_for_user(context.bot_data, challenger.id)
                or (_cm_user_lobby(context.bot_data, user.id) not in (None, lobby))):
            await query.answer("A challenge player already has an active match or lobby!", show_alert=True)
            return
        lobby["accepted"] = True
        # The invited player (acceptor) calls the toss.
        lobby["caller_user_id"] = user.id
        lobby["caller_tg_id"] = user.telegram_id
        _cancel_cm_timer(context, lobby_id)
        await query.answer("Challenge accepted!")
        from services.match_broadcast import coin_call_keyboard
        await query.edit_message_text(
            "🪙 <b>CHALLENGE TOSS</b>\n"
            "═════════════════════════════\n"
            f"{_mention(user)}, call it in the air!\n"
            "<b>Heads</b> or <b>Tails?</b>",
            parse_mode="HTML", reply_markup=coin_call_keyboard(
                f"cm_coin_heads_{lobby_id}_{user.id}",
                f"cm_coin_tails_{lobby_id}_{user.id}"))
    finally:
        session.close()


async def challenge_cancel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Allow the /cm challenger or a chat admin to cancel a waiting lobby."""
    query = update.callback_query
    _, _, lobby_id, _challenger_id = query.data.split("_")
    lobby_id = int(lobby_id)
    lobby = context.bot_data.get(_cm_lobby_key(lobby_id))
    if not lobby:
        await query.answer("This challenge is no longer active.", show_alert=True)
        return
    if lobby.get("accepted"):
        await query.answer("This challenge has already reached the toss.", show_alert=True)
        return
    is_admin = False
    try:
        member = await context.bot.get_chat_member(lobby["chat_id"], query.from_user.id)
        is_admin = member.status in ("administrator", "creator")
    except Exception:
        pass
    if query.from_user.id != lobby.get("challenger_tg_id") and not is_admin:
        await query.answer("Only the challenger or a chat admin can cancel this lobby.", show_alert=True)
        return
    _pop_lobby(context, lobby_id)
    _cancel_cm_timer(context, lobby_id)
    await query.answer("Challenge cancelled.")
    await query.edit_message_text("❌ /cm challenge lobby has been cancelled.")


async def challenge_deny_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    _, _, lobby_id, invited_id = query.data.split("_")
    lobby_id = int(lobby_id)
    lobby = context.bot_data.get(_cm_lobby_key(lobby_id))
    if not lobby:
        await query.answer("This challenge is no longer active.", show_alert=True)
        return
    session = get_session()
    try:
        user = session.query(User).filter(User.telegram_id == query.from_user.id).first()
        if not user or user.id != int(invited_id) or user.id != lobby.get("target_user_id"):
            await query.answer("Only the invited player can deny.", show_alert=True)
            return
        _pop_lobby(context, lobby_id)
        _cancel_cm_timer(context, lobby_id)
        await query.answer()
        await query.edit_message_text("❌ Challenge denied.")
    finally:
        session.close()


async def challenge_coin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """cm_coin_(heads|tails)_<lobby_id>_<caller_uid> — invited player calls the
    toss; the coin is flipped and the winner then chooses bat or bowl."""
    query = update.callback_query
    _, _, call, lobby_id, caller_id = query.data.split("_")
    lobby_id = int(lobby_id)
    caller_id = int(caller_id)
    lobby = context.bot_data.get(_cm_lobby_key(lobby_id))
    if not lobby or not lobby.get("accepted"):
        await query.answer("This toss is no longer active.", show_alert=True)
        return
    if call not in ("heads", "tails"):
        await query.answer("Invalid call.", show_alert=True)
        return
    if lobby.get("toss_winner_id"):
        await query.answer("Toss already done — pick bat or bowl.", show_alert=True)
        return
    session = get_session()
    try:
        user = session.query(User).filter(User.telegram_id == query.from_user.id).first()
        if not user or user.id != caller_id or user.id != lobby.get("caller_user_id"):
            await query.answer("Only the calling player can toss!", show_alert=True)
            return
        await query.answer()
        from services.match_broadcast import run_coin_toss
        coin, won = await run_coin_toss(
            lambda t: query.edit_message_text(t, parse_mode="HTML"), call)

        challenger = session.get(User, lobby["challenger_user_id"])
        target = session.get(User, lobby["target_user_id"])
        if not challenger or not target:
            _pop_lobby(context, lobby_id)
            await query.edit_message_text("Challenge players no longer exist.")
            return
        # The target called; they win if the coin matches their call.
        winner = target if won else challenger
        lobby["toss_winner_id"] = winner.id
        lobby["toss_winner_tg_id"] = winner.telegram_id
        await query.edit_message_text(
            "🪙 <b>CHALLENGE TOSS</b>\n"
            "═════════════════════════════\n"
            f"The coin lands on <b>{coin.upper()}</b> — "
            f"{_mention(target)} called <b>{call.upper()}</b>.\n\n"
            f"🏆 {_mention(winner)} won the toss. Choose your decision:",
            parse_mode="HTML", reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🏏 Bat First", callback_data=f"cm_toss_bat_{lobby_id}_{winner.id}"),
                InlineKeyboardButton("🎳 Bowl First", callback_data=f"cm_toss_bowl_{lobby_id}_{winner.id}"),
            ]]))
    except Exception:
        logger.exception("/cm coin toss failed")
        await query.answer("Toss failed — start again with /cm.", show_alert=True)
    finally:
        session.close()


async def challenge_toss_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    _, _, decision, lobby_id, winner_id = query.data.split("_")
    lobby_id = int(lobby_id)
    winner_id = int(winner_id)
    lobby = context.bot_data.get(_cm_lobby_key(lobby_id))
    if not lobby or not lobby.get("accepted"):
        await query.answer("This toss is no longer active.", show_alert=True)
        return
    if decision not in ("bat", "bowl"):
        await query.answer("Invalid toss decision.", show_alert=True)
        return
    session = get_session()
    try:
        user = session.query(User).filter(User.telegram_id == query.from_user.id).first()
        if not user or user.id != winner_id or winner_id != lobby.get("toss_winner_id"):
            await query.answer("Toss winner only.", show_alert=True)
            return
        if _active_cric_match_in_chat(session, lobby["chat_id"]):
            _pop_lobby(context, lobby_id)
            await query.answer("A match is already active in this chat.", show_alert=True)
            return

        challenger = session.get(User, lobby["challenger_user_id"])
        target = session.get(User, lobby["target_user_id"])
        if not challenger or not target:
            _pop_lobby(context, lobby_id)
            await query.answer("Challenge players no longer exist.", show_alert=True)
            return
        if (_active_cric_match_for_user(session, challenger.id)
                or _active_cric_match_for_user(session, target.id)):
            _pop_lobby(context, lobby_id)
            await query.answer("A challenge player is already in another active match.", show_alert=True)
            return
        opponent_id = target.id if winner_id == challenger.id else challenger.id
        settings = random_match_settings()
        match = Match(
            user1_id=challenger.id, user2_id=target.id, status="toss",
            match_type=TYPE_CHALLENGE,
            overs=lobby["overs"], toss_winner_id=winner_id,
            toss_decision=decision,
            batting_first_id=winner_id if decision == "bat" else opponent_id,
            bowling_first_id=opponent_id if decision == "bat" else winner_id,
            stadium=settings["stadium"], pitch_type=settings["pitch_type"],
            weather=settings["weather"], temperature=settings["temperature"],
            umpire1=settings["umpire1"], umpire2=settings["umpire2"],
            chat_id=lobby["chat_id"], created_at=datetime.utcnow(),
            expires_at=datetime.utcnow() + timedelta(seconds=MATCH_EXPIRE),
        )
        session.add(match)
        session.commit()

        from services.match_webapp_service import init_match_for_webapp
        ok, message = init_match_for_webapp(session, match.id, challenge_rules=True)
        if not ok:
            session.delete(match)
            session.commit()
            await query.answer(f"Failed to launch challenge: {message}", show_alert=True)
            return

        _pop_lobby(context, lobby_id)
        await query.answer()
        await query.edit_message_text(
            f"✅ {_user_label(user)} elected to {'BAT' if decision == 'bat' else 'BOWL'} FIRST.\n"
            "Opening the Challenge Mode Mini App…")
        bat_user = session.get(User, match.batting_first_id)
        bowl_user = session.get(User, match.bowling_first_id)
        bat_team = bat_user.team_name or f"{('@' + bat_user.username) if bat_user.username else (bat_user.first_name or 'Player')}'s XI"
        bowl_team = bowl_user.team_name or f"{('@' + bowl_user.username) if bowl_user.username else (bowl_user.first_name or 'Player')}'s XI"
        toss_note = (f"{_user_label(user)} won & chose to "
                     f"{'bat' if decision == 'bat' else 'bowl'}")
        from services.match_broadcast import send_match_ready_message
        await send_match_ready_message(
            context, lobby["chat_id"], match, bat_team, bowl_team,
            _mention(bat_user), _mention(bowl_user),
            rules_note="Challenge Mode · 2 wickets per innings",
            toss_note=toss_note)
    except Exception:
        session.rollback()
        logger.exception("/cm toss decision failed")
        await query.answer("Failed to launch challenge match.", show_alert=True)
    finally:
        session.close()


async def challenge_xi_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show the selected team's full player list as XI selection buttons."""
    query = update.callback_query
    try:
        _, _, draft_id, side = query.data.split("_")
        draft_id = int(draft_id)
    except Exception:
        await query.answer("Invalid Playing XI button.", show_alert=True)
        return
    if side not in ("host", "target"):
        await query.answer("Invalid Playing XI button.", show_alert=True)
        return

    draft = context.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft or draft.get("turn") != "complete":
        await query.answer("This Playing XI selection is no longer active.", show_alert=True)
        return

    expected_tg_id = (draft.get(side) or {}).get("tg_id")
    if query.from_user.id != expected_tg_id:
        await query.answer("This XI selection is not for you.", show_alert=True)
        return

    team_name = draft.get("host_team") if side == "host" else draft.get("target_team")
    # Load the squad with a one-shot retry on a transient DB error. A blip here used
    # to be swallowed into an empty list and shown as "No players are configured",
    # which looked random (any team, any league) and falsely blamed the roster.
    try:
        players, team_id, league_cfg = _load_team_players_with_retry(draft, side)
    except _TeamPlayersLoadError:
        await query.answer(
            "⚠️ Couldn't load the squad just now. Please tap Select XI again.",
            show_alert=True)
        return
    if league_cfg:
        _apply_league_xi_config(draft, side, league_cfg)
        # Who this side is missing, for the note on the picker.
        draft.setdefault("injured_out", {})[side] = league_cfg.get("injured_out") or []
    if not players:
        await query.answer(f"No players are configured for {team_name} yet.", show_alert=True)
        return
    hurt = (draft.get("injured_out") or {}).get(side) or []
    if len(players) < 11 and hurt:
        # Injuries have eaten into the squad past a fieldable XI. The generator
        # refuses to cause this, so it means an admin ruled somebody out by hand
        # — say so plainly rather than letting the captain hunt for an 11th name.
        await query.answer(
            f"🚑 {team_name} only has {len(players)} fit players — "
            f"{len(hurt)} are injured. An admin needs to clear an injury or add "
            "to the squad before this match can be played.", show_alert=True)
        return

    selection = _challenge_xi_selection(draft, side)
    selected_ids = _valid_saved_subset(selection.get("player_ids") or [], players)
    selection["player_ids"] = selected_ids
    if len(selected_ids) != 11:
        selection["confirmed"] = False
    # Surface the user's last saved XI for this team as a one-tap option. Only the
    # players still on the roster are offered (stale picks are dropped).
    #
    # A /cdraft squad has no saved history — it is eleven cards this captain
    # just drafted — so the one-tap option offers the draft's own batting order
    # instead. It is a legal XI by construction, so the button selects AND
    # confirms in a single press.
    if draft.get("mode") in INLINE_SQUAD_MODES:
        saved_subset = _inline_saved_order(draft, side, players)
    else:
        saved_subset = _valid_saved_subset(load_last_xi(query.from_user.id, team_id), players) if team_id else []
    draft.setdefault("saved_xi", {})[side] = saved_subset
    team_code = _team_short_code(team_name, _side_league_key(draft, side))
    draft.setdefault("xi_started", {})[side] = True
    await _touch_selection_timer(context, draft)
    await query.answer(f"Select your {team_name} Playing XI.")
    try:
        sent = await R.reply_rich(
            query.message,
            _challenge_xi_picker_blocks(draft, side, team_name, players,
                                        selected_ids),
            _challenge_xi_text(draft, side, team_name, players, selected_ids),
            reply_markup=_challenge_xi_player_keyboard(
                draft_id, side, players, selected_ids,
                saved_available=bool(saved_subset), team_code=team_code,
                saved_label=({"cdraft": "✅ Use draft order",
                              "auction_league": "✅ Use best XI"}
                             .get(draft.get("mode")))),
        )
        _store_xi_message_ref(selection, sent)
    except Exception:
        logger.exception("Failed to send challenge XI player selection buttons")


async def challenge_xi_useprev_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """cl_useprev_{draft_id}_{side} — load this user's last saved XI for the team.

    One tap: if the saved XI is still fully valid (all 11 on the roster, rules
    pass) it is selected AND confirmed immediately. If it is partially stale, the
    still-valid players are pre-checked and the user fills the remaining gaps.
    """
    query = update.callback_query
    try:
        _, _, draft_id, side = query.data.split("_")
        draft_id = int(draft_id)
    except Exception:
        await query.answer("Invalid button.", show_alert=True)
        return
    if side not in ("host", "target"):
        await query.answer("Invalid button.", show_alert=True)
        return

    draft = context.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft or draft.get("turn") != "complete":
        await query.answer("This Playing XI selection is no longer active.", show_alert=True)
        return
    if query.from_user.id != (draft.get(side) or {}).get("tg_id"):
        await query.answer("This XI selection is not for you.", show_alert=True)
        return

    selection = _challenge_xi_selection(draft, side)
    if selection.get("confirmed"):
        await query.answer("Your Playing XI is already confirmed.", show_alert=True)
        return

    team_name = draft.get("host_team") if side == "host" else draft.get("target_team")
    session = get_session()
    try:
        players = _challenge_team_players(session, draft, side)
        team_id = _resolve_team_id(session, draft, side)
    finally:
        session.close()

    # Prefer the subset cached when the picker opened; re-derive from the DB if
    # the draft was rebuilt in between.
    saved_subset = (draft.get("saved_xi") or {}).get(side)
    if saved_subset is None:
        if draft.get("mode") in INLINE_SQUAD_MODES:
            saved_subset = _inline_saved_order(draft, side, players)
        else:
            saved_subset = _valid_saved_subset(load_last_xi(query.from_user.id, team_id), players) if team_id else []
    # Cached when the picker opened: injuries or squad changes since then
    # must also invalidate saved picks before the one-tap confirmation.
    saved_subset = _valid_saved_subset(saved_subset, players)
    draft.setdefault("saved_xi", {})[side] = saved_subset
    if not saved_subset:
        await query.answer("No saved XI to load for this team yet.", show_alert=True)
        return

    player_map = {int(getattr(p, "id")): p for p in players}
    selection["player_ids"] = list(saved_subset)
    await _touch_selection_timer(context, draft)

    # Fully valid saved XI → one-tap select + confirm.
    if len(saved_subset) == 11:
        selected_players = [player_map[pid] for pid in saved_subset if pid in player_map]
        valid, _error = _challenge_xi_validation(selected_players, *_challenge_xi_args(draft, side))
        if valid:
            await query.answer("Loaded & confirmed your last XI!")
            await _finalize_xi_confirm(context, query, draft, draft_id, side,
                                       team_name, players, saved_subset)
            return

    # Partially valid (or rules changed) → pre-check what's valid, let them finish.
    if len(saved_subset) == 11:
        await query.answer("Loaded your last XI — review and Confirm.")
    else:
        await query.answer(f"Loaded {len(saved_subset)}/11 from your last XI — fill the rest.")
    _store_xi_message_ref(selection, getattr(query, "message", None))
    try:
        await R.edit_rich(
            query,
            _challenge_xi_picker_blocks(draft, side, team_name, players, saved_subset),
            _challenge_xi_text(draft, side, team_name, players, saved_subset),
            reply_markup=_challenge_xi_player_keyboard(draft_id, side, players, saved_subset),
        )
    except Exception:
        logger.exception("Failed to render loaded last-XI selection message")


async def challenge_xi_pick_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Toggle one player in the owner's XI, preserving click order as batting order."""
    query = update.callback_query
    try:
        _, _, draft_id, side, player_id = query.data.split("_")
        draft_id = int(draft_id)
        player_id = int(player_id)
    except Exception:
        await query.answer("Invalid player selection.", show_alert=True)
        return
    if side not in ("host", "target"):
        await query.answer("Invalid player selection.", show_alert=True)
        return

    draft = context.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft or draft.get("turn") != "complete":
        await query.answer("This Playing XI selection is no longer active.", show_alert=True)
        return
    expected_tg_id = (draft.get(side) or {}).get("tg_id")
    if query.from_user.id != expected_tg_id:
        await query.answer("This XI selection is not for you.", show_alert=True)
        return

    team_name = draft.get("host_team") if side == "host" else draft.get("target_team")
    session = get_session()
    try:
        players = _challenge_team_players(session, draft, side)
    finally:
        session.close()
    player_map = {int(getattr(player, "id")): player for player in players}
    player = player_map.get(player_id)
    if not player:
        await query.answer("This player is not available for your team.", show_alert=True)
        return

    selection = _challenge_xi_selection(draft, side)
    if selection.get("confirmed"):
        await query.answer("Your Playing XI is already confirmed.", show_alert=True)
        return
    selected_ids = _valid_saved_subset(selection.get("player_ids") or [], players)
    selection["player_ids"] = selected_ids
    if player_id in selected_ids:
        selected_ids.remove(player_id)
        await query.answer(f"Removed: {len(selected_ids)}/11")
    else:
        if len(selected_ids) >= 11:
            await query.answer("You have already selected 11 players. Tap a checked player to remove one.", show_alert=True)
            return

        proposed_ids = selected_ids + [player_id]
        proposed_players = [player_map[pid] for pid in proposed_ids if pid in player_map]
        if len(proposed_ids) == 11:
            valid, error = _challenge_xi_validation(proposed_players, *_challenge_xi_args(draft, side))
            if not valid:
                await query.answer(error, show_alert=True)
                return

        selected_ids.append(player_id)
        await query.answer(f"Selected: {len(selected_ids)}/11")
    # Active picking resets the inactivity clock.
    await _touch_selection_timer(context, draft)
    _store_xi_message_ref(selection, getattr(query, "message", None))
    try:
        await R.edit_rich(
            query,
            _challenge_xi_picker_blocks(draft, side, team_name, players, selected_ids),
            _challenge_xi_text(draft, side, team_name, players, selected_ids),
            reply_markup=_challenge_xi_player_keyboard(draft_id, side, players, selected_ids),
        )
    except Exception:
        logger.exception("Failed to update challenge XI selection message")


async def challenge_xi_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Confirm a valid 11-player XI for the selected challenge team owner."""
    query = update.callback_query
    try:
        _, _, draft_id, side = query.data.split("_")
        draft_id = int(draft_id)
    except Exception:
        await query.answer("Invalid XI confirmation.", show_alert=True)
        return
    if side not in ("host", "target"):
        await query.answer("Invalid XI confirmation.", show_alert=True)
        return

    draft = context.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft or draft.get("turn") != "complete":
        await query.answer("This Playing XI selection is no longer active.", show_alert=True)
        return
    expected_tg_id = (draft.get(side) or {}).get("tg_id")
    if query.from_user.id != expected_tg_id:
        await query.answer("This XI selection is not for you.", show_alert=True)
        return

    team_name = draft.get("host_team") if side == "host" else draft.get("target_team")
    session = get_session()
    try:
        players = _challenge_team_players(session, draft, side)
    finally:
        session.close()
    player_map = {int(getattr(player, "id")): player for player in players}
    selection = _challenge_xi_selection(draft, side)
    selected_ids = selection.setdefault("player_ids", [])
    if selection.get("confirmed"):
        await query.answer("Your Playing XI is already confirmed.", show_alert=True)
        return

    selected_players = [player_map[pid] for pid in selected_ids if pid in player_map]
    valid, error = _challenge_xi_validation(selected_players, *_challenge_xi_args(draft, side))
    if not valid:
        await query.answer(error, show_alert=True)
        return

    await query.answer("Playing XI confirmed!")
    await _finalize_xi_confirm(context, query, draft, draft_id, side, team_name,
                               players, selected_ids)


async def _finalize_xi_confirm(context, query, draft, draft_id, side, team_name,
                               players, selected_ids):
    """Mark a side's XI confirmed, persist it as the user's last XI for this team,
    render the confirmed view, and post the match-ready message once both sides
    are in. Shared by the Confirm button and the one-tap "Use last XI" button.

    The caller must have already validated ``selected_ids`` (exactly 11, rules
    pass) and answered the callback query.
    """
    selection = _challenge_xi_selection(draft, side)
    selection["confirmed"] = True

    # Remember this XI so next time the same team is picked it can be reused with
    # one tap. Best-effort — a save failure must not interrupt the match flow.
    _persist_last_xi(draft, side, query.from_user.id, selected_ids)

    # This side is done; keep waiting on the other side (or stop if both are in).
    if _challenge_xi_ready(draft):
        await _disarm_selection_timer(context, draft)
    else:
        other_tg = (draft.get("target_tg_id") if side == "host"
                    else draft.get("host_tg_id"))
        await _arm_selection_timer(context, draft, [other_tg], "xi")
    # Edit is still allowed until the match-ready message is posted (both sides in).
    edit_allowed = not _challenge_xi_ready(draft) and not draft.get("match_ready_sent")
    _store_xi_message_ref(selection, getattr(query, "message", None))
    try:
        await R.edit_rich(
            query,
            _challenge_xi_confirmed_blocks(draft, side, team_name, players,
                                           selected_ids),
            _challenge_xi_confirmed_text(draft, side, team_name, players,
                                         selected_ids),
            reply_markup=(_challenge_xi_postselect_keyboard(draft_id, side, confirmed=True)
                          if edit_allowed else None),
        )
    except Exception:
        logger.exception("Failed to confirm challenge XI selection message")

    if _challenge_xi_ready(draft):
        await _send_match_ready(draft, draft_id, getattr(query, "message", None))


async def _send_match_ready(draft, draft_id, message_obj):
    """The MATCH READY card with its Start Match button, once."""
    if draft.get("match_ready_sent"):
        return
    draft["match_ready_sent"] = True
    if message_obj is not None:
        try:
            await R.reply_rich(
                message_obj, _challenge_match_ready_blocks(draft),
                _challenge_match_ready_text(draft),
                reply_markup=_challenge_start_match_keyboard(draft_id),
            )
        except Exception:
            logger.exception("Failed to send challenge match-ready message")


async def challenge_xi_clear_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Reset a side's in-progress XI selection back to empty."""
    query = update.callback_query
    try:
        _, _, draft_id, side = query.data.split("_")
        draft_id = int(draft_id)
    except Exception:
        await query.answer("Invalid clear button.", show_alert=True)
        return
    if side not in ("host", "target"):
        await query.answer("Invalid clear button.", show_alert=True)
        return

    draft = context.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft or draft.get("turn") != "complete":
        await query.answer("This Playing XI selection is no longer active.", show_alert=True)
        return
    if query.from_user.id != (draft.get(side) or {}).get("tg_id"):
        await query.answer("This XI selection is not for you.", show_alert=True)
        return

    selection = _challenge_xi_selection(draft, side)
    if selection.get("confirmed"):
        await query.answer("Your XI is confirmed — tap Edit first.", show_alert=True)
        return

    selection["player_ids"] = []
    team_name = draft.get("host_team") if side == "host" else draft.get("target_team")
    session = get_session()
    try:
        players = _challenge_team_players(session, draft, side)
    finally:
        session.close()
    await _touch_selection_timer(context, draft)
    _store_xi_message_ref(selection, getattr(query, "message", None))
    await query.answer("Selection cleared.")
    try:
        await R.edit_rich(
            query,
            _challenge_xi_picker_blocks(draft, side, team_name, players, []),
            _challenge_xi_text(draft, side, team_name, players, []),
            reply_markup=_challenge_xi_player_keyboard(draft_id, side, players, []),
        )
    except Exception:
        logger.exception("Failed to clear challenge XI selection message")


async def challenge_xi_edit_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Re-open the number picker for a side (un-confirming if needed)."""
    query = update.callback_query
    try:
        _, _, draft_id, side = query.data.split("_")
        draft_id = int(draft_id)
    except Exception:
        await query.answer("Invalid edit button.", show_alert=True)
        return
    if side not in ("host", "target"):
        await query.answer("Invalid edit button.", show_alert=True)
        return

    draft = context.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft or draft.get("turn") != "complete":
        await query.answer("This Playing XI selection is no longer active.", show_alert=True)
        return
    if query.from_user.id != (draft.get(side) or {}).get("tg_id"):
        await query.answer("This XI selection is not for you.", show_alert=True)
        return
    if draft.get("match_ready_sent") or draft.get("match_started"):
        await query.answer("Both XIs are locked — the match is starting.", show_alert=True)
        return

    selection = _challenge_xi_selection(draft, side)
    selected_ids = selection.setdefault("player_ids", [])
    was_confirmed = selection.get("confirmed")
    selection["confirmed"] = False
    # Re-arm this side's timer since we're waiting on them again.
    await _arm_selection_timer(context, draft, [(draft.get(side) or {}).get("tg_id")], "xi")
    team_name = draft.get("host_team") if side == "host" else draft.get("target_team")
    session = get_session()
    try:
        players = _challenge_team_players(session, draft, side)
    finally:
        session.close()
    selected_ids = _valid_saved_subset(selected_ids, players)
    selection["player_ids"] = selected_ids
    _store_xi_message_ref(selection, getattr(query, "message", None))
    await query.answer("Edit your XI." if was_confirmed else "Keep editing.")
    try:
        await R.edit_rich(
            query,
            _challenge_xi_picker_blocks(draft, side, team_name, players, selected_ids),
            _challenge_xi_text(draft, side, team_name, players, selected_ids),
            reply_markup=_challenge_xi_player_keyboard(draft_id, side, players, selected_ids),
        )
    except Exception:
        logger.exception("Failed to re-open challenge XI selection message")


async def challenge_xi_quickselect(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Power-user XI selection: a participant replies with player numbers (batting order).

    Accepts a partial pick (2–11 numbers); the full keeper/bowling-options rules
    are only enforced once exactly 11 are given, and the Confirm XI button stays
    hidden until then. A lone number is intentionally ignored so a stray digit in
    the group chat can't wipe a selection — single players are picked by button.

    This runs on every plain (non-command) text message, so it bails out fast and
    silently unless the sender is mid-XI-selection for an active draft in this chat.
    Each user only ever touches their own side's selection, so simultaneous host
    and guest replies never collide (see the concurrency note on the draft state).
    """
    message = getattr(update, "effective_message", None)
    text = (getattr(message, "text", None) or "").strip()
    if not text or text.startswith("/"):
        return
    if getattr(message, "reply_to_message", None):
        from handlers.event_competitions import quickselect_reply as competition_quickselect
        from handlers.event_studio import quickselect_reply
        if await competition_quickselect(update, context) or await quickselect_reply(update, context):
            return
    chat = getattr(update, "effective_chat", None)
    user = getattr(update, "effective_user", None)
    if chat is None or user is None:
        return
    draft = _active_draft_in_chat(context.bot_data, chat.id)
    if not draft or draft.get("turn") != "complete":
        return
    # The toss comes before the XI — nothing to pick until it's decided.
    if not draft.get("toss_decision"):
        return
    side = _challenge_side_for_user(draft, user.id)
    if side is None:
        return
    if not (draft.get("xi_started") or {}).get(side):
        return
    selection = _challenge_xi_selection(draft, side)
    if selection.get("confirmed"):
        return

    tokens = [tok for tok in re.split(r"[\s,]+", text) if tok]
    if len(tokens) < 2 or not all(tok.isdigit() for tok in tokens):
        # Not a quick-select attempt — leave normal chat untouched.
        return

    team_name = draft.get("host_team") if side == "host" else draft.get("target_team")
    session = get_session()
    try:
        players = _challenge_team_players(session, draft, side)
    finally:
        session.close()
    total = len(players)
    numbers = [int(tok) for tok in tokens]

    if len(numbers) > 11:
        await message.reply_text(f"❌ That's {len(numbers)} numbers — pick at most 11.")
        return
    out_of_range = [n for n in numbers if n < 1 or n > total]
    if out_of_range:
        await message.reply_text(f"❌ Out of range: {out_of_range[0]}. Use numbers 1–{total}.")
        return
    if len(set(numbers)) != len(numbers):
        await message.reply_text("❌ No duplicates — pick different players.")
        return

    selected_ids = [int(getattr(players[n - 1], "id")) for n in numbers]
    selected_players = [players[n - 1] for n in numbers]
    # A full XI must satisfy the rules; a partial pick (<11) is accepted as-is
    # and simply won't surface the Confirm XI button until it reaches 11.
    if len(numbers) == 11:
        valid, error = _challenge_xi_validation(selected_players, *_challenge_xi_args(draft, side))
        if not valid:
            await message.reply_text(f"❌ {error}")
            return

    selection["player_ids"] = selected_ids
    await _touch_selection_timer(context, draft)
    draft_id = draft.get("draft_id")
    try:
        sent = await R.reply_rich(
            message,
            _challenge_xi_picker_blocks(draft, side, team_name, players,
                                        selected_ids),
            _challenge_xi_text(draft, side, team_name, players, selected_ids),
            reply_markup=_challenge_xi_player_keyboard(draft_id, side, players, selected_ids),
        )
        _store_xi_message_ref(selection, sent)
    except Exception:
        logger.exception("Failed to render quick-select XI message")
    # Keep the chat tidy by removing the numbers the user typed (best effort).
    try:
        await message.delete()
    except Exception:
        pass


async def challenge_change_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """`/change <out> <in>` — swap a player in the XI/bench frame, editing in place.

    `out` is a Playing XI slot (1-11). `in` is a bench number (12+); the bench
    player takes that batting slot and the dropped player goes to the bench. If
    both are 1-11 the two batting positions are swapped (a reorder). Usable while
    picking and any time before the match starts.
    """
    message = getattr(update, "effective_message", None)
    chat = getattr(update, "effective_chat", None)
    user = getattr(update, "effective_user", None)
    if message is None or chat is None or user is None:
        return
    draft = _active_draft_in_chat(context.bot_data, chat.id)
    side = _challenge_side_for_user(draft, user.id) if draft and draft.get("turn") == "complete" else None
    if side is None:
        from handlers.event_competitions import change_xi
        await change_xi(update, context)
        return
    if draft.get("match_started") or draft.get("match_launched"):
        await message.reply_text("❌ The match has started — you can't change your XI now.")
        return
    if draft.get("named_teams"):
        from handlers import named_teams
        args = context.args if getattr(context, "args", None) is not None else (message.text or "").split()[1:]
        await named_teams.change(context, draft, side, args, message)
        return

    selection = _challenge_xi_selection(draft, side)
    selected_ids = [int(pid) for pid in selection.get("player_ids") or []]
    if len(selected_ids) != 11:
        await message.reply_text("❌ Pick your full Playing XI first, then use /change.")
        return

    team_name = draft.get("host_team") if side == "host" else draft.get("target_team")
    session = get_session()
    try:
        players = _challenge_team_players(session, draft, side)
    finally:
        session.close()
    pid_order = [int(getattr(p, "id")) for p in players]
    pid_map = {int(getattr(p, "id")): p for p in players}

    # XI/bench numbering: 1-11 = batting order, 12.. = bench in roster order.
    bench_ids = [pid for pid in pid_order if pid not in set(selected_ids)]
    bench_number = {12 + i: pid for i, pid in enumerate(bench_ids)}

    args = context.args if getattr(context, "args", None) is not None else (message.text or "").split()[1:]
    nums = [a for a in args if str(a).lstrip("-").isdigit()]

    def _usage_text(reason):
        return (f"❌ {reason}\n"
                "Usage: <code>/change &lt;out&gt; &lt;in&gt;</code> — e.g. <code>/change 2 13</code>\n\n"
                + _challenge_xi_confirmed_text(draft, side, team_name, players, selected_ids))

    if len(nums) != 2:
        await message.reply_text(_usage_text("Give two numbers: the XI slot to drop and the player to bring in."), parse_mode="HTML")
        return
    out_no, in_no = int(nums[0]), int(nums[1])
    if not (1 <= out_no <= 11):
        await message.reply_text(_usage_text(f"The first number must be a Playing XI slot (1–11), not {out_no}."), parse_mode="HTML")
        return

    if in_no not in bench_number and not 1 <= in_no <= 11:
        await message.reply_text(_usage_text(f"The second number must be a bench player (12–{11 + len(bench_ids)}) or an XI slot (1–11), not {in_no}."), parse_mode="HTML")
        return
    new_ids = xi_rules.change_xi_slots(selected_ids, pid_order, out_no, in_no)

    new_players = [pid_map[pid] for pid in new_ids if pid in pid_map]
    valid, error = _challenge_xi_validation(new_players, *_challenge_xi_args(draft, side))
    if not valid:
        await message.reply_text(f"❌ {error}\nNo change made.")
        return

    selection["player_ids"] = new_ids
    await _touch_selection_timer(context, draft)
    draft_id = draft.get("draft_id")
    confirmed = bool(selection.get("confirmed"))

    # If the XI was already confirmed, keep the saved "last XI" in sync with this
    # post-confirm edit so the next match reuses the swapped/reordered lineup.
    if confirmed:
        _persist_last_xi(draft, side, user.id, new_ids)

    # Edit the tracked XI message in place (no new message), falling back to a reply.
    edited = False
    msg_chat_id = selection.get("msg_chat_id")
    msg_id = selection.get("msg_id")
    rendered = _challenge_xi_confirmed_text(draft, side, team_name, players, new_ids)
    rendered_blocks = _challenge_xi_confirmed_blocks(draft, side, team_name,
                                                     players, new_ids)
    markup = (_challenge_xi_postselect_keyboard(draft_id, side, confirmed=confirmed)
              if not (draft.get("match_ready_sent") or draft.get("match_started")) else None)
    if msg_chat_id is not None and msg_id is not None:
        edited = await R.edit_rich_message(
            context.bot, msg_chat_id, msg_id, rendered_blocks,
            reply_markup=markup)
        if not edited:
            try:
                await context.bot.edit_message_text(
                    rendered, chat_id=msg_chat_id, message_id=msg_id,
                    parse_mode="HTML", reply_markup=markup,
                )
                edited = True
            except Exception:
                logger.debug("change: in-place XI edit failed", exc_info=True)
    if not edited:
        try:
            sent = await R.reply_rich(message, rendered_blocks, rendered,
                                      reply_markup=markup)
            _store_xi_message_ref(selection, sent)
        except Exception:
            logger.exception("Failed to render /change XI message")
    try:
        await message.delete()
    except Exception:
        pass


async def challenge_start_match_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Allow only the host to start a challenge league match after both XIs are confirmed.

    The toss has already been decided (it comes BEFORE the XI selection), so
    this launches the match straight away with the stored toss decision.
    """
    query = update.callback_query
    try:
        _, _, draft_id = query.data.split("_")
        draft_id = int(draft_id)
    except Exception:
        await query.answer("Invalid match start button.", show_alert=True)
        return

    draft = context.bot_data.get(_challenge_team_draft_key(draft_id))
    if not draft or draft.get("turn") != "complete":
        await query.answer("This match is no longer active.", show_alert=True)
        return
    host_tg_id = (draft.get("host") or {}).get("tg_id") or draft.get("host_tg_id")
    if query.from_user.id != host_tg_id:
        await query.answer("Only the Host can start this match.", show_alert=True)
        return
    if not _challenge_xi_ready(draft):
        await query.answer("Both players must confirm their Playing XI first.", show_alert=True)
        return
    if (draft.get("toss_decision") not in ("bat", "bowl")
            or draft.get("toss_winner_side") not in ("host", "target")):
        await query.answer("The toss hasn't been decided yet.", show_alert=True)
        return

    if not draft.get("match_started"):
        draft["match_started"] = True
        await _disarm_selection_timer(context, draft)
    # The per-chat lock stays held until the Match row (which the active-match
    # checks key on) exists — _launch_after_toss releases it once it does, so a
    # second /cipl can't open in this chat in between. A retry tap after a
    # failed launch comes back through here; start_match_launch heals it.
    from handlers.cipl_play import start_match_launch
    await start_match_launch(context, query, draft, draft_id)


async def challenge_pick_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.callback_query.answer(
        "This /cm challenge now opens in the Mini App after the toss. Start a fresh /cm if needed.",
        show_alert=True)
