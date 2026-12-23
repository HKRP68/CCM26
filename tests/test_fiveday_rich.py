"""The Classic Test's cards: well formed at every moment of a match, the same in
ordinary text, and readable on a phone.

How they are sent, and what happens when Telegram refuses one, is in
``test_fiveday_play``.
"""

import copy
import html
import json
import os
import sys
from html.parser import HTMLParser

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_fiveday_match import give_innings, new, opened, spell  # noqa: E402

from services import fiveday_captain as C  # noqa: E402
from services import fiveday_match as T  # noqa: E402
from services import fiveday_rich as X  # noqa: E402
from services import fiveday_rules as D  # noqa: E402
from services import mtest_match as M  # noqa: E402

#: The block types already proven on the bot's other cards.
PROVEN = {"heading", "paragraph", "footer", "divider", "table", "details", "pullquote"}
TAGS = {"b", "i", "a", "code", "blockquote"}
#: What Telegram takes in one ordinary message, counted without the tags.
LONGEST = 4096


def flat(node):
    if isinstance(node, dict):
        return flat(node.get("text"))
    return "".join(map(flat, node)) if isinstance(node, list) else str(node or "")


def walk(blocks):
    for block in blocks:
        yield block
        yield from walk(block.get("blocks") or ())


def tables(blocks):
    return [b for b in walk(blocks) if b["type"] == "table"]


def visible(text):
    """An ordinary message as a reader sees it. Fails on a tag left open."""
    seen, still_open = [], []

    class Reader(HTMLParser):
        def handle_starttag(self, tag, attrs):
            assert tag in TAGS, tag
            still_open.append(tag)

        def handle_endtag(self, tag):
            assert still_open.pop() == tag

        def handle_data(self, data):
            seen.append(data)

    reader = Reader(convert_charrefs=True)
    reader.feed(text)
    reader.close()
    assert not still_open
    return "".join(seen)


def match_cards(per_day, seed, **options):
    """``(kind, blocks)`` for every card of a match between two sensible captains."""
    state, out = new(per_day, seed, **options), []
    T.start_innings(state)
    while not M.is_completed(state):
        if state["next_action"] == M.A_BREAK:
            out.append(("innings", X.innings_card(state)))
            C.step(state)
        elif state["next_action"] == M.A_FOLLOW_ON:
            out.append(("follow-on", X.follow_on_card(state)))
            C.step(state)
        else:
            view = state["view"]
            if C.should_declare(state):
                report = T.declare(state)
            else:
                pair, plan, new_ball = C.field(state)
                out.append(("field", X.field_card(state, new_ball)))
                T.set_field(state, pair, plan, new_ball)
                out.append(("tempo", X.tempo_card(state)))
                report = T.play_spell(state, C.tempo(state), night_watch=C.night_watch(state))
            out.append(("spell", X.spell_card(state, view, report)))
    return out


@pytest.fixture(scope="module")
def played():
    """Cards of eight matches: every length, by day and by night, even and uneven sides."""
    out = []
    for n, per_day in enumerate((30, 40, 50, 60)):
        out += match_cards(per_day, n, day_night=bool(n % 2), sky=None)
        out += match_cards(per_day, n + 10, pitch_type="Dusty", levels=(92, 72))
    assert {kind for kind, _ in out} == {"innings", "follow-on", "field", "tempo", "spell"}
    return out


def test_every_card_is_one_telegram_will_take(played):
    for kind, blocks in played:
        assert json.loads(json.dumps(blocks)) == blocks
        assert {b["type"] for b in walk(blocks)} <= PROVEN
        for table in tables(blocks):
            widths = {sum(c.get("colspan", 1) for c in row) for row in table["cells"]}
            assert len(widths) == 1, (kind, widths)
            for cell in (c for row in table["cells"] for c in row):
                assert cell["align"] in ("left", "center", "right") and cell["valign"]
                assert cell.get("text") is not None


def test_ordinary_text_says_the_same_and_fits(played):
    for kind, blocks in played:
        text = visible(X.plain(blocks))
        assert len(text) <= LONGEST, (kind, len(text))
        for block in walk(blocks):
            if block["type"] == "table":
                said = [flat(c["text"]) for row in block["cells"] for c in row
                        if not c.get("is_header")]
            else:
                said = [flat(block.get(k)) for k in ("text", "credit", "summary")]
            for words in said:
                assert words in ("", "–") or words in text, (kind, words)


def test_the_question_comes_last_and_the_board_first(played):
    asks = {"field": "tick two bowlers, then tap a plan.", "tempo": "how will you bat?",
            "innings": "start the innings.", "follow-on": "enforce it, or bat again?"}
    for kind, blocks in played:
        assert blocks[0]["type"] == "heading"
        if kind in asks:
            last = [b for b in blocks if b["type"] == "paragraph"][-1]
            assert flat(last).endswith(asks[kind])
            assert blocks.index(last) > blocks.index(next(b for b in blocks if b["type"] == "divider"))
            assert "tg://user?id=" in json.dumps(last)


def test_a_spell_card_leaves_the_state_of_play_to_the_next_card(played):
    """One scoreboard on the screen, not two."""
    for kind, blocks in played:
        boards = [t for t in tables(blocks) if flat(t["cells"][0][-1]) == "2ND"]
        assert len(boards) == (0 if kind == "spell" else 1), kind


