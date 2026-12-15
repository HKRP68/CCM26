"""Owner-locked Telegram admin panel for /ctstrict.

Each render creates an expiring nonce and an allowlist of button routes. All
mutations recheck admin rights, the tournament, membership and row revision.
No shared controls, no arbitrary callback IDs, no inferred fault.
"""
import asyncio
import logging
from html import escape
from secrets import token_hex
from time import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from database import get_session
from models import Tournament
from services import cl_tournament_view as ctv, rich_message as R
from services import tournament_strict_days as daily, tournament_strict_panel as P
from services import tournament_professionalism_rich as cards
from services.admin_ids import is_bot_admin
from services.button_access import tag_owner, split_owner

logger = logging.getLogger(__name__)
PREFIX = "cts:"
STATE = "strict_admin_panel"
TTL = 900
TABS = {"review": "Pending reviews", "warnings": "Warnings / history",
        "restricted": "Restricted", "today": "Today"}


def _card(title, lines, table=None):
    blocks = [R.heading(title, size=2)]
    html = [f"<b>{escape(title)}</b>"]
    for line in lines:
        blocks.append(R.paragraph(line))
        html.append(escape(line))
    if table:
        header, rows = table
        blocks.append(R.table([[R.cell(R.bold(h), header=True) for h in header],
                               *[[R.cell(str(v)) for v in row] for row in rows]],
                              bordered=True, compact=True))
        html.extend(" · ".join(escape(str(v)) for v in row) for row in rows)
    return cards.Card(blocks, "\n".join(html))


def _tour(session, tour_id):
    tour = session.get(Tournament, tour_id)
    if not daily.enabled(tour):
        raise ValueError("Strict mode is disabled or this tournament no longer exists.")
    return tour


