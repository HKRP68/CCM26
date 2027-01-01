"""Saved matches, progress and coins, each tap with a session of its own."""
from datetime import datetime, timedelta, timezone
import json

import pytest
from sqlalchemy import select

from models import ActivityLog, Pack, UnopenedPack, User
from models_world_tour import (WorldTourCaptain as Captain, WorldTourDuel as Duel,
                               WorldTourGame as Game, WorldTourResult as Result)
from services.world_tour import (badges, boss, daily, duels, game as G, moments, reminders, rewards as W,
                                 store as S, teams as T)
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
    assert S.run(S.give_up, 100, "t20", view["revision"])["stage"] == "t20-ned09"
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
    board = S.run(S.board, 100, "day", 5)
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


def test_a_streak_grows_pays_and_breaks(world, monkeypatch):
    end_it(monkeypatch)
    lines = {}
    for n in [*range(8), 9]:            # day 13 is missed
        view = S.run(S.start_daily, 100, DAY5 + timedelta(days=n))
        lines[n] = S.act(100, "daily", view["revision"], "coach")["game"]["reward"]["lines"]
    assert [n for n, got in lines.items() if len(got) > 1] == [2, 6]
    assert lines[2][1] == ("3 days in a row", "1,000 coins")
    assert wallet(world)[0] == 9 * W.DAILY_WIN + 1000 + 3000
    home = S.run(S.home, 100, DAY5 + timedelta(days=9))
    assert home["streak"] == 1 and home["progress"]["streak"]["best"] == 8
    assert S.run(S.home, 100, DAY5 + timedelta(days=11))["streak"] == 0


def test_streak_rewards_have_no_gap():
    p, coins, packs = W.blank(), 0, 0
    for day in range(1, 61):
        goal, what = W.next_streak(W.streak_now(p, day))
        out = W.prize()
        W.keep_streak(p, day, out)
        assert bool(out["lines"]) == (goal == day)
        assert not out["lines"] or what in [w for _, w in out["lines"]]
        coins, packs = coins + out["coins"], len(p["owed"])
        W.keep_streak(p, day, out)      # the same day twice counts once
    assert (coins, packs) == (1000 + 8 * 3000, 2)


def test_the_boss_takes_three_attempts_and_keeps_the_best(world, monkeypatch):
    now = DAY5
    assert boss.number(now) == 2 and boss.number(now - timedelta(days=1)) == 1

    def attempt(tg, outcome, runs):
        view = S.run(S.start_boss, tg, now)
        end_it(monkeypatch, outcome, by_runs=runs, mine=100, theirs=100 - runs)
        real = G.play
        monkeypatch.setattr(G, "play", lambda g, move, rng=None: (
            real(g, move), g.update(innings=[{"legal_balls": 52}])))
        return S.act(tg, "boss", view["revision"], "coach")["game"]["reward"]
    assert attempt(100, "lost", -1)["coins"] == 0
    assert S.run(S.board, 100, "week", 2)["mine"] == "Lost with 8 balls left (100 made)"
    assert attempt(100, "won", 20)["coins"] == W.BOSS_WIN
    last = attempt(100, "won", 5)       # a smaller win moves nothing and pays nothing
    assert (last["coins"], last["tries"], last["best"]) == (0, 0, "Won by 20 runs (100 v 80)")
    with pytest.raises(G.RuleError, match="Monday"):
        S.run(S.start_boss, 100, now)
    attempt(200, "won", 21)
    table = S.run(S.board, 100, "week", 2)
    assert [r[0] for r in table["rows"]] == ["Team 2", "Team 1"] and table["place"] == 2
    assert S.run(S.start_boss, 100, now + timedelta(days=7))["game"]["week"] == 3
    assert wallet(world)[0] == W.BOSS_WIN


def test_a_moment_pays_its_first_win_only(world, monkeypatch):
    end_it(monkeypatch)
    for coins in (W.MOMENT_WIN, 0):
        view = S.run(S.start_moment, 300, "jo07")       # no squad needed
        assert S.act(300, "moment", view["revision"], "coach")["game"]["reward"]["coins"] == coins
    view = S.run(S.start_moment, 300, "sa99")
    assert S.run(S.start_moment, 300, "jo07")["game"]["moment"] == "sa99"
    assert S.run(S.give_up, 300, "moment", view["revision"])["kind"] == "moment"
    assert S.run(S.records)["t20"] == ([], []) and S.run(S.table, 0) == []


