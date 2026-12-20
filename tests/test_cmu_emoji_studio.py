"""No Telegram network or production database access."""
import asyncio
import gzip
import json
import shutil
from types import SimpleNamespace
from unittest.mock import AsyncMock
from io import BytesIO
from zipfile import ZipFile

import pytest
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, RetryAfter, TimedOut
from handlers import emojipack
from services import cmu_emoji_studio as S
from services import cmu_emoji_pack as legacy
from services.cmu_emoji_catalog import PACKS


def test_catalog_sizes_and_anchors():
    assert 33+sum(len(p.items) for p in PACKS.values())==233
    assert len(PACKS)==10
    for p in PACKS.values():
        assert 1<=len(p.items)<=50
        assert len({d.key for d in p.items})==len(p.items)
        assert len({legacy._anchor(d.anchor) for d in p.items})==len(p.items)
        assert len(S.name_for("CricMasterBot",p.slug,p.default_format))<=64


def test_vector_animation():
    for slug in ("events","tactics","milestones"):
        for d in PACKS[slug].items:
            b=S.tgs_art(d)
            assert S.validate_asset(b,"animated")==b
            doc=json.loads(gzip.decompress(b))
            assert doc["layers"][0]["ks"]["s"]["a"]==1
            assert doc["layers"][0]["ty"]==4


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg unavailable")
def test_video_animation():
    b=S.webm_art(PACKS["events"].items[0])
    assert S.validate_asset(b,"video")==b


def test_reject_bad_animation_and_zip():
    with pytest.raises(ValueError):
        S.validate_asset(gzip.compress(b'{"w":100}'),"animated")
    with pytest.raises(ValueError):
        S.read_zip(b"bad",PACKS["weather"],"static")
    out=BytesIO()
    with ZipFile(out,"w") as archive:
        archive.writestr("../outside.png",b"bad")
    with pytest.raises(ValueError):
        S.read_zip(out.getvalue(),PACKS["weather"],"static")


def fake_set(spec,fmt):
    return SimpleNamespace(name=S.name_for("CricMasterBot",spec.slug,fmt),
        title=S.title_for(spec,fmt),sticker_type="custom_emoji",
        stickers=[SimpleNamespace(emoji=d.anchor,custom_emoji_id=str(i+100),
                    is_animated=fmt=="animated",is_video=fmt=="video")
                  for i,d in reversed(list(enumerate(spec.items)))])


def test_publish_bulk_and_id_sync():
    spec=PACKS["events"]
    fmt="animated"
    val=fake_set(spec,fmt)
    bot=SimpleNamespace(username="CricMasterBot",
        get_sticker_set=AsyncMock(side_effect=[BadRequest("STICKERSET_INVALID"),val]),
        upload_sticker_file=AsyncMock(side_effect=[SimpleNamespace(file_id=f"asset_{i}") for i in range(len(spec.items))]),
        create_new_sticker_set=AsyncMock(return_value=True))
    name,ids,created=asyncio.run(S.publish(bot,42,spec.slug,fmt,create=True))
    assert created and ids[spec.items[0].key]=="100"
    assert len(bot.create_new_sticker_set.await_args.kwargs["stickers"])==20
    assert bot.upload_sticker_file.await_count == 20
    assert [s.sticker for s in bot.create_new_sticker_set.await_args.kwargs["stickers"]] == [f"asset_{i}" for i in range(20)]
    assert all(c.kwargs["sticker_format"] == "animated" for c in bot.upload_sticker_file.await_args_list)
    bot.get_sticker_set=AsyncMock(return_value=val)
    assert not asyncio.run(S.publish(bot,42,spec.slug,fmt,create=True))[2]
    assert bot.create_new_sticker_set.await_count==1
    assert bot.upload_sticker_file.await_count==20
    val.stickers[0].is_video=True
    with pytest.raises(ValueError):
        S.sync_ids(val,spec,name,fmt)