def _render(route, actor):
    """Return a detached card and rows of (label, allowed route)."""
    with get_session() as session:
        kind = route[0]
        if kind == "select":
            tours = [t for t in ctv.active_tournaments(session) if daily.enabled(t)]
            if not tours:
                return _card("🛡 Disciplinary Centre", ["No active strict tournament. Enable strict daily participation on the website."]), []
            if len(tours) == 1:
                route = ("home", tours[0].id, "review", 0)
                kind = "home"
            else:
                return _card("🛡 Disciplinary Centre", ["Choose a tournament."]), [
                    [(t.name[:60], ("home", t.id, "review", 0))] for t in tours]
        tour = _tour(session, route[1])
        if kind == "home":
            _, tid, view, page = route[:4]
            notice = route[4] if len(route) > 4 else None
            data = P.panel_data(session, tour, view, page)
            c = data["counts"]
            lines = [tour.name, f"{c['review']} pending review · {c['warnings']} warnings/history · {c['restricted']} restricted",
                     f"{TABS[view]} · Page {data['page']+1}/{data['pages']}"]
            if notice:
                lines.insert(0, notice)
            if not data["entries"]:
                lines.append("No entries in this view.")
            rows = [(x["team"], x["day"], cards.STATUS.get(x["status"], x["status"]),
                     cards.CARDS.get(x["card"], x["card"])) for x in data["entries"]]
            card = _card("🛡 DISCIPLINARY CENTRE", lines, (("TEAM", "DAY", "STATUS", "CARD"), rows) if rows else None)
            buttons = [[(f"Reviews ({c['review']})", ("home", tid, "review", 0)),
                        (f"Warnings ({c['warnings']})", ("home", tid, "warnings", 0))],
                       [(f"Restricted ({c['restricted']})", ("home", tid, "restricted", 0)),
                        ("Today", ("home", tid, "today", 0))]]
            for x in data["entries"]:
                buttons.append([(f"{x['team']} · {x['day'][5:]}"[:60],
                                 ("case", tid, x["day"], x["team_id"], view, data["page"]))])
            nav = []
            if data["page"] > 0:
                nav.append(("‹ Previous", ("home", tid, view, data["page"]-1)))
            if data["page"] + 1 < data["pages"]:
                nav.append(("Next ›", ("home", tid, view, data["page"]+1)))
            if nav:
                buttons.append(nav)
            buttons.extend([[("↻ Refresh", ("home", tid, view, data["page"])),
                             ("Tournaments", ("select",))],
                            [("Close", ("close",))]])
            return card, buttons
        _, tid, day, team_id, view, page = route[:6]
        home = ("home", tid, view, page)
        case = ("case", tid, day, team_id, view, page)
        data = P.case_data(session, tour, day, team_id)
        if kind == "case":
            lines = [f"{data['team']} · {day} IST",
                     f"Status: {cards.STATUS.get(data['status'], data['status'])}",
                     f"Card: {cards.CARDS.get(data['card'], data['card'])} · {data['prior']} confirmed offence(s)",
                     "Fixture status is not proof of responsibility."]
            if data["card"] == "tournament_only":
                lines.append("Restriction active." if data["restricted"] else "Restriction inactive / caught up.")
            card = _card("📋 OBLIGATION REVIEW", lines,
                         (("RELEASED FIXTURE", "STATUS"), [(f["name"], f["status"]) for f in data["fixtures"][:12]])
                         if data["fixtures"] else None)
            if len(data["fixtures"]) > 12:
                card.blocks.append(R.footer(f"{len(data['fixtures'])-12} further fixtures; see website for full list."))
                card = cards.Card(card.blocks, card.html + f"\n{len(data['fixtures'])-12} further fixtures; see website.")
            buttons = []
            if data["can_confirm"]:
                buttons.append([("Confirm verified responsibility", ("manager", *case[1:]))])
            if data["can_excuse"]:
                buttons.append([("Grant exemption / reverse decision", ("reason", *case[1:], "excuse", None))])
            buttons.append([("‹ Back", home)])
            return card, buttons
        if kind == "manager":
            if not data["can_confirm"]:
                raise ValueError("No unresolved review or no assigned managers.")
            return _card("👤 RESPONSIBLE MANAGER", [data["team"], "Select only the manager whose responsibility you verified."]), [
                *[[(f"{m['name']} · {m['role']}"[:60], ("reason", *case[1:], "confirm", m["id"]))] for m in data["managers"]],
                [("‹ Back", case)]]
        if kind == "reason":
            action, offender = route[6:8]
            if action == "confirm" and (not data["can_confirm"] or offender not in [m["id"] for m in data["managers"]]):
                raise ValueError("This review is no longer actionable.")
            if action == "excuse" and not data["can_excuse"]:
                raise ValueError("This obligation is already resolved.")
            reasons = P.FAULT_REASONS if action == "confirm" else P.EXCUSE_REASONS
            return _card("🛡 SELECT REASON", [data["team"], "Choose the reason you independently checked."]), [
                *[[(label[:60], ("verify", *case[1:], action, offender, key))] for key, label in reasons.items()],
                [("‹ Back", case)]]
        if kind == "verify":
            action, offender, reason = route[6:9]
            note = P.decision_note(action, reason)
            manager = next((m["name"] for m in data["managers"] if m["id"] == offender), None)
            if action == "confirm" and (not data["can_confirm"] or manager is None):
                raise ValueError("This review is no longer actionable.")
            if action == "excuse" and not data["can_excuse"]:
                raise ValueError("This obligation is already resolved.")
            next_card = ("Yellow card" if data["prior"] == 0 else "Final warning" if data["prior"] == 1
                         else "Tournament-only restriction" if data["prior"] == 2 else "Admin review")
            lines = [f"{data['team']} · {day}", note,
                     f"Manager: {manager}" if manager else "Exemption for the team",
                     f"Next action: {next_card}" if action == "confirm" else "Remove the daily penalty, if any.",
                     "By confirming, you attest that you independently verified this reason."]
            return _card("⚠️ CONFIRM DECISION", lines), [
                [("Confirm decision", ("apply", *case[1:], action, offender, reason, data["version"], data["prior"]))],
                [("Cancel", case)]]
        if kind == "apply":
            action, offender, reason, version, prior = route[6:11]
            # Other matchdays can change the next card without changing this row.
            if action == "confirm" and data["prior"] != prior:
                raise ValueError("Offence count changed. Reopen this review.")
            row = daily.adjudicate(session, tour, day, team_id, actor, action,
                                   P.decision_note(action, reason), offender,
                                   expected_version=version, expected_prior=prior if action == "confirm" else None)
            receipt = f"Recorded: {data['team']} · {cards.CARDS.get(row.card, row.card)}" if action == "confirm" else f"Exemption recorded: {data['team']}"
            session.commit()
            return _card("✅ DECISION RECORDED", [receipt, "Saved to the admin audit log."]), [
                [("‹ Back to reviews", home)], [("Close", ("close",))]]
        raise ValueError("Unknown panel action.")


