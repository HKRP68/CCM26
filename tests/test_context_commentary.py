from copy import deepcopy
import random

from engine.context_commentary import build_feed


def event(seq, runs=0, *, innings=2, legal=True, wicket=False, wicket_number=1,
          rid="a", drop=False, dropped_on=None, **extra):
    return dict(seq=seq, innings=innings, legal=legal, wicket=wicket, wicket_number=wicket_number,
                bowler_wicket=wicket, team_runs=runs, bat_runs=runs if legal else 0,
                rid=rid, bid="b", batter="Kohli", bowler="Bumrah",
                pair=[{"rid": rid}, {"rid": "partner"}],
                dropped_catch=drop, dropped_on=dropped_on, **extra)


def detail(rows):
    return dict(version=1, innings_starts={"2": dict(complete=True, legal=0, runs=0)}, deliveries=rows)


def feed(rows, **kwargs):
    args = dict(innings=2, runs=sum(e["team_runs"] for e in rows),
                wickets=sum(e["wicket"] for e in rows),
                legal_balls=sum(e["legal"] for e in rows))
    args.update(kwargs)
    return build_feed(detail(rows), **args)


def test_same_six_different_context_and_no_future_target():
    rows = [event(i, 0) for i in range(1, 6)] + [event(6, 6)]
    lines = feed(rows, target=18, quota=17)
    assert lines[-1].topic == "chase"
    assert "12 needed from 11 legal balls" in lines[-1].text
    assert all("needed" not in line.text for line in lines[:-1])
    assert feed(rows)[-1].topic == "routine"
    assert feed(rows, target=6, quota=6)[-1].topic == "target_reached"


def test_drop_memory_threshold_and_no_rng_or_mutation():
    rows = [event(i, 6) for i in range(1, 8)]
    rows += [event(8, 2, drop=True, dropped_on=42), event(9, 6)]
    old = deepcopy(rows)
    state = random.getstate()
    lines = feed(rows)
    assert lines[-1].topic == "milestone"
    assert "8 runs added since the recorded drop on 42" in lines[-1].text
    assert random.getstate() == state and rows == old
    assert feed(rows) == lines


def test_illegal_delivery_and_non_striker_wicket():
    rows = [event(1, 1, legal=False), event(2, wicket=True, dismissed_batter="Root")]
    lines = feed(rows)
    assert lines[0].legal_balls == 0
    assert "no legal ball used" in lines[0].text
    assert "Root is out" in lines[1].text


def test_fail_closed_missing_duplicate_and_corrected_stream():
    rows = [event(1, 4), event(2, 6)]
    assert not feed(rows, runs=11)
    assert not feed([rows[0], rows[0]])
    partial = detail(rows)
    partial["innings_starts"]["2"]["complete"] = False
    assert not build_feed(partial, innings=2, runs=10, wickets=0, legal_balls=2)
    assert not feed([dict(rows[0], bowler_wicket=True)])
    assert feed(rows, limit=1)[0].seq == 2


def test_equal_names_do_not_share_player_history():
    rows = [event(i, 6) for i in range(1, 9)] + [event(9, 6, rid="other")]
    assert feed(rows)[-1].topic != "milestone"


def test_dot_streak_and_wicket_response():
    rows = [event(1), event(2), event(3), event(4, wicket=True),
            event(5, 4, wicket_number=2, rid="new")]
    lines = feed(rows)
    assert lines[2].topic == "dot_pressure"
    assert lines[-1].topic == "response"
