"""The Draft Room Mini App: who gets in, what they see and what they can do."""
import hashlib
import hmac
import json
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from test_franchise_website import site, login, TOKEN, ADMIN, OWNER, OTHER  # noqa: F401
from services import franchise_draft_preseason as PS

FRANCHISE_TOKEN = '987654321:' + 'B' * 35
STRANGER = 981555


def launch(user_id=OWNER, token=TOKEN):
    data = {'user': json.dumps({'id': user_id, 'first_name': 'Owner'}), 'auth_date': str(int(time.time()))}
    secret = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    check = '\n'.join(f'{key}={data[key]}' for key in sorted(data))
    data['hash'] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


@pytest.fixture
def room(site, monkeypatch):  # noqa: F811
    from models import Player
    from services import auction_service as A, franchise_draft as D
    monkeypatch.setenv('BOT_TOKEN', TOKEN)
    monkeypatch.setenv('FRANCHISE_BOT_TOKEN', FRANCHISE_TOKEN)
    db = site.db
    season = A.create_season(db, 'Season 7 draft', opening_purse_lakh=10000)
    D.enable(db, season, rounds=3)
    A.bind_chat(db, season, -100982000)
    one = A.create_franchise(db, season, 'Kochi Tuskers', owner_tg_id=OWNER)
    two = A.create_franchise(db, season, 'Prayagraj Archers', owner_tg_id=OTHER)
    specs = [('Asha Root', 90, 'Batsman'), ('Ben Archer', 85, 'Bowler'), ('Cara Buttler', 80, 'Wicket Keeper'),
             ('Dev Curran', 88, 'All-rounder'), ('Eli Wood', 84, 'Bowler'), ('Fay Ali', 82, 'All-rounder'),
             ('Gus <b>Roy</b>', 81, 'Batsman'), ('Hal Jacks', 79, 'Batsman')]
    players = [Player(name=name, rating=rating, category=role, country='England', version='Base', is_active=True,
                      bat_hand='Right', bowl_hand='Right', bowl_style='Medium Pacer', bat_rating=rating, bowl_rating=60)
               for name, rating, role in specs]
    db.add_all(players)
    db.flush()
    A.add_players_to_pool(db, season, players)
    D.set_rating_prices(db, season, '\n'.join(f'{r}:{r - 70}cr' for r in range(75, 97)))
    rights = {str(p.id): (one.id if index < 3 else two.id) for index, p in enumerate(players[:6])}
    PS._write(db, season, dict(open=True, bands=[list(b) for b in PS.BANDS], rights=rights, recent_id=1, overall_ids=[1]))
    db.commit()
    lots = {lot.name: lot for lot in A.lots(db, season.id)}

    def post(user=OWNER, path='', signer=TOKEN, **body):
        response = site.client.post('/api/draft-room' + path, json={'season_id': season.id, **body},
                                    headers={'Authorization': 'tma ' + launch(user, signer)})
        db.expire_all()
        return response.status_code, response.get_json()

    return SimpleNamespace(site=site, db=db, A=A, D=D, season=season, one=one, two=two, lots=lots, post=post,
                           act=lambda user=OWNER, **body: post(user, '/action', **body))


def test_launches_signed_by_either_bot_open_the_room_and_nothing_else_does(room):
    for token in (TOKEN, FRANCHISE_TOKEN):
        status, data = room.post(signer=token)
        assert status == 200 and data['season']['id'] == room.season.id
    assert room.post(signer='111111111:' + 'C' * 35)[0] == 401
    client = room.site.app.test_client()
    for headers in ({}, {'Authorization': 'tma '}, {'Authorization': 'tma DEV_981001'}, {'X-User-Id': str(OWNER)}):
        response = client.post('/api/draft-room', json={'season_id': room.season.id, 'user_id': OWNER}, headers=headers)
        assert response.status_code == 401, headers


def test_a_missing_franchise_token_never_accepts_a_launch(room, monkeypatch):
    monkeypatch.setenv('FRANCHISE_BOT_TOKEN', '')
    assert room.post(signer=FRANCHISE_TOKEN)[0] == 401
    assert room.post(signer='')[0] == 401


