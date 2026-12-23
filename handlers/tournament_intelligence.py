"""Flagged Telegram tournament intelligence and coordination."""

import asyncio
from html import escape
import logging
import re
from threading import Lock
from time import monotonic

from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup as Keyboard
from telegram.error import BadRequest

from database import get_session
from models import Tournament, TournamentMatch, TournamentTeam, User
from services import tournament_coordination as coordination, tournament_intelligence as intel
from services import tournament_queries as queries, tournament_service as ts, tournament_spectators

logger = logging.getLogger(__name__)
COMMANDS = {
    "thub": "hub", "tfixtures": "mine", "tlive": "live", "tpending": "pending", "tresults": "results",
    "ttable": "table", "tstats": "player", "tcompare": "compare", "tqualify": "qualification",
    "tnrr": "nrr", "tform": "form", "tanalytics": "analytics", "tlegacy": "legacy", "treport": "report",
    "tscout": "scout", "tfinishers": "finishers", "tfans": "fans", "tready": "ready", "tbusy": "busy", "tavailable": "available", "tchallenge": "challenge",
}
TABS = (("My fixtures", "mine"), ("Points table", "table"), ("Live matches", "live"),
        ("Recent results", "results"), ("Qualification", "qualification"), ("Player stats", "leaders"),
        ("Team rankings", "table"), ("Records", "legacy"), ("Analytics", "analytics"),
        ("Availability", "available"), ("Fan vote", "fans"), ("CMU Insider", "report"))
COORDINATION = {"ready", "busy", "available", "challenge"}
VIEW_FLAGS = {**queries.VIEW_FEATURE, "available": "availability", "fans": "spectator"}
EXIT_ID = re.compile(r"^#(\d{1,10})(?:\s+|$)")
_seen = {}
_seen_lock = Lock()


def _throttled(tg_id, chat_id):
    now = monotonic()
    key = (tg_id, chat_id)
    with _seen_lock:
        if now - _seen.get(key, -100) < 1:
            return True
        if len(_seen) >= 4096:
            _seen.clear()
        _seen[key] = now
    return False


def parse_query(text):
    text = text.strip().rstrip("?").strip()
    actions = {
        "show points table": "table", "show team rankings": "table", "show my remaining fixtures": "mine",
        "show my fixtures": "mine", "show recent results": "results", "show live matches": "live",
        "who is available to play": "available", "who has orange cap": "leaders", "who has purple cap": "leaders",
        "who is in best form": "form", "show top finishers": "finishers", "show records": "legacy", "show tournament hub": "hub",
    }
    if text.casefold() in actions:
        return actions[text.casefold()], "", {}
    patterns = (
        (r"show (s\d{1,5}) final", "final"),
        (r"best players under (\d{1,3}) ovr", "scout"),
        (r"show (.+) squad", "squad"),
        (r"show (.+?)\s+(s\d{1,5}) stats", "player"),
        (r"show (.+) stats", "player"),
        (r"can (.+?) finish in the top (?:two|2)", "top2"),
        (r"can (.+) qualify", "qualification"),
        (r"how much nrr does (.+) need", "nrr_instructions"),
        (r"compare (.+?) and (.+)", "compare"),
    )
    for pattern, view in patterns:
        match = re.fullmatch(pattern, text, re.IGNORECASE)
        if match:
            a = match[1]
            if view == "compare":
                return view, a + " | " + match[2], {}
            if view == "top2":
                return "qualification", a, {"top": 2}
            return view, a, {"season": match[2].lower()} if len(match.groups()) == 2 else {}
    return None


def _buttons(tour, config, actor):
    buttons = [Button(label, callback_data=f"tintel:{tour.id}:{view}:{actor if view in ('mine', 'available') else 0}")
               for label, view in TABS
               if intel.enabled(config, VIEW_FLAGS[view])]
    if intel.enabled(config, "hub"):
        buttons.append(Button("Refresh", callback_data=f"tintel:{tour.id}:hub:0"))
    return Keyboard([buttons[i:i + 2] for i in range(0, len(buttons), 2)]) if buttons else None


