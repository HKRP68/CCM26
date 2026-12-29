"""More ways for a club to earn: its shop, the stadium and its fans. And the physio (``services.club_business``)."""
from datetime import datetime
import random
import re
from types import SimpleNamespace as N

import pytest

from test_club_coaches import CR, LAKH, clubs, game  # noqa: F401  (fixtures and helpers)
from test_club_coaches_hq import web  # noqa: F401
from test_team_sheet import empty, world  # noqa: F401
from models import ChallengePlayer, ClubLedger, Tournament, TournamentClubDeal as Deal
from services import club_business as Biz, club_coaches as C, injury_service as I


@pytest.fixture
def open_shop(clubs):  # noqa: F811
    """The draft is over, and the season began with 3 crore."""
    C.settings(clubs.tour, grant=10 * CR, start=3 * CR, seconds=60, counter=0, purses={})
    clubs.draft()
    clubs.tour.injuries_enabled, clubs.tour.injury_chance = True, 40
    clubs.db.commit()
    return clubs


# ── The rules ────────────────────────────────────────────────────────

def test_what_an_item_brings():
    earns = lambda key, fans=40_000, res=-1, came=None, playoff=False: Biz.earns(Biz.ITEM[key], fans, res, came, playoff)
    assert earns("shirts") == 2 * LAKH and earns("shirts", res=1) == 3 * LAKH and earns("shirts", fans=80_000) == 4 * LAKH
    assert earns("bats") == 0 and earns("bats", res=1) == 320_000 and earns("shirts", playoff=True) == 3 * LAKH
    assert earns("food") == 0 and earns("food", came=25_000) == 375_000                # nobody eats at an away match
    assert earns("boxes", came=1) == 9 * LAKH and earns("boxes") == 0 and earns("tours") == earns("tours", came=9) == 2 * LAKH
    assert all(len(i.key) <= 40 and i.kind in ("shop", "ground") for i in Biz.ITEMS)


def test_everything_pays_for_itself_in_a_season_and_nothing_at_once():
    """28 matches, half of them at home and half of them won, from 40,000 to 110,000 fans."""
    for item in Biz.ITEMS:
        brought = sum(Biz.earns(item, 40_000 + 2_500 * n, 1 if n % 4 < 2 else -1, 26_000 if n % 2 else None) for n in range(28) if 40_000 + 2_500 * n >= item.need)
        assert brought > item.price and brought < 4 * item.price + CR, (item.key, brought / LAKH)
        assert Biz.earns(item, 40_000, 1, 25_000) < max(item.price, CR) / 3


def test_twenty_physios():
    assert len(Biz.PHYSIOS) == 20 and set(Biz.PHYSIOS.values()) == {1, 2, 3} and all(len(n) <= 40 for n in Biz.PHYSIOS)
    from services.club_coaches import NAMES
    assert not set(Biz.PHYSIOS) & {n for kinds in NAMES.values() for names in kinds for n in names.split(", ")}


def test_the_fold_buys_and_sells():
    club = C.fold(CR, [(0, "shop", "shirts", 40 * LAKH), (0, "shop", "shirts", 40 * LAKH), (0, "shop", "nothing", 5), game(1, home=False), game(2, home=False, res=-1)])
    assert club.purse == CR - 40 * LAKH + 5 * LAKH + 2 * C.TV and club.shop["shirts"].earned == 5 * LAKH
    assert [b["amount"] for b in club.book if b["what"] == "shop"] == [3 * LAKH, 2 * LAKH]
    nothing = C.fold(CR, [(0, "shop", "shirts", 40 * LAKH), game(1, counts=False)])
    assert nothing.shop["shirts"].earned == 0


def test_a_physio_who_can_not_be_paid_leaves():
    hired = (0, "physio", "John Gloster", 70 * LAKH, 6 * LAKH)
    club = C.fold(CR, [hired, game(1), game(2, home=False)])
    assert club.physio.stars == 3 and [b["amount"] for b in club.book if b["what"] in ("physio", "care")] == [-70 * LAKH, -6 * LAKH]
    poor = C.fold(-40 * LAKH, [(0, "physio", "John Gloster", 0, 6 * LAKH), game(1)])
    assert poor.physio is None and poor.walked == "John Gloster" == poor.games[1]["walked"] and poor.purse == -40 * LAKH + 28 * LAKH


