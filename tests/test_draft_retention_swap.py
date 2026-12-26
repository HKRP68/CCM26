"""An empty paid place can hold a lower-rated player, never a higher-rated one."""
import json
import re
import subprocess
from pathlib import Path

import pytest
from test_franchise_website import site, ADMIN, OWNER  # noqa: F401
from test_draft_room import room  # noqa: F401
from services import franchise_draft_admin as M, franchise_draft_preseason as PS


@pytest.fixture
def squad(room):
    """One team's previous squad: three 94s, five 91s, seven 87s."""
    from models import Player
    players = [Player(name=f'{kind} {n}', rating=rating, category='Batsman', country='India', version='Base', is_active=True, bat_hand='Right',
                      bowl_hand='Right', bowl_style='Medium Pacer', bat_rating=rating, bowl_rating=50)
               for kind, rating, many in (('Top', 94, 3), ('Next', 91, 5), ('Low', 87, 7)) for n in range(1, many + 1)]
    room.db.add_all(players)
    room.db.flush()
    room.A.add_players_to_pool(room.db, room.season, players)
    room.D.configure_rounds(room.db, room.season, 9)
    room.D.set_rating_prices(room.db, room.season, '\n'.join(f'{r}:1cr' for r in range(75, 97)))
    cfg = PS.settings(room.db, room.season)
    cfg['rights'].update({str(p.id): room.one.id for p in players})
    PS._write(room.db, room.season, cfg)
    room.db.commit()
    room.lots = {lot.name: lot for lot in room.A.lots(room.db, room.season.id)}
    room.keep = lambda *names: [PS.retain(room.db, room.season, room.one, room.lots[n], actor=OWNER) for n in names]
    return room


def refused(room, name, words):
    with pytest.raises(room.A.AuctionError, match=words):
        PS.retention_quote(room.db, room.season, room.one, room.lots[name])


def test_each_unused_top_place_holds_one_more(squad):
    squad.keep('Top 1', 'Next 1', 'Next 2', 'Next 3')
    refused(squad, 'Next 4', 'band is full')
    refused(squad, 'Top 2', 'used by lower-rated players')
    PS.release(squad.db, squad.season, squad.one, squad.lots['Next 3'], actor=OWNER)
    squad.keep('Top 2')
    refused(squad, 'Next 3', 'band is full')
    refused(squad, 'Top 3', 'band is full')


def test_a_team_without_any_top_player_keeps_four_and_no_more(squad):
    squad.keep('Next 1', 'Next 2', 'Next 3', 'Next 4')
    refused(squad, 'Next 5', 'band is full')
    refused(squad, 'Top 1', 'used by lower-rated players')


def test_86_to_89_may_use_any_empty_place(squad):
    squad.keep('Top 1', 'Next 1', 'Low 1', 'Low 2', 'Low 3', 'Low 4')
    for name in ('Low 5', 'Next 2', 'Top 2'):
        refused(squad, name, 'band is full|used by lower-rated players')
    assert PS.retention_quote(squad.db, squad.season, squad.one, squad.lots['Ben Archer']) == 0      # the free place stays
    PS.release(squad.db, squad.season, squad.one, squad.lots['Low 4'], actor=OWNER)
    squad.keep('Top 2')
    refused(squad, 'Top 3', 'band is full')


def test_six_players_of_the_lowest_paid_group(squad):
    squad.keep(*(f'Low {n}' for n in range(1, 7)))
    refused(squad, 'Low 7', 'band is full')
    refused(squad, 'Next 1', 'used by lower-rated players')


def test_every_allowed_squad_fits_the_places_and_no_other():
    """Against the rule itself: give every player a place of their own group or above."""
    cfg = dict(bands=[list(b) for b in PS.BANDS])
    for a in range(4):
        for b in range(6):
            for c in range(8):
                fits = a <= 2 and a + b <= 4 and a + b + c <= 6
                limits = PS.places(cfg, [94] * a + [91] * b + [87] * c)
                assert fits == (a <= limits[0] and b <= limits[1] and c <= limits[2]), (a, b, c, limits)
                assert limits[3] == 1


def test_a_plan_follows_the_same_rule(squad):
    ids = lambda *names: [squad.lots[n].id for n in names]
    with pytest.raises(squad.A.AuctionError):
        PS.keep_plan(squad.db, squad.season, OWNER, squad.one.id, ids('Next 1', 'Next 2', 'Next 3', 'Top 1', 'Top 2'))
    squad.db.rollback()
    _team, signed = PS.keep_plan(squad.db, squad.season, OWNER, squad.one.id, ids('Next 1', 'Next 2', 'Next 3', 'Top 1'))
    assert len(signed) == 4


def test_the_organiser_can_switch_it_off(squad):
    row = M.prepare(squad.db, squad.season, ADMIN, 'retentionswap', {'swap': 'off'})
    M.answer(squad.db, squad.season, ADMIN, row.token, accept=True)
    squad.keep('Next 1', 'Next 2')
    refused(squad, 'Next 3', 'band is full')
    squad.db.commit()
    assert squad.post()[1]['preseason']['spare_top'] is False
    row = M.prepare(squad.db, squad.season, ADMIN, 'retentionswap', {'swap': 'on'})
    M.answer(squad.db, squad.season, ADMIN, row.token, accept=True)
    squad.keep('Next 3')
    squad.db.commit()
    assert squad.post()[1]['preseason']['spare_top'] is True


def test_both_pages_count_places_like_the_server():
    root = Path(__file__).parent.parent / 'static/js'
    phone = re.search(r'const placesIn = .*?; };', (root / 'draft_room.js').read_text(), re.S)[0]
    site_js = (root / 'franchise_draft.js').read_text()
    desk = re.search(r'const held=.*?;\n', site_js)[0] + re.search(r'function roomIn.*?\n', site_js)[0]
    cases = [([94] * a + [91] * b + [88] * c + [80], spare) for a in range(4) for b in range(6) for c in range(8) for spare in (True, False)]
    bands = [list(b) for b in PS.BANDS]
    script = f'''const bands={json.dumps(bands)}, cases={json.dumps(cases)}; let D; {phone}\n{desk}
    console.log(JSON.stringify(cases.map(([r, spare_top]) => {{ const v = {{bands, spare_top}}, list = r.map(rating => ({{rating}})); D = {{preseason: v}};
      return [bands.map(b => placesIn(b, x => held(list, x))), bands.map((b, i) => roomIn(v, list, i))]; }})))'''
    found = json.loads(subprocess.run(['node', '-e', script], capture_output=True, text=True, check=True).stdout)
    for (ratings, spare), (a, b) in zip(cases, found):
        assert a == b == PS.places(dict(bands=bands, spare_top=spare), ratings), (ratings, spare)
