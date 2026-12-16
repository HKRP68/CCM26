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


@pytest.fixture
def clean_admin_env(monkeypatch):
    from services import admin_ids

    for name in set(admin_ids.ADMIN_ID_ENV_VARS + admin_ids.OWNER_ID_ENV_VARS):
        monkeypatch.delenv(name, raising=False)
    # This account is a maintenance tester, not a privileged bot admin.
    monkeypatch.setattr(admin_ids, "get_config", lambda: {
        "maintenance_bypass_ids": "99", "approval_reviewer_ids": "98",
    })
    return monkeypatch


def auth_update(uid=42, chat_type="private", chat_id=None):
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=uid),
        effective_chat=SimpleNamespace(id=uid if chat_id is None else chat_id,
                                       type=chat_type),
    )


@pytest.mark.parametrize("env_name", ["OWNER_IDS", "BOT_OWNER_IDS"])
def test_explicit_owners_take_precedence(clean_admin_env, env_name):
    clean_admin_env.setenv(env_name, "42")
    clean_admin_env.setenv("BOT_ADMIN_IDS", "7")
    assert emojipack.authorized(auth_update(42))
    assert not emojipack.authorized(auth_update(7))
    assert not emojipack.authorized(auth_update(99))


@pytest.mark.parametrize("env_name", [
    "BOT_ADMIN_IDS", "ADMIN_IDS", "ADMIN_USER_IDS", "SUDO_USERS", "ADMIN_CHAT_ID",
])
def test_explicit_admin_fallback_only_without_owners(clean_admin_env, env_name):
    clean_admin_env.setenv(env_name, "42")
    assert emojipack.authorized(auth_update(42))
    assert not emojipack.authorized(auth_update(7))
    assert not emojipack.authorized(auth_update(99))
    assert not emojipack.authorized(auth_update(98))
    clean_admin_env.setenv("BOT_OWNER_IDS", "7")
    assert not emojipack.authorized(auth_update(42))
    assert emojipack.authorized(auth_update(7))


def test_no_explicit_identity_denies_all(clean_admin_env):
    from services import admin_ids

    assert 99 in admin_ids.configured_admin_ids()
    assert not emojipack.authorized(auth_update(99))
    assert not emojipack.authorized(auth_update(98))
    assert not emojipack.authorized(auth_update(42))


@pytest.mark.parametrize("env_name", ["OWNER_IDS", "BOT_ADMIN_IDS"])
def test_private_self_chat_required(clean_admin_env, env_name):
    clean_admin_env.setenv(env_name, "42")
    assert emojipack.authorized(auth_update())
    for chat_type in ("group", "supergroup", "channel"):
        assert not emojipack.authorized(auth_update(chat_type=chat_type))
    assert not emojipack.authorized(auth_update(chat_id=7))
    assert not emojipack.authorized(SimpleNamespace(effective_user=None,
                                                   effective_chat=None))


def test_maintenance_user_cannot_publish_via_command_or_callback(clean_admin_env, monkeypatch):
    perform = AsyncMock()
    monkeypatch.setattr(emojipack, "perform", perform)
    update = auth_update(99)
    update.effective_message = SimpleNamespace(reply_text=AsyncMock())
    update.callback_query = SimpleNamespace(data="emojipack:confirm", answer=AsyncMock())
    context = SimpleNamespace(args=["publish", "confirm"])
    asyncio.run(emojipack.command(update, context))
    update.effective_message.reply_text.assert_awaited_once()
    asyncio.run(emojipack.callback(update, context))
    assert update.callback_query.answer.await_args.kwargs["show_alert"] is True
    perform.assert_not_awaited()


def test_environment_admin_can_use_command_and_callback(clean_admin_env, monkeypatch):
    clean_admin_env.setenv("BOT_ADMIN_IDS", "42")
    perform = AsyncMock()
    monkeypatch.setattr(emojipack, "perform", perform)
    update = auth_update()
    update.callback_query = SimpleNamespace(data="emojipack:preview", answer=AsyncMock())
    context = SimpleNamespace(args=[])
    asyncio.run(emojipack.command(update, context))
    perform.assert_awaited_once_with(update, context, "menu")
    asyncio.run(emojipack.callback(update, context))
    assert perform.await_args.args == (update, context, "preview")


def test_preview_retries_without_custom_entities():
    message = SimpleNamespace(reply_text=AsyncMock(side_effect=[BadRequest("bad entity"), None]))
    asyncio.run(emojipack._reply_preview(message, {"dot": "123"}))
    assert message.reply_text.await_count == 2
    assert "<tg-emoji" not in message.reply_text.await_args.args[0]
