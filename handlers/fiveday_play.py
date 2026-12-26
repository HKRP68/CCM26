"""Classic Test cricket in chat: five days, played a spell at a time.

``services.fiveday_match`` plays the cricket and ``handlers.mtest_play`` is the
shell around it (launch, turn clock, ``/rcl``, ``/endmatch``, settlement). This
module asks the two questions of a spell and tells the story of what happened.

The captain in the field ticks two bowlers and taps a plan. The plan is a secret:
the batting captain sees who will bowl, answers with a tempo, and both choices
are shown with the spell. One message walks through all of that and ends up as
the spell's card, which the next spell clears away. What stays in the chat is the
match itself: a card at every Lunch, Tea and Stumps (the last as a picture), and
the scorecards.

``services.fiveday_rich`` draws the cards. Every one is sent as a rich message, with
the same card in ordinary text for a chat that can't show one.

``state["desk"]`` is what a captain has ticked but not yet confirmed, and
``state["story"]`` the highlights since the last break.
"""

import asyncio
import html
import io
import logging

from telegram import InlineKeyboardMarkup

from handlers import cipl_play as cp
from handlers import mtest_play as shell
from services import cipl_match as cm
from services import fiveday_captain as C
from services import fiveday_match as T
from services import fiveday_rich as X
from services import fiveday_rules as D
from services import fiveday_story as story
from services import mtest_match as M
from services import mtest_rules as R
from services import mtest_arena, mtest_scorecard, scorecard_delivery
from services.match_state_store import A_PICK_BAT_APPROACH, A_PICK_CIPL_BOWLER

logger = logging.getLogger(__name__)

#: The most events under the picture at Stumps, which has less room than a card.
CAPTION_EVENTS = 5
#: What is worth telling again at the end of a session.
HIGHLIGHT_FROM = 50


# ════════════════════════════════════════════════════════════════════
# Pieces of a card
# ════════════════════════════════════════════════════════════════════

def clock_line(state):
    clock = state["clock"]
    return f"📅 Day {clock['day']} · {T.session_name(state)}"


def conditions_line(state):
    """For ``/matchinfo``."""
    view = state["view"]
    return (f"{clock_line(state)} · over {view['current_over']} · {X.until_break(state)} · "
            f"{T.ball_label(view)} · {T.pitch_label(state)} pitch")


def situation_line(state):
    """Where the match stands, with the clock when the clock matters."""
    text, more = X.situation(state)
    return " · ".join([text, *more])


def _card(state, build, brief, *args):
    """A card as ``(ordinary text, blocks)``. One that can't be built must not stop
    the match: ``brief`` stands in for it."""
    try:
        blocks = build(state, *args)
        return X.plain(blocks), blocks
    except Exception:
        logger.exception("test: no %s for match %s", build.__name__, state["match_id"])
        return brief, None


# ════════════════════════════════════════════════════════════════════
# Launch
# ════════════════════════════════════════════════════════════════════

async def announce(context, state):
    f = R.spec(state["fmt"])
    a, b = state["teams"]
    lines = [f"🏏 <b>{f['label'].upper()} · LIVE</b>", "",
             f"{a['emoji']} <b>{html.escape(a['name'])}</b> v "
             f"{b['emoji']} <b>{html.escape(b['name'])}</b>",
             f"Five days · {f['per_day']} overs a day · two innings each, 10 wickets",
             f"🌱 {html.escape(str(state['pitch_type']))} pitch"
             + (f" · 🏟️ {html.escape(str(state['stadium']))}" if state.get("stadium") else ""),
             "🌙 Day-night Test, pink ball" if state["night"] else "☀️ Day Test, red ball"]
    if state.get("league_name"):
        lines.append(f"🏆 {html.escape(str(state['league_name']))}")
    if state.get("unranked_reason"):
        lines.append(f"Unranked · {html.escape(state['unranked_reason'])}")
    lines += ["", "🗓️ " + "  ".join(f"D{day} {story.sky_icon(sky)}"
                                    for day, sky in enumerate(state["sky"], 1)), "",
              f"{shell._mention(state, 0)} bats first.", "",
              "• A day is six spells, split by Drinks, Lunch, Tea and Stumps.",
              "• In the field, tick two bowlers and tap a plan. It stays secret until the spell "
              "is bowled.",
              "• At the crease, answer with a tempo: dig in, steady, positive or attack.",
              f"• Lead by {f['follow_on']} after the first innings and you may enforce the "
              "follow-on.",
              "• Out of time is a <b>draw</b>, whoever is ahead. Declare early enough to win.",
              "", shell.HELP_LINE]
    await shell._say(context, state, "\n".join(lines), shell.view_row(state))


