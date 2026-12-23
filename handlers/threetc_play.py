"""3-Team Cricket (3TC) — the over-by-over play loop.

Three captains share a match. Standard games alternate the bowling side
each over. Classic rotates in six-over periods and resumes each batting
side's innings in the second half, with a Super Over for a two-way gold tie.

How this stays out of ``/cipl``'s way
-------------------------------------
:mod:`services.threetc_match` keeps a *super-state* holding the three teams and
a CIPL **view** for the innings in progress. The view is an ordinary state from
``cipl_match.build_cipl_state`` — batting team on one side, the team bowling
*this* over on the other — so every renderer and every selection rule in
:mod:`handlers.cipl_play` and :mod:`services.cipl_picks` works on it unchanged.
The engine swaps the bowl side at each over boundary, preserving each bowling
team's own figures and consecutive-over rule.

Only the saved row's ``mode`` is ``"threetc"``, and
``cipl_play.is_cipl_state`` gates on ``"cipl_approach"``, so CIPL's resume,
heartbeat and pause machinery skips a 3TC match. That is also why 3TC carries
its own ``/3tcresume`` and ``/3tcend``.

Callback prefixes are ``tcp_*`` — deliberately distinct from the lobby's
``tc_*``, so no prefix of one is a prefix of the other.

Eligible matches update the shared ladder once per captain. Two-player
rivalries, career stats and match currency payouts stay separate.
"""

import asyncio
import html
import logging
import re
from datetime import datetime

from telegram import InlineKeyboardButton, Update
from telegram.ext import ContextTypes

from database import get_session
from models import Match, User
from services import (cipl_picks, post_match, ranked_service, scorecard_delivery,
                      threetc_card_image, threetc_match as T, threetc_scorecard)
from services.match_outcome import (
    END_COMPLETED, END_ENDED_BY_USER, TYPE_THREETC, mark_end,
)
from services.match_state_store import (
    A_COMPLETED, A_PICK_BAT_APPROACH, A_PICK_BOWL_APPROACH,
    A_PICK_CIPL_BOWLER, A_PICK_CIPL_NEW_BATSMAN, cleanup_state, get_match_lock,
)

from handlers import cipl_play as cp

logger = logging.getLogger(__name__)

# The row statuses that mean "this match is still being played". The Match row,
# not the saved state, is the durable record of a match having ended: see
# _settled_elsewhere.
LIVE_STATUSES = ("playing", "active", "in_progress")

# The engine's own break pointer: unlike a two-sided match, "innings over" here
# may mean two more innings are still to come.
A_BREAK = T.A_INNINGS_BREAK


# ════════════════════════════════════════════════════════════════════
# Small helpers
# ════════════════════════════════════════════════════════════════════

def is_threetc_state(state):
    """True for a 3TC super-state. The mirror of ``cipl_play.is_cipl_state``."""
    return bool(state) and state.get("mode") == T.MODE


def _button(mid, action):
    """A callback-data factory in the shape the cipl_play renderers expect."""
    return lambda label, value: InlineKeyboardButton(
        label, callback_data=f"tcp_{action}_{mid}_{value}")


def _mention(state, tg_id):
    """``@name`` for a captain, read from the super-state's own name table."""
    name = (state.get("user_names") or {}).get(str(tg_id)) or "Player"
    label = html.escape(str(name).lstrip("@"))
    return f'<a href="tg://user?id={tg_id}">@{label}</a>'


def _team_name(state, idx):
    return str(state["teams"][idx]["name"])


def _line(entry):
    """``🏏 Alpha FC 128/4 (6.0)`` — one team's figure for a card."""
    score = f"{entry['runs']}/{entry['wickets']} ({entry['overs']})"
    if not entry["batted"] and not entry["is_batting"]:
        score = "yet to bat"
    tag = " ⏳" if entry["is_batting"] else ""
    return f"{entry['emoji']} <b>{html.escape(entry['name'])}</b> — {score}{tag}"


def _scoreboard(state):
    return "\n".join(_line(e) for e in T.team_lines(state))


# ════════════════════════════════════════════════════════════════════
# Launch
# ════════════════════════════════════════════════════════════════════

async def begin_threetc_match(context, draft, message):
    """Create the match row, build the state and ask for the first bowler.

    Called by ``handlers.threetc.tc_start_callback`` once all three XIs and the
    pitch are settled. Raises on failure so the caller can re-offer Start.
    """
    from handlers import threetc as lobby

    teams, match_id = await asyncio.to_thread(_build_match, draft)
    state = T.build_threetc_state(
        match_id=match_id,
        overs=int(draft["overs"]),
        teams=teams,
        chat_id=int(draft["chat_id"]),
        pitch_type=draft.get("pitch_type") or "Hard",
        conditions=draft.get("conditions"),
        is_private=int(draft["chat_id"]) > 0,
        # Normally None, so the engine draws its own: a draft may pin one to
        # replay a reported match exactly (the engine is reproducible from it).
        rng_seed=draft.get("rng_seed"),
    )
    if draft.get("classic"):
        T.classic_draw(state)
    else:
        state["bat_order"] = [0, 1, 2]
    state["user_names"] = {
        str(t["user_tg"]): (draft.get(side) or {}).get("name") or "Player"
        for side, t in zip(lobby.SIDES, teams)
    }
    state["league_key"] = draft.get("league_key")
    state["league_name"] = draft.get("league_name")
    state["squad_source"] = draft.get("squad_source")
    state["unranked_reason"] = ranked_service.threetc_unrated_reason(state)
    state["unranked"] = bool(state["unranked_reason"])

    T.start_innings(state)
    # ``initial=True``, not merely ``force=True``: force permits the insert but
    # tolerates a failed write (it schedules a retry and returns), which would
    # show three captains a bowler picker for a match whose state never reached
    # the database — and the next save would come back SAVE_GONE and drop the
    # memory copy with it. initial demands the write succeed, and raises if it
    # does not.
    #
    # The Match row is already committed by _build_match at this point, so a
    # failed save has to put it back: left "playing" it would block all three
    # captains out of every other match, and _launch_blocker would refuse the
    # retry the caller offers. Only the save gets that compensation — once the
    # state is durable the match is recoverable with /3tcresume, so a failure
    # to announce it must not abandon the row.
    #
    # The lock is held across the announcement and the first picker, as /cipl's
    # own launch holds it: a recovery job or a captain's callback that reaches
    # the match between the save and the picker would act on a state with no
    # prompt behind it. Nothing in here re-acquires it (cp._ss expects its
    # caller to hold it), so this cannot deadlock.
    async with get_match_lock(match_id):
        try:
            await cp._ss(context, match_id, state,
                         next_action=A_PICK_CIPL_BOWLER, initial=True)
        except Exception:
            await asyncio.to_thread(_abandon_unstarted, match_id)
            raise
        await _clear_setup(context, draft)
        await _announce(context, state)
        await _prompt_bowler(context, match_id, state, first=True)


