from tools.audit_tournament_super_overs import card_rows, merge_evidence, complete_rows, summarize

def card(a,b):
    return {"innings":[dict(super_over=True,round=1,bat_team="A",runs=a[0],wickets=a[1],overs=a[2]),
                       dict(super_over=True,round=1,bat_team="B",runs=b[0],wickets=b[1],overs=b[2])]}

def test_low_wicketless_separate_from_collapse_and_short_chase():
    a=complete_rows(card_rows(card((5,0,"1.0"),(6,0,"0.2"))))
    b=complete_rows(card_rows(card((4,2,"0.3"),(3,2,"0.4"))))
    s=summarize(a+b,6)
    assert s["setting"]["low_zero_wickets_full_six"]==1
    assert s["setting"]["low_two_wicket_collapses"]==1
    assert s["chasing"]["low_zero_wickets_successful_chases"]==1
    assert s["chasing"]["low_two_wicket_collapses"]==1
    assert s["chasing"]["short_successful_chases"]==1
    assert s["setting"]["average"]==4.5

def test_recorder_dedupe_and_conflicting_evidence():
    a=card((5,0,"1.0"),(6,0,"0.2"))
    rows,conflicts=merge_evidence([("scorecard",a),("recorder",a)])
    assert len(rows)==2 and not conflicts
    b=card((4,0,"1.0"),(6,0,"0.2"))
    rows,conflicts=merge_evidence([("scorecard",a),("recorder",b)])
    assert len(rows)==1 and conflicts==[(1,1)]
