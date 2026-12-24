"""/letsplay — a friendly head-to-head match played with each user's OWN roster.

This reuses the entire Challenge League over-by-over "Approach" engine
(services/cipl_match + handlers/cipl_play): the only thing /letsplay adds in
front of it is a personal invitation → pitch → toss → auto Playing-XI flow.
Once the XIs are settled we build the same ``cipl_approach`` match state (but
from personal-roster players, with their TRAITS attached) and hand off to the
shared per-over prompts/callbacks, scorecard, completion and Mini App view.

Both sides MUST already hold a legal Playing XI to start — /letsplay validates
each roster's top-11 (same "your XI is not valid" report as /playmatch) before
the invite is even sent, and refuses to start otherwise.

Flow:
  /letsplay  (reply to a user, or "/letsplay @user")
    → both rosters validated as a legal Playing XI (else it won't start)
    → invitation to the guest (Accept / Deny, 30s timer)
    → host picks the pitch
    → toss (guest calls heads/tails, winner elects bat/bowl) — BEFORE the XIs,
      so each captain knows whether they bat or bowl first
    → each side's XI batting order is auto-set by batting rating (high → low),
      both XIs are shown (tweak with /change), and a single Start Match
      button appears
    → over-by-over match in the chat (shared with /cipl), traits active.

The same flow also plays official **Lets Play Tournament** fixtures: /lptour
(handlers/lp_tournament.py) checks the tournament rules, then hands a
``tour_ctx`` to :func:`letsplay_handler`. From the invitation onward the match is
identical — the only differences are the tournament badge on the cards and the
result being recorded against the tournament when it ends.
"""

import asyncio
import html
import logging
import re
from datetime import datetime, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from database import get_session
from models import Match, User, UserRoster, Player, PlayerTrait, Trait
from services.match_constants import PITCH_TYPES, MATCH_EXPIRE, random_match_settings
from services.match_outcome import TYPE_LETSPLAY, TYPE_MTEST
from services.telegram_user_service import sync_telegram_user, resolve_command_target
from services.match_state_store import cleanup_state, get_match_lock, A_PICK_CIPL_BOWLER
from engine import field_settings
from services import cipl_match
from services import batting_order_service as _bos
from services import letsplay_rich as lpr
from services import rich_message as R
from handlers.match import (
    _mention, _active_match_in_chat, _active_match_for_user,
    _cric_lobby_for_user, _chat_busy_message, _user_busy_message,
    ACTIVE_MATCH_STATUSES)
from handlers.lineup import _get_ordered_roster, validate_xi

logger = logging.getLogger(__name__)

INVITE_TIMEOUT = 30    # seconds the guest has to accept/deny
SETUP_TIMEOUT = 180    # seconds a setup stage (pitch/xi/toss) may stall before
                       # the accepted draft is abandoned and the chat freed
LETSPLAY_OVERS = 20    # default length; /letsplay 5 plays a 5-over match
# (tournament fixtures are always LETSPLAY_OVERS — see letsplay_handler).


