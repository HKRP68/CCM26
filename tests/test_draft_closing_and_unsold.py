"""Last season's unsold players join from the website, and Trade & Retain closes on time."""
from datetime import datetime, timedelta

import pytest
from test_franchise_website import site, ADMIN, OWNER, OTHER  # noqa: F401
from test_draft_room import room  # noqa: F401
from services import franchise_draft_preseason as PS, franchise_draft_unsold as U, franchise_draft_web as W


@pytest.fixture
def old(room):
    """Season 6: one unsold card, one never called, one sold, one already here."""
    from models import Player, TournamentPlayerStats
    A, db = room.A, room.db
    season = A.create_season(db, 'Season 6 auction')
    cards = [Player(name=name, rating=rating, category='Bowler', country='India', version='Base', is_active=active,
                    bat_hand='Right', bowl_hand='Right', bowl_style='Medium Pacer', bat_rating=40, bowl_rating=rating)
             for name, rating, active in [('Ivy Unsold', 86, True), ('Jon Uncalled', 82, True), ('Kim Sold', 88, True),
                                          ('Lee Retired', 81, False), ('Asha Root', 80, True)]]
    db.add_all(cards)
    db.flush()
    here = db.get(Player, room.lots['Gus <b>Roy</b>'].player_id)
    A.add_players_to_pool(db, season, cards + [here])
    lots = {lot.player_id: lot for lot in A.lots(db, season.id)}
    for card in (cards[0], cards[3], cards[4], here):
        lots[card.id].status = A.LOT_UNSOLD
    buyer = A.create_franchise(db, season, 'Buyers', owner_tg_id=5)
    lots[cards[2].id].status, lots[cards[2].id].sold_to_id = A.LOT_SOLD, buyer.id
    season.status = A.STATUS_COMPLETED
    room.season.previous_season_id = season.id
    db.add(TournamentPlayerStats(tournament_id=1, user_id=1, player_id=cards[0].id, name='Ivy Unsold', team_name='X',
                                 matches=14, bowl_innings=14, bowl_balls=300, bowl_runs=300, bowl_wickets=28))
    db.commit()
    return dict(season=season, ivy=cards[0], jon=cards[1], kim=cards[2], root=cards[4], here=here)


def admin(room, kind, values, accept=True, actor=ADMIN):
    shown = W.perform(room.db, room.season, actor, dict(action='draft_preview', operation=kind, values=values))
    room.db.commit()
    if accept:
        W.perform(room.db, room.season, actor, dict(action='draft_answer', token=shown['confirmation']['token'], accept=True))
        room.db.commit()
        room.db.expire_all()
    return shown['confirmation']['html']


def last(room, kind):
    from models import AuctionEvent
    row = room.db.query(AuctionEvent).filter_by(season_id=room.season.id, kind=kind).order_by(AuctionEvent.id.desc()).first()
    return row and row.detail_json


def test_the_list_is_last_seasons_unsold_players_and_says_who_is_here(room, old):
    rows = {row['name']: row for row in U.listing(room.db, room.season)['players']}
    assert set(rows) == {'Ivy Unsold', 'Jon Uncalled', 'Asha Root', 'Gus <b>Roy</b>'}   # not sold, not retired
    assert rows['Gus <b>Roy</b>']['status'] == 'pool' and rows['Ivy Unsold']['status'] == 'add'
    assert rows['Asha Root']['twin'] == 'Base · 90'          # another card of the same player is in the pool
    assert rows['Ivy Unsold']['called'] and not rows['Jon Uncalled']['called']
    assert rows['Jon Uncalled']['price_lakh'] == 1200         # no matches: the rating price
    assert rows['Ivy Unsold']['price_lakh'] > PS.P.base_price(86)


def test_adding_shows_the_price_first_and_gives_nobody_a_right(room, old):
    values = dict(source_id=old['season'].id, ids=[old['ivy'].id, old['jon'].id])
    price = {row['id']: row['price_lakh'] for row in U.listing(room.db, room.season)['players']}
    html = admin(room, 'poolunsold', values, accept=False)
    assert 'Ivy Unsold' in html and '2 players added after confirmation' in html
    assert len(room.A.lots(room.db, room.season.id)) == 8      # a preview changes nothing
    admin(room, 'poolunsold', values)
    lots = {lot.name: lot for lot in room.A.lots(room.db, room.season.id)}
    assert lots['Ivy Unsold'].status == lots['Jon Uncalled'].status == room.A.LOT_QUEUED
    assert room.D.price_for(room.db, room.season, lots['Ivy Unsold']) == price[old['ivy'].id]
    assert str(old['ivy'].id) not in PS.settings(room.db, room.season)['rights']
    assert PS.active(room.db, room.season)                      # the window stays open
    assert 'Ivy Unsold (86), Jon Uncalled (82)' in last(room, 'fd_pool_added')
    assert '"silent":true' in last(room, 'fd_admin_action')    # one message to the group, not two


def test_a_withdrawn_unsold_player_comes_back(room, old):
    admin(room, 'poolremove', dict(text=f"#{room.lots['Gus <b>Roy</b>'].id}"))
    assert room.lots['Gus <b>Roy</b>'].status == room.A.LOT_UNSOLD
    admin(room, 'poolunsold', dict(source_id=old['season'].id, ids=[old['here'].id]))
    room.db.refresh(room.lots['Gus <b>Roy</b>'])
    assert room.lots['Gus <b>Roy</b>'].status == room.A.LOT_QUEUED


