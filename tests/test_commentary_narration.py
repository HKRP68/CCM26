from services import commentary_narration as N, commentary_ai as A
from services.commentary_context import rivalry, player_history, tournament_story


def test_narration_rejects_claims_and_allows_order():
    plan = dict(opening="Dekhiye!", bridge="Isse pehle:", order="history_first")
    assert N.valid(plan, 0, "hinglish")
    assert not N.valid(plan, None, "hinglish")
    assert not N.valid(dict(plan, opening="Kohli scored 200"), 0, "hinglish")
    assert N.render("Verified current.", "Verified earlier.", plan) == "Dekhiye! Isse pehle: Verified earlier. Verified current."
    facts = [{"topic": "drop"}, {"topic": "chase", "narration_style": "hinglish"}]
    assert A.validate(facts, {"angle": 0, "earlier": 0, "narration": plan})
    assert not A.validate(facts, {"angle": 0, "earlier": 0})


def test_historical_scope_and_ambiguity():
    match = dict(id=9, batting_team="A", bowling_team="B")
    base = dict(status="completed", team1="A", team2="B", winner="A", result_type="win")
    result = rivalry([dict(base, match_id=8), dict(base, match_id=9), dict(base, simulated=True)], match)
    assert result["wins"] == {"A": 1, "B": 0}
    assert player_history([dict(name="X", ambiguous_identity=True)], "X") is None
    assert player_history([dict(name="X", ambiguous_identity=False, runs=42)], "X")["runs"] == 42


def test_tournament_conditional_context():
    tour = dict(rows=[dict(id=1, short_name="A")], point_preview={1: ({1: 20}, 3, 5)})
    assert "20 points" in tournament_story(tour)[0]
    assert not tournament_story(dict(tour, recorded=True))
