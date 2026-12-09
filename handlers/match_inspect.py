"""Owner-bound, read-only match inspection commands."""
import asyncio
import html
import logging
from io import BytesIO

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from services.match_black_box import inspect

logger = logging.getLogger(__name__)


def _id(args):
    token = args[0].removeprefix("#") if len(args) == 1 else ""
    if not token.isascii() or not token.isdigit() or len(token) > 10 or not 0 < int(token) <= 2147483647:
        raise ValueError("Usage: /matchinspect #MatchID OR /matchinspect TournamentID FixtureNo")
    return int(token)


async def _report(update, context, mode, mid=None):
    from services.admin_ids import is_bot_admin
    user, chat, msg = update.effective_user, update.effective_chat, update.effective_message
    if not user or not chat or not msg:
        return
    admin = is_bot_admin(user.id)
    try:
        args = getattr(context, "args", []) or []
        fixture_label = None
        if mid is None and len(args) == 2:
            from services.match_black_box import fixture_report
            tid, number = _id([args[0]]), _id([args[1]])
            mid, report = await asyncio.to_thread(fixture_report, tid, number, user.id, chat.id, admin, debug=mode=="debug")
            fixture_label = f"T{tid}_F{number}"
        else:
            mid = mid if mid is not None else _id(args)
            report = await asyncio.to_thread(inspect, mid, user.id, chat.id, admin, debug=mode=="debug")
        if mode == "inspect" and mid is None:
            # There is no safe internal ID for callbacks. Give the fixture file directly.
            await msg.reply_document(BytesIO(report["text"].encode("utf-8")),
                filename=f"{fixture_label}_evidence.txt", caption=report["status"])
            return
        if mode == "inspect":
            buttons = [[InlineKeyboardButton("📄 TXT", callback_data=f"mbb:txt:{mid}:{user.id}"),
                        InlineKeyboardButton("📊 HTML", callback_data=f"mbb:html:{mid}:{user.id}")]]
            if report["archives"]:
                buttons.append([InlineKeyboardButton("📁 Original archive", callback_data=f"mbb:archive:{mid}:{user.id}")])
            buttons.append([InlineKeyboardButton("📚 Match records", callback_data=f"mbb:records:{mid}:{user.id}")])
            if admin:
                buttons.append([InlineKeyboardButton("⚠ Diagnostics", callback_data=f"mbb:debug:{mid}:{user.id}"),
                                InlineKeyboardButton("🛟 Restore", callback_data=f"mbb:restore:{mid}:{user.id}")])
            summary = (f"<b>🔍 CMU MATCH INSPECTOR · #{mid}</b>\n"
                       f"{html.escape(report['status'])}\n"
                       f"Match: {html.escape(str(report['match_status']))} · "
                       f"Fixture: {html.escape(str(report['fixture_status'] or 'unknown'))}\n"
                       f"<blockquote expandable>Source: {html.escape(report['source'])}\n"
                       + html.escape("\n".join(report["warnings"]) or "Read-only evidence export; no accounting changes.")
                       + "</blockquote>")
            await msg.reply_text(summary, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(buttons))
        elif mode == "archive":
            from services.tg_storage_service import download_file_bytes_async
            if not report["archives"]:
                await msg.reply_text("No indexed archive receipt. Search the storage channel manually.")
                return
            for kind, file_id in report["archives"].items():
                if kind not in ("archive_txt", "archive_html", "archive_records"):
                    continue
                try:
                    data = await download_file_bytes_async(file_id)
                    if not data:
                        raise ValueError("Archive inaccessible")
                    filename = f"Match{mid}_records.txt" if kind == "archive_records" else f"Match{mid}_original.{kind.split('_')[-1]}"
                    await msg.reply_document(BytesIO(data), filename=filename,
                                             caption="Original stored artifact; may predate a later correction.")
                except Exception:
                    logger.warning("Archive retrieval failed %s %s", mid, kind, exc_info=True)
                    await msg.reply_text(f"{kind}: unavailable from storage.")
        else:
            content = report["text"]
            ext = "html" if mode == "html" else "txt"
            if ext == "html":
                content = ("<!doctype html><html><meta charset='utf-8'><title>CMU Match Evidence</title>"
                           "<style>body{font:15px system-ui;margin:2rem}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style>"
                           "<h1>CMU Match Evidence</h1><pre>" + html.escape(content) + "</pre></html>")
            await msg.reply_document(BytesIO(content.encode("utf-8")),
                filename=f"{'Match'+str(mid) if mid is not None else fixture_label}_{'diagnostics' if mode=='debug' else 'records' if mode=='records' else 'evidence'}.{ext}",
                caption=report["status"])
    except (ValueError, PermissionError) as exc:
        await msg.reply_text(str(exc))
    except Exception:
        logger.exception("Match inspection failed %s", mid)
        await msg.reply_text("Match evidence lookup failed; this does not prove that the match has no data.")


async def inspect_handler(update, context):
    await _report(update, context, "inspect")

async def txt_handler(update, context):
    await _report(update, context, "txt")

async def html_handler(update, context):
    await _report(update, context, "html")

async def debug_handler(update, context):
    await _report(update, context, "debug")

async def archive_handler(update, context):
    await _report(update, context, "archive")

async def records_handler(update, context):
    await _report(update, context, "records")

async def inspect_callback(update, context):
    q = update.callback_query
    try:
        _, mode, mid, owner = q.data.split(":")
        if mode not in ("txt","html","debug","archive","records","restore") or q.from_user.id != int(owner):
            await q.answer("Only the command requester can use these buttons.", show_alert=True)
            return
        await q.answer()
        if mode == "restore":
            from handlers.blackbox_restore import preview
            await preview(update, context, int(mid))
        else:
            await _report(update, context, mode, int(mid))
    except Exception:
        logger.exception("Match inspect callback failed")
