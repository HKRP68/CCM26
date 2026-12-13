"""HitFest 2.0 — manager statistics extraction (Topic 25), pure/DB-free.

Builds synthetic COMPLETED battle snapshots and asserts ``hitfest_stats.extract``
honours every accuracy rule in the spec. The indexed query layer
(materialise/leaderboard/career) is exercised in the DB-backed lifecycle suite.
"""
from services import hitfest_engine as E
from services import hitfest_stats as ST


def _mgr(user, tg, name):
    p = E.participant(tg, user, name)
    return p


def _round(rnd, bat, extras=0, wkts=0):
    """bat = list of (runs, balls, fours, sixes, out)."""
    runs = sum(b[0] for b in bat) + extras
    return dict(round=rnd, runs=runs, wkts=wkts, extras=extras,
                bat=[dict(name=f"P{i}", version="Base", runs=r, balls=b,
                          fours=f, sixes=s, out=o, how=("out" if o else None))
                     for i, (r, b, f, s, o) in enumerate(bat)])


def _battle(bid, chat, players, **state):
    st = dict(players=players, v=4, mode="classic", format="super_over",
              ranked=True, engine="v4", completed_at=1_700_000_000)
    st.update(state)
    return dict(id=bid, chat=chat, status="completed", state=st)


def test_extract_only_completed_battles():
    p = _mgr(10, 1, "A")
    b = _battle(1, -100, [p])
    b["status"] = "cancelled"
    assert ST.extract(b) == []
    b["status"] = "active"
    assert ST.extract(b) == []


def test_wides_not_balls_faced_and_extras_separated_from_raw():
    # One round: batter scored 20 off 6 legal balls; 3 wides added 3 team extras.
    p = _mgr(10, 1, "A")
    p["rounds"] = [_round(0, [(20, 6, 1, 2, False)], extras=3)]
    p["runs"], p["balls"], p["fours"], p["sixes"] = 23, 6, 1, 2
    b = _battle(1, -100, [p])
    row = ST.extract(b)[0]
    assert row["raw_runs"] == 20                    # off-bat only
    assert row["extras_team"] == 3                  # team extras separated
    assert row["balls_faced"] == 6                  # wides NOT counted
    assert row["credited_runs"] == 23               # no Street bonus here


def test_street_multiplier_separated_from_raw_runs():
    p = _mgr(10, 1, "A")
    p["rounds"] = [_round(0, [(18, 6, 0, 2, False)])]
    p["runs"], p["sixes"], p["bonus"] = 18, 2, 12   # Street Double Trouble bonus
    b = _battle(1, -100, [p], mode="street")
    row = ST.extract(b)[0]
    assert row["raw_runs"] == 18
    assert row["street_bonus"] == 12
    assert row["credited_runs"] == 30               # raw + bonus (E.total)


def test_36_run_over_distinct_from_six_sixes():
    # Manager A: a 36-run over made of SIX sixes. Manager B: 36 runs, not 6 sixes.
    a = _mgr(10, 1, "A")
    a["rounds"] = [_round(0, [(36, 6, 0, 6, False)])]
    a["runs"], a["sixes"], a["best_over"] = 36, 6, 36
    b = _mgr(20, 2, "B")
    b["rounds"] = [_round(0, [(36, 6, 3, 4, False)])]   # 3 fours + 4 sixes = 36 runs, 4 sixes
    b["runs"], b["fours"], b["sixes"], b["best_over"] = 36, 3, 4, 36
    battle = _battle(1, -100, [a, b])
    rows = {r["manager_id"]: r for r in ST.extract(battle)}
    assert rows[10]["over36"] == 1 and rows[10]["six_sixes_overs"] == 1
    assert rows[20]["over36"] == 1 and rows[20]["six_sixes_overs"] == 0


def test_outright_win_distinct_from_shared_top():
    # Outright: A 30 beats B 10.
    a, b = _mgr(10, 1, "A"), _mgr(20, 2, "B")
    a["runs"], b["runs"] = 30, 10
    a["rounds"] = [_round(0, [(30, 6, 0, 5, False)])]
    b["rounds"] = [_round(0, [(10, 6, 1, 1, False)])]
    rows = {r["manager_id"]: r for r in ST.extract(_battle(1, -100, [a, b]))}
    assert rows[10]["outright_win"] == 1 and rows[10]["shared_top"] == 0
    assert rows[10]["victory_margin"] == 20 and rows[10]["podium"] == 1
    assert rows[20]["outright_win"] == 0 and rows[20]["rank"] == 2
    # Shared top: both on 20, same wickets/sixes → shared rank 1, no outright win.
    c, d = _mgr(30, 3, "C"), _mgr(40, 4, "D")
    for m in (c, d):
        m["runs"], m["sixes"] = 20, 2
        m["rounds"] = [_round(0, [(20, 6, 0, 2, False)])]
    rows2 = {r["manager_id"]: r for r in ST.extract(_battle(2, -100, [c, d]))}
    assert rows2[30]["shared_top"] == 1 and rows2[30]["outright_win"] == 0
    assert rows2[40]["shared_top"] == 1 and rows2[40]["victory_margin"] == 0


