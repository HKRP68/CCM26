"""Trades of signed players in a franchise draft work like ``/atrade``."""
from types import SimpleNamespace

import pytest
from test_franchise_website import site, ADMIN, OWNER, OTHER  # noqa: F401
from test_draft_room import launch
from services import (auction_service as A, auction_trade_service as T, franchise_draft as D, franchise_draft_admin as M)

ROUNDS, THIRD, DRAFT_ADMIN = 6, 981666, 981667


def build(db, minimum):
    from models import Player
    season = A.create_season(db, 'Trading draft', opening_purse_lakh=5000)
    D.enable(db, season, rounds=ROUNDS, min_squad_size=minimum)
    A.bind_chat(db, season, -100982000)
    teams = [A.create_franchise(db, season, name, owner_tg_id=owner)
             for name, owner in (('Kochi', OWNER), ('Prayagraj', OTHER), ('Pune', THIRD))]
    roles = ('Batsman', 'Bowler', 'All-rounder', 'Wicket Keeper')
    players = [Player(name=f'Player {i:02d}', rating=80 + i % 3, category=roles[i % 4], country='India', version='Base', is_active=True,
                      bat_hand='Right', bowl_hand='Right', bowl_style='Medium Pacer', bat_rating=80, bowl_rating=60) for i in range(30)]
    db.add_all(players)
    db.flush()
    A.add_players_to_pool(db, season, players)
    D.set_rating_prices(db, season, '80:1cr\n81:2cr\n82:3cr')
    D.set_order(db, season, [t.id for t in teams])
    D.add_draft_admin(db, DRAFT_ADMIN, by_tg_id=ADMIN)
    D.start(db, season)
    db.commit()
    return db, season, teams


@pytest.fixture
def draft(site):  # noqa: F811
    return build(site.db, 4)


@pytest.fixture
def tight(site):  # noqa: F811
    return build(site.db, ROUNDS)


def pick(db, season, times=1):
    for _ in range(times):
        owner = D.turn(db, season).owner_tg_id
        D.confirm_pick(db, season, D.preview_pick(db, season, owner, '#%d' % D._available(db, season)[0].id).token, owner)
        db.commit()


def deal(db, season, a, b, give, get, cash=0):
    trade = T.open_trade(db, season, a, b, by_tg_id=a.owner_tg_id)
    for lot in give + get:
        T.toggle_lot(db, trade, lot.id)
    T.set_cash(db, trade, cash)
    T.send_offer(db, trade, by_tg_id=a.owner_tg_id)
    return trade


def done(db, season, *args, **kwargs):
    trade = deal(db, season, *args, **kwargs)
    T.accept(db, trade, by_tg_id=trade.team_b.owner_tg_id)
    assert trade.status == T.STATUS_PENDING
    T.approve(db, trade, by_tg_id=DRAFT_ADMIN)
    db.commit()
    return trade


def healthy(db, season, teams):
    """Purses, squads and turns agree, whatever has been traded."""
    draft = D.get_draft(db, season)
    for team in teams:
        db.refresh(team)
        assert A.ledger_total(db, team.id) == team.purse_remaining_lakh >= 0
        assert len(A.squad(db, team.id)) == team.squad_size <= ROUNDS
        turns = (sum(t is team for _i, t in D.coming_turns(db, season))
                 + sum(q['franchise_id'] == team.id for q in D.skipped_turns(db, season)))
        if season.status in ('live', 'paused') and D.is_drafting(db, season, team):
            assert turns >= draft.rounds - team.squad_size


