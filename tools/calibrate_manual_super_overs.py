"""Offline calibration of the actual manual Super Over callbacks.

Never called by gameplay. No Telegram, database writes, admin fixtures,
autoplay, scoring overrides, or forced outcomes. Scripted test captains submit
registered delivery/length/shot buttons; the normal handler scores each ball.
Compare tactics off/on with existing vs candidate half-strength settling
penalty only in this process, without changing production settings.

python -m tools.calibrate_manual_super_overs --n 100 --seed 42
python -m tools.calibrate_manual_super_overs --n 350 --live-config > calibration.json
--n is pairs of innings per pitch/rating/plan cell, for each candidate.
"""
import argparse
import asyncio
from collections import Counter
import json
import random
from statistics import mean
from types import SimpleNamespace
from unittest.mock import patch

from engine.pitch_registry import PITCHES
from services.bowling_service import AVAILABLE_SHOTS, get_delivery_options

# Explicit representative captain scripts, not an AI strategy or recommended
# winning policy. Spin has no length button. The scripts repeat on illegal balls.
PLANS = {
    "rotation": ("Drive", "Flick", "Cut", "Drive", "Flick", "Sweep"),
    "attack": ("Loft", "Slog", "Pull", "Loft", "Slog", "Cut"),
    "defensive": ("Defend", "Drive", "Defend", "Flick", "Drive", "Defend"),
}
RATINGS = ((75,70), (90,90), (95,94), (90,96), (96,85), (60,90), (99,99))
STYLES = ("Fast", "Medium Pacer", "Off Spinner", "Leg Spinner")


class SinkBot:
    async def send_message(self, **kwargs):
        return SimpleNamespace(message_id=1)

    async def edit_message_text(self, *args, **kwargs):
        return None


class Query:
    def __init__(self, data, uid):
        self.data = data
        self.from_user = SimpleNamespace(id=uid)
        self.message = SimpleNamespace(chat_id=-100)
        self.alert = None

    async def answer(self, text=None, **kwargs):
        if kwargs.get("show_alert"):
            self.alert = text


async def quiet(*args, **kwargs):
    pass


def player(rid, name, bat, bowl, style, hand):
    return dict(roster_id=rid, player_id=rid, name=name, rating=max(bat,bowl),
                category="All-rounder", bat_rating=bat, bowl_rating=bowl,
                bowl_style=style, bowl_hand=hand, bat_hand=hand,
                fielding_rating=85, traits=[])


def scripts(style, hand, plan):
    opts = get_delivery_options(style, hand)
    if opts["is_spinner"]:
        deliveries = [(d,None) for d in opts["deliveries"]]
    else:
        # Cover the full registered cross-product, in a deterministic cycle.
        deliveries = [(d,l) for l in opts["lengths"] for d in opts["variations"]]
    return deliveries, PLANS[plan]


def half_settling(original, scale):
    def candidate(probs, balls_faced, batter_runs):
        if scale == 1.0 or balls_faced is None or balls_faced > 5:
            return original(probs, balls_faced, batter_runs)
        before = dict(probs)
        original(probs, balls_faced, None)
        for key in probs:
            probs[key] = before[key] + scale * (probs[key] - before[key])
        # Preserve the normal confidence layer, even in a rare 30+ SO.
        original(probs, None, batter_runs)
    return candidate


FORM_SCENARIOS=("neutral","hot-bat","hot-bowl","both-hot","cold-bat","cold-bowl")


def test_form(scenario):
    from engine import super_over_confidence as c
    batting,bowling={},{}
    if scenario in ("hot-bat","both-hot","cold-bat"):
        stat=(dict(runs=2,balls=9,out=True) if scenario=="cold-bat" else
              dict(runs=95,balls=48,fours=8,sixes=5))
        batting={"r:1":c.profile(stat,"bat",1.5)}
    if scenario in ("hot-bowl","both-hot","cold-bowl"):
        stat=(dict(runs=52,balls=24,wickets=0) if scenario=="cold-bowl" else
              dict(runs=19,balls=24,wickets=3,dots=12,last_over_wickets=1))
        bowling={"r:9":c.profile(stat,"bowl",1.5)}
    return {"1":{"bat":batting,"bowl":{}},"2":{"bat":{},"bowl":bowling}}


