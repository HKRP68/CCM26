"""Test cricket in chat: the over-by-over loop, and the shell every Test shares.

Modelled on ``handlers.threetc_play``: ``services.mtest_match`` holds the match,
and the innings in progress is an ordinary Challenge League view, so the bowler
and approach pickers and the over card come straight from ``cipl_play``. What is
new is what only a Test asks: declare, follow-on, play for the draw, new ball.

A five-day Classic Test asks its questions a spell at a time, in
``handlers.fiveday_play``. Everything else is common and lives here: launch,
turn clock, ``/rcl``, ``/declare``, ``/endmatch`` and settlement. :func:`_loop`
says which module is asking. Both have the same four names: ``STEPS`` (the
prompt for each ``next_action``), ``ACTIONS`` (the buttons), ``WAITING`` (what a
captain is being asked to do) and ``EITHER`` (buttons for either captain).

Buttons are ``mtx_<action>_<match id>_<value>``. The irreversible ones need a
second tap. A captain who is away is reminded, then loses; the clock's start is
saved in the state, so ``heartbeat`` can pick it up again after a restart.
"""

import asyncio
import html
import logging
import re
import sys
import time
from datetime import datetime

from telegram import InlineKeyboardButton, Update
from telegram.ext import ContextTypes

from database import get_session
from handlers import cipl_play as cp
from models import Match, User
from services import (cipl_match as cm, cipl_picks, fiveday_match as T, match_controls, mtest_forecast,
                      mtest_match as M, mtest_rules as R, mtest_scorecard, post_match,
                      rich_message, scorecard_delivery)
from services import mtest_form as F
from engine.approach_modifiers import BATTING_APPROACHES
from services.match_outcome import (
    END_COMPLETED, END_ENDED_BY_USER, TYPE_MTEST, mark_end,
)
from services.match_state_store import (
    A_COMPLETED, A_PICK_BAT_APPROACH, A_PICK_BOWL_APPROACH, A_PICK_CIPL_BOWLER,
    cleanup_state, get_match_lock,
)

logger = logging.getLogger(__name__)

LIVE_STATUSES = ("playing", "active", "in_progress")

REMIND_AFTER = 180
FORFEIT_AFTER = 600
#: The least a captain gets once a restarted bot picks the clock up again.
RESTART_GRACE = 180
CONFIRM_WINDOW = 20
HELP_LINE = ("/declare · close your innings   /rcl · bring back the buttons\n"
             "/pause · save it for later   /continue · pick it up again")
#: Seconds until a question that never reached the chat is asked again.
ASK_AGAIN = (3, 10, 30, 60)
#: A result that did not save is tried again, waiting twice as long each time.
RETRY_AFTER = 60
MAX_RETRIES = 6


def is_mtest_state(state):
    return bool(state) and state.get("mode") == M.MODE


def _loop(state):
    """The module that asks this match's questions."""
    if T.is_state(state):
        from handlers import fiveday_play
        return fiveday_play
    return sys.modules[__name__]


def side_for_user(state, tg_id):
    return next((i for i, t in enumerate(state.get("teams") or [])
                 if t.get("user_tg") == tg_id), None)


def _button(mid, action):
    return lambda label, value: InlineKeyboardButton(
        label, callback_data=f"mtx_{action}_{mid}_{value}")


def _mention(state, idx):
    tg = state["teams"][idx]["user_tg"]
    name = (state.get("user_names") or {}).get(str(tg)) or "Player"
    return f'<a href="tg://user?id={tg}">@{html.escape(str(name).lstrip("@"))}</a>'


# ════════════════════════════════════════════════════════════════════
# What a Test adds to a card
# ════════════════════════════════════════════════════════════════════

def scoreboard(state):
    """One line a team: ``🏏 ALP  34 & 18/2``."""
    lines = []
    for idx, team in enumerate(state["teams"]):
        parts = [mtest_scorecard.score_text(i) for i in M.innings_played(state) if i["bat"] == idx]
        view = state.get("view")
        if view and M.batting_idx(state) == idx:
            parts.append(f"{view['total_runs']}/{view['total_wickets']} "
                         f"({cm.format_overs(view)}) ⏳")
        lines.append(f"{team['emoji']} <b>{html.escape(team['code'])}</b>  "
                     + (" &amp; ".join(parts) or "yet to bat"))
    return "\n".join(lines)


def forecast_line(state):
    """``ALP 46% · Draw 21% · BET 33%``, or an empty string."""
    odds = mtest_forecast.forecast(state)
    if not odds:
        return ""
    bat = M.batting_idx(state)
    pct = {bat: odds["bat"], 1 - bat: odds["bowl"]}
    codes = [state["teams"][i]["code"] for i in (0, 1)]
    return f"📈 {codes[0]} {pct[0]}% · Draw {odds['draw']}% · {codes[1]} {pct[1]}%"


def finish_line(state):
    """A second line under the result, for formats with a story to tell there."""
    return ""


def conditions_line(state):
    view = state["view"]
    used = M.match_overs_bowled(state)
    day = min(R.DAYS, R.days_done(state["fmt"], used) + 1)
    return (f"📅 Day {day} · over {used + 1} of {R.match_overs(state['fmt'])} · "
            f"{R.BALL_LABELS[R.ball_state(view)]} · {R.pitch_label(R.wear(view))} pitch")


