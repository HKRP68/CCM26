"""The Test cards: every result draws, and no other format changes look."""

import io
import json

import pytest
from PIL import Image

from services import fiveday_captain, fiveday_match
from services import mtest_graphics as G
from services import mtest_match as M
from services import mtest_scorecard as S
from services import scorecard_delivery as D
from tests.test_fiveday_match import new as new_fiveday
from tests.test_mtest_match import new, over


def finished(fmt="mini", seed=1, final=False, names=("Alpha", "Beta")):
    state = new(fmt, seed=seed)
    for team, name in zip(state["teams"], names):
        team["name"] = name
    if final:
        state["mtc_final"] = "2026-12"
    while not M.is_completed(state):
        if state["next_action"] == M.A_FOLLOW_ON:
            M.choose_follow_on(state, True)
        elif state["view"] is None:
            M.start_innings(state)
        else:
            over(state)
    return state


def archived(card):
    return json.loads(json.dumps(card["payload"], default=str))


def size(png):
    return Image.open(io.BytesIO(png)).size


@pytest.mark.parametrize("fmt", ("mini", "classic", "grand"))
@pytest.mark.parametrize("final", (False, True))
def test_every_archived_card_draws(fmt, final):
    cards = S.final_cards(finished(fmt, final=final))
    for card in cards:
        width, height = size(D.render_card(card["card_type"], archived(card)))
        assert width == G.W and 700 < height < 2000


@pytest.mark.parametrize("result", (
    {"kind": "drawn", "winner": None, "margin": 0, "text": "Match drawn"},
    {"kind": "tie", "winner": None, "margin": 0, "text": "Match tied"},
    {"kind": "innings", "winner": 1, "margin": 7, "text": "Beta win by an innings and 7 runs"}))
def test_every_result_draws(result):
    state = finished()
    state["result"] = result
    assert size(G.poster(archived(S.summary_card(state))))


def test_a_match_conceded_before_any_innings_draws():
    state = new()
    M.start_innings(state)
    M.forfeit(state, 0)
    payload = archived(S.summary_card(state))
    assert payload["forfeit"] and not payload["potm_name"] and not payload["innings"]
    assert size(G.poster(payload))


def test_a_match_conceded_mid_innings_shows_the_score():
    state = new()
    view = M.start_innings(state)
    view.update(total_runs=23, total_wickets=1, current_over=4, current_ball=0)
    M.forfeit(state, 0)
    payload = archived(S.summary_card(state))
    assert [(i["score_text"], i["overs"]) for i in payload["innings"]] == [("23/1", "3.0")]
    assert not payload["potm_name"]
    assert size(G.poster(payload))


def test_hard_names_draw():
    names = ("Royal Challengers Bangalore Super Kings Eleven " * 2, "Бенгальские Тигры 🐯")
    for card in S.final_cards(finished(names=names)):
        assert size(D.render_card(card["card_type"], archived(card)))


def test_a_score_goes_under_the_side_that_made_it():
    state = finished(seed=3)
    payload = S.summary_card(state)["payload"]
    for side in (0, 1):
        mine = [i for i in payload["innings"] if i["side"] == side]
        assert [i["turn"] for i in mine] == list(range(1, len(mine) + 1))
        assert sum(i["runs"] for i in mine) == M.total(state, side)


def test_a_broken_picture_is_skipped():
    payload = archived(S.summary_card(finished()))
    assert size(G.poster(payload, {"logo0": b"nope", "card": b"nope", "colour0": "nope"}))


def test_t20_cards_do_not_use_the_test_board(monkeypatch):
    def fail(*_a, **_k):
        raise AssertionError("a T20 card was drawn on the Test board")
    monkeypatch.setattr(G, "batting", fail)
    payload = archived(S.innings_cards(finished(), finished()["archive"][0])[0])
    payload["match_title"] = "CHALLENGE LEAGUE"
    assert size(D.render_card(D.CARD_BATTING, payload))[0] > 0


# ── the five-day Test ────────────────────────────────────────────────

def boards(seed=1, per_day=40, **changes):
    """``(finished state, the board at every Stumps)`` of a whole Classic Test."""
    state, out = new_fiveday(per_day, seed, sky=None), []
    state.update(changes)
    while not M.is_completed(state):
        fiveday_captain.step(state)
        while len(out) < len(state["days"]) and not M.is_completed(state):
            board = S.stumps_payload(state, state["days"][len(out)])
            out.append(json.loads(json.dumps(board)))
    return state, out


@pytest.mark.parametrize("changes", ({}, {"night": True}, {"mtc_final": "2026-12"}))
def test_every_stumps_board_draws(changes):
    _state, payloads = boards(seed=3, **changes)
    assert len(payloads) >= 2
    for number, p in enumerate(payloads, 1):
        assert (p["day"], len(p["sessions"]), sum(p["odds"] or [100])) == (number, 3, 100)
        width, height = size(G.stumps(p))
        assert width == G.W and 1200 < height < 1700


def test_the_board_at_an_innings_break_says_who_is_next():
    state = new_fiveday(40, 1)
    fiveday_match.start_innings(state)
    while state["view"] is not None:
        fiveday_captain.step(state)
    day = {"day": 1, "stars": [None, None]}
    p = S.stumps_payload(state, day)
    assert (p["crease"], p["odds"], p["crease_title"]) == ([], None, "Innings break")
    assert p["crease_foot"] == "BRA start their 1st innings tomorrow"
    assert size(G.stumps(p))


def test_hard_names_fit_on_the_board():
    state = new_fiveday(40, 1, sky=None)
    for team, name in zip(state["teams"], ("Royal Challengers Bangalore Super Kings Eleven " * 2,
                                           "Бенгальские Тигры 🐯")):
        team["name"] = name
    while not state["days"]:
        fiveday_captain.step(state)
    assert size(G.stumps(S.stumps_payload(state, state["days"][0]), {"logo0": b"not an image"}))


def test_a_five_day_poster_tells_the_finish_and_the_sessions():
    state, _ = boards(seed=3, night=True)
    cards = S.final_cards(state)
    payload = archived(cards[-1])
    assert payload["note"] and payload["pink"]
    told = [w for day in payload["days"] for w in day["sessions"]]
    assert len(told) == len(state["sessions"]) and set(told) <= {0, 1, None, "rain"}
    for card in cards:
        assert archived(card)["fiveday"]
        assert size(D.render_card(card["card_type"], archived(card)))
    assert "note" not in archived(S.summary_card(finished())) or not archived(
        S.summary_card(finished()))["note"]


def test_a_side_keeps_its_colour_only_when_the_two_can_be_told_apart():
    own = lambda a, b: G._sides({"colour0": a, "colour1": b}) != G.SIDES
    assert own("#FDB913", "#004BA0")                      # yellow and blue
    assert not own("#FDB913", "#F9CD05")                  # two yellows
    assert not own("#0C291F", "#FDB913")                  # invisible on the board
    assert not own("#D6D0BC", "#004BA0")                  # looks like the draw
    assert not own(None, "#004BA0") and not own(None, None)
