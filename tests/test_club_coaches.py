"""Clubs with a purse, the coach draft, fees, and what coaches do in a match (``services.club_coaches``)."""
from datetime import datetime, timedelta
import json
import random
from types import SimpleNamespace as N

import pytest
from sqlalchemy import text

from test_team_sheet import empty, world  # noqa: F401  (fixtures)
from models import TournamentClubDeal as Deal, TournamentCoach, TournamentCoachDraft, TournamentDynamicsConfig, TournamentMatch as F, TournamentTeam
from services import club_business as Biz, club_coaches as C, tournament_dynamics as TD, tournament_service as TS
from services.tournament_dynamics_config import DEFAULTS, invalidate_cache, match_power

LAKH, CR = C.LAKH, C.CRORE


@pytest.fixture
def clubs(world):  # noqa: F811
    """Four clubs with a purse, Team Management on, the draft not started."""
    db, tour = world.db, world.tour
    row = db.query(TournamentDynamicsConfig).first() or TournamentDynamicsConfig()
    row.enabled = True
    db.add(row)
    tour.dynamics_enabled, tour.dynamics_strength = True, "normal"
    everyone = db.query(TournamentTeam).filter_by(tournament_id=tour.id).order_by(TournamentTeam.id).all()
    for n, team in enumerate(everyone):
        team.club_purse = (4 - n) * CR          # the last one has the least left
    C.open_for(db, tour, start=0, counter=0)        # one pick, one coach, and what is left stays: the counters and the same purse for all have their own tests
    db.commit()
    invalidate_cache()
    world.everyone = everyone
    world.now = lambda: (db.expire_all(), C.world(db, tour.id))[1]
    world.club = lambda team=None: world.now().clubs[(team or world.team).id]
    world.coach = lambda name: db.query(TournamentCoach).filter_by(tournament_id=tour.id, name=name).one()
    world.start = lambda: C.start(tour, random.Random(1))

    def draft(*names):
        """Every club passes until it is over; Alpha signs these, one a round."""
        world.start()
        names = list(names)
        while (w := world.now()).draft.status == "live":
            up = C.on_turn(w)
            if up == world.team.id and names:
                C.pick(tour, up, world.coach(names.pop(0)).id)
            else:
                C.skip(tour, up)
        assert not names

    def play(home=True, won=True, at=None, **more):
        """The next match of Alpha, at home or not, as an admin's result."""
        game = next(f for f in db.query(F).filter_by(tournament_id=tour.id, status="scheduled").order_by(F.id) if world.team.id in (f.team1_id, f.team2_id))
        other = game.team2_id if game.team1_id == world.team.id else game.team1_id
        game.home_team_id = world.team.id if home else other
        db.commit()
        bats = game.team1_id == world.team.id
        one, two = (160, 140) if won == bats else (140, 160)
        TS.record_manual_result(db, game.id, inn1_runs=one, inn1_wickets=5, inn1_overs="20", inn2_runs=two, inn2_wickets=6, inn2_overs="20")
        game.completed_at = at or datetime.utcnow()
        db.commit()
        return game
    world.draft, world.play = draft, play
    return world


# ── Money, without a database ────────────────────────────────────────

def coach(i, kind="head", stars=3, price=4 * CR, fee=21 * LAKH):
    return N(id=i, name=f"Coach {i}", kind=kind, stars=stars, price=price, fee=fee)


def signing(c):
    return (0, "sign", c, c.price, c.fee)


def game(i, home=True, res=1, playoff=False, counts=True, final=False):
    return (i, "match", N(id=i, home=home, res=res, playoff=playoff, final=final, counts=counts, fans=40_000, after=40_000))


def test_the_figures_the_league_was_promised():
    club = C.fold(10 * CR, [signing(coach(1)), game(1)])
    assert club.gate["crowd"] == 25_000 and club.gate["income"] == 25 * LAKH            # 25,000 fans at 100
    assert club.purse == 10 * CR - 4 * CR + 25 * LAKH + C.TV - 21 * LAKH
    assert [b["what"] for b in club.book] == ["sign", "tickets", "tv", "fee"] and club.book[-1]["purse"] == club.purse
    assert len({n for by in C.NAMES.values() for s in by for n in s.split(", ")}) == 110 and len(", ".join(C.NAMES["head"]).split(", ")) == 22


def test_away_there_is_only_tv_money_and_an_abandoned_match_brings_nothing():
    club = C.fold(CR, [signing(coach(1, price=0)), game(1, home=False), game(2, counts=False)])
    assert club.purse == CR + C.TV and club.gate is None and club.games[2]["mood"] == 0


def test_extra_coaches_have_the_requested_roles_and_terms(clubs):
    expected = {
        "Amol Muzumdar": ("bat", 3, 200, 10),
        "Umar Gul": ("pace", 2, 100, 7),
        "Saeed Ajmal": ("spin", 3, 200, 10),
        "Carl Crowe": ("spin", 3, 200, 10),
        "Peter Such": ("spin", 2, 100, 7),
        "Richard Dawson": ("spin", 1, 50, 4),
        "Paul Collingwood": ("field", 3, 200, 10),
        "Nic Pothas": ("field", 2, 100, 7),
        "Grant Bradburn": ("field", 2, 100, 7),
        "Shane McDermott": ("field", 2, 100, 7),
        "David Young": ("mental", 3, 200, 10),
        "Tom Dawson-Squibb": ("mental", 2, 100, 7),
        "Mugdha Bavare": ("mental", 2, 100, 7),
        "Rebecca Symes": ("mental", 2, 100, 7),
        "William Winstone": ("mental", 1, 50, 4),
        "Joce Brooks": ("mental", 1, 50, 4),
        "Bill Filby": ("mental", 1, 50, 4),
        "Tom Cross": ("mental", 1, 50, 4),
        "Sion Thomas": ("mental", 1, 50, 4),
        "Charlotte Edwards": ("head", 3, 400, 21),
        "Lisa Keightley": ("head", 3, 400, 21),
        "Devieka Palshikaar": ("bat", 3, 200, 10),
        "Anju Jain": ("bat", 2, 100, 7),
        "Jhulan Goswami": ("pace", 3, 200, 10),
        "Catherine Dalton": ("pace", 2, 100, 7),
        "Kristen Beams": ("spin", 3, 200, 10),
        "Alex Hartley": ("spin", 2, 100, 7),
        "Sarah Taylor": ("field", 3, 200, 10),
        "Lydia Greenway": ("field", 3, 200, 10),
    }
    coaches = list(clubs.now().coaches.values())
    assert len(coaches) == len({c.name for c in coaches}) == 110
    assert {kind: sum(c.kind == kind for c in coaches) for kind in C.KINDS} == dict(head=22, bat=18, pace=18, spin=18, field=18, mental=16)
    for name, (kind, stars, price, fee) in expected.items():
        row = clubs.coach(name)
        assert (row.kind, row.stars, row.price, row.fee) == (kind, stars, price * LAKH, fee * LAKH)


def test_extra_coaches_can_be_added_once_without_changing_a_live_draft(clubs):
    db, tour = clubs.db, clubs.tour
    extras = [n for groups in C.EXTRA_NAMES.values() for names in groups for n in names.split(", ") if n]
    db.query(TournamentCoach).filter(TournamentCoach.tournament_id == tour.id, TournamentCoach.name.in_(extras + ["John Davison"])).delete(synchronize_session=False)
    db.add_all([
        TournamentCoach(tournament_id=tour.id, name="  jhulan GOSWAMI  ", kind="pace", stars=1, price=55 * LAKH, fee=3 * LAKH),
        TournamentCoach(tournament_id=tour.id, name="Local Coach", kind="bat", stars=1, price=LAKH, fee=LAKH),
    ])
    db.commit()
    C.save_coach(tour, clubs.coach("Tom Moody").id, name="Tom Moody", kind="head", stars=2, price=7 * LAKH, fee=LAKH)
    clubs.start()
    C.pick(tour, C.on_turn(clubs.now()), clubs.coach("Tom Moody").id)
    before = clubs.now()
    terms = {c.id: tuple(c) for c in before.coaches.values()}
    progress = lambda w: (w.draft.status, w.draft.turn, w.draft.ends_at, w.draft.bid_json, w.order, w.log, w.hired,
                          [tuple(d) for d in w.deals], {i: (c.purse, [vars(s) for s in c.staff]) for i, c in w.clubs.items()})
    assert C.from_website(db, tour, dict(do="extra_coaches")) == "Added 28 extra coaches."
    after = clubs.now()
    assert progress(after) == progress(before) and after.draft.rev == before.draft.rev + 1
    assert all(tuple(after.coaches[i]) == values for i, values in terms.items())
    assert len(after.coaches) == 110
    assert len([c for c in after.coaches.values() if " ".join(c.name.casefold().split()) == "jhulan goswami"]) == 1
    assert not any(c.name == "John Davison" for c in after.coaches.values())
    assert C.from_website(db, tour, dict(do="extra_coaches")) == "The extra coaches are in the list already."
    assert clubs.now().draft.rev == after.draft.rev and len(clubs.now().coaches) == 110


