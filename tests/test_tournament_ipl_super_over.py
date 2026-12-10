"""Tournament-only IPL Super Over flow: scripted balls, real captain callbacks."""
import asyncio
import json
from copy import deepcopy

import handlers.super_over as so
from handlers import cipl_play as cp
from services import live_match_centre as centre
from tests.test_super_over import (FakeContext, FakeQuery, _upd, _tournament_tied_state,
                                   HOST_UID, GUEST_UID, WIDE, BOWLED)


def test_tournament_rules_scope():
    s = _tournament_tied_state()
    s.update(mode="cipl_approach", innings=2)
    assert so.tournament_ipl_rules(s)
    for overrides in ({"overs": 10}, {"ball_format": "The100"}, {"is_bot_match": True},
                      {"official_event": True}, {"standalone_super_over": True},
                      {"reserved_fixture_id": None}, {"tournament_id": None},
                      {"mode": "sim"}, {"dls_target": 151}):
        assert not so.tournament_ipl_rules(dict(s, **overrides))


def test_two_captains_replay_and_resume(monkeypatch):
    state = _tournament_tied_state()
    state.update(mode="cipl_approach", innings=2)
    mid = state["match_id"]
    ctx = FakeContext()
    checkpoint = {}
    winners = []
    scripted = []
    async def save(context, match_id, st, **kwargs):
        if st.get("tournament_super_over"):
            checkpoint["state"] = json.loads(json.dumps(st))
    async def finalize(context, match_id, winner_uid, loser_uid, decided_by="runs"):
        winners.append((winner_uid, loser_uid, decided_by))
        context.bot_data.pop(so._so_key(match_id), None)
    monkeypatch.setattr(cp, "_ss", save)
    monkeypatch.setattr(cp, "_is_dirty", lambda *a: False)
    monkeypatch.setattr(so, "_finalize", finalize)
    monkeypatch.setattr(so, "_BALL_PAUSE", 0)
    monkeypatch.setattr(centre, "schedule", lambda *a: None)
    monkeypatch.setattr(so, "_super_over_ball", lambda *a, **k: scripted.pop(0))
    monkeypatch.setattr("services.match_recorder.enabled", lambda: False)

    def live():
        return so._get(ctx, mid)
    async def tap(handler, prefix, uid, value=None, token=None):
        data = f"{prefix}_{mid}" + (f"_{value}" if value is not None else "")
        data += "~" + str(live()["turn_token"] if token is None else token)
        await handler(_upd(FakeQuery(data, live()["teams"][uid]["tg"])), ctx)
    async def select():
        a,b = live()["bat_uid"], live()["bowl_uid"]
        for p in so._eligible_batters(live(), a)[:3]:
            await tap(so.so_bat_callback, "so_bat", a, p["roster_id"])
        await tap(so.so_batok_callback, "so_batok", a)
        bowler = so._eligible_bowlers(live(), b)[0]["roster_id"]
        await tap(so.so_bowl_callback, "so_bowl", b, bowler)
        await tap(so.so_bowlok_callback, "so_bowlok", b)
        return bowler
    def run(n):
        return dict(type="run", runs=n, batter_out=False, is_extra=False)
    async def ball(outcome, duplicate=False):
        a,b = live()["bat_uid"], live()["bowl_uid"]
        scripted.append(outcome)
        await tap(so.so_deliv_callback, "so_dv", b, 0)
        if live()["inn"]["stage"] == "LEN":
            await tap(so.so_len_callback, "so_ln", b, 0)
        token = live()["turn_token"]
        await tap(so.so_shot_callback, "so_sh", a, 0)
        if duplicate and live():
            await tap(so.so_shot_callback, "so_sh", a, 0, token=token)
        assert not scripted
    async def play():
        assert await so.start_super_over(ctx, mid, state)
        assert live()["first_bat_uid"] == GUEST_UID
        host_bowler = await select()
        dismissed = live()["inn"]["striker"]
        unbeaten = live()["inn"]["non_striker"]
        await ball(BOWLED)
        await ball(run(6), duplicate=True)
        assert live()["inn"]["legal"] == 2
        # JSON round trip represents a new process with no live in-memory object.
        ctx.bot_data.clear()
        assert await so.resume_forfeited_super_over(ctx, mid, checkpoint["state"])
        assert live()["inn"]["legal"] == 2 and live()["inn"]["runs"] == 6
        for n in (6,0,0,0):
            await ball(run(n))
        guest_bowler = await select()
        for n in (4,4,4,0,0,0):
            await ball(run(n))
        assert live()["so_number"] == 2
        assert live()["first_bat_uid"] == HOST_UID
        assert live()["results"][0][GUEST_UID][0] == 12
        assert live()["results"][0][HOST_UID][0] == 12
        ids = {p["roster_id"] for p in so._eligible_batters(live(), GUEST_UID)}
        assert dismissed not in ids and unbeaten in ids
        assert guest_bowler not in {p["roster_id"] for p in so._eligible_bowlers(live(), GUEST_UID)}
        assert host_bowler not in {p["roster_id"] for p in so._eligible_bowlers(live(), HOST_UID)}
        # Round 2 tied at zero; both teams finish six legal balls.
        await select()
        for _ in range(6):
            await ball(run(0))
        await select()
        for _ in range(6):
            await ball(run(0))
        assert live()["so_number"] == 3 and live()["first_bat_uid"] == GUEST_UID
        assert host_bowler in {p["roster_id"] for p in so._eligible_bowlers(live(), HOST_UID)}
        await select()
        await ball(BOWLED)
        await ball(BOWLED)
        assert live()["innings_no"] == 2
        assert live()["so_all_innings"][-1]["wickets"] == 2
        assert live()["so_all_innings"][-1]["overs"] == "0.2"
        await select()
        await ball(WIDE)
        assert winners == [(HOST_UID, GUEST_UID, "runs")]
        assert state["inn1_runs"] == state["total_runs"] == 150
    asyncio.run(play())
