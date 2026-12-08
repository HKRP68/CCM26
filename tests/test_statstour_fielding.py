"""Regression coverage for fielding chances and legacy coverage."""
from services import statstour_fielding as F


def test_fielding_chances_and_lives(monkeypatch):
    from services import record_telemetry
    monkeypatch.setattr(record_telemetry, "analyse", lambda *a, **k: {})
    events = [
        dict(innings=1, phase="powerplay", team="A", opponent="B", batter="Kohli",
             rid="1", bowler="Bumrah", bid="2", wicket=False, dropped_catch=True,
             drop_fielder="Jadeja", drop_fielder_rid=3),
        dict(innings=1, phase="powerplay", team="A", opponent="B", batter="Kohli",
             rid="1", bowler="Bumrah", bid="2", wicket=True, how="caught",
             fielder="Jadeja", fielder_rid=3, dropped_catch=False),
    ]
    lines = [dict(name="Kohli", team_name="A", roster_id=1,
                  record_detail=dict(version=1, innings_starts={"1": {"complete": True}},
                                     deliveries=events)),
             dict(name="Bumrah", team_name="B", roster_id=2),
             dict(name="Jadeja", team_name="B", roster_id=3)]
    result = {row["name"]: F.summarize([row]) for row in F.project(lines)}
    assert result["Kohli"]["totals"]["lives"] == 1
    assert result["Bumrah"]["totals"]["bowling_drops"] == 1
    assert result["Jadeja"]["totals"]["catches"] == 1
    assert result["Jadeja"]["totals"]["drops"] == 1
    assert result["Jadeja"]["rate"] == 50
    # A legacy delivery without a drop flag does not establish zero drops.
    del events[0]["dropped_catch"]
    old = F.summarize(F.project(lines, name="jadeja"))
    assert old["totals"]["catches"] == 1
    assert old["coverage"]["drops"] == 0
    assert old["rate"] is None
    # A drop with no recorded fielder still establishes batter/bowler evidence.
    events[0]["dropped_catch"] = True
    events[0]["drop_fielder"] = None
    unknown = {row["name"]: F.summarize([row]) for row in F.project(lines)}
    assert unknown["Jadeja"]["coverage"]["drops"] == 0
    assert unknown["Bumrah"]["totals"]["bowling_drops"] == 1
    assert unknown["Kohli"]["totals"]["lives"] == 1



def test_six_fielding_leaderboards_and_minimum_chances():
    def row(name, pid, *, caught=0, drops=0, lives=0, unlucky=0, complete=True, costs=()):
        return dict(name=name, player_id=pid, team="Team", groups={"death": dict(
            catches=caught, drops=drops, lives=lives, bowling_drops=unlucky,
            field_observed=True, bat_observed=True, bowl_observed=True,
            catch_complete=True, drop_complete=complete, life_complete=complete,
            bowling_complete=complete, costly_drops=list(costs))})
    rows = [row("Safe", 1, caught=12, drops=1), row("Butter", 2, caught=5, drops=6,
                 costs=[dict(batter="Kohli", on=10, final=90, runs_after=80)]),
            row("Lucky", 3, lives=5), row("Unlucky", 4, unlucky=7),
            row("Perfect small sample", 5, caught=2),
            row("Historical", 6, caught=20, drops=0, complete=False)]
    boards = F.rank_boards(rows)
    assert boards["hands"][0]["name"] == "Historical"
    assert boards["butter"][0]["name"] == "Butter"
    assert boards["lucky"][0]["name"] == "Lucky"
    assert boards["unlucky"][0]["name"] == "Unlucky"
    assert boards["safe"][0]["name"] == "Safe"
    assert {r["name"] for r in boards["safe"]} == {"Safe", "Butter"}
    assert boards["costly"][0]["value"] == 80
    assert boards["costly"][0]["batter"] == "Kohli"
    assert all(not board for board in F.rank_boards(rows, ("powerplay",)).values())


def test_costliest_drop_reconciles_batter_final_score():
    events = [
        dict(innings=1, team="A", batter="Kohli", rid="1", bat_runs=4, faced=1),
        dict(innings=1, team="A", batter="Kohli", rid="1", bat_runs=2, faced=1,
             dropped_catch=True, drop_fielder="Jadeja", dropped_on=4),
        dict(innings=1, team="A", batter="Kohli", rid="1", bat_runs=6, faced=1),
    ]
    lines = [dict(name="Kohli", team_name="A", roster_id=1, bat_runs=12, bat_balls=3)]
    starts = {"1": {"complete": True}}
    costs = F._drop_costs(events, lines, starts)
    assert costs[id(events[1])]["runs_after"] == 8
    lines[0]["bat_runs"] = 13
    assert not F._drop_costs(events, lines, starts)