def test_extra_coaches_cannot_be_added_when_clubs_are_off(world):
    with pytest.raises(C.Refused, match="doesn't use club purses"):
        C.add_extra_coaches(world.tour)
    assert world.db.query(TournamentCoach).filter_by(tournament_id=world.tour.id).count() == 0


def test_winning_fills_the_ground_and_a_high_price_empties_it():
    assert C.crowd(5, 100) > C.crowd(0, 100) > C.crowd(-5, 100) and C.crowd(0, 100, playoff=True) > C.crowd(0, 100)
    assert C.crowd(0, 50) > C.crowd(0, 100) > C.crowd(0, 200) and C.crowd(5, 50, True) == C.SEATS
    best = {form: max(C.TICKETS, key=lambda p: (p * C.crowd(form, p), -p)) for form in (-5, 0, 5)}
    assert best[-5] <= best[0] <= best[5] and best[-5] < best[5]        # no price is always right


def test_an_unpaid_coach_is_angry_then_leaves():
    poor = [signing(coach(1, price=0, fee=CR)), signing(coach(2, "bat", price=0, fee=LAKH))]
    once = C.fold(0, [*poor, game(1)])
    angry = {s.name: s.owed for s in once.staff}
    assert angry == {"Coach 1": CR, "Coach 2": 0} and once.games[1]["unpaid"] == ["Coach 1"] and once.games[1]["mood"] == C.UNPAID
    assert C.power(once) == {"bat": C.POWER["bat"] * 3, "trouble": C.ANGRY}           # he helps no more, and unsettles the rest
    away = C.fold(0, [*poor, game(1), game(2, home=False)])
    assert len(away.staff) == 2 and away.games[2]["mood"] == 0                         # his next fee is for a home match
    twice = C.fold(0, [*poor, game(1), game(2)])
    assert [s.name for s in twice.staff] == ["Coach 2"] and twice.games[2]["left"] == ["Coach 1"] and twice.shaken == ["Coach 1"]
    assert C.power(twice)["trouble"] == C.SHAKEN and C.power(C.fold(0, [*poor, game(1), game(2), game(3, home=False)]))["trouble"] == 0
    assert twice.purse >= 0


def test_paying_what_is_owed_calms_him():
    begin = [signing(coach(1, price=0, fee=34 * LAKH)), game(1)]
    assert C.fold(0, begin).staff[0].owed == 34 * LAKH
    assert C.fold(0, [*begin, (2, "pay", 1)]).staff[0].owed == 34 * LAKH               # 28 lakh is not enough
    paid = C.fold(0, [*begin, game(2, home=False), game(3, home=False, res=0), (4, "pay", 1)])
    assert paid.staff[0].owed == 0 and C.power(paid)["trouble"] == 0 and paid.purse == 0
    rich = C.fold(0, [*begin, *(game(n, home=False) for n in range(2, 12)), game(12)])
    assert rich.staff[0].owed == 0 and rich.games[12]["mood"] == 0                     # with the money there, both are paid


def test_letting_a_coach_go_costs_a_fee():
    club = C.fold(CR, [signing(coach(1, price=0)), (1, "go", 1), (2, "go", 1)])
    assert club.staff == [] and club.purse == CR - 21 * LAKH and club.shaken == []


def test_a_sponsor_pays_from_the_day_it_is_signed():
    def earned(key, *games):
        club = C.fold(0, [game(1, home=False), (1, "sponsor", key), *games], 7)
        return sum(b["amount"] for b in club.book if b["what"] == "sponsor")
    won, lost = game(2, home=False), game(3, home=False, res=-1)
    assert [earned(k, won, lost) for k in ("safe", "win", "stage")] == [10 * LAKH, 10 * LAKH, 6 * LAKH]
    assert earned("safe", game(2, counts=False)) == 0                                  # no match, no money
    late = (game(4, home=False, playoff=True), game(5, home=False, playoff=True, final=True))
    assert earned("stage", *late) == 6 * LAKH + CR and earned("safe", *late) == 10 * LAKH    # the playoffs count once
    assert C.fold(0, [(0, "sponsor", "safe"), (1, "sponsor", "win")], 7).sponsor["key"] == "safe"
    assert C.fold(0, [], 7).sponsor is None
    names = [o["name"] for o in Biz.offers(7)]
    assert names == [o["name"] for o in Biz.offers(7)] and len(set(names)) == 3 and names != [o["name"] for o in Biz.offers(8)]


def test_each_target_pays_once():
    club = C.fold(0, [game(n) for n in range(1, 9)])
    paid = [(b["name"], b["match"]) for b in club.book if b["what"] == "target"]
    assert paid[:2] == [("Win three in a row", 3), ("Win four home matches", 4)] and len(paid) == len(set(n for n, _ in paid))
    broken = C.fold(0, [game(1, home=False), game(2, home=False), game(3, home=False, res=-1), game(4, home=False), game(5, home=False, res=0), game(6, home=False, res=0)])
    assert broken.done == {} and broken.marks["run"] == 2
    lost = C.fold(0, [game(1, home=False, res=-1, playoff=True, final=True)])
    champions = C.fold(0, [game(1, home=False, playoff=True, final=True)])
    assert set(lost.done) == {"playoffs"} and set(champions.done) == {"playoffs", "title"}
    assert Biz.value(champions) - Biz.value(lost) >= Biz.WORTH["title"]


# ── The draft ────────────────────────────────────────────────────────

def test_the_smallest_purse_picks_first_and_every_round_turns_round(clubs):
    clubs.start()
    w, ids = clubs.now(), [t.id for t in clubs.everyone]
    assert w.order == ids[::-1] and clubs.club(clubs.everyone[-1]).purse == 11 * CR
    assert [C.on_turn(w, n) for n in range(8)] == ids[::-1] + ids and C.on_turn(w, 4 * C.ROUNDS) is None


def test_a_pick_signs_the_coach_and_passes_the_turn(clubs):
    clubs.start()
    first, second = clubs.now().order[:2]
    fleming, hussey, moody = (clubs.coach(n) for n in ("Stephen Fleming", "Michael Hussey", "Tom Moody"))
    with pytest.raises(C.Refused, match="turn"):
        C.pick(clubs.tour, second, fleming.id)
    with pytest.raises(C.Refused, match="Head Coach first"):
        C.pick(clubs.tour, first, hussey.id)
    C.pick(clubs.tour, first, fleming.id, by=5)
    w = clubs.now()
    assert w.hired == {fleming.id: first} and w.clubs[first].purse == 7 * CR and C.on_turn(w) == second and w.draft.ends_at > datetime.utcnow()
    with pytest.raises(C.Refused, match="is with"):
        C.pick(clubs.tour, second, fleming.id)
    C.pick(clubs.tour, second, moody.id)
    assert [e["w"] for e in clubs.now().log] == ["sign", "sign"]


def test_only_the_club_itself_picks(clubs):
    clubs.start()
    first = clubs.now().order[0]
    with pytest.raises(C.Refused, match="run this team"):
        C.pick(clubs.tour, first, clubs.coach("Tom Moody").id, only=1)
    with pytest.raises(C.Refused, match="run this team"):
        C.wish(clubs.tour, first, [], only=1)
    assert not clubs.db.query(Deal).count()


def test_time_runs_out(clubs):
    clubs.start()
    order, now = clubs.now().order, datetime.utcnow()
    assert not C.tick(clubs.tour.id, now)
    wanted = [clubs.coach(n).id for n in ("Michael Hussey", "Ricky Ponting", "Tom Moody")]
    C.wish(clubs.tour, order[0], wanted)
    late = clubs.now().draft.ends_at + timedelta(seconds=1)
    assert C.tick(clubs.tour.id, late)                                                # the list picks; a Head Coach comes first
    assert clubs.club(clubs.everyone[-1]).staff[0].name == "Ricky Ponting" and clubs.now().log[-1]["w"] == "list"
    late = clubs.now().draft.ends_at + timedelta(seconds=1)
    assert C.tick(clubs.tour.id, late) and clubs.now().log[-1]["w"] == "time" and not clubs.now().clubs[order[1]].staff
    slept = clubs.now().draft.ends_at + timedelta(hours=1)
    assert C.tick(clubs.tour.id, slept) and C.on_turn(clubs.now()) == order[2]          # the bot was away: nobody loses a pick
    assert clubs.now().draft.ends_at > slept