def _abandon_unstarted(mid):
    """Release a match row whose opening state never saved.

    Best effort by design: the caller is already handling a failure and tells
    the captains to tap Start again, so a second failure here must not replace
    that message with a traceback. A row left behind is recoverable by hand
    (/recovermatch) but blocks the captains meanwhile, which is why this runs
    at all.
    """
    session = get_session()
    try:
        match = session.get(Match, mid)
        if match is None:
            return
        match.status = "abandoned"
        match.completed_at = datetime.utcnow()
        session.commit()
    except Exception:
        logger.exception("3tc: could not release unstarted match %s", mid)
        try:
            session.rollback()
        except Exception:
            pass
    finally:
        session.close()


def _classic_eight(session, draft, side):
    """Keep batting order and recheck all eight against this captain's squad."""
    from handlers import threetc as lobby, challenge as ch

    selection = ch._challenge_xi_selection(draft, side)
    ids = list(map(int, selection["player_ids"]))
    roster = draft["squad_source"] == lobby.SRC_ROSTER
    players = (lobby._load_squad(draft, side)[0] if roster else
               ch._query_team_players(session, draft, side))
    by_id = {int(p.id): p for p in players}
    ordered = [by_id[i] for i in ids if i in by_id]
    valid, error = lobby._validate_selection(draft, side, ordered)
    if not valid or len(ids) != 8 or not selection.get("confirmed"):
        raise ValueError(error or "Confirm eight players before starting.")
    if roster:
        saved = {int(p["roster_id"]): p for p in draft["roster_xi"][side]}
        return [saved[i] for i in ids]
    return [cp.cipl_match.cp_to_player_dict(p) for p in ordered]


def _build_match(draft):
    """``(teams, match_id)`` — the three team records and the saved match row.

    Runs off the event loop: it does the squad queries and the single insert.
    """
    from handlers import threetc as lobby
    from handlers import challenge as ch

    session = get_session()
    try:
        teams = []
        classic = draft.get("classic")
        if classic and draft["overs"] != 12:
            raise ValueError("3TC Classic needs 12 overs per team.")
        for idx, side in enumerate(lobby.SIDES):
            info = draft[side]
            roster = draft.get("squad_source") == lobby.SRC_ROSTER
            if classic:
                xi, bench = _classic_eight(session, draft, side), []
            elif roster:
                xi = list((draft.get("roster_xi") or {})[side])
                bench = list((draft.get("roster_bench") or {}).get(side) or [])
            else:
                xi = cp.build_xi_from_draft(
                    session, draft, side, xi_args=ch._challenge_xi_args(draft, side))
                bench = cp.build_bench_from_draft(session, draft, side)
            if roster:
                user = session.get(User, info["user_id"])
                name = (draft.get(f"{side}_team")
                        or f"{(user.team_name if user else None) or info['name']}")
                team_id, code, emoji = info["user_id"], "", "🏏"
                source = T.SQUAD_ROSTER
            else:
                name = draft.get(f"{side}_team") or info["name"]
                team_id = ch._side_team_id(draft, side) or info["user_id"]
                code = (draft.get("team_codes") or {}).get(name) or ""
                emoji = ch._team_emoji(name) or "🏏"
                source = T.SQUAD_LEAGUE
            if len(xi) != lobby._size(draft):
                raise ValueError(f"{name} does not have eleven players.")
            teams.append(T.build_team(
                idx, team_id, info["tg_id"], name, xi, bench=bench, code=code,
                emoji=emoji, squad_source=source))

        match = Match(
            user1_id=draft["p1"]["user_id"],
            user2_id=draft["p2"]["user_id"],
            user3_id=draft["p3"]["user_id"],
            status="playing",
            match_type=TYPE_THREETC,
            overs=int(draft["overs"]),
            chat_id=int(draft["chat_id"]),
            pitch_type=draft.get("pitch_type"),
            created_at=datetime.utcnow(),
        )
        session.add(match)
        session.commit()
        return teams, int(match.id)
    finally:
        session.close()


async def _clear_setup(context, draft):
    """Delete the lobby chatter so the match starts on a clean card."""
    chat_id = draft.get("chat_id")
    for msg_id in list(draft.get("setup_msg_ids") or []):
        try:
            await context.bot.delete_message(chat_id, msg_id)
        except Exception:
            pass          # too old / already gone — leave it


async def _announce(context, state):
    overs = state["overs"]
    lines = [
        "🏏 <b>3TC Classic — LIVE</b>" if state.get("classic") else
        "🏏 <b>3-TEAM CRICKET — LIVE</b>", "",
        f"🎯 {overs} over{'s' if overs != 1 else ''} each · "
        f"{overs * T.NUM_TEAMS} overs total",
        f"🌱 {html.escape(str(state.get('pitch_type') or 'Hard'))} pitch",
    ]
    if state.get("unranked_reason"):
        lines.append(f"Unranked · {html.escape(state['unranked_reason'])}")
    else:
        lines.append("📈 Ranked · subject to repeat-opponent limits")
    if state.get("league_name"):
        lines.append(f"🏆 {html.escape(str(state['league_name']))}")
    lines += ["", "<b>First-half draw</b>" if state.get("classic") else "<b>Batting order</b>"]
    for position, idx in enumerate(state["bat_order"], start=1):
        team = state["teams"][idx]
        lines.append(f"{position}. {team['emoji']} <b>{html.escape(team['name'])}</b>"
                     f" — {_mention(state, team['user_tg'])}")
    if state.get("classic"):
        lines += ["", "Each team bats twice for six overs, facing a different opponent "
                  "in each half. The leaders bat first after halftime.",
                  "Three overs per bowler. The last batter scores even runs only."]
    else:
        lines += ["", "<i>Each side bats once. The other two share the bowling, "
                  "alternating overs — so you bowl, then your rival bowls, then you again.</i>"]
    lines += ["", "/rcl · Restore controls   /matchinfo · Live scores"]
    try:
        await context.bot.send_message(
            state["chat_id"], "\n".join(lines), parse_mode="HTML",
            disable_web_page_preview=True)
    except Exception:
        logger.exception("3tc: could not announce match %s", state["match_id"])