def draft_overs(draft):
    """Overs for this draft's match.

    A tournament fixture plays its tournament's own length; otherwise the
    custom count typed on the command, else the default.
    """
    draft = draft or {}
    for key in ("tournament_overs", "overs"):
        try:
            value = int(draft.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if value:
            return value
    return LETSPLAY_OVERS


def _tournament_format(session, tour_ctx):
    """``{}``, or the format keys a Lets Play Tournament fixture overrides.

    A tournament has carried an over count since tournaments did, and the admin
    panel offers T20, List A (50), T10 and a custom 1-50; the match launch used
    to ignore it. Resolved at invitation time so every later step — the card,
    the XI gate, the Match row, the live state — reads one value.
    """
    if not tour_ctx or not tour_ctx.get("tournament_id"):
        return {}
    from models import Tournament
    from services.tournament_match_settings import apply_format_to_draft
    try:
        tour = session.get(Tournament, int(tour_ctx["tournament_id"]))
    except Exception:
        logger.exception("letsplay: could not read the tournament's format")
        return {}
    keys = {}
    try:
        apply_format_to_draft(tour, keys)
    except ValueError:
        # ODI rules are paused. The fixture still has to be playable, so it
        # falls back to the default length rather than refusing to start.
        logger.warning("letsplay: tournament %s wants ODI rules, which are "
                       "paused — playing the default length",
                       tour_ctx.get("tournament_id"))
        return {}
    return keys

def is_ispl_draft(draft):
    """True for an ISPL street-cricket draft (/ispl, /isplbot).

    The draft carries ``ball_format == "ISPL"``; the match state it launches
    keeps six-ball overs and flags ISPL separately (see
    ``cipl_match.build_cipl_state(ispl=True)`` and ``services/ispl_rules.py``).
    """
    return (draft or {}).get("ball_format") == "ISPL"


def draft_format_label(draft):
    if (draft or {}).get("mtest"):
        from services import mtest_rules
        return mtest_rules.describe(draft["mtest"])
    if is_ispl_draft(draft):
        return cipl_match.format_label({"ispl": True, "overs": draft_overs(draft)})
    return cipl_match.format_label({"ball_format": draft.get("ball_format"),
                                    "overs": draft_overs(draft)})


def _odi_title(overs):
    """"ODI · 50 overs", or the shortened ODI's own length."""
    return cipl_match.format_label({"ball_format": "ODI", "overs": overs})


def _fixed_guest(draft):
    """True when the guest side fields an XI held on the draft, not a roster.

    That is the /lpbot opponent (an auto-built XI) and the /lpmulti league team
    (a Challenge League squad's best XI). Both are unranked practice: nothing
    of the guest's own roster takes the field, so nothing can count.
    """
    draft = draft or {}
    return bool(draft.get("vs_bot") or draft.get("lpmulti"))


def _guest_team_label(draft):
    """``"Mumbai Indians (IPL)"`` for a /lpmulti guest, else None."""
    team = (draft or {}).get("guest_team")
    if not team:
        return None
    league = (draft or {}).get("guest_league_name")
    return f"{team} ({league})" if league else str(team)


# Shared with the block renderer so the two live cards can't disagree about
# what a pitch looks like.
_PITCH_EMOJI = lpr.PITCH_EMOJI


# ════════════════════════════════════════════════════════════════════
# Draft store (one in-memory dict per pending invitation)
# ════════════════════════════════════════════════════════════════════

def _dkey(invite_id):
    return f"lp_{invite_id}"


def _next_id(context):
    n = int(context.bot_data.get("_lp_seq", 0)) + 1
    context.bot_data["_lp_seq"] = n
    return n


def _get_draft(context, invite_id):
    return context.bot_data.get(_dkey(invite_id))


def _drop_draft(context, invite_id):
    context.bot_data.pop(_dkey(invite_id), None)


def _m(info):
    return _mention(info["tg_id"], info["name"])


# Every live draft carries its own stage deadline (``expires_at``), refreshed
# whenever a timer is armed. The timeout jobs normally retire a draft on time,
# so the deadline only matters when the job never ran — no job queue configured,
# a job lost to a restart, or an unhandled error between two setup stages. Those
# used to leave "a Lets Play match is already in progress" wedged in the chat
# with no way out (not even /clearmatches, which never looked at these drafts).
STALE_GRACE = 60       # seconds past the deadline before a draft counts as dead


def _parse_ts(value):
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _touch_deadline(draft, seconds):
    """Stamp the stage deadline a stalled-draft sweep can judge the draft by."""
    if isinstance(draft, dict):
        draft["expires_at"] = (
            datetime.utcnow() + timedelta(seconds=seconds)).isoformat()


def _draft_is_stale(draft, now=None):
    """True if this draft's stage deadline passed and its timer never fired."""
    if draft.get("match_launched"):
        return False
    deadline = _parse_ts(draft.get("expires_at"))
    if deadline is None:
        # Pre-deadline draft (or one whose timer was never armed): fall back to
        # creation time and the longest stage a draft can legitimately sit in.
        created = _parse_ts(draft.get("created_at"))
        if created is None:
            return False       # nothing to judge by — leave it alone
        deadline = created + timedelta(seconds=max(INVITE_TIMEOUT, SETUP_TIMEOUT))
    return (now or datetime.utcnow()) > deadline + timedelta(seconds=STALE_GRACE)


def _reap_draft(context, invite_id):
    """Drop a dead draft and cancel whatever timers it still owns."""
    _cancel_invite_timeout(context, invite_id)
    _cancel_setup_timeout(context, invite_id)
    _drop_draft(context, invite_id)
    logger.info("letsplay: reaped stale draft %s", invite_id)


def _stale_live_state(session, state):
    """True if this ``ms_`` Lets Play state outlived its Match row.

    A finished match has its state cleaned up, so a lingering one normally means
    the match is still live. Normally — a crash mid-completion can strand the
    board in memory, and then the chat is blocked by a match that is already
    over in the database. With a session in hand we can just ask.
    """
    if session is None:
        return False
    mid = state.get("match_id")
    if not mid:
        return False
    try:
        row = session.query(Match).filter(Match.id == int(mid)).first()
    except Exception:
        logger.debug("letsplay: live-state check failed for match %s", mid,
                     exc_info=True)
        return False
    return row is not None and row.status not in ACTIVE_MATCH_STATUSES


def _active_letsplay_in_chat(context, chat_id, session=None):
    """True if a Lets Play invite/setup or live match is already running here.

    Guards against two concurrent /letsplay matches stepping on each other's
    per-over messages in the same chat. Checks both pending drafts and live
    ``cipl_approach`` states flagged ``is_letsplay``.

    Anything found dead on the way — a draft whose stage deadline lapsed without
    its timer firing, or a board whose Match row is no longer active — is torn
    down here instead of blocking the chat, so the guard heals itself on the
    next /letsplay rather than needing an admin.
    """
    for k, v in list(context.bot_data.items()):
        if not isinstance(k, str) or not isinstance(v, dict):
            continue
        if k.startswith("lp_") and v.get("chat_id") == chat_id \
                and v.get("status") in ("pending", "lpm_pick", "pitch",
                                        "showxi", "toss"):
            if _draft_is_stale(v):
                _reap_draft(context, v.get("invite_id", k[3:]))
                continue
            return True
        if k.startswith("ms_") and v.get("chat_id") == chat_id \
                and v.get("is_letsplay") and v.get("mode") == "cipl_approach":
            if _stale_live_state(session, v):
                _drop_live_state(context, v.get("match_id"))
                continue
            return True
    return False


def _drop_live_state(context, match_id):
    """Tear down a stranded live board (memory + its MatchState row)."""
    try:
        cleanup_state(context, int(match_id))
    except Exception:
        logger.debug("letsplay: cleanup of stranded state %s failed", match_id,
                     exc_info=True)
        context.bot_data.pop(f"ms_{match_id}", None)
    logger.info("letsplay: cleared stranded live state for match %s", match_id)


def _draft_player_tg_ids(draft):
    return {(draft.get(side) or {}).get("tg_id") for side in ("host", "guest")}


def clear_letsplay_drafts_in_chat(context, chat_id, tg_id=None):
    """Drop Lets Play drafts for ``chat_id``; return ``(dropped, skipped)``.

    /clearmatches only ever cleared Match rows and match-state dicts, so a chat
    wedged by a leftover invite/setup draft stayed wedged. This is the hook that
    lets it clear those too.

    ``tg_id`` scopes the sweep the same way /clearmatches scopes Match rows: that
    user may clear the drafts they are playing in, plus any draft already past
    its deadline (dead either way), but not a live negotiation between two other
    players. Pass None — bot admin, or an internal teardown that has already
    authorised itself — to clear the lot.
    """
    dropped = skipped = 0
    for k, v in list(context.bot_data.items()):
        if not (isinstance(k, str) and k.startswith("lp_")
                and isinstance(v, dict) and v.get("chat_id") == chat_id):
            continue
        if tg_id is not None and tg_id not in _draft_player_tg_ids(v) \
                and not _draft_is_stale(v):
            skipped += 1
            continue
        _reap_draft(context, v.get("invite_id", k[3:]))
        dropped += 1
    return dropped, skipped


# ════════════════════════════════════════════════════════════════════
# Roster helpers
# ════════════════════════════════════════════════════════════════════

def _roster_traits(session, roster_id):
    """Active traits for a UserRoster entry, formatted for the trait engine."""
    if not roster_id:
        return []
    try:
        rows = (session.query(PlayerTrait, Trait)
                .join(Trait, PlayerTrait.trait_id == Trait.id)
                .filter(PlayerTrait.roster_id == roster_id,
                        Trait.is_active == True)  # noqa: E712
                .all())
        return [{"effect_key": t.effect_key, "level": pt.level,
                 "display_name": t.name, "emoji": t.emoji,
                 "category": t.category}
                for pt, t in rows]
    except Exception:
        logger.exception("letsplay trait fetch failed for roster %s", roster_id)
        return []


def _xi_to_engine(session, pairs, with_traits=True):
    """Convert ordered (UserRoster, Player) pairs into engine player dicts.

    ``roster_id`` is the UserRoster id (stable, owns the traits + career stats);
    ``player_id`` is the master Player id (career stats are keyed by
    user+player). Selection order == batting order.

    ``with_traits`` is False when both captains voted to play this match without
    traits (services.trait_vote_service). /letsplay carries traits inline on the
    engine dicts, so leaving them off here is what turns them off everywhere the
    XI travels — the ball engine, the ⚡ Trait Boost on every card, and the Super
    Over that decides a tie. Nothing is unequipped; the next match is unaffected.
    """
    out = []
    for entry, player in pairs:
        out.append({
            "roster_id": int(entry.id),
            "player_id": int(player.id),
            "parent_player_id": getattr(player, "parent_player_id", None),
            "name": player.name or "Player",
            "rating": int(player.rating or 50),
            "category": player.category or "Batsman",
            "bat_rating": int(player.bat_rating or 50),
            "bowl_rating": int(player.bowl_rating or 40),
            "bowl_style": player.bowl_style or "",
            "bowl_hand": player.bowl_hand or "Right",
            "bat_hand": player.bat_hand or "Right",
            # Country + card version let the live board score this XI for Team
            # Chemistry without a second DB round trip mid-match (same reason
            # handlers.match._pd carries them).
            "country": player.country or "",
            "version": player.version or "",
            "traits": _roster_traits(session, entry.id) if with_traits else [],
        })
    return out


def _cat_tag(category):
    if category == "Wicket Keeper":
        return " 🧤"
    if category == "All-rounder":
        return " ⚡"
    if category == "Bowler":
        return " 🎯"
    return ""


def _row_fields(row, trait_map=None):
    """Normalise one XI row to ``(name, rating, category, traits)``.

    A row is either a ``(UserRoster, Player)`` pair (a human side, read from the
    DB) or an engine player dict (the /lpbot opponent, built in memory by
    ``services.bot_xi_builder``). Both render on the same card.

    ``trait_map`` is ``{roster_id: [trait dicts]}``, loaded once for the whole
    card by ``services.trait_rating_service.roster_traits``. Without it a human
    side reads as untraited — which is how the card used to render every human
    XI, hiding both the trait badges and the Trait Boost the cards have earned.
    """
    if isinstance(row, dict):
        return (str(row.get("name") or "Player"), row.get("rating") or 0,
                row.get("category") or "", row.get("traits") or [])
    entry, player = row
    traits = (trait_map or {}).get(int(entry.id), []) if trait_map else []
    return (str(player.name), player.rating, player.category or "", traits)


def _side_trait_map(session, pairs):
    """``{roster_id: [trait dicts]}`` for the human rows of one side's XI.

    The /lpbot opponent carries its traits inline on its engine dicts, so it has
    no roster ids to look up and contributes nothing here.
    """
    if session is None:
        return {}
    ids = [int(r[0].id) for r in (pairs or []) if not isinstance(r, dict)]
    if not ids:
        return {}
    from services.trait_rating_service import roster_traits
    return roster_traits(session, ids)


def _side_rating_card(pairs, trait_map=None):
    """``{base, bonus, effective}`` for one side of the Playing XI card.

    Built from the same ``_row_fields`` view the card renders, so the Team
    Overall quoted in the Trait Boost line can never drift from the per-player
    ratings printed above it.
    """
    from services.trait_rating_service import team_rating_card
    xi = []
    for row in (pairs or [])[:11]:
        name, rating, category, traits = _row_fields(row, trait_map)
        xi.append({"name": name, "rating": rating, "traits": traits})
    return team_rating_card(xi)


def _trait_tag(traits):
    """Compact trait badge for the XI card (the bot's traits are inline dicts)."""
    emojis = [str(t.get("emoji") or "").strip()
              for t in traits if isinstance(t, dict)]
    emojis = [e for e in emojis if e]
    return (" " + "".join(emojis)) if emojis else ""


def _format_batting_order(pairs, header, bench_pairs=None, trait_map=None):
    """Numbered 1-11 batting order for the XI card, with an optional bench list.

    Bench players are numbered from 12 upward (same scheme as /change) so a user
    can read a bench slot straight off the card and swap it in.

    A card carrying traits prints its Trait Boost next to its rating
    (``84 ⚡+1.6``); an untraited card prints exactly what it always did, so a
    squad with no traits sees no new noise.
    """
    from services.trait_rating_service import format_player_rating, player_bonus
    lines = [header]
    for i, row in enumerate(pairs[:11], start=1):
        name, rating, category, traits = _row_fields(row, trait_map)
        shown = format_player_rating(rating, player_bonus(traits))
        lines.append(f"{i:>2}. {html.escape(name)} <i>({shown})</i>"
                     f"{_cat_tag(category)}{_trait_tag(traits)}")
    if bench_pairs is not None:
        if bench_pairs:
            lines.append("   🪑 <i>Bench:</i>")
            for i, row in enumerate(bench_pairs, start=12):
                name, rating, category, _t = _row_fields(row)
                lines.append(f"{i:>2}. {html.escape(name)} <i>({rating})</i>"
                             f"{_cat_tag(category)}")
        else:
            lines.append("   🪑 <i>Bench: none (exactly 11 players)</i>")
    return "\n".join(lines)


def _sort_batting_order(pairs):
    """Order (entry, player) pairs by batting rating (high → low) — the auto
    batting order every mode falls back to (services.batting_order_service)."""
    return _bos.sort_pairs_by_bat_rating(pairs)


def _has_custom_batting_order(session, user_id):
    """True once this user has arranged their own batting order (/setbo, /sbo
    or the Mini App XI reorder). Their saved roster order is then the line-up."""
    return _bos.user_has_custom_order(session, user_id)


def _bench_pairs(full_pairs, xi_ids):
    """Roster (entry, player) pairs NOT in the XI, kept in roster order."""
    xi_set = {int(i) for i in xi_ids}
    return [(e, p) for e, p in full_pairs if int(e.id) not in xi_set]


def _bench_pairs_for_launch(session, user_id, xi_pairs):
    """The Impact Player substitute pool: this roster, minus the XI taking the field.

    It cannot be read off the XI snapshot. ``host_xi_roster_ids`` holds exactly
    the eleven a captain confirmed, so ``pairs[11:]`` on a snapshot-built list is
    always empty — which is why every /letsplay match answered the Impact Player
    button with "No substitutes available outside your Playing XI" even when the
    captain had a full bench. The bench is whatever the live roster holds beyond
    those eleven, so it is read fresh here.

    Never raises: no bench just means no substitutes, not a failed launch (the
    same contract as ``cipl_play.build_bench_from_draft``).
    """
    try:
        return _bench_pairs(_get_ordered_roster(session, user_id),
                            [e.id for e, _p in (xi_pairs or [])])
    except Exception:
        logger.exception("letsplay: could not build the Impact Player bench "
                         "for user %s", user_id)
        return []


def _pairs_from_roster_ids(session, user_id, roster_ids):
    """Rebuild ordered (UserRoster, Player) pairs from a snapshot of roster ids.

    Used at launch so each side plays the EXACT XI it confirmed — re-reading the
    live roster order would let a player /swap or /autobuild between confirmation
    and the toss and field an XI the opponent never saw. Any roster row that has
    since been sold simply drops out, leaving fewer than 11 so validate_xi fails
    and the launch is cancelled rather than silently substituting a player.
    """
    if not roster_ids:
        return []
    rows = (session.query(UserRoster, Player)
            .join(Player, UserRoster.player_id == Player.id)
            .filter(UserRoster.user_id == user_id,
                    UserRoster.id.in_([int(r) for r in roster_ids]))
            .all())
    by_id = {int(e.id): (e, p) for e, p in rows}
    return [by_id[int(rid)] for rid in roster_ids if int(rid) in by_id]


def _xi_preview(pairs):
    """Compact strength preview of a roster's top 11 for the invitation card."""
    top = pairs[:11]
    if not top:
        return None
    total = sum(p.rating for _e, p in top)
    avg = total / len(top)
    stars = sorted(top, key=lambda ep: ep[1].rating, reverse=True)[:3]
    names = ", ".join(html.escape(str(p.name)) for _e, p in stars)
    return {"ovr": total, "avg": avg, "stars": names}


# ════════════════════════════════════════════════════════════════════
# /letsplay — start an invitation
# ════════════════════════════════════════════════════════════════════

async def letsplay_handler(update: Update, context: ContextTypes.DEFAULT_TYPE,
                           tour_ctx=None, multi=False, street=False, test=None):
    """/letsplay — invite another player to a 20-over match with your own roster.

    ``tour_ctx`` is set only when /lptour re-enters here to play an official Lets
    Play Tournament fixture. It carries ``tournament_id``, ``tournament_name``
    and the two participating ``TournamentTeam`` ids (already validated by
    ``services.lp_tournament_service.check_pair``), plus the resolved guest so
    the target isn't looked up twice. Everything else about the flow is the same.

    ``multi`` is set by /lpmulti (handlers/lpmulti.py): the host still plays
    their own roster, but the guest captains a Challenge League team they pick
    after accepting (League → Team). The guest's own roster is never used, so
    it isn't checked, and the match is unranked practice.

    ``street`` is set by /ispl (handlers/ispl.py): the same invitation, roster
    and toss flow, played as ISPL street cricket — a fixed ten overs with the
    three special overs of the 2024 rulebook. The length is not negotiable, so
    no over count is parsed off the command.

    ``test`` is set by /mtest and /test (handlers/mtest.py): ``{"fmt": ...}``, plus
    ``final`` and ``guest_user_id`` for the Grand Final. Same invitation, pitch,
    toss and XIs; the match itself is played by ``handlers.mtest_play``.
    """
    msg = update.effective_message
    tg = update.effective_user
    chat = update.effective_chat
    if msg is None or tg is None or chat is None:
        return

    # Custom length: /letsplay 5 @user (or reply with /lp 5). A tournament
    # fixture plays the length its tournament was created at, whatever was
    # typed — resolved below, once there is a session to read it with.
    overs, ball_format, odi_settings = LETSPLAY_OVERS, "T20", None
    if street:
        # ISPL is a fixed ten overs a side (rulebook §26) — nothing to parse.
        from services import ispl_rules
        from services.match_formats import FORMATS
        overs = int(FORMATS[ispl_rules.FORMAT_KEY]["overs"])
        ball_format = ispl_rules.FORMAT_KEY
    elif test:
        from services import mtest_rules
        overs = mtest_rules.side_overs(test["fmt"])
    elif not tour_ctx:
        from services.match_formats import (
            ball_format_for_overs, extract_approach_format, extract_overs_arg)
        if multi:
            custom, rest, overs_error = extract_overs_arg(getattr(context, "args", None))
            # /lpmulti takes a plain over count, but the engine still follows
            # the length: 21 overs or more is an ODI, just as /lp 21 is.
            ball_format = ball_format_for_overs(custom)
        else:
            ball_format, custom, rest, overs_error = extract_approach_format(getattr(context, "args", None))
        if overs_error:
            await msg.reply_text(
                f"❌ {overs_error}\nExample: <code>/letsplay 5 @username</code>",
                parse_mode="HTML")
            return
        if custom:
            overs = custom
            context.args = rest
        if ball_format == "ODI":
            from engine.realism import odi
            try:
                odi_settings = odi.new_settings()
            except odi.ODIUnavailable as exc:
                await msg.reply_text(str(exc))
                return

    session = get_session()
    try:
        host = sync_telegram_user(session, tg)
        if not host:
            await msg.reply_text("❌ Do /debut first to get a roster!")
            return

        if _active_letsplay_in_chat(context, chat.id, session):
            await msg.reply_text(
                "⚠️ A Lets Play match is already in progress in this chat. "
                "Finish it first before starting another.")
            return

        # Reuse the global one-match-per-chat gate shared by /match, /cipl and
        # /wpm: a live DB match in this chat blocks a new Lets Play too.
        chat_busy = _active_match_in_chat(session, chat.id)
        if chat_busy:
            await msg.reply_text(_chat_busy_message(chat_busy), parse_mode="HTML",
                                 disable_web_page_preview=True)
            return

        if tour_ctx and tour_ctx.get("guest_user_id"):
            # /lptour already resolved (and validated) the opponent.
            guest_user = session.get(User, int(tour_ctx["guest_user_id"]))
            if not guest_user:
                # Their account went away between /lptour and here. Falling
                # through would print the generic "challenge another player"
                # help, which explains nothing about a tournament fixture.
                await msg.reply_text(
                    "⚠️ That opponent's account no longer exists, so this "
                    "fixture can't be played. Ask an admin to update the "
                    "tournament with /lptremove.")
                return
        elif test and test.get("guest_user_id"):
            guest_user = session.get(User, int(test["guest_user_id"]))
        else:
            guest_user, reason = resolve_command_target(
                session, update, context, "letsplay")
        if not guest_user and test:
            from handlers.mtest import usage
            await msg.reply_text(usage(test["fmt"]), parse_mode="HTML")
            return
        if not guest_user and multi:
            from handlers.lpmulti import USAGE_HTML
            await msg.reply_text(USAGE_HTML, parse_mode="HTML")
            return
        if not guest_user:
            if ball_format == "ODI":
                await msg.reply_text(
                    f"🏏 <b>{_odi_title(overs)}</b>\n\n"
                    f"Reply to your opponent's message with <code>/lp {overs}</code> "
                    f"or use <code>/lp {overs} @username</code>.",
                    parse_mode="HTML")
                return
            await msg.reply_text(
                "🏏 <b>Lets Play</b> — challenge another player with your own roster.\n\n"
                "• Reply to their message with <code>/letsplay</code>, or\n"
                "• <code>/letsplay @username</code>\n\n"
                "Shorter match? Add the overs (1-20): "
                "<code>/letsplay 5 @username</code>",
                parse_mode="HTML")
            return
        if guest_user.id == host.id:
            await msg.reply_text("❌ You can't play a match against yourself.")
            return

        # One match per player (any mode): block if either side is already in a
        # live DB match or a /wpm lobby, matching the other challenge handlers.
        host_busy = _active_match_for_user(session, host.id, include_events=True)
        if host_busy:
            await msg.reply_text(_user_busy_message(host_busy), parse_mode="HTML",
                                 disable_web_page_preview=True)
            return
        guest_busy = _active_match_for_user(session, guest_user.id, include_events=True)
        if guest_busy:
            gname = f"@{guest_user.username}" if guest_user.username else (guest_user.first_name or "They")
            await msg.reply_text(
                f"⚠️ {html.escape(gname)} is already in an active match "
                f"(#{guest_busy.id}). They must finish it first.",
                parse_mode="HTML")
            return
        if _cric_lobby_for_user(context.bot_data, host.id) \
                or _cric_lobby_for_user(context.bot_data, guest_user.id):
            await msg.reply_text(
                "⚠️ One of you is already in a match lobby. Finish or cancel it "
                "first, then try /letsplay again.")
            return

        host_pairs = _get_ordered_roster(session, host.id)
        # /lpmulti: the guest plays a league team, so their roster is not used.
        guest_pairs = (None if multi
                       else _get_ordered_roster(session, guest_user.id))
        session.commit()
        if len(host_pairs) < 11:
            await msg.reply_text(
                f"❌ You need at least 11 players to play. You have "
                f"<b>{len(host_pairs)}</b>. Use /claim, /gspin or /buypack.",
                parse_mode="HTML")
            return
        if guest_pairs is not None and len(guest_pairs) < 11:
            gname = f"@{guest_user.username}" if guest_user.username else (guest_user.first_name or "They")
            await msg.reply_text(
                f"❌ {html.escape(gname)} needs at least 11 players to play "
                f"(has {len(guest_pairs)}).", parse_mode="HTML")
            return

        # Fail fast: both sides must have a VALID Playing XI before we even send
        # the invite — without it nobody can start /letsplay. Same "your XI is
        # invalid" report style as /playmatch. The XI is re-validated at launch.
        ok_host, host_errs = validate_xi(host_pairs)
        if not ok_host:
            await msg.reply_text(
                "❌ <b>Your Playing XI is not valid:</b>\n"
                + "\n".join(f"• {e}" for e in host_errs)
                + "\n\nFix it with /autobuild or /swap, then try /letsplay again.",
                parse_mode="HTML")
            return
        ok_guest, guest_errs = (validate_xi(guest_pairs) if guest_pairs is not None
                                else (True, []))
        if not ok_guest:
            gname = f"@{guest_user.username}" if guest_user.username else (guest_user.first_name or "They")
            await msg.reply_text(
                f"❌ <b>{html.escape(gname)}'s Playing XI is not valid:</b>\n"
                + "\n".join(f"• {e}" for e in guest_errs)
                + "\n\nThey should fix it with /autobuild or /swap, then try "
                "/letsplay again.",
                parse_mode="HTML")
            return

        host_info = {"user_id": host.id, "tg_id": host.telegram_id,
                     "name": host.username or host.first_name or "Host"}
        guest_info = {"user_id": guest_user.id, "tg_id": guest_user.telegram_id,
                      "name": guest_user.username or guest_user.first_name or "Guest"}
        # XI preview so the guest knows what they're up against (host's top 11).
        host_preview = _xi_preview(host_pairs)
        # A tournament fixture's length comes from its tournament, and has to
        # be read while the session is still open.
        tour_format = _tournament_format(session, tour_ctx)
    except Exception:
        logger.exception("/letsplay setup failed")
        await msg.reply_text("⚠️ Couldn't start the match. Try again.")
        return
    finally:
        session.close()

    invite_id = _next_id(context)
    draft = {
        "invite_id": invite_id, "chat_id": chat.id,
        "is_private": chat.id > 0,
        "status": "pending",
        "host": host_info, "guest": guest_info,
        "host_preview": host_preview,
        "pitch_type": None,
        "host_confirmed": False, "guest_confirmed": False,
        "created_at": datetime.utcnow().isoformat(),
        # Official Lets Play Tournament fixture, or None for a friendly.
        "lpt": dict(tour_ctx) if tour_ctx else None,
        "overs": overs, "ball_format": ball_format,
        # A tournament's own length (and the engine 21+ overs implies) is put
        # on the draft here rather than at launch, so the invitation card, the
        # XI bowling-capacity gate and the Match row all agree on it.
        **tour_format,
        **({"odi_settings": odi_settings} if odi_settings is not None else {}),
        **({"mtest": test["fmt"], "mtc_final": test.get("final")} if test else {}),
        # /lpmulti: the guest picks a league team after accepting.
        "lpmulti": bool(multi) and not tour_ctx,
    }
    context.bot_data[_dkey(invite_id)] = draft

    lpt = draft["lpt"]
    lpm = draft["lpmulti"]
    heading = ("🏆 <b>LETS PLAY TOURNAMENT — Fixture Invitation</b>"
               if lpt else "🌐 <b>LETS PLAY MULTI — Match Invitation</b>"
               if lpm else "👑 <b>TEST CHAMPIONSHIP — Grand Final</b>"
               if draft.get("mtc_final") else
               f"🏏 <b>{mtest_rules.spec(test['fmt'])['label'].upper()} — Match Invitation</b>"
               if test else "🏏 <b>LETS PLAY — Match Invitation</b>")
    text = (
        f"{heading}\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        + (f"🏆 <b>Tournament:</b> {html.escape(str(lpt.get('tournament_name') or ''))}\n"
           f"🗓️ <b>Fixture:</b> {html.escape(str(lpt.get('host_team_name') or ''))} "
           f"vs {html.escape(str(lpt.get('guest_team_name') or ''))}\n"
           "━━━━━━━━━━━━━━━━━━━\n" if lpt else "")
        + f"👤 <b>Host:</b> {_m(host_info)}\n"
        f"🎯 <b>Guest:</b> {_m(guest_info)}\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        + ("🎮 <b>Match type:</b> Tournament (official)\n" if lpt
           else "🎮 <b>Match type:</b> Lets Play Multi (unranked)\n" if lpm
           else "🎮 <b>Match type:</b> CMU Test Championship\n" if test
           else "🎮 <b>Match type:</b> Lets Play\n")
        + f"⏱️ <b>Format:</b> {draft_format_label(draft)}\n"
        + ("📋 <b>Host:</b> Own Roster • <b>Guest:</b> a league team "
           "(you pick League → Team)\n" if lpm else "📋 <b>Roster:</b> Own Roster\n")
        + (f"📊 <b>Host XI:</b> {host_preview['ovr']} OVR "
           f"(avg {host_preview['avg']:.1f})\n"
           f"⭐ {host_preview['stars']}\n" if host_preview else "")
        + "━━━━━━━━━━━━━━━━━━━\n"
        + ("⚠️ This result counts towards the points table.\n" if lpt else "")
        + f"{_m(guest_info)}, do you accept? <i>(30s)</i>")
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Accept", callback_data=f"lp_accept_{invite_id}"),
        InlineKeyboardButton("❌ Deny", callback_data=f"lp_deny_{invite_id}"),
    ]])
    sent = await R.reply_rich(msg, lpr.invite_blocks(draft, host_preview),
                              text, reply_markup=kb)
    if sent and getattr(sent, "message_id", None):
        draft["invite_msg_id"] = sent.message_id
    _arm_invite_timeout(context, invite_id)