def test_a_club_that_let_its_time_run_out_waits_shorter_next_time(clubs):
    clubs.start()
    order = clubs.now().order
    for _ in range(4):
        C.tick(clubs.tour.id, clubs.now().draft.ends_at + timedelta(seconds=1))
    before = clubs.now()
    assert C.on_turn(before) == order[3] and before.draft.turn == 4
    C.skip(clubs.tour, order[3])
    assert (clubs.now().draft.ends_at - datetime.utcnow()).total_seconds() <= C.QUICK


def test_clubs_without_an_owner_or_money_are_passed(clubs):
    clubs.everyone[-1].owner_tg_id = None
    clubs.everyone[-2].club_purse = -10 * CR + 1
    clubs.db.commit()
    clubs.start()
    w = clubs.now()
    assert [e["w"] for e in w.log] == ["skip", "skip"] and C.on_turn(w) == clubs.everyone[1].id


def test_the_draft_ends_and_the_rest_can_be_signed(clubs):
    clubs.draft("Stephen Fleming", "Michael Hussey")
    w = clubs.now()
    assert w.draft.status == "done" and len(w.log) == 24 and [s.kind for s in w.clubs[clubs.team.id].staff] == ["head", "bat"]
    C.pick(clubs.tour, clubs.team.id, clubs.coach("Dale Steyn").id, only=clubs.owner)
    with pytest.raises(C.Refused, match="already have a Batting"):
        C.pick(clubs.tour, clubs.team.id, clubs.coach("Jacques Kallis").id)
    assert clubs.club().purse == 14 * CR - 4 * CR - 2 * CR - 2 * CR


def test_the_last_pick_can_be_taken_back(clubs):
    clubs.start()
    first, second = clubs.now().order[:2]
    C.pick(clubs.tour, first, clubs.coach("Stephen Fleming").id)
    C.undo(clubs.tour)
    w = clubs.now()
    assert (w.draft.status, w.draft.turn, w.hired, w.log) == ("paused", 0, {}, [])
    with pytest.raises(C.Refused, match="paused"):
        C.pick(clubs.tour, first, clubs.coach("Tom Moody").id)
    with pytest.raises(C.Refused, match="no pick"):
        C.undo(clubs.tour)
    C.resume(clubs.tour)
    C.pick(clubs.tour, first, clubs.coach("Tom Moody").id)
    C.pause(clubs.tour)
    C.resume(clubs.tour)
    C.finish(clubs.tour)
    assert clubs.now().draft.status == "done"


def test_it_needs_team_management(clubs):
    clubs.tour.dynamics_enabled = False
    clubs.db.commit()
    with pytest.raises(C.Refused, match="Team Management"):
        clubs.start()


def test_what_the_player_auction_left(clubs):
    from models import AuctionFranchise, AuctionSeason
    season = AuctionSeason(name="Auction", league_id=clubs.tour.league_id)
    clubs.db.add(season)
    clubs.db.flush()
    clubs.db.add_all([AuctionFranchise(season_id=season.id, name=" alpha ", purse_remaining_lakh=650), AuctionFranchise(season_id=season.id, name="Someone else")])
    clubs.db.commit()
    assert C.remaining(clubs.db, clubs.tour) == {clubs.team.id: 650 * LAKH}


def test_an_admin_changes_coaches_and_purses(clubs):
    moody = clubs.coach("Tom Moody").id
    C.save_coach(clubs.tour, moody, name="Tom Moody", kind="head", stars=3, price=3 * CR, fee=LAKH)
    C.save_coach(clubs.tour, None, name="New Man", kind="field", stars=1, price=LAKH, fee=0)
    with pytest.raises(C.Refused, match="already"):
        C.save_coach(clubs.tour, None, name="New  Man", kind="field", stars=1, price=LAKH, fee=0)
    C.remove_coach(clubs.tour, clubs.coach("New Man").id)
    C.settings(clubs.tour, grant=5 * CR, seconds=60, purses={clubs.team.id: 2 * CR})
    assert clubs.club().purse == 7 * CR and clubs.coach("Tom Moody").price == 3 * CR and clubs.now().draft.seconds == 60
    clubs.draft("Tom Moody")
    for change in (lambda: C.remove_coach(clubs.tour, moody), lambda: C.settings(clubs.tour, grant=0, seconds=60, purses={clubs.team.id: 0})):
        with pytest.raises(C.Refused, match="signed|spent"):
            change()
    assert clubs.club().purse == 4 * CR
    C.close(clubs.db, clubs.tour)
    clubs.db.commit()
    assert not C.on(clubs.db, clubs.tour) and not clubs.db.query(TournamentCoach).count() and clubs.now() is None


# ── A season ─────────────────────────────────────────────────────────

def test_a_home_match_pays_the_coaches_and_taking_it_back_pays_them_back(clubs):
    clubs.draft("Stephen Fleming")
    before = clubs.club().purse
    game = clubs.play()
    after = clubs.club()
    assert after.purse == before + 25 * LAKH + C.TV - 21 * LAKH and after.gate["match"] == game.id
    clubs.play(home=False)
    assert clubs.club().purse == after.purse + C.TV + Biz.CROWDS[0][1]       # two wins, and more than 50,000 fans
    TS.delete_tournament_match(clubs.db, game.id)
    clubs.db.commit()
    assert clubs.club().purse == before + C.TV


def test_tickets(clubs):
    clubs.draft()
    C.set_ticket(clubs.tour, clubs.team.id, 200, only=clubs.owner)
    clubs.play()
    gate = clubs.club().gate
    assert gate["ticket"] == 200 and gate["crowd"] < 25_000
    for bad in (99, True, "100", None):
        with pytest.raises(C.Refused):
            C.set_ticket(clubs.tour, clubs.team.id, bad)


def test_a_club_that_does_not_pay(clubs):
    clubs.draft("Stephen Fleming")
    clubs.db.query(Deal).filter_by(what="sign").update(dict(fee=9 * CR, price=14 * CR))
    clubs.db.commit()
    clubs.play()
    clubs.db.refresh(clubs.team)
    calm = TD.fold_team(events(clubs), DEFAULTS)[-1][1]
    assert clubs.team.morale == round(calm + C.UNPAID)
    assert C.standing(clubs.db, clubs.tour, clubs.team)[0] == "unpaid"
    from services.stats_hub import club
    from services.tournament_dynamics_config import get_config
    assert "Stephen Fleming wasn't paid" in club.path(clubs.db, clubs.team, get_config(clubs.db))[-1]["why"]
    with pytest.raises(C.Refused, match="You owe"):
        C.pay(clubs.tour, clubs.team.id, clubs.coach("Stephen Fleming").id)
    last = clubs.play(won=False)
    assert clubs.club().staff == [] and "has left" in " ".join(C.after_match(clubs.db, clubs.tour, clubs.team, [last]))
    assert C.for_match(clubs.db, clubs.tour.id, clubs.team.id) == dict(trouble=C.SHAKEN)
    C.pick(clubs.tour, clubs.everyone[1].id, clubs.coach("Stephen Fleming").id)          # another club may have him


def events(clubs):
    from models import TournamentTeamDynamicsEvent as E
    return clubs.db.query(E).filter_by(tournament_team_id=clubs.team.id).order_by(E.seq, E.id).all()


def test_paying_and_letting_go(clubs):
    clubs.draft("Stephen Fleming")
    him = clubs.coach("Stephen Fleming").id
    with pytest.raises(C.Refused, match="has been paid"):
        C.pay(clubs.tour, clubs.team.id, him)
    before = clubs.club().purse
    assert C.let_go(clubs.tour, clubs.team.id, him, only=clubs.owner) == "Stephen Fleming"
    assert clubs.club().staff == [] and clubs.club().purse == before - 21 * LAKH
    with pytest.raises(C.Refused, match="isn't with"):
        C.let_go(clubs.tour, clubs.team.id, him)