def form_lines(view, *, bowler=None):
    """The meters: both batters' confidence, then the bowler's rhythm and stamina."""
    lines = []
    for idx in dict.fromkeys((view["striker_idx"], view["non_striker_idx"])):
        p = view["batting_order"][idx]
        rid = p["roster_id"]
        value = F.confidence(view, rid)
        lines.append(f"🏏 {p['name']} {F.bar(value)} {value:.0f}{F.moved(view, 'confidence', rid)}"
                     f" · {F.confidence_label(value)}"
                     + (" · 😓 tiring" if R.batter_tiredness(view, rid) > 0 else ""))
    if bowler:
        rid = bowler["roster_id"]
        value, left = F.rhythm(view, rid), F.stamina(view, rid)
        lines.append(f"🎳 {bowler['name']} {F.bar(value)} {value:.0f} · {F.rhythm_label(value)}"
                     f" · 🔋 {left:.0f}% {F.stamina_label(left)}")
    return lines


def _extra_prompt(state, *, picking=False):
    """``picking``: the bowler is still to be chosen, and the buttons show stamina."""
    view = state["view"]
    lines = [conditions_line(state), M.situation(state),
             *form_lines(view, bowler=None if picking else view.get("current_bowler")),
             forecast_line(state)]
    return [[line] for line in lines if line]


def _bowler_tag(view):
    def tag(p):
        value = F.rhythm(view, p["roster_id"])
        mood = " 🔥" if value >= 65 else " ❄️" if value < 35 else ""
        return f" · 🔋{F.stamina(view, p['roster_id']):.0f}%{mood}"
    return tag


def _sync_view(state):
    """Give the borrowed card the names and the Test's own standing."""
    view = state["view"]
    view["user_names"] = dict(state.get("user_names") or {})
    view["innings_label"] = f"{M.innings_label(state)} · {state['teams'][M.batting_idx(state)]['code']}"
    idx = M.bowling_idx(state)
    other = [mtest_scorecard.score_text(i) for i in state["archive"] if i["bat"] == idx]
    view["mtest"]["opponent"] = " & ".join(other) or "yet to bat"
    return view


def view_row(state):
    """The "📊 View Match" button that opens this Test's scorecard in the Mini App,
    as rows. Empty when the bot has no Mini App."""
    return cp._miniapp_row({k: state.get(k) for k in ("match_id", "chat_id", "is_private")}) or []


# ════════════════════════════════════════════════════════════════════
# Launch
# ════════════════════════════════════════════════════════════════════

async def begin(context, match_id, fmt, teams, chat_id, *, pitch_type, stadium=None,
                conditions=None, user_names=None, meta=None, rng_seed=None):
    """Start a Test on an already saved Match row. ``teams[0]`` bats first.

    ``conditions``: the Pitch Report the captains saw before the toss, if any.
    """
    ground = dict(pitch_type=pitch_type, stadium=stadium, is_private=chat_id > 0,
                  rng_seed=rng_seed)
    if T.D.is_fiveday(fmt):
        state = T.build_state(match_id, fmt, teams, chat_id, **ground,
                              **T.opening_day(conditions))
    else:
        state = M.build_state(match_id, fmt, teams, chat_id, conditions=conditions, **ground)
    state["user_names"] = dict(user_names or {})
    state.update(meta or {})
    _open_innings(state)
    # Held across the announcement and first picker, so nothing can act on a
    # match that has no buttons yet.
    async with get_match_lock(match_id):
        try:
            await cp._ss(context, match_id, state, next_action=A_PICK_CIPL_BOWLER,
                         initial=True)
        except Exception:
            await asyncio.to_thread(_abandon_unstarted, match_id)
            raise
        await _loop(state).announce(context, state)
        await _restore(context, match_id, state)
    return state


def _open_innings(state):
    return (T if T.is_state(state) else M).start_innings(state)


def _abandon_unstarted(mid):
    """Free both captains when the opening save failed."""
    session = get_session()
    try:
        match = session.get(Match, mid)
        if match is not None:
            match.status = "abandoned"
            match.completed_at = datetime.utcnow()
            session.commit()
    except Exception:
        session.rollback()
        logger.exception("mtest: could not release unstarted match %s", mid)
    finally:
        session.close()


async def announce(context, state):
    f, fmt = R.spec(state["fmt"]), state["fmt"]
    a, b = state["teams"]
    lines = [f"🏏 <b>{'GRAND FINAL · ' if state.get('mtc_final') else ''}"
             f"{f['label'].upper()} · LIVE</b>", "",
             f"{a['emoji']} <b>{html.escape(a['name'])}</b> v "
             f"{b['emoji']} <b>{html.escape(b['name'])}</b>",
             f"Two innings each · {f['overs']} overs, {f['wickets']} wickets an innings",
             f"🌱 {html.escape(str(state['pitch_type']))} pitch"
             + (f" · 🏟️ {html.escape(str(state['stadium']))}" if state.get("stadium") else "")]
    if state.get("league_name"):
        lines.append(f"🏆 {html.escape(str(state['league_name']))}")
    if state.get("unranked_reason"):
        lines.append(f"Unranked · {html.escape(state['unranked_reason'])}")
    lines += ["", f"{_mention(state, 0)} bats first.", "",
              f"• The last innings gets every one of the {R.match_overs(fmt)} overs still left.",
              f"• Lead by {f['follow_on']} after the first innings and you may enforce the follow-on.",
              "• Confidence, rhythm and stamina 🔋 move with every ball. Rest your quicks.",
              "• Falling short in the last innings loses. To save the match, tap "
              "<b>Play for the draw</b> in time and survive.",
              "", HELP_LINE]
    await _say(context, state, "\n".join(lines), view_row(state))