def _fixture_lines(data, limit=10):
    lines = [f"#{row['id']}  {' v '.join(row['teams'])} · {row['result'] or row['status']}"
             for row in data["fixtures"][:limit]]
    if data["total"] > limit:
        lines.append(f"Showing {limit} of {data['total']} fixtures.")
    if data["locked"]:
        lines.append(f"{data['locked']} fixtures pending release.")
    return lines or ["No fixtures to show."]


def _leader_lines(data, limit=3):
    lines = []
    for board, rows in data.items():
        leaders = ", ".join("{} ({})".format(row["name"], row["value"]) for row in rows[:limit])
        if leaders:
            lines.append(f"{board.title()} · {leaders}")
    return lines or ["No tournament batting or bowling records are available."]



def _player_lines(data):
    if not data["available"]:
        return [data["message"], *[f"#{r['id']} {r['name']} ({r['version'] or 'version unknown'})"
                                    for r in data["candidates"] if r["id"]]]
    head = f"{data['name']} · {'Card' if data['card_only'] else 'Verified card family'} #{data['id']}"
    lines = [head]
    items = list(data["seasons"])
    if data["total"]:
        items.insert(0, {"name": f"Combined {data['format']} · {data['overs']} overs", "stats": data["total"]})
    for row in items[:10]:
        stat = row["stats"]
        if stat is None:
            lines.append(f"{row['name']} · {row['missing']}")
            continue
        bat, bowl = stat["batting"], stat["bowling"]
        lines.append(f"{row['name']} · {stat['appearances']} appearances · {bat['runs']} runs · {bowl['wickets']} wickets")
        if bat["average"] is not None or bowl["economy_per_six_balls"] is not None:
            lines.append(f"Batting average {bat['average'] if bat['average'] is not None else '—'} · "
                         f"Bowling economy per six balls {bowl['economy_per_six_balls'] if bowl['economy_per_six_balls'] is not None else '—'}")
    if len(items) > 10:
        lines.append("Use a season selector for older records.")
    if any(not entry["included_in_total"] for entry in data["seasons"]):
        lines.append("Combined totals require a matching format and verified match evidence.")
    return lines


