"""Telegram controls for the same official campaigns shown in the MiniApp."""

import asyncio
from datetime import datetime
from html import escape
import logging
import re
from types import SimpleNamespace
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from database import get_session
from models import User
from models_events import StudioEnrollment, StudioGame
from services import cipl_picks as picks, impact_player, match_resolver, rich_message as rich
from services import event_rich as ER
from services.match_state_store import A_INNINGS_BREAK
from services import event_studio as studio, event_studio_play as play
from services.economy_transactions import reserve_miniapp_action
from services.miniapp_buttons import miniapp_button

KINDS = {"eventplay": None, "events": None, "liveevents": "live", "myevents": "joined",
         "moments": "moment", "bossbattles": "boss", "bossbattle": "boss"}

logger = logging.getLogger(__name__)

STALE_TEXT = "This control has expired. Send /events to open it again."
BROKEN_TEXT = "Something went wrong opening that. It has been logged — send /events to try again."


class StaleControl(Exception):
    """The callback data no longer points at anything we can show.

    Raised only where a control is genuinely out of date — truncated or malformed
    data, an index into a list that has since changed, a game row that is gone. It
    is deliberately NOT what a bug in a panel raises: those are logged with their
    traceback instead of being passed off to the player as an expired button.
    """


def _button(label, *parts):
    return InlineKeyboardButton(label, callback_data="ev:" + ":".join(map(str, parts)))


def _part(parts, index, label="control"):
    """One integer out of the callback data, or a stale control."""
    try:
        return int(parts[index])
    except (IndexError, TypeError, ValueError) as exc:
        raise StaleControl(f"callback data has no valid {label} at {index}") from exc


def _when(stamp, zone):
    """An ISO instant as a short local time, for a fixture window."""
    try:
        return datetime.fromisoformat(stamp).astimezone(ZoneInfo(zone)).strftime("%d %b %H:%M")
    except (AttributeError, TypeError, ValueError, ZoneInfoNotFoundError):
        return stamp


def _user(db, telegram_id):
    user = db.scalar(select(User).filter_by(telegram_id=telegram_id))
    if not user or user.needs_debut or user.is_banned:
        raise ValueError("Complete /debut with an active account to play Events.")
    return user


def _list(events, kind=None):
    shown = [event for event in events if kind is None or event["kind"] == kind
             or kind == "joined" and event["joined"]][:12]
    lines = ["Events Hub"]
    buttons = []
    for event in shown:
        availability = event["availability"].capitalize()
        if event["joined"]:
            availability += " · Joined"
        buttons.append([_button(f'{event["name"][:45]} · {availability}', "show", event["id"])])
    if not shown:
        lines.append("There are no published events or campaigns in this section.")
    hub = miniapp_button("Open Events Hub", "events")
    if hub:
        buttons.append([hub])
    return "\n\n".join(lines), buttons


def _match_panel(event, game, state, *, manage=False, button=_button, public_id=None, separate_innings_break=False):
    from handlers import cipl_play as cipl
    from services import cipl_match, match_controls
    from services.bot_captain import difficulty_label
    from services.live_batting_help import manage_batting_button

    header = f'{event["name"]} · {game["home"]} v {game["away"]}'
    round_label = f'Round {game["round"]}' if game["round"] else f'Attempt {game["attempt"]}'
    lines = [f'{round_label} · {event["format"]} · {difficulty_label(state)}']
    identifiers = (event["id"], game["id"], game["version"])
    buttons = []
    tools = []
    score = game.get("score") or {}
    choices = score.get("choices")
    result = game.get("result")
    live_board = bool(state and state.get("event_broadcast") and choices and not result
                      and not game["event_paused"] and game["play_mode"] == "chat")
    text, blocks = "", None

    if state:
        state = {**state, "chat_id": 0, "event_game_version": game["version"]}
        if result and result["kind"] == "completed":
            outcome = play.cricket.presentation_result(state)
            text = cipl._completion_text(state, outcome, cipl.match_result_line(outcome))
        elif not result and choices and not game["event_paused"] and game["play_mode"] == "chat":
            stage = choices["stage"]

            def picked(code):
                return lambda label, value: button(label, "pick", *identifiers, code, value)

            if stage == picks.PICK_ACTION[picks.PICK_BOWLER]:
                text, buttons, blocks = cipl.bowler_prompt(state, picked("b"))
            elif stage == picks.PICK_ACTION[picks.PICK_NEW_BATSMAN]:
                text, buttons = cipl.new_batsman_prompt(state, picked("n"))
            elif stage in (picks.PICK_ACTION[picks.PICK_BAT_APPROACH], picks.PICK_ACTION[picks.PICK_BOWL_APPROACH]):
                batting = stage == picks.PICK_ACTION[picks.PICK_BAT_APPROACH]
                text, buttons, blocks = cipl.approach_prompt(state, batting, picked("a" if batting else "p"))
            if stage == A_INNINGS_BREAK:  # Checkpoints created before chat advanced automatically.
                buttons.append([button("Continue", "pick", *identifiers, "c", 0)])
            if (state["innings"] == 2 and not state.get("event_moment")
                    and not separate_innings_break and cipl_match.balls_bowled(state) == 0):
                break_blocks, break_text = cipl.innings_break_card(state)
                text = f"{break_text}\n\n{text}"
                blocks = break_blocks + (blocks or [])
        if not text:
            text, blocks = cipl._approach_card_renderings(state, ())

    if result:
        if result["kind"] != "completed":
            lines.append(result["kind"].replace("_", " ").capitalize())
            if result.get("winner"):
                lines.append(f'{result["winner"]} won.')
        if result.get("stars") is not None:
            lines.append(f'{result["stars"]} stars')
        if result.get("points") is not None:
            lines.append(f'{result["points"]} points')
        following = next((row for row in event["games"] if row["personal"]
                          and not row.get("result") and row["status"] == "scheduled"), None)
        if following:
            lines.append(f'Next fixture · {following["home"]} v {following["away"]}')
        if any(row["game_id"] == game["id"] and row["status"] == "claimable"
               for row in event.get("rewards") or []):
            lines.append("Reward available in Events Hub.")
    else:
        lines.append(f'Play until {_when(game["cutoff"], event.get("timezone") or "UTC")}')
        if game["event_paused"] or game["status"] == "under_review":
            lines.append(game["status"].replace("_", " ").capitalize())
        elif game["player_paused"]:
            tools.append([button("Resume in chat", "resume", *identifiers)])
        elif game["play_mode"] == "app":
            tools.append([button("Play in chat", "switch", *identifiers)])
        elif choices:
            if state.get("event_impact") and impact_player.cipl_available_to(
                    state, state["bat_team_id"] if choices["role"] == "bat" else state["bowl_team_id"]):
                tools.append([button("🔄 Impact Player", "impact", *identifiers)])
            batting = manage_batting_button(state)
            if batting:
                tools.append([batting])
            tools.append([button("Pause", "pause", *identifiers)])
        if not game["event_paused"] and game["status"] != "under_review":
            tools.append([button("Abandon…", "confirm", *identifiers)])

    for objective in (result or score).get("objectives", []):
        lines.append(f'{objective["title"]} · {objective["measured"]}/{objective["threshold"]}')
    if score.get("moment"):
        moment = score["moment"]
        lines.append(f'Goal {moment["progress"]}/{moment["goal"]} · {moment["balls_left"]} balls left')
    if state:
        tools.extend(cipl._miniapp_row(state) or [])
    tools.append([button("Back to event", "show", event["id"])])
    if manage:
        if state and state.get("event_broadcast"):
            return "\n".join([match_controls.TITLE, header, *lines]), [
                *tools, [button("Back to match", "match", *identifiers[:2])]]
        return match_controls.TITLE, [*tools, [button("Back to match", "match", *identifiers[:2])]]

    if not live_board:
        text = "\n\n".join(filter(None, (text, f"<b>{escape(header)}</b>\n" + "\n".join(map(escape, lines)))))
        if blocks:
            blocks += [rich.heading(header, size=3), *(rich.paragraph(line) for line in lines)]
    if state and state.get("event_super_over_round"):
        label = f'Super Over · Round {state["event_super_over_round"]}'
        text = f"<b>{label}</b>\n{text}"
        if blocks:
            blocks = [rich.heading(label, size=3), *blocks]
    match_id = public_id or f"event-{game['id']}"
    blocks, text = match_controls.attach(
        {"match_id": match_id, "chat_id": 0}, text, blocks, tools,
        fallback_command=f"/eventplay {match_id} manage")
    return text, buttons, blocks


