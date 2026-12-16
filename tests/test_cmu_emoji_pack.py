"""Offline tests; no live Telegram or production database requests."""
import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest
from PIL import Image
from telegram.error import BadRequest

from handlers import emojipack
from services import cmu_emoji_pack as pack


def fake_set():
    return SimpleNamespace(
        name=pack.pack_name("CMUTestBot"), title=pack.TITLE, sticker_type="custom_emoji",
        stickers=[SimpleNamespace(emoji=d.anchor, custom_emoji_id=str(i+100))
                  for i, d in reversed(list(enumerate(pack.DELIVERIES)))],
    )


def test_manifest_and_artwork():
    assert len(pack.DELIVERIES) == len(pack.BY_KEY) == len(pack.BY_ANCHOR) == 33
    assert sum(d.group == "01_core" for d in pack.DELIVERIES) == 25
    assert pack.BY_KEY["no_ball_bat_6"].label == "6+NB"
    assert "no_ball_bat_5" not in pack.BY_KEY
    for d in pack.DELIVERIES:
        blob = pack.artwork(d)
        assert pack._validated_png(blob) == blob
        with Image.open(BytesIO(blob)) as im:
            assert im.size == (100, 100) and im.mode == "RGBA"


def test_original_zip_paths():
    out = BytesIO()
    with ZipFile(out, "w") as archive:
        for d in pack.DELIVERIES:
            archive.writestr(d.path, pack.artwork(d))
    assert set(pack.archive_artwork(out.getvalue())) == set(pack.BY_KEY)
    with pytest.raises(ValueError):
        pack.archive_artwork(b"not a zip")


def test_sync_order_independent_and_reject_duplicates():
    value = fake_set()
    registry = pack.registry_from_set(value, value.name)
    assert registry["dot"] == "100"
    value.stickers[0].emoji = value.stickers[1].emoji
    with pytest.raises(ValueError):
        pack.registry_from_set(value, value.name)


def test_fallback_is_readable_and_html_safe():
    assert pack.render_delivery("no_ball_bat_6") == "6+NB"
    assert pack.render_delivery("no_ball_bat_6", {"no_ball_bat_6": 'bad"id'}) == "6+NB"
    assert pack.render_delivery("<script>") == "&lt;script&gt;"
    html = pack.render_delivery("no_ball_bat_6", {"no_ball_bat_6": "123"})
    assert 'emoji-id="123"' in html and html.endswith("6+NB")


def test_bulk_create_and_existing_pack():
    value = fake_set()
    bot = SimpleNamespace(username="CMUTestBot",
                          get_sticker_set=AsyncMock(side_effect=[BadRequest("STICKERSET_INVALID"), value]),
                          create_new_sticker_set=AsyncMock(return_value=True))
    images = {d.key: pack.artwork(d) for d in pack.DELIVERIES}
    name, ids, created = asyncio.run(pack.publish_or_sync(bot, 42, publish=True, images=images))
    assert created and len(ids) == 33 and name == value.name
    args = bot.create_new_sticker_set.await_args.kwargs
    assert args["user_id"] == 42 and args["sticker_type"] == "custom_emoji"
    assert len(args["stickers"]) == 33
    assert len({s.emoji_list[0] for s in args["stickers"]}) == 33
    bot.get_sticker_set = AsyncMock(return_value=value)
    assert not asyncio.run(pack.publish_or_sync(bot, 42, publish=True))[2]
    assert bot.create_new_sticker_set.await_count == 1


def test_sync_does_not_create_and_unknown_error_propagates():
    bot = SimpleNamespace(username="CMUTestBot",
                          get_sticker_set=AsyncMock(side_effect=BadRequest("STICKERSET_INVALID")),
                          create_new_sticker_set=AsyncMock())
    with pytest.raises(ValueError):
        asyncio.run(pack.publish_or_sync(bot, 42))
    bot.create_new_sticker_set.assert_not_awaited()
    bot.get_sticker_set = AsyncMock(side_effect=BadRequest("Forbidden operation"))
    with pytest.raises(BadRequest):
        asyncio.run(pack.publish_or_sync(bot, 42, publish=True))
    bot.create_new_sticker_set.assert_not_awaited()


def test_explicit_owner_private_only(monkeypatch):
    monkeypatch.setattr(emojipack, "configured_owner_ids", lambda: {42})
    update = SimpleNamespace(effective_user=SimpleNamespace(id=42),
                             effective_chat=SimpleNamespace(id=42, type="private"))
    assert emojipack.authorized(update)
    update.effective_chat.type = "group"
    assert not emojipack.authorized(update)
    update.effective_chat.type = "private"
    update.effective_user.id = 7
    assert not emojipack.authorized(update)
    monkeypatch.setattr(emojipack, "configured_owner_ids", lambda: set())
    update.effective_user.id = 42
    assert not emojipack.authorized(update)


def test_preview_retries_without_custom_entities():
    message = SimpleNamespace(reply_text=AsyncMock(side_effect=[BadRequest("bad entity"), None]))
    asyncio.run(emojipack._reply_preview(message, {"dot": "123"}))
    assert message.reply_text.await_count == 2
    assert "<tg-emoji" not in message.reply_text.await_args.args[0]
