from types import SimpleNamespace
from datetime import datetime, timezone
from services import tournament_director_sources as S


def test_season_six_checkpoint_baseline():
    assert S.baseline("CMU LEAGUE SEASON 6", 85) == 85
    assert S.checkpoint(85, 85) is None
    assert S.checkpoint(89, 85) is None
    assert S.checkpoint(90, 85) == 90
    assert S.checkpoint(91, 85) == 90
    assert S.checkpoint(95, 85) == 95
    assert S.baseline("Other tournament", 36) == 35


def fixture(i, winner=1, **kw):
    d = dict(id=i, team1_id=1, team2_id=2, winner_team_id=winner,
             status="completed", completed_at=datetime(2026,12,2),
             result_type="win", is_simulated=False, scorecard_json="[]",
             result_text=None)
    d.update(kw)
    return SimpleNamespace(**d)


def test_power_rank_uses_recorded_form_not_predicted_ability():
    games = [fixture(i, 1 if i < 4 else 2) for i in range(1,6)]
    rows = S.power_facts(games,{1:"A",2:"B"},5)
    assert "#1 A: 3/5 wins" in rows[0]
    assert "#2 B: 2/5 wins" in rows[1]


def test_weekly_leaders_use_previous_closed_week():
    games = [fixture(1,scorecard_json='[{"name":"X","team_name":"A","bat_runs":50,"bowl_wickets":2}]'),
             fixture(2,completed_at=datetime(2026,12,8),scorecard_json='[{"name":"Y","team_name":"B","bat_runs":100}]')]
    key, facts = S.weekly_facts(games,datetime(2026,12,9,tzinfo=timezone.utc))
    assert key == "2026-11-30"
    assert any("X, A — 50 runs" in x for x in facts)
    assert all("Y, B" not in x for x in facts)


def test_discover_scope_only_selected_and_known_final():
    from services import tournament_director as D
    def tour(status, active=True, kind="challenge"):
        return SimpleNamespace(status=status, is_active=active, kind=kind)
    assert D.scope_status(tour("active")) == "active"
    assert D.scope_status(tour("paused", kind="letsplay")) == "paused"
    assert D.scope_status(tour("active", False)) == "disabled"
    assert D.scope_status(tour("scheduled")) == "disabled"
    assert D.scope_status(tour("completed")) == "disabled"
    assert D.scope_status(tour("completed", False), known=True) == "completed"
    assert D.scope_status(tour("cancelled"), known=True) == "disabled"
    assert D.scope_status(tour("active", kind="practice")) == "disabled"
