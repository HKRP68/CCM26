"""``/atrade`` before a draft: previous-squad swaps from Telegram, start to finish."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_franchise_draft_handlers import (  # noqa: F401
    room, run, update, context, ADMIN, OWNER, COOWNER, OTHER, MANAGER, CHAT)
from handlers import auction_trade as AT, franchise_draft_trade as DT
from services import franchise_draft_preseason as PS

STRANGER = 884555


@pytest.fixture
def trade(room, monkeypatch):  # noqa: F811
    monkeypatch.setattr(AT, 'get_session', room.sessions, raising=False)
    lots = {lot.name: lot for lot in room.A.lots(room.db, room.season.id)}
    mine, theirs = ('Joe Root', 'Ben Stokes'), ('Pat Cummins', 'Jos Buttler')
    rights = {str(lots[n].player_id): (room.one.id if n in mine else room.two.id) for n in mine + theirs}
    PS._write(room.db, room.season, dict(open=True, bands=[list(b) for b in PS.BANDS], rights=rights,
                                         recent_id=1, overall_ids=[1]))
    room.db.commit()
    room.lots = lots

    def press(actor, data):
        room.db.expire_all()
        try:
            packet = room.H.execute_callback(room.db, actor, CHAT, room.season.id, data)
            room.db.commit()
            return packet
        except Exception:
            room.db.rollback()
            raise
    room.press = press
    return room


def buttons(packet):
    return {b.text: b.callback_data for row in packet['markup'].inline_keyboard for b in row}


def send_offer(trade, actor=OWNER, mine='Joe Root', theirs='Pat Cummins'):
    packet = DT.picker(trade.db, trade.season, actor, trade.two)
    choice = next(data for text, data in buttons(packet).items() if mine in text)
    packet = trade.press(actor, choice)
    choice = next(data for text, data in buttons(packet).items() if theirs in text)
    packet = trade.press(actor, choice)
    trade.press(actor, buttons(packet)['✅ Send offer'])
    return PS.pending_offers(trade.db, trade.season)[-1][0].token


def test_atrade_with_a_team_opens_the_picker_with_prices(trade):
    ctx = context(trade.season.id)
    ctx.args = ['Team', 'Two']
    up = update(OWNER, '/atrade Team Two')
    run(AT.atrade_handler(up, ctx))
    (text, kwargs), = up.effective_message.replies
    assert 'Team One' in text and 'Team Two' in text
    labels = [b.text for row in kwargs['reply_markup'].inline_keyboard for b in row]
    assert any('Joe Root' in label and '96' in label and '₹23 Cr' in label for label in labels)


def test_picking_both_players_and_accepting_moves_the_rights(trade):
    token = send_offer(trade)
    with pytest.raises(trade.A.AuctionError):
        trade.press(OWNER, f'fd_t_y_{token}')          # sender
    with pytest.raises(trade.A.AuctionError):
        trade.press(STRANGER, f'fd_t_y_{token}')
    with pytest.raises(trade.A.AuctionError):
        trade.press(MANAGER, f'fd_t_y_{token}')
    packet = trade.press(OTHER, f'fd_t_y_{token}')
    assert 'Trade completed' in packet['text']
    rights = PS.settings(trade.db, trade.season)['rights']
    assert rights[str(trade.lots['Joe Root'].player_id)] == trade.two.id
    assert rights[str(trade.lots['Pat Cummins'].player_id)] == trade.one.id
    with pytest.raises(trade.A.AuctionError, match='already answered'):
        trade.press(OTHER, f'fd_t_y_{token}')


def test_co_owner_can_send_and_other_side_can_decline(trade):
    token = send_offer(trade, COOWNER)
    packet = trade.press(OTHER, f'fd_t_n_{token}')
    assert 'Nothing has moved' in packet['text']
    assert PS.pending_offers(trade.db, trade.season) == []


def test_picker_buttons_belong_to_whoever_opened_them_and_fit_telegram(trade):
    packet = DT.picker(trade.db, trade.season, OWNER, trade.two)
    choice = next(data for text, data in buttons(packet).items() if 'Joe Root' in text)
    with pytest.raises(trade.A.AuctionError, match='whoever opened it'):
        trade.press(OTHER, choice)
    # Telegram allows 64 bytes; ids here are as long as real ones get.
    long = DT._view(9_999_999_999, SimpleNamespace(id=9999), 99999, 'b', 9999999, 9999999, 99)
    assert len(long.encode()) <= 64 and len(f'fd_t_y_{"a" * 24}'.encode()) <= 64
    for bad in ('fd_t_', 'fd_t_v_1', 'fd_t_y_zz', f'fd_t_v_{OWNER}_x_1_a_0_0_0', f'fd_t_s_{OWNER}_{trade.season.id}_1_-1_2'):
        with pytest.raises(trade.A.AuctionError):
            trade.press(OWNER, bad)


def test_a_card_in_two_offers_can_only_move_once(trade):
    first = send_offer(trade)
    second = send_offer(trade, theirs='Jos Buttler')
    with pytest.raises(trade.A.AuctionError, match='already waiting'):
        send_offer(trade)
    trade.press(OTHER, f'fd_t_y_{first}')
    with pytest.raises(trade.A.AuctionError):
        trade.press(OTHER, f'fd_t_y_{second}')
    assert PS.pending_offers(trade.db, trade.season) == []


def test_every_closed_state_says_why(trade):
    def reply(actor=OWNER, handler=AT.atrade_handler, *args):
        ctx = context(trade.season.id)
        ctx.args = list(args)
        up = update(actor, '/atrade')
        run(handler(up, ctx))
        return up.effective_message.replies[-1][0]
    assert 'Only a franchise owner' in reply(STRANGER)
    assert 'your own franchise' in reply(OWNER, AT.atrade_handler, 'Team', 'One')
    assert 'Atlantis' in reply(OWNER, AT.atrade_handler, 'Atlantis')
    assert 'no trade offer waiting' in reply(OWNER, AT.atradecancel_handler)
    PS.close(trade.db, trade.season, actor=ADMIN)
    trade.db.commit()
    assert 'closed for this draft' in reply()
    draft = trade.D.get_draft(trade.db, trade.season)
    draft.settings_json = json.dumps({k: v for k, v in json.loads(draft.settings_json).items() if k != PS.KEY})
    trade.db.commit()
    assert 'Prepare performance-priced draft' in reply()


def drain(trade, **bot):
    from services import franchise_draft_delivery as DD
    sent = []

    async def send(**kwargs):
        sent.append(kwargs)
        return SimpleNamespace(message_id=len(sent))
    bot = SimpleNamespace(id=1, username='DraftTestBot', send_message=AsyncMock(side_effect=send), **bot)
    trade.db.expire_all()
    return DD, bot, sent


def test_the_group_gets_the_offer_with_answer_buttons(trade):
    token = send_offer(trade)
    DD, bot, sent = drain(trade)
    run(DD.drain_events(bot, trade.db, trade.season, limit=50))
    offer = next(row for row in sent if 'offer' in row['text'] and 'Joe Root' in row['text'])
    assert 'Pat Cummins' in offer['text'] and f'tg://user?id={OTHER}' in offer['text']
    assert set(buttons(dict(markup=offer['reply_markup'])).values()) == {f'fd_t_y_{token}', f'fd_t_n_{token}'}
    # Answering is announced too, without the answer buttons.
    trade.press(OTHER, f'fd_t_y_{token}')
    sent.clear()
    trade.db.expire_all()
    run(DD.drain_events(bot, trade.db, trade.season, limit=50))
    done = next(row for row in sent if 'exchanged' in row['text'])
    assert 'fd_t_' not in str(done.get('reply_markup'))


@pytest.mark.parametrize('sees_all,status,notices', [(False, 'member', 1), (False, 'administrator', 0), (True, 'member', 0)])
def test_a_bot_that_cannot_hear_plain_commands_says_so_once(trade, monkeypatch, sees_all, status, notices):
    from models import AuctionEvent
    DD, bot, _sent = drain(trade, can_read_all_group_messages=sees_all,
                           get_chat_member=AsyncMock(return_value=SimpleNamespace(status=status)))
    monkeypatch.setattr(DD, '_hears_group', {})
    for _ in range(2):
        run(DD.warn_if_deaf(bot, trade.db, trade.season))
    DD._hears_group.clear()                 # a restart must not repeat it
    run(DD.warn_if_deaf(bot, trade.db, trade.season))
    assert trade.db.query(AuctionEvent).filter_by(season_id=trade.season.id, kind='fd_not_admin').count() == notices


def test_draft_room_button_in_private_chat_and_group(trade, monkeypatch):
    from services.miniapp_buttons import draft_room_button, draft_room_url
    monkeypatch.setenv('BOT_USERNAME', 'DraftTestBot')
    for bad in ('', 'http://site.example/draft-room', 'https://user:pass@site.example/', 'https://a b/'):
        monkeypatch.setenv('FRANCHISE_MINIAPP_URL', bad)
        assert draft_room_url(3) is None and draft_room_button(3, is_private=True) is None
    monkeypatch.setenv('FRANCHISE_MINIAPP_URL', 'https://site.example/draft-room')
    private, group = (draft_room_button(3, is_private=value) for value in (True, False))
    assert private.web_app.url == 'https://site.example/draft-room?season=3'
    assert group.web_app is None and group.url == 'https://t.me/DraftTestBot?start=draft_3'
    monkeypatch.setenv('FRANCHISE_MINIAPP_URL', 'https://t.me/MainBot/app?startapp=franchisedraft')
    assert draft_room_button(3, is_private=False).url == 'https://t.me/MainBot/app?startapp=franchisedraft'
    up = update(OWNER, '/draftroom', chat=OWNER)
    packet = trade.H.execute(trade.db, OWNER, CHAT, trade.season.id, 'draftroom', '')
    run(trade.H._send(up, packet))
    assert 'Open Draft Room' in str(up.effective_message.replies)
