"""The private pick list, and what happens with it when the time runs out."""
import json
from datetime import datetime, timedelta

import pytest
from test_franchise_website import site, ADMIN, OWNER, OTHER  # noqa: F401
from test_draft_room import room  # noqa: F401
from services import franchise_draft_preseason as PS


@pytest.fixture
def live(room):
    PS.close(room.db, room.season, actor=ADMIN)
    room.D.set_order(room.db, room.season, [room.one.id, room.two.id])
    room.D.configure_clock(room.db, room.season, 600)
    room.D.start(room.db, room.season)
    room.db.commit()

    def expire():
        room.D.get_draft(room.db, room.season).pick_deadline_at = datetime.utcnow() - timedelta(seconds=1)
        room.db.commit()
        room.D.resolve_timeout(room.db, room.season)
        room.db.commit()
        room.db.expire_all()
    room.expire = expire
    return room


def choose(room, *names, user=OWNER):
    return room.act(user, action='queue', lot_ids=[room.lots[name].id for name in names])


def test_the_list_keeps_its_order_and_is_private(room):
    status, body = choose(room, 'Ben Archer', 'Asha Root', 'Cara Buttler')
    assert status == 200 and body['queue'] == [room.lots[n].id for n in ('Ben Archer', 'Asha Root', 'Cara Buttler')]
    mine, theirs = room.post()[1], room.post(OTHER)[1]
    assert mine['queue'] == body['queue'] and theirs['queue'] == []
    choose(room, 'Asha Root')
    assert room.post()[1]['queue'] == [room.lots['Asha Root'].id]
    assert room.post(version=mine['version'])[1].get('unchanged') is None      # a co-owner's page follows
    assert room.post(OTHER, version=theirs['version'])[1]['unchanged']


def test_only_owners_and_only_players_of_this_draft(room):
    assert room.act(ADMIN, action='queue', lot_ids=[])[0] == 400
    assert room.act(action='queue', lot_ids=[999999])[0] == 400
    assert room.act(action='queue', lot_ids='1')[0] == 400
    assert room.act(action='queue', lot_ids=[lot.id for lot in room.lots.values()] * 2)[1]['queue'].__len__() == 8


def test_when_time_runs_out_the_first_player_the_team_can_take_is_signed(live):
    live.one.purse_remaining_lakh = 3500      # Asha Root costs 20 Cr, and two more places must stay affordable
    live.db.commit()
    choose(live, 'Asha Root', 'Ben Archer', 'Cara Buttler')
    live.expire()
    assert live.lots['Ben Archer'].sold_to_id == live.one.id and live.D.turn(live.db, live.season).id == live.two.id
    from models import AuctionEvent
    event = live.db.query(AuctionEvent).filter_by(kind='fd_picked').one()
    assert 'signed from their pick list' in json.loads(event.detail_json)['html'] and event.by_tg_id is None
    assert live.post()[1]['queue'] == [live.lots['Asha Root'].id, live.lots['Cara Buttler'].id]


def test_a_player_taken_by_somebody_else_is_passed_over(live):
    choose(live, 'Asha Root', user=OTHER)
    choose(live, 'Asha Root', 'Eli Wood', user=OTHER)
    live.D.confirm_pick(live.db, live.season, live.D.preview_pick(live.db, live.season, OWNER, 'Asha Root').token, OWNER)
    live.expire()
    assert live.lots['Eli Wood'].sold_to_id == live.two.id


def test_without_a_usable_list_the_configured_policy_applies(live):
    live.expire()
    assert live.D.skipped_turns(live.db, live.season)[0]['franchise_id'] == live.one.id
    live.D.configure_clock(live.db, live.season, 600, timeout_policy='auto')
    live.expire()
    assert live.lots['Asha Root'].sold_to_id == live.two.id        # the highest rated


def test_a_pausing_draft_never_signs_from_the_list(live):
    choose(live, 'Asha Root')
    live.D.configure_clock(live.db, live.season, 600, timeout_policy='pause')
    live.expire()
    assert live.season.status == live.A.STATUS_PAUSED and live.lots['Asha Root'].sold_to_id is None


def test_a_refused_automatic_pick_skips_instead_of_stopping_the_draft(live, monkeypatch):
    choose(live, 'Asha Root')

    def refuse(*_a, **_k):
        raise live.A.AuctionError('No.')
    monkeypatch.setattr(live.D, 'confirm_pick', refuse)
    live.expire()
    assert live.D.turn(live.db, live.season).id == live.two.id and live.lots['Asha Root'].sold_to_id is None
    assert live.D.get_draft(live.db, live.season).pick_deadline_at > datetime.utcnow()


def test_the_last_call_says_what_the_list_will_do(live):
    from services import franchise_draft_alerts as alerts
    draft = live.D.get_draft(live.db, live.season)
    at = draft.pick_deadline_at - timedelta(seconds=100)
    text = lambda: next(t for keys, _team, t in alerts.due(live.db, live.season, at) if t.startswith('⏳'))
    assert 'moves to the end' in text()
    choose(live, 'Asha Root')
    assert 'from your pick list' in text()
