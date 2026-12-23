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

``state["desk"]`` is what a captain has ticked but not yet confirmed, and
``state["story"]`` the highlights since the last break.
"""

import asyncio
import html
import io
import logging

from handlers import cipl_play as cp
from handlers import mtest_play as shell
from services import cipl_match as cm
from services import fiveday_captain as C
from services import fiveday_match as T
from services import fiveday_rules as D
from services import fiveday_story as story
from services import mtest_form as F
from services import mtest_match as M
from services import mtest_rules as R
from services import mtest_scorecard, scorecard_delivery
from services.match_state_store import A_PICK_BAT_APPROACH, A_PICK_CIPL_BOWLER
from services.player_name_display import compact_match_player_names

logger = logging.getLogger(__name__)

#: The most events a card lists. The biggest are kept.
SPELL_EVENTS, SESSION_EVENTS, CAPTION_EVENTS = 7, 6, 5
#: What is worth telling again at the end of a session.
HIGHLIGHT_FROM = 50


# ════════════════════════════════════════════════════════════════════
# Pieces of a card
# ════════════════════════════════════════════════════════════════════

def _names(view):
    """Short names of both sides by roster id, not escaped."""
    players = [*view["batting_order"], *view["bowl_xi"]]
    return dict(zip((T._id(p) for p in players),
                    compact_match_player_names(p["name"] for p in players)))


def clock_line(state):
    clock = state["clock"]
    return f"📅 Day {clock['day']} · {T.session_name(state)}"


def conditions_line(state):
    """For ``/matchinfo``."""
    view = state["view"]
    return (f"{clock_line(state)} · over {view['current_over']} · "
            f"{story.count(T.spell_left(state), 'over')} to {T.next_break(state)} · {T.ball_label(view)} · "
            f"{T.pitch_label(state)} pitch")


def situation_line(state):
    """Where the match stands, with the clock when the clock matters."""
    text, view = M.situation(state), state["view"]
    if view is None:
        return text
    safe = T.follow_on_saved_at(state)
    if safe and view["total_runs"] < safe:
        text += f" · {safe - view['total_runs']} more save the follow-on"
    if state["innings_no"] == R.INNINGS or state["clock"]["day"] >= D.DAYS - 1:
        text += f" · {story.count(T.overs_left(state), 'over')} left in the match"
    return text


def batter_lines(view, names):
    lines = []
    for idx in dict.fromkeys((view["striker_idx"], view["non_striker_idx"])):
        rid = T._id(view["batting_order"][idx])
        stat, value = view["bat_stats"][rid], F.confidence(view, rid)
        lines.append(f"🏏 <b>{html.escape(names[rid])}</b> {stat['runs']} ({stat['balls']}) "
                     f"{shell._bar(value)} {value:.0f}{shell._moved(view, 'confidence', rid)} "
                     f"{F.confidence_label(value)}"
                     + (" · 😓 tiring" if R.batter_tiredness(view, rid) > 0 else ""))
    return lines


def _mood(view, rid):
    value = F.rhythm(view, rid)
    return " 🔥" if value >= 65 else " ❄️" if value < 35 else ""


def _kind(player):
    return "🌀" if T.is_spin(player) else "⚡"


def bowler_line(view, player, names, *, rating=True):
    """``⚡ Khan 88 · 12-3-31-2 · 🔋 84% 🔥``"""
    rid = T._id(player)
    stat = view["bowl_stats"][rid]
    figures = (f"{stat['balls'] // 6}-{stat['maidens']}-{stat['runs']}-{stat['wickets']}"
               if stat["balls"] else "yet to bowl")
    return (f"{_kind(player)} <b>{html.escape(names[rid])}</b>"
            + (f" {cm.display_rating(player, 'bowl_rating')}" if rating else "")
            + f" · {figures} · 🔋 {F.stamina(view, rid):.0f}%{_mood(view, rid)}")


def _ball_line(state, new_ball=False):
    view = state["view"]
    icon = "🩷" if state["night"] else "🔴"
    if new_ball:
        return f"{icon} New ball"
    old, due = T.ball_overs(view), " · new ball due" if T.new_ball_due(view) else ""
    return f"{icon} {T.ball_label(view)}" + (f", {story.count(old, 'over')} old" if old else "") + due


def _movement_line(state, new_ball=False):
    dots = lambda n: "●" * n + "○" * (3 - n)
    return " · ".join(f"{name.capitalize()} {dots(level)}"
                      for name, level in T.movement(state, new_ball).items())


def _head(state, names):
    view = state["view"]
    stand = [f"🤝 Stand {view['partnership_runs']} ({view['partnership_balls']})"
             ] if view["partnership_balls"] else []
    return [f"{clock_line(state)} · over {view['current_over']} · "
            f"<b>{story.count(T.spell_left(state), 'over')} to {T.next_break(state)}</b>", "",
            shell.scoreboard(state), html.escape(situation_line(state)), "",
            *batter_lines(view, names), *stand]


def _foot(state, new_ball=False):
    odds = shell.forecast_line(state)
    return [f"{story.sky_line(state['weather'])} · {T.pitch_label(state)} pitch",
            _ball_line(state, new_ball), _movement_line(state, new_ball), *([odds] if odds else [])]


def _hints(options, *more, first=()):
    """What a captain may want to look up, folded away."""
    lines = [f"{o['emoji']} <b>{o['label']}</b>: {o['hint']}" for o in options.values()]
    return "<blockquote expandable>" + "\n".join([*first, *lines, *more]) + "</blockquote>"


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
              "", "/declare · close your innings   /rcl · bring back the buttons"]
    await shell._say(context, state, "\n".join(lines))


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


async def _prompt_field(context, mid, state):
    view, desk = state["view"], _desk(state)
    names, at, tick = _names(view), shell._stamp(state), shell._button(mid, "tick")
    attack = T.bowling_options(view)
    lines = [f"🎳 {shell._mention(state, M.bowling_idx(state))}, set your field",
             *_head(state, names), "", *_foot(state, desk["new_ball"]),
             _hints(D.PLANS, "Close catchers trouble a nervy batter. A settled one enjoys the gaps.",
                    "⚡ quick · 🌀 spinner · 🔋 stamina · 🔥 in rhythm · ❄️ struggling",
                    first=[*(bowler_line(view, p, names) for p in attack), ""]),
             "Tick two bowlers, then tap a plan."]
    rows = _pairs([tick(f"{'✅ ' if T._id(p) in desk['bowlers'] else ''}{_kind(p)} "
                        f"{names[T._id(p)]} 🔋{F.stamina(view, T._id(p)):.0f}%{_mood(view, T._id(p))}",
                        f"{at}x{view['bowl_xi'].index(p)}") for p in attack])
    if T.new_ball_due(view):
        rows.append([shell._button(mid, "ball")(
            f"{'✅' if desk['new_ball'] else '⬜'} Take the new ball", at)])
    rows += _choices(mid, state, "plan", D.PLANS) + _draw_row(mid, state)
    return await shell._deliver(context, mid, state, "\n".join(lines), rows, None,
                                A_PICK_CIPL_BOWLER)


async def _prompt_tempo(context, mid, state):
    view, desk = state["view"], _desk(state)
    names, at, field = _names(view), shell._stamp(state), view["field"]
    bowlers = [next(p for p in view["bowl_xi"] if T._id(p) == rid) for rid in field["bowlers"]]
    lines = [f"🏏 {shell._mention(state, M.batting_idx(state))}, how will you bat?",
             *_head(state, names), "", *(bowler_line(view, p, names) for p in bowlers),
             "🤫 <i>Their plan comes out with the spell.</i>", "", *_foot(state, field["new_ball"]),
             _hints(D.TEMPOS, "Dig in while a batter is nervy, score when both are settled.")]
    rows = _choices(mid, state, "tempo", D.TEMPOS)
    if _can_watch(state):
        rows.append([shell._button(mid, "night")(
            f"{'✅' if desk['night'] else '⬜'} Nightwatchman if a wicket falls", at)])
    if T.can_declare(state):
        rows.append([shell._button(mid, "declare")("🏳️ Declare", at)])
    rows += _draw_row(mid, state)
    return await shell._deliver(context, mid, state, "\n".join(lines), rows, None,
                                A_PICK_BAT_APPROACH)


async def _break(context, mid, state):
    """Between innings."""
    n, idx = state["innings_no"], M.batting_idx(state)
    last, team = state["archive"][-1], state["teams"][idx]
    end = "declared" if last["declared"] else "all out" if last["all_out"] else "innings closed"
    left = T.overs_left(state)
    lines = [f"🛑 <b>End of innings {n - 1} of 4</b> · {end}", "", shell.scoreboard(state), "",
             f"<b>{html.escape(M.situation(state))}</b>"]
    if n == R.INNINGS:
        need = M.target(state)
        lines.append(f"⏳ {story.count(left, 'over')} left, {need / max(1, left):.1f} an over. "
                     "Still batting at the end, and it's a draw.")
    else:
        lines.append(f"⏳ {story.count(left, 'over')} left in the match")
    if state["follow_on"] and n == 3:
        lines.append("Follow-on enforced.")
    lines += ["", f"{clock_line(state)} · {T.pitch_label(state)} pitch",
              story.sky_line(state["weather"]), "",
              f"{shell._mention(state, idx)} to start the innings."]
    return await shell._deliver(context, mid, state, "\n".join(lines), [[shell._button(mid, "next")(
        f"▶️ {team['code']} · {M.innings_label(state)}", n)]], None, M.A_BREAK)


STEPS = {A_PICK_CIPL_BOWLER: _prompt_field, A_PICK_BAT_APPROACH: _prompt_tempo,
         M.A_BREAK: _break, M.A_FOLLOW_ON: shell._follow_on}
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
    who = _names(state["view"])[T._id(T.night_watchman(state["view"]))]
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
    # Saved before anything is told: a card that fails must never replay the spell.
    await cp._ss(context, mid, state, next_action=state["next_action"], force=done)
    spell, breaks = spell_card(state, view, report), break_cards(state, report, told)
    await _show_spell(context, state, spell, keep=state["view"] is None)
    for text, board in breaks:
        await _post_break(context, state, text, board)
    if state["view"] is None:
        await shell._innings_over(context, mid, state)
    else:
        await shell._restore(context, mid, state)


async def _show_spell(context, state, text, *, keep):
    """Turn the prompt into the spell's card, and clear the last one away."""
    old = [m for m in state.get("over_msg_ids") or [] if m != state.get("action_msg_id")]
    try:
        await cp._edit_action_message(context, state, text, [], extras=False)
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


