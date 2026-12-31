"""The 3TC arena pictures: what they show, when they are sent, how they fail."""

import asyncio
import copy
import io
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PIL import Image
from telegram.error import BadRequest

import handlers.cipl_play as cp
import handlers.threetc_play as play
from services import (cipl_match as cm, config_service, ispl_card_image, ispl_card_sender,
                      rich_message as R, threetc_card_image as card, threetc_graphics as graphics,
                      threetc_match as T, threetc_scorecard as scorecard, threetc_theme as theme)
from tests.test_threetc_engine import _mk_xi


def build(overs=6, *, classic=False, names=("Alpha", "Bravo", "Charlie"), codes=("ALP", "BRA", "CHA"),
          emoji=("🔴", "🔵", "🟢")):
    teams = []
    for i in range(3):
        xi = _mk_xi("ABC"[i], 100 * (i + 1))
        teams.append(T.build_team(i, 1001 + i, 11 * (i + 1), names[i], xi[:3] + xi[5:7] + xi[8:] if classic else xi,
                                  code=codes[i], emoji=emoji[i]))
    state = T.build_threetc_state(match_id=7, overs=12 if classic else overs, teams=teams, chat_id=1, rng_seed=5)
    state["user_names"] = {"11": "Ana", "22": "Bo", "33": "Cy"}
    if classic:
        T.classic_draw(state)
    T.start_innings(state)
    return state


def over(state, runs=None):
    if state["view"] is None:
        T.start_innings(state)
    view = state["view"]
    args = (state, cm.eligible_bowlers(view)[0], "balanced", "balanced")
    if runs is None:
        return T.play_over(*args)
    with patch.object(cm, "calculate_outcome", return_value={"type": "runs", "runs": runs}):
        return T.play_over(*args)


def innings(state, runs=None):
    if state["view"] is None:
        T.start_innings(state)
    while state["view"] is not None:
        over(state, runs)


def live(state):
    """The decoded view of the board the borrowed Approach card would lead with."""
    play._sync_view(state)
    url = cp._threetc_picture_url(state["view"])
    return ispl_card_image.decode(url.rsplit("/", 1)[1][:-4])


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "1:test")
    monkeypatch.setattr(config_service, "get_threetc_graphic_card", lambda: True)
    monkeypatch.setattr(ispl_card_image, "_refused", {})
    ispl_card_sender._file_ids.clear()
    R.reset_support_latch()


def size(data):
    return Image.open(io.BytesIO(data)).size


# ── The live board ───────────────────────────────────────────────────────

def test_the_board_carries_all_three_sides_and_the_bowling_rotation():
    state = build()
    view = live(state)
    assert [(r[0], r[5]) for r in view["rows"]] == [("ALP", "bat"), ("BRA", "wait"), ("CHA", "wait")]
    assert view["h"] == "Innings 1 of 3" and view["x"][:2] == ["Next over", "CHA"]
    over(state)
    assert (view["ov"], view["ln"]) == ("0.0", 0)
    view = live(state)
    assert (view["ov"], view["ln"]) == ("1.0", 1)
    assert view["bc"] == "CHA" and view["lb"] == "BRA" and view["x"][1] == "BRA" and len(view["l"]) >= 6


def test_the_goal_follows_the_best_finished_score():
    state = build()
    assert live(state)["g"] is None
    innings(state, 1)                          # 36
    T.start_innings(state)
    assert live(state)["g"] == ["NEED 37", "to pass ALP off 36 balls"]
    for _ in range(3):
        over(state, 2)
    assert live(state)["g"] == ["SCORES LEVEL", "with ALP, 18 balls left"]
    over(state, 2)
    view = live(state)
    assert view["g"] == ["LEAD BY 12", "ahead of ALP, 12 balls left"]
    assert (view["k"], view["kn"]) == ("lead", "BRA go past ALP")
    over(state, 2)
    assert live(state)["k"] == "last"