def finish_line(state):
    return story.finish_line(state)


# ════════════════════════════════════════════════════════════════════
# The two questions
# ════════════════════════════════════════════════════════════════════

def _desk(state):
    """What has been ticked for the next spell, starting from a suggestion."""
    at, view = shell._stamp(state), state["view"]
    if (state.get("desk") or {}).get("at") != at:
        state["desk"] = {"at": at, "bowlers": C.suggest_bowlers(state), "night": False,
                         "new_ball": T.new_ball_due(view) and not view["ball_kept"]}
    return state["desk"]


def _can_watch(state):
    return (state["clock"]["day"] < D.DAYS and T.last_spell_of_day(state)
            and T.night_watchman(state["view"]) is not None)


def _pairs(buttons):
    return [buttons[i:i + 2] for i in range(0, len(buttons), 2)]


def _choices(mid, state, action, options):
    button = shell._button(mid, action)
    return _pairs([button(f"{o['emoji']} {o['label']}", f"{shell._stamp(state)}x{key}")
                   for key, o in options.items()])


def _draw_row(mid, state):
    offer, at = state.get("offer") or {}, shell._stamp(state)
    if not T.can_shake(state) or offer.get("at") == at:
        return []
    return [[shell._button(mid, "shake")("🤝 Offer a draw", at)]]


async def _ask(context, mid, state, action, build, rows, *args):
    """Put a question to a captain: the card, and the buttons under it."""
    brief = (f"{shell.scoreboard(state)}\n\n{shell._mention(state, M.actor_idx(state))}, "
             f"{WAITING[action]}.")
    text, blocks = _card(state, build, brief, *args)
    return await shell._deliver(context, mid, state, text, rows, blocks, action)


async def _prompt_field(context, mid, state):
    view, desk = state["view"], _desk(state)
    names, at, tick = X.names(view), shell._stamp(state), shell._button(mid, "tick")
    rows = _pairs([tick(f"{'✅' if T._id(p) in desk['bowlers'] else X.kind(p)} {names[T._id(p)]} "
                        f"{cm.display_rating(p, 'bowl_rating')}", f"{at}x{view['bowl_xi'].index(p)}")
                   for p in T.bowling_options(view)])
    if T.new_ball_due(view):
        rows.append([shell._button(mid, "ball")(
            f"{'✅' if desk['new_ball'] else '⬜'} Take the new ball", at)])
    rows += _choices(mid, state, "plan", D.PLANS) + _draw_row(mid, state)
    return await _ask(context, mid, state, A_PICK_CIPL_BOWLER, X.field_card, rows,
                      desk["new_ball"])


async def _prompt_tempo(context, mid, state):
    desk, at = _desk(state), shell._stamp(state)
    rows = _choices(mid, state, "tempo", D.TEMPOS)
    if _can_watch(state):
        rows.append([shell._button(mid, "night")(
            f"{'✅' if desk['night'] else '⬜'} Nightwatchman if a wicket falls", at)])
    if T.can_declare(state):
        rows.append([shell._button(mid, "declare")("🏳️ Declare", at)])
    rows += _draw_row(mid, state)
    return await _ask(context, mid, state, A_PICK_BAT_APPROACH, X.tempo_card, rows)


async def _break(context, mid, state):
    """Between innings."""
    team = state["teams"][M.batting_idx(state)]
    return await _ask(context, mid, state, M.A_BREAK, X.innings_card, [[shell._button(mid, "next")(
        f"▶️ {team['code']} · {M.innings_label(state)}", state["innings_no"])]])


async def _follow_on(context, mid, state):
    follow = shell._button(mid, "follow")
    return await _ask(context, mid, state, M.A_FOLLOW_ON, X.follow_on_card, [
        [follow("⚔️ Enforce follow-on", 1)], [follow("🏏 Bat again", 0)]])


STEPS = {A_PICK_CIPL_BOWLER: _prompt_field, A_PICK_BAT_APPROACH: _prompt_tempo,
         M.A_BREAK: _break, M.A_FOLLOW_ON: _follow_on}
WAITING = {**shell.WAITING, A_PICK_CIPL_BOWLER: "set the field",
           A_PICK_BAT_APPROACH: "choose how to bat"}


