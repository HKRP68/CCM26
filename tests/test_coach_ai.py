"""The AI finishes the coach draft (``services.coach_ai``): every kind for every club, by need and purse; the button, the command, the posts."""
import asyncio
import random
from types import SimpleNamespace as N

import pytest

from test_club_coaches import CR, LAKH, clubs, fight  # noqa: F401  (fixtures)
from test_club_coaches_hq import desk  # noqa: F401
from test_franchise_club_drafts import ADMIN, GROUP, cup, send, tap  # noqa: F401
from test_pitch_draft import grounds  # noqa: F401
from test_team_sheet import empty, world  # noqa: F401
from handlers import franchise_club_drafts as H
from models import TournamentClubDeal as Deal, TournamentCoach
from services import club_coaches as C, coach_ai as AI
from services.stats_hub import coach_desk as D

ALL = set(C.KINDS)


def kinds(club):
    return {s.kind for s in club.staff}


def catalogue():
    out = []
    for names in (C.NAMES, C.EXTRA_NAMES):
        for kind, by in names.items():
            for stars, some in enumerate(by, 1):
                for name in filter(None, some.split(", ")):
                    price, fee = C.cost(kind, stars)
                    if name not in {c.name for c in out}:
                        out.append(N(id=len(out) + 1, name=name, kind=kind, stars=stars, price=price, fee=fee))
    return out


def team(purse, *, missing=tuple(C.KINDS), needs=AI.USUAL, wishes=(), home=7, income=20 * CR):
    return N(purse=purse, missing=list(missing), worth=AI.worth(*needs), wishes=list(wishes), home=home, same=False, spare=purse + income)


def spent(staff):
    return sum(c.price for c in staff.values())


# ── The plan ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("seed", range(6))
def test_fifteen_clubs_all_get_six_kinds_within_their_purse(seed):
    rng = random.Random(seed)
    some = {i: team(rng.randrange(10 * CR, 30 * CR, LAKH), home=rng.choice((7, 14)), income=rng.randrange(0, 20 * CR)) for i in range(1, 16)}
    got = AI.plan(some, catalogue(), rng.sample(sorted(some), 15))
    assert all(set(staff) == ALL and all(c.kind == k for k, c in staff.items()) for staff in got.values())
    ids = [c.id for staff in got.values() for c in staff.values()]
    assert len(ids) == len(set(ids)) == 90
    assert all(spent(staff) <= some[i].purse for i, staff in got.items())


def test_a_small_purse_gets_the_cheap_ones_and_a_big_one_better_ones():
    some = {1: team(4 * CR), 2: team(40 * CR), 3: team(9 * CR)}
    got = AI.plan(some, catalogue(), [2, 3, 1])
    stars = {i: sum(c.stars for c in staff.values()) for i, staff in got.items()}
    assert set(got[1]) == ALL and spent(got[1]) == 4 * CR and stars[1] == 6
    assert stars[1] < stars[3] < stars[2] == 18


def test_poor_clubs_come_first_for_the_cheap_ones():
    """More clubs than one-star coaches: who can pay more takes the dearer ones."""
    some = {i: team((4 if i > 11 else 14) * CR) for i in range(1, 16)}
    got = AI.plan(some, catalogue(), list(some))
    assert all(set(got[i]) == ALL and spent(got[i]) <= some[i].purse for i in some)


def test_too_little_money_leaves_out_what_helps_least_and_keeps_the_head_coach():
    got = AI.plan({1: team(3 * CR), 2: team(20 * CR)}, catalogue())
    assert "head" in got[1] and "mental" not in got[1] and spent(got[1]) <= 3 * CR and set(got[2]) == ALL
    assert AI.plan({1: team(0)}, catalogue()) == {1: {}}


def test_the_squad_decides_which_kind_is_the_better_one():
    spinners, pacers = team(6 * CR, needs=(6, 1, 5)), team(6 * CR, needs=(6, 5, 1))
    for club, more, less in ((spinners, "spin", "pace"), (pacers, "pace", "spin")):
        got = AI.plan({1: club}, catalogue())[1]
        assert got[more].stars > got[less].stars


