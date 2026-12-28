"""Personal daily match centre. No game starts or discipline writes here."""
import asyncio
import logging
from html import escape
from time import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from database import get_session
from models import Tournament, TournamentTeam
from services import cl_tournament_view as ctv, rich_message as R
from services import tournament_strict_days as daily, tournament_today as today
from services import tournament_service as ts
from services.button_access import tag_owner, split_owner

logger = logging.getLogger(__name__)
PREFIX = "ctd:"
COOLDOWN = 60
STATUS = {"open":"🟢 Open", "live":"🔴 Live", "played today":"✅ Played today",
          "resolved":"🛡 Resolved", "withdrawn":"— Withdrawn",
          "pending release":"🔒 Locked", "unavailable":"🔒 Unavailable",
          "day 1":"🔒 Opens on Day 1",
          "completed":"Completed", "awaiting opponents":"Awaiting opponents"}
DAY_STATUS = {"pending":"🕒 Pending", "completed":"✅ Completed", "bye":"— No obligation",
              "excused":"🛡 Excused", "protected":"🛡 Protected", "review":"⚠️ Review",
              "missed":"❌ Missed", "not opened":"Not opened", "before":"🗓 Not started yet"}


def _base36(n):
    n = int(n)
    if n < 0:
        raise ValueError("Invalid callback value.")
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while n:
        n, r = divmod(n, 36)
        out = digits[r] + out
    return out or "0"


def _button(owner, label, action, tid=0, team=0, value=0, day=""):
    data = ":".join([tag_owner(PREFIX, owner), action,
                     _base36(tid), _base36(team), _base36(value), day.replace("-", "")])
    if len(data.encode()) > 64:
        raise ValueError("Callback too long.")
    return InlineKeyboardButton(label[:60], callback_data=data)


def hub_button(owner, tid):
    return _button(owner, "📅 Today's Matches", "hub", tid)


def parse_button(data, actor):
    owner, payload = split_owner(PREFIX, data, ":")
    if owner != actor:
        return None
    try:
        action, tid, team, value, day = payload.split(":")
        if action not in ("hub", "show", "pick", "all", "tag", "play", "close"):
            return None
        values = tuple(int(v, 36) for v in (tid, team, value))
        if any(v < 0 or v >= 2**31 for v in values):
            return None
        if action == "tag" and (len(day) != 8 or not day.isdigit()):
            return None
        date = f"{day[:4]}-{day[4:6]}-{day[6:]}" if day else ""
        return action, *values, date
    except (ValueError, TypeError):
        return None


def _tours(session, tid=None):
    return [t for t in ctv.active_tournaments(session)
            if daily.enabled(t) and (tid is None or t.id == tid)]


def _choices(session, owner, tid=None, query="", all_teams=False):
    tours = _tours(session, tid)
    if not tours:
        raise ValueError("No active strict Challenge League tournament. Ask an admin to enable Strict Mode.")
    matches = []
    for tour in tours:
        if all_teams:
            matches.extend((tour, t) for t in ctv.teams(session, tour.id))
        elif query:
            team, candidates = ctv.find_team(session, tour.id, query)
            matches.extend((tour, t) for t in ([team] if team else candidates))
        else:
            matches.extend((tour, t) for t in ctv.teams(session, tour.id)
                           if ts.is_team_member(t, owner))
    if query and not matches:
        raise ValueError("No matching franchise. Try /cttoday with the team name.")
    if not matches:
        matches = [(tour, t) for tour in tours for t in ctv.teams(session, tour.id)]
    return [(tour.id, tour.name, t.id, t.name) for tour, t in matches]


def _load(tid, team_id, actor):
    with get_session() as session:
        tour = session.get(Tournament, tid)
        team = session.get(TournamentTeam, team_id)
        if not daily.enabled(tour) or not tour.is_active or team is None:
            raise ValueError("This strict tournament is no longer available.")
        return today.load(session, tour, team, actor)


def _select(actor, tid=None, query="", all_teams=False):
    with get_session() as session:
        return _choices(session, actor, tid, query, all_teams)