def test_website_session_needs_its_csrf_token(room):
    token = login(room.site)
    body = {'season_id': room.season.id}
    assert room.site.client.post('/api/draft-room', json=body).status_code == 401
    good = room.site.client.post('/api/draft-room', json=body, headers={'X-CSRF-Token': token})
    assert good.status_code == 200 and good.headers['Cache-Control'] == 'no-store'
    # A bad launch must not fall back to the signed-in browser.
    bad = room.site.client.post('/api/draft-room', json=body, headers={'X-CSRF-Token': token, 'Authorization': 'tma forged=1'})
    assert bad.status_code == 401


def test_strangers_cannot_read_a_draft_and_bad_input_is_refused(room):
    status, data = room.post(STRANGER)
    assert status == 403 and 'players' not in data
    status, data = room.post(STRANGER, season_id=None)
    assert status == 200 and data['season'] is None and data['seasons'] == []
    # An ordinary auction is not a draft.
    assert room.post(season_id=room.site.season.id)[0] == 403
    for value in ('abc', -1, [1], {'a': 1}):
        assert room.post(season_id=value)[0] in (400, 403), value
    raw = room.site.client.post('/api/draft-room', data='[]', content_type='application/json')
    assert raw.status_code == 400


def test_snapshot_has_pool_prices_both_squads_and_previous_holders(room):
    _status, data = room.post()
    teams = {team['name']: team for team in data['teams']}
    assert teams['Kochi Tuskers']['mine'] and not teams['Prayagraj Archers']['mine']
    assert teams['Prayagraj Archers']['purse'] == 10000
    # The Season 7 crest is used when a team has no logo of its own.
    assert (Path(room.site.app.static_folder) / teams['Prayagraj Archers']['logo'].removeprefix('/static/')).is_file()
    players = {player['name']: player for player in data['players']}
    root, archer, roy = players['Asha Root'], players['Ben Archer'], players['Gus <b>Roy</b>']
    assert (root['price'], root['prev'], root['keep'], root['status']) == (2000, room.one.id, 2000, 'pool')
    assert archer['keep'] == 0            # 85 or lower is free to keep
    assert roy['prev'] is None and 'keep' not in roy
    assert data['preseason']['open'] and data['clock_team']
    assert not {'rating_prices', 'chat_id'} & set(data['state'])


def test_unchanged_draft_sends_no_pool_and_a_change_sends_it_again(room):
    first = room.post()[1]
    again = room.post(version=first['version'])[1]
    assert again['unchanged'] is True and 'players' not in again
    PS.offer(room.db, room.season, OWNER, room.one.id, room.two.id, room.lots['Asha Root'].id, room.lots['Dev Curran'].id)
    room.db.commit()
    assert 'players' in room.post(version=first['version'])[1]


def test_shortlist_is_private_to_the_franchise(room):
    lot = room.lots['Asha Root']
    assert room.act(action='star', lot_id=lot.id, on=True)[0] == 200
    assert room.act(action='star', lot_id=lot.id, on=True)[0] == 200
    assert room.post()[1]['starred'] == [lot.player_id]
    assert room.post(OTHER)[1]['starred'] == []
    assert room.act(action='star', lot_id=lot.id, on=False)[0] == 200
    assert room.post()[1]['starred'] == []
    assert room.act(ADMIN, action='star', lot_id=lot.id, on=True)[0] == 400
    from models import AuctionLot
    elsewhere = room.db.query(AuctionLot).filter_by(season_id=room.site.season.id).first()
    assert room.act(action='star', lot_id=elsewhere.id, on=True)[0] == 400


