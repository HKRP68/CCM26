"""Broadcast delivery view uses native tables without the full centre body."""
import json
from unittest.mock import patch

import pytest

from handlers import hitfest as H
from services import hitfest_engine as E


@pytest.fixture(autouse=True)
def text_card(monkeypatch):
    """The card without its picture, as it is sent when pictures are off."""
    monkeypatch.setattr(H.PIC, "picture_url", lambda *_: None)


def _battle():
    a, b = [E.participant(i, i, name) for i, name in [(1, "A <manager>"), (2, "B")]]
    a["trio"] = [{"name": "Russell", "rating": 97}, {"name": "Gayle", "rating": 96},
                 {"name": "Buttler", "rating": 95}]
    a["order"] = [0, 1, 2]
    inn = E._new_innings(a)
    a.update(runs=6, balls=1, sixes=1, manual=1)
    inn.update(runs=6, legal=1)
    inn["bat"][0].update(runs=6, balls=1, sixes=1)
    state = dict(players=[a, b], index=0, round=1, overs=5, mode="classic",
                 innings=inn, over=[dict(outcome="6", runs=6, legal=True,
                                         batter=0, seq=1, auto=False)],
                 schedule=[{}, dict(name="Bumrah", balls=[["Yorker", "Full"]] * 6)],
                 delivery_seq=1, message_mode="live")
    return dict(id=9, state=state, status="active", deadline=0)


def test_normal_ball_has_two_compact_tables_and_no_full_centre():
    b = _battle()
    original = json.dumps(b, sort_keys=True)
    with patch.object(H, "_shot_hint", return_value=""):
        blocks, fallback = H._live_card_view(b, False)
    tables = [block for block in blocks if block["type"] == "table"]
    assert len(tables) == 2
    assert all(t["is_compact"] for t in tables)
    assert len(tables[1]["cells"]) == 3  # header + two crease batters
    assert not any(block["type"] == "details" for block in blocks)
    assert "A &lt;manager&gt;" in fallback
    assert "6/0 (0.1)" in fallback and "6 total" in fallback
    assert "40s" in fallback
    assert "AutoPlay left" not in fallback
    assert json.dumps(b, sort_keys=True) == original


def test_new_turn_shows_reserve_and_round_details():
    b = _battle()
    b["state"]["last_turn"] = dict(name="B", round=0, runs=20, wickets=0,
                                  balls=6, total=20, timeline="4 · 4 · 4 · 4 · 4 · 0")
    with patch.object(H, "_shot_hint", return_value=""):
        blocks, fallback = H._live_card_view(b, True)
    tables = [block for block in blocks if block["type"] == "table"]
    assert len(tables[1]["cells"]) == 4  # reserve only on new-turn card
    details = [block for block in blocks if block["type"] == "details"]
    assert len(details) == 1 and details[0]["blocks"][0]["type"] == "table"
    assert "tg://user?id=1" in fallback
    assert "OVER COMPLETE" in fallback and "ROUND 1 COMPLETE" in fallback


def test_exhausted_autoplay_warning_kept():
    b = _battle()
    b["state"]["players"][0]["timeouts"] = 5
    with patch.object(H, "_shot_hint", return_value=""):
        blocks, fallback = H._live_card_view(b, False)
    assert "AutoPlay left: 0/5" in fallback
    assert "Next timeout forfeits remaining turns" in fallback
