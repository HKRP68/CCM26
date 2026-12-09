"""Regression checks for the recovery safety gates."""
from types import SimpleNamespace
from unittest.mock import patch
import pytest

from handlers import tournament_recovery as recovery


def test_recovery_refuses_nonterminal_checkpoint():
    with patch("handlers.cipl_play.is_cipl_state", return_value=True), patch(
            "handlers.cipl_play._innings_quota_used", return_value=False):
        with pytest.raises(recovery.RecoveryError, match="not a finished chase"):
            recovery.validate_terminal(7, {"match_id": 7, "tournament_id": 4, "innings": 2})


def test_recovery_refuses_tie_without_super_over():
    with patch("handlers.cipl_play.is_cipl_state", return_value=True), patch(
            "handlers.cipl_play._innings_quota_used", return_value=True), patch(
            "services.cipl_match.compute_result", return_value={"tie": True}):
        with pytest.raises(recovery.RecoveryError, match="Super Over"):
            recovery.validate_terminal(7, {"match_id": 7, "tournament_id": 4, "innings": 2})


def test_recovery_never_uses_another_matches_fixture():
    session = SimpleNamespace(get=lambda *args, **kwargs: SimpleNamespace(
        match_id=8, tournament_id=4, status="live", is_simulated=False))
    with pytest.raises(recovery.RecoveryError, match="no longer bound"):
        recovery._fixture(session, 7, {"reserved_fixture_id": 9, "tournament_id": 4},
                          allow_completed=True)


def test_recovery_requires_exact_fixture():
    with pytest.raises(recovery.RecoveryError, match="exact reserved fixture"):
        recovery._fixture(None, 7, {"tournament_id": 4}, allow_completed=True)


def test_recovery_refuses_conflicting_official_result():
    state = {"bat_team_id": 1, "bowl_team_id": 2, "inn1_runs": 100,
             "inn1_wickets": 8, "total_runs": 101, "total_wickets": 4}
    match = SimpleNamespace(end_reason="completed", winner_id=2, loser_id=1,
                            margin_type="wickets", margin_value=6)
    with pytest.raises(recovery.RecoveryError, match="conflicts"):
        recovery._check_recorded_result(match, state, {"margin_type": "wickets", "margin": 6})


def test_stopped_statuses_are_recognized():
    assert set(recovery.STOPPED_STATUSES) == {"paused", "abandoned", "cancelled"}


def test_checkpoint_falls_back_to_saved_terminal_state():
    import json
    from unittest.mock import MagicMock
    from models import MatchState, SavedMatch
    state = {"match_id": 7, "tournament_id": 4, "innings": 2}
    session = MagicMock()
    saved = SimpleNamespace(state_json=json.dumps(state), reason="auto_ended", status="saved")
    session.query.side_effect = lambda model: SimpleNamespace(filter_by=lambda **kw:
        SimpleNamespace(first=lambda: saved if model is SavedMatch else None))
    def validate(mid, value):
        if not value:
            raise recovery.RecoveryError("missing")
        return {"tie": False}
    with patch.object(recovery, "validate_terminal", side_effect=validate):
        actual, source, _ = recovery._checkpoint(session, 7)
    assert actual["match_id"] == 7
    assert source == "saved match"