# ════════════════════════════════════════════════════════════════════
# Prompts
# ════════════════════════════════════════════════════════════════════

def _sync_view(state):
    """Carry the super-state's captain names onto the live innings view.

    The view is rebuilt by the engine at each innings, and every renderer this
    module borrows from ``cipl_play`` reads mentions out of
    ``state["user_names"]`` — on the *view*. Without this each prompt would
    address a nameless "Player", which with three captains is the one thing a
    3TC card cannot afford.
    """
    view = state.get("view")
    if view is not None:
        view["user_names"] = dict(state.get("user_names") or {})
        # The borrowed card reads the view's own ``innings`` for its heading,
        # and that is always 1 — a fresh two-team view is built for each team.
        # Give it the true 3TC innings so the heading reads "Innings 2 of 3"
        # instead of a misleading "Innings 1". (cipl_play._approach_innings_label
        # honours this and still appends the correct phase.)
        total = len(state.get("bat_order") or []) or T.NUM_TEAMS
        # current_innings is 0-based (see services.threetc_match); the human
        # innings number is one more, as innings_break_card_data also does.
        view["innings_label"] = (
            T.classic_label(state) if state.get("classic") else
            f"Innings {state.get('current_innings', 0) + 1} of {total}")
        # All three scores for the picture that leads the borrowed card, which
        # is handed the view alone and so cannot see the other two sides.
        try:
            view["threetc_board"] = threetc_card_image.board(state)
        except Exception:
            logger.exception("3tc: no scoreboard picture for match %s", state.get("match_id"))
            view.pop("threetc_board", None)
    return view


def _overs_left_text(state, bat_line):
    """``3.2 ov`` — overs still available to the batting side this innings.

    Falls back to a dash rather than raise: this rides on a decision card and
    must never be the thing that stops it rendering.
    """
    try:
        total_balls = int(state["overs"]) * 6
        remaining = max(0, total_balls - int(bat_line.get("balls") or 0))
        return f"{remaining // 6}.{remaining % 6} ov"
    except Exception:
        return "—"


def _goal_line(state, lines, bat_idx):
    """The 3TC-aware framing the borrowed two-team card can't give.

    Phrased by team name, not "you": a decision card is edited in place and
    seen by every captain, so "you" would be wrong on the bowling side's card.
    A benchmark is a team with a *finished* total; a team yet to bat is not one.
    """
    bat = next((l for l in lines if l["idx"] == bat_idx), None)
    if bat is None:
        return "🎯 Most runs wins across the three innings."
    left = _overs_left_text(state, bat)
    done = [l for l in lines if l["idx"] != bat_idx and l["batted"]]
    if not done:
        return (f"🎯 Most runs wins · {bat['name']} batting first — "
                f"post a total ({left} left).")
    leader = max(done, key=lambda l: (l["runs"], -l["wickets"], -l["balls"]))
    diff = bat["runs"] - leader["runs"]
    if diff > 0:
        return f"🎯 Most runs wins · {bat['name']} lead by {diff} ({left} left)."
    if diff == 0:
        return (f"🎯 Most runs wins · {bat['name']} level with "
                f"{leader['name']} ({left} left).")
    return (f"🎯 Most runs wins · {bat['name']} trail {leader['name']} "
            f"by {-diff} ({left} left).")


def _classic_roles(state):
    bat, bowl = T.classic_period(state)
    return (f"🏏 {_team_name(state, bat)} · 🎳 {_team_name(state, bowl)} · "
            f"Dugout · {_team_name(state, 3 - bat - bowl)}")


def _decision_lines(state):
    """Two prompt lines for a decision card: the three-team standings, then the
    goal. The two-team card body shows only the batting side and the one team
    bowling this over, so without these a captain picks blind to the other two.

    Each line is a one-element list so it is a valid prompt line for both the
    HTML and the native-blocks renderings (see cipl_play._approach_card_*).
    Best-effort: any failure yields no lines rather than breaking the card.
    """
    try:
        view = state.get("view")
        if not view:
            return []
        bat_idx = (view.get("threetc") or {}).get("bat_idx")
        lines = T.team_lines(state)
        if state.get("classic"):
            scores = " · ".join(f"{e['name']} {e['runs']}/{e['wickets']}"
                                if e["batted"] or e["is_batting"] else f"{e['name']} –"
                                for e in lines)
            return [["📊 " + scores], [_classic_roles(state)]]
        scored = [l for l in lines if l["batted"] or l["is_batting"]]
        scored.sort(key=lambda l: (-l["runs"], l["wickets"], l["balls"]))
        pending = [l for l in lines if not (l["batted"] or l["is_batting"])]
        medals = ("🥇", "🥈", "🥉")
        parts = []
        for rank, l in enumerate(scored):
            score = f"{l['runs']}/{l['wickets']}"
            if l["is_batting"]:
                score += f" ({l['overs']}) ⏳"
            medal = medals[rank] if rank < len(medals) else "•"
            parts.append(f"{medal} {l['emoji']} {l['name']} {score}")
        for l in pending:
            parts.append(f"⚪ {l['emoji']} {l['name']} — yet to bat")
        strip = "📊 " + " · ".join(parts)
        return [[strip], [_goal_line(state, lines, bat_idx)]]
    except Exception:
        logger.debug("3tc: could not build the decision context lines",
                     exc_info=True)
        return []


async def _prompt_bowler(context, mid, state, first=False):
    """Ask the captain due to bowl this over for their bowler."""
    T.set_bowling_team_for_current_over(state)
    view = _sync_view(state)
    if not first:
        try:
            await cp._delete_prev_over(context, view, retain_commentary=True)
        except Exception:
            logger.debug("3tc: could not tidy the previous over", exc_info=True)
    text, rows, blocks = cp.bowler_prompt(view, _button(mid, "bowler"),
                                          extra_prompt=_decision_lines(state))
    rows = rows + [[InlineKeyboardButton(
        f"🎳 {_bowl_team_label(state)} bowl this over", callback_data="tcp_noop")]]
    return await _deliver(context, mid, state, text, rows, blocks,
                          next_action=A_PICK_CIPL_BOWLER)


