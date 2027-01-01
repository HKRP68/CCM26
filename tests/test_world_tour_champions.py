"""Champion XIs: the throne, who may take it on, and a side that plays like its captain."""
import json
import random

import pytest
from sqlalchemy import select

from models import User, UserRoster
from models_world_tour import (WorldTourGame as Game, WorldTourResult as Result, WorldTourSiege as Siege,
                               WorldTourThrone as Throne)
from services.world_tour import champions as C, game as G, habits as H, rewards as W, store as S, teams as T
from tests._world_tour_world import template, world  # noqa: F401
from tests.test_world_tour_store import end_it, wallet, win
from tests.test_world_tour_telegram import chat  # noqa: F401


def cup(monkeypatch, tg=100):
    end_it(monkeypatch)
    for stage in T.ladder("t20"):
        win(tg, stage.id)


def fight(monkeypatch, tg, owner, outcome, **facts):
    end_it(monkeypatch, outcome=outcome, **facts)
    view = S.run(C.start, tg, owner)
    if outcome == "lost":
        monkeypatch.setattr(S, "short_score", lambda g: (490, "Lost with 10 balls left (80 made)"))
    return S.act(tg, "throne", view["revision"], "coach")["game"]["reward"]


def tomorrow(monkeypatch, days=1):
    day = C.today() + days
    monkeypatch.setattr(C, "today", lambda: day)
    monkeypatch.setattr(S, "_today", lambda: f"day {day}")


def test_only_a_cup_winner_gets_a_throne(world, monkeypatch):
    with pytest.raises(G.RuleError, match="cup first"):
        S.run(C.put, 100, "Flat")
    assert S.run(C.board) == []
    cup(monkeypatch)
    assert S.run(C.board) == []         # nobody is put there without asking
    with pytest.raises(G.RuleError, match="pitches"):
        S.run(C.put, 100, "Moon")
    S.run(C.put, 100, "Flat")
    assert [r["name"] for r in S.run(C.board)] == ["Team 1"]
    with pytest.raises(G.RuleError, match="your own"):
        S.run(C.start, 100, 1)


def test_the_record_the_coins_and_the_message(world, monkeypatch):
    cup(monkeypatch)
    S.run(C.put, 100, "Dry")
    before = wallet(world, 2)[0]
    for _ in range(3):
        prize = fight(monkeypatch, 200, 1, "lost")
        assert prize["coins"] == 0 and prize["throne"]["tell"] is None
        with pytest.raises(G.RuleError, match="tomorrow"):
            S.run(C.start, 200, 1)
        tomorrow(monkeypatch)
    assert fight(monkeypatch, 200, 1, "drawn")["throne"]["streak"] == 4       # a tie is a defence
    tomorrow(monkeypatch)
    prize = fight(monkeypatch, 200, 1, "won")
    assert prize["coins"] == W.CHAMPION_WIN and prize["throne"]["ended"] == 4
    assert prize["throne"]["tell"] == 100 and prize["throne"]["back"] is None and "upset" in prize["badges"]
    t = S.run(C.mine, 100)["throne"]
    assert (t["met"], t["defended"], t["lost"], t["streak"], t["best"]) == (5, 4, 1, 0, 4)
    assert t["last"][0][:2] == ("Team 2", "won") and len(t["last"]) == 5
    assert wallet(world, 2)[0] == before + W.CHAMPION_WIN and wallet(world, 1)[0] > 0


def test_coins_once_a_day_and_one_message_a_day(world, monkeypatch):
    with world.begin() as db:
        for i in range(1, 13):
            db.add(UserRoster(user_id=3, player_id=i, order_position=i))
    cup(monkeypatch)
    cup(monkeypatch, 300)
    paid = wallet(world)[0]
    S.run(C.put, 100, "Flat")
    S.run(C.put, 300, "Flat")
    assert wallet(world)[0] == paid                         # a throne pays its captain nothing
    first, second = fight(monkeypatch, 200, 1, "won"), fight(monkeypatch, 200, 3, "won")
    assert (first["coins"], second["coins"]) == (W.CHAMPION_WIN, 0)
    again = fight(monkeypatch, 300, 1, "won")               # the second defeat of that day
    assert first["throne"]["tell"] == 100 and again["throne"]["tell"] is None
    assert again["throne"]["back"] == 3