def _render(view, data):
    if view == "hub":
        p = data["progress"]
        lines = [data["name"], f"{p['stage']} · {p['completed']}/{p['confirmed']} confirmed fixtures completed",
                 f"{p['live']} live · {p['remaining']} confirmed remaining"]
        if p["unresolved"]:
            lines.append(f"{p['unresolved']} fixtures awaiting opponents")
        if p["playoffs_unseeded"]:
            lines.append("Playoff fixtures are yet to be determined.")
        if p["schedule_open_ended"]:
            lines.append("Progress counts recorded fixtures in an open-ended schedule.")
        lines.extend([f"{t['name']} · " + " · ".join(f"{r['name']} {r['points']} pts" for r in t["teams"][:3])
                      for t in data["tables"] if t["teams"]][:4])
        lines.extend(_leader_lines(data["leaders"], 1))
        if data["results"]["total"]:
            lines += ["", "Recent results", *_fixture_lines(data["results"], 3)[:3]]
        if data["live"]["total"]:
            lines += ["", "Live matches", *_fixture_lines(data["live"], 3)[:3]]
        return lines
    if view in ("mine", "live", "pending", "results"):
        return _fixture_lines(data)
    if view == "table":
        return [line for group in data["tables"][:8] for line in
                [group["name"], *[f"{i}. {r['name']} · {r['points']} pts · NRR {r['nrr']:+.3f}"
                                  for i, r in enumerate(group["teams"][:12], 1)]]]
    if view == "leaders":
        return _leader_lines(data)
    if view == "player":
        return _player_lines(data)
    if view == "compare":
        return [line for player in data["players"] for line in [*_player_lines(player)[:4], ""]]
    if view == "qualification":
        lines = [f"{data['team']} · {data['status'].replace('_', ' ').capitalize()}"]
        if "best_rank" in data:
            lines.append(f"Possible rank {data['best_rank']}–{data['worst_rank']} · Top {data['spots']} cutoff")
        if data.get("wins_to_guarantee") is not None:
            lines.append(f"{data['wins_to_guarantee']} further wins guarantee this cutoff.")
        if data.get("reason"):
            lines.append(data["reason"])
        if data.get("fixtures"):
            lines.append("Relevant fixture IDs " + ", ".join(f"#{row['id']}" for row in data["fixtures"][:12]))
        return lines
    if view == "nrr":
        return [data["team"], data["reason"]] if not data["available"] else [
            f"{data['team']} need a win by {data['margin']} runs · Projected NRR {data['nrr']:+.3f}",
            data["assumption"]]
    if view == "squad":
        return [data["team"], *(f"{r['name']} · {r['role']}" for r in (data["players"] or [])[:25])] if data["players"] else [
            f"{data['team']} squad data is unavailable."]
    if view in ("legacy", "final"):
        return [f"{r['name']} · {r['ref']} · Champion {(r['honours'].get('champion') or {}).get('team') or 'unavailable'}"
                + (f" · {r['final_result']}" if r["final_result"] else "") for r in data["seasons"][:12]] or [
            "No verified season record is available for this selection."]
    if view == "scout":
        return [f"Highest-rated registered players under {data['cutoff']} OVR",
                *(f"{row['name']} · {row['team']} · {row['rating']} OVR" for row in data["players"])] if data["players"] else [
            "No matching roster entries are available."]
    if view in ("analytics", "form", "finishers"):
        lines = [f"{data['scorecards']} confirmed scorecards · {data['delivery_scorecards']} with usable deliveries"]
        if view == "form":
            for metric in ("runs", "wickets"):
                rows = [(sum(row[metric] or 0 for row in p["form"]), p) for p in data["recent"]]
                best = sorted(rows, key=lambda row: -row[0])[:3]
                lines.extend(f"{p['name']} · {total} {metric} in {len(p['form'])} recent appearances" for total, p in best if total)
            return lines
        if view == "finishers":
            entries = sorted((row for row in data["phases"] if row["phase"] == "death" and row["side"] == "bat"),
                             key=lambda row: -row["runs"])
            return [*lines, *(f"{r['name']} · {r['runs']} death-phase runs off {r['balls']} balls" for r in entries[:5]),
                    *([] if entries else ["No players meet the minimum delivery sample."])]
        for label in ("powerplay", "middle", "death"):
            pick = max((row for row in data["phases"] if row["phase"] == label and row["side"] == "bat"),
                       key=lambda row: row["runs"], default=None)
            if pick:
                lines.append(f"{label.title()} · {pick['name']} · {pick['runs']} runs off {pick['balls']} balls")
        return lines
    return data["lines"]


def _parse_args(view, query, extra):
    parts = [piece.strip() for piece in query.split(" | ")]
    args = extra.copy()
    if view == "qualification" and len(parts) == 3:
        if not parts[1].lstrip("#").isdigit() or len(parts[1]) > 11:
            raise ValueError("Use /tqualify Team | fixture ID | home, away, tie or no_result.")
        return parts[0], {"fixture_id": int(parts[1].lstrip("#")), "outcome": parts[2].lower()}
    if view == "nrr":
        if len(parts) != 4 or any(not re.fullmatch(r"#?\d{1,10}", p) for p in parts[1:]):
            raise ValueError("Use /tnrr Team | fixture ID | defending runs | legal balls per innings.")
        return parts[0], dict(zip(("fixture_id", "runs", "balls"), (int(p.lstrip("#")) for p in parts[1:])))
    if view == "player" and len(parts) == 2 and re.fullmatch(r"(?:s|[ts]:)\d{1,9}", parts[1], re.I):
        args["season"] = parts[1].lower()
        return parts[0], args
    return query, args


