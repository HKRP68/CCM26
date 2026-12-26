"""Finishing early, absent owners and shorter turns in later rounds."""
import json
from datetime import datetime, timedelta

import pytest
from test_franchise_website import site, ADMIN, OWNER, OTHER  # noqa: F401
from test_draft_room import room  # noqa: F401
from services import franchise_draft_admin as M, franchise_draft_alerts as alerts, franchise_draft_autofill as F, franchise_draft_preseason as PS
from services import franchise_draft_web as W


@pytest.fixture
def live(room):
    """Three rounds, two teams; one player is enough for a legal squad."""
    PS.close(room.db, room.season, actor=ADMIN)
    room.D.configure_rounds(room.db, room.season, 3, min_squad_size=1)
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

    def pick(name, user):
        room.D.confirm_pick(room.db, room.season, room.D.preview_pick(room.db, room.season, user, name).token, user)
        room.db.commit()
    room.expire, room.pick = expire, pick
    room.clock = lambda: round((room.D.get_draft(room.db, room.season).pick_deadline_at - datetime.utcnow()).total_seconds())
    room.on_clock = lambda: room.D.turn(room.db, room.season)
    room.draft = lambda: room.D.get_draft(room.db, room.season)
    return room


def me(room, user=OWNER):
    data = room.post(user)[1]
    return next(t for t in data['teams'] if t['mine'])


# ── Finishing early ──

def test_an_owner_finishes_early_in_the_app_and_can_come_back(live):
    assert not me(live)['may_leave'] and live.act(action='draft_done')[0] == 400       # nobody signed yet
    live.pick('Eli Wood', OWNER)
    assert me(live)['may_leave']
    token = live.act(action='draft_done')[1]['confirmation']['token']
    assert live.act(OTHER, action='draft_done_answer', token=token, accept=True)[0] == 400
    before = live.clock()
    assert live.act(action='draft_done_answer', token=token, accept=True)[0] == 200
    assert me(live)['done'] and me(live)['left']
    assert live.on_clock().id == live.two.id and live.clock() <= before               # the other team's time runs on
    live.pick('Ben Archer', OTHER)
    assert live.on_clock().id == live.two.id                                         # round 2 passes them over
    live.pick('Hal Jacks', OTHER)
    assert live.act(action='draft_return')[0] == 200
    # Round 2 is gone, so that turn comes after round 3.
    assert len(live.D.coming_turns(live.db, live.season)) + len(live.D.skipped_turns(live.db, live.season)) == 3
    names = iter(('Fay Ali', 'Cara Buttler', 'Asha Root'))
    while live.season.status == 'live':
        live.pick(next(names), live.on_clock().owner_tg_id)
    assert live.one.squad_size == live.two.squad_size == 3


def test_leaving_on_the_clock_calls_the_next_team_and_the_last_one_ends_the_draft(live):
    live.pick('Eli Wood', OWNER)
    live.pick('Ben Archer', OTHER)
    assert live.on_clock().id == live.two.id                                         # the order rotates
    live.D.leave_draft(live.db, live.season, live.two, actor=OTHER)
    assert live.on_clock().id == live.one.id and live.clock() > 590
    live.D.leave_draft(live.db, live.season, live.one, actor=OWNER)
    live.db.commit()
    assert live.season.status == live.A.STATUS_COMPLETED
    live.D.undo_last(live.db, live.season)
    assert live.season.status == live.A.STATUS_PAUSED and live.on_clock().id == live.one.id
    assert live.D.has_left(live.db, live.season, live.two)
    live.D.undo_last(live.db, live.season)
    assert live.on_clock().id == live.two.id and not live.D.left_ids(live.draft())


def test_the_squad_rules_come_first(live):
    live.pick('Eli Wood', OWNER)
    live.pick('Ben Archer', OTHER)
    live.D.pause(live.db, live.season)
    live.D.leave_draft(live.db, live.season, live.one, actor=OWNER)
    live.D.update_squad_rules(live.db, live.season, minimums={'Wicket Keeper': 1})
    assert not live.D.has_left(live.db, live.season, live.one)                       # a new rule brings them back
    with pytest.raises(live.A.AuctionError, match='still need 1 more player '):
        live.D.leave_draft(live.db, live.season, live.two, actor=OTHER)


def test_the_organiser_can_finish_a_team_and_auto_draft_leaves_it_alone(live):
    live.pick('Eli Wood', OWNER)
    row = M.prepare(live.db, live.season, ADMIN, 'teamdone', {'team_id': live.one.id, 'operation': 'done'})
    M.answer(live.db, live.season, ADMIN, row.token, accept=True)
    assert live.D.has_left(live.db, live.season, live.one)
    plan = F.plan(live.db, live.season)
    assert {pick['team_id'] for pick in plan['picks']} == {live.two.id} and len(plan['picks']) == 3
    F.apply(live.db, live.season, ADMIN, plan)
    assert live.season.status == live.A.STATUS_COMPLETED and live.one.squad_size == 1