def test_every_board_of_both_formats_draws_and_holds_still_during_the_picks():
    for state in (build(3), build(classic=True)):
        seen = set()
        while not T.is_completed(state):
            if state["view"] is None:
                assert card.jpeg(json.loads(json.dumps(card.break_view(state))))
                T.start_innings(state)
            play._sync_view(state)
            url = cp._threetc_picture_url(state["view"])
            assert url not in seen and len(url) < 1000
            seen.add(url)
            state["view"]["current_bowler"] = cm.eligible_bowlers(state["view"])[0]
            assert cp._threetc_picture_url(state["view"]) == url
            assert size(ispl_card_image.jpeg_for(url.rsplit("/", 1)[1][:-4]))[0] == theme.WIDTH
            over(state)


def test_a_resumed_classic_innings_does_not_show_its_last_over_from_before_halftime():
    state = build(classic=True)
    for _ in range(3):
        innings(state, 1)
    T.start_innings(state)
    view = live(state)
    assert view["new"] and view["l"] == [] and view["k"] is None
    assert view["x"][0] == "In the dugout"


def test_the_gold_super_over_races_only_its_two_sides():
    state = build(classic=True)
    for n in range(6):
        T.start_innings(state)
        innings(state, 2 if state["view"]["threetc"]["bat_idx"] != 2 else 0)
    assert card.break_view(state)["aim"] is None
    innings(state, 1)
    assert card.break_view(state)["aim"] == ["7", "to win gold"]
    T.start_innings(state)
    view = live(state)
    assert view["k"] == "super" and view["g"] == ["NEED 7", "for gold, off 6 balls"]
    assert [r[2] for r in view["rows"]] == [6, 0]
    card.render(view)
    innings(state, 2)
    payload = scorecard.final_cards(state)[-1]["payload"]
    assert graphics.headline(payload)[1] == "Won in the Super Over"
    graphics.render(payload)


def test_own_squads_get_three_lights_and_readable_labels():
    state = build(3, names=("Royal Street Fighters", "ಬೆಂಗಳೂರು", "🔥" + "K" * 40), codes=("", "", ""), emoji=("🏏",) * 3)
    view = live(state)
    assert [r[0] for r in view["rows"]] == ["Royal Street", "Team 2", "K" * 11 + "…"]
    assert len({r[1] for r in view["rows"]}) == 3
    card.render(view)
    while not T.is_completed(state):
        over(state)
    for made in scorecard.final_cards(state):
        graphics.render(made["payload"])


def test_sides_that_share_a_colour_are_told_apart():
    chosen = theme.colours([{"emoji": "🔴"}, {"emoji": "🔴"}, {"emoji": "🔴"}])
    assert len(set(chosen)) == 3 and chosen[0] == theme.TEAM_LIGHTS["🔴"]


# ── Sending ──────────────────────────────────────────────────────────────

class Bot:
    def __init__(self, refuse=False):
        self.refuse, self.posts, self.texts = refuse, [], []

    async def _post(self, endpoint, payload, **_):
        if self.refuse and any(b["type"] == "photo" for b in payload["rich_message"]["blocks"]):
            raise BadRequest("Wrong file identifier/HTTP URL specified")
        self.posts.append(payload)
        return {"message_id": 5, "date": 1, "chat": {"id": 1, "type": "group"}}

    async def send_message(self, chat_id, text=None, **_):
        self.texts.append(text)
        return SimpleNamespace(message_id=6)

    async def delete_message(self, *_):
        pass


def send(monkeypatch, state, bot, prompt):
    async def saved(*_, **__):
        return None
    monkeypatch.setattr(cp, "_ss", saved)
    asyncio.run(prompt(SimpleNamespace(bot=bot, bot_data={}, job_queue=None), 7, state))
    return bot


def test_the_bowler_card_leads_with_an_uploaded_picture(monkeypatch):
    state = build()
    bot = send(monkeypatch, state, Bot(), play._prompt_bowler)
    blocks = bot.posts[-1]["rich_message"]["blocks"]
    assert blocks[0]["type"] == "photo" and blocks[0]["photo"]["media"].startswith("attach://")
    assert blocks[1]["type"] == "details" and "Ana" not in str(blocks[1])
    assert bot.posts[-1]["reply_markup"] and not bot.texts


def test_the_break_leads_with_its_picture_and_keeps_the_start_button(monkeypatch):
    state = build(1)
    innings(state)
    bot = send(monkeypatch, state, Bot(), play._innings_break)
    payload = bot.posts[-1]
    assert payload["rich_message"]["blocks"][0]["type"] == "photo"
    assert "tcp_next_7_0" in str(payload["reply_markup"])