# ════════════════════════════════════════════════════════════════════
# 30-second invitation timer
# ════════════════════════════════════════════════════════════════════

def _arm_invite_timeout(context, invite_id):
    # Stamp the deadline first: without a job queue there is no timer to fire,
    # and the deadline is then the only thing that stops an abandoned invite
    # from blocking the chat forever.
    _touch_deadline(_get_draft(context, invite_id), INVITE_TIMEOUT)
    if not getattr(context, "job_queue", None):
        return
    _cancel_invite_timeout(context, invite_id)
    context.job_queue.run_once(
        _on_invite_timeout, INVITE_TIMEOUT,
        name=f"lp_invite_to_{invite_id}", data={"invite_id": invite_id})


def _cancel_invite_timeout(context, invite_id):
    if not getattr(context, "job_queue", None):
        return
    for j in context.job_queue.get_jobs_by_name(f"lp_invite_to_{invite_id}"):
        j.schedule_removal()


async def _on_invite_timeout(context: ContextTypes.DEFAULT_TYPE):
    invite_id = context.job.data["invite_id"]
    draft = _get_draft(context, invite_id)
    if not draft or draft.get("status") != "pending":
        return  # already accepted / denied
    draft["status"] = "expired"
    chat_id = draft["chat_id"]
    mid = draft.get("invite_msg_id")
    text = (
        "🏏 <b>LETS PLAY — Match Invitation</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"👤 {_m(draft['host'])}  vs  🎯 {_m(draft['guest'])}\n\n"
        "⌛ Match invitation expired.")
    try:
        if mid:
            await context.bot.edit_message_text(
                text, chat_id=chat_id, message_id=mid, parse_mode="HTML",
                reply_markup=None)
        else:
            await context.bot.send_message(chat_id, "⌛ Match invitation expired.")
    except Exception:
        pass
    _drop_draft(context, invite_id)


# ════════════════════════════════════════════════════════════════════
# Setup timer — covers the pitch / XI / toss stages after acceptance
# ════════════════════════════════════════════════════════════════════

_SETUP_STATUSES = ("traitvote", "lpm_pick", "lpm_traits", "pitch", "showxi", "toss")


def _rearm_setup_timeout(context, invite_id):
    """(Re)start the rolling setup timer. Called on every setup transition so a
    draft that stalls in pitch/XI/toss is abandoned instead of blocking the chat
    forever — the accept path cancels the invite timer but never replaced it."""
    _touch_deadline(_get_draft(context, invite_id), SETUP_TIMEOUT)
    if not getattr(context, "job_queue", None):
        return
    _cancel_setup_timeout(context, invite_id)
    context.job_queue.run_once(
        _on_setup_timeout, SETUP_TIMEOUT,
        name=f"lp_setup_to_{invite_id}", data={"invite_id": invite_id})


def _cancel_setup_timeout(context, invite_id):
    if not getattr(context, "job_queue", None):
        return
    for j in context.job_queue.get_jobs_by_name(f"lp_setup_to_{invite_id}"):
        j.schedule_removal()


async def _on_setup_timeout(context: ContextTypes.DEFAULT_TYPE):
    invite_id = context.job.data["invite_id"]
    draft = _get_draft(context, invite_id)
    if not draft or draft.get("match_launched") \
            or draft.get("status") not in _SETUP_STATUSES:
        return  # launched, cancelled, or already moved on
    draft["status"] = "expired"
    text = (
        "🏏 <b>LETS PLAY</b>\n"
        f"👤 {_m(draft['host'])}  vs  🎯 {_m(draft['guest'])}\n\n"
        "⌛ Match setup timed out — nobody finished the pitch / toss in "
        "time. Start again with /letsplay.")
    try:
        await context.bot.send_message(draft["chat_id"], text, parse_mode="HTML")
    except Exception:
        pass
    _drop_draft(context, invite_id)


# ════════════════════════════════════════════════════════════════════
# Accept / Deny
# ════════════════════════════════════════════════════════════════════

async def letsplay_invite_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """lp_accept_{id} / lp_deny_{id} — only the guest may respond."""
    q = update.callback_query
    try:
        _, action, invite_id = q.data.split("_")
        invite_id = int(invite_id)
    except Exception:
        await q.answer("Invalid action.", show_alert=True)
        return
    draft = _get_draft(context, invite_id)
    if not draft or draft.get("status") != "pending":
        await q.answer("This invitation is no longer active.", show_alert=True)
        return
    if q.from_user.id != draft["guest"]["tg_id"]:
        await q.answer("Only the invited player can respond.", show_alert=True)
        return
    await q.answer()
    _cancel_invite_timeout(context, invite_id)

    if action == "deny":
        draft["status"] = "cancelled"
        await q.edit_message_text(
            f"❌ {_m(draft['guest'])} denied the match request.",
            parse_mode="HTML")
        _drop_draft(context, invite_id)
        return

    if draft.get("lpmulti"):
        # /lpmulti: the guest captains a league team — League → Team first,
        # then the usual pitch → toss → Playing XI (handlers/lpmulti.py).
        draft["status"] = "lpm_pick"
        _rearm_setup_timeout(context, invite_id)
        await q.edit_message_text(
            f"✅ {_m(draft['guest'])} accepted the challenge!",
            parse_mode="HTML")
        from handlers.lpmulti import prompt_league_picker
        await prompt_league_picker(context, draft)
        return

    # Accepted → both captains say whether traits play, then the host picks the
    # pitch. Start the rolling setup timer that guards every stage from here on.
    draft["status"] = "traitvote"
    _rearm_setup_timeout(context, invite_id)
    await q.edit_message_text(
        f"✅ {_m(draft['guest'])} accepted the challenge!",
        parse_mode="HTML")
    if await _prompt_trait_vote(context, draft):
        return
    # Nothing to vote on — straight to the pitch, exactly as before.
    draft["status"] = "pitch"
    await _prompt_pitch(context, draft)


# ════════════════════════════════════════════════════════════════════
# Trait Vote — both captains, before the pitch
#
# The rule lives in services/trait_vote_service.py and is shared with /wpm:
# Yes+Yes plays with traits, No+No without, and a split defers to the weaker
# XI. What is local to /letsplay is where the question sits in the setup — ahead
# of the pitch, so the Playing XI card that follows can already show the answer
# (a card quoting a ⚡ Trait Boost this match will not apply is a card that lies).
# ════════════════════════════════════════════════════════════════════

def _trait_vote_keyboard(invite_id):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("⚡ Yes — with Traits",
                             callback_data=f"lp_traits_{invite_id}_yes"),
        InlineKeyboardButton("🚫 No — without",
                             callback_data=f"lp_traits_{invite_id}_no"),
    ]])


def _draft_side_xi(session, draft, side):
    """One side's Playing XI as engine dicts with traits — for the vote prompt.

    The bot side (/lpbot) already holds its XI in memory with traits inline; a
    human side is read from the roster. Either way this is only used to measure
    the two sides and to decide whether the question is worth asking, so a side
    that cannot be read at all counts as an XI with nothing to declare.
    """
    if side == "guest" and _fixed_guest(draft):
        return list(draft.get("bot_xi") or [])
    try:
        pairs = _get_ordered_roster(session, draft[side]["user_id"])[:11]
        # Only the rating and the traits are read here, and the traits come in
        # one batched query rather than the eleven ``_xi_to_engine`` would make
        # for an XI that is being measured, not played.
        from services.trait_rating_service import roster_traits
        tmap = roster_traits(session, [entry.id for entry, _p in pairs])
        return [{"roster_id": int(entry.id), "name": player.name,
                 "rating": player.rating or 0,
                 "traits": tmap.get(int(entry.id), [])}
                for entry, player in pairs]
    except Exception:
        logger.exception("letsplay trait vote: XI load failed for %s", side)
        return []


async def _prompt_trait_vote(context, draft):
    """Put the traits question to both captains. True when it was asked.

    False means there was nothing to ask — the vote is switched off, this is a
    practice match against the bot, or neither squad has a trait equipped — and
    the caller goes on to the pitch.
    """
    from services import trait_vote_service as tvs
    # An official tournament fixture is not the place to renegotiate the rules:
    # the two captains in front of this fixture would be playing under different
    # ones from the pair who played the last, and the standings would compare
    # results from two different games. Tournament fixtures keep traits on.
    if not tvs.is_enabled() or _fixed_guest(draft) or draft.get("lpt"):
        return False
    session = get_session()
    try:
        host_xi = _draft_side_xi(session, draft, "host")
        guest_xi = _draft_side_xi(session, draft, "guest")
    except Exception:
        logger.exception("letsplay trait vote: setup failed; skipping the vote")
        return False
    finally:
        session.close()
    if not (tvs.has_any_traits(host_xi) or tvs.has_any_traits(guest_xi)):
        return False

    draft["trait_vote"] = {
        "host": None, "guest": None,
        "host_strength": tvs.team_strength(host_xi),
        "guest_strength": tvs.team_strength(guest_xi),
    }
    vote = draft["trait_vote"]
    try:
        sent = await R.send_rich_message(
            context.bot, draft["chat_id"],
            tvs.prompt_blocks(draft["host"]["name"], draft["guest"]["name"],
                              vote["host_strength"], vote["guest_strength"]),
            tvs.prompt_text(_m(draft["host"]), _m(draft["guest"]),
                            vote["host_strength"], vote["guest_strength"]),
            reply_markup=_trait_vote_keyboard(draft["invite_id"]))
    except Exception:
        # The question never reached the chat, so there is nothing to answer.
        # Drop the vote rather than strand the draft on buttons nobody has.
        logger.exception("letsplay trait vote prompt failed; skipping the vote")
        draft.pop("trait_vote", None)
        return False
    if sent and getattr(sent, "message_id", None):
        draft["trait_vote_msg_id"] = sent.message_id
    _arm_trait_vote_timeout(context, draft["invite_id"])
    return True


def _arm_trait_vote_timeout(context, invite_id):
    from services import trait_vote_service as tvs
    if not getattr(context, "job_queue", None):
        return
    _cancel_trait_vote_timeout(context, invite_id)
    context.job_queue.run_once(
        _on_trait_vote_timeout, tvs.vote_timeout(),
        name=f"lp_traitvote_to_{invite_id}", data={"invite_id": invite_id})


def _cancel_trait_vote_timeout(context, invite_id):
    if not getattr(context, "job_queue", None):
        return
    for j in context.job_queue.get_jobs_by_name(f"lp_traitvote_to_{invite_id}"):
        j.schedule_removal()


async def _on_trait_vote_timeout(context: ContextTypes.DEFAULT_TYPE):
    """Settle a vote nobody finished — a missing answer takes the default."""
    invite_id = context.job.data["invite_id"]
    draft = _get_draft(context, invite_id)
    if not draft or draft.get("status") != "traitvote" or not draft.get("trait_vote"):
        return  # already settled, cancelled, or moved on
    try:
        await _settle_trait_vote(context, draft)
    except Exception:
        logger.exception("letsplay trait vote expiry failed for %s", invite_id)


