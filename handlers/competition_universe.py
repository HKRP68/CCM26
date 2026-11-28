"""Telegram cards for the shared competition read models."""

import asyncio
from datetime import datetime
from html import escape
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import CallbackQueryHandler, CommandHandler

from database import get_session
from services import competition_analytics, competition_collection, competition_rankings, competition_sources
from services import competition_universe
from services import event_rich as E, rich_message as R
from services.miniapp_buttons import miniapp_button


logger = logging.getLogger(__name__)
ALIASES = {"competitions": "directory", "competition": "directory", "worldrank": "rankings",
           "worldrankings": "rankings", "collection": "collection", "ctanalytics": "challenge",
           "eventanalytics": "live"}
SECTIONS = {"directory": ("Competition Universe", "universe"),
            "rankings": ("World Rankings", "worldrank"),
            "collection": ("Collection Book", "collection"),
            "live": ("Live Event Analytics", "universe"),
            "challenge": ("Challenge League Analytics", "universe")}
SOURCES = {"all": "All competitions", "overall": "Overall PvP", "live": "Live Events",
           "challenge": "Challenge League", "solo": "Solo career"}


def _screen(telegram_id, section, index=0, instance=None, *, private=True, scope=None, fmt="all"):
    from handlers.event_competitions import _owner_token
    from handlers.event_studio import _user

    if not competition_sources.enabled():
        raise ValueError("Competition Universe is unavailable.")
    if not private and section == "collection":
        raise ValueError("Open your Collection Book in a private chat or the MiniApp.")
    if section not in SECTIONS or not 0 <= index <= 80 or fmt not in ("all", "T20", "ODI"):
        raise ValueError("Choose a valid competition screen.")
    allowed = ("all", "live", "challenge") if section != "rankings" else ("overall", "live", "challenge", "solo")
    scope = scope or allowed[0]
    if scope not in allowed:
        raise ValueError("Choose a valid competition filter.")
    title, target = SECTIONS[section]
    blocks = [E.title(title)]
    rows = []
    token = _owner_token(telegram_id)

    def control(label, dest=section, page=0, source=scope, format_name=fmt):
        return InlineKeyboardButton(label, callback_data=f"cu:{token}:{dest}:{page}:{source}:{format_name}")

    with get_session() as db:
        user = _user(db, telegram_id)
        if section == "directory":
            data = competition_universe.directory(db, user, datetime.utcnow(), source=scope,
                                                   fmt=None if fmt == "all" else fmt, page=index)
            visible = [row for row in data["items"] if private or row["type"] != "room"]
            for row in visible:
                pending = (row["next"] or {}) if private else {}
                deadline = (pending.get("grace") if pending.get("in_grace") else pending.get("deadline")) or row.get("deadline")
                facts = f'{SOURCES[row["source"]]} · {row["format"]} · {row["status"].replace("_", " ").title()}'
                blocks.extend([R.heading(E.name(row["name"], 64), 4), R.paragraph(facts)])
                if private and row["teams"]:
                    blocks.append(E.label("Team", ", ".join(row["teams"])))
                if deadline:
                    blocks.append(E.label("Deadline", E.date(deadline)))
                if len(visible) < 8:
                    jump = miniapp_button("Open " + E.name(row["name"], 28),
                        f'events_{row["event_id"]}' if row["source"] == "live" else "tournament",
                        is_private=private)
                    if jump:
                        rows.append([jump])
            if not visible:
                blocks.append(R.paragraph("No competitions available on this page."))
            features = []
            if data["capabilities"]["rankings"]:
                features.append(control("World Rankings", "rankings", source="overall"))
            if private and data["capabilities"]["collection"]:
                features.append(control("Collection Book", "collection", source="all"))
            if features:
                rows.insert(0, features)
        elif section == "rankings":
            if not competition_sources.flag("RANKINGS"):
                raise ValueError("World Rankings are disabled.")
            data = competition_rankings.page(db, user, scope=scope, fmt=fmt, index=index)
            blocks.append(E.label("Board", f'{SOURCES[scope]} · {fmt.upper()}'))
            own = data.get("own")
            if own and private:
                blocks.append(E.label("Your competitive Elo", f'{own["rating"]} · {own["matches"]} verified matches'))
            if scope == "solo":
                career = data.get("solo", []) if private else []
                if career:
                    blocks.append(E.grid(["Format", "Played", "Wins", "Titles", "Stars"],
                        [[row["format"], row["completed_matches"], row["wins"], row["titles"], row["stars"]] for row in career]))
                else:
                    blocks.append(R.paragraph("View your Solo career privately after recording official matches."))
            elif data["rows"]:
                blocks.append(E.grid(["#", "Manager", "Elo", "Matches"],
                    [[row["rank"], E.name(row["name"], 32), row["rating"], row["matches"]] for row in data["rows"]]))
            else:
                blocks.append(R.paragraph("No public ranks meet the verified-match requirement."))
            if scope != "solo":
                blocks.append(R.paragraph(R.italic(data.get("explanation", "Competitive Elo uses verified PvP results."))))
            rows.append([control("All boards", "directory", source="all")])
        elif section == "collection":
            if not competition_sources.flag("COLLECTION"):
                raise ValueError("Collection Book is disabled.")
            data = competition_collection.page(db, user, index, source=None if scope == "all" else scope,
                                               fmt=None if fmt == "all" else fmt)
            progress = data["progress"]
            blocks.append(E.label("Collection", f'{progress["titles"]} titles · {progress["families"]}/{progress["available_families"]} families'))
            for item in data["rows"][:25]:
                status = " · Superseded" if item["revoked"] else ""
                blocks.append(E.label(E.name(item["name"], 46),
                    item["kind"].replace("_", " ").title() + status))
                if len(rows) < 3 and item["source"] == "live" and not item["revoked"] and not item.get("archived") and item["kind"] == "champion" and item.get("event_id"):
                    rows.append([InlineKeyboardButton("Trophy · " + E.name(item["name"], 25),
                        callback_data=f'ec:award_art:{item["event_id"]}:champion')])
            if not data["rows"]:
                blocks.append(R.paragraph("Your verified honours will appear here."))
            rows.append([control("Competitions", "directory", source="all")])
        else:
            if not instance:
                blocks.append(R.paragraph(["Use ", R.code("/ctanalytics" if section == "challenge" else "/eventanalytics"), " with an instance ID."]))
                data = {}
            elif not private and section == "live":
                raise ValueError("Open private Live Event analytics in your private chat.")
            else:
                data = competition_analytics.build(db, user, section, instance, {})
                blocks.append(E.label("Recorded fixtures", data["sample"]))
                if data["teams"]:
                    blocks.append(E.grid(["Team", "Format", "Wins", "Losses"], [
                        [E.name(row["team"]), row["format"], row["wins"], row["losses"]] for row in data["teams"][:12]]))
    if section in ("directory", "rankings", "collection"):
        sources = [allowed[0]] + [value for value in ("live", "challenge") if competition_sources.enabled(value)]
        if private and section == "rankings" and competition_sources.enabled("live"):
            sources.append("solo")
        rows.append([control(SOURCES[value], source=value) for value in sources])
        rows.append([control(label, format_name=value) for value, label in (("all", "All formats"), ("T20", "T20"), ("ODI", "ODI"))])
        pager = [control("Previous", page=index - 1)] if index else []
        pager.append(control("Refresh", page=index))
        if data.get("more") and index < 80:
            pager.append(control("Next", page=index + 1))
        rows.append(pager)
    launch = miniapp_button("Open Mini App", target, is_private=private)
    if launch:
        rows.append([launch])
    text, _, blocks = E.panel(blocks, rows)
    return text, InlineKeyboardMarkup(rows) if rows else None, blocks


