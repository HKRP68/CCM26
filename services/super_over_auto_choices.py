"""Legal, independent captain choices for automatic Super Overs only.

No outcome inspection, shot answer key, forced score or manual callback use.
The batter chooses intent from the chase equation, pitch and bowling style,
not the actual hidden delivery. The bowler prefers suitable lengths and varies
them without banning any registered delivery. All selection is observable.
"""
from engine import match_random as random
from services.bowling_service import get_delivery_options, AVAILABLE_SHOTS, is_spinner
from engine.super_over_balance import pattern
from engine.pitch_registry import normalise


def choose_delivery(style, hand, pitch, history, *, target=None, runs=0, balls=0):
    opts=get_delivery_options(style,hand)
    pitch=normalise(pitch)
    spin=opts["is_spinner"]
    choices=([(v,None) for v in opts["deliveries"]] if spin else
             [(v,l) for v in opts["variations"] for l in opts["lengths"]])
    weights=[]
    for v,l in choices:
        w=1.0
        if not spin:
            if l=="Yorker":
                w*=1.6
            if pitch in ("Dry","Dusty") and v in ("Slower","Off Cutter","Leg Cutter","Knuckle"):
                w*=1.35
            if pitch in ("Bouncy","Hard") and l in ("Hard","Hit the Deck","Bouncer","Back of Length","Short of Length"):
                w*=1.25
            if pitch=="Green" and v in ("Seam Up","Cross Seam","Outswing","Inswing"):
                w*=1.2
        elif pitch in ("Dry","Dusty") and v in ("Off Break","Orthodox","Leg Break","Chinaman"):
            w*=1.2
        w/=1+.35*pattern(history,v,l)["strength"]
        weights.append(w)
    return random.choices(choices,weights=weights,k=1)[0]


def choose_shot(pitch, style, *, target=None, runs=0, balls=0):
    remaining=max(1,6-balls)
    need=(max(0,target-runs)/remaining if target is not None else 2.0)
    # Keep every scoring stroke possible. No blind mandatory Slog/Loft.
    weights={"Defend":.1,"Drive":2.1,"Cut":1.0,"Pull":1.0,
             "Flick":2.0,"Sweep":.8,"Loft":1.3,"Slog":.7}
    if is_spinner(style):
        weights["Sweep"]*=1.8
        weights["Pull"]*=.55
    if normalise(pitch) in ("Dry","Dusty"):
        weights["Flick"]*=1.3
        weights["Loft"]*=.8
    elif normalise(pitch) in ("Hard","Bouncy") and not is_spinner(style):
        weights["Pull"]*=1.25
    if target is not None and need<=1:
        weights["Flick"]*=2.0
        weights["Drive"]*=1.7
        weights["Loft"]*=.35
        weights["Slog"]*=.25
    elif need>=3:
        weights["Loft"]*=2.0
        weights["Slog"]*=2.5
        weights["Flick"]*=.6
    return random.choices(AVAILABLE_SHOTS,weights=[weights[s] for s in AVAILABLE_SHOTS],k=1)[0]
