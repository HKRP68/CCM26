from handlers import season_history as HC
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


def test_html_fallback_never_splits_a_blockquote():
    names = [f"Player Name Number {i:03d} With A Fairly Long Label" for i in range(200)]
    body = "\n\n".join(HC._quote_sections("S1 · Recorded players", names))
    parts = R.html_parts(body)
    assert len(parts) >= 2
    for part in parts:
        assert _balanced(part)