def test_the_owners_list_comes_first_and_fees_have_to_last():
    some = catalogue()
    hussey = next(c for c in some if c.kind == "bat" and c.stars == 1)
    best = next(c for c in some if c.kind == "bat" and c.stars == 3)
    assert AI.plan({1: team(40 * CR, wishes=[best.id])}, some)[1]["bat"] is best
    assert AI.plan({1: team(40 * CR, wishes=[hussey.id])}, some)[1]["bat"] is hussey
    lean = AI.plan({1: team(14 * CR, income=0)}, some)[1]
    assert set(lean) == ALL and spent(lean) + 7 * sum(c.fee for c in lean.values()) <= 14 * CR
    assert sum(c.stars for c in lean.values()) < sum(c.stars for c in AI.plan({1: team(14 * CR)}, some)[1].values())


# ── In a tournament ──────────────────────────────────────────────────

def test_before_the_draft_in_the_middle_and_back(clubs):  # noqa: F811
    n, _added, short = AI.run(clubs.tour, random.Random(1), by=5)
    w = clubs.now()
    assert (n, short, w.draft.status) == (24, [], "done") and all(kinds(c) == ALL and c.purse >= 0 for c in w.clubs.values())
    assert len(w.order) == 4 and C.board(clubs.db, clubs.tour)["log"][-1]["count"] == 24
    with pytest.raises(C.Refused, match="already"):
        AI.run(clubs.tour)
    C.undo(clubs.tour)
    w = clubs.now()
    assert not w.hired and (w.draft.status, w.draft.turn) == ("paused", 0) and not AI.last(w)
    C.resume(clubs.tour)
    up = C.on_turn(clubs.now())
    C.pick(clubs.tour, up, clubs.coach("Tom Moody").id)
    n, _added, short = AI.run(clubs.tour)
    w = clubs.now()
    assert n == 23 and not short and next(s for s in w.clubs[up].staff if s.kind == "head").name == "Tom Moody"
    C.undo(clubs.tour)
    assert list(clubs.now().hired.values()) == [up] and clubs.now().draft.turn == 1
    C.undo(clubs.tour)                      # and the pick before it, as always
    assert not clubs.now().hired and clubs.now().draft.turn == 0


def test_the_coach_on_the_table_goes_to_the_highest_offer(fight):  # noqa: F811
    C.pick(fight.tour, fight.picker, fight.fleming.id)
    C.counter(fight.tour, fight.others[0], 5 * CR)
    AI.run(fight.tour)
    w = fight.now()
    assert w.hired[fight.fleming.id] == fight.others[0] and w.bid is None and all(kinds(c) == ALL for c in w.clubs.values())


def test_after_the_draft_it_fills_the_gaps_and_can_be_taken_back(clubs):  # noqa: F811
    clubs.draft("Tom Moody")
    C.pick(clubs.tour, clubs.team.id, clubs.coach("Michael Hussey").id)        # signed after the draft
    assert AI.run(clubs.tour) == (22, 0, [])
    C.undo(clubs.tour)
    assert {s.name for s in clubs.club().staff} == {"Tom Moody", "Michael Hussey"} and clubs.now().draft.status == "done"
    AI.run(clubs.tour)
    clubs.db.add(Deal(tournament_id=clubs.tour.id, tournament_team_id=clubs.team.id, what="go", coach_id=clubs.coach("Tom Moody").id))
    clubs.db.commit()
    with pytest.raises(C.Refused, match="since the draft"):
        C.undo(clubs.tour)


def test_with_the_same_purse_for_every_club(clubs):  # noqa: F811
    C.settings(clubs.tour, grant=10 * CR, start=50 * C.LAKH, seconds=90, purses={}, counter=0)
    clubs.draft("Tom Moody")                                                    # over, and nobody else has a coach
    assert {c.purse for c in clubs.now().clubs.values()} == {50 * C.LAKH}
    n, _added, short = AI.run(clubs.tour)                                       # it still picks with the money of the draft
    w = clubs.now()
    assert (n, short) == (23, []) and all(kinds(c) == ALL and c.purse == 50 * C.LAKH for c in w.clubs.values())
    C.undo(clubs.tour)
    assert clubs.now().draft.status == "done" and {c.purse for c in clubs.now().clubs.values()} == {50 * C.LAKH}