async def _settle_trait_vote(context, draft):
    """Resolve the two answers, show the result, and move on to the pitch."""
    from services import trait_vote_service as tvs
    invite_id = draft["invite_id"]
    vote = draft.pop("trait_vote", None)
    if not vote:
        # Both captains tapped at the same moment and each handler saw a
        # complete vote. The first one here owns the settlement; a second pass
        # would re-resolve it and prompt for the pitch twice.
        return
    result = tvs.resolve(vote.get("host"), vote.get("guest"),
                         vote.get("host_strength"), vote.get("guest_strength"))
    draft["traits_enabled"] = bool(result.enabled)
    _cancel_trait_vote_timeout(context, invite_id)
    text = tvs.result_text(result, _m(draft["host"]), _m(draft["guest"]),
                           vote.get("host"), vote.get("guest"))
    blocks = tvs.result_blocks(result, draft["host"]["name"],
                               draft["guest"]["name"],
                               vote.get("host"), vote.get("guest"))
    msg_id = draft.pop("trait_vote_msg_id", None)
    try:
        if msg_id:
            if not await R.edit_rich_message(context.bot, draft["chat_id"],
                                             msg_id, blocks):
                await context.bot.edit_message_text(
                    text, chat_id=draft["chat_id"], message_id=msg_id,
                    parse_mode="HTML", reply_markup=None)
        else:
            await R.send_rich_message(context.bot, draft["chat_id"], blocks,
                                      text)
    except Exception:
        logger.exception("letsplay trait vote result render failed (non-fatal)")
    draft["status"] = "pitch"
    _rearm_setup_timeout(context, invite_id)
    await _prompt_pitch(context, draft)


async def letsplay_traits_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """lp_traits_{id}_{yes|no} — one answer per captain, kept secret until both
    are in."""
    q = update.callback_query
    try:
        _, _, invite_id, answer = q.data.split("_")
        invite_id = int(invite_id)
    except Exception:
        await q.answer("Invalid action.", show_alert=True)
        return
    draft = _get_draft(context, invite_id)
    vote = (draft or {}).get("trait_vote")
    if not draft or draft.get("status") != "traitvote" or not vote:
        await q.answer("This vote is already settled.", show_alert=True)
        return

    from services import trait_vote_service as tvs
    answer = tvs.normalize_vote(answer)
    if not answer:
        await q.answer("Invalid choice.", show_alert=True)
        return
    if q.from_user.id == draft["host"]["tg_id"]:
        side = "host"
    elif q.from_user.id == draft["guest"]["tg_id"]:
        side = "guest"
    else:
        await q.answer("Only the two captains in this match can vote.", show_alert=True)
        return
    if vote.get(side):
        await q.answer("You have already voted — answers are locked in.", show_alert=True)
        return

    vote[side] = answer
    await q.answer("Locked in. Your answer stays hidden until both are in.")
    _touch_deadline(draft, SETUP_TIMEOUT)
    if vote.get("host") and vote.get("guest"):
        await _settle_trait_vote(context, draft)
        return
    try:
        await R.edit_rich(
            q,
            tvs.prompt_blocks(draft["host"]["name"], draft["guest"]["name"],
                              vote.get("host_strength"),
                              vote.get("guest_strength"),
                              host_voted=bool(vote.get("host")),
                              guest_voted=bool(vote.get("guest"))),
            tvs.prompt_text(_m(draft["host"]), _m(draft["guest"]),
                            vote.get("host_strength"), vote.get("guest_strength"),
                            host_voted=bool(vote.get("host")),
                            guest_voted=bool(vote.get("guest"))),
            reply_markup=_trait_vote_keyboard(invite_id))
    except Exception:
        logger.exception("letsplay trait vote refresh failed (non-fatal)")


# ════════════════════════════════════════════════════════════════════
# Pitch selection (host only)
# ════════════════════════════════════════════════════════════════════

async def _prompt_pitch(context, draft):
    invite_id = draft["invite_id"]
    rows, row = [], []
    for p in PITCH_TYPES:
        row.append(InlineKeyboardButton(
            f"{_PITCH_EMOJI.get(p, '🏏')} {p}",
            callback_data=f"lp_pitch_{invite_id}_{p}"))
        if len(row) == 2:
            rows.append(row); row = []
    if row:
        rows.append(row)
    text = (f"🌱 <b>Pitch Selection</b>\n\n"
            f"{_m(draft['host'])}, choose the pitch for this match:")
    if draft.get("mtest"):
        from services.mtest_rules import pitch_hints
        text += "\n\n" + "\n".join(f"{_PITCH_EMOJI.get(p, '🏏')} <b>{p}</b>: {hint}"
                                   for p, hint in pitch_hints(draft["mtest"]).items())
    sent = await R.send_rich_message(
        context.bot, draft["chat_id"], lpr.pitch_prompt_blocks(draft), text,
        reply_markup=InlineKeyboardMarkup(rows))
    if sent and getattr(sent, "message_id", None):
        draft["pitch_msg_id"] = sent.message_id


async def letsplay_pitch_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """lp_pitch_{id}_{pitch} — only the host picks."""
    q = update.callback_query
    try:
        _, _, invite_id, pitch = q.data.split("_")
        invite_id = int(invite_id)
    except Exception:
        await q.answer("Invalid pitch.", show_alert=True)
        return
    draft = _get_draft(context, invite_id)
    if not draft or draft.get("status") != "pitch":
        await q.answer("This match is no longer in pitch selection.", show_alert=True)
        return
    if q.from_user.id != draft["host"]["tg_id"]:
        await q.answer("Only the host picks the pitch.", show_alert=True)
        return
    if pitch not in PITCH_TYPES:
        await q.answer("Unknown pitch.", show_alert=True)
        return
    previous_pitch = draft.get("pitch_type")
    draft["pitch_type"] = pitch
    # The toss comes BEFORE the Playing XIs, so each captain knows whether they
    # bat or bowl first while they settle their line-up.
    draft["status"] = "toss"
    _rearm_setup_timeout(context, invite_id)
    try:
        await q.answer()
    except TelegramError:
        logger.debug("letsplay pitch acknowledgement failed for invite %s", invite_id, exc_info=True)
    # Keep the pitch buttons usable until the toss buttons have been sent.
    try:
        await _start_toss(context, draft)
    except Exception:
        logger.exception("letsplay toss prompt failed for invite %s", invite_id)
        draft.update(status="pitch", pitch_type=previous_pitch)
        _rearm_setup_timeout(context, invite_id)
        try:
            await context.bot.send_message(
                draft["chat_id"], "The toss prompt couldn't be sent. Tap your pitch again to retry.")
        except TelegramError:
            logger.debug("letsplay pitch retry notice failed for invite %s", invite_id, exc_info=True)
        return
    await R.edit_rich(
        q, lpr.pitch_locked_blocks(pitch),
        f"🌱 Pitch locked: <b>{_PITCH_EMOJI.get(pitch, '🏏')} {pitch}</b>")


# ════════════════════════════════════════════════════════════════════
# Auto Playing-XI + Start Match
#
# /letsplay no longer asks each side to hand-pick an XI: by the time the
# invite is sent both rosters have already been validated as a legal Playing
# XI. Once the toss is decided we simply take each side's confirmed top-11,
# order the batting line-up by batting rating (highest → lowest), show both
# XIs (with who bats first), and offer a single "Start Match" button.
# ════════════════════════════════════════════════════════════════════

def _ordered_xi_for_side(session, user_id):
    """Return that side's Playing XI as (entry, player) pairs in batting order.

    Batting order = the 11 selected players sorted by BATTING rating, highest
    first (ties fall back to overall rating, then name). Returns (pairs, errors):
    ``pairs`` is None when the side no longer fields a legal XI (e.g. a player
    was sold after the invite went out).
    """
    pairs = _get_ordered_roster(session, user_id)
    if len(pairs) < 11:
        return None, [f"Need 11 players, have {len(pairs)}"]
    top11 = pairs[:11]
    ok, errors = validate_xi(top11)
    if not ok:
        return None, errors
    ordered = sorted(
        top11,
        key=lambda ep: (int(ep[1].bat_rating or 0), int(ep[1].rating or 0),
                        str(ep[1].name or "")),
        reverse=True)
    return ordered, []


def _xi_bench_for_side(session, user_id, xi_ids=None):
    """Return ``(xi_pairs, bench_pairs, errors)`` for a side's roster.

    ``xi_pairs`` is 11 (entry, player). When ``xi_ids`` is given (e.g. a set
    edited via /change) the XI is pinned to exactly those roster entries, in the
    given order, so a batting order the user arranged with /change is preserved;
    if any pinned player has since disappeared the XI falls back to the auto
    top-11. ``bench_pairs`` is every other roster entry, kept in roster order.
    On any problem ``xi_pairs`` is None and ``errors`` explains why (mirrors
    ``_ordered_xi_for_side``).

    An un-pinned XI is only auto-sorted by batting rating when the user has
    never arranged a batting order of their own. Once they have (via /setbo,
    /sbo or the Mini App XI screen), their roster order 1-11 IS the line-up and
    is used exactly as saved."""
    full = _get_ordered_roster(session, user_id)
    if len(full) < 11:
        return None, [], [f"Need 11 players, have {len(full)}"]
    xi = None
    pinned = False
    if xi_ids:
        by_id = {int(e.id): (e, p) for e, p in full}
        picked = [by_id[int(i)] for i in xi_ids if int(i) in by_id]
        if len(picked) == 11:
            xi = picked
            pinned = True
    if xi is None:
        xi = full[:11]
    ok, errors = validate_xi(xi)
    if not ok:
        return None, [], errors
    # A pinned XI keeps the exact order it was snapshotted in — that order is the
    # user's chosen batting line-up (set via /change). An auto-built XI is only
    # (re)sorted by batting rating for users who never set their own order.
    if not pinned and not _has_custom_batting_order(session, user_id):
        xi = _sort_batting_order(xi)
    xi_set = {int(e.id) for e, _ in xi}
    bench = [(e, p) for e, p in full if int(e.id) not in xi_set]
    return xi, bench, []


def _bot_or_user_xi(session, draft, side):
    """``(xi, bench, errors)`` for a side, whichever kind of side it is.

    For a human that is ``_xi_bench_for_side``. For the /lpbot opponent the XI is
    built once by ``services.bot_xi_builder`` and then cached on the draft, so
    the card, any re-render and the launch all show the same eleven — rebuilding
    would silently field a different team than the one the user agreed to play.

    The bot's bench is ``None`` rather than ``[]``: it picks exactly eleven out
    of the whole player pool, so it has no bench and no "Bench: none" line
    belongs on its half of the card.
    """
    if not (_fixed_guest(draft) and side == "guest"):
        return _xi_bench_for_side(session, draft[side]["user_id"],
                                  draft.get(f"{side}_xi_roster_ids"))
    if draft.get("lpmulti"):
        # /lpmulti: the league team's XI was built when its captain picked it.
        xi = draft.get("bot_xi") or []
        if len(xi) < 11:
            return None, None, ["The league team couldn't field an XI"]
        return list(xi), list(draft.get("guest_bench") or []), []
    xi = draft.get("bot_xi")
    if not xi:
        from services.bot_xi_builder import build_letsplay_bot_xi
        xi = build_letsplay_bot_xi(session, draft["host"]["user_id"])
        if len(xi) < 11:
            return None, None, ["The bot couldn't field an XI — no player pool"]
        draft["bot_xi"] = xi
    return list(xi), None, []


def _toss_summary(draft):
    """Plain-text 'who won the toss, who bats first' line for the XI card.

    The toss is decided BEFORE the Playing XIs are shown, so the card can tell
    both captains whether they bat or bowl first while they tweak their XI.
    Returns "" if no decision has been recorded (never expected in practice).
    """
    side = draft.get("toss_winner_side")
    decision = draft.get("toss_decision")
    if side not in ("host", "guest") or decision not in ("bat", "bowl"):
        return ""
    winner = draft[side]["name"]
    other = draft["guest" if side == "host" else "host"]["name"]
    batting = winner if decision == "bat" else other
    return (f"🪙 {winner} won the toss and elected to "
            f"{'BAT' if decision == 'bat' else 'BOWL'} — {batting} bats first.")


def _show_xi_text(draft, host_pairs, guest_pairs,
                  host_bench=None, guest_bench=None, session=None):
    """The 'both XIs locked' card shown after the toss, before the match starts.

    Shows each side's Playing XI (batting order) plus its bench, and explains how
    to swap a bench player into the XI with /change before the match starts.

    ``session`` is optional and only used to load equipped traits, so the card
    can print each side's Trait Boost. Both callers have one open; without it
    the card renders exactly as it did before the boost existed.
    """
    pitch = draft.get("pitch_type", "Hard")
    vs_bot = bool(draft.get("vs_bot"))
    team_label = _guest_team_label(draft)
    title = "🤖 <b>LETS PLAY vs BOT — Playing XI</b>" if vs_bot \
        else "🧾 <b>LETS PLAY — Playing XI</b>"
    if team_label:
        title = "🌐 <b>LETS PLAY MULTI — Playing XI</b>"
        guest_header = (f"🏟️ <b>{html.escape(team_label)}</b> "
                        + ("(AI — auto-picked XI)" if vs_bot else
                           f"— {_m(draft['guest'])} (auto-picked XI)"))
    elif vs_bot:
        guest_header = (f"🤖 <b>{html.escape(draft['guest']['name'])}</b> "
                        f"(Bot — auto-picked)")
    else:
        guest_header = f"🎯 <b>{html.escape(draft['guest']['name'])}</b> (Guest)"
    start_line = (f"🔒 When ready, {_m(draft['host'])} taps <b>Start Match</b> "
                  f"to begin!")
    toss_line = _toss_summary(draft)
    # A match the captains voted to play without traits shows none of them: no
    # badges on the cards and no ⚡ Trait Boost in the Team Overall line. The
    # card has to agree with the match it is introducing.
    traits_on = draft.get("traits_enabled", True)
    host_traits = _side_trait_map(session, host_pairs) if traits_on else {}
    guest_traits = _side_trait_map(session, guest_pairs) if traits_on else {}
    from services.trait_vote_service import status_line as _trait_status
    parts = [
        title,
        "━━━━━━━━━━━━━━━━━━━",
        f"🌱 <b>Pitch:</b> {_PITCH_EMOJI.get(pitch, '🏏')} {pitch} • "
        + (draft_format_label(draft)
           if draft.get("ball_format") in ("ODI", "ISPL") or draft.get("mtest")
           else f"{draft_overs(draft)} overs"),
        (f"<b>{html.escape(toss_line)}</b>" if toss_line else ""),
        # Only when the captains actually answered the question — a match that
        # never held a vote reads exactly as it did before the vote existed.
        (_trait_status(traits_on) if "traits_enabled" in draft else ""),
        "<i>Batting order = the one you saved with /sbo (or by rating, high → "
        "low, if you never set one). Tweak it for this match below.</i>",
        "",
        _format_batting_order(
            host_pairs, f"👤 <b>{html.escape(draft['host']['name'])}</b> (Host)",
            bench_pairs=host_bench, trait_map=host_traits),
        "",
        _format_batting_order(guest_pairs, guest_header, bench_pairs=guest_bench,
                              trait_map=guest_traits),
        "",
        "━━━━━━━━━━━━━━━━━━━",
        _stats_fairness_note(host_pairs, guest_pairs, vs_bot=_fixed_guest(draft),
                             host_traits=host_traits, guest_traits=guest_traits,
                             labels=_fairness_labels(draft)),
        "✏️ Reorder your batting with <code>/change &lt;a&gt; &lt;b&gt;</code> "
        "(both 1–11, e.g. <code>/change 3 1</code>), or swap in a bench player "
        "(e.g. <code>/change 2 13</code>).",
        start_line,
    ]
    return "\n".join(p for p in parts if p)