def _impact_panel(user, db, event_id, game_id, version, parts):
    from handlers.cipl_play import _impact_label, _impact_overseas_block, impact_batting_slots

    game, entry, _ = play._ownership(db, user.id, game_id)
    if entry.event_id != event_id or game.status != "in_progress" or game.version != version:
        raise studio.Conflict("This match changed. Reopen the Impact Player picker.")
    state = play._checkpoint(game, entry, user)
    if not state.get("event_impact") or state.get("play_mode") != "chat" or state.get("event_paused"):
        raise ValueError("Impact Player is unavailable on this surface.")
    opts = impact_player.cipl_options(state, entry.team_key, state.get("event_next_action"))
    identifiers = (event_id, game_id, version)
    back = [_button("✖️ Cancel", "match", event_id, game_id)]
    if not opts.get("can_use"):
        return opts["message"], [back]
    title = "🔄 <b>Impact Player</b>"
    side = opts["side"]
    if len(parts) == 4:
        off = [_button(_impact_label(p), "impact", *identifiers, p["roster_id"])
               for p in opts["replaceable_players"]]
        text = (f"{title} — {escape(str(opts['legal_break']))}\n\n"
                f"{_impact_overseas_block(state, side)}Step 1 of 3: who comes <b>off</b>?")
        return text, [*[off[i:i + 2] for i in range(0, len(off), 2)], back], None
    out = _part(parts, 4, "outgoing player")
    outgoing = next((p for p in opts["replaceable_players"] if p["roster_id"] == out), None)
    if outgoing is None:
        raise ValueError("Choose a player from your active XI.")
    legal = impact_player.cipl_incoming_for(state, side, out, opts["incoming_options"])
    if not legal:
        raise ValueError(impact_player.NO_LEGAL_SWAP_MESSAGE)
    recap = f"{title}\n\nOff: <b>{escape(str(outgoing['name']))}</b>\n"
    if len(parts) == 5:
        options = [_button(_impact_label(p), "imp_pos", *identifiers, out, p["roster_id"]) for p in legal]
        text = (recap + _impact_overseas_block(state, side, legal, opts.get("bench_all"))
                + "Step 2 of 3: who comes <b>on</b>?")
    else:
        in_id = _part(parts, 5, "incoming player")
        incoming = next((p for p in legal if p["roster_id"] == in_id), None)
        if incoming is None:
            raise ValueError("Choose an eligible substitute.")
        name = escape(str(incoming["name"]))
        when = "bats" if side == "bat" else "bats next innings"
        text = f"{recap}On: <b>{name}</b>\n\nStep 3 of 3: where {when} <b>{name}</b>?"
        options = [_button(f"#{slot + 1} · {label}", "imp_use", *identifiers, out, in_id, slot)
                   for slot, label in impact_batting_slots(state, side, out)]
    return text, [*[options[i:i + 2] for i in range(0, len(options), 2)], back], None


