from services.result_card_text import result_parts

def test_full_and_bare_margin_render_identically():
    for margin in ("won by 2 wickets", "by 2 wickets", "WON WON BY 2 WICKETS",
                   "HYDERABAD WON BY 2 WICKETS"):
        assert result_parts("Hyderabad", margin) == ("HYDERABAD WON BY", "2 WICKETS")

def test_super_over_countback_and_ties():
    assert result_parts("Vindhya", "won on sixes hit (scores level)") == (
        "VINDHYA WON", "ON SIXES HIT (SCORES LEVEL)")
    assert result_parts("Match Tied", "Match Tied") == ("MATCH TIED", "")
    assert result_parts("A", "the Super Over") == ("A WON", "THE SUPER OVER")

def test_explicit_test_headline():
    assert result_parts("", "", headline="Match drawn") == ("MATCH DRAWN", "")
