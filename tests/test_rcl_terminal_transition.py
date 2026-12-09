"""Regression: 140 all out at 19.4 must advance without relying on presentation."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from handlers import cipl_play as cp

def test_all_out_transition_saved_before_optional_presentation():
    old=dict(mode="cipl_approach",innings=1,match_id=25045,chat_id=-100,
             current_over=20,current_ball=4,total_runs=140,total_wickets=10,
             bat_team_name="SOUTH AFRICA",over_msg_ids=[])
    ctx=SimpleNamespace(bot_data={})
    calls=[]
    def transition(s):
        s.update(innings=2,total_runs=0,total_wickets=0,target=141,inn1_runs=140,inn1_wickets=10,
                 current_over=1,current_ball=0)
    async def save(c,mid,s,**kw):
        assert s["innings"]==2 and s["target"]==141
        assert kw["next_action"]==cp.A_PICK_CIPL_BOWLER
        calls.append("saved")
    async def delete(*a,**kw):
        assert calls==["saved"]
        raise RuntimeError("Telegram cleanup failed")
    async def prompt(c,mid,s,**kw):
        assert s["target"]==141 and s["innings"]==2
        calls.append("prompted")
    with patch.object(cp,"_cancel_timer"), patch.object(cp.cipl_match,"end_first_innings",transition), \
         patch.object(cp.rain,"first_innings_target",return_value=None), \
         patch.object(cp,"_ss",save), patch.object(cp,"_is_dirty",return_value=False), \
         patch.object(cp,"_delete_prev_over",delete), patch.object(cp,"_innings_scorecard",side_effect=RuntimeError("recap")), \
         patch.object(cp,"innings_break_card",side_effect=RuntimeError("card")), \
         patch.object(cp,"_prompt_bowler",prompt), patch("services.live_match_centre.schedule"):
        asyncio.run(cp._innings_break(ctx,25045,old))
    assert calls==["saved","prompted"]
    assert old["innings"]==1 and old["total_runs"]==140

def test_failed_transition_does_not_mutate_original():
    old=dict(innings=1,total_runs=140,total_wickets=10)
    ctx=SimpleNamespace(bot_data={})
    def fail(s):
        s["innings"]=2
        raise ValueError("invalid lineup")
    import pytest
    with patch.object(cp,"_cancel_timer"),patch.object(cp.cipl_match,"end_first_innings",fail),patch.object(cp,"_ss",new_callable=AsyncMock) as save:
        with pytest.raises(ValueError):
            asyncio.run(cp._innings_break(ctx,25045,old))
        save.assert_not_awaited()
    assert old["innings"]==1 and old["total_runs"]==140