def test_leaving_the_match_is_a_defence(world, monkeypatch):
    cup(monkeypatch)
    S.run(C.put, 100, "Flat")
    monkeypatch.undo()
    monkeypatch.setattr(S, "get_session", world)
    view = S.run(C.start, 200, 1)
    assert S.run(C.start, 200, 1)["revision"] == view["revision"]
    S.run(S.give_up, 200, "throne", view["revision"])
    assert S.run(C.mine, 100)["throne"]["defended"] == 1
    assert S.run(S.history, 200)[0].detail == "Team 1: gave up"
    with pytest.raises(G.RuleError, match="tomorrow"):
        S.run(C.start, 200, 1)


def test_the_throne_keeps_its_eleven_until_it_is_updated(world, monkeypatch):
    cup(monkeypatch)
    S.run(C.put, 100, "Flat")
    old = [p["name"] for p in S.run(C.mine, 100)["throne"]["xi"]]
    with world.begin() as db:
        row = db.scalar(select(UserRoster).where(UserRoster.user_id == 1, UserRoster.player_id == 1))
        row.order_position, spare = 12, db.scalar(select(UserRoster).where(
            UserRoster.user_id == 1, UserRoster.player_id == 12))
        spare.order_position = 1
    assert [p["name"] for p in S.run(C.mine, 100)["throne"]["xi"]] == old
    S.run(C.put, 100, "Green")
    t = S.run(C.mine, 100)["throne"]
    assert [p["name"] for p in t["xi"]] != old and t["pitch"] == "Green"


def test_leaving_a_ban_and_a_reset(world, monkeypatch):
    from services.user_reset_service import reset_user
    cup(monkeypatch)
    S.run(C.put, 100, "Flat")
    view = S.run(C.start, 200, 1)       # begun while the champion is there
    S.run(C.leave, 100)
    assert S.run(C.board) == []
    with pytest.raises(G.RuleError, match="not on its throne"):
        S.run(C.show, 200, 1)
    S.run(C.put, 100, "Flat")
    with world.begin() as db:
        db.get(User, 1).is_banned = True
    assert S.run(C.board) == []
    with world.begin() as db:
        db.get(User, 1).is_banned = False
        reset_user(db, db.get(User, 1))
    with world() as db:
        assert db.query(Throne).count() == db.query(Siege).count() == 0
    end_it(monkeypatch)
    prize = S.act(200, "throne", view["revision"], "coach")["game"]["reward"]
    assert prize["throne"]["tell"] is None and prize["coins"] == W.CHAMPION_WIN


# ── Habits ───────────────────────────────────────────────────────────

def throne_match(habits, seed=1, mine=88):
    from tools.calibrate_world_tour import own_xi
    foe = T.Stage("throne", "t20", "Champions", "XI", 0, "Even", "Lord's Cricket Ground", H.persona(habits),
                  "hard", "", (), ())
    theirs = [dict(p, roster_id=900_000 + i) for i, p in enumerate(own_xi(88))]
    g = G.new_short("throne", "Club", own_xi(mine), foe, theirs, C.OVERS, f"t{seed}")
    g.update(owner=1, siege=1, habits=habits)
    return g


def test_only_your_own_choices_are_learned():
    g = throne_match({})
    random.seed(1)
    G.play(g, "bat.ultra")
    G.play(g, "coach")
    assert g["mine"] == {"bat": {"powerplay": {"ultra": 1}}}
    g["pace"] = "b"
    for _ in range(4):                  # balls of one over are one over
        G.play(g, "bat.rotate")
    assert g["mine"]["bat"]["powerplay"] == {"ultra": 1, "rotate": 1}
    p = W.blank()
    for _ in range(200):
        H.learn(p, g)
    line = p["habits"]["bat"]["powerplay"]
    assert sum(line.values()) <= H.KEEP + 2 and line["ultra"] == line["rotate"]


