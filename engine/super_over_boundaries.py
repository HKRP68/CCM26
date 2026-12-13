"""V3 Super Over boundary intent. Normalized percentage-point transfers only.

60% is a reference conditional boundary target for a suitable attack, not a
guaranteed outcome or an observed aggregate. Keep the entire V2 distribution
for poor/defensive strokes; retain wickets/extras and positive alternatives.
"""
from engine.pitch_registry import normalise

VERSION = "so-tactics-v3"
REFERENCE_BOUNDARY = 60.0
PITCH_SHIFT = {"Dusty":-10,"Green":-9,"Dry":-8,"Bouncy":-4,
               "Even":0,"Hard":4,"Flat":6,"Dead":8}
SHOT_SHIFT = {"Drive":0,"Pull":0,"Loft":0,"Slog":0,
              "Cut":-5,"Sweep":-5,"Flick":-10}
DUEL_SHIFT = {"beaten":-14,"contained":0,"punished":8,"scrappy":-7}
# Share of NEW boundary mass allocated to sixes; retain original four/six
# weights, so the existing card power and shot modifiers still matter.
SIX_SHARE = {"Drive":.35,"Pull":.50,"Loft":.58,"Slog":.62,
             "Cut":.25,"Sweep":.38,"Flick":.25}
DONOR_CAP = {"dot":.85,"1":.78,"2":.65}


def apply(probs, *, shot, pitch, tactical_score, bat_rating, bowl_rating,
          duel_state=None, free_hit=False, reference=None):
    """Raise combined 4/6 sampling weight toward a conditional target.

    Probs are already normalized to 100. Do not normalize again or modify
    wicket/extra/triple mass. All changes transfer existing in-play mass.
    Poor fit (<= -.75), unknown context and defence are exact no-ops.

    ``reference`` overrides the conditional boundary anchor (percentage points)
    for callers that tune the aggression of the layer — HitFest passes 70.
    ``None`` keeps the shared Super Over default so that behaviour is unchanged.
    """
    anchor=REFERENCE_BOUNDARY if reference is None else float(reference)
    before=probs["4"]+probs["6"]
    info=dict(version=VERSION,reference=anchor,
              before=round(before,5),after=round(before,5),
              target=None,fitFactor=0.0,transfer=0.0,
              donors={k:0.0 for k in DONOR_CAP},addedFour=0.0,addedSix=0.0)
    if shot not in SHOT_SHIFT or tactical_score is None:
        return info
    fit=max(0.0,min(1.0,(float(tactical_score)+.75)/1.5))
    gap=max(-10.0,min(10.0,(float(bat_rating)-float(bowl_rating))*.45))
    target=max(30.0,min(80.0,anchor+PITCH_SHIFT[normalise(pitch)]
                       +SHOT_SHIFT[shot]+DUEL_SHIFT.get(duel_state,0)+gap
                       +(5.0 if free_hit else 0.0)))
    # Fit interpolates the lift, not the existing V2 distribution.
    requested=max(0.0,target-before)*fit
    caps={k:probs[k]*v for k,v in DONOR_CAP.items()}
    available=sum(caps.values())
    moved=min(requested,available)
    info.update(target=round(target,5),fitFactor=round(fit,5))
    if moved<=0 or available<=0:
        return info
    for k,c in caps.items():
        delta=moved*c/available
        probs[k]-=delta
        info["donors"][k]=round(delta,5)
    # A stronger batter receives a modest larger six share of new mass;
    # weaker batters retain more four weight. No change to existing 4:6 mass.
    share=max(.15,min(.75,SIX_SHARE[shot]+max(-.10,min(.10,
                      (float(bat_rating)-float(bowl_rating))*.004))))
    six=moved*share
    four=moved-six
    probs["4"]+=four
    probs["6"]+=six
    info.update(after=round(probs["4"]+probs["6"],5),
                transfer=round(moved,5),addedFour=round(four,5),addedSix=round(six,5))
    return info