# ════════════════════════════════════════════════════════════════════
# Buttons
# ════════════════════════════════════════════════════════════════════

def _fresh(state, value, step):
    """What was tapped, or ``None`` when that button belongs to an earlier spell."""
    stamp, _, pick = value.rpartition("x")
    return pick if state["next_action"] == step and not shell._stale(state, stamp) else None


async def _too_late(query):
    await query.answer("That moment has passed. Use the newest buttons.", show_alert=True)


async def _on_tick(query, context, mid, state, side, value):
    pick = _fresh(state, value, A_PICK_CIPL_BOWLER)
    if pick is None:
        return await _too_late(query)
    view = state["view"]
    rid = next((T._id(p) for p in T.bowling_options(view)
                if str(view["bowl_xi"].index(p)) == pick), None)
    if rid is None:
        return await _too_late(query)
    chosen = _desk(state)["bowlers"]
    if rid in chosen:
        chosen.remove(rid)
    else:
        chosen[:] = [*chosen, rid][-2:]             # a third tick replaces the oldest
    await query.answer()
    await _prompt_field(context, mid, state)


async def _on_ball(query, context, mid, state, side, value):
    if (state["next_action"] != A_PICK_CIPL_BOWLER or shell._stale(state, value)
            or not T.new_ball_due(state["view"])):
        return await _too_late(query)
    desk = _desk(state)
    desk["new_ball"] = not desk["new_ball"]
    await query.answer("New ball it is." if desk["new_ball"] else "Keeping the old one.")
    await _prompt_field(context, mid, state)


async def _on_plan(query, context, mid, state, side, value):
    plan = _fresh(state, value, A_PICK_CIPL_BOWLER)
    if plan not in D.PLANS:
        return await _too_late(query)
    desk, view = _desk(state), state["view"]
    if len(desk["bowlers"]) != 2:
        await query.answer("Tick two bowlers first, one for each end.", show_alert=True)
        return
    if plan == "bouncers" and all(T.is_spin(p) for p in view["bowl_xi"]
                                  if T._id(p) in desk["bowlers"]):
        await query.answer("Bouncers need at least one quick bowler.", show_alert=True)
        return
    T.set_field(state, desk["bowlers"], plan, desk["new_ball"])
    await query.answer(f"🔒 {D.PLANS[plan]['label']}. It stays secret until the spell is bowled.")
    await _prompt_tempo(context, mid, state)


async def _on_night(query, context, mid, state, side, value):
    if (state["next_action"] != A_PICK_BAT_APPROACH or shell._stale(state, value)
            or not _can_watch(state)):
        return await _too_late(query)
    desk = _desk(state)
    desk["night"] = not desk["night"]
    who = X.names(state["view"])[T._id(T.night_watchman(state["view"]))]
    await query.answer(f"{who} will go in if a wicket falls." if desk["night"] else
                       "No nightwatchman.")
    await _prompt_tempo(context, mid, state)


async def _on_tempo(query, context, mid, state, side, value):
    tempo = _fresh(state, value, A_PICK_BAT_APPROACH)
    if tempo not in D.TEMPOS:
        return await _too_late(query)
    await query.answer(f"{D.TEMPOS[tempo]['emoji']} {D.TEMPOS[tempo]['label']}")
    view, night = state["view"], _desk(state)["night"]
    try:
        report = await asyncio.to_thread(T.play_spell, state, tempo, night_watch=night)
    except Exception:
        logger.exception("test: spell failed for match %s", mid)
        # The spell may be half bowled in memory: go back to the save.
        context.bot_data.pop(cp._mem_key(mid), None)
        await shell._say(context, state,
                         "⚠️ That spell could not be bowled. Use /rcl to try again.")
        return
    await _after(context, mid, state, view, report)


# ── settling for a draw ──────────────────────────────────────────────

async def _on_shake(query, context, mid, state, side, value):
    offer = state.get("offer") or {}
    if shell._stale(state, value) or not T.can_shake(state) or offer.get("at") == value:
        return await _too_late(query)
    state["offer"] = {"by": side, "at": value}
    await cp._ss(context, mid, state, next_action=state["next_action"])
    await query.answer("Draw offered.")
    sent = await shell._say(
        context, state, f"🤝 {shell._mention(state, side)} offers a draw. "
        f"{shell._mention(state, 1 - side)}, shake hands?",
        [[shell._button(mid, "accept")("🤝 Shake hands", value),
          shell._button(mid, "refuse")("🏏 Play on", value)]])
    if sent is not None:                            # cleared away with the next spell
        state.setdefault("over_msg_ids", []).append(sent.message_id)