def test_the_side_plays_like_its_captain():
    names = ["Quick C", "Spinner A"]
    habits = {"bat": {ph: {"rotate": 60} for ph in H.PHASES}, "bowl": {ph: {"variation": 60} for ph in H.PHASES},
              "hand": {"powerplay": {names[0]: 40}, "death": {names[1]: 40}}}

    def play(known):
        seen, first = {"bat": [], "bowl": []}, []
        for seed in range(8):
            random.seed(seed)
            g = throne_match(known, seed)
            while G.turn(g) != "done":
                asked = G.turn(g)
                if asked == "bat" and g["live"]["current_over"] <= 3:
                    first.append(g["live"]["current_bowler"]["name"])
                G.play(g, "coach")
                o = g["last"][-1]
                seen["bowl" if asked == "bat" else "bat"].append(o["bowl" if asked == "bat" else "bat"])
        share = lambda rows, x: sum(r == x for r in rows) / len(rows)
        return share(seen["bat"], "rotate"), share(seen["bowl"], "variation"), share(first, names[0])
    theirs, nobody = play(habits), play({})
    assert all(a > b + .15 for a, b in zip(theirs, nobody)), (theirs, nobody)


def test_the_bowling_always_works_out():
    """A captain in love with one bowler still gets ten legal overs from bowlers."""
    habits = {"hand": {ph: {"Quick A": 99, "Quick B": 60} for ph in H.PHASES}}
    for seed in range(8):
        random.seed(seed)
        g = throne_match(habits, seed)
        while G.turn(g) == "bat":
            G.play(g, "coach")
        by = g["innings"][0]["bowling"]
        assert all(w["balls"] <= 12 for w in by)
        assert not {w["name"] for w in by} & {"Opener A", "Opener B", "Number Three", "Number Four"}


def test_a_style_is_told_only_when_it_is_known():
    assert H.describe({}) == [] and H.persona({}) == "tactician"
    line = lambda key: {ph: {key: 20} for ph in H.PHASES}
    assert H.persona({"bat": line("ultra")}) == "aggressor" and H.persona({"bat": line("defensive")}) == "grinder"
    rows = H.describe({"bat": line("ultra"), "hand": {"death": {"Jasprit Bumrah": 9, "Wasim Akram": 4}}})
    assert rows[0][1].endswith("100%") and rows[2][3] == "Bumrah, Akram" and rows[0][2] == "–"


# ── On the screen ────────────────────────────────────────────────────

def test_from_the_cup_to_the_fall(chat, world, monkeypatch):  # noqa: F811
    assert "throne is empty" in chat.send("champions").check()
    assert "Win any World Tour cup" in chat.tap("My champion XI").check()
    real = {name: getattr(G, name) for name in ("play", "facts", "stars")}
    cup(monkeypatch)
    assert "be the boss" in chat.data("wtr:100:g:t20").check()
    chat.tap("My champion XI").check()
    assert "on the throne" in chat.tap("🏟 Dry").check()
    assert "✅ Dry" in chat.buttons
    chat.tap("Update my XI").check()
    assert "Your champion XI" in chat.send().check()
    chat.send("champions").tap("⚔️ Team 1").check()
    assert not [t for t in chat.buttons if "Take them on" in t]
    for name, fn in real.items():
        monkeypatch.setattr(G, name, fn)
    chat.tg = 200
    chat.send("champions").check()
    chat.tap("⚔️ Team 1").check()
    chat.tap("Take them on").check()
    chat.tap("Save and leave").check()
    chat.send("champions").tap("⚔️ Team 1").tap("Continue").check()
    chat.tap("5 overs")
    for _ in range(60):
        if chat.photos:
            break
        chat.tap("Ask the coach").check()
    assert chat.photos and "Other champions" in " ".join(chat.buttons)
    assert "Come back tomorrow" in chat.tap("Other champions").tap("⚔️ Team 1").check()
    chat.send("history").check()
    chat.send("rewards").check()
    tomorrow(monkeypatch)
    chat.send("champions").tap("⚔️ Team 1").tap("Take them on")
    end_it(monkeypatch)
    chat.sent.clear()
    assert "You beat the champion XI of Team 1" in chat.tap("Ask the coach").check()
    assert len(chat.sent) == 1 and chat.sent[0][0] == 100 and "was beaten" in chat.sent[0][1]
    chat.tg = 100
    assert "Team 2" in chat.send("throne").check()
    chat.tap("Leave the throne").check()
    assert "record is kept" in chat.card.html


