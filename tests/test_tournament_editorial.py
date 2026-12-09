from services import tournament_editorial as E

def example():
    payload={"title":"Recorded match","facts":["A won by 26 runs.","B scored 205."]}
    text="The result gives the batting and bowling performances a shared context. The recorded margin is a useful starting point for analysis, but the available evidence does not establish every tactical decision or the causal mechanism behind the result."
    value={"headline":"A recorded victory","sections":[{"key":k,"text":text+" "+suffix,"refs":[0,1]} for i,((k,_),suffix) in enumerate(zip(E.SECTIONS["review"],["The result stands.","The innings ended.","The batting side finished.","The bowling side completed play.","The teams can review it."]))]}
    return payload,value

def test_written_editorial_and_numeric_evidence():
    p,v=example()
    assert E.valid("review",p,v)
    assert E.parts("review",p,v)[0][0]=="How the match was won"
    v["sections"][0]["text"]+=" The margin was 99 runs."
    assert not E.valid("review",p,v)

def test_reject_duplicate_and_unreferenced_sections():
    p,v=example()
    v["sections"][1]["text"]=v["sections"][0]["text"]
    assert not E.valid("review",p,v)
    p,v=example()
    v["sections"][0]["refs"]=[99]
    assert not E.valid("review",p,v)


def test_numeric_print_forms():
    assert E.numeric_tokens("1,000 runs; 1.40 NRR")==E.numeric_tokens("1000 runs; 1.4 NRR")