def test_gameplay_enable_precedence_and_bot_isolation(monkeypatch):
    from services import cmu_emoji_imports as I
    monkeypatch.setattr(I,"overlay",lambda bot,registry:registry)
    monkeypatch.setattr(legacy,"cached_registry",lambda bot:{"four":str(bot),"dot":"100"})
    monkeypatch.setattr(S,"load",lambda bot:{"events":{"enabled":bot==42,"ids":{"four":"999","free_hit":"888"}}})
    S._CACHE.clear()
    assert S.gameplay_registry(42)["four"]=="999"
    assert S.gameplay_registry(43)["four"]=="43"
    assert S.gameplay_registry(42)["dot"]=="100"
    S._CACHE.clear()


def test_button_preserves_callback_and_fallback():
    button=InlineKeyboardButton("🛡 Defensive",callback_data="cipl_batapp_1_0")
    assert S.approach_button(button,"defensive","Defensive",{}) is button
    decorated=S.approach_button(button,"defensive","Defensive",{"tactics:defensive":"999"})
    assert decorated.callback_data==button.callback_data
    assert decorated.to_dict()["style"]=="success"
    assert decorated.to_dict()["icon_custom_emoji_id"]=="999"
    plain=S.plain_markup(InlineKeyboardMarkup([[decorated]]))
    assert plain.inline_keyboard[0][0].callback_data==button.callback_data
    assert "style" not in plain.inline_keyboard[0][0].to_dict()
    assert S.node("franchise","unknown",{},"🏏")=="🏏"


def test_admin_fallback_is_explicit(monkeypatch):
    monkeypatch.setattr(emojipack,"configured_owner_ids",lambda:set())
    monkeypatch.setattr(emojipack,"env_admin_ids",lambda:{42})
    update=SimpleNamespace(effective_user=SimpleNamespace(id=42),
                           effective_chat=SimpleNamespace(id=42,type="private"))
    assert emojipack.authorized(update)
    update.effective_chat.type="group"
    assert not emojipack.authorized(update)
    update.effective_chat.type="private"
    monkeypatch.setattr(emojipack,"configured_owner_ids",lambda:{7})
    assert not emojipack.authorized(update)


def test_animation_failure_identifies_exact_asset_and_no_partial_set(monkeypatch):
    spec=PACKS["tactics"]
    bot=SimpleNamespace(username="CricMasterBot",
        get_sticker_set=AsyncMock(side_effect=BadRequest("STICKERSET_INVALID")),
        upload_sticker_file=AsyncMock(side_effect=[SimpleNamespace(file_id="ok"),
            BadRequest("STICKER_TGS_NOTGS")]),
        create_new_sticker_set=AsyncMock())
    assets={d.key:b"test" for d in spec.items}
    with pytest.raises(S.StudioTelegramError,match=r"tactics/animated upload 2/25 \(rotate\): STICKER_TGS_NOTGS"):
        asyncio.run(S.publish(bot,42,"tactics","animated",create=True,assets=assets))
    bot.create_new_sticker_set.assert_not_awaited()


def test_static_upload_unchanged():
    spec=PACKS["weather"]
    bot=SimpleNamespace(username="CricMasterBot",
        get_sticker_set=AsyncMock(side_effect=[BadRequest("STICKERSET_INVALID"),fake_set(spec,"static")]),
        upload_sticker_file=AsyncMock(),
        create_new_sticker_set=AsyncMock(return_value=True))
    asyncio.run(S.publish(bot,42,"weather","static",create=True))
    bot.upload_sticker_file.assert_not_awaited()
    assert len(bot.create_new_sticker_set.await_args.kwargs["stickers"])==12


