"""Regression: historical evidence must reflect the match, not a future roster."""
import json
from unittest.mock import patch

from services import cipl_match as CM, record_telemetry as T
from services.tournament_service import _collect_player_lines
from tests.test_cipl_approach import _make_state


def test_opening_positions_and_match_time_card_metadata():
    state = _make_state(20)
    first, second = state["batting_order"][:2]
    first.update(card_rating=95, rating=83, bat_hand="Left")
    state["striker_idx"], state["non_striker_idx"] = 1, 0
    bowler = CM.eligible_bowlers(state)[0]
    before = T.snapshot(state, second, bowler)
    assert before["batting_position"] == 2
    assert {p["rid"]: p["position"] for p in before["pair"]} == {
        first["roster_id"]: 1, second["roster_id"]: 2}
    state["striker_idx"], state["non_striker_idx"] = 0, 1
    assert T.snapshot(state, first, bowler)["batter_rating"] == 95
    lines = _collect_player_lines(state)
    row = next(p for p in lines if p["roster_id"] == first["roster_id"])
    assert row["batting_position"] == 1
    assert row["rating"] == 95 and row["bat_hand"] == "Left" and row["batted"]


def test_partial_resume_never_assigns_first_observed_batter_number_one():
    state = _make_state()
    state["total_runs"] = 54
    before = T.snapshot(state, state["batting_order"][0], CM.eligible_bowlers(state)[0])
    assert before["batting_position"] is None


def test_sledges_and_impact_are_preserved_as_explicit_evidence():
    state = _make_state()
    striker, bowler = state["batting_order"][0], CM.eligible_bowlers(state)[0]
    event = dict(trigger="dots", mode="fired", escalated=True, batter=striker["name"],
                 bowler=bowler["name"], fielder="Other", lines=["Simulated exchange"])
    with patch.object(CM.sledging, "pick_trigger", return_value="dots"), \
         patch.object(CM.sledging, "maybe_sledge", return_value=event):
        CM._after_ball_sledge(state, CM._new_over_drama(), {"runs": 0}, striker,
                              bowler, {}, {}, [], 0, 1, False)
    assert len(state["record_sledges"]) == 1
    assert state["record_sledges"][0]["batter_rid"] == striker["roster_id"]
    state["impact_players"] = {"usage": {"10": {
        "used": True, "in_roster_id": striker["roster_id"], "out_roster_id": 5,
        "used_at": "0 ov", "innings": 1}}}
    striker["impact_replacement"] = True
    lines = json.loads(json.dumps(_collect_player_lines(state)))
    context = lines[0]["match_evidence"]
    assert context["sledges"][0]["escalated"] is True
    assert context["impact_players"][0]["in_roster_id"] == striker["roster_id"]
    assert next(row for row in lines if row["roster_id"] == striker["roster_id"])["impact_player"]


def test_unrecorded_sledging_not_treated_as_zero():
    state = _make_state()
    state.pop("record_sledges")
    assert "sledges" not in _collect_player_lines(state)[0]["match_evidence"]
