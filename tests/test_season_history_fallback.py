from types import SimpleNamespace
from unittest.mock import patch

from handlers import season_history as HC
from handlers import tournament as T
from handlers import league_seasons as LSH
from services import rich_message as R


def _balanced(text):
    return text.count("<blockquote") == text.count("</blockquote>")


def test_quote_sections_are_bounded_and_self_contained():
    names = [f"Player Name Number {i:03d} With A Fairly Long Label" for i in range(200)]
    sections = HC._quote_sections("S1 · Recorded players", names)
    assert len(sections) >= 2  # a 200-name list cannot fit one message
    for section in sections:
        assert section.count("<blockquote") == 1
        assert section.count("</blockquote>") == 1
        assert len(section) <= HC._SECTION_BUDGET + 200


def test_detail_sections_bound_a_long_leaderboard_fallback():
    rows = [(f"Championship Franchise Number {i:03d} City", 5) for i in range(200)]
    blocks, lines = HC.detail_sections("Championship leaderboard", ("Franchise", "Titles"), rows)
    assert len(lines) >= 2  # 200 franchises cannot fit one message
    assert len(blocks) == len(lines)
    for line in lines:
        assert line.count("<blockquote") == 1
        assert line.count("</blockquote>") == 1
        assert len(line) <= HC._SECTION_BUDGET + 200
    body = "\n\n".join(lines)
    for i in range(200):  # every row is preserved across the sections
        assert f"Championship Franchise Number {i:03d} City" in body
    parts = R.html_parts(body)
    assert len(parts) >= 2
    for part in parts:
        assert _balanced(part)


def test_html_fallback_never_splits_a_blockquote():
    names = [f"Player Name Number {i:03d} With A Fairly Long Label" for i in range(200)]
    body = "\n\n".join(HC._quote_sections("S1 · Recorded players", names))
    parts = R.html_parts(body)
    assert len(parts) >= 2
    for part in parts:
        assert _balanced(part)


def test_player_card_fallback_never_splits_a_blockquote():
    series = SimpleNamespace(name="Comp", id=1)
    total = SimpleNamespace(seasons=10)
    breakdown = [(f"S{i}", SimpleNamespace(team_name=f"Team {i}")) for i in range(1, 11)]
    result = {"name": "Player", "total": total, "breakdown": breakdown}

    def fake_compact(_stats, _view):
        return [R.paragraph("x")], "line\n" * 5

    def fake_group(label, cards):
        # One bounded, self-contained blockquote section per season group.
        for i, _card in enumerate(cards, 1):
            body = "name " * 300  # ~1500 chars, under the per-message budget
            yield [R.paragraph("x")], f"<b>{label} {i}</b>\n<blockquote expandable>{body}</blockquote>"

    with patch.object(T, "_compact_stats", fake_compact), \
         patch.object(T, "_group_details", fake_group):
        _blocks, text = LSH.player_card(series, result)
    parts = R.html_parts(text)
    assert len(parts) >= 2  # 10 bounded sections exceed one message
    for part in parts:
        assert _balanced(part)


def test_season_card_fallback_never_splits_a_blockquote():
    from services import league_season_service as LS
    from services import league_records as LR
    from services import league_history as LH
    series = SimpleNamespace(name="Competition", id=1)
    season = SimpleNamespace(id=7, season_no=1)
    standings = [{"name": f"Franchise Number {i:02d} City Warriors", "played": 14,
                  "points": 28 - i, "nrr": 0.123} for i in range(32)]
    matches = [{"stage": "final",
                "team1": f"Franchise Number {i:02d} City Warriors",
                "team2": f"Franchise Number {i + 1:02d} City Warriors",
                "winner": f"Franchise Number {i:02d} City Warriors",
                "result": "win"} for i in range(31)]
    with patch.object(LS, "overview", return_value=[]), \
         patch.object(LS, "honours", return_value={}), \
         patch.object(LS, "season_title", return_value="Season 1"), \
         patch.object(LS, "mode_label", return_value="T20"), \
         patch.object(LS, "season_top", return_value={"batters": [], "bowlers": []}), \
         patch.object(LR, "standings_view", return_value=standings), \
         patch.object(LH, "snapshot", return_value={"teams": [], "matches": matches}):
        _blocks, text = LSH.season_card(None, series, season)
    parts = R.html_parts(text)
    assert len(parts) >= 2  # points table + 31 playoff results exceed one message
    for part in parts:
        assert _balanced(part)