def _batting_panel(db, user, event_id, game_id, version, parts):
    from handlers.live_batting import _menu
    from services import live_batting

    game, entry, _ = play._ownership(db, user.id, game_id)
    if entry.event_id != event_id or game.status != "in_progress" or game.version != version:
        raise studio.Conflict("This match changed. Reopen Manage batting.")
    state = play._checkpoint(game, entry, user)
    if (state.get("event_paused") or state.get("play_mode") != "chat"
            or state["bat_team_id"] != entry.team_key):
        raise ValueError("Only the batting captain can change batting on the active play surface.")
    options = live_batting.options(state, state["event_next_action"], can_control=True)
    if not options["canManage"]:
        raise ValueError(options["message"])
    action = parts[4]
    if action in ("r", "o"):
        first, second = _part(parts, 5, "player"), _part(parts, 6, "player")
        data = {"token": options["token"]}
        if action == "r":
            kind = "retire_batsman"
            data.update(outRosterId=first, inRosterId=second)
        else:
            kind = "live_batting_order"
            ids = [p["id"] for p in options["waiting"]]
            if min(first, second) < 0 or max(first, second) >= len(ids) or abs(first - second) != 1:
                raise ValueError("Invalid batting position.")
            ids[first], ids[second] = ids[second], ids[first]
            data["rosterIds"] = ids
        play.change_batting(db, user, game_id, version, kind, data, source="chat")
        if game.status != "in_progress":
            return None
        options = live_batting.options(game.state, game.state["event_next_action"], can_control=True)

    def control(label, step, *values):
        if step == "x":
            return _button(label, "match", event_id, game_id)
        return _button(label, "bat", event_id, game_id, game.version, step, *values[1:])

    outgoing = _part(parts, 5, "player") if action == "p" else None
    text, markup = _menu(game_id, options, outgoing=outgoing, button=control)
    return text, [list(row) for row in markup.inline_keyboard], None


def _setup_panel(event_id, game_id, previous, setup, selected):
    from handlers.challenge import (
        _challenge_xi_player_keyboard, start_match_buttons, toss_call_buttons, toss_decision_buttons,
    )
    from services.xi_rules import _category_is_keeper

    identifiers = (event_id, game_id, previous)
    lines = [f'<b>{escape(setup["team"])} v {escape(setup["opponent"])}</b>',
             escape(" · ".join(filter(None, (setup["format"], setup["pitch"] + " pitch",
                                               setup["venue"], setup["weather"], setup["difficulty"])))),
             f'Start by {escape(_when(setup["cutoff"], setup["timezone"]))}']

    def control(label, action, *values):
        return _button(label, action, *identifiers, *values)

    toss = setup["toss"]
    if not toss:
        lines[:0] = ["🪙 <b>TOSS</b>", "Call the coin."]
        buttons = toss_call_buttons(lambda label, call: control(label, "coin", call))
    elif not toss["decision"]:
        lines = [f'🪙 The coin lands on <b>{toss["coin"].upper()}</b> — you called '
                 f'<b>{toss["call"].upper()}</b>.', "", "🏆 You won the toss. Choose:"]
        buttons = toss_decision_buttons(lambda label, decision: control(label, "elect", decision))
    else:
        winner = setup["team"] if toss["human_won"] else setup["opponent"]
        decision = toss["decision"].upper()
        lines.append(f'🪙 <b>Toss:</b> {escape(winner)} won and elected to <b>{decision}</b>.')
        squad = {p["roster_id"]: p for p in setup["squad"]}
        confirmed = setup["confirmed_xi"]
        if confirmed:
            lines.insert(0, "🏏 <b>MATCH READY!</b>\n")
            lines.append("\n<b>Playing XI</b>")
            buttons = start_match_buttons(lambda label: control(label, "launch"))
            if not setup["fixed_xi"]:
                buttons.append([control("✏️ Edit XI", "xe")])
        else:
            lines.append(f'\n🏏 <b>{escape(setup["team"])} Playing XI Selection</b>')
            if setup["fixed_xi"]:
                selected = setup["default_xi"]
                buttons = [[control("✅ Confirm XI", "xc")]]
            else:
                lines.append("Tap a player to add/remove, or reply with their numbers "
                             "(e.g. <code>1 2 3 4 5 6 7 8 9 10 11</code>).")
                players = [SimpleNamespace(id=p["roster_id"], name=p["name"]) for p in squad.values()]
                actions = {"pick": "xp", "clear": "xz", "confirm": "xc", "useprev": "xq"}
                keyboard = _challenge_xi_player_keyboard(None, None, players, selected,
                    saved_available=True, saved_label="⚡ Use suggested XI",
                    button=lambda label, action, *values: control(label, actions[action], *values))
                buttons = [list(row) for row in keyboard.inline_keyboard]
            playing = [squad[rid] for rid in selected if rid in squad]
            keepers = sum(_category_is_keeper(p["category"]) for p in playing)
            bowlers = sum(p["category"] in ("Bowler", "All-rounder") for p in playing)
            overseas = sum(bool(p["is_overseas"]) for p in playing)
            lower, upper = setup["min_overseas"], setup["max_overseas"]
            checks = [(keepers >= 1, f"1 Wicket Keeper ({keepers}/1)"),
                      (bowlers >= 5, f"At least 5 Bowling Options ({bowlers}/5)")]
            if lower > 0 or upper < 11:
                checks.append((lower <= overseas <= upper, f"Overseas ✈️ {overseas} (min {lower} / max {upper})"))
            lines += [f'\n<b>Selected:</b> {len(playing)}/11', "<b>Rules:</b>",
                      *(f'{"✅" if met else "⬜"} {label}' for met, label in checks),
                      "• Selection order becomes batting order", "\n<b>Batting order:</b>"]
        lines.extend(f'{pos}. {escape(squad[rid]["name"])}' for pos, rid in enumerate(confirmed or selected, 1)
                     if rid in squad)
    buttons.append([_button("Back to event", "show", event_id)])
    lines.extend(f'{escape(goal["title"])} · {goal["threshold"]}' for goal in setup["objectives"])
    return "\n".join(lines), buttons, None