def test_a_card_is_the_same_after_a_restart():
    state, _ = opened(40, 5)
    for _ in range(4):
        spell(state)
    T.set_field(state, C.suggest_bowlers(state), "contain")
    saved = json.loads(json.dumps(state))
    assert X.tempo_card(saved) == X.tempo_card(state)
    assert X.field_card(saved, False) == X.field_card(state, False)


def test_the_batting_card_gives_nothing_away():
    """Whatever the plan is, the captain at the crease sees the very same card."""
    state, _ = opened(40, 3)
    seen = []
    for plan in D.PLANS:
        now = copy.deepcopy(state)
        T.set_field(now, C.suggest_bowlers(now), plan)
        seen.append(X.tempo_card(now))
    assert seen.count(seen[0]) == len(D.PLANS)


def test_the_scoreboard_follows_both_sides_through_the_match():
    state = new(40, 1)
    give_innings(state, 300)
    give_innings(state, 250)
    view = T.start_innings(state)
    view["total_runs"], view["total_wickets"] = 41, 2
    rows = X.scoreboard(state)["cells"]
    assert [[flat(c) for c in row] for row in rows] == [
        ["", "1ST", "2ND"], ["🟦 ALP 🏏", "300", "41/2 (0.0)"], ["🟧 BRA", "250", "–"]]
    assert flat(X.standing(state)[0]) == "ALP lead by 91"


def test_a_side_keeps_its_colour_whoever_bats():
    state, _ = opened(40, 1)
    first = X.field_card(state, False)
    give_innings(new(40, 1), 1)                     # another match changes nothing
    T._end_innings(state, state["view"])
    T.start_innings(state)
    second = X.field_card(state, False)
    for blocks, batting, bowling in ((first, "🟦 ALP", "🟧 BRA"), (second, "🟧 BRA", "🟦 ALP")):
        heads = [flat(row[0]) for t in tables(blocks) for row in t["cells"] if row[0].get("is_header")]
        assert f"{batting} bat" in heads and f"{bowling} bowl" in heads


def test_the_bar_is_always_ten_squares():
    for bat in range(0, 101):
        for draw in range(0, 101 - bat):
            shares = (bat, draw, 100 - bat - draw)
            bar = X.squares(shares)
            assert sum(bar) == X.BAR
            assert all(abs(n * 10 - share) < 10 for n, share in zip(bar, shares))


def test_long_spells_take_two_even_rows():
    for n in range(1, 11):
        report = {"from_over": 21, "overs": [[k, k % 2, False] for k in range(n)]}
        rows = X.over_by_over(report)["cells"]
        assert len(rows) == (2 if n <= 6 else 4)
        assert len({len(row) for row in rows}) == 1 and len(rows[0]) <= 6
        numbers = [flat(c) for row in rows[::2] for c in row if flat(c)]
        assert numbers == [str(21 + k) for k in range(n)]
    marks = X.over_by_over({"from_over": 1, "overs": [[4, 0, False], [0, 1, True], [7, 2, False]]})
    assert [flat(c) for c in marks["cells"][1]] == ["4", "MW", "7WW"]


def test_the_guide_is_open_for_a_captains_first_go():
    state, _ = opened(40, 4)
    guide = lambda blocks: next(b for b in blocks if b["type"] == "details")
    assert guide(X.field_card(state, False)).get("is_open")
    spell(state)
    later = guide(X.field_card(state, False))
    assert "is_open" not in later and flat(later["summary"]).endswith("tap to expand")


def test_the_new_ball_is_on_the_card_before_it_is_taken():
    state, view = opened(40, 4)
    view["ball"]["overs_old"] = D.new_ball_due(40) * D.real_overs(40)
    assert T.new_ball_due(view)
    taken, kept = (visible(X.plain(X.field_card(state, new))) for new in (True, False))
    assert "New ball · " in taken and "new ball due" not in taken
    assert "new ball due" in kept


def test_names_that_look_like_html_are_only_names():
    state, view = opened(40, 2)
    state["user_names"] = {"1": "a<b>", "2": "@c&d"}
    state["teams"][0]["code"], state["teams"][1]["code"] = "A&B", "<C>"
    for player in view["batting_order"] + view["bowl_xi"]:
        player["name"] = f"<i>{player['name']} & Sons"
    T.set_field(state, C.suggest_bowlers(state), "attack")
    blocks = X.tempo_card(state)
    text = X.plain(blocks)
    assert "🟦 A&B" in visible(text) and "@a<b>" in visible(text)
    assert "<i>P" not in text and html.escape("<C>") in text


def test_a_last_day_chase_shows_the_rate_and_the_clock():
    state = new(30, 2)
    for runs in (200, 180, 150):
        give_innings(state, runs)
    T.start_innings(state)
    state["clock"] = {"day": 5, "pos": 0}
    board = X.standing(state)[0]
    left = T.overs_left(state)
    assert flat(board) == "BRA need 171 to win"
    assert board["credit"] == f"{left} overs left in the match · {171 / left:.1f} an over"


def test_the_break_names_read_as_a_sentence():
    state, _ = opened(40, 1)
    assert X.until_break(state) == "7 overs to Drinks"
    ends = D.marks(40, 5)
    for spells, words in ((5, "3 overs to the last hour"), (6, "3 overs to last drinks"),
                          (7, "3 overs to Stumps")):
        state["clock"] = {"day": 5, "pos": ends[spells - 1]}
        assert X.until_break(state) == words
