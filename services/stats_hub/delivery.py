"""Puts the drawn board on top of every answer that has figures in it.

All of the bot's messages pass through ``HubBot._post``, so a card needs no
drawing code of its own: the blocks it was going to send are drawn as a
picture, and the same figures stay underneath as text behind a tap.
"""
import asyncio
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import logging

from telegram import InlineKeyboardMarkup, InputFile
from telegram.error import BadRequest, NetworkError, RetryAfter
from telegram.ext import ExtBot

from services import rich_message as R

logger = logging.getLogger(__name__)
_ABOUT = ContextVar("stats_picture_about", default=None)
ATTACHMENT = "stats_board"
#: A picture ready within this many seconds goes out with the answer. A slower
#: one is added when it is done, so nobody waits for the drawing.
PATIENCE = 0.6
#: Refusals that no other version of the message would cure.
FINAL = ("not modified", "message to edit not found", "message to be replied not found", "chat not found",
         "can't be edited", "not enough rights", "blocked by the user")
#: Answers worth a second try when Telegram asks for a break or can't be reached.
SENDS = {"sendMessage", "sendRichMessage", "editMessageText", "sendDocument", "sendPhoto", "sendMediaGroup"}
LONGEST_BREAK = 30  # seconds
_later = set()  # pictures still being drawn
_edits = OrderedDict()  # message -> how often it changed, so a late picture never overwrites a newer answer
_held = OrderedDict()  # picture digest -> the copy Telegram already has


@contextmanager
def pictures(tournament_id=None, *, drawn=None, button=None, draw=True):
    """Draw the answers sent inside this block, in that tournament's look.

    ``drawn`` replaces the blocks the picture is made from; ``button`` goes
    under every answer with figures. ``draw=False`` sends the figures at once
    as they are, with no picture at all.
    """
    token = _ABOUT.set((tournament_id, drawn, button, draw))
    try:
        yield
    finally:
        _ABOUT.reset(token)


def current_button():
    """Explicit Mini App link for plain-text handlers; absent in the main bot."""
    about = _ABOUT.get()
    return about[2] if about else None


def _blocks_of(data):
    """The answer as blocks, whichever way the card was written."""
    rich = data.get("rich_message") or {}
    if rich.get("blocks"):
        return rich["blocks"]
    body = rich.get("html") or data.get("text")
    if not body:
        return None
    from services.rich_layout import lines_from_html
    if not rich and str(data.get("parse_mode") or "").upper() != "HTML":
        lines = [[line] if line.strip() else [] for line in str(body).split("\n")]
    else:
        lines = lines_from_html(body)
    return [R.paragraph(line) for line in lines if line]


def _has_figures(data):
    """An answer worth a button under it, not a hint or an error."""
    return bool((data.get("rich_message") or {}).get("blocks")) or str(data.get("parse_mode") or "").upper() == "HTML"


def _changed(chat, message):
    key = (chat, message)
    _edits[key] = _edits.pop(key, 0) + 1
    while len(_edits) > 500:
        _edits.popitem(last=False)
    return _edits[key]


def _remember(digest, result):
    for block in ((result.get("rich_message") or {}).get("blocks") or ()) if isinstance(result, dict) else ():
        if block.get("type") == "photo":
            photo = block.get("photo")
            photo = photo[-1] if isinstance(photo, list) and photo else photo
            if isinstance(photo, dict) and photo.get("file_id"):
                _held[digest] = photo["file_id"]
                while len(_held) > 256:
                    _held.popitem(last=False)
            return


def _break(exc):
    """Seconds until it is worth sending again, or None. Never for a message that may have arrived."""
    if isinstance(exc, RetryAfter):
        wait = exc.retry_after
        wait = wait.total_seconds() if hasattr(wait, "total_seconds") else float(wait)
        return wait + 0.5 if wait <= LONGEST_BREAK else None
    unsent = type(exc.__cause__).__name__ in ("ConnectError", "ConnectTimeout", "PoolTimeout")
    return 1 if isinstance(exc, NetworkError) and unsent else None