def test_coaches_let_go_by_mistake_come_back(clubs):
    """One of them has been signed by another club, and one signed again and paid for a second time."""
    tour, alpha, (_a, bravo, *_rest) = clubs.tour, clubs.team, clubs.everyone
    names = ["Stephen Fleming", "Paddy Upton", "Rahul Dravid"]
    bravo.club_purse = 20 * CR
    clubs.db.commit()
    clubs.draft(*names[:2])
    purses = [clubs.club(t).purse for t in (alpha, bravo)]
    staff = lambda team=None: {s.name: (s.price, s.fee) for s in clubs.club(team).staff}
    had = staff()
    for name in names[:2]:
        C.let_go(tour, alpha.id, clubs.coach(name).id)
    C.pick(tour, bravo.id, clubs.coach("Stephen Fleming").id)
    C.pick(tour, alpha.id, clubs.coach(names[2]).id)                 # another Head Coach in the empty place
    C.pick(tour, alpha.id, clubs.coach("Paddy Upton").id)
    gone = C.website(clubs.db, tour)["gone"]
    assert [(t.name, {r["name"].rstrip("⭐ "): r["now"] for r in rows}) for t, rows in gone] == [("Alpha", {"Stephen Fleming": "now with Bravo", "Paddy Upton": "signed again, and paid for again"})]
    back, lost = C.give_back(tour, str(alpha.id))
    assert back == names[:2] and lost == {"Bravo": ["Stephen Fleming (4 Cr back)"]}
    assert staff() == had and not staff(bravo) and [clubs.club(t).purse for t in (alpha, bravo)] == purses
    assert C.website(clubs.db, tour)["gone"] == [] and clubs.coach(names[2]).id not in clubs.now().hired
    with pytest.raises(C.Refused, match="nothing to give back"):
        C.give_back(tour, alpha.id)


def test_one_goodbye_is_undone_and_only_until_a_match(clubs):
    clubs.draft("Stephen Fleming", "Paddy Upton")
    ids = [clubs.coach(n).id for n in ("Stephen Fleming", "Paddy Upton")]
    for i in ids:
        C.let_go(clubs.tour, clubs.team.id, i)
    assert C.give_back(clubs.tour, clubs.team.id, str(ids[1])) == (["Paddy Upton"], {})
    assert [s.id for s in clubs.club().staff] == [ids[1]]
    clubs.play()
    purse = clubs.club().purse
    with pytest.raises(C.Refused, match="Alpha have played since Stephen Fleming was let go"):
        C.give_back(clubs.tour, clubs.team.id)
    assert clubs.club().purse == purse and [s.id for s in clubs.club().staff] == [ids[1]]


def test_a_goodbye_before_the_draft_is_not_undone_after_it(next_season):
    s = next_season
    s.draft("Stephen Fleming")
    tour, (alpha, _bravo) = s.go("Alpha", "Bravo")
    C.open_for(s.db, tour)
    s.db.commit()
    C.let_go(tour, alpha.id, s.then().clubs[alpha.id].staff[0].id)
    C.start(tour, random.Random(1))
    C.finish(tour)
    assert C.website(s.db, tour)["gone"] == []


def test_a_mental_coach_softens_a_defeat(clubs):
    clubs.draft("Stephen Fleming", "Paddy Upton")
    clubs.play(won=False)
    clubs.db.refresh(clubs.team)
    assert clubs.team.morale > round(TD.fold_team(events(clubs), DEFAULTS)[-1][1])


# ── In a match ───────────────────────────────────────────────────────

XI = [dict(roster_id=1, category="Batsman", bat_rating=80, bowl_rating=10, rating=80), dict(roster_id=2, category="Bowler", bowl_style="Off Spinner", bat_rating=20, bowl_rating=80, rating=80),
      dict(roster_id=3, category="Bowler", bowl_style="Fast", bat_rating=20, bowl_rating=80, rating=80), dict(roster_id=4, category="All-rounder", bowl_style="Fast", bat_rating=70, bowl_rating=70, rating=75)]


def test_each_coach_helps_his_own_players():
    of = lambda **c: TD.coach_deltas(XI, c, 1, d := {}) or d
    assert {i: d["bat"] for i, d in of(bat=1).items()} == {1: 1, 2: 0, 3: 0, 4: 1}
    assert {i: d["bowl"] for i, d in of(spin=1).items()} == {1: 0, 2: 1, 3: 0, 4: 0}
    assert {i: d["bowl"] for i, d in of(pace=1).items()} == {1: 0, 2: 0, 3: 1, 4: 1}
    assert all(d == dict(bat=.5, bowl=.5) for d in of(head=1, trouble=.5).values())


def test_the_snapshot_holds_the_coaches_inside_the_limit(clubs):
    clubs.draft("Stephen Fleming", "Michael Hussey", "Jonty Rhodes", "Paddy Upton")
    side = dict(challenge_team_id=clubs.team.challenge_team_id, xi=[dict(p) for p in XI])
    snap = TD.prepare_match_snapshot(clubs.tour.id, [side, dict(challenge_team_id=clubs.everyone[1].challenge_team_id, xi=[])])
    ours, theirs = snap["sides"]
    assert json.loads(json.dumps(snap)) and ours["rating_deltas"][1]["bat"] == pytest.approx(3 * (C.POWER["head"] + C.POWER["bat"])) and ours["fielding"] == 18 and theirs["fielding"] == 0
    assert ours["captaincy_band"]["lean"] == pytest.approx(.9 + theirs["captaincy_band"]["lean"])
    TD.apply_snapshot_to_xi(side["xi"], ours)
    assert side["xi"][0]["fielding_rating"] == 98 and side["xi"][0]["bat_rating"] == 82.55 and side["xi"][0]["card_bat_rating"] == 80
    huge = TD.build_match_snapshot(clubs.db, tournament_id=clubs.tour.id, ball_format="T20", strength="normal", sides=[dict(xi=XI, coaches=dict(bat=50, trouble=0))])
    assert max(d["bat"] for d in huge["sides"][0]["rating_deltas"].values()) <= match_power(DEFAULTS, "normal")["combined_cap"]


def test_other_tournaments_feel_nothing(world):  # noqa: F811
    assert C.world(world.db, world.tour.id) is None and C.board(world.db, world.tour) is None and C.standing(world.db, world.tour, world.team) is None
    assert C.for_match(world.db, world.tour.id, world.team.id) is None and C.after_match(world.db, world.tour, world.team, []) == [] and C.ticking(world.db) == []
    with pytest.raises(C.Refused, match="doesn't use"):
        C.pick(world.tour, world.team.id, 1)


def test_a_team_that_is_removed_leaves_the_draft_too(clubs):
    clubs.start()
    first = clubs.now().order[0]
    C.pick(clubs.tour, first, clubs.coach("Stephen Fleming").id)
    C.sign_sponsor(clubs.tour, first, "safe")
    clubs.db.execute(text("PRAGMA foreign_keys=ON"))
    for game in clubs.db.query(F).filter(F.tournament_id == clubs.tour.id, (F.team1_id == first) | (F.team2_id == first)):
        clubs.db.delete(game)
    clubs.db.flush()
    clubs.db.execute(text("DELETE FROM tournament_club_deals WHERE tournament_team_id = :t"), dict(t=first))
    clubs.db.execute(text("DELETE FROM tournament_teams WHERE id = :t"), dict(t=first))
    clubs.db.commit()
    while (w := clubs.now()).draft.status == "live":
        C.board(clubs.db, clubs.tour)
        assert C.on_turn(w) != first
        C.skip(clubs.tour, C.on_turn(w))
    assert first not in clubs.now().clubs and "Stephen Fleming" in {c.name for c in clubs.now().coaches.values()}


def test_a_result_taken_back_never_leaves_two_coaches_of_one_kind():
    head = coach(1, price=CR, fee=20 * CR)
    left = [signing(head), game(1), game(2)]                                            # unpaid twice: he leaves
    assert C.fold(5 * CR, left).staff == []
    back = (5, "sign", coach(1, price=CR, fee=LAKH), CR, LAKH)
    again = C.fold(5 * CR, [signing(head), game(1), back])                              # match 2 was taken back
    assert [(s.id, s.fee) for s in again.staff] == [(1, 20 * CR)]
    assert [b["what"] for b in again.book].count("sign") == 1                           # and he isn't paid for twice
    other = C.fold(5 * CR, [signing(head), game(1), (5, "sign", coach(2), 4 * CR, LAKH)])
    assert [s.id for s in other.staff] == [2]


