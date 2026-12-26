"""Integration cases for the opt-in preseason; run with the existing draft fixture."""
import pytest
from test_franchise_draft import room, lot  # noqa: F401
from services import franchise_draft_preseason as PS


def prepare(room):
    a,b=room.teams[:2]
    rights={str(lot(room,n).player_id):a.id for n in ('Joe Root','Ben Stokes','Jos Buttler','Alex Hales','Adil Rashid')}
    rights[str(lot(room,'Harry Brook').player_id)]=b.id
    PS._write(room.db,room.season,dict(open=True,bands=[list(x) for x in PS.BANDS],rights=rights,
              recent_id=1,overall_ids=[1]))
    room.db.commit()
    return a,b


def test_free_retention_once_and_refund(room):
    from services.franchise_draft_web import perform
    a,b=prepare(room)
    p=lot(room,'Alex Hales')
    with pytest.raises(room.A.AuctionError):
        perform(room.db,room.season,b.owner_tg_id,dict(action='draft_preseason_preview',operation='retain',team_id=a.id,lot_id=p.id))
    q=perform(room.db,room.season,a.owner_tg_id,dict(action='draft_preseason_preview',operation='retain',team_id=a.id,lot_id=p.id))
    room.db.commit()
    assert a.purse_remaining_lakh==10000 and a.squad_size==0
    data=dict(action='draft_preseason_answer',token=q['confirmation']['token'],accept=True)
    perform(room.db,room.season,a.owner_tg_id,data)
    room.db.commit()
    assert a.squad_size==1 and a.retained_count==1 and a.purse_remaining_lakh==10000
    with pytest.raises(room.A.AuctionError):perform(room.db,room.season,a.owner_tg_id,data)
    with pytest.raises(room.A.AuctionError):PS.retention_quote(room.db,room.season,a,lot(room,'Adil Rashid'))
    q=perform(room.db,room.season,a.owner_tg_id,dict(action='draft_preseason_preview',operation='release',team_id=a.id,lot_id=p.id))
    room.db.commit()
    perform(room.db,room.season,a.owner_tg_id,dict(action='draft_preseason_answer',token=q['confirmation']['token'],accept=True))
    room.db.commit()
    assert a.retained_count==0 and a.squad_size==0
    assert PS.retention_quote(room.db,room.season,a,lot(room,'Adil Rashid'))==0


def test_paid_band_limit_and_trade_rights_owner_consent(room):
    from services.franchise_draft_web import perform
    a,b=prepare(room)
    room.D.configure_rounds(room.db,room.season,3);room.db.commit()
    out,inc=lot(room,'Joe Root'),lot(room,'Harry Brook')
    offer=PS.offer(room.db,room.season,a.owner_tg_id,a.id,b.id,out.id,inc.id)
    room.db.commit()
    with pytest.raises(room.A.AuctionError):PS.answer_trade(room.db,room.season,a.owner_tg_id,offer.token,True)
    with pytest.raises(room.A.AuctionError):PS.answer_trade(room.db,room.season,room.teams[2].owner_tg_id,offer.token,True)
    PS.answer_trade(room.db,room.season,b.owner_tg_id,offer.token,True)
    room.db.commit()
    assert PS.settings(room.db,room.season)['rights'][str(out.player_id)]==b.id
    assert PS.settings(room.db,room.season)['rights'][str(inc.player_id)]==a.id
    assert a.purse_remaining_lakh==b.purse_remaining_lakh==10000
    with pytest.raises(room.A.AuctionError):PS.retention_quote(room.db,room.season,a,out)
    for name in ('Ben Stokes','Jos Buttler'):
        player=lot(room,name)
        price=PS.retention_quote(room.db,room.season,a,player)
        q=perform(room.db,room.season,a.owner_tg_id,dict(action='draft_preseason_preview',operation='retain',team_id=a.id,lot_id=player.id))
        room.db.commit()
        old=a.purse_remaining_lakh
        perform(room.db,room.season,a.owner_tg_id,dict(action='draft_preseason_answer',token=q['confirmation']['token'],accept=True))
        room.db.commit()
        assert a.purse_remaining_lakh==old-price
    with pytest.raises(room.A.AuctionError):PS.retention_quote(room.db,room.season,a,inc)


def test_open_window_blocks_start_and_closed_window_blocks_retain(room):
    a,b=prepare(room)
    with pytest.raises(room.A.AuctionError,match='Close the trade'):
        room.D.start(room.db,room.season)
    room.db.rollback()
    PS.close(room.db,room.season,actor=a.owner_tg_id);room.db.commit()
    with pytest.raises(room.A.AuctionError,match='closed'):
        PS.retention_quote(room.db,room.season,a,lot(room,'Joe Root'))
    room.D.start(room.db,room.season);room.db.commit()
    assert room.season.status==room.A.STATUS_LIVE


def test_collective_purse_guard_rejects_impossible_tight_pool(room):
    prepare(room)
    room.D.configure_rounds(room.db,room.season,3)
    room.D.set_rating_prices(room.db,room.season,'96:100cr\n95:100cr\n80:1cr')
    PS.close(room.db,room.season,actor=room.teams[0].owner_tg_id)
    room.db.commit()
    # Each team can afford three cheap cards individually, but there are
    # only ten cheap cards for fifteen mandatory slots in the entire room.
    with pytest.raises(room.A.AuctionError,match='all teams have only'):
        room.D.start(room.db,room.season)
    room.db.rollback()
    assert room.season.status==room.A.STATUS_SETUP
