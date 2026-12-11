from types import SimpleNamespace
from unittest.mock import patch

from services import league_history as H


def test_season_metrics_use_reconciled_main_innings_and_exclude_super_over_chase():
    season = SimpleNamespace(season_no=5)
    def event(inn, team, runs, drop=False):
        return dict(innings=inn, team=team, team_runs=runs, bat_runs=runs,
                    legal=True, faced=1, wicket=False, dropped_catch=drop)
    events = [event(1,"A",4),event(2,"B",4,True)]
    lines=[dict(record_detail=dict(innings_starts={"1":{"complete":True},"2":{"complete":True}}))]
    game=dict(runs1=4,runs2=4,winner="B",analytics=dict(deliveries=events),lines=lines)
    snapshot=dict(teams=[{"name":"A"},{"name":"B"}],matches=[dict(super_over=True,simulated=False)])
    with patch.object(H,"snapshot",return_value=snapshot),patch.object(H.LR,"evidence",return_value=[game]):
        stats=H.season_metrics(None,season)
    assert stats["super_overs"]==1
    assert stats["innings"]==2
    assert stats["avg"]==4
    assert stats["drops"]==1
    assert stats["complete_matches"]==1
    assert stats["chase_known"]==0
    game["runs1"]=99  # historical delivery evidence no longer reconciles
    with patch.object(H,"snapshot",return_value=snapshot),patch.object(H.LR,"evidence",return_value=[game]):
        stats=H.season_metrics(None,season)
    assert stats["innings"]==1
    assert stats["complete_matches"]==0
    assert stats["match_wickets"] is None


def test_missing_franchise_results_are_not_zero_match_evidence():
    season=SimpleNamespace(season_no=1)
    manifest=[dict(season=season,snapshot=None,teams=[dict(name="A")])]
    with patch.object(H.LS,"honours",return_value={"champion":{"team":"A"}}), \
         patch.object(H.LS,"season_rows",return_value=[]), \
         patch.object(H.LR,"standings_view",return_value=[]):
        result=H.franchise_history(None,manifest,"A")
    assert result["titles"]==1
    assert result["results_covered"]==0
    assert result["history"][0]["wins"] is None
    assert result["win_rate"] is None
