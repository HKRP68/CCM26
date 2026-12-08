"""Read-only pinned match centre regression tests."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from services import live_match_centre as C


def sample(mid=101,pin=900,runs=126,balls=84):
    return dict(match_id=mid,chat_id=-100123,tournament_id=5,tournament_name="CMU",
                innings=2,overs=20,ball_format="T20",target=161,live_balls=balls,
                pinned_msg_id=pin,partnership_runs=30,partnership_balls=20,
                innings_cards=[dict(bat_team="GJS",bowl_team="TRC",runs=160,wickets=7,
                                    overs="20.0",batting=[],bowling=[]),
                               dict(bat_team="TRC",bowl_team="GJS",runs=runs,wickets=3,
                                    overs=C._overs(balls),batting=[],bowling=[])],
                final=None)


def test_native_sections_and_legal_ball_equation():
    data=sample()
    blocks,html=C.render(data)
    assert blocks[0]["text"]=="🔴 LIVE MATCH CENTRE"
    sections=[b for b in blocks if b["type"]=="details"]
    assert len(sections)==9
    assert all(not b.get("is_open") for b in sections)
    assert "Need 35 runs from 36 legal balls" in html
    assert not any(b["type"]=="buttons" for b in blocks)
    # A wide scores runs without consuming a legal ball.
    _,wide_html=C.render(sample(runs=127))
    assert "Need 34 runs from 36 legal balls" in wide_html
    _,legal_html=C.render(sample(runs=127,balls=85))
    assert "Need 34 runs from 35 legal balls" in legal_html


def test_point_overtakes_and_conditional_nrr_target():
    fixture=SimpleNamespace(id=77,team1_id=1,team2_id=2)
    rows=[dict(id=3,rank=1,points=22),dict(id=1,rank=2,points=20),
          dict(id=2,rank=3,points=20),dict(id=4,rank=4,points=18)]
    points,best,worst=C._points_preview(rows,fixture,1,(2,1,0,1))
    assert points=={3:22,1:22,2:20,4:18}
    assert (best,worst)==(1,2)
    assert C._target_text(dict(maximum=105,mode="chase",ranges=((84,105),)),
                          dict(balls=84,quota=120))=="Chase by 17.3"
    assert C._target_text(dict(maximum=138,mode="defend",ranges=((100,138),)),
                          dict(runs=100,target=161))=="Win by 22+ runs"
    assert "No solution in this scenario"==C._target_text(dict(maximum=None,mode="chase"),{})


def test_terminal_and_super_over_not_mislabelled():
    data=sample()
    data["decider"]=dict(round=1,innings=2,team="TRC",runs=3,wickets=0,legal=2,target=8)
    blocks,html=C.render(data)
    assert "Super Over" in str(blocks)
    assert "Need 35 runs" not in str(blocks)
    assert "Super Over in progress" in html
    data.pop("decider")
    data["final"]="TRC won"
    blocks,html=C.render(data)
    assert blocks[0]["text"]=="🏁 MATCH IMPACT"
    assert "TRC won" in html and "Need 35 runs" not in html


@pytest.mark.asyncio
async def test_coalesces_same_pin_and_isolates_simultaneous_matches(monkeypatch):
    context=SimpleNamespace(bot_data={},bot=SimpleNamespace())
    monkeypatch.setattr(C,"capture",lambda state,final=None:{**state,"final":final})
    monkeypatch.setattr(C,"markup",lambda state,**kwargs:None)
    started=asyncio.Event()
    release=asyncio.Event()
    calls=[]
    async def edit(ctx,data,keyboard,*,terminal=False):
        calls.append((data["match_id"],data["pinned_msg_id"],data["innings_cards"][-1]["runs"],terminal))
        if data["match_id"]==101 and data["innings_cards"][-1]["runs"]==126:
            started.set()
            await release.wait()
        return True
    monkeypatch.setattr(C,"_edit",edit)
    C.schedule(context,sample())
    await started.wait()
    C.schedule(context,sample(runs=130))
    C.schedule(context,sample(runs=135))
    C.schedule(context,sample(mid=102,pin=901,runs=50))
    other=context.bot_data[C._TASK+"102"]
    await other
    task=context.bot_data[C._TASK+"101"]
    release.set()
    await task
    assert (101,900,130,False) not in calls
    assert (101,900,135,False) in calls
    assert (102,901,50,False) in calls
    await C.finish(context,sample(runs=161),"TRC won")
    assert calls[-1]==(101,900,161,True)
    assert C._ACTIVE+"101" not in context.bot_data


@pytest.mark.asyncio
async def test_failed_edit_never_sends_replacement_message(monkeypatch):
    bot=SimpleNamespace(edit_message_text=AsyncMock(side_effect=RuntimeError("deleted")),
                        send_message=AsyncMock())
    context=SimpleNamespace(bot=bot,bot_data={})
    monkeypatch.setattr(C,"_prepare",lambda data,before:([], "fallback", (None,[])))
    monkeypatch.setattr(C,"_live_status",lambda data:True)
    monkeypatch.setattr(C.R,"edit_rich_message",AsyncMock(return_value=False))
    assert not await C._edit(context,sample(),None)
    bot.send_message.assert_not_called()


def test_not_enabled_for_non_tournament_or_practice():
    assert not C.eligible(None)
    assert not C.eligible({"match_id":1})
    assert not C.eligible({"match_id":1,"tournament_id":2,"is_bot_match":True})
    assert C.eligible({"match_id":1,"tournament_id":2})