def _xi_rows(pairs, trait_map=None, limit=11):
    """One side's XI as ``(name, rating, role, badge)`` rows for the table.

    Flattened here, while the caller's session is still open: a builder that
    reached back into the ORM would be reading rows the handler has already
    committed and detached, and a renderer is not a place to discover that.
    """
    from services.trait_rating_service import format_player_rating, player_bonus
    rows = []
    for row in (pairs or [])[:limit] if limit else (pairs or []):
        name, rating, category, traits = _row_fields(row, trait_map)
        rows.append((name,
                     format_player_rating(rating, player_bonus(traits)),
                     _ROLE_LABEL.get(category, category or ""),
                     _trait_tag(traits).strip()))
    return rows


# Roles as the table's own column, rather than the emoji the HTML line tacks
# onto a name. A column can be read down; a suffix cannot.
_ROLE_LABEL = {"Wicket Keeper": "🧤 WK", "All-rounder": "⚡ AR",
               "Bowler": "🎯 BOWL", "Batsman": "🏏 BAT"}


def _show_xi_blocks(draft, host_pairs, guest_pairs,
                    host_bench=None, guest_bench=None, session=None):
    """The 'both XIs locked' card as blocks — the twin of :func:`_show_xi_text`.

    Same two line-ups in the same order, the same Team Overall verdict and the
    same /change instructions. The differences are the ones a table buys: each
    rating in its own right-aligned column instead of trailing a name of
    unpredictable width, the role as a column of its own, and the bench as a
    real ``details`` rather than a quoted list standing in for one.
    """
    try:
        vs_bot = bool(draft.get("vs_bot"))
        traits_on = draft.get("traits_enabled", True)
        host_traits = _side_trait_map(session, host_pairs) if traits_on else {}
        guest_traits = _side_trait_map(session, guest_pairs) if traits_on else {}

        trait_status = None
        if "traits_enabled" in draft:
            from services.trait_vote_service import status_line
            trait_status = _strip_html(status_line(traits_on))

        practice = _fixed_guest(draft)
        facts = _fairness_facts(host_pairs, guest_pairs, vs_bot=practice,
                                host_traits=host_traits,
                                guest_traits=guest_traits,
                                labels=_fairness_labels(draft))
        fairness = lpr.fairness_blocks(
            host_label=facts["host_label"], guest_label=facts["guest_label"],
            host_ovr=facts["host_ovr"], guest_ovr=facts["guest_ovr"],
            gap_limit=facts["gap_limit"], vs_bot=practice,
            boost=_strip_html(facts["boost"]), boost_note=facts["boost_note"])

        team_label = _guest_team_label(draft)
        if team_label:
            guest_label = (f"{team_label} (AI — auto-picked XI)" if vs_bot
                           else f"{team_label} — {draft['guest']['name']} "
                                f"(auto-picked XI)")
        elif vs_bot:
            guest_label = f"{draft['guest']['name']} (Bot — auto-picked)"
        else:
            guest_label = f"{draft['guest']['name']} (Guest)"
        start_prompt = ["🔒 When ready, ", lpr.mention(draft["host"]),
                        " taps ", R.bold("Start Match"), " to begin!"]

        return lpr.playing_xi_blocks(
            vs_bot=vs_bot, pitch=draft.get("pitch_type", "Hard"),
            title=("🌐 Lets Play Multi — Playing XI" if team_label else None),
            overs=draft_overs(draft),
            host_label=draft["host"]["name"], guest_label=guest_label,
            host_xi=_xi_rows(host_pairs, host_traits),
            guest_xi=_xi_rows(guest_pairs, guest_traits),
            host_bench=(None if host_bench is None
                        else _xi_rows(host_bench, limit=None)),
            guest_bench=(None if guest_bench is None
                         else _xi_rows(guest_bench, limit=None)),
            trait_status=trait_status, fairness=fairness,
            start_prompt=start_prompt, toss_line=_toss_summary(draft) or None)
    except Exception:
        # A renderer bug costs the rendering, never the card: None sends the
        # HTML, and a captain is waiting on this to tap Start Match.
        logger.exception("letsplay: Playing XI blocks failed to build")
        return None


def _strip_html(text):
    """Plain text from a snippet another service formatted as HTML.

    The trait services hand back ready-made HTML lines (``<b>Trait Boost:</b>
    …``). A rich block carries its own formatting, so the tags come off rather
    than being printed as literal angle brackets; the emphasis they marked is
    not worth re-deriving for one line.
    """
    if not text:
        return None
    return html.unescape(re.sub(r"<[^>]+>", "", str(text))).strip() or None


def _fairness_labels(draft):
    """``(host, guest)`` names for the Team Overall line, or None for default."""
    if (draft or {}).get("lpmulti"):
        team = (draft or {}).get("guest_team") or "League XI"
        return ("You", team) if draft.get("vs_bot") else ("Host", team)
    return None


def _fairness_facts(host_pairs, guest_pairs, vs_bot=False,
                    host_traits=None, guest_traits=None, labels=None):
    """The Team Overall numbers behind the fairness verdict, computed once.

    Both renderings of the Playing-XI card print this verdict, and it is the one
    thing on the card a captain acts on — a gap too wide costs both sides their
    career stats, and the fix is /change before the match starts. Two renderers deriving
    it separately is two cards that can disagree about whether the match counts,
    so they share these numbers and differ only in how they draw them.

    The gap is measured on the printed card ratings (see
    ``player_stats_service.is_stat_farming_mismatch`` — traits are bought with
    gems, so they must never cost a captain their stats). The boost is what
    those traits add to the team about to take the field, which is the other
    question the captain came to this card with.
    """
    from services.player_stats_service import (
        STATS_FAIRNESS_OVR_GAP, team_overall)
    from services.trait_rating_service import counts_for_fairness, format_team_line
    host_card = _side_rating_card(host_pairs, host_traits)
    guest_card = _side_rating_card(guest_pairs, guest_traits)
    host_ovr = team_overall([{"rating": _row_fields(r)[1]} for r in host_pairs[:11]])
    guest_ovr = team_overall([{"rating": _row_fields(r)[1]} for r in guest_pairs[:11]])
    labels = labels or (("You", "Bot") if vs_bot else ("Host", "Guest"))
    boost = format_team_line(labels[0], host_card, labels[1], guest_card)
    # The footnote only earns its line when there is a boost to explain AND the
    # boost is outside the gap — otherwise it is answering a question nobody
    # reading this card has asked.
    boost_note = ("⚡ Trait Boost is what your equipped traits add to the team "
                  "card. It does not change the gap above — traits never cost "
                  "you career stats."
                  if boost and not counts_for_fairness() else None)
    return {"host_ovr": host_ovr, "guest_ovr": guest_ovr,
            "gap": abs(host_ovr - guest_ovr),
            "gap_limit": STATS_FAIRNESS_OVR_GAP,
            "host_label": labels[0], "guest_label": labels[1],
            "vs_bot": bool(vs_bot), "boost": boost, "boost_note": boost_note}


def _stats_fairness_note(host_pairs, guest_pairs, vs_bot=False,
                         host_traits=None, guest_traits=None, labels=None):
    """The fairness verdict as HTML — see :func:`_fairness_facts`."""
    f = _fairness_facts(host_pairs, guest_pairs, vs_bot=vs_bot,
                        host_traits=host_traits, guest_traits=guest_traits,
                        labels=labels)
    boost = f["boost"]
    note = f"<i>{f['boost_note']}</i>" if f["boost_note"] else None
    if vs_bot:
        # Nothing is at stake in a practice match, so the anti stat-farming gap
        # warning is irrelevant — say plainly that this one doesn't count.
        return "\n".join(p for p in (
            f"📊 <b>Team Overall:</b> {html.escape(f['host_label'])} "
            f"<b>{f['host_ovr']}</b> vs {html.escape(f['guest_label'])} "
            f"<b>{f['guest_ovr']}</b>",
            boost,
            "🎯 <b>Practice match — unranked.</b> No career stats, no coins or "
            "gems, no Win/Loss and no streak. Just cricket.",
            "━━━━━━━━━━━━━━━━━━━") if p)
    if f["gap"] >= f["gap_limit"]:
        return "\n".join(p for p in (
            "⚠️ <b>This match WON'T count.</b>",
            f"Team Overall gap is too wide — Host <b>{f['host_ovr']}</b> vs "
            f"Guest <b>{f['guest_ovr']}</b> (<b>{f['gap']}</b> apart, limit "
            f"{f['gap_limit']}). No career stats, no Win/Loss or streak, "
            "and no coins or gems — it keeps things fair. Play on for fun, or "
            "even up the XIs with <code>/change</code>.",
            boost, note,
            "━━━━━━━━━━━━━━━━━━━") if p)
    return "\n".join(p for p in (
        f"📊 <b>Team Overall:</b> Host <b>{f['host_ovr']}</b> vs Guest "
        f"<b>{f['guest_ovr']}</b> — stats will count. ✅",
        boost, note,
        "━━━━━━━━━━━━━━━━━━━") if p)


def _start_match_kb(invite_id):
    return InlineKeyboardMarkup([[InlineKeyboardButton(
        "▶️ Start Match", callback_data=f"lp_startmatch_{invite_id}")]])


async def _prompt_show_xi(context, draft):
    """Auto-order both XIs, snapshot them, and show them with a Start Match button.

    Runs AFTER the toss, so the card can say who bats first.

    The exact roster ids shown here are snapshotted onto the draft so the match
    launches the SAME XI even if someone /swaps afterwards. If either side has
    fallen below a legal XI since the invite, the setup is abandoned.
    """
    invite_id = draft["invite_id"]
    session = get_session()
    text = blocks = host_ids = guest_ids = bad = errs = None
    try:
        host_pairs, host_bench, host_errs = _xi_bench_for_side(
            session, draft["host"]["user_id"])
        guest_pairs, guest_bench, guest_errs = _bot_or_user_xi(
            session, draft, "guest")
        if host_pairs is None or guest_pairs is None:
            bad = draft["host"] if host_pairs is None else draft["guest"]
            errs = host_errs if host_pairs is None else guest_errs
        else:
            # Build the card and snapshot ids WHILE the session is open:
            # commit()/close() below expires + detaches these ORM rows, so
            # reading player.rating/name afterwards would raise
            # DetachedInstanceError and leave the draft stuck until timeout.
            host_ids = [int(e.id) for e, _p in host_pairs]
            guest_ids = (None if _fixed_guest(draft)
                         else [int(e.id) for e, _p in guest_pairs])
            text = _show_xi_text(draft, host_pairs, guest_pairs,
                                 host_bench=host_bench, guest_bench=guest_bench,
                                 session=session)
            blocks = _show_xi_blocks(draft, host_pairs, guest_pairs,
                                     host_bench=host_bench,
                                     guest_bench=guest_bench, session=session)
        session.commit()
    except Exception:
        logger.exception("letsplay: failed to build auto XIs")
        await context.bot.send_message(
            draft["chat_id"], "⚠️ Couldn't read a roster. Try /letsplay again.")
        draft["status"] = "failed"
        _cancel_setup_timeout(context, invite_id)
        _drop_draft(context, invite_id)
        return
    finally:
        session.close()

    if bad is not None:
        await context.bot.send_message(
            draft["chat_id"],
            f"❌ <b>{html.escape(bad['name'])}'s Playing XI is not valid:</b>\n"
            + "\n".join(f"• {e}" for e in errs)
            + "\n\nFix it with /autobuild or /swap, then try /letsplay again.",
            parse_mode="HTML")
        draft["status"] = "failed"
        _cancel_setup_timeout(context, invite_id)
        _drop_draft(context, invite_id)
        return

    # Snapshot the exact XIs (in batting order) so a later /swap can't change
    # what actually launches.
    draft["host_xi_roster_ids"] = host_ids
    draft["guest_xi_roster_ids"] = guest_ids

    kb = _start_match_kb(invite_id)
    sent = await R.send_rich_message(context.bot, draft["chat_id"], blocks,
                                     text, reply_markup=kb)
    if sent and getattr(sent, "message_id", None):
        draft["showxi_msg_id"] = sent.message_id


# ════════════════════════════════════════════════════════════════════
# /change — swap a bench player into the XI before the match starts (Lets Play)
#
# Two modes, chosen by the second number:
#   • Reorder batting  — both numbers are XI slots (1-11): the two batting
#     positions are swapped, letting a user set their own batting order.
#   • Bring in a sub    — `out` is an XI slot (1-11), `in` is a bench number
#     (12+): the bench player takes the dropped slot's place in the order.
# Only usable while the "Playing XI" card is showing (status == "showxi"), which
# is after the toss and before the match starts. The XI starts auto-ordered by batting rating, but once a user
# reorders it the chosen order is preserved (snapshotted onto the draft) and used
# when the match launches.
# ════════════════════════════════════════════════════════════════════

def _letsplay_draft_in_chat(context, chat_id, statuses=None):
    """Return the pending Lets Play draft dict for ``chat_id`` (optionally
    filtered by status), or None."""
    for k, v in list(context.bot_data.items()):
        if (isinstance(k, str) and k.startswith("lp_")
                and isinstance(v, dict) and v.get("chat_id") == chat_id):
            if statuses is not None and v.get("status") not in statuses:
                continue
            if _draft_is_stale(v):
                _reap_draft(context, v.get("invite_id", k[3:]))
                continue
            return v
    return None


async def _notify_change_applied(context, draft):
    """Lightweight fallback when the XI card can't be refreshed after a /change.

    The swap is already committed to the draft snapshot by the time we get here,
    so if the full card fails to rebuild we still tell both players the lineup
    changed rather than leaving them staring at a stale card."""
    try:
        await context.bot.send_message(
            draft["chat_id"],
            "✅ Playing XI updated. (Couldn't refresh the XI card — your new "
            "lineup is saved and will be used when the match starts.)")
    except Exception:
        logger.debug("letsplay /change fallback notice failed", exc_info=True)


async def _rerender_show_xi(context, draft):
    """Rebuild and edit the 'Playing XI' card in place from the current snapshots.

    On any failure (rebuild raised, produced no text, or the message could not be
    sent) a lightweight notice is posted so the players know the XI did change."""
    session = get_session()
    text = blocks = None
    try:
        host_xi, host_bench, _h = _xi_bench_for_side(
            session, draft["host"]["user_id"], draft.get("host_xi_roster_ids"))
        guest_xi, guest_bench, _g = _bot_or_user_xi(session, draft, "guest")
        if host_xi is not None and guest_xi is not None:
            text = _show_xi_text(draft, host_xi, guest_xi,
                                 host_bench=host_bench, guest_bench=guest_bench,
                                 session=session)
            blocks = _show_xi_blocks(draft, host_xi, guest_xi,
                                     host_bench=host_bench,
                                     guest_bench=guest_bench, session=session)
        session.commit()
    except Exception:
        logger.exception("letsplay: re-render show XI failed")
        await _notify_change_applied(context, draft)
        return
    finally:
        session.close()
    if not text:
        await _notify_change_applied(context, draft)
        return
    kb = _start_match_kb(draft["invite_id"])
    mid = draft.get("showxi_msg_id")
    if mid:
        try:
            if await R.edit_rich_message(context.bot, draft["chat_id"], mid,
                                         blocks, reply_markup=kb):
                return
            await context.bot.edit_message_text(
                text, chat_id=draft["chat_id"], message_id=mid,
                parse_mode="HTML", reply_markup=kb,
                disable_web_page_preview=True)
            return
        except Exception:
            logger.debug("letsplay /change in-place edit failed", exc_info=True)
    try:
        sent = await R.send_rich_message(context.bot, draft["chat_id"], blocks,
                                         text, reply_markup=kb)
    except Exception:
        logger.exception("letsplay: re-render show XI send failed")
        await _notify_change_applied(context, draft)
        return
    if sent and getattr(sent, "message_id", None):
        draft["showxi_msg_id"] = sent.message_id