def test_trade_offer_answer_and_retain_through_the_room(room):
    out, inc = room.lots['Asha Root'], room.lots['Dev Curran']
    offer = dict(action='draft_preseason_offer', team_id=room.one.id, other_id=room.two.id, out_id=out.id, in_id=inc.id)
    assert room.act(OTHER, **offer)[0] == 400          # not their player
    assert room.act(**offer)[0] == 200
    mine, theirs = room.post()[1]['preseason']['offers'], room.post(OTHER)[1]['preseason']['offers']
    assert not mine[0]['can_accept'] and mine[0]['can_cancel'] and theirs[0]['can_accept']
    answer = dict(action='draft_preseason_trade_answer', token=theirs[0]['token'], accept=True)
    assert room.act(**answer)[0] == 400                # the sender cannot accept
    assert room.act(OTHER, **answer)[0] == 200
    players = {p['name']: p for p in room.post()[1]['players']}
    assert players['Dev Curran']['prev'] == room.one.id and players['Asha Root']['prev'] == room.two.id
    status, data = room.act(action='draft_preseason_preview', operation='retain', team_id=room.one.id, lot_id=inc.id)
    assert status == 200 and room.one.squad_size == 0
    status, _ = room.act(action='draft_preseason_answer', token=data['confirmation']['token'], accept=True)
    assert status == 200 and room.one.squad_size == 1 and room.one.purse_remaining_lakh == 10000 - 1800


def test_pick_only_on_your_turn_and_admin_actions_are_not_served(room):
    PS.close(room.db, room.season, actor=ADMIN)
    room.D.start(room.db, room.season)
    room.db.commit()
    data = room.post()[1]
    turn, waiting = (OWNER, OTHER) if data['clock_team'] == room.one.id else (OTHER, OWNER)
    pick = dict(action='draft_pick', player=f"#{room.lots['Hal Jacks'].id}")
    assert room.post(turn)[1]['state']['can_pick'] and not room.post(waiting)[1]['state']['can_pick']
    assert room.act(waiting, **pick)[0] == 400
    status, data = room.act(turn, **pick)
    assert status == 200 and data['confirmation']['type'] == 'pick'
    assert room.act(turn, action='draft_pick_answer', token=data['confirmation']['token'], accept=True)[0] == 200
    after = room.post(turn)[1]
    assert after['picks'][0]['lot'] == room.lots['Hal Jacks'].id
    for action in ('draft_pause', 'draft_preview', 'admin_pause', 'draft_autofill', '', None):
        assert room.act(ADMIN, action=action)[0] == 400, action


def test_maintenance_blocks_the_room_except_for_the_bypass_list(room):
    room.site.cfg['is_maintenance'] = True
    assert room.post()[0] == 503
    room.site.cfg['maintenance_bypass_ids'] = str(OWNER)
    assert room.post()[0] == 200


def test_page_may_be_framed_by_telegram_only(room):
    response = room.site.client.get('/draft-room')
    assert response.status_code == 200 and 'X-Frame-Options' not in response.headers
    assert 'frame-ancestors' in response.headers['Content-Security-Policy']
    assert room.site.client.get('/franchise').headers['X-Frame-Options'] == 'SAMEORIGIN'
    assert room.site.client.get('/draft-room/face/999999').status_code == 404


def test_the_main_site_serves_the_same_room():
    import admin
    rules = {rule.rule for rule in admin.app.url_map.iter_rules()}
    assert {'/draft-room', '/api/draft-room', '/api/draft-room/action', '/draft-room/face/<int:player_id>'} <= rules
    client = admin.app.test_client()
    assert client.get('/draft-room').status_code == 200
    assert client.post('/api/draft-room', json={}).status_code == 401


@pytest.fixture
def league(room):
    """Two finished seasons of one competition, linked to this draft."""
    from models import Tournament, TournamentPlayerStats as T
    from services import league_season_service as LS
    from services.stats_hub import records
    records.clear()
    db, series = room.db, LS.create_series(room.db, 'CMU Championship')
    root = room.lots['Asha Root']
    for number, champion, lines in ((5, 'Kochi Tuskers', [('Asha Root', root.player_id, 'Kochi Tuskers', 300, 200, 0)]),
                                    (6, 'Prayagraj Archers', [('Asha Root', root.player_id + 5000, 'Prayagraj Archers', 400, 250, 0),
                                                              ('Old <i>Hand</i>', None, 'Kochi Tuskers', 50, 60, 9)])):
        tour = Tournament(name=f'CMU Season {number}', status='completed')
        db.add(tour)
        db.flush()
        for name, player_id, squad, runs, balls, wickets in lines:
            db.add(T(tournament_id=tour.id, user_id=1, name=name, team_name=squad, matches=8, bat_innings=8, bat_runs=runs, bat_balls=balls, bat_outs=5,
                     highest_score=90, fifties=3, bowl_innings=8 if wickets else 0, bowl_balls=120 if wickets else 0, bowl_runs=150 if wickets else 0,
                     bowl_wickets=wickets, best_bowl_wickets=min(3, wickets), best_bowl_runs=20 if wickets else -1))
        db.flush()
        LS.attach_season(db, series, season_no=number, tournament=tour, champion=champion)
    db.commit()
    yield series
    records.clear()


