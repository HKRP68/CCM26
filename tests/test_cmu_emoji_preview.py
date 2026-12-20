"""Offline visual preview tests: no live bot calls or DB."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from PIL import Image, ImageChops
from telegram.error import BadRequest
from handlers import emoji_studio
from services import cmu_emoji_preview as P
from services.cmu_emoji_catalog import PACKS


def test_png_contains_all_tiles():
    spec=PACKS["events"]
    with Image.open(P.render(spec,"static")) as im:
        assert im.format=="PNG"
        assert im.size==(560,448)
        for i in range(len(spec.items)):
            x,y=(i%5)*112+56,(i//5)*112+56
            assert im.getpixel((x,y))!=(20,32,52)


def test_tgs_and_webm_preview_are_moving():
    for fmt in ("animated","video"):
        with Image.open(P.render(PACKS["events"],fmt)) as im:
            assert im.format=="GIF"
            assert im.n_frames>1 and im.info["loop"]==0
            first=im.convert("RGB")
            im.seek(min(5,im.n_frames-1))
            assert ImageChops.difference(first,im.convert("RGB")).getbbox()


def test_preview_sends_animation_and_falls_back_to_photo():
    msg=SimpleNamespace(reply_animation=AsyncMock(side_effect=BadRequest("invalid animation")),
                        reply_photo=AsyncMock())
    asyncio.run(emoji_studio.visual_preview(msg,PACKS["events"],"animated"))
    msg.reply_animation.assert_awaited_once()
    msg.reply_photo.assert_awaited_once()
    assert "Animation unavailable" in msg.reply_photo.await_args.kwargs["caption"]


def test_static_preview_sends_photo():
    msg=SimpleNamespace(reply_animation=AsyncMock(),reply_photo=AsyncMock())
    asyncio.run(emoji_studio.visual_preview(msg,PACKS["weather"],"static"))
    msg.reply_photo.assert_awaited_once()
    msg.reply_animation.assert_not_awaited()
