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
from telegram.error import BadRequest
from telegram.ext import ExtBot

from services import rich_message as R

logger = logging.getLogger(__name__)
_ABOUT = ContextVar("stats_picture_about", default=None)
ATTACHMENT = "stats_board"
#: Refusals that no other version of the message would cure.
FINAL = ("not modified", "message to edit not found", "message to be replied not found", "chat not found",
         "can't be edited", "not enough rights", "blocked by the user")
_held = OrderedDict()  # picture digest -> the copy Telegram already has


@contextmanager
def pictures(tournament_id=None, *, drawn=None, button=None):
    """Draw the answers sent inside this block, in that tournament's look.

    ``drawn`` replaces the blocks the picture is made from; ``button`` goes
    under every answer that gets one.
    """
    token = _ABOUT.set((tournament_id, drawn, button))
    try:
        yield
    finally:
        _ABOUT.reset(token)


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


class HubBot(ExtBot):
    """A normal bot whose stats answers carry a picture."""

    async def _post(self, endpoint, data=None, **options):
        about = _ABOUT.get()
        if about is None or endpoint not in ("sendRichMessage", "sendMessage", "editMessageText") or not data:
            return await super()._post(endpoint, data, **options)
        painted = None
        try:
            painted = await self._paint(data, *about[:2])
        except Exception:
            logger.exception("a stats picture could not be drawn")
        if painted is None:
            return await super()._post(endpoint, data, **options)
        picture, blocks = painted
        if about[2] is not None:
            rows = getattr(data.get("reply_markup"), "inline_keyboard", ())
            data = {**data, "reply_markup": InlineKeyboardMarkup([*rows, [about[2]]])}
        digest = hashlib.sha256(picture).hexdigest()
        keep = {k: v for k, v in data.items() if k not in ("text", "parse_mode", "entities", "link_preview_options",
                                                           "disable_web_page_preview", "rich_message")}
        target = "sendRichMessage" if endpoint == "sendMessage" else endpoint
        for media in filter(None, (_held.get(digest), f"attach://{ATTACHMENT}")):
            body = {**keep, "rich_message": {"blocks": [{"type": "photo", "photo": {"type": "photo", "media": media}}, *blocks]}}
            if media.startswith("attach:"):
                body[ATTACHMENT] = InputFile(picture, filename="stats.jpg")
            try:
                result = await super()._post(target, body, read_timeout=30, write_timeout=30)
            except BadRequest as exc:
                if any(hint in str(exc).lower() for hint in FINAL):
                    raise
                logger.warning("Telegram refused a stats picture (%s)", exc)
                _held.pop(digest, None)
            else:
                _remember(digest, result)
                return result
        return await super()._post(endpoint, data, **options)

    async def _paint(self, data, tournament_id, drawn):
        blocks = _blocks_of(data)
        if not blocks:
            return None
        from services.stats_hub import graphics
        return await asyncio.to_thread(graphics.for_message, blocks, tournament_id, drawn)