async def _say(context, state, text, rows=None, under=None, blocks=None):
    """``under``: a message to answer, so a tap on this one jumps to it. ``blocks``:
    the same message as a rich one."""
    from telegram import InlineKeyboardMarkup
    options = dict(reply_to_message_id=under, allow_sending_without_reply=True,
                   reply_markup=InlineKeyboardMarkup(rows) if rows else None)
    try:
        if blocks:
            return await rich_message.send_rich_message(
                context.bot, state["chat_id"], blocks, text, **options)
        return await context.bot.send_message(
            state["chat_id"], text, parse_mode="HTML", disable_web_page_preview=True, **options)
    except Exception:
        logger.exception("mtest: could not post to chat %s", state.get("chat_id"))
        return None


# ════════════════════════════════════════════════════════════════════
# Prompts
# ════════════════════════════════════════════════════════════════════

async def _prompt_bowler(context, mid, state, first=True):
    """``first``: nothing has been bowled since the last prompt was cleared."""
    view = _sync_view(state)
    if not first:
        try:
            await cp._delete_prev_over(context, view, retain_commentary=True)
        except Exception:
            logger.debug("mtest: could not tidy the previous over", exc_info=True)
    text, rows, blocks = cp.bowler_prompt(view, _button(mid, "bowler"),
                                          extra_prompt=_extra_prompt(state, picking=True),
                                          tag_for=_bowler_tag(view))
    if M.can_take_new_ball(state):
        rows = rows + [[_button(mid, "newball")("🔴 Take the new ball", 0)]]
    return await _deliver(context, mid, state, text, rows, blocks, A_PICK_CIPL_BOWLER)


async def _prompt_bowl_approach(context, mid, state):
    text, rows, blocks = cp.approach_prompt(
        _sync_view(state), False, _button(mid, "bowlapp"), extra_prompt=_extra_prompt(state))
    return await _deliver(context, mid, state, text, rows, blocks, A_PICK_BOWL_APPROACH)


async def _prompt_bat_approach(context, mid, state):
    view = _sync_view(state)
    text, rows, blocks = cp.approach_prompt(
        view, True, _button(mid, "batapp"), extra_prompt=_extra_prompt(state))
    if view["mtest"]["draw"]:
        rows = [row for row, (key, _, _) in zip(rows, BATTING_APPROACHES)
                if key in R.DRAW_APPROACHES]
    n, over = state["innings_no"], view["current_over"]
    if M.can_declare(state):
        rows = rows + [[_button(mid, "declare")("🏳️ Declare", f"{n}x{over}")]]
    if M.can_play_for_draw(state):
        rows = rows + [[_button(mid, "draw")("🛡️ Play for the draw", f"{n}x{over}")]]
    return await _deliver(context, mid, state, text, rows, blocks, A_PICK_BAT_APPROACH)


def _message_owner(state):
    """Whichever dict tracks this match's messages: its borrowed view, or itself."""
    borrowed = state.get("view") is not None and not T.is_state(state)
    return state["view"] if borrowed else state


async def _deliver(context, mid, state, text, rows, blocks, next_action):
    """Save, show the picker, start the captain's clock."""
    _start_turn(state, next_action)
    await cp._ss(context, mid, state, next_action=next_action)
    target = _message_owner(state)
    # The scorecard goes in "Manage match", as in every other over-by-over match.
    blocks, text = match_controls.attach(state, text, blocks, view_row(state))
    try:
        await cp._edit_action_message(context, target, text, rows, extras=False, blocks=blocks)
        shown = True
        if state.pop("unshown", None):              # their time starts when they can see it
            state["turn_at"], state["reminded"] = time.time(), False
    except Exception:
        logger.exception("mtest: could not show the %s prompt for match %s", next_action, mid)
        shown = False
        state["unshown"] = state.get("unshown", 0) + 1
    # The message id is only known now.
    await cp._ss(context, mid, state, next_action=next_action)
    _arm_clock(context, mid, state)
    return shown


async def _lift_prompt(context, state):
    """Take the prompt down, so the next one shown lands at the bottom of the chat."""
    tracked = _message_owner(state)
    prompt = tracked.get("action_msg_id")
    if not prompt:
        return
    try:
        await context.bot.delete_message(state["chat_id"], prompt)
    except Exception:                               # too old to delete: it is edited instead
        logger.debug("mtest: could not take down a prompt", exc_info=True)
        return
    tracked["action_msg_id"] = None
    tracked["over_msg_ids"] = [m for m in tracked.get("over_msg_ids") or [] if m != prompt]


async def put_away(context, mid, state):
    """Clear a paused match out of the chat: its clock, its buttons, its notices."""
    _cancel_clock(context, mid)
    context.bot_data.pop(f"mtx_confirm_{mid}", None)
    tracked = _message_owner(state)
    stale = [tracked.get("action_msg_id"), *(tracked.get("over_msg_ids") or [])]
    for message_id in dict.fromkeys(m for m in stale if m):
        try:
            await context.bot.delete_message(state["chat_id"], message_id)
        except Exception:
            logger.debug("mtest: could not tidy a paused match", exc_info=True)


async def reopen(context, mid, state, headline="▶️ <b>Match resumed</b>"):
    """Say where a match stands and ask its question again. Call with the lock held."""
    state.pop("turn", None)                         # nobody is late for a match just back
    await _lift_prompt(context, state)
    await _say(context, state, "\n".join([
        f"{headline} · {R.spec(state['fmt'])['label']} #{mid}", "", scoreboard(state),
        html.escape(M.situation(state)), "",
        "<i>Need a break? /pause saves it again.</i>"]), view_row(state))
    return await _restore(context, mid, state)