def test_the_club_on_the_clock_is_removed(clubs):
    clubs.start()
    first, second = clubs.now().order[:2]
    for game in clubs.db.query(F).filter(F.tournament_id == clubs.tour.id, (F.team1_id == first) | (F.team2_id == first)):
        clubs.db.delete(game)
    clubs.db.flush()
    clubs.db.execute(text("DELETE FROM tournament_teams WHERE id = :t"), dict(t=first))
    clubs.db.commit()
    assert C.on_turn(clubs.now()) is None and C.board(clubs.db, clubs.tour)["turn"] is None
    with pytest.raises(C.Refused, match="next club"):
        C.pick(clubs.tour, second, clubs.coach("Tom Moody").id)
    assert C.tick(clubs.tour.id)                                                        # at once, not when its time is up
    assert C.on_turn(clubs.now()) == second and not C.tick(clubs.tour.id)


def test_nobody_is_let_go_on_credit(clubs):
    clubs.draft("Stephen Fleming")
    clubs.db.query(Deal).filter_by(what="sign").update(dict(fee=9 * CR, price=14 * CR))
    clubs.db.commit()
    clubs.play()
    him = clubs.club().staff[0]
    assert him.owed == 9 * CR > clubs.club().purse
    with pytest.raises(C.Refused, match="costs 9 Cr"):
        C.let_go(clubs.tour, clubs.team.id, him.id, only=clubs.owner)
    assert clubs.club().staff[0].owed == 9 * CR


def test_a_coach_who_is_removed_leaves_the_lists(clubs):
    moody, pant = clubs.coach("Tom Moody").id, clubs.coach("Stephen Fleming").id
    C.wish(clubs.tour, clubs.team.id, [moody, pant])
    C.remove_coach(clubs.tour, moody)
    assert C.wishes(clubs.club().team) == [pant]
    C.wish(clubs.tour, clubs.team.id, [pant])


def test_taking_a_pick_back_gives_the_morale_back(clubs):
    clubs.draft("Stephen Fleming")
    clubs.db.query(Deal).filter_by(what="sign", tournament_team_id=clubs.team.id).update(dict(fee=9 * CR, price=14 * CR))
    clubs.db.commit()
    game = clubs.play()
    morale = lambda: (clubs.db.expire_all(), clubs.db.get(TournamentTeam, clubs.team.id).morale)[1]
    angry = morale()
    assert clubs.club().games[game.id]["unpaid"]
    while clubs.club().staff:
        C.from_website(clubs.db, clubs.tour, dict(do="undo"))
    assert morale() == round(TD.fold_team(events(clubs), DEFAULTS, TD.coach_moods(clubs.db, clubs.team))[-1][1]) > angry


def test_morale_follows_what_an_admin_changes(clubs, monkeypatch):
    clubs.draft("Stephen Fleming")
    clubs.db.query(Deal).filter_by(what="sign").update(dict(fee=9 * CR, price=14 * CR))
    clubs.db.commit()
    first, second = clubs.play(), clubs.play()
    morale = lambda: (clubs.db.expire_all(), clubs.db.get(TournamentTeam, clubs.team.id).morale)[1]
    folded = lambda: round(TD.fold_team(events(clubs), DEFAULTS, TD.coach_moods(clubs.db, clubs.team))[-1][1])
    assert morale() == folded() and clubs.club().games[second.id]["left"]
    TS.delete_tournament_match(clubs.db, first.id)                                      # the second is now the first he isn't paid for
    clubs.db.commit()
    assert clubs.club().games[second.id]["unpaid"] and morale() == folded()
    angry = morale()
    C.from_website(clubs.db, clubs.tour, dict(do="settings", grant="100", seconds="90"))
    clubs.db.commit()
    assert not clubs.club().games[second.id]["unpaid"] and morale() == folded() > angry
    C.from_website(clubs.db, clubs.tour, dict(do="settings", grant="10", seconds="90"))
    clubs.db.commit()
    assert morale() == angry
    for do in ("settings", "off"):                                                          # both are saved, or neither
        with monkeypatch.context() as broken, pytest.raises(ZeroDivisionError):
            broken.setattr(TD, "refresh_morale", lambda *a: 1 / 0)
            C.from_website(clubs.db, clubs.tour, dict(do=do, grant="100", seconds="90"))
        clubs.db.rollback()
        assert clubs.now().draft.grant == 10 * CR and clubs.club().games[second.id]["unpaid"] and morale() == angry
    C.from_website(clubs.db, clubs.tour, dict(do="off"))
    clubs.db.commit()
    assert clubs.now() is None and morale() == round(TD.fold_team(events(clubs), DEFAULTS)[-1][1]) > angry


def test_a_match_abandoned_after_some_play_costs_nothing(clubs):
    clubs.draft("Stephen Fleming")
    before = clubs.club().purse
    game = clubs.play()
    TS.delete_tournament_match(clubs.db, game.id)
    TS.record_manual_result(clubs.db, game.id, inn1_runs=60, inn1_wickets=2, inn1_overs="8", inn2_runs=0, inn2_wickets=0, inn2_overs="0", winner_slot="no_result")
    clubs.db.commit()
    assert clubs.db.get(F, game.id).inn1_balls and clubs.club().purse == before and clubs.club().gate is None


# ── The next season ──────────────────────────────────────────────────

def test_a_coach_who_stayed_costs_nothing_and_his_debt_stays_too():
    kept = (0, "keep", coach(1), 4 * CR, 21 * LAKH)
    club = C.fold(CR, [kept, (0, "owe", 1, 21 * LAKH)])
    assert club.purse == CR and club.book == [] and club.staff[0].kept and club.staff[0].owed == 21 * LAKH
    assert C.power(club)["trouble"] == C.ANGRY                                          # angry until he is paid
    assert C.fold(CR, [kept, (0, "owe", 1, 21 * LAKH), game(1)]).staff[0].owed == 0      # the first home match pays both
    assert C.fold(0, [(0, "keep", coach(1), 4 * CR, 9 * CR), (0, "owe", 1, 9 * CR), game(1)]).staff == []


def test_a_sponsor_who_stayed_can_be_changed_until_the_first_match():
    stayed, other = (0, "sponsor", "win", 3), (0, "sponsor", "safe", None)
    assert C.fold(0, [stayed], 7).sponsor["name"] == Biz.SPONSORS["win"][3]               # whatever this season's offers are called
    assert C.fold(0, [stayed, other], 7).sponsor["key"] == "safe"
    assert C.fold(0, [stayed, game(1), other], 7).sponsor["key"] == "win"
    assert C.fold(0, [stayed, other, (0, "sponsor", "stage", None)], 7).sponsor["key"] == "safe"     # the new one is for the season


@pytest.fixture
def next_season(clubs):
    """``go(names)``: the league's next season with these teams, before clubs and coaches are on."""
    from models import LeagueSeason, LeagueSeries, Tournament
    db = clubs.db
    series = LeagueSeries(name="The League")
    db.add(series)
    db.flush()
    db.add(LeagueSeason(series_id=series.id, season_no=1, tournament_id=clubs.tour.id))
    db.commit()

    def go(*names):
        tour = Tournament(name="Season two", kind="challenge", status="active", dynamics_enabled=True, dynamics_strength="normal")
        db.add(tour)
        db.flush()
        db.add(LeagueSeason(series_id=series.id, season_no=2, tournament_id=tour.id))
        teams = [TournamentTeam(tournament_id=tour.id, name=n, owner_tg_id=500 + i, sort_order=i) for i, n in enumerate(names)]
        db.add_all(teams)
        db.commit()
        clubs.next = tour
        clubs.then = lambda: (db.expire_all(), C.world(db, tour.id))[1]
        return tour, teams
    clubs.go = go
    return clubs


def test_a_returning_season_gains_extra_coaches_without_restoring_removed_defaults(next_season):
    s = next_season
    s.draft("Stephen Fleming")
    for name in ("Charlotte Edwards", "Jhulan Goswami", "Mugdha Bavare", "John Davison"):
        C.remove_coach(s.tour, s.coach(name).id)
    C.save_coach(s.tour, s.coach("Kristen Beams").id, name="Kristen Beams", kind="spin", stars=2, price=75 * LAKH, fee=6 * LAKH)
    tour, (team,) = s.go("Alpha")
    assert C.open_for(s.db, tour) == (1, 0)
    s.db.commit()
    w = s.then()
    coaches = {c.name: c for c in w.coaches.values()}
    assert len(coaches) == 109 and "John Davison" not in coaches
    assert {"Charlotte Edwards", "Jhulan Goswami", "Mugdha Bavare"} <= coaches.keys()
    assert (coaches["Kristen Beams"].stars, coaches["Kristen Beams"].price, coaches["Kristen Beams"].fee) == (2, 75 * LAKH, 6 * LAKH)
    assert [c.name for c in w.clubs[team.id].staff] == ["Stephen Fleming"]
    assert len(s.now().coaches) == 106