async def _answering(query, state, side, value):
    offer = state.get("offer") or {}
    if (offer.get("at") != value or offer.get("refused") or shell._stale(state, value)
            or not T.can_shake(state)):
        await query.answer("That offer has lapsed.", show_alert=True)
    elif offer["by"] == side:
        await query.answer("The other captain has to answer this one.", show_alert=True)
    else:
        return True
    return False


async def _on_accept(query, context, mid, state, side, value):
    if not await _answering(query, state, side, value):
        return
    if not shell._confirmed(context, query, mid, "accept"):
        await query.answer("Settle for a draw? Tap again to confirm.", show_alert=True)
        return
    await query.answer("Hands shaken.")
    T.shake_hands(state)
    await cp._ss(context, mid, state, next_action=state["next_action"], force=True)
    await shell._say(context, state, "🤝 <b>Hands shaken.</b> The captains settle for a draw.")
    await shell._innings_over(context, mid, state, state)


async def _on_refuse(query, context, mid, state, side, value):
    if not await _answering(query, state, side, value):
        return
    state["offer"]["refused"] = True
    await cp._ss(context, mid, state, next_action=state["next_action"])
    await query.answer("Play on.")
    try:
        await query.edit_message_text(f"🏏 {shell._mention(state, side)} plays on. No draw yet.",
                                      parse_mode="HTML")
    except Exception:
        logger.debug("test: could not close the draw offer", exc_info=True)


ACTIONS = {**shell.SHARED, "tick": _on_tick, "ball": _on_ball, "plan": _on_plan,
           "night": _on_night, "tempo": _on_tempo, "shake": _on_shake, "accept": _on_accept,
           "refuse": _on_refuse}
EITHER = shell.EITHER | {"shake", "accept", "refuse"}


# ════════════════════════════════════════════════════════════════════
# What happened
# ════════════════════════════════════════════════════════════════════

async def declare(context, mid, state):
    """The shell has asked twice, or the captain typed ``/declare``."""
    view = state["view"]
    await _after(context, mid, state, view, T.declare(state))


async def _after(context, mid, state, view, report):
    """A spell or a declaration is in the book: save it, tell it, move on."""
    done = M.is_completed(state)
    state.pop("offer", None)
    told = state.get("story", []) + [e for e in report["events"]
                                     if story.weight(e) >= HIGHLIGHT_FROM]
    state["story"] = [] if report["sessions"] else told
    try:
        mtest_arena.log_spell(state, view, report)
    except Exception:                               # only the Mini App's commentary
        logger.exception("test: could not log the spell of match %s", mid)
    # Saved before anything is told: a card that fails must never replay the spell.
    await cp._ss(context, mid, state, next_action=state["next_action"], force=done)
    spell, breaks = spell_card(state, view, report), break_cards(state, report, told)
    await _show_spell(context, state, *spell, keep=state["view"] is None)
    for text, blocks, board in breaks:
        await _post_break(context, state, text, blocks, board)
    if state["view"] is None:
        await shell._innings_over(context, mid, state)
    else:
        await shell._restore(context, mid, state)


def spell_card(state, view, report):
    code = html.escape(state["teams"][report["bat"]]["code"])
    return _card(state, X.spell_card, f"<b>{code} {view['total_runs']}/{view['total_wickets']}</b>",
                 view, report)


async def _show_spell(context, state, text, blocks, *, keep):
    """Turn the prompt into the spell's card, and clear the last one away."""
    old = [m for m in state.get("over_msg_ids") or [] if m != state.get("action_msg_id")]
    try:
        await cp._edit_action_message(context, state, text, [], extras=False, blocks=blocks)
    except Exception:
        logger.exception("test: could not post the spell of match %s", state["match_id"])
    for message_id in old:
        try:
            await context.bot.delete_message(state["chat_id"], message_id)
        except Exception:
            logger.debug("test: could not delete an old spell card", exc_info=True)
    # An innings ends on its last spell, so that card stays in the chat.
    shown = state.pop("action_msg_id", None)
    state["over_msg_ids"] = [shown] if shown and not keep else []