def test_more_fans_bring_a_fuller_ground_and_each_bonus_comes_once():
    assert C.crowd(0, 100) == 25_000 < C.crowd(0, 100, fans=80_000) < C.crowd(0, 100, fans=10**7) == C.crowd(0, 100, fans=200_000)
    grown = lambda i, fans, after: (i, "match", N(id=i, home=False, res=0, playoff=False, final=False, counts=True, fans=fans, after=after))
    club = C.fold(0, [grown(1, 40_000, 51_000), grown(2, 51_000, 49_000), grown(3, 49_000, 101_000)])
    assert [(b["match"], b["amount"]) for b in club.book if b["what"] == "fans"] == [(1, 10 * LAKH), (3, 20 * LAKH), (3, 30 * LAKH)]


# ── A tournament ─────────────────────────────────────────────────────

def test_the_shop_opens_after_the_draft(clubs):  # noqa: F811
    for wrong in (lambda: C.buy(clubs.tour, clubs.team.id, "caps"), lambda: C.hire_physio(clubs.tour, clubs.team.id, "John Gloster")):
        with pytest.raises(C.Refused, match="when the coach draft is over"):
            wrong()
    assert C.desk(clubs.db, clubs.tour, clubs.team)["mine"]["shop"] is None


def test_buying_selling_and_taking_a_result_back(open_shop):
    s = open_shop
    assert C.buy(s.tour, s.team.id, "shirts") == "Team shirts"
    assert s.club().purse == 3 * CR - 40 * LAKH
    for key, why in (("shirts", "already"), ("club", "80,000 fans"), ("nope", "from the list"), ([1], "from the list"), (None, "from the list")):
        with pytest.raises(C.Refused, match=why):
            C.buy(s.tour, s.team.id, key)
    before = s.club().purse
    first = s.play(home=False)
    after = s.club()
    assert after.shop["shirts"].earned == 3 * LAKH and after.purse == before + C.TV + 3 * LAKH          # 40,000 fans when it began
    moved = s.db.query(ClubLedger.fan_delta).filter_by(source_match_id=-first.id, club_key=f"challenge:{s.team.challenge_team_id}").scalar()
    assert moved > 0 and after.fans == 40_000 + moved
    from services import tournament_dynamics as TD, tournament_service as TS
    assert TD.club_fans(s.db, s.team) == after.fans
    TS.delete_tournament_match(s.db, first.id)
    s.db.commit()
    back = s.club()
    assert back.purse == before and back.fans == 40_000 and back.shop["shirts"].earned == 0


def test_a_purse_that_is_too_small(open_shop):
    s = open_shop
    for key in ("boxes", "shirts", "food", "bats", "tours", "caps", "flags"):
        C.buy(s.tour, s.team.id, key)
    assert s.club().purse == 70 * LAKH
    C.hire_physio(s.tour, s.team.id, "Nitin Patel")
    with pytest.raises(C.Refused, match="60,000 fans"):
        C.buy(s.tour, s.team.id, "name")
    with pytest.raises(C.Refused, match="you have 0 lakh"):
        C.hire_physio(s.tour, s.team.id, "Kamlesh Jain")


def test_one_physio_for_a_club_and_one_club_for_a_physio(open_shop):
    s = open_shop
    other = s.everyone[1]
    C.hire_physio(s.tour, s.team.id, "John Gloster")
    with pytest.raises(C.Refused, match="works for Alpha"):
        C.hire_physio(s.tour, other.id, "John Gloster")
    with pytest.raises(C.Refused, match="works for you already"):
        C.hire_physio(s.tour, s.team.id, "John Gloster")
    for wrong in ("Nobody", None, ["John Gloster"]):
        with pytest.raises(C.Refused, match="from the list"):
            C.hire_physio(s.tour, s.team.id, wrong)
    C.hire_physio(s.tour, s.team.id, "Ben Langley")
    C.hire_physio(s.tour, other.id, "John Gloster")
    assert C.physios(s.now()) == {"Ben Langley": s.team.id, "John Gloster": other.id} and C.care(s.db, s.tour.id) == {s.team.id: 1, other.id: 3}
    C.drop_physio(s.tour, s.team.id)
    with pytest.raises(C.Refused, match="no physio"):
        C.drop_physio(s.tour, s.team.id)
    s.tour.injuries_enabled = False
    s.db.commit()
    with pytest.raises(C.Refused, match="Injuries are off"):
        C.hire_physio(s.tour, s.team.id, "Kamlesh Jain")
    assert C.desk(s.db, s.tour, s.team)["mine"]["physio"] is None