def test_coaches_and_sponsors_stay_with_their_club(next_season):
    s = next_season
    s.draft("Stephen Fleming", "Michael Hussey")
    C.sign_sponsor(s.tour, s.team.id, "stage")
    C.pick(s.tour, s.everyone[3].id, s.coach("Ashish Nehra").id)
    C.save_coach(s.tour, s.coach("Lasith Malinga").id, name="Lasith Malinga", kind="pace", stars=2, price=7 * LAKH, fee=LAKH)
    C.settings(s.tour, grant=12 * CR, seconds=45, purses={})
    s.play()
    before = s.club()
    tour, (new, alpha) = s.go("Brand New", " ALPHA ")
    assert C.website(s.db, tour)["before"] == s.tour.name
    assert C.open_for(s.db, tour) == (2, 1)
    s.db.commit()
    w = s.then()
    club = w.clubs[alpha.id]
    assert [(c.name, c.kept, c.price, c.fee) for c in club.staff] == [(c.name, True, c.price, c.fee) for c in before.staff] and len(club.staff) == 2
    assert club.sponsor["name"] == before.sponsor["name"] and club.sponsor["key"] == "stage"
    assert club.purse == club.opening == 12 * CR and club.book == [] and not club.marks and w.draft.seconds == 45     # money starts again
    assert not w.clubs[new.id].staff and w.clubs[new.id].sponsor is None
    free = {c.name: c for c in C.free(w)}
    assert "Ashish Nehra" in free and "Stephen Fleming" not in free and free["Lasith Malinga"].price == 7 * LAKH and len(w.coaches) == 110
    C.start(tour, random.Random(1))
    kinds = {c.kind for c in C.options(s.then(), alpha.id)}
    assert kinds == {"pace", "spin", "field", "mental"}                                 # only the free places
    with pytest.raises(C.Refused, match="is with"):
        C._sign(N(w=s.then()), new.id, next(c for c in w.coaches.values() if c.name == "Stephen Fleming"))


def test_what_is_owed_comes_along(next_season):
    s = next_season
    s.draft("Stephen Fleming")
    fee = s.coach("Stephen Fleming").fee
    s.db.query(Deal).filter_by(what="sign").update({"fee": 90 * CR})
    s.db.commit()
    s.play()
    assert s.club().staff[0].owed == 90 * CR != fee
    tour, (alpha, _b) = s.go("Alpha", "Bravo")
    C.open_for(s.db, tour)
    s.db.commit()
    assert s.then().clubs[alpha.id].staff[0].owed == 90 * CR
    assert C.standing(s.db, tour, alpha)[0] == "unpaid"
    C.settings(tour, grant=100 * CR, seconds=90, purses={})
    C.pay(tour, alpha.id, s.then().clubs[alpha.id].staff[0].id)                          # already before the draft
    assert s.then().clubs[alpha.id].purse == 10 * CR


def test_an_owner_makes_room_before_the_draft(next_season):
    s = next_season
    s.draft("Stephen Fleming")
    C.sign_sponsor(s.tour, s.team.id, "win")
    tour, (alpha, bravo) = s.go("Alpha", "Bravo")
    C.open_for(s.db, tour)
    s.db.commit()
    assert C.standing(s.db, tour, alpha) == ("setup", "The coach draft is coming. Your purse: 10 Cr. 1 of your coaches stayed from last season. Make a list for the free places.")
    fleming = s.then().clubs[alpha.id].staff[0].id
    assert C.let_go(tour, alpha.id, fleming, only=500) == "Stephen Fleming"
    assert C.desk(s.db, tour, alpha)["mine"]["offers"]
    C.sign_sponsor(tour, alpha.id, "safe")
    assert s.then().clubs[alpha.id].sponsor["key"] == "safe" and C.desk(s.db, tour, alpha)["mine"]["offers"] == []
    with pytest.raises(C.Refused, match="for this season"):
        C.sign_sponsor(tour, alpha.id, "win")
    C.start(tour, random.Random(1))
    first = C.on_turn(s.then())
    C.pick(tour, first, fleming)                                                        # free for everyone now
    C.finish(tour)
    C.undo(tour)                                                                        # what was done before the draft doesn't stop this
    assert fleming not in s.then().hired and s.then().clubs[alpha.id].sponsor["key"] == "safe"


def test_clubs_are_matched_the_surest_way(next_season):
    from models import AuctionFranchise, AuctionSeason, LeagueSeason
    s = next_season
    s.draft("Stephen Fleming")
    C.pick(s.tour, s.everyone[1].id, s.coach("Ashish Nehra").id)
    tour, (kings, alpha, twin) = s.go("Kings", "Alpha", "Bravo XI")
    auction = AuctionSeason(name="Two")
    s.db.add(auction)
    s.db.flush()
    s.db.query(LeagueSeason).filter_by(tournament_id=tour.id).one().auction_season_id = auction.id
    s.db.add(AuctionFranchise(season_id=auction.id, name="Kings", previous_team_id=s.everyone[1].challenge_team_id))     # Bravo has a new name
    s.db.commit()
    C.open_for(s.db, tour)
    s.db.commit()
    assert {i: [c.name for c in club.staff] for i, club in s.then().clubs.items()} == {kings.id: ["Ashish Nehra"], alpha.id: ["Stephen Fleming"], twin.id: []}


def test_an_admin_can_start_without_last_season(next_season):
    s = next_season
    s.draft("Stephen Fleming")
    tour, (alpha, _b) = s.go("Alpha", "Bravo")
    assert C.from_website(s.db, tour, {"do": "on"}).startswith("Clubs have a purse now. Clubs kept 1 coach from last season.")
    s.db.commit()
    kept = s.then().clubs[alpha.id].staff[0].id
    assert C.website(s.db, tour)["kept"] == 1
    assert next(r for r in C.website(s.db, tour)["coaches"] if r["c"].id == kept)["fixed"]
    with pytest.raises(C.Refused):
        C.remove_coach(tour, kept)
    C.close(s.db, tour)
    s.db.commit()
    C.settings(s.tour, grant=12 * CR, seconds=45, purses={})
    C.from_website(s.db, tour, {"do": "on", "fresh": "1"})
    s.db.commit()
    w = s.then()
    assert not w.hired and not w.deals and len(w.coaches) == 110 and (w.draft.grant, w.draft.seconds) == (C.GRANT, C.SECONDS) == (10 * CR, 90)     # as the website says


def test_a_sponsor_can_not_be_changed_while_the_first_match_is_on(next_season):
    s = next_season
    s.draft("Stephen Fleming")
    C.sign_sponsor(s.tour, s.team.id, "safe")
    tour, (alpha, bravo) = s.go("Alpha", "Bravo")
    C.open_for(s.db, tour)
    s.db.add(F(tournament_id=tour.id, team1_id=bravo.id, team2_id=alpha.id, status="live"))
    s.db.commit()
    assert C.desk(s.db, tour, alpha)["mine"]["offers"] == [] and not s.then().clubs[alpha.id].form
    with pytest.raises(C.Refused, match="for this season"):
        C.sign_sponsor(tour, alpha.id, "win")
    assert C.sign_sponsor(tour, bravo.id, "win")                                         # had none: from now on, as before


def test_last_season_is_read_behind_its_lock(next_season, monkeypatch):
    s, order, real = next_season, [], C.world
    s.draft("Stephen Fleming")
    tour, _teams = s.go("Alpha", "Bravo")
    from sqlalchemy.orm import Query
    lock = Query.with_for_update
    monkeypatch.setattr(Query, "with_for_update", lambda q, *a, **k: (order.append("lock"), lock(q, *a, **k))[1])
    monkeypatch.setattr(C, "world", lambda *a: (order.append("read"), real(*a))[1])
    C.open_for(s.db, tour)
    assert order[:2] == ["lock", "read"]


def test_a_league_without_coaches_stays_without(next_season):
    s = next_season
    C.close(s.db, s.tour)
    tour, _teams = s.go("Alpha", "Bravo")
    assert C.last_season(s.db, tour) is None and C.website(s.db, tour)["before"] is None
    assert C.open_for(s.db, tour) == (0, 0)