async def _break(context, mid, state):
    """Between innings: the scoreboard and the button that starts the next one."""
    n, idx = state["innings_no"], M.batting_idx(state)
    team, f = state["teams"][idx], R.spec(state["fmt"])
    last = state["archive"][-1]
    end = "declared" if last["declared"] else "all out" if last["all_out"] else "innings closed"
    lines = [f"🛑 <b>End of innings {n - 1} of 4</b> · {end}", "", scoreboard(state), "",
             html.escape(M.situation(state))]
    if n == R.INNINGS:
        lines.append(f"⏳ {M.innings_overs(state)} overs left in the match. Win, or call the "
                     f"draw with at least {f['draw_from']} overs to go.")
    elif state["follow_on"] and n == 3:
        lines.append("Follow-on enforced.")
    lines += ["", f"{_mention(state, idx)} to start the innings."]
    return await _deliver(context, mid, state, "\n".join(lines), [[_button(mid, "next")(
        f"▶️ {team['code']} · {M.innings_label(state)}", n)]], None, M.A_BREAK)


def _attack_line(state, idx):
    """How tired the bowlers are who would have to go straight back out."""
    legs = (state.get("form") or [{}, {}])[idx].get("stamina") or {}
    names = {str(p["roster_id"]): p["name"] for p in state["teams"][idx]["xi"]}
    used = sorted((v, names[rid]) for rid, v in legs.items() if rid in names)
    return "🔋 Your attack: " + ", ".join(
        f"{html.escape(name)} {value:.0f}%" for value, name in used[:4]) if used else ""


async def _follow_on(context, mid, state):
    leader = M.actor_idx(state)
    trail = state["teams"][1 - leader]
    lines = ["🛑 <b>Follow-on available</b>", "", scoreboard(state), "",
             f"{_mention(state, leader)}, you lead by <b>{M.lead(state, leader)}</b>.",
             f"Enforce it and {html.escape(trail['name'])} bat again now, or bat again yourself.",
             _attack_line(state, leader)]
    return await _deliver(context, mid, state, "\n".join(lines), [
        [_button(mid, "follow")("⚔️ Enforce follow-on", 1)],
        [_button(mid, "follow")("🏏 Bat again", 0)]], None, M.A_FOLLOW_ON)


STEPS = {A_PICK_CIPL_BOWLER: _prompt_bowler, A_PICK_BOWL_APPROACH: _prompt_bowl_approach,
         A_PICK_BAT_APPROACH: _prompt_bat_approach, M.A_BREAK: _break,
         M.A_FOLLOW_ON: _follow_on}
WAITING = {A_PICK_CIPL_BOWLER: "pick a bowler", A_PICK_BOWL_APPROACH: "set the bowling plan",
           A_PICK_BAT_APPROACH: "set the batting plan", M.A_BREAK: "start the innings",
           M.A_FOLLOW_ON: "decide on the follow-on"}


async def _restore(context, mid, state):
    """Show whatever the match is waiting for."""
    step = _loop(state).STEPS.get(state["next_action"])
    return await step(context, mid, state) if step else False


# ════════════════════════════════════════════════════════════════════
# Turn clock
# ════════════════════════════════════════════════════════════════════

def _start_turn(state, next_action):
    state["next_action"] = next_action
    turn = [state["innings_no"], next_action, M.match_overs_bowled(state)]
    if state.get("turn") != turn:          # a re-shown prompt keeps its old clock
        state["turn"], state["turn_at"] = turn, time.time()
        state["reminded"] = False


def _clock_name(mid):
    return f"mtx_clock_{mid}"


def _cancel_clock(context, mid):
    jobs = getattr(context, "job_queue", None)
    for job in (jobs.get_jobs_by_name(_clock_name(mid)) if jobs else ()):
        job.schedule_removal()


def _arm_clock(context, mid, state, least=1.0):
    jobs = getattr(context, "job_queue", None)
    if not jobs:
        return
    _cancel_clock(context, mid)
    if M.is_completed(state):
        return
    due = state["turn_at"] + (FORFEIT_AFTER if state.get("reminded") else REMIND_AFTER)
    if state.get("unshown"):
        due = time.time() + ASK_AGAIN[min(state["unshown"], len(ASK_AGAIN)) - 1]
    jobs.run_once(_on_clock, max(least, due - time.time()), name=_clock_name(mid),
                  data={"match_id": mid, "turn": list(state["turn"])})


async def _on_clock(context):
    await _tick(context, context.job.data["match_id"], context.job.data["turn"])


async def _tick(context, mid, turn):
    async with get_match_lock(mid):
        state = await cp._gs(context, mid)
        if (not is_mtest_state(state) or M.is_completed(state)
                or list(state.get("turn") or ()) != list(turn)
                or await _settled_elsewhere(context, mid)):
            return
        idle, late = time.time() - state["turn_at"], M.actor_idx(state)
        if state.get("unshown") and idle < FORFEIT_AFTER:
            await _restore(context, mid, state)
            return
        if state.get("reminded") and idle >= FORFEIT_AFTER:
            await _forfeit(context, mid, state, late,
                           f"⌛ {_mention(state, late)} ran out of time.", by_clock=True)
            return
        if not state.get("reminded") and idle >= REMIND_AFTER:
            # A bot that was down can't hold the gap against the captain.
            state["turn_at"] = max(state["turn_at"], time.time() - (FORFEIT_AFTER - RESTART_GRACE))
            state["reminded"] = True
            minutes = max(1, round((state["turn_at"] + FORFEIT_AFTER - time.time()) / 60))
            tracked = _message_owner(state)
            sent = await _say(context, state, f"⏰ {_mention(state, late)}, it's your turn. "
                              f"The match is forfeited in {minutes} minutes. "
                              "/rcl brings the buttons back.", under=tracked.get("action_msg_id"))
            if sent is not None:                    # cleared away once they have played
                tracked.setdefault("over_msg_ids", []).append(sent.message_id)
            await cp._ss(context, mid, state, next_action=state["next_action"])
        _arm_clock(context, mid, state)


