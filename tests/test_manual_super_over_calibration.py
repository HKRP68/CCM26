import asyncio
from tools.calibrate_manual_super_overs import run, half_settling, summary

def test_manual_callback_calibration_small_smoke():
    report=asyncio.run(run(2,42,pitches=("Bouncy",),ratings=((95,94),),
                           styles=("Fast","Off Spinner"),plans=("rotation",)))
    assert len(report["results"])==12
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
