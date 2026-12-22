from copy import deepcopy

from services.competition_player_intelligence import add_observation, profiles


def row(fmt, **line):
    result = {"format": fmt}
    add_observation(result, line)
    return result


def test_performance_is_read_only_and_excludes_subject_from_reference():
    rows = [
        row("ODI", bat_runs=90, bat_balls=60, bowl_runs=30, bowl_balls=60, bowl_wickets=4),
        row("ODI", bat_runs=120, bat_balls=120, bowl_runs=120, bowl_balls=120, bowl_wickets=2),
        row("T20", bat_runs=600, bat_balls=120, bowl_runs=600, bowl_balls=120, bowl_wickets=0),
    ]
    original = deepcopy(rows)
    p = profiles(rows)[0]
    assert p["batting"]["value"] == 25
    assert p["bowling_economy"]["value"] == 25
    assert p["bowling_wickets"]["value"] == 2.5
    assert p["batting"]["peer_balls"] == 120
    assert profiles(rows)[2]["batting"]["value"] is None
    assert rows == original


def test_missing_pairs_and_small_samples_are_unavailable():
    subject = row("ODI", bat_runs=200, bowl_balls=80)
    add_observation(subject, {"bat_runs": 20, "bat_balls": 10, "bowl_runs": 0, "bowl_balls": 0})
    add_observation(subject, {"bat_runs": True, "bat_balls": 100})
    peer = row("ODI", bat_runs=100, bat_balls=120)
    p = profiles([subject, peer])[0]
    assert p["batting"]["balls"] == 10
    assert p["batting"]["value"] is None
    assert p["bowling_economy"]["balls"] == 0
    assert p["bowling_wickets"]["value"] is None


def test_equal_rates_are_neutral_and_format_unknown_is_unavailable():
    a = row("ODI", bat_runs=60, bat_balls=60)
    b = row("ODI", bat_runs=120, bat_balls=120)
    assert profiles([a, b])[0]["batting"]["value"] == 0
    unknown = row("Unknown", bat_runs=120, bat_balls=120)
    assert profiles([unknown, unknown])[0]["batting"]["value"] is None