def test_giving_up_and_nonsense(chat, monkeypatch):  # noqa: F811
    cup(monkeypatch)
    chat.send("throne").tap("🏟 Flat")
    monkeypatch.setattr(G, "turn", lambda g: "bat" if g["phase"] == "live" else g["phase"])
    chat.tg = 200
    chat.send("champions").tap("⚔️ Team 1").tap("Take them on").tap("Give up").check()
    chat.tap("Yes, give up").check()
    assert "1 of 1" in chat.card.html
    for bad in ("tc:99", "ts:1", "tp:99", "tp:0", "tc:x", "thr:-1"):
        chat.alerts.clear()
        chat.data(f"wtr:200:{bad}")
        assert chat.alerts[-1], bad


def test_both_pictures_wear_both_crests(world, monkeypatch):
    from services.world_tour import board, look, picture
    asked = []
    monkeypatch.setattr(look, "_mine", lambda uid, name: (asked.append(uid), ((200, 30, 60), None))[1])
    monkeypatch.setattr(picture, "_face", lambda *a: None)
    random.seed(3)
    g = throne_match({}, 3)
    v = json.loads(json.dumps(board.view(g, 7)))
    assert board.draw(v).size[0] == 1280 and asked == [7, 1]
    while G.turn(g) != "done":
        G.play(g, "coach")
    assert picture.draw(g, 7).size[0] == 1280 and asked[2:] == [7, 1]


def test_a_saved_match_is_found_when_the_champion_has_left(chat, monkeypatch):  # noqa: F811
    cup(monkeypatch)
    S.run(C.put, 100, "Flat")
    monkeypatch.setattr(G, "turn", lambda g: "bat" if g["phase"] == "live" else g["phase"])
    chat.tg = 200
    chat.send("champions")
    assert "▶️ Continue your match" not in chat.buttons
    chat.tap("⚔️ Team 1").tap("Take them on").tap("Save and leave")
    S.run(C.leave, 100)
    chat.send("champions").tap("Continue your match").check()
    chat.tap("Give up").tap("Yes, give up").check()
    assert "Match given up" in chat.data("wtr:200:g:throne").check()     # an old Continue button
    chat.send("champions")
    assert "▶️ Continue your match" not in chat.buttons


def test_an_old_match_does_not_write_into_the_attempt_of_somebody_else(world, monkeypatch):
    cup(monkeypatch)
    S.run(C.put, 100, "Flat")
    view = S.run(C.start, 200, 1)
    with world.begin() as db:           # a reset, and the number is given out again
        db.get(Siege, view["game"]["siege"]).user_id = 3
    end_it(monkeypatch, outcome="drawn")
    S.act(200, "throne", view["revision"], "coach")
    with world() as db:
        assert db.get(Siege, view["game"]["siege"]).outcome is None
        assert db.get(Throne, 1).streak == 0


def test_only_a_bowler_you_picked_is_learned():
    g = throne_match({})
    random.seed(4)
    while G.turn(g) == "bat":
        G.play(g, "coach")
    g["pace"] = "1"
    G.play(g, "coach")
    assert "hand" not in g.get("mine", {})
    G.play(g, "bowler.1")
    name = g["live"]["current_bowler"]["name"]
    G.play(g, "coach")                  # your bowler, the coach's plan
    G.play(g, "coach")
    assert [n for line in g["mine"]["hand"].values() for n in line.items()] == [(name, 1)]
