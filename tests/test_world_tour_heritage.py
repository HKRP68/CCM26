"""CMU Heritage: the champions of six seasons, from the archive to the last star."""
import json
import random

import pytest

from services.world_tour import game as G, heritage as H, look, rewards as W, store as S, teams as T
from tests._world_tour_world import template, world  # noqa: F401
from tests.test_world_tour_store import end_it, wallet
from tests.test_world_tour_telegram import chat  # noqa: F401


def beat(tg, sid):
    view = S.run(S.start_heritage, tg, sid)
    return S.act(tg, "heritage", view["revision"], "coach")["game"]["reward"]


def test_every_champion_is_a_side_that_can_play():
    data = json.loads(open("data/stadiums.json", encoding="utf-8").read())
    grounds = {row["name"] for row in (data if isinstance(data, list) else data["stadiums"])}
    assert [c.season for c in H.CHAPTERS] == list(range(1, len(H.CHAPTERS) + 1))
    for c in H.CHAPTERS:
        xi = T.build_xi(c.stage)
        assert len(xi) == len({p["name"] for p in xi}) == 11
        assert sum(p["category"] in ("Bowler", "All-rounder") for p in xi) >= 5
        assert any(p["category"] == "Wicket Keeper" for p in xi)
        assert sum(bool(p["traits"]) for p in xi) == 1, "the star of the final, and nobody else"
        star = next(p["name"] for p in xi if p["traits"])
        assert c.star.startswith(star)
        assert c.stage.ground in grounds and c.venue in grounds
        assert T.badge(c.stage)[1] == f"S{c.season}" and c.stage.code in T.COLOURS


def test_the_ratings_are_those_of_the_final():
    ratings = {(c.season, p["name"]): p["rating"] for c in H.CHAPTERS for p in T.build_xi(c.stage)}
    for who, rating in {(1, "Rohit Sharma"): 93, (2, "Devon Conway"): 87, (6, "Devon Conway"): 89,
                        (4, "Trent Boult"): 95, (4, "Nitish Kumar Reddy"): 80, (5, "Nitish Kumar Reddy"): 82,
                        (3, "Rashid Khan"): 92, (6, "James Anderson"): 95}.items():
        assert ratings[who] == rating


def test_season_by_season_to_the_pack(world, monkeypatch):
    with pytest.raises(G.RuleError, match="season before"):
        S.run(S.start_heritage, 100, "cmu-s2")
    end_it(monkeypatch, outcome="lost")
    assert beat(100, "cmu-s1")["coins"] == 0
    with pytest.raises(G.RuleError, match="season before"):
        S.run(S.start_heritage, 100, "cmu-s2")
    end_it(monkeypatch, stars=(True, False, True))
    first = beat(100, "cmu-s1")
    assert first["coins"] == W.HERITAGE_WIN + 2 * W.HERITAGE_STAR and "chapter" in first["badges"]
    end_it(monkeypatch)
    again = beat(100, "cmu-s1")
    assert again["new_stars"] == 1 and again["coins"] == W.REPEAT["t20"] + W.HERITAGE_STAR
    for c in H.CHAPTERS[1:]:
        last = beat(100, c.stage.id)
    assert last["heritage"] and last["gems"] == W.TROPHY_GEMS and {"cmu", "archive"} <= set(last["badges"])
    p = S.run(S.mine, 100)["progress"]
    assert H.beaten(p) == 6 and H.star_count(p) == 18 and not p["owed"]
    assert wallet(world) == (W.REPEAT["t20"] + 6 * W.HERITAGE_WIN + 18 * W.HERITAGE_STAR,
                             W.TROPHY_GEMS)
    assert W.star_count(p) == 0 and S.run(S.table) == []        # the world table is for the three tours
    more = beat(100, "cmu-s6")
    assert not more.get("heritage") and more["gems"] == 0


