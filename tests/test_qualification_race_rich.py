"""Rich qualification layout, external controls and in-place callback regression tests."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from handlers import qualification_race as H
from services import qualification_race_rich as V, rich_message as R


def sample(expanded=True):
    teams = [
        dict(id=i, name=f"Team {i}", short_name=f"T{i}", rank=i, played=20,
             won=10, lost=9, tied=1, no_result=0, points=21, max_points=25,
             remaining=2, nrr=0.15)
        for i in range(1, 16)
    ]
    fixture = dict(id=19, team1=1, team2=2, match_no=159, status="live")
    rival = dict(id=20, team1=3, team2=4, match_no=160, status="scheduled")
    cases = [dict(outcome=o, best=2, worst=9, status="Still open")
             for o in ("team1", "team2", "tie", "no_result")]
    data = dict(available=True, tournament_id=7, name="CMU Season 6", stage="Initial League",
                cutoffs=[("Super 8",8)], table=teams, fixture_rows=[fixture,rival],
                updated="2026-12-08T15:00:00+00:00",
                live=[dict(fixture_id=19, batting="Team 1", runs=140, wickets=3,
                           overs="18.0", legal_balls_remaining=12, target=141)])
    if expanded:
        data["detail"] = dict(team=teams[0], fixtures=[fixture], cutoffs=[
            dict(label="Super 8", cutoff=8, status="Needs other results", best=2,
                 worst=9, wins=None, paths=[
                     [dict(fixture_id=19,outcome="team1"),dict(fixture_id=20,outcome="team2")],
                     [dict(fixture_id=19,outcome="tie"),dict(fixture_id=20,outcome="team2")]
                 ])], rivals=[
                     dict(fixture_id=f["id"], fixture=f"T{f['team1']} v T{f['team2']}",
                          cutoff="Super 8", cases=cases, helpful=["team2"])
                     for f in (fixture,rival)])
    return data


def flatten(nodes):
    if isinstance(nodes, list):
        for node in nodes:
            yield from flatten(node)
    elif isinstance(nodes, dict):
        yield nodes
        for node in nodes.values():
            yield from flatten(node)


def test_overview_native_table_all_15_teams_and_external_keyboard():
    data = sample(False)
    blocks = V.blocks(data)
    tables = [b for b in blocks if b["type"] == "table"]
    assert len(tables) == 1
    assert len(tables[0]["cells"]) == 16
    assert [c["text"]["text"] for c in tables[0]["cells"][0]] == [
        "#", "TEAM", "P", "W", "L", "T/NR", "PTS", "MAX", "NRR"]
    assert tables[0]["is_compact"] and tables[0]["is_striped"]
    keyboard = H._keyboard(data, 100)
    native, markup = R._rich_content(blocks, keyboard, H._render(data))
    assert markup is keyboard
    assert native["blocks"]
    assert not any(b.get("type") in ("buttons","button") for b in flatten(native))
    assert all(button.callback_data.startswith("ctq:100:7:")
               for row in keyboard.inline_keyboard for button in row)


def test_expanded_team_keeps_takeaway_visible_and_static_details():
    data = sample()
    blocks = V.blocks(data)
    detail_index = next(i for i,b in enumerate(blocks) if b["type"] == "details")
    assert "Needs other results" in str(blocks[:detail_index])
    sections = [b for b in blocks if b["type"] == "details"]
    assert any("Official standings" in str(b["summary"]) for b in sections)
    assert any("verified paths" in str(b["summary"]) and b["is_open"] for b in sections)
    assert any("Who to support" in str(b["summary"]) for b in sections)
    assert any("Remaining fixtures" in str(b["summary"]) for b in sections)
    nodes = list(flatten(blocks))
    assert any(n.get("type") == "bold" and n.get("text") == "AND" for n in nodes)
    assert any(n.get("type") == "bold" and n.get("text") == "OR" for n in nodes)
    assert "12 legal balls left" in str(blocks)
    assert "Not an official result" in str(blocks)
    assert len(R.html_parts(H._render(data))) == 1


@pytest.mark.asyncio
async def test_callback_edits_native_blocks_without_sending_new_message(monkeypatch):
    data = sample()
    q = SimpleNamespace(data="ctq:100:7:1:0", from_user=SimpleNamespace(id=100),
                        answer=AsyncMock(), message=SimpleNamespace(reply_text=AsyncMock()))
    monkeypatch.setattr(H,"_load",lambda tid, selected: data)
    edit = AsyncMock(return_value=True)
    monkeypatch.setattr(R,"edit_rich",edit)
    await H.ctqual_callback(SimpleNamespace(callback_query=q),None)
    edit.assert_awaited_once()
    assert edit.call_args.args[0] is q
    assert edit.call_args.args[1][0]["type"] == "heading"
    assert edit.call_args.kwargs["reply_markup"] is not None
    q.message.reply_text.assert_not_called()


@pytest.mark.asyncio
async def test_close_removes_keyboard_and_renders_native_heading(monkeypatch):
    q = SimpleNamespace(data="ctq:100:7:-1:0",from_user=SimpleNamespace(id=100),answer=AsyncMock())
    edit = AsyncMock(return_value=True)
    monkeypatch.setattr(R,"edit_rich",edit)
    await H.ctqual_callback(SimpleNamespace(callback_query=q),None)
    assert edit.call_args.args[1][0]["type"] == "heading"
    assert edit.call_args.kwargs["reply_markup"] is None