class HubBot(ExtBot):
    """A normal bot whose stats answers carry a picture."""

    async def _out(self, endpoint, data=None, **options):
        """Send, and once more if the first try certainly didn't arrive."""
        try:
            return await super()._post(endpoint, data, **options)
        except (RetryAfter, NetworkError) as exc:
            wait = _break(exc) if endpoint in SENDS else None
            if wait is None:
                raise
            logger.warning("%s is tried again in %.1f seconds (%s)", endpoint, wait, type(exc).__name__)
        await asyncio.sleep(wait)
        return await super()._post(endpoint, data, **options)

    async def _post(self, endpoint, data=None, **options):
        about = _ABOUT.get()
        if data and "message_id" in data and endpoint.startswith(("edit", "delete")):
            _changed(data["chat_id"], data["message_id"])
        if about is None or endpoint not in ("sendRichMessage", "sendMessage", "editMessageText") or not data:
            return await self._out(endpoint, data, **options)
        if not about[3]:
            return await self._out(endpoint, self._with_button(data, about[2]) if _has_figures(data) else data, **options)
        drawing = asyncio.ensure_future(self._drawn(data, *about[:2]))
        done, _waiting = await asyncio.wait({drawing}, timeout=PATIENCE)
        if done and drawing.result() is None:
            return await self._out(endpoint, data, **options)
        data = self._with_button(data, about[2])
        if done:
            return await self._with_picture(endpoint, data, options, *drawing.result())
        result = await self._out(endpoint, data, **options)
        if isinstance(result, dict) and result.get("message_id"):
            chat, message = result["chat"]["id"], result["message_id"]
            task = asyncio.ensure_future(self._add_picture(drawing, data, chat, message, _changed(chat, message)))
            _later.add(task)
            task.add_done_callback(_later.discard)
        return result

    @staticmethod
    def _with_button(data, button):
        if button is None:
            return data
        rows = getattr(data.get("reply_markup"), "inline_keyboard", ())
        return {**data, "reply_markup": InlineKeyboardMarkup([*rows, [button]])}

    async def _drawn(self, data, tournament_id, drawn):
        try:
            return await self._paint(data, tournament_id, drawn)
        except Exception:
            logger.exception("a stats picture could not be drawn")
            return None

    async def _add_picture(self, drawing, data, chat, message, version):
        """Put a slow picture on an answer that is already in the chat."""
        painted = await drawing
        if painted is None or _edits.get((chat, message)) != version:
            return
        body = {k: v for k, v in data.items() if k in ("reply_markup", "business_connection_id")}
        try:
            await self._with_picture("editMessageText", {**body, "chat_id": chat, "message_id": message}, {}, *painted, only=True)
        except Exception as exc:
            logger.warning("a stats picture was not added (%s)", type(exc).__name__)

    async def _with_picture(self, endpoint, data, options, picture, blocks, only=False):
        digest = hashlib.sha256(picture).hexdigest()
        keep = {k: v for k, v in data.items() if k not in ("text", "parse_mode", "entities", "link_preview_options",
                                                           "disable_web_page_preview", "rich_message")}
        target = "sendRichMessage" if endpoint == "sendMessage" else endpoint
        for media in filter(None, (_held.get(digest), f"attach://{ATTACHMENT}")):
            body = {**keep, "rich_message": {"blocks": [{"type": "photo", "photo": {"type": "photo", "media": media}}, *blocks]}}
            if media.startswith("attach:"):
                body[ATTACHMENT] = InputFile(picture, filename="stats.jpg")
            try:
                result = await self._out(target, body, read_timeout=30, write_timeout=30)
            except BadRequest as exc:
                if any(hint in str(exc).lower() for hint in FINAL):
                    raise
                logger.warning("Telegram refused a stats picture (%s)", exc)
                _held.pop(digest, None)
            else:
                _remember(digest, result)
                return result
        return None if only else await self._out(endpoint, data, **options)

    async def _paint(self, data, tournament_id, drawn):
        blocks = _blocks_of(data)
        if not blocks:
            return None
        from services.stats_hub import graphics
        return await asyncio.to_thread(graphics.for_message, blocks, tournament_id, drawn)