def test_two_for_one_with_cash_moves_players_prices_and_turns(draft):
    db, season, teams = draft
    one, two, _three = teams
    pick(db, season, 9)
    give, get = A.squad(db, one.id)[:2], A.squad(db, two.id)[:1]
    before = one.purse_remaining_lakh, two.purse_remaining_lakh
    quote = D.preview_pick(db, season, D.turn(db, season).owner_tg_id, '#%d' % D._available(db, season)[0].id)
    trade = done(db, season, one, two, give, get, cash=50)
    healthy(db, season, teams)
    gain = sum(l.sold_price_lakh for l in give) - get[0].sold_price_lakh - 50
    assert (one.purse_remaining_lakh, two.purse_remaining_lakh) == (before[0] + gain, before[1] - gain)
    assert (one.squad_size, two.squad_size) == (2, 4) and trade.phase == T.PHASE_MID_AUCTION
    with pytest.raises(A.AuctionError, match='stale'):     # the purse behind that quote has changed
        D.confirm_pick(db, season, quote.token, D.turn(db, season).owner_tg_id)
    while season.status == A.STATUS_LIVE:
        pick(db, season)
    assert [t.squad_size for t in teams] == [ROUNDS] * 3
    M.validate_final(db, season)
    assert one.draft_picks_total == one.draft_picks_used


def test_offers_can_be_rejected_countered_withdrawn_and_vetoed(draft):
    db, season, (one, two, _three) = draft
    pick(db, season, 6)
    a, b = A.squad(db, one.id), A.squad(db, two.id)
    assert T.reject(db, deal(db, season, one, two, a[:1], b[:1]), by_tg_id=OTHER).status == T.STATUS_REJECTED
    counter = T.counter(db, deal(db, season, one, two, a[:1], b[:1], cash=100), by_tg_id=OTHER)
    assert (counter.team_a_id, counter.cash_lakh, T.selection(counter, 'a')) == (two.id, -100, [b[0].id])
    T.cancel(db, counter)
    trade = deal(db, season, one, two, a[:1], [], cash=0)      # a player for his price alone
    T.accept(db, trade, by_tg_id=OTHER)
    with pytest.raises(A.AuctionError, match='Draft Admins'):
        T.approve(db, trade, by_tg_id=OWNER)
    T.veto(db, trade, by_tg_id=DRAFT_ADMIN, reason='No')
    assert a[0].sold_to_id == one.id and 'a Draft Admin vetoed it' in T.render_done(db, season, trade)


def test_a_place_opened_after_the_last_round_still_gets_a_turn(draft):
    db, season, teams = draft
    one, two, three = teams
    pick(db, season, 16)                               # Pune open the last round, so they are full
    assert three.squad_size == ROUNDS and D.turn(db, season) is one
    done(db, season, three, two, A.squad(db, three.id)[:1], [])
    healthy(db, season, teams)
    assert two.squad_size == ROUNDS and D.turn(db, season) is one
    pick(db, season)
    assert D.turn(db, season) is three and season.status == A.STATUS_LIVE
    pick(db, season)
    assert [t.squad_size for t in teams] == [ROUNDS] * 3 and season.status == A.STATUS_COMPLETED


def test_a_trade_that_fills_the_team_on_the_clock_passes_the_turn(draft):
    from models import AuctionEvent
    db, season, teams = draft
    one, _two, three = teams
    pick(db, season, 15)
    assert D.turn(db, season) is three and three.squad_size == 5
    done(db, season, one, three, A.squad(db, one.id)[:1], [])
    healthy(db, season, teams)
    assert three.squad_size == ROUNDS and D.turn(db, season) is one
    assert db.query(AuctionEvent).filter_by(kind='fd_trade_turn').count() == 1
    while season.status == A.STATUS_LIVE:
        pick(db, season)
    assert [t.squad_size for t in teams] == [ROUNDS] * 3


def test_a_trade_may_not_leave_a_squad_that_cannot_be_finished(draft):
    db, season, (one, two, _three) = draft
    pick(db, season, 15)
    two.purse_remaining_lakh = one.purse_remaining_lakh = 150
    db.flush()
    held = {t.id: [l.id for l in A.squad(db, t.id)] for t in (one, two)}
    cheap = next(l for l in A.squad(db, one.id) if l.sold_price_lakh == 100)
    with pytest.raises(A.AuctionError):
        deal(db, season, one, two, [cheap], [], cash=400)
    db.rollback()
    for team in (one, two):
        assert [l.id for l in A.squad(db, team.id)] == held[team.id] and team.squad_size == 5


