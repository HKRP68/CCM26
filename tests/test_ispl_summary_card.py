"""ISPL matches get their own street summary; nothing else changes."""

import io
import json

import pytest
from PIL import Image

from handlers import cipl_play as cp
from services import cipl_match, ispl_summary_card as poster
from services import match_summary_card, scorecard_delivery
from tests.test_bot_match_flow import _make_xi


def finished(ispl=True):
    state = cipl_match.build_cipl_state(
        match_id=412, overs=10, bat_user_id=7, bowl_user_id=8, bat_user_tg=7,
        bowl_user_tg=8, bat_xi=_make_xi(84, 0), bowl_xi=_make_xi(80, 5000),
        bat_team_name="Mumbai Gullies", bowl_team_name="Chennai Streets",
        chat_id=1, pitch_type="Hard", **({"ispl": True} if ispl else {}))
    state["bat_team_emoji"], state["bowl_team_emoji"] = "🔵", "🟡"
    for innings in (1, 2):
        while not cipl_match.is_innings_over(state):
            over = state["current_over"]
            if ispl and over == 3:
                state["tape_overs"] = [3]
            if ispl and over == 7:
                state["fifty50"] = {"over": 7, "target": 16, "resolved": False}
            state["current_bowler"] = cipl_match.eligible_bowlers(state)[0]
            state["bowling_approach"] = state["batting_approach"] = "balanced"
            cipl_match.simulate_over(state)
        if innings == 1:
            cipl_match.end_first_innings(state)
    return state


def payload_for(state):
    return cp.cipl_summary_payload(state, cipl_match.compute_result(state))


def size(png):
    return Image.open(io.BytesIO(png)).size


@pytest.fixture(scope="module")
def ispl():
    return finished()


def test_each_innings_keeps_its_own_street_calls_and_colour(ispl):
    first, second = payload_for(ispl)["street"]
    assert (first["emoji"], second["emoji"]) == ("🔵", "🟡")
    assert first["tape"] == second["tape"] == [3]
    for row, f50 in ((first, ispl["inn1_fifty50"]), (second, ispl["fifty50"])):
        assert row["fifty50"] == {"over": 7, "met": f50["met"], "runs": f50["over_runs"],
                                  "swing": f50["adjustment"]}


def test_a_stored_match_redraws_as_the_street_card(ispl):
    stored = json.loads(json.dumps(payload_for(ispl), default=str))
    png = scorecard_delivery.render_card(scorecard_delivery.CARD_SUMMARY, stored)
    assert size(png) == (poster.WIDTH, poster.HEIGHT)


def test_other_formats_and_older_ispl_rows_keep_the_broadcast_card(ispl):
    ordinary = payload_for(finished(ispl=False))
    assert "street" not in ordinary
    older = {k: v for k, v in payload_for(ispl).items() if k != "street"}
    for payload in (ordinary, older):
        png = scorecard_delivery.render_card(scorecard_delivery.CARD_SUMMARY, payload)
        assert size(png)[0] == match_summary_card.CANVAS_W


def test_a_drawing_error_falls_back_to_the_broadcast_card(ispl, monkeypatch):
    def broken(data):
        raise RuntimeError("no font")
    monkeypatch.setattr(poster, "generate", broken)
    png = scorecard_delivery.render_card(scorecard_delivery.CARD_SUMMARY, payload_for(ispl))
    assert size(png)[0] == match_summary_card.CANVAS_W


def _png(box, colour):
    out = io.BytesIO()
    Image.new("RGBA", box, colour).save(out, "PNG")
    return out.getvalue()


@pytest.mark.parametrize("change", [
    {"winner_name": "Match Tied", "win_margin_text": "Match Tied"},
    {"potm_name": None, "potm_stats": None, "potm_team": None},
    {"top_per_team": {}, "stadium": None, "match_no": None},
    {"inn1_team": "Venkatanarasimharajuvaripeta Royal Strikers", "inn2_team": "ಬೆಂಗಳೂರು"},
    {"inn1_logo_png": b"not a picture", "potm_photo_png": b"nor this"},
    {"inn1_logo_png": _png((60, 40), "red"), "inn2_logo_png": _png((900, 900), "red"),
     "potm_card_png": _png((400, 560), "navy")},
    {"street": [{"nines": 0, "tape": []}]},
])
def test_awkward_matches_still_draw(ispl, change):
    data = {**payload_for(ispl), **change}
    assert size(poster.generate(data)) == (poster.WIDTH, poster.HEIGHT)


def test_sides_that_share_a_colour_are_told_apart():
    street = [{"emoji": "🔵"}, {"emoji": "🔵"}]
    first, second = poster._colours({"street": street})
    assert first != second


def test_sim_ispl_uses_the_street_card_and_sim_t10_does_not():
    from services import sim_match
    from services.match_formats import FORMATS
    from tests.test_ispl_sim import _sim
    assert size(sim_match.render_match_summary_image(_sim(3))) == (poster.WIDTH, poster.HEIGHT)
    png = sim_match.render_match_summary_image(_sim(3, FORMATS["T10"]))
    assert size(png)[0] == match_summary_card.CANVAS_W
