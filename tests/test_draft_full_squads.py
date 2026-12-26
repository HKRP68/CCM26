"""A franchise whose squad is full leaves the draft; the others play on."""
import json
from types import SimpleNamespace

import pytest
from test_franchise_website import site, ADMIN, OWNER, OTHER  # noqa: F401
from services import auction_service as A, franchise_draft as D, franchise_draft_rich as R, draft_room as room

ROUNDS, KEPT, THIRD = 20, 5, 981666


@pytest.fixture
def draft(site):  # noqa: F811
    from models import Player
    db = site.db
    season = A.create_season(db, 'Twenty rounds', opening_purse_lakh=100000)
    D.enable(db, season, rounds=ROUNDS)
    A.bind_chat(db, season, -100982000)
    teams = [A.create_franchise(db, season, name, owner_tg_id=owner)
             for name, owner in (('Kept Five', OWNER), ('Kept None', OTHER), ('Also None', THIRD))]
    roles = ('Batsman', 'Bowler', 'All-rounder', 'Wicket Keeper')
    players = [Player(name=f'Player {i:02d}', rating=80, category=roles[i % 4], country='India', version='Base', is_active=True,
                      bat_hand='Right', bowl_hand='Right', bowl_style='Medium Pacer', bat_rating=80, bowl_rating=60) for i in range(70)]
    db.add_all(players)
    db.flush()
    A.add_players_to_pool(db, season, players)
    D.set_rating_prices(db, season, '80:1cr')
    for lot in A.lots(db, season.id)[:KEPT]:
        A._sign_before_auction(db, season, teams[0], SimpleNamespace(id=lot.player_id), 100,
                               kind=A.ACQ_RETAINED, counter='retained_count', ledger_kind=A.LEDGER_RETENTION, verb='retain', note='kept',
                               event_kind='retained', mark='🔒', word='retain', by_tg_id=ADMIN, quiet=True)
    D.set_order(db, season, [t.id for t in teams])
    D.start(db, season)
    db.commit()
    return db, season, teams


def pick(db, season):
    team = D.turn(db, season)
    owner = team.owner_tg_id
    D.confirm_pick(db, season, D.preview_pick(db, season, owner, '#%d' % D._available(db, season)[0].id).token, owner)
    db.flush()


def test_five_retained_players_mean_no_turns_after_round_fifteen(draft):
    from models import AuctionEvent
    db, season, (five, other, third) = draft
    planned = D.coming_turns(db, season)
    assert max(i // 3 + 1 for i, t in planned if t is five) == ROUNDS - KEPT and len(planned) == 55
    turns = []
    while season.status == A.STATUS_LIVE:
        info = D.turn_info(db, season)
        turns.append((info['round_no'], info['team'].id))
        if info['round_no'] == 15 and D.finished_teams(db, season):
            assert D.next_up(db, season) is not five
        if info['round_no'] == 16:
            shown = room.snapshot(db, season, OWNER)
            assert five.id not in {row['team'] for row in shown['upcoming']}
            assert shown['upcoming'][0]['no'] == len(turns)        # the number the next signing really gets
            text = str(R.order(db, season)[1])
            assert 'Finished, no more turns: Kept Five' in text and text.count('Kept Five') == 1 and 'Kept None' in text
        pick(db, season)
    assert turns == [(i // 3 + 1, t.id) for i, t in planned]       # what was shown is what happened
    assert {t.squad_size for t in (five, other, third)} == {ROUNDS} and season.status == A.STATUS_COMPLETED
    done = [e for e in db.query(AuctionEvent).filter_by(kind='fd_picked') if 'squad is complete' in json.loads(e.detail_json)['html']]
    assert len(done) == 3


def test_undoing_the_last_pick_brings_the_team_back(draft):
    db, season, (five, _other, _third) = draft
    while not D.finished_teams(db, season):
        pick(db, season)
    assert D.finished_teams(db, season) == [five]
    D.pause(db, season)
    D.undo_last(db, season)
    assert D.finished_teams(db, season) == [] and D.coming_turns(db, season)[0][1] is five


def test_a_skipped_turn_is_still_owed_and_the_team_leaves_when_full(draft):
    db, season, (five, _other, _third) = draft
    D.skip_turn(db, season, OWNER)
    while season.status == A.STATUS_LIVE:
        pick(db, season)
    assert five.squad_size == ROUNDS and D.skipped_turns(db, season) == []