def test_exact_squads_can_still_trade_unevenly_while_picks_remain(tight):
    db, season, teams = tight
    pick(db, season, 9)
    done(db, season, teams[0], teams[1], A.squad(db, teams[0].id)[:2], A.squad(db, teams[1].id)[:1])
    while season.status == A.STATUS_LIVE:
        pick(db, season)
    healthy(db, season, teams)
    assert [t.squad_size for t in teams] == [ROUNDS] * 3
    # Finished squads of exactly six swap like for like, or not at all.
    a, b = A.squad(db, teams[0].id), A.squad(db, teams[2].id)
    with pytest.raises(A.AuctionError):
        deal(db, season, teams[0], teams[2], a[-1:], [])
    db.rollback()
    trade = done(db, season, teams[0], teams[2], a[-1:], b[-1:], cash=10)
    assert trade.phase == T.PHASE_POST and 'Post-draft' in T.render_done(db, season, trade)
    healthy(db, season, teams)
    M.validate_final(db, season)


def test_undoing_a_trade_and_undoing_picks_around_it(draft):
    db, season, teams = draft
    from models import AuctionLot, FranchiseDraftPick
    one, two, three = teams

    def last_signed():
        return db.get(AuctionLot, db.query(FranchiseDraftPick).order_by(FranchiseDraftPick.overall_no.desc()).first().lot_id)
    pick(db, season, 14)
    last = last_signed()
    trade = done(db, season, three, one, [last], [])
    healthy(db, season, teams)
    D.pause(db, season)
    db.commit()
    with pytest.raises(A.AuctionError, match=f'/atradeundo {trade.id}'):
        D.undo_last(db, season)
    db.rollback()
    T.reverse(db, trade, by_tg_id=DRAFT_ADMIN)
    db.commit()
    healthy(db, season, teams)
    assert last.sold_to_id == three.id and (one.squad_size, three.squad_size) == (4, 5)
    assert D.undo_last(db, season) is last
    healthy(db, season, teams)
    # A turn state saved before a trade is restored with the places it moved.
    D.start(db, season, resume_only=True)
    pick(db, season, 4)
    assert D.turn(db, season) is two and one.squad_size == three.squad_size == ROUNDS
    done(db, season, one, two, [l for l in A.squad(db, one.id) if l is not last_signed()][:1], [])
    assert D.turn(db, season) is one
    D.pause(db, season)
    D.undo_last(db, season)
    healthy(db, season, teams)
    assert one.squad_size == 4 and D.turn(db, season) is one
    D.start(db, season, resume_only=True)
    while season.status == A.STATUS_LIVE:
        pick(db, season)
    assert [t.squad_size for t in teams] == [ROUNDS] * 3


def test_an_undo_that_would_overfill_a_squad_is_refused(draft):
    db, season, teams = draft
    one, two, _three = teams
    pick(db, season, 12)
    trade = done(db, season, one, two, A.squad(db, one.id)[:1], [])
    while one.squad_size < ROUNDS:
        pick(db, season)
    with pytest.raises(A.AuctionError):
        T.reverse(db, trade, by_tg_id=DRAFT_ADMIN)
    db.rollback()
    healthy(db, season, teams)


def test_two_versions_of_one_player_never_share_a_squad(draft):
    db, season, (one, two, _three) = draft
    pick(db, season, 6)
    a, b = A.squad(db, one.id), A.squad(db, two.id)
    b[0].name = a[1].name
    db.flush()
    with pytest.raises(A.AuctionError, match='one version'):
        deal(db, season, one, two, a[:1], b[:1])


def test_nobody_trades_signed_players_before_the_first_turn(site):  # noqa: F811
    db = site.db
    season = A.create_season(db, 'Not yet', opening_purse_lakh=5000)
    D.enable(db, season, rounds=3)
    one = A.create_franchise(db, season, 'One', owner_tg_id=OWNER)
    two = A.create_franchise(db, season, 'Two', owner_tg_id=OTHER)
    with pytest.raises(A.AuctionError, match='has not started'):
        T.open_trade(db, season, one, two)
    with pytest.raises(A.AuctionError, match='has not started'):
        T.admin_trade(db, season, one, two, [], [], 10, by_web=True)


# ── The Draft Room ───────────────────────────────────────────────────

