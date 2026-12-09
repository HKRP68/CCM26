from services.tournament_match_delivery import KINDS, MAX_ATTEMPTS

def test_independent_core_delivery_kinds():
    assert len(set(KINDS)) == len(KINDS)
    assert {"result", "summary", "txt", "html", "archive_txt", "archive_html"} <= set(KINDS)
    assert MAX_ATTEMPTS > 1
