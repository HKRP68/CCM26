"""V3 regressions: isolated SQLite and fake Telegram only."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from telegram.error import BadRequest, RetryAfter, TimedOut
from services import cmu_emoji_imports as I, cmu_emoji_queue as Q
from services import cmu_emoji_studio as S, cmu_emoji_pack as L
from services.cmu_emoji_catalog import PACKS
from handlers import emoji_studio_v3 as H, emojipack
from models_cmu_emoji import CMUEmojiQueue, CMUEmojiImports, CMUStudioPack


@pytest.fixture
def db(tmp_path,monkeypatch):
    import database
    engine=create_engine("sqlite:///"+str(tmp_path/"emoji.sqlite"))
    for model in (CMUEmojiQueue,CMUEmojiImports,CMUStudioPack):
        model.__table__.create(engine)
    monkeypatch.setattr(database,"get_session",sessionmaker(bind=engine))
    I._CACHE.clear()
    S._CACHE.clear()
    yield engine
    I._CACHE.clear()
    S._CACHE.clear()
    engine.dispose()


@pytest.fixture
def clock(monkeypatch):
    state={"now":1000}
    monkeypatch.setattr(Q,"now",lambda:state["now"])
    from services import admin_ids
    monkeypatch.setattr(admin_ids,"configured_owner_ids",lambda:{42})
    return state


def rec(value="123",anchor="🔥"):
    return {"id":value,"anchor":anchor,"animated":True,"video":False}


def test_import_validation_and_capture():
    assert I.pack_short_name("https://t.me/addemoji/SomePack")=="SomePack"
    for value in ("https://example.com/addemoji/SomePack","https://t.me/addstickers/SomePack","../x"):
        with pytest.raises(ValueError):
            I.pack_short_name(value)
    msg=SimpleNamespace(entities=[SimpleNamespace(type="custom_emoji",custom_emoji_id="123")],
                        caption_entities=[],sticker=None)
    assert I.capture_ids(msg)==["123"]
    with pytest.raises(ValueError):
        I.slot_key("events:unknown")


def test_verify_and_import_pack():
    sticker=SimpleNamespace(type="custom_emoji",custom_emoji_id="123",emoji="🔥",
                            is_animated=True,is_video=False)
    bot=SimpleNamespace(get_custom_emoji_stickers=AsyncMock(return_value=[sticker]),
        get_sticker_set=AsyncMock(return_value=SimpleNamespace(name="SomePack",sticker_type="custom_emoji",stickers=[sticker])))
    assert asyncio.run(I.verify_id(bot,"123"))==rec()
    assert asyncio.run(I.fetch_inventory(bot,"SomePack"))==("SomePack",[rec()])


def test_persistent_mapping_reset_and_undo(db):
    I.assign(1,"delivery:six",rec())
    I.assign(1,"delivery:six",rec("456","💥"))
    I._CACHE.clear()
    assert I.overlay(1,{"six":"999"})["six"]=="456"
    assert I.overlay(2,{"six":"999"})["six"]=="999"
    entry=I.history(1)[-1]
    I.undo(1,entry["id"])
    assert I.overlay(1,{"six":"999"})["six"]=="123"
    I.reset(1,"delivery:six")
    assert I.overlay(1,{"six":"999"})["six"]=="999"
    I.reset(1)


def test_correct_fallback_anchor_and_precedence(db):
    I.assign(1,"events:six",rec("123","🔥"))
    I.assign(1,"delivery:six",rec("456","💥"))
    registry=I.overlay(1,{"six":"999"})
    assert registry["events:six"]=="123"
    assert L.delivery_rich_node("6",registry,"6")["alternative_text"]=="💥"
    assert S.node("events","six",registry,None)["alternative_text"]=="🔥"
    assert L.delivery_rich_node("0",registry,"0")=="0"


def test_owner_confirmation_is_bound_and_one_use(monkeypatch):
    monkeypatch.setattr(emojipack,"configured_owner_ids",lambda:{42})
    def update(uid):
        return SimpleNamespace(effective_user=SimpleNamespace(id=uid),
            effective_chat=SimpleNamespace(id=uid,type="private"))
    ctx=SimpleNamespace(bot=SimpleNamespace(id=1))
    u=update(42)
    assert emojipack.authorized(u)
    assert not emojipack.authorized(update(43))
    token=H._token(u,ctx,"assign",("delivery:six",rec()))
    with pytest.raises(ValueError):
        H._consume(update(43),ctx,token)
    assert H._consume(u,ctx,token)[0]=="assign"
    with pytest.raises(ValueError):
        H._consume(u,ctx,token)


def test_queue_checkpoint_cooldown_pause_and_restart(db,clock,monkeypatch):
    job_id,created=Q.enqueue(1,42,"events","animated","queued")
    assert created and Q.enqueue(1,42,"events","animated","queued")== (job_id,False)
    spec=PACKS["events"]
    bot=SimpleNamespace(id=1,username="CricMasterBot",
        get_sticker_set=AsyncMock(side_effect=BadRequest("STICKERSET_INVALID")),
        upload_sticker_file=AsyncMock(side_effect=[
            SimpleNamespace(file_id="file"+str(i)) for i in range(10)]+[RetryAfter(285),SimpleNamespace(file_id="file10")]))
    monkeypatch.setattr(Q,"_asset",lambda item,fmt:b"asset")
    def advance():
        token,job=Q.claim(1)
        result,registry,cooldown=asyncio.run(Q.step(bot,job))
        assert Q.finish(1,token,result,registry=registry,cooldown=cooldown)
        return result
    assert advance()["phase"]=="upload"
    for n in range(10):
        clock["now"]+=Q.STEP_SPACING
        assert len(advance()["files"])==n+1
    clock["now"]+=Q.STEP_SPACING
    result=advance()
    assert result["status"]=="cooldown" and len(result["files"])==10
    paused,until,jobs=Q.snapshot(1)
    assert until==clock["now"]+286
    assert Q.claim(1) is None
    # Fresh transactions and no in-memory upload cache: restart recovery.
    I._CACHE.clear()
    S._CACHE.clear()
    clock["now"]=until
    Q.set_paused(1,True)
    assert Q.claim(1) is None
    Q.set_paused(1,False)
    assert len(advance()["files"])==11
    assert bot.upload_sticker_file.await_count==12


def test_expired_create_lease_recovers_by_lookup(db,clock):
    Q.enqueue(1,42,"events","animated","direct")
    token,job=Q.claim(1)
    job.update(phase="create",status="queued",due=clock["now"])
    assert Q.finish(1,token,job)
    old_token,job=Q.claim(1)
    clock["now"]+=Q.LEASE_SECONDS+1
    new_token,job=Q.claim(1)
    assert job["phase"]=="recover_create"
    assert not Q.finish(1,old_token,job)
    assert new_token!=old_token


def test_direct_mode_uses_single_create_and_no_upload(clock,monkeypatch):
    spec=PACKS["events"]
    bot=SimpleNamespace(username="CricMasterBot",get_sticker_set=AsyncMock(side_effect=BadRequest("STICKERSET_INVALID")),
        upload_sticker_file=AsyncMock(),create_new_sticker_set=AsyncMock(return_value=True))
    monkeypatch.setattr(S,"build_assets",lambda spec,fmt:{d.key:b"x" for d in spec.items})
    job={"owner":42,"art_version":Q.ART_VERSION,"slug":"events","fmt":"animated",
         "mode":"direct","phase":"create","files":{},"failures":0}
    result,_,_=asyncio.run(Q.step(bot,job))
    assert result["phase"]=="verify"
    bot.create_new_sticker_set.assert_awaited_once()
    bot.upload_sticker_file.assert_not_awaited()


def test_create_timeout_does_not_replay(clock,monkeypatch):
    bot=SimpleNamespace(username="CricMasterBot",
        get_sticker_set=AsyncMock(side_effect=BadRequest("STICKERSET_INVALID")),
        create_new_sticker_set=AsyncMock(side_effect=TimedOut()))
    monkeypatch.setattr(S,"build_assets",lambda spec,fmt:{d.key:b"x" for d in spec.items})
    job={"owner":42,"art_version":Q.ART_VERSION,"slug":"events","fmt":"animated",
         "mode":"direct","phase":"create","files":{},"failures":0}
    result,_,_=asyncio.run(Q.step(bot,job))
    assert result["phase"]=="recover_create"
    result,_,_=asyncio.run(Q.step(bot,result))
    assert result["phase"]=="recover_create"
    bot.create_new_sticker_set.assert_awaited_once()