def test_stats_give_every_season_and_tie_players_to_the_pool(room, league):
    status, data = room.post(path='/stats')
    assert status == 200 and data['scope'] == f's{league.id}'
    assert [(s['no'], s['champion']['team']) for s in data['seasons']] == [(6, 'Prayagraj Archers'), (5, 'Kochi Tuskers')]
    lot = room.lots['Asha Root']
    root = data['players'][data['lots'][str(lot.id)]]
    runs = data['fields'].index('r')
    # One cricketer with two card editions is one line, newest season first.
    assert root['total'][runs] == 700
    assert [(line[0], line[1], line[2 + runs]) for line in root['seasons']] == [('6', 'Prayagraj Archers', 400), ('5', 'Kochi Tuskers', 300)]
    assert str(room.lots['Hal Jacks'].id) not in data['lots']


def test_stats_are_for_people_in_the_draft_and_survive_an_empty_league(room):
    from services.stats_hub import records
    records.clear()
    assert room.post(STRANGER, path='/stats')[0] == 403
    status, data = room.post(path='/stats', scope='s999')
    assert status == 200 and data['players'] == [] and data['lots'] == {}


def plan(room, *names, user=OWNER, team=None):
    return room.act(user, action='draft_preseason_plan', team_id=(team or room.one).id, lot_ids=[room.lots[name].id for name in names])


def test_a_retention_plan_is_reviewed_and_applied_together(room):
    status, data = plan(room, 'Ben Archer', 'Asha Root')
    assert status == 200 and 'Retain 2 players for ₹20 Cr?' in data['confirmation']['html']
    # The review is only a rehearsal.
    assert (room.one.squad_size, room.one.purse_remaining_lakh, room.lots['Asha Root'].status) == (0, 10000, room.A.LOT_QUEUED)
    answer = dict(action='draft_preseason_plan_answer', token=data['confirmation']['token'], accept=True)
    assert room.act(OTHER, **answer)[0] == 400
    assert room.act(**answer)[0] == 200
    assert (room.one.squad_size, room.one.retained_count, room.one.purse_remaining_lakh) == (2, 2, 8000)
    assert room.act(**answer)[0] == 400


def test_a_plan_follows_the_rules_or_changes_nothing(room):
    assert plan(room, 'Asha Root', user=OTHER)[0] == 400                    # not their team
    assert plan(room, 'Dev Curran')[0] == 400                               # another team's right
    status, data = plan(room, 'Asha Root', 'Ben Archer', 'Cara Buttler')    # two for one free place
    assert status == 400 and 'band is full' in data['message']
    for chosen in ([], None, ['x'], [1] * 31):
        assert room.act(action='draft_preseason_plan', team_id=room.one.id, lot_ids=chosen)[0] == 400
    stale = plan(room, 'Asha Root')[1]['confirmation']['token']
    first = plan(room, 'Ben Archer')[1]['confirmation']['token']
    assert room.act(action='draft_preseason_plan_answer', token=first, accept=True)[0] == 200
    assert room.act(action='draft_preseason_plan_answer', token=stale, accept=True)[0] == 400
    late = plan(room, 'Asha Root')[1]['confirmation']['token']
    PS.close(room.db, room.season, actor=ADMIN)
    room.db.commit()
    assert room.act(action='draft_preseason_plan_answer', token=late, accept=True)[0] == 400
    assert (room.one.squad_size, room.one.purse_remaining_lakh) == (1, 10000)


