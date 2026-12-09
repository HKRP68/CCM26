"""Best-effort Telegram delivery for tournament director cards.

Existing gameplay proceeds immediately. Only distinct informational messages
are edited; never the captain's live action card, timer or callbacks.
"""
import asyncio
import html
import logging

from services import tournament_director as D

logger = logging.getLogger(__name__)


def _scope(state):
    tid, mid = state.get("tournament_id"), state.get("match_id")
    # The asynchronous source verifies the committed fixture and can register
    # scope even if launch precedes the first discovery.
    if (not D.enabled() or type(tid) is not int or tid <= 0 or type(mid) is not int
            or any(state.get(k) for k in ("is_private", "is_bot_match", "stats_disabled",
                                          "official_event", "event_match_key", "standalone_super_over"))):
        return None
    return tid, mid, state.get("chat_id")


def _layout(kind, payload, value=None, *, base_text="", base_blocks=None):
    from services import rich_message as R
    from services import tournament_editorial as E
    parts = E.parts(kind,payload,value)
    title = ("AI MATCH PREVIEW" if kind == "preview" else "AI POST-MATCH ANALYSIS") if parts else (
        "MATCH PREVIEW · recorded facts" if kind == "preview" else "POST-MATCH FACTS")
    blocks = list(base_blocks or [])
    if kind == "preview":
        blocks.extend([R.heading(title,2),R.paragraph(payload["title"])])
    paragraphs, lines = [], []
    if parts:
        paragraphs.append(R.paragraph(R.bold(value["headline"])))
        lines.append("<b>"+html.escape(value["headline"])+"</b>")
        for heading, prose, refs in parts:
            paragraphs.extend([R.paragraph(R.bold(heading)),R.paragraph(prose)])
            lines.extend(["<b>"+html.escape(heading)+"</b>",html.escape(prose)])
        paragraphs.append(R.paragraph("AI interpretation of recorded evidence."))
        lines.append("AI interpretation of recorded evidence.")
    else:
        # Keep the existing highlights visible; don't duplicate its entire reel.
        for fact in payload["facts"][:4]:
            paragraphs.append(R.paragraph(fact))
            lines.append(html.escape(fact))
    blocks.append(R.details(R.bold(title+" — tap to expand"),paragraphs))
    prefix=base_text+("\n\n" if base_text else "")+"<b>"+title+"</b>\n"
    if kind=="preview":
        prefix+=html.escape(payload["title"])+"\n"
    budget=max(0,3950-len(prefix)-len("<blockquote expandable></blockquote>"))
    selected=[]
    for line in lines:
        if len("\n".join(selected+[line]))>budget:
            break
        selected.append(line)
    text=prefix+"<blockquote expandable>"+"\n".join(selected)+"</blockquote>"
    return blocks, text


async def _refresh(context, chat, message_id, key, kind, base_text="", base_blocks=None):
    from services import rich_message as R
    if not key or not message_id:
        return
    for delay in (1, 2, 4, 8, 15, 20, 30, 45, 60):
        await asyncio.sleep(delay)
        cached = await asyncio.to_thread(D.read, key)
        if cached is None or cached[1] in ("failed", "expired"):
            return
        if cached[1] != "done":
            continue
        _kind, _status, payload, value = cached
        if _kind != kind or not D.valid_selection(kind, payload, value):
            return
        blocks, text = _layout(kind, payload, value, base_text=base_text, base_blocks=base_blocks)
        if not await R.edit_rich_message(context.bot, chat, message_id, blocks, fallback_text=text):
            with R.legacy_delivery():
                await context.bot.edit_message_text(chat_id=chat, message_id=message_id,
                                                    text=text, parse_mode="HTML")
        return


def schedule_preview(context, state):
    scope = _scope(state)
    if not scope:
        return
    tid, mid, chat = scope

    async def work():
        from services.tournament_director_sources import preview
        from services import rich_message as R
        try:
            payload = await asyncio.to_thread(preview, tid, mid)
            if payload is None:
                return
            key = await asyncio.to_thread(D.enqueue, tid, "preview", mid, payload)
            if not await asyncio.to_thread(D.reserve_preview_delivery, key):
                return
            blocks, text = _layout("preview", payload)
            message = await R.send_rich_message(context.bot, chat, blocks, text)
            logger.info("Tournament preview posted: match=%s, AI queued=%s", mid, bool(key))
            await _refresh(context, chat, getattr(message, "message_id", None), key, "preview")
        except Exception:
            logger.warning("Tournament preview unavailable: match=%s", mid, exc_info=True)
    try:
        context.application.create_task(work())
    except Exception:
        logger.debug("Tournament preview scheduling unavailable", exc_info=True)


def schedule_review(context, state, sent, moments, text, blocks):
    scope = _scope(state)
    message_id = getattr(sent, "message_id", None)
    if not scope or not message_id:
        return
    tid, mid, chat = scope
    moments = [dict(x) for x in moments]

    async def work():
        from services.tournament_director_sources import review
        from services import rich_message as R
        try:
            payload = await asyncio.to_thread(review, tid, mid, moments)
            if payload is None:
                return
            key = await asyncio.to_thread(D.enqueue, tid, "review", mid, payload)
            local_blocks, local_text = _layout("review", payload, base_text=text, base_blocks=blocks)
            if not await R.edit_rich_message(context.bot, chat, message_id, local_blocks, fallback_text=local_text):
                with R.legacy_delivery():
                    await context.bot.edit_message_text(chat_id=chat, message_id=message_id,
                                                        text=local_text, parse_mode="HTML")
            await _refresh(context, chat, message_id, key, "review", text, blocks)
        except Exception:
            logger.debug("Tournament post-match analysis unavailable", exc_info=True)
    try:
        context.application.create_task(work())
    except Exception:
        logger.debug("Tournament review scheduling unavailable", exc_info=True)
