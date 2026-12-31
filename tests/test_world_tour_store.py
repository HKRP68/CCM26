"""Saved matches, progress and coins, each tap with a session of its own."""
from datetime import datetime, timedelta, timezone
import json

import pytest
from sqlalchemy import select

from models import ActivityLog, Pack, UnopenedPack, User
from models_world_tour import (WorldTourCaptain as Captain, WorldTourGame as Game,
                               WorldTourResult as Result)
from services.world_tour import daily, game as G, rewards as W, store as S, teams as T
from tests._world_tour_world import template, world  # noqa: F401

DAY5 = datetime(2027, 1, 4, 12, tzinfo=daily.IST)


def end_it(monkeypatch, outcome="won", stars=(True, True, True), **facts):
    """The next move ends the match this way."""
    def play(g, move, rng=None):
        g["result"] = dict(outcome=outcome, text="Riders win by 9 runs", potm=None, potm_team=None)
        g["phase"] = "done"
        g.pop("live", None)
    seen = dict(mine=180, theirs=171, wickets_lost=4, balls=26, fours=9, sixes=7, bowled_out=False,
                by_runs=9, by_wickets=0, by_innings=False, days=1, top_name="Player 1", top_runs=88,
                top_balls=50, top_not_out=True, best_name="Player 9", top_wickets=4, best_runs=21,
                bat=[dict(name="Player 1", runs=88, best=88, sixes=7)],
                bowl=[dict(name="Player 9", wickets=4, runs=21)])
    seen.update(facts)
    monkeypatch.setattr(G, "play", play)
    monkeypatch.setattr(G, "facts", lambda g: seen)
    monkeypatch.setattr(G, "stars", lambda g: list(stars) if outcome == "won" else [False] * 3)


def win(tg, stage, level=0):
    view = S.run(S.start, tg, stage, level)
    return S.act(tg, view["slot"], view["revision"], "coach")


def wallet(world, uid=1):
    with world() as db:
        u = db.get(User, uid)
        return u.total_coins, u.total_gems


def test_a_real_match_is_played_saved_and_paid_once(world):
    view = S.run(S.start, 100, "t20-ned09", 0)
    view = S.act(100, "t20", view["revision"], "toss.heads")
    if G.turn(view["game"]) == "choose":
        view = S.act(100, "t20", view["revision"], "elect.bat")
    old = view["revision"]
    view = S.act(100, "t20", old, "pace.w")
    with pytest.raises(S.Moved):
        S.act(100, "t20", old, "coach")
    while view["status"] == "live":
        view = S.act(100, "t20", view["revision"], "coach")
    prize = view["game"]["reward"]
    assert wallet(world) == (prize["coins"], prize["gems"])
    assert S.run(S.resume, 100, "t20")["game"]["result"] == view["game"]["result"]
    with pytest.raises(S.Moved):
        S.act(100, "t20", view["revision"], "coach")
    with world() as db:
        assert db.scalar(select(Captain.played)) == 1 and db.query(Result).count() == 1


def test_two_taps_at_the_same_moment_pay_once(world, monkeypatch):
    view = S.run(S.start, 100, "t20-ned09", 0)
    end_it(monkeypatch)
    real, seen = G.play, []

    def play(g, move, rng=None):
        if not seen:                    # the other tap lands while this one is bowling
            seen.append(True)
            S.act(100, "t20", view["revision"], "coach")
        real(g, move)
    monkeypatch.setattr(G, "play", play)
    with pytest.raises(S.Moved):
        S.act(100, "t20", view["revision"], "coach")
    assert wallet(world) == (3000 + 3 * 1000, 0)


def test_the_ladder_opens_step_by_step_and_a_match_waits_for_you(world, monkeypatch):
    with pytest.raises(G.RuleError):
        S.run(S.start, 100, "t20-afg16", 0)
    a = S.run(S.start, 100, "t20-ned09", 0)
    odi = S.run(S.start, 100, "odi-ken03", 0)       # another format, at the same time
    assert odi["slot"] == "odi"
    end_it(monkeypatch)
    S.act(100, "t20", a["revision"], "coach")
    b = S.run(S.start, 100, "t20-afg16", 0)
    again = S.run(S.start, 100, "t20-ned09", 0)
    assert again["game"]["stage"] == "t20-afg16" and again["revision"] == b["revision"]
    # The old button of the old match can not reach the new one.
    with pytest.raises(S.Moved):
        S.act(100, "t20", a["revision"], "coach")


def test_a_whole_ladder_gives_the_cup_packs_and_a_place_in_the_world(world, monkeypatch):
    end_it(monkeypatch)
    for stage in T.ladder("t20"):
        last = win(100, stage.id)
    assert last["game"]["reward"]["title"]
    with world() as db:
        names = [n for (n,) in db.query(Pack.name).join(UnopenedPack, UnopenedPack.pack_id == Pack.id)]
        assert sorted(names) == ["Bronze Pack", "Silver Pack"]
        log = db.query(ActivityLog).filter_by(action="world_tour")
        assert sum(r.coins_change for r in log) == wallet(world)[0]
        cap = db.get(Captain, 1)
        assert (cap.stars, cap.titles, cap.played, cap.won) == (30, 1, 10, 10)
    win(200, "t20-ned09")
    rows = S.run(S.table, 0)
    assert [(r["name"], r["stars"]) for r in rows] == [("Team 1", 30), ("Team 2", 3)]
    assert (S.run(S.home, 200)["rank"], S.run(S.home, 300)["rank"]) == (2, None)
    bats, bowls = S.run(S.records)["t20"]
    assert bats[0] == ("Player 1", "88 (50)", "Team 1") and bowls[0][1] == "4/21"
    me = S.run(S.mine, 100)
    assert me["coins"] == wallet(world)[0] and me["progress"]["book"]["t20"]["fifties"] == 10
    assert len(S.run(S.history, 100)) == 10