def _event_panel(event):
    event_id = event["id"]
    lines = [event["name"], f'{event["format"]} · {event["availability"].capitalize()}']
    buttons = []
    if event["description"]:
        lines.append(event["description"][:600])
    if not event["joined"] and event.get("entry_requirement"):
        lines.append(f'Entry · {event["entry_requirement"]}')
    if event.get("moment"):
        moment = event["moment"]
        lines.append(f'Start at {moment["start_runs"]}/{moment["start_wickets"]} after {moment["start_over"]} overs.')
        if moment["goal_type"] == "chase":
            goal = (f'Chase {moment["goal"]} runs' if moment["side"] == "bat"
                    else f'Defend the target of {moment["target"]}')
        else:
            units = "runs" if moment["side"] == "bat" else "wickets"
            goal = f'Goal: {moment["goal"]} {units}'
        lines.append(f'{goal} in {moment["overs"]} overs.')
    if event["chapter"].get("name"):
        lines.append(f'{event["chapter"]["name"]} · Moment {event["chapter"]["position"]}')
    if event.get("chapter_lock"):
        lines.append(event["chapter_lock"])
    if event["boss_goal"]:
        lines.append(f'{event["boss_goal"]["winners"]}/{event["boss_goal"]["target"]} distinct boss winners')
    if not event["joined"] and event["can_join"]:
        lines.append("Your team and track are locked on joining. Choose a track.")
        for mode in event["modes"]:
            lines.append("Join Team uses the published franchise squad." if mode == "tournament_team" else
                         "Join Own Roster uses your eligible player cards.")
            buttons.append([_button("Join Team" if mode == "tournament_team" else "Join Own Roster",
                                    "teams", event_id, mode)])
    if event["joined"]:
        lines.append(event["team"])
        personal = [game for game in event.get("games", []) if game["personal"]]
        if event["attempt_limit"] is not None:
            lines.append(f'{event["attempts_used"]}/{event["attempt_limit"]} attempts used · Best stars {event["best_stars"]}')
            if event["can_attempt"]:
                buttons.append([_button("Start official attempt" if event["moment"] else "Match setup",
                                        "attempt" if event["moment"] else "setup", event_id, 0, len(personal))])
        zone = event.get("timezone") or "UTC"
        upcoming = []
        for game in personal[-20:]:
            kind = game["status"]
            label = f'Round {game["round"]}' if game["round"] else f'Attempt {game["attempt"]}'
            if kind in ("in_progress", "grace", "under_review", "paused"):
                buttons.append([_button("Resume official match", "match", event_id, game["id"])])
            elif game["can_start"]:
                buttons.append([_button(f'Set up round {game["round"]}', "setup", event_id, game["id"], 0)])
            elif game.get("result"):
                buttons.append([_button(f'{label} · {kind.replace("_", " ").capitalize()}', "match", event_id, game["id"])])
            else:
                # Scheduled but not open yet, or a playoff slot still waiting on an
                # earlier result. It has no result to show and cannot be started, but
                # the player should still see that it is coming and when.
                upcoming.append((label, game))
        if upcoming:
            lines.append("Upcoming fixtures")
            for label, game in upcoming[:6]:
                sides = (f'{game["home"]} v {game["away"]}' if game["home"] and game["away"]
                         else "Opponent decided by an earlier result")
                lines.append(f'{label} · {sides}\nOpens {_when(game["opens_at"], zone)}'
                             f' · Deadline {_when(game.get("deadline") or game["cutoff"], zone)}')
        if event.get("objectives"):
            lines.append("Objectives\n" + "\n".join(
                f'{row["title"]} · {row["threshold"]}' for row in event["objectives"][:5]))
        rewards = event.get("rewards") or []
        claimable = sum(reward["status"] == "claimable" for reward in rewards)
        if event.get("table"):
            buttons.append([_button("Personal standings", "table", event_id)])
        if event["kind"] == "live":
            buttons.append([_button("Fixtures & scorecards", "fixtures", event_id)])
        buttons.append([_button("Objectives", "objectives", event_id), _button("Stats", "stats", event_id),
                        _button("Rewards", "rewards", event_id)])
        if claimable:
            buttons.append([_button(f"Claim rewards ({claimable})", "claim", event_id)])
        if event["trophy"]:
            lines.append(event["trophy"])
    hub = miniapp_button("Open in MiniApp", f"events_{event_id}")
    if hub:
        buttons.append([hub])
    buttons.append([_button("All events", "list")])
    return "\n\n".join(lines), buttons