def test_phone_flow_filters_trades_and_escapes_names(room, league):
    """The real page against the real API, on a phone-sized screen."""
    import shutil
    import threading
    from werkzeug.serving import make_server
    playwright = pytest.importorskip('playwright.sync_api')
    executable = next((path for path in ('/opt/pw-browsers/chromium', shutil.which('chromium'), shutil.which('google-chrome'))
                       if path and Path(path).exists()), None)
    if not executable:
        pytest.skip('Chromium is required for this browser test')
    server = make_server('127.0.0.1', 0, room.site.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    sdk = ('window.Telegram={WebApp:{initData:%s,initDataUnsafe:{start_param:"draft_%d"},ready(){},expand(){}}}'
           % (json.dumps(launch()), room.season.id))
    errors = []
    try:
        with playwright.sync_playwright() as engine:
            browser = engine.chromium.launch(executable_path=executable, headless=True, args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 360, 'height': 740})
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/telegram-web-app.js', lambda route: route.fulfill(content_type='text/javascript', body=sdk))
            page.goto(f'http://127.0.0.1:{server.server_port}/draft-room')
            # An owner lands on the retention planner while the window is open.
            page.get_by_role('heading', name='Rated 90–92').wait_for()
            page.get_by_role('button', name='Previous squad', exact=True).click()
            page.get_by_role('heading', name='Previous squad').wait_for()
            assert page.locator('#view .rows .row').count() == 3
            page.locator('[data-tab=players]').click()
            assert page.locator('#found').inner_text() == '8 players'
            assert page.locator('.card', has_text='Gus <b>Roy</b>').count() == 1
            page.get_by_role('searchbox').fill('archer')
            assert page.locator('#found').inner_text() == '1 player'
            page.get_by_role('searchbox').fill('')
            page.get_by_role('button', name='Bowlers', exact=True).click()
            assert page.locator('#found').inner_text() == '2 players'
            page.get_by_role('button', name='All roles', exact=True).click()
            page.get_by_role('button', name='Filters').click()
            page.get_by_label('Lowest rating').fill('88')
            assert page.locator('#found').inner_text() == '2 players'
            page.locator('.card', has_text='Dev Curran').click()
            page.get_by_role('button', name='Ask for in a trade').click()
            page.locator('[data-side=mine]').click()
            page.locator('#sheet .row', has_text='Asha Root').click()
            page.get_by_role('button', name='Send offer').click()
            page.get_by_role('button', name='Withdraw offer').wait_for()
            for width in (320, 360):
                page.set_viewport_size({'width': width, 'height': 740})
                for tab in ('home', 'players', 'team', 'teams', 'trade', 'stats'):
                    page.locator(f'[data-tab={tab}]').click()
                    assert page.evaluate('document.documentElement.scrollWidth') <= width, (tab, width)
            # Season by season: the league's figures beside this draft's players.
            page.get_by_role('button', name='Season 6', exact=True).click()
            page.get_by_role('heading', name='Prayagraj Archers').wait_for()
            assert page.locator('#ranks .row b').all_inner_texts() == ['Asha Root', 'Old <i>Hand</i>']
            page.get_by_label('Which players').select_option('pool')
            assert page.locator('#ranks .row b').all_inner_texts() == ['Asha Root']
            page.locator('#ranks .row').click()
            assert page.locator('.years tbody tr').count() == 2 and '700' in page.locator('.years tfoot').inner_text()
            page.get_by_role('button', name='Close').click()
            # A plan of two, reviewed and confirmed together.
            page.locator('[data-tab=team]').click()
            for name in ('Asha Root', 'Ben Archer'):
                page.locator('.slot-row').first.click()
                page.locator('#sheet .row', has_text=name).click()
            page.get_by_role('button', name='Review and retain').click()
            assert 'Retain 2 players for ₹20 Cr?' in page.locator('#sheet .html').inner_text()
            page.get_by_role('button', name='Confirm').click()
            page.get_by_role('button', name='Release Asha Root').wait_for()
            browser.close()
    finally:
        server.shutdown()
    assert errors == []
    # Retaining the offered player withdrew the offer sent above.
    assert room.post(OTHER)[1]['preseason']['offers'] == []
    room.db.refresh(room.one)
    assert (room.one.squad_size, room.one.retained_count, room.one.purse_remaining_lakh) == (2, 2, 8000)