@pytest.fixture
def page(draft, site, monkeypatch):  # noqa: F811
    from test_franchise_website import TOKEN
    monkeypatch.setenv('BOT_TOKEN', TOKEN)
    db, season, teams = draft
    pick(db, season, 6)

    def post(user=OWNER, path='', **body):
        response = site.client.post('/api/draft-room' + path, json={'season_id': season.id, **body}, headers={'Authorization': 'tma ' + launch(user)})
        db.expire_all()
        return response.status_code, response.get_json()
    return SimpleNamespace(db=db, season=season, teams=teams, post=post, act=lambda user, **body: post(user, '/action', **body),
                           trades=lambda user: post(user)[1]['trades'])


def test_the_page_offers_counters_accepts_and_approves(page):
    db, (one, two, _three) = page.db, page.teams
    a, b = A.squad(db, one.id), A.squad(db, two.id)
    version = page.post(OWNER)[1]['version']
    status, data = page.act(OWNER, action='trade_offer', other_id=two.id, give=[l.id for l in a], get=[b[0].id], cash_lakh=-25, note='Deal?')
    assert status == 200, data
    assert page.post(OWNER)[1]['version'] != version
    mine, = page.trades(OWNER)['offers']
    theirs, = page.trades(OTHER)['offers']
    assert mine['can_cancel'] and not mine['can_answer'] and theirs['can_answer'] and theirs['cash'] == -25
    assert page.trades(THIRD)['offers'] == []
    assert page.act(OWNER, action='trade_answer', trade_id=mine['id'], version=mine['version'], answer='accept')[0] == 403
    status, data = page.act(OTHER, action='trade_offer', trade_id=theirs['id'], version=theirs['version'],
                            give=[b[0].id], get=[a[0].id], cash_lakh=40)
    assert status == 200, data
    offer, = page.trades(OWNER)['offers']
    assert offer['counter'] == mine['id'] and offer['a'] == two.id and offer['cash'] == 40
    status, data = page.act(OWNER, action='trade_answer', trade_id=offer['id'], version=offer['version'], answer='accept')
    assert status == 200 and 'Draft Admin' in data['message']
    waiting, = page.trades(DRAFT_ADMIN)['offers']
    assert waiting['can_approve'] and a[0].sold_to_id == one.id
    assert page.act(OWNER, action='trade_decide', trade_id=waiting['id'], version=waiting['version'], answer='approve')[0] == 403
    assert page.act(DRAFT_ADMIN, action='trade_decide', trade_id=waiting['id'], version=waiting['version'], answer='approve')[0] == 200
    db.expire_all()
    assert a[0].sold_to_id == two.id and b[0].sold_to_id == one.id
    row, = page.trades(THIRD)['log']
    assert row['give'] == [b[0].name] and not row['can_undo']
    row, = page.trades(DRAFT_ADMIN)['log']
    assert page.act(DRAFT_ADMIN, action='trade_decide', trade_id=row['id'], version=row['version'], answer='undo')[0] == 200
    db.expire_all()
    assert a[0].sold_to_id == one.id


def test_the_page_rejects_and_the_group_is_told_with_buttons(page):
    import asyncio
    from services import franchise_draft_delivery as DD
    db, season, (one, two, _three) = page.db, page.season, page.teams
    sent = []

    async def send(**kwargs):
        sent.append(kwargs)
        return SimpleNamespace(message_id=len(sent))
    bot = SimpleNamespace(id=1, username='DraftTestBot', send_message=send)
    asyncio.run(DD.drain_events(bot, db, season, limit=99))
    page.act(OWNER, action='trade_offer', other_id=two.id, give=[A.squad(db, one.id)[0].id], get=[], cash_lakh=0)
    sent.clear()
    asyncio.run(DD.drain_events(bot, db, season, limit=99))
    offer, = page.trades(OTHER)['offers']
    labels = [b.callback_data for row in sent[-1]['reply_markup'].inline_keyboard for b in row]
    assert f'au_tr_y_{offer["id"]}' in labels and f'au_tr_n_{offer["id"]}' in labels and f'tg://user?id={OTHER}' in sent[-1]['text']
    old = dict(offer, version='2001-01-01T00:00:00Z')
    assert page.act(OTHER, action='trade_answer', trade_id=old['id'], version=old['version'], answer='reject')[0] == 400
    assert page.act(OTHER, action='trade_answer', trade_id=offer['id'], version=offer['version'], answer='reject')[0] == 200
    asyncio.run(DD.drain_events(bot, db, season, limit=99))
    assert 'rejected trade' in sent[-1]['text'] and page.trades(OTHER)['offers'] == []