async def innings(so_mod, *, pitch, bat, bowl, style, hand, plan, target=None,
                  offset=0, verify_owners=False, tactical=False, form_scenario="neutral"):
    """Drive real callback handlers through one innings, stop at real end seam."""
    batting = [player(i+1, f"Batter {i+1}", max(30,bat-i*2),35,
                      style, "Right" if i%2==0 else "Left") for i in range(3)]
    bowling = [player(9,"Bowler",35,bowl,style,hand)]
    state = dict(mid=1,chat_id=-100,pitch=pitch,so_number=1,
                 innings_no=1 if target is None else 2,target=target,
                 tactical_model=("so-tactics-v1" if tactical is True else tactical or None),
                 bat_uid=1,bowl_uid=2,
                 teams={1:dict(name="A",tg=101,xi=batting),
                        2:dict(name="B",tg=202,xi=bowling)},
                 sel_batters=[1,2,3],sel_bowler=9,sel_msg_id=None,
                 main_state=dict(mode="cipl_approach",tournament_id=1,
                                 reserved_fixture_id=1,overs=20),so_innings=[])
    if tactical=="so-tactics-v4":
        state["confidence_form"]=test_form(form_scenario)
    context=SimpleNamespace(bot=SinkBot(),bot_data={so_mod._so_key(1):state})
    # _prompt sends positional chat id/text in production.
    async def sink_send(*args, **kwargs):
        return SimpleNamespace(message_id=1)
    context.bot.send_message=sink_send
    await so_mod._start_innings(context,1)
    choices,shots=scripts(style,hand,plan)
    inn=state["inn"]

    async def pick(callback, prefix, value, owner):
        idx=inn["_choices"].index(value)
        q=Query(f"{prefix}1_{idx}",owner)
        await callback(SimpleNamespace(callback_query=q),context)
        return q

    for attempt in range(so_mod.SO_MAX_DELIVERIES):
        if state.get("_test_ended"):
            break
        variation,length=choices[(offset+attempt)%len(choices)]
        shot=shots[inn["legal"]%len(shots)]
        old=inn["deliveries"]
        if verify_owners:
            q=await pick(so_mod.so_deliv_callback,"so_dv_",variation,101)
            assert q.alert and inn["stage"]=="DELIV"
        await pick(so_mod.so_deliv_callback,"so_dv_",variation,202)
        if length is not None:
            assert inn["stage"]=="LEN"
            if verify_owners:
                q=await pick(so_mod.so_len_callback,"so_ln_",length,101)
                assert q.alert and inn["stage"]=="LEN"
            await pick(so_mod.so_len_callback,"so_ln_",length,202)
        assert inn["stage"]=="SHOT" and inn["deliveries"]==old
        if verify_owners:
            q=await pick(so_mod.so_shot_callback,"so_sh_",shot,202)
            assert q.alert and inn["deliveries"]==old
        await pick(so_mod.so_shot_callback,"so_sh_",shot,101)
        assert inn["deliveries"]==old+1
        log=inn["deliveries_log"][-1]
        assert log["shot"]==shot and log["variation"]==variation and log["length"]==length
        assert bool(log.get("tacticalMatchup"))==bool(tactical)
        if tactical in ("so-tactics-v2","so-tactics-v3","so-tactics-v3-drama","so-tactics-v4"):
            assert log["tacticalMatchup"]["version"]==tactical
        if tactical=="so-tactics-v4":
            assert log["tacticalMatchup"]["confidence"]["version"]=="so-confidence-v1"
        assert inn["legal"]<=6 and inn["wickets"]<=2
        if not state.get("_test_ended"):
            assert not inn["bat"][int(inn["striker"])]["out"]
            assert not inn["bat"][int(inn["non_striker"])]["out"]
    assert state.get("_test_ended"), "real innings-end seam was not reached"
    return dict(runs=inn["runs"],wickets=inn["wickets"],legal=inn["legal"],
                deliveries=inn["deliveries"],log=inn["deliveries_log"],
                chase_won=target is not None and inn["runs"]>=target,
                capped=(inn["legal"]<6 and inn["wickets"]<2 and
                        not (target is not None and inn["runs"]>=target)))


async def finish(context, mid, **kwargs):
    context.bot_data[f"so_{mid}"]["_test_ended"]=True