@pytest.mark.parametrize("prompt", [play._prompt_bowler, play._innings_break])
def test_a_refused_picture_falls_back_to_the_text_card(monkeypatch, prompt):
    state = build(1)
    if prompt is play._innings_break:
        innings(state)
    bot = send(monkeypatch, state, Bot(refuse=True), prompt)
    assert not bot.posts and "Alpha" in bot.texts[-1]


@pytest.mark.parametrize("why", ["switch", "broken"])
def test_no_picture_leaves_the_card_as_it_was(monkeypatch, why):
    state = build(1)
    if why == "switch":
        monkeypatch.setattr(config_service, "get_threetc_graphic_card", lambda: False)
    else:
        def fail(*_):
            raise RuntimeError("no board")
        monkeypatch.setattr(card, "board", fail)
        monkeypatch.setattr(card, "break_view", fail)
    view = play._sync_view(state)
    assert cp._threetc_picture_url(view) is None
    assert cp._approach_card_blocks(view)[0]["type"] == "heading"
    innings(state)
    assert play._break_blocks(state, ["x"]) is None


def test_the_switch_is_on_until_an_admin_unticks_it(monkeypatch):
    monkeypatch.undo()
    for stored, shown in ((None, True), (True, True), (False, False)):
        monkeypatch.setattr(config_service, "_THREETC_CARD_CACHE", {"on": None, "loaded_at": float("-inf")})
        monkeypatch.setattr(config_service, "_refresh", lambda **_: {"threetc_graphic_card": stored})
        assert config_service.get_threetc_graphic_card() is shown


# ── The innings card and the podium ──────────────────────────────────────

@pytest.fixture(scope="module")
def finished():
    state = build(6)
    while not T.is_completed(state):
        over(state)
    ranking = {"rated": True, "by_team": {i: {"after": 1500, "delta": 9 - 9 * i} for i in range(3)}}
    return [made["payload"] for made in scorecard.final_cards(state, ranking)]


def test_each_side_keeps_one_colour_on_every_card(finished):
    podium = {team["idx"]: team["color"] for team in finished[-1]["teams"]}
    for payload in finished[:3]:
        assert payload["color"] == podium[payload["idx"]]
        assert all(group["color"] == podium[group["idx"]] for group in payload["bowling"])
    for payload in finished:
        assert size(graphics.render(json.loads(json.dumps(payload))))[0] == theme.WIDTH


def test_cards_archived_before_the_arena_still_draw(finished):
    old = copy.deepcopy(finished)
    for team in old[-1]["teams"]:
        for key in ("idx", "balls", "color", "bats", "bowls", "fours", "sixes"):
            del team[key]
    old[0]["bowling"][0].pop("color")
    del old[0]["color"]
    old[0].update(fow=[], batting=[])
    graphics.render(old[-1])
    graphics.render(old[0])


@pytest.mark.parametrize("places, change, who, how", [
    ((1, 2, 3), {}, "WINNER", "Won by 1 run"),
    ((1, 2, 3), {"runs": 50, "wickets": 9}, "WINNER", "Won on fewer wickets lost"),
    ((1, 2, 3), {"runs": 50}, "WINNER", "Won on fewer balls used"),
    ((1, 1, 3), {"runs": 50}, "TIED AT THE TOP", "Winner and "),
    ((1, 1, 1), {"runs": 50}, "ALL SQUARE", "Gold for all three"),
])
def test_the_headline_says_how_it_was_won(finished, places, change, who, how):
    data = copy.deepcopy(finished[-1])
    for team, place in zip(data["teams"], places):
        team.update(place=place, runs=50, wickets=3)
    data["teams"][0]["name"] = "Winner"
    data["teams"][1].update({"runs": 49, **change})
    head = graphics.headline(data)
    assert head[0] == who and head[1].startswith(how)
    graphics.render(data)


def test_a_long_dismissal_keeps_both_surnames():
    assert graphics._dismissal("c Rahul Tripathi b Matheesha Pathirana", 300) == "c R Tripathi b M Pathirana"
    assert graphics._dismissal("not out", 300) == "not out"