def test_leaving_does_not_repeat_the_other_teams_alert(live):
    live.pick('Eli Wood', OWNER)
    keys = lambda: {k for ks, _t, text in alerts.due(live.db, live.season, datetime.utcnow()) if 'Your turn' in text for k in ks}
    before = keys()
    live.D.leave_draft(live.db, live.season, live.one, actor=OWNER)
    assert before and keys() == before


def test_ddone_in_the_group(live):
    import handlers.franchise_draft as H
    live.pick('Eli Wood', OWNER)
    run = lambda raw='': H.execute(live.db, OWNER, live.season.chat_id, live.season.id, 'ddone', raw)
    assert 'are done' in run()['text']
    assert 'back in the draft' in run('back')['text']


# ── Absent owners ──

def test_after_three_missed_turns_the_bot_picks_after_a_short_turn(live):
    live.pick('Eli Wood', OWNER)
    live.D.leave_draft(live.db, live.season, live.one, actor=OWNER)
    live.expire()
    live.expire()
    assert live.D.missed_in_a_row(live.db, live.season, live.two) == 2 and live.clock() > 590
    live.expire()
    assert live.two.squad_size == 0 and 50 < live.clock() <= 60                       # still time to come back
    text = next(t for _k, _team, t in alerts.due(live.db, live.season, datetime.utcnow()))
    assert 'this one is short' in text
    live.expire()
    assert live.lots['Asha Root'].sold_to_id == live.two.id                          # the best they can take
    from models import AuctionEvent
    event = live.db.query(AuctionEvent).filter_by(kind='fd_picked').order_by(AuctionEvent.id.desc()).first()
    assert 'Owner away' in json.loads(event.detail_json)['html']
    live.pick('Ben Archer', OTHER)                                                   # the owner is back
    assert live.D.missed_in_a_row(live.db, live.season, live.two) == 0 and live.clock() > 590


def test_an_absent_team_nobody_can_help_no_longer_blocks_the_end(live):
    live.pick('Eli Wood', OWNER)
    live.pick('Ben Archer', OTHER)
    live.D.leave_draft(live.db, live.season, live.one, actor=OWNER)
    live.two.purse_remaining_lakh = 1
    live.db.commit()
    for _ in range(4):
        live.expire()
    assert live.season.status == live.A.STATUS_COMPLETED


def test_away_can_be_turned_off_and_never_overrides_a_pause_policy(live):
    live.D.configure_clock(live.db, live.season, 600, away=0)
    for _ in range(8):
        live.expire()
    assert live.one.squad_size == live.two.squad_size == 0
    live.D.configure_clock(live.db, live.season, 600, away=1, timeout_policy='pause')
    live.expire()
    assert live.season.status == live.A.STATUS_PAUSED


# ── Shorter turns in later rounds ──

def test_later_rounds_get_their_own_time(live):
    values = {'seconds': '300', 'round_2': '2', 'seconds_2': '180', 'round_3': '3', 'seconds_3': '120', 'away_after': '2', 'policy': 'skip'}
    row = M.prepare(live.db, live.season, ADMIN, 'clock', values)
    from services import franchise_draft_rich as R
    assert 'from round 2: 3 min, from round 3: 2 min' in str(R.preview_action(live.db, live.season, row)[1])
    M.answer(live.db, live.season, ADMIN, row.token, accept=True)
    assert live.clock() >= 298
    live.pick('Eli Wood', OWNER)
    live.pick('Ben Archer', OTHER)
    assert 175 < live.clock() <= 180
    live.D.pause(live.db, live.season)
    live.D.start(live.db, live.season, resume_only=True)
    assert 170 < live.clock() <= 180
    live.pick('Hal Jacks', OTHER)
    live.D.skip_turn(live.db, live.season, OWNER)
    assert 115 < live.clock() <= 120
    state = W._state(live.db, live.season, ADMIN, True)
    assert state['round_timers'] == [[2, 180], [3, 120]] and state['away_after'] == 2
    live.D.set_timer(live.db, live.season, 5)                                        # one time for every round again
    assert live.clock() >= 298 and live.D.round_timers(live.draft()) == []


@pytest.mark.parametrize('later, seconds', [([(1, 60)], 600), ([(4, 60)], 600), ([(2, 5)], 600), ([(2, 60), (2, 90)], 600), ([(2, 60)], 0)])
def test_later_timers_are_checked(live, later, seconds):
    with pytest.raises(live.A.AuctionError):
        live.D.configure_clock(live.db, live.season, seconds, later=later)