async def _post_break(context, state, text, board):
    """A card that stays. ``board`` is its picture and caption; without one, or if
    it can't be drawn or sent, the words say it all."""
    if board:
        payload, caption = board
        try:
            png = await asyncio.to_thread(mtest_scorecard.render_stumps, payload)
            if png and await scorecard_delivery.send_photo_with_retry(
                    context.bot, state["chat_id"], lambda: io.BytesIO(png), caption=caption):
                return
        except Exception:
            logger.exception("test: no picture at Stumps for match %s", state["match_id"])
    await shell._say(context, state, text)


def _biggest(events, limit):
    """The ``limit`` events that matter most, in the order they happened."""
    top = sorted(range(len(events)), key=lambda i: (-story.weight(events[i]), -i))[:limit]
    return [events[i] for i in sorted(top)]


def _over_marks(overs):
    """``4 · 1W · M · 12``: runs, a W for each wicket, M for a maiden."""
    return " · ".join(("M" if maiden else str(runs)) + "W" * wickets
                      for runs, wickets, maiden in overs)


def spell_card(state, view, report):
    names, code = _names(view), state["teams"][report["bat"]]["code"]
    where = f"📅 Day {report['day']} · {report['session']}"
    if not report["overs"]:                         # a declaration
        lines = [f"🏳️ <b>{html.escape(state['teams'][report['bat']]['name'])} declare at "
                 f"{view['total_runs']}/{view['total_wickets']}</b>", where]
        lines += [story.lost_line(s) for s in report["lost"]]
        return "\n".join(lines)
    plan, tempo = D.PLANS[report["plan"]], D.TEMPOS[report["tempo"]]
    bowl = state["teams"][1 - report["bat"]]["code"]
    n = len(report["overs"])
    span = (f"over {report['from_over']}" if n == 1 else
            f"overs {report['from_over']} to {report['to_over']}")
    lines = [f"🏏 <b>{html.escape(story.headline(state, view, report))}</b>", f"{where} · {span}", "",
             f"<b>{html.escape(code)} {report['runs']}/{report['wickets']}</b> in {story.count(n, 'over')}",
             _over_marks(report["overs"]),
             f"{html.escape(bowl)} {plan['emoji']} {plan['label']} <b>v</b> "
             f"{html.escape(code)} {tempo['emoji']} {tempo['label']}"]
    events = _biggest(report["events"], SPELL_EVENTS)
    if events:
        lines += ["", *(f"<code>{e['at']}</code> {story.emoji(e['k'])} {html.escape(e['text'])}"
                        for e in events)]
    lines.append("")
    if state["view"] is not None:
        lines += batter_lines(view, names)
    lines += [bowler_line(view, p, names, rating=False) for rid in report["bowlers"]
              for p in view["bowl_xi"] if T._id(p) == rid]
    fired = [html.escape(t) for side in ("bat", "bowl") for t in (report.get("traits") or {})[side]
             ] if report.get("traits") else []
    if fired:
        lines.append("✨ " + ", ".join(fired))
    lines += ["", shell.scoreboard(state), f"<b>{html.escape(situation_line(state))}</b>"]
    odds = shell.forecast_line(state)
    if odds:
        lines.append(odds)
    lines += [story.lost_line(s) for s in report["lost"]]
    return "\n".join(lines)