def test_safe_error_never_leaks_token_or_url():
    from telegram.error import NetworkError
    secret="https://api.telegram.org/bot123456:secret_token/uploadStickerFile"
    assert S.safe_telegram_reason(NetworkError(secret))=="NETWORK_ERROR"
    assert S.safe_telegram_reason(BadRequest(secret))=="BAD_REQUEST_UNCLASSIFIED"
    assert S.safe_telegram_reason(BadRequest("STICKER_TGS_NOTGS"))=="STICKER_TGS_NOTGS"
    assert S.safe_telegram_reason(BadRequest("STICKER_PNG_DIMENSIONS"))=="STICKER_PNG_DIMENSIONS"


def test_set_creation_failure_identifies_stage(monkeypatch):
    spec=PACKS["events"]
    bot=SimpleNamespace(username="CricMasterBot",
        get_sticker_set=AsyncMock(side_effect=BadRequest("STICKERSET_INVALID")),
        upload_sticker_file=AsyncMock(return_value=SimpleNamespace(file_id="asset")),
        create_new_sticker_set=AsyncMock(side_effect=BadRequest("STICKERSET_NAME_OCCUPIED")))
    with pytest.raises(S.StudioTelegramError,match="events/animated create set: STICKERSET_NAME_OCCUPIED"):
        asyncio.run(S.publish(bot,42,"events","animated",create=True,
                             assets={d.key:b"test" for d in spec.items}))


@pytest.fixture(autouse=True)
def reset_upload_cache():
    S._UPLOADED.clear()
    S._COOLDOWN.clear()
    yield
    S._UPLOADED.clear()
    S._COOLDOWN.clear()


@pytest.fixture
def simulated_clock(monkeypatch):
    state = {"now": 1000, "sleeps": []}
    monkeypatch.setattr(S, "monotonic", lambda: state["now"])
    async def sleep(seconds):
        state["sleeps"].append(seconds)
        state["now"] += seconds
    monkeypatch.setattr(S.asyncio, "sleep", sleep)
    return state


def test_rate_limit_retries_same_asset_then_finishes(simulated_clock):
    spec=PACKS["events"]
    fmt="animated"
    val=fake_set(spec,fmt)
    ids=[SimpleNamespace(file_id=f"asset_{i}") for i in range(len(spec.items))]
    bot=SimpleNamespace(username="CricMasterBot",
        get_sticker_set=AsyncMock(side_effect=[BadRequest("STICKERSET_INVALID"),val]),
        upload_sticker_file=AsyncMock(side_effect=ids[:10]+[RetryAfter(30)]+ids[10:]),
        create_new_sticker_set=AsyncMock(return_value=True))
    wait=AsyncMock()
    result=asyncio.run(S.publish(bot,42,spec.slug,fmt,create=True,on_wait=wait,
        assets={d.key:d.key.encode() for d in spec.items}))
    assert result[2] is True
    assert simulated_clock["sleeps"]==[31]
    assert bot.upload_sticker_file.await_count==21
    wait.assert_awaited_once_with("events/animated upload 11/20 (lbw)",31)
    bot.create_new_sticker_set.assert_awaited_once()


def test_long_rate_limit_reuses_completed_uploads_next_command(simulated_clock, monkeypatch):
    monkeypatch.setattr(S, "_MAX_AUTO_WAIT", 180)
    spec=PACKS["events"]
    fmt="animated"
    val=fake_set(spec,fmt)
    ids=[SimpleNamespace(file_id=f"asset_{i}") for i in range(len(spec.items))]
    bot=SimpleNamespace(username="CricMasterBot",
        get_sticker_set=AsyncMock(side_effect=[BadRequest("STICKERSET_INVALID"),
                                               BadRequest("STICKERSET_INVALID"),val]),
        upload_sticker_file=AsyncMock(side_effect=ids[:10]+[RetryAfter(600)]+ids[10:]),
        create_new_sticker_set=AsyncMock(return_value=True))
    assets={d.key:d.key.encode() for d in spec.items}
    with pytest.raises(S.StudioTelegramError,match="RATE_LIMITED"):
        asyncio.run(S.publish(bot,42,spec.slug,fmt,create=True,assets=assets))
    assert bot.upload_sticker_file.await_count==11
    bot.create_new_sticker_set.assert_not_awaited()
    with pytest.raises(S.StudioTelegramError,match="RATE_LIMITED"):
        asyncio.run(S.publish(bot,42,spec.slug,fmt,create=True,assets=assets))
    assert bot.upload_sticker_file.await_count==11
    assert bot.get_sticker_set.await_count==1
    simulated_clock["now"]+=601
    assert asyncio.run(S.publish(bot,42,spec.slug,fmt,create=True,assets=assets))[2]
    assert bot.upload_sticker_file.await_count==21
    assert [s.sticker for s in bot.create_new_sticker_set.await_args.kwargs["stickers"]]==[f"asset_{i}" for i in range(20)]


