"""``/atrade`` once a franchise draft has started: the full trade, from Telegram."""
from types import SimpleNamespace

import pytest
from test_franchise_draft_handlers import (  # noqa: F401
    room, run, update, context, live, ADMIN, OWNER, COOWNER, OTHER, MANAGER, CHAT)
from handlers import auction_trade as AT, franchise_draft_trade as DT
from services import auction_trade_service as T

DRAFT_ADMIN, STRANGER = 884777, 884555


@pytest.fixture
def chat(room, monkeypatch):  # noqa: F811
    monkeypatch.setattr(AT, 'get_session', room.sessions, raising=False)
    monkeypatch.setattr('handlers.auction.get_session', room.sessions, raising=False)
    room.D.add_draft_admin(room.db, DRAFT_ADMIN, by_tg_id=ADMIN)
    live(room)
    for owner in (OWNER, OTHER):
        lot = room.D._available(room.db, room.season)[0]
        room.D.confirm_pick(room.db, room.season, room.D.preview_pick(room.db, room.season, owner, f'#{lot.id}').token, owner)
    room.db.commit()
    room.sent = []

    async def send(chat_id, text, **kwargs):
        room.sent.append((chat_id, text, kwargs))
        return SimpleNamespace(message_id=len(room.sent))

    def say(actor, handler, *args):
        ctx, up = context(room.season.id), update(actor, '/atrade')
        ctx.args, ctx.bot.send_message = list(args), send
        run(handler(up, ctx))
        room.db.expire_all()
        return up.effective_message.replies[-1]

    def press(actor, data):
        ctx, up = context(room.season.id), update(actor, callback=data)
        ctx.bot.send_message = send
        up.callback_query.message.chat = SimpleNamespace(id=CHAT)
        run(AT.trade_callback(up, ctx))
        room.db.expire_all()
        return up.callback_query.answers[-1][0], (up.effective_message.replies or [(None, {})])[-1]
    room.say, room.press = say, press
    room.held = lambda team: [lot.name for lot in room.A.squad(room.db, team.id)]
    return room


def keys(markup):
    return {b.text: b.callback_data for row in markup.inline_keyboard for b in row}


def offer(chat, cash='1'):
    text, kwargs = chat.say(OWNER, AT.atrade_handler, 'Team', 'Two')
    assert 'TRADE BUILDER' in text and 'Mid-draft' in text
    trade = T.live_trade_for(chat.db, chat.season, chat.one.id)
    chat.press(OWNER, next(d for t, d in keys(kwargs['reply_markup']).items() if chat.held(chat.one)[0][:8] in t))
    _toast, (_text, kwargs) = chat.press(COOWNER, f'au_tr_v_{trade.id}_b_0')
    chat.press(COOWNER, next(d for t, d in keys(kwargs['reply_markup']).items() if chat.held(chat.two)[0][:8] in t))
    text, _ = chat.say(OWNER, AT.atradecash_handler, cash)
    assert 'cash to Team Two' in text
    toast, _ = chat.press(OWNER, f'au_tr_s_{trade.id}')
    assert toast == 'Offer sent'
    return trade


def test_owners_trade_with_cash_and_a_draft_admin_approves(chat):
    mine, theirs = chat.held(chat.one), chat.held(chat.two)
    trade = offer(chat)
    where, text, kwargs = chat.sent[-1]
    assert where == CHAT and f'tg://user?id={OTHER}' in text and '✅ Accept' in keys(kwargs['reply_markup'])
    for who in (OWNER, STRANGER, MANAGER):
        assert 'Only Team Two' in chat.press(who, f'au_tr_y_{trade.id}')[0]
    toast, (text, kwargs) = chat.press(OTHER, f'au_tr_y_{trade.id}')
    assert 'Draft Admin' in toast and 'Draft Admin' in text and 'bot admin' not in text
    assert 'Draft Admin' in chat.press(OWNER, f'au_tr_ap_{trade.id}')[0] and chat.held(chat.one) == mine
    assert chat.press(DRAFT_ADMIN, f'au_tr_ap_{trade.id}')[0] == 'Approved'
    assert (chat.held(chat.one), chat.held(chat.two)) == (theirs, mine)
    chat.db.refresh(chat.one)
    assert chat.one.purse_remaining_lakh == 10000 - 2300 - 100
    assert 'Mid-draft' in chat.say(STRANGER, AT.atrades_handler)[0]
    assert 'undone' in chat.say(DRAFT_ADMIN, AT.atradeundo_handler, str(trade.id))[0]
    assert (chat.held(chat.one), chat.held(chat.two)) == (mine, theirs)


def test_the_other_side_rejects_or_counters(chat):
    trade = offer(chat)
    assert chat.press(OTHER, f'au_tr_n_{trade.id}')[0] == 'Rejected' and 'rejected trade' in chat.sent[-1][1]
    trade = offer(chat)
    toast, (text, _) = chat.press(OTHER, f'au_tr_k_{trade.id}')
    assert 'counter' in toast and 'counter-offer' in text
    assert 'called off' in chat.say(OTHER, AT.atradecancel_handler)[0]


def test_draft_admins_set_the_rules_and_others_do_not(chat):
    assert 'Mid-draft trades: ❌' in chat.say(DRAFT_ADMIN, AT.atraderules_handler, 'mid', 'off')[0]
    assert 'switched off' in chat.say(OWNER, AT.atrade_handler, 'Team', 'Two')[0]
    assert 'Mid-draft trades' not in chat.say(OWNER, AT.atraderules_handler, 'mid', 'on')[0]
    assert 'Only a franchise owner' in chat.say(STRANGER, AT.atrade_handler, 'Team', 'Two')[0]
    assert '/atrade' in chat.say(OWNER, AT.atrade_handler)[0]


def test_the_guide_reads_as_a_draft(chat):
    guide = '\n'.join(T.render_help(chat.db, chat.season))
    assert 'Before the draft' in guide and 'Draft Admin' in guide
    for word in ('bot admin', 'Mid-auction', 'mid-auction', 'on the block?'):
        assert word not in guide, word


def test_old_previous_squad_buttons_point_to_the_full_trade(chat):
    assert not DT.handles(chat.db, chat.season) and '/atrade' in DT.closed_reason(chat.db, chat.season)
