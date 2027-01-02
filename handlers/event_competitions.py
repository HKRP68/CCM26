"""Telegram browser, shared group lobby and fixture views for Live Events."""

import asyncio
from base64 import urlsafe_b64encode
from datetime import datetime
from hmac import compare_digest, digest as hmac_digest
from html import escape
import re
from secrets import token_bytes, token_hex
import logging
from weakref import WeakKeyDictionary

from sqlalchemy import or_, select, update as sql_update
from telegram import ForceReply, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden
from telegram.ext import ApplicationHandlerStop

from database import get_session
from models_events import (
    StudioCompetition, StudioCompetitionReward, StudioEnrollment, StudioFixture, StudioFixtureResult,
    StudioEvent, StudioMatchPicker, StudioParticipant, StudioStarClaim, StudioTelegramTutorial,
)
from handlers import event_onboarding as onboarding
from services import cipl_picks as picks, event_studio as studio, event_studio_competition as play
from services import event_studio_broadcast as broadcast
from services import event_studio_objectives as goals, event_studio_play as legacy, rich_message as rich
from services import event_studio_seats as seats
from services.command_catalog import EVENT_STATISTICS_HELP
from services.economy_transactions import reserve_miniapp_action
from services import event_rich as ER, event_studio_stats as statistics
from services.miniapp_buttons import miniapp_button

logger = logging.getLogger(__name__)
_setup_locks = WeakKeyDictionary()
OWNER_ACTIONS = frozenset({"browser", "open", "close", "teams", "confirm_team", "create", "invite_help",
                           "panel", "joined", "next_fixture", "catalog", "career", "tutorial", "modes",
                           "team_view", "team_review", "browse_event", "es", "ep", "ei", "et", "my_active", "my_history"})
_LOCAL_CONTROL_SECRET = token_bytes(32)
STATS_COMMANDS = {
    "eventstats": "stats", "eventtournamentstats": "stats",
    "eventplayer": "player", "eventstatstour": "player",
    "eventteamstats": "teamsstats", "eventrecords": "records",
}
SECTIONS = {
    "myevent": "home", "eventfixtures": "fixtures", "eventobjectives": "objectives", "eventtable": "table",
    "eventqualification": "qual", "eventrewards": "rewards", "eventpass": "rewards",
    "eventclaim": "claim", "eventnews": "news", "eventhistory": "history", "eventawards": "history",
    "trophies": "history", "manager": "manager", "eventdressing": "dressing",
    "eventshop": "shop", "starshop": "shop",
}


def _owner_token(telegram_id):
    from config import BOT_TOKEN

    secret = BOT_TOKEN.encode() if BOT_TOKEN else _LOCAL_CONTROL_SECRET
    return hmac_digest(secret, f"live-event-owner:{telegram_id}".encode(), "sha256").hex()[:16]


def _is_owner(control, telegram_id):
    # Previously sent controls carried the numeric owner. Keep them usable.
    return control.isascii() and (compare_digest(control, _owner_token(telegram_id)) or control == str(telegram_id))


def _button(label, *parts):
    action, *arguments = parts
    if action in ("teams", "team_view", "team_review", "confirm_team", "create"):
        arguments[2] = {"tournament_team": "tt", "own_roster": "or"}.get(arguments[2], arguments[2])
    if action in OWNER_ACTIONS:
        arguments[0] = _owner_token(arguments[0])
    return InlineKeyboardButton(label, callback_data="ec:" + ":".join(map(str, (action, *arguments))))


def _when(stamp, zone):
    from handlers.event_studio import _when as display_time
    return display_time(stamp, zone)


def _left(seconds):
    minutes, seconds = divmod(seconds, 60)
    if minutes < 120:
        return f"{minutes}m {seconds}s"
    hours = minutes // 60
    return f"{hours // 24}d {hours % 24}h" if hours >= 48 else f"{hours}h {minutes % 60}m"