def _board(state, day, told):
    """What the picture at Stumps is drawn from and its caption, or ``None``."""
    if M.is_completed(state):                       # the match poster follows
        return None
    try:
        return mtest_scorecard.stumps_payload(state, day), stumps_caption(state, day, told)
    except Exception:
        logger.exception("test: no board at Stumps for match %s", state["match_id"])
        return None


async def _post_break(context, state, text, blocks, board):
    """A card that stays. ``board`` is its picture and caption; without one, or if
    it can't be drawn or sent, the words say it all."""
    rows = shell.view_row(state)
    if board:
        payload, caption = board
        try:
            png = await asyncio.to_thread(mtest_scorecard.render_stumps, payload)
            if png and await scorecard_delivery.send_photo_with_retry(
                    context.bot, state["chat_id"], lambda: io.BytesIO(png), caption=caption,
                    **({"reply_markup": InlineKeyboardMarkup(rows)} if rows else {})):
                return
        except Exception:
            logger.exception("test: no picture at Stumps for match %s", state["match_id"])
    await shell._say(context, state, text, rows, blocks=blocks)


def _highlights(events):
    return [html.escape(line) for line in story.highlights(events, X.SESSION_EVENTS)]


def _standing(state):
    """The scores, where the match stands and who is not out."""
    text = state["result"]["text"] if M.is_completed(state) else situation_line(state)
    pair = story.not_out(state["view"]) if state["view"] else ""
    return [shell.scoreboard(state), f"<b>{html.escape(text)}</b>",
            *([f"🏏 {html.escape(pair)}"] if pair else [])]


def break_cards(state, report, told):
    """The permanent cards this report calls for, Lunch, Tea and Stumps, as
    ``(text, blocks, (picture data, caption) or None)``."""
    if M.is_completed(state) and not report["days"]:
        return []                                   # won on the stroke of a break
    cards, closed = [], {d["day"] for d in report["days"]}
    played = [s for s in report["sessions"] if s["day"] not in closed]
    for day in report["days"]:
        cards.append((stumps_card(state, day, told), None, _board(state, day, told)))
        told = []
    if played:
        names = D.NIGHT_SESSIONS if state["night"] else D.DAY_SESSIONS
        last = played[-1]
        name = D.break_name(last["day"], 2 * names.index(last["name"]) + 1, state["night"])
        brief = f"<b>{name.upper()} · DAY {last['day']}</b>\n\n" + "\n".join(_standing(state))
        cards.append((*_card(state, X.session_card, brief, name, played, told), None))
    return cards


def sessions_line(state):
    """``Sessions: ALP 3 · BET 2 · shared 1``"""
    won = [s["winner"] for s in state["sessions"] if not s["washed"]]
    codes = [html.escape(t["code"]) for t in state["teams"]]
    return (f"Sessions: {codes[0]} {won.count(0)} · {codes[1]} {won.count(1)}"
            f" · shared {won.count(None)}")


def _stumps_title(state, day):
    return (f"🌙 <b>STUMPS · DAY {day['day']}</b> · "
            f"{html.escape(story.day_line(state, day['day']))}")


def _tomorrow(state, day):
    return f"🗓️ Day {day['day'] + 1}: {story.sky_line(state['sky'][day['day']])}"


def stumps_caption(state, day, told):
    """What the board at Stumps can't say: how the evening went."""
    return "\n".join([_stumps_title(state, day), html.escape(situation_line(state)),
                      *_highlights(told)[-CAPTION_EVENTS:], _tomorrow(state, day)])


def stumps_card(state, day, told):
    """The same day in words only."""
    lines = [_stumps_title(state, day), "", *_standing(state), ""]
    lines += [f"• {html.escape(story.session_line(state, s))}"
              for s in state["sessions"] if s["day"] == day["day"]]
    lines += _highlights(told)
    bat, bowl = day["stars"]
    stars = ([f"🏏 {html.escape(bat[0])} {bat[2]}"] if bat else []) + (
        [f"🎳 {html.escape(bowl[0])} {bowl[2]}/{bowl[3]}"] if bowl else [])
    lines.append("")
    if stars:
        lines.append("🏅 Best of the day: " + " · ".join(stars))
    lines.append(f"📊 {sessions_line(state)}")
    if day["day"] < D.DAYS and not M.is_completed(state):
        lines.append(_tomorrow(state, day))
    odds = shell.forecast_line(state)
    if odds:
        lines.append(odds)
    return "\n".join(lines)
