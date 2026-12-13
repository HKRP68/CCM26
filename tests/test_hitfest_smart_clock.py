from services import hitfest_engine as E


def test_timer_bounds():
    assert E.shot_seconds({}) == 40
    assert E.shot_seconds({"shot_seconds": 20}) == 20
    assert E.shot_seconds({"shot_seconds": 100}) == 60
    assert E.shot_seconds({"shot_seconds": "bad"}) == 40


def test_attempts_include_extras_and_manual_does_not_reset():
    p = E.participant(1, 1, "A")
    p["deliveries"] = [{"source": "timeout", "legal": False}] * 5 + [{"source": "manual", "legal": True}]
    assert E.autoplay_left(p) == 0


def test_forfeit_skips_remaining_rounds_preserves_score():
    a, b = [E.participant(i, i, str(i)) for i in (1, 2)]
    a.update(forfeited=True, runs=20, balls=3, manual=3)
    s = dict(players=[a,b], index=0, round=0, overs=2, over=[], double=False, innings=None)
    assert E.finish_turn(s) and E.active(s) is b
    assert E.finish_turn(s) and E.active(s) is b and s["round"] == 1
    assert not E.finish_turn(s)
    assert a["runs"] == 20 and a["balls"] == 3
    assert not E.manual_ok(a)
    assert E.standings(s)[0][1] is b
    assert E.standings(s)[-1][0] >= 4