def test_cache_isolated_by_owner_format_and_asset_hash():
    spec=PACKS["events"]
    item=spec.items[0]
    bot=SimpleNamespace(username="CricMasterBot")
    key=S._upload_key(bot,42,spec,"animated",item,b"a")
    S._remember_upload(key,"file")
    assert S._cached_upload(key)=="file"
    for other in (S._upload_key(bot,43,spec,"animated",item,b"a"),
                  S._upload_key(bot,42,spec,"video",item,b"a"),
                  S._upload_key(bot,42,spec,"animated",item,b"b"),
                  S._upload_key(SimpleNamespace(username="OtherBot"),42,spec,"animated",item,b"a")):
        assert S._cached_upload(other) is None


def test_timeout_not_retried(simulated_clock):
    bot=SimpleNamespace(username="CricMasterBot")
    call=AsyncMock(side_effect=TimedOut())
    with pytest.raises(S.StudioTelegramError,match="TIMED_OUT"):
        asyncio.run(S._telegram_call("create set",call,rate=S._RateBudget(bot)))
    call.assert_awaited_once()
    assert simulated_clock["sleeps"]==[]


def test_timedelta_retry_after():
    from datetime import timedelta
    assert S._retry_seconds(SimpleNamespace(retry_after=timedelta(seconds=30.2)))==32


@pytest.mark.parametrize("waits", [[285], [285, 290], [600]])
def test_realistic_long_cooldowns_resume_without_manual_retry(simulated_clock, waits):
    spec = PACKS["events"]
    fmt = "animated"
    val = fake_set(spec, fmt)
    ids = [SimpleNamespace(file_id=f"asset_{i}") for i in range(len(spec.items))]
    responses = ids[:10] + [RetryAfter(n) for n in waits] + ids[10:]
    bot = SimpleNamespace(username="CricMasterBot",
        get_sticker_set=AsyncMock(side_effect=[BadRequest("STICKERSET_INVALID"), val]),
        upload_sticker_file=AsyncMock(side_effect=responses),
        create_new_sticker_set=AsyncMock(return_value=True))
    wait = AsyncMock()
    result = asyncio.run(S.publish(bot, 42, spec.slug, fmt, create=True, on_wait=wait,
        assets={d.key:d.key.encode() for d in spec.items}))
    assert result[2] is True
    assert simulated_clock["sleeps"] == [n + 1 for n in waits]
    assert bot.upload_sticker_file.await_count == 20 + len(waits)
    assert wait.await_count == len(waits)
    assert all(c.args[0] == "events/animated upload 11/20 (lbw)" for c in wait.await_args_list)
    bot.create_new_sticker_set.assert_awaited_once()


def test_excessive_cooldown_does_not_retry(simulated_clock):
    bot = SimpleNamespace(username="CricMasterBot")
    call = AsyncMock(side_effect=RetryAfter(3600))
    with pytest.raises(S.StudioTelegramError, match="RATE_LIMITED"):
        asyncio.run(S._telegram_call("upload", call, rate=S._RateBudget(bot)))
    call.assert_awaited_once()
    assert simulated_clock["sleeps"] == []