def _progress_panel(db, user, event, section):
    event_id = event["id"]
    buttons = [[_button("Back to event", "show", event_id)]]
    blocks = [ER.title(event["name"])]
    if section == "table":
        blocks.append(rich.heading("Personal standings"))
        blocks.append(ER.grid(["#", "Team", "P", "W", "L", "T", "Pts", "NRR"],
            [[index, ER.name(row["name"], 28), row["played"], row["won"], row["lost"], row["tied"],
              row["points"], f'{row["nrr"]:+.3f}'] for index, row in enumerate(event["table"], 1)]))
    elif section == "rewards":
        blocks.append(rich.heading("Rewards"))
        milestones = event.get("milestones", [])
        if milestones:
            blocks.append(ER.grid(["Stars", "Free", "Diamond"], [
                [row["stars"], ER.assets(row.get("free")), ER.assets(row.get("diamond"))] for row in milestones[:8]]))
        if event["rewards"]:
            blocks.append(ER.grid(["Earned reward", "Status"], [
                [ER.assets(row["assets"]), row["status"].title()] for row in event["rewards"][-10:]]))
        if not event["rewards"]:
            blocks.append(rich.paragraph("Earned wallet rewards will appear here."))
        if any(row["status"] == "claimable" for row in event["rewards"]):
            buttons.insert(0, [_button("Claim all", "claim", event_id)])
    elif section == "objectives":
        blocks.append(rich.heading("Per-match objectives"))
        blocks.append(ER.label("Earned stars", event["total_stars"]))
        for game in [game for game in event["games"] if game["personal"]][-5:]:
            status = game.get("result") or game.get("score") or {}
            data = status.get("objectives", [])
            if data:
                blocks.append(rich.details(f'Round {game["round"]}' if game["round"] else f'Attempt {game["attempt"]}', [
                    rich.paragraph([rich.bold(row["title"]), "  ",
                        ER.bar(float(row["measured"]) / max(1, float(row["threshold"]))),
                        f' {row["measured"]}/{row["threshold"]} · 1 ★']) for row in data[:6]], is_open=True))
        if len(blocks) == 3:
            blocks.append(ER.grid(["Objective", "Target", "Stars"],
                                  [[row["title"], row["threshold"], 1] for row in event.get("objectives", [])[:8]]))
    else:
        data = play.progression(db, user, event_id)
        blocks.append(rich.heading("Track leaderboard"))
        if data["leaderboard"]:
            blocks.append(ER.grid(["#", "Manager", "Wins", "Stars"], [
                [row["rank"], ER.name(row["name"]), row["wins"], row["stars"]] for row in data["leaderboard"][:10]]))
        else:
            blocks.append(rich.paragraph("Official results will appear here."))
        stats = data["stats"]
        if stats:
            if stats["batting"]:
                blocks.append(ER.grid(["Batter", "Runs", "Average", "Strike rate"], [
                    [ER.name(row["name"]), row["runs"], row["average"], row["strike_rate"]] for row in stats["batting"][:5]]))
            if stats["bowling"]:
                blocks.append(ER.grid(["Bowler", "Wickets", "Overs", "Economy"], [
                    [ER.name(row["name"]), row["wickets"], row["overs"], row["economy"]] for row in stats["bowling"][:5]]))
    return ER.panel(blocks, buttons)