def _keyboard(actor, state, rows):
    state["nonce"] = token_hex(6)
    state["routes"] = {}
    keyboard = []
    for row in rows:
        buttons = []
        for label, route in row:
            key = str(len(state["routes"]))
            state["routes"][key] = list(route)
            callback = f"{tag_owner(PREFIX, actor)}:{state['nonce']}:{key}"
            buttons.append(InlineKeyboardButton(label, callback_data=callback))
        keyboard.append(buttons)
    return InlineKeyboardMarkup(keyboard) if keyboard else None


def resolve_button(data, actor, state, chat_id, message_id, now=None):
    """Return an allowed route only for this owner's current panel generation."""
    owner, payload = split_owner(PREFIX, data, ":")
    nonce, sep, key = payload.partition(":")
    if (owner != actor or not sep or not state or state.get("busy")
            or nonce != state.get("nonce") or chat_id != state.get("chat")
            or message_id != state.get("message") or (now if now is not None else time()) > state.get("expires", 0)):
        return None
    return state.get("routes", {}).get(key)


async def open_panel(update, context, args):
    actor = update.effective_user.id
    if not is_bot_admin(actor):
        return
    msg = update.effective_message
    if msg is None:
        return
    try:
        route = ("home", int(args[0][1:]), "review", 0) if args else ("select",)
        card, rows = await asyncio.to_thread(_render, route, actor)
        state = {"chat": msg.chat_id, "expires": time() + TTL}
        keyboard = _keyboard(actor, state, rows)
        sent = await R.reply_rich(msg, card.blocks, card.html, reply_markup=keyboard)
        if sent and keyboard:
            state["message"] = sent.message_id
            context.user_data[STATE] = state
    except ValueError as exc:
        await R.reply_rich(msg, None, escape(str(exc)))
    except Exception:
        logger.exception("Could not open strict admin panel")
        await R.reply_rich(msg, None, "Could not open the panel. Try /ctstrict again.")


async def strict_panel_callback(update, context):
    q = update.callback_query
    actor = update.effective_user.id
    if not is_bot_admin(actor):
        await q.answer("Bot admins only.", show_alert=True)
        return
    state = context.user_data.get(STATE)
    message = q.message
    route = resolve_button(q.data, actor, state, getattr(message, "chat_id", None),
                           getattr(message, "message_id", None))
    if route is None:
        await q.answer("This panel expired or changed. Open /ctstrict again.", show_alert=True)
        return
    state["busy"] = True
    # Invalidate the current generation before any await. The DB revision
    # independently protects against another admin acting on the same row.
    try:
        await q.answer()
        if context.user_data.get(STATE) is not state:
            return
        if route[0] == "close":
            context.user_data.pop(STATE, None)
            await R.edit_rich(q, [R.paragraph("Disciplinary centre closed.")],
                              "Disciplinary centre closed.")
            return
        card, rows = await asyncio.to_thread(_render, route, actor)
        # A newly opened panel must not be overwritten by a slow old callback.
        if context.user_data.get(STATE) is not state:
            return
        keyboard = _keyboard(actor, state, rows)
        state["expires"] = time() + TTL
        ok = await R.edit_rich(q, card.blocks, card.html, reply_markup=keyboard)
        if not ok and context.user_data.get(STATE) is state:
            context.user_data.pop(STATE, None)
    except ValueError as exc:
        card = _card("⚠️ REVIEW CHANGED", [str(exc), "Reopen /ctstrict to continue."])
        if context.user_data.get(STATE) is state:
            context.user_data.pop(STATE, None)
        await R.edit_rich(q, card.blocks, card.html)
    except Exception:
        logger.exception("Strict panel callback failed")
        if context.user_data.get(STATE) is state:
            context.user_data.pop(STATE, None)
        await R.edit_rich(q, [R.paragraph("Could not update. Reopen /ctstrict.")],
                          "Could not update. Reopen /ctstrict.")
    finally:
        state["busy"] = False
