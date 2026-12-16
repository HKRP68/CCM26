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
from telegram.error import BadRequest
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
        create_new_sticker_set=AsyncMock(return_value=True))
    name,ids,created=asyncio.run(S.publish(bot,42,spec.slug,fmt,create=True))
    assert created and ids[spec.items[0].key]=="100"
    assert len(bot.create_new_sticker_set.await_args.kwargs["stickers"])==20
    bot.get_sticker_set=AsyncMock(return_value=val)
    assert not asyncio.run(S.publish(bot,42,spec.slug,fmt,create=True))[2]
    assert bot.create_new_sticker_set.await_count==1
    val.stickers[0].is_video=True
    with pytest.raises(ValueError):
        S.sync_ids(val,spec,name,fmt)


def test_gameplay_enable_precedence_and_bot_isolation(monkeypatch):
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