def _highlights(events):
    return [f"{story.emoji(e['k'])} {html.escape(e.get('brief') or e['text'])}"
            for e in _biggest(events, SESSION_EVENTS)]


def _standing(state):
    """The scores, where the match stands and who is not out."""
    text = state["result"]["text"] if M.is_completed(state) else situation_line(state)
    pair = story.not_out(state["view"]) if state["view"] else ""
    return [shell.scoreboard(state), f"<b>{html.escape(text)}</b>",
            *([f"🏏 {html.escape(pair)}"] if pair else [])]


_BREAK_ICONS = {"Lunch": "🍽️", "Tea": "☕", "Dinner": "🍽️"}


def break_cards(state, report, told):
    """The permanent cards this report calls for, Lunch, Tea and Stumps, as
    ``(text, (picture data, caption) or None)``."""
    if M.is_completed(state) and not report["days"]:
        return []                                   # won on the stroke of a break
    cards, closed = [], {d["day"] for d in report["days"]}
    played = [s for s in report["sessions"] if s["day"] not in closed]
    for day in report["days"]:
        cards.append((stumps_card(state, day, told), _board(state, day, told)))
        told = []
    if played:
        names = D.NIGHT_SESSIONS if state["night"] else D.DAY_SESSIONS
        last = played[-1]
        name = D.break_name(last["day"], 2 * names.index(last["name"]) + 1, state["night"])
        cards.append(("\n".join([
            f"{_BREAK_ICONS[name]} <b>{name.upper()} · DAY {last['day']}</b>", "",
            *_standing(state), "",
            *(html.escape(story.session_line(state, s)) for s in played),
            *_highlights(told)]), None))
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