@pytest.mark.parametrize('who', ['kim', 'here'])
def test_sold_or_present_players_cannot_be_added(room, old, who):
    with pytest.raises(room.A.AuctionError):
        admin(room, 'poolunsold', dict(source_id=old['season'].id, ids=[old['ivy'].id, old[who].id]))


def test_owners_cannot_add_players_or_move_the_closing_time(room, old):
    from services.auction_webapp import AccessError
    for kind, values in (('poolunsold', dict(source_id=old['season'].id, ids=[old['ivy'].id])),
                         ('preseason_deadline', dict(closes_at='2030-01-01T10:00'))):
        with pytest.raises(AccessError):
            admin(room, kind, values, actor=OWNER)


def ist(moment):
    return (moment + timedelta(hours=5, minutes=30)).strftime('%Y-%m-%dT%H:%M')


def events(room, kind):
    from models import AuctionEvent
    return room.db.query(AuctionEvent).filter_by(season_id=room.season.id, kind=kind).count()


def test_closing_time_is_set_in_ist_and_shown_in_the_app(room):
    end = (datetime.utcnow() + timedelta(days=2)).replace(second=0, microsecond=0)
    html = admin(room, 'preseason_deadline', dict(closes_at=ist(end)))
    assert PS.ist(end) in html and 'Closed by hand' in html
    assert room.post()[1]['preseason']['closes_at'] == end.isoformat() + 'Z'
    assert PS.ist(end) in last(room, 'fd_preseason_deadline')
    admin(room, 'preseason_deadline', {})
    assert room.post()[1]['preseason']['closes_at'] is None and PS.active(room.db, room.season)


@pytest.mark.parametrize('value', ['yesterday', '2020-01-01T10:00', '2999-01-01T10:00'])
def test_bad_closing_times_are_refused(room, value):
    with pytest.raises(room.A.AuctionError):
        admin(room, 'preseason_deadline', dict(closes_at=value))


def test_reminders_name_teams_without_a_retention_once_each_then_it_closes(room):
    now = datetime.utcnow()
    end = now + timedelta(days=2)
    PS.set_deadline(room.db, room.season, end, now=now)
    PS.retain(room.db, room.season, room.one, room.lots['Asha Root'], actor=OWNER)
    PS.offer(room.db, room.season, OWNER, room.one.id, room.two.id, room.lots['Ben Archer'].id, room.lots['Eli Wood'].id)
    room.db.commit()

    def at(hours_before):
        room.D.resolve_timeout(room.db, room.season, now=end - timedelta(hours=hours_before))
        room.db.commit()
        return events(room, 'fd_preseason_reminder')
    assert [at(30), at(23.9), at(23), at(5), at(4), at(.9), at(.5)] == [0, 1, 1, 2, 2, 3, 3]
    note = last(room, 'fd_preseason_reminder')
    assert 'Prayagraj Archers' in note and 'Kochi Tuskers' not in note and 'closes in 1 hour<' in note
    assert PS.settings(room.db, room.season)['open'] and at(0) == 3
    assert not PS.settings(room.db, room.season)['open'] and events(room, 'fd_preseason_closed') == 1
    at(-1)
    assert events(room, 'fd_preseason_closed') == 1 and not PS.pending_offers(room.db, room.season)


def test_an_outage_sends_only_the_reminder_that_is_still_true(room):
    now = datetime.utcnow()
    PS.set_deadline(room.db, room.season, now + timedelta(days=2), now=now)
    PS.settle(room.db, room.season, now + timedelta(hours=47, minutes=30))
    assert events(room, 'fd_preseason_reminder') == 1 and 'closes in 1 hour<' in last(room, 'fd_preseason_reminder')
    PS.set_deadline(room.db, room.season, now + timedelta(hours=5), now=now)
    PS.settle(room.db, room.season, now + timedelta(minutes=1))     # "6 hours" would be wrong
    assert events(room, 'fd_preseason_reminder') == 1


def test_nothing_can_be_retained_after_the_time_even_before_the_bot_wakes_up(room):
    cfg = PS.settings(room.db, room.season)
    cfg['closes_at'] = (datetime.utcnow() - timedelta(seconds=1)).isoformat()
    PS._write(room.db, room.season, cfg)
    room.db.commit()
    status, body = room.act(action='draft_preseason_preview', operation='retain', team_id=room.one.id, lot_id=room.lots['Asha Root'].id)
    assert status == 400 and 'closed' in body['message']
    assert not room.post()[1]['preseason']['open'] and events(room, 'fd_preseason_closed') == 1   # the visit closed it


def test_a_new_time_opens_a_closed_window_again_but_not_a_started_draft(room):
    PS.close(room.db, room.season, actor=ADMIN)
    room.db.commit()
    html = admin(room, 'preseason_deadline', dict(closes_at=ist(datetime.utcnow() + timedelta(hours=3))))
    assert 'opens it again' in html and PS.active(room.db, room.season)
    PS.close(room.db, room.season, actor=ADMIN)
    room.D.set_order(room.db, room.season, [room.one.id, room.two.id])
    room.D.start(room.db, room.season)
    room.D.pause(room.db, room.season)
    room.db.commit()
    with pytest.raises(room.A.AuctionError):
        PS.set_deadline(room.db, room.season, datetime.utcnow() + timedelta(hours=3))