async def _reply_usage(msg, problem, usage_html):
    """Say what was wrong with a ``/change``, then how to write it."""
    return await R.reply_rich(msg, lpr.change_usage_blocks(problem),
                              f"❌ {problem}\n{usage_html}")


async def letsplay_change_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """`/change <out> <in>` for a pending Lets Play. Returns True when the command
    targeted a Lets Play draft (so the caller should not fall through to the
    Challenge-League /change), False otherwise."""
    msg = update.effective_message
    chat = update.effective_chat
    tg = update.effective_user
    if msg is None or chat is None or tg is None:
        return False
    draft = _letsplay_draft_in_chat(context, chat.id,
                                    statuses=("pitch", "showxi", "toss"))
    if not draft:
        return False

    side = None
    if draft["host"]["tg_id"] == tg.id:
        side = "host"
    elif draft["guest"]["tg_id"] == tg.id:
        side = "guest"
    if side is None:
        await msg.reply_text("❌ Only the two players in this Lets Play can use /change.")
        return True
    if draft.get("status") != "showxi":
        await msg.reply_text(
            "❌ You can only change your XI once the toss is done and both "
            "Playing XIs are shown, before the match starts.")
        return True

    if side == "guest" and _fixed_guest(draft):
        await msg.reply_text(
            "❌ Your league team's XI is auto-picked (best available) — it "
            "can't be changed. Only the host's roster XI can use /change.")
        return True

    xi_key = "host_xi_roster_ids" if side == "host" else "guest_xi_roster_ids"
    args = (context.args if getattr(context, "args", None) is not None
            else (msg.text or "").split()[1:])
    nums = [a for a in args if str(a).lstrip("-").isdigit()]

    usage = ("Usage: <code>/change &lt;a&gt; &lt;b&gt;</code>\n"
             "• Reorder batting: both 1–11 — swaps those two slots. "
             "e.g. <code>/change 3 1</code>\n"
             "• Bring in a sub: XI slot (1–11) for a bench player (12+). "
             "e.g. <code>/change 2 13</code>")

    session = get_session()
    try:
        xi, bench, errs = _xi_bench_for_side(
            session, draft[side]["user_id"], draft.get(xi_key))
        if xi is None:
            await msg.reply_text(
                "❌ Your roster no longer forms a legal Playing XI:\n"
                + "\n".join(f"• {e}" for e in errs)
                + "\n\nFix it with /autobuild or /swap, then try /letsplay again.",
                parse_mode="HTML")
            return True

        by_id = {int(e.id): (e, p) for e, p in xi}
        by_id.update({int(e.id): (e, p) for e, p in bench})
        xi_ids_order = [int(e.id) for e, _ in xi]
        # Keep the snapshot in sync with what we just rendered/validated.
        draft[xi_key] = list(xi_ids_order)
        bench_number = {12 + i: int(e.id) for i, (e, _p) in enumerate(bench)}

        if len(nums) != 2:
            await _reply_usage(msg, "Give two numbers.", usage)
            return True
        out_no, in_no = int(nums[0]), int(nums[1])
        if not (1 <= out_no <= 11):
            await _reply_usage(
                msg,
                f"The first number must be an XI slot (1–11), not {out_no}.",
                usage)
            return True

        new_ids = list(xi_ids_order)
        if 1 <= in_no <= 11:
            # Reorder the batting line-up: swap the two XI slots.
            if in_no == out_no:
                await _reply_usage(
                    msg,
                    "Those are the same slot — pick two different XI slots to "
                    "reorder, or a bench player (12+) to swap in.", usage)
                return True
            new_ids[out_no - 1], new_ids[in_no - 1] = (
                new_ids[in_no - 1], new_ids[out_no - 1])
        elif in_no in bench_number:
            # Bring a bench player into the dropped slot's batting position.
            new_ids[out_no - 1] = bench_number[in_no]
        else:
            if not bench:
                await _reply_usage(
                    msg,
                    "The second number must be another XI slot (1–11) to "
                    "reorder your batting. You have no bench players to swap "
                    "in — your roster is exactly 11.", usage)
            else:
                await _reply_usage(
                    msg,
                    f"The second number must be an XI slot (1–11) to reorder, "
                    f"or a bench player (12–{11 + len(bench)}) to swap in — "
                    f"not {in_no}.", usage)
            return True

        new_pairs = [by_id[i] for i in new_ids if i in by_id]
        ok, verr = validate_xi(new_pairs)
        if not ok:
            await msg.reply_text(
                "❌ That change makes an illegal Playing XI:\n"
                + "\n".join(f"• {e}" for e in verr) + "\nNo change made.",
                parse_mode="HTML")
            return True

        # Store the XI in the exact order the user arranged — this is now their
        # batting line-up and is preserved through re-renders and at launch.
        draft[xi_key] = new_ids
        session.commit()
    except Exception:
        logger.exception("letsplay /change failed")
        await msg.reply_text("⚠️ Couldn't change your XI. Try again.")
        return True
    finally:
        session.close()

    _rearm_setup_timeout(context, draft["invite_id"])
    await _rerender_show_xi(context, draft)
    try:
        await msg.delete()
    except Exception:
        pass
    return True