def _picker(choices, actor, page=0, tid=0, all_teams=False):
    # A picker may be the result of a typed query; keep all returned candidates
    # on the initial keyboard when small. Large selections link to the full
    # tournament picker rather than silently dropping franchises.
    size = 12
    page = max(0, min(page, (len(choices)-1)//size))
    rows = [[_button(actor, f"{name} · {tour}", "show", t, team)]
            for t, tour, team, name in choices[page*size:(page+1)*size]]
    nav = []
    action = "all" if all_teams else "pick"
    if page:
        nav.append(_button(actor, "‹ Previous", action, tid, value=page-1))
    if (page+1)*size < len(choices):
        nav.append(_button(actor, "Next ›", action, tid, value=page+1))
    if nav:
        rows.append(nav)
    rows.append([_button(actor, "My teams" if all_teams else "All teams",
                         "pick" if all_teams else "all", tid),
                 _button(actor, "Close", "close")])
    line = "Choose a franchise to see its daily match obligations."
    return [R.heading("📅 DAILY MATCH CENTRE", size=2), R.paragraph(line)], "<b>📅 DAILY MATCH CENTRE</b>\n"+line, InlineKeyboardMarkup(rows)


def _render(data, actor, chat_id, page=0):
    title = f"🏏 {data['team']} · DAILY MATCH CENTRE"
    status = DAY_STATUS.get(data["status"], data["status"])
    progress = f"{data['done']}/{data['target']}" if data["target"] else "Not required"
    lines = [data["tour"], f"{data['day']} · IST", status if data["status"] == "before" else f"{status} · Daily obligation: {progress}"]
    lines.extend(data.get("deadline_lines", []))
    if data["deadline"] and not data.get("deadline_lines"):
        lines.append("Daily deadline: "+data["deadline"])
    if not data["active"]:
        lines.append("Tournament is not currently playable.")
    if data["status"] == "before":
        lines.append("Nothing to play before that, and nothing counts as missed." + (" Your first matches:" if data["fixtures"] else " You have no match on Day 1."))
    elif data["status"] == "not opened":
        lines.append("No daily snapshot yet. Newly released fixtures may become tomorrow's obligation.")
    elif data["status"] == "completed":
        lines.append("Today's obligation fulfilled. Additional matches are optional.")
    elif data["status"] == "pending":
        if any(f["status"] in ("open", "live") for f in data["fixtures"]) and data["active"]:
            left = data["target"] - data["done"]
            lines.append("Complete any ONE eligible fixture below. No particular opponent is mandatory." if not data.get("by_day") else
                         f"Play the {left} match{'' if left == 1 else 'es'} marked “must play”. The others are optional today.")
        else:
            lines.append("No currently playable fixture in today's snapshot. Contact an admin if this persists.")
    elif not data["target"]:
        lines.append("No required match today.")
    entries = data["fixtures"]
    size = today.PAGE_SIZE
    page = max(0, min(page, (len(entries)-1)//size))
    visible = entries[page*size:(page+1)*size]
    blocks = [R.heading(title, size=2), *[R.paragraph(line) for line in lines]]
    html = [f"<b>{escape(title)}</b>", *[escape(line) for line in lines]]
    rows = []
    if visible:
        cells = [[R.cell(R.bold(h), header=True) for h in ("MATCH", "OPPONENT", "STATUS")]]
        for f in visible:
            number = f"M{f['match']}" + (f" · R{f['round']}" if f["round"] else "")
            label = STATUS.get(f["status"], f["status"]) + (" · must play" if f.get("required") and f["status"] in ("open", "live") else "")
            cells.append([R.cell(number), R.cell(f["rival"]), R.cell(label)])
            html.append(f"{escape(number)} · <b>{escape(f['rival'])}</b> · {escape(label)}")
        blocks.append(R.table(cells, bordered=True, compact=True))
    elif data["status"] != "before":
        blocks.append(R.paragraph("No fixtures in today's snapshot."))
        html.append("No fixtures in today's snapshot.")
    tid, team = data["tid"], data["team_id"]
    can_play = data["manager"] and data["active"] and any(f["status"] == "open" for f in entries)
    if can_play and data["group_id"] and chat_id == data["group_id"]:
        for f in visible:
            if f["status"] == "open" and f["rival_id"]:
                rows.append([_button(actor, f"📢 Tag {f['rival']}", "tag", tid, team, f["id"], data["day"])])
    if can_play and data["command"]:
        rows.append([_button(actor, "🏏 How to play", "play", tid, team)])
    nav = []
    if page:
        nav.append(_button(actor, "‹ Previous", "show", tid, team, page-1))
    if (page+1)*size < len(entries):
        nav.append(_button(actor, "Next ›", "show", tid, team, page+1))
    if nav:
        rows.append(nav)
    footer = f"Page {page+1}/{max(1,(len(entries)+size-1)//size)} · /ctschedule #{tid} for the full matchday."
    blocks.append(R.footer(footer))
    html.append(f"<i>{escape(footer)}</i>")
    rows.extend([[_button(actor, "↻ Refresh", "show", tid, team, page),
                  _button(actor, "Teams", "all", tid)],
                 [_button(actor, "Close", "close")]])
    return blocks, "\n".join(html), InlineKeyboardMarkup(rows)


async def _open(update, owner, choices, *, tid=0, page=0, always_picker=False, query=""):
    msg = update.effective_message
    if not choices:
        raise ValueError("No participating franchises.")
    if len(choices) == 1 and not always_picker:
        t, _, team, _ = choices[0]
        data = await asyncio.to_thread(_load, t, team, owner)
        result = _render(data, owner, msg.chat_id)
    else:
        if query and len(choices)>12:
            # The next page is not allowed to silently switch to a different
            # query. Ask for a narrower match instead.
            raise ValueError("Too many matching franchises. Use a more specific team name.")
        result = _picker(choices, owner, page, tid)
    blocks, html, keyboard = result
    await R.reply_rich(msg, blocks, html, reply_markup=keyboard)


async def cttoday_handler(update, context):
    msg, actor = update.effective_message, update.effective_user
    if not msg or not actor:
        return
    args = list(context.args or [])
    try:
        tid = int(args.pop(0)[1:]) if args and args[0].startswith("#") else None
        query = " ".join(args).strip()
        choices = await asyncio.to_thread(_select, actor.id, tid, query)
        await _open(update, actor.id, choices, tid=tid or 0, query=query)
    except ValueError as exc:
        await R.reply_rich(msg, None, escape(str(exc)))
    except Exception:
        logger.exception("/cttoday failed")
        await R.reply_rich(msg, None, "Could not load today's match centre.")


def _tag(tid, team_id, actor, fixture_id, day, chat_id):
    with get_session() as session:
        tour = session.get(Tournament, tid)
        team = session.get(TournamentTeam, team_id)
        if not daily.enabled(tour) or not tour.is_active or team is None:
            raise ValueError("Tournament or team unavailable.")
        return today.tag_payload(session, tour, team, actor, fixture_id, day, chat_id)


async def cttoday_callback(update, context):
    q, actor = update.callback_query, update.effective_user
    if not q or not actor or not q.message:
        return
    parsed = parse_button(q.data, actor.id)
    if parsed is None:
        await q.answer("This button is not yours. Use /cttoday.", show_alert=True)
        return
    action, tid, team, value, day = parsed
    chat_id = q.message.chat_id
    answered = False
    try:
        if action == "close":
            await q.answer()
            await R.edit_rich(q, [R.paragraph("Daily match centre closed.")], "Daily match centre closed.")
            return
        if action in ("hub", "pick", "all"):
            choices = await asyncio.to_thread(_select, actor.id, tid or None, "", action == "all")
            await q.answer()
            answered = True
            if action == "hub":
                # Do not replace the shared tournament hub with a personal view.
                await _open(update, actor.id, choices, tid=tid)
            else:
                if not choices:
                    raise ValueError("No participating franchises.")
                blocks, html, keyboard = _picker(choices, actor.id, value, tid, action == "all")
                await R.edit_rich(q, blocks, html, reply_markup=keyboard)
            return
        if action == "tag":
            data, entry, contacts = await asyncio.to_thread(_tag, tid, team, actor.id, value, day, chat_id)
            cooldowns = context.chat_data.setdefault("tagteam_cooldowns", {})
            now = time()
            for expired in [k for k, until in cooldowns.items() if until <= now]:
                cooldowns.pop(expired, None)
            rival = entry["rival_id"]
            if rival in cooldowns:
                await q.answer("This opponent was just tagged. Try again in a minute.", show_alert=True)
                return
            cooldowns[rival] = now + COOLDOWN
            await q.answer()
            answered = True
            title = f"🏏 Match call · {data['team']} vs {entry['rival']}"
            mentions, html_mentions = [], []
            for uid, name, username in contacts:
                label = f"@{username}" if username else name
                if mentions:
                    mentions.append(" ")
                mentions.append(R.mention(label, uid))
                html_mentions.append(f'<a href="tg://user?id={uid}">{escape(label)}</a>')
            instruction = (f"Reply to your opponent with /{data['command']} to start the official match."
                           if data["command"] else "Use the official tournament match command.")
            await R.reply_rich(q.message, [R.heading(title, size=3), R.paragraph(mentions),
                               R.paragraph(f"Released fixture M{entry['match']} · {data['day']} IST"),
                               R.paragraph(instruction)],
                               f"<b>{escape(title)}</b>\n{' '.join(html_mentions)}\n"
                               f"Released fixture M{entry['match']} · {escape(data['day'])} IST\n{escape(instruction)}")
            return
        data = await asyncio.to_thread(_load, tid, team, actor.id)
        if action == "play":
            if not data["manager"] or not data["active"] or not data["command"] or not any(f["status"]=="open" for f in data["fixtures"]):
                raise ValueError("No eligible fixture or no permission to play this team.")
            await q.answer(f"Reply to your opponent in the match group and use /{data['command']}.", show_alert=True)
            return
        blocks, html, keyboard = _render(data, actor.id, chat_id, value)
        await q.answer()
        answered = True
        await R.edit_rich(q, blocks, html, reply_markup=keyboard)
    except ValueError as exc:
        if answered:
            await R.reply_rich(q.message, None, escape(str(exc)))
        else:
            await q.answer(str(exc)[:180], show_alert=True)
    except Exception:
        logger.exception("Daily match centre callback failed")
        if not answered:
            await q.answer("Could not load this view. Try /cttoday.", show_alert=True)