def _bowl_team_label(state):
    return _team_name(state, state["view"]["threetc"]["bowl_now"])


async def _prompt_bowl_approach(context, mid, state):
    view = _sync_view(state)
    text, rows, blocks = cp.approach_prompt(
        view, False, _button(mid, "bowlapp"),
        extra_prompt=_decision_lines(state))
    return await _deliver(context, mid, state, text, rows, blocks,
                          next_action=A_PICK_BOWL_APPROACH)


async def _prompt_bat_approach(context, mid, state):
    view = _sync_view(state)
    text, rows, blocks = cp.approach_prompt(
        view, True, _button(mid, "batapp"),
        extra_prompt=_decision_lines(state))
    return await _deliver(context, mid, state, text, rows, blocks,
                          next_action=A_PICK_BAT_APPROACH)


async def _prompt_new_batsman(context, mid, state, summary=None):
    view = _sync_view(state)
    text, rows = cp.new_batsman_prompt(view, _button(mid, "newbat"),
                                       summary=summary)
    return await _deliver(context, mid, state, text, rows, None,
                          next_action=A_PICK_CIPL_NEW_BATSMAN)


async def _deliver(context, mid, state, text, rows, blocks, *, next_action):
    """Save the state, then put the picker on screen.

    Saved first, deliberately: a send that fails must not leave the saved row
    pointing at a step nobody was asked for. ``extras=False`` keeps CIPL's
    management controls off a 3TC card — those callbacks are not registered for
    this mode.
    """
    state["next_action"] = next_action
    await cp._ss(context, mid, state, next_action=next_action)
    try:
        await cp._edit_action_message(context, state["view"], text, rows,
                                      extras=False, blocks=blocks)
    except Exception:
        logger.exception("3tc: could not show the %s prompt for match %s",
                         next_action, mid)
        return False
    # The message id lives on the view, which the save above predates.
    await cp._ss(context, mid, state, next_action=next_action)
    return True


# ════════════════════════════════════════════════════════════════════
# Picks
# ════════════════════════════════════════════════════════════════════

_KINDS = {
    "bowler": cipl_picks.PICK_BOWLER,
    "bowlapp": cipl_picks.PICK_BOWL_APPROACH,
    "batapp": cipl_picks.PICK_BAT_APPROACH,
    "newbat": cipl_picks.PICK_NEW_BATSMAN,
}

# Who may make each pick. The bowling side's two choices belong to the captain
# of the team bowling *this* over, which the engine has already pinned onto the
# view, so this never has to work out the rotation itself.
_ACTOR = {
    cipl_picks.PICK_BOWLER: "bowl",
    cipl_picks.PICK_BOWL_APPROACH: "bowl",
    cipl_picks.PICK_BAT_APPROACH: "bat",
    cipl_picks.PICK_NEW_BATSMAN: "bat",
}


def _parse(data):
    """``tcp_<action>_<match_id>_<value>`` → ``(kind, match_id, value)``."""
    bits = data.split("_")
    if len(bits) < 4:
        raise ValueError(data)
    kind = _KINDS.get(bits[1])
    if kind is None:
        raise ValueError(data)
    return kind, int(bits[2]), int(bits[3])