async def heartbeat(context, mid, state):
    """Re-arm a clock lost to a restart. Called by ``match_heartbeat``."""
    jobs = getattr(context, "job_queue", None)
    if not jobs or not state.get("turn") or jobs.get_jobs_by_name(_clock_name(mid)):
        return
    async with get_match_lock(mid):
        state = await cp._gs(context, mid)
        if not is_mtest_state(state) or M.is_completed(state):
            return
        floor = time.time() - (FORFEIT_AFTER - RESTART_GRACE)
        if state["turn_at"] < floor:
            state["turn_at"] = floor
            await cp._ss(context, mid, state, next_action=state["next_action"])
        _arm_clock(context, mid, state)


# ════════════════════════════════════════════════════════════════════
# Buttons
# ════════════════════════════════════════════════════════════════════

_PICKS = {"bowler": cipl_picks.PICK_BOWLER, "bowlapp": cipl_picks.PICK_BOWL_APPROACH,
          "batapp": cipl_picks.PICK_BAT_APPROACH}


async def callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Every ``mtx_`` button."""
    query = update.callback_query
    try:
        _, action, mid, value = query.data.split("_", 3)
        mid = int(mid)
    except ValueError:
        await query.answer("That button is not valid.", show_alert=True)
        return
    async with get_match_lock(mid):
        state = await cp._gs(context, mid)
        if (not is_mtest_state(state) or M.is_completed(state)
                or await _settled_elsewhere(context, mid)):
            await query.answer("This Test is over.", show_alert=True)
            return
        side = side_for_user(state, query.from_user.id)
        if side is None:
            await query.answer("Only the two captains can use these buttons.", show_alert=True)
            return
        loop = _loop(state)
        handler = loop.ACTIONS.get(action)
        if handler is None:
            await query.answer("That button is not valid.", show_alert=True)
            return
        if action not in loop.EITHER and side != M.actor_idx(state):
            await query.answer(f"{state['teams'][M.actor_idx(state)]['name']} to play. "
                               "Wait for your turn.", show_alert=True)
            return
        await handler(query, context, mid, state, side, value)


def _confirmed(context, query, mid, action):
    """True on the second tap of an irreversible button."""
    key, now = f"mtx_confirm_{mid}", time.time()
    asked = context.bot_data.get(key)
    if asked and asked[:3] == (query.from_user.id, action, query.data) and now - asked[3] <= CONFIRM_WINDOW:
        context.bot_data.pop(key, None)
        return True
    context.bot_data[key] = (query.from_user.id, action, query.data, now)
    return False


async def _on_pick(query, context, mid, state, side, value):
    kind, view = _PICKS[query.data.split("_")[1]], state["view"]
    try:
        if view is None:
            raise ValueError("The innings hasn't started yet.")
        chosen = cipl_picks.validate(view, state["next_action"], kind, int(value))
        if (kind == cipl_picks.PICK_BAT_APPROACH and view["mtest"]["draw"]
                and chosen not in R.DRAW_APPROACHES):
            raise ValueError("Playing for the draw: choose Defensive or Rotate Strike.")
    except ValueError as exc:
        await query.answer(str(exc), show_alert=True)
        return
    cipl_picks.apply(view, kind, chosen)
    await query.answer("✅")
    if kind == cipl_picks.PICK_BOWLER:
        await _prompt_bowl_approach(context, mid, state)
    elif kind == cipl_picks.PICK_BOWL_APPROACH:
        await _prompt_bat_approach(context, mid, state)
    else:
        await _run_over(context, mid, state)


async def _on_next(query, context, mid, state, side, value):
    if state["next_action"] != M.A_BREAK or value != str(state["innings_no"]):
        await query.answer("That innings has already started.", show_alert=True)
        return
    await query.answer("Play!")
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception:
        logger.debug("mtest: could not clear the break buttons", exc_info=True)
    state.pop("action_msg_id", None)
    state.pop("over_msg_ids", None)
    _open_innings(state)
    await _restore(context, mid, state)


async def _on_follow(query, context, mid, state, side, value):
    if state["next_action"] != M.A_FOLLOW_ON:
        await query.answer("That decision has been made.", show_alert=True)
        return
    M.choose_follow_on(state, value == "1")
    await query.answer("Follow-on enforced." if value == "1" else "You bat again.")
    await _restore(context, mid, state)


async def _on_new_ball(query, context, mid, state, side, value):
    if not M.can_take_new_ball(state):
        await query.answer("The new ball isn't due.", show_alert=True)
        return
    M.take_new_ball(state)
    await query.answer("New ball taken.")
    await _prompt_bowler(context, mid, state)


def _stamp(state):
    """Which moment of the match a button belongs to."""
    view = state["view"]
    return f"{state['innings_no']}x{view['current_over'] if view else 0}"


def _stale(state, value):
    return state["view"] is None or value != _stamp(state)


async def _on_declare(query, context, mid, state, side, value):
    if _stale(state, value) or not M.can_declare(state):
        await query.answer("You can't declare now.", show_alert=True)
        return
    view = state["view"]
    if not _confirmed(context, query, mid, "declare"):
        await query.answer(f"Declare at {view['total_runs']}/{view['total_wickets']}? "
                           "Tap Declare again to confirm.", show_alert=True)
        return
    await query.answer("Declared.")
    await _loop(state).declare(context, mid, state)


async def declare(context, mid, state):
    view, team = state["view"], state["teams"][M.batting_idx(state)]
    M.declare(state)
    state.pop("action_msg_id", None)
    await _say(context, state, f"🏳️ <b>{html.escape(team['name'])} declare at "
               f"{view['total_runs']}/{view['total_wickets']}</b>")
    await _innings_over(context, mid, state, view)


async def _on_draw(query, context, mid, state, side, value):
    if _stale(state, value) or not M.can_play_for_draw(state):
        await query.answer("It's too late to play for the draw.", show_alert=True)
        return
    left = R.overs_left(state["view"])
    if not _confirmed(context, query, mid, "draw"):
        await query.answer(f"Give up the chase and survive {left} overs? You can't win from "
                           "here. Tap again to confirm.", show_alert=True)
        return
    M.play_for_draw(state)
    await query.answer("Shutters down.")
    team = state["teams"][M.batting_idx(state)]
    await _say(context, state, f"🛡️ <b>{html.escape(team['name'])} are playing for the draw.</b> "
               f"The close catchers come in. {left} overs to survive.")
    await _prompt_bat_approach(context, mid, state)


async def _on_concede(query, context, mid, state, side, value):
    if value != str(query.from_user.id):
        await query.answer("Use /endmatch to concede your own match.", show_alert=True)
        return
    await query.answer("Match conceded.")
    if await _forfeit(context, mid, state, side, f"🏳️ {_mention(state, side)} conceded the match."):
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            logger.debug("mtest: could not clear the concede button", exc_info=True)


#: Buttons that mean the same in every Test.
SHARED = {"next": _on_next, "follow": _on_follow, "declare": _on_declare, "concede": _on_concede}
ACTIONS = {**SHARED, "bowler": _on_pick, "bowlapp": _on_pick, "batapp": _on_pick,
           "newball": _on_new_ball, "draw": _on_draw}
#: Buttons that don't wait for a turn.
EITHER = frozenset(("concede",))


# ════════════════════════════════════════════════════════════════════
# The over
# ════════════════════════════════════════════════════════════════════

async def _run_over(context, mid, state):
    view = state["view"]
    stumps = len(state["days"])
    try:
        summary = await asyncio.to_thread(
            M.play_over, state, view["current_bowler"], view["batting_approach"],
            view["bowling_approach"])
    except Exception:
        logger.exception("mtest: over failed for match %s", mid)
        # The over may have been half applied in memory: go back to the save.
        context.bot_data.pop(cp._mem_key(mid), None)
        await _say(context, state, "⚠️ That over could not be bowled. Use /rcl to try again.")
        return
    # Saved before any message: a failed send must never replay the over.
    done = M.is_completed(state)
    await cp._ss(context, mid, state, next_action=state["next_action"], force=done)
    await _post_over(context, state, view, summary, state["days"][stumps:])
    if state["view"] is None:
        await _innings_over(context, mid, state, view)
    else:
        await _prompt_bowler(context, mid, state, first=False)


# A Test has no Impact Player, so the borrowed card's reminder is dropped.
_IMPACT = "🔄 <i>Impact Player"


async def _post_over(context, state, view, summary, stumps):
    try:
        text = "\n".join(l for l in cp.completed_over_card(view, summary).split("\n")
                         if not l.startswith(_IMPACT))
        extra = [scoreboard(state)]
        if state["view"] is not None:
            extra += [html.escape(l) for l in (M.situation(state), forecast_line(state)) if l]
        for day in stumps:
            extra.append(f"🌙 <b>Stumps, day {day['day']}</b> · {html.escape(day['code'])} "
                         f"{day['runs']}/{day['wickets']} · {html.escape(day['situation'])}")
        text = re.sub(r"\n{3,}", "\n\n", text) + "\n\n" + "\n".join(extra)
        await cp._post_tracked(context, view, text, legacy=True, keyboard=view_row(state))
    except Exception:
        logger.exception("mtest: could not post the over card for match %s", state["match_id"])


async def _innings_over(context, mid, state, view=None):
    """Scorecards for the innings just closed, then a decision, break or result.

    ``view``: whose tracked messages to clear away first, if any.
    """
    done = M.is_completed(state)
    await cp._ss(context, mid, state, next_action=state["next_action"], force=done)
    if view is not None:
        try:
            await cp._delete_prev_over(context, view)
        except Exception:
            logger.debug("mtest: could not tidy the innings", exc_info=True)
    if done:
        await _finish(context, mid, state)
        return
    try:
        await scorecard_delivery.record_and_send(
            context.bot, state["chat_id"], mid,
            mtest_scorecard.innings_cards(state, state["archive"][-1]))
    except Exception:
        logger.exception("mtest: innings cards failed for match %s", mid)
    await _restore(context, mid, state)


# ════════════════════════════════════════════════════════════════════
# Result
# ════════════════════════════════════════════════════════════════════

async def _finish(context, mid, state, attempt=0):
    """Settle once, then show the last innings, the result and the poster."""
    _cancel_clock(context, mid)
    settled = await asyncio.to_thread(_write_result, mid, state)
    if settled is None:
        if not attempt:                     # later tries stay quiet in the chat
            await _say(context, state, f"{result_card(state)}\n\n⚠️ The result could not be "
                       "saved just now. I'll keep trying, or use "
                       f"<code>/rcl {mid}</code>.")
        if getattr(context, "job_queue", None) and attempt < MAX_RETRIES:
            context.job_queue.run_once(_retry_finish, RETRY_AFTER * 2 ** attempt,
                                       name=_clock_name(mid),
                                       data={"match_id": mid, "attempt": attempt + 1})
        return
    try:
        if settled:
            innings, poster = settled["cards"][:-1], settled["cards"][-1:]
            last = [c for c in innings if c["innings"] == len(state["archive"])]
            for card in last if state["result"]["kind"] != "forfeit" else []:
                await _send_card(context, state, card)
            await _say(context, state, result_card(state, settled["championship"]),
                       view_row(state))
            for card in poster:
                await _send_card(context, state, card)
    finally:
        _clear(context, mid)


async def _retry_finish(context):
    mid = context.job.data["match_id"]
    async with get_match_lock(mid):
        state = await cp._gs(context, mid)
        if is_mtest_state(state) and M.is_completed(state):
            await _finish(context, mid, state, context.job.data["attempt"])


async def _send_card(context, state, card):
    card = dict(card, match_id=state["match_id"])       # so /lsc knows it arrived
    try:
        if not await scorecard_delivery.deliver_card(context.bot, state["chat_id"], card):
            await scorecard_delivery.send_text_fallback(context.bot, state["chat_id"], [card])
    except Exception:
        logger.exception("mtest: card delivery failed for match %s", state["match_id"])


def _clear(context, mid):
    _cancel_clock(context, mid)
    context.bot_data.pop(f"mtx_confirm_{mid}", None)
    try:
        cleanup_state(context, mid)
    except Exception:
        logger.exception("mtest: could not clear the state of match %s", mid)


def result_card(state, championship=None):
    """The result message. Pure."""
    result, label = state["result"], R.spec(state["fmt"])["label"]
    lines = [f"🏆 <b>{label} · Result</b>", "", scoreboard(state), "",
             f"<b>{html.escape(result['text'])}</b>"]
    story = _loop(state).finish_line(state)
    if story:
        lines.append(f"<i>{html.escape(story)}</i>")
    champ = championship or {}
    if champ.get("rated"):
        lines.append("")
        for idx in (0, 1):
            p = champ["players"].get(str(state["teams"][idx]["user_id"]))
            if p:
                lines.append(f"{_mention(state, idx)}  +{p['points']} pts · "
                             f"{p['after']} ({p['delta']:+d})")
        lines.append("Test Championship · /mtctable")
    elif champ.get("reason"):
        lines.append(f"\n<i>Unranked · {html.escape(champ['reason'])}</i>")
    for text in champ.get("honours") or []:
        lines.append(f"🏛️ {html.escape(text)}")
    if champ.get("mace"):
        lines.append(f"\n👑 <b>{html.escape(champ['mace'])}</b>")
    coins = champ.get("rewards")
    if coins and any(coins.values()):
        lines.append(f"💰 Winner {coins['w_coins']:,} coins, {coins['w_gems']} gems · "
                     f"Loser {coins['l_coins']:,} coins, {coins['l_gems']} gems")
    lines.append(f"📋 <code>/lsc {state['match_id']}</code>")
    return "\n".join(lines)


def _write_result(mid, state, *, ended_by=None):
    """Settle the match in one transaction.

    Returns the saved cards and championship result, ``{}`` when the row was
    already settled, or ``None`` when nothing was written and it must be retried.
    """
    session = get_session()
    try:
        match = session.get(Match, mid, with_for_update=True)
        if match is None or match.status not in LIVE_STATUSES:
            logger.warning("mtest: match %s was already settled", mid)
            return {}
        result = state["result"]
        users = [t["user_id"] for t in state["teams"]]
        match.status = "completed"
        match.completed_at = datetime.utcnow()
        quitter = (session.query(User.id).filter(User.telegram_id == ended_by).scalar()
                   if ended_by else None)
        forfeit = result["kind"] == "forfeit"
        mark_end(match, END_ENDED_BY_USER if forfeit else END_COMPLETED, by_user_id=quitter)
        totals = [M.total(state, i) for i in (0, 1)]
        wickets = [sum(i["wickets"] for i in state["archive"] if i["bat"] == t) for t in (0, 1)]
        match.inn1_runs, match.inn2_runs = totals
        match.inn1_wickets, match.inn2_wickets = wickets
        match.margin_type = result["kind"]
        match.margin_value = result["margin"]
        if result["winner"] is not None:
            match.winner_id = users[result["winner"]]
            match.loser_id = users[1 - result["winner"]]
        summary = post_match.process_completed_match(session, match, state=state)
        if not summary or not summary.get("mtest"):
            # Roll the finish back with it, so a retry can settle everything.
            raise RuntimeError("Test Championship settlement failed")
        championship = json_safe(summary["mtest"])
        cards = _final_cards(state, championship)
        scorecard_delivery.stage_cards(session, mid, state["chat_id"], cards, keep_existing=True)
        session.commit()
        return {"cards": cards, "championship": championship}
    except Exception:
        session.rollback()
        logger.exception("mtest: could not write the result of match %s", mid)
        return None
    finally:
        session.close()


def _final_cards(state, championship):
    """The cards to keep. One that can't be made must not cost anybody the result."""
    try:
        return mtest_scorecard.final_cards(state, championship)
    except Exception:
        logger.exception("mtest: could not build the cards of match %s", state["match_id"])
        return []