def test_zero_dismissal_handled_and_dots_counted():
    p = _mgr(10, 1, "A")
    p["rounds"] = [_round(0, [(12, 6, 0, 2, False)], wkts=0)]
    p["runs"], p["sixes"], p["wickets"] = 12, 2, 0
    p["deliveries"] = [
        dict(round=0, legal=True, outcome="6", runs=6, seq=1),
        dict(round=0, legal=True, outcome="0", runs=0, seq=2),   # dot
        dict(round=0, legal=True, outcome="0", runs=0, seq=3),   # dot
        dict(round=0, legal=True, outcome="6", runs=6, seq=4),
        dict(round=0, legal=False, outcome="wide", runs=1, seq=5),  # not a dot, not a ball
        dict(round=0, legal=True, outcome="0", runs=0, seq=6),   # dot
    ]
    row = ST.extract(_battle(1, -100, [p]))[0]
    assert row["dismissals"] == 0
    assert row["dots"] == 3                          # wide excluded, no wicket counted


def test_streaks_and_free_hit_from_delivery_log():
    p = _mgr(10, 1, "A")
    p["rounds"] = [_round(0, [(26, 6, 1, 4, False)])]
    p["runs"], p["fours"], p["sixes"] = 26, 1, 4
    p["deliveries"] = [
        dict(round=0, legal=True, outcome="6", runs=6, seq=1),
        dict(round=0, legal=True, outcome="6", runs=6, seq=2),
        dict(round=0, legal=True, outcome="4", runs=4, seq=3),   # boundary streak = 3 here
        dict(round=0, legal=True, outcome="0", runs=0, seq=4),   # breaks streaks
        dict(round=0, legal=False, outcome="noball", runs=1, seq=5),  # → next legal is a free hit
        dict(round=0, legal=True, outcome="6", runs=6, seq=6),   # free-hit six
    ]
    row = ST.extract(_battle(1, -100, [p]))[0]
    assert row["longest_six_streak"] == 2
    assert row["longest_boundary_streak"] == 3
    assert row["free_hit_balls"] == 1 and row["free_hit_runs"] == 6
    assert row["final_ball_runs"] == 6               # last legal ball of the round


def test_cxp_and_manual_flag_from_state():
    p = _mgr(10, 1, "A")
    p["rounds"] = [_round(0, [(20, 6, 0, 2, False)])]
    p["runs"], p["sixes"], p["balls"], p["manual"] = 20, 2, 6, 6
    b = _battle(1, -100, [p], rewards={"10": 100})   # rewards keyed by str(User.id)
    row = ST.extract(b)[0]
    assert row["cxp"] == 100
    assert row["manual_ok"] == 1
    assert row["ranked"] == 1 and row["mode"] == "classic" and row["format"] == "super_over"


def test_metric_registry_covers_primary_and_more():
    for m in ST.PRIMARY_METRICS + ST.MORE_METRICS:
        assert m in ST.METRICS
        assert ST.metric_label(m)


def test_tactical_splits_exclude_extras_and_keep_no_ball_bat_runs():
    p = _mgr(10, 1, "A")
    p["deliveries"] = [
        dict(legal=True, shot="Drive", source="manual", outcome="lb", runs=4, bat_runs=0),
        dict(legal=True, shot="Drive", source="manual", outcome="lb", runs=2),
        dict(legal=False, shot="Drive", source="auto", outcome="noball", runs=7, bat_runs=6),
        dict(legal=True, shot="Drive", source="manual", outcome="4", runs=4),
    ]
    state = dict(players=[p], schedule=[dict(name="Bowler", style="Medium Pacer")])
    splits = ST.tactical_splits([state], 10)
    for row in (splits["shots"]["Drive"], splits["pace"], splits["by_bowler"]["Bowler"]):
        assert (row["runs"], row["balls"], row["boundaries"]) == (10, 3, 2)
    assert splits["manual"]["runs"] == 4
    assert splits["auto"]["runs"] == 6 and splits["auto"]["balls"] == 0


def test_decisive_boundary_recalculates_street_double_trouble():
    winner, rival = _mgr(10, 1, "A"), _mgr(20, 2, "B")
    winner.update(runs=12, bonus=12, sixes=1)
    summary = _round(0, [(12, 6, 0, 1, False)])
    summary["adjustment"] = 12
    winner["rounds"] = [summary]
    winner["deliveries"] = [dict(legal=True, seq=i, outcome=str(r), runs=r, round=0)
                            for i, r in enumerate([2, 1, 1, 1, 1, 6], 7)]
    rival.update(runs=10, deliveries=[dict(legal=True, seq=6, runs=1, outcome="1")])
    battle = _battle(1, -100, [winner, rival], mode="street", ranked=False)
    # The last six changes the credited score from 3 to 24.
    assert ST.extract(battle)[0]["final_ball_win"] == 1