def _dispatch(telegram_id, parts=None, kind=None, drafts=None, delivery=None):
    with get_session() as db:
        user = _user(db, telegram_id)
        now = datetime.utcnow()
        if parts is None or parts[0] == "list":
            return _list(play.list_events(db, user, now), kind)
        action = parts[0]
        if action in ("join", "launch", "attempt", "abandon", "claim"):
            delay = reserve_miniapp_action(db, user)
            if delay:
                raise ValueError(f"Try again in {delay}s.")
            db.commit()
        event_id = _part(parts, 1, "event id")
        game_id = None
        if action in ("show", "teams", "team_preview", "join"):
            event, config = play._published(db, event_id)
            if config["kind"] == "live":
                from handlers.event_competitions import _enroll_panel, _open_enrollment, event_panel

                if config.get("objective_scope") == "tournament":
                    return event_panel(db, user, event_id, now)
                if not play._enrollment(db, event_id, user.id):
                    if action == "show":
                        return _open_enrollment(db, user, event_id, now, private=True)
                    index = _part(parts, 3, "team index") if action != "teams" else 0
                    step = {"teams": "teams", "team_preview": "selected", "join": "review"}[action]
                    return _enroll_panel(db, user, event, config, now, parts[2], step, index)
                if action == "join":
                    action = "show"
        if action == "join":
            event = play.detail(db, user, event_id, now)
            choice = _part(parts, 3, "team")
            if not 0 <= choice < len(event["teams"]):
                raise StaleControl("team index is outside the published team list")
            team = event["teams"][choice]["key"]
            play.join(db, user, event_id, team, parts[2], now)
        elif action in ("setup", "coin", "elect", "xp", "xc", "xq", "xz", "xe", "xn", "launch",
                        "order", "xi", "quick", "captains", "captain"):
            game_id, previous = _part(parts, 2, "game id"), _part(parts, 3, "attempt")
            options = {"call": parts[4]} if action == "coin" else {}
            if action == "elect":
                options["decision"] = parts[4]
            elif action == "xe":
                options["edit"] = True
            setup = play.setup_fixture(db, user, event_id, game_id, previous, now, **options)
            if drafts is None:
                drafts = {}
            key = f"{event_id}:{game_id}:{previous}"
            selected = drafts.get(key, [])
            if setup["editing_xi"]:
                selected = drafts[key] = setup["editing_xi"]
            if action in ("xp", "xc", "xq", "xz", "xn") and setup["toss"] and setup["toss"]["decision"] and not setup["confirmed_xi"]:
                squad = [p["roster_id"] for p in setup["squad"]]
                selected = [rid for rid in selected if rid in squad]
                if action == "xp" and not setup["fixed_xi"]:
                    rid = _part(parts, 4, "player")
                    if rid not in squad:
                        raise ValueError("Choose an available player.")
                    if rid in selected:
                        selected.remove(rid)
                    elif len(selected) < 11:
                        selected.append(rid)
                    else:
                        raise ValueError("You already have 11 players. Remove one first.")
                elif action == "xz" and not setup["fixed_xi"]:
                    selected = []
                elif action == "xn" and not setup["fixed_xi"]:
                    numbers = [int(number) for number in parts[4:]]
                    if len(numbers) > 11 or len(set(numbers)) != len(numbers):
                        raise ValueError("Choose up to 11 different player numbers.")
                    if any(number < 1 or number > len(squad) for number in numbers):
                        raise ValueError(f"Choose player numbers from 1 to {len(squad)}.")
                    selected = [squad[number - 1] for number in numbers]
                elif action in ("xc", "xq"):
                    if action == "xq" or setup["fixed_xi"]:
                        selected = setup["default_xi"]
                    setup = play.setup_fixture(db, user, event_id, game_id, previous, now, xi=selected)
                drafts[key] = selected
            if action != "launch" or not setup["confirmed_xi"]:
                db.commit()
                return _setup_panel(event_id, game_id, previous, setup, selected)
            launch = {"require_toss": True, "require_confirmed": True}
            if game_id:
                game_id = play.start_fixture(db, user, game_id, None, **launch).id
            else:
                game_id = play.start_attempt(db, user, event_id, previous, **launch).id
            drafts.pop(key, None)
        elif action == "attempt":
            game_id = play.start_attempt(db, user, event_id, int(parts[3]), require_toss=True).id
        elif action == "pick":
            codes = {"c": "continue", "b": picks.PICK_BOWLER, "p": picks.PICK_BOWL_APPROACH,
                     "a": picks.PICK_BAT_APPROACH, "n": picks.PICK_NEW_BATSMAN}
            if len(parts) < 5 or parts[4] not in codes:
                raise StaleControl(f"unknown pick code in {parts!r}")
            kind = codes[parts[4]]
            try:
                game_id = play.submit_pick(db, user, int(parts[2]), int(parts[3]),
                                           kind, int(parts[5]), source="chat").id
            except studio.ExecutionUnavailable as exc:
                db.commit()
                raise ValueError(str(exc)) from exc
        elif action in ("pause", "resume", "switch"):
            game_id = play.set_play_state(db, user, int(parts[2]), int(parts[3]), action, "chat").id
        elif action in ("impact", "imp_pos"):
            return _impact_panel(user, db, event_id, int(parts[2]), int(parts[3]), parts)
        elif action == "bat":
            game_id, version = _part(parts, 2, "game id"), _part(parts, 3, "version")
            panel = _batting_panel(db, user, event_id, game_id, version, parts)
            db.commit()
            if panel:
                return panel
        elif action == "imp_use":
            position = int(parts[6]) if len(parts) > 6 else None
            game_id = play.use_impact(db, user, int(parts[2]), int(parts[3]),
                                      int(parts[5]), int(parts[4]), position, source="chat").id
        elif action == "abandon":
            game_id = play.abandon(db, user, int(parts[2]), int(parts[3])).id
        elif action == "claim":
            play.claim(db, user, event_id, None, now)
        db.commit()
        event = play.detail(db, user, event_id, datetime.utcnow())
        if action in ("teams", "team_preview") and not event["joined"] and event["can_join"] and parts[2] in event["modes"]:
            mode = parts[2]
            config = play._published(db, event_id)[1]
            if action == "team_preview":
                idx = _part(parts, 3, "team index")
                if not 0 <= idx < len(event["teams"]):
                    raise StaleControl("team index is outside the published team list")
                team = config["snapshot"][event["teams"][idx]["key"]]
                blocks = [ER.title(team["name"])]
                if event.get("entry_requirement"):
                    blocks.append(ER.label("Entry", event["entry_requirement"]))
                if team.get("logo_url"):
                    blocks.insert(0, ER.photo(team["logo_url"]))
                if mode == "tournament_team":
                    blocks.append(ER.grid(["Published player", "Role", "OVR"], [
                        [ER.name(row["name"], 32), row["category"], row["rating"]] for row in team["default_xi"]]))
                else:
                    blocks.append(rich.paragraph("You represent this franchise with your eligible roster cards."))
                blocks.append(rich.paragraph("Your choice is fixed for this campaign."))
                return ER.panel(blocks, [[_button("Confirm franchise", "join", event_id, mode, idx)],
                                        [_button("Back", "teams", event_id, mode)]])
            buttons = [[_button(ER.name(team["name"], 36), "team_preview", event_id, mode, idx)]
                       for idx, team in enumerate(event["teams"])]
            buttons.append([_button("Back", "show", event_id)])
            return ER.panel([ER.title(event["name"]), rich.heading("Choose your franchise"),
                             rich.paragraph("Review the franchise before confirming enrollment.")], buttons)
        if action in ("match", "confirm", "timeout", "manage"):
            game_id = _part(parts, 2, "game id")
        if action in ("stats", "fixtures") and event["joined"] and event["kind"] == "live":
            from handlers import event_competitions, event_statistics

            return event_statistics.render(db, user, True, event_competitions._button, event_id,
                                           tab="x" if action == "fixtures" else "b")
        if action in ("table", "stats", "rewards", "objectives") and event["joined"]:
            return _progress_panel(db, user, event, action)
        if game_id:
            game = next((game for game in event.get("games", []) if game["id"] == game_id and game["personal"]), None)
            if not game:
                raise ValueError("Match is unavailable.")
            if action == "timeout" and (game["version"] != _part(parts, 3, "version")
                                        or game["play_mode"] != "chat" or game["event_paused"]):
                return None
            if action == "confirm":
                return ("Abandon this official game? The result is permanent and no reward will be earned.",
                        [[_button("Confirm abandon", "abandon", event_id, game_id, _part(parts, 3, "version"))],
                         [_button("Resume", "match", event_id, game_id)]])
            row = db.get(StudioGame, game_id)
            if row is None:
                raise StaleControl(f"game {game_id} is no longer in the database")
            state = row.state
            if game["score"] and state and not state.get("event_next_action"):
                entry = db.get(StudioEnrollment, row.enrollment_id)
                state = play._checkpoint(row, entry, user)
            if delivery is not None and state and event["kind"] == "live" and action != "manage":
                from services.event_studio_broadcast import MatchPicker

                delivery.append(MatchPicker.from_state("campaign", row.id, row.version, state, bool(game["result"])))
            return _match_panel(event, game, state, manage=action == "manage",
                                separate_innings_break=bool(delivery and state.get("event_last_over")))
        return _event_panel(event)


