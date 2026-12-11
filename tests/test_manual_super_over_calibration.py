import asyncio
from tools.calibrate_manual_super_overs import run, half_settling, summary

def test_manual_callback_calibration_small_smoke():
    report=asyncio.run(run(2,42,pitches=("Bouncy",),ratings=((95,94),),
                           styles=("Fast","Off Spinner"),plans=("rotation",)))
    assert len(report["results"])==16
    for cell in report["results"]:
        assert cell["setting"]["n"]==2 and cell["chasing"]["n"]==2
        assert sum(cell["result_counts"].values())==2

def test_candidate_changes_only_settling_delta():
    def original(p,b,r):
        if b is not None:
            p["dot"]*=1.25
            p["4"]*=0.8
        if r is not None and r>=30:
            p["4"]*=1.08
    for scale,expected in [(1.0,12.5),(0.5,11.25)]:
        probs={"dot":10,"4":10,"W":5,"wide":1}
        half_settling(original,scale)(probs,0,0)
        assert probs["dot"]==expected
        assert probs["W"]==5 and probs["wide"]==1


def test_boundary_summary_counts_legal_not_no_ball_boundaries():
    rows=[dict(runs=14,wickets=0,legal=3,capped=False,chase_won=True,log=[
        dict(symbol="4",legal=True,wicket=False,extra=None),
        dict(symbol="6",legal=True,wicket=False,extra=None),
        dict(symbol="0",legal=True,wicket=False,extra=None),
        dict(symbol="4",legal=False,wicket=False,extra="No Ball")])]
    out=summary(rows)
    assert out["legal_boundary_count"]==2
    assert out["legal_four_count"]==out["legal_six_count"]==1
    assert abs(out["legal_boundary_rate_pct"]-200/3)<1e-8


def test_form_calibration_profiles():
    from tools.calibrate_manual_super_overs import test_form
    assert test_form("neutral")["1"]["bat"]=={}
    assert test_form("hot-bat")["1"]["bat"]["r:1"]["score"]>90
    assert test_form("hot-bowl")["2"]["bowl"]["r:9"]["score"]>90
    assert test_form("cold-bat")["1"]["bat"]["r:1"]["score"]<60
    assert test_form("cold-bowl")["2"]["bowl"]["r:9"]["score"]<60