def _command_conflict(session, name):
    from handlers import challenge
    return (challenge.is_tournament_command(name, session) or challenge.is_tournament_view_command(name, session)
            or challenge.is_fixtures_command(name, session) or challenge.is_challenge_league_command(name, session)[0])


def _execute(tg_id, chat_id, group, view, query, extra, tid, smart, command_name=None):
    with get_session() as session:
        try:
            if command_name and _command_conflict(session, command_name):
                return None, None, None
            tour, choices = intel.resolve_telegram(session, tg_id, chat_id, group, tid)
            if not tour:
                if choices and not smart:
                    return ("Choose a tournament with its ID, for example /thub #"
                            + str(choices[0].id) + "\n" + "\n".join(f"#{r.id} {r.name}" for r in choices), None, None)
                return (None if smart else "Tournament intelligence is unavailable in this chat.", None, None)
            config = intel.settings(session, tour)
            if smart and not intel.enabled(config, "smart_chat"):
                return None, None, None
            if view == "fans":
                if not group or not intel.enabled(config, "spectator"):
                    raise ValueError("Fan voting is available in this tournament's group when enabled.")
                if query and not re.fullmatch(r"[1-9]\d{0,9}", query):
                    raise ValueError("Use /tfans or /tfans FIXTURE_ID.")
                fixture_id, teams = tournament_spectators.ballot(session, tour, int(query) if query else None)
                lines = [f"Fan favourite · Fixture #{fixture_id}", *(f"{name} · {votes} votes" for _, name, votes in teams)]
                keyboard = Keyboard([[Button(name[:45], callback_data=f"tifan:{tour.id}:{fixture_id}:{key}")
                                      for key, name, _ in teams]])
                return "\n".join(lines), keyboard, None
            if view == "nrr_instructions":
                return ("Use /tnrr Team | fixture ID | defending runs | legal balls per innings."
                        if intel.enabled(config, "qualification") else None), None, None
            if view in COORDINATION and (not group or not intel.enabled(config, "availability")):
                raise ValueError("Availability is disabled or this is outside the tournament group.")
            if view in ("ready", "busy"):
                coordination.set_ready(session, tour, tg_id, chat_id, config, view == "ready")
                session.commit()
                span = config.get("availability_minutes", 60)
                return (f"Available for {span} minutes. See /tavailable or clear with /tbusy."
                        if view == "ready" else "Availability cleared."), None, None
            if view == "available":
                entries = coordination.eligible(session, tour, tg_id, chat_id)
                lines = [f"#{fx.id} · {own.name} v {other.name} · player {uid}" for fx, own, other, uid in entries[:12]]
                return ("\n".join(["Available opponents", *lines, "Use /tchallenge FIXTURE_ID PLAYER_ID."])
                        if lines else "No opted-in opponents have an open fixture with you."), None, None
            if view == "challenge":
                match = re.fullmatch(r"#?(\d{1,10})\s+(\d{1,16})", query)
                if not match:
                    raise ValueError("Use /tchallenge FIXTURE_ID PLAYER_ID from /tavailable.")
                fx, guest = map(int, match.groups())
                token, name = coordination.invite(session, tour, tg_id, chat_id, fx, guest)
                session.commit()
                keyboard = Keyboard([[Button(label, callback_data=f"tinvite:{tour.id}:{fx}:{token}:{key}")
                                      for label, key in (("Accept", "y"), ("Decline", "n"))]])
                return f'<a href="tg://user?id={guest}">{escape(name)}</a> · Fixture #{fx} challenge. Expires in 10 minutes.', keyboard, "HTML"
            text, args = _parse_args(view, query, extra)
            data = queries.get(session, tour, config, tg_id, view, text, args)
            message = "\n".join(_render(view, data)).strip() or "Tournament data is unavailable."
            return message[:3800], _buttons(tour, config, tg_id), None
        except ValueError as exc:
            session.rollback()
            return str(exc), None, None