def render(*args, **kwargs):
    text, markup, _ = _screen(*args, **kwargs)
    return text, markup


async def command(update, context):
    name = update.effective_message.text.split()[0].lower().split("@")[0].removeprefix("/")
    args = context.args or []
    instance = int(args[0]) if args and args[0].isascii() and args[0].isdigit() and len(args[0]) <= 10 else None
    try:
        text, markup, blocks = await asyncio.to_thread(_screen, update.effective_user.id, ALIASES[name], 0, instance,
                                                        private=update.effective_chat.type == "private")
        await R.reply_rich(update.effective_message, blocks, text, reply_markup=markup)
    except ValueError as exc:
        await R.reply_rich(update.effective_message, None, escape(str(exc)))
    except Exception:
        logger.exception("Could not render competition view %s", name)
        await R.reply_rich(update.effective_message, None, "This competition view could not load. Try again.")


async def callback(update, context):
    from handlers.event_competitions import _is_owner

    query = update.callback_query
    parts = query.data.split(":")
    if (len(parts) not in (4, 6) or not _is_owner(parts[1], update.effective_user.id)
            or parts[2] not in ("directory", "rankings", "collection") or not parts[3].isascii()
            or not parts[3].isdigit() or len(parts[3]) > 2):
        await query.answer("Open your own /competitions menu.", show_alert=True)
        return
    try:
        scope, fmt = parts[4:] if len(parts) == 6 else (None, "all")
        text, markup, blocks = await asyncio.to_thread(_screen, update.effective_user.id, parts[2], int(parts[3]),
            private=update.effective_chat.type == "private", scope=scope, fmt=fmt)
    except ValueError as exc:
        await query.answer(str(exc), show_alert=True)
        return
    except Exception:
        logger.exception("Could not render competition callback %s", parts[2])
        await query.answer("Try again or reopen /competitions.", show_alert=True)
        return
    await query.answer()
    if not await R.edit_rich(query, blocks, text, reply_markup=markup):
        await R.reply_rich(update.effective_message, blocks, text, reply_markup=markup)


def register(app):
    app.add_handler(CommandHandler(list(ALIASES), command))
    app.add_handler(CallbackQueryHandler(callback, pattern=r"^cu:"))