def summary(rows):
    n=len(rows)
    complete=[r for r in rows if not r["capped"]]
    logs=[b for r in rows for b in r["log"]]
    symbols=Counter(b["symbol"] for b in logs)
    scores=Counter(r["runs"] for r in complete)
    legal=[b for b in logs if b["legal"]]
    boundaries=[b for b in legal if not b.get("extra") and not b["wicket"]
                and b["symbol"] in ("4","6")]
    sampling=[b["tacticalMatchup"]["post"]["4"]+b["tacticalMatchup"]["post"]["6"]
              for b in logs if (b.get("tacticalMatchup") or {}).get("post")]
    suitable=[b for b in logs if (b.get("tacticalMatchup") or {}).get("score",-3)>=.75
              and b.get("shot") in ("Drive","Pull","Loft","Slog")]
    suitable_sampling=[b["tacticalMatchup"]["post"]["4"]+b["tacticalMatchup"]["post"]["6"]
                       for b in suitable if b["tacticalMatchup"].get("post")]
    first=[r["log"][0] for r in rows if r["log"]]
    first_legal=[next((b for b in r["log"] if b["legal"]),None) for r in rows]
    first_legal=[b for b in first_legal if b is not None]
    def first_rates(seq):
        return dict(n=len(seq),boundary_pct=100*sum(
            not b.get("extra") and not b["wicket"] and b["symbol"] in ("4","6") for b in seq)/len(seq) if seq else None,
            wicket_pct=100*sum(bool(b["wicket"]) for b in seq)/len(seq) if seq else None)
    return dict(n=n,complete=len(complete),delivery_cap=sum(r["capped"] for r in rows),
                opening_delivery=first_rates(first),
                opening_legal_ball=first_rates(first_legal),
                legal_boundary_count=len(boundaries),
                legal_boundary_rate_pct=100*len(boundaries)/len(legal) if legal else None,
                legal_four_count=sum(b["symbol"]=="4" for b in boundaries),
                legal_six_count=sum(b["symbol"]=="6" for b in boundaries),
                average_boundary_sampling_pct=mean(sampling) if sampling else None,
                suitable_attack_sample_count=len(suitable_sampling),
                suitable_attack_sampling_pct=mean(suitable_sampling) if suitable_sampling else None,
                mean=mean(r["runs"] for r in complete) if complete else None,
                score_distribution=dict(sorted(scores.items())),
                low_zero_wickets_full=sum(r["runs"]<=6 and r["wickets"]==0 and r["legal"]==6 and not r["chase_won"] for r in complete),
                low_one_wicket=sum(r["runs"]<=6 and r["wickets"]==1 and not r["chase_won"] for r in complete),
                low_two_wicket=sum(r["runs"]<=6 and r["wickets"]==2 and not r["chase_won"] for r in complete),
                two_wickets=sum(r["wickets"]==2 for r in complete),
                scores_20_plus=sum(r["runs"]>=20 for r in complete),
                short_successful_chases=sum(r["chase_won"] and r["legal"]<6 for r in complete),
                legal_deliveries=sum(b["legal"] for b in logs),deliveries=len(logs),
                wicketless_dots=sum(b["legal"] and not b["wicket"] and b["symbol"]=="0" for b in logs),
                symbols=dict(symbols))


def read_settings(live_config):
    from services import config_service as cfg, probability_engine as pe
    if live_config:
        from database import get_session
        from models import GameConfig, ShotProbability
        session=get_session()
        try:
            if session.get_bind().dialect.name=="postgresql":
                from sqlalchemy import text
                session.execute(text("SET TRANSACTION READ ONLY"))
            row=session.query(GameConfig).first()
            if row is None:
                raise RuntimeError("No production GameConfig; refusing silent fallback")
            config={k:getattr(row,k) for k in cfg.DEFAULTS}
            mods={}
            fields={"dot":"mod_dot","1":"mod_1","2":"mod_2","3":"mod_3",
                    "4":"mod_4","6":"mod_6","W":"mod_wicket","extras":"mod_extras"}
            for shot in session.query(ShotProbability).filter_by(enabled=True):
                mods[shot.shot_name]={k:getattr(shot,v) for k,v in fields.items() if getattr(shot,v)}
            return config,mods,"current database settings (read-only)"
        finally:
            session.rollback()
            session.close()
    return dict(cfg.DEFAULTS),{}, "code defaults (not production)"