def test_the_trade_block_belongs_to_the_owner(page):
    db, (one, two, _three) = page.db, page.teams
    lot = A.squad(db, one.id)[0]
    assert page.act(OTHER, action='trade_block', lot_id=lot.id, on=True)[0] == 403
    assert page.act(OWNER, action='trade_block', lot_id=lot.id, on=True, note='Want a keeper')[0] == 200
    assert page.trades(OTHER)['block'] == [dict(lot=lot.id, note='Want a keeper')]
    assert page.act(OWNER, action='trade_block', lot_id=lot.id, on=False)[0] == 200
    assert page.trades(OTHER)['block'] == []


def test_a_closed_window_says_so_and_refuses(page):
    db, season, (one, two, _three) = page.db, page.season, page.teams
    T.set_window(db, season, False, by_tg_id=DRAFT_ADMIN)
    db.commit()
    shown = page.trades(OWNER)
    assert not shown['open'] and 'closed' in shown['closed']
    assert page.act(OWNER, action='trade_offer', other_id=two.id, give=[A.squad(db, one.id)[0].id], get=[])[0] == 400


def test_an_owner_builds_and_the_other_side_rejects_on_a_phone(page, site):  # noqa: F811
    import json
    import shutil
    import threading
    from pathlib import Path
    from werkzeug.serving import make_server
    playwright = pytest.importorskip('playwright.sync_api')
    executable = next((path for path in ('/opt/pw-browsers/chromium', shutil.which('chromium'), shutil.which('google-chrome'))
                       if path and Path(path).exists()), None)
    if not executable:
        pytest.skip('Chromium is required for this browser test')
    server = make_server('127.0.0.1', 0, site.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    errors, one = [], page.teams[0]
    try:
        with playwright.sync_playwright() as engine:
            browser = engine.chromium.launch(executable_path=executable, headless=True, args=['--no-sandbox'])

            def visit(user):
                view = browser.new_page(viewport={'width': 320, 'height': 700})
                sdk = ('window.Telegram={WebApp:{initData:%s,initDataUnsafe:{start_param:"draft_%d"},ready(){},expand(){}}}'
                       % (json.dumps(launch(user)), page.season.id))
                view.on('pageerror', lambda error: errors.append(str(error)))
                view.route('**/telegram-web-app.js', lambda route: route.fulfill(content_type='text/javascript', body=sdk))
                view.goto(f'http://127.0.0.1:{server.server_port}/draft-room')
                view.locator('[data-tab=trade]').click()
                return view
            mine = visit(OWNER)
            mine.get_by_label('Trade with').select_option(label='Prayagraj')
            mine.locator('[data-side=give]').click()
            for row in mine.locator('#sheet .row').all():
                row.click()
            mine.get_by_role('button', name='Done, 2 chosen').click()
            mine.get_by_role('button', name='They pay').click()
            mine.get_by_label('Cash in Cr').fill('1.5')
            paid = sum(lot.sold_price_lakh for lot in A.squad(page.db, one.id)) + 150
            assert f'+₹{paid / 100:g} Cr' in mine.locator('#t-sum').inner_text()
            assert mine.evaluate('document.documentElement.scrollWidth') <= 320
            mine.get_by_role('button', name='Send offer').click()
            mine.get_by_role('button', name='Withdraw offer').wait_for()
            theirs = visit(OTHER)
            theirs.get_by_role('button', name='Counter').click()
            assert theirs.get_by_label('Cash in Cr').input_value() == '1.5'
            theirs.get_by_role('button', name='Reject').click()
            theirs.get_by_role('button', name='Reject offer').click()
            theirs.get_by_text('Offer rejected.').wait_for()
            browser.close()
    finally:
        server.shutdown()
    assert errors == [] and page.trades(OTHER)['offers'] == []