async def command(update, context):
    if update.effective_chat.type != "private":
        hub = miniapp_button("Open Events Hub", "events", is_private=False)
        await update.effective_message.reply_text(
            "Open the Events Hub or send /events to the bot in a private chat.",
            reply_markup=InlineKeyboardMarkup([[hub]]) if hub else None)
        return
    name = update.effective_message.text.split()[0].split("@")[0][1:].lower()
    if name == "eventplay":
        args = getattr(context, "args", None) or []
        action = "manage" if len(args) > 1 and args[1].lower() == "manage" else "match"
        if await handle_match_command(update, context, action):
            return
        if not args:
            from models_events import StudioParticipant

            def shared_entry():
                with get_session() as db:
                    user = _user(db, update.effective_user.id)
                    return db.scalar(select(StudioParticipant.id).filter_by(user_id=user.id).limit(1))

            try:
                if await asyncio.to_thread(shared_entry):
                    from handlers.event_competitions import _show
                    await _show(update, context, ["joined", str(update.effective_user.id), "play"])
                    return
            except ValueError as exc:
                await update.effective_message.reply_text(str(exc))
                return
    try:
        text, buttons, *render = await asyncio.to_thread(_dispatch, update.effective_user.id, kind=KINDS.get(name))
    except ValueError as exc:
        text, buttons, render = str(exc), [], []
    except StaleControl as exc:
        logger.info("events: stale control for %s: %s", update.effective_user.id, exc)
        text, buttons, render = STALE_TEXT, [], []
    except Exception:
        logger.exception("events: could not render /%s for %s", name, update.effective_user.id)
        text, buttons, render = BROKEN_TEXT, [], []
    markup = InlineKeyboardMarkup(buttons) if buttons else None
    await rich.reply_rich(update.effective_message, render[0] if render else ER.from_html(escape(text)),
                           text if render else escape(text), reply_markup=markup)


#: A paused fixture is re-presented by /continue, not by /rcl — the same split
#: the ordinary path has, where a paused match leaves ``ms_*`` and /rcl points
#: at /saved.
PAUSED_TEXT = "This official fixture is paused — /continue resumes it."


def _target_match(telegram_id, game_id, action):
    with get_session() as db:
        user = _user(db, telegram_id)
        owned = play.owned_game(db, user, game_id)
        if owned is None:
            raise ValueError("Match is unavailable.")
        game, entry = owned
        event_id, version = entry.event_id, game.version
        if action == "recover" and (game.state or {}).get("event_paused"):
            raise ValueError(PAUSED_TEXT)
        if action in ("pause", "resume", "chat", "app"):
            source = "app" if action == "app" else "chat"
            play.set_play_state(db, user, game_id, version,
                                "switch" if action in ("app", "chat") else action, source)
            db.commit()
        return event_id, version


#: Which screen each match command opens. Anything unlisted re-presents the
#: current picker, which is what "recover" (/rcl, /resume) wants. ``impact`` and
#: ``bat`` have to be named here or they fall through to the match panel and the
#: command silently does nothing.
_PANEL_ACTION = {"clear": "confirm", "manage": "manage", "impact": "impact", "bat": "bat"}

#: Extra callback parts a screen needs to open at its first step. ``bat`` has
#: steps (``n`` opens the menu, ``r``/``o`` act), so the command has to name one
#: — the same ``n`` the "🏏 Manage batting" button sends.
_PANEL_EXTRA = {"bat": ("n",)}


async def handle_match_command(update, context, action, *, auto=False):
    """Serve a match command against a Live Event match, or decline it.

    Returns True when this handled the command, so callers can fall through to
    the ordinary ``Match``-table path.

    A typed token — ``/pause event-12``, ``/impact competition-7`` — always wins.
    With ``auto=True`` a *bare* command also finds the caller's live fixture, so
    nobody has to know their fixture id. Callers pass ``auto=True`` only after
    their own in-chat lookup came up empty: that is what keeps an ordinary match
    in this chat ahead of a Live Event fixture somewhere else.
    """
    args = getattr(context, "args", None)
    key = args[0] if isinstance(args, (list, tuple)) and args else ""
    parsed = match_resolver.parse_token(key)
    if parsed and parsed[0] == match_resolver.NS_MATCH:
        return False                      # a plain match id is not ours
    if parsed:
        namespace, game_id = parsed
    else:
        # Unparseable text is somebody else's argument, so only a genuinely
        # bare command may be auto-detected.
        if key or not auto:
            return False
        ref = await match_resolver.aevent_fallback(
            update.effective_user.id, chat_id=update.effective_chat.id, with_state=False)
        if ref is None:
            return False
        namespace, game_id = ref.namespace, ref.id
    if namespace == match_resolver.NS_COMPETITION:
        from handlers.event_competitions import match_command
        await match_command(update, context, game_id, action)
        return True
    if update.effective_chat.type != "private":
        await update.effective_message.reply_text("Open the official match in a private chat.")
        return True
    try:
        event_id, version = await asyncio.to_thread(_target_match, update.effective_user.id, game_id, action)
        panel_action = _PANEL_ACTION.get(action, "match")
        parts = [panel_action, str(event_id), str(game_id), str(version),
                 *_PANEL_EXTRA.get(action, ())]
        delivery = []
        panel = await asyncio.to_thread(_dispatch, update.effective_user.id, parts, delivery=delivery)
        text, buttons, *render = panel
        markup = InlineKeyboardMarkup(buttons) if buttons else None
        if delivery:
            from services import event_studio_broadcast as broadcast

            await broadcast.present_picker(context.bot, update.effective_chat.id, delivery[0], text, buttons,
                                           render[0] if render and render[0] else ER.from_html(text))
        elif render:
            await rich.send_rich_message(context.bot, update.effective_chat.id, render[0], text, reply_markup=markup)
        else:
            await update.effective_message.reply_text(text, reply_markup=markup)
    except ValueError as exc:
        await update.effective_message.reply_text(str(exc))
    except (StaleControl, IndexError) as exc:
        logger.info("events: stale match control for %s: %s", update.effective_user.id, exc)
        await update.effective_message.reply_text(STALE_TEXT)
    except Exception:
        logger.exception("events: could not open match %s for %s", game_id, update.effective_user.id)
        await update.effective_message.reply_text(BROKEN_TEXT)
    return True