# ── Counters ─────────────────────────────────────────────────────────

@pytest.fixture
def fight(clubs):
    """The draft is on, others can counter, and the first club has picked a Head Coach for 4 crore."""
    db, tour = clubs.db, clubs.tour
    C.settings(tour, grant=20 * CR, seconds=90, purses={}, counter=20)
    clubs.start()
    clubs.picker = C.on_turn(clubs.now())
    clubs.others = [t.id for t in clubs.everyone if t.id != clubs.picker]
    clubs.fleming = clubs.coach("Stephen Fleming")

    def late():
        db.query(TournamentCoachDraft).update(dict(ends_at=datetime.utcnow() - timedelta(seconds=1)))
        db.commit()
        assert C.tick(tour.id)
        return clubs.now()
    clubs.late = late
    return clubs


def test_the_highest_price_gets_the_coach(fight):
    tour, (one, two, _three) = fight.tour, fight.others
    C.pick(tour, fight.picker, fight.fleming.id)
    w = fight.now()
    assert w.bid.c == fight.fleming.id and not w.hired and w.draft.turn == 0 and 15 < (w.draft.ends_at - datetime.utcnow()).total_seconds() <= 20
    for wrong in (4 * CR, 4 * CR + 24 * LAKH, "5", True, 5 * CR + 1, 99 * CR):
        with pytest.raises(C.Refused):
            C.counter(tour, one, wrong)
    with pytest.raises(C.Refused, match="your own offer"):
        C.counter(tour, fight.picker, 5 * CR)
    C.counter(tour, one, 5 * CR)
    C.counter(tour, two, 6 * CR)
    C.counter(tour, fight.picker, 7 * CR)                                               # the club that picked him answers
    C.counter(tour, one, 8 * CR)
    with pytest.raises(C.Refused, match="on the table"):
        C.pick(tour, fight.picker, fight.coach("Tom Moody").id)
    with pytest.raises(C.Refused, match="on the table"):
        C.skip(tour, fight.picker)
    before = w.clubs[one].purse
    w = fight.late()
    assert w.hired == {fight.fleming.id: one} and w.clubs[one].purse == before - 8 * CR and w.clubs[one].staff[0].price == 8 * CR
    assert C.on_turn(w) == fight.picker and w.draft.turn == 0 and w.bid is None and w.clubs[fight.picker].purse == w.clubs[fight.picker].opening
    assert 80 < (w.draft.ends_at - datetime.utcnow()).total_seconds() <= 90              # and picks again, with all its time
    C.pick(tour, fight.picker, fight.coach("Tom Moody").id)
    w = fight.late()
    assert w.hired[fight.coach("Tom Moody").id] == fight.picker and w.draft.turn == 1
    assert C.counters(w, one) == C.counters(w, two) == 1 and C.counters(w, fight.picker) == 0