def _browser(db, user, telegram_id, index, now, private, *, event_id=None):
    rows = play.browser(db, user, now)
    if event_id and all(event.id != event_id for event, _ in rows):
        rows = [*rows, legacy._published(db, event_id)]
    controls = [[_button("My Event", "my_active", telegram_id), _button("History", "my_history", telegram_id, 0),
                 _button("How to Play", "tutorial", telegram_id, 0, 0)]]
    if not rows:
        controls.append([_button("Close", "close", telegram_id)])
        return ER.panel([ER.title("Live Events"), rich.paragraph("No published Live Events are open right now.")], controls)
    idx = next((i for i, (ev, _) in enumerate(rows) if ev.id == event_id), index % len(rows))
    event, config = rows[idx]
    is_tournament = goals.tournament(config)
    member = play.membership(db, event, user.id) if is_tournament else legacy._enrollment(db, event.id, user.id)
    summary = legacy.event_summary(event, config, member is not None, now, places=seats.view(db, event, config))
    modes = _modes(config, is_tournament)
    is_open = summary["can_join"] and bool(modes)
    remaining = max(0, int((event.closes_at - now).total_seconds()) // 60)
    days, hours = divmod(remaining // 60, 24)
    duration = f"{days}d {hours}h left" if days else f"{hours}h {remaining % 60}m left" if hours else f"{remaining}m left"
    blocks = [ER.title(event.name),
              ER.label("Registration", "Joined" if member else "Open" if is_open else "Full" if summary["join_reason"] else "Closed"),
              ER.grid(["Match format", "Teams", "Remaining"], [[config["format"], len(config["snapshot"]), duration]])]
    if is_open and not member and summary["places"]:
        blocks.append(ER.label("Places left", f'{summary["places"]["left"]:,} of {summary["places"]["limit"]:,}'))
    if event.command_id:
        blocks.append(rich.paragraph(rich.code(f"/event_{event.command_id.lower()}")))
    if now < event.opens_at:
        blocks.append(ER.label("Opens", _when(play.schedule.utc_text(event.opens_at), config["timezone"])))
    elif not is_open and not member:
        blocks.append(rich.paragraph(summary.get("join_reason") or
            ("The registration window has closed." if now >= legacy._cutoff(event, config) else
             f"This event is {event.status}.")))
    if summary["description"]:
        blocks.append(rich.paragraph(summary["description"][:240]))
    blocks.extend(onboarding.calendar(config, now))
    blocks.extend([onboarding.rewards(config), rich.footer(f"Live Events · {idx + 1}/{len(rows)}")])
    if config.get("banner_url"):
        blocks.insert(0, ER.photo(config["banner_url"]))
    primary = []
    blocked = next((entry for entry in play.participation.active(db, user.id, now)
                    if entry["event_id"] != event.id), None) if not member and is_open else None
    if blocked:
        primary.append([_button("Continue Current Event", "my_active", telegram_id)])
    elif member or is_open:
        primary.append([_button("Continue Event" if member else "Join Event", "open", telegram_id, event.id, idx)])
    if member and private:
        if is_tournament:
            live = db.scalar(select(StudioFixture.id).where(
                StudioFixture.competition_id == member.competition_id, StudioFixture.status == "in_progress",
                or_(StudioFixture.home == member.team_key, StudioFixture.away == member.team_key))
                .order_by(StudioFixture.opens_at, StudioFixture.id).limit(1))
            if live:
                primary.append([_button("Continue Match", "fixture", live)])
            if any(db.scalar(select(model.id).where(model.participant_id == member.id, model.claimed_at.is_(None),
                                                    model.expires_at > now).limit(1))
                   for model in (StudioStarClaim, StudioCompetitionReward)):
                primary.append([_button("Claim Rewards", "panel", telegram_id, event.id, "rewards", 0)])
        else:
            detail = legacy.detail(db, user, event.id, now)
            live = next((row for row in detail["games"] if row["personal"] and row["status"] in
                         ("in_progress", "grace", "paused")), None)
            if live:
                from handlers.event_studio import _button as campaign_button
                primary.append([campaign_button("Continue Match", "match", event.id, live["id"])])
            if any(row["status"] == "claimable" for row in detail["rewards"]):
                primary.append([_button("Claim Rewards", "panel", telegram_id, event.id, "rewards", 0)])
    return ER.panel(blocks, primary + [
        [_button("Previous", "browser", telegram_id, idx - 1), _button("Next", "browser", telegram_id, idx + 1)],
        *controls, [_button("Close", "close", telegram_id)],
    ])


def _modes(config, is_tournament):
    if is_tournament:
        return [mode for mode in ("solo", "multi") if play.mode_enabled(config, mode)]
    return list(config["mode"])


def _has_played(db, user_id):
    return any(db.scalar(select(model.id).filter_by(user_id=user_id).limit(1))
               for model in (StudioParticipant, StudioEnrollment))


def _tutorial(telegram_id, event_id, page):
    title, text = onboarding.LESSONS[page]
    rows = [[_button("Next" if page < 2 else "Done", "tutorial", telegram_id, event_id, page + 1),
             _button("Skip", "tutorial", telegram_id, event_id, 3)]]
    back = (_button("Back", "tutorial", telegram_id, event_id, page - 1) if page else
            _button("Back", "browse_event", telegram_id, event_id))
    rows.append([back, _button("Close", "close", telegram_id)])
    return ER.panel([ER.title(title), rich.paragraph(text), rich.footer(f"How to Play · {page + 1}/3")], rows)


def _quote(telegram_id, scope, number, revision, mode, choice):
    from config import BOT_TOKEN

    secret = BOT_TOKEN.encode() if BOT_TOKEN else _LOCAL_CONTROL_SECRET
    fields = (telegram_id, scope, number, revision, mode, choice)
    return urlsafe_b64encode(hmac_digest(secret, ":".join(map(str, fields)).encode(), "sha256")[:8]).decode().rstrip("=")


def _enroll_panel(db, user, event, config, now, mode=None, step="teams", index=0, *, private=True):
    telegram_id = user.telegram_id
    is_tournament = goals.tournament(config)
    summary = legacy.event_summary(event, config, False, now, places=seats.view(db, event, config))
    modes = _modes(config, is_tournament)
    close = _button("Close", "close", telegram_id)
    back_to_event = _button("Back", "browse_event", telegram_id, event.id)
    if not summary["can_join"] or not modes:
        full = summary["join_reason"]
        return ER.panel([ER.title(event.name), ER.label("Registration", "Full" if full else "Closed"),
                         *([rich.paragraph(full)] if full else [])], [[back_to_event, close]])
    if mode is None and len(modes) == 1:
        mode = modes[0]
    if mode is None:
        rows = [[_button(onboarding.MODES[key][0], "teams", telegram_id, event.id, key)] for key in modes]
        if "multi" in modes:
            rows.append([_button("Join Existing Lobby", "invite_help", telegram_id, event.id)])
        blocks = [ER.title("Choose how to play"), *[ER.label(*onboarding.MODES[key]) for key in modes],
                  rich.footer("Enrollment · Participation")]
        return ER.panel(blocks, [*rows, [back_to_event, close]])
    if mode not in modes:
        raise ValueError("This participation mode is no longer available.")
    back = (_button("Back", "modes", telegram_id, event.id) if len(modes) > 1 else back_to_event)
    mystery = is_tournament and config["schedule"].get("template") == "mystery"
    if mystery:
        key, choice = None, "random"
    else:
        teams = onboarding.available_teams(config)
        if not 0 <= index < len(teams):
            raise ValueError("Choose an available franchise from the current list.")
        key, choice = teams[index], str(index)
    if step == "review":
        signature = _quote(telegram_id, "event", event.id, event.published_number, mode, choice)
        review_back = back if mystery else _button("Back", "team_view", telegram_id, event.id, mode, index, "selected")
        label = "Confirm & Pay" if summary["entry_fee"] else "Confirm Enrollment"
        return ER.panel(onboarding.review(event, config, key, mode, summary["entry_requirement"]),
                        [[_button(label, "create", telegram_id, event.id, mode, choice, signature)], [review_back, close]])
    if mystery:
        return ER.panel([ER.title(event.name), rich.paragraph("Your Mystery franchise is assigned at enrollment."),
                         rich.footer("Enrollment · Team")],
                        [[_button("Review Enrollment", "team_review", telegram_id, event.id, mode, 0)],
                         [back, close]])
    selected = step in ("selected", "selected_squad", "selected_info")
    screen = step.removeprefix("selected_")
    blocks = onboarding.team_screen(event, config, key, screen=screen, mode=mode)
    blocks.append(rich.footer(f"Enrollment · Team {index + 1}/{len(teams)}"))
    if screen in ("squad", "info"):
        back_button = (_button("Back", "team_view", telegram_id, event.id, mode, index, "selected") if selected else
                       _button("Back", "teams", telegram_id, event.id, mode, index))
        return ER.panel(blocks, [[back_button, close]])
    prefix = "selected_" if selected else ""
    rows = [[_button("Confirm Team" if selected else "Select Team",
                     "team_review" if selected else "team_view", telegram_id, event.id, mode, index,
                     *(() if selected else ("selected",)))],
            [_button("View Squad", "team_view", telegram_id, event.id, mode, index, prefix + "squad"),
             _button("View Team Information", "team_view", telegram_id, event.id, mode, index, prefix + "info")]]
    if len(teams) > 1:
        rows.append([_button("Previous", "teams", telegram_id, event.id, mode, (index - 1) % len(teams)),
                     _button("Next", "teams", telegram_id, event.id, mode, (index + 1) % len(teams))])
    if "multi" in modes:
        rows.append([_button("Join Existing Lobby", "invite_help", telegram_id, event.id)])
    return ER.panel(blocks, [*rows, [back, close]])


def _welcome(db, user, event, config, team, now, *, private, room_id=None):
    from handlers.event_studio import _button as campaign_button

    tg = user.telegram_id
    lobby = False
    registration = []
    rows = []
    if room_id is not None:
        view = play.dashboard(db, user, event.id, now)
        lobby = view["room"]["status"] == "lobby"
        if lobby:
            rows.append([_button("Registration Lobby", "room", room_id, "-")])
            if private and view["room"]["is_host"]:
                _, lobby_rows, lobby_blocks = _lobby_panel(view["room"], now, private)
                registration = [rich.details("Registration Lobby", lobby_blocks[2:], is_open=True)]
                invite = next((button for row in lobby_rows for button in row if button.text == "Invite Players"), None)
                if invite:
                    rows.append([invite])
        else:
            fixture = next((row for row in view.get("fixtures", []) if row["personal"] and row["can_start"]), None)
            if fixture:
                rows.append([_button("Play First Match", "fixture", fixture["id"])])
    else:
        view = legacy.detail(db, user, event.id, now)
        game = next((row for row in view["games"] if row["personal"] and row["can_start"]), None)
        if game:
            rows.append([campaign_button("Play First Match", "setup", event.id, game["id"], 0)])
    rows.append([_button("Tournament Hub", "panel", tg, event.id, "home", 0),
                 _button("View Rewards", "panel", tg, event.id, "rewards", 0)])
    rows.append([_button("Back", "browse_event", tg, event.id), _button("Close", "close", tg)])
    return ER.panel(onboarding.welcome(event, config, team, lobby=lobby) + registration, rows)


def event_panel(db, user, event_id, now, *, private=True, section=None, page=0):
    from handlers import event_competition_cards as cards, event_statistics

    section = section or "home"
    if section in event_statistics.VIEWS:
        return event_statistics.render_section(db, user, private, _button, event_id, section)
    if not private and section in ("rewards", "claim", "manager", "shop"):
        link = miniapp_button("Open privately", f"events_{event_id}", is_private=False)
        return ER.panel([rich.paragraph("Open this section in a private chat or the Mini App.")],
                        [[link]] if link else [])
    view = play.dashboard(db, user, event_id, now, news_page=max(0, min(page, 100)) if section == "news" else 0,
                          news_limit=5)
    room = view.get("room", {})
    if not private and (room.get("features") or {}).get("visibility") == "private":
        link = miniapp_button("Open your event", f"events_{event_id}", is_private=False)
        return ER.panel([rich.paragraph("Open your private tournament in the Mini App or a private chat.")],
                        [[link]] if link else [])

    def nav(label, target, index=0):
        return _button(label, "panel", user.telegram_id, event_id, target, index)

    if not view["joined"]:
        return _open_enrollment(db, user, event_id, now, private)
    elif room["status"] == "lobby":
        return _lobby_panel(room, now, private)
    else:
        def scorecard(row):
            teams = ER.name(f'{row["home"]} v {row["away"]}', 38)
            return _button(f'View Scorecard · R{row["round"]} · {teams}', "es",
                           user.telegram_id, event_id, "runs", 0, "00", "s", row["id"])

        blocks, rows = cards.render(view, section, page, nav, _button, private=private, scorecard=scorecard)
    hub = miniapp_button("Open in Mini App", f"events_{event_id}", is_private=private)
    if hub:
        rows.append([hub])
    return ER.panel(blocks, rows)


def _invitation(lobby):
    mine = next((team["name"] for team in lobby["teams"] if team["key"] == lobby["my_team"]), None)
    free = [team["name"] for team in lobby["teams"] if not team["owner"]]
    if not mine or not free:
        return f'Play {lobby["name"]} with me'
    return (f'I am {mine} in {lobby["name"]}. Take {free[0]} and play me!' if len(free) == 1
            else f'I am {mine} in {lobby["name"]}. Pick your team and play me!')


def _lobby_panel(lobby, now, private, invite=None, *, shared=False):
    from services.event_studio_schedule import utc_instant

    room = lobby["id"]
    blocks = [ER.title(lobby["name"]), rich.heading("Multiplayer lobby"),
              rich.paragraph([rich.bold("Lobby ID "), rich.code(str(room))])]
    rows = []
    if lobby["status"] == "lobby":
        left = max(0, int((utc_instant(lobby["join_until"], "UTC") - now).total_seconds()))
        blocks.append(ER.label("Registration deadline", f'{ER.date(lobby["join_until"], lobby["timezone"])} · {_left(left)} left'))
        filled = sum(bool(t["owner"]) for t in lobby["teams"])
        blocks.append(ER.label("Seats", f'{filled}/{lobby["maximum"]} human managers · {len(lobby["teams"]) - filled} unclaimed'))
        blocks.append(ER.label("AI slots", lobby["ai_count"] if lobby["ai_fill"] else "Disabled"))
        if lobby.get("entry_requirement"):
            blocks.append(ER.label("Entry", lobby["entry_requirement"]))
        blocks.append(ER.grid(["Franchise", "Manager", "Status"], [
            [ER.name(team["name"], 35), ER.name(team["owner"], 25) if team["owner"] else "—",
             "Ready" if team["ready"] else "Occupied" if team["owner"] else "Available"]
            for team in lobby["teams"]]))
        access = invite or "-"
        features = lobby.get("features", {})
        if features.get("host"):
            blocks.insert(3, ER.label("Host", features["host"]))
        if features.get("ready"):
            blocks.append(ER.label("Ready", f'{features["ready_count"]} · {features["visibility"].title()}'))
        if lobby["can_join"]:
            if features.get("mystery"):
                if (shared or not lobby["my_team"]) and filled < lobby["maximum"]:
                    rows.append([_button("Join with random franchise", "mseat", room, access)])
            else:
                if filled < lobby["maximum"] or not shared and lobby["my_team"]:
                    rows.extend([_button(ER.name(team["name"], 34), "seat", room, idx, access)]
                                for idx, team in enumerate(lobby["teams"]) if team["owner"] is None)
            # Group cards are shared. Authorization for host-only actions is server-side.
            if shared and features.get("ready"):
                rows.append([_button("Mark ready", "ready", room, lobby["version"])])
            if not shared and lobby["my_team"] and features.get("ready"):
                mine = next(t for t in lobby["teams"] if t["key"] == lobby["my_team"])
                rows.append([_button("Cancel ready" if mine["ready"] else "Mark ready",
                                     "unready" if mine["ready"] else "ready", room, lobby["version"])])
                if lobby["is_host"] and private:
                    for idx, team in enumerate(lobby["teams"]):
                        if team["owner"] and team["key"] != lobby["my_team"]:
                            rows.append([_button(f'Transfer offer · {team["name"]}', "offer_host", room, lobby["version"], idx)])
                if features["transfer_pending"]:
                    rows.append([_button("Accept host role", "accept_host", room, lobby["version"])])
            if not features.get("mystery") and ((lobby["my_team"] and not lobby["is_host"]) or not private):
                rows.append([_button("Release my team", "release", room, access)])
        if lobby["is_host"] or not private:
            if (lobby["can_join"] and lobby["early_start"] and filled >= lobby["minimum"]
                    and (lobby["ai_fill"] or lobby["ai_count"] == 0)):
                rows.append([_button("Start Tournament", "ask_start", room, lobby["version"])])
            rows.append([_button("Close lobby", "ask_cancel", room, lobby["version"])])
        if lobby["invite"] and (private and lobby["is_host"] or shared and features.get("visibility") != "private"):
            if private:
                blocks.append(rich.paragraph([rich.bold("Lobby code "), rich.code(lobby["invite"])]))
            if lobby["invite_url"]:
                from urllib.parse import urlencode
                share = urlencode({"url": lobby["invite_url"], "text": _invitation(lobby)})
                rows.append([InlineKeyboardButton("Invite Players", url=f"https://t.me/share/url?{share}")])
            else:
                rows.append([_button("Invite Players", "invite_code", room, access)])
        rows.append([_button("Refresh lobby", "room", room, access)])
    else:
        blocks.append(rich.paragraph("Tournament started" if lobby["status"] in ("running", "completed") else "Lobby closed"))
        if lobby["status"] in ("running", "completed"):
            rows.append([_button("Open tournament", "dash", lobby["event_id"])])
    return ER.panel(blocks, rows)


def _setup_panel(panel, *, owner=None, captain_menu=False):
    from json import dumps
    from types import SimpleNamespace
    from handlers import challenge, cipl_play

    row, version = panel["id"], panel["version"]
    team = panel["team"]
    sides = {side["key"]: side for side in panel["sides"]}
    host = sides[panel["host"]]
    guest = next(side for key, side in sides.items() if key != host["key"])
    vs_bot = panel["match_type"] == "ciplbot"
    deadline = _when(panel["deadline"], panel["timezone"])
    if panel["status"] != "scheduled":
        status = panel["result"] or panel["status"]
        text = f'<b>{escape(panel["tournament"])}</b> · Match {panel["match_number"]}'
        label = ("Open match" if status == "in_progress" else
                 "View scorecard" if status == "completed" else "View result")
        summary = "Match in progress" if status == "in_progress" else status.replace("_", " ").capitalize()
        return f"{text}\n{summary}", [[_button(label, "fixture", row)]], None

    side_names = {host["key"]: "host", guest["key"]: "target"}
    people = {side["key"]: {"name": side["manager"] if side["telegram_id"] else "🤖 Bot",
                           "tg_id": side["telegram_id"]} for side in sides.values()}
    draft = {
        "league_name": panel["tournament"],
        "host_team": host["name"], "target_team": guest["name"],
        "host": people[host["key"]], "target": people[guest["key"]],
        "pitch_type": panel["pitch"], "pitch_locked": True, "home_team": panel["sides"][0]["name"],
        "ball_format": panel["format"], "vs_bot": vs_bot, "bot_xi_names": panel["bot_xi"],
        "game_mode": "CIPLBOT" if vs_bot else "Tournament CIPL",
        "fixture_line": f'Match {panel["match_number"]} · Round {panel["round"]} · {panel["format"]}',
        "overseas_min": panel["overseas_limits"][0], "overseas_max": panel["overseas_limits"][1],
        "either_can_start": True, "fixed_xi": panel["fixed_xi"],
    }
    texts, blocks, controls = [], [], []

    def add(text, tree=None):
        texts.append(text)
        blocks.extend(tree or ER.from_html(text))

    def control(text, verb, value="-"):
        token = [_owner_token(owner)] if owner else []
        return _button(text, "setup", row, version, verb, value, *token)

    toss = panel["toss"]
    if not panel["all_ready"]:
        draft["created_instruction"] = ("Waiting for the guest to accept the challenge."
                                        if panel["ready"] else "Accept the challenge to begin.")
        add(challenge._challenge_created_text(draft), challenge._challenge_created_blocks(draft))
        if not panel["ready"]:
            controls.append([control("✅ Accept", "ready")])
    elif not toss:
        report = None
        if conditions := panel["conditions"]:
            from services import pitch_report
            pitch = panel["pitch"]
            report = pitch_report.format_pitch_report(pitch, conditions, pitch_report.pitch_effectiveness(pitch, conditions),
                                                     pitch_report.best_toss_decision(pitch, conditions))
        add(*challenge.locked_pitch_card(draft, panel["pitch"], report))
        add(*challenge.toss_prompt_card(people[panel["caller"]]))
        if panel["can_call"]:
            controls.extend(challenge.toss_call_buttons(lambda label, call: control(label, "coin", call)))
    elif not toss["decision"]:
        winner = people[toss["winner"]]
        add(cipl_play.toss_reveal_text(toss["coin"], toss.get("call"), winner["tg_id"], winner["name"], vs_bot=vs_bot))
        if panel["won_toss"]:
            controls.extend(challenge.toss_decision_buttons(lambda label, decision: control(label, "elect", decision)))
    else:
        winner = people[toss["winner"]]
        draft.update(toss_winner_side=side_names[toss["winner"]], toss_decision=toss["decision"])
        side = side_names[team["key"]]
        selected = panel["confirmed_xi"] or panel["draft_xi"]
        players = [SimpleNamespace(id=p["roster_id"], name=p["name"], is_overseas=p["is_overseas"],
                                   details_json=dumps({"category": p["category"], "rating": p["rating"]}))
                   for p in team["squad"]]
        if panel["all_confirmed"] and not captain_menu:
            add(challenge._challenge_match_ready_text(draft), challenge._challenge_match_ready_blocks(draft))
            controls.extend(challenge.start_match_buttons(lambda label: control(label, "start")))
        if panel["confirmed_xi"]:
            for player in players:
                if player.id == panel["captain"]:
                    player.name += " (C)"
            add(challenge._challenge_xi_confirmed_text(draft, side, team["name"], players, selected),
                challenge._challenge_xi_confirmed_blocks(draft, side, team["name"], players, selected))
            if captain_menu:
                controls.extend([[control(player.name, "captain", player.id)] for player in players if player.id in selected])
            else:
                controls.append([control("Choose captain", "cap_menu")])
                if not panel["fixed_xi"]:
                    controls.append([control("✏️ Edit XI", "edit")])
                if not panel["all_confirmed"]:
                    add("Waiting for the other Playing XI.")
        elif not panel["xi_open"]:
            if vs_bot and not winner["tg_id"]:
                add(cipl_play.toss_reveal_text(toss["coin"], toss.get("call"), None, winner["name"],
                                              vs_bot=True, decision=toss["decision"]))
            else:
                add(cipl_play.toss_elected_text(winner["tg_id"], winner["name"], toss["decision"]))
            add(challenge._challenge_created_text(draft) + (challenge._bot_xi_recap(draft) if vs_bot else ""),
                challenge._challenge_created_blocks(draft))
            controls.append([control(challenge._team_button_label("Select", team["name"]), "select")])
        else:
            if panel["fixed_xi"]:
                selected = panel["default_xi"]
                add(challenge._challenge_xi_confirmed_text(draft, side, team["name"], players, selected),
                    challenge._challenge_xi_confirmed_blocks(draft, side, team["name"], players, selected))
                controls.append([control("✅ Confirm XI", "default")])
            else:
                add(challenge._challenge_xi_text(draft, side, team["name"], players, selected),
                    challenge._challenge_xi_picker_blocks(draft, side, team["name"], players, selected))
                verbs = {"pick": "toggle", "confirm": "confirm", "clear": "clear", "useprev": "default"}
                keyboard = challenge._challenge_xi_player_keyboard(None, side, players, selected,
                    saved_available=True, saved_label="Use suggested XI",
                    button=lambda label, verb, *values: control(label, verbs[verb], *values))
                controls.extend(list(line) for line in keyboard.inline_keyboard)

    facts = [draft["fixture_line"], panel["venue"] or "Neutral Venue", panel["pitch"],
             panel["weather"] or "Default weather", f"Deadline {deadline}"]
    if vs_bot:
        facts.append(f'CIPLBOT · {panel["difficulty"].replace("_", " ").title()}')
    if profile := panel["ai_manager"]:
        facts.append(f'{profile["name"]} · {profile["summary"]}')
    controls.append([_button("Back to setup" if captain_menu else "Refresh fixture", "fixture", row)])
    facts = " · ".join(facts)
    return "\n\n".join([*texts, escape(facts)]), controls, [*blocks, rich.footer(facts)]


def _open_fixture(db, user, fixture, now, *, chat_id, private, delivery, verb="open", version=None, value=None):
    model, room, event, config = play._fixture(db, fixture)
    entrant = play._human_side(db, room, user.id)
    if not entrant:
        raise play.CompetitionUnavailable("Fixture is unavailable.")
    from models_events import StudioLobbyPolicy
    policy = db.get(StudioLobbyPolicy, room.id)
    if not private and (room.kind == "solo" or policy and policy.visibility == "private") and room.chat_id != chat_id:
        return "Open your private Live Event fixture in a direct message.", [], None
    result = db.get(StudioFixtureResult, fixture)
    if result and result.kind == "completed":
        from handlers import event_statistics
        if not private and policy and policy.visibility == "private":
            link = miniapp_button("View scorecard", f"cricket_competition-{fixture}_0", is_private=False)
            if link:
                return "Open this fixture's scorecard in the Mini App.", [[link]], None
        return event_statistics.render(db, user, private, _button, event.id, tab="s", value=str(fixture))
    if entrant.team_key not in (model.home, model.away) or model.status == "locked" or (
            not result and not model.state and not play._window(event, model, now)):
        sides = " vs ".join(config["snapshot"].get(key, {}).get("name", "Qualifier") for key in (model.home, model.away))
        return ER.panel([ER.title(f"{event.name} · Match {model.match_number or model.id}"), rich.paragraph(sides),
                         ER.label("Status", result.kind.title() if result else model.status.replace('_', ' ').title()),
                         ER.label("Opens", _when(play.schedule.utc_text(model.opens_at), config["timezone"]))], [])
    if result:
        panel = play._setup_view(db, room, event, model, config, entrant, play._managers(db, room, model))
        return _setup_panel(panel)[0], [[_button("Back to event", "dash", event.id)]], None
    if model.state:
        return _match(db, user, fixture, now, private=private, delivery=delivery)
    try:
        current = play.setup(db, user, fixture, now, action=verb, version=version, value=value,
                             source="chat", chat_id=chat_id, clock=datetime.utcnow)
    except studio.ExecutionUnavailable:
        db.commit()
        raise
    db.commit()
    if current["result"] or current["status"] == "in_progress":
        return _open_fixture(db, user, fixture, now, chat_id=chat_id, private=private, delivery=delivery)
    if delivery is not None and current["status"] == "scheduled":
        delivery.append(fixture)
    return _setup_panel(current, owner=user.telegram_id)


def _match(db, user, fixture_id, now, *, private, manage=False, delivery=None):
    from handlers.event_studio import _match_panel

    row, room, event, config = play._fixture(db, fixture_id)
    actor = play._fixture_player(db, room, row, user)
    if not row.state:
        raise ValueError("This fixture has no live checkpoint.")
    result = db.get(StudioFixtureResult, row.id)
    if delivery is not None and not manage:
        delivery.append(broadcast.MatchPicker.from_state("competition", row.id, row.version, row.state, bool(result)))
    state = {**row.state, "is_private": private,
             "competition_batting_callback": f"ec:bat:{row.id}:{row.version}:n"}
    status = play._fixture_view(row, result, actor, config, now, event, True)
    turn = play._actor(state)
    allowed = turn in (actor.team_key, None) or not private
    choices = play.cricket.public_choices(state, turn or actor.team_key) if allowed and not state.get("event_paused") and not result else None
    status.update(score={"choices": choices}, player_paused=bool(state.get("event_paused")),
                  event_paused=event.status == "paused", play_mode=state["play_mode"], attempt=1)
    summary = {"name": event.name, "id": event.id, "timezone": config["timezone"], "format": config["format"],
               "games": [], "rewards": []}
    public_id = f"competition-{row.id}"

    def button(label, verb, *parts):
        if verb == "pick":
            return _button(label, "pick", row.id, row.version, *parts[-2:])
        if verb == "show":
            return _button(label, "dash", event.id)
        if verb == "match":
            return _button(label, "fixture", row.id)
        return _button(label, verb, row.id, row.version)

    panel = _match_panel(summary, status, state, button=button, public_id=public_id, manage=manage,
                         separate_innings_break=bool(delivery and state.get("event_last_over")))
    if manage:
        return panel[0], panel[1], None
    text, controls, blocks = panel
    if not choices and not result and not state.get("event_paused"):
        controls = [[_button("Refresh fixture", "fixture", row.id)]]
    return text, controls, blocks


def _legacy_joined(db, user, event_id, now, section):
    from handlers.event_studio import _event_panel, _progress_panel
    from handlers import event_statistics

    _, config = legacy._published(db, event_id)
    if config["kind"] == "live" and section in ("stats", "fixtures"):
        return event_statistics.render(db, user, True, _button, event_id,
                                       tab="x" if section == "fixtures" else "b")
    data = legacy.detail(db, user, event_id, now)
    if data["joined"] and section in ("objectives", "table", "stats", "rewards"):
        return _progress_panel(db, user, data, section)
    text, buttons = _event_panel(data)
    blocks = ER.from_html(escape(text))
    if data.get("banner_url"):
        blocks.insert(0, ER.photo(data["banner_url"]))
    return ER.panel(blocks, buttons)


def _legacy_link(event_id):
    link = miniapp_button("Open in Mini App", f"events_{event_id}", is_private=False)
    return "Open this Live Event in the Mini App or in a private chat.", [[link]] if link else [], None


def _open_enrollment(db, user, event_id, now, private, *, tutorial=True):
    event, config = legacy._published(db, event_id)
    if not goals.tournament(config):
        if not private:
            return _legacy_link(event_id)
        if legacy._enrollment(db, event_id, user.id):
            return _legacy_joined(db, user, event_id, now, "home")
    summary = legacy.event_summary(event, config, False, now, places=seats.view(db, event, config))
    if (tutorial and summary["can_join"] and _modes(config, goals.tournament(config))
            and db.get(StudioTelegramTutorial, user.id) is None and not _has_played(db, user.id)):
        return _tutorial(user.telegram_id, event_id, 0)
    return _enroll_panel(db, user, event, config, now, private=private)


def _remember_search(searches, query, event_id):
    if query and searches is not None:
        if len(searches) >= 12:
            searches.pop(next(iter(searches)), None)
        key = token_hex(4)
        searches[key] = (event_id, query)
        return key
    return None


def _stats_tournaments(db, user, private, section, event_id, page, searches, key, query):
    from handlers import event_statistics

    if section not in event_statistics.VIEWS:
        raise ValueError("Choose a Live Event statistics view.")
    events = statistics.joined_events(db, user)
    if not events:
        raise ValueError("You have no joined Live Event tournaments. Use /event to browse and join one.")
    if event_id and not any(joined_id == event_id for joined_id, _ in events):
        raise ValueError("That Live Event tournament is unavailable to you. Run the command without an event ID to see your joined tournaments.")
    if key:
        saved = (searches or {}).get(key)
        if not saved or (saved[0] is not None and saved[0] != event_id):
            raise ValueError("Run /eventplayer again to start a new player search.")
        query = saved[1]
    if not event_id and len(events) == 1:
        event_id = events[0][0]
    if event_id:
        search_key = _remember_search(searches, query, event_id) if section == "player" else None
        return event_statistics.render_section(db, user, private, _button, event_id, section,
                                               query=query, search_key=search_key)

    key = key or _remember_search(searches, query, None) or "-"
    title, _, _ = event_statistics.VIEWS[section]
    blocks = [ER.title(title), rich.paragraph("Choose a joined Live Event tournament.")]
    if query:
        blocks.append(ER.label("Player search", query))
    page, pager = event_statistics._pager(page, 10, len(events), lambda label, index:
        _button(label, "et", user.telegram_id, section, 0, key, index))
    rows = [[_button(f"{ER.name(name, 45)} · #{joined_id}", "et", user.telegram_id, section, joined_id, key, 0)]
            for joined_id, name in events[page * 10:(page + 1) * 10]]
    return ER.panel(blocks, [*rows, *([pager] if pager else [])])


def _dispatch(telegram_id, chat_id, private, parts, drafts, delivery=None, searches=None, stats_query=None):
    from handlers.event_studio import _user

    now = datetime.utcnow()
    with get_session() as db:
        user = _user(db, telegram_id)
        action = parts[0]
        if action in OWNER_ACTIONS and not _is_owner(parts[1], telegram_id):
            raise ValueError("Open your own /event menu.")
        if action in ("create", "seat_ok", "release", "start", "cancel", "ready", "unready", "offer_host",
                      "accept_host", "stars", "star", "wallet", "sb"):
            delay = reserve_miniapp_action(db, user)
            db.commit()
            if delay:
                raise ValueError(f"Try again in {delay}s.")
        if action == "et":
            _, _, section, event, key, page = parts
            return _stats_tournaments(db, user, private, section, int(event), int(page), searches,
                                      None if key == "-" else key, stats_query)
        if action in ("es", "ep", "player"):
            from handlers import event_statistics

            if action == "player":
                event_id = int(parts[1])
                board, team, code = parts[3:] if len(parts) > 3 else ("runs", "0", "00")
                query = parts[2]
                key = _remember_search(searches, query, event_id)
                return event_statistics.render(db, user, private, _button, event_id, board=board,
                                               team_index=int(team), scope_code=code,
                                               tab="l", query=query, search_key=key)
            if action == "ep":
                owner, event, fixture, unit, player, team, code, page = parts[1:]
                return event_statistics.render(db, user, private, _button, int(event, 16),
                                               team_index=int(team), scope_code=code, tab="s",
                                               value=f"{int(fixture, 16)}.{unit}", fixture_back=f"{player}.{page}")
            owner, event, category, team, code, tab, value = parts[1:]
            query = key = None
            if tab == "l":
                value, _, key = value.partition("~")
                saved = (searches or {}).get(key)
                if saved and saved[0] == int(event):
                    query = saved[1]
                elif key:
                    raise ValueError("Run the player search again.")
            return event_statistics.render(db, user, private, _button, int(event), board=category,
                                           team_index=int(team), scope_code=code, tab=tab, value=value,
                                           query=query, search_key=key)
        if action in ("browser", "browse_event"):
            return _browser(db, user, telegram_id, int(parts[2]) if action == "browser" else 0, now, private,
                            event_id=int(parts[2]) if action == "browse_event" else None)
        if action == "dynamic_event":
            event, config = legacy._published(db, int(parts[1]))
            if goals.tournament(config) and play.membership(db, event, user.id):
                return event_panel(db, user, event.id, now, private=private, section="home")
            return _browser(db, user, telegram_id, 0, now, private, event_id=event.id)
        if action == "my_active":
            entries = play.participation.active(db, user.id, now)
            if not entries:
                return _browser(db, user, telegram_id, 0, now, private)
            if len(entries) > 1:
                return ER.panel([ER.title("My Live Events"), rich.paragraph("Existing entries overlap. Contact Event Studio support.")],
                                [[_button(row['event'] if private else "Open Event", "dynamic_event", row['event_id'])]
                                 for row in entries])
            current = entries[0]
            if current['lobby']:
                room = db.get(StudioCompetition, current['lobby'])
                if not private and room.chat_id != chat_id:
                    return "Open /myevent in a private chat for your registration lobby.", [], None
                row = play.lobby(db, user, current['lobby'], chat_id=None if private else chat_id, now=now)
                return _lobby_panel(row, now, private)
            event, config = legacy._published(db, current['event_id'])
            if goals.tournament(config):
                return event_panel(db, user, event.id, now, private=private, section="home")
            if private:
                return _legacy_joined(db, user, event.id, now, "home")
            return "Open /myevent in a private chat for your campaign dashboard.", [], None
        if action == "my_history":
            if not private:
                return "Open /eventhistory in a private chat to see your tournament records.", [], None
            active_ids = {row['event_id'] for row in play.participation.active(db, user.id, now)}
            entries = [item for item in legacy.list_events(db, user, now)
                       if item['joined'] and item['kind'] == 'live' and item['id'] not in active_ids]
            page = max(0, int(parts[2]))
            rows = [[_button(item['name'], "panel", telegram_id, item['id'], "home", 0)]
                    for item in entries[page * 10:(page + 1) * 10]]
            nav = [_button("Previous", "my_history", telegram_id, page - 1)] if page else []
            if len(entries) > (page + 1) * 10:
                nav.append(_button("Next", "my_history", telegram_id, page + 1))
            if nav:
                rows.append(nav)
            rows.append([_button("Browse events", "browser", telegram_id, 0)])
            return ER.panel([ER.title("My Live Event History"), rich.paragraph(
                "Choose an event to open its records and rewards." if entries else "No past Live Events yet.")], rows)
        if action == "close":
            return "Live Events browser closed.", [], None
        if action == "career":
            from handlers.event_competition_cards import career
            if not private:
                raise ValueError("Open your Manager Career in a private chat.")
            blocks = career(play.manager.profile(db, user))
            return ER.panel(blocks, [[_button("My event", "joined", telegram_id, "home"),
                                      _button("Refresh", "career", telegram_id)]])
        if action == "catalog":
            from handlers.event_studio import _list
            if private:
                text, buttons = _list(legacy.list_events(db, user, now))
                return escape(text), buttons, None
            link = miniapp_button("Open Events Hub", "events", is_private=False)
            return "Open /myevents in private chat for joined campaigns, Cricket Moments and Boss Battles.", [[link]] if link else [], None
        if action == "invite_help":
            event_id = (int(parts[2]) or None) if len(parts) > 2 else None
            rooms = play.public_lobbies(db, user, now)
            rows = [[_button(item["name"], "room", item["id"], "-")]
                    for item in rooms if event_id is None or item["event_id"] == event_id][:8]
            rows.append([_button("Back", "modes" if event_id else "browser", telegram_id, event_id or 0),
                         _button("Close", "close", telegram_id)])
            return ER.panel([ER.title("Join Existing Lobby"),
                             rich.paragraph("Choose a public lobby or send /eventjoin with your invitation code.")], rows)
        if action == "tutorial":
            event_id, page = int(parts[2]), int(parts[3])
            if 0 <= page < len(onboarding.LESSONS):
                return _tutorial(telegram_id, event_id, page)
            if page != len(onboarding.LESSONS):
                raise ValueError("Open How to Play to restart the tutorial.")
            from models import User
            studio.lock(db, User, user.id)
            if db.get(StudioTelegramTutorial, user.id) is None:
                db.add(StudioTelegramTutorial(user_id=user.id, completed_at=now))
            db.commit()
            return (_open_enrollment(db, user, event_id, now, private, tutorial=False)
                    if event_id else _browser(db, user, telegram_id, 0, now, private))
        if action in ("open", "dash", "panel", "modes"):
            event_id = int(parts[1] if action == "dash" else parts[2])
            if action == "panel":
                from handlers import event_statistics

                if parts[3] in event_statistics.VIEWS:
                    return event_statistics.render_section(db, user, private, _button, event_id, parts[3])
            event, config = legacy._published(db, event_id)
            is_tournament = goals.tournament(config)
            member = (play.membership(db, event, user.id) if is_tournament
                      else legacy._enrollment(db, event.id, user.id))
            if not member:
                return _open_enrollment(db, user, event_id, now, private, tutorial=action != "modes")
            if not is_tournament:
                if private:
                    return _legacy_joined(db, user, event_id, now, parts[3] if action == "panel" else "home")
                return _legacy_link(event_id)
            return event_panel(db, user, event_id, now, private=private,
                               section=parts[3] if action == "panel" else None,
                               page=int(parts[4]) if action == "panel" else 0)
        if action in ("teams", "confirm_team", "team_view", "team_review", "create"):
            event_id, mode = int(parts[2]), {"tt": "tournament_team", "or": "own_roster"}.get(parts[3], parts[3])
            if action == "create" and len(parts) > 5:
                from models_events import StudioEvent
                studio.lock(db, StudioEvent, event_id)
            event, config = legacy._published(db, event_id)
            is_tournament = goals.tournament(config)
            if not is_tournament and not private:
                return _legacy_link(event_id)
            choice = parts[4] if len(parts) > 4 else "0"
            index = 0 if choice == "random" else int(choice)
            if action == "create" and len(parts) > 5:
                expected = _quote(telegram_id, "event", event_id, event.published_number, mode, choice)
                if not parts[5].isascii() or not compare_digest(parts[5], expected):
                    raise ValueError("The enrollment terms changed. Open the event and review them again.")
                if mode not in _modes(config, is_tournament):
                    raise ValueError("This participation mode is no longer available.")
                mystery = is_tournament and config["schedule"].get("template") == "mystery"
                available = onboarding.available_teams(config)
                if not (mystery and choice == "random" or not mystery and choice != "random" and 0 <= index < len(available)):
                    raise ValueError("Choose an available franchise from the current list.")
                team = None if mystery else available[index]
                if is_tournament:
                    room = play.create(db, user, event_id, mode, team, now, consent=mystery,
                                       chat_id=None if private else chat_id, clock=datetime.utcnow)
                    key = play.membership(db, event, user.id).team_key
                    room_id = room.id
                else:
                    key = legacy.join(db, user, event_id, team, mode, datetime.utcnow()).team_key
                    room_id = None
                db.commit()
                return _welcome(db, user, event, config, key, now, private=private, room_id=room_id)
            step = ("review" if action in ("team_review", "create") else parts[5] if action == "team_view"
                    else "selected" if action == "confirm_team" else "teams")
            return _enroll_panel(db, user, event, config, now, mode, step, index, private=private)
        if action == "next_fixture":
            if not private:
                raise ValueError("Open your fixtures in a private chat.")
            event_id = int(parts[2])
            view = play.dashboard(db, user, event_id, now)
            fixture = play.next_fixture(view)
            if fixture and (fixture["can_start"] or fixture["status"] == "in_progress"):
                return _open_fixture(db, user, fixture["id"], now, chat_id=chat_id, private=private, delivery=delivery)
            return event_panel(db, user, event_id, now)
        if action == "joined":
            entries = [event for event in legacy.list_events(db, user, now)
                       if event["joined"] and (event["competition"] or private and event["kind"] == "live" and parts[2] != "play")]
            if not entries:
                return _browser(db, user, telegram_id, 0, now, private)
            section = parts[2]
            if len(entries) == 1:
                if not entries[0]["competition"]:
                    return _legacy_joined(db, user, entries[0]["id"], now, section)
                if section == "play":
                    view = play.dashboard(db, user, entries[0]["id"], now)
                    fixture = play.next_fixture(view)
                    if fixture and private and (fixture["can_start"] or fixture["status"] == "in_progress"):
                        return _open_fixture(db, user, fixture["id"], now, chat_id=chat_id, private=private,
                                             delivery=delivery)
                    section = "home"
                return event_panel(db, user, entries[0]["id"], now, private=private, section=section)
            return "Choose a joined Live Event.", [
                [_button(entry["name"], "next_fixture", telegram_id, entry["id"]) if section == "play"
                 else _button(entry["name"], "panel", telegram_id, entry["id"], section, 0)]
                for entry in entries[:20]] + [[_button("Back", "browser", telegram_id, 0),
                                                 _button("Close", "close", telegram_id)]], None
        if action in ("room", "seat", "mseat", "seat_ok", "release", "invite", "invite_code", "start", "cancel", "ask_start", "ask_cancel",
                      "ready", "unready", "accept_host", "offer_host"):
            invite = (parts[1] if action == "invite" else parts[3] if action == "seat_ok"
                      else parts[-1] if action in ("room", "seat", "mseat", "release") else None)
            invite = invite if invite != "-" else None
            room = play._by_invite(db, invite) if action == "invite" else int(parts[1])
            view = play.lobby(db, user, room, invite=invite, chat_id=chat_id if not private else None, now=now)
            if not private and view.get("features", {}).get("visibility") == "private":
                return "Open that invitation in a private chat or the Mini App.", [], None
            if action == "invite_code":
                return (f'Invite players with /eventjoin <code>{view["invite"]}</code>.' if view["invite"]
                        else "Only the host can share this invitation."), [], None
            if action.startswith("ask_"):
                if not view["is_host"]:
                    raise ValueError("Only the lobby host can do that.")
                verb = action[4:]
                text = f'Start with {view["ai_count"]} AI managers?' if verb == "start" else "Close registration and release all seats?"
                return text, [[_button("Confirm", verb, room, view["version"]),
                               _button("Back", "room", room, "-")]], None
            if action in ("seat", "mseat", "seat_ok"):
                room_row, event, config = play._room(db, room)
                choice = "random" if action == "mseat" else parts[2]
                mystery = choice == "random"
                if mystery != bool(view["features"].get("mystery")):
                    raise ValueError("Review the current franchise choices.")
                index = None if mystery else int(choice)
                if index is not None and not 0 <= index < len(view["teams"]):
                    raise ValueError("Choose an available franchise.")
                slot = view["teams"][index] if index is not None else None
                team = slot["key"] if slot else None
                signature = _quote(telegram_id, "seat", room, room_row.revision, "multi", choice)
                if action != "seat_ok":
                    if not view["can_join"] or (slot and slot["owner"] and view["my_team"] != team):
                        raise ValueError("Registration is closed or that franchise is occupied. Refresh the lobby.")
                    entry = "No additional fee" if view["my_team"] else view["entry_requirement"]
                    blocks = onboarding.review(event, config, team, "multi", entry)
                    if slot:
                        blocks[0:0] = onboarding.team_screen(event, config, team, screen="teams", mode="multi")
                    return ER.panel(blocks, [[_button("Confirm & Pay" if view["entry_fee"] and not view["my_team"]
                                                      else "Confirm Enrollment",
                                                      "seat_ok", room, choice, invite or "-", signature)],
                                             [_button("Back", "room", room, invite or "-"),
                                              _button("Close", "close", telegram_id)]])
                if not parts[4].isascii() or not compare_digest(parts[4], signature):
                    raise ValueError("Open your own enrollment review before confirming.")
                view = play.change_lobby(db, user, room, "claim", now, team=team, invite=invite,
                                         chat_id=chat_id if not private else None, consent=mystery, clock=datetime.utcnow)
                db.commit()
                return _welcome(db, user, event, config, view["my_team"], now, private=private, room_id=room)
            if action in ("release", "start", "cancel", "ready", "unready", "accept_host", "offer_host"):
                team = view["teams"][int(parts[3])]["key"] if action == "offer_host" else None
                view = play.change_lobby(db, user, room, action, now, team=team, invite=invite,
                                         chat_id=chat_id if not private else None,
                                         version=int(parts[2]) if action != "release" else None, clock=datetime.utcnow)
                db.commit()
            return _lobby_panel(view, now, private, invite=invite)
        if action in ("shopbuy", "sp", "sb"):
            if not private:
                raise ValueError("Open your private chat or the Mini App to spend stars.")
            event_id = int(parts[1])
            shop = play.dashboard(db, user, event_id, now).get("star_shop")
            if not shop:
                raise ValueError("The Star Shop is unavailable for this event.")
            entries = shop["entries"]
            index = (next((idx for idx, entry in enumerate(entries) if entry["id"] == ":".join(parts[2:])), -1)
                     if action == "shopbuy" else int(parts[2]))
            if action != "sb":
                if not 0 <= index < len(entries) or not entries[index]["available"]:
                    raise ValueError("Open the Star Shop to see which rewards are available.")
                entry = entries[index]
                return ER.panel([ER.title(entry["name"]), ER.label("Price", f'{entry["cost"]} ★'),
                                 ER.label("Available balance", f'{shop["available"]} ★')], [
                    [_button(f'Confirm · {entry["cost"]} ★', "sb", event_id, index,
                             entry["purchased"], _owner_token(telegram_id))],
                    [_button("Back", "panel", telegram_id, event_id, "shop", 0)]])
            if (not 0 <= index < len(entries) or not parts[4].isascii()
                    or not compare_digest(parts[4], _owner_token(telegram_id))):
                raise ValueError("Open your own Star Shop to confirm a reward.")
            receipt = play.buy_star_reward(db, user, event_id, entries[index]["id"], now,
                                           clock=datetime.utcnow, expected_purchases=int(parts[3]))
            db.commit()
            panel = event_panel(db, user, event_id, now, private=private, section="shop")
            return ER.panel([ER.label("Stars spent", f'{receipt["stars"]} ★'),
                             rich.paragraph("Claim your purchase under Rewards."), rich.divider(), *panel[2]], panel[1])
        if action in ("stars", "star", "wallet"):
            if not private:
                raise ValueError("Open your private chat or the Mini App to claim stars and rewards.")
            event_id = int(parts[1])
            receipt = play.claim(db, user, event_id, now, objective_id=parts[2] if action == "star" else None,
                       reward_id=int(parts[2]) if action == "wallet" and len(parts) > 2 else None, wallet=action == "wallet", clock=datetime.utcnow)
            db.commit()
            panel = event_panel(db, user, event_id, now, private=private,
                                section="rewards" if action == "wallet" else "objectives")
            if receipt.get("wallet_receipts"):
                numbers = ", ".join(str(number) for number in receipt["wallet_receipts"][-12:])
                balances = " · ".join(f"{amount:,} {key.replace('_', ' ')}" for key, amount in receipt["balances"].items())
                items = receipt.get("items", [])
                confirmation = [rich.heading("Rewards claimed"), ER.label("Receipts", numbers), ER.label("Wallet", balances)]
                if items:
                    confirmation.append(ER.label("Items", ", ".join(item["name"] for item in items[-8:])))
                if any(item["kind"] == "pack" for item in items):
                    confirmation.append(rich.paragraph(["Open earned packs with ", rich.code("/openpack"), "."]))
                return ER.panel(confirmation + [rich.divider()] + panel[2], panel[1])
            return panel
        fixture = int(parts[1])
        if action in ("fixture", "setup"):
            version, verb, value = None, "open", None
            if action == "setup":
                version, verb, value = int(parts[2]), parts[3], parts[4]
                if len(parts) > 5 and not _is_owner(parts[5], telegram_id):
                    raise ValueError("Use the setup addressed to your team.")
                if verb in ("toggle", "captain"):
                    value = int(value)
                elif verb in ("numbers", "swap"):
                    value = [int(number) for number in value.split(",")]
                elif verb == "cap_menu":
                    current = play.setup(db, user, fixture, now)
                    if current["status"] == "scheduled" and current["confirmed_xi"]:
                        return _setup_panel(current, owner=telegram_id, captain_menu=True)
                    verb = "open"
                elif verb == "xi":
                    # Buttons sent before persistent draft selection was introduced.
                    value = drafts.get(fixture)
                    if not value:
                        verb = "open"
            return _open_fixture(db, user, fixture, now, chat_id=chat_id, private=private, delivery=delivery,
                                 verb=verb, version=version, value=value)
        version = int(parts[2]) if len(parts) > 2 else None
        if action == "manage":
            return _match(db, user, fixture, now, private=private, manage=True)
        if action == "confirm":
            return "Forfeit this official fixture?", [[_button("Confirm abandon", "abandon", fixture, version),
                                                        _button("Back", "fixture", fixture)]], None
        if action == "bat":
            return _batting(db, user, fixture, version, parts[3:], now, private)
        if action == "impact":
            return _impact(db, user, fixture, version, parts[3:], now, private, delivery=delivery)
        if action == "pick":
            kinds = {"a": picks.PICK_BAT_APPROACH, "b": picks.PICK_BOWLER, "p": picks.PICK_BOWL_APPROACH,
                     "n": picks.PICK_NEW_BATSMAN, "c": "continue"}
            name, value = kinds[parts[3]], int(parts[4])
        elif action in ("pause", "resume", "switch", "abandon"):
            name, value = action, None
        else:
            raise ValueError("This control is no longer available.")
        # Which surface a switch moves to is carried, not inferred: a /playapp
        # typed in Telegram has to be able to reach the Mini App, and before
        # this the chat transport could only ever set play_mode="chat".
        # Extras start at parts[3] — parts are (action, fixture, version, ...),
        # the same offset `bat` and `impact` read with parts[3:] above.
        surface = parts[3] if name == "switch" and len(parts) > 3 else "chat"
        if surface not in ("chat", "app"):
            raise ValueError("This control is no longer available.")
        try:
            play.action(db, user, fixture, version, name, value, now, source="chat",
                        surface=surface)
            db.commit()
        except studio.ExecutionUnavailable:
            db.commit()
            raise
        return _match(db, user, fixture, now, private=private, delivery=delivery)


def _impact(db, user, fixture, version, values, now, private, *, delivery=None):
    from services import impact_player
    from handlers.cipl_play import _impact_label, impact_batting_slots
    row, room, _, _ = play._fixture(db, fixture)
    actor = play._fixture_player(db, room, row, user)
    if row.version != version or row.status != "in_progress":
        raise studio.Conflict("The match changed. Reopen the Impact Player picker.")
    opts = impact_player.cipl_options(row.state, actor.team_key, row.state["event_next_action"])
    if not row.state.get("event_impact") or not opts["can_use"]:
        raise ValueError("Impact Player is unavailable at this stage.")
    choose = lambda label, *extra: _button(label, "impact", fixture, version, *extra)
    if not values:
        rows = [[choose(_impact_label(p), p["roster_id"])] for p in opts["replaceable_players"]]
        text = "Who comes off?"
    elif len(values) == 1:
        outgoing = int(values[0])
        eligible = impact_player.cipl_incoming_for(row.state, opts["side"], outgoing, opts["incoming_options"])
        rows = [[choose(_impact_label(p), outgoing, p["roster_id"])] for p in eligible]
        text = "Who comes on?"
    elif len(values) == 2:
        outgoing, incoming = map(int, values)
        rows = [[choose(f"#{index + 1} · {label}", outgoing, incoming, index)]
                for index, label in impact_batting_slots(row.state, opts["side"], outgoing)]
        text = "Where should the substitute bat?"
    else:
        outgoing, incoming, position = map(int, values)
        play.action(db, user, fixture, version, "impact", {"inRosterId": incoming, "outRosterId": outgoing,
                                                          "batPosition": position}, now, source="chat")
        db.commit()
        return _match(db, user, fixture, now, private=private, delivery=delivery)
    return text, [*rows, [_button("Cancel", "fixture", fixture)]], None



def _batting(db, user, fixture, version, values, now, private):
    from handlers.live_batting import _menu
    from services import live_batting

    row, room, _, _ = play._fixture(db, fixture)
    actor = play._fixture_player(db, room, row, user)
    if not row.state or row.version != version or row.status != "in_progress":
        raise studio.Conflict("The match changed. Reopen Manage batting.")
    if row.state["bat_team_id"] != actor.team_key or row.state["play_mode"] != "chat" or row.state.get("event_paused"):
        raise ValueError("Only the active batting captain may use this menu.")
    options = live_batting.options(row.state, row.state["event_next_action"], can_control=True)
    if not options["canManage"]:
        raise ValueError(options["message"])
    step = values[0]
    if step in ("r", "o"):
        first, second = map(int, values[1:])
        data = {"token": options["token"]}
        if step == "r":
            name = "retire_batsman"
            data.update(outRosterId=first, inRosterId=second)
        else:
            name = "live_batting_order"
            order = [p["id"] for p in options["waiting"]]
            if min(first, second) < 0 or max(first, second) >= len(order) or abs(first - second) != 1:
                raise ValueError("Invalid batting position.")
            order[first], order[second] = order[second], order[first]
            data["rosterIds"] = order
        row = play.action(db, user, fixture, version, name, data, now, source="chat")
        db.commit()
        options = live_batting.options(row.state, row.state["event_next_action"], can_control=True)
    def picker(label, action, *parts):
        if action == "x":
            return _button(label, "fixture", fixture)
        return _button(label, "bat", fixture, row.version, action, *parts[1:])
    text, keyboard = _menu(fixture, options, outgoing=int(values[1]) if step == "p" else None, button=picker)
    return text, [list(line) for line in keyboard.inline_keyboard], None


def due_setup_updates():
    with get_session() as db:
        return db.scalars(select(StudioFixture.id).join(
            StudioMatchPicker, StudioMatchPicker.match_id == StudioFixture.id
        ).join(StudioCompetition).join(StudioEvent).where(
            StudioMatchPicker.match_kind.in_(play.SETUP_PICKERS),
            StudioMatchPicker.over_key.is_(None),
            StudioMatchPicker.version < StudioFixture.version,
            StudioEvent.status.not_in(("deleted", "draft")),
        ).distinct().order_by(StudioFixture.id).limit(24)).all()


def _setup_messages(fixture, force):
    from models import User

    with get_session() as db:
        row, room, event, config = play._fixture(db, fixture)
        managers = play._managers(db, room, row)
        records = db.scalars(select(StudioMatchPicker).where(
            StudioMatchPicker.match_id == fixture, StudioMatchPicker.match_kind.in_(play.SETUP_PICKERS)
        )).all()
        terminal = row.status != "scheduled"
        for record in records:
            side = row.home if record.match_kind == play.SETUP_PICKERS[0] else row.away
            if side not in managers:
                continue
            actor = managers[side]
            user = db.get(User, actor.user_id)
            if user.is_banned or (record.chat_id > 0 and record.chat_id != user.telegram_id):
                continue
            requested = force == (record.chat_id, user.telegram_id)
            if not requested and (record.over_key or record.version >= row.version):
                continue
            panel = play._setup_view(db, room, event, row, config, actor, managers)
            yield (record.match_kind, record.chat_id, record.message_id, record.version, row.version,
                   terminal, requested, bool(panel["toss"]), _setup_panel(panel, owner=user.telegram_id))


def _save_setup_message(fixture, kind, chat, previous, version, terminal, message):
    with get_session() as db:
        db.execute(sql_update(StudioMatchPicker).where(
            StudioMatchPicker.match_kind == kind, StudioMatchPicker.match_id == fixture,
            StudioMatchPicker.chat_id == chat, StudioMatchPicker.version == previous,
        ).values(version=version, message_id=message, over_key="closed" if terminal else None))
        db.commit()


async def send_setup_updates(bot, fixture, *, force=None, coin_version=None):
    loop = asyncio.get_running_loop()
    locks = _setup_locks.get(loop)
    if locks is None:
        locks = _setup_locks[loop] = tuple(asyncio.Lock() for _ in range(64))
    async with locks[fixture % len(locks)]:
        try:
            messages = await asyncio.to_thread(lambda: list(_setup_messages(fixture, force)))
        except play.CompetitionUnavailable:
            return
        for kind, chat, message, previous, version, terminal, requested, tossed, (text, buttons, blocks) in messages:
            blocks = blocks or ER.from_html(text)
            markup = InlineKeyboardMarkup(buttons) if buttons else None
            try:
                if message and requested and tossed and not terminal and coin_version == previous == version - 1:
                    from services.match_broadcast import animate_coin_toss

                    await animate_coin_toss(lambda frame: bot.edit_message_text(
                        frame, chat_id=chat, message_id=message, parse_mode="HTML", reply_markup=None))
                # A deliberate reopen brings the prompt back to the bottom only
                # if Telegram can no longer edit the tracked message.
                if message and not await rich.edit_rich_message(
                        bot, chat, message, blocks, reply_markup=markup, fallback_text=text):
                    try:
                        with rich.legacy_delivery():
                            await bot.edit_message_text(text, chat_id=chat, message_id=message,
                                                        parse_mode="HTML", reply_markup=markup)
                    except BadRequest as exc:
                        if "not modified" not in str(exc).lower():
                            message = None
                if not message:
                    sent = await rich.send_rich_message(bot, chat, blocks, text, reply_markup=markup)
                    message = sent.message_id
            except (Forbidden, BadRequest):
                # A DM may be unavailable until the manager starts the bot.
                message = None
            except Exception:
                logger.exception("Unable to refresh setup for fixture %s in chat %s", fixture, chat)
                continue
            await asyncio.to_thread(_save_setup_message, fixture, kind, chat, previous, version, terminal, message)


async def send_timeout_prompt(bot, fixture, *, skip_chat=None, both_captains=False):
    from models import User
    def load():
        with get_session() as db:
            row, room, event, _ = play._fixture(db, fixture)
            if (not row.state or row.state["play_mode"] != "chat"
                    or row.state.get("event_paused") or event.status == "paused"):
                return []
            turn = play._actor(row.state)
            teams = (turn,) if row.status == "in_progress" and turn and not both_captains else (row.home, row.away)
            captains = db.scalars(select(User).join(StudioParticipant, StudioParticipant.user_id == User.id).where(
                StudioParticipant.competition_id == room.id, StudioParticipant.team_key.in_(teams),
                User.is_banned.is_(False))).all()
            prompts = {}
            owners = {captain.telegram_id: captain for captain in captains}
            for destination in play.fixture_chats(db, row, room, captains):
                if destination == skip_chat or not captains:
                    continue
                captain = owners.get(destination) if destination > 0 else captains[0]
                if not captain:
                    continue
                delivery = []
                panel = _match(db, captain, fixture, datetime.utcnow(), private=destination > 0, delivery=delivery)
                prompts[destination] = (delivery[0], panel)
            return prompts.items()

    try:
        for chat, (picker, (text, buttons, blocks)) in await asyncio.to_thread(load):
            await broadcast.present_picker(bot, chat, picker, text, buttons, blocks or ER.from_html(text))
    except Exception:
        logger.exception("Unable to send the next prompt for competition fixture %s", fixture)

async def _show(update, context, parts, *, edit=False, stats_query=None):
    chat, user = update.effective_chat, update.effective_user
    if not chat or not user:
        return
    try:
        if parts[0] == "award_art":
            if chat.type != "private":
                raise ValueError("Open the graphic in your private chat or Mini App.")
            photo = await asyncio.to_thread(_award_photo, user.id, int(parts[1]), parts[2] if len(parts) > 2 else "champion")
            await update.effective_message.reply_photo(photo)
            return
        if parts[0] == "ei":
            if not _is_owner(parts[1], user.id):
                raise ValueError("Open your own /event menu.")
            photo = await asyncio.to_thread(_player_photo, user.id, int(parts[2]), parts[3], chat.type == "private")
            await update.effective_message.reply_photo(photo)
            return
        delivery = []
        text, buttons, blocks = await asyncio.to_thread(
            _dispatch, user.id, chat.id, chat.type == "private", parts,
            context.user_data.setdefault("competition_xi", {}), delivery,
            context.user_data.setdefault("event_stats_searches", {}), stats_query)
        blocks = blocks or ER.from_html(text)
        markup = InlineKeyboardMarkup(buttons) if buttons else None
        action = parts[0]
        if delivery:
            picker = delivery[0]
            if isinstance(picker, int):
                coin_version = int(parts[2]) if action == "setup" and parts[3] == "coin" else None
                await send_setup_updates(context.bot, picker, force=(chat.id, user.id), coin_version=coin_version)
                return
            started = action == "setup" and parts[3] == "start"
            source = update.callback_query.message if edit and action in (
                "setup", "pick", "pause", "switch", "resume", "abandon", "impact") else None
            if action == "setup":
                await send_setup_updates(context.bot, picker.match_id)
            await broadcast.present_picker(context.bot, chat.id, picker, text, buttons, blocks,
                                           source_id=source.message_id if source and action != "setup" else None)
            if action in ("pick", "abandon") or started:
                await send_timeout_prompt(context.bot, picker.match_id, skip_chat=chat.id, both_captains=started)
            return
        if chat.type != "private" and action in ("ask_start", "ask_cancel", "invite_code", "seat", "mseat"):
            await rich.send_rich_message(context.bot, chat.id, blocks, text, reply_markup=markup)
            return
        room_button = next((b.callback_data for row in buttons for b in row
                            if (b.callback_data or "").startswith("ec:room:")), None)
        if chat.type != "private":
            from services import event_studio_lobby_card as group_card
            room_id = (int(room_button.split(":")[2]) if room_button and action == "create" else int(parts[1])
                       if action in ("room", "seat_ok", "release", "start", "cancel", "ready", "unready",
                                     "offer_host", "accept_host") else None)
            if room_id and await asyncio.to_thread(group_card.is_hosting_card, room_id, chat.id):
                updated = await group_card.send_due(context.bot, room_id, chat.id, refresh=action == "room")
                if not updated and not edit and action == "room":
                    await update.effective_message.reply_text("Use the registration card already posted in this group.")
                if action not in ("create", "seat_ok"):
                    return
        if edit:
            if await rich.edit_rich(update.callback_query, blocks, text, reply_markup=markup):
                return
            await rich.send_rich_message(context.bot, chat.id, blocks, text, reply_markup=markup)
        else:
            await rich.send_rich_message(context.bot, chat.id, blocks, text, reply_markup=markup,
                                         native_buttons=action in ("browser", "open", "panel", "teams", "es", "ep", "et"))
    except play.participation.AlreadyParticipating as exc:
        current = exc.current
        blocks = [ER.title("⚠️ ALREADY PARTICIPATING"), rich.paragraph("Complete your current Live Event before joining another.")]
        if chat.type == "private":
            blocks += [ER.label("Event", current['event']), ER.label("Team", current['team']), ER.label("Mode", current['mode']),
                       ER.label("Status", current['status']), ER.label("Progress", f"{current['played']}/{current['total']} matches")]
        rows = [[_button("Continue Current Event", "my_active", user.id)],
                [_button("Back", "browser", user.id, 0), _button("Close", "close", user.id)]]
        await rich.send_rich_message(context.bot, chat.id, blocks, ER.compatibility_html(blocks),
                                     reply_markup=InlineKeyboardMarkup(rows))
    except studio.Conflict as exc:
        if parts[0] in ("setup", "pick", "pause", "switch", "resume", "abandon", "bat", "impact"):
            await _show(update, context, ["fixture", parts[1]], edit=edit)
            return
        await update.effective_message.reply_text(str(exc))
        if parts[0] in ("seat_ok", "start", "cancel", "ready", "unready", "accept_host", "offer_host"):
            await _show(update, context, ["room", parts[1], parts[3] if parts[0] == "seat_ok" else "-"], edit=edit)
    except (studio.ExecutionUnavailable, ValueError) as exc:
        await update.effective_message.reply_text(str(exc))
    except (IndexError, KeyError):
        logger.exception("Live Events control could not render: %s", parts[0])
        await update.effective_message.reply_text("That control is unavailable. Reopen /event.")
    except Exception:
        logger.exception("Live Events screen failed: %s", parts[0])
        await update.effective_message.reply_text("The event screen could not load. Try /event again.")


def _award_photo(telegram_id, event_id, key):
    from base64 import b64decode
    from handlers.event_studio import _user
    from models_events import StudioAwardMedia

    with get_session() as db:
        user = _user(db, telegram_id)
        event = play._event(db, event_id)
        member = play.membership(db, event, user.id)
        media = db.get(StudioAwardMedia, member.competition_id) if member else None
        if not media or not media.images or key not in media.images:
            raise ValueError("This award graphic is not available.")
        return b64decode(media.images[key])


def _player_photo(telegram_id, event_id, key, private):
    from handlers.event_studio import _user
    from models import Player

    with get_session() as db:
        view = statistics.scope(db, _user(db, telegram_id), event_id)
        if view.private and not private:
            raise ValueError("Open this player image in your private chat.")
        totals, _, _ = statistics.aggregate(statistics.scoped_matches(db, view))
        row = next((row for row in totals if row["slug"] == key), None)
        player = db.get(Player, row["player_id"]) if row and row["player_id"] else None
        if player is not None:
            _, image, has_local = statistics.player_media(db, player.id)
            if image:
                return image
            portrait = statistics.player_image_bytes(db, player) if has_local else None
            if portrait is not None:
                return portrait
    raise ValueError("A player image is unavailable.")


async def command(update, context):
    name = update.effective_message.text.split()[0].split("@")[0].lstrip("/").lower()
    args = context.args or []
    telegram_id = update.effective_user.id
    if name == "myevent" and not args:
        await _show(update, context, ["my_active", str(telegram_id)])
    elif name == "eventhistory" and not args:
        await _show(update, context, ["my_history", str(telegram_id), "0"])
    elif name in ("eventlobby", "eventroom", "eventjoin"):
        if args:
            await _show(update, context, ["invite", args[0]])
        else:
            def hosting_room():
                with get_session() as db:
                    if update.effective_chat.type == "private":
                        from handlers.event_studio import _user
                        user = _user(db, telegram_id)
                        return db.scalar(select(StudioCompetition.id).join(StudioParticipant)
                            .where(StudioParticipant.user_id == user.id, StudioCompetition.status == "lobby")
                            .order_by(StudioCompetition.created_at.desc()).limit(1))
                    return db.scalar(select(StudioCompetition.id).where(
                        StudioCompetition.chat_id == update.effective_chat.id,
                        StudioCompetition.status == "lobby").order_by(StudioCompetition.id.desc()).limit(1))
            try:
                room = await asyncio.to_thread(hosting_room) if name != "eventjoin" else None
            except ValueError as exc:
                await update.effective_message.reply_text(str(exc))
                return
            await _show(update, context, ["room", str(room), "-"] if room else
                        ["browser" if name == "eventjoin" else "invite_help", str(telegram_id), "0"])
    elif name == "eventhelp":
        blocks = [ER.title("Live Events"), ER.grid(["Command", "Use"], [
            [rich.code(command_name), description] for command_name, description in (
                ("/event", "Browse current Live Events"), ("/myevent", "Open your tournament dashboard"),
                ("/eventjoin", "Use an invite or find a lobby"), ("/eventroom", "Check your registration"),
                ("/eventplay", "Play or resume a match"), ("/eventobjectives", "Track and claim stars"),
                *EVENT_STATISTICS_HELP)]),
                  rich.paragraph("Choose a tournament when you have several entries, or add its event ID to the command.")]
        rows = [[_button("Browse events", "browser", telegram_id, 0), _button("My Events", "joined", telegram_id, "home")],
                [_button("How to Play", "tutorial", telegram_id, 0, 0)]]
        await rich.send_rich_message(context.bot, update.effective_chat.id, blocks, ER.compatibility_html(blocks),
                                     reply_markup=InlineKeyboardMarkup(rows))
    elif name in STATS_COMMANDS:
        section = STATS_COMMANDS[name]
        has_event = bool(args and args[0].isascii() and args[0].isdigit())
        event_id = args[0] if has_event else "0"
        query = " ".join(args[int(has_event):])
        if section == "player" and len(query) > 150:
            await update.effective_message.reply_text("Enter a player name of up to 150 characters.")
            return
        if section != "player" and query:
            await update.effective_message.reply_text(f"Use /{name} or /{name} EVENT ID.")
            return
        await _show(update, context, ["et", str(telegram_id), section, event_id, "-", "0"], stats_query=query)
    elif name == "manager" and not args:
        await _show(update, context, ["career", str(telegram_id)])
    elif name in SECTIONS:
        if args and args[0].isdigit():
            await _show(update, context, ["panel", str(telegram_id), args[0], SECTIONS[name], "0"])
        else:
            await _show(update, context, ["joined", str(telegram_id), SECTIONS[name]])
    else:
        await _show(update, context, ["browser", str(telegram_id), "0"])


async def deep_link(update, context, code):
    await _show(update, context, ["invite", code])


async def route_dynamic_command(update, context, name):
    from services.event_studio_commands import EVENT_ID, FIXTURE_COMMAND

    is_event = name.startswith("event_") and EVENT_ID.fullmatch(name[6:])
    if not is_event and not FIXTURE_COMMAND.fullmatch(name):
        return False
    recipient = update.effective_message.text.split()[0].partition("@")[2]
    if recipient and recipient.lower() != context.bot.username.lower():
        return True

    def lookup():
        with get_session() as db:
            if is_event:
                return db.scalar(select(StudioEvent.id).where(StudioEvent.command_id == name[6:].upper(),
                    StudioEvent.published_number.is_not(None), StudioEvent.status != "deleted"))
            return db.scalar(select(StudioFixture.id).filter_by(telegram_command=name))

    key = await asyncio.to_thread(lookup)
    if not key:
        return False
    await _show(update, context, ["dynamic_event" if is_event else "fixture", str(key)])
    return True


async def dynamic_command(update, context):
    name = update.effective_message.text.split()[0].split("@")[0][1:].lower()
    if await route_dynamic_command(update, context, name):
        raise ApplicationHandlerStop


#: ``chat`` and ``app`` both open the surface switch; which surface they move to
#: is carried as a value, not inferred from the transport the command arrived on
#: — see ``_dispatch``'s ``switch`` branch.
_MATCH_VERB = {"clear": "confirm", "chat": "switch", "app": "switch"}
_MATCH_SURFACE = {"chat": "chat", "app": "app"}
_MATCH_EXTRA = {"bat": ("n",)}


async def match_command(update, context, match, action):
    row = str(match)
    if action in ("match", "manage", "recover"):
        def paused():
            with get_session() as db:
                fixture, _, _, _ = play._fixture(db, match)
                return bool((fixture.state or {}).get("event_paused"))
        if action == "recover":
            # /rcl re-presents a live fixture; a paused one is /continue's job,
            # exactly as a paused ordinary match sends you to /saved.
            try:
                if await asyncio.to_thread(paused):
                    from handlers.event_studio import PAUSED_TEXT
                    await update.effective_message.reply_text(PAUSED_TEXT)
                    return
            except ValueError as exc:
                await update.effective_message.reply_text(str(exc))
                return
        await _show(update, context, ["manage" if action == "manage" else "fixture", row])
    else:
        def version():
            with get_session() as db:
                fixture, _, _, _ = play._fixture(db, match)
                return fixture.version
        try:
            current = await asyncio.to_thread(version)
        except ValueError as exc:
            await update.effective_message.reply_text(str(exc))
            return
        verb = _MATCH_VERB.get(action, action)
        parts = [verb, row, str(current)]
        surface = _MATCH_SURFACE.get(action)
        if verb == "switch" and surface:
            parts.append(surface)
        # "bat" has steps; "n" is the one that opens the menu, as the
        # "🏏 Manage batting" button sends.
        parts.extend(_MATCH_EXTRA.get(action, ()))
        await _show(update, context, parts)


async def callback(update, context):
    query = update.callback_query
    parts = query.data.split(":")[1:]
    if parts[0] == "player":
        await query.answer()
        return
    if parts[0] == "es" and len(parts) == 8 and parts[6] == "q":
        user = update.effective_user
        if not _is_owner(parts[1], user.id):
            await query.answer("Open your own /event menu.", show_alert=True)
            return
        await query.answer()
        prompt = await query.message.reply_text(
            f'<a href="tg://user?id={user.id}">{escape(user.first_name)}</a>, reply with a player name.',
            parse_mode="HTML", reply_markup=ForceReply(selective=True, input_field_placeholder="Player name"))
        prompts = context.user_data.setdefault("event_player_search", {})
        prompts[update.effective_chat.id] = (prompt.message_id, parts[2:6])
        return
    await query.answer()
    await _show(update, context, parts, edit=True)


async def player_search_reply(update, context):
    message = update.effective_message
    prompts = context.user_data.get("event_player_search", {})
    saved = prompts.get(message.chat.id)
    if not saved or not message.reply_to_message or message.reply_to_message.message_id != saved[0]:
        return
    name = message.text.strip()
    if not name or len(name) > 150:
        await message.reply_text("Enter a player name of up to 150 characters.")
    else:
        _, (event_id, board, team, scope_code) = prompts.pop(message.chat.id)
        await _show(update, context, ["player", event_id, name, board, team, scope_code])
    raise ApplicationHandlerStop


async def quickselect_reply(update, context):
    """Apply numbered picks against the picker the captain replied to."""
    message = update.effective_message
    target = getattr(message, "reply_to_message", None)
    markup = getattr(target, "reply_markup", None)
    if not markup:
        return False
    tokens = re.split(r"[\s,]+", (message.text or "").strip())
    if len(tokens) < 2 or not all(token.isascii() and token.isdecimal() for token in tokens):
        return False
    for line in markup.inline_keyboard:
        for button in line:
            parts = (button.callback_data or "").split(":")
            if len(parts) != 7 or parts[:2] != ["ec", "setup"] or parts[4] != "toggle":
                continue
            if not _is_owner(parts[6], update.effective_user.id):
                return False
            await _show(update, context, ["setup", parts[2], parts[3], "numbers", ",".join(tokens), parts[6]])
            return True
    return False


async def change_xi(update, context):
    """Route /change to the captain's saved official setup in this chat."""
    from handlers.event_studio import _user

    chat_id = update.effective_chat.id
    telegram_id = update.effective_user.id
    reply = getattr(update.effective_message, "reply_to_message", None)

    def find():
        with get_session() as db:
            user = _user(db, telegram_id)
            picker = StudioMatchPicker
            rows = db.execute(select(picker.match_id, picker.version, picker.message_id)
                .join(StudioFixture, StudioFixture.id == picker.match_id)
                .join(StudioParticipant, StudioParticipant.competition_id == StudioFixture.competition_id)
                .where(picker.chat_id == chat_id, picker.over_key.is_(None), StudioFixture.status == "scheduled",
                       StudioParticipant.user_id == user.id, or_(
                           (picker.match_kind == play.SETUP_PICKERS[0]) & (StudioParticipant.team_key == StudioFixture.home),
                           (picker.match_kind == play.SETUP_PICKERS[1]) & (StudioParticipant.team_key == StudioFixture.away)
                       ))).all()
            return [row for row in rows if reply is None or row.message_id == reply.message_id]

    try:
        rows = await asyncio.to_thread(find)
    except ValueError:
        return False
    if not rows:
        return False
    if len(rows) > 1:
        await update.effective_message.reply_text("Reply to the Playing XI card with /change <out> <in>.")
        return True
    args = list(context.args or ())
    if len(args) != 2 or not all(arg.isascii() and arg.isdecimal() for arg in args):
        await update.effective_message.reply_text("Use /change <out> <in> — e.g. /change 2 13.")
        return True
    match, version, _ = rows[0]
    await _show(update, context, ["setup", str(match), str(version), "swap", ",".join(args), _owner_token(telegram_id)])
    return True
