from services.tournament_player_incremental import merge_contribution
from services.tournament_service import _aggregate_player_stats

def test_contribution_fold_matches_full_rebuild():
    first = {"roster_id": 1, "player_id": 10, "user_id": 2, "name": "Old",
             "team_name": "A", "batted": True, "bat_runs": 50, "bat_balls": 30,
             "bat_out": True, "bowled": True, "bowl_wickets": 2, "bowl_runs": 22,
             "bowl_balls": 24, "hattricks": 0}
    later = dict(first, name="New", user_id=3, bat_runs=50, bat_out=False,
                 bowl_wickets=2, bowl_runs=20, hattricks=None)
    scorecards = [(11, [first]), (12, [later])]
    expected = _aggregate_player_stats(scorecards)[("r", 1)]
    a = _aggregate_player_stats(scorecards[:1])[("r", 1)]
    b = _aggregate_player_stats(scorecards[1:])[("r", 1)]
    actual = merge_contribution(merge_contribution(None, a), b)
    assert actual == expected
    assert actual["user_id"] == 2 and actual["name"] == "New"
    assert actual["highest_score_not_out"] and actual["best_bowl_runs"] == 20