def test_level_on_stars_the_first_to_get_there_leads(world, monkeypatch):
    end_it(monkeypatch)
    win(200, "t20-ned09")
    win(100, "t20-ned09")
    assert [r["name"] for r in S.run(S.table, 0)] == ["Team 2", "Team 1"]
    win(200, "t20-ned09")               # nothing new, so the place does not move
    assert S.run(S.home, 200)["rank"] == 1


def test_a_pack_the_shop_does_not_have_waits_and_comes_later(world, monkeypatch):
    with world.begin() as db:
        db.query(Pack).filter_by(name="Bronze Pack").update({"is_active": False})
    end_it(monkeypatch)
    for stage in T.ladder("t20")[:5]:
        win(100, stage.id)
    assert S.run(S.home, 100)["progress"]["owed"] == [["Bronze Pack", "Halfway"]]
    with world.begin() as db:
        db.query(Pack).filter_by(name="Bronze Pack").update({"is_active": True})
    assert S.run(S.home, 100)["progress"]["owed"] == []
    S.run(S.home, 100)
    with world() as db:
        assert db.query(UnopenedPack).count() == 1


def test_giving_up_is_a_defeat_without_coins(world):
    view = S.run(S.start, 100, "t20-ned09", 0)
    view = S.act(100, "t20", view["revision"], "toss.heads")
    if G.turn(view["game"]) == "choose":
        view = S.act(100, "t20", view["revision"], "elect.bat")
    assert S.run(S.give_up, 100, "t20", view["revision"]) == ("t20-ned09", 0)
    with pytest.raises(S.Moved):
        S.run(S.give_up, 100, "t20", view["revision"])
    assert wallet(world) == (0, 0) and S.run(S.history, 100)[0].outcome == "lost"
    assert S.run(S.start, 100, "t20-ned09", 0)["revision"] > view["revision"]


def test_the_daily_is_one_attempt_and_the_fastest_leads(world, monkeypatch):
    S.run(S.start_daily, 100, DAY5)
    with world() as db:
        assert db.scalar(select(Result.day)) == 5
    # Leaving and coming back is the same chase, never a second one.
    a = S.run(S.start_daily, 100, DAY5)
    assert a["game"]["day"] == 5
    end_it(monkeypatch, balls=26)
    S.act(100, "daily", a["revision"], "coach")
    assert S.run(S.start_daily, 100, DAY5)["status"] == "done"
    b = S.run(S.start_daily, 200, DAY5)
    end_it(monkeypatch, balls=22)
    S.act(200, "daily", b["revision"], "coach")
    c = S.run(S.start_daily, 300, DAY5)         # no squad at all, and still welcome
    end_it(monkeypatch, "lost", mine=60, wickets_lost=5)
    S.act(300, "daily", c["revision"], "coach")
    board = S.run(S.daily_table, 100, 5)
    assert [r[0] for r in board["rows"]] == ["Team 2", "Team 1", "Team 3"]
    assert board["place"] == 2 and board["mine"] == "Won with 4 balls left"
    assert (wallet(world)[0], wallet(world, 3)[0]) == (W.DAILY_WIN, W.DAILY_PLAY)
    # A chase counts nowhere else.
    assert S.run(S.table, 0) == [] and S.run(S.records)["t20"] == ([], [])
    assert S.run(S.start_daily, 100, DAY5 + timedelta(days=1))["game"]["day"] == 6


def test_no_squad_no_debut_and_banned(world):
    with pytest.raises(G.RuleError, match="XI"):
        S.run(S.start, 300, "t20-ned09", 0)
    with pytest.raises(G.RuleError, match="debut"):
        S.run(S.home, 999)
    with world.begin() as db:
        db.get(User, 2).is_banned = True
        db.get(User, 3).needs_debut = True
    for tg in (200, 300):
        with pytest.raises(G.RuleError, match="debut"):
            S.run(S.home, tg)
    with pytest.raises(G.RuleError):
        S.run(S.start_daily, 100, datetime(2026, 12, 30, tzinfo=timezone.utc))


def test_a_reset_account_starts_the_tour_again(world, monkeypatch):
    from services.user_reset_service import reset_user
    end_it(monkeypatch)
    win(100, "t20-ned09")
    with world.begin() as db:
        reset_user(db, db.get(User, 1))
    with world() as db:
        assert [db.query(m).count() for m in (Captain, Game, Result)] == [0, 0, 0]


def test_a_match_keeps_the_eleven_it_started_with(world):
    view = S.run(S.start, 100, "t20-ned09", 0)
    from models import UserRoster
    with world.begin() as db:
        db.query(UserRoster).filter_by(user_id=1).delete()
    view = S.act(100, "t20", view["revision"], "toss.tails")
    assert len(view["game"]["xis"][0]) == 11 and len(json.dumps(view["game"])) < 100_000