async def _show(update, view, query="", args=None, tid=None, smart=False, command_name=None):
    chat, user, message = update.effective_chat, update.effective_user, update.effective_message
    if not chat or not user or not message or len(query) > 160 or _throttled(user.id, chat.id):
        return
    try:
        text, keyboard, mode = await asyncio.to_thread(_execute, user.id, chat.id, chat.type != "private",
                                                        view, query, args or {}, tid, smart, command_name)
        if text:
            await message.reply_text(text, reply_markup=keyboard, parse_mode=mode)
    except Exception:
        logger.exception("Tournament intelligence view %s unavailable", view)
        if not smart:
            await message.reply_text("Tournament intelligence is temporarily unavailable.")


async def command(update, context):
    msg = update.effective_message
    name = msg.text.split(maxsplit=1)[0].split("@")[0][1:].lower()
    query = " ".join(context.args)
    match = EXIT_ID.match(query)
    tid = None
    # In /tstats, #123 refers to a card. Use /tstats tour:123 NAME
    # for explicit tournament selection.
    explicit = re.match(r"^tour:(\d{1,10})(?:\s+|$)", query, flags=re.I)
    if explicit or (match and name not in ("tstats", "tchallenge")):
        selected = explicit or match
        tid, query = int(selected[1]), query[selected.end():]
    if tid is not None and not 0 < tid < 2**31:
        await msg.reply_text("Select a valid tournament ID.")
        return
    await _show(update, COMMANDS[name], query, tid=tid, command_name=name)


async def smart_query(update, context):
    message = update.effective_message
    if not message or not message.text:
        return
    text = message.text.strip()
    username = context.bot.username
    prefix = re.match(rf"^(?:@{re.escape(username)}\b[\s,:]*|tournament:\s*)", text, re.I)
    reply = message.reply_to_message
    if prefix:
        text = text[prefix.end():]
    elif not reply or not reply.from_user or reply.from_user.id != context.bot.id:
        return
    selected = parse_query(text)
    if selected:
        view, query, args = selected
        await _show(update, view, query, args, smart=True)


async def callback(update, context):
    q = update.callback_query
    _, tid, view, owner = q.data.split(":")
    if int(owner) not in (0, q.from_user.id):
        await q.answer("This button is for the player who opened the view.", show_alert=True)
        return
    await q.answer()
    await _show(update, view, tid=int(tid))


def _respond(tid, actor, chat_id, fx, token, accepted):
    with get_session() as session:
        tour, _ = intel.resolve_telegram(session, actor, chat_id, True, tid)
        user = session.query(User).filter_by(telegram_id=actor).first()
        if not tour or not intel.enabled(intel.settings(session, tour), "availability") or not user:
            raise ValueError("This challenge is unavailable.")
        result = coordination.respond(session, tour, actor, chat_id, fx, token, accepted)
        launch = None
        if result:
            row, requester_team, recipient_team, requester = result
            launch = (tour.id, row.id, requester_team.id, recipient_team.id, requester)
        session.commit()
        return launch