async def change_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Dispatch /change to the Lets Play handler first, then fall back to the
    Challenge-League handler. A chat can't host both a Lets Play draft and a
    Challenge draft at once, so at most one of them acts."""
    handled = await letsplay_change_handler(update, context)
    if handled:
        return
    from handlers.challenge import challenge_change_handler
    await challenge_change_handler(update, context)


async def letsplay_startmatch_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """lp_startmatch_{id} — the HOST starts the match once the XIs are shown.

    The toss has already been decided (it now comes BEFORE the Playing XIs), so
    this launches the match with the stored ``toss_decision`` /
    ``toss_winner_side``.
    """
    q = update.callback_query
    try:
        _, _, invite_id = q.data.split("_")
        invite_id = int(invite_id)
    except Exception:
        await q.answer("Invalid action.", show_alert=True)
        return
    draft = _get_draft(context, invite_id)
    if not draft or draft.get("status") != "showxi":
        await q.answer("This match is no longer waiting to start.", show_alert=True)
        return
    decision = draft.get("toss_decision")
    winner_side = draft.get("toss_winner_side")
    if decision not in ("bat", "bowl") or winner_side not in ("host", "guest"):
        await q.answer("The toss hasn't been decided yet.", show_alert=True)
        return
    if draft.get("match_launched"):
        await q.answer("Match already started — play on the board below 👇")
        return
    if q.from_user.id != draft["host"]["tg_id"]:
        await q.answer("Only the host starts the match.", show_alert=True)
        return
    # Flip synchronously (no await before this) so a racing double-tap can't
    # launch two matches.
    draft["match_launched"] = True
    _cancel_setup_timeout(context, invite_id)
    await q.answer()
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except Exception:
        logger.debug("letsplay: clearing start-match button failed", exc_info=True)
    try:
        await _launch_match(context, draft, decision, winner_side)
    except Exception:
        logger.exception("letsplay launch failed for invite %s", invite_id)
        # The Match row committed, so the match itself is real — only the board
        # is missing. Re-send the outstanding prompt instead of throwing the
        # match away.
        mid = draft.get("match_id")
        if mid:
            from handlers.cipl_play import cipl_resume, _cancel_orphan_match_row
            if await cipl_resume(context, mid):
                return
            # cipl_resume returns False exactly when no state was saved — there
            # is nothing for /rcl to resume, and the committed row would hold the
            # per-chat and per-player active-match gates shut against every
            # future /letsplay in this chat. Cancel it (the /cipl path does the
            # same) so the players can simply start again.
            await asyncio.to_thread(_cancel_orphan_match_row, mid)
            # The tournament fixture this launch claimed is now attached to a
            # cancelled match, so hand it back — otherwise that pairing could
            # never be played again.
            await asyncio.to_thread(_release_lpt_fixture, draft)
            await context.bot.send_message(
                draft["chat_id"],
                "⚠️ The match didn't start — nothing was lost. "
                "Run /letsplay again.")
            return
        # Nothing playable came out of this, so hand the Start Match button
        # back rather than leaving a draft that answers "already started"
        # forever.
        draft["match_launched"] = False
        _rearm_setup_timeout(context, invite_id)
        try:
            await context.bot.send_message(
                draft["chat_id"],
                f"⚠️ The match didn't start — nothing was lost.\n"
                f"{_m(draft['host'])}, tap Start Match again:",
                parse_mode="HTML",
                reply_markup=_start_match_kb(invite_id))
        except Exception:
            logger.exception("letsplay start-match re-prompt after failed launch "
                             "failed for invite %s", invite_id)


# ════════════════════════════════════════════════════════════════════
# Toss (guest calls, winner elects bat/bowl) — same coin animation as /cipl
# ════════════════════════════════════════════════════════════════════

async def _reveal_rich(q, blocks, text, reply_markup=None):
    """A rich edit ``reveal_toss_result`` can actually retry.

    That retry loop reads *exceptions* — an edit that raises is tried again, and
    one that returns is done. ``edit_rich`` reports a refusal with False and
    swallows the exception, so handing it over directly would count the very
    first attempt a success and leave the toss frozen on a mid-flip frame with
    no Bat/Bowl buttons. Raising here keeps the retry meaning what it says.
    """
    if not await R.edit_rich(q, blocks, text, reply_markup=reply_markup):
        raise TelegramError("the toss reveal was refused")


async def _start_toss(context, draft):
    caller = draft["host"] if draft.get("vs_bot") else draft["guest"]
    text = (f"🪙 <b>Toss Time!</b>\n\n"
            f"{_m(caller)}, call the toss:")
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("⬆️ Heads", callback_data=f"lp_coin_heads_{draft['invite_id']}"),
        InlineKeyboardButton("⬇️ Tails", callback_data=f"lp_coin_tails_{draft['invite_id']}"),
    ]])
    blocks = lpr.toss_call_blocks(caller, vs_bot=bool(draft.get("vs_bot")))
    if draft.get("ball_format") in ("ODI", "ISPL") or draft.get("mtest"):
        label = draft_format_label(draft)
        text += "\n" + label
        if blocks:
            blocks.append(R.paragraph(label))
    sent = await R.send_rich_message(
        context.bot, draft["chat_id"], blocks, text, reply_markup=kb)
    if not sent or not getattr(sent, "message_id", None):
        raise TelegramError("The toss prompt returned no message ID.")
    draft["toss_msg_id"] = sent.message_id


async def letsplay_coin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """lp_coin_{heads|tails}_{id} — the guest calls the toss."""
    q = update.callback_query
    try:
        _, _, call, invite_id = q.data.split("_")
        invite_id = int(invite_id)
    except Exception:
        await q.answer("Invalid call.", show_alert=True)
        return
    draft = _get_draft(context, invite_id)
    if not draft or draft.get("status") != "toss":
        await q.answer("This toss is no longer active.", show_alert=True)
        return
    if call not in ("heads", "tails"):
        await q.answer("Invalid call.", show_alert=True)
        return
    if draft.get("toss_winner_side") or draft.get("coin_flipping"):
        await q.answer("Toss already in progress.", show_alert=True)
        return
    # The guest calls the toss — vs the bot the guest IS the bot, so the human
    # host calls it instead.
    vs_bot = bool(draft.get("vs_bot"))
    caller_side = "host" if vs_bot else "guest"
    if q.from_user.id != draft[caller_side]["tg_id"]:
        await q.answer(
            "Only you can call this toss!" if vs_bot
            else "Only the guest calls the toss!", show_alert=True)
        return
    # Lock synchronously BEFORE the async coin animation so a racing double-tap
    # can't spawn a second election keyboard for the wrong side.
    draft["coin_flipping"] = True
    # Rearm the setup timer up front: the flip/reveal can sleep on Telegram
    # flood control, and we must not let _on_setup_timeout drop this draft out
    # from under the callback while it's waiting and then reveal buttons for an
    # invite that no longer exists.
    _rearm_setup_timeout(context, invite_id)
    try:
        await q.answer()
        from services.match_broadcast import run_coin_toss, reveal_toss_result
        coin, won = await run_coin_toss(
            lambda t: q.edit_message_text(t, parse_mode="HTML"), call)
    except Exception:
        # The flip never produced a result — release the lock so the guest can
        # call again instead of being stuck behind "Toss already in progress."
        draft["coin_flipping"] = False
        _rearm_setup_timeout(context, invite_id)
        logger.exception("letsplay coin flip failed for invite %s", invite_id)
        await q.answer("Toss failed — call it again.", show_alert=True)
        return
    # ``won`` is from the CALLER's point of view, and the caller is the guest in
    # a normal match but the host vs the bot.
    other_side = "guest" if caller_side == "host" else "host"
    winner_side = caller_side if won else other_side
    winner = draft[winner_side]
    caller_label = "you" if vs_bot else "guest"

    # Vs the bot, a bot toss win is settled right here: it elects bat or bowl at
    # random and the Playing XIs follow, so no stale keyboard is left in the chat.
    if vs_bot and winner_side == "guest":
        from services.bot_captain import elect_toss_decision
        decision = elect_toss_decision()
        bot_won_html = (
            f"🪙 The coin lands on <b>{coin.upper()}</b> — you called "
            f"<b>{call.upper()}</b>.\n\n"
            f"🤖 <b>Bot</b> won the toss and elected to "
            f"<b>{'BAT' if decision == 'bat' else 'BOWL'}</b> first.\n\n"
            f"Playing XIs below 👇")
        revealed = await reveal_toss_result(lambda: _reveal_rich(
            q, (lpr.toss_result_blocks(coin, call, "you", winner) or [])
               + (lpr.toss_elected_blocks(winner, decision, bot_won=True) or []),
            bot_won_html))
        if revealed:
            draft["toss_winner_side"] = winner_side
            await _after_toss_decided(context, draft, decision)
            return
    else:
        # The reveal is the critical edit: if it fails the toss is left frozen on
        # a mid-flip frame. Retry it, and only mark the winner once it actually
        # lands — otherwise release the lock so the caller can try again.
        elect_kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("🏏 Bat First",
                                 callback_data=f"lp_toss_bat_{invite_id}_{winner_side}"),
            InlineKeyboardButton("🎳 Bowl First",
                                 callback_data=f"lp_toss_bowl_{invite_id}_{winner_side}"),
        ]])
        elect_html = (
            f"🪙 The coin lands on <b>{coin.upper()}</b> — {caller_label} called "
            f"<b>{call.upper()}</b>.\n\n"
            f"🏆 {_m(winner)} won the toss. Choose:")
        revealed = await reveal_toss_result(lambda: _reveal_rich(
            q, lpr.toss_result_blocks(coin, call, caller_label, winner),
            elect_html, reply_markup=elect_kb))
    if not revealed:
        # The animation edits already stripped the Heads/Tails keyboard, so a
        # bare alert would leave the guest with no button to retry. Clear the
        # lock and re-post the toss-call prompt so the toss can actually resume.
        draft["coin_flipping"] = False
        _rearm_setup_timeout(context, invite_id)
        logger.warning("letsplay toss reveal failed for invite %s — reprompting",
                       invite_id)
        await q.answer("Toss hiccup — call it again below.", show_alert=True)
        await _start_toss(context, draft)
        return
    draft["toss_winner_side"] = winner_side
    _rearm_setup_timeout(context, invite_id)


async def letsplay_toss_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """lp_toss_{bat|bowl}_{id}_{winner_side} — winner elects, XIs are shown."""
    q = update.callback_query
    try:
        _, _, decision, invite_id, winner_side = q.data.split("_")
        invite_id = int(invite_id)
    except Exception:
        await q.answer("Invalid decision.", show_alert=True)
        return
    draft = _get_draft(context, invite_id)
    if not draft or draft.get("status") != "toss":
        await q.answer("This toss is no longer active.", show_alert=True)
        return
    if decision not in ("bat", "bowl") or winner_side not in ("host", "guest"):
        await q.answer("Invalid decision.", show_alert=True)
        return
    # Trust only the toss winner actually recorded after the coin animation — a
    # stale keyboard (e.g. from a racing double-tap) carries the wrong side and
    # must not be allowed to launch the match.
    if winner_side != draft.get("toss_winner_side"):
        await q.answer("That toss result is stale. Use the latest buttons.",
                       show_alert=True)
        return
    if draft.get("match_launched"):
        await q.answer("Match already started — play on the board below 👇")
        return
    if q.from_user.id != draft[winner_side]["tg_id"]:
        await q.answer("Toss winner only.", show_alert=True)
        return

    if draft.get("toss_decision"):
        await q.answer("Toss already decided — see the Playing XIs below 👇")
        return

    await q.answer()
    winner = draft[winner_side]
    # Cosmetic: the toss-result edit must never be able to stop the setup from
    # moving on to the Playing XIs.
    try:
        await _reveal_rich(
            q, lpr.toss_elected_blocks(winner, decision),
            f"✅ {_m(winner)} elected to "
            f"<b>{'BAT' if decision == 'bat' else 'BOWL'}</b> first.\n\n"
            f"Playing XIs below 👇")
    except Exception:
        logger.warning("letsplay toss result edit failed for invite %s — "
                       "showing the XIs anyway", invite_id, exc_info=True)
    await _after_toss_decided(context, draft, decision)


async def _after_toss_decided(context, draft, decision):
    """Record the toss decision and move on to the Playing XI card.

    The toss now comes BEFORE the XIs, so the match is launched later from the
    card's Start Match button (:func:`letsplay_startmatch_callback`).
    """
    draft["toss_decision"] = decision
    draft["status"] = "showxi"
    _rearm_setup_timeout(context, draft["invite_id"])
    await _prompt_show_xi(context, draft)


async def _abandon_launch(context, draft, message):
    """Retire a draft whose launch can't go ahead, then say why.

    Every "…match cancelled" exit from :func:`_launch_match` has to come through
    here. By the time the launch runs, ``letsplay_toss_callback`` has already set
    ``match_launched`` and cancelled the setup timeout — so a draft left behind is
    permanently wedged: ``_draft_is_stale`` refuses to reap a launched draft, the
    toss buttons answer "Match already started", and ``_active_letsplay_in_chat``
    counts the ``toss`` draft as live, blocking every later /letsplay and /lptour
    in that chat until the process restarts.

    The draft is dropped *before* the message goes out, because sending it can
    fail too, and a failed notification must not be what wedges the chat.
    """
    _drop_draft(context, draft.get("invite_id"))
    try:
        await context.bot.send_message(draft["chat_id"], message,
                                      parse_mode="HTML")
    except Exception:
        logger.exception("letsplay: announcing an abandoned launch failed for "
                         "invite %s", draft.get("invite_id"))


def _release_lpt_fixture(draft):
    """Blocking: hand back the tournament fixture a failed launch reserved.

    Mirrors ``handlers.cipl_play._release_launch_reservations``. No-ops for a
    friendly match, and for a fixture that is no longer ``live``.
    """
    fixture_id = (draft or {}).pop("lpt_reserved_fixture_id", None)
    if not fixture_id:
        return
    session = get_session()
    try:
        from services import league_schedule_service
        league_schedule_service.release_fixture(session, fixture_id, match_id=(draft or {}).get("match_id"))
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("releasing Lets Play tournament fixture %s failed",
                         fixture_id)
    finally:
        session.close()


# ════════════════════════════════════════════════════════════════════
# Launch — build the shared cipl_approach state and hand off to cipl_play
# ════════════════════════════════════════════════════════════════════

async def _launch_match(context, draft, decision, winner_side):
    from engine.realism import odi
    from services import odi_approach
    is_odi = draft.get("ball_format") == "ODI"
    if is_odi and not draft.get("odi_settings"):
        # A draft that carries the label but not the tuning (an older draft,
        # or a tournament resolved before the settings were minted).
        from engine.realism import odi as _odi
        try:
            draft["odi_settings"] = _odi.new_settings()
        except _odi.ODIUnavailable as exc:
            await _abandon_launch(context, draft, str(exc))
            return
    if is_odi:
        if not odi.enabled():
            await _abandon_launch(context, draft, "ODI Approach is currently unavailable.")
            return
        try:
            odi.validate_reference(odi.settings(draft))
        except odi.ODIUnavailable as exc:
            await _abandon_launch(context, draft, str(exc))
            return
    host_info, guest_info = draft["host"], draft["guest"]
    winner = host_info if winner_side == "host" else guest_info
    loser = guest_info if winner_side == "host" else host_info
    if decision == "bat":
        bat_info, bowl_info = winner, loser
    else:
        bowl_info, bat_info = winner, loser

    session = get_session()
    try:
        host = session.get(User, host_info["user_id"])
        guest = session.get(User, guest_info["user_id"])
        if not host or not guest:
            await _abandon_launch(context, draft,
                                  "⚠️ A player no longer exists — match cancelled.")
            return

        # Access may have changed since the invitation or XI confirmation.
        # Check both captains here too: a bot election or an unrestricted host
        # must not launch a saved friendly for a now-restricted opponent.
        from services import tournament_only_service
        official = bool((draft.get("lpt") or {}).get("tournament_id"))
        if not official and any(tournament_only_service.is_restricted(
                user, session=session) for user in (host, guest)):
            invite_id = draft.get("invite_id")
            _drop_draft(context, invite_id)
            _cancel_invite_timeout(context, invite_id)
            _cancel_setup_timeout(context, invite_id)
            _cancel_trait_vote_timeout(context, invite_id)
            draft["status"] = "cancelled"
            draft["match_launched"] = False
            await _abandon_launch(
                context, draft,
                "🔒 Match cancelled: a player has tournament-only access.\n"
                "Play official tournament fixtures with /lptour or your "
                "league's tournament command.")
            return

        # Launch the EXACT XI each side confirmed (snapshot of roster ids taken
        # at confirm time), not whatever the live roster order is now. Fall back
        # to the current order only if a snapshot is somehow missing.
        vs_bot = bool(draft.get("vs_bot"))
        lpmulti = bool(draft.get("lpmulti"))
        fixed_guest = _fixed_guest(draft)
        host_ids = draft.get("host_xi_roster_ids")
        host_pairs = (_pairs_from_roster_ids(session, host.id, host_ids)
                      if host_ids else _get_ordered_roster(session, host.id))
        # Final validation — a snapshot player may have been sold mid-setup,
        # leaving fewer than 11 or an illegal composition. The bot's XI is built
        # in memory from the master player pool, so there is nothing to re-read
        # and nothing that can have changed underneath it.
        to_check = [(host_pairs, host_info)]
        guest_pairs = None
        if not fixed_guest:
            guest_ids = draft.get("guest_xi_roster_ids")
            guest_pairs = (_pairs_from_roster_ids(session, guest.id, guest_ids)
                           if guest_ids else _get_ordered_roster(session, guest.id))
            to_check.append((guest_pairs, guest_info))
        for pairs, info in to_check:
            ok, _err = validate_xi(pairs)
            if not ok:
                await _abandon_launch(
                    context, draft,
                    f"⚠️ {html.escape(info['name'])}'s XI became invalid — "
                    "match cancelled.")
                return

        # The pre-toss Trait Vote. Absent (the vote was skipped, or switched
        # off) means traits play — what /letsplay always did.
        from services import trait_vote_service as tvs
        traits_on = draft.get("traits_enabled", True)
        host_xi_pairs = host_pairs[:11]
        host_xi = _xi_to_engine(session, host_xi_pairs, with_traits=traits_on)
        # Everyone outside the XI is the Impact Player substitute pool, read off
        # the live roster rather than sliced out of host_pairs — that list is the
        # confirmed XI snapshot and holds exactly eleven. The /lpbot opponent
        # gets none: its XI is built in memory with exactly 11.
        host_bench = _xi_to_engine(
            session, _bench_pairs_for_launch(session, host.id, host_xi_pairs),
            with_traits=traits_on)
        if fixed_guest:
            guest_xi = list(draft.get("bot_xi") or [])
            if len(guest_xi) < 11:
                await _abandon_launch(
                    context, draft,
                    ("⚠️ The league team couldn't field an XI — match cancelled."
                     if lpmulti else
                     "⚠️ The bot couldn't field an XI — match cancelled."))
                return
            # A /lpmulti league team brings the rest of its squad as the Impact
            # Player bench; the /lpbot XI is exactly eleven.
            guest_bench = list(draft.get("guest_bench") or []) if lpmulti else []
            if not traits_on:
                # The /lpbot XI is built in memory with its traits inline, so it
                # is stripped rather than re-queried.
                guest_xi = tvs.strip_traits(guest_xi)
                guest_bench = tvs.strip_traits(guest_bench)
            elif lpmulti and "traits_enabled" in draft:
                # Traits: Yes — the league team's level follows the host's final
                # XI, which /change may have altered since the choice was made.
                from handlers.lpmulti import apply_league_traits, host_max_trait_level
                level = host_max_trait_level(host_xi)
                guest_xi = apply_league_traits(guest_xi, level)
                guest_bench = apply_league_traits(guest_bench, level)
        else:
            guest_xi_pairs = guest_pairs[:11]
            guest_xi = _xi_to_engine(session, guest_xi_pairs,
                                     with_traits=traits_on)
            guest_bench = _xi_to_engine(
                session,
                _bench_pairs_for_launch(session, guest.id, guest_xi_pairs),
                with_traits=traits_on)
        if is_odi:
            _odi_overs = draft_overs(draft)
            if not (odi_approach.valid_xi(host_xi, _odi_overs)
                    and odi_approach.valid_xi(guest_xi, _odi_overs)):
                await _abandon_launch(
                    context, draft,
                    f"Each ODI XI needs {_odi_overs} overs of legal bowling capacity.")
                return
        session.commit()

        bat_is_host = (bat_info["user_id"] == host_info["user_id"])
        bat_xi = host_xi if bat_is_host else guest_xi
        bowl_xi = guest_xi if bat_is_host else host_xi
        bat_bench = host_bench if bat_is_host else guest_bench
        bowl_bench = guest_bench if bat_is_host else host_bench
        bat_team_name = bat_info["name"]
        bowl_team_name = bowl_info["name"]
        if lpmulti and draft.get("guest_team"):
            # The guest side takes the field as its league franchise.
            if bat_is_host:
                bowl_team_name = draft["guest_team"]
            else:
                bat_team_name = draft["guest_team"]

        # ── Lets Play Tournament fixture ──
        # Re-check eligibility at launch (the tournament may have been paused, or
        # the pairing's fixture taken by another chat, while these two were
        # picking a pitch) and claim the fixture in the same transaction as the
        # Match row, so the reservation and the match can never diverge.
        lpt = draft.get("lpt") or None
        tournament_id = None
        season_number = None
        if lpt and not fixed_guest:
            from services import lp_tournament_service as _lpt
            tour = _lpt.get_tournament(session, lpt["tournament_id"])
            try:
                if tour is None:
                    raise _lpt.LPTError("That tournament no longer exists.")
                host_team, guest_team = _lpt.check_pair(
                    session, tour, host_info["tg_id"], guest_info["tg_id"])
                fixture_id = _lpt.reserve_pair_fixture(
                    session, tour, host_team.id, guest_team.id)
            except _lpt.LPTError as exc:
                session.rollback()
                await _abandon_launch(
                    context, draft,
                    f"⚠️ Tournament match cancelled — {html.escape(str(exc))}\n"
                    "Nothing was recorded — start it again when it's playable.")
                return
            tournament_id = tour.id
            season_number = tour.season_number
            from services import concussion_substitute as medical
            draft["mid_match_injury_chance"] = medical.chance_for(tour)
            draft["lpt_reserved_fixture_id"] = fixture_id
            draft["lpt_team_ids"] = {host.id: host_team.id, guest.id: guest_team.id}
            if fixture_id:
                from models import TournamentMatch
                from services.tournament_match_settings import apply_to_draft
                apply_to_draft(session, session.get(TournamentMatch, fixture_id), draft)

        settings = random_match_settings()
        if draft.get("lpt_reserved_fixture_id"):
            # A tournament fixture is played at its own ground (home stadium /
            # the tournament's list) — the Conditions Engine plays it too.
            try:
                from models import TournamentMatch as _TM
                from services.tournament_stadiums import kickoff_stadium
                _ground = kickoff_stadium(
                    session, session.get(_TM, int(draft["lpt_reserved_fixture_id"])))
                if _ground:
                    settings["stadium"] = _ground
            except Exception:
                logger.exception("Could not read the fixture's stadium")
        pitch_type = draft.get("pitch_type") or settings["pitch_type"]
        match = Match(
            user1_id=host.id, user2_id=guest.id, status="active",
            match_type=TYPE_MTEST if draft.get("mtest") else TYPE_LETSPLAY,
            overs=draft_overs(draft),
            **({"ball_format": "ODI"} if is_odi else {}),
            toss_winner_id=(host.id if winner_side == "host" else guest.id),
            toss_decision=decision,
            batting_first_id=bat_info["user_id"], bowling_first_id=bowl_info["user_id"],
            stadium=settings["stadium"], pitch_type=pitch_type,
            weather=settings["weather"], temperature=settings["temperature"],
            umpire1=settings["umpire1"], umpire2=settings["umpire2"],
            chat_id=draft["chat_id"], created_at=datetime.utcnow(),
            expires_at=datetime.utcnow() + timedelta(seconds=MATCH_EXPIRE),
            tournament_id=tournament_id,
            tournament_season_number=season_number,
        )
        session.add(match)
        # Bind the reserved Lets Play fixture to this Match in the same
        # transaction, so a fixture left on 'live' can be traced back to the game
        # that was meant to fill it (see ``league_schedule_service``).
        session.flush()
        if draft.get("lpt_reserved_fixture_id"):
            from services import league_schedule_service as _lss
            _lss.bind_fixture_match(
                session, draft["lpt_reserved_fixture_id"], match.id)
        if draft.get("mtc_final"):
            from services import mtc_service
            try:
                mtc_service.bind_final(session, draft["mtc_final"], match)
            except ValueError as exc:
                session.rollback()
                await _abandon_launch(context, draft, f"⚠️ {html.escape(str(exc))}")
                return
        session.commit()
        match_id = match.id
        stadium = match.stadium
        # Recorded before the draft is retired so the caller's failure path can
        # tell "the Match row never existed" (re-prompt the toss) apart from
        # "the row exists, only the board is missing" (resume it).
        draft["match_id"] = match_id
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

    _drop_draft(context, draft["invite_id"])

    # Match conditions — the same generator the Challenge League Pitch Report
    # uses — so weather and dew can change as the match goes on
    # (services.weather_drift; never rain).
    try:
        from services.pitch_report import generate_conditions
        conditions = generate_conditions(pitch_type, day_night=draft.get("fixture_day_night"))
    except Exception:
        logger.exception("letsplay: could not generate match conditions")
        conditions = None
    if draft.get("mtest"):
        await _launch_test(context, draft, match_id, (bat_info, bat_xi, bat_team_name),
                           (bowl_info, bowl_xi, bowl_team_name), pitch_type=pitch_type,
                           stadium=stadium, conditions=conditions, traits_on=traits_on)
        return
    state = cipl_match.build_cipl_state(
        match_id=match_id, overs=draft_overs(draft),
        bat_user_id=bat_info["user_id"], bowl_user_id=bowl_info["user_id"],
        bat_user_tg=bat_info["tg_id"], bowl_user_tg=bowl_info["tg_id"],
        bat_xi=bat_xi, bowl_xi=bowl_xi,
        bat_team_name=bat_team_name, bowl_team_name=bowl_team_name,
        chat_id=draft["chat_id"], pitch_type=pitch_type,
        is_private=draft["chat_id"] > 0, stadium=stadium,
        bat_team_code=_team_code(bat_team_name), bowl_team_code=_team_code(bowl_team_name),
        bat_team_emoji="🏏", bowl_team_emoji="🏏", conditions=conditions,
        bat_bench=bat_bench, bowl_bench=bowl_bench,
        **({"ball_format": "ODI", "odi_settings": draft["odi_settings"]} if is_odi else {}),
        **({"ispl": True} if is_ispl_draft(draft) else {}))
    state["user_names"] = {
        str(bat_info["tg_id"]): bat_team_name,
        str(bowl_info["tg_id"]): bowl_team_name,
    }
    state["is_letsplay"] = True
    field_settings.enable(state)
    # Both captains agreed to play this one without traits. The XIs above
    # already carry none, so this flag is the record of *why* — read by the
    # match cards, and by anything that later asks whether a trait should have
    # fired. Only ever written as False; absent means traits are in play.
    if not traits_on:
        state["traits_enabled"] = False
    # Tournament identity, read by the shared completion path in
    # handlers/cipl_play.py (and by the Super Over decider) to record the result.
    # ``tournament_tteam_by_user`` maps each side's DB user id straight to its
    # participating row, because a Lets Play team *is* a user — there is no
    # ChallengeTeam to resolve it through.
    if lpt and not _fixed_guest(draft):
        state["tournament_id"] = tournament_id
        state["tournament_season_number"] = season_number
        from services import concussion_substitute as medical
        state["mid_match_injury_chance"] = medical.chance_percent(draft.get("mid_match_injury_chance"))
        state["tournament_tteam_by_user"] = {
            int(k): int(v) for k, v in (draft.get("lpt_team_ids") or {}).items()}
        state["reserved_fixture_id"] = draft.get("lpt_reserved_fixture_id")
        state["_planned_super_overs"] = draft.get("_planned_super_overs", 0)
        state["_planned_winner_user_id"] = draft.get("_planned_winner_user_id")
        state["lpt_name"] = lpt.get("tournament_name")
        # Tournament Dynamics — same bounded match-power snapshot as the
        # Challenge path (handlers/cipl_play.py), resolved by user id because a
        # Lets Play team is a user with no ChallengeTeam. Applied in place to
        # both XIs (is_captain stamp + clamped effective-rating deltas, card_*
        # preserved) and frozen into state["dynamics"] for a replay-stable,
        # persist-safe per-ball captaincy band. A no-op unless enabled.
        try:
            from services import tournament_dynamics
            snap = await asyncio.to_thread(
                tournament_dynamics.prepare_match_snapshot,
                tournament_id,
                [{"user_tg_id": bat_info["tg_id"], "xi": bat_xi},
                 {"user_tg_id": bowl_info["tg_id"], "xi": bowl_xi}],
                ball_format=draft.get("ball_format") or "T20",
                reserved_fixture_id=draft.get("lpt_reserved_fixture_id"))
            if snap:
                # Rating deltas / captaincy band only when match power is on,
                # but always freeze the snapshot so captain-performance + CPI
                # are recorded even with the match-power sub-switch off.
                if snap.get("enabled"):
                    tournament_dynamics.apply_snapshot_to_xi(bat_xi, snap["sides"][0])
                    tournament_dynamics.apply_snapshot_to_xi(bowl_xi, snap["sides"][1])
                state["dynamics"] = snap
        except Exception:
            logger.exception("Tournament dynamics snapshot failed for Lets Play match %s",
                             getattr(match, "id", None))
    from services.player_stats_service import team_overall, is_stat_farming_mismatch
    state["bat_team_ovr"] = team_overall(bat_xi)
    state["bowl_team_ovr"] = team_overall(bowl_xi)
    # Trait Boost, carried alongside (never instead of) the card Team Overall.
    # ``*_team_ovr`` stays the printed-card average because the fair-match
    # warning quotes it next to the gap it is measured from; the boosted figure
    # is what the match cards show. Both XIs carry their traits inline
    # (``_xi_to_engine`` / ``bot_xi_builder``), so this needs no extra query.
    from services.trait_rating_service import team_bonus
    state["bat_team_trait_boost"] = team_bonus(bat_xi)
    state["bowl_team_trait_boost"] = team_bonus(bowl_xi)
    state["bat_team_ovr_eff"] = round(
        state["bat_team_ovr"] + state["bat_team_trait_boost"], 1)
    state["bowl_team_ovr_eff"] = round(
        state["bowl_team_ovr"] + state["bowl_team_trait_boost"], 1)
    if draft.get("lpmulti"):
        # /lpmulti — your roster vs a league team. Unranked in both modes (a
        # franchise squad isn't anyone's collection), so no career stats,
        # POTM credit, coins, gems or Win/Loss; the completion path in
        # handlers/cipl_play.py already gates all of those on stats_disabled.
        state["lpmulti"] = True
        state["stats_disabled"] = True
        state["unranked"] = True
        state["lpmulti_overs"] = draft_overs(draft)
        # Impact Player swaps on the league side keep the rules its XI was
        # picked under (keeper, five bowling options, the league's overseas
        # cap). ``by_user_only`` leaves the host's roster side unchecked, as in
        # every other /letsplay match. See impact_player._rules_for.
        from services.xi_rules import overseas_rule

        guest_rule = draft.get("guest_overseas_rule")
        if guest_rule is None:  # /lpmulti setup saved before rule modes
            guest_rule = overseas_rule(None, *(draft.get("guest_overseas") or (0, 11)))._asdict()
        state["xi_rules"] = {
            "by_user_only": True,
            "by_user": {str(guest_info["tg_id"]): guest_rule},
        }
    if draft.get("vs_bot"):
        # /lpbot: unranked practice, and the AI captain plays the bot's turns.
        # Nothing is at stake, so the anti stat-farming gap check is moot.
        from handlers.botlevel import level_for_match, play_mode_for
        from handlers.cipl_play import mark_bot_match
        mark_bot_match(state, guest_info["user_id"],
                       difficulty=level_for_match(context.bot_data,
                                                  host_info["user_id"],
                                                  tg_id=host_info.get("tg_id")),
                       play_mode=play_mode_for(context.bot_data,
                                               host_info.get("tg_id")))
    elif not lpt and is_stat_farming_mismatch(bat_xi, bowl_xi):
        # Fair-match stat gate: if the two XIs are too far apart in Team Overall,
        # flag the match so no career stats are recorded (anti stat-farming). The
        # players were already warned on the Playing-XI card before the match started.
        #
        # An official tournament fixture is exempt: an admin decided who plays
        # whom, so a lopsided pairing is just a hard draw, and flagging it would
        # silently strip career stats and prize money from a real result.
        state["stats_disabled"] = True
    # Rating/trait-aware death-overs resolution (see cipl_match._make_clutch_hook):
    # the last over of a live LetsPlay chase is decided by ratings + clutch traits,
    # not a pre-scripted scenario value.
    state["clutch_finale"] = not is_odi
    from handlers.cipl_play import _prompt_bowler, _ss
    async with get_match_lock(match_id):
        await _ss(context, match_id, state, next_action=A_PICK_CIPL_BOWLER,
                  initial=True)
        await _announce(context, state, pitch_type)
        await _prompt_bowler(context, match_id, state, first=True)


async def _launch_test(context, draft, match_id, *sides, pitch_type, stadium,
                       conditions, traits_on):
    """Hand a saved /mtest or /test over to the Test play loop. ``sides``: bat, then
    bowl."""
    from handlers import mtest_play
    from services import fiveday_rules
    from services.mtest_match import build_team
    from services.player_stats_service import is_stat_farming_mismatch
    teams = [build_team(info["user_id"], info["user_id"], info["tg_id"], name, xi,
                        code=_team_code(name)) for info, xi, name in sides]
    if teams[0]["code"] == teams[1]["code"]:
        teams[1]["code"] = teams[1]["code"][:3] + "2"
    meta = {"mtc_final": draft.get("mtc_final")}
    if not traits_on:
        meta["traits_enabled"] = False
    # The finalists earned their place, so their gap never unranks a final.
    if not draft.get("mtc_final") and is_stat_farming_mismatch(sides[0][1], sides[1][1]):
        meta.update(stats_disabled=True,
                    unranked_reason="the two XIs are 10 or more rating points apart")
    if fiveday_rules.is_fiveday(draft["mtest"]):
        conditions = None           # made up at launch: the ground's own climate is better
    await mtest_play.begin(
        context, match_id, draft["mtest"], teams, draft["chat_id"], pitch_type=pitch_type,
        stadium=stadium, conditions=conditions, meta=meta,
        user_names={str(info["tg_id"]): name for info, _, name in sides})


def _team_code(name):
    s = "".join(ch for ch in (name or "") if ch.isalnum())
    return (s[:4] or "TEAM").upper()


async def _announce(context, state, pitch_type):
    """Pin a 'Lets Play' match-start card carrying the View Match button."""
    from services.live_batting_help import start_guide_html
    bat = html.escape(str(state.get("bat_team_name", "Host")))
    bowl = html.escape(str(state.get("bowl_team_name", "Guest")))
    stadium = html.escape(str(state.get("stadium") or "Neutral Venue"))
    pitch = html.escape(str(pitch_type or "Hard"))
    rule = "━" * 15
    if state.get("lpmulti"):
        title = "🌐 <b>LETS PLAY MULTI</b> 🏏"
    elif state.get("is_bot_match"):
        title = "🤖 <b>LETS PLAY vs BOT</b> 🏏"
    elif state.get("tournament_id"):
        title = "🏆 <b>LETS PLAY TOURNAMENT</b> 🏏"
    else:
        title = "🏏 <b>LETS PLAY</b> 🏏"
    tour_line = ""
    if state.get("tournament_id") and state.get("lpt_name"):
        tour_line = f"🏆 <b>{html.escape(str(state['lpt_name']))}</b> — official fixture\n"
    # The AI captain draws a style per match (see services/bot_captain.py) —
    # naming it here shows the player that the bot won't play this one the way
    # it played the last one.
    bot_line = ""
    if state.get("is_bot_match"):
        try:
            from services.bot_captain import difficulty_label, persona_label
            bot_line = (f"🤖 <b>Bot captain:</b> {html.escape(persona_label(state))}"
                        f" • {html.escape(difficulty_label(state))}\n")
        except Exception:
            logger.exception("letsplay: bot persona line failed")
    # Both sides' Team Chemistry in full (colour + x/100), at the one moment
    # both XIs are locked and nothing has happened yet — the over-by-over board
    # carries the compact version from over 1 onward. /letsplay is a personal
    # roster mode, so the number describes a team the player actually built;
    # Challenge League's card deliberately carries no such line.
    chem_line = ""
    try:
        from services import chemistry
        bat_chem = chemistry.live_badge(state.get("bat_xi") or [])
        bowl_chem = chemistry.live_badge(state.get("bowl_xi") or [])
        if bat_chem and bowl_chem:
            chem_line = (f"🧪 <b>Chemistry:</b> {bat} {bat_chem}  •  "
                         f"{bowl} {bowl_chem}\n")
    except Exception:
        logger.exception("letsplay: chemistry announcement line failed")
    # The match starts without traits only when both captains agreed to it, and
    # the card they follow the match from is where that agreement belongs — a
    # trait that never fires is otherwise indistinguishable from a bug.
    cond_line = ""
    try:
        from services.weather_drift import conditions_line
        strip = conditions_line(state.get("conditions"))
        if strip:
            cond_line = f"{html.escape(strip)}\n"
    except Exception:
        logger.exception("letsplay: conditions line failed")
    traits_line = ""
    if state.get("traits_enabled") is False:
        from services.trait_vote_service import status_line as _trait_status
        traits_line = f"{_trait_status(False)}\n"
    text = (
        f"{title}\n"
        f"{rule}\n"
        + tour_line
        + f"⚔️ <b>{bat}</b>  🆚  <b>{bowl}</b>\n"
        f"🏟️ {stadium} • "
        + (cipl_match.format_label(state) if cipl_match.odi_approach.is_odi(state)
           else f"{state.get('overs', LETSPLAY_OVERS)} overs") + "\n"
        f"🌱 <b>Pitch:</b> {pitch}\n"
        + cond_line
        + f"🏏 {bat} batting first\n"
        + traits_line
        + chem_line
        + bot_line
        + ("🎯 <i>Unranked practice — no stats, coins or gems</i>\n"
           if state.get("is_bot_match") or state.get("unranked") else "")
        + f"{rule}\n"
        f"📺 Live scorecard, commentary &amp; XI inside\n"
        f"👇 Tap <b>View Match</b> to follow live"
        + "\n\n" + start_guide_html(app_only=state.get("play_mode") == "app"))
    try:
        from handlers.cipl_play import _view_and_impact_rows
        kb = _view_and_impact_rows(state)
    except Exception:
        kb = None
    try:
        from services.match_rich import match_start_blocks
        from services.match_controls import attach
        start_state = dict(state, pitch_type=pitch_type)
        from services import live_match_centre as centre
        if centre.eligible(state):
            try:
                blocks, centre_text, keyboard = centre.initial(start_state)
                sent = await R.send_rich_message(context.bot, state["chat_id"], blocks,
                                                  centre_text, reply_markup=keyboard)
            except Exception:
                blocks, text = attach(state, text, match_start_blocks(start_state, text), kb)
                sent = await R.send_rich_message(context.bot, state["chat_id"], blocks, text)
        else:
            blocks, text = attach(state, text, match_start_blocks(start_state, text), kb)
            sent = await R.send_rich_message(
                context.bot, state["chat_id"], blocks, text)
    except Exception:
        logger.exception("letsplay announcement failed")
        return
    if not (sent and getattr(sent, "message_id", None)):
        return
    state["pinned_msg_id"] = sent.message_id
    try:
        await context.bot.pin_chat_message(
            state["chat_id"], sent.message_id, disable_notification=True)
    except Exception:
        logger.info("letsplay announcement pin skipped (no rights)")
    centre.schedule(context, state)