def test_a_physio_prevents_injuries_and_shortens_them(open_shop, monkeypatch):
    s = open_shop
    cards = s.db.query(ChallengePlayer).filter_by(team_id=s.team.challenge_team_id).all()
    lines = [dict(user_id=1, roster_id=c.id, name=c.name, bowl_balls=24, bat_balls=10) for c in cards]
    monkeypatch.setattr(I, "_squad_size", lambda *a: 30)
    s.tour.workload_injuries_enabled = False

    def hurt(care, tries=400):
        found = []
        for seed in range(tries):
            row = I.roll_for_team(s.db, s.tour, s.team, lines, 1, rng=random.Random(seed), care=care)
            if row is not None:
                found.append(row.matches_out)
                s.db.delete(row)
                s.db.flush()
        return found
    none, best = hurt(0), hurt(3)
    assert .3 * 400 < len(none) < .5 * 400 and .15 * 400 < len(best) < .29 * 400
    assert max(none) == 3 and max(best) == 2 and min(best) == 1
    assert [I.treated(n, 1) for n in (1, 2, 3)] == [1, 2, 3] and [I.treated(n, 2) for n in (1, 2, 3)] == [1, 1, 2]


def test_the_match_asks_for_the_physio(open_shop, monkeypatch):
    s = open_shop
    C.hire_physio(s.tour, s.team.id, "John Gloster")
    s.db.expire_all()
    seen = {}
    monkeypatch.setattr(I, "roll_for_team", lambda session, tour, tt, *a, care=0, **k: seen.update({tt.id: care}))
    fixture = s.play()
    I.process_match(s.db, s.db.get(Tournament, s.tour.id), fixture, [], user_by_team={fixture.team1_id: 1, fixture.team2_id: 2})
    assert seen[s.team.id] == 3 and [v for k, v in seen.items() if k != s.team.id] == [0]


def test_the_owner_does_it_in_the_app(open_shop, web):  # noqa: F811
    s = open_shop
    mine = web(s.owner, dict(do="buy", item="caps")).json["mine"]
    caps = next(i for i in mine["shop"] if i["key"] == "caps")
    assert caps["have"] and caps["low"] == LAKH and mine["fans"]["now"] == 40_000 and len(mine["physio"]["all"]) == 20
    assert mine["book"][0]["what"] == "stock" and mine["book"][0]["name"] == "Caps"
    mine = web(s.owner, dict(do="physio", name="Tracy Fernandes")).json["mine"]
    assert mine["physio"]["mine"]["name"] == "Tracy Fernandes"
    assert web(s.rival, dict(do="buy", item="flags")).status_code == 403
    assert web(s.owner, dict(do="buy", item={})).status_code == 400
    assert web(s.owner, dict(do="nophysio")).json["mine"]["physio"]["mine"] is None


def test_what_the_owner_reads(open_shop):
    from handlers.stats_coaches import coaches_card
    from services.stats_hub import owner_news
    s = open_shop
    for key in ("shirts", "food"):
        C.buy(s.tour, s.team.id, key)
    C.hire_physio(s.tour, s.team.id, "John Gloster")
    fixture = s.play()
    words = owner_news.after(s.db, s.tour, s.team, [fixture])
    assert "club shop +3 lakh" in words and "stadium +3.75 lakh" in words and "physio -6 lakh" in words
    second = s.play(home=False)
    assert "📣 50,000 fans! +10 lakh" in owner_news.after(s.db, s.tour, s.team, [second])
    said = re.sub("<[^>]+>", "", coaches_card(s.db, s.tour, s.team)[0].html())
    assert "John Gloster" in said and "Shop and stadium" in said


def test_a_new_season_keeps_the_stadium_and_the_physio(open_shop):
    s = open_shop
    for key in ("shirts", "boxes"):
        C.buy(s.tour, s.team.id, key)
    C.hire_physio(s.tour, s.team.id, "John Gloster")
    from models import TournamentTeam
    new = Tournament(name="Next", kind="challenge", status="active", league_id=s.tour.league_id, league_name=s.tour.league_name, overs=20)
    s.db.add(new); s.db.flush()
    team = TournamentTeam(tournament_id=new.id, name=s.team.name, challenge_team_id=s.team.challenge_team_id, club_purse=0)
    s.db.add(team); s.db.flush()
    from models import TournamentCoachDraft
    s.db.add(TournamentCoachDraft(tournament_id=new.id, status="setup", grant=0, season_purse=3 * CR, seconds=60, counter_seconds=0, turn=0, rev=0, created_at=datetime.utcnow()))
    s.db.flush()
    C._carry(s.db, new, s.now(), datetime.utcnow())
    s.db.commit()
    club = C.world(s.db, new.id).clubs[team.id]
    assert set(club.shop) == {"boxes"} and club.physio.name == "John Gloster" and club.purse == 0
    assert Biz.value(club) == 75 * LAKH + 70 * LAKH


def test_where_nobody_counts_fans_wins_still_bring_some(open_shop):
    s = open_shop
    s.tour.dynamics_enabled = False
    s.db.commit()
    s.play()
    s.play(won=False)
    assert s.club().fans == 40_000 + 5_000 - 2_000
