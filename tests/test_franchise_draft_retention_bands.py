"""Fixed-price retention is scoped to the prior tournament and current owners."""
import pytest
from test_franchise_draft_seasons import competition  # noqa: F401
from test_franchise_draft_handlers import ADMIN, CHAT
from services import franchise_draft_admin as M, franchise_draft_retention as RET


def test_band_parser():
    assert RET.parse_bands('91-96 | 2 | 23cr\n86-90 | 2 | 17cr\n83-85 | 3 | 5cr',15)==[
        dict(low=91,high=96,cap=2,price=2300),
        dict(low=86,high=90,cap=2,price=1700),
        dict(low=83,high=85,cap=3,price=500)]
    for invalid in ('86-90 | 2 | 17cr\n90-96 | 2 | 23cr','85-83 | 1 | 5cr','83-85 | 16 | 5cr'):
        with pytest.raises(RET.A.AuctionError):RET.parse_bands(invalid,15)


def test_owner_retention_source_cap_price_refund_and_window(competition,monkeypatch):
    from models import ChallengePlayer, AuctionLot
    from services import admin_ids, franchise_draft as D, franchise_draft_web as W
    c=competition
    for key in (*admin_ids.ADMIN_ID_ENV_VARS,*admin_ids.OWNER_ID_ENV_VARS):monkeypatch.setenv(key,'')
    monkeypatch.setenv('BOT_ADMIN_IDS',str(ADMIN))
    monkeypatch.setattr(admin_ids,'get_config',lambda:{})
    c.db.add(ChallengePlayer(team_id=c.teams[0].id,name=c.players[2].name,source_player_id=c.players[2].id))
    c.db.commit()
    _,season=c.LS.start_franchise_draft(c.db,c.series,purse_lakh=10000,rounds=2,by_tg_id=ADMIN)
    c.A.bind_chat(c.db,season,CHAT)
    c.A.add_players_to_pool(c.db,season,c.players)
    D.set_rating_prices(c.db,season,'90:10cr',by_tg_id=ADMIN)
    c.db.commit()
    teams=c.A.franchises(c.db,season.id)
    north,south=teams
    def preview(kind,payload,actor):
        row=M.prepare(c.db,season,actor,kind,payload)
        c.db.commit()
        return row.token
    def answer(token,actor,accept=True):
        M.answer(c.db,season,actor,token,accept=accept)
        c.db.commit()
    def apply(kind,payload,actor=ADMIN):
        answer(preview(kind,payload,actor),actor)
    apply('retention_bands',{'tournament_id':c.tour.id,'text':'86-90 | 1 | 17cr'})
    lot=c.db.query(AuctionLot).filter_by(season_id=season.id,player_id=c.players[0].id).one()
    payload={'team_id':north.id,'player':'#'+str(lot.id),'price':'0cr'}
    assert len(RET.room(c.db,season,101)['teams'][0]['players'])==2
    with pytest.raises(c.A.AuctionError):preview('owner_retain',payload,102)
    c.db.rollback()
    with pytest.raises(c.A.AuctionError):preview('owner_retain',dict(payload,player='p'+str(c.players[1].id)),101)
    c.db.rollback()
    response=W.perform(c.db,season,101,dict(action='draft_preview',operation='owner_retain',values=payload))
    token=response['confirmation']['token'];c.db.commit()
    assert north.purse_remaining_lakh==10000
    with pytest.raises(c.A.AuctionError):answer(token,201)
    c.db.rollback()
    W.perform(c.db,season,101,dict(action='draft_answer',token=token,accept=True));c.db.commit()
    c.db.expire_all()
    assert north.purse_remaining_lakh==8300 and north.retained_count==1 and north.draft_picks_total==1
    assert c.A.ledger_total(c.db,north.id)==8300
    with pytest.raises(c.A.AuctionError):answer(token,101)
    c.db.rollback()
    with pytest.raises(c.A.AuctionError,match='limit'):preview('owner_retain',dict(payload,player='p'+str(c.players[2].id)),201)
    c.db.rollback()
    apply('retention_bands',{'mode':'close'})
    with pytest.raises(c.A.AuctionError,match='closed'):preview('owner_unretain',payload,101)
    c.db.rollback()
    apply('retention_bands',{'mode':'open'})
    apply('owner_unretain',payload,201)
    assert north.purse_remaining_lakh==10000 and north.retained_count==0 and north.draft_picks_total==2
    assert c.A.ledger_total(c.db,north.id)==10000
    assert c.db.query(ChallengePlayer).count()==3