def test_a_price_in_parts_of_a_lakh(fight):
    """An admin can set 400.5 lakh. What clubs are offered is whole, and can be paid."""
    from handlers.stats_coaches import turn_rows
    s, tour = fight, fight.tour
    s.db.query(TournamentCoach).filter_by(id=s.fleming.id).update(dict(price=4005 * LAKH // 10))
    s.db.commit()
    mine = [b.callback_data for row in turn_rows(s.now(), f"p{s.fleming.id}") for b in row if "-" in b.callback_data]
    assert mine and int(mine[0].split("-")[1].split(":")[0]) == 451
    C.pick(tour, s.picker, s.fleming.id)
    w = s.now()
    assert C.board(s.db, tour)["bid"]["least"] == 426 * LAKH and turn_rows(w)[0][0].callback_data.startswith("co:c426:")
    with pytest.raises(C.Refused, match="at least 4.26 Cr"):
        C.counter(tour, s.others[0], 425 * LAKH)
    C.counter(tour, s.others[0], C.least(w.bid))


def test_a_club_names_its_own_price(fight):
    tour = fight.tour
    for wrong, why in ((3 * CR, "at least"), (99 * CR, "only"), (4 * CR + 1, "crore")):
        with pytest.raises(C.Refused, match=why):
            C.pick(tour, fight.picker, fight.fleming.id, price=wrong)
    C.pick(tour, fight.picker, fight.fleming.id, price=6 * CR)
    with pytest.raises(C.Refused, match="at least 6.25 Cr"):
        C.counter(tour, fight.others[0], 6 * CR)
    w = fight.late()
    assert w.clubs[fight.picker].staff[0].price == 6 * CR and w.log[-1]["p"] == 6 * CR
    for team in (C.on_turn(w), *[None] * 3):                                            # Head Coaches for the others
        C.pick(tour, C.on_turn(fight.now()), C.options(fight.now(), C.on_turn(fight.now()))[0].id) if team else None
    C.finish(tour)
    assert len(fight.now().hired) == 2                                                  # the one on the table was signed too


def test_a_coach_nobody_can_counter_is_signed_at_once(fight):
    tour = fight.tour
    for _ in range(4):
        C.pick(tour, C.on_turn(fight.now()), next(c for c in C.options(fight.now(), C.on_turn(fight.now())) if c.stars == 3).id)
        fight.late()
    team = C.on_turn(fight.now())
    small = next(c for c in C.options(fight.now(), team) if c.stars == 1)
    C.pick(tour, team, small.id)
    assert fight.now().bid.c == small.id                                                # every kind, and one star too
    C.undo(tour)
    C.settings(tour, grant=20 * CR, seconds=90, purses={t.id: 0 for t in fight.everyone}, counter=0)
    C.resume(tour)
    with pytest.raises(C.Refused, match="Nobody can counter"):
        C.pick(tour, team, small.id, price=small.price + CR)
    C.pick(tour, team, small.id)
    assert fight.now().bid is None and fight.now().hired[small.id] == team
    C.times(tour, counter=20)
    fight.db.query(Deal).filter(Deal.tournament_team_id != C.on_turn(fight.now())).update(dict(price=20 * CR))      # nobody else has money
    fight.db.commit()
    big = next(c for c in C.options(fight.now(), C.on_turn(fight.now())) if c.stars == 3)
    C.pick(tour, C.on_turn(fight.now()), big.id)
    assert fight.now().bid is None and big.id in fight.now().hired


def test_sold_at_once_when_nobody_else_wants_him(fight):
    tour, (one, two, three) = fight.tour, fight.others
    C.times(tour, counter=3600)
    with pytest.raises(C.Refused, match="no coach on the table"):
        C.decline(tour, one)
    C.pick(tour, fight.picker, fight.fleming.id)
    n = fight.now().bid.n
    assert sorted(C.waiting(fight.now())) == sorted(fight.others)
    with pytest.raises(C.Refused, match="your own offer"):
        C.decline(tour, fight.picker)
    with pytest.raises(C.Refused, match="Too late"):
        C.decline(tour, one, n=n + 1)
    assert len(C.decline(tour, one, n=n)) == 2 and len(C.decline(tour, one, n=n)) == 2 and len(C.decline(tour, two, n=n)) == 1
    ends = fight.now().draft.ends_at
    assert ends - datetime.utcnow() > timedelta(minutes=59)                             # saying no doesn't move the clock
    C.counter(tour, one, 5 * CR, n=n)                                                   # they changed their mind
    w = fight.now()
    assert w.bid.out == [two] and sorted(C.waiting(w)) == sorted([fight.picker, three])
    C.decline(tour, three)
    assert C.decline(tour, fight.picker) == []
    w = fight.now()
    assert w.bid is None and w.hired == {fight.fleming.id: one} and C.on_turn(w) == fight.picker and w.draft.turn == 0


def test_an_admin_sells_him_now(fight):
    tour = fight.tour
    C.times(tour, counter=3600)
    with pytest.raises(C.Refused, match="no coach on the table"):
        C.sell(tour)
    C.pick(tour, fight.picker, fight.fleming.id)
    n = fight.now().bid.n
    with pytest.raises(C.Refused, match="Too late"):
        C.sell(tour, n=n + 1)
    C.pause(tour)
    with pytest.raises(C.Refused, match="paused"):
        C.sell(tour, n=n)
    C.resume(tour)
    coach, club, price = C.sell(tour, n=str(n))
    w = fight.now()
    assert (coach.name, club, price) == ("Stephen Fleming", w.clubs[fight.picker].team.name, 4 * CR)
    assert w.hired == {fight.fleming.id: fight.picker} and w.draft.turn == 1 and w.bid is None


def test_a_last_offer_wins_at_once_when_no_club_is_left(fight):
    tour, (one, two, three) = fight.tour, fight.others
    C.pick(tour, fight.picker, fight.fleming.id)
    C.decline(tour, two)
    C.decline(tour, three)
    C.counter(tour, one, fight.now().clubs[fight.picker].purse)                         # the club that picked him can't go higher
    assert fight.now().hired == {fight.fleming.id: one}


def test_two_picks_of_others_in_a_draft(fight):
    tour, raider = fight.tour, C.on_turn(fight.now(), 3)
    for n in range(2):
        C.pick(tour, C.on_turn(fight.now()), C.options(fight.now(), C.on_turn(fight.now()))[0].id)
        C.counter(tour, raider, 5 * CR)
        C.counter(tour, C.on_turn(fight.now()), 6 * CR)
        assert fight.late().draft.turn == n + 1
    assert C.counters(fight.now(), raider) == 2
    third = C.on_turn(fight.now())
    pick = C.options(fight.now(), third)[0]
    w = fight.now()
    w.bid = N(n=1, c=pick.id, p=pick.price, t=third, o=third, x=[])
    assert "countered 2 picks" in C.no_counter(w, raider)
    w.bid.x = [raider]
    assert C.no_counter(w, raider) is None                                              # one that is going on can be finished
    C.pick(tour, third, pick.id)
    assert fight.now().bid is None and fight.now().hired[pick.id] == third              # the others have a Head Coach: no waiting


def test_a_counter_is_taken_back_step_by_step(fight):
    tour, raider = fight.tour, fight.others[0]
    C.pick(tour, fight.picker, fight.fleming.id)
    C.counter(tour, raider, 5 * CR)
    C.pause(tour)
    with pytest.raises(C.Refused, match="paused"):
        C.counter(tour, raider, 6 * CR)
    C.resume(tour)
    fight.late()
    C.pick(tour, fight.picker, fight.coach("Tom Moody").id)
    C.undo(tour)                                                                        # the one on the table
    w = fight.now()
    assert w.bid is None and w.draft.status == "paused" and set(w.hired) == {fight.fleming.id}
    C.undo(tour)                                                                        # and the one that was won
    w = fight.now()
    assert not w.hired and w.draft.turn == 0 and C.counters(w, raider) == 0 and w.clubs[raider].purse == w.clubs[raider].opening
    C.resume(tour)
    C.pick(tour, fight.picker, fight.fleming.id)
    assert fight.late().hired == {fight.fleming.id: fight.picker}


def test_a_club_that_is_removed_leaves_the_table(fight):
    tour, raider = fight.tour, fight.others[0]
    C.pick(tour, fight.picker, fight.fleming.id)
    n = fight.now().bid.n
    C.counter(tour, raider, 5 * CR, n=n)
    fight.db.query(Deal).filter_by(tournament_team_id=raider).delete()
    fight.db.delete(fight.db.get(TournamentTeam, raider))
    fight.db.commit()
    assert C.tick(tour.id)
    w = fight.now()
    assert w.bid is None and w.draft.bid_json is None and C.on_turn(w) == fight.picker and not w.hired
    C.pick(tour, fight.picker, fight.fleming.id)
    with pytest.raises(C.Refused, match="Too late"):
        C.counter(tour, fight.others[1], 5 * CR, n=n)                                   # an old button
    with pytest.raises(C.Refused, match="at this moment"):
        C.remove_coach(tour, fight.fleming.id)


def test_reading_a_price():
    assert [C.rupees(x) for x in ("5", "5.25 cr", "21cr", "550 lakh", "50l", "", "x", "5.255", "-5", "1e3", None)] == [5 * CR, 525 * LAKH, 21 * CR, 550 * LAKH, 50 * LAKH, None, None, None, None, None, None]


# ── Every club starts the season with the same ───────────────────────

@pytest.fixture
def even(clubs):
    C.settings(clubs.tour, grant=10 * CR, start=50 * LAKH, seconds=90, purses={}, counter=0)
    clubs.purses = lambda: {c.purse for c in clubs.now().clubs.values()}
    return clubs


def test_new_clubs_get_it_unless_an_admin_says_no(next_season):
    s = next_season
    assert s.now().draft.season_purse == 0
    s.db.query(TournamentCoachDraft).update({"season_purse": None})     # an older tournament that nobody asked
    s.db.commit()
    tour, _teams = s.go("Alpha", "Bravo")
    C.open_for(s.db, tour)
    s.db.commit()
    assert s.then().draft.season_purse == C.START == 3 * CR and s.then().draft.season_at is None


def test_when_the_draft_is_over_every_purse_is_the_same(even):
    assert even.purses() == {11 * CR, 12 * CR, 13 * CR, 14 * CR}         # to draft with
    even.draft("Stephen Fleming", "Dale Steyn")
    club = even.club()
    assert even.purses() == {50 * LAKH} and len(club.staff) == 2 and even.now().draft.season_at
    assert [b["what"] for b in club.book] == ["sign", "sign", "season"] and club.book[-1]["purse"] == 50 * LAKH
    assert C.board(even.db, even.tour)["start"] == 50 * LAKH
    assert "50 lakh" in C.standing(even.db, even.tour, even.team)[1]
    with pytest.raises(C.Refused, match="you have 50 lakh"):
        C.pick(even.tour, even.team.id, even.coach("Michael Hussey").id)
    C.add_seats(even.tour, even.team.id)
    assert even.club().purse == 10 * LAKH
    even.play()                                                         # the fees are 21 and 10
    assert even.club().purse == 10 * LAKH + C.crowd(0, 100, seats=45_000) * 100 + C.TV - 31 * LAKH


def test_taking_a_pick_back_gives_the_draft_money_back(even):
    even.draft("Stephen Fleming")
    C.undo(even.tour)
    w = even.now()
    assert w.draft.season_at is None and w.clubs[even.team.id].purse >= 10 * CR and w.draft.status == "paused"
    C.finish(even.tour)
    assert even.purses() == {50 * LAKH}


def test_an_admin_changes_it_later(even):
    even.draft("Stephen Fleming")
    even.play()
    was, since = even.club().purse, even.now().draft.season_at
    C.settings(even.tour, grant=10 * CR, start=80 * LAKH, seconds=90, purses={})
    assert even.club().purse == was + 30 * LAKH and even.now().draft.season_at == since
    C.settings(even.tour, grant=10 * CR, start=0, seconds=90, purses={})                 # off: what the draft left them
    assert even.club().purse == 14 * CR - 4 * CR + 28 * LAKH - 21 * LAKH
    even.db.query(TournamentCoachDraft).update({"season_at": None})
    even.db.commit()
    C.settings(even.tour, grant=10 * CR, start=70 * LAKH, seconds=90, purses={})         # on for the first time, long after the draft
    assert even.purses() == {70 * LAKH}
    C.settings(even.tour, grant=10 * CR, seconds=90, purses={})                          # not asked: it stays
    assert even.now().draft.season_purse == 70 * LAKH
    with pytest.raises(C.Refused, match="1,000 crore"):
        C.settings(even.tour, grant=0, start=-1, seconds=90, purses={})


def test_tournaments_from_before_get_it_once(clubs):
    import database
    clubs.draft("Stephen Fleming")
    old = lambda: (clubs.db.query(TournamentCoachDraft).update({"season_purse": None, "season_at": None}), clubs.db.commit())
    old()
    assert len({c.purse for c in clubs.now().clubs.values()}) == 4
    database._same_purse_for_every_club()
    assert {c.purse for c in clubs.now().clubs.values()} == {3 * CR}
    since = clubs.now().draft.season_at
    assert abs(datetime.utcnow() - since) < timedelta(seconds=30)
    clubs.play()
    after = clubs.club().purse
    database._same_purse_for_every_club()
    assert clubs.now().draft.season_at == since and clubs.club().purse == after
    old()                                                               # it has begun: its money stays
    database._same_purse_for_every_club()
    assert clubs.now().draft.season_purse is None and clubs.club().purse > 9 * CR


def test_the_website_asks_for_it(clubs):
    assert C.from_website(clubs.db, clubs.tour, {"do": "settings", "grant": "10", "start": "3", "seconds": "90", "counter": "0"}) == "Purses saved."
    assert clubs.now().draft.season_purse == 3 * CR and C.website(clubs.db, clubs.tour)["start"] == "3 Cr"