def json_safe(value):
    """The summary as it reads back from the database (string keys)."""
    import json
    return json.loads(json.dumps(value, default=str))


async def _forfeit(context, mid, state, side, why, *, by_clock=False):
    """``side`` loses. The row is written before the state is touched. True once it is."""
    ended = json_safe(state)
    M.forfeit(ended, side)
    settled = await asyncio.to_thread(_write_result, mid, ended,
                                      ended_by=state["teams"][side]["user_tg"])
    if settled is None:
        if not by_clock:
            await _say(context, state, "⚠️ That could not be saved just now. The match is "
                       "unchanged, so please try again in a moment.")
        _arm_clock(context, mid, state, least=RETRY_AFTER)
        return False
    try:
        await _lift_prompt(context, state)          # its buttons are dead now
        await _say(context, state, f"{why}\n\n{result_card(ended, settled.get('championship'))}",
                   view_row(state))
    finally:
        _clear(context, mid)
    return True


def _row_status(mid):
    session = get_session()
    try:
        row = session.query(Match.status).filter(Match.id == mid).first()
        return row[0] if row else None
    finally:
        session.close()


async def _settled_elsewhere(context, mid):
    """The row decides whether a match is over; a stale checkpoint is cleared."""
    if await asyncio.to_thread(_row_status, mid) in LIVE_STATUSES:
        return False
    _clear(context, mid)
    return True