async def _start_setup(update, context, launch):
    tid, fixture_id, requester_team_id, recipient_team_id, requester = launch
    actor = update.effective_user.id
    with get_session() as session:
        tour = session.get(Tournament, tid)
        chat_id = update.effective_chat.id
        if not tour or chat_id != tour.announce_chat_id or not intel.enabled(intel.settings(session, tour), "availability"):
            raise ValueError("This tournament challenge is unavailable.")
        fixture = session.get(TournamentMatch, fixture_id)
        if not fixture or fixture.tournament_id != tour.id:
            raise ValueError("This tournament fixture is unavailable.")
        if not any(row.id == fixture_id and own.id == requester_team_id and other.id == recipient_team_id and guest == actor
                   for row, own, other, guest in coordination.eligible(session, tour, requester, chat_id)):
            raise ValueError("This fixture or player is no longer available.")
        users = {u.telegram_id: u for u in session.query(User).filter(User.telegram_id.in_((actor, requester)))}
        if len(users) != 2 or any(u.is_banned or u.needs_debut for u in users.values()):
            raise ValueError("Both accounts must be eligible to play.")
        if ts.tournament_kind(tour) == ts.KIND_LETSPLAY:
            from services import lp_tournament_service as lpt
            try:
                recipient, opponent = lpt.check_pair(session, tour, actor, requester)
            except lpt.LPTError as exc:
                raise ValueError(str(exc)) from exc
            launch_context = {"tournament_id": tour.id, "tournament_name": tour.name,
                              "guest_user_id": users[requester].id,
                              "host_team_id": recipient.id, "guest_team_id": opponent.id,
                              "host_team_name": recipient.name, "guest_team_name": opponent.name}
        else:
            from handlers import challenge
            league = tour.league
            if not league or not league.is_active or not ts.start_command(session, tour):
                raise ValueError("This competition's tournament play command is unavailable.")
            league_key = challenge.normalize_challenge_league(league.short_code or league.name)
            home = session.get(TournamentTeam, recipient_team_id)
            away = session.get(TournamentTeam, requester_team_id)
            names = [home.name, away.name]
            if not set(names).issubset(challenge._tournament_league_teams(session, league_key, league)):
                raise ValueError("The fixture's teams are no longer in this league.")
            await challenge._send_league_team_picker(
                update, context, challenger=users[actor], target=users[requester], league_key=league_key,
                league_name=league.name, league_record=league, teams=names, session=session,
                tournament_id=tour.id, tournament_name=tour.name, is_tournament=True,
                owner_locked=True, host_teams=[home.name], guest_teams=[away.name])
            return
    from handlers.letsplay import letsplay_handler
    await letsplay_handler(update, context, tour_ctx=launch_context)


async def invitation_callback(update, context):
    q = update.callback_query
    _, tid, fx, token, action = q.data.split(":")
    try:
        launch = await asyncio.to_thread(_respond, int(tid), q.from_user.id, update.effective_chat.id,
                                       int(fx), token, action == "y")
    except ValueError as exc:
        await q.answer(str(exc)[:180], show_alert=True)
        return
    except Exception:
        logger.exception("Tournament challenge response failed")
        await q.answer("Challenge unavailable. Try again.", show_alert=True)
        return
    await q.answer()
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except BadRequest:
        pass
    if not launch:
        await q.message.reply_text("Challenge declined.")
        return
    try:
        await _start_setup(update, context, launch)
    except ValueError as exc:
        await q.message.reply_text(str(exc))
    except Exception:
        logger.exception("Tournament challenge setup failed")
        await q.message.reply_text("Match setup is temporarily unavailable. The regular tournament play command is available.")


def _vote(tid, actor, chat_id, fixture_id, team_id):
    with get_session() as session:
        tour, _ = intel.resolve_telegram(session, actor, chat_id, True, tid)
        if not tour or not intel.enabled(intel.settings(session, tour), "spectator"):
            raise ValueError("This vote is unavailable.")
        tournament_spectators.vote(session, tour, actor, fixture_id, team_id)
        session.commit()


async def fan_callback(update, context):
    q = update.callback_query
    _, tid, fx, team = q.data.split(":")
    if _throttled(q.from_user.id, update.effective_chat.id):
        await q.answer("Please wait a moment.")
        return
    try:
        await asyncio.to_thread(_vote, int(tid), q.from_user.id, update.effective_chat.id, int(fx), int(team))
    except ValueError as exc:
        await q.answer(str(exc)[:180], show_alert=True)
        return
    except Exception:
        logger.exception("Tournament fan vote failed")
        await q.answer("Fan voting is temporarily unavailable.")
        return
    await q.answer("Fan vote recorded.")