async def submit_pick(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Every ``tcp_bowler_`` / ``tcp_bowlapp_`` / ``tcp_batapp_`` /
    ``tcp_newbat_`` tap lands here."""
    query = update.callback_query
    try:
        kind, mid, value = _parse(query.data)
    except Exception:
        await query.answer("Invalid 3TC button.", show_alert=True)
        return

    async with get_match_lock(mid):
        state = await cp._gs(context, mid)
        if not is_threetc_state(state) or T.is_completed(state):
            await query.answer("This 3TC match is over.", show_alert=True)
            return
        # The checkpoint can outlive the decision that ended the match: see
        # _settled_elsewhere. One primary-key read, on a tap that is about to
        # write the state anyway.
        if await _settled_elsewhere(context, mid):
            await query.answer("This 3TC match is already over.",
                               show_alert=True)
            return
        view = state.get("view")
        if view is None:
            await query.answer("The innings break is still on — tap Continue.",
                               show_alert=True)
            return

        want = (T.bowling_captain_tg(state) if _ACTOR[kind] == "bowl"
                else T.batting_captain_tg(state))
        if query.from_user.id != want:
            await query.answer(_not_your_turn(state, kind), show_alert=True)
            return

        try:
            selected = cipl_picks.validate(
                view, state.get("next_action"), kind, value)
        except ValueError as exc:
            await query.answer(str(exc), show_alert=True)
            return
        cipl_picks.apply(view, kind, selected)
        await query.answer("✅")

        if kind == cipl_picks.PICK_BOWLER:
            await _prompt_bowl_approach(context, mid, state)
        elif kind == cipl_picks.PICK_BOWL_APPROACH:
            await _prompt_bat_approach(context, mid, state)
        elif kind == cipl_picks.PICK_NEW_BATSMAN:
            # Only reachable if an over paused for a batter pick; see _run_over.
            await _run_over(context, mid, state)
        else:
            await _run_over(context, mid, state)


def _not_your_turn(state, kind):
    """Name whose turn it actually is — three captains is easy to lose track of."""
    if _ACTOR[kind] == "bowl":
        who = _bowl_team_label(state)
        return f"{who} are bowling this over — it is their captain's pick."
    return f"{_team_name(state, state['view']['threetc']['bat_idx'])} are batting."


# ════════════════════════════════════════════════════════════════════
# Playing the over
# ════════════════════════════════════════════════════════════════════

async def _run_over(context, mid, state):
    """Both approaches are in: resolve the over and move the match on.

    ``pause_on_wicket`` is deliberately NOT passed. 3TC is three humans, and a
    human-vs-human Challenge League over does not stop for an incoming batter
    either (``cipl_play`` only sets it when a human bats against the AI) — the
    next player in the batting order walks in, and since **pick order is the
    batting order** that is the order the captain chose. ``_after_over`` still
    handles a pause, because a future format could ask for one and because
    ``/3tcresume`` must be able to land on that step.
    """
    view = state["view"]
    try:
        summary = await asyncio.to_thread(
            T.play_over, state, view["current_bowler"],
            view["batting_approach"], view["bowling_approach"])
    except Exception:
        logger.exception("3tc: over failed for match %s", mid)
        await _say(context, state,
                   "⚠️ That over could not be bowled. Use /3tcresume to pick "
                   "up from the last saved point.")
        return
    await _after_over(context, mid, state, summary, view)


async def _after_over(context, mid, state, summary, closed):
    """Route on what the over produced: a wicket pick, the next over, a break,
    or the result."""
    if isinstance(summary, dict) and summary.get("paused"):
        await cp._ss(context, mid, state, next_action=A_PICK_CIPL_NEW_BATSMAN)
        await _prompt_new_batsman(context, mid, state, summary=summary)
        return

    view = state.get("view")
    if view is not None:
        # Still batting: post the recap, then ask for the next over's bowler.
        await _post_over_card(context, state, view, summary)
        await _prompt_bowler(context, mid, state)
        return

    # Persist the new period before optional Telegram delivery. The local
    # view also covers Super Overs, which never replace regulation archives.
    done = T.is_completed(state)
    await cp._ss(context, mid, state, next_action=A_COMPLETED if done else A_BREAK,
                 force=done)
    await _post_over_card(context, state, closed, summary)
    if done:
        await _finish(context, mid, state)
        return
    if state.get("classic"):
        await _innings_break(context, mid, state)
        return
    try:
        card = threetc_scorecard.innings_card(state, state["current_innings"])
        await asyncio.to_thread(scorecard_delivery.record_cards, mid, state["chat_id"], [card])
        await _deliver_scorecard(context, state, card)
    except Exception:
        logger.exception("3TC: innings card failed for %s", mid)
    await _innings_break(context, mid, state)


# The Challenge League over card offers an Impact Player; 3TC does not have one
# (no engine support for a third side, and the cipl_imp* callbacks are not
# registered for this mode), so the line is dropped rather than advertised. Done
# here, in 3TC's own renderer, rather than by marking the swaps "used" on the
# view — that would be telling the engine something untrue.
_IMPACT_LINE = "🔄 <i>Impact Player"


def _strip_impact(text):
    kept = [l for l in text.split("\n") if not l.startswith(_IMPACT_LINE)]
    # The block carries a blank line of its own, so dropping it would otherwise
    # leave a double gap in the card.
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept))


async def _post_over_card(context, state, view, summary):
    try:
        text = _strip_impact(cp.completed_over_card(view, summary))
    except Exception:
        logger.exception("3tc: could not render the over card for match %s",
                         state["match_id"])
        return
    try:
        await cp._post_tracked(context, view, f"{text}\n\n{_scoreboard(state)}",
                               legacy=True)
    except Exception:
        logger.exception("3tc: could not post the over card for match %s",
                         state["match_id"])


async def _say(context, state, text, reply_markup=None):
    try:
        return await context.bot.send_message(
            state["chat_id"], text, parse_mode="HTML",
            disable_web_page_preview=True, reply_markup=reply_markup)
    except Exception:
        logger.exception("3tc: could not post to chat %s", state.get("chat_id"))
        return None


# ════════════════════════════════════════════════════════════════════
# Innings break
# ════════════════════════════════════════════════════════════════════

def _standard_break(mid, state):
    data = T.innings_break_card_data(state)
    nxt = data["next_bat_idx"]
    next_team = state["teams"][nxt]
    bowl_pair = T.bowl_pair_for(nxt)
    first, second = T.overs_for_bowling_teams(state["overs"])
    lines = [
        f"🛑 <b>INNINGS {data['innings_no'] - 1} OF "
        f"{data['total_innings']} — BREAK</b>", "",
        _scoreboard(state), "",
        f"🏏 <b>{html.escape(next_team['name'])}</b> bat next "
        f"({_mention(state, next_team['user_tg'])}).",
        "🎳 Sharing the bowling: "
        + " and ".join(f"<b>{html.escape(_team_name(state, i))}</b>"
                       for i in bowl_pair)
        + f" — {first} over{'s' if first != 1 else ''} and "
          f"{second} over{'s' if second != 1 else ''}.",
    ]
    rows = [[InlineKeyboardButton(
        f"▶️ Start innings {data['innings_no']}",
        callback_data=f"tcp_next_{mid}_0")]]
    return lines, rows


def _classic_break(mid, state):
    n = state["current_innings"]
    bat, bowl = T.classic_period(state)
    lines = ["🏏 <b>3TC Classic · Halftime</b>" if n == 3 else
             "🏏 <b>3TC Classic · Break</b>", "", _scoreboard(state), ""]
    if n == 3:
        order = " → ".join(html.escape(_team_name(state, i)) for i, _ in state["periods"][3:6]
                           if state["teams"][i]["bat_wickets"] < 8)
        lines.append(f"<b>Second-half order</b> · {order}")
    if n >= 6 and n % 2:
        first = state["shootouts"][-1][0]
        lines.append(f"Target for gold · <b>{first['runs'] + 1}</b> in six balls")
    lines += [f"<b>{T.classic_label(state)}</b>", html.escape(_classic_roles(state)),
              f"{_mention(state, state['teams'][bat]['user_tg'])} to start"]
    label = "Start Super Over" if n >= 6 else "Start period"
    return lines, [[InlineKeyboardButton(f"▶️ {label}", callback_data=f"tcp_next_{mid}_{n}")]]


def _break_blocks(state, lines):
    """The break under its three-team picture, or None for the text card."""
    url = threetc_card_image.break_url(state)
    if not url:
        return None
    from services import rich_message as R
    from services.event_rich import photo
    from services.rich_layout import lines_from_html, plain

    def paragraphs(text):
        return [R.paragraph(line) for line in lines_from_html(text) if plain(line).strip()]
    scores = _scoreboard(state)
    return [photo(url), *paragraphs("\n".join(line for line in lines if line != scores)),
            R.details(R.bold("📋 Scores — tap to expand"), paragraphs(scores))]


async def _innings_break(context, mid, state):
    lines, rows = (_classic_break if state.get("classic") else _standard_break)(mid, state)
    try:
        await cp._edit_action_message(context, state, "\n".join(lines), rows, extras=False,
                                      blocks=_break_blocks(state, lines))
    except Exception:
        logger.exception("3TC break prompt failed for match %s", mid)
        return False
    await cp._ss(context, mid, state, next_action=A_BREAK)
    return True


async def next_innings_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``tcp_next_{mid}_0`` — the next batting captain opens their innings."""
    query = update.callback_query
    try:
        mid = int(query.data.split("_")[2])
    except Exception:
        await query.answer("Invalid 3TC button.", show_alert=True)
        return

    async with get_match_lock(mid):
        state = await cp._gs(context, mid)
        if not is_threetc_state(state) or T.is_completed(state):
            await query.answer("This 3TC match is over.", show_alert=True)
            return
        # The checkpoint can outlive the decision that ended the match: see
        # _settled_elsewhere. One primary-key read, on a tap that is about to
        # write the state anyway.
        if await _settled_elsewhere(context, mid):
            await query.answer("This 3TC match is already over.",
                               show_alert=True)
            return
        if state.get("view") is not None:
            await query.answer("The innings is already under way.", show_alert=True)
            return
        if state.get("classic") and query.data != f"tcp_next_{mid}_{state['current_innings']}":
            await query.answer("That period has ended. Use /rcl.", show_alert=True)
            return
        nxt = T.current_bat_idx(state)
        if nxt is None:
            await query.answer("This 3TC match is over.", show_alert=True)
            return
        if query.from_user.id != state["teams"][nxt]["user_tg"]:
            await query.answer(
                f"{_team_name(state, nxt)} bat next — their captain starts it.",
                show_alert=True)
            return
        state.pop("action_msg_id", None)
        state.pop("over_msg_ids", None)
        T.start_innings(state)
        await query.answer("Let's go.")
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        await cp._ss(context, mid, state, next_action=A_PICK_CIPL_BOWLER)
        await _prompt_bowler(context, mid, state, first=True)


# ════════════════════════════════════════════════════════════════════
# Result
# ════════════════════════════════════════════════════════════════════

# Said when the DB would not take the outcome. The state is deliberately kept,
# so the match is still reachable and /3tcresume can write it again.
_WRITE_FAILED = ("⚠️ <b>The result could not be saved just now.</b>\n"
                 "The match is held exactly as it is — run <code>/3tcresume</code> "
                 "to record it again.")


async def _deliver_scorecard(context, state, card):
    try:
        if not await scorecard_delivery.deliver_card(context.bot, state["chat_id"], card):
            await scorecard_delivery.send_text_fallback(context.bot, state["chat_id"], [card])
    except Exception:
        logger.exception("3TC: delivery failed for match %s", state["match_id"])


async def _finish(context, mid, state):
    """Settle once, then deliver the last innings and podium from committed data."""
    result = await asyncio.to_thread(_write_result, mid, state)
    if not result:
        await _say(context, state, result_card(state))
        await _say(context, state, _WRITE_FAILED)
        return
    try:
        if result.get("cards"):
            cards = result["cards"]
            summary = cards[-1]
            for card in (cards[:-1] if state.get("classic") else cards[-2:-1]):
                await _deliver_scorecard(context, state, card)
            await _say(context, state, result_card(state, result["ranking"]))
            await _deliver_scorecard(context, state, summary)
    finally:
        try:
            cleanup_state(context, mid)
        except Exception:
            logger.exception("3tc: could not clear the state of match %s", mid)


def result_card(state, ranking=None):
    """The final standings. Pure, so a test can read it without Telegram."""
    ranking = ranking or {}
    medals = ("🥇", "🥈", "🥉")
    title = "3TC Classic" if state.get("classic") else "3-TEAM CRICKET"
    lines = [f"🏆 <b>{title} — RESULT</b>", ""]
    for idx, place in T.placements(state).items():
        team = state["teams"][idx]
        lines.append(
            f"{medals[place - 1]} "
            f"<b>{html.escape(team['name'])}</b> "
            f"{team['bat_runs']}/{team['bat_wickets']} ({team['bat_overs']}) "
            f"— {_mention(state, team['user_tg'])}")
    lines += ["", f"<b>{html.escape(str(state.get('result_text') or ''))}</b>"]
    if ranking.get("rated"):
        lines.append("\n📈 <b>Ranked</b> · /rank")
        for idx, info in ranking["by_team"].items():
            points = info["season_points"]
            bonus = f" · +{points} season points" if points else ""
            lines.append(f"{_mention(state, state['teams'][idx]['user_tg'])}  "
                         f"{info['after']} ({info['delta']:+d}){bonus}")
    elif ranking.get("reason") or state.get("unranked"):
        reason = ranking.get("reason") or state.get("unranked_reason") or "practice match"
        lines.append(f"<i>Unranked · {html.escape(reason)}</i>")
    else:
        lines.append("<i>Ranked result pending</i>")
    if ranking:
        lines.append(f"📋 <code>/lastscorecard {state['match_id']}</code>")
    return "\n".join(lines)


def _write_result(mid, state):
    """Return the committed cards, a settled marker, or None for a retry.

    The return value matters. If this fails and the caller clears the state
    anyway, the row stays ``playing`` with nothing behind it: all three captains
    stay blocked by the active-match guards, and neither ``/3tcresume`` nor
    ``/3tcend`` can reach the match to close it. So a failure is reported, the
    state is kept, and ``/3tcresume`` retries the write. A row that has gone
    missing counts as settled — there is nothing left to write, and holding the
    state would block the captains for no one's benefit.
    """
    session = get_session()
    try:
        match = session.get(Match, mid, with_for_update=True)
        if match is None:
            logger.warning("3tc: match %s has no row to record a result on", mid)
            return {"settled": True}
        if match.status not in LIVE_STATUSES:
            # Already settled — by /3tcend, or by an earlier write of this very
            # result. The row is the durable record of how the match ended, and
            # a forfeit must not be rewritten as a played-out result just
            # because a stale checkpoint let play continue past it.
            logger.warning("3tc: match %s is already %s; leaving its recorded "
                           "outcome alone", mid, match.status)
            return {"settled": True}
        match.status = "completed"
        match.completed_at = datetime.utcnow()
        mark_end(match, END_COMPLETED)
        ranked = state.get("standings") or T.compute_standings(state)
        best, second = state["teams"][ranked[0]], state["teams"][ranked[1]]
        match.inn1_runs = best["bat_runs"]
        match.inn1_wickets = best["bat_wickets"]
        match.inn2_runs = second["bat_runs"]
        match.inn2_wickets = second["bat_wickets"]
        win_idx = state.get("winner_team_idx")
        if win_idx is not None:
            match.margin_type = "super_over" if "gold_winner" in state else "runs"
            match.margin_value = max(
                0, best["bat_runs"] - second["bat_runs"])
            # The winner is identified by Telegram id, because a league team's
            # ``team_id`` is a ChallengeTeam, not a user.
            winner = (session.query(User)
                      .filter(User.telegram_id == state["teams"][win_idx]["user_tg"])
                      .first())
            match.winner_id = winner.id if winner else None
        else:
            match.margin_type = "tie"
            match.margin_value = 0
        summary = post_match.process_completed_match(session, match, state=state)
        if not summary or not summary.get("ranked"):
            # A failed savepoint must roll back the finish too, so /3tcresume
            # can retry without losing the rating or moving it twice.
            raise RuntimeError("3TC post-match bookkeeping failed")
        ranking = summary["ranked"]
        if ranking.get("rated"):
            ids = (match.user1_id, match.user2_id, match.user3_id)
            players = ranking["players"]
            ranking["by_team"] = {idx: players.get(ids[idx]) or players[str(ids[idx])]
                                  for idx in T.placements(state)}
        cards = threetc_scorecard.final_cards(state, ranking)
        scorecard_delivery.stage_cards(session, mid, state["chat_id"], cards, keep_existing=True)
        session.commit()
        return {"cards": cards, "ranking": ranking}
    except Exception:
        logger.exception("3tc: could not write the result of match %s", mid)
        session.rollback()
        return None
    finally:
        session.close()


# ════════════════════════════════════════════════════════════════════
# Commands — 3TC has no heartbeat in v1, so resume is manual
# ════════════════════════════════════════════════════════════════════

async def threetc_resume_handler(update: Update, context: ContextTypes.DEFAULT_TYPE,
                                  *, mid=None):
    """Re-present a saved 3TC turn, always in the match's original group."""
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    if mid is None:
        args = getattr(context, "args", None)
        if args:
            mid = cp._parse_match_id(args[0])
            if mid is None:
                await message.reply_text("Use /3tcresume or /3tcresume followed by the match ID.")
                return
            if not is_threetc_state(await cp._gs(context, mid)):
                await message.reply_text("No 3-Team Cricket match found for that ID.")
                return
        else:
            mid = await _match_in_chat(chat.id)
    if mid is None:
        await message.reply_text("No 3-Team Cricket match is running here.")
        return
    lock = get_match_lock(mid)
    try:
        await asyncio.wait_for(lock.acquire(), timeout=cp.RCL_LOCK_TIMEOUT)
    except asyncio.TimeoutError:
        await message.reply_text(f"3TC #{mid} is still finishing a step. Please retry shortly.")
        return
    try:
        state = await cp._gs(context, mid)
        if not is_threetc_state(state):
            await message.reply_text("No 3-Team Cricket match is running here.")
            return
        if side_for_user(state, user.id) is None:
            await message.reply_text("Only a captain in this match can resume it.")
            return
        if await _settled_elsewhere(context, mid):
            await message.reply_text(f"3TC #{mid} is already over.")
            return
        wait = cp._rcl_cooldown_left(context, mid)
        if wait:
            await message.reply_text(f"Please wait {wait}s before resuming 3TC #{mid} again.")
            return
        try:
            if T.is_completed(state):
                # Retry a rolled-back outcome through the same archive/delivery path.
                await _finish(context, mid, state)
                return
            delivered = await _restore_prompt(context, mid, state)
        except Exception:
            logger.exception("3TC recovery failed for match %s", mid)
            delivered = False
        if not delivered:
            context.bot_data.pop(f"rcl_cd_{mid}", None)
            await message.reply_text(f"Could not restore 3TC #{mid}. Please retry /rcl {mid}.")
            return
        if chat.id != state["chat_id"]:
            await message.reply_text(f"3TC #{mid} resumed in that match's chat.")
        else:
            prompt = (state.get("view") or state).get("action_msg_id")
            await message.reply_text(f"🏏 3TC #{mid} · Current turn",
                                     reply_to_message_id=prompt, allow_sending_without_reply=True)
    finally:
        lock.release()


async def _restore_prompt(context, mid, state):
    # Keep the saved message ID. The shared editor replaces a deleted picker
    # and otherwise updates the current one without leaving two live keyboards.
    if state.get("view") is None:
        return await _innings_break(context, mid, state)
    action = state.get("next_action")
    if action == A_PICK_BOWL_APPROACH:
        return await _prompt_bowl_approach(context, mid, state)
    if action == A_PICK_BAT_APPROACH:
        return await _prompt_bat_approach(context, mid, state)
    if action == A_PICK_CIPL_NEW_BATSMAN:
        return await _prompt_new_batsman(context, mid, state)
    if action == A_PICK_CIPL_BOWLER:
        return await _prompt_bowler(context, mid, state, first=True)
    return False


def side_for_user(state, tg_id):
    """The team index this Telegram id captains, or None."""
    for idx, team in enumerate(state.get("teams") or []):
        if team.get("user_tg") == tg_id:
            return idx
    return None


async def threetc_end_handler(update: Update, context: ContextTypes.DEFAULT_TYPE,
                              mid=None):
    """``/3tcend`` — any captain abandons the match.

    ``mid`` is for /endmatch, which has already resolved the match the caller is
    in — and resolves it by *user*, so from a DM it finds the group's match that
    a search of this chat never would. Without it a captain who typed /endmatch
    in the bot's DM was told no 3TC match was running.
    """
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    if mid is None:
        mid = await _match_in_chat(chat.id)
    if mid is None:
        await message.reply_text("No 3-Team Cricket match is running here.")
        return
    async with get_match_lock(mid):
        state = await cp._gs(context, mid)
        if not is_threetc_state(state):
            await message.reply_text("No 3-Team Cricket match is running here.")
            return
        quitter = side_for_user(state, update.effective_user.id)
        if quitter is None:
            await message.reply_text("Only a captain in this match can end it.")
            return
        # Write first, mark second. Marking the state completed before the row
        # is settled would leave a match that no command can reach: the row says
        # "playing" and blocks all three captains, while the state says the
        # match is over and every handler bows out. Failing here changes
        # nothing, so the captain simply runs /3tcend again.
        if not await asyncio.to_thread(_write_forfeit, mid,
                                       update.effective_user.id):
            await message.reply_text(
                "⚠️ <b>That could not be saved just now.</b>\nThe match is "
                "untouched — try <code>/3tcend</code> again in a moment.",
                parse_mode="HTML")
            return
        state["status"] = "abandoned"
        state["next_action"] = A_COMPLETED
        # The row is settled, so the live state MUST go, whatever the telling
        # of it does: cp._gs reconciles against MatchState rather than
        # Match.status, so a state left behind by a failed reply is a match the
        # handlers still believe is live on top of a row that says it is over.
        # Hence finally — and hence only here, after a write that succeeded.
        card = (f"🛑 <b>3TC abandoned.</b> "
                f"{_mention(state, update.effective_user.id)} ended the match."
                f"\n\n{_scoreboard(state)}")
        try:
            # Always tell the chat the match was being played in — ended from a
            # DM (via /endmatch), a reply here alone would leave the other two
            # captains watching a game that is already over.
            if int(state.get("chat_id") or 0) != int(chat.id):
                await _say(context, state, card)
            await message.reply_text(card, parse_mode="HTML",
                                     disable_web_page_preview=True)
        finally:
            try:
                cleanup_state(context, mid)
            except Exception:
                logger.exception("3tc: could not clear the state of match %s", mid)


def _write_forfeit(mid, by_tg_id):
    """Record the abandonment. Returns True once the row is settled.

    Same contract as :func:`_write_result`: the caller must not clear the state
    on a failure, or the match is wedged beyond the reach of every command.
    """
    session = get_session()
    try:
        match = session.get(Match, mid, with_for_update=True)
        if match is None:
            logger.warning("3tc: match %s has no row to record a forfeit on", mid)
            return True
        if match.status not in LIVE_STATUSES:
            return True
        user = (session.query(User)
                .filter(User.telegram_id == by_tg_id).first())
        match.status = "completed"
        match.completed_at = datetime.utcnow()
        match.margin_type = "forfeit"
        match.margin_value = 0
        mark_end(match, END_ENDED_BY_USER, by_user_id=user.id if user else None)
        session.commit()
        return True
    except Exception:
        logger.exception("3tc: could not record the forfeit of match %s", mid)
        session.rollback()
        return False
    finally:
        session.close()


def _row_status(mid):
    """The match row's status, or None when the row is gone. Thread-run."""
    session = get_session()
    try:
        row = session.query(Match.status).filter(Match.id == mid).first()
        return row[0] if row else None
    finally:
        session.close()


async def _settled_elsewhere(context, mid):
    """True when the ROW says this match is over, whatever the state says.

    Every terminal path commits the row before clearing the state, so the two
    can disagree: a cleanup that itself failed, or a process that stopped
    between the two, leaves a live-looking checkpoint over a settled row. The
    state's own ``status`` is no help here — it is precisely the thing that was
    not saved. Without this check a captain's /3tcend could be undone by the
    next pick: play would carry on from the stale checkpoint and the result
    writer would replace the forfeit. Worse, neither /3tcresume nor /3tcend
    could reach the match to put it right, because both look for a live row.

    So the row decides, and the stale checkpoint is cleared here — which is also
    what unblocks the three captains.
    """
    status = await asyncio.to_thread(_row_status, mid)
    if status in LIVE_STATUSES:
        return False
    logger.warning("3tc: match %s has a live state over a %s row — clearing it",
                   mid, status or "missing")
    try:
        cleanup_state(context, mid)
    except Exception:
        logger.exception("3tc: could not clear the stale state of match %s", mid)
    return True


async def live_info_for(context, tg_id):
    """Read the three-team checkpoint even after a restart or during a break."""
    from sqlalchemy import or_

    def find():
        with get_session() as session:
            return (session.query(Match.id)
                    .join(User, or_(User.id == Match.user1_id, User.id == Match.user2_id,
                                    User.id == Match.user3_id))
                    .filter(User.telegram_id == tg_id, Match.match_type == TYPE_THREETC,
                            Match.status.in_(LIVE_STATUSES))
                    .order_by(Match.id.desc()).limit(1).scalar())

    mid = await asyncio.to_thread(find)
    if mid is None:
        return None
    async with get_match_lock(mid):
        state = await cp._gs(context, mid)
        if not is_threetc_state(state) or side_for_user(state, tg_id) is None:
            return None
        if T.is_completed(state):
            return result_card(state) + f"\nUse <code>/rcl {mid}</code> to retry saving."
        view = state.get("view")
        label = (T.classic_label(state) if state.get("classic") else
                 f"3TC · Innings {state['current_innings'] + 1} of 3")
        lines = [f"<b>{label} · #{mid}</b>", _scoreboard(state), ""]
        if state.get("classic"):
            lines.append(html.escape(_classic_roles(state)))
        if not view:
            actor = state["teams"][T.current_bat_idx(state)]["user_tg"]
            action = "start play"
        else:
            if not state.get("classic"):
                lines.append(f"🎳 {html.escape(_bowl_team_label(state))} bowling")
            if view.get("classic_super"):
                lines.append(f"Super Over · {view['total_runs']}/{view['total_wickets']}")
                if view.get("target"):
                    lines.append(f"Target · {view['target']}")
            striker = view["batting_order"][view["striker_idx"]]
            lines.append(f"On strike · {html.escape(striker['name'])}")
            if view.get("last_man"):
                lines.append("Last batter · even runs only")
            step = state.get("next_action")
            batting = step in (A_PICK_BAT_APPROACH, A_PICK_CIPL_NEW_BATSMAN)
            actor = T.batting_captain_tg(state) if batting else T.bowling_captain_tg(state)
            action = {A_PICK_CIPL_BOWLER: "pick a bowler",
                      A_PICK_BOWL_APPROACH: "pick a bowling approach",
                      A_PICK_BAT_APPROACH: "pick a batting approach",
                      A_PICK_CIPL_NEW_BATSMAN: "pick a batter"}.get(step, "play")
        lines += [f"{_mention(state, actor)} to {action}", f"Restore controls · <code>/rcl {mid}</code>"]
        return "\n".join(lines)


async def _match_in_chat(chat_id):
    """The live 3TC match id in this chat, newest first, or None."""
    def query():
        session = get_session()
        try:
            row = (session.query(Match.id)
                   .filter(Match.chat_id == chat_id,
                           Match.match_type == TYPE_THREETC,
                           Match.status.in_(LIVE_STATUSES))
                   .order_by(Match.id.desc())
                   .first())
            return int(row[0]) if row else None
        finally:
            session.close()
    return await asyncio.to_thread(query)


async def noop_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """``tcp_noop`` — the label button on the bowler picker does nothing."""
    try:
        await update.callback_query.answer()
    except Exception:
        pass
