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
    # An unreconciled first innings must not add to the successful-chase fraction.
    assert stats["chase_known"]==0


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


def test_table_placement_champion_is_a_title_but_not_a_final():
    season=SimpleNamespace(season_no=4)
    manifest=[dict(season=season,snapshot=None,teams=[dict(name="A")])]
    honours={"champion":{"team":"A","value":"top of the table"},
             "runner_up":{"team":"B","value":"second in the table"}}
    with patch.object(H.LS,"honours",return_value=honours), \
         patch.object(H.LS,"season_rows",return_value=[]), \
         patch.object(H.LR,"standings_view",return_value=[]):
        result=H.franchise_history(None,manifest,"A")
    assert result["titles"]==1
    assert result["finals"]==0
    assert result["history"][0]["final"] is False


def test_recorded_qualifier_counts_before_champion_is_known():
    season=SimpleNamespace(season_no=5)
    snap=dict(teams=[{"name":"A"},{"name":"B"}],
              matches=[dict(team1="A",team2="B",stage="qualifier1",result="win",
                            winner="A",when="2026-02-01",fixture_id=1)])
    manifest=[dict(season=season,snapshot=snap,teams=snap["teams"])]
    with patch.object(H.LS,"honours",return_value={}), \
         patch.object(H.LS,"season_rows",return_value=[]), \
         patch.object(H.LR,"standings_view",return_value=[]):
        result=H.franchise_history(None,manifest,"A")
    # A completed qualifier is positive playoff evidence even with no champion.
    assert result["qualified"]==1
    assert result["playoff_known"]==1
    assert result["history"][0]["playoff"] is True


def test_manual_honours_resave_preserves_table_placement_classification():
    LS = H.LS
    season = SimpleNamespace(honours_json=LS._dumps(
        {"champion": {"team": "A", "player": None, "value": "top of the table"}}))
    # A no-op admin re-save of the same champion must not strip the placement
    # provenance, which would make a league table-topper look like a final
    # winner via _final_honour.
    LS.set_manual_honours(season, champion="A")
    champ = LS.honours(season)["champion"]
    assert champ["value"] == "top of the table"
    assert H._final_honour(champ) is False
    # Naming a genuinely different champion is a real change: the stale
    # placement is cleared rather than carried onto the new team.
    LS.set_manual_honours(season, champion="C")
    assert LS.honours(season)["champion"] == {"team": "C", "player": None, "value": None}


def test_honour_only_franchise_is_listed_without_fabricated_results():
    season=SimpleNamespace(season_no=6)
    # Snapshot lists only A and B; C is champion by saved honour alone.
    snap=dict(teams=[{"name":"A"},{"name":"B"}],matches=[])
    manifest=[dict(season=season,snapshot=snap,
                   teams=[{"name":"A"},{"name":"B"},{"name":"C"}])]
    with patch.object(H.LS,"honours",return_value={"champion":{"team":"C","value":"won the final"}}), \
         patch.object(H.LS,"season_rows",return_value=[]), \
         patch.object(H.LR,"standings_view",return_value=[]):
        result=H.franchise_history(None,manifest,"C")
    assert result["name"]=="C"
    assert result["titles"]==1
    assert result["results_covered"]==0  # not in the fixture snapshot
    assert result["history"][0]["wins"] is None
