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