async def run(n, seed, live_config=False, pitches=PITCHES, ratings=RATINGS,
              styles=STYLES, plans=tuple(PLANS), form_scenarios=("neutral",)):
    from handlers import super_over as so
    from services import probability_engine as pe, config_service as cfg, live_match_centre
    config,mods,source=read_settings(live_config)
    orig=pe._apply_batter_context
    report=[]
    with patch.dict(cfg._CACHE,{"data":config}), patch.dict(pe._SHOT_MODS_CACHE,{"data":mods}), \
         patch.object(so,"_BALL_PAUSE",0), patch.object(so,"_show_ball",quiet), \
         patch.object(so,"_end_innings",finish), patch.object(live_match_centre,"schedule",lambda *a,**k:None):
        for pitch in pitches:
            for bat,bowl in ratings:
                for style in styles:
                    for plan in plans:
                        cell=dict(pitch=pitch,bat=bat,bowl=bowl,style=style,plan=plan)
                        arms=[(False,1.0,"neutral"),(True,1.0,"neutral"),
                              (False,.5,"neutral"),(True,.5,"neutral"),
                              ("so-tactics-v2",1.0,"neutral"),("so-tactics-v3",1.0,"neutral"),
                              ("so-tactics-v3-drama",1.0,"neutral")]
                        arms.extend(("so-tactics-v4",1.0,scenario) for scenario in form_scenarios)
                        for tactical,scale,form_scenario in arms:
                            first,second=[],[]
                            wins=Counter()
                            with patch.object(pe,"_apply_batter_context",half_settling(orig,scale)):
                                for i in range(n):
                                    # Stable seeds per pair across variants, not a
                                    # claim that random streams stay aligned after wickets.
                                    random.seed(seed+i*1009)
                                    a=await innings(so,pitch=pitch,bat=bat,bowl=bowl,style=style,
                                                    hand="Right" if i%2==0 else "Left",
                                                    plan=plan,offset=i,verify_owners=i==0,tactical=tactical,form_scenario=form_scenario)
                                    first.append(a)
                                    random.seed(seed+i*1009+1)
                                    b=await innings(so,pitch=pitch,bat=bat,bowl=bowl,style=style,
                                                    hand="Right" if i%2==0 else "Left",
                                                    plan=plan,target=a["runs"]+1,offset=i,tactical=tactical,form_scenario=form_scenario)
                                    second.append(b)
                                    wins["incomplete" if a["capped"] or b["capped"] else
                                         "chase" if b["runs"]>a["runs"] else
                                         "setting" if b["runs"]<a["runs"] else "level"]+=1
                            report.append(dict(**cell,tactical_model=("so-tactics-v1" if tactical is True else tactical or None),
                                               settling_scale=.5 if tactical in ("so-tactics-v2","so-tactics-v3","so-tactics-v3-drama","so-tactics-v4") else scale,
                                               form_scenario=form_scenario,
                                               setting=summary(first),chasing=summary(second),
                                               result_counts=dict(wins)))
    return dict(settings_source=source,seed=seed,pairs_per_cell=n,
                settings={k:v for k,v in config.items() if k.startswith("sim_") and k.endswith("_adjust")},
                shot_modifiers={k:v for k,v in mods.items() if k in AVAILABLE_SHOTS},
                results=report,
                note="Offline scripted manual callbacks; no historical tactical reconstruction. No countback/replay outcome forced. V2 and V3 use their own half settling and softened duel; no duplicate offline settling adjustment.")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n",type=int,default=100)
    parser.add_argument("--seed",type=int,default=42)
    parser.add_argument("--live-config",action="store_true")
    parser.add_argument("--pitch",choices=PITCHES,nargs="+",default=PITCHES)
    parser.add_argument("--form",choices=FORM_SCENARIOS,nargs="+",default=["neutral"])
    args=parser.parse_args()
    if args.n<1:
        parser.error("--n must be positive")
    print(json.dumps(asyncio.run(run(args.n,args.seed,args.live_config,pitches=args.pitch,form_scenarios=args.form)),indent=2))


if __name__=="__main__":
    main()