def test_match_fees_have_to_come_from_the_season_money():
    some = catalogue()
    rich = team(14 * CR, income=0)
    rich.same, rich.spare = True, 3 * CR
    staff = AI.plan({1: rich}, some)[1]
    assert set(staff) == ALL and 7 * sum(c.fee for c in staff.values()) <= 3 * CR < spent(staff)


def test_a_club_without_money_is_named(clubs):  # noqa: F811
    poor = clubs.everyone[-1]
    C.settings(clubs.tour, grant=0, seconds=90, purses={t.id: 0 if t is poor else 20 * CR for t in clubs.everyone}, counter=0)
    done = AI.run(clubs.tour)
    assert done[0] == 18 and len(done[2]) == 6 and not clubs.club(poor).staff
    assert f"{poor.name}: no Head Coach, the purse is too small" in AI.said(done)


def test_a_short_list_of_coaches_is_filled_up_first(clubs):  # noqa: F811
    clubs.db.query(TournamentCoach).filter(TournamentCoach.tournament_id == clubs.tour.id, TournamentCoach.kind == "mental", TournamentCoach.name != "Paddy Upton").delete()
    clubs.db.commit()
    done = AI.run(clubs.tour)
    assert done == (24, 9, []) and "9 extra coaches were added" in AI.said(done)
    C.undo(clubs.tour)
    clubs.db.query(TournamentCoach).filter(TournamentCoach.tournament_id == clubs.tour.id, TournamentCoach.kind == "mental").update(dict(kind="bat"))
    clubs.db.commit()
    assert "no Mental Coach, there are none left" in AI.said(AI.run(clubs.tour))


# ── The Draft-auction bot and the posts ──────────────────────────────

def test_the_button_and_the_command_ask_first_and_are_for_admins(cup):  # noqa: F811
    words, keys = send(H.aicoach, cup.owner)
    assert "Only Draft Admins" in words and not keys
    words, keys = send(H.coachdraft, ADMIN)
    said, words, sure = tap(cup, ADMIN, keys["🤖 AI picks for every club"])
    assert said is None and "signs 24 coaches" in words and not cup.now().hired
    assert "Only Draft Admins" in tap(cup, cup.owner, sure["✅ Let the AI pick now"])[0]
    words, same = send(H.aicoach, ADMIN, GROUP)
    assert "signs 24 coaches" in words and same["✅ Let the AI pick now"] == sure["✅ Let the AI pick now"]
    said, words, keys = tap(cup, ADMIN, sure["✅ Let the AI pick now"])
    assert said == "The AI signed 24 coaches." and "all six kinds" in words and "It is over" in words and "🤖 AI picks for every club" not in keys
    assert "No club misses a coach" in send(H.aicoach, ADMIN)[0]
    _, words, sure = tap(cup, ADMIN, keys["↩️ Take back what the AI picked"])
    assert "Everything the AI picked" in words
    said, words, _ = tap(cup, ADMIN, sure["✅ Take it back"])
    assert "taken back" in said and "paused" in words and not cup.now().hired


def test_the_pitch_draft_has_no_such_button(cup):  # noqa: F811
    assert not any("AI" in words for words in send(H.pitchdraft, ADMIN)[1])


def test_one_post_with_every_club_and_a_message_for_each_owner(clubs, desk):  # noqa: F811
    AI.run(clubs.tour)
    asyncio.run(desk.look(desk.context))
    group = [s for s in desk.bot.sent if s[0] == -1005]
    assert len(group) == 1 and "The AI finished the draft" in group[0][1] and "24 coaches" in group[0][1] and "is over" in group[0][1]
    mine = [s for s in desk.bot.sent if s[0] == clubs.owner]
    assert len(mine) == 1 and mine[0][1].count("⭐") >= 6 and "The AI picked your coaches" in mine[0][1] and "Purse left" in mine[0][1]
    before = len(desk.bot.sent)
    asyncio.run(D.CoachDesk(("group",)).look(desk.context))
    assert len(desk.bot.sent) == before
    C.undo(clubs.tour)
    asyncio.run(desk.look(desk.context))
    assert "picks at the end were taken back" in desk.bot.sent[-1][1] or "taken back" in desk.bot.sent[-1][1]
