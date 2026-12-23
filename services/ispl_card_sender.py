"""Getting an ISPL scoreboard picture to Telegram, and keeping it there.

A card names its picture by the signed link in its photo block. Telegram used
to have to download that link, so one slow fetch cost the match its picture.
Here the bot uploads the picture itself, then reuses the copy Telegram already
holds for every later edit. The link is only tried when an upload is refused.
"""

import asyncio
import logging
from collections import OrderedDict

from telegram import InputFile
from telegram.error import BadRequest, NetworkError

from services import ispl_card_image

logger = logging.getLogger(__name__)

ATTACHMENT = "ispl_card"
#: Uploading takes longer than sending text, so it gets its own limits.
TIMEOUTS = {"read_timeout": 20, "write_timeout": 20}
_KEEP = 512
_file_ids = OrderedDict()       # (bot, token) -> Telegram file_id

#: A refusal about the message or the bot, which no other picture would cure.
_NOT_THE_PICTURE = ("not modified", "message to edit not found", "message to be replied not found",
                    "chat not found", "can't be edited", "not enough rights", "method not found",
                    "method is not available", "unknown method")


def _block(blocks):
    for index, block in enumerate(blocks or ()):
        if isinstance(block, dict) and block.get("type") == "photo":
            media = str((block.get("photo") or {}).get("media") or "")
            if "/ispl-card/" in media:
                return index, media
    return None, None


def has_picture(blocks):
    return _block(blocks)[1] is not None


def _with_media(payload, index, media):
    blocks = list(payload["rich_message"]["blocks"])
    blocks[index] = {"type": "photo", "photo": {"type": "photo", "media": media}}
    return {**payload, "rich_message": {**payload["rich_message"], "blocks": blocks}}


def _remember(key, result):
    """Keep the file_id Telegram gave the picture, so edits need no upload."""
    if not isinstance(result, dict):
        return
    for block in (result.get("rich_message") or {}).get("blocks") or ():
        if block.get("type") != "photo":
            continue
        photo = block.get("photo")
        photo = photo[-1] if isinstance(photo, list) and photo else photo
        if isinstance(photo, dict) and photo.get("file_id"):
            _file_ids[key] = photo["file_id"]
            _file_ids.move_to_end(key)
            while len(_file_ids) > _KEEP:
                _file_ids.popitem(last=False)
        return


async def post(bot, send, endpoint, payload):
    """Send or edit a card that carries a picture. Raises like ``send`` does."""
    index, link = _block(payload["rich_message"]["blocks"])
    token = link.rsplit("/", 1)[1].removesuffix(".jpg")
    key = (id(bot), token)
    ways = ["upload"]
    if key in _file_ids:
        ways.insert(0, "held")
    if link.startswith("https://"):
        ways.append("link")
    failure, slow = None, False
    for way in ways:
        if way == "upload":
            data = await asyncio.to_thread(ispl_card_image.jpeg_for, token)
            if not data:
                continue
            body = {**_with_media(payload, index, f"attach://{ATTACHMENT}"),
                    ATTACHMENT: InputFile(data, filename="scoreboard.jpg")}
        else:
            body = _with_media(payload, index, _file_ids[key] if way == "held" else link)
        try:
            result = await send(endpoint, body, **TIMEOUTS)
        except BadRequest as exc:
            if any(hint in str(exc).lower() for hint in _NOT_THE_PICTURE):
                raise
            logger.warning("ISPL picture refused as %s (%s)", way, exc)
            if way == "held":
                _file_ids.pop(key, None)
            failure = exc
        except NetworkError as exc:
            # An edit can safely be repeated. A send might have arrived, and
            # repeating it would put two cards in the chat.
            if endpoint != "editMessageText" or slow:
                raise
            slow = True
            logger.warning("ISPL picture edit failed as %s (%s)", way, exc)
            failure = exc
        else:
            _remember(key, result)
            return result
    if isinstance(failure, BadRequest) or failure is None:
        ispl_card_image.note_refused(token)
    raise failure or BadRequest("The scoreboard picture could not be drawn")