# ════════════════════════════════════════════════════════════════════
# Commands
# ════════════════════════════════════════════════════════════════════

def _find_match(*criteria):
    session = get_session()
    try:
        return (session.query(Match.id)
                .filter(Match.match_type == TYPE_MTEST, Match.status.in_(LIVE_STATUSES), *criteria)
                .order_by(Match.id.desc()).limit(1).scalar())
    finally:
        session.close()


async def match_in_chat(chat_id):
    return await asyncio.to_thread(_find_match, Match.chat_id == chat_id)


async def match_for_user(tg_id):
    def find():
        session = get_session()
        try:
            uid = session.query(User.id).filter(User.telegram_id == tg_id).scalar()
        finally:
            session.close()
        return _find_match((Match.user1_id == uid) | (Match.user2_id == uid)) if uid else None
    return await asyncio.to_thread(find)


async def declare_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``/declare``: the batting captain closes the innings between overs."""
    message, user = update.effective_message, update.effective_user
    mid = await match_in_chat(update.effective_chat.id)
    if mid is None:
        await message.reply_text("No Test is being played here. Start one with /test or /mtest.")
        return
    async with get_match_lock(mid):
        state = await cp._gs(context, mid)
        if (not is_mtest_state(state) or M.is_completed(state)
                or await _settled_elsewhere(context, mid)):
            await message.reply_text("This Test is over.")
            return
        if state["view"] is None or side_for_user(state, user.id) != M.batting_idx(state):
            await message.reply_text("Only the captain who is batting can declare.")
            return
        try:
            await _loop(state).declare(context, mid, state)
        except ValueError as exc:
            await message.reply_text(str(exc))


async def resume(update: Update, context: ContextTypes.DEFAULT_TYPE, mid):
    """``/rcl`` for a Test: bring the current buttons back."""
    message, user = update.effective_message, update.effective_user
    lock = get_match_lock(mid)
    try:
        await asyncio.wait_for(lock.acquire(), timeout=cp.RCL_LOCK_TIMEOUT)
    except asyncio.TimeoutError:
        await message.reply_text("That Test is still finishing a step. Try again shortly.")
        return
    try:
        state = await cp._gs(context, mid)
        if not is_mtest_state(state) or await _settled_elsewhere(context, mid):
            await message.reply_text("That Test is over.")
            return
        if side_for_user(state, user.id) is None:
            await message.reply_text("Only the two captains can resume this Test.")
            return
        wait = cp._rcl_cooldown_left(context, mid)
        if wait:
            await message.reply_text(f"Please wait {wait}s before resuming again.")
            return
        if M.is_completed(state):
            await _finish(context, mid, state)
            return
        await _lift_prompt(context, state)
        if not await _restore(context, mid, state):
            context.bot_data.pop(f"rcl_cd_{mid}", None)
            await message.reply_text(f"Could not bring the buttons back. Try /rcl {mid} again.")
        elif message.chat_id != state["chat_id"]:
            await message.reply_text("Test resumed in the match's own chat.")
    finally:
        lock.release()


async def end_handler(update: Update, context: ContextTypes.DEFAULT_TYPE, mid):
    """``/endmatch`` for a Test: conceding is a loss, so ask first."""
    message, user = update.effective_message, update.effective_user
    state = await cp._gs(context, mid)
    if not is_mtest_state(state) or side_for_user(state, user.id) is None:
        await message.reply_text("Only the two captains can end this Test.")
        return
    from telegram import InlineKeyboardMarkup
    await message.reply_text(
        "🏳️ <b>Concede this Test?</b>\nYou will take a loss. No coins are charged.",
        parse_mode="HTML", reply_markup=InlineKeyboardMarkup(
            [[_button(mid, "concede")("Concede the match", user.id)]]))


async def live_info_for(context, tg_id):
    """``/matchinfo`` text for this captain's Test, or ``None``."""
    mid = await match_for_user(tg_id)
    state = await cp._gs(context, mid) if mid else None
    if not is_mtest_state(state):
        return None
    if M.is_completed(state):
        return f"{result_card(state)}\n\nUse <code>/rcl {mid}</code> to save the result."
    loop = _loop(state)
    waiting = loop.WAITING.get(state["next_action"], "play")
    lines = [f"🏏 <b>{R.spec(state['fmt'])['label']} · #{mid}</b>", scoreboard(state), ""]
    if state["view"] is not None:
        lines += [loop.conditions_line(state), forecast_line(state)]
    lines += [html.escape(M.situation(state)),
              f"{_mention(state, M.actor_idx(state))} to {waiting}",
              f"<code>/rcl {mid}</code> brings the buttons back"]
    return "\n".join(l for l in lines if l)