def test_the_reminder_goes_once_to_those_who_asked_and_have_not_played(world, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from telegram.error import Forbidden, RetryAfter
    clock = [DAY5.replace(hour=20)]
    monkeypatch.setattr(reminders, "_now", lambda: clock[0])
    monkeypatch.setattr(reminders, "PACE", 0)
    monkeypatch.setattr(reminders, "is_restricted", lambda u, db: False)
    sent, fail = [], {}

    async def send_message(chat_id, text, **kw):
        if chat_id in fail:
            raise fail[chat_id]
        sent.append((chat_id, text))
    bot = SimpleNamespace(bot=SimpleNamespace(send_message=send_message), bot_data={})
    tick = lambda: asyncio.run(reminders.tick(bot))
    assert S.run(S.remind, 100) and S.run(S.remind, 200)
    end_it(monkeypatch)
    for n in (-1, 0):
        view = S.run(S.start_daily, 200, DAY5 + timedelta(days=n))
        S.act(200, "daily", view["revision"], "coach")
    tick()
    tick()
    assert [tg for tg, _ in sent] == [100] and "midnight" in sent[0][1]
    clock[0] += timedelta(days=1)
    clock[0] = clock[0].replace(hour=12)
    tick()                              # not in the evening
    assert len(sent) == 1
    clock[0] = clock[0].replace(hour=19)
    fail[100] = RetryAfter(30)
    tick()
    assert len(sent) == 1
    fail.clear()
    bot.bot_data.clear()
    tick()
    assert [tg for tg, _ in sent[1:]] == [100, 200] and "2 days in a row" in sent[2][1]
    clock[0] += timedelta(days=1)
    fail[100] = Forbidden("blocked")
    assert not S.run(S.remind, 200)
    tick()
    with world() as db:
        assert db.get(User, 1).dm_blocked and len(sent) == 3
    assert not S.run(S.home, 100)["remind"]


def test_moments_are_on_the_list_as_they_start():
    assert len({m.id for m in moments.MOMENTS}) == len(moments.MOMENTS)
    for m in moments.MOMENTS:
        g = G.new_moment(m)
        s = g["live"]
        assert G.turn(g) == ("bat" if m.chase else "bowl")
        assert [s["batting_order"][s[k]]["name"] for k in ("striker_idx", "non_striker_idx")] == list(m.pair)
        assert (s["total_runs"], s["total_wickets"], s["target"]) == (m.score, m.wickets, m.target)
        assert G.cm.total_balls(s) - G.cm.balls_bowled(s) == m.balls
        assert sum(s["over_runs"]) == m.score and len(s["batting_order"]) == 11


def duel_over(monkeypatch, tg, token, outcome="won", runs=10):
    view = S.run(duels.start, tg, token)
    end_it(monkeypatch, outcome, by_runs=runs, mine=100, theirs=100 - runs)
    real = G.play
    monkeypatch.setattr(G, "play", lambda g, move, rng=None: (
        real(g, move), g.update(innings=[{"legal_balls": 52}])))
    return S.act(tg, "duel", view["revision"], "coach")["game"]["reward"]


def test_a_challenge_from_the_invitation_to_the_winner(world, monkeypatch):
    d = S.run(duels.make, 100, "t20-ind07", 1)
    token = d["token"]
    assert S.run(duels.accept, 100, token)[1] is None and S.run(S.home, 100)["duels"] == 0
    first = duel_over(monkeypatch, 100, token)["duel"]      # before anybody took it
    assert first["status"] == "open" and first["tell"] is None
    guest, host = S.run(duels.accept, 300, token)           # lent sides: no squad needed
    assert host == 100 and guest["them"] == dict(played=True, started=True, detail=None)
    with pytest.raises(G.RuleError, match="Another captain"):
        S.run(duels.accept, 200, token)
    with pytest.raises(G.RuleError, match="two other"):
        S.run(duels.show, 200, token)
    assert S.run(S.home, 300)["duels"] == 1
    last = duel_over(monkeypatch, 300, token, runs=11)
    assert last["coins"] == 0 and last["duel"]["won"] and last["duel"]["tell"] == 100
    mine = S.run(duels.show, 100, token)
    assert not mine["won"] and mine["them"]["detail"].startswith("Won by 11")
    assert [S.run(duels.mine, tg)[k] for tg in (100, 300) for k in ("won", "lost")] == [0, 1, 1, 0]
    for tg in (100, 300):
        with pytest.raises(G.RuleError):
            S.run(duels.start, tg, token)


def test_both_captains_get_the_same_match(world):
    token = S.run(duels.make, 100, "t20-ind24", 1)["token"]
    S.run(duels.accept, 200, token)
    a, b = (S.run(duels.start, tg, token)["game"] for tg in (100, 200))
    assert a["xis"] == b["xis"] and a["conditions"] == b["conditions"]
    assert a["live"]["current_bowler"] == b["live"]["current_bowler"]
    assert a["live"]["innings_variance"] == 1.0 and a["live"]["conditions"]["timeline"] == []
    assert a["live"]["rng_seed"] != b["live"]["rng_seed"]
    assert S.run(duels.start, 100, token)["game"]["duel"] == token      # back to the same one


def test_a_challenge_closes_after_a_week(world, monkeypatch):
    one, two = (S.run(duels.make, 100, "t20-ind07", 0)["token"] for _ in range(2))
    S.run(duels.accept, 200, one)
    duel_over(monkeypatch, 100, one)
    late = S._utc() + timedelta(days=8)
    unfinished = S.run(duels.start, 200, one)
    monkeypatch.setattr(S, "_utc", lambda: late)
    assert S.run(duels.show, 100, one)["won"]               # the other one never finished
    out = S.act(200, "duel", unfinished["revision"], "coach")["game"]["reward"]["duel"]
    assert out["status"] == "won" and not out["won"]
    with pytest.raises(G.RuleError, match="over"):
        S.run(duels.accept, 200, two)


def test_a_challenge_survives_a_reset_and_has_a_limit(world, monkeypatch):
    from services.user_reset_service import reset_user
    with pytest.raises(G.RuleError, match="XI"):
        S.run(duels.make, 300, "t20-ind07", 0)
    token = S.run(duels.make, 100, "t20-ind07", 0)["token"]
    S.run(duels.accept, 200, token)
    view = S.run(duels.start, 200, token)
    with world.begin() as db:
        reset_user(db, db.get(User, 1))
        assert db.query(Duel).count() == 0
    end_it(monkeypatch)
    monkeypatch.setattr(S, "short_score", lambda g: (1, "x"))
    assert S.act(200, "duel", view["revision"], "coach")["status"] == "done"
    for _ in range(duels.OPEN_LIMIT):
        S.run(duels.make, 200, "t20-ind07", 0)
    with pytest.raises(G.RuleError, match="nobody has taken"):
        S.run(duels.make, 200, "t20-ind07", 0)


def test_badges_come_once_and_in_the_match_that_earned_them(world, monkeypatch):
    end_it(monkeypatch, top_runs=151, top_wickets=5, sixes=15, by_runs=1)
    first = win(100, "t20-ned09")["game"]["reward"]["badges"]
    assert first == ["first", "perfect", "daddy", "five", "sixes", "close"]
    assert win(100, "t20-ned09")["game"]["reward"]["badges"] == []
    end_it(monkeypatch, top_wickets=10, by_innings=True, by_runs=0)
    assert win(100, "test-zim98")["game"]["reward"]["badges"] == ["ten", "innings"]
    end_it(monkeypatch, by_runs=9)
    assert win(100, "odi-ken03")["game"]["reward"]["badges"] == ["formats"]
    p = S.run(S.mine, 100)["progress"]
    assert len(p["badges"]) == 9 and wallet(world)[1] == 0


def test_every_badge_can_be_won(world):
    full = W.blank()
    for f in T.FORMATS:
        full["won"][f] = {"0": len(T.ladder(f)), "1": len(T.ladder(f))}
        full["book"][f] = dict(won=1, hundreds=1)
    full.update(heritage={"won": 6, "stars": {str(i): [True] * 3 for i in range(6)}}, champions={"ids": [1, 2, 3, 4, 5]}, stars={s.id: [True] * 3 for s in T.STAGES}, streak=dict(n=1, last=1, best=30), bosses=5,
                moments={m.id: 1 for m in moments.MOMENTS})
    seen = dict(top_runs=150, top_wickets=10, sixes=15, by_innings=True, by_runs=1, by_wickets=0)
    got = set()
    for fmt in T.FORMATS:
        g = dict(result=dict(outcome="won"), kind="tour", fmt=fmt, stars_won=[True] * 3, low=10)
        got |= badges.earned(full, g, seen, 5, 10)
    assert got == set(badges.BY_ID)
    lost = dict(g, result=dict(outcome="lost"), stars_won=[False] * 3)
    nothing = dict(seen, top_runs=0, top_wickets=0, sixes=0, by_innings=False, by_runs=0)
    assert badges.earned(W.blank(), lost, nothing, 0) == set()


def test_the_cabinet_is_drawn_empty_and_full(world, monkeypatch):
    from io import BytesIO
    from PIL import Image
    from services.world_tour import cabinet
    size = lambda data: Image.open(BytesIO(cabinet.render(data, data["uid"]))).size
    assert size(S.run(S.mine, 300)) == (1080, 1350)
    end_it(monkeypatch)
    for stage in T.ladder("t20"):
        win(100, stage.id)
    data = S.run(S.mine, 100)
    assert data["best_bat"] == ("Player 1", 88, 50) and data["best_bowl"] == ("Player 9", 4, 21)
    assert size(dict(data, name="A very long name for a team indeed", crown=True)) == (1080, 1350)
