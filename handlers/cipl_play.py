"""Telegram handlers for the Challenge League over-by-over "Approach" match.

Flow per over (two human players, in the group chat):
  1. Bowling captain picks a bowler (only Bowler/All-rounder, not last over's).
  2. Bowling captain picks a Bowling Approach.
  3. Batting captain picks a Batting Approach.
  4. The six balls are simulated (services.cipl_match.simulate_over).
  5. An over summary is posted with a Mini App link (read-only scorecard).
  6. When the next over starts, the previous over's messages are deleted.

Toss happens first, "exactly like the current system" (run_coin_toss): after the
host clicks Start, the guest calls heads/tails, the winner chooses bat or bowl,
and only then does the over-by-over flow begin in the chat.
"""

import asyncio
import copy
import html
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta
from io import BytesIO

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes
from telegram.error import BadRequest

from database import get_session
from models import ChallengePlayer, Match, User
from services.match_constants import MATCH_EXPIRE, random_match_settings
from services.match_outcome import (
    mark_end, TYPE_CIPL, END_AUTO, END_COMPLETED,
)
from services.match_state_store import (
    get_next_action,
    cleanup_state,
    get_match_lock,
    release_match_lock,
    serialize_state,
    write_state_guarded,
    read_row_snapshot,
    adopt_row,
    sync_from_row,
    _mem_key,
    REV_KEY,
    VER_KEY,
    NA_KEY,
    SAVE_OK,
    SAVE_STALE,
    SAVE_FAILED,
    SAVE_GONE,
    A_PICK_CIPL_BOWLER,
    A_PICK_BOWL_APPROACH,
    A_PICK_BAT_APPROACH,
    A_PICK_CIPL_NEW_BATSMAN,
    A_PICK_CONCUSSION,
    A_PICK_F50_OVER,
    A_PICK_F50_BOWLER,
    A_PICK_TAPE_OVER,
    A_PICK_BATTING_PP,
    A_COMPLETED,
)
from services import cipl_match
from services import ispl_rules
from services import ispl_ai
from services import ispl_league
from services import rain_interruption as rain
from services import score_projection
from services import impact_player
from services import concussion_substitute as medical
from services import milestones
from services.cipl_picks import (
    PICK_ACTION as _PICK_ACTION, PICK_BAT_APPROACH, PICK_BOWL_APPROACH,
    PICK_BOWLER, PICK_NEW_BATSMAN, apply as apply_cipl_pick,
    human_picks_batsman as _human_picks_batsman, validate as validate_cipl_pick,
    PICK_F50_OVER, PICK_F50_BOWLER, PICK_TAPE_OVER, PICK_BATTING_PP,
    ISPL_PICK_SIDE,
)
from services import rich_message as R
from services.player_name_display import compact_match_player_names
from services.rich_message_html import inline as rich_inline_html
from engine.approach_modifiers import (
    BATTING_APPROACHES, BOWLING_APPROACHES, partnership_scoring_factor,
)
from handlers.match import BOT_TG_ID_, _mention

logger = logging.getLogger(__name__)

CIPL_TIMEOUT = int(os.getenv("CIPL_TIMEOUT_SECONDS", "120"))  # 2-min turn → forfeit
CIPL_REMIND = int(os.getenv("CIPL_REMIND_SECONDS", "90"))     # warn 30s before forfeit
ODI_WARNING_INTERVAL = 30
ODI_WARNING_COUNT = 3
# Forfeiting a *live* match (failing to pick bowler / bowling or batting
# approach in time) fines the idle player. The fine is burned, not paid to the
# opponent — see _forfeit_live_match.
CIPL_FORFEIT_COINS = int(os.getenv("CIPL_FORFEIT_COINS", "3000"))
CIPL_FORFEIT_GEMS = int(os.getenv("CIPL_FORFEIT_GEMS", "5"))
# The default Challenge League length. A friendly may ask for any length from 1
# to 50 overs (services.match_formats.CUSTOM_OVERS_MAX), and 21 or more plays
# under ODI rules; tournament, CL Tour and The Hundred matches are always this.
CIPL_OVERS = 20

# Pause before the AI captain (/lpbot, /ciplbot) reveals a decision, so its
# moves read as moves rather than as the board teleporting.
BOT_THINK_DELAY = float(os.getenv("BOT_THINK_DELAY_SECONDS", "1.6"))

# Anti-blowout: drafts can produce lopsided squads, and the shared rating
# engine amplifies gaps into one-sided results. Before a match starts we pull
# each side's effective ratings a fraction of the way toward the two-team
# midpoint — shrinking the strength gap by this factor while preserving each
# squad's internal shape. 0.0 = off (raw gap), 1.0 = both teams equalised.
def _env_float(name, default, lo, hi):
    """Parse a float env var, falling back to ``default`` on anything malformed
    or non-finite, then clamp into ``[lo, hi]``. Keeps a bad env value from
    crashing import or forcing extreme gameplay."""
    import math
    try:
        v = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        v = default
    if not math.isfinite(v):
        v = default
    return max(lo, min(hi, v))


CIPL_GAP_COMPRESSION = _env_float("CIPL_GAP_COMPRESSION", 0.4, 0.0, 1.0)
FINAL_OVER_BALL_DELAY = _env_float("FINAL_OVER_BALL_DELAY_SECONDS", 2.5, 0.0, 10.0)

# Dead zone, in rating points of squad-average gap. Below this the two XIs are
# already an even contest, so compressing them buys no fairness at all — it only
# rounds every card up or down by one and makes an 87 show as 86 for one captain
# and 88 for the other. Anything at or under this gap now plays at its true
# ratings. (At the default 0.4 factor, a 5-point gap is the first that shifts a
# card by a full point, so 5.0 is also the smallest threshold that changes
# nothing about how genuinely lopsided ties are handled.)
CIPL_GAP_DEADZONE = _env_float("CIPL_GAP_DEADZONE", 5.0, 0.0, 100.0)

# Engine rating keys the balancing pass may touch. Each has a ``card_<key>``
# twin written by services.cipl_match.cp_to_player_dict that is never modified —
# that twin is what the UI reads (services.cipl_match.display_rating).
_RATING_KEYS = ("rating", "bat_rating", "bowl_rating")


def _compress_team_gap(team_a, team_b, factor=CIPL_GAP_COMPRESSION,
                       deadzone=CIPL_GAP_DEADZONE):
    """Nudge two XIs' effective ratings toward each other by ``factor``.

    Mutates the player dicts in place (``rating``/``bat_rating``/``bowl_rating``)
    by a single per-team shift, so the weaker side is lifted and the stronger
    side eased down while every player keeps their relative standing within the
    squad. Deterministic and idempotent across both innings because the team
    means are computed from the same players each time.

    Two things this deliberately does NOT do:

    * It never touches the ``card_*`` keys, so the ratings shown in the dugout,
      the bowler picker and the scorecard stay the numbers on the squad sheet.
      Balancing is a simulation weight, not a re-rating of anybody's players.
    * It does nothing at all when the two squad averages are within ``deadzone``
      of each other — an even tie is left completely alone rather than being
      "balanced" by a rounding step in each direction.

    Returns the applied per-team shift (0.0 when the pass was skipped), which
    callers can record on the match state for display.
    """
    if factor <= 0 or not team_a or not team_b:
        return 0.0

    def _mean(team):
        vals = [float(p.get("card_rating", p.get("rating")) or 0) for p in team]
        return sum(vals) / len(vals) if vals else 0.0

    mean_a, mean_b = _mean(team_a), _mean(team_b)
    if abs(mean_a - mean_b) <= deadzone:
        return 0.0
    midpoint = (mean_a + mean_b) / 2.0

    def _shift(team, team_mean):
        delta = factor * (midpoint - team_mean)
        if abs(delta) < 1e-9:
            return
        for p in team:
            for key in _RATING_KEYS:
                # Always shift from the untouched card value, so re-running this
                # on an already-compressed XI is a no-op rather than a second
                # nudge on top of the first.
                base = p.get("card_" + key, p.get(key))
                if base is not None:
                    p[key] = int(round(max(1, min(100, float(base) + delta))))

    _shift(team_a, mean_a)
    _shift(team_b, mean_b)
    return abs(factor * (midpoint - mean_a))


class SimpleUser:
    """Detached snapshot of a User so engine code never touches a closed session."""
    __slots__ = ("id", "telegram_id", "username", "first_name")

    def __init__(self, uid, tg_id, username, first_name):
        self.id = uid
        self.telegram_id = tg_id
        self.username = username
        self.first_name = first_name


class SimpleMatch:
    __slots__ = ("id", "overs", "stadium", "tournament_id")

    def __init__(self, mid, overs, stadium, tournament_id=None):
        self.id = mid
        self.overs = overs
        self.stadium = stadium
        self.tournament_id = tournament_id


# ════════════════════════════════════════════════════════════════════
# Team identity (coloured marker + short code for the scorecard card)
# ════════════════════════════════════════════════════════════════════

# Ordered hue buckets → coloured-circle emoji, for custom-league teams whose
# primary_color is a hex string not present in IPL_TEAM_META.
_CIRCLE_BY_HUE = [
    (15, "🔴"), (45, "🟠"), (70, "🟡"), (170, "🟢"),
    (260, "🔵"), (320, "🟣"), (360, "🔴"),
]


def _hex_to_circle(hex_color):
    """Map a ``#rrggbb`` (or ``rrggbb``) string to the nearest coloured circle."""
    s = (hex_color or "").lstrip("#").strip()
    if len(s) != 6:
        return "🏏"
    try:
        r, g, b = (int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return "🏏"
    mx, mn = max(r, g, b), min(r, g, b)
    diff = mx - mn
    if diff < 0.10:  # near-greyscale → white/black circle by lightness
        return "⚪" if mx > 0.5 else "⚫"
    if mx == r:
        hue = (60 * ((g - b) / diff) + 360) % 360
    elif mx == g:
        hue = 60 * ((b - r) / diff) + 120
    else:
        hue = 60 * ((r - g) / diff) + 240
    for ceiling, emoji in _CIRCLE_BY_HUE:
        if hue <= ceiling:
            return emoji
    return "🏏"


def _resolve_challenge_team_id(team_name, league_key, session, team_id=None):
    """Return the ChallengeTeam.id for a team within ``league_key`` (or None).

    Strict and league-scoped via the centralized resolver: a pinned ``team_id``
    wins, otherwise an exact league-scoped name lookup. Never an unscoped
    cross-league name scan.
    """
    try:
        from handlers.challenge import _get_challenge_league_record
        from services import challenge_identity
        league = _get_challenge_league_record(session, league_key) if league_key else None
        return challenge_identity.resolve_team_id(
            session, team_id=team_id, team_name=team_name,
            league_id=(league.id if league is not None else None))
    except Exception:
        logger.exception("cipl challenge team id resolution failed for %s", team_name)
        return None


def _resolve_team_identity(team_name, league_key, session, team_id=None):
    """Return ``(short_code, colour_emoji)`` for the scorecard card.

    Reuses the challenge helpers (which already know IPL teams and custom-league
    short names); falls back to a hue-mapped circle from the team's stored
    primary_color when the team isn't an IPL side. Resolution is strict and
    league-scoped — the colour is read from the team pinned by ``team_id`` or
    found inside ``league_key``'s league, never from a global name scan that
    could borrow another league's branding.
    """
    try:
        from handlers import challenge
        from services import challenge_identity
        code = challenge._team_short_code(
            team_name, league_key, session, team_id=team_id) or ""
        emoji = challenge._team_emoji(team_name)
        if emoji == "🏏" and session is not None:
            from handlers.challenge import _get_challenge_league_record
            league = _get_challenge_league_record(session, league_key) if league_key else None
            team = challenge_identity.resolve_team(
                session, team_id=team_id, team_name=team_name,
                league_id=(league.id if league is not None else None))
            if team and getattr(team, "primary_color", None):
                emoji = _hex_to_circle(team.primary_color)
        return code, emoji
    except Exception:
        logger.exception("cipl team identity resolution failed for %s", team_name)
        return "", "🏏"


# ════════════════════════════════════════════════════════════════════
# Small helpers
# ════════════════════════════════════════════════════════════════════

# The per-match snapshot lives in ctx.bot_data, which is owned by the event-loop
# thread and read/iterated by other handlers there (e.g. _find_cipl_match_in_chat,
# cleanup_state). Every bot_data read/write below therefore stays ON the loop —
# mutating it off-thread can race those iterations (RuntimeError: dictionary
# changed size during iteration). Only the DB half (read_row_snapshot,
# write_state_guarded), which never touches bot_data, runs in a worker thread.
#
# The in-memory copy is never trusted on its own. /rcl used to re-show whatever
# it held, and write it back — so a copy from before an over (its save had
# failed, or a second bot process loaded it during a deploy) put that over back
# in play and it was simulated again with a different result. _gs re-checks the
# copy against the saved row, and _ss refuses to save over a newer row.

class StaleMatchState(Exception):
    """A newer snapshot of this match is already saved.

    Raised by _ss instead of writing an older copy back. The flow holding the
    old copy must stop; a resume from the newer snapshot is already scheduled.
    """

    def __init__(self, mid):
        super().__init__(f"match {mid} has a newer saved snapshot")
        self.mid = mid


class MatchCleared(StaleMatchState):
    """The match's saved row is gone — it was finished or cleared by an admin.

    Raised by _ss instead of re-creating the row. A StaleMatchState, so every
    flow that stops quietly on a newer snapshot stops on this too; unlike a
    newer snapshot there is nothing to resume, so no recovery is scheduled.
    """

    def __init__(self, mid):
        Exception.__init__(self, f"match {mid} was cleared")
        self.mid = mid


# A save that fails is retried once or twice in place (a dropped pooled
# connection usually succeeds on the next one), then handed to a background
# flush that keeps trying — see _schedule_cipl_flush.
CIPL_SAVE_RETRY_DELAYS = (0.5, 1.5)
CIPL_FLUSH_FIRST_DELAY = 2.0
CIPL_FLUSH_MAX_DELAY = 60.0


def _dirty_key(mid):
    """bot_data flag: the in-memory copy is newer than the DB (a save failed).

    Ends in ``_{mid}`` so cleanup_state clears it with the match.
    """
    return f"cipl_dirty_{mid}"


def _is_dirty(ctx, mid):
    return bool(ctx.bot_data.get(_dirty_key(mid)))


async def _gs(ctx, mid):
    """The current snapshot of match ``mid``, reconciled with the saved row.

    An unsaved (dirty) in-memory copy is the newest there is, so it is used as
    is. Otherwise the row decides: same version → the memory copy; newer → the
    row replaces it; gone → the match is over and None comes back. If the DB
    can't be read at all, the memory copy is still better than nothing.
    """
    mem = ctx.bot_data.get(_mem_key(mid))
    if mem is not None and _is_dirty(ctx, mid):
        return mem
    try:
        row = await asyncio.to_thread(read_row_snapshot, mid)
    except Exception:
        logger.exception("cipl: state read failed for match %s — using the "
                         "in-memory copy", mid)
        return mem
    return sync_from_row(ctx, mid, row)


async def _persist(ctx, mid, s, next_action=None, last_prompt_msg_id=None,
                   force=False, retry_delays=None):
    """Save ``s`` as the newest snapshot of match ``mid``.

    Returns SAVE_OK, SAVE_STALE (a newer snapshot was already saved; memory now
    holds it) or SAVE_FAILED (the DB is unreachable; memory keeps ``s`` and is
    flagged dirty so nothing reads the older row in its place).
    """
    if retry_delays is None:
        retry_delays = CIPL_SAVE_RETRY_DELAYS
    s[REV_KEY] = int(s.get(REV_KEY) or 0) + 1
    if next_action is not None:
        s[NA_KEY] = next_action
    ctx.bot_data[_mem_key(mid)] = s
    snapshot = serialize_state(s)
    rev, na = s[REV_KEY], s.get(NA_KEY)

    result = {"status": SAVE_FAILED}
    for delay in (0.0,) + tuple(retry_delays):
        if delay:
            await asyncio.sleep(delay)
        try:
            result = await asyncio.to_thread(
                write_state_guarded, mid, snapshot, rev, na,
                last_prompt_msg_id, force)
        except Exception:
            logger.exception("cipl: save failed for match %s", mid)
            result = {"status": SAVE_FAILED}
        if (result["status"] == SAVE_STALE
                and result.get("state_json") == snapshot):
            # A commit that raised had in fact landed: the "newer" row is this
            # very snapshot. That is a successful save, not a conflict.
            result = {"status": SAVE_OK, "version": result.get("version") or 0}
        if result["status"] != SAVE_FAILED:
            break

    status = result["status"]
    if status == SAVE_OK:
        s[VER_KEY] = result["version"]
        ctx.bot_data.pop(_dirty_key(mid), None)
        if result.get("inserted"):
            try:
                from services.match_heartbeat_flags import increment_active_matches
                increment_active_matches(ctx)
            except Exception:
                pass
    elif status == SAVE_STALE:
        logger.warning("cipl: refused to save an older copy of match %s over "
                       "a newer one — continuing from the saved snapshot", mid)
        ctx.bot_data.pop(_dirty_key(mid), None)
        adopt_row(ctx, mid, result)
    elif status == SAVE_GONE:
        logger.info("cipl: match %s was cleared — not saving it back", mid)
        ctx.bot_data.pop(_mem_key(mid), None)
        ctx.bot_data.pop(_dirty_key(mid), None)
    else:
        logger.error("cipl: match %s could not be saved — keeping it in memory "
                     "and retrying in the background", mid)
        ctx.bot_data[_dirty_key(mid)] = True
    return status


async def _ss(ctx, mid, s, next_action=None, last_prompt_msg_id=None,
              force=False, initial=False):
    """Save the match. Raises StaleMatchState rather than overwrite a newer one.

    ``force`` is for terminal writes (the match is finished): there is nothing
    newer left for them to protect. ``initial`` creates the row and requires
    a successful save before any buttons can be shown.
    """
    status = await _persist(ctx, mid, s, next_action=next_action,
                            last_prompt_msg_id=last_prompt_msg_id,
                            force=force or initial)
    if status == SAVE_GONE:
        raise MatchCleared(mid)
    if status == SAVE_STALE:
        _schedule_cipl_recovery(ctx, mid, force=True)
        raise StaleMatchState(mid)
    if status == SAVE_FAILED:
        if initial:
            ctx.bot_data.pop(_mem_key(mid), None)
            ctx.bot_data.pop(_dirty_key(mid), None)
            raise RuntimeError(f"Could not save the starting state for match {mid}")
        _schedule_cipl_flush(ctx, mid)


async def _flush_dirty_locked(ctx, mid):
    """Write an unsaved in-memory copy back to the DB. Caller holds the lock.

    Returns True once memory and DB agree (nothing to flush, saved, a newer
    snapshot turned out to be saved already — memory now holds that one — or
    the match was cleared meanwhile and both copies are gone).
    """
    if not _is_dirty(ctx, mid):
        return True
    state = ctx.bot_data.get(_mem_key(mid))
    if state is None:
        ctx.bot_data.pop(_dirty_key(mid), None)
        return True
    status = await _persist(ctx, mid, state, retry_delays=())
    if status == SAVE_OK:
        logger.info("cipl: unsaved progress for match %s is now saved", mid)
    elif status == SAVE_STALE:
        _schedule_cipl_recovery(ctx, mid, force=True)
    return status != SAVE_FAILED


def _schedule_cipl_flush(context, mid):
    """Keep retrying an unsaved snapshot until the DB takes it. Idempotent.

    The over that was just played exists only in memory until this lands; if the
    process restarted first, the DB would still hold the state from before it
    and that over would be played again.
    """
    key = f"cipl_flush_{mid}"
    existing = context.bot_data.get(key)
    if existing is not None and not existing.done():
        return existing

    async def _runner():
        delay = CIPL_FLUSH_FIRST_DELAY
        while _is_dirty(context, mid):
            await asyncio.sleep(delay)
            try:
                async with get_match_lock(mid):
                    if await _flush_dirty_locked(context, mid):
                        return
            except Exception:
                logger.exception("cipl: flush attempt failed for match %s", mid)
            delay = min(delay * 2, CIPL_FLUSH_MAX_DELAY)

    try:
        task = asyncio.create_task(_runner(), name=key)
    except RuntimeError:
        logger.exception("cipl flush could not be scheduled for match %s", mid)
        return None
    context.bot_data[key] = task

    def _clear(done_task):
        if context.bot_data.get(key) is done_task:
            context.bot_data.pop(key, None)

    task.add_done_callback(_clear)
    return task


async def flush_unsaved_matches(context, lock_timeout=5.0):
    """Save every match whose latest snapshot exists only in memory.

    Run at shutdown (a deploy's SIGTERM), so an over played while the DB was
    unreachable is not lost with the process.
    """
    prefix = "cipl_dirty_"
    mids = []
    for k in list(context.bot_data.keys()):
        if isinstance(k, str) and k.startswith(prefix):
            try:
                mids.append(int(k[len(prefix):]))
            except ValueError:
                continue
    for mid in mids:
        lock = get_match_lock(mid)
        try:
            await asyncio.wait_for(lock.acquire(), lock_timeout)
            locked = True
        except asyncio.TimeoutError:
            locked = False  # a flow is stuck mid-step — save what we have anyway
        try:
            await _flush_dirty_locked(context, mid)
        except Exception:
            logger.exception("cipl: shutdown flush failed for match %s", mid)
        finally:
            if locked:
                lock.release()


async def _get_next_action(ctx, mid):
    """The outstanding pick. Off-loop wrapper for the blocking pointer read.

    While the in-memory copy is unsaved, the DB pointer is as old as the DB
    state, so the pointer saved with the memory copy is used instead — otherwise
    a resume would re-show a pick that was already made (e.g. the batting
    approach for an over that has been played).
    """
    if _is_dirty(ctx, mid):
        mem = ctx.bot_data.get(_mem_key(mid))
        if mem and mem.get(NA_KEY):
            return mem[NA_KEY]
    return await asyncio.to_thread(get_next_action, ctx, mid)


def _mention_tg(state, tg_id, fallback="Player"):
    names = state.get("user_names") or {}
    return _mention(tg_id, names.get(str(tg_id), fallback))


def _at_mention_tg(state, tg_id, fallback="Player"):
    """Clickable '@username' mention (link text always carries the @ prefix)."""
    names = state.get("user_names") or {}
    raw = names.get(str(tg_id), fallback)
    label = raw if str(raw).startswith("@") else f"@{raw}"
    return _mention(tg_id, label)


def _team_user_mentions(state):
    """Map each CIPL team name → its captain's '@username' mention.

    Used for the 'who beat who' result line. Innings-2 state holds the chaser as
    bat_* and the defender as bowl_*, which together cover both teams."""
    return {
        state.get("bat_team_name"): _at_mention_tg(state, state.get("bat_user_tg")),
        state.get("bowl_team_name"): _at_mention_tg(state, state.get("bowl_user_tg")),
    }


def _draft_key(draft_id):
    from handlers.challenge import _challenge_team_draft_key
    return _challenge_team_draft_key(draft_id)


# ════════════════════════════════════════════════════════════════════
# Bot matches (/lpbot, /ciplbot) — unranked practice vs the AI captain
# ════════════════════════════════════════════════════════════════════

def mark_bot_match(state, bot_user_id, difficulty=None, play_mode=None):
    """Tag a freshly built state as an unranked practice match vs the bot.

    ``stats_disabled`` is the existing gate every reward/stat path already
    respects — ``player_stats_service.persist_player_game_stats`` bails on it,
    the POTM career credit is skipped, and ``award_match_rewards_core`` is called
    with ``count_result=False`` (no coins, gems, Win/Loss, streak, season points
    or active day). ``is_bot_match`` is what drives the AI's turns and the
    no-penalty timeout; ``unranked`` is a plain label for the UI.

    The AI captain also fixes its two settings for the match here, before the
    first ball rather than mid-over, so both can be shown on the match card: the
    captaincy *style* it drew (``services.bot_captain.PERSONAS``) and the
    *difficulty* the player chose at the difficulty prompt.
    """
    state["is_bot_match"] = True
    state["bot_user_id"] = bot_user_id
    # "chat" — every pick with the chat buttons (the Mini App spectates);
    # "app" — every pick in the Mini App (the chat just follows the score).
    state["play_mode"] = "app" if play_mode == "app" else "chat"
    state["stats_disabled"] = True
    state["unranked"] = True
    try:
        from services.bot_captain import assign_difficulty, assign_persona
        assign_persona(state)
        assign_difficulty(state, difficulty)
    except Exception:
        logger.exception("bot captain: persona/difficulty draw failed for match %s",
                         state.get("match_id"))
    # A practice match must never touch a tournament table or a tour series.
    state["tournament_id"] = None
    state.pop("tournament_season_number", None)
    state["tournament_team_by_user"] = {}
    state["tournament_tteam_by_user"] = {}
    state["reserved_fixture_id"] = None
    state.pop("_planned_super_overs", None)
    state.pop("_planned_winner_user_id", None)
    state["cl_tour_id"] = None
    state["cl_tour_match_id"] = None
    state.pop("t20_championship", None)
    return state


def _is_bot_match(state):
    return bool(state) and bool(state.get("is_bot_match"))


BOT_TEAM_SUFFIX = "(Bot)"


def bot_team_name(state):
    """The team name the AI captain is playing as, or ``None``.

    In a league bot match the bot fields a real franchise, so "RCB" on the
    scorecard is indistinguishable from a human playing RCB. Resolving which
    side the bot owns is what lets every card say so.
    """
    if not _is_bot_match(state):
        return None
    bot_uid = state.get("bot_user_id")
    if bot_uid is None:
        return None
    if state.get("bat_team_id") == bot_uid:
        return state.get("bat_team_name")
    if state.get("bowl_team_id") == bot_uid:
        return state.get("bowl_team_name")
    return None


def with_bot_tag(state, name):
    """``"RCB"`` → ``"RCB (Bot)"`` when that team is the AI captain's.

    Display only — the undecorated name stays the key for POTM, results and
    anything else that matches teams by name.
    """
    bot_name = bot_team_name(state)
    if not name or not bot_name or str(name) != str(bot_name):
        return name
    if str(name).endswith(BOT_TEAM_SUFFIX):
        return name
    return f"{name} {BOT_TEAM_SUFFIX}"


def _bot_bowls(state):
    """True when the AI captain is the one who must pick this over's bowler."""
    return (_is_bot_match(state)
            and state.get("bot_user_id") is not None
            and state.get("bowl_team_id") == state.get("bot_user_id"))


def _bot_bats(state):
    """True when the AI captain is the one who must pick the batting approach."""
    return (_is_bot_match(state)
            and state.get("bot_user_id") is not None
            and state.get("bat_team_id") == state.get("bot_user_id"))


def _app_mode(state):
    """True when this match is played in the Mini App.

    A bot match is started there (``/lpbot app``); any match can be moved there
    mid-game with ``/playapp`` (handlers/cipl_pause.py). The chat then carries
    no pick buttons at all — just the Play button, the over summaries and the
    result — and chat buttons from an older message are refused, so the two
    surfaces can never race each other.
    """
    return bool(state) and state.get("play_mode") == "app"


def _private_plans(state):
    """True when neither captain's plans may be shown to the other.

    Two humans playing in the Mini App pick privately, so the chat's over
    summary leaves out everything that gives a plan away (the match-up name,
    its flavour line, the carry-over note, who has been repeating themselves).
    Bot matches have their own, older rule for the bot's side.
    """
    return _app_mode(state) and not _is_bot_match(state)


UNRANKED_NOTE = ("🎯 <i>Practice match — unranked. No career stats, coins, gems, "
                 "Win/Loss or streak.</i>")


def _rematch_row(state):
    """A one-tap Rematch button for a finished practice match.

    The callback carries the mode and, for a league match, the league — so the
    rematch reopens the same competition instead of silently dropping to IPL.
    """
    if state.get("auction_league"):
        tag = state["auction_league"]
        if tag.get("room_id"):
            room_id = tag["room_id"]
            return [[InlineKeyboardButton("Next RCPL fixture", callback_data=f"rcpl:s:{room_id}:home"),
                     InlineKeyboardButton("Standings", callback_data=f"rcpl:s:{room_id}:table")]]
        save_id = tag.get("save_id")
        return [[InlineKeyboardButton("▶️ Next fixture",
                                      callback_data=f"al:play:{save_id}"),
                 InlineKeyboardButton("📊 Table",
                                      callback_data=f"al:table:{save_id}")]]
    if state.get("lpmulti"):
        overs = str(state.get("lpmulti_overs") or "")
        data = f"botmatch_again_lpm_{overs}" if overs else "botmatch_again_lpm"
    elif ispl_rules.is_ispl(state):
        # ISPL has one length, so there is nothing to bank in the token.
        data = "botmatch_again_ispl"
    elif state.get("is_letsplay"):
        data = "botmatch_again_lp_ODI" if cipl_match.odi_approach.is_odi(state) else "botmatch_again_lp"
    else:
        league = str(state.get("league_key") or "")[:16]
        data = f"botmatch_again_cipl_{league}" if league else "botmatch_again_cipl"
    return [[InlineKeyboardButton("🔁 Rematch the Bot", callback_data=data)]]


def build_xi_from_draft(session, draft, side, *, xi_args=None):
    """Return the selected XI for ``side`` as engine player dicts, in the
    captain's selection order (which is the batting order).

    At kickoff, ``xi_args`` validates the squad cards before engine conversion.
    """
    from handlers.challenge import _challenge_xi_selection, inline_squad_cards

    selection = _challenge_xi_selection(draft, side)
    selected_ids = [int(pid) for pid in selection.get("player_ids", [])]
    # A /cdraft or Auction League squad lives on the draft itself — there are
    # no ChallengePlayer rows to query.
    rows = inline_squad_cards(draft, side, session)
    if rows is None:
        rows = (session.query(ChallengePlayer)
                .filter(ChallengePlayer.id.in_(selected_ids))
                .all()) if selected_ids else []
    by_id = {int(r.id): r for r in rows}
    ordered = [by_id[pid] for pid in selected_ids if pid in by_id]
    if xi_args is not None:
        from services.xi_rules import validate_challenge_xi

        valid, error = validate_challenge_xi(ordered, *xi_args)
        if not valid:
            raise ValueError(f"{draft.get(f'{side}_team') or 'Playing XI'}: {error}")
    return [cipl_match.cp_to_player_dict(cp) for cp in ordered]


def _injured_ids_for_draft(session, draft, challenge_team_id):
    """``ChallengePlayer`` ids a tournament draft's team may not field.

    Empty outside a tournament, or when injuries are off — so it is safe to
    call for every league match.
    """
    if not (draft.get("is_tournament") and draft.get("tournament_id")
            and challenge_team_id):
        return set()
    from models import Tournament
    from services import injury_service
    tour = session.get(Tournament, int(draft["tournament_id"]))
    hurt_ids, _rows = injury_service.unavailable_for_team(
        session, tour, challenge_team_id)
    return hurt_ids


def build_bench_from_draft(session, draft, side):
    """Squad members left out of ``side``'s XI, as engine player dicts.

    The Impact Player substitute pool. Kept next to build_xi_from_draft because
    this is the one place that already knows all three squad sources — a
    /cdraft squad living on the draft, a league's ChallengeTeam rows, and (in
    handlers/letsplay.py) a user's own roster. Never raises: a bench that
    cannot be resolved just means no substitutes, not a failed launch.
    """
    try:
        from handlers.challenge import _challenge_xi_selection
        selection = _challenge_xi_selection(draft, side)
        selected_ids = {int(pid) for pid in selection.get("player_ids", [])}

        from handlers.challenge import inline_squad_cards
        rows = inline_squad_cards(draft, side, session)
        team_id = None
        if rows is None:
            from services.challenge_squad import team_id_for_players
            team_id = team_id_for_players(session, selected_ids)
            if team_id is None:
                return []
            from models import ChallengePlayer
            rows = (session.query(ChallengePlayer)
                    .filter(ChallengePlayer.team_id == team_id)
                    .order_by(ChallengePlayer.sort_order.asc())
                    .all())
        bench = [r for r in rows if int(r.id) not in selected_ids]
        # An injured player is ruled out of the whole match, not just the
        # starting XI — the substitutes' bench must not bring them back on.
        if team_id is not None:
            hurt = _injured_ids_for_draft(session, draft, team_id)
            if hurt:
                bench = [r for r in bench if int(r.id) not in hurt]
        # A named team brings on one of its listed options, nobody else.
        if selection.get("impact_ids") is not None:
            by_id = {int(r.id): r for r in bench}
            bench = [by_id[i] for i in selection["impact_ids"] if i in by_id]
        return [cipl_match.cp_to_player_dict(cp) for cp in bench]
    except Exception:
        logger.exception("cipl: could not build the Impact Player bench for %s", side)
        return []


# ════════════════════════════════════════════════════════════════════
# Message management (delete previous over, edit/send action message)
# ════════════════════════════════════════════════════════════════════

async def _delete_prev_over(context, state, *, retain_commentary=False):
    chat_id = state["chat_id"]
    # Keep at most the latest eligible recap through the following bowler
    # prompt. Earlier summaries and every old action/picker are still deleted.
    keep = state.get("commentary_recap_id") if retain_commentary else None
    if not retain_commentary:
        state.pop("commentary_recap_id", None)
    retained = []
    for mid_msg in state.get("over_msg_ids", []) or []:
        if mid_msg == keep and mid_msg != state.get("action_msg_id"):
            retained.append(mid_msg)
            continue
        try:
            await context.bot.delete_message(chat_id, mid_msg)
        except Exception:
            pass
    state["over_msg_ids"] = retained
    state["action_msg_id"] = None


def _with_match_controls(state, text, blocks=None, rows=None):
    from services.match_controls import attach
    return attach(state, text, blocks, _view_and_impact_rows(state) if rows is None else rows)


def _view_and_impact_rows(state, mid=None):
    """Collect available tools for the collapsed Manage match section."""
    rows = [list(r) for r in (_miniapp_row(state) or [])]
    # In a Mini App match the swap is made in the app, next to the picks.
    impact = None if _app_mode(state) else _impact_button(state, mid)
    if impact is not None:
        if rows:
            rows[0].append(impact)
        else:
            rows = [[impact]]
    from services.live_batting_help import with_manage_batting
    return with_manage_batting(state, rows) or []


async def _clear_action_reminder(context, state):
    """Remove the '30s left' inactivity ping once the player acts."""
    pid = state.pop("action_remind_msg_id", None)
    chat_id = state.get("chat_id")
    if pid and chat_id is not None:
        try:
            await context.bot.delete_message(chat_id, pid)
        except Exception:
            pass


async def _new_action_message(context, state, text, keyboard, extras=True,
                              blocks=None):
    await _clear_action_reminder(context, state)
    # Remove any previous action/picker message BEFORE sending the new one. A
    # re-prompt (a /rcl resume, or the edit-in-place fallback in
    # _edit_action_message) must never leave two live pickers — each showing a
    # different scorecard and both still tappable — in the chat at once.
    prev = state.get("action_msg_id")
    if prev:
        try:
            await context.bot.delete_message(state["chat_id"], prev)
        except BadRequest as exc:
            if "not found" not in str(exc).lower():
                # A non-deletable picker can still be edited in place.
                return await _edit_action_message(context, state, text, keyboard,
                                                  extras=extras, blocks=blocks)
        except Exception:
            # Require confirmation that the old buttons are gone before replacing them.
            await context.bot.edit_message_reply_markup(
                state["chat_id"], prev, reply_markup=None)
        try:
            (state.get("over_msg_ids") or []).remove(prev)
        except ValueError:
            pass
        state["action_msg_id"] = None
    kb = list(keyboard or [])
    if extras:
        blocks, text = _with_match_controls(state, text, blocks)
    markup = InlineKeyboardMarkup(kb) if kb else None
    from services.cmu_emoji_studio import plain_markup
    try:
        if blocks and R.rich_text_enabled():
            sent = await R.send_rich_message(context.bot, state["chat_id"], blocks,
                                             text, reply_markup=markup, strict_transport=True)
        else:
            sent = await context.bot.send_message(
                state["chat_id"], text, parse_mode="HTML", reply_markup=markup)
    except BadRequest:
        plain = plain_markup(markup)
        if plain is markup:
            raise
        # A definite rejection is safe to retry; never retry uncertain transport.
        sent = await context.bot.send_message(state["chat_id"], text,
                                               parse_mode="HTML", reply_markup=plain)
    if sent and getattr(sent, "message_id", None):
        state["action_msg_id"] = sent.message_id
        state.setdefault("over_msg_ids", []).append(sent.message_id)
    return sent


async def _edit_action_message(context, state, text, keyboard, extras=True,
                               blocks=None):
    await _clear_action_reminder(context, state)
    mid_msg = state.get("action_msg_id")
    kb = list(keyboard or [])
    if extras:
        blocks, text = _with_match_controls(state, text, blocks)
    markup = InlineKeyboardMarkup(kb) if kb else None
    if mid_msg:
        from services.cmu_emoji_studio import plain_markup
        if blocks and await R.edit_rich_message(
                context.bot, state["chat_id"], mid_msg, blocks,
                reply_markup=markup, fallback_text=text, strict_transport=True):
            return
        try:
            await context.bot.edit_message_text(
                text, chat_id=state["chat_id"], message_id=mid_msg,
                parse_mode="HTML", reply_markup=plain_markup(markup))
            return
        except BadRequest as exc:
            detail = str(exc).lower()
            if "not modified" in detail:
                return  # already rendered; no replacement message
            if "no text in the message" in detail:
                # A card that carries a picture cannot always become plain
                # text. Replace it, so its old buttons never stay behind.
                await context.bot.delete_message(state["chat_id"], mid_msg)
            elif "not found" not in detail:
                raise  # do not duplicate on formatting/permission failures
            state["action_msg_id"] = None
            state["over_msg_ids"] = [m for m in state.get("over_msg_ids", []) if m != mid_msg]
        # Network/flood errors propagate to the existing recovery path. They
        # are not evidence that the old message disappeared.
    await _new_action_message(context, state, text, keyboard, extras=extras,
                              blocks=blocks)


async def _post_tracked(context, state, text, keyboard=None, blocks=None, *, legacy=False,
                        commentary_refresh=None):
    """Post an over message (e.g. the summary) tracked for deletion next over."""
    if legacy:
        blocks, text = _with_match_controls(state, text, blocks, rows=keyboard or [])
        keyboard = None
    markup = InlineKeyboardMarkup(keyboard) if keyboard else None
    if legacy:
        # End-of-over reports keep their original HTML layout even when the
        # bot-wide transport would otherwise promote send_message to rich text.
        with R.legacy_delivery():
            sent = await context.bot.send_message(state['chat_id'], text,
                parse_mode="HTML", reply_markup=markup, disable_web_page_preview=True)
    else:
        sent = await R.send_rich_message(context.bot, state['chat_id'], blocks, text,
            reply_markup=markup)
    if sent and getattr(sent, "message_id", None):
        state.setdefault("over_msg_ids", []).append(sent.message_id)
        if legacy and commentary_refresh is not None:
            try:
                original_block, verified = commentary_refresh
                from services.tournament_commentary import eligible
                if (verified and eligible(state)
                        and verified[-1].over_number >= max(1, state["overs"]-5)):
                    state["commentary_recap_id"] = sent.message_id
                else:
                    state.pop("commentary_recap_id", None)
                _schedule_over_commentary_refresh(context, state, sent, text, markup,
                                                  original_block, verified)
            except Exception:
                logger.debug("Completed-over commentary scheduling unavailable", exc_info=True)
    return sent


def _miniapp_row(state):
    """The "View Match" button opens the SAME cricket arena Mini App used by
    /wpm and /wpmbot (scorecard, over-by-over commentary, playing XI), targeting
    THIS match_id — not just the bare app — so spectators land on the right board.

    Returns a plain ``list`` of rows, never the ``InlineKeyboardMarkup`` tuple:
    callers append their own rows to it (the Rematch button on a finished
    practice match), and ``tuple + list`` raises.
    """
    try:
        from services.match_broadcast import play_match_keyboard
        # A bot match started with "/lpbot app" is PLAYED from the Mini App
        # (bowler, approaches, new batsman, Impact Player); every other
        # over-by-over match is spectate-only there.
        label = "🎮 Play in Mini App" if _app_mode(state) else "📊 View Match"
        kb = play_match_keyboard(
            _display_match_id(state), chat_id=state.get("chat_id"),
            is_private=bool(state.get("is_private")), label=label)
        rows = [list(row) for row in kb.inline_keyboard] if kb else []
        if state.get("tournament_id") and not state.get("is_private"):
            from services.match_broadcast import _webapp_host
            host = _webapp_host()
            if host:
                rows.append([InlineKeyboardButton("🏏 Live scores & stats", url=f"{host}/stats")])
        return rows or None
    except Exception:
        logger.exception("cipl view-match button build failed")
        return None


def _impact_button(state, mid=None):
    """The Impact Player button, or None when neither side has a swap left.

    Shown while *either* captain still has one: the message is shared, so it
    cannot carry a per-viewer keyboard. Ownership is settled on the callback —
    whoever taps it gets their own side's picker (see _impact_guard).

    "Has one left" means unused *and* holding a substitute. A side with nobody
    outside its XI — a /cdraft squad is dealt exactly eleven — can never make
    the swap, so offering them a button whose only answer is "No substitutes
    available outside your Playing XI" is worse than not offering it.
    """
    if medical.pending(state):
        return None
    try:
        sides = [state.get("bat_team_id"), state.get("bowl_team_id")]
        bot_uid = state.get("bot_user_id") if _is_bot_match(state) else None
        if not any(impact_player.cipl_available_to(state, uid)
                   for uid in sides if uid is not None and uid != bot_uid):
            return None
        mid = mid if mid is not None else state.get("match_id")
        return InlineKeyboardButton("🔄 Impact Player",
                                    callback_data=f"cipl_imp_{mid}")
    except Exception:
        logger.exception("cipl impact-player button build failed")
        return None


def _between_overs_row(state, mid=None):
    """Tools for the over-summary and innings-break text."""
    return _view_and_impact_rows(state, mid) or None


# ════════════════════════════════════════════════════════════════════
# Inactivity timer for a waiting Approach pick
# ════════════════════════════════════════════════════════════════════

def _permanent_chat_error(exc):
    """Only explicit chat access failures; not missing individual messages."""
    from telegram.error import BadRequest, Forbidden
    detail = str(exc).casefold()
    return ((isinstance(exc, BadRequest) and "chat not found" in detail)
            or (isinstance(exc, Forbidden) and any(x in detail for x in
                ("bot was kicked", "bot was blocked", "bot is not a member",
                 "bot is not a participant", "chat not found"))))


def _flag_chat_unreachable(state, exc):
    if not _permanent_chat_error(exc) or state.get("played_via") == "webapp":
        return False
    state["recovery_quarantine"] = {
        "reason": "chat_unreachable", "chat_id": state.get("chat_id")}
    return True


def _cancel_timer(context, mid):
    context.bot_data.pop(f"cipl_timer_{mid}", None)
    if not getattr(context, "job_queue", None):
        return
    for name in (f"cipl_to_{mid}", f"cipl_remind_{mid}"):
        for j in context.job_queue.get_jobs_by_name(name):
            j.schedule_removal()


def _arm_timer(context, mid, expected_action):
    _cancel_timer(context, mid)
    if not getattr(context, "job_queue", None):
        return
    state = context.bot_data.get(_mem_key(mid)) or {}
    if state.get("recovery_quarantine"):
        return
    if state.get("innings") == 2 and _innings_quota_used(state):
        return
    token = object()
    context.bot_data[f"cipl_timer_{mid}"] = token
    data = {"mid": mid, "expected": expected_action, "timer_token": token,
            "turn_id": state.get("cipl_turn_id")}
    if CIPL_REMIND and CIPL_REMIND < CIPL_TIMEOUT:
        context.job_queue.run_once(
            _on_remind, CIPL_REMIND, name=f"cipl_remind_{mid}", data=data)
    context.job_queue.run_once(
        _on_timeout, CIPL_TIMEOUT, name=f"cipl_to_{mid}", data=data)


def timer_armed(context, mid):
    """True while this match has an inactivity timer scheduled.

    The timer is what drives a waiting turn to a conclusion, so its absence on a
    match that is sitting still is the signal that the flow has been dropped —
    a process restart (the jobs live in memory), a send that raised, a step that
    blew up between cancelling the old clock and arming the new one. The
    heartbeat uses this to decide whether a match needs resuming, so it never
    interrupts a turn that is still being counted down.
    """
    jq = getattr(context, "job_queue", None)
    if not jq:
        return False
    try:
        return bool(jq.get_jobs_by_name(f"cipl_to_{mid}"))
    except Exception:
        logger.exception("cipl timer lookup failed for match %s", mid)
        return False


# ── Automatic recovery (so a dropped prompt never needs a manual /rcl) ──
#
# Every pick in the over flow is shown by a Telegram send that can fail, and the
# callback that triggered it has already cancelled the previous clock. Without a
# retry the match simply stopped: no buttons in the chat, no timer to move it
# on, and the only way out was a captain typing /rcl. These retries re-send the
# outstanding prompt on the match's behalf.

CIPL_RECOVERY_DELAYS = (2.0, 5.0, 15.0, 45.0)
# After a save was refused as stale: the chat is showing (or just acted on) an
# older copy, so re-show the current pick straight away, delivered or not.
CIPL_STALE_RECOVERY_DELAYS = (0.5, 5.0, 15.0)


def _schedule_cipl_recovery(context, mid, delays=None, force=False):
    """Retry the outstanding prompt in the background. Idempotent per match.

    ``force`` re-sends it even when the saved state says a prompt was
    delivered — used when a newer snapshot has replaced the one the chat was
    working from.
    """
    if (context.bot_data.get(_mem_key(mid)) or {}).get("recovery_quarantine"):
        return None
    if delays is None:
        delays = CIPL_STALE_RECOVERY_DELAYS if force else CIPL_RECOVERY_DELAYS
    key = f"cipl_recovery_{'force_' if force else ''}{mid}"
    existing = context.bot_data.get(key)
    if existing is not None and not existing.done():
        return existing

    async def _runner():
        for delay in delays:
            await asyncio.sleep(delay)
            state = await _gs(context, mid)
            if not is_cipl_state(state) or state.get("recovery_quarantine"):
                return                      # match ended, cleared or quarantined
            if state.get("prompt_delivered") and not force:
                return                      # a prompt landed on its own
            try:
                if await cipl_resume(context, mid):
                    return
            except Exception:
                logger.exception("cipl recovery attempt failed for match %s", mid)

    try:
        task = asyncio.create_task(_runner(), name=key)
    except RuntimeError:
        logger.exception("cipl recovery could not be scheduled for match %s", mid)
        return None
    context.bot_data[key] = task

    def _clear(done_task):
        if context.bot_data.get(key) is done_task:
            context.bot_data.pop(key, None)

    task.add_done_callback(_clear)
    return task


async def _mark_prompt_delivered(context, mid, state, delivered, action):
    """Persist the outstanding pick, arm its clock, and retry a failed send.

    Called by every prompt in the over flow, on both the happy and the failed
    path. Arming the clock is deliberately NOT conditional on the send having
    worked: a match with no clock is a match that waits for someone to type
    /rcl, whereas a match whose prompt never arrived is one the retry below (and
    the timeout, which re-prompts rather than forfeiting an unseen turn) can
    still rescue.
    """
    from uuid import uuid4
    state["cipl_turn_id"] = uuid4().hex
    state["prompt_delivered"] = bool(delivered)
    if delivered:
        state.pop("recovery_quarantine", None)
    if state.get("recovery_quarantine"):
        _cancel_timer(context, mid)
        logger.warning("Match recovery quarantined: match=%s reason=chat_unreachable; checkpoint retained", mid)
        await _ss(context, mid, state, next_action=action)
        return
    await _ss(context, mid, state, next_action=action)
    _arm_timer(context, mid, action)
    if not delivered:
        _schedule_cipl_recovery(context, mid)


async def _recover_from_error(context, mid, where):
    """A step of the over flow raised — put the clock back and retry the prompt.

    Call from an ``except`` block. The pick that got us here has already been
    saved, so the resume re-reads the pointer and re-sends whatever is actually
    outstanding.
    """
    exc = sys.exc_info()[1]
    if isinstance(exc, StaleMatchState):
        # Not a failure: a newer snapshot was already saved (this step's copy
        # was dropped and _ss scheduled a resume from the newer one), or the
        # match was cleared (MatchCleared — nothing left to resume).
        logger.info("cipl: %s stopped for match %s — %s", where, mid, exc)
        return
    logger.exception("cipl: %s failed for match %s", where, mid)
    try:
        state = await _gs(context, mid)
        if is_cipl_state(state):
            state["prompt_delivered"] = False
            if _flag_chat_unreachable(state, exc) or state.get("recovery_quarantine"):
                _cancel_timer(context, mid)
                await _ss(context, mid, state)
                logger.warning("Match recovery quarantined: match=%s reason=chat_unreachable", mid)
                return
            await _ss(context, mid, state)
            if state.get("tournament_id") and state.get("innings") == 2 and _innings_quota_used(state):
                _cancel_timer(context, mid)
                _schedule_cipl_recovery(context, mid, force=True)
                return
        action = await _get_next_action(context, mid)
        if action and action != A_COMPLETED:
            _arm_timer(context, mid, action)
        _schedule_cipl_recovery(context, mid)
    except Exception:
        logger.exception("cipl: recovery scheduling failed for match %s", mid)


def _idle_actor(state, expected):
    """Return (idle_uid, idle_tg, idle_name, win_uid, win_tg, win_name) for a
    live-match timeout, based on whose turn it is to act."""
    if expected == A_PICK_CONCUSSION:
        incident = medical.pending(state) or {}
        if str(incident.get("user_id")) == str(state.get("bat_team_id")):
            expected = A_PICK_BAT_APPROACH
    if expected in (A_PICK_BAT_APPROACH, A_PICK_CIPL_NEW_BATSMAN,
                    # ISPL: the batting captain owns the 50-50 challenge and
                    # the batting powerplay (the tape ball is the bowling
                    # side's, so it falls through to the default below).
                    A_PICK_F50_OVER, A_PICK_F50_BOWLER, A_PICK_BATTING_PP):
        return (state.get("bat_team_id"), state.get("bat_user_tg"),
                state.get("bat_team_name", "Batting side"),
                state.get("bowl_team_id"), state.get("bowl_user_tg"),
                state.get("bowl_team_name", "Bowling side"))
    # Bowler pick or bowling-approach pick → the bowling side is on the clock.
    return (state.get("bowl_team_id"), state.get("bowl_user_tg"),
            state.get("bowl_team_name", "Bowling side"),
            state.get("bat_team_id"), state.get("bat_user_tg"),
            state.get("bat_team_name", "Batting side"))


def _odi_idle_turn(state, expected):
    if (not cipl_match.odi_approach.is_odi(state)
            or expected in (A_PICK_CONCUSSION, A_PICK_CIPL_NEW_BATSMAN)):
        return None
    return [expected, _idle_actor(state, expected)[1], state.get("innings"),
            state.get("current_over"), state.get("current_ball")]


def _odi_warning_count(state, turn):
    warning = state.get("odi_idle_warning") or {}
    return warning.get("count", 0) if warning.get("turn") == turn else 0


async def _send_odi_idle_warning(context, mid, state, expected, turn, seconds):
    count = _odi_warning_count(state, turn) + 1
    _, idle_tg, idle_name, _, _, _ = _idle_actor(state, expected)
    where = " in the Mini App" if _app_mode(state) else ""
    next_step = ("The match will be paused and saved."
                 if count == ODI_WARNING_COUNT else "The next warning will follow.")
    await context.bot.send_message(
        state["chat_id"],
        f"⏳ <b>ODI warning {count}/{ODI_WARNING_COUNT}</b>\n"
        f"{_mention(idle_tg, idle_name)}, play your turn{where} within "
        f"<b>{seconds} seconds</b>. {next_step}",
        parse_mode="HTML")
    state["odi_idle_warning"] = {"turn": turn, "count": count}
    await _ss(context, mid, state)


def _timer_matches_turn(state, data):
    """The same action name recurs every over; bind the clock to its prompt."""
    return state.get("cipl_turn_id") == data.get("turn_id")


async def _on_remind(context):
    d = context.job.data
    mid = d["mid"]
    expected = d["expected"]
    async with get_match_lock(mid):
        if "timer_token" in d and d["timer_token"] is not context.bot_data.get(f"cipl_timer_{mid}"):
            return
        if await _get_next_action(context, mid) != expected:
            return  # already acted — no nag
        state = await _gs(context, mid)
        if not state or not _timer_matches_turn(state, d):
            return
        if state.get("recovery_quarantine") or await asyncio.to_thread(_match_row_status, mid) not in ("active", "playing", "in_progress"):
            _cancel_timer(context, mid)
            return
        if _super_over_active(context, mid) or _innings_quota_used(state):
            return
        if not state.get("prompt_delivered", True):
            return  # no picker in the chat to be late for — see _on_timeout
        turn = _odi_idle_turn(state, expected)
        if turn is not None:
            if _odi_warning_count(state, turn) == 0:
                try:
                    await _send_odi_idle_warning(
                        context, mid, state, expected, turn, CIPL_TIMEOUT - CIPL_REMIND)
                except Exception:
                    logger.exception("ODI warning failed for match %s", mid)
            return
        _, idle_tg, idle_name, _, _, _ = _idle_actor(state, expected)
        secs = max(0, CIPL_TIMEOUT - CIPL_REMIND)
        prev = state.pop("action_remind_msg_id", None)
        if prev:
            try:
                await context.bot.delete_message(state["chat_id"], prev)
            except Exception:
                pass
        # A practice match against the bot costs nothing to walk away from, so
        # don't threaten a fine that will never be charged.
        where = " in the Mini App" if _app_mode(state) else ""
        if expected == A_PICK_CONCUSSION:
            nag = (f"🩺 {_mention(idle_tg, idle_name)}, choose your concussion "
                   f"substitute within <b>{secs} seconds</b>. The closest legal "
                   "reserve is selected automatically if you do not choose. No fine.")
        elif expected == A_PICK_CIPL_NEW_BATSMAN:
            nag = (f"⏳ {_mention(idle_tg, idle_name)}, pick your next batsman"
                   f"{where} within <b>{secs} seconds</b> — or the next in your "
                   f"batting order walks in.")
        elif _is_bot_match(state):
            nag = (f"⏳ {_mention(idle_tg, idle_name)}, you have "
                   f"<b>{secs} seconds</b> to play your turn{where} — or the "
                   f"practice match closes. No fine, it's just practice.")
        elif _saves_on_timeout(state):
            nag = (f"⏳ {_mention(idle_tg, idle_name)}, you have "
                   f"<b>{secs} seconds</b> to play your turn{where} — or the "
                   f"match is paused and saved (a second time-out forfeits it).")
        else:
            nag = (f"⏳ {_mention(idle_tg, idle_name)}, you have "
                   f"<b>{secs} seconds</b> to play your turn{where} — or you "
                   f"forfeit the match (−{CIPL_FORFEIT_COINS:,} 🪙 "
                   f"−{CIPL_FORFEIT_GEMS} 💎). <i>Need a break? /pause</i>")
        try:
            sent = await context.bot.send_message(
                state["chat_id"], nag, parse_mode="HTML")
            state["action_remind_msg_id"] = sent.message_id
            await _ss(context, mid, state)
        except Exception:
            logger.exception("cipl reminder send failed for match %s", mid)


async def _on_timeout(context):
    d = context.job.data
    mid = d["mid"]
    expected = d["expected"]
    async with get_match_lock(mid):
        if "timer_token" in d and d["timer_token"] is not context.bot_data.get(f"cipl_timer_{mid}"):
            return
        if await _get_next_action(context, mid) != expected:
            return  # the user already acted
        state = await _gs(context, mid)
        if not state or not _timer_matches_turn(state, d):
            return
        if state.get("recovery_quarantine") or await asyncio.to_thread(_match_row_status, mid) not in ("active", "playing", "in_progress"):
            _cancel_timer(context, mid)
            return
        if _super_over_active(context, mid) or _innings_quota_used(state):
            return
        if _is_dirty(context, mid):
            _arm_timer(context, mid, expected)
            return
        turn = _odi_idle_turn(state, expected)
        if "odi_turn" in d and d["odi_turn"] != turn:
            return
        # The prompt this clock was counting down never reached the chat —
        # there was nothing to tap, so nobody is idle. Re-send it and start the
        # turn properly instead of punishing a player for a failed send.
        if not state.get("prompt_delivered", True):
            logger.warning("cipl: timeout on an undelivered prompt for match %s "
                           "— re-sending it instead of forfeiting", mid)
            try:
                await _resume_locked(context, mid)
            except Exception:
                logger.exception("cipl timeout re-prompt failed for match %s", mid)
                _arm_timer(context, mid, expected)
            return
        if expected == A_PICK_CONCUSSION:
            try:
                await _clear_action_reminder(context, state)
                ok, _message = await _resolve_concussion(context, mid, state)
                if not ok and not timer_armed(context, mid):
                    await _prompt_concussion(context, mid, state)
            except Exception:
                await _recover_from_error(context, mid, "auto concussion substitute")
            return
        if expected == A_PICK_CIPL_NEW_BATSMAN:
            # Nobody is fined or forfeited for this one: the next batsman in
            # the order walks in and the over carries on.
            try:
                await _clear_action_reminder(context, state)
                await _send_in_batsman(context, mid, state, None)
            except Exception:
                await _recover_from_error(context, mid, "auto new batsman")
            return
        if expected in _ISPL_ACTIONS:
            # An ISPL tactical toggle. Nobody forfeits a match for not answering
            # one: the AI's choice is applied and the over carries on.
            _kind = {A_PICK_F50_OVER: PICK_F50_OVER,
                     A_PICK_F50_BOWLER: PICK_F50_BOWLER,
                     A_PICK_TAPE_OVER: PICK_TAPE_OVER,
                     A_PICK_BATTING_PP: PICK_BATTING_PP}[expected]
            try:
                await _clear_action_reminder(context, state)
                await _ispl_auto(context, mid, state, _kind)
            except Exception:
                await _recover_from_error(context, mid, "auto ISPL decision")
            return
        if turn is not None:
            try:
                if _odi_warning_count(state, turn) < ODI_WARNING_COUNT:
                    await _send_odi_idle_warning(
                        context, mid, state, expected, turn, ODI_WARNING_INTERVAL)
                else:
                    from handlers.cipl_pause import autosave_idle_match
                    if await autosave_idle_match(context, mid, state, expected):
                        return
            except Exception:
                logger.exception("ODI inactivity handling failed for match %s", mid)
            if getattr(context, "job_queue", None):
                context.job_queue.run_once(
                    _on_timeout, ODI_WARNING_INTERVAL, name=f"cipl_to_{mid}",
                    data={**d, "odi_turn": turn})
            return
        try:
            if _is_bot_match(state):
                await _close_idle_bot_match(context, mid, state)
            elif _saves_on_timeout(state):
                from handlers.cipl_pause import autosave_idle_match
                if not await autosave_idle_match(context, mid, state, expected):
                    # A refused/stale save is not proof of inactivity.
                    _schedule_cipl_recovery(context, mid, force=True)
            else:
                await _forfeit_live_match(context, mid, state, expected)
        except Exception:
            logger.exception("cipl timeout forfeit failed for match %s", mid)


def _saves_on_timeout(state):
    """A tournament match's first idle timeout saves it (see cipl_pause)."""
    try:
        from handlers.cipl_pause import saves_on_timeout
        return saves_on_timeout(state)
    except Exception:
        logger.exception("cipl: saves_on_timeout check failed")
        return False


async def _close_idle_bot_match(context, mid, state):
    """Retire an abandoned practice match — no forfeit, no fine, no winner.

    There is no human opponent and nothing was ever at stake, so an idle
    /lpbot or /ciplbot match is simply packed away and the chat freed.
    """
    _cancel_timer(context, mid)
    chat_id = state.get("chat_id")

    # Keep a copy so the player can pick the practice match up again later
    # (/continue) instead of starting over. Best-effort: a failed save only
    # means the old behaviour, a match that is simply closed.
    saved = False
    try:
        from services import saved_match_service as _svc
        na = await _get_next_action(context, mid)
        if _svc.is_saveable(state, na):
            await asyncio.to_thread(_svc.save_snapshot, mid, state, na,
                                    _svc.REASON_AUTO)
            saved = True
    except Exception:
        logger.exception("saving idle bot match %s failed", mid)

    prev = state.pop("action_remind_msg_id", None)
    if prev and chat_id is not None:
        try:
            await context.bot.delete_message(chat_id, prev)
        except Exception:
            pass
    try:
        await _delete_prev_over(context, state)
    except Exception:
        pass

    session = get_session()
    try:
        match = session.get(Match, mid)
        if match and match.status not in ("completed", "abandoned"):
            match.status = "abandoned"
            match.completed_at = datetime.utcnow()
            mark_end(match, END_AUTO)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("closing idle bot match %s failed", mid)
    finally:
        session.close()

    pinned = state.get("pinned_msg_id")
    if pinned and chat_id is not None:
        try:
            await context.bot.unpin_chat_message(chat_id, pinned)
        except Exception:
            pass

    if chat_id is not None:
        rows = _rematch_row(state)
        note = ""
        if saved:
            note = (f"\n💾 Saved where you left it — <code>/continue {mid}</code> "
                    f"picks it up again.")
            rows = [[InlineKeyboardButton("▶️ Continue",
                                          callback_data=f"svm_go_{mid}")]] + rows
        try:
            await context.bot.send_message(
                chat_id,
                "🤖 <b>Practice match closed</b>\n"
                "Nobody played a turn in time, so the bot has packed up. "
                "Nothing was lost — no fine, no stats." + note,
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(rows))
        except Exception:
            logger.exception("bot practice-match close notice failed for %s", mid)

    await _ss(context, mid, state, next_action=A_COMPLETED, force=True)
    cleanup_state(context, mid)
    release_match_lock(mid)


async def _forfeit_live_match(context, mid, state, expected):
    """Idle player forfeits a live match: they're fined and the opponent wins.

    The fine is burned rather than handed to the winner. Paying it across
    accounts made an idle "opponent" worth farming — sit out on an alt, collect
    on the main — so the win is the reward and the fine leaves the economy.
    """
    _cancel_timer(context, mid)
    (idle_uid, idle_tg, idle_name,
     win_uid, win_tg, win_name) = _idle_actor(state, expected)
    chat_id = state.get("chat_id")

    from services.activity_service import log_activity
    from services.saved_match_service import save_forfeit_snapshot
    session = get_session()
    try:
        match = session.get(Match, mid, with_for_update=True)
        if not match or match.status not in ("active", "playing", "in_progress"):
            return
        from services.saved_match_service import idle_turn_matches
        if not idle_turn_matches(session, mid, state, expected):
            logger.info("cipl: ignored stale forfeit for match %s", mid)
            _schedule_cipl_recovery(context, mid, force=True)
            return
        saved = save_forfeit_snapshot(session, match, state, expected)
        match.status = "completed"
        match.completed_at = datetime.utcnow()
        mark_end(match, END_AUTO)
        match.winner_id = win_uid
        match.loser_id = idle_uid
        match.margin_type = "forfeit"
        match.margin_value = 0
        # CL Tour: a forfeit decides the match, so record it for the series too
        # (otherwise the slot stays 'playing' and the tour stalls).
        if isinstance(state, dict) and state.get("cl_tour_match_id") and win_uid:
            try:
                from services.cl_tour_service import record_cl_match_result
                # Savepoint-isolate this best-effort write: if its flush fails it
                # must not leave the session inactive and break the main commit.
                with session.begin_nested():
                    record_cl_match_result(session, state["cl_tour_match_id"], win_uid)
            except Exception:
                logger.exception("CL tour forfeit recording failed for %s", mid)
        if state.get("t20_championship") and win_uid:
            from services import t20_championship
            t20_championship.record_played(session, state, winner_user_id=win_uid, forfeit=True)
        from services.match_handover import controller_uid
        idle_user = session.get(User, controller_uid(state, idle_uid)) if idle_uid else None
        win_user = session.get(User, win_uid) if win_uid else None
        if idle_user and not state.get("restored_from_forfeit") and not state.get("warmup"):
            charged_coins = min(idle_user.total_coins or 0, CIPL_FORFEIT_COINS)
            charged_gems = min(idle_user.total_gems or 0, CIPL_FORFEIT_GEMS)
            idle_user.total_coins = (idle_user.total_coins or 0) - charged_coins
            idle_user.total_gems = (idle_user.total_gems or 0) - charged_gems
            log_activity(session, idle_user.id, "cipl_forfeit",
                         f"Forfeited match #{mid} (inactivity): -{charged_coins} coins, -{charged_gems} gems",
                         coins_change=-charged_coins, gems_change=-charged_gems)
            if win_user:
                log_activity(session, win_user.id, "cipl_forfeit_win",
                             f"Opponent forfeited match #{mid} — win by forfeit",
                             coins_change=0, gems_change=0)
        else:
            charged_coins = charged_gems = 0
        # A forfeit doesn't record a tournament result, so free the reserved
        # fixture (live → scheduled) — otherwise that pairing could never replay.
        rfx = state.get("reserved_fixture_id") if isinstance(state, dict) else None
        if rfx:
            try:
                from services import league_schedule_service
                league_schedule_service.release_fixture(session, rfx, match_id=mid)
            except Exception:
                logger.exception("releasing reserved fixture failed for match %s", mid)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("cipl forfeit economy failed for match %s", mid)
        _arm_timer(context, mid, expected)
        return
    finally:
        session.close()

    try:
        await _clear_action_reminder(context, state)
        await _delete_prev_over(context, state)
    except Exception:
        logger.debug("Could not clear forfeited match buttons for %s", mid, exc_info=True)

    if chat_id is not None:
        saved_note = (f"\n💾 Match #{mid} is in /saved for admin restoration."
                      if saved else "")
        try:
            await context.bot.send_message(
                chat_id,
                f"⌛ <b>Match forfeited</b>\n"
                f"{_mention(idle_tg, idle_name)} didn't play in time.\n"
                f"🏆 {_mention(win_tg, win_name)} wins!\n"
                + ("🔥 It was a warm-up, so there is no fine. /warmup starts it again." if state.get("warmup") else
                   f"⚠️ Fine: −{charged_coins:,} 🪙 −{charged_gems} 💎") + saved_note,
                parse_mode="HTML")
        except Exception:
            logger.exception("cipl forfeit announce failed for match %s", mid)

    from services import live_match_centre as centre
    if centre.eligible(state):
        await centre.finish(context, state, f"{win_name} wins by forfeit · tournament result not recorded")
        if state.get("pinned_msg_id"):
            try:
                await context.bot.unpin_chat_message(chat_id, state["pinned_msg_id"])
            except Exception:
                pass
    await _ss(context, mid, state, next_action=A_COMPLETED, force=True)
    cleanup_state(context, mid)
    release_match_lock(mid)


# ════════════════════════════════════════════════════════════════════
# Toss (run "exactly like the current system")
# ════════════════════════════════════════════════════════════════════

async def cipl_coin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """cipl_coin_{heads|tails}_{draft_id} — the guest calls the toss."""
    q = update.callback_query
    try:
        _, _, call, draft_id = q.data.split("_")
        draft_id = int(draft_id)
    except Exception:
        await q.answer("Invalid toss call.", show_alert=True)
        return
    draft = context.bot_data.get(_draft_key(draft_id))
    if not draft or draft.get("turn") != "complete":
        await q.answer("This toss is no longer active.", show_alert=True)
        return
    if call not in ("heads", "tails"):
        await q.answer("Invalid call.", show_alert=True)
        return
    if draft.get("toss_winner_side") or draft.get("coin_flipping"):
        await q.answer("Toss already done.", show_alert=True)
        return
    # The guest calls the toss — except vs the bot, where the guest IS the bot,
    # so the caller is the (only) human in the match.
    vs_bot = bool(draft.get("vs_bot"))
    caller_tg = draft.get("host_tg_id") if vs_bot else draft.get("target_tg_id")
    if q.from_user.id != caller_tg:
        await q.answer(
            "Only you can call this toss!" if vs_bot
            else "Only the guest calls the toss!", show_alert=True)
        return
    # Lock synchronously BEFORE the async coin animation. The flip plays over
    # several Telegram edits, during which the Heads/Tails buttons still look
    # tappable; without this lock a racing double-tap would spawn a second coin
    # flip and a second result keyboard for the wrong side.
    draft["coin_flipping"] = True
    try:
        await q.answer()
        from services.match_broadcast import run_coin_toss, reveal_toss_result
        coin, won = await run_coin_toss(
            lambda t: q.edit_message_text(t, parse_mode="HTML"), call)
    except Exception:
        # The flip never produced a result — release the lock so the guest can
        # call again instead of being stuck behind "Toss already done."
        draft["coin_flipping"] = False
        logger.exception("/cipl coin flip failed for draft %s", draft_id)
        await q.answer("Toss failed — call it again.", show_alert=True)
        return
    # ``won`` is from the CALLER's point of view, and the caller is the guest in
    # a normal match but the host vs the bot.
    caller_side = "host" if vs_bot else "target"
    other_side = "target" if vs_bot else "host"
    winner_side = caller_side if won else other_side
    winner_tg = draft.get(f"{winner_side}_tg_id")
    winner_name = (draft.get(winner_side) or {}).get("name", "Winner")

    # Vs the bot, a bot toss win is decided right here — it elects bat or bowl
    # at random and the Playing XI selection opens. No keyboard is posted, so
    # there is nothing stale for the human to tap.
    bot_won = vs_bot and winner_side == "target"
    if bot_won:
        from services import bot_captain
        decision = bot_captain.elect_toss_decision()
        revealed = await reveal_toss_result(lambda: q.edit_message_text(
            toss_reveal_text(coin, call, winner_tg, winner_name, vs_bot=vs_bot, decision=decision),
            parse_mode="HTML"))
        if revealed:
            draft["toss_winner_side"] = winner_side
            from handlers.challenge import _after_toss_decided
            await _after_toss_decided(context, draft, draft_id, q.message,
                                      decision)
            return
    else:
        # The reveal is the critical edit: if it fails the toss is left frozen on
        # a mid-flip frame. Retry it, and only mark the winner once it actually
        # lands — otherwise release the lock so the caller can try again.
        from handlers.challenge import toss_decision_buttons
        choices = toss_decision_buttons(lambda label, decision: InlineKeyboardButton(
            label, callback_data=f"cipl_toss_{decision}_{draft_id}_{winner_side}"))
        revealed = await reveal_toss_result(lambda: q.edit_message_text(
            toss_reveal_text(coin, call, winner_tg, winner_name, vs_bot=vs_bot),
            parse_mode="HTML", reply_markup=InlineKeyboardMarkup(choices)))
    if not revealed:
        # The animation edits already stripped the Heads/Tails keyboard, so a
        # bare alert would leave the guest with no button to retry. Clear the
        # lock and post a fresh toss-call prompt so the toss can actually resume.
        draft["coin_flipping"] = False
        logger.warning("/cipl toss reveal failed for draft %s — reprompting", draft_id)
        await q.answer("Toss hiccup — call it again below.", show_alert=True)
        caller = draft.get(caller_side) or {}
        try:
            await context.bot.send_message(
                q.message.chat_id,
                f"🪙 <b>TOSS</b>\n"
                f"{_mention(caller.get('tg_id'), caller.get('name') or 'Player')}, "
                f"call the coin again:",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("Heads", callback_data=f"cipl_coin_heads_{draft_id}"),
                    InlineKeyboardButton("Tails", callback_data=f"cipl_coin_tails_{draft_id}"),
                ]]))
        except Exception:
            logger.exception("/cipl toss re-prompt failed for draft %s", draft_id)
        return
    draft["toss_winner_side"] = winner_side
    # The toss now opens the setup (the XI selection follows it), so the
    # winner's Bat/Bowl choice is on the same clock as every other setup step.
    try:
        from handlers.challenge import _arm_selection_timer
        await _arm_selection_timer(context, draft, [winner_tg], "toss")
    except Exception:
        logger.debug("/cipl toss timer re-arm failed", exc_info=True)


def toss_reveal_text(coin, call, winner_tg, winner_name, *, vs_bot=False, decision=None):
    who = "you" if vs_bot else "guest"
    text = f"🪙 The coin lands on <b>{coin.upper()}</b>"
    if call:
        text += f" — {who} called <b>{call.upper()}</b>"
    winner = _mention(winner_tg, html.escape(winner_name or "Winner"))
    if decision:
        return (text + f".\n\n🤖 <b>Bot</b> won the toss and elected to <b>{decision.upper()}</b> first."
                "\n\nNow pick your Playing XI below 👇")
    return text + f".\n\n🏆 {winner} won the toss. Choose:"


def toss_elected_text(winner_tg, winner_name, decision, *, standalone=False, named=False):
    selection = "3 batters and 2 bowlers" if standalone else "Playing XIs"
    return (f"✅ {_mention(winner_tg, html.escape(winner_name or 'Winner'))} won the toss and elected to "
            f"<b>{decision.upper()}</b> first.\n\n" + ("The Playing XIs are below 👇" if named else f"Now pick your {selection} below 👇"))


async def cipl_toss_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """cipl_toss_{bat|bowl}_{draft_id}_{winner_side} — winner elects, then both
    sides pick their Playing XI (the toss comes BEFORE the XI selection). The
    match launches later from the MATCH READY card's Start Match button."""
    q = update.callback_query
    try:
        _, _, decision, draft_id, winner_side = q.data.split("_")
        draft_id = int(draft_id)
    except Exception:
        await q.answer("Invalid toss decision.", show_alert=True)
        return
    draft = context.bot_data.get(_draft_key(draft_id))
    if not draft or draft.get("turn") != "complete":
        await q.answer("This toss is no longer active.", show_alert=True)
        return
    if decision not in ("bat", "bowl") or winner_side not in ("host", "target"):
        await q.answer("Invalid decision.", show_alert=True)
        return
    # Trust only the toss winner actually recorded after the coin animation.
    if winner_side != draft.get("toss_winner_side"):
        await q.answer("That toss result is stale. Use the latest buttons.",
                       show_alert=True)
        return
    # A duplicate tap must not re-open the XI selection — acknowledge quietly.
    if draft.get("toss_decision"):
        await q.answer("Toss already decided. The Playing XIs are below 👇" if draft.get("named_teams")
                       else "Toss already decided — pick your Playing XI below 👇")
        return
    winner_tg = draft.get(f"{winner_side}_tg_id")
    if q.from_user.id != winner_tg:
        await q.answer("Toss winner only.", show_alert=True)
        return
    # Set synchronously (before any await) so a racing double-tap is refused.
    draft["toss_decision"] = decision
    await q.answer()
    winner_name = (draft.get(winner_side) or {}).get("name", "Winner")
    try:
        await q.edit_message_text(
            toss_elected_text(winner_tg, winner_name, decision, standalone=draft.get("standalone_super_over"),
                              named=draft.get("named_teams")),
            parse_mode="HTML")
    except Exception:
        logger.warning("/cipl toss result edit failed for draft %s — "
                       "moving on to the XIs anyway", draft_id, exc_info=True)
    from handlers.challenge import _after_toss_decided
    await _after_toss_decided(context, draft, draft_id, q.message, decision)


async def start_match_launch(context, q, draft, draft_id):
    """Launch the match from the MATCH READY card's Start Match tap.

    The toss is already decided (``toss_decision`` / ``toss_winner_side`` on the
    draft) and both XIs are confirmed. Also heals a launch that committed a Match
    row but never reached the board, so a retry tap on Start Match works.
    """
    decision = draft.get("toss_decision")
    winner_side = draft.get("toss_winner_side")
    # A duplicate tap (the impatient host double-tapping while the first tap is
    # still finalising, or tapping a stale button after the match began) must NOT
    # fire an alarming "Match already started" popup. Acknowledge it with a quiet
    # toast instead; the real match is proceeding on the board below.
    if draft.get("launch_in_progress"):
        await q.answer("Starting the match…")
        return
    if draft.get("match_launched"):
        if draft.get("standalone_super_over"):
            from handlers.super_over import resume_super_over
            live = context.bot_data.get(f"so_{draft['match_id']}")
            await q.answer("Super Over already started — play below 👇" if live
                           else "This Super Over has ended. Start a new challenge.")
            if live:
                await resume_super_over(context, draft["match_id"])
            return
        # `match_launched` only proves a Match row was COMMITTED — not that the
        # board ever reached the chat. Check the live state before claiming it
        # started, and heal whichever half is broken.
        state = await _live_cipl_state(context, draft)
        if state is not None:
            await q.answer("Match already started — play on the board below 👇")
            # No action message means the prompt never landed (or was deleted):
            # put the board back in front of them.
            if not state.get("action_msg_id") and is_cipl_state(state):
                await cipl_resume(context, draft["match_id"])
            return
        # Committed but never playable: clear the wreckage — the cancelled row
        # also frees the per-chat and per-player active-match gates — so the
        # launch below can proceed.
        await _abandon_failed_launch(context, draft)
    await _launch_after_toss(context, q, draft, draft_id, decision, winner_side)


async def _live_cipl_state(context, draft):
    """The saved state of this draft's launched match, or None if it isn't playable.

    "Playable" means a Challenge League state exists for the committed match id
    and the match has not already finished. Used to tell a genuine double-tap
    ("the match IS running, look below") apart from a launch that committed a
    Match row and then died before the board appeared.
    """
    mid = draft.get("match_id")
    if not mid:
        return None
    try:
        state = await _gs(context, mid)
        if not is_cipl_state(state) and (state or {}).get("mode") != "mtest":
            return None
        if await _get_next_action(context, mid) == A_COMPLETED:
            return None
        return state
    except Exception:
        logger.exception("cipl launch health check failed for match %s", mid)
        return None


def _cancel_orphan_match_row(mid):
    """Blocking: cancel a Match that committed but never became playable.

    Also releases anything the launch reserved on the way in — a tournament
    fixture (live → scheduled) and a CL Tour slot (playing → pending) — so the
    same pairing can be replayed instead of being burned by a launch that never
    produced a single ball.
    """
    session = get_session()
    try:
        match = session.get(Match, mid)
        if not match or match.status not in ("active", "playing", "in_progress"):
            return
        match.status = "cancelled"
        mark_end(match, END_AUTO)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("cancelling orphan cipl match %s failed", mid)
    finally:
        session.close()


def _release_launch_reservations(draft):
    """Blocking: hand back the fixture / tour slot a failed launch reserved."""
    fixture_id = draft.get("reserved_fixture_id")
    tour_match_id = draft.get("cl_tour_match_id")
    championship = draft.get("t20_championship")
    warmup = draft.get("warmup")
    if not fixture_id and not tour_match_id and not ((championship or warmup) and draft.get("match_id")):
        return
    session = get_session()
    try:
        if fixture_id:
            from services import league_schedule_service
            league_schedule_service.release_fixture(session, fixture_id, match_id=draft.get("match_id"))
        if tour_match_id:
            from services.cl_tour_service import unlink_match_from_cl_tour
            unlink_match_from_cl_tour(session, tour_match_id)
        if championship and draft.get("match_id"):
            from services import t20_championship
            t20_championship.release(session, championship["fixture_id"], draft["match_id"])
        if warmup and draft.get("match_id"):
            from services import warmups
            warmups.release(session, warmup["id"], draft["match_id"])
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("releasing cipl launch reservations failed")
    finally:
        session.close()


async def _abandon_failed_launch(context, draft):
    """Undo a launch that committed a Match row but never reached the board.

    Leaves the draft in the state it was in just before the winner tapped, so
    the very next Bat/Bowl tap replays the launch cleanly: the Match row is
    cancelled (freeing the per-chat and per-player active-match gates that would
    otherwise reject the retry with "A match is already active in this chat"),
    the half-written match state is dropped, and the reservations are handed
    back.
    """
    mid = draft.get("match_id")
    if mid:
        try:
            cleanup_state(context, mid)
            release_match_lock(mid)
        except Exception:
            logger.exception("clearing dead cipl state failed for match %s", mid)
        await asyncio.to_thread(_cancel_orphan_match_row, mid)
    await asyncio.to_thread(_release_launch_reservations, draft)
    draft["match_id"] = None
    draft["match_launched"] = False
    draft["launch_in_progress"] = False
    draft.pop("reserved_fixture_id", None)


async def _launch_after_toss(context, q, draft, draft_id, decision, winner_side):
    """Create the Match row and hand off to the over-by-over flow.

    Shared by the human "Bat First / Bowl First" tap and the bot's automatic
    election vs /ciplbot, so both routes get the same concurrency gates, the same
    double-tap guards and the same launch.
    """
    # Guard the bot path too: it reaches here without going through the button
    # checks above, and a hiccup-retried toss must not launch twice.
    if draft.get("launch_in_progress") or draft.get("match_launched"):
        return

    async def _fail(msg):
        """Tell the player why the launch didn't happen.

        The human Bat/Bowl route reaches here with the callback query still
        unanswered, so an alert is the right surface. The bot-elects route was
        already answered back in ``cipl_coin_callback``, where a second answer is
        rejected — without the fallback those failures would be silent and leave
        a dead toss message on screen.
        """
        try:
            await q.answer(msg, show_alert=True)
            return
        except Exception:
            logger.debug("toss failure alert rejected (query already answered)",
                         exc_info=True)
        try:
            await context.bot.send_message(draft["chat_id"], f"⚠️ {msg}")
        except Exception:
            logger.exception("toss failure notice failed for draft %s", draft_id)

    # Lock synchronously BEFORE the (slow) DB work that builds and commits the
    # match. Launching involves several queries + a commit, during which the
    # Bat/Bowl buttons still look tappable; without this lock an impatient winner
    # who taps again would either race a second launch or, once the first finished,
    # get the alarming "Match already started" alert even though their first tap
    # is what actually started the match.
    #
    # Use a dedicated in-progress flag rather than `match_launched`: the draft
    # expiry job (`_expire_challenge_draft`) keys off `match_launched` to decide
    # whether the chat is still owned by setup, so `match_launched` must stay
    # false until the Match row actually commits. The in-progress flag is cleared
    # in `finally`, so a failed/aborted launch can be retried.
    draft["launch_in_progress"] = True
    handoff_ready = False
    # Acquire the session INSIDE the try so that if get_session() itself fails the
    # finally still runs and releases launch_in_progress — otherwise the draft
    # would be stuck rejecting every retry.
    session = None
    try:
        session = get_session()
        host = session.get(User, draft["host_user_id"])
        target = session.get(User, draft["target_user_id"])
        if not host or not target:
            await _fail("Players no longer exist.")
            return

        # A saved setup can outlive an admin's access change. This launch also
        # serves automatic bot elections, so recheck both users before making
        # a Match even when no restricted user pressed the latest button.
        from services import tournament_only_service
        official = bool(draft.get("is_tournament") and draft.get("tournament_id"))
        if not official and any(tournament_only_service.is_restricted(
                user, session=session) for user in (host, target)):
            from handlers.challenge import (
                _cancel_selection_jobs, _clear_selection_reminder,
                _release_draft_chat_lock,
            )
            _release_draft_chat_lock(context.bot_data, draft)
            context.bot_data.pop(_draft_key(draft_id), None)
            _cancel_selection_jobs(context, draft_id)
            jq = getattr(context, "job_queue", None)
            if jq:
                for job in jq.get_jobs_by_name(f"cl_draft_{draft_id}"):
                    job.schedule_removal()
            draft["sel_awaiting"] = []
            draft["turn"] = "cancelled"
            await _clear_selection_reminder(context, draft)
            await _fail(
                "Match cancelled: a player has tournament-only access. "
                "Play official tournament fixtures with /lptour or your "
                "league's tournament command.")
            return

        # Final concurrency gate at the commit point: one game per chat and one
        # match per player (any game mode). Guards against a race where either
        # side started another match while this Challenge League toss was open.
        from handlers.match import (
            _active_match_in_chat, _active_match_for_user, _active_cric_match_in_chat,
        )
        if _active_match_in_chat(session, draft["chat_id"]) \
                or _active_cric_match_in_chat(session, draft["chat_id"]):
            await _fail("A match is already active in this chat.")
            return
        # The bot opponent is a single shared User row that is a participant in
        # every concurrent practice match, so checking it here would block the
        # second one. Only the humans are gated.
        human_ids = [host.id] if draft.get("vs_bot") else [host.id, target.id]
        if any(_active_match_for_user(session, uid, include_events=True) for uid in human_ids):
            await _fail(
                "A player is already in another active match — finish it first.")
            return

        winner = target if winner_side == "target" else host
        loser = host if winner_side == "target" else target
        if decision == "bat":
            bat_user, bowl_user = winner, loser
        else:
            bowl_user, bat_user = winner, loser

        host_id = host.id
        host_team = draft.get("host_team")
        target_team = draft.get("target_team")
        bat_is_host = bat_user.id == host_id
        bat_team_name = host_team if bat_is_host else target_team
        bowl_team_name = target_team if bat_is_host else host_team

        # Coloured marker + short code for the broadcast-style scorecard card.
        # The draft's own team_codes map wins where it has an entry: a league
        # builds that map with this very resolver (so it changes nothing there),
        # while a mode that invents its team names — /cdraft's "Shanka Draft XI"
        # — can supply a code a person recognises instead of the initials the
        # resolver would derive from it.
        # /cipl multi: the two teams come from different leagues, so each is
        # resolved against its own side's league.
        from handlers.challenge import _side_league_key, _side_team_id
        league_key = draft.get("league_key")
        bat_side, bowl_side = ("host", "target") if bat_is_host else ("target", "host")
        draft_codes = draft.get("team_codes") or {}
        bat_team_code, bat_team_emoji = _resolve_team_identity(
            bat_team_name, _side_league_key(draft, bat_side), session,
            team_id=_side_team_id(draft, bat_side))
        bowl_team_code, bowl_team_emoji = _resolve_team_identity(
            bowl_team_name, _side_league_key(draft, bowl_side), session,
            team_id=_side_team_id(draft, bowl_side))
        bat_team_code = draft_codes.get(bat_team_name) or bat_team_code
        bowl_team_code = draft_codes.get(bowl_team_name) or bowl_team_code

        from handlers.challenge import _challenge_xi_args, refresh_challenge_xi_rules

        if draft.get("standalone_super_over") or draft.get("mode") in ("cdraft", "auction_league"):
            bat_xi = build_xi_from_draft(session, draft, bat_side)
            bowl_xi = build_xi_from_draft(session, draft, bowl_side)
        else:
            refresh_challenge_xi_rules(session, draft, "host")
            if draft.get("multi"):
                refresh_challenge_xi_rules(session, draft, "target")
            try:
                bat_xi = build_xi_from_draft(
                    session, draft, bat_side, xi_args=_challenge_xi_args(draft, bat_side))
                bowl_xi = build_xi_from_draft(
                    session, draft, bowl_side, xi_args=_challenge_xi_args(draft, bowl_side))
            except ValueError as error:
                await _fail(f"{error} Restart the challenge to choose a legal XI.")
                return

        # ── Challenge League Tournament tagging ──
        # An official tournament match is recorded against the active tournament.
        # The same two teams may meet any number of times in a tournament.
        tournament_id = None
        season_number = None
        if draft.get("is_tournament") and draft.get("tournament_id"):
            tid = draft.get("tournament_id")
            from services.challenge_squad import team_id_for_players
            from handlers.challenge import _challenge_xi_selection
            from models import Tournament as _Tourn
            _tour = session.get(_Tourn, int(tid))
            host_cid, target_cid = [team_id_for_players(
                session, _challenge_xi_selection(draft, side).get("player_ids", []),
                _tour.league_id if _tour else None)
                for side in ("host", "target")]
            if host_cid is None or target_cid is None:
                await _fail("Playing XI no longer matches the tournament squads — restart the challenge.")
                return
            # The XI was picked against the injury list as it stood then. If a
            # knock landed since (the team finished another fixture in the
            # meantime), the injured player must not walk out — checked here,
            # before the fixture is reserved, so a refusal leaves nothing held.
            for _side, _cid in (("host", host_cid), ("target", target_cid)):
                _hurt = _injured_ids_for_draft(session, draft, _cid)
                _picked = {int(pid) for pid in
                           _challenge_xi_selection(draft, _side).get("player_ids", [])}
                if _hurt & _picked:
                    await _fail("🚑 A player in your Playing XI was injured after "
                                "the XI was picked. Restart the challenge and "
                                "pick a fit XI.")
                    return
            tournament_id = tid
            season_number = _tour.season_number if _tour else None
            draft["tournament_team_by_user"] = {host.id: host_cid, target.id: target_cid}
            # For a fixture-gated tournament, atomically reserve this pair's open
            # fixture (scheduled → live) so a concurrent draft in another chat can't
            # play the same fixture. find_open_fixture later fills the 'live' row.
            from services import league_schedule_service as _lss
            draft["mid_match_injury_chance"] = medical.chance_for(_tour)
            if _tour and not draft.get("warmup") and _lss.requires_fixture(session, _tour):
                if draft.get("told_fixture_id"):
                    # The captains were told the pitch of one fixture. The same pair
                    # may have another open one, at the other side's ground.
                    _open = _lss.fixture_for_pair(session, tid, host_team, target_team)
                    if _open is None or _open.id != draft["told_fixture_id"]:
                        await _fail("The fixture you set up has been played or changed. "
                                    "Restart the challenge to see the right pitch.")
                        return
                from services import home_ground as _home_ground
                _fx = _lss.reserve_fixture_by_names(session, tid, host_team, target_team)
                if not _fx:
                    await _fail(
                        "That fixture has already been taken or played. Restart and "
                        "pick a scheduled opponent.")
                    return
                try:
                    draft["home_ground"] = _home_ground.take(session, _tour, _fx)
                except _home_ground.Refused as exc:
                    session.rollback()          # the fixture is open again, to be played later
                    await _fail(str(exc))
                    return
                draft["reserved_fixture_id"] = _fx.id
                from services.tournament_match_settings import apply_to_draft
                apply_to_draft(session, _fx, draft)
                # The fixture's ground (home stadium / tournament list) is where
                # this match is played — and what the Conditions Engine plays.
                try:
                    from services.tournament_stadiums import kickoff_stadium
                    _ground = kickoff_stadium(session, _fx)
                    if _ground:
                        draft["stadium"] = _ground
                except Exception:
                    logger.exception("Could not read the fixture's stadium")
                # The fixture is the authority on its surface. Setup already
                # announced this pitch, but re-read it from the row we actually
                # reserved so the match can never be played on a pitch the
                # fixture didn't fix (an admin edit between setup and the toss,
                # or a second open fixture for the same pair).
                if _lss.pitch_locked(_tour) and (_fx.pitch_type or "").strip():
                    locked = _fx.pitch_type.strip()
                    if locked != draft.get("pitch_type"):
                        # Regenerate the conditions too — they are derived from
                        # the surface, and a stale set would have the live match
                        # playing one pitch while the weather models another.
                        try:
                            from services.pitch_report import build_pitch_report
                            _, draft["conditions"] = build_pitch_report(locked, day_night=draft.get("fixture_day_night"), ground=draft["home_ground"])
                        except Exception:
                            logger.exception("Could not rebuild conditions for "
                                             "the fixture's locked pitch")
                            draft["conditions"] = {}
                    draft["pitch_type"] = locked
                    draft["pitch_locked"] = True

        # Impact Player substitute pools, snapshotted now — the draft is gone by
        # the time an over is bowled. See services/impact_player.py.
        if draft.get("standalone_super_over"):
            from handlers.super_over_squad import valid_squad
            from handlers.challenge import _challenge_xi_selection
            if any(len(xi) != 5 or not valid_squad(_challenge_xi_selection(draft, side))
                   for side, xi in ((bat_side, bat_xi), (bowl_side, bowl_xi))):
                await _fail("Select exactly three batters and two bowlers per team before starting.")
                return
            bat_bench, bowl_bench = [], []
        else:
            bat_bench = build_bench_from_draft(session, draft, bat_side)
            bowl_bench = build_bench_from_draft(session, draft, bowl_side)
        # Snapshot explicitly catalogued gender at match launch (including the
        # Impact benches). Never infer it from a player's name.
        if tournament_id is not None:
            try:
                from models import Player
                spare = [p for s in (draft.get("xi_selections") or {}).values() for p in s.get("spare") or []]
                participants = [*bat_xi, *bowl_xi, *bat_bench, *bowl_bench, *spare]
                ids = {p["player_id"] for p in participants if p.get("player_id") is not None}
                with session.begin_nested():
                    genders = dict(session.query(Player.id, Player.gender).filter(Player.id.in_(ids)).all()) if ids else {}
                for p in participants:
                    if not p.get("gender") and p.get("player_id") in genders:
                        p["gender"] = genders[p["player_id"]]
            except Exception:
                logger.exception("Could not snapshot tournament card gender; leaving it unknown")
        if len(bat_xi) < 2 or len(bowl_xi) < 2:
            await _fail("Playing XI missing — restart the challenge.")
            return
        # Balance the tie: compress the two squads' rating gap so a lopsided
        # draft doesn't turn into a blowout (applied once; carried into both
        # innings via the stored XIs). Card ratings are left untouched — only
        # the engine's working numbers move.
        gap_shift = _compress_team_gap(bat_xi, bowl_xi)
        if gap_shift:
            logger.info("/cipl balancing applied ±%.2f to the engine ratings of "
                        "match %s; card ratings unchanged", gap_shift, draft_id)

        # Capture all primitives BEFORE the session closes (avoid detached ORM).
        bat_info = SimpleUser(bat_user.id, bat_user.telegram_id,
                              bat_user.username, bat_user.first_name)
        bowl_info = SimpleUser(bowl_user.id, bowl_user.telegram_id,
                               bowl_user.username, bowl_user.first_name)
        winner_tg_val = winner.telegram_id

        # Challenge League is 20 units — either 20 overs (T20) or 20 sets of 5
        # balls (The Hundred). The per-league format is cached on the draft at
        # XI selection; default to the over-based format if it is missing.
        overs = CIPL_OVERS
        ball_format = draft.get("ball_format", "T20")
        odi_settings = draft.get("odi_settings")
        # A friendly can be shorter (/cipl 6) or longer (/cipl 50, an ODI), and
        # a tournament plays whatever length it was created at — the admin
        # panel has always offered T20, List A (50), T10 and a custom 1-50, but
        # this used to force every fixture to twenty, so a "List A" tournament
        # was a T20 with the wrong label. CL Tour and The Hundred keep their
        # fixed lengths.
        length = draft.get("tournament_overs") or draft.get("overs")
        if (length and ball_format in ("T20", "ODI")
                and not draft.get("cl_tour_id")):
            from services.match_formats import CUSTOM_OVERS_MAX, ball_format_for_overs
            overs = max(1, min(CUSTOM_OVERS_MAX, int(length)))
            # The over count owns the engine, so a draft that lost its ODI
            # label (or carries one for a short match) is corrected here rather
            # than playing 50 overs on T20 rates.
            ball_format = ball_format_for_overs(overs)
        from handlers.challenge import is_street_draft
        street = is_street_draft(draft)
        if street:
            # ISPL is ten six-ball overs, whatever length the command or the
            # league config asked for (§26). The street rules themselves ride
            # on the match state, not on ball_format — see build_cipl_state.
            overs, ball_format, odi_settings = ispl_league.OVERS, "T20", None
        if ball_format == "ODI" and not odi_settings:
            # The command mints and verifies these; a draft without them (an
            # older draft, or a league whose format is ODI) gets a fresh read.
            from engine.realism import odi as _odi
            try:
                odi_settings = _odi.new_settings()
            except _odi.ODIUnavailable as exc:
                await _fail(str(exc))
                return
        standalone_super_over = bool(draft.get("standalone_super_over"))
        match_type, expire_seconds = TYPE_CIPL, MATCH_EXPIRE
        if standalone_super_over:
            from services.match_outcome import TYPE_SUPER_OVER
            from handlers.play_super_over import GAME_SECONDS
            # Six legal balls in every league, including Hundred squads.
            overs, ball_format, odi_settings = 1, "T20", None
            match_type, expire_seconds = TYPE_SUPER_OVER, GAME_SECONDS
        if draft.get("mtest"):
            from services import mtest_rules
            from services.match_outcome import TYPE_MTEST
            overs = mtest_rules.side_overs(draft["mtest"])
            ball_format, odi_settings, match_type = "T20", None, TYPE_MTEST
        if ball_format == "ODI":
            # An ODI must be bowled out under the quota, so both XIs are
            # checked HERE — before the Match row exists. The league XI picker
            # already asks for five bowling options, which covers a 50-over
            # innings; this catches a squad whose admin-entered roles leave the
            # engine seeing part-timers, where the alternative is a committed
            # match with no board.
            short = [name for name, xi in ((bat_team_name, bat_xi),
                                           (bowl_team_name, bowl_xi))
                     if not cipl_match.odi_approach.valid_xi(xi, overs)]
            if short:
                await _fail(
                    f"{' and '.join(short)} cannot bowl {overs} overs under the "
                    f"{cipl_match.max_bowler_overs({'overs': overs})}-over quota. "
                    "Pick an XI with more front-line bowlers, or play a shorter match.")
                return
        settings = random_match_settings()
        # Honour the host's chosen pitch (selected during setup); fall back to the
        # randomised surface only when no pitch was picked.
        chosen_pitch = draft.get("pitch_type") or settings["pitch_type"]
        # Conditions were generated alongside the Pitch Report at pitch selection.
        # Reuse their weather/temperature so the live match matches the report.
        conditions = draft.get("conditions") or {}
        match = Match(
            user1_id=host.id, user2_id=target.id, status="active",
            match_type=match_type,
            # Recorded on the row, not just in the live state: ODI career
            # stats are keyed off it long after the match state is gone.
            **({"ball_format": "ODI"} if ball_format == "ODI" else {}),
            overs=overs, toss_winner_id=winner.id, toss_decision=decision,
            batting_first_id=bat_user.id, bowling_first_id=bowl_user.id,
            stadium=draft.get("stadium") or settings["stadium"], pitch_type=chosen_pitch,
            weather=conditions.get("weather") or settings["weather"],
            temperature=conditions.get("temperature") or settings["temperature"],
            umpire1=settings["umpire1"], umpire2=settings["umpire2"],
            chat_id=draft["chat_id"], created_at=datetime.utcnow(),
            expires_at=datetime.utcnow() + timedelta(seconds=expire_seconds),
            tournament_id=None if draft.get("warmup") else tournament_id,
            tournament_season_number=None if draft.get("warmup") else season_number,
        )
        session.add(match)
        # CL Tour: bind this Match to its series slot (marks the slot 'playing')
        # in the SAME transaction as match creation — flush to get match.id, link,
        # then commit once, so the Match and its tour slot can never diverge.
        session.flush()
        if draft.get("t20_championship"):
            from services import t20_championship
            try:
                t20_championship.bind(session, draft["t20_championship"], match, host, target)
            except t20_championship.FixtureUnavailable as exc:
                session.rollback()
                await _fail(str(exc))
                return
        if draft.get("warmup"):
            from services import warmups
            try:
                warmups.bind(session, draft["warmup"], match)
            except warmups.Refused as exc:
                session.rollback()
                await _fail(str(exc))
                return
        if draft.get("cl_tour_match_id"):
            from services.cl_tour_service import link_match_to_cl_tour
            if link_match_to_cl_tour(session, draft["cl_tour_match_id"], match.id) is None:
                raise RuntimeError(
                    f"CL tour match {draft['cl_tour_match_id']} not found")
        # Same idea for the tournament fixture reserved above: bind it to this
        # Match in the launch transaction, so a fixture left on 'live' can always
        # be traced back to the game that was meant to fill it (see
        # ``league_schedule_service.heal_live_fixtures``).
        if draft.get("reserved_fixture_id"):
            from services import league_schedule_service as _lss
            _lss.bind_fixture_match(session, draft["reserved_fixture_id"], match.id)
        auction_tag = draft.get("auction_league") or {}
        if auction_tag.get("room_id"):
            from services import rcpl_season
            from services.auction_league_service import AuctionLeagueError
            try:
                rcpl_season.bind_match(session, draft["chat_id"], auction_tag, match.id)
            except AuctionLeagueError as exc:
                session.rollback()
                await _fail(str(exc))
                return
        session.commit()
        # The live Match row now exists — only now does the chat belong to an
        # active match rather than to setup, so flip `match_launched` (the flag
        # the draft expiry job keys off) here, not before the commit.
        draft["match_launched"] = True
        # Remembered so a later tap (and the failure path below) can tell whether
        # the launch actually produced a playable board — see _live_cipl_state.
        draft["match_id"] = match.id
        draft["tournament_season_number"] = season_number
        match_obj = SimpleMatch(match.id, match.overs, match.stadium, match.tournament_id)
        pitch_type = match.pitch_type
        handoff_ready = True
    except Exception:
        if session is not None:
            session.rollback()
        logger.exception("/cipl toss/launch failed")
        await _fail("Failed to start match.")
        return
    finally:
        if session is not None:
            session.close()
        if not handoff_ready:
            draft["launch_in_progress"] = False

    # Keep duplicate Start Match taps from treating the committed row as
    # an orphan while the opening board is still being prepared.
    try:
        # The live Match row now exists, so the chat is guarded by the active-match
        # checks. Release the team-selection lock here (held through the toss) so the
        # hand-off is seamless and the chat isn't double-locked.
        try:
            from handlers.challenge import _release_draft_chat_lock
            _release_draft_chat_lock(context.bot_data, draft)
        except Exception:
            logger.debug("challenge draft lock release failed", exc_info=True)
        try:
            # The bot-elects path already answered this query during the coin flip,
            # and a second answer on the same query is rejected.
            await q.answer()
        except Exception:
            logger.debug("toss callback answer failed (already answered)", exc_info=True)
        winner_name = (draft.get(winner_side) or {}).get("name", "Winner")
        if ball_format == "The100":
            fmt_label = "The Hundred (100 balls)"
        elif ball_format == "ODI":
            fmt_label = cipl_match.format_label({"ball_format": "ODI",
                                                 "overs": match_obj.overs})
        else:
            fmt_label = f"{match_obj.overs} overs"
        unit_flow = "set by set" if ball_format == "The100" else "over by over"
        if draft.get("standalone_super_over"):
            fmt_label = "Unranked Super Over · 6 balls · 2 wickets"
            unit_flow = "ball by ball"
        elif draft.get("mtest"):
            from handlers.letsplay import draft_format_label
            from services import fiveday_rules
            fmt_label = draft_format_label(draft)
            if fiveday_rules.is_fiveday(draft["mtest"]):
                unit_flow = "spell by spell"
        # The toss-result edit is cosmetic. If Telegram rejects it (the message was
        # deleted, a network blip, an "unmodified" reply) the match must still start
        # — an unguarded edit here used to abort the launch AFTER the Match row had
        # committed, which is exactly how a match ended up "already started" with no
        # board anywhere.
        try:
            await q.edit_message_text(
                f"✅ {_mention(winner_tg_val, winner_name)} "
                f"elected to <b>{'BAT' if decision == 'bat' else 'BOWL'}</b> first.\n"
                f"🏟️ {match_obj.stadium} • {pitch_type} pitch • {fmt_label}\n\n"
                f"The match begins below — play {unit_flow}!",
                parse_mode="HTML")
            # The toss-result message (this one) is kept; every other setup message is
            # swept away when the match starts.
            if getattr(q, "message", None) is not None:
                draft["toss_result_msg_id"] = q.message.message_id
        except Exception:
            logger.warning("/cipl toss result edit failed for match %s — "
                           "starting the match anyway", match_obj.id, exc_info=True)

        try:
            await begin_cipl_match(context, draft["chat_id"], match_obj, bat_info, bowl_info,
                                   bat_xi, bowl_xi, bat_team_name, bowl_team_name,
                                   pitch_type,
                                   bat_team_code=bat_team_code, bowl_team_code=bowl_team_code,
                                   bat_team_emoji=bat_team_emoji, bowl_team_emoji=bowl_team_emoji,
                                   draft=draft, ball_format=ball_format,
                                   odi_settings=odi_settings,
                                   bat_bench=bat_bench, bowl_bench=bowl_bench)
        except Exception:
            logger.exception("/cipl match hand-off failed for match %s", match_obj.id)
            await _recover_failed_handoff(context, draft, draft_id,
                                          winner_side, winner_tg_val, winner_name)
    finally:
        draft["launch_in_progress"] = False


async def _recover_failed_handoff(context, draft, draft_id, winner_side,
                                  winner_tg, winner_name):
    """Rescue a launch whose Match row committed but whose board never appeared.

    Two outcomes, in order of preference:

    1. The state write survived (``begin_cipl_match`` saves before it prompts),
       so the match is playable and only the prompt is missing — ``cipl_resume``
       re-sends it and the match carries on from over 1.
    2. Nothing usable was written. Roll the launch back completely and put the
       Bat/Bowl buttons back so the winner can simply tap again, instead of
       being told "Match already started" about a match that never was.
    """
    mid = draft.get("match_id")
    chat_id = draft.get("chat_id")
    if draft.get("standalone_super_over") and context.bot_data.get(f"so_{mid}"):
        from handlers.super_over import resume_super_over
        if await resume_super_over(context, mid):
            return
    if mid and await _live_cipl_state(context, draft) is not None:
        if await cipl_resume(context, mid):
            logger.info("/cipl recovered stalled launch for match %s", mid)
            return

    await _abandon_failed_launch(context, draft)
    if chat_id is None:
        return
    try:
        await context.bot.send_message(
            chat_id,
            f"⚠️ The match didn't start — nothing was lost.\n"
            f"{_mention(winner_tg, winner_name)}, choose again:",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🏏 Bat First",
                                     callback_data=f"cipl_toss_bat_{draft_id}_{winner_side}"),
                InlineKeyboardButton("🎳 Bowl First",
                                     callback_data=f"cipl_toss_bowl_{draft_id}_{winner_side}"),
            ]]))
    except Exception:
        logger.exception("/cipl toss re-prompt after failed launch failed "
                         "for draft %s", draft_id)


# ════════════════════════════════════════════════════════════════════
# Entry point — called after the toss is decided
# ════════════════════════════════════════════════════════════════════

def _street_match(draft):
    """True when this Challenge League match is played under the ISPL rules."""
    try:
        from handlers.challenge import is_street_draft
        return is_street_draft(draft)
    except Exception:
        logger.exception("cipl: could not tell whether this is a street match")
        return False


def keep_impact_options(state, draft):
    """Named teams: the Impact Player is one of the listed options. The rest of
    the squad may only come on for a player who is concussed."""
    for side in ("host", "target"):
        named = (draft.get("xi_selections") or {}).get(side) or {}
        if named.get("impact_ids") is not None:
            uid = str(draft.get(f"{side}_user_id"))
            state.setdefault("impact_options", {})[uid] = list(named["impact_ids"])
            state.setdefault("squad_reserves", {})[uid] = list(named.get("spare") or [])


async def begin_cipl_match(context, chat_id, match, bat_user, bowl_user,
                           bat_xi, bowl_xi, bat_team_name, bowl_team_name,
                           pitch_type, bat_team_code="", bowl_team_code="",
                           bat_team_emoji="🏏", bowl_team_emoji="🏏", draft=None,
                           ball_format="T20", bat_bench=None, bowl_bench=None,
                           odi_settings=None):
    conditions = (draft or {}).get("conditions")
    if not conditions:
        # /letsplay (and any other flow that skipped the Pitch Report) still
        # gets real conditions, so its weather and dew can change mid-match
        # like a league match's. Same generator the Pitch Report uses.
        try:
            from services.pitch_report import generate_conditions
            conditions = generate_conditions(pitch_type)
        except Exception:
            logger.exception("cipl: could not generate match conditions")
            conditions = None
    if (draft or {}).get("mtest"):
        await _begin_test(context, chat_id, match, draft, conditions, pitch_type,
                          (bat_user, bat_xi, bat_team_name, bat_team_code, bat_team_emoji),
                          (bowl_user, bowl_xi, bowl_team_name, bowl_team_code, bowl_team_emoji))
        return
    state = cipl_match.build_cipl_state(
        match_id=match.id, overs=match.overs,
        bat_user_id=bat_user.id, bowl_user_id=bowl_user.id,
        bat_user_tg=bat_user.telegram_id, bowl_user_tg=bowl_user.telegram_id,
        bat_xi=bat_xi, bowl_xi=bowl_xi,
        bat_team_name=bat_team_name, bowl_team_name=bowl_team_name,
        chat_id=chat_id, pitch_type=pitch_type,
        is_private=chat_id > 0, stadium=match.stadium,
        bat_team_code=bat_team_code, bowl_team_code=bowl_team_code,
        bat_team_emoji=bat_team_emoji, bowl_team_emoji=bowl_team_emoji,
        conditions=conditions, ball_format=ball_format,
        bat_bench=bat_bench, bowl_bench=bowl_bench,
        odi_settings=odi_settings or (draft or {}).get("odi_settings"),
        # The ISPL franchise league plays street cricket. Read from the draft
        # here because the state is built before league_key is copied onto it.
        ispl=_street_match(draft))
    state["user_names"] = {
        str(bat_user.telegram_id): bat_user.username or bat_user.first_name or "Player",
        str(bowl_user.telegram_id): bowl_user.username or bowl_user.first_name or "Player",
    }
    if draft and draft.get("standalone_super_over"):
        from handlers.super_over import start_super_over
        from handlers.play_super_over import _arm_timeout, GAME_SECONDS
        state.update(standalone_super_over=True, stats_disabled=True,
                     unranked=True, is_letsplay=True, toss_selected=True,
                     super_over_roles={str(draft[f'{side}_user_id']): {
                         'batters': list(draft['xi_selections'][side]['batter_ids']),
                         'bowlers': list(draft['xi_selections'][side]['bowler_ids'])}
                         for side in ('host', 'target')},
                     league_key=draft.get("league_key"),
                     league_name=draft.get("league_name"))
        # No main innings or MatchState: the regular innings heartbeat must
        # never advance a practice Super Over behind its live buttons.
        if not await start_super_over(context, match.id, state):
            raise RuntimeError("Could not start league Super Over")
        _arm_timeout(context, match.id, chat_id, "active", GAME_SECONDS)
        return
    # Carry tournament identity through the match so the result is recorded against
    # the active Challenge League Tournament when it completes.
    if draft:
        state["tournament_id"] = draft.get("tournament_id")
        state["tournament_season_number"] = draft.get("tournament_season_number")
        state["mid_match_injury_chance"] = medical.chance_percent(draft.get("mid_match_injury_chance"))
        state["tournament_team_by_user"] = draft.get("tournament_team_by_user") or {}
        state["reserved_fixture_id"] = draft.get("reserved_fixture_id")
        keep_impact_options(state, draft)
        # Pin each side's stable ChallengeTeam id onto the match state, keyed by
        # user id, so every scorecard, crest, colour and stat lookup through the
        # match (and on resume/restore) resolves the team by its immutable id
        # rather than re-resolving a name that may collide across leagues. Set
        # for casual league matches too, where tournament_team_by_user is empty.
        try:
            from handlers.challenge import _side_team_id as _cl_side_team_id
            _team_by_user = {}
            for _side in ("host", "target"):
                _uid = draft.get(f"{_side}_user_id")
                _tid = _cl_side_team_id(draft, _side)
                if _uid is not None and _tid:
                    _team_by_user[str(_uid)] = int(_tid)
            if _team_by_user:
                state["challenge_team_by_user"] = _team_by_user
        except Exception:
            logger.exception("cipl: could not pin challenge team ids onto match %s",
                             getattr(match, "id", None))
        if state["tournament_id"]:
            first_id = _cipl_challenge_team_id(state, bat_user.id)
            second_id = _cipl_challenge_team_id(state, bowl_user.id)
            # Bot practice clears gameplay's tournament keys. A Match
            # explicitly tagged at official fixture launch still has a
            # tournament identity for its graphics.
            if draft.get("is_tournament") and getattr(match, "tournament_id", None) == state["tournament_id"]:
                state["broadcast_event"] = {
                    "broadcast_tournament_id": match.tournament_id,
                    "season_number": state.get("tournament_season_number"),
                    "broadcast_team_ids": [first_id, second_id],
                    "fixture_id": state["reserved_fixture_id"],
                }
            try:
                from services.captain_broadcast_card import playing_captains

                state["broadcast_captains"] = await asyncio.to_thread(
                    playing_captains, state["tournament_id"],
                    [(first_id, bat_xi), (second_id, bowl_xi)])
            except Exception:
                logger.exception("Could not capture broadcast captains for match %s", match.id)

            # Tournament Dynamics — freeze the bounded match-power snapshot (fixed
            # captain role bonus + morale/unity small-team factors + the
            # situational captaincy band) and apply it to the two XIs in place,
            # stamping is_captain and nudging effective ratings while leaving the
            # printed card_* ratings untouched. Stored in state["dynamics"] so a
            # mid-match persist/admin edit can never rewrite the earlier
            # calculation and a seeded replay reuses identical modifiers. A no-op
            # unless the system is enabled for this tournament.
            try:
                from services import tournament_dynamics
                snap = await asyncio.to_thread(
                    tournament_dynamics.prepare_match_snapshot,
                    state["tournament_id"],
                    [{"challenge_team_id": first_id, "xi": bat_xi,
                      "talk": (draft.get("team_talks") or {}).get(str(bat_user.telegram_id))},
                     {"challenge_team_id": second_id, "xi": bowl_xi,
                      "talk": (draft.get("team_talks") or {}).get(str(bowl_user.telegram_id))}],
                    ball_format=ball_format,
                    reserved_fixture_id=state.get("reserved_fixture_id"))
                if snap:
                    # Apply the rating deltas / captaincy band only when match
                    # power is on, but always freeze the snapshot into state so
                    # captain-performance + CPI are recorded even when the
                    # match-power sub-switch is off.
                    if snap.get("enabled"):
                        tournament_dynamics.apply_snapshot_to_xi(bat_xi, snap["sides"][0])
                        tournament_dynamics.apply_snapshot_to_xi(bowl_xi, snap["sides"][1])
                    state["dynamics"] = snap
            except Exception:
                logger.exception("Tournament dynamics snapshot failed for match %s", match.id)
        state["home_ground"] = draft.get("home_ground")
        state["_planned_super_overs"] = draft.get("_planned_super_overs", 0)
        state["_planned_winner_user_id"] = draft.get("_planned_winner_user_id")
        # Carry CL Tour identity so the series score updates when the match ends.
        state["cl_tour_id"] = draft.get("cl_tour_id")
        state["cl_tour_match_id"] = draft.get("cl_tour_match_id")
        if draft.get("t20_championship"):
            state["t20_championship"] = draft["t20_championship"]
        # What this match IS, for the announcement card. Only league_key used to
        # come across, and only for a bot match, so every card announced itself
        # as IPL whatever it actually was.
        state["league_key"] = draft.get("league_key")
        state["league_name"] = draft.get("league_name")
        state["tournament_name"] = (draft.get("tournament_name")
                                    if draft.get("is_tournament") or draft.get("t20_championship")
                                    else None)
        state["cl_tour_match_no"] = draft.get("cl_tour_match_no")
        state["cl_tour_match_count"] = draft.get("cl_tour_match_count")
        if draft.get("warmup"):
            # Everything of the tournament is on the match now; from here it is in none.
            from services import warmups
            warmups.unrank(state, draft["warmup"])
            state["broadcast_event"] = {
                "broadcast_tournament_id": draft["warmup"]["tournament_id"], "season_number": draft["warmup"]["season"],
                "broadcast_team_ids": [_cipl_challenge_team_id(state, user.id) for user in (bat_user, bowl_user)], "fixture_id": None}
        # Snapshot the same rules used at kickoff. Telegram ids follow each
        # captain's configuration when batting and bowling sides change.
        from handlers.challenge import _challenge_overseas_rule

        state["xi_rules"] = {
            **_challenge_overseas_rule(draft)._asdict(),
            "rating_rules": draft.get("rating_rules") or [],
        }
        if draft.get("side_overseas"):
            state["xi_rules"]["by_user"] = {
                str(draft[side]["tg_id"]): _challenge_overseas_rule(draft, side)._asdict()
                for side in ("host", "target") if (draft.get(side) or {}).get("tg_id") is not None
            }
        # A mode that is not a league names itself (e.g. Challenge Draft).
        if draft.get("mode") == "cdraft":
            state["mode_name"] = draft.get("league_name") or "Challenge Draft"
        elif draft.get("mode") == "auction_league":
            state["mode_name"] = draft.get("league_name") or "Auction League"
    # /ciplbot: unranked practice, and the AI captain owns one side's turns.
    # This clears the tournament/tour identity set just above, so a practice
    # match can never be recorded against a real competition.
    if draft and draft.get("vs_bot"):
        from handlers.botlevel import level_for_match, play_mode_for
        host_tg = ((draft.get("host") or {}).get("tg_id")
                   or draft.get("host_tg_id"))
        mark_bot_match(state, draft.get("target_user_id"),
                       difficulty=level_for_match(context.bot_data,
                                                  draft.get("host_user_id"),
                                                  tg_id=host_tg),
                       play_mode=play_mode_for(context.bot_data, host_tg))
        state["user_names"][str(BOT_TG_ID_)] = "🤖 Bot"
        # (league_key, which the Rematch button reads to reopen the same
        # league, is carried for every match above.)
    # An Auction League fixture: the save and fixture its result belongs to.
    # Set after mark_bot_match, which clears every other competition tag.
    if draft and draft.get("auction_league"):
        state["auction_league"] = dict(draft["auction_league"])
        if state["auction_league"].get("room_id"):
            state["stats_disabled"] = True
    # Recovery and captain callbacks can see the match as soon as it is saved.
    # Keep them out until the opening picker and its timer are in place.
    async with get_match_lock(match.id):
        await _ss(context, match.id, state, next_action=A_PICK_CIPL_BOWLER,
                  initial=True)
        await _cleanup_setup_and_announce(context, state, draft)
        from services.tournament_director_delivery import schedule_preview
        schedule_preview(context, state)
        await _prompt_bowler(context, match.id, state, first=True)


async def _begin_test(context, chat_id, match, draft, conditions, pitch_type, *sides):
    """Hand a saved /cmtest or /ctest over to the Test play loop. ``sides``: bat,
    then bowl."""
    from handlers import mtest_play
    from handlers.challenge import _side_team_id
    from services import fiveday_rules
    from services.mtest_match import build_team
    crest = {draft.get(f"{side}_user_id"): _side_team_id(draft, side)
             for side in ("host", "target")}
    teams = [build_team(user.id, user.id, user.telegram_id, name, xi, code=code or "",
                        emoji=emoji, challenge_team_id=crest.get(user.id))
             for user, xi, name, code, emoji in sides]
    if teams[0]["code"] == teams[1]["code"]:
        teams[1]["code"] = teams[1]["code"][:3] + "2"
    if fiveday_rules.is_fiveday(draft["mtest"]):
        conditions = draft.get("conditions")            # only the ones the captains saw
    await _delete_setup_messages(context, chat_id, draft)
    await mtest_play.begin(
        context, match.id, draft["mtest"], teams, chat_id, pitch_type=pitch_type,
        stadium=match.stadium, conditions=conditions,
        meta={"league_name": draft.get("host_league_name")},
        user_names={str(side[0].telegram_id): side[0].username or side[0].first_name or "Player"
                    for side in sides})


async def _delete_setup_messages(context, chat_id, draft):
    """Delete the challenge setup messages, all but the toss result."""
    keep = (draft or {}).get("toss_result_msg_id")
    for mid_msg in list((draft or {}).get("setup_msg_ids", []) or []):
        if mid_msg == keep:
            continue
        try:
            await context.bot.delete_message(chat_id, mid_msg)
        except Exception:
            pass  # message too old / not deletable — leave it


async def _cleanup_setup_and_announce(context, state, draft):
    """Delete the challenge setup messages (all but the toss result) and post +
    pin the match announcement with its collapsed management controls."""
    chat_id = state["chat_id"]
    await _delete_setup_messages(context, chat_id, draft)
    try:
        from services import live_match_centre as centre
        if centre.eligible(state):
            try:
                blocks, text, keyboard = centre.initial(state)
                sent = await R.send_rich_message(
                    context.bot, chat_id, blocks, text, reply_markup=keyboard)
            except Exception:
                logger.debug("Live centre initial rendering failed; using start card", exc_info=True)
                blocks, text = match_start_card(state)
                blocks, text = _with_match_controls(state, text, blocks)
                sent = await R.send_rich_message(context.bot, chat_id, blocks, text)
        else:
            blocks, text = match_start_card(state)
            blocks, text = _with_match_controls(state, text, blocks)
            sent = await R.send_rich_message(
                context.bot, chat_id, blocks, text)
    except Exception:
        logger.exception("cipl match-start announcement failed")
        return
    if not (sent and getattr(sent, "message_id", None)):
        return
    state["pinned_msg_id"] = sent.message_id
    try:
        await context.bot.pin_chat_message(
            chat_id, sent.message_id, disable_notification=True)
    except Exception:
        # No pin rights (bot not an admin) — the announcement still stands.
        logger.info("cipl announcement pin skipped (no rights) for chat %s", chat_id)
    centre.schedule(context, state)


def _competition_line(state):
    """The headline naming what this match actually is.

    This used to be the literal "High-Voltage IPL Battle", which meant a /cbbl
    match, a tournament final and a Challenge Draft all announced themselves as
    IPL. Each kind of match gets a shape that reads naturally rather than being
    forced through one template — and a league keeps the exact wording it always
    had, so /cipl does not change at all.
    """
    league = html.escape(str(state.get("league_name") or "").strip())
    if state.get("mode_name"):
        return f"🎯 <b>{html.escape(str(state['mode_name']))}</b>"
    if state.get("tournament_name"):
        return f"🏆 <b>{html.escape(str(state['tournament_name']))}</b>"
    if state.get("cl_tour_id"):
        no, count = state.get("cl_tour_match_no"), state.get("cl_tour_match_count")
        series = f"{league} Tour" if league else "Challenge League Tour"
        if no and count:
            return f"🏆 <b>{series}</b> · Match {no}/{count}"
        return f"🏆 <b>{series}</b>"
    # A league, or anything that reached here without naming itself. "IPL" is
    # the historical default and the overwhelmingly common case.
    return f"⚡ <b>High-Voltage {league or 'IPL'} Battle</b> ⚡"


def _match_start_announcement(state):
    """Polished 'Watch CSK 🆚 MI — High-Voltage IPL Battle' card for the pin."""
    from services.live_batting_help import start_guide_html
    bat = html.escape(str(state.get("bat_team_name", "Team A")))
    bowl = html.escape(str(state.get("bowl_team_name", "Team B")))
    bat_code = html.escape(str(state.get("bat_team_code") or "")) or bat
    bowl_code = html.escape(str(state.get("bowl_team_code") or "")) or bowl
    bat_emoji = state.get("bat_team_emoji", "🏏")
    bowl_emoji = state.get("bowl_team_emoji", "🏏")
    stadium = html.escape(str(state.get("stadium") or "Neutral Venue"))
    pitch = html.escape(str(state.get("pitch_type") or "Hard"))
    overs = state.get("overs", 20)
    overs_label = ("The Hundred (100 balls)" if state.get("ball_format") == "The100"
                   else f"{overs} overs · ODI rules" if state.get("ball_format") == "ODI"
                   else f"{overs} overs")
    rule = "━" * 15
    official = state.get("official_event")
    # Compact live-conditions strip (weather · temp · dew) from the Pitch Report.
    cond = state.get("conditions") or {}
    cond_line = ""
    if cond.get("weather"):
        bits = [f"🌤️ {html.escape(str(cond['weather']))}"]
        if cond.get("temperature") is not None:
            bits.append(f"🌡️ {cond['temperature']}°C")
        if cond.get("dew"):
            bits.append(f"❄️ {html.escape(str(cond['dew']))} dew")
        elif cond.get("dew_forecast"):
            # Dew builds during a night match (services.weather_drift).
            bits.append(f"❄️ {html.escape(str(cond['dew_forecast']))} dew later")
        cond_line = f"{'  ·  '.join(bits)}\n"
    # Practice match: name the captaincy style the AI drew for this match, so
    # it's clear up front that the bot doesn't play every match the same way.
    bot_line = ""
    if _is_bot_match(state):
        try:
            from services.bot_captain import difficulty_label, persona_label
            bot_line = (f"🤖 <b>Bot captain:</b> {html.escape(persona_label(state))}"
                        f" • {html.escape(difficulty_label(state))}"
                        + ("\n" if official else " • <i>unranked</i>\n")
                        + ("📱 <b>Played in the Mini App</b> — tap 🎮 Play in Mini App\n"
                           if _app_mode(state) else
                           "💬 <b>Played here in the chat</b>\n"))
        except Exception:
            logger.exception("cipl: bot persona line failed")
    # No Team Chemistry line here: this card is Challenge League's, and a league
    # squad handed to both captains isn't a team anyone assembled. Same rule as
    # traits — see _chem_line. /letsplay's own card (letsplay._announce) does
    # carry it.
    return (
        f"🏆 <b>{bat_code}</b> 🆚 <b>{bowl_code}</b>\n"
        f"{_competition_line(state)}\n"
        f"{rule}\n"
        f"🏟️ {stadium} • {overs_label}\n"
        f"🌱 <b>Pitch:</b> {pitch}\n"
        f"{cond_line}"
        f"{bot_line}"
        f"🏏 {bat} batting first\n"
        f"{rule}\n"
        f"{bat_emoji} <b>{bat}</b>   vs   {bowl_emoji} <b>{bowl}</b>\n"
        f"📺 Live scorecard, commentary &amp; XI inside\n"
        + ("" if official else "⏸️ /pause saves the match for later"
           + ("" if _is_bot_match(state) else " · 📱 /playapp plays it in the Mini App with private plans"))
        + "\n\n"
        f"👇 Tap <b>Watch Match</b> to follow the action live"
        + ("" if official else "\n\n" + start_guide_html(app_only=_app_mode(state))))


def match_start_card(state):
    from services.match_rich import match_start_blocks

    text = _match_start_announcement(state)
    return match_start_blocks(state, text), text


# ════════════════════════════════════════════════════════════════════
# Per-over prompts
# ════════════════════════════════════════════════════════════════════

def _unit_word(state, cap=False):
    """'over' (T20) or 'set' (The Hundred) — the per-turn unit of play."""
    w = "set" if state.get("ball_format") == "The100" else "over"
    return w.capitalize() if cap else w


def _progress(state):
    """Innings progress: '12.3/20' for T20, '63/100 balls' for The Hundred."""
    if state.get("ball_format") == "The100":
        return f"{cipl_match.balls_bowled(state)}/{cipl_match.total_balls(state)} balls"
    return f"{cipl_match.format_overs(state)}/{state['overs']}"


def _header(state):
    inn = state.get("innings", 1)
    line = (f"🏏 <b>{html.escape(str(state['bat_team_name']))}</b> {cipl_match.format_score(state)} "
            f"({_progress(state)})")
    c = cipl_match.chase(state)
    if c:
        line += (f"\n🎯 Need <b>{c['runs_required']}</b> off "
                 f"{c['balls_remaining']} • RRR {c['rrr']:.2f}")
    fmt = f"{cipl_match.format_label(state)} • " if cipl_match.odi_approach.is_odi(state) else ""
    return f"{fmt}Innings {inn} • {_unit_word(state, cap=True)} {state['current_over']}\n{line}"


_APP_TURN_TEXT = {
    A_PICK_CIPL_BOWLER: "pick your bowler",
    A_PICK_BOWL_APPROACH: "choose your bowling plan",
    A_PICK_BAT_APPROACH: "choose your batting plan",
    A_PICK_CIPL_NEW_BATSMAN: "pick your next batsman",
    A_PICK_F50_OVER: "set your 50-50 over",
    A_PICK_F50_BOWLER: "choose the bowler you challenge",
    A_PICK_TAPE_OVER: "decide the tape-ball over",
    A_PICK_BATTING_PP: "decide your batting powerplay",
}

#: The ISPL special-over decisions. They are always made in the chat — the Mini
#: App has no screens for them — so an app-mode ISPL match drops to the chat
#: card for these four turns only, and goes back to the app afterwards.
_ISPL_ACTIONS = (A_PICK_F50_OVER, A_PICK_F50_BOWLER,
                 A_PICK_TAPE_OVER, A_PICK_BATTING_PP)


async def _prompt_in_app(context, mid, state, action, actor_tg, lead="",
                         fresh=False):
    """The chat side of a Mini App match's turn: one line and the Play button.

    The pick itself is made in the app (``submit_pick`` via the bot bridge);
    the clock, reminder and recovery are exactly the chat prompt's.
    """
    text = (f"{_header(state)}\n\n{lead}"
            f"📱 {_mention_tg(state, actor_tg)}, {_APP_TURN_TEXT[action]} for "
            f"{_unit_word(state)} {state['current_over']} in the Mini App.")
    try:
        if fresh:
            await _new_action_message(context, state, text, None)
        else:
            await _edit_action_message(context, state, text, None)
        delivered = True
    except Exception:
        logger.exception("cipl: Mini App turn note failed for match %s", mid)
        delivered = False
    await _mark_prompt_delivered(context, mid, state, delivered, action)


def bowler_prompt(state, button, *, emoji_registry=None, extra_prompt=None, tag_for=None):
    """The bowler picker. ``tag_for(player)`` may add a note to each button."""
    elig = cipl_match.eligible_bowlers(state)
    names = compact_match_player_names(p["name"] for p in elig)
    # When the front-line attack is exhausted, eligible_bowlers falls back to
    # part-time batsmen — flag them in the picker so the captain knows.
    only_part_timers = bool(elig) and all(
        cipl_match.is_part_time_bowler(p) for p in elig)
    rows, row = [], []
    for p, name in zip(elig, names):
        tag = " 🧤" if cipl_match.is_part_time_bowler(p) else ""
        left = cipl_match.overs_left(state, p)
        if cipl_match.odi_approach.is_odi(state):
            tag += " · " + cipl_match.odi_approach.bowler_workload(state, p).label
        if tag_for:
            tag += tag_for(p)
        row.append(button(f"{name} ({cipl_match.display_rating(p, 'bowl_rating')}) "
                          f"· {left} left{tag}", p["roster_id"]))
        if len(row) == 2:
            rows.append(row); row = []
    if row:
        rows.append(row)
    emergency = "⚠️ No front-line bowler is eligible for this over. Only part-timers (🧤) are available."
    prompt = [["🎳 ", _rich_mention(state, state['bowl_user_tg']),
               f", pick your bowler for {_unit_word(state)} "
               f"{state['current_over']}:"]]
    if only_part_timers:
        prompt.append(R.italic(emergency))
    # extra_prompt lets a caller lead the prompt block with its own lines — 3TC
    # puts the three-team standings and goal there, which the two-team card body
    # cannot show. They flow into both the HTML text and the native blocks.
    if extra_prompt:
        prompt = list(extra_prompt) + prompt
    text, blocks = _approach_card_renderings(state, prompt, emoji_registry=emoji_registry, turn="bowler")
    return text, rows, blocks


async def _prompt_bowler(context, mid, state=None, first=False):
    if state is None:
        state = await _gs(context, mid)
    if not state:
        return
    if medical.pending(state):
        await _prompt_concussion(context, mid, state)
        return
    if first and state.get("tournament_id"):
        # Optional record announcements are not part of gameplay. Dispatch
        # them separately rather than wait for a Telegram upload under the
        # match lock. The watcher and its outbox already deduplicate records.
        try:
            from services.league_record_publications import watch
            key=f"record_watch_task:{mid}"
            prior=context.bot_data.get(key)
            if prior is None or prior.done():
                async def publish_watch(snapshot):
                    try:
                        await watch(context,snapshot)
                    except Exception:
                        logger.exception("Record watch failed for match %s",mid)
                    finally:
                        if context.bot_data.get(key) is asyncio.current_task():
                            context.bot_data.pop(key,None)
                context.bot_data[key]=asyncio.create_task(publish_watch(copy.deepcopy(state)),name=key)
        except Exception:
            logger.exception("Could not schedule optional record watch for %s",mid)
    if not first:
        await _delete_prev_over(context, state, retain_commentary=True)
    # ISPL: the strategic timeout before over 6, and the forced bowler on the
    # 50-50 over, both come before the ordinary bowler pick (§59b).
    if ispl_rules.is_ispl(state) and await _ispl_before_over(context, mid, state):
        return
    if (cipl_match.odi_approach.is_odi(state) and not cipl_match.eligible_bowlers(state)):
        await _ss(context, mid, state, next_action=A_PICK_CIPL_BOWLER)
        await context.bot.send_message(
            state["chat_id"], "ODI paused because no legal bowling allocation remains. "
            "Use /rcl after the match state is repaired.")
        return
    if _bot_bowls(state):
        await _bot_take_the_ball(context, mid, state)
        return
    if _app_mode(state):
        await _prompt_in_app(context, mid, state, A_PICK_CIPL_BOWLER,
                             state["bowl_user_tg"], fresh=True)
        return
    await _ready_cipl_picture(state)
    text, rows, blocks = bowler_prompt(
        state, lambda label, value: InlineKeyboardButton(label, callback_data=f"cipl_bowler_{mid}_{value}"),
        emoji_registry=await _live_emoji_registry(context.bot, state))
    try:
        if first and state.get("action_msg_id"):
            await _edit_action_message(context, state, text, rows, blocks=blocks)
        else:
            await _new_action_message(context, state, text, rows, blocks=blocks)
        delivered = True
    except Exception as exc:
        _flag_chat_unreachable(state, exc)
        logger.exception("cipl: bowler prompt send failed for match %s", mid)
        delivered = False
    await _mark_prompt_delivered(context, mid, state, delivered,
                                 A_PICK_CIPL_BOWLER)


async def _bot_consider_impact(context, mid, state):
    """Give the AI captain its one Impact Player swap, if it wants it now.

    Called at the top of the bot's turn, which is the same window a human gets.
    Never raises and never blocks the over: a failed swap just means the bot
    plays on with the XI it has.
    """
    if not _is_bot_match(state):
        return
    bot_uid = state.get("bot_user_id")
    if bot_uid is None or impact_player.cipl_side(state, bot_uid) is None:
        return
    try:
        from services import bot_captain
        na = await _get_next_action(context, mid)
        if not await _refresh_tournament_impact_benches(state):
            return
        choice = bot_captain.pick_impact_swap(state, bot_uid, na)
        if not choice:
            return
        in_rid, out_rid, pos = choice
        ok, _msg, rec = impact_player.cipl_use(
            state, bot_uid, in_rid, out_rid, na, bat_position=pos)
        if not ok:
            return
        await _ss(context, mid, state)
        # No standalone post: _impact_summary_lines carries every swap onto the
        # next over summary, where it stays next to the scoreboard instead of
        # scrolling away in a busy chat.
    except Exception:
        logger.exception("bot impact player swap failed for match %s", mid)


async def _bot_take_the_ball(context, mid, state):
    """The AI captain picks its bowler for the over, then its approach.

    Mirrors the human path exactly — same eligibility list, same state writes —
    it just answers the prompt itself instead of posting a keyboard. No
    inactivity timer is armed: the bot is never idle, and the human's clock only
    starts when the board comes back to them.
    """
    from services import bot_captain

    # The AI captain solves a 5x5 game per candidate bowler, which is ~150ms of
    # pure Python. Cheap in absolute terms, but it must not sit on the event
    # loop while every other live match waits its turn.
    await _bot_consider_impact(context, mid, state)
    bowler = await asyncio.to_thread(bot_captain.pick_bowler, state)
    if bowler is None and cipl_match.odi_approach.is_odi(state):
        await _ss(context, mid, state, next_action=A_PICK_CIPL_BOWLER)
        await context.bot.send_message(
            state["chat_id"], "ODI paused because no legal bowling allocation remains. "
            "Use /rcl after the match state is repaired.")
        return
    if bowler is None:
        # Nothing legal to bowl — the innings has nowhere left to go.
        logger.warning("bot captain: no bowler available for match %s — "
                       "ending the innings", mid)
        await _finish_innings(context, mid, state)
        return

    state["current_bowler"] = bowler
    await _ss(context, mid, state)
    if _app_mode(state):
        # The Mini App shows the bowler; the chat stays quiet between overs.
        await asyncio.sleep(BOT_THINK_DELAY)
        # ISPL: the tape-ball decision sits between the bowler and the plan on
        # the bot's path too, or the mandatory tape over would never be bowled.
        if await _ispl_after_bowler(context, mid, state):
            return
        await _prompt_bowl_approach(context, mid, state)
        return
    await _ready_cipl_picture(state)
    text, blocks = bot_bowler_card(state, emoji_registry=await _live_emoji_registry(context.bot, state))
    await _new_action_message(context, state, text, None, extras=False, blocks=blocks)
    await asyncio.sleep(BOT_THINK_DELAY)
    if await _ispl_after_bowler(context, mid, state):
        return
    await _prompt_bowl_approach(context, mid, state)


def bot_bowler_card(state, *, emoji_registry=None):
    """The AI captain's chosen bowler, before the human's batting options."""
    bowler = state["current_bowler"]
    advice = ""
    if cipl_match.odi_approach.is_odi(state):
        workload = cipl_match.odi_approach.bowler_workload(state, bowler)
        left = cipl_match.overs_left(state, bowler)
        style = cipl_match.approach_bowling_type(bowler)
        advice = f"{workload.label} · {style} · {left} {'over' if left == 1 else 'overs'} left"
    return _approach_card_renderings(state, [[
        "🤖 ", R.bold(str(state.get('bowl_team_name', 'Bot'))),
        " hands the ball to ", R.bold(str(bowler['name'])),
        f" ({cipl_match.display_rating(bowler, 'bowl_rating')}) for "
        f"{_unit_word(state)} {state['current_over']}…"]
        # The batting pick follows in a second, so the picture already asks for
        # it: the same picture serves both cards.
        ] + ([[advice]] if advice else []), emoji_registry=emoji_registry, turn="bat")


def approach_prompt(state, batting, button, *, auto=False, emoji_registry=None,
                    extra_prompt=None):
    options = BATTING_APPROACHES if batting else BOWLING_APPROACHES
    from services.cmu_emoji_studio import approach_button
    rows = [[approach_button(button(f"{emoji} {label}", idx), key, label, emoji_registry)]
            for idx, (key, emoji, label) in enumerate(options)]
    bowler = str(state["current_bowler"]["name"])
    note = R.italic(" (auto-picked bowler)") if auto and not batting else ""
    actor = state["bat_user_tg"] if batting else state["bowl_user_tg"]
    role = "Batting Approach" if batting else "Bowling Approach"
    icon = "🏏 " if batting else ""
    prompt = [
        ["🎳 Bowler: ", R.bold(bowler), note],
        [icon, _rich_mention(state, actor), ", choose your ", R.bold(role), ":"],
    ]
    info = cipl_match.odi_approach.advice(state, batting)
    if info:
        plan = info["recommended"]
        label = next(label for key, _, label in options if key == plan)
        metrics = info["options"][plan]
        bat_rating, bowl_rating = info["ratings"]
        prompt.append([f"{info['pitch']} · {info['weather']} · {info['stage']} · "
                       f"BAT {bat_rating} / BOWL {bowl_rating} · {info['oversLeft']} overs left"])
        prompt.append([f"{label} rates best · {metrics['runs']:.1f} expected runs · "
                       f"{metrics['wicketRisk']}% chance of a wicket"])
    # See bowler_prompt: a 3TC caller leads with its standings/goal lines.
    if extra_prompt:
        prompt = list(extra_prompt) + prompt
    text, blocks = _approach_card_renderings(state, prompt, emoji_registry=emoji_registry,
                                             turn="bat" if batting else "plan")
    return text, rows, blocks


async def _prompt_bowl_approach(context, mid, state, auto=False):
    if _bot_bowls(state):
        # The bot's plan is hidden from the batting captain, exactly as a human
        # opponent's would be — it is revealed only once the over is bowled.
        from services import bot_captain
        state["bowling_approach"] = await asyncio.to_thread(
            bot_captain.pick_bowling_approach, state)
        await _ss(context, mid, state)
        # ISPL: the batting powerplay is offered between the bowling plan and
        # the batting plan, on this path as well as the human bowler's.
        if await _ispl_after_bowl_approach(context, mid, state):
            return
        await _prompt_bat_approach(context, mid, state)
        return
    if _app_mode(state):
        await _prompt_in_app(context, mid, state, A_PICK_BOWL_APPROACH,
                             state["bowl_user_tg"])
        return
    await _ready_cipl_picture(state)
    text, rows, blocks = approach_prompt(
        state, False, lambda label, value: InlineKeyboardButton(label, callback_data=f"cipl_bowlapp_{mid}_{value}"),
        auto=auto, emoji_registry=await _live_emoji_registry(context.bot, state))
    try:
        await _edit_action_message(context, state, text, rows, blocks=blocks)
        delivered = True
    except Exception as exc:
        _flag_chat_unreachable(state, exc)
        logger.exception("cipl: bowling-approach prompt send failed for match %s",
                         mid)
        delivered = False
    await _mark_prompt_delivered(context, mid, state, delivered,
                                 A_PICK_BOWL_APPROACH)


async def _prompt_bat_approach(context, mid, state, auto=False):
    if _bot_bats(state):
        from services import bot_captain
        await _bot_consider_impact(context, mid, state)
        state["batting_approach"] = await asyncio.to_thread(
            bot_captain.pick_batting_approach, state)
        await _ss(context, mid, state)
        await asyncio.sleep(BOT_THINK_DELAY)
        await _run_over(context, mid, state)
        return
    if _app_mode(state):
        await _prompt_in_app(
            context, mid, state, A_PICK_BAT_APPROACH, state["bat_user_tg"],
            lead=(f"🎳 {html.escape(str(state['current_bowler']['name']))} to bowl.\n"))
        return
    await _ready_cipl_picture(state)
    text, rows, blocks = approach_prompt(
        state, True, lambda label, value: InlineKeyboardButton(label, callback_data=f"cipl_batapp_{mid}_{value}"),
        emoji_registry=await _live_emoji_registry(context.bot, state))
    try:
        await _edit_action_message(context, state, text, rows, blocks=blocks)
        delivered = True
    except Exception as exc:
        _flag_chat_unreachable(state, exc)
        logger.exception("cipl: batting-approach prompt send failed for match %s",
                         mid)
        delivered = False
    await _mark_prompt_delivered(context, mid, state, delivered,
                                 A_PICK_BAT_APPROACH)


# ════════════════════════════════════════════════════════════════════
# ISPL special overs — the 50-50 challenge, the tape-ball over and the
# batting powerplay (services/ispl_rules.py, rulebook §55 / §59).
#
# These slot into the ordinary over flow:
#
#   over start ─┬─ 50-50 strategic timeout (once, before over 6)
#               ├─ the 50-50 over: the challenged bowler is forced
#               └─ bowler pick ─ tape-ball? ─ bowling plan ─ batting PP? ─
#                  batting plan ─ the over is bowled
#
# Each helper returns True when it has taken the flow over, so the ordinary
# step it displaced simply returns. The AI answers its own side's prompts, and
# an unanswered prompt resolves the same way on the clock (see _on_timeout):
# nobody forfeits a match over a tactical toggle.
# ════════════════════════════════════════════════════════════════════


def _ispl_find_player(xi, rid):
    for player in (xi or []):
        if player.get("roster_id") == rid:
            return player
    return None


def _ispl_bot_owns(state, kind):
    """True when the AI, not a human, answers this ISPL decision."""
    side = ISPL_PICK_SIDE.get(kind)
    return _bot_bats(state) if side == "bat" else _bot_bowls(state)


def _ispl_ai_value(state, kind):
    if kind == PICK_F50_OVER:
        return ispl_ai.choose_fifty50_over(state)
    if kind == PICK_F50_BOWLER:
        return ispl_ai.choose_fifty50_bowler(state)
    if kind == PICK_TAPE_OVER:
        return ispl_ai.choose_tape_over(state)
    return ispl_ai.choose_batting_pp(state)


async def _ispl_auto(context, mid, state, kind):
    """Apply the AI's choice for ``kind`` and carry the over flow on.

    Used both for the bot's own turns and as the timeout default, so a human
    who runs out of clock gets the move the AI would have played.
    """
    value = _ispl_ai_value(state, kind)
    if kind == PICK_F50_BOWLER:
        if value is None:
            # Nobody left to challenge — treat it as a decline so the rulebook's
            # forced over-8 challenge stands rather than stalling the match.
            apply_cipl_pick(state, PICK_F50_OVER, 0)
            await _ss(context, mid, state)
            await _ispl_advance(context, mid, state, PICK_F50_OVER)
            return
        apply_cipl_pick(state, kind, value)
    else:
        apply_cipl_pick(state, kind, value)
    await _ss(context, mid, state)
    await _ispl_advance(context, mid, state, kind)


async def _ispl_advance(context, mid, state, kind):
    """Continue the over flow once an ISPL decision has been applied."""
    if kind == PICK_F50_OVER:
        f50 = state.get("fifty50") or {}
        if not f50.get("forced") and f50.get("bowler_rid") is None:
            await _ss(context, mid, state, next_action=A_PICK_F50_BOWLER)
            await _prompt_f50_bowler(context, mid, state)
            return
        await _ispl_resume_over(context, mid, state)
        return
    if kind == PICK_F50_BOWLER:
        await _ispl_resume_over(context, mid, state)
        return
    if kind == PICK_TAPE_OVER:
        await _ss(context, mid, state, next_action=A_PICK_BOWL_APPROACH)
        await _prompt_bowl_approach(context, mid, state)
        return
    if kind == PICK_BATTING_PP:
        await _ss(context, mid, state)
        await _prompt_bat_approach(context, mid, state)
        return


async def _ispl_resume_over(context, mid, state):
    """Start the over proper once the 50-50 timeout has been dealt with."""
    if await _ispl_force_fifty50_bowler(context, mid, state):
        return
    await _prompt_bowler(context, mid, state)


async def _ispl_resume_prompt(context, mid, state, action):
    """Re-ask the ISPL question a match stopped on. True when it was handled.

    Without this a resume fell through to the bowler pick, which threw the
    chosen bowler away and dropped a half-made 50-50 challenge. An answer that
    was saved just before the interruption is not asked for again: the over
    carries on from the next step.
    """
    if action in (A_PICK_F50_OVER, A_PICK_F50_BOWLER):
        f50 = state.get("fifty50")
        if ispl_rules.fifty50_due(state):
            await _prompt_f50_over(context, mid, state, fresh=True)
            return True
        if f50 and not f50.get("forced") and f50.get("bowler_rid") is None:
            await _prompt_f50_bowler(context, mid, state, fresh=True)
            return True
        return False    # answered: the ordinary over start takes it from here
    if action not in _ISPL_ACTIONS or not state.get("current_bowler"):
        return False
    if action == A_PICK_TAPE_OVER and ispl_rules.tape_due(state):
        await _prompt_tape_over(context, mid, state, fresh=True)
    elif action == A_PICK_TAPE_OVER or not state.get("bowling_approach"):
        await _prompt_bowl_approach(context, mid, state)
    elif ispl_rules.batting_pp_due(state):
        await _prompt_batting_pp(context, mid, state, fresh=True)
    else:
        await _prompt_bat_approach(context, mid, state)
    return True


async def _ispl_force_fifty50_bowler(context, mid, state):
    """On the 50-50 over, put the challenged bowler on without asking (§59b).

    Returns True when the bowler was forced and the flow moved on. If the named
    bowler cannot legally bowl this over after all (they bowled the previous
    one, or were replaced), the bowling captain picks as usual — the over still
    carries the 50-50.
    """
    f50 = state.get("fifty50") or {}
    rid = f50.get("bowler_rid")
    if rid is None or not ispl_rules.is_fifty50_over(state):
        return False
    if state.get("current_bowler"):
        return False
    player = _ispl_find_player(cipl_match.eligible_bowlers(state), rid)
    if player is None:
        return False
    state["current_bowler"] = player
    await _ss(context, mid, state)
    try:
        await context.bot.send_message(
            state["chat_id"],
            f"🎯 <b>50-50 OVER</b> — over {f50.get('over')}. "
            f"{html.escape(str(player.get('name')))} was challenged and must bowl it. "
            f"Target: <b>{f50.get('target')}</b> runs.",
            parse_mode="HTML")
    except Exception:
        logger.debug("ispl: 50-50 forced-bowler note failed", exc_info=True)
    if await _ispl_after_bowler(context, mid, state):
        return True
    await _ss(context, mid, state, next_action=A_PICK_BOWL_APPROACH)
    await _prompt_bowl_approach(context, mid, state)
    return True


async def _ispl_before_over(context, mid, state):
    """The over-start gate: the strategic timeout, then the forced 50-50 bowler."""
    if ispl_rules.fifty50_due(state):
        await _ss(context, mid, state, next_action=A_PICK_F50_OVER)
        await _prompt_f50_over(context, mid, state)
        return True
    return await _ispl_force_fifty50_bowler(context, mid, state)


async def _ispl_after_bowler(context, mid, state):
    """After the bowler is set: the tape-ball decision, if one is due."""
    if not ispl_rules.is_ispl(state) or not ispl_rules.tape_due(state):
        return False
    if _ispl_bot_owns(state, PICK_TAPE_OVER):
        await _ispl_auto(context, mid, state, PICK_TAPE_OVER)
        return True
    await _ss(context, mid, state, next_action=A_PICK_TAPE_OVER)
    await _prompt_tape_over(context, mid, state)
    return True


async def _ispl_after_bowl_approach(context, mid, state):
    """After the bowling plan: the batting-powerplay decision, if one is due."""
    if not ispl_rules.is_ispl(state) or not ispl_rules.batting_pp_due(state):
        return False
    if _ispl_bot_owns(state, PICK_BATTING_PP):
        await _ispl_auto(context, mid, state, PICK_BATTING_PP)
        return True
    await _ss(context, mid, state, next_action=A_PICK_BATTING_PP)
    await _prompt_batting_pp(context, mid, state)
    return True


#: The banner each ISPL question gets on its picture.
_ISPL_ASK_BANNER = {A_PICK_F50_OVER: "5050", A_PICK_F50_BOWLER: "5050",
                    A_PICK_TAPE_OVER: "tape", A_PICK_BATTING_PP: "batpp"}


def _ispl_ask_blocks(state, text, action):
    """The question under its own street banner, or None for the text card."""
    url = _ispl_picture_url(state, ask=_ISPL_ASK_BANNER.get(action))
    if not url:
        return None
    from services.event_rich import photo
    from services.rich_layout import lines_from_html, plain
    return [photo(url)] + [R.paragraph(line) for line in lines_from_html(text)
                           if plain(line).strip()]


async def _ispl_send_prompt(context, mid, state, text, rows, action, fresh=False):
    """Render one ISPL decision card in the chat and arm its clock.

    Always the chat, even for an app-mode match: the Mini App has no screens
    for these turns. ``fresh`` replaces the card with a new message instead of
    editing it: re-editing an unchanged card shows nothing, so a resume would
    look as if it had done nothing.
    """
    try:
        send = _new_action_message if fresh else _edit_action_message
        await send(context, state, text, rows,
                   blocks=_ispl_ask_blocks(state, text, action))
        delivered = True
    except Exception as exc:
        _flag_chat_unreachable(state, exc)
        logger.exception("ispl: %s prompt send failed for match %s", action, mid)
        delivered = False
    await _mark_prompt_delivered(context, mid, state, delivered, action)


async def _prompt_f50_over(context, mid, state, fresh=False):
    """Strategic timeout: which over carries the 50-50, or decline (§59b)."""
    if _ispl_bot_owns(state, PICK_F50_OVER):
        await _ispl_auto(context, mid, state, PICK_F50_OVER)
        return
    overs = ispl_rules.fifty50_selectable_overs(state)
    rows = [[InlineKeyboardButton(f"Over {o}", callback_data=f"cipl_f50ov_{mid}_{o}")
             for o in overs]]
    rows.append([InlineKeyboardButton("✖️ Decline (over 8 is forced)",
                                      callback_data=f"cipl_f50ov_{mid}_0")])
    text = (
        "⏱ <b>STRATEGIC TIMEOUT — 50-50 OVER</b>\n\n"
        f"{_mention(state['bat_user_tg'], state.get('bat_team_name', 'Batting side'))}, "
        "choose the over you take the 50-50 in, then the bowler you challenge.\n\n"
        f"• Score <b>{ispl_rules.FIFTY50_MIN_TARGET}+</b> in that over and your side "
        "gains <b>half the over's runs</b> on top.\n"
        "• Fall short and you <b>lose half</b> of them.\n"
        "• Either way it is team extras — nobody's personal figures change.\n\n"
        "<i>Decline and over 8 becomes a compulsory 50-50 with the bowling "
        "captain choosing who bowls it.</i>")
    await _ispl_send_prompt(context, mid, state, text, rows, A_PICK_F50_OVER,
                            fresh=fresh)


async def _prompt_f50_bowler(context, mid, state, fresh=False):
    """Which bowler is challenged for the 50-50 over (§59b)."""
    if _ispl_bot_owns(state, PICK_F50_BOWLER):
        await _ispl_auto(context, mid, state, PICK_F50_BOWLER)
        return
    eligible = ispl_rules.fifty50_eligible_bowlers(state)
    if not eligible:
        # Nobody eligible — fall back to the forced over-8 challenge.
        apply_cipl_pick(state, PICK_F50_OVER, 0)
        await _ss(context, mid, state)
        await _ispl_advance(context, mid, state, PICK_F50_OVER)
        return
    rows, row = [], []
    for player in eligible:
        row.append(InlineKeyboardButton(
            str(player.get("name")),
            callback_data=f"cipl_f50bw_{mid}_{player['roster_id']}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    f50 = state.get("fifty50") or {}
    text = (
        f"🎯 <b>50-50 OVER — over {f50.get('over')}</b>\n\n"
        f"{_mention(state['bat_user_tg'], state.get('bat_team_name', 'Batting side'))}, "
        "challenge a bowler. Only bowlers who have bowled <b>at most one over</b> "
        "(and no U19 player) can be challenged — they must bowl that over.\n\n"
        f"Target: <b>{f50.get('target', ispl_rules.FIFTY50_MIN_TARGET)}</b> runs.")
    await _ispl_send_prompt(context, mid, state, text, rows, A_PICK_F50_BOWLER,
                            fresh=fresh)


async def _prompt_tape_over(context, mid, state, fresh=False):
    """Bowl this over with the tape ball? (§59a)"""
    if _ispl_bot_owns(state, PICK_TAPE_OVER):
        await _ispl_auto(context, mid, state, PICK_TAPE_OVER)
        return
    due = ispl_rules.tape_due(state)
    used = ispl_rules.tape_overs_used(state)
    rows = [[InlineKeyboardButton("🎾 Tape ball this over",
                                  callback_data=f"cipl_tape_{mid}_1")]]
    if due != "forced":
        rows.append([InlineKeyboardButton("🏏 Normal ball",
                                          callback_data=f"cipl_tape_{mid}_0")])
    bowler = (state.get("current_bowler") or {}).get("name", "your bowler")
    forced_line = ("\n\n<b>This is your last chance</b> — the tape-ball over is "
                   "compulsory, so it has to be this one."
                   if due == "forced" else "")
    text = (
        f"🎾 <b>TAPE-BALL OVER?</b> — over {ispl_rules.current_over(state)}\n\n"
        f"{_mention(state['bowl_user_tg'], state.get('bowl_team_name', 'Bowling side'))}, "
        f"{html.escape(str(bowler))} is bowling. The tape ball comes off the pitch "
        "quicker — harder to time, but it carries when they connect.\n\n"
        f"Used: <b>{used}/{ispl_rules.TAPE_MAX}</b> "
        f"(at least {ispl_rules.TAPE_MIN} is compulsory).{forced_line}")
    await _ispl_send_prompt(context, mid, state, text, rows, A_PICK_TAPE_OVER,
                            fresh=fresh)


async def _prompt_batting_pp(context, mid, state, fresh=False):
    """Take the batting powerplay this over? (§55)"""
    if _ispl_bot_owns(state, PICK_BATTING_PP):
        await _ispl_auto(context, mid, state, PICK_BATTING_PP)
        return
    due = ispl_rules.batting_pp_due(state)
    rows = [[InlineKeyboardButton("🚀 Take the batting powerplay",
                                  callback_data=f"cipl_bpp_{mid}_1")]]
    if due != "forced":
        rows.append([InlineKeyboardButton("⏭ Not this over",
                                          callback_data=f"cipl_bpp_{mid}_0")])
    lo, hi = ispl_rules.BATTING_PP_WINDOW
    forced_line = ("\n\n<b>Last chance</b> — the batting powerplay is compulsory "
                   "in this over if it is not taken earlier."
                   if due == "forced" else "")
    text = (
        f"🚀 <b>BATTING POWERPLAY?</b> — over {ispl_rules.current_over(state)}\n\n"
        f"{_mention(state['bat_user_tg'], state.get('bat_team_name', 'Batting side'))}, "
        f"you get <b>one</b> batting powerplay, in overs {lo}-{hi}. Take it and only "
        "three fielders may stand outside the circle for this over."
        f"{forced_line}")
    await _ispl_send_prompt(context, mid, state, text, rows, A_PICK_BATTING_PP,
                            fresh=fresh)


# ════════════════════════════════════════════════════════════════════
# Rain — a stoppage between overs shortens the innings and revises the
# target. See services/rain_interruption.py.
# ════════════════════════════════════════════════════════════════════

async def _maybe_rain(context, mid, state):
    """Roll for a stoppage after the over just bowled, and apply it.

    Returns the record (so the caller can say what happened) or None. The
    stream is derived from the match seed, so a replayed match rains in the
    same places; the innings length is the only thing written, and every
    surface — the chase, the phases, the quota, the par curve — follows from
    it.
    """
    if not rain.due(state):
        return None
    try:
        from engine.sim.rng import SimRng
        stream = SimRng(f"{state.get('rng_seed')}/rain/{state.get('innings')}"
                        f"/{state.get('current_over')}")
        lost = rain.roll(state, stream)
        if not lost:
            return None
        record = rain.apply(state, lost)
        if record is None:
            return None
        await _ss(context, mid, state)
        try:
            await _post_tracked(context, state,
                                "\n".join(rain.announcement(state, record)),
                                legacy=True)
        except Exception:
            logger.exception("cipl rain announcement failed for match %s", mid)
        return record
    except Exception:
        # A failed weather check must never cost the match an over. The
        # innings carries on at whatever length it already had.
        logger.exception("cipl rain check failed for match %s", mid)
        return None


# ════════════════════════════════════════════════════════════════════
# New batsman — a wicket mid-over, and the human batting captain picks
# who walks in (bot matches). The over waits, then carries on.
# ════════════════════════════════════════════════════════════════════

from engine.delivery_extras import extra_kind


def _over_strip(timeline, bpu=6):
    """``1 · 4 · W · _ · _`` — the over so far, with the balls still to come."""
    marks = [str(t) for t in (timeline or [])]
    legal = sum(1 for t in marks if not extra_kind(t))
    marks += ["_"] * max(0, bpu - legal)
    return " · ".join(marks)


def new_batsman_prompt(state, button, summary=None):
    out = cipl_match.dismissed_batsman(state) or {}
    bs = (state.get("bat_stats") or {}).get(str(out.get("roster_id")), {})
    progress = state.get("over_in_progress") or {}
    timeline = (summary or {}).get("over_timeline") or progress.get("over_timeline")
    bpu = cipl_match.balls_per_unit(state)
    legal = sum(1 for t in (timeline or []) if not extra_kind(t))
    left = max(0, bpu - legal)

    rows, row = [], []
    from services.live_batting import stat
    for p in cipl_match.available_batsmen(state):
        saved = stat(state, p["roster_id"])
        label = (f"{p['name']} · Resume {saved.get('runs', 0)} ({saved.get('balls', 0)})"
                 if saved.get("retired") else
                 f"{p['name']} ({cipl_match.display_rating(p, 'bat_rating')})")
        row.append(button(label, p["roster_id"]))
        if len(row) == 2:
            rows.append(row); row = []
    if row:
        rows.append(row)

    dismissal = bs.get("dismissal") or bs.get("how_out") or "out"
    balls_note = (f"{left} ball{'s' if left != 1 else ''} left in the "
                  f"{_unit_word(state)}" if left else
                  f"last ball of the {_unit_word(state)}")
    text = (f"{_header(state)}\n\n"
            f"🔴 <b>WICKET!</b> {html.escape(str(out.get('name', 'Batter')))} "
            f"{int(bs.get('runs', 0) or 0)}({int(bs.get('balls', 0) or 0)}) — "
            f"{html.escape(str(dismissal))}\n"
            f"This {_unit_word(state)}: <code>{html.escape(_over_strip(timeline, bpu))}</code>\n\n"
            f"🏏 {_mention_tg(state, state['bat_user_tg'])}, who walks in? "
            f"<i>({balls_note})</i>\n"
            f"<i>No pick in time and the next in your batting order walks in.</i>")
    return text, rows


async def _prompt_new_batsman(context, mid, state, summary=None):
    """Ask the batting captain who walks in after a mid-over wicket."""
    if _app_mode(state):
        out = cipl_match.dismissed_batsman(state) or {}
        bs = (state.get("bat_stats") or {}).get(str(out.get("roster_id")), {})
        dismissal = bs.get("dismissal") or bs.get("how_out") or "out"
        await _prompt_in_app(
            context, mid, state, A_PICK_CIPL_NEW_BATSMAN, state["bat_user_tg"],
            lead=(f"🔴 <b>WICKET!</b> {html.escape(str(out.get('name', 'Batter')))} "
                  f"{int(bs.get('runs', 0) or 0)}({int(bs.get('balls', 0) or 0)}) — "
                  f"{html.escape(str(dismissal))}\n"))
        return
    text, rows = new_batsman_prompt(
        state, lambda label, value: InlineKeyboardButton(label, callback_data=f"cipl_newbat_{mid}_{value}"),
        summary)
    try:
        await _edit_action_message(context, state, text, rows)
        delivered = True
    except Exception as exc:
        _flag_chat_unreachable(state, exc)
        logger.exception("cipl: new-batsman prompt send failed for match %s", mid)
        delivered = False
    await _mark_prompt_delivered(context, mid, state, delivered,
                                 A_PICK_CIPL_NEW_BATSMAN)


async def _send_in_batsman(context, mid, state, selected=None):
    """Put the chosen (or next-in-order) batsman in and bowl the rest of the over.

    Call with the match lock held.
    """
    if cipl_match.needs_new_batsman(state):
        player = apply_cipl_pick(state, PICK_NEW_BATSMAN, selected) if selected is not None else None
        if player is None:
            cipl_match.bring_in_batsman(state)
        await _ss(context, mid, state)
    await _run_over(context, mid, state)


# ════════════════════════════════════════════════════════════════════
# Resume (/rcl) — re-render the current over prompt from saved state
# ════════════════════════════════════════════════════════════════════

def is_cipl_state(state):
    """True if ``state`` belongs to a Challenge League over-by-over match."""
    return bool(state) and state.get("mode") == "cipl_approach"


def _innings_quota_used(state):
    """True when the current innings has nothing left to bowl.

    That is: the match's full quota — its over count (1 to 50) or The Hundred's
    100 balls as 20 five-ball sets — has been bowled, the side is all out, or
    the chase is won. Once this is true no
    further over/set may be played in this innings — the match must move to the
    innings break or the result. Never raises on a malformed state.
    """
    try:
        return bool(state) and cipl_match.is_innings_over(state)
    except Exception:
        logger.exception("innings-over check failed — treating innings as live")
        return False


def _match_row_status(mid):
    """Read Match.status from the DB (blocking — call via asyncio.to_thread)."""
    session = get_session()
    try:
        m = session.get(Match, mid)
        return (m.status or "") if m else None
    except Exception:
        logger.exception("match status lookup failed for %s", mid)
        return None
    finally:
        session.close()


async def _finish_innings(context, mid, state):
    """Route a finished innings to its terminal step — never another over."""
    if state.get("innings", 1) == 1:
        await _innings_break(context, mid, state)
    else:
        await _complete_match(context, mid, state)


def _super_over_active(context, mid):
    """True while a Super Over is running for this match.

    The main /cipl / /letsplay over-by-over flow is suspended for the duration:
    its callbacks and /rcl must refuse to act so they can't run another
    main-match over and replace the tie with a wrong result.
    """
    return bool(context.bot_data.get(f"so_{mid}"))


async def cipl_resume(context, mid, state=None, *, only_if_stalled=False,
                      lock_timeout=None, allow_quarantined=False):
    """Re-render the current Challenge League prompt from saved state.

    A Challenge League match drives itself through three picks per over
    (bowler → bowling approach → batting approach). If the flow stalls midway —
    a dropped button, a transient send failure — this re-sends the prompt for
    whichever pick is outstanding so the match continues from exactly where it
    left off. It NEVER falls through to the regular-match delivery renderer
    (which would spam "Couldn't show delivery buttons. Retrying automatically…").

    ``only_if_stalled`` (heartbeat, startup sweep) leaves a match alone if its
    inactivity clock turns out to be running once the lock is held — the turn
    that held the lock has just prompted, so re-sending would only duplicate it.
    ``lock_timeout`` bounds the wait for the match lock; a caller that sets it
    gets None back when the lock stayed busy.

    Returns True if a prompt was re-sent, False if there was nothing to resume,
    None if the lock could not be taken in time.
    """
    # Hold the per-match lock so a resume can't interleave with a captain
    # callback or the inactivity timer (both of which lock) and rewind the flow
    # to an older action. Re-read state under the lock for the same reason.
    lock = get_match_lock(mid)
    if lock_timeout is None:
        async with lock:
            return await _resume_locked(context, mid,
                                        only_if_stalled=only_if_stalled,
                                        allow_quarantined=allow_quarantined)
    try:
        await asyncio.wait_for(lock.acquire(), lock_timeout)
    except asyncio.TimeoutError:
        logger.warning("cipl resume: match %s still busy after %ss", mid,
                       lock_timeout)
        return None
    try:
        return await _resume_locked(context, mid, only_if_stalled=only_if_stalled,
                                    allow_quarantined=allow_quarantined)
    finally:
        lock.release()


async def _resume_locked(context, mid, only_if_stalled=False, allow_quarantined=False):
    """``cipl_resume`` with the match lock already held by the caller.

    Split out so the inactivity timeout — which runs inside the lock — can
    re-send a prompt that never reached the chat instead of deadlocking on a
    second acquire of a non-reentrant lock.
    """
    _rcl_stage(context, mid, "flush pending gameplay save")
    # Unsaved progress goes to the DB before anything is re-shown, so the
    # prompt below and the saved row describe the same point in the match.
    # If the DB is still unreachable the in-memory copy (the newest) is used.
    try:
        await _flush_dirty_locked(context, mid)
    except Exception:
        logger.exception("cipl resume: flush failed for match %s", mid)
    if only_if_stalled and timer_armed(context, mid):
        return False
    _rcl_stage(context, mid, "load match checkpoint")
    state = await _gs(context, mid)
    if not is_cipl_state(state):
        return False
    if state.get("recovery_quarantine") and not allow_quarantined:
        _cancel_timer(context, mid)
        return False
    # Always confirm persisted lifecycle before resuming, including auto recovery.
    status = await asyncio.to_thread(_match_row_status, mid)
    if (status == "completed" and state.get("innings") == 2
            and not _super_over_active(context, mid) and _innings_quota_used(state)
            and await _get_next_action(context, mid) != A_COMPLETED):
        # The result landed but the saved pointer still names the last pick.
        # Only run terminal cleanup. Never settle or pay a completed game twice.
        return await _resume_finished_innings(context, mid, state, settled_status=status)
    if status not in ("active", "playing", "in_progress") and not (
            status == "completed" and await _get_next_action(context, mid) == A_COMPLETED):
        _cancel_timer(context, mid)
        return False
    # While a Super Over is live the main over-by-over flow is suspended —
    # never re-prompt it (that could run another main-match over after the
    # regulation overs and overwrite the tie with a wrong result).
    if _super_over_active(context, mid):
        return False
    if state.get("forfeit_super_over"):
        from handlers.super_over import resume_forfeited_super_over
        return await resume_forfeited_super_over(context, mid, state)
    _rcl_stage(context, mid, "check resume pointer and match status")
    action = await _get_next_action(context, mid)
    # A stale runtime state after pause/settlement is not authority to
    # restart the clock or bowl another over. Check only for manual recovery
    # to avoid a new DB read in the heartbeat hot path.
    if not only_if_stalled:
        status = await asyncio.to_thread(_match_row_status,mid)
        if status not in ("active","playing","in_progress"):
            if status=="completed" and action==A_COMPLETED:
                pass  # allow the existing verified terminal cleanup below
            else:
                logger.warning("Manual resume blocked for match %s status=%s",mid,status)
                return False
    if action == A_COMPLETED:
        if state.get("tournament_id"):
            from handlers.tournament_recovery import has_final_card
            status = await asyncio.to_thread(_match_row_status, mid)
            if status != "completed" or not await asyncio.to_thread(has_final_card, mid):
                return False  # preserve evidence for admin recovery
        # Finished match whose cleanup didn't land — clear it so /rcl stops
        # finding the corpse (and can never re-prompt an over on it).
        cleanup_state(context, mid)
        release_match_lock(mid)
        return False
    if medical.pending(state):
        _rcl_stage(context, mid, "pending concussion decision")
        await _prompt_concussion(context, mid, state)
        return state.get("prompt_delivered") is not False
    # The innings has already used its full quota (its over count / 100 balls,
    # all out, or the chase won). /rcl must NEVER re-prompt a pick here: doing
    # so played one over too many whenever an end-of-innings handler had failed
    # part-way (a dropped Telegram send left next_action on the consumed
    # approach pick). Drive the terminal step instead.
    if _innings_quota_used(state):
        try:
            return await _resume_finished_innings(context, mid, state)
        except StaleMatchState:
            return False  # a newer snapshot is saved; its resume is scheduled
    # Saved matches from before the bench fix need their substitutes restored
    # before the resumed prompt decides whether to show the Impact button.
    _rcl_stage(context, mid, "verify eligible players")
    if not await _refresh_tournament_impact_benches(state):
        logger.warning("cipl resume: fixture/bench validation unavailable for %s",mid)
        return False
    try:
        _rcl_stage(context, mid, "re-send outstanding selection")
        # Re-render the outstanding pick. Keep action_msg_id so an approach
        # resume edits the existing prompt IN PLACE (no duplicate), and a
        # bowler resume replaces it via _new_action_message (which deletes the
        # old picker first). Either way the buttons reappear even if the
        # previous prompt was deleted — the edit falls back to a fresh send.
        if cipl_match.awaiting_new_batsman(state) and state.get("current_bowler"):
            # An over parked on a wicket: re-ask for the batsman, or — when the
            # pick already landed and only the rest of the over is missing —
            # bowl it.
            if cipl_match.needs_new_batsman(state):
                await _prompt_new_batsman(context, mid, state)
            else:
                await _run_over(context, mid, state)
        elif await _ispl_resume_prompt(context, mid, state, action):
            pass
        elif action == A_PICK_BOWL_APPROACH and state.get("current_bowler"):
            await _prompt_bowl_approach(context, mid, state)
        elif action == A_PICK_BAT_APPROACH and state.get("current_bowler"):
            await _prompt_bat_approach(context, mid, state)
        else:
            # At the start of an over a stale pointer can safely re-show
            # bowler selection. Never reset a bowler mid-over just because
            # a stored pointer or bowler is malformed.
            if int(state.get("current_ball") or 0)>0 or state.get("over_in_progress"):
                logger.warning("CIPL partial over requires explicit repair match=%s action=%s",mid,action)
                return False
            await _prompt_bowler(context, mid, state, first=True)
        return state.get("prompt_delivered") is not False
    except Exception:
        logger.exception("cipl_resume failed for match %s", mid)
        return False


def _rcl_stage(context, mid, stage):
    # Only track manual requests; the heartbeat uses the same engine.
    key = f"manual_rcl_stage:{mid}"
    if key in context.bot_data:
        context.bot_data[key] = stage
    logger.debug("CIPL recovery match=%s stage=%s", mid, stage)


def _save_settled_scorecard(mid, state, archive_loop):
    """Write the final scorecard a settled match was interrupted before saving.

    Only the scorecard: accounting already committed and must not run again.
    Does nothing when the card exists. Blocking — call via asyncio.to_thread.
    """
    from services.match_webapp_service import save_final_scorecard
    result = cipl_match.compute_result(state)
    session = get_session()
    try:
        match = session.get(Match, mid)
        text = None
        if match and match.margin_type == "super over":
            # The live state still reads as a tie; the row holds the decider.
            winner = next((state.get(f"{side}_team_name") for side in ("bat", "bowl")
                           if state.get(f"{side}_team_id") == match.winner_id), None)
            text = f"{winner} won (Super Over)" if winner else None
        elif result["tie"]:
            text = "Match Tied"
        else:
            text = (f"{result['winner']} beat {result['loser']} by "
                    f"{result['margin']} {result['margin_type']}")
        try:
            potm = _cipl_calc_potm(state, None if result["tie"] else result.get("winner"))
        except Exception:
            logger.exception("cipl archive POTM failed for match %s", mid)
            potm = None
        saved = save_final_scorecard(session, mid, result_text=text, potm=potm,
                                     archive_loop=archive_loop, arena_state=copy.deepcopy(state))
        session.commit()
        return saved
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


async def _resume_finished_innings(context, mid, state, *, settled_status=None):
    """Resume a match whose innings is over but whose end handler didn't finish.

    Innings 1 → run the innings break (which starts the chase from over 1).
    Innings 2 → the match is decided. If the DB already recorded the result, the
    stale live state is simply cleaned up (re-running the finalizer would pay the
    rewards a second time); otherwise the result is posted properly.
    Returns True — the resume was handled either way.
    """
    if state.get("innings", 1) == 1:
        logger.info("cipl resume: innings 1 quota used for match %s — "
                    "running the innings break instead of another over", mid)
        _rcl_stage(context, mid, "start second innings")
        await _innings_break(context, mid, state)
        latest = context.bot_data.get(_mem_key(mid), state)
        return latest.get("prompt_delivered") is not False

    _rcl_stage(context, mid, "verify final match status")
    status = settled_status or await asyncio.to_thread(_match_row_status, mid)
    if status in ("completed", "abandoned", "cancelled"):
        if state.get("tournament_id"):
            from handlers.tournament_recovery import has_final_card
            if status != "completed" or not await asyncio.to_thread(has_final_card, mid):
                await context.bot.send_message(
                    state["chat_id"],
                    f"Final innings saved, but official result is not verified. "
                    f"Ask a bot admin to use /recovermatch {mid}.")
                return True  # preserve the only surviving final innings
        elif status == "completed":
            try:
                saved = await asyncio.to_thread(
                    _save_settled_scorecard, mid, state, asyncio.get_running_loop())
            except Exception:
                logger.exception("cipl resume: final scorecard of match %s not saved", mid)
                saved = False
            if not saved:
                return False  # keep the only copy of the innings for the next try
        logger.info("cipl resume: match %s already %s — clearing stale state",
                    mid, status)
        try:
            await context.bot.send_message(
                state["chat_id"],
                "🏁 <b>This match is already over.</b>\n"
                "The full quota of overs has been bowled — there's nothing left "
                "to resume. Start a new one with /cipl or /letsplay.",
                parse_mode="HTML")
        except Exception:
            logger.exception("cipl resume completion notice failed for %s", mid)
        cleanup_state(context, mid)
        release_match_lock(mid)
        return True

    logger.info("cipl resume: innings 2 quota used for match %s — posting the "
                "result instead of another over", mid)
    _rcl_stage(context, mid, "finalize decided match")
    return await _complete_match(context, mid, state) is not False


RCL_LOCK_TIMEOUT = 15  # seconds /rcl waits for a busy match before saying so
RCL_COOLDOWN = 5  # seconds between two resumes of the same match
RCL_FEEDBACK_TIMEOUT = 20  # report a slow step without cancelling its DB work

RCL_USAGE = ("ℹ️ Usage: <code>/rcl</code> resumes the match in this chat, "
             "<code>/rcl &lt;MatchId&gt;</code> resumes a match by its id.")


def _parse_match_id(arg):
    """``123`` / ``#123`` / ``M123`` → 123, or None when it isn't an id.

    A Live Event token (``event-12`` / ``competition-7``) is deliberately not an
    id: it names a match in another container, and the Live Event bridge
    (``handlers.event_studio.handle_match_command``) owns it. Returning None
    here is what lets the bridge run first instead of the caller printing a
    usage line at a token it simply does not handle.
    """
    from services import match_resolver

    parsed = match_resolver.parse_token(arg)
    return parsed[1] if parsed and parsed[0] == match_resolver.NS_MATCH else None


def _rcl_cooldown_left(context, mid):
    """Seconds until ``mid`` may be resumed again; stamps the clock when 0.

    Two resumes a second apart both re-render the prompt (and restart its
    timer), so a double-tapped /rcl just spammed the chat — one per window.
    """
    key = f"rcl_cd_{mid}"
    now = time.monotonic()
    last = context.bot_data.get(key)
    if isinstance(last, (int, float)) and now - last < RCL_COOLDOWN:
        return max(1, int(RCL_COOLDOWN - (now - last) + 0.999))
    context.bot_data[key] = now
    return 0


def _captain_matches_elsewhere(context, tg_id, cid):
    """Live /rcl matches in other chats where ``tg_id`` is a captain."""
    if tg_id is None:
        return []
    mids = []
    for k, v in list(context.bot_data.items()):
        if (isinstance(k, str) and k.startswith("ms_") and isinstance(v, dict)
                and v.get("chat_id") != cid and tg_id is not None
                and ((is_cipl_state(v) and tg_id in (v.get("bat_user_tg"), v.get("bowl_user_tg")))
                     or (v.get("mode") in ("threetc", "mtest") and
                         any(t.get("user_tg") == tg_id for t in v.get("teams", ()))))):
            try:
                mids.append(int(k.split("_", 1)[1]))
            except (ValueError, IndexError):
                continue
    return sorted(set(mids), reverse=True)


async def rcl_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/rcl [MatchId] — resume a stuck Challenge League / Lets Play match.

    Also serves /resume and /r whenever the chat's match is an over-by-over
    one. With no argument it finds the match in this chat; with an id it
    resumes that match (the prompt is re-sent in the match's own chat).
    """
    chat = update.effective_chat
    if chat is None:
        return
    cid = chat.id
    requester = update.effective_user.id if update.effective_user else None
    args = list(getattr(context, "args", None) or [])

    # A Live Event fixture is a Challenge League match too, but its state lives
    # in its own container, so it is resumed by the Events bridge rather than
    # through the match lock below. A typed token goes straight there.
    from handlers.event_studio import handle_match_command
    if await handle_match_command(update, context, "recover"):
        return

    # 3-Team Cricket keeps its state out of the CIPL machinery (its mode is
    # "threetc", which is_cipl_state rejects), so the lookups below would never
    # find it and /rcl would wrongly report "no match". Hand a 3TC game — named
    # by a typed id, or the one live in this chat — to its own resume path,
    # which re-renders the current picker under the 3TC lock. Imported inside
    # the function: threetc_play imports this module at load time.
    # A Mini Test keeps its own state the same way.
    from handlers import mtest_play, threetc_play

    if args:
        found_mid = _parse_match_id(args[0])
        if found_mid is None:
            await update.message.reply_text(RCL_USAGE, parse_mode="HTML")
            return
        found_state = await _gs(context, found_mid)
        if threetc_play.is_threetc_state(found_state):
            await threetc_play.threetc_resume_handler(update, context, mid=found_mid)
            return
        if mtest_play.is_mtest_state(found_state):
            await mtest_play.resume(update, context, found_mid)
            return
        if not is_cipl_state(found_state):
            await update.message.reply_text(
                f"⚠️ No playable Challenge League state found for match #{found_mid}. "
                f"If saved, use /continue {found_mid}. For a broken tournament match, "
                f"ask an admin to inspect /matchdebug {found_mid} or /blackboxrestore {found_mid}.")
            return
    else:
        found_mid, found_state = await _find_cipl_match_in_chat(context, cid)
        if found_mid is None:
            # No Challenge League / Lets Play match here — but a 3TC match (its
            # own state) might be, so try it before giving up. Only reached once
            # the CIPL lookup is empty, so a normal match never pays for this.
            # Fails open: an unreachable database must not turn /rcl into a
            # crash, exactly as the rest of the resume path treats it.
            try:
                tc_mid = await threetc_play._match_in_chat(cid)
            except Exception:
                logger.exception("rcl: 3TC in-chat lookup failed for chat %s", cid)
                tc_mid = None
            if tc_mid is not None:
                await threetc_play.threetc_resume_handler(update, context, mid=tc_mid)
                return
            try:
                test_mid = await mtest_play.match_in_chat(cid)
            except Exception:
                logger.exception("rcl: Test in-chat lookup failed for chat %s", cid)
                test_mid = None
            if test_mid is not None:
                await mtest_play.resume(update, context, test_mid)
                return
            # Nothing in this chat: now the caller's own Live Event fixture,
            # with no id to look up. The in-chat match always wins, so this can
            # only run once that lookup came back empty.
            if await handle_match_command(update, context, "recover", auto=True):
                return
            elsewhere = _captain_matches_elsewhere(context, requester, cid)
            if elsewhere:
                ids = ", ".join(f"<code>/rcl {m}</code>" for m in elsewhere[:5])
                await update.message.reply_text(
                    "❌ No active match in this chat — but you're captaining "
                    f"one elsewhere. Resume it with {ids}", parse_mode="HTML")
                return
            await update.message.reply_text(
                "❌ No active Challenge League, Lets Play, ISPL or Test match in "
                "this chat to resume.\nPaused one? /continue picks it up again.\n\n"
                + RCL_USAGE,
                parse_mode="HTML")
            return

    # Only the two captains in this match may resume it — otherwise any group
    # member could reset another match's prompt/timer flow.
    captains = {found_state.get("bat_user_tg"), found_state.get("bowl_user_tg")}
    if requester not in captains:
        await update.message.reply_text(
            "❌ Only the two captains in this match can use /rcl to resume it.")
        return

    task_key = f"manual_rcl_task:{found_mid}"
    stage_key = f"manual_rcl_stage:{found_mid}"
    existing = context.bot_data.get(task_key)
    if existing is not None and not existing.done():
        await update.message.reply_text(
            f"Match #{found_mid}: recovery already running. "
            f"Stage: {context.bot_data.get(stage_key, 'checking match state')}. "
            "No second recovery was started.")
        return

    wait = _rcl_cooldown_left(context, found_mid)
    if wait:
        await update.message.reply_text(
            f"⏳ Please wait {wait}s before resuming match #{found_mid} again.")
        return

    other_chat = found_state.get("chat_id") not in (None, cid)
    where_note = ("\n📍 <i>The prompt was re-sent in that match's chat.</i>"
                  if other_chat else "")

    if _super_over_active(context, found_mid):
        # The main match is over and a Super Over is live — re-render its prompt
        # (selection or current ball) just like /resume, instead of touching the
        # suspended main flow.
        from handlers.super_over import resume_super_over
        await update.message.reply_text(
            f"🔄 <b>Resuming Super Over…</b> (match #{found_mid}){where_note}",
            parse_mode="HTML")
        ok = await resume_super_over(context, found_mid)
        if not ok:
            await update.message.reply_text(
                "⚠️ Couldn't re-show the Super Over right now. Please try again. "
                "If it stays stuck, ask an admin to inspect its evidence; do not clear it.")
        return

    # Label the resume after whichever mode this match is (Lets Play vs cipl).
    _label = "Lets Play" if found_state.get("is_letsplay") else "Challenge League"

    # Name the point the match resumes from, read from the saved snapshot (not
    # whatever this process last held), so the chat can see nothing was
    # rewound.
    where = ""
    current = await _gs(context, found_mid)
    if is_cipl_state(current):
        try:
            where = (f"\n🏏 <b>{html.escape(str(current['bat_team_name']))}</b> "
                     f"{cipl_match.format_score(current)} ({_progress(current)})")
        except Exception:
            logger.exception("cipl resume score line failed for match %s",
                             found_mid)
    await update.message.reply_text(
        f"🔄 <b>Resuming {_label} match #{found_mid}…</b>{where}{where_note}",
        parse_mode="HTML")
    # A timeout on to_thread does not stop its SQL transaction. Keep a single
    # tracked task alive and report progress rather than cancel and retry it.
    context.bot_data[stage_key] = "acquire match lock"

    async def run_manual_recovery():
        try:
            ok = await cipl_resume(context, found_mid, found_state,
                                   lock_timeout=RCL_LOCK_TIMEOUT, allow_quarantined=True)
            if ok is None:
                await update.message.reply_text(
                    f"Match #{found_mid}: the current match step is still finishing. "
                    "No duplicate recovery was started. Do not clear the match.")
                return
            if not ok:
                status = await asyncio.to_thread(_match_row_status,found_mid)
                if status=="completed":
                    advice=(f"Match #{found_mid}: completed. Use /recovermatch {found_mid} "
                            "if tournament results or files are missing."
                            if found_state.get("tournament_id") else
                            f"Match #{found_mid}: completed. Check the final scorecard.")
                elif status=="paused":
                    advice=f"Match #{found_mid}: paused. Use /continue {found_mid}."
                elif (await _gs(context, found_mid) or {}).get("recovery_quarantine"):
                    advice=(f"Match #{found_mid}: recovery quarantined — original chat is unreachable. "
                            "Restore bot access to that chat before retrying /rcl. "
                            "Checkpoint retained; no automatic forfeit.")
                else:
                    advice=(f"Match #{found_mid}: resume did not succeed.\n"
                            f"Status: {status or 'unavailable'}\n"
                            f"Stage: {context.bot_data.get(stage_key, 'unknown')}\n"
                            "Saved evidence has not been deliberately cleared. "
                            "Ask an admin to inspect server logs before replaying.")
                await update.message.reply_text(advice)
            else:
                status=await asyncio.to_thread(_match_row_status,found_mid)
                if status=="completed":
                    await update.message.reply_text(
                        f"Match #{found_mid}: result recorded. "
                        "Scorecard delivery may be queued separately.")
                else:
                    latest=await _gs(context,found_mid)
                    if is_cipl_state(latest) and latest.get("prompt_delivered") is False:
                        await update.message.reply_text(
                            f"Match #{found_mid}: progress saved but prompt delivery failed. "
                            "Use /rcl again; do not replay the over.")
                    elif is_cipl_state(latest) and _innings_quota_used(found_state) and found_state.get("innings")==1 and latest.get("innings")==2:
                        await update.message.reply_text(
                            f"Match #{found_mid}: second innings restored. Target: {latest.get('target','unknown')}.")
        except Exception as exc:
            logger.exception("Manual /rcl failed for match %s stage=%s",
                             found_mid,context.bot_data.get(stage_key))
            await update.message.reply_text(
                f"Match #{found_mid}: recovery incomplete.\n"
                f"Stage: {context.bot_data.get(stage_key,'unknown')}\n"
                f"Error type: {type(exc).__name__}\n"
                "Official accounting may already have committed. Do not clear or replay the match.")
        finally:
            # Keep the shared five-second cooldown after a fast recovery.
            context.bot_data.pop(stage_key,None)

    task=asyncio.create_task(run_manual_recovery(),name=task_key)
    context.bot_data[task_key]=task
    def done(finished):
        if context.bot_data.get(task_key) is finished:
            context.bot_data.pop(task_key,None)
        if not finished.cancelled() and finished.exception():
            logger.error("Manual recovery feedback failed match=%s type=%s",
                         found_mid,type(finished.exception()).__name__)
    task.add_done_callback(done)
    try:
        await asyncio.wait_for(asyncio.shield(task),timeout=RCL_FEEDBACK_TIMEOUT)
    except asyncio.TimeoutError:
        await update.message.reply_text(
            f"Match #{found_mid}: recovery still running.\n"
            f"Stage: {context.bot_data.get(stage_key,'checking match state')}\n"
            "The existing operation was not cancelled. A repeated /rcl will show its status.")


async def _find_cipl_match_in_chat(context, cid):
    """Return (match_id, state) for a live Challenge League match in ``cid``.

    Checks the in-memory state cache first (picking the most recent match by id),
    then falls back to the DB so a match that survived a restart can still be
    resumed. Returns (None, None) if none.
    """
    best_mid, best_state = None, None
    for k, v in list(context.bot_data.items()):
        if (isinstance(k, str) and k.startswith("ms_")
                and isinstance(v, dict)
                and v.get("chat_id") == cid
                and is_cipl_state(v)):
            try:
                kid = int(k.split("_", 1)[1])
            except (ValueError, IndexError):
                continue
            if best_mid is None or kid > best_mid:
                best_mid, best_state = kid, v
    if best_mid is not None:
        return best_mid, best_state

    # DB fallback — find unfinished matches in this chat and rehydrate state.
    # Run the blocking query in a worker thread so /rcl can't freeze the loop.
    def _query_open_mids():
        session = get_session()
        try:
            rows = (session.query(Match)
                    .filter(Match.chat_id == cid,
                            Match.status.in_(("playing", "active", "in_progress", "toss", "selecting")))
                    .order_by(Match.id.desc())
                    .all())
            return [m.id for m in rows]
        except Exception:
            logger.exception("cipl resume DB lookup failed for chat %s", cid)
            return []
        finally:
            session.close()

    mids = await asyncio.to_thread(_query_open_mids)
    for mid in mids:
        state = await _gs(context, mid)
        if is_cipl_state(state):
            return mid, state
    return None, None


# ════════════════════════════════════════════════════════════════════
# Callbacks
# ════════════════════════════════════════════════════════════════════

# Every pick in the over flow goes through submit_pick, whichever surface it
# came from — a chat button or the Mini App (services.bot_bridge) — so both
# enforce exactly the same rules and drive exactly the same continuation.
PICK_CONCUSSION = "concussion"


def _pick_surface_error(state, source):
    """The refusal for a pick made on the wrong surface, or None."""
    if source == "app" and not _app_mode(state):
        return ("💬 This match is played in the chat. Type /playapp in the "
                "chat to move it to the Mini App.")
    if source == "chat" and _app_mode(state):
        return ("📱 This match is played in the Mini App — tap 🎮 Play in Mini "
                "App (or /playchat to move it back to the chat).")
    return None


def _pick_actor_error(state, kind, actor_tg):
    """The refusal for a pick made by the wrong captain, or None."""
    # PICK_TAPE_OVER is the bowling side's call (ISPL §59a); the other three
    # ISPL decisions belong to the batting captain and fall through below.
    if kind in (PICK_BOWLER, PICK_BOWL_APPROACH, PICK_TAPE_OVER):
        if actor_tg != state.get("bowl_user_tg"):
            return ("Only the bowling captain picks the bowler."
                    if kind == PICK_BOWLER else
                    "Only the bowling captain picks this.")
    elif actor_tg != state.get("bat_user_tg"):
        return ("Only the batting captain picks the new batsman."
                if kind == PICK_NEW_BATSMAN else
                "Only the batting captain picks this.")
    return None


async def submit_pick(context, mid, actor_tg, kind, value, on_accept=None,
                      source="chat", prompt=None):
    """Validate and apply one pick of the over flow, then carry the match on.

    ``kind`` is one of PICK_BOWLER (``value`` = roster id), PICK_BOWL_APPROACH /
    PICK_BAT_APPROACH (``value`` = index into the approach list) or
    PICK_NEW_BATSMAN (``value`` = roster id). ``on_accept`` is awaited the moment
    the pick passes validation — before the (slow) continuation — so a chat
    button can be acknowledged and a Mini App request answered straight away.

    ``source`` is ``"chat"`` (a button) or ``"app"`` (the Mini App). A bot match
    is played on the surface it was started for (``/lpbot chat`` / ``app``); a
    pick from the other one is refused. Chat callbacks carry the chat and message
    ids in ``prompt`` so a replaced card cannot act on a later turn.

    Returns ``(True, None)`` when the pick was taken, else ``(False, reason)``.
    """
    if kind == PICK_CONCUSSION:
        return await submit_concussion(context, mid, actor_tg, value,
                                       on_accept=on_accept, source=source)
    if kind not in _PICK_ACTION:
        return False, "Invalid selection."
    try:
        value = int(value)
    except (TypeError, ValueError):
        return False, "Invalid selection."
    async with get_match_lock(mid):
        state = await _gs(context, mid)
        if not state:
            return False, "Match not found."
        if _super_over_active(context, mid):
            return False, "🔥 Super Over in progress — the main match is over."
        if medical.pending(state):
            return False, "Play is paused. The affected captain must choose a concussion substitute."
        err = _pick_actor_error(state, kind, actor_tg)
        if err:
            return False, err
        # The ISPL turns are asked in the chat even when the match is played in
        # the Mini App, which has no screen for them.
        err = (None if source == "chat" and kind in ISPL_PICK_SIDE
               else _pick_surface_error(state, source))
        if err:
            return False, err
        if _innings_quota_used(state):
            return False, ("This innings is already over — the full quota of "
                           "overs has been bowled.")
        try:
            selected = validate_cipl_pick(state, await _get_next_action(context, mid), kind, value)
        except ValueError as exc:
            return False, str(exc)
        if prompt is not None and prompt != (state["chat_id"], state.get("action_msg_id")):
            return False, "This card was replaced. Use the latest match card."

        _cancel_timer(context, mid)
        if state.get("cipl_turn_id"):
            # Publish consumption before acknowledging or starting slow work.
            state["cipl_turn_id"] = None
            state["prompt_delivered"] = False
            try:
                await _ss(context, mid, state)
            except StaleMatchState:
                return False, "This turn changed. Open the latest match controls."
            if _is_dirty(context, mid):
                _schedule_cipl_recovery(context, mid, force=True)
                return False, "Connection interrupted. Your turn will be refreshed."
        if on_accept is not None:
            try:
                await on_accept()
            except Exception:
                logger.debug("cipl pick acknowledgement failed", exc_info=True)

        if kind != PICK_NEW_BATSMAN:
            apply_cipl_pick(state, kind, selected)
            # Captain Decision Review — log this human choice, attributed to the
            # controller who actually made it (actor_tg is the validated
            # controlling captain, handover included). Bot picks never reach
            # submit_pick, so they are excluded by construction. Never disturbs
            # the live match.
            if kind in (PICK_BOWLER, PICK_BOWL_APPROACH, PICK_BAT_APPROACH):
                try:
                    from services import captain_review
                    captain_review.capture_decision(state, kind, selected, actor_tg)
                except Exception:
                    logger.debug("decision capture failed", exc_info=True)
        if kind in (PICK_F50_OVER, PICK_F50_BOWLER, PICK_TAPE_OVER, PICK_BATTING_PP):
            try:
                await _ss(context, mid, state)
                await _ispl_advance(context, mid, state, kind)
            except Exception:
                await _recover_from_error(context, mid, "ISPL special-over prompt")
        elif kind == PICK_BOWLER:
            try:
                # ISPL: the tape-ball decision sits between the bowler and the
                # bowling plan.
                if await _ispl_after_bowler(context, mid, state):
                    return True, None
                await _ss(context, mid, state, next_action=A_PICK_BOWL_APPROACH)
                await _prompt_bowl_approach(context, mid, state)
            except Exception:
                await _recover_from_error(context, mid, "bowling-approach prompt")
        elif kind == PICK_BOWL_APPROACH:
            try:
                # ISPL: the batting powerplay is decided before the batting plan.
                if await _ispl_after_bowl_approach(context, mid, state):
                    return True, None
                await _ss(context, mid, state)
                await _prompt_bat_approach(context, mid, state)
            except Exception:
                await _recover_from_error(context, mid, "batting-approach prompt")
        elif kind == PICK_BAT_APPROACH:
            try:
                await _ss(context, mid, state)
                await _run_over(context, mid, state)
            except Exception:
                await _recover_from_error(context, mid, "over simulation")
        else:
            try:
                await _send_in_batsman(context, mid, state, selected)
            except Exception:
                await _recover_from_error(context, mid, "over resume")
    return True, None


async def _pick_from_callback(update):
    """Parse ``cipl_<x>_<mid>_<value>`` and hand it to submit_pick."""
    q = update.callback_query
    try:
        _, _, mid, value = q.data.split("_")
        mid, value = int(mid), int(value)
    except Exception:
        await q.answer("Invalid selection.", show_alert=True)
        return None
    return q, mid, value


async def _run_pick_callback(update, context, kind):
    parsed = await _pick_from_callback(update)
    if parsed is None:
        return
    q, mid, value = parsed
    message = q.message
    prompt = (message.chat_id, message.message_id) if message is not None else None
    ok, reason = await submit_pick(context, mid, q.from_user.id, kind, value,
                                   on_accept=q.answer, prompt=prompt)
    if not ok:
        await q.answer(reason, show_alert=True)


async def cipl_bowler_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _run_pick_callback(update, context, PICK_BOWLER)


async def cipl_bowlapp_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _run_pick_callback(update, context, PICK_BOWL_APPROACH)


async def cipl_batapp_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _run_pick_callback(update, context, PICK_BAT_APPROACH)


async def cipl_newbat_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``cipl_newbat_<mid>_<rid>`` — the batting captain sends in a batsman."""
    await _run_pick_callback(update, context, PICK_NEW_BATSMAN)


# ── ISPL special-over buttons (services/ispl_rules.py) ──

async def cipl_f50over_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``cipl_f50ov_<mid>_<over>`` — 0 declines, else the over (6/7/8)."""
    await _run_pick_callback(update, context, PICK_F50_OVER)


async def cipl_f50bowler_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``cipl_f50bw_<mid>_<rid>`` — the bowler challenged for the 50-50 over."""
    await _run_pick_callback(update, context, PICK_F50_BOWLER)


async def cipl_tape_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``cipl_tape_<mid>_<0|1>`` — bowl this over with the tape ball?"""
    await _run_pick_callback(update, context, PICK_TAPE_OVER)


async def cipl_battingpp_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``cipl_bpp_<mid>_<0|1>`` — take the batting powerplay this over?"""
    await _run_pick_callback(update, context, PICK_BATTING_PP)



# ════════════════════════════════════════════════════════════════════
# Over execution + progression
# ════════════════════════════════════════════════════════════════════

# ════════════════════════════════════════════════════════════════════
# Impact Player — one swap per side, between overs or at the innings break
# ════════════════════════════════════════════════════════════════════
#
# The Mini App never makes this swap for these matches (even a bot match, which
# is otherwise playable there — see services.crickidex_arena), so the picker
# lives in the chat.
# Three taps — who goes out, who comes in, where they bat — then confirm.
#
# The window is simply "before the over is simulated": an over runs in one go,
# so there is no mid-over moment to protect, and the innings break is just the
# bowler pick before the first over of the chase.


def _imp_cb(prefix, owner_tg, *parts):
    """Owner-tagged callback data for the Impact Player picker.

    ``("cipl_impo_", 11, 7, 9)`` -> ``"cipl_impo_u11_7_9"``. The owner id rides
    in the data so the lock is stateless: a restart empties the button-owner
    registry, and without the tag every picker in flight would fall open to the
    other captain (services/button_access.check_callback_owner).
    """
    from services.button_access import tag_owner
    tagged = tag_owner(prefix, owner_tg)
    return "_".join([tagged] + [str(x) for x in parts])


def _imp_parse(prefix, data, count):
    """Read back ``_imp_cb`` data as ``count`` ints, or None if it is malformed.

    Untagged data (a button from before this shipped) still parses, and is then
    caught by the per-captain checks in the handler.
    """
    from services.button_access import split_owner
    _owner, rest = split_owner(prefix, data or "", separator="_")
    parts = [p for p in rest.split("_") if p != ""]
    if len(parts) != count:
        return None
    try:
        return [int(p) for p in parts]
    except (TypeError, ValueError):
        return None


async def _impact_edit(q, text, keyboard):
    """Edit the picker's OWN message (the one the tapped button sits on).

    Deliberately not _edit_action_message: that targets state["action_msg_id"],
    which is the bowler/approach prompt. Editing it here would wipe the prompt
    the other captain is waiting on.
    """
    try:
        await q.edit_message_text(
            text, parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard) if keyboard else None)
    except Exception:
        logger.debug("impact picker edit failed", exc_info=True)


def _impact_cancel_kb(mid, owner_tg):
    return [[InlineKeyboardButton(
        "✖️ Cancel", callback_data=_imp_cb("cipl_impx_", owner_tg, mid))]]


async def _refresh_tournament_impact_benches(state):
    """Keep DB work outside the pure Impact Player rules and event loop."""
    if not state.get("tournament_id"):
        return True

    def refresh():
        from services import injury_service
        session = get_session()
        try:
            injury_service.filter_impact_benches(session, state)
        finally:
            session.close()

    try:
        await asyncio.to_thread(refresh)
        return True
    except Exception:
        logger.exception("cipl: could not check tournament impact injuries")
        return False


async def _prompt_concussion(context, mid, state):
    """A persisted medical decision; no normal pick is live alongside it."""
    incident = medical.pending(state)
    if not incident:
        return
    _cancel_timer(context, mid)
    if not await _refresh_tournament_impact_benches(state):
        await _mark_prompt_delivered(context, mid, state, False, A_PICK_CONCUSSION)
        return
    opts = medical.options(state, incident['user_id'])
    if _is_bot_match(state) and incident['user_id'] == state.get('bot_user_id') and opts.get('can_use'):
        ok, _message = await _resolve_concussion(context, mid, state)
        if not ok:
            await _mark_prompt_delivered(context, mid, state, False, A_PICK_CONCUSSION)
        return
    side = opts.get('side') or impact_player.cipl_side(state, incident['user_id'])
    actor = state.get(f'{side}_user_tg')
    same_role = ("Same role" if impact_player.overseas_rule_disabled(state, side)
                 else "Same role and overseas status")
    text = (f"{_header(state)}\n\n🩺 <b>MEDICAL TIMEOUT</b>\n"
            f"{html.escape(incident['out_player'])} — {html.escape(incident['injury'])}.\n"
            f"{_mention_tg(state, actor)}, choose one concussion substitute.\n"
            f"{same_role}. Both ratings within 10 points.\n"
            "✅ Playing XI rules apply · Impact Player unchanged.\n"
            "The injured player cannot return. No wicket is charged.\n\n")
    rows = [[InlineKeyboardButton(
        f"{p['name']} · BAT {p.get('bat_rating', 0)} / BOWL {p.get('bowl_rating', 0)}",
        callback_data=_imp_cb('cipl_cs_', actor, mid, p['roster_id']))]
        for p in opts.get('incoming_options') or []]
    if not rows:
        text += html.escape(opts['message'])
    elif _app_mode(state):
        # The medical choice is available in the app and on this recovery
        # prompt, so switching surfaces cannot strand an injured side.
        text += 'Choose below or open the Mini App. Closest legal reserve is chosen on timeout.'
    else:
        text += 'Choose below. Closest legal reserve is chosen on timeout; no fine.'
    try:
        await _new_action_message(context, state, text, rows)
        delivered = True
    except Exception as exc:
        _flag_chat_unreachable(state, exc)
        logger.exception('cipl: medical prompt failed for match %s', mid)
        delivered = False
    await _mark_prompt_delivered(context, mid, state, delivered, A_PICK_CONCUSSION)


async def _resolve_concussion(context, mid, state, roster_id=None, on_accept=None):
    """Caller holds the match lock. Bots and timeouts share captain validation."""
    incident = medical.pending(state)
    if not incident:
        return False, 'No concussion substitute is pending.'
    if not await _refresh_tournament_impact_benches(state):
        return False, "Couldn't check injured reserves. Please try again."
    if roster_id is None:
        choice = medical.best_reserve(medical.options(state, incident['user_id']))
        if not choice:
            await _prompt_concussion(context, mid, state)
            return False, 'No fit like-for-like reserve; play remains paused.'
        roster_id = choice['roster_id']
    ok, message, rec = medical.use(state, incident['user_id'], roster_id, A_PICK_CONCUSSION)
    if not ok:
        return False, message
    # Commit the medical budget, retired identity and new XI before acknowledging
    # the pick or resuming. Duplicate/stale requests then cannot consume it twice.
    await _ss(context, mid, state, next_action=A_PICK_CIPL_BOWLER)
    _cancel_timer(context, mid)
    if on_accept is not None:
        try:
            await on_accept()
        except Exception:
            logger.debug('medical acknowledgement failed', exc_info=True)
    try:
        await context.bot.send_message(state['chat_id'], html.escape(message), parse_mode='HTML')
    except Exception:
        logger.exception('medical substitution notice failed for match %s', mid)
    try:
        await _prompt_bowler(context, mid, state, first=True)
    except Exception:
        await _recover_from_error(context, mid, 'bowler prompt after medical substitute')
    return True, message


async def submit_concussion(context, mid, actor_tg, roster_id, on_accept=None, source='chat'):
    try:
        roster_id = int(roster_id)
    except (TypeError, ValueError):
        return False, 'Choose a reserve.'
    async with get_match_lock(mid):
        state = await _gs(context, mid)
        if not is_cipl_state(state) or _super_over_active(context, mid):
            return False, 'No live medical pause in this match.'
        incident = medical.pending(state)
        if not incident:
            return False, 'This medical selection has already been resolved.'
        uid = _user_id_for_tg(state, actor_tg)
        if uid is None or str(uid) != str(incident['user_id']):
            return False, 'Only the injured team’s captain can choose the substitute.'
        if await _get_next_action(context, mid) != A_PICK_CONCUSSION:
            return False, 'The match moved on; reopen the medical prompt.'
        try:
            return await _resolve_concussion(context, mid, state, roster_id, on_accept)
        except StaleMatchState:
            return False, 'The match moved on while you chose. Reopen the medical prompt.'


async def cipl_concussion_callback(update, context):
    q = update.callback_query
    parsed = _imp_parse('cipl_cs_', q.data, 2)
    if parsed is None:
        await q.answer('Invalid medical selection.', show_alert=True)
        return
    mid, roster_id = parsed
    ok, message = await submit_concussion(context, mid, q.from_user.id, roster_id,
                                         on_accept=lambda: q.answer('Concussion substitute confirmed.'))
    if not ok:
        await q.answer(message, show_alert=True)


async def concussion_handler(update, context):
    """/concussion reopens a pending assessment after a deleted prompt/restart."""
    mid, state = await _find_cipl_match_in_chat(context, update.effective_chat.id)
    if mid is None or not medical.pending(state):
        # A Live Event fixture applies its medical substitutions inside the
        # over (cipl_match.simulate_over) and reports them on the over card, so
        # there is nothing to reopen. Say that, instead of "no live match".
        from services import match_resolver
        if await match_resolver.aevent_fallback(
                update.effective_user.id, chat_id=update.effective_chat.id,
                with_state=False):
            await update.effective_message.reply_text(
                'Concussion substitutes are applied automatically in official '
                'Live Event fixtures.')
            return
        await update.effective_message.reply_text('No concussion substitute is pending in this chat.')
        return
    async with get_match_lock(mid):
        state = await _gs(context, mid)
        incident = medical.pending(state)
        uid = _user_id_for_tg(state, update.effective_user.id)
        if not incident or uid is None or str(uid) != str(incident['user_id']):
            await update.effective_message.reply_text('Only the affected captain can reopen this medical selection.')
            return
        await _prompt_concussion(context, mid, state)


async def _impact_guard(context, q, mid):
    """Shared entry checks. Returns ``(state, opts)`` or ``(None, None)``."""
    state = await _gs(context, mid)
    if not state or not is_cipl_state(state):
        await q.answer("Match not found.", show_alert=True)
        return None, None
    if _super_over_active(context, mid):
        await q.answer("🔥 Super Over in progress.", show_alert=True)
        return None, None
    user_id = _user_id_for_tg(state, q.from_user.id)
    if user_id is None:
        await q.answer("Only the two captains can use Impact Player.",
                       show_alert=True)
        return None, None
    na = await _get_next_action(context, mid)
    if not await _refresh_tournament_impact_benches(state):
        await q.answer("Couldn't check injuries. Please try again.", show_alert=True)
        return None, None
    opts = impact_player.cipl_options(state, user_id, na)
    if not opts.get("ok"):
        await q.answer(opts.get("message", "Unavailable."), show_alert=True)
        return None, None
    if not opts.get("can_use"):
        await q.answer(opts.get("message", "Unavailable."), show_alert=True)
        return None, None
    return state, opts


def _user_id_for_tg(state, tg_id):
    """Map a Telegram id to the DB user id of the side they captain."""
    if tg_id == state.get("bat_user_tg"):
        return state.get("bat_team_id")
    if tg_id == state.get("bowl_user_tg"):
        return state.get("bowl_team_id")
    return None


def _impact_unavailable_text(opts, next_action):
    """Why the swap is off the table right now, in words that say what to do.

    ``cipl_options`` already explains "already used" and "no substitutes"; the
    one it cannot phrase well is a captain arriving between the approach picks
    and the next bowler prompt, where the generic "only between overs" line
    reads as a refusal rather than "wait a moment".
    """
    # Already used, or this IS a legal window and the blocker is something
    # concrete (no substitutes left) — cipl_options phrases both better.
    if opts.get("used") or opts.get("legal_break"):
        return opts.get("message", "Impact Player is unavailable.")
    if next_action == A_COMPLETED:
        return "That match is over."
    return ("⏳ The over is being bowled — tap 🔄 Impact Player, or send "
            "/impact again, once the next bowler prompt appears.")


def _impact_label(p):
    """A picker button: name, card rating, and ✈️ for an overseas player."""
    plane = " ✈️" if p.get("is_overseas") else ""
    return f"{p['name']}{plane} ({cipl_match.display_rating(p)})"


def impact_batting_slots(state, side, outgoing):
    if side == "bat":
        return impact_player.cipl_batting_slots(state, outgoing)
    future = [p for p in impact_player.active_players(state.get("bowl_xi") or [])
              if p.get("roster_id") != outgoing]
    return [(i, "Open" if i < 2 else f"Before {p['name']}") for i, p in enumerate(future)] + [
        (len(future), "Last")]


def _impact_overseas_block(state, side, offered=None, bench=None):
    """The effective overseas rule as the picker shows it.

    Overseas substitutes the rule filters out simply vanish from the buttons,
    so step 2 also says how many were held back and why.
    """
    line = impact_player.overseas_status_line(state, side)
    if not line:
        return ""
    out = [html.escape(line)]
    status = impact_player.overseas_status(state, side)
    if offered is not None and bench and status and status[0] >= status[1]:
        offered_ids = {p.get("roster_id") for p in offered}
        hidden = sum(1 for p in bench if p.get("is_overseas")
                     and p.get("roster_id") not in offered_ids)
        if hidden:
            subs = "sub" if hidden == 1 else "subs"
            out.append(f"🚫 {hidden} overseas {subs} hidden — XI already has "
                       f"{status[0]}/{status[1]} overseas")
    return "\n".join(out) + "\n\n"


async def _send_impact_step1(context, state, mid, owner_tg, opts):
    """Post step 1 of the picker — who comes off.

    Shared by the 🔄 button and /impact so the two entry points cannot drift,
    and so /impact lands straight on the picker instead of replying with a
    second button to tap.
    """
    rows, row = [], []
    for p in opts["replaceable_players"]:
        row.append(InlineKeyboardButton(
            _impact_label(p),
            callback_data=_imp_cb("cipl_impo_", owner_tg, mid,
                                  p["roster_id"])))
        if len(row) == 2:
            rows.append(row); row = []
    if row:
        rows.append(row)
    rows.extend(_impact_cancel_kb(mid, owner_tg))
    await _post_tracked(
        context, state,
        f"🔄 <b>Impact Player</b> — {html.escape(str(opts['legal_break']))}\n\n"
        f"{_impact_overseas_block(state, opts['side'])}"
        f"Step 1 of 3: who comes <b>off</b>?", keyboard=rows)
    try:
        await _ss(context, mid, state)
    except StaleMatchState:
        pass  # only the picker's message id went unrecorded; the match resumes


async def cipl_impact_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Step 1 — who leaves the field."""
    q = update.callback_query
    try:
        mid = int(q.data.split("_")[2])
    except Exception:
        await q.answer("Invalid selection.", show_alert=True)
        return
    async with get_match_lock(mid):
        state, opts = await _impact_guard(context, q, mid)
        if not state:
            return
        await q.answer()
        await _send_impact_step1(context, state, mid, q.from_user.id, opts)


async def cipl_impact_out_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Step 2 — who comes on."""
    q = update.callback_query
    parsed = _imp_parse("cipl_impo_", q.data, 2)
    if parsed is None:
        await q.answer("Invalid selection.", show_alert=True)
        return
    mid, out_rid = parsed
    async with get_match_lock(mid):
        state, opts = await _impact_guard(context, q, mid)
        if not state:
            return
        outgoing = next((p for p in opts["replaceable_players"]
                         if p["roster_id"] == out_rid), None)
        if not outgoing:
            await q.answer(opts.get("blocked_note") or opts["message"],
                           show_alert=True)
            return
        # Only substitutes who keep the XI within the Playing XI rules.
        legal_in = impact_player.cipl_incoming_for(
            state, opts["side"], out_rid, opts["incoming_options"])
        if not legal_in:
            await q.answer(impact_player.no_legal_swap_message(state, opts["side"]), show_alert=True)
            return
        await q.answer()
        owner_tg = q.from_user.id
        rows, row = [], []
        for p in legal_in:
            row.append(InlineKeyboardButton(
                _impact_label(p),
                callback_data=_imp_cb("cipl_impi_", owner_tg, mid, out_rid,
                                      p["roster_id"])))
            if len(row) == 2:
                rows.append(row); row = []
        if row:
            rows.append(row)
        rows.extend(_impact_cancel_kb(mid, owner_tg))
        await _impact_edit(
            q,
            f"🔄 <b>Impact Player</b>\n\n"
            f"Off: <b>{html.escape(str(outgoing['name']))}</b>\n"
            f"{_impact_overseas_block(state, opts['side'], legal_in, opts.get('bench_all'))}"
            f"Step 2 of 3: who comes <b>on</b>?", rows)


async def cipl_impact_in_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Step 3 — where the substitute bats.

    Asked for both sides. A side that is bowling has no batting order yet, so
    the answer is stored and applied when end_first_innings builds one — that
    is the case where "just append" would otherwise bat the substitute at 12.
    """
    q = update.callback_query
    parsed = _imp_parse("cipl_impi_", q.data, 3)
    if parsed is None:
        await q.answer("Invalid selection.", show_alert=True)
        return
    mid, out_rid, in_rid = parsed
    async with get_match_lock(mid):
        state, opts = await _impact_guard(context, q, mid)
        if not state:
            return
        incoming = next((p for p in opts["incoming_options"]
                         if p["roster_id"] == in_rid), None)
        outgoing = next((p for p in opts["replaceable_players"]
                         if p["roster_id"] == out_rid), None)
        if not incoming or not outgoing:
            await q.answer(opts.get("blocked_note") or opts["message"],
                           show_alert=True)
            return
        rule_error = impact_player.cipl_swap_error(
            state, opts["side"], out_rid, incoming)
        if rule_error:
            await q.answer(
                f"🚫 Impact swap breaks the Playing XI rule: {rule_error}",
                show_alert=True)
            return
        await q.answer()

        slots = impact_batting_slots(state, opts["side"], out_rid)
        owner_tg = q.from_user.id
        rows, row = [], []
        for k, label in slots:
            row.append(InlineKeyboardButton(
                f"#{k + 1} · {label}",
                callback_data=_imp_cb("cipl_impp_", owner_tg, mid, out_rid,
                                      in_rid, k)))
            if len(row) == 2:
                rows.append(row); row = []
        if row:
            rows.append(row)
        rows.extend(_impact_cancel_kb(mid, owner_tg))
        when = ("bats" if opts["side"] == "bat" else "bats next innings")
        await _impact_edit(
            q,
            f"🔄 <b>Impact Player</b>\n\n"
            f"Off: <b>{html.escape(str(outgoing['name']))}</b>\n"
            f"On: <b>{html.escape(str(incoming['name']))}</b>\n\n"
            f"Step 3 of 3: where {when} "
            f"<b>{html.escape(str(incoming['name']))}</b>?", rows)


async def cipl_impact_pos_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Confirm the swap."""
    q = update.callback_query
    parsed = _imp_parse("cipl_impp_", q.data, 4)
    if parsed is None:
        await q.answer("Invalid selection.", show_alert=True)
        return
    mid, out_rid, in_rid, pos = parsed
    async with get_match_lock(mid):
        state = await _gs(context, mid)
        if not state or not is_cipl_state(state):
            await q.answer("Match not found.", show_alert=True)
            return
        user_id = _user_id_for_tg(state, q.from_user.id)
        if user_id is None:
            await q.answer("Only the two captains can use Impact Player.",
                           show_alert=True)
            return
        # Re-check the window against the CURRENT action, not the one that drew
        # the keyboard: the other captain may have started the over in between.
        na = await _get_next_action(context, mid)
        if not await _refresh_tournament_impact_benches(state):
            await q.answer("Couldn't check injuries. Please try again.", show_alert=True)
            return
        ok, msg, rec = impact_player.cipl_use(
            state, user_id, in_rid, out_rid, na, bat_position=pos)
        if not ok:
            await q.answer(msg, show_alert=True)
            return
        try:
            await _ss(context, mid, state)
        except StaleMatchState:
            await q.answer("The match moved on while you picked — open Impact "
                           "Player again.", show_alert=True)
            return
        await q.answer("Impact Player confirmed.")
        try:
            _fire_milestones_async(context, state["chat_id"], [("impact_player", milestones.impact_fields(state, rec))])
        except Exception:
            logger.exception("impact player media failed for match %s", mid)
        try:
            await _impact_edit(
                q,
                f"🔄 <b>Impact Player — {html.escape(str(rec.get('team_name') or 'Team'))}</b>\n\n"
                f"⬅️ Off: {html.escape(str(rec.get('out_player') or ''))}\n"
                f"➡️ On: <b>{html.escape(str(rec.get('in_player') or ''))}</b>"
                f"{_impact_slot_line(rec)}", None)
        except Exception:
            logger.exception("cipl impact confirmation render failed for %s", mid)


async def submit_impact(context, mid, actor_tg, in_rid, out_rid, bat_position=None,
                        on_accept=None, source="app"):
    """Make a captain's Impact Player swap — the Mini App's way in.

    The same rules as the chat picker (``impact_player.cipl_use``: one swap,
    between overs only, a legal Playing XI, a batter at the crease stays).
    Returns ``(ok, message)``.
    """
    try:
        in_rid, out_rid = int(in_rid), int(out_rid)
        bat_position = None if bat_position in (None, "") else int(bat_position)
    except (TypeError, ValueError):
        return False, "Pick both players."
    async with get_match_lock(mid):
        state = await _gs(context, mid)
        if not state or not is_cipl_state(state):
            return False, "Match not found."
        if _super_over_active(context, mid):
            return False, "🔥 Super Over in progress."
        err = _pick_surface_error(state, source)
        if err:
            return False, err
        user_id = _user_id_for_tg(state, actor_tg)
        if user_id is None:
            return False, "Only the two captains can use Impact Player."
        na = await _get_next_action(context, mid)
        if not await _refresh_tournament_impact_benches(state):
            return False, "Couldn't check injuries. Please try again."
        ok, msg, rec = impact_player.cipl_use(
            state, user_id, in_rid, out_rid, na, bat_position=bat_position)
        if not ok:
            return False, msg
        try:
            await _ss(context, mid, state)
        except StaleMatchState:
            return False, "The match moved on while you picked — try again."
        if on_accept is not None:
            try:
                await on_accept()
            except Exception:
                logger.debug("impact acknowledgement failed", exc_info=True)
        try:
            _fire_milestones_async(context, state["chat_id"], [("impact_player", milestones.impact_fields(state, rec))])
        except Exception:
            logger.exception("impact player media failed for match %s", mid)
        try:
            await context.bot.send_message(
                state["chat_id"],
                f"🔄 <b>Impact Player — {html.escape(str(rec.get('team_name') or 'Team'))}</b>\n"
                f"⬅️ Off: {html.escape(str(rec.get('out_player') or ''))}\n"
                f"➡️ On: <b>{html.escape(str(rec.get('in_player') or ''))}</b>"
                f"{_impact_slot_line(rec)}", parse_mode="HTML")
        except Exception:
            logger.exception("impact player chat notice failed for match %s", mid)
    return True, msg


def _score_or_blank(state):
    try:
        return cipl_match.format_score(state)
    except Exception:
        return ""


def _impact_slot_line(rec):
    pos = rec.get("bat_position")
    if pos is None:
        return ""
    where = "next innings" if rec.get("side") == "bowl" else "this innings"
    return f"\n🏏 Batting #{int(pos) + 1} {where}"


async def cipl_impact_cancel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    parsed = _imp_parse("cipl_impx_", q.data, 1)
    if parsed is None:
        await q.answer()
        return
    mid = parsed[0]
    state = await _gs(context, mid)
    if state and _user_id_for_tg(state, q.from_user.id) is None:
        await q.answer("Not your match.", show_alert=True)
        return
    await q.answer("Cancelled.")
    try:
        await q.edit_message_text("🔄 Impact Player — cancelled.")
    except Exception:
        pass


NO_IMPACT_IN_TESTS = ("🏏 There is no Impact Player in Test cricket. The eleven you picked "
                      "play the whole match.")


async def impact_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/impact — open the picker without a button.

    The over summary carrying the button is deleted the moment the next over
    starts (_delete_prev_over), so a button-only entry point would vanish.
    """
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat:
        return
    # _find_cipl_match_in_chat returns (match_id, state) — unpack it. Binding
    # the tuple to `mid` made the truthiness check pass and then looked up a
    # match id that cannot exist, so /impact answered "no live match" every
    # single time. See rcl_handler for the same call done right.
    # Impact Player exists in Live Event fixtures too, behind the same rules
    # (impact_player.cipl_options). Only the picker lives elsewhere.
    from handlers.event_studio import handle_match_command
    if await handle_match_command(update, context, "impact"):
        return
    mid, state = await _find_cipl_match_in_chat(context, chat.id)
    if mid is None or not is_cipl_state(state):
        if await handle_match_command(update, context, "impact", auto=True):
            return
        from handlers import mtest_play
        try:
            in_test = await mtest_play.match_in_chat(chat.id) is not None
        except Exception:
            logger.exception("impact: Test lookup failed for chat %s", chat.id)
            in_test = False
        if in_test:
            await msg.reply_text(NO_IMPACT_IN_TESTS)
            return
        await msg.reply_text("No live over-by-over match in this chat.")
        return
    if _user_id_for_tg(state, update.effective_user.id) is None:
        await msg.reply_text("Only the two captains can use Impact Player.")
        return
    # Everything else under the match lock, and re-read there: /rcl, the
    # inactivity timer and the other captain's approach tap all take the same
    # lock, so this cannot read a half-finished over.
    async with get_match_lock(mid):
        state = await _gs(context, mid)
        if not is_cipl_state(state):
            await msg.reply_text("No live over-by-over match in this chat.")
            return
        user_id = _user_id_for_tg(state, update.effective_user.id)
        if user_id is None:
            await msg.reply_text("Only the two captains can use Impact Player.")
            return
        na = await _get_next_action(context, mid)
        if not await _refresh_tournament_impact_benches(state):
            await msg.reply_text("Couldn't check injuries. Please try again.")
            return
        opts = impact_player.cipl_options(state, user_id, na)
        if not opts.get("can_use"):
            await msg.reply_text(_impact_unavailable_text(opts, na),
                                 parse_mode="HTML")
            return
        await _send_impact_step1(context, state, mid,
                                 update.effective_user.id, opts)


# Celebration clips/messages are posted on a background task so a slow Telegram
# upload never delays the next bowler prompt — same pattern as
# handlers/match.py:_fire_event_media_async, which does this for the
# ball-by-ball mode.
_MILESTONE_TASKS = set()


def _fire_milestones_async(context, chat_id, events, tournament_id=None):
    """Post each milestone's configured message/image. Never raises.

    A tournament with the Season 7 design shows its own card instead of the clip.
    """
    if not events:
        return None

    async def _runner():
        try:
            from services.event_media_service import fire_event_media
            for key, fields in events:
                # cooldown off: milestones are rare, and the 8s anti-spam window
                # exists for 6-6-6 overs. Two batters reaching fifty in the same
                # over must both be announced.
                card = {}
                if tournament_id:
                    from services.s7.moments import drawer
                    card = {"picture": drawer(tournament_id, key, fields)}
                await fire_event_media(context, chat_id, key, fields=fields,
                                       cooldown=False, **card)
        except Exception:
            logger.exception("milestone media hook failed (non-fatal)")

    task = asyncio.create_task(_runner(), name=f"cipl_milestones_{chat_id}")
    _MILESTONE_TASKS.add(task)
    task.add_done_callback(_MILESTONE_TASKS.discard)
    return task


def _drop_card(state, drop):
    """The built-in DROPPED! announcement (HTML)."""
    from services import match_drama
    fielder = html.escape(str(drop.get("fielder") or "The fielder"))
    batter = html.escape(str(drop.get("batter") or "the batter"))
    bowler = html.escape(str(drop.get("bowler") or "the bowler"))
    head = ("😱 <b>PRESSURE DROP!</b>" if drop.get("pressure")
            else "🫳 <b>DROPPED!</b>")
    flavour = match_drama.line("drop", "pressure" if drop.get("pressure")
                               else "lines") or ""
    lines = [head,
             f"{fielder} puts down <b>{batter}</b> on "
             f"<b>{int(drop.get('batter_runs') or 0)}</b> — off {bowler}.",
             f"🏏 {html.escape(str(drop.get('team') or ''))} "
             f"{drop.get('score') or cipl_match.format_score(state)} "
             f"({drop.get('over') or cipl_match.format_overs(state)})"]
    if flavour:
        lines.append(f"💬 <i>{html.escape(flavour)}</i>")
    return "\n".join(lines)


def _sledge_card(sledge):
    """One on-field exchange as its own chat message (HTML)."""
    head = ("⚡ <b>Verbal fight!</b>" if sledge.get("escalated")
            else "🗣️ <b>Heated words!</b>")
    body = "\n".join(html.escape(str(x)) for x in sledge.get("lines") or [])
    return f"{head}\n<blockquote>{body}</blockquote>"


def _paid_for_drop_lines(state, milestone_events):
    """"Dropped on 23 — and made them pay!" for a fifty/hundred after a life."""
    out = []
    for key, fields in milestone_events or []:
        if key not in ("fifty", "century") or fields.get("dropped_on") is None:
            continue
        word = "fifty" if key == "fifty" else "HUNDRED"
        out.append(f"💸 <b>{html.escape(str(fields.get('player') or ''))}</b> "
                   f"brings up a {word} — dropped on "
                   f"{fields['dropped_on']}, and made them pay!")
    return out


def _announce_drama_async(context, state, summary, milestone_events=None):
    """Post each dropped catch (admin media if configured, else the built-in
    card), each sledging exchange as its own message, and any 'made them pay'
    line. Background task; never raises. The approach card's commentary
    section lists the over's drama as well."""
    drops = list((summary or {}).get("drops") or [])
    sledges = [_sledge_card(sl) for sl in (summary or {}).get("sledges") or []
               if sl.get("lines")]
    paid = _paid_for_drop_lines(state, milestone_events)
    if not drops and not sledges and not paid:
        return None
    chat_id = state["chat_id"]
    from services.milestones import match_context
    alert_context = match_context(state)
    cards = [(d, _drop_card(state, d)) for d in drops]
    score, overs = cipl_match.format_score(state), cipl_match.format_overs(state)

    async def _runner():
        try:
            from services.event_media_service import fire_event_media
            for drop, card in cards:
                fields = {**alert_context, "player": drop.get("batter", ""),
                          "dropped_on": drop.get("batter_runs", 0),
                          "fielder": drop.get("fielder", ""),
                          "bowler": drop.get("bowler", ""),
                          "runs": drop.get("batter_runs", 0),
                          "team": drop.get("team", ""),
                          "opponent": drop.get("fielding_team", ""),
                          "score": drop.get("score") or score,
                          "overs": drop.get("over") or overs}
                sent = await fire_event_media(context, chat_id, "dropped_catch",
                                              fields=fields, cooldown=False)
                if not sent:
                    await context.bot.send_message(chat_id=chat_id, text=card,
                                                   parse_mode="HTML")
            for card in sledges:
                await context.bot.send_message(chat_id=chat_id, text=card,
                                               parse_mode="HTML")
            if paid:
                await context.bot.send_message(chat_id=chat_id,
                                               text="\n".join(paid),
                                               parse_mode="HTML")
        except Exception:
            logger.exception("drop announcement failed (non-fatal)")

    task = asyncio.create_task(_runner(), name=f"cipl_drama_{chat_id}")
    _MILESTONE_TASKS.add(task)
    task.add_done_callback(_MILESTONE_TASKS.discard)
    return task


def _live_final_over(state):
    chase = cipl_match.chase(state)
    paced = not cipl_match.odi_approach.is_odi(state) or cipl_match.odi_approach.is_v2(state)
    return (paced and bool(chase) and chase["runs_required"] > 0
            and 0 < chase["balls_remaining"] <= cipl_match.balls_per_unit(state)
            and not cipl_match.is_innings_over(state))


async def _clear_final_ball(context, state):
    previous = state.pop("final_ball_msg_id", None)
    if previous:
        try:
            await context.bot.delete_message(state["chat_id"], previous)
        except Exception:
            # Keep it tracked so the usual over-message cleanup can retry.
            return
        try:
            state.get("over_msg_ids", []).remove(previous)
        except ValueError:
            pass


def _final_ball_text(state, summary):
    """A compact delivery report; legal-ball counts stay correct after extras."""
    events = summary.get("over_events") or []
    if not events:
        return ""
    event = events[-1]
    symbol = str(event.get("sym", ""))
    headline = {"0": "⚪ DOT BALL", "1": "🏃 1 RUN", "2": "🏃 2 RUNS", "3": "🏃 3 RUNS",
                "4": "💥 FOUR!", "6": "🚀 SIX!", "W": "☝️ WICKET!",
                "WD": "↔️ WIDE", "NB": "🚫 NO BALL", "LB": "🦵 LEG BYES"}.get(symbol, "🏏 DELIVERY")
    chase = cipl_match.chase(state)
    remaining = chase["balls_remaining"]
    need = chase["runs_required"]
    bat = html.escape(str(state["bat_team_name"]))
    bowl = html.escape(str(state["bowl_team_name"]))
    if need == 0:
        suspense = f"🏆 Target reached — <b>{bat} win!</b>"
    elif cipl_match.is_innings_over(state):
        suspense = ("🤝 <b>Scores level — innings tied!</b>" if need == 1 else
                    f"🏁 <b>{bowl} win by {need - 1} {'run' if need == 2 else 'runs'}.</b>")
    else:
        suspense = f"🎯 Need <b>{need}</b> from <b>{remaining}</b> {'ball' if remaining == 1 else 'balls'}"
        if state.get("free_hit"):
            suspense += "\n🆓 FREE HIT next!"
    progress = (_progress(state) if state.get("ball_format") == "The100"
                else cipl_match.format_overs(state))
    timeline = " ".join(cipl_match._SYM.get(_sym_key(s), s) for s in summary.get("over_timeline", []))
    lines = [f"🔥 <b>FINAL {_unit_word(state).upper()}</b> · {progress}",
             f"🏏 <b>{bat} {cipl_match.format_score(state)}</b> · Target {state['target']}",
             f"🎳 {html.escape(str(summary.get('bowler', state.get('current_bowler') or {}).get('name', 'Bowler')))}",
             "", f"<b>{headline}</b>", html.escape(str(event.get("text", "")))]
    if symbol in {"WD", "NB"}:
        lines.append("↻ Extra delivery — no legal ball used.")
    if timeline:
        lines.append(f"This {_unit_word(state)}: {html.escape(timeline)}")
    lines.extend(["", suspense])
    return "\n".join(lines)


async def _reveal_final_ball(context, state, summary):
    text = _final_ball_text(state, summary)
    if not text:
        return
    # Send first: a Telegram failure must not erase the last visible score.
    with R.legacy_delivery():
        sent = await context.bot.send_message(state["chat_id"], text,
                                              parse_mode="HTML", disable_web_page_preview=True)
    if sent and getattr(sent, "message_id", None):
        await _clear_final_ball(context, state)
        state["final_ball_msg_id"] = sent.message_id
        state.setdefault("over_msg_ids", []).append(sent.message_id)


async def _simulate_live_final_over(context, mid, state, pause):
    while True:
        await asyncio.sleep(FINAL_OVER_BALL_DELAY)
        summary = await asyncio.to_thread(
            cipl_match.simulate_over, state, pause_after_delivery=True, **pause)
        # Persist each delivery BEFORE displaying it. A restart resumes the
        # parked over; it never re-rolls a ball spectators have already seen.
        action = (A_PICK_CIPL_NEW_BATSMAN if summary.get("paused")
                  else A_PICK_BAT_APPROACH)
        await _ss(context, mid, state, next_action=action)
        try:
            await _reveal_final_ball(context, state, summary)
        except Exception:
            logger.exception("cipl final-ball reveal failed for match %s", mid)
        if not summary.get("delivery_paused"):
            # Suspense is for an undecided chase. Once the innings has ended,
            # hand straight over to result delivery without another pause.
            if not cipl_match.is_innings_over(state):
                await asyncio.sleep(FINAL_OVER_BALL_DELAY)
            return summary


async def _run_over(context, mid, state):
    if medical.pending(state):
        await _prompt_concussion(context, mid, state)
        return
    # Hard stop on the format limit. Once the innings quota is used — its overs,
    # or 100 balls (20 sets) in The Hundred — no further over may be simulated,
    # no matter how we got here (a stale approach button, a /rcl on a match whose
    # end-of-innings handler failed, an inactivity auto-pick). Finish the innings
    # instead of bowling a 21st over.
    if _innings_quota_used(state):
        logger.warning(
            "cipl: blocked an over past the innings limit for match %s "
            "(innings %s, %s/%s balls, %s wickets)",
            mid, state.get("innings"), cipl_match.balls_bowled(state),
            cipl_match.total_balls(state), state.get("total_wickets"))
        await _finish_innings(context, mid, state)
        return

    _cancel_timer(context, mid)
    bowler_name = state["current_bowler"]["name"]
    resuming = cipl_match.awaiting_new_batsman(state)
    await _edit_action_message(
        context, state,
        f"{_header(state)}\n\n⏳ "
        + (f"Play resumes — {bowler_name} runs in again…" if resuming else
           f"Simulating {_unit_word(state)} {state['current_over']} — "
           f"{bowler_name} bowling…"), None)

    # The over simulation is CPU-bound pure Python (6 balls + pressure/scenario
    # engines). Run it in a worker thread so it can't block the event loop — and
    # every other user's command/button — for the duration of the over.
    #
    # An over that stopped on a wicket for the new-batsman pick measures its
    # milestones from where the WHOLE over started, not from the wicket.
    before_milestones = (state.pop("over_milestones_before", None)
                         if resuming else None) or milestones.snapshot(state)
    pause = {"pause_on_wicket": True} if _human_picks_batsman(state) else {}
    try:
        if _live_final_over(state):
            state["over_milestones_before"] = before_milestones
            summary = await _simulate_live_final_over(context, mid, state, pause)
            state.pop("over_milestones_before", None)
        else:
            summary = await asyncio.to_thread(cipl_match.simulate_over, state, **pause)
            chunks = 1
            while summary.get("delivery_paused"):
                await _ss(context, mid, state, next_action=A_PICK_BAT_APPROACH)
                if chunks >= 4:
                    await context.bot.send_message(
                        state["chat_id"], "The ODI over is saved after a long run of extras. Use /rcl to resume.")
                    return
                summary = await asyncio.to_thread(cipl_match.simulate_over, state, **pause)
                chunks += 1
    except cipl_match.odi.ODIUnavailable as exc:
        await context.bot.send_message(state["chat_id"], f"{exc} Use /rcl to resume.")
        return

    if summary.get("paused"):
        # A wicket, and the human batting captain chooses who walks in. The
        # rest of the over waits for that pick (or its timeout).
        state["over_milestones_before"] = before_milestones
        await _ss(context, mid, state, next_action=A_PICK_CIPL_NEW_BATSMAN)
        from services import live_match_centre as centre
        centre.schedule(context, state)
        await _prompt_new_batsman(context, mid, state, summary)
        return

    # Feed the over back to the AI captain: what the human picked, and what it
    # cost them. Later overs counter the habits this builds up. No-op (and never
    # raises) outside a bot match.
    from services.bot_captain import observe_over
    observe_over(state, summary)

    innings_over = cipl_match.is_innings_over(state)
    # Advance the resume pointer the instant the over is simulated — BEFORE the
    # (fallible) summary send / next prompt. If a send here fails, next_action
    # would otherwise still point at the just-consumed batting approach, and a
    # later /rcl would re-show the approach picker on the now-advanced scorecard
    # and re-simulate this over. For an innings-ending over the dedicated
    # handlers below set the pointer themselves, so only persist the state here.
    #
    # This save is what stops a played over from ever being played again. If
    # the copy this over was simulated from turns out to be older than the
    # saved one, _ss raises StaleMatchState and nothing below runs — no summary
    # of an over simulated from old state, and the resume shows the real one.
    # If the DB is unreachable the over is kept in memory, flagged unsaved, and
    # flushed in the background, so a restart can't take it back.
    if innings_over:
        await _ss(context, mid, state)
    else:
        if medical.pending(state):
            next_action = A_PICK_CONCUSSION
        else:
            next_action = A_PICK_CIPL_BOWLER
        await _ss(context, mid, state, next_action=next_action)

    # Queue eligible committed tournament death-over commentary, independently
    # of whether a pin exists or anyone has the Mini App open.
    from services import tournament_commentary
    tournament_commentary.schedule(context, state, terminal=innings_over)

    # One cosmetic pin update, after the recorded over. Never wait for the
    # forecast or edit before showing the next captain's controls.
    from services import live_match_centre as centre
    if not innings_over:
        centre.schedule(context, state)

    # The final match summary contains the finished score. Do not put another
    # cosmetic over post and Telegram deletion in front of the result.
    if not (innings_over and state.get("innings", 1) == 2):
        # The summary post is cosmetic — a failed send must not stop the innings from
        # ending below, or the match would sit on a consumed approach pick and the
        # next /rcl would bowl another over.
        try:
            verified = _verified_last_over(state)
            rows = _commentary_rows(state, verified=verified)
            commentary = _commentary_block(state, rows=rows)
            await _post_tracked(context, state,
                                completed_over_card(state, summary, commentary=commentary),
                                keyboard=_between_overs_row(state, mid),
                                legacy=True, commentary_refresh=(commentary, verified))
            await _clear_final_ball(context, state)
        except Exception:
            logger.exception("cipl over summary post failed for match %s", mid)

    from services import league_records
    await league_records.announce(context, state)

    milestone_events = []
    try:
        milestone_events = milestones.detect(state, before_milestones, summary)
        _fire_milestones_async(context, state["chat_id"], milestone_events, _look(state))
    except Exception:
        logger.exception("cipl milestone dispatch failed for match %s", mid)

    try:
        _announce_drama_async(context, state, summary, milestone_events)
    except Exception:
        logger.exception("cipl drama announcement failed for match %s", mid)

    if innings_over:
        await _finish_innings(context, mid, state)
    else:
        # A stoppage can shorten the innings enough to end it.
        await _maybe_rain(context, mid, state)
        if cipl_match.is_innings_over(state):
            await _ss(context, mid, state)
            await _finish_innings(context, mid, state)
        else:
            await _prompt_bowler(context, mid, state)


def _predictability_lines(state, summary):
    """Warn a captain that their pattern has been read.

    Shown OUTSIDE the bot-match gate above, because this is not a reveal — it is
    feedback to a captain about their own picks, which they already know. A side
    is only named when its picks are not the secret ones: in a bot match the
    bot's run stays hidden (publishing "the bot has bowled Variations four times"
    is publishing its plan), while the human is told about their own.

    Without this the layer is invisible and reads as bad luck, which is the worst
    way for a rule to work.
    """
    from engine.approach_modifiers import REPEAT_FROM

    # With private plans each captain gets this warning in the Mini App, about
    # their own picks only; saying it in the chat would tell the opponent.
    if _private_plans(state):
        return []
    bot_uid = state.get("bot_user_id") if _is_bot_match(state) else None
    out = []
    for side, label, word in (("bat", state.get("bat_team_name"), "intent"),
                              ("bowl", state.get("bowl_team_name"), "plan")):
        if bot_uid is not None and state.get(f"{side}_team_id") == bot_uid:
            continue                      # that side's picks are the hidden ones
        run = int(summary.get(f"{side}_repeat") or 0)
        if (cipl_match.odi_approach.is_v2(state)
                and not cipl_match.odi_approach.repeat_can_be_read(
                    state, side == "bat",
                    summary.get("batting_approach" if side == "bat" else "bowling_approach"))):
            continue
        repeat_from = (cipl_match.odi.settings(state)["repeat_grace"] + 1
                       if cipl_match.odi_approach.is_odi(state) else REPEAT_FROM)
        if run >= repeat_from:
            out.append(
                f"🔍 <i>{html.escape(str(label or 'They'))} have used the same "
                f"{word} {run} {_unit_word(state)}s running — the opposition "
                f"has it read.</i>")
    return out


def _costliest_drop_line(state):
    """The match's most expensive dropped catch, for the result message."""
    try:
        best = cipl_match.costliest_drop(state)
    except Exception:
        logger.exception("costliest drop failed")
        return ""
    if not best:
        return ""
    drop, cost = best
    if cost < 10:
        return ""
    return (f"🫳 <b>Costliest drop:</b> {html.escape(str(drop.get('fielder', '')))} "
            f"put down {html.escape(str(drop.get('batter', '')))} on "
            f"{drop.get('batter_runs', 0)} — it cost {cost} more runs.")


_PRESSURE_LABELS = (("wides", "wide", "wides"), ("noballs", "no-ball", "no-balls"),
                    ("drops", "drop", "drops"), ("misfields", "misfield", "misfields"),
                    ("mixups", "mix-up", "mix-ups"))


def _pressure_text(pm):
    """``2 wides · 1 drop`` from an over's pressure counts, or ''."""
    pm = pm or {}
    return " · ".join(f"{pm[k]} {one if pm[k] == 1 else many}"
                      for k, one, many in _PRESSURE_LABELS if pm.get(k))


def _drama_rows(state):
    """The last over's pressure mistakes, dropped catches and sledging, as
    plain-text lines for the approach card's commentary section."""
    drama = state.get("last_over_drama") or {}
    out = []
    pressure = _pressure_text(drama.get("pressure"))
    if pressure:
        out.append(f"😰 Pressure: {pressure}")
    for d in drama.get("drops") or []:
        out.append(f"🫳 Dropped: {d.get('batter', '')} on {d.get('batter_runs', 0)}"
                   f" (by {d.get('fielder', '')})")
    for sl in drama.get("sledges") or []:
        lines = [str(x) for x in sl.get("lines") or []]
        if not lines:
            continue
        head = "⚡ Verbal fight! " if sl.get("escalated") else "🗣️ "
        out.append(head + " / ".join(lines))
    return out


def _ispl_over_lines(state, summary):
    """What the special overs did to the over just bowled (§59).

    Nothing is printed in a format that has none, and nothing is printed for an
    over that had none — a quiet over of street cricket reads exactly like a
    quiet over of anything else.
    """
    if not ispl_rules.is_ispl(state):
        return []
    out = []
    if summary.get("tape_ball"):
        out.append("🎾 <i>Bowled with the tape ball — quicker off the pitch.</i>")
    nines = int(summary.get("nines") or 0)
    if nines:
        out.append(f"💥 <b>NINE STREET RUNS</b> ×{nines} — into the crowd!")
    f50 = summary.get("fifty50")
    if f50:
        swing = int(f50.get("adjustment") or 0)
        bowler = f50.get("bowler")
        against = f" vs {html.escape(str(bowler))}" if bowler else ""
        if f50.get("met"):
            out.append(
                f"🎯 <b>50-50 PASSED</b>{against} — "
                f"{f50.get('over_runs')} off the over, target "
                f"{f50.get('target')}. <b>+{swing}</b> to {html.escape(str(state.get('bat_team_name', 'the batting side')))}.")
        else:
            out.append(
                f"🎯 <b>50-50 FAILED</b>{against} — "
                f"{f50.get('over_runs')} off the over, target "
                f"{f50.get('target')}. <b>{swing}</b> runs.")
        if swing == 0:
            out.append("<i>A 1-run over or a maiden counts as nothing either "
                       "way — no bonus, no penalty.</i>")
    return out


def _render_over_summary(state, summary):
    timeline = " ".join(cipl_match._SYM.get(_sym_key(s), s)
                        for s in summary["over_timeline"]) or "—"
    striker = state["batting_order"][state["striker_idx"]]
    non_striker = state["batting_order"][state["non_striker_idx"]]
    bs = state["bat_stats"]
    s_line = _bat_line(striker, bs)
    n_line = _bat_line(non_striker, bs)
    mo = summary["momentum_shift"]
    arrow = "📈" if mo > 1 else ("📉" if mo < -1 else "➖")
    bowler_name = html.escape(summary["bowler"]["name"])
    batting_team = html.escape(state["bat_team_name"])
    # Neither captain's approach is shown here, and that now includes the bot's.
    # The summary used to print "Bot's plan: ..." after every over on the grounds
    # that there was no opponent to keep it from — but the player IS the
    # opponent, and a bot whose every pick is published is a bot whose mix can be
    # written down and countered. Its plans are hidden for exactly the reason a
    # human's are.
    lines = [
        f"<b>End of {_unit_word(state, cap=True)} {summary['over_no']}</b> — {bowler_name}",
        f"Timeline: {timeline}",
        f"This {_unit_word(state)}: <b>{summary['over_runs']}</b> run(s), "
        f"{summary['over_wickets']} wkt(s)",
        *_ispl_over_lines(state, summary),
        "",
        f"🏏 <b>{batting_team}</b> {cipl_match.format_score(state)} "
        f"({_progress(state)})",
        f"• {s_line}",
        "Last batter · even runs only" if state.get("last_man") else f"• {n_line}",
    ]
    if not state.get("last_man") and _partnership_bonus(state):
        lines.append(_partnership_line(state))
    lines.extend([f"🎳 {bowler_name}: {summary['bowler_figures']}",
                  f"{arrow} Momentum: {batting_team}"])
    # Approach Interaction System flavour — the name of the special combination
    # the two picks made, or the match-up's one-line character.
    #
    # Deliberately withheld in bot matches, for the same reason the bot's plan
    # itself is (see above): the 5x5 flavour table is a lookup, so printing
    # "The Chess Match" after the over is printing both picks, and a bot whose
    # picks are published is a bot that can be written down. Between two humans
    # the reveal is symmetric — each captain gives up exactly what they learn —
    # and it is what makes an over feel like an event rather than a number.
    #
    # Two humans who moved the match to the Mini App (/playapp) chose private
    # plans, so the reveal is left out for them too.
    if _private_plans(state):
        lines.append("🔒 <i>Plans stay private — played in the Mini App.</i>")
    elif not _is_bot_match(state):
        combo, flavour = summary.get("combo"), summary.get("flavour")
        if combo:
            lines.append(f"⚔️ <b>{html.escape(combo)}</b> — "
                         f"<i>{html.escape(flavour or '')}</i>")
        elif flavour:
            lines.append(f"⚔️ <i>{html.escape(flavour)}</i>")
        carry = summary.get("carry")
        if carry and carry.get("note"):
            lines.append(f"↪️ <i>Into the next {_unit_word(state)}: "
                         f"{html.escape(carry['note'])}.</i>")
    lines.extend(_predictability_lines(state, summary))
    # Weather / dew that moved before this over (services.weather_drift).
    for wtxt in summary.get("weather_events") or []:
        lines.append(f"<i>{html.escape(str(wtxt))}</i>")
    incident = summary.get('concussion_substitution')
    if incident:
        lines.append(html.escape(incident['text']))
    # What the bot has *noticed* is still said out loud — that it has caught the
    # player repeating themselves is a warning, not a plan, so it keeps the mind
    # game visible without handing over the counter.
    if _is_bot_match(state):
        try:
            from services.bot_captain import take_read_note
            note = take_read_note(state)
        except Exception:
            logger.exception("cipl: bot read note failed")
            note = None
        if note:
            lines.append(f"🧠 <i>{html.escape(str(note))}</i>")
    c = cipl_match.chase(state)
    if c and c["runs_required"] > 0:
        lines.append(f"🎯 Need {c['runs_required']} off {c['balls_remaining']} "
                     f"(RRR {c['rrr']:.2f})")
        # Final-over thriller cue: at the end of the penultimate over of a live
        # chase that's still winnable, flag the drama coming down to the wire.
        if c["balls_remaining"] == 6 and 0 < c["runs_required"] <= 36:
            if c["runs_required"] / 6.0 >= 2.0:
                lines.append("🔥 DOWN TO THE WIRE — final over, needs a blitz!")
            else:
                lines.append("🔥 Final over — game in the balance!")
    # Reveal any player traits that fired this over (/letsplay only — Challenge
    # League players carry no traits, so these lists are always empty there).
    ta = summary.get("traits_activated") or {}
    bowl_t = ta.get("bowl") or []
    bat_t = ta.get("bat") or []
    if bowl_t or bat_t:
        lines.append("")
        if bowl_t:
            lines.append("🎳 Traits: " + ", ".join(html.escape(t) for t in bowl_t))
        if bat_t:
            lines.append("🏏 Traits: " + ", ".join(html.escape(t) for t in bat_t))
    lines.extend(_impact_summary_lines(state))
    for rec in state.get("concussion_substitutions") or []:
        lines.append(f"🩺 {html.escape(str(rec.get('team') or 'Team'))}: "
                     f"{html.escape(str(rec.get('in_player') or 'Reserve'))} -CS "
                     f"for {html.escape(str(rec.get('out_player') or 'Injured player'))}")
    return "\n".join(lines)


def completed_over_card(state, summary, *, commentary=None):
    """The recap shown between Approach pickers in both competitions."""
    lines = [_render_over_summary(state, summary), _rate_line_html(state)]
    comparison = _comparison_collapsible_html(state)
    if comparison:
        lines.append(comparison)
    if commentary is None:
        commentary = _commentary_block(state,max_chars=max(200,min(2850,3500-len("\n".join(lines)))))
    if commentary:
        lines.append(commentary)
    return "\n".join(lines)


def _impact_summary_lines(state):
    """Impact Player status for the over summary.

    One line per swap already made, then a line naming who still has theirs —
    the one-per-team rule is otherwise invisible until a captain taps the button
    and is told they have already used it. This is also where the AI captain's
    swap is reported, so it rides with the scoreboard instead of scrolling away
    as a message of its own.
    """
    out = []
    for rec in impact_player.summary(state):
        out.append(
            f"🔄 <i>Impact Player ({html.escape(str(rec.get('team_name') or 'Team'))}): "
            f"{html.escape(str(rec.get('in_player') or ''))} for "
            f"{html.escape(str(rec.get('out_player') or ''))}</i>")

    remaining = _impact_remaining_names(state)
    if remaining:
        out.append("🔄 <i>Impact Player still available: "
                   + ", ".join(html.escape(n) for n in remaining) + "</i>")

    if out:
        out.insert(0, "")
    return out


def _impact_remaining_names(state):
    """Team names that have not used their Impact Player yet."""
    usage = (state.get("impact_players") or {}).get("usage") or {}
    names = []
    for uid, name in ((state.get("bat_team_id"), state.get("bat_team_name")),
                      (state.get("bowl_team_id"), state.get("bowl_team_name"))):
        if uid is None:
            continue
        if not (usage.get(str(uid)) or {}).get("used"):
            names.append(str(name or "Team"))
    return names


def _sym_key(s):
    try:
        return int(s)
    except (ValueError, TypeError):
        return s


def _batting_display_name(player, stats, name=None):
    """Prefix a high score or a quick start with its strongest badge."""
    runs, balls = stats.get("runs") or 0, stats.get("balls") or 0
    name = impact_player.display_name(player, name)
    if runs >= 100:
        return f"💯 {name}"
    if runs >= 75:
        return f"🚀 {name}"
    if runs >= 50:
        return f"🔥 {name}"
    if runs >= 30 and balls and runs * 100 >= balls * 180:
        return f"⚡ {name}"
    return name


def _bat_line(player, bat_stats):
    st = bat_stats.get(str(player["roster_id"]), {})
    star = "" if st.get("out") else "*"
    # Escaped: this goes into an HTML message, and a player name is user-set.
    name = html.escape(_batting_display_name(player, st))
    retired = (' · Retired — can return' if st.get('retired') else
               ' · retired hurt (concussion)' if st.get('retired_hurt') else '')
    # ISPL only: a nine is its own boundary, so it is counted beside the
    # fours and sixes rather than hidden inside the runs (§59c).
    nines = f", {st['nines']}×9" if st.get("nines") else ""
    return (f"{name} {st.get('runs', 0)}{star} "
            f"({st.get('balls', 0)}b, {st.get('fours', 0)}×4, "
            f"{st.get('sixes', 0)}×6{nines}){retired}")


# ════════════════════════════════════════════════════════════════════
# Broadcast-style scorecard card (shown on the approach prompts)
# ════════════════════════════════════════════════════════════════════

# Commentary entry type → ball emoji for the expandable commentary block.
_CMT_EMOJI = {
    "dot": "0️⃣", "one": "1️⃣", "two": "2️⃣", "three": "3️⃣",
    "four": "4️⃣", "six": "6️⃣", "wicket": "⭕", "extra": "↔️",
    "new_bowler": "🎳", "returning_bowler": "🎳", "new_batsman": "🏏",
    "sledge": "🗣️",
}

# Card-type commentary entries the Mini App renders as rich cards. The chat
# already posts its own end-of-over summary message, so these are skipped in the
# expandable per-over commentary block to avoid duplicate / empty lines.
_CMT_SKIP_IN_BLOCK = {"wicket", "end_of_over", "over_complete",
                      # Sledges are listed once, in the drama lines on top.
                      "sledge"}


def _compact_bat_line(player, bat_stats):
    """``Rohit Sharma 56(27)*`` — runs(balls), trailing ``*`` while not out."""
    st = bat_stats.get(str(player["roster_id"]), {})
    star = "" if st.get("out") else "*"
    return (f"{html.escape(_batting_display_name(player, st))} "
            f"{st.get('runs', 0)}({st.get('balls', 0)}){star}")


def _bowler_workload(state, balls):
    if cipl_match.is_hundred(state):
        return f"{balls}b"
    overs, remainder = divmod(balls, 6)
    return f"{overs}.{remainder}" if remainder else str(overs)


def _over_emoji_strip(state):
    """Last completed over's deliveries as run/wicket emojis (—— on first over)."""
    tl = state.get("last_over_timeline") or []
    if not tl:
        return "—"
    return "".join(cipl_match._SYM.get(_sym_key(s), str(s)) for s in tl)


async def _live_emoji_registry(bot, state):
    """Optional cosmetic lookup; never block a match on missing emoji data."""
    from services.cmu_emoji_studio import gameplay_registry
    try:
        return await asyncio.wait_for(asyncio.to_thread(gameplay_registry, bot.id), timeout=0.5)
    except Exception:
        logger.debug("Delivery emoji registry unavailable", exc_info=True)
        return {}


def _over_emoji_nodes(state, registry=None):
    if not registry:
        return [_over_emoji_strip(state)]
    from services.cmu_emoji_pack import delivery_rich_node
    return [delivery_rich_node(s, registry, cipl_match._SYM.get(_sym_key(s), str(s)))
            for s in state.get("last_over_timeline") or []] or ["—"]


def _verified_last_over(state):
    """Return only the recorded unit represented by last_over_timeline.

    A wicket-pick pause may already contain deliveries of the next unit. Do
    not mistake those for the previous completed over. A terminal short over
    is in over_runs too. Old or unreconciled saves keep their original text.
    """
    try:
        from engine import context_commentary as C
        from services.record_telemetry import detail
        timeline = state.get("last_over_timeline") or []
        unit = len(state.get("over_runs") or [])
        if not C.enabled() or not timeline or not unit:
            return ()
        feed = C.build_feed(detail(state), innings=state.get("innings", 1),
                            runs=state.get("total_runs"), wickets=state.get("total_wickets"),
                            legal_balls=cipl_match.balls_bowled(state),
                            quota=cipl_match.total_balls(state), target=state.get("target"),
                            limit=C.MAX_EVENTS)
        rows = tuple(line for line in feed if line.over_number == unit)
        if len(rows) != len(timeline) or any(not line.heading for line in rows):
            return ()
        return rows
    except Exception:
        logger.debug("Approach commentary evidence unavailable", exc_info=True)
        return ()


def _context_rows(lines, state):
    """Use only the existing worker cache; never enqueue or call an API."""
    if not lines:
        return []
    from services.tournament_commentary import decorate
    try:
        lines = decorate(lines, state)
    except Exception:
        logger.debug("Approach commentary cache unavailable", exc_info=True)
    from services.tournament_commentary import eligible
    return [(line.heading, line.text, "· AI-assisted" if line.ai_assisted else
             "· Local broadcast" if eligible(state) and line.over_number >= max(1, state["overs"]-5) else "")
            for line in reversed(lines)]


def _commentary_rows(state, *, verified=None):
    """Last over's ball-by-ball as (heading, text, marker), newest first.

    Reuse verified local commentary and cached AI enrichment when available;
    otherwise preserve the previous commentary stream and event filtering.
    """
    if verified is None:
        verified = _verified_last_over(state)
    if verified:
        return _context_rows(verified, state)
    rows = []
    for e in reversed(state.get("last_over_commentary") or []):
        etype = e.get("type")
        # A wicket is emitted as a ball row (rich commentary, carries the W) plus
        # a paired "wicket" summary card; rich Mini App cards (end_of_over /
        # over_complete) are handled by the chat's own summary message. Skip all
        # of these so the Telegram block keeps one clean line per event.
        if etype in _CMT_SKIP_IN_BLOCK:
            continue
        emoji = _CMT_EMOJI.get(etype, "")
        if etype == "ball" and e.get("isWicket"):
            emoji = "⭕"
        rows.append((str(e.get("over", "")), str(e.get("text", "")), emoji))
    return rows


def _commentary_block(state, *, rows=None, drama=None, max_chars=2850):
    """Expandable HTML quote, with whole escaped rows (never cut HTML tags)."""
    rows = _commentary_rows(state) if rows is None else rows
    drama = _drama_rows(state) if drama is None else drama
    if not rows and not drama:
        return ""
    prefix = '\n🟩 <b>COMMENTARY</b>\n<blockquote expandable>'
    suffix = '</blockquote>'
    entries = [html.escape(line) for line in drama]
    entries += [f"<b>{html.escape(heading)}</b>\n{html.escape(text)}"
                + (f" {html.escape(marker)}" if marker else "")
                for heading, text, marker in rows]
    selected = []
    notice = "… More in View Match."
    for entry in entries:
        candidate = "\n\n".join(selected + [entry])
        if len(prefix) + len(candidate) + len(suffix) + len(notice) + 2 > max_chars:
            selected.append(notice)
            break
        selected.append(entry)
    return prefix + "\n\n".join(selected) + suffix


def _schedule_over_commentary_refresh(context, state, sent, text, markup, original_block, verified):
    """Refresh ONLY the distinct, already-sent recap message, if it survives.

    Never edit a live action/picker card: its message ID can be reused by the
    next turn. No provider call, game mutation, timer reset, or new message.
    """
    from services.tournament_commentary import eligible, enabled
    if (not verified or not original_block or not sent or not enabled()
            or not eligible(state) or text.count(original_block) != 1
            or verified[-1].over_number < max(1, state["overs"] - 5)):
        return
    message_id = getattr(sent, "message_id", None)
    if not message_id or message_id == state.get("action_msg_id"):
        return
    # Only the scalar fields needed by decorate/eligible; immutable lines and
    # rendered text are already detached from the mutable gameplay state.
    keys = ("mode", "match_id", "tournament_id", "is_bot_match", "stats_disabled",
            "official_event", "event_match_key", "standalone_super_over",
            "event_super_over", "rain", "rain_inn1", "dls_target", "ball_format",
            "overs", "scheduled_overs", "target")
    snapshot = {k: state[k] for k in keys if k in state}
    mid, chat = state["match_id"], state["chat_id"]
    drama = tuple(_drama_rows(state))

    async def refresh():
        try:
            for delay in (1, 2, 4, 8, 15, 20, 30, 45):
                await asyncio.sleep(delay)
                current = context.bot_data.get(_mem_key(mid))
                if (not current
                        or message_id != current.get("commentary_recap_id")
                        or message_id not in (current.get("over_msg_ids") or [])
                        or current.get("action_msg_id") == message_id):
                    return
                rows = await asyncio.to_thread(_context_rows, verified, snapshot)
                if not any(marker == "· AI-assisted" for _, _, marker in rows):
                    continue
                new_block = _commentary_block(snapshot,rows=rows,drama=drama,
                    max_chars=max(200,min(2850,3900-len(text)+len(original_block))))
                updated = text.replace(original_block, new_block, 1)
                if updated != text:
                    # No edit fallback that could send a fresh message. If the
                    # recap was deleted while this request was in flight, stop.
                    with R.legacy_delivery():
                        await context.bot.edit_message_text(
                            chat_id=chat, message_id=message_id, text=updated,
                            parse_mode="HTML", reply_markup=markup,
                            disable_web_page_preview=True)
                return
        except Exception:
            logger.debug("Completed-over commentary refresh unavailable", exc_info=True)

    try:
        context.application.create_task(refresh())
    except Exception:
        logger.debug("Unable to schedule commentary refresh", exc_info=True)


def _pitch_text(state):
    """'🌱 Hard pitch' for the approach card, or '' when no pitch is set.

    Only the surface: the weather and dew stay in the over summary, where a
    change is announced, and off the card the captains pick from.
    """
    pitch = state.get("pitch_type")
    return f"🌱 {pitch} pitch" if pitch else ""


def _warmup_label(state):
    from services.warmups import label
    return label(state)


def _display_match_id(state):
    match_id = state.get("match_id")
    return state.get("event_match_key") or (f"event-{match_id}" if state.get("official_event") else match_id)


def _card_heading_parts(state):
    """``(innings, team, pitch, match_id)`` for the approach card's heading.

    ``pitch`` / ``match_id`` are None when the state doesn't carry them.
    """
    return (state.get("innings", 1), str(state["bat_team_name"]),
            state.get("pitch_type") or None, _display_match_id(state))


def _approach_innings_label(state, innings):
    # ``innings_label`` lets a caller name the innings itself — 3TC sets
    # "Innings 2 of 3", because each team bats a fresh two-team view whose own
    # ``innings`` is always 1. The phase suffix below is still correct, as it is
    # derived from the over within this innings.
    label = state.get("innings_label") or f"Innings {innings}"
    if state.get("mtest") or cipl_match.is_innings_over(state):
        return label
    unit = _unit_word(state)
    phase_labels = {"powerplay": "Powerplay", "middle": f"Middle {unit}s",
                    "death": f"Death {unit}s"}
    return f"{label} · {phase_labels[cipl_match.approach_phase(state)]}"


def _card_heading(state):
    """``🏏 Innings 1 | Mumbai | 🌱 Hard | 🆔 #123`` — the card's first line."""
    inn, team, pitch, match_id = _card_heading_parts(state)
    label = _approach_innings_label(state, inn)
    parts = [f"🏏 <b>{label}</b>", f"<b>{html.escape(team)}</b>"]
    if cipl_match.odi_approach.is_odi(state):
        parts.append(cipl_match.format_label(state))
    if pitch:
        parts.append(html.escape(_pitch_text(state)))
    if match_id is not None:
        parts.append(f"🆔 <code>#{html.escape(str(match_id))}</code>")
    return " | ".join(parts)


def _bowler_rows(state):
    """The bowling side's attack for the card's expandable bowler list.

    Every active specialist (Bowler / All-rounder) plus anyone who has already
    bowled. Each row is a dict with the display bits; the current bowler comes
    first, then the ones who have bowled most, then by rating.
    """
    bowl_stats = state.get("bowl_stats") or {}
    current = state.get("current_bowler") or {}
    cur_rid = current.get("roster_id")
    out = []
    for p in impact_player.active_players(state.get("bowl_xi") or []):
        rid = p.get("roster_id")
        st = bowl_stats.get(str(rid)) or {}
        balls = int(st.get("balls", 0) or 0)
        if balls == 0 and rid != cur_rid and cipl_match.is_part_time_bowler(p):
            continue
        runs = int(st.get("runs", 0) or 0)
        try:
            left = cipl_match.overs_left(state, p)
        except Exception:
            left = None
        out.append({
            "roster_id": rid,
            "name": impact_player.display_name(p),
            "rating": cipl_match.display_rating(p, "bowl_rating"),
            "overs": _bowler_workload(state, balls),
            "balls": balls,
            "runs": runs,
            "wickets": int(st.get("wickets", 0) or 0),
            "econ": f"{runs / (balls / 6.0):.2f}" if balls else "—",
            "left": left,
            "current": rid is not None and rid == cur_rid,
            "part_time": cipl_match.is_part_time_bowler(p),
        })
    out.sort(key=lambda r: (not r["current"], -r["balls"], -r["rating"]))
    return out


def _bowlers_block(state):
    """The attack as a Telegram expandable quote (tap to see every bowler)."""
    rows = _bowler_rows(state)
    if not rows:
        return ""
    lines = []
    for r in rows:
        mark = "🎯 " if r["current"] else ("🧤 " if r["part_time"] else "▫️ ")
        left = f" · {r['left']} left" if r["left"] is not None else ""
        lines.append(f"{mark}{html.escape(r['name'])} ({r['rating']}) — "
                     f"<b>{r['wickets']}/{r['runs']}</b> ({r['overs']})"
                     f" · Econ {r['econ']}{left}")
    return ("\n🎳 <b>BOWLERS</b> <i>(tap to expand)</i>\n"
            "<blockquote expandable>" + "\n".join(lines) + "</blockquote>")


def _partnership(state):
    """``(runs, balls)`` of the stand at the crease."""
    return (int(state.get("partnership_runs") or 0),
            int(state.get("partnership_balls") or 0))


def _partnership_line(state):
    """``🤝 Partnership: 34 (22)`` for the approach card."""
    runs, balls = _partnership(state)
    return f"🤝 Partnership: <b>{runs}</b> ({balls}){_partnership_bonus_suffix(state)}"


def _partnership_bonus(state):
    balls = state.get("partnership_balls") or 0
    factor = partnership_scoring_factor(balls / cipl_match.balls_per_unit(state))
    return f"{factor - 1:+.0%}" if factor > 1.0 else ""


def _partnership_bonus_suffix(state):
    bonus = _partnership_bonus(state)
    return f" · ✨ {bonus} scoring bonus" if bonus else ""


_RRR_TREND_ICON = {"rising": "📈", "falling": "📉", "flat": "➡️"}
_RRR_TREND_WORD = {"rising": "rising", "falling": "easing", "flat": "steady"}


def _comp_score(side):
    return (f"{side['runs']}/{side['wkts']}" if side.get("wkts") is not None
            else str(side["runs"]))


def _unit_short(state):
    """Compact unit label: 'ov' for an over, 'set' for The Hundred."""
    return "set" if state.get("ball_format") == "The100" else "ov"


def _side_codes(state):
    """``(defending_code, chasing_code)`` for the 2nd-innings comparison.

    The team that batted first is now bowling (defending); the chasing side is
    now batting. Short team codes, falling back to the full name.
    """
    bat = str(state.get("bat_team_code") or state.get("bat_team_name") or "Bat")
    bowl = str(state.get("bowl_team_code") or state.get("bowl_team_name") or "Bowl")
    return bowl, bat


def _projected_tag(state):
    """``'184'`` / ``'~184'`` (approximate) for a live first innings, else None."""
    if state.get("mtest"):
        return None              # captains declare, so a projection means little
    proj = score_projection.project_first_innings(state)
    if not proj or proj.get("complete"):
        return None
    return f"~{proj['expected']}" if proj.get("approximate") else str(proj["expected"])


def _rate_line_html(state):
    """One compact line: the chase (2nd inns) or ``CRR | Projected`` (1st)."""
    crr = cipl_match.current_run_rate(state)
    c = cipl_match.chase(state)
    if c and c["runs_required"] > 0:
        return (f"🎯 <b>Need {c['runs_required']} off {c['balls_remaining']}</b>"
                f"  ·  RRR {c['rrr']:.2f}  ·  CRR {crr:.2f}")
    line = f"⚡ <b>CRR</b> {crr:.2f}"
    tag = _projected_tag(state)
    if tag is not None:
        line += f"  |  📊 <b>Projected</b> {tag}"
    return line


def _trend_chance_bits(state, *, include_chance=True):
    """Compact plain-text bits for the RRR trend and chase win chance (2nd inns)."""
    bits = []
    trend = score_projection.rrr_trend(state)
    if trend:
        icon = _RRR_TREND_ICON.get(trend["direction"], "➡️")
        word = _RRR_TREND_WORD.get(trend["direction"], "")
        bits.append(f"{icon} RRR {trend['then']:.2f}→{trend['now']:.2f}"
                    + (f" ({word})" if word else ""))
    chance = score_projection.chase_win_chance(state) if include_chance else None
    if chance is not None:
        bits.append(f"🏆 {chance}%")
    return bits


def _comparison_status_short(diff, code):
    """``(emoji, 'TAM 3 behind')`` — compact, code-based ahead/behind/level."""
    if diff > 0:
        return "🔺", f"{code} {diff} ahead"
    if diff < 0:
        return "🔻", f"{code} {abs(diff)} behind"
    return "⚖️", "Scores level"


def _comparison_inner_lines_html(state, *, include_chance=True):
    """The chase comparison as compact HTML lines (no wrapper) — 2nd innings.

    The first-innings projection *detail* (par / range / outlook) is
    deliberately not surfaced on the card; only the Projected figure on the
    rate line remains. Returns [] when there is nothing to compare yet.
    """
    if state.get("mtest"):
        return []                # the Test cards print their own forecast
    comp = score_projection.compare_innings(state)
    lines = []
    if comp:
        unit = _unit_short(state)
        d_code = html.escape(_side_codes(state)[0])
        c_code = html.escape(_side_codes(state)[1])
        i1, i2 = comp["inn1"], comp["inn2"]
        lines.append(f"<b>@{comp['stage']} {unit}</b>  ·  "
                     f"🔵 {d_code} {_comp_score(i1)}  ·  🟢 {c_code} {_comp_score(i2)}")
        emoji, short = _comparison_status_short(comp["diff"], c_code)
        line2 = f"{emoji} {short}"
        last = comp.get("last")
        if last:
            line2 += (f"  ·  📈 L{last['n']}: {d_code} {last['inn1']} /"
                      f" {c_code} {last['inn2']}")
        lines.append(line2)
    extra = _trend_chance_bits(state, include_chance=include_chance)
    if extra:
        lines.append("  ·  ".join(extra))
    return lines


def _comparison_collapsible_html(state, *, include_chance=True):
    """The 2nd-innings comparison / last-3 / trend / chance folded behind a
    Telegram expandable quote so the card stays short. '' when nothing to show.
    """
    try:
        inner = _comparison_inner_lines_html(state, include_chance=include_chance)
    except Exception:
        logger.exception("cipl comparison HTML failed")
        return ""
    if not inner:
        return ""
    body = "\n".join(inner)
    return ("📊 <b>SCORE INSIGHT</b> <i>(tap to expand)</i>\n"
            f"<blockquote expandable>{body}</blockquote>")


def _comparison_blocks(state):
    """Innings comparison, status and RRR trend for the collapsed insight."""
    comp = None if state.get("mtest") else score_projection.compare_innings(state)
    if not comp:
        return []
    unit = _unit_short(state)
    d_code, c_code = _side_codes(state)
    i1, i2 = comp["inn1"], comp["inn2"]
    blocks = [R.table([
        [R.cell(R.bold(f"🔵 {d_code}")),
         R.cell(R.bold(_comp_score(i1)), align="right")],
        [R.cell(R.bold(f"🟢 {c_code}")),
         R.cell(R.bold(_comp_score(i2)), align="right")],
    ], bordered=True, compact=True,
        caption=R.bold(f"📊 Comparison · {comp['stage']} {unit}"))]
    emoji, short = _comparison_status_short(comp["diff"], c_code)
    status = [f"{emoji} ", R.bold(short)]
    last = comp.get("last")
    if last:
        status.append(f"    📈 L{last['n']}: {d_code} {last['inn1']} /"
                      f" {c_code} {last['inn2']}")
    blocks.append(R.paragraph(status))
    extra = _trend_chance_bits(state, include_chance=False)
    if extra:
        blocks.append(R.paragraph(["  ·  ".join(extra)]))
    return blocks


def _comparison_details_block(state):
    """The 2nd-innings comparison wrapped in a collapsible ``details`` so the
    approach buttons stay on screen. None when there is nothing to compare."""
    inner = _comparison_blocks(state)
    if not inner:
        return None
    return R.details(R.bold("📊 Score insight — tap to expand"), inner)


def _recent_bowler_entries(state, n=2):
    """The last ``n`` bowlers used — current first, then the previous unit's
    bowler, then whoever has bowled most. Each entry has the player ``name``,
    their bowling ``stats`` row and a ``current`` flag."""
    bowl_stats = state.get("bowl_stats") or {}
    by_rid = {str(p.get("roster_id")): p for p in (state.get("bowl_xi") or [])}
    cur = state.get("current_bowler") or {}
    cur_rid = str(cur.get("roster_id")) if cur.get("roster_id") is not None else None
    order = []
    if cur_rid:
        order.append(cur_rid)
    prev = state.get("prev_bowler_rid")
    if prev is not None and str(prev) != cur_rid:
        order.append(str(prev))
    for rid, st in sorted(bowl_stats.items(),
                          key=lambda kv: -int((kv[1] or {}).get("balls", 0) or 0)):
        if rid not in order and int((st or {}).get("balls", 0) or 0) > 0:
            order.append(rid)
    out = []
    for rid in order[:n]:
        p = by_rid.get(rid) or (cur if rid == cur_rid else None)
        if not p:
            continue
        out.append({"roster_id": rid, "name": impact_player.display_name(p),
                    "stats": bowl_stats.get(rid) or {},
                    "current": rid == cur_rid})
    return out


def _recent_bowler_lines_html(state):
    """HTML lines for the last two bowlers used (current marked 🎯)."""
    lines = []
    for e in _recent_bowler_entries(state):
        mark = "🎯 " if e["current"] else "▫️ "
        st = e["stats"]
        workload = _bowler_workload(state, int(st.get("balls") or 0))
        figs = f"{int(st.get('wickets') or 0)}/{int(st.get('runs') or 0)} ({workload})"
        lines.append(f"{mark}{html.escape(e['name'])} - {figs}")
    return lines


def _recent_bowler_table_rows(state, player_names):
    """Rich table rows (header + up to two) for the last bowlers used, or None."""
    entries = _recent_bowler_entries(state)
    if not entries:
        return None
    hundred = cipl_match.is_hundred(state)
    rows = [[R.cell(R.bold("BOWLER"), header=True),
             R.cell(R.bold("B" if hundred else "O"), header=True, align="right"),
             R.cell(R.bold("R"), header=True, align="right"),
             R.cell(R.bold("W"), header=True, align="right"),
             R.cell(R.bold("ECON"), header=True, align="right")]]
    for e in entries:
        st = e["stats"]
        balls = int(st.get("balls", 0) or 0)
        runs = int(st.get("runs", 0) or 0)
        name = f"{'🎯 ' if e['current'] else ''}{player_names['bowl', e['roster_id']]}"
        rows.append([
            R.cell(R.bold(name) if e["current"] else name, align="left"),
            R.cell(_bowler_workload(state, balls), align="right"),
            R.cell(str(runs), align="right"),
            R.cell(R.bold(str(st.get("wickets", 0))), align="right"),
            R.cell(f"{runs / (balls / 6.0):.2f}" if balls else "—", align="right"),
        ])
    return rows


def _vs_line_html(state):
    """``vs 🟢 TAM — Yet to bat`` (1st inns) or ``vs 🟢 TAM 180/6 (20.0)`` (2nd).

    The opponent's row of the score "table" — the team emoji rides inside its
    name rather than in a column of its own.
    """
    bowl_emoji = state.get("bowl_team_emoji", "🏏")
    bowl_code = html.escape(str(state.get("bowl_team_code") or "")) or html.escape(
        str(state["bowl_team_name"]))
    if state.get("mtest"):
        return (f"<i>vs {bowl_emoji} {bowl_code}</i>  "
                + html.escape(state["mtest"].get("opponent") or ""))
    if state.get("innings", 1) == 2:
        return (f"<i>vs {bowl_emoji} {bowl_code}</i>  "
                f"{state.get('inn1_runs', 0)}/{state.get('inn1_wickets', 0)} "
                f"({state.get('inn1_overs', '')})")
    if state.get("threetc_classic"):
        return f"<i>vs {bowl_emoji} {bowl_code} · Bowling</i>"
    return f"<i>vs {bowl_emoji} {bowl_code} — Yet to bat</i>"


def _approach_win_probability(state):
    """One visible chase estimate shared by both card renderings."""
    if (state.get("innings") != 2 or state.get("mtest")
            or cipl_match.is_innings_over(state)):
        return []
    bat = score_projection.chase_win_chance(state)
    if bat is None or not 0 <= bat <= 100:
        return []
    defending, chasing = _side_codes(state)
    if chasing == defending:
        chasing, defending = "Chasing", "Defending"
    filled, fraction = divmod(round(bat * 80 / 100), 8)
    edge = "▏▎▍▌▋▊▉"[fraction - 1] if fraction else ""
    bar = R.code("█" * filled + edge + "░" * (10 - filled - len(edge)))
    return [R.bold("Win probability"), " · ", bar, " · ", chasing, " ",
            R.bold(f"{bat}%"), " · ", defending, " ", R.bold(f"{100 - bat}%")]


def _approach_card(state, *, win_probability=None, commentary_rows=None):
    """Compact broadcast-style scorecard card used on the approach-select prompts.

    Layout (top to bottom): heading · score row + ``vs`` line · CRR|Projected (or
    the chase) + a one-glance insight · the two batters + partnership · the
    bowling side with the last two bowlers used · the full attack and the last
    unit's commentary, both collapsed so the approach buttons stay on screen.
    """
    bat_name = html.escape(str(state["bat_team_name"]))
    bat_emoji = state.get("bat_team_emoji", "🏏")
    bat_code = html.escape(str(state.get("bat_team_code") or "")) or bat_name
    bowl_emoji = state.get("bowl_team_emoji", "🏏")
    bowl_code = html.escape(str(state.get("bowl_team_code") or "")) or html.escape(
        str(state["bowl_team_name"]))

    striker = state["batting_order"][state["striker_idx"]]
    non_striker = state["batting_order"][state["non_striker_idx"]]
    bs = state["bat_stats"]
    rule = "—" * 12

    lines = [
        _card_heading(state),
        rule,
        # Score row — team · total · progress (the "table" row).
        f"{bat_emoji} <b>{bat_code}</b>  <b>{cipl_match.format_score(state)}</b>  "
        f"({_progress(state)})",
        _vs_line_html(state),
        rule,
        _rate_line_html(state),
    ]
    if win_probability is None:
        win_probability = _approach_win_probability(state)
    if win_probability:
        lines.append(rich_inline_html(win_probability))
    comparison = _comparison_collapsible_html(state, include_chance=False)
    if comparison:
        lines.append(comparison)
    lines += [
        rule,
        f"🔹 {_compact_bat_line(striker, bs)}",
        "" if state.get("last_man") else f"      {_compact_bat_line(non_striker, bs)}",
        "Last batter · even runs only" if state.get("last_man") else _partnership_line(state),
        rule,
        f"{bowl_emoji} <b>{bowl_code}</b> Bowl  ·  "
        f"Last {_unit_word(state)}: {_over_emoji_strip(state)}",
    ]
    lines += _recent_bowler_lines_html(state)
    card = "\n".join(line for line in lines if line)
    card += _bowlers_block(state)
    card += _commentary_block(state, rows=commentary_rows,max_chars=max(200,min(2850,3400-len(card))))
    return card


def _ispl_picture_url(state, ask=None):
    """This over's street scoreboard, or None to show the ordinary card.

    ``ask`` is the street call being offered (see services/ispl_card_image).
    """
    if not ispl_rules.is_ispl(state):
        return None
    from services import ispl_card_image
    try:
        projected = score_projection.project_first_innings(state) or {}
        return ispl_card_image.picture_url(
            state, ask=ask, win=score_projection.chase_win_chance(state),
            projected=None if projected.get("complete") else projected.get("expected"),
            # Without the bowler just picked, so the picture holds still
            # while the captains choose.
            bowlers=_recent_bowler_entries({**state, "current_bowler": None}),
            names=_approach_table_player_names(state))
    except Exception:
        logger.exception("ispl: scoreboard picture skipped")
        return None


def _threetc_picture_url(state):
    """This over's three-team scoreboard, or None. ``state`` is a 3TC innings
    view; ``handlers/threetc_play._sync_view`` puts ``threetc_board`` on it."""
    if not state.get("threetc_board"):
        return None
    from services import threetc_card_image
    try:
        projected = score_projection.project_first_innings(state) or {}
        return threetc_card_image.picture_url(
            state, projected=None if projected.get("complete") else projected.get("expected"),
            # As for ISPL: the picture holds still while the captains choose.
            bowlers=_recent_bowler_entries({**state, "current_bowler": None}),
            names=_approach_table_player_names({**state, "current_bowler": None}))
    except Exception:
        logger.exception("3tc: scoreboard picture skipped")
        return None


def _cipl_picture_url(state, turn=None):
    """This over's scoreboard, or None. ``turn`` is the pick being asked
    (see services/cipl_card_image and services/s7/board)."""
    return _cipl_board(state).picture_url(state, turn)


def _look(state):
    """The tournament whose design this match wears."""
    from services.warmups import look
    return look(state)


def _cipl_board(state):
    """What draws this match's boards: a tournament has its own."""
    if _look(state):
        from services.s7 import board
        return board
    from services import cipl_card_image
    return cipl_card_image


async def _ready_cipl_picture(state):
    """Read the switch and the sides' colours before their scoreboard is built."""
    board = _cipl_board(state)
    if not board.applies(state):
        return
    try:
        await asyncio.wait_for(asyncio.to_thread(board.prepare, state), timeout=3)
    except Exception:
        # The switch stays as last read, and the colours too.
        logger.warning("cipl: team colours not read for match %s", state.get("match_id"), exc_info=True)


def _picture_card_blocks(url, blocks):
    """Lead with the picture and fold the tables it replaces behind a tap."""
    folds = [b for b in blocks if b.get("type") == "details"]
    text = [b for b in blocks if b.get("type") in ("table", "paragraph")]
    from services.event_rich import photo
    return [photo(url), R.details(R.bold("📋 Full scoreboard — tap to expand"), text), *folds]


def _approach_card_renderings(state, prompt, *, emoji_registry=None, turn=None):
    """Build both send paths from one live probability snapshot."""
    win_probability = _approach_win_probability(state)
    commentary_rows = _commentary_rows(state)
    text = _approach_card(state, win_probability=win_probability, commentary_rows=commentary_rows)
    if prompt:
        text += "\n\n" + "\n".join(rich_inline_html(line) for line in prompt if line)
    return text, _approach_card_blocks(state, prompt, win_probability=win_probability,
                                       commentary_rows=commentary_rows, emoji_registry=emoji_registry, turn=turn)


def _approach_card_blocks(state, prompt=(), *, win_probability=None, commentary_rows=None, emoji_registry=None,
                          turn=None):
    """Return native Approach blocks, or None so the sender can use HTML."""
    try:
        return _build_approach_card_blocks(state, prompt, win_probability=win_probability,
                                           commentary_rows=commentary_rows, emoji_registry=emoji_registry, turn=turn)
    except Exception:
        logger.exception("cipl approach card blocks failed to build")
        return None


def _approach_table_player_names(state):
    """Resolve labels against both lineups for the statistical tables."""
    players = {
        (side, str(player["roster_id"])): player
        for side, lineup in (("bat", state["batting_order"]), ("bowl", state.get("bowl_xi") or []))
        for player in lineup
    }
    bowler = state.get("current_bowler")
    if bowler:
        players["bowl", str(bowler["roster_id"])] = bowler
    labels = compact_match_player_names(str(player.get("name") or "") for player in players.values())
    return {key: impact_player.display_name(player, label) if key[0] == "bowl" else label
            for (key, player), label in zip(players.items(), labels)}


def _build_approach_card_blocks(state, prompt, *, win_probability=None, commentary_rows=None, emoji_registry=None,
                                turn=None):
    from services.cmu_emoji_studio import node as studio_node
    inn = state.get("innings", 1)
    bat_name = str(state["bat_team_name"])
    bat_emoji = state.get("bat_team_emoji", "🏏")
    bat_code = str(state.get("bat_team_code") or "") or bat_name
    bowl_emoji = state.get("bowl_team_emoji", "🏏")
    bowl_code = str(state.get("bowl_team_code") or "") or str(state["bowl_team_name"])
    unit = _unit_word(state, cap=True)

    _inn, _team, pitch, match_id = _card_heading_parts(state)
    label = _approach_innings_label(state, inn)
    blocks = [R.heading(f"🏏 {label} · {bat_name}", size=3)]
    sub = []
    if cipl_match.odi_approach.is_odi(state):
        sub.append(cipl_match.format_label(state))
    if pitch:
        sub.append(_pitch_text(state))
    if match_id is not None:
        sub.append(f"🆔 Match #{match_id}")
    if sub:
        blocks.append(R.paragraph([R.italic("  ·  ".join(sub))]))

    # ── Score table: a row per side. The team emoji rides inside its name
    #    cell (not a column of its own); the opponent's row spans all three
    #    columns with its total (2nd inns) or "Yet to bat". ──
    if state.get("mtest"):
        opp = [R.bold(f"vs {bowl_emoji} {bowl_code}"),
               f"  {state['mtest'].get('opponent') or ''}"]
    elif inn == 2:
        opp = [R.bold(f"vs {bowl_emoji} {bowl_code}"),
               f"  {state.get('inn1_runs', 0)}/{state.get('inn1_wickets', 0)} "
               f"({state.get('inn1_overs', '')})"]
    elif state.get("threetc_classic"):
        opp = [R.italic(f"vs {bowl_emoji} {bowl_code} · Bowling")]
    else:
        opp = [R.italic(f"vs {bowl_emoji} {bowl_code} — Yet to bat")]
    blocks.append(R.table(
        [[R.cell(R.bold(f"{bat_emoji} {bat_code}")),
          R.cell(R.bold(cipl_match.format_score(state)), align="right"),
          R.cell(f"({_progress(state)})", align="right")],
         [R.cell(opp, colspan=3, align="left")]],
        bordered=True, compact=True))

    # ── The chase (pullquote + rates), or CRR | Projected on one line. ──
    crr = cipl_match.current_run_rate(state)
    c = cipl_match.chase(state)
    if c and c["runs_required"] > 0:
        # A pullquote carries text (and an optional credit) only, so the
        # target and both rates ride on the line under it.
        blocks.append(R.pullquote(
            ["🎯 Need ", R.bold(str(c["runs_required"])), " off ",
             R.bold(str(c["balls_remaining"])), " balls"]))
        blocks.append(R.paragraph(
            ["Target ", R.bold(str(c["target"])),
             "  ·  RRR ", R.bold(f"{c['rrr']:.2f}"),
             "  ·  CRR ", R.bold(f"{crr:.2f}")]))
    else:
        row = ["⚡ ", R.bold("CRR"), f"  {crr:.2f}"]
        tag = _projected_tag(state)
        if tag is not None:
            row += ["     📊 ", R.bold("Projected"), f"  {tag}"]
        blocks.append(R.paragraph(row))

    if win_probability is None:
        win_probability = _approach_win_probability(state)
    if win_probability:
        blocks.append(R.paragraph(win_probability))

    # ── 2nd-innings score insight, folded behind a tap (nothing for the 1st). ──
    comparison = _comparison_details_block(state)
    if comparison is not None:
        blocks.append(comparison)

    # ── At the crease ──
    bs = state["bat_stats"]
    player_names = _approach_table_player_names(state)
    bat_rows = [[R.cell(R.bold("BATTER"), header=True),
                 R.cell(R.bold("R"), header=True, align="right"),
                 R.cell(R.bold("B"), header=True, align="right"),
                 R.cell(R.bold("4s"), header=True, align="right"),
                 R.cell(R.bold("6s"), header=True, align="right"),
                 R.cell(R.bold("SR"), header=True, align="right")]]
    for idx_key, on_strike in (("striker_idx", True), ("non_striker_idx", False)):
        if not on_strike and state.get("last_man"):
            continue
        player = state["batting_order"][state[idx_key]]
        rid = str(player["roster_id"])
        st = bs.get(rid, {})
        runs, balls = st.get("runs", 0), st.get("balls", 0)
        name = _batting_display_name(player, st, name=player_names["bat", rid])
        bat_rows.append([
            R.cell(R.bold(f"🔹 {name}") if on_strike else name, align="left"),
            R.cell(R.bold(str(runs)), align="right"),
            R.cell(str(balls), align="right"),
            R.cell(str(st.get("fours", 0)), align="right"),
            R.cell(str(st.get("sixes", 0)), align="right"),
            R.cell(f"{runs / balls * 100:.0f}" if balls else "—", align="right"),
        ])
    blocks.append(R.table(bat_rows, bordered=True, compact=True,
                          caption=[studio_node("franchise", bat_code.lower(), emoji_registry, bat_emoji), R.bold(f" {bat_code} · Bat")]))
    p_runs, p_balls = _partnership(state)
    partnership = ["🤝 ", R.bold("Partnership"), "  ",
                   R.bold(str(p_runs)), f" ({p_balls}){_partnership_bonus_suffix(state)}"]
    if state.get("last_man"):
        partnership = [R.bold("Last batter"), " · even runs only"]
    blocks.append(R.paragraph(partnership))

    # ── The attack: the last two bowlers used (current marked 🎯). ──
    bowl_caption = [studio_node("franchise", bowl_code.lower(), emoji_registry, bowl_emoji),
                    R.bold(f" {bowl_code} · Bowl"),
                    f"   Last {unit.lower()}: ", *_over_emoji_nodes(state, emoji_registry)]
    recent_rows = _recent_bowler_table_rows(state, player_names)
    if recent_rows:
        blocks.append(R.table(recent_rows, bordered=True, compact=True,
                              caption=bowl_caption))
    else:
        blocks.append(R.paragraph(bowl_caption))

    picture = _ispl_picture_url(state) or _threetc_picture_url(state) or _cipl_picture_url(state, turn)
    if picture:
        blocks = _picture_card_blocks(picture, blocks)

    # ── Every bowler, collapsed so the approach buttons stay on screen ──
    brows = _bowler_rows(state)
    if brows:
        table = [[R.cell(R.bold("BOWLER"), header=True),
                  R.cell(R.bold("B" if cipl_match.is_hundred(state) else "O"),
                         header=True, align="right"),
                  R.cell(R.bold("R"), header=True, align="right"),
                  R.cell(R.bold("W"), header=True, align="right"),
                  R.cell(R.bold("ECON"), header=True, align="right"),
                  R.cell(R.bold("LEFT"), header=True, align="right")]]
        for r in brows:
            mark = "🎯 " if r["current"] else ("🧤 " if r["part_time"] else "")
            name = f"{mark}{player_names['bowl', str(r['roster_id'])]} ({r['rating']})"
            table.append([
                R.cell(R.bold(name) if r["current"] else name, align="left"),
                R.cell(r["overs"], align="right"),
                R.cell(str(r["runs"]), align="right"),
                R.cell(R.bold(str(r["wickets"])), align="right"),
                R.cell(r["econ"], align="right"),
                R.cell("—" if r["left"] is None else str(r["left"]),
                       align="right"),
            ])
        blocks.append(R.details(
            R.bold(f"🎳 Bowlers ({len(brows)}) — tap to expand"),
            [R.table(table, bordered=True, compact=True)]))

    # ── Last over, ball by ball ──
    cmt = _commentary_rows(state) if commentary_rows is None else commentary_rows
    drama = _drama_rows(state)
    if cmt or drama:
        paragraphs = [R.paragraph([line]) for line in drama]
        for heading, text, marker in cmt:
            paragraphs.extend([R.paragraph([R.bold(heading)]),
                               R.paragraph([text, f"  {marker}" if marker else ""])])
        blocks.append(R.details(
            R.bold(f"🎙 Commentary — last {unit.lower()}"),
            [R.blockquote(paragraphs)]))

    if prompt:
        blocks.append(R.divider())
        blocks.extend(R.paragraph(line) for line in prompt if line)
    return blocks


def _rich_mention(state, tg_id, fallback="Player"):
    """The block twin of ``_mention_tg``: a bold ``tg://user`` mention node."""
    if tg_id == BOT_TG_ID_:
        return R.bold("🤖 Bot")
    names = state.get("user_names") or {}
    return R.mention(R.bold(str(names.get(str(tg_id), fallback))), tg_id)


def _chem_badges(state):
    """Both sides' live chemistry badges (``"🟩 88/100"``), or None.

    The data half of ``_chem_line`` — see its docstring for the scoping rule —
    so the HTML card and its block twin agree on when the numbers show.
    """
    if not state.get("is_letsplay"):
        return None
    try:
        from services import chemistry
        bat = chemistry.live_badge(state.get("bat_xi") or [])
        bowl = chemistry.live_badge(state.get("bowl_xi") or [])
    except Exception:
        logger.exception("letsplay chemistry line failed")
        return None
    if not bat or not bowl:
        return None
    return bat, bowl


def _trait_boost(state):
    """Both sides' ``team_rating_card`` dicts, or None when there is no boost.

    The data half of ``_trait_boost_line``, shared with the block twin.
    """
    if not state.get("is_letsplay"):
        return None
    try:
        from services.trait_rating_service import team_rating_card
        bat = team_rating_card(state.get("bat_xi") or [])
        bowl = team_rating_card(state.get("bowl_xi") or [])
    except Exception:
        logger.exception("letsplay trait boost line failed")
        return None
    if not (bat["bonus"] or bowl["bonus"]):
        return None
    return bat, bowl


def _chem_line(state):
    """``🧪 CHEM  MI 🟩 88  ·  CSK 🟨 74`` for the board, or '' if it doesn't apply.

    Traits announce themselves over by over; Team Chemistry — the other thing
    the player builds their XI around — was only ever visible before the toss.
    This puts both sides' numbers on the same board, on the same 30-100 scale
    /cmuchem and /pxi use, so a squad decision and its match are finally
    readable together.

    Scoped exactly like traits: **only sides playing their own roster XI**. This
    board is shared with Challenge League, whose squads are league rosters
    handed to both captains rather than cards anyone collected — chemistry is a
    property of the team you assembled, so scoring a squad you were dealt would
    be meaningless. Renders nothing, rather than a wrong number, whenever a side
    can't be scored.
    """
    badges = _chem_badges(state)
    if not badges:
        return ""
    bat, bowl = badges
    bat_code = html.escape(str(state.get("bat_team_code")
                               or state.get("bat_team_name") or "Bat"))
    bowl_code = html.escape(str(state.get("bowl_team_code")
                                or state.get("bowl_team_name") or "Bowl"))
    # Only the colour + number: the board is already dense, and the /100 is
    # implied by the scale players know from /cmuchem.
    return (f"🧪 CHEM  {bat_code} {bat.split('/')[0]}  ·  "
            f"{bowl_code} {bowl.split('/')[0]}")


def _trait_boost_line(state):
    """``⚡ OVR  MI 84 → 85.2  ·  CSK 83 → 83.4`` for the board, or ''.

    The Trait Boost is quoted on the Playing XI card before the toss; this is the
    same two numbers carried into the match, so the traits a captain paid for
    stay visible while they are being spent rather than disappearing at the toss.
    Nothing is printed when neither side has a trait equipped — an all-zero line
    is noise on an already dense board.

    Scoped exactly like ``_chem_line``, and for the same reason: only sides
    playing their own roster XI have traits at all. Challenge League squads are
    league rosters handed to both captains, so there is nothing to boost.

    Computed from the XIs rather than read from ``state``, so a match that was
    already in flight when this shipped shows the line too instead of a blank —
    the boost is a pure function of the eleven cards and their traits.
    """
    boost = _trait_boost(state)
    if not boost:
        return ""
    bat, bowl = boost
    bat_code = html.escape(str(state.get("bat_team_code")
                               or state.get("bat_team_name") or "Bat"))
    bowl_code = html.escape(str(state.get("bowl_team_code")
                                or state.get("bowl_team_name") or "Bowl"))
    return (f"⚡ OVR  {bat_code} {bat['base']} → {bat['effective']:.1f}  ·  "
            f"{bowl_code} {bowl['base']} → {bowl['effective']:.1f}")


def innings_break_card(state, scorecard=None):
    from services.innings_break_messages import build

    progress = state["inn1_overs"] + ("" if cipl_match.is_hundred(state) else " overs")
    return build(
        first_team=state["inn1_team"], chasing_team=state["bat_team_name"],
        runs=state["inn1_runs"], wickets=state["inn1_wickets"], progress=progress,
        balls=cipl_match.total_balls(state), hundred=cipl_match.is_hundred(state),
        next_action=("📱 Continue the chase in the Mini App." if _app_mode(state) else
                     "🎳 Second innings next — follow the bowler and approach prompts."),
        scorecard=scorecard)


async def _cipl_break_picture(state):
    """The innings that just ended as a picture block, or None."""
    await _ready_cipl_picture(state)
    url = _cipl_board(state).break_url(state)
    if not url:
        return None
    from services.event_rich import photo
    return photo(url)


async def _innings_break(context, mid, state):
    # Advance a finished innings only once, on a private copy. If the
    # engine or rain calculation raises, the original committed score is
    # still intact and no partially swapped XI is left in memory.
    _cancel_timer(context, mid)
    _rcl_stage(context, mid, "prepare innings transition")
    first = state
    state = copy.deepcopy(first)
    cipl_match.end_first_innings(state)
    revised = rain.first_innings_target(state)
    if revised is not None:
        state["target"] = revised
        state["dls_target"] = revised
    state["prompt_delivered"] = False
    # Preserve the old action ID until its retirement; a failed network
    # request must not create two valid pickers. Save the chase before any
    # message cleanup, rendering, record publication or external request.
    _rcl_stage(context, mid, "save second innings checkpoint")
    await _ss(context, mid, state, next_action=A_PICK_CIPL_BOWLER)
    if _is_dirty(context, mid):
        _schedule_cipl_recovery(context, mid, force=True)
        raise RuntimeError("Second innings checkpoint not durable")
    _rcl_stage(context, mid, "retire previous over messages")
    try:
        await asyncio.wait_for(_delete_prev_over(context, state), timeout=5)
    except Exception:
        logger.warning("Innings-break cleanup delayed match %s",mid,exc_info=True)
    # Everything in this block is optional presentation. No failure may
    # prevent the committed innings 2 bowler prompt from being attempted.
    _rcl_stage(context, mid, "publish innings break")
    sent=None
    try:
        from services import live_match_centre as centre
        centre.schedule(context,state)
        try:
            summary_text=_innings_scorecard(first,innings_label="1st Innings")
        except Exception:
            logger.exception("First innings recap unavailable match %s",mid)
            summary_text=(f"{html.escape(str(first.get('bat_team_name','Batting side')))}: "
                          f"{first.get('total_runs','?')}/{first.get('total_wickets','?')}")
        blocks,text=innings_break_card(state,summary_text)
        picture=await _cipl_break_picture(first)
        if picture:
            # It shows the score, so the lines that said it can go.
            blocks=[picture,blocks[0],*blocks[3:]]
        if revised is not None:
            dls_lines=rain.break_lines(state,revised)
            text=f"{text}\n\n"+"\n".join(dls_lines)
            if blocks:
                for line in dls_lines:
                    blocks.append(R.paragraph(line))
        kb=_between_overs_row(state,mid)
        blocks,text=_with_match_controls(state,text,blocks,rows=kb or [])
        sent=await asyncio.wait_for(R.send_rich_message(context.bot,state["chat_id"],blocks,text),
                                    timeout=20 if picture else 8)
    except Exception:
        logger.exception("Optional innings-break presentation failed for match %s",mid)
    if sent and getattr(sent,"message_id",None):
        state.setdefault("over_msg_ids",[]).append(sent.message_id)
    _rcl_stage(context, mid, "send second innings bowler picker")
    await _prompt_bowler(context,mid,state,first=True)


def match_result_line(result, mentions=None):
    if result["tie"]:
        return "🤝 <b>Match Tied!</b>"
    winner = html.escape(str(result["winner"]))
    if result.get("margin_text"):
        return f"🏆 <b>{winner}</b> {html.escape(result['margin_text'])}!"
    loser = html.escape(str(result["loser"]))
    if mentions:
        winner = f"{mentions.get(result['winner'], f'<b>{winner}</b>')} ({winner})"
        loser = f"{mentions.get(result['loser'], loser)} ({loser})"
    else:
        winner = f"<b>{winner}</b>"
    return f"🏆 {winner} beat {loser} by {result['margin']} {result['margin_type']}!"


def _captain_review_card_line(session, tm):
    """A one-line Captain Decision Review teaser for the post-match card, built
    inside the open session (the rows detach once the card is rendered). Only
    sides with live human captaincy evidence appear; None when neither side has
    any, so an all-bot match adds no line. Presentation only."""
    if tm is None:
        return None
    from models import CaptainDecisionReview, TournamentTeam
    key = getattr(tm, "match_id", None) or -tm.id
    rows = (session.query(CaptainDecisionReview)
            .filter_by(source_match_id=key).all())
    parts = []
    for r in rows:
        if not (r.evidence_available and r.score is not None):
            continue
        tt = session.get(TournamentTeam, r.tournament_team_id)
        name = html.escape((tt.name if tt else None) or "Team")
        parts.append((f"{name} {r.score}/100", r))
    if not parts:
        return None
    # The winner of the evening's calls also gets its best reason told.
    import json
    top = max(parts, key=lambda p: p[1].score)[1]
    try:
        best = next((b.get("detail") for b in json.loads(top.best_json or "[]") if b.get("key")), None)
    except (TypeError, ValueError, AttributeError):
        best = None
    return ("📝 <b>Captain Review</b> — " + " · ".join(p[0] for p in parts)
            + (f"\n<i>{html.escape(best)}</i>" if best else ""))


def _completion_text(state, result, result_line, prize_info=None, injury_news=""):
    body = _innings_scorecard(state, innings_label='2nd Innings')
    costly = _costliest_drop_line(state)
    if costly:
        body += f"\n{costly}"
    if prize_info:
        body += (
            f"\n\n💰 <b>Prizes</b>\n"
            f"🏆 {html.escape(str(result['winner']))}: +{prize_info['w_coins']:,} coins, "
            f"+{prize_info['w_gems']} 💎\n"
            f"🤝 {html.escape(str(result['loser']))}: +{prize_info['l_coins']:,} coins, "
            f"+{prize_info['l_gems']} 💎")
    weather = rain.summary_line(state)
    if weather:
        body += f"\n{weather}"
    format_line = (" · " + cipl_match.format_label(state)) if cipl_match.odi_approach.is_odi(state) else ""
    text = (f"🏁 <b>Match Over{format_line}</b>\n{result_line}\n"
            f"<blockquote expandable>{body}</blockquote>")
    if injury_news:
        text += f"\n\n{injury_news}"
    if not state.get("official_event") and (_is_bot_match(state) or state.get("unranked")):
        text += f"\n\n{UNRANKED_NOTE}"
    return text


async def _complete_match(context, mid, state, *, recovery=False):
    # Save the deciding score before announcing it. Message cleanup, standings,
    # rewards and archives must not hold the winner behind their own latency.
    _cancel_timer(context, mid)
    _rcl_stage(context, mid, "save terminal score")
    await _ss(context, mid, state)
    if state.get("tournament_id") and _is_dirty(context, mid):
        _schedule_cipl_recovery(context, mid, force=True)
        raise RuntimeError(f"Final tournament checkpoint not durable for match {mid}")

    result = cipl_match.compute_result(state)
    # A tied match triggers a Super Over (interactive, user-vs-user, ball by
    # ball) for /cipl, /c[league] and /letsplay — they all reach here. The
    # Match row stays 'active' until the Super Over decides a winner.
    # A practice match vs the bot stops at the tie: the Super Over is an
    # interactive two-human flow (handlers/super_over.py) with no AI captain,
    # so there is nobody to play the bot's half of it.
    if result["tie"] and not _is_bot_match(state) and not cipl_match.odi_approach.is_odi(state):
        try:
            # Mention the Super Over in the Mini App commentary feed so spectators
            # know the tie is being resolved (the chat already announces it).
            cipl_match._push_card(state, {
                "type": "new_bowler",
                "text": (f"🤝 Scores level at {cipl_match.format_score(state)} — "
                         f"it's a SUPER OVER! 🔥"),
            })
            await _ss(context, mid, state)
            await _delete_prev_over(context, state)
            from handlers.super_over import start_super_over
            if await start_super_over(context, mid, state):
                from services import live_match_centre as centre
                centre.schedule(context, state)
                return
        except Exception:
            logger.exception("Super Over kickoff failed for match %s — "
                             "falling back to a tied result", mid)

    if state.get("tournament_id") and not result["tie"]:
        _rcl_stage(context, mid, "preserve final checkpoint")
        from handlers.tournament_recovery import preserve_final_checkpoint
        await asyncio.to_thread(preserve_final_checkpoint, mid, state)

    try:
        mentions = _team_user_mentions(state)
    except Exception:
        logger.exception("cipl result mentions failed for match %s", mid)
        mentions = {}
    result_line = match_result_line(result, mentions)
    try:
        miniapp_row = list(_miniapp_row(state) or [])
        if _is_bot_match(state) or (state.get("auction_league") or {}).get("room_id"):
            miniapp_row += _rematch_row(state)
    except Exception:
        logger.exception("cipl end-of-match keyboard build failed for match %s", mid)
        miniapp_row = []
    result_markup = InlineKeyboardMarkup(miniapp_row) if miniapp_row else None
    result_msg_id = state.get("result_msg_id")
    result_sent = bool(result_msg_id)
    if not result_sent and not state.get("tournament_id"):
        try:
            sent = await context.bot.send_message(
                state["chat_id"], _completion_text(state, result, result_line),
                parse_mode="HTML", reply_markup=result_markup)
            result_sent = True
            message_id = getattr(sent, "message_id", None)
            if isinstance(message_id, int) and message_id > 0:
                result_msg_id = state["result_msg_id"] = message_id
                # Keep retries in this process on the same result immediately.
                # The terminal save below persists this cosmetic ID after the
                # summary; another database round trip must not gate the image.
        except StaleMatchState:
            raise
        except Exception:
            logger.exception("cipl early result message failed for match %s", mid)

    # Persist career stats + finalize the Match row. This is a batch of blocking
    # DB work (stat persistence, Match update, reward payout, scorecard snapshot,
    # tournament recording) — run it all in a worker thread so completing one
    # Challenge League match doesn't freeze the event loop (and every other
    # user's command/button) for the duration of the commit.
    def _finalize_match_db():
        # Per-over Win/Loss prize handed out below (None on a tie / award failure).
        prize = None
        # Injury news for the chat card, rendered while the session is open.
        injury_news = ""
        reset_attempt = False
        session = get_session()
        try:
            match = session.get(Match, mid, with_for_update=True)
            if state.get("tournament_id"):
                from models import TournamentMatch
                if match is None:
                    raise RuntimeError(f"Tournament match {mid} is missing")
                from services.tournament_live_reset import was_reset_attempt
                reset_attempt = was_reset_attempt(session, state.get("reserved_fixture_id"), mid)
                if session.query(TournamentMatch).filter_by(
                        match_id=mid, status="completed").first() is not None:
                    from services.match_webapp_service import load_final_scorecard
                    if match.status != "completed" or not load_final_scorecard(session, mid):
                        raise RuntimeError(f"Partially committed result for match {mid}; use /recovermatch")
                    return None, ""
                if match.status not in ("active", "playing", "in_progress"):
                    raise RuntimeError(f"Match {mid} is not active; use /recovermatch")
            elif match and match.status in ("completed", "abandoned", "cancelled"):
                return prize, injury_news
            try:
                from services.player_stats_service import persist_player_game_stats
                persist_player_game_stats(session, state)
            except Exception:
                logger.exception("cipl stat persistence failed for match %s", mid)
                if state.get("tournament_id"):
                    raise

            # Player-of-the-Match career credit. ``persist_player_game_stats``
            # covers batting/bowling but not the POTM award, so bump it here
            # (parity with the chat/webapp finalize) — otherwise /statscl always
            # reports POTM(s): 0 for Challenge League players.
            try:
                # A /letsplay mismatch flags the state ``stats_disabled`` (anti
                # stat-farming) — skip the POTM career credit too, in step with
                # persist_player_game_stats. Tournament matches never set it.
                if not state.get("stats_disabled") and not cipl_match.odi_approach.is_odi(state):
                    winner_for_potm = None if result["tie"] else result.get("winner")
                    best = _cipl_potm_select(state, winner_for_potm)
                    if best and best.get("player_id"):
                        _record_cipl_potm(session, state, best)
            except Exception:
                logger.exception("cipl POTM career credit failed for match %s", mid)
                if state.get("tournament_id"):
                    raise

            if match:
                match.status = "completed"
                match.completed_at = datetime.utcnow()
                mark_end(match, END_COMPLETED)
                match.inn1_runs = state.get("inn1_runs")
                match.inn1_wickets = state.get("inn1_wickets")
                match.inn2_runs = state.get("total_runs")
                match.inn2_wickets = state.get("total_wickets")
                if not result["tie"]:
                    # innings-2 batting side = state['bat_team_id'] (chaser)
                    chaser_uid = state["bat_team_id"]
                    defender_uid = state["bowl_team_id"]
                    won_by_chaser = result["margin_type"] == "wickets"
                    match.winner_id = chaser_uid if won_by_chaser else defender_uid
                    match.loser_id = defender_uid if won_by_chaser else chaser_uid
                    match.margin_type = result["margin_type"]
                    match.margin_value = result["margin"]

                    # Per-over Win/Loss prize — the user who won/lost the match with
                    # their League team gets coins/gems. Uses the same website-tunable
                    # economy as /wpm, /cm, /vsbot and /playmatch
                    # (config_service.match_*_per_over via award_match_rewards_core).
                    try:
                        from services.match_rewards import award_match_rewards_core
                        overs = state.get("overs") or CIPL_OVERS
                        # A /letsplay mismatch flagged for anti stat-farming
                        # counts for nothing — no coins/gems, no W/L, no streak
                        # (award returns zeros). Tournaments never set the flag.
                        w_coins, w_gems, l_coins, l_gems = award_match_rewards_core(
                            session, match.winner_id, match.loser_id, overs,
                            is_vsbot=False,
                            count_result=not state.get("stats_disabled"), match_id=match.id)
                        prize = {
                            "w_coins": w_coins, "w_gems": w_gems,
                            "l_coins": l_coins, "l_gems": l_gems,
                        }
                    except Exception:
                        logger.exception("cipl prize award failed for match %s", mid)

            # Record the official tournament result (standings + per-player stats).
            # No-op for casual Challenge League matches (no tournament_id in state).
            # A tie reaching here did NOT go to a Super Over, so it is recorded as a tie.
            try:
                if state.get("tournament_id") and not reset_attempt:
                    from services import tournament_service
                    tm = tournament_service.record_tournament_match(
                        session, state, defer_publications=not recovery)
                    if tm is None:
                        # Keep the final score and reservation; retry accounting.
                        raise RuntimeError(f"No tournament result recorded for match {mid}")
                    # Injuries (when the tournament has them on) ride back on the
                    # recorded row. Render here, inside the session — the rows are
                    # detached by the time the chat card is built.
                    report = getattr(tm, "_injury_report", None) if tm else None
                    # News formatting is optional and must not undo the result.
                    try:
                        with session.begin_nested():
                            if report:
                                from services import injury_service
                                injury_news = injury_service.render_report(
                                    session, state["tournament_id"], report)
                            news = tournament_service.schedule_news(session, tm)
                            if news:
                                injury_news = (f"{injury_news}\n\n{news}"
                                               if injury_news else news)
                    except Exception:
                        logger.warning("Tournament result news failed %s", mid, exc_info=True)
                    # What the match did to morale, unity and the fans.
                    try:
                        from services import dressing_room
                        spirit = dressing_room.news(getattr(tm, "_spirit_report", None))
                        if spirit:
                            injury_news = f"{injury_news}\n\n{spirit}" if injury_news else spirit
                    except Exception:
                        logger.warning("Dressing room news failed %s", mid, exc_info=True)
                    # Captain Decision Review teaser (presentation only; built
                    # here inside the session). A no-op when the system is off or
                    # neither side had live human captaincy.
                    try:
                        review_line = _captain_review_card_line(session, tm)
                        if review_line:
                            injury_news = (f"{injury_news}\n\n{review_line}"
                                           if injury_news else review_line)
                    except Exception:
                        logger.debug("captain review card line failed", exc_info=True)
            except Exception:
                logger.exception("tournament match recording failed for %s", mid)
                raise

            # Record the CL Tour series result. A tie reaching here means no Super
            # Over ran (it would have returned earlier), so record None — which
            # resets the slot to pending/replayable rather than leaving it stuck
            # 'playing'. A decided match records the winner.
            try:
                if state.get("cl_tour_match_id"):
                    from services.cl_tour_service import record_cl_match_result
                    winner_for_tour = None if result["tie"] else match.winner_id
                    # Savepoint-isolate: a flush failure here must not poison the
                    # main finalization commit below.
                    with session.begin_nested():
                        record_cl_match_result(
                            session, state["cl_tour_match_id"], winner_for_tour)
            except Exception:
                logger.exception("CL tour result recording failed for %s", mid)

            if match and state.get("t20_championship"):
                from services import t20_championship
                fixture = t20_championship.record_played(
                    session, state, winner_user_id=None if result["tie"] else match.winner_id)
                injury_news = html.escape(t20_championship.result_news(fixture))

            if match and state.get("warmup"):
                from services import warmups
                injury_news = warmups.news(warmups.record(session, state, winner_user_id=None if result["tie"] else match.winner_id))

            # Auction League: the fixture this match was, back into the season.
            try:
                if state.get("auction_league"):
                    from services import auction_league_service as _als
                    with session.begin_nested():
                        _als.record_user_result(
                            session, state,
                            winner_user_id=(None if result["tie"] or not match
                                            else match.winner_id))
            except Exception:
                logger.exception("auction league result recording failed for %s", mid)

            # Ranked ladder and rivalry — one idempotent
            # call that isolates its own failures (see services.post_match).
            if match:
                from services.post_match import process_completed_match
                process_completed_match(
                    session, match, count_result=not state.get("stats_disabled"),
                    state=state)

            # ── Match-end quest tracking ──
            # /letsplay and Challenge League finish here, and until now neither
            # fired a single quest event — so a player could win ten /lp matches
            # and watch "Win 3 matches" sit at 0/3. Fire the same shared tracker
            # the in-chat and Mini App finalizes use. It gates itself: a practice
            # match vs the bot or a Team Overall mismatch is flagged
            # ``stats_disabled`` and comes back out having changed nothing.
            try:
                from services.quest_service import track_user_match_quests
                quest_winner = (None if result["tie"] or not match
                                else match.winner_id)
                for uid in (state.get("inn1_bat_team_id"),
                            state.get("inn1_bowl_team_id")):
                    if not uid:
                        continue
                    qu = session.get(User, uid)
                    track_user_match_quests(
                        session, state, qu,
                        bool(quest_winner) and uid == quest_winner,
                        False, quest_winner, match_id=mid)
            except Exception:
                logger.exception("cipl match-end quest tracking failed for %s", mid)

            # ── Pitch record ──
            # What this surface did, for /pitchstats. Written here because the
            # two things it needs — the balls each innings actually lasted and
            # the over-by-over approach duel — live only in the state, which
            # cleanup_state takes away as soon as this returns. Records nothing
            # for a practice match against the AI captain.
            try:
                from services import pitch_stats
                if match:
                    pitch_stats.record_match(session, match, state, result)
            except Exception:
                logger.exception("pitch stats recording failed for %s", mid)

            if state.get("tournament_id") and not reset_attempt:
                # Commit the immutable final Arena evidence with the official
                # fixture and statistics. Telegram uploads happen afterwards.
                from services.match_webapp_service import save_final_scorecard
                archive_potm = _cipl_calc_potm(
                    state, None if result["tie"] else result.get("winner"))
                archive_result = ("Match Tied" if result["tie"] else
                                  f"{result['winner']} beat {result['loser']} by "
                                  f"{result['margin']} {result['margin_type']}")
                if not save_final_scorecard(session, mid, result_text=archive_result,
                                            potm=archive_potm,
                                            arena_state=copy.deepcopy(state), archive=False):
                    raise RuntimeError(f"Final scorecard missing for match {mid}")
                from services.match_recorder import capture_final
                capture_final(session, mid, state, result, archive_result, archive_potm)
                if not recovery:
                    from services.tournament_match_delivery import enqueue
                    enqueue(session, mid, state["chat_id"], prize, injury_news)
                from models import MatchState
                live_row = session.query(MatchState).filter_by(match_id=mid).first()
                if live_row:
                    live_row.next_action = A_COMPLETED
                    live_row.version = (live_row.version or 0) + 1
            session.commit()
            if reset_attempt:
                # The original game is now casual; never send it through the
                # fixture-only delivery worker or attempt tournament recovery.
                state.pop("tournament_id", None)
                state.pop("reserved_fixture_id", None)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
        return prize, injury_news

    # Tournament delivery is a durable outbox, committed with the result.
    # No image or Telegram flood wait holds the live match lock.
    finalize_task = None
    if state.get("tournament_id") and not recovery:
        import time as _time
        started = _time.monotonic()
        _rcl_stage(context, mid, "commit official tournament accounting")
        finalize_task = asyncio.create_task(asyncio.to_thread(_finalize_match_db))
        await finalize_task
        logger.info("tournament finalization committed match=%s elapsed_ms=%.0f",
                    mid, (_time.monotonic() - started) * 1000)
        if state.get("tournament_id"):
            from services import live_match_centre as centre
            try:
                await centre.stop(context, mid)
            except Exception:
                logger.debug("Final live centre stop failed %s", mid, exc_info=True)
            cleanup_state(context, mid)
            release_match_lock(mid)
            return
        # A detached attempt was committed once above. Reuse its result and
        # continue into ordinary result and scorecard delivery.

    # Render can run in parallel for non-tournament matches and explicit
    # admin recovery. Official tournament publication waits for the commit.
    render_state = copy.deepcopy(state)
    try:
        best = _cipl_potm_select(render_state, None if result["tie"] else result.get("winner"))
        if best:
            render_state["potm_player_id"] = best.get("player_id")
            render_state["potm_roster_id"] = best.get("rid")
    except Exception:
        logger.exception("cipl early summary POTM failed for match %s", mid)
    render_task = asyncio.create_task(asyncio.to_thread(
        _build_cipl_summary_image, render_state, result))
    _rcl_stage(context, mid, "commit result and prepare match summary")
    if finalize_task is None:
        finalize_task = asyncio.create_task(asyncio.to_thread(_finalize_match_db))
    if state.get("tournament_id"):
        try:
            await finalize_task
        except BaseException:
            await asyncio.gather(render_task, return_exceptions=True)
            raise
    channel_summary_image = None
    finalized = False
    try:
        try:
            # Pillow rendering is CPU-bound and synchronous — run it off the event
            # loop so finishing one Challenge League match doesn't freeze every
            # other user's buttons (and other live matches) while the card renders.
            img = await render_task
            for key in ("_summary_payload", "_summary_potm"):
                if key in render_state:
                    state[key] = render_state[key]
            channel_summary_image = img
            # Archived alongside delivery and retried on the way out: one timeout
            # or flood-control answer used to lose this card for good,
            # and with nothing stored /lastscorecard had nothing to bring back.
            # The payload is popped so it doesn't ride along in the saved state.
            from services import scorecard_delivery as _sd
            # The Spectate / View Match button rides on the scorecard image too,
            # so anyone can open this exact match in the Mini App.
            summary_payload = state.pop("_summary_payload", None)
            if not state.get("summary_delivered"):
                sent_summary = await _sd.send_summary_card(
                    context.bot, state["chat_id"], mid, img,
                    payload=summary_payload, cache_file_id=False,
                    caption=_summary_caption(state, result_line),
                    reply_markup=InlineKeyboardMarkup(miniapp_row)
                    if miniapp_row else None)
                state["summary_delivered"] = sent_summary is not None
            if not img:
                logger.warning("cipl match summary image came back empty for match %s", mid)
        except Exception:
            logger.exception("cipl match summary image failed for match %s", mid)

    finally:
        # Even an unexpected presentation failure must join accounting and
        # consume the renderer before this handler releases its live state.
        try:
            prize_info, injury_news = await finalize_task
            finalized = True
        except Exception:
            logger.exception("cipl match finalization failed for match %s", mid)
        finally:
            await asyncio.gather(render_task, return_exceptions=True)

    if not finalized:
        # The played innings can be recovered until its result commits.
        state["prompt_delivered"] = False
        _schedule_cipl_recovery(context, mid)
        return False

    # Add rewards/news after finalization to the result already visible in chat. A failed
    # initial send gets another chance here without preventing finalization.
    if not result_sent or prize_info or injury_news:
        text = _completion_text(state, result, result_line, prize_info, injury_news)
        updated = False
        if result_msg_id:
            try:
                await context.bot.edit_message_text(
                    chat_id=state["chat_id"], message_id=result_msg_id, text=text,
                    parse_mode="HTML", reply_markup=result_markup)
                updated = True
            except Exception:
                logger.exception("cipl result update failed for match %s", mid)
        if not updated:
            try:
                await context.bot.send_message(
                    state["chat_id"], text, parse_mode="HTML",
                    reply_markup=result_markup)
            except Exception:
                logger.exception("cipl result message failed for match %s", mid)

    # Save the durable final scorecard off-loop, retaining the main loop for
    # its best-effort text archive upload.
    archive_loop = asyncio.get_running_loop()
    try:
        if result["tie"]:
            result_text = "Match Tied"
        else:
            result_text = (f"{result['winner']} beat {result['loser']} by "
                           f"{result['margin']} {result['margin_type']}")
        # POTM for the archived MatchNo<id>.txt. Computed here rather than
        # reusing the renderer's private copy. Selection is a cheap pure read
        # of the finished state and agrees with the delivered summary.
        try:
            archive_potm = _cipl_calc_potm(
                state, None if result["tie"] else result.get("winner"))
        except Exception:
            logger.exception("cipl archive POTM failed for match %s", mid)
            archive_potm = None
        from services.match_webapp_service import save_final_scorecard
        def snapshot():
            sc_session = get_session()
            try:
                if state.get("tournament_id"):
                    from services.match_webapp_service import load_final_scorecard, _archive_text_scorecard
                    card = load_final_scorecard(sc_session, mid)
                    if not card:
                        raise RuntimeError(f"No committed scorecard for match {mid}")
                    if not recovery:
                        _archive_text_scorecard(mid, card["innings"], result_text,
                                                potm=archive_potm, archive_loop=archive_loop,
                                                state=state)
                else:
                    save_final_scorecard(sc_session, mid, result_text=result_text,
                                         potm=archive_potm, archive_loop=archive_loop)
                    sc_session.commit()
            except Exception:
                sc_session.rollback()
                raise
            finally:
                sc_session.close()
        await asyncio.to_thread(snapshot)
    except Exception:
        logger.exception("cipl final scorecard snapshot failed for match %s", mid)

    # The admin-configured win celebration, if one is set up.
    if not result["tie"]:
        try:
            key, fields = milestones.match_won_event(
                state,
                result_line=f"{result['winner']} beat {result['loser']}",
                winner_name=result["winner"],
                margin=f"{result['margin']} {result['margin_type']}")
            fields["opponent"] = result["loser"]
            _fire_milestones_async(context, state["chat_id"], [(key, fields)])
        except Exception:
            logger.exception("cipl match_won milestone failed for match %s", mid)

    # Ranked / rivalry card, then the highlights reel — both
    # best-effort and read from what the finalize above already stored.
    try:
        from services.post_match import announce as _announce_post_match
        await _announce_post_match(context.bot, state["chat_id"], mid)
    except Exception:
        logger.exception("cipl post-match card failed for match %s", mid)
    await _send_highlights(context, state, result)

    # The post-match analysis file. Everything above answers "who won"; this
    # answers "why" — phase splits, the worm, both momentum tracks, the live win
    # probability, and the over-by-over record of the approach duel, which
    # nothing else keeps. Sent last so a failure here costs only the file.
    #
    # It has to be built while the live state is still up (cleanup_state below
    # takes it away), but the render itself is pure string work, so the state
    # read stays on the loop and only the rendering goes to a thread.
    try:
        if not recovery:
            await _send_match_analysis(context, mid, state, result, miniapp_row)
    except Exception:
        logger.exception("cipl match analysis failed for match %s", mid)

    # Collectible artwork is optional and follows the scorecard and analysis.
    if state.get("summary_delivered"):
        try:
            from services import scorecard_delivery as _sd
            from services.s7 import award as _s7_award
            award = state.get("_summary_potm") or {}
            if not await _s7_award.after_match(
                    context.bot, state["chat_id"], state, result,
                    _cipl_potm_select(state, None if result["tie"] else result.get("winner"))):
                await _sd.send_potm_card(
                    context.bot, state["chat_id"], player_id=state.get("potm_player_id"),
                    name=award.get("name"), team=award.get("team"))
        except Exception:
            logger.exception("cipl POTM card failed for match %s", mid)

    # Cosmetic Telegram cleanup follows every result/recap artifact.
    await _delete_prev_over(context, state)

    # Freeze the same pinned centre as a final report after official accounting.
    # Preserve the existing unpin-at-finish policy.
    from services import live_match_centre as centre
    if centre.eligible(state):
        final_label = ("Match tied" if result["tie"] else
                       f"{result['winner']} won by {result['margin']} {result['margin_type']}")
        await centre.finish(context, state, final_label)
        centre.refresh_rivals(context, state["tournament_id"], mid)
    pinned = state.get("pinned_msg_id")
    if pinned:
        try:
            await context.bot.unpin_chat_message(state["chat_id"], pinned)
        except Exception:
            pass

    await _ss(context, mid, state, next_action=A_COMPLETED, force=True)
    cleanup_state(context, mid)
    release_match_lock(mid)

    # Record updates scan linked seasons; channel delivery can also wait on
    # Telegram. Keep both after all match-chat messages and
    # cleanup so they cannot hold back the result, cards, recap or match lock.
    from services import league_records
    await league_records.announce(context, state, final=True)

    from services.tournament_channels import publish_match
    await publish_match(context, state, result, photo=channel_summary_image)


async def _send_highlights(context, state, result):
    """Post the match highlights reel (services.highlights). Best-effort."""
    try:
        from services import highlights
        highlights.mark_winning_hit(state, result or {})
        teams = None
        if state.get("inn1_team") or state.get("bowl_team_name"):
            teams = (f"{state.get('bowl_team_name') or ''} vs "
                     f"{state.get('bat_team_name') or ''}")
        text = highlights.render_reel(state, title_teams=teams)
        if text:
            blocks = highlights.reel_blocks(state, title_teams=teams)
            sent = await R.send_rich_message(context.bot, state["chat_id"], blocks, text)
            from services.tournament_director_delivery import schedule_review
            moments, _ = highlights.build_reel(state, size=12)
            schedule_review(context, state, sent, moments, text, blocks)
    except Exception:
        logger.exception("cipl highlights reel failed for match %s",
                         state.get("match_id"))


# Strong references to the in-flight storage-channel uploads (see below).
_ARCHIVE_TASKS = set()


async def _send_match_analysis(context, mid, state, result, keyboard_rows=None):
    """Render the match analysis report and send it into the match chat.

    Shared by the main finish (:func:`_complete_match`) and the Super Over one,
    so a match decided in a Super Over is not the single case that silently gets
    no file. Best-effort throughout: every failure is logged and swallowed, and
    a missing section is dropped rather than faked, because a match that has
    already been paid out must never be held up by its own paperwork.
    """
    from services.match_analysis import analysis_filename, build_match_analysis_html
    from services.match_coaching import send_post_match_coaching

    await send_post_match_coaching(context.bot, state["chat_id"], state)

    filename = analysis_filename(mid)
    result = result or {}
    try:
        potm = _cipl_calc_potm(state, None if result.get("tie") else result.get("winner"))
    except Exception:
        logger.exception("cipl analysis POTM failed for match %s", mid)
        potm = None

    def _render():
        """Build the scorecard and render the page, both off the event loop.

        ``build_scorecard`` reads the match state, which can miss the process
        cache and fall through to a blocking MatchState query — so it belongs in
        the worker thread with the rendering rather than in front of it. It has
        no running-loop dependency of its own (unlike ``save_final_scorecard``,
        which schedules the text archive and must stay on the loop).
        """
        try:
            from services.match_webapp_service import build_scorecard
            scorecard = build_scorecard(mid, None)
        except Exception:
            logger.exception("cipl analysis scorecard build failed for match %s", mid)
            scorecard = None
        return build_match_analysis_html(state, result, scorecard, potm)

    html = await asyncio.to_thread(_render)
    if not html:
        logger.warning("cipl match analysis came back empty for match %s", mid)
        return

    # File it in the storage channel next to MatchNo<id>.txt as well, so the
    # analysis survives the chat it was posted in.
    try:
        from services import tg_storage_service
        if tg_storage_service.is_configured():
            task = asyncio.get_running_loop().create_task(
                tg_storage_service.upload_text_async(
                    html, filename,
                    caption=f"📊 Match analysis · Match {mid}"))
            # The loop keeps only a weak reference to a task, so a fire-and-forget
            # upload can be collected mid-flight. upload_text_async swallows its
            # own errors, which would make that look like nothing happened at all.
            _ARCHIVE_TASKS.add(task)
            task.add_done_callback(_ARCHIVE_TASKS.discard)
    except Exception:
        logger.exception("cipl analysis archive failed for match %s", mid)

    doc = BytesIO(html.encode("utf-8"))
    doc.name = filename
    await context.bot.send_document(
        state["chat_id"], document=doc, filename=filename,
        caption=("📊 <b>Full Match Analysis</b>\n"
                 "<blockquote expandable>Phase-by-phase splits, the worm, "
                 "momentum &amp; pressure, win probability, partnerships and the "
                 "over-by-over approach duel. Open it in your browser."
                 "</blockquote>"),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(keyboard_rows) if keyboard_rows else None)


def _summary_rows(bat_stats, bat_xi, bowl_stats, bowl_xi, bpu=6, *, identify_players=False):
    """Top batters/bowlers for one innings, in the match-summary card format."""
    bats = []
    for p in bat_xi or []:
        st = bat_stats.get(str(p["roster_id"]), {})
        if st.get("balls", 0) > 0 or st.get("out") or st.get("batted"):
            bats.append({"name": p["name"], "runs": st.get("runs", 0),
                         "balls": st.get("balls", 0), "out": st.get("out", False),
                         "impact": impact_player.is_impact(p)})
            if identify_players:
                bats[-1]["roster_id"] = p["roster_id"]
    bats.sort(key=lambda b: b["runs"], reverse=True)
    bowls = []
    for p in bowl_xi or []:
        st = bowl_stats.get(str(p["roster_id"]), {})
        balls = st.get("balls", 0)
        if balls > 0:
            # The Hundred shows bowler workload in balls; T20 in overs.balls.
            overs = f"{balls}b" if bpu != 6 else f"{balls // 6}.{balls % 6}"
            bowls.append({"name": p["name"], "wickets": st.get("wickets", 0),
                          "runs": st.get("runs", 0), "overs": overs,
                          "impact": impact_player.is_impact(p)})
            if identify_players:
                bowls[-1]["roster_id"] = p["roster_id"]
    bowls.sort(key=lambda b: b["wickets"], reverse=True)
    return bats[:4], bowls[:4]


def _cipl_potm_select(state, winner_name=None, *, event=False, winner_team_id=None):
    """Pick the Player of the Match for a finished /cipl match, by impact points.

    Mirrors handlers/match.py:_calc_potm but reads CIPL state, whose batting/
    bowling stats are keyed by ``str(roster_id)``. Returns the winning player's
    data dict (``{"rid", "name", "team", "bat", "bowl", ...}``) or ``None`` when
    no one batted or bowled.

    Batting impact: runs + 4s + 2·6s + strike-rate & milestone bonuses.
    Bowling impact: 25·wickets + economy·overs + milestone bonuses.

    POTM rule: every winning-team player gets a flat +15 impact bonus, then the
    award goes to the highest adjusted-impact player overall — except when the
    top two are within 50 points, in which case a winning-team player among them
    is preferred. ``winner_name`` of ``None`` (or a non-team value such as
    "Match Tied") falls back to the plain overall highest impact.
    """
    if not event and state.get("official_event") and state.get("innings") == 2:
        event = True
        result = cipl_match.compute_result(state)
        if not result["tie"]:
            winner_team_id = state["bat_team_id"] if result["margin_type"] == "wickets" else state["bowl_team_id"]
    if winner_name and winner_name not in (
            state.get("bat_team_name"), state.get("inn1_team"),
            state.get("inn1_bat_team"), state.get("bowl_team_name")):
        # A tie / unknown winner sentinel — treat as no winner.
        winner_name = None
    def _bat_impact(bs):
        if not bs or bs.get("balls", 0) == 0:
            return 0
        runs = bs.get("runs", 0)
        balls = bs.get("balls", 1)
        impact = runs + bs.get("fours", 0) + bs.get("sixes", 0) * 2
        sr = (runs / balls) * 100 if balls else 0
        if sr >= 150:
            impact += 10
        elif sr >= 130:
            impact += 5
        if runs >= 100:
            impact += 30
        elif runs >= 50:
            impact += 15
        return impact

    def _bowl_impact(bws):
        if not bws or bws.get("balls", 0) == 0:
            return 0
        balls = bws.get("balls", 1)
        overs = balls / 6
        econ = (bws.get("runs", 0) / balls) * 6 if balls else 0
        impact = bws.get("wickets", 0) * 25 + (8 - econ) * overs * 2
        if bws.get("wickets", 0) >= 5:
            impact += 30
        elif bws.get("wickets", 0) >= 3:
            impact += 15
        return max(0, impact)

    # After the match, innings == 2: the side now batting (bat_team_name) chased,
    # and it is the side that BOWLED in innings 1. Read the archived first-innings
    # team names directly so each player is attributed to the correct side.
    inn1_bat_team = (state.get("inn1_bat_team") or state.get("inn1_team")
                     or state.get("bowl_team_name", ""))
    inn1_bowl_team = state.get("inn1_bowl_team") or state.get("bat_team_name", "")
    inn2_bat_team = state.get("bat_team_name", "")
    inn2_bowl_team = state.get("bowl_team_name", "")

    players = {}  # roster_id -> {name, team, bat, bowl, bat_impact, bowl_impact}

    def _add(xi, stats, *, team, side, is_bat):
        for p in xi or []:
            rid = p["roster_id"]
            st = (stats or {}).get(str(rid), {})
            key = (side, rid) if event else rid
            entry = players.setdefault(
                key, {"rid": rid, "player_id": p.get("player_id"),
                      "name": p.get("name", "Player"), "team": team,
                      "bat": {}, "bowl": {}, "bat_impact": 0, "bowl_impact": 0})
            if event:
                entry["team_id"] = side
            if is_bat:
                entry["bat"] = st
                entry["bat_impact"] += _bat_impact(st)
                entry["team"] = team  # batting team is the player's own side
            else:
                entry["bowl"] = st
                entry["bowl_impact"] += _bowl_impact(st)

    _add(state.get("inn1_bat_xi"), state.get("inn1_bat_stats"),
         team=inn1_bat_team, side=state.get("inn1_bat_team_id"), is_bat=True)
    _add(state.get("inn1_bowl_xi"), state.get("inn1_bowl_stats"),
         team=inn1_bowl_team, side=state.get("inn1_bowl_team_id"), is_bat=False)
    _add(state.get("bat_xi"), state.get("bat_stats"),
         team=inn2_bat_team, side=state.get("bat_team_id"), is_bat=True)
    _add(state.get("bowl_xi"), state.get("bowl_stats"),
         team=inn2_bowl_team, side=state.get("bowl_team_id"), is_bat=False)
    if event:
        players = {key: p for key, p in players.items() if
                   any(st.get(field) for st in (p["bat"], p["bowl"])
                       for field in ("balls", "runs", "out", "wickets"))}

    # ── POTM scoring & selection ──────────────────────────────────────
    #  • Every player on the WINNING team gets a flat +15 impact bonus.
    #  • POTM is the highest adjusted-impact player overall.
    #  • Tie-break: if the top two are within 50 points of each other, prefer
    #    the one from the winning team.
    WINNING_TEAM_BONUS = 15

    def winning_side(data):
        return data["team_id"] == winner_team_id if event else winner_name and data.get("team") == winner_name

    for data in players.values():
        base = data["bat_impact"] + data["bowl_impact"]
        if winning_side(data):
            base += WINNING_TEAM_BONUS
        data["impact"] = base

    if not players:
        return None

    ranked = sorted(players.values(), key=lambda d: d["impact"], reverse=True)
    if event:
        ranked.sort(key=lambda p: (-p["impact"], p["name"].casefold(), p["team_id"], p["rid"]))
    best = ranked[0]
    if (winner_team_id if event else winner_name) and len(ranked) >= 2:
        second = ranked[1]
        if (best["impact"] - second["impact"]) <= 50:
            # Within 50 points — prefer a winning-team player from the top two.
            winners_in_top2 = [d for d in (best, second)
                               if winning_side(d)]
            if winners_in_top2:
                best = max(winners_in_top2, key=lambda d: d["impact"])
    return best


def _cipl_calc_potm(state, winner_name=None):
    """POTM name/stats/team for the summary card. See ``_cipl_potm_select``.

    Returns ``(name, stats_string, team)`` — all "" / None-safe.
    """
    best = _cipl_potm_select(state, winner_name)
    if not best:
        return None, "", ""
    parts = []
    bs, bws = best["bat"], best["bowl"]
    if bs.get("balls", 0) > 0:
        parts.append(f"{bs.get('runs', 0)}({bs.get('balls', 0)})")
    if bws.get("balls", 0) > 0:
        ov = bws["balls"] // 6
        rem = bws["balls"] % 6
        ovr = f"{ov}.{rem}" if rem else str(ov)
        parts.append(f"{bws.get('wickets', 0)}/{bws.get('runs', 0)} ({ovr})")
    return best["name"], " | ".join(parts), best["team"]


def _record_cipl_potm(session, state, best):
    """Bump the POTM winner's career PlayerGameStats.potm for a /cipl match.

    Finds the POTM player's owning side from the innings XI lists (the same
    team_id → user_id mapping ``persist_player_game_stats`` uses), then keys the
    award by the master ``player_id`` so /statscl's cross-league aggregate sees it.
    """
    from models import PlayerGameStats
    rid = best.get("rid")
    pid = best.get("player_id")
    if rid is None or not pid:
        return
    from services.player_stats_service import existing_player_ids
    if int(pid) not in existing_player_ids(session, [pid]):
        logger.warning("Career POTM deferred: match=%s missing player_id=%s", state.get("match_id"), pid)
        return
    owner_uid = None
    for xi, owner in (
        (state.get("inn1_bat_xi"), state.get("inn1_bat_team_id")),
        (state.get("inn1_bowl_xi"), state.get("inn1_bowl_team_id")),
        (state.get("bat_xi"), state.get("bat_team_id")),
        (state.get("bowl_xi"), state.get("bowl_team_id")),
    ):
        if owner and any(p.get("roster_id") == rid for p in (xi or [])):
            owner_uid = owner
            break
    if not owner_uid:
        return
    row = (session.query(PlayerGameStats)
           .filter(PlayerGameStats.user_id == owner_uid,
                   PlayerGameStats.player_id == pid).first())
    if row:
        row.potm = (row.potm or 0) + 1
    else:
        session.add(PlayerGameStats(user_id=owner_uid, player_id=pid, potm=1))
    # Hand the result to the quest tracker, which fires 'career_potm' when the
    # winner is somebody's own Career Player (parity with the Mini App finalize).
    state["potm_player_id"] = pid
    state["potm_owner_user_id"] = owner_uid


def _summary_caption(state, result_line):
    """Caption under the Match Summary card.

    The result, the venue, and — for a practice match — which captaincy style
    the bot was playing, so the player can see it really does change match to
    match. Never raises: a caption is not worth losing the card over.
    """
    lines = [f"🏆 <b>Match Summary</b> — {result_line}"]
    try:
        stadium = state.get("stadium")
        if stadium:
            # Match the start card's wording: a 100-ball match is not "20 overs".
            _overs = state.get("overs", CIPL_OVERS)
            overs_label = ("The Hundred (100 balls)"
                           if state.get("ball_format") == "The100"
                           else f"{_overs} overs · ODI rules"
                           if state.get("ball_format") == "ODI"
                           else f"{_overs} overs")
            lines.append(f"🏟️ {html.escape(str(stadium))} • {overs_label}")
        if _is_bot_match(state):
            from services.bot_captain import persona_label
            lines.append(f"🤖 Bot captain: <b>{html.escape(persona_label(state))}</b>"
                         + ("" if state.get("official_event") else " • <i>unranked practice</i>"))
    except Exception:
        logger.exception("cipl summary caption build failed for match %s",
                         state.get("match_id"))
    return "\n".join(lines)


def _cipl_team_user_id(state, team_name):
    """The ``users.id`` behind a side in a /cipl match, or ``None``.

    Matched on the clean team name rather than on which innings it batted in:
    at the end of a chase ``bat_team_name`` is the second innings and
    ``bowl_team_name`` the first, but a state read mid-innings is the other way
    round, and guessing wrong would brand each side with the other's crest.
    """
    wanted = str(team_name or "").strip().lower()
    if not wanted:
        return None
    for name_key, id_key in (("bat_team_name", "bat_team_id"),
                             ("bowl_team_name", "bowl_team_id")):
        if str(state.get(name_key) or "").strip().lower() == wanted:
            return state.get(id_key)
    return None


def _cipl_challenge_team_id(state, user_id):
    """The ``ChallengeTeam`` id a user is playing in a tournament match.

    ``tournament_team_by_user`` is written at draft time and survives a round
    trip through the state store's JSON, which turns its integer keys into
    strings — so both spellings are tried. A casual league match has no
    tournament mapping but still carries ``challenge_team_by_user`` (pinned at
    toss from the team each side selected), so its franchise is resolved by its
    immutable id rather than by a name that may repeat across leagues.
    """
    if user_id is None:
        return None
    for key in ("tournament_team_by_user", "challenge_team_by_user"):
        mapping = state.get(key) or {}
        if not isinstance(mapping, dict):
            continue
        found = mapping.get(user_id) or mapping.get(str(user_id))
        if found:
            return found
    return None


def _build_cipl_summary_image(state, result):
    """Render the shared post-match summary card from the finished /cipl state.

    Builds the card's values as a stored payload first and draws it through
    ``scorecard_delivery.render_card`` — the same renderer ``/lastscorecard``
    uses — so the card posted live and the one replayed later are the same
    card. The payload is left on ``state["_summary_payload"]`` for the send path
    to archive; crests, colours, the POTM portrait and the admin text settings
    are resolved live at render time from the ids it carries.
    """
    try:
        from services import scorecard_delivery
    except Exception:
        logger.exception("match summary card unavailable for cipl")
        return None
    payload = cipl_summary_payload(state, result)
    state["_summary_payload"] = payload
    # The initial card must never wait for remote artwork restoration. Local
    # and database assets still render; /lastscorecard can restore missing art.
    from services.tg_storage_service import local_assets_only
    with local_assets_only():
        if payload.get("tournament_id") or payload.get("broadcast_tournament_id"):
            return scorecard_delivery.render_card(scorecard_delivery.CARD_SUMMARY, payload,
                                                  capture_broadcast=True)
        return scorecard_delivery.render_card(scorecard_delivery.CARD_SUMMARY, payload)


def cipl_summary_payload(state, result):
    """Build the scorecard graphic data from the two finished CIPL innings."""
    _bpu = cipl_match.balls_per_unit(state)
    identify = bool(state.get("tournament_id") or state.get("broadcast_event"))
    inn1_bats, inn1_bowls = _summary_rows(
        state.get("inn1_bat_stats", {}), state.get("inn1_bat_xi", []),
        state.get("inn1_bowl_stats", {}), state.get("inn1_bowl_xi", []),
        bpu=_bpu, identify_players=identify)
    inn2_bats, inn2_bowls = _summary_rows(
        state.get("bat_stats", {}), state.get("bat_xi", []),
        state.get("bowl_stats", {}), state.get("bowl_xi", []),
        bpu=_bpu, identify_players=identify)

    if result["tie"]:
        winner_name, margin_text = "Match Tied", "Match Tied"
    else:
        winner_name = result["winner"]
        # A caller with no run/wicket margin to quote (e.g. a Super Over decided
        # on boundary countback) passes the finished phrase itself, so the card
        # never has to render something like "won by 0 sixes".
        margin_text = (result.get("margin_text")
                       or f"won by {result['margin']} {result['margin_type']}")

    inn1_team = state.get("inn1_bat_team", state.get("bowl_team_name", "Team 1"))
    inn2_team = state.get("bat_team_name", "Team 2")

    # Player of the Match — populates the card's POTM footer (without this it
    # renders a blank "—"). Defensive: never let a POTM error drop the card.
    try:
        potm_name, potm_stats, potm_team = _cipl_calc_potm(
            state, None if result["tie"] else winner_name)
    except Exception:
        logger.exception("cipl POTM calculation failed for match %s", state.get("match_id"))
        potm_name, potm_stats, potm_team = None, None, None

    # This is the only place the award is worked out, and the send path needs
    # the same name and side for the player card that follows the summary.
    state["_summary_potm"] = {"name": potm_name, "team": potm_team}

    is_hundred = cipl_match.is_hundred(state)
    if is_hundred:
        inn1_overs_val = re.match(r"(\d+)", str(state.get("inn1_overs", "0")))
        inn1_overs_val = int(inn1_overs_val.group(1)) if inn1_overs_val else 0
        inn2_overs_val = cipl_match.balls_bowled(state)
        overs_total_val = cipl_match.total_balls(state)
    else:
        inn1_overs_val = state.get("inn1_overs", "0.0")
        inn2_overs_val = cipl_match.format_overs(state)
        overs_total_val = state.get("overs", 0)

    # Mark the AI captain's side on the card itself. In a league bot match the
    # bot fields a real franchise, so without this "RCB won by 8 wickets" reads
    # exactly like a result against a human. Applied only here, at render time —
    # POTM and the result logic above still key off the plain team name.
    inn1_label = with_bot_tag(state, inn1_team)
    inn2_label = with_bot_tag(state, inn2_team)

    # Crests, team colours and the POTM portrait are not drawn from here: the
    # payload carries who each side is — the *clean* team names and owning user
    # ids, never the labels above with their " (Bot)" suffix, which match
    # nothing — plus the franchise and competition ids, so a CIPL side wears
    # its franchise's crest rather than whatever its manager set with
    # /setteamlogo. ``render_card`` resolves the visuals from these.
    crests = state.get("event_crests") or {}
    inn1_uid = inn2_uid = None
    if not state.get("official_event"):
        try:
            inn1_uid = _cipl_team_user_id(state, inn1_team)
            inn2_uid = _cipl_team_user_id(state, inn2_team)
        except Exception:
            logger.exception("cipl summary team lookup failed — drawing plain")

    payload = {
        "inn1_team": inn1_label,
        "inn1_runs": state.get("inn1_runs", 0),
        "inn1_wickets": state.get("inn1_wickets", 0),
        "inn1_overs": inn1_overs_val,
        "inn2_team": inn2_label,
        "inn2_runs": state.get("total_runs", 0),
        "inn2_wickets": state.get("total_wickets", 0),
        "inn2_overs": inn2_overs_val,
        "winner_name": with_bot_tag(state, winner_name),
        "win_margin_text": margin_text,
        "overs_total": overs_total_val,
        "is_hundred": is_hundred,
        "stadium": state.get("stadium"),
        "potm_name": potm_name,
        "pitch_type": state.get("pitch_type"),
        "over_by_over": None if is_hundred else {
            "inn1": [list(state.get("inn1_over_runs") or []), list(state.get("inn1_over_wkts") or [])],
            "inn2": [list(state.get("over_runs") or []), list(state.get("over_wkts") or [])]},
        "potm_stats": potm_stats,
        "potm_team": with_bot_tag(state, potm_team),
        "top_per_team": {
            "inn1": {"team": inn1_label, "batters": inn1_bats, "bowlers": inn1_bowls},
            "inn2": {"team": inn2_label, "batters": inn2_bats, "bowlers": inn2_bowls},
        },
        "match_no": _display_match_id(state),
        "match_label": _warmup_label(state),
        # Identity: read by render_card's branding lookup, never drawn.
        "inn1_brand_team": inn1_team,
        "inn2_brand_team": inn2_team,
        "potm_player_id": state.get("potm_player_id"),
        "inn1_user_id": inn1_uid,
        "inn2_user_id": inn2_uid,
        "league_key": state.get("league_key"),
        "tournament_id": state.get("tournament_id"),
        "season_number": state.get("tournament_season_number"),
        "inn1_challenge_team_id": _cipl_challenge_team_id(state, inn1_uid),
        "inn2_challenge_team_id": _cipl_challenge_team_id(state, inn2_uid),
        # A Live Event side's crest: the published revision's own URL, since it
        # has neither a ChallengeTeam row nor a manager to resolve one from.
        "inn1_logo_url": crests.get(inn1_team),
        "inn2_logo_url": crests.get(inn2_team),
    }
    # ISPL: the three things a street match produces that the innings tables
    # have no column for — the nines, the 50-50 swing and the tape-ball overs —
    # go in the card's chip strip. Empty for every other format, so no other
    # card grows a strip it did not have.
    street_chips = ispl_rules.street_summary_chips(state)
    if street_chips:
        payload["conditions"] = street_chips
    street = ispl_rules.street_summary(state)
    if street:
        payload["street"] = street      # draws the ISPL card instead
    payload.update(state.get("broadcast_event") or {})
    if payload["tournament_id"] or payload.get("broadcast_tournament_id"):
        payload.update(state.get("broadcast_captains") or {})
        payload["fixture_id"] = payload.get("fixture_id") or state.get("reserved_fixture_id")
        payload["broadcast_match_id"] = state.get("match_id")
        payload["potm_roster_id"] = state.get("potm_roster_id")
    return payload


def _innings_scorecard(state, innings_label=""):
    """Compact scorecard for the innings currently in ``state``."""
    ov_suffix = "" if state.get("ball_format") == "The100" else " ov"
    lines = [f"<b>{html.escape(str(state['bat_team_name']))}</b> — {cipl_match.format_score(state)} "
             f"({cipl_match.format_overs(state)}{ov_suffix}){'  · ' + innings_label if innings_label else ''}"]
    bs = state["bat_stats"]
    batted = [p for p in state["bat_xi"]
              if bs.get(str(p["roster_id"]), {}).get("balls", 0) > 0
              or bs.get(str(p["roster_id"]), {}).get("out")
              or bs.get(str(p["roster_id"]), {}).get("batted")]
    for p in batted[:7]:
        lines.append(f"  {_bat_line(p, bs)}")
    # Top bowlers
    bowl = state["bowl_stats"]
    ranked = sorted(
        [p for p in state["bowl_xi"] if bowl.get(str(p["roster_id"]), {}).get("balls", 0) > 0],
        key=lambda p: bowl[str(p["roster_id"])].get("wickets", 0), reverse=True)
    if ranked:
        lines.append("🎳 " + " | ".join(
            f"{html.escape(str(p['name']))} {cipl_match._bowler_figures(bowl[str(p['roster_id'])])}"
            for p in ranked[:3]))
    return "\n".join(lines)