def test_repeat_coins_are_shared_with_the_ladders(world, monkeypatch):
    end_it(monkeypatch)
    beat(100, "cmu-s1")
    coins = [beat(100, "cmu-s1")["coins"] for _ in range(W.REPEATS_A_DAY + 1)]
    assert coins == [W.REPEAT["t20"]] * W.REPEATS_A_DAY + [0]


def test_a_new_season_opens_for_who_has_beaten_the_others():
    p = W.blank()
    p["heritage"] = {"won": 5, "stars": {}}
    p["paid"] = ["heritage"]
    out = W.settle_heritage(p, 5, 7, "cmu-s6", "won", [True] * 3, "d")
    assert not out.get("heritage") and p["heritage"]["won"] == 6
    assert not W.settle_heritage(p, 6, 7, "cmu-s7", "won", [True] * 3, "d").get("heritage")
    assert not p["owed"]


def test_from_the_page_to_the_scorecard(chat, monkeypatch):  # noqa: F811
    text = chat.send("heritage").check()
    assert "Season 7 joins" in text and "🔒" in text
    text = chat.tap("The Beginning").check()
    assert "Rohit Sharma, 72* (35)" in text and "Racemic Visibility" in text
    chat.tap("Go to the toss").check()
    chat.tap("Heads").check()
    if "🏏 Bat first" in chat.buttons:
        chat.tap("Bat first").check()
    chat.tap("Save and leave").check()
    assert "▶️ CMU Heritage" in chat.buttons
    chat.tap("CMU Heritage").tap("Continue").check()
    chat.tap("Next wicket").check()
    for _ in range(90):
        if chat.photos:
            break
        chat.tap("Ask the coach").check()
    assert chat.photos and "↻ Play them again" in chat.buttons
    chat.tap("Play them again").tap("Go to the toss").tap("Heads").tap("Give up").tap("Yes, give up").check()
    end_it(monkeypatch)
    for c in H.CHAPTERS:
        chat.data(f"wtr:100:hc:{c.stage.id}").check()
        chat.tap("Go to the toss")
        view = S.run(S.resume, 100, "heritage")
        S.act(100, "heritage", view["revision"], "coach")
        assert "The real final" in chat.data("wtr:100:g:heritage").check()
    assert "Every champion of the CMU Cup" in chat.card.html
    assert "beaten every champion" in chat.send("heritage").check()
    for page in ("history", "me", "rewards", "badges"):
        chat.send(page).check()


def test_a_closed_chapter_and_nonsense_are_refused(chat):  # noqa: F811
    for bad in ("hc:cmu-s2", "hg:cmu-s6", "hc:cmu-s9", "hg", "hc:t20-ned09"):
        chat.alerts.clear()
        chat.data(f"wtr:100:{bad}")
        assert chat.alerts[-1] and chat.card is None, bad


@pytest.mark.parametrize("chapter", H.CHAPTERS, ids=lambda c: c.stage.id)
def test_the_pictures_wear_the_badge_of_the_season(chapter, monkeypatch):
    from services.world_tour import board, picture
    from tools.calibrate_world_tour import own_xi
    monkeypatch.setattr(look, "_mine", lambda uid, name: ((22, 116, 226), None))
    monkeypatch.setattr(picture, "_face", lambda *a: None)
    random.seed(chapter.season)
    rng = random.Random(chapter.season)
    g = G.new_match(chapter.stage, 0, "Riders", own_xi(88), rng)
    assert g["kind"] == "heritage"
    G.play(g, "toss.heads", rng)
    if G.turn(g) == "choose":
        G.play(g, "elect.bat", rng)
    v = json.loads(json.dumps(board.view(g, 7)))
    assert len(v["st"]) == 3 and board.draw(v).size[0] == 1280
    g["pace"] = "w"
    while G.turn(g) != "done":
        G.play(g, "coach", rng)
    assert picture.draw(g, 7).size[0] == 1280
    assert look.sides("Riders", chapter.stage.name, 7)[1].key == f"S{chapter.season}"