async def send_timeout_prompt(bot, telegram_id, event_id, game_id, version):
    try:
        delivery = []
        panel = await asyncio.to_thread(
            _dispatch, telegram_id, ["timeout", str(event_id), str(game_id), str(version)], delivery=delivery)
        if panel:
            text, buttons, *render = panel
            if delivery:
                from services import event_studio_broadcast as broadcast

                await broadcast.present_picker(bot, telegram_id, delivery[0], text, buttons,
                                               render[0] if render and render[0] else ER.from_html(text))
            else:
                await rich.send_rich_message(bot, telegram_id, render[0] if render else None, text,
                                             reply_markup=InlineKeyboardMarkup(buttons) if buttons else None)
    except Exception:
        logger.exception("events: could not refresh the chat picker for match %s", game_id)


async def callback(update, context):
    query = update.callback_query
    if update.effective_chat is None or update.effective_chat.type != "private":
        await query.answer("Use /events in private chat.", show_alert=True)
        return
    await query.answer()
    parts = query.data.split(":")[1:]
    toss = parts[0] == "coin"
    toss_key = (query.message.chat_id, query.message.message_id) if toss else None
    flipping = context.user_data.setdefault("event_flips", set())
    if toss and toss_key in flipping:
        return
    if toss:
        flipping.add(toss_key)
    try:
        delivery = []
        try:
            panel = await asyncio.to_thread(_dispatch, update.effective_user.id, parts,
                                            drafts=context.user_data.setdefault("event_xi", {}), delivery=delivery)
        except studio.Conflict:
            if parts[0] not in ("pick", "pause", "resume", "switch", "bat", "imp_use"):
                raise
            panel = await asyncio.to_thread(_dispatch, update.effective_user.id,
                                            ["match", *parts[1:3]], delivery=delivery)
        text, buttons, *render = panel
        if delivery:
            from services import event_studio_broadcast as broadcast

            await broadcast.present_picker(context.bot, query.message.chat_id, delivery[0], text, buttons,
                                           render[0] if render and render[0] else ER.from_html(text),
                                           source_id=query.message.message_id, replace_source=parts[0] == "launch")
            return
        if toss:
            from services.match_broadcast import animate_coin_toss, reveal_toss_result
            markup = InlineKeyboardMarkup(buttons)
            await animate_coin_toss(lambda frame: query.edit_message_text(frame, parse_mode="HTML"))
            if not await reveal_toss_result(lambda: rich.edit_rich(
                    query, render[0] if render and render[0] else ER.from_html(text), text, reply_markup=markup)):
                await rich.reply_rich(query.message, ER.from_html(text), text, reply_markup=markup)
            return
    except ValueError as exc:
        await query.message.reply_text(str(exc))
        return
    except StaleControl as exc:
        logger.info("events: stale control %r for %s: %s", query.data, update.effective_user.id, exc)
        await query.message.reply_text(STALE_TEXT)
        return
    except Exception:
        # A panel that fails to render is a bug here, not a button the player sat on
        # too long. Record it with its traceback and say so, rather than quietly
        # blaming the control and leaving nothing to debug from.
        logger.exception("events: could not render %r for %s", query.data, update.effective_user.id)
        await query.message.reply_text(BROKEN_TEXT)
        return
    finally:
        if toss:
            flipping.discard(toss_key)
    markup = InlineKeyboardMarkup(buttons) if buttons else None
    fallback = text if render else escape(text)
    blocks = render[0] if render and render[0] else ER.from_html(fallback)
    if not await rich.edit_rich(query, blocks, fallback, reply_markup=markup):
        await rich.reply_rich(query.message, blocks, fallback, reply_markup=markup)


async def quickselect_reply(update, context):
    """Route a reply to a numbered Event Studio XI picker."""
    message = update.effective_message
    chat = update.effective_chat
    if chat is None or chat.type != "private":
        return False
    target = getattr(message, "reply_to_message", None)
    markup = getattr(target, "reply_markup", None)
    if not markup:
        return False
    data = next((button.callback_data for row in markup.inline_keyboard for button in row
                 if (button.callback_data or "").startswith("ev:xp:")), None)
    tokens = re.split(r"[\s,]+", (message.text or "").strip())
    if not data or len(tokens) < 2 or not all(token.isdecimal() for token in tokens):
        return False
    try:
        parts = ["xn", *data.split(":")[2:5], *tokens]
        text, buttons, _ = await asyncio.to_thread(
            _dispatch, update.effective_user.id, parts, drafts=context.user_data.setdefault("event_xi", {}))
        await message.reply_text(text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode="HTML")
    except ValueError as exc:
        await message.reply_text(str(exc))
    return True
