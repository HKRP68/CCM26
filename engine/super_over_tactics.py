"""Bounded cricket-specific ball x bat interaction for manual tournament SO.

All scores are design priors, not fitted probabilities or a deterministic
shot answer key. A line/actual bounce/release execution is not provided by the
Telegram picker: never assume off-stump width, a specific landing point, or a
perfectly executed delivery. Existing engine owns pitch main effects, rating
duels, shot main effects, traits, fielding, extras, pressure and repeat penalty.
This layer owns ONLY the conditional suitability of the accepted shot.
"""
from engine.pitch_registry import normalise
from services.bowling_service import AVAILABLE_SHOTS, get_delivery_options

VERSION = "so-tactics-v1"
SCORING = ("dot", "1", "2", "3", "4", "6", "W")
ALL_OUTCOMES = SCORING + ("wide", "noball", "legbye")

# Order exactly matches the eight existing Telegram shots. No new UI choices.
SHOTS = ("Defend", "Drive", "Cut", "Pull", "Flick", "Sweep", "Loft", "Slog")

# Relative fit, not a run outcome. A wide yorker cannot be assumed because
# line is not a selected input. Cut vs short length is conditional on room.
PACE_LENGTH = {
    "Yorker":          (2,-1,-3,-3, 0,-2,-2,-3),
    "Full":            (1, 3,-2,-2, 2,-1, 2, 1),
    "Good":            (2, 0, 0,-1, 0,-1,-1,-2),
    "Hard":            (1,-1, 1, 1,-1,-2,-1,-1),
    "Back of Length":  (1,-1, 2, 1,-1,-2,-1,-1),
    "Short of Length": (1,-1, 1, 2,-1,-2,-1,-1),
    "Hit the Deck":    (1,-2, 1, 2,-1,-2,-2,-1),
    "Bouncer":         (0,-3, 0, 2,-3,-3,-2,-1),
}
LENGTH_ALIAS = {"Good Length":"Good", "Full Length":"Full"}

# Variation-dependent corrections are smaller than length fit. They describe
# timing/control or playing with movement, not the independent bowling threat.
PACE_VARIATION = {
    "Outswing":      (0,-.35,-.2,0,-.5,-.2,-.4,-.5),
    "Inswing":       (0,0,-.5,0,.35,-.3,-.3,-.5),
    "Reverse Swing": (0,-.3,-.4,0,-.3,-.4,-.5,-.6),
    "Seam Up":       (0,-.15,0,0,0,-.2,-.25,-.35),
    "Slower":        (0,.1,.1,-.4,.15,0,-.5,-.6),
    "Leg Cutter":    (0,-.1,.1,-.2,.1,0,-.4,-.5),
    "Off Cutter":    (0,-.1,-.1,-.2,.1,0,-.4,-.5),
    "Knuckle":       (0,.15,0,-.35,.15,0,-.5,-.6),
    "Cross Seam":    (0,-.2,0,-.15,0,-.15,-.3,-.4),
}
# Spin picker supplies a delivery only, not a length. These are modest
# expected fits across unknown lengths; not all spin balls are sweepable.
SPIN_DELIVERY = {
    "Off Break":   (1,1,0,0,1,1,0,-1),
    "Orthodox":    (1,1,0,0,1,1,0,-1),
    "Leg Break":   (1,1,0,0,0,1,0,-1),
    "Chinaman":    (1,1,0,0,1,1,0,-1),
    "Doosra":      (1,0,-1,-1,0,0,-1,-2),
    "Googly":      (1,0,-1,-1,0,0,-1,-2),
    "Wrong'un":    (1,0,-1,-1,0,0,-1,-2),
    "Arm Ball":    (2,1,-1,-1,1,-1,0,-2),
    "Carrom Ball": (1,0,-1,-1,0,0,-1,-2),
    "Top Spinner": (1,0,0,0,-1,-1,-1,-2),
    "Backspinner": (1,1,-1,-1,1,0,0,-2),
    "Flipper":     (2,0,-2,-2,0,-1,-1,-2),
    "Slider":      (1,1,-1,-1,1,0,-1,-2),
    "Teesra":      (1,0,-1,-1,0,0,-1,-2),
    "Surprise":    (0,0,0,0,0,0,0,0),  # no hidden actual delivery is recorded
}
PACE_NOTE = {
    "Yorker":"Very little hitting arc at the toes; straight-bat contact is safer.",
    "Full":"Fuller length offers the front-foot drive or a controlled loft if in reach.",
    "Good":"Good length restricts the swing arc; wait for the ball rather than force it.",
    "Hard":"Hard length tends to cramp front-foot strokes and rewards back-foot control.",
    "Back of Length":"Back-of-length contact can suit the cut or pull if there is room.",
    "Short of Length":"Short-of-length contact favours back-foot timing rather than a full drive.",
    "Hit the Deck":"A deck-hitting ball rises or holds; horizontal-bat contact is conditional.",
    "Bouncer":"Rising short ball suits a controlled pull; steep bounce still brings top-edge risk.",
}
VAR_NOTE = {
    "Outswing":"Movement away can expose the outside edge; exact line is unknown.",
    "Inswing":"Movement in can cramp cross-bat shots; exact line is unknown.",
    "Reverse Swing":"Late movement can beat a committed swing; its direction is not specified.",
    "Seam Up":"Seam movement can disrupt contact, especially on a grassy surface.",
    "Slower":"Pace taken off demands patience; early swings can miscue.",
    "Leg Cutter":"Cut off the surface can disrupt timing; grip matters.",
    "Off Cutter":"Cut off the surface can disrupt timing; grip matters.",
    "Knuckle":"Disguised pace change can draw an early swing.",
    "Cross Seam":"Uncertain seam contact can vary bounce and timing.",
}
SPIN_NOTE = {
    "Off Break":"Conventional finger spin; sweep or work with the turn when length permits.",
    "Orthodox":"Left-arm finger spin; play late and allow for the turn.",
    "Leg Break":"Wrist spin can take the edge or create a scoring angle.",
    "Chinaman":"Left-arm wrist spin changes the angle; read the turn.",
    "Googly":"Wrong-way wrist spin can defeat a premeditated cross-bat swing.",
    "Wrong'un":"Wrong-way wrist spin can defeat a premeditated cross-bat swing.",
    "Doosra":"Wrong-way finger spin makes early commitment risky.",
    "Arm Ball":"Straighter skidding ball threatens the stumps; use a straight bat.",
    "Carrom Ball":"Flicked release can turn either way or skid; don't assume direction.",
    "Top Spinner":"Overspin can bring dip and extra bounce; sweeping is less forgiving.",
    "Backspinner":"A ball that can skid lower; play late and keep the bat straight.",
    "Flipper":"Low-skidding wrist-spin variation makes pulling and cutting risky.",
    "Slider":"Straighter or skidding variation; wait for contact.",
    "Teesra":"Disguised variation; exact movement is not represented by the picker.",
    "Surprise":"Unspecified variation; no precise delivery suitability is inferred.",
}

SHOT_NOTE = {
    "Defend":"Use a compact bat face; survival and scoring are different goals.",
    "Drive":"Front-foot contact works best when the ball is within the hitting arc.",
    "Cut":"Wait for width and usable bounce; neither is guaranteed by the picker.",
    "Pull":"Control the horizontal swing; chest-high bounce can still cause a top edge.",
    "Flick":"Meet the ball late and work with the angle; do not assume leg-stump line.",
    "Sweep":"Read the length and turn before getting low; skid can beat the sweep.",
    "Loft":"Hit through the available arc; mistiming can bring deep fielders into play.",
    "Slog":"Large hitting arc trades control for power; movement and length changes matter.",
}

def _idx(shot):
    return SHOTS.index(shot) if shot in SHOTS else None


def _hand(hand):
    value = str(hand or "").lower()
    return "R" if value.startswith("r") else "L" if value.startswith("l") else None


def _spin_turn(variation, bowl_hand, bat_hand):
    # Conventional off break turns into a same-handed batter; leg break
    # turns away. The named wrong-way variations reverse that direction.
    a,b = _hand(bowl_hand),_hand(bat_hand)
    if a is None or b is None:
        return None
    into_same = {"Off Break":True,"Orthodox":True,"Doosra":False,
                 "Leg Break":False,"Chinaman":False,
                 "Googly":True,"Wrong'un":True}
    if variation not in into_same:
        return None
    into = into_same[variation] == (a == b)
    return "in" if into else "away"


def _cutter_turn(variation,bowl_hand,bat_hand):
    a,b=_hand(bowl_hand),_hand(bat_hand)
    if a is None or b is None or variation not in ("Off Cutter","Leg Cutter"):
        return None
    into=(variation=="Off Cutter")== (a==b)
    return "in" if into else "away"


def _pitch_fit(pitch, spin, variation, length, shot):
    """Residual pitch x delivery x shot effect (NOT pitch or bowler main effect)."""
    aerial = shot in ("Loft","Slog")
    timing = shot in ("Drive","Cut","Pull","Flick")
    pace_off = variation in ("Slower","Leg Cutter","Off Cutter","Knuckle")
    short = length in ("Hard","Back of Length","Short of Length","Hit the Deck","Bouncer")
    if pitch == "Dusty":
        if spin and variation != "Surprise":
            if variation in ("Googly","Wrong'un","Doosra") and aerial:
                return -.70,"Wrong-way turn on a dusty surface punishes a premeditated swing."
            if variation in ("Flipper","Arm Ball","Backspinner","Slider") and shot=="Sweep":
                return -.40,"A straighter or skidding variation may stay low instead of turning as expected."
            if shot in ("Sweep","Flick") and variation not in ("Top Spinner","Flipper","Arm Ball"):
                return .45,"Dusty turn: controlled rotation can use the grip."
            if aerial or shot in ("Cut","Pull"):
                return -.55,"Dusty turn: hitting across uncertain grip is less forgiving."
        if pace_off and (aerial or shot=="Pull"):
            return -.50,"Cutters can grip on the dusty surface and hold up the swing."
    elif pitch == "Dry":
        if spin and variation != "Surprise":
            if variation in ("Flipper","Backspinner","Slider","Arm Ball") and shot in ("Pull","Cut","Sweep"):
                return -.45,"Low bounce and skid make a horizontal-bat stroke less forgiving."
            if shot in ("Sweep","Flick") and variation not in ("Top Spinner","Flipper","Arm Ball"):
                return .30,"Slow grip rewards controlled contact and placement."
            if aerial:
                return -.45,"Slow bounce makes a premeditated loft harder to time."
        if pace_off and (aerial or shot=="Pull"):
            return -.45,"Pace-off deliveries can sit in the dry pitch."
        if short and shot in ("Cut","Pull"):
            return -.35,"Low, slow bounce reduces the margin for horizontal-bat shots."
    elif pitch == "Green":
        if not spin and variation in ("Seam Up","Cross Seam") and length != "Yorker":
            if shot in ("Drive","Loft","Slog"):
                return -.55,"Grass can help seam movement; hitting on the up is riskier."
            if shot=="Defend":
                return .25,"Late straight-bat contact allows for seam movement."
        if not spin and variation in ("Outswing","Inswing","Reverse Swing") and aerial:
            return -.20,"Movement makes a committed aerial stroke less forgiving."
    elif pitch == "Bouncy":
        if not spin and short:
            if shot=="Pull":
                return -.40 if length=="Bouncer" else .25, "Steep bounce brings top-edge risk on a bouncer; controlled shorter lengths can carry."
            if shot=="Cut":
                return .20 if length!="Bouncer" else -.20,"True carry helps a cut only when the ball offers room."
            if shot in ("Drive","Flick","Sweep","Loft"):
                return -.55,"Extra bounce makes front-foot or low-contact strokes harder."
        if spin and variation=="Top Spinner" and shot in ("Sweep","Pull","Loft"):
            return -.45,"Overspin plus carry increases dip and bounce uncertainty."
    elif pitch == "Even":
        pass
    elif pitch == "Hard":
        if spin and variation=="Top Spinner" and shot in ("Sweep","Pull"):
            return -.25,"True bounce amplifies an overspun ball's rise."
        if not spin and not pace_off and ((length=="Full" and shot in ("Drive","Loft")) or
                                          (short and length!="Bouncer" and shot in ("Cut","Pull"))):
            return .40,"True carry rewards a well-matched front- or back-foot stroke."
    elif pitch == "Flat":
        if spin and variation in ("Off Break","Orthodox","Leg Break","Chinaman") and shot=="Drive":
            return .20,"Even bounce can make a correctly read conventional spin ball easier to drive."
        if not spin and not pace_off and length=="Full" and (timing or aerial):
            return .30,"Even bounce helps a properly matched fuller-length stroke."
        if pace_off and aerial:
            return -.20,"Disguise and pace change still matter on a flat track."
    elif pitch == "Dead":
        if spin and variation in ("Off Break","Orthodox","Leg Break","Chinaman") and shot in ("Drive","Loft"):
            return .20,"Limited surface turn makes a properly read stroke easier; release still matters."
        if not spin and not pace_off and length=="Full" and shot in ("Drive","Loft","Flick"):
            return .30,"Minimal deviation helps clean contact on fuller balls."
        if short and shot in ("Cut","Pull"):
            return -.20,"Limited carry can make a horizontal-bat stroke reach the ball late."
        if pace_off and aerial:
            return -.25,"The batter must generate pace on a dead surface."
    return 0,None


def evaluate(*, shot, variation, length, pitch, bowl_style, bowl_hand, bat_hand):
    """Return conditional shot fit for a registered input; unknowns are neutral."""
    i = _idx(shot)
    if i is None:
        return None
    opts=get_delivery_options(bowl_style,bowl_hand)
    spin=opts["is_spinner"]
    pitch=normalise(pitch)
    variation=str(variation or "").removesuffix(" (Surprise)")
    if spin:
        if variation not in opts["deliveries"] or variation not in SPIN_DELIVERY:
            return None
        if length not in (None,"","N/A"):
            return None  # do not invent a spin length
        score=SPIN_DELIVERY[variation][i]
        reasons=[SPIN_NOTE[variation]]
        turn=_spin_turn(variation,bowl_hand,bat_hand)
        if turn=="in" and shot=="Flick":
            score+=.35; reasons.append("Conventional turn into the batter can suit leg-side placement.")
        elif turn=="away" and shot=="Flick":
            score-=.40; reasons.append("Working against expected turn away can expose the edge.")
        elif turn=="away" and shot=="Drive":
            score+=.15; reasons.append("A late straight-bat drive can follow the expected turn if the length allows.")
        elif turn=="away" and shot=="Slog":
            score-=.35; reasons.append("Slogging across expected turn away increases miscue risk.")
        family=None
    else:
        if variation not in opts["variations"] or length not in opts["lengths"]:
            return None
        family=LENGTH_ALIAS.get(length,length)
        if family not in PACE_LENGTH or variation not in PACE_VARIATION:
            return None
        score=PACE_LENGTH[family][i]
        reasons=[PACE_NOTE[family], VAR_NOTE[variation]]
        # For a precise yorker, short-ball or change-up length dominates the
        # modest movement correction. No assumed line or handed swing.
        scale=.55 if family in ("Yorker","Bouncer") else 1.0
        score+=scale*PACE_VARIATION[variation][i]
        turn=None
        cutter=_cutter_turn(variation,bowl_hand,bat_hand)
        if cutter=="in" and shot=="Flick":
            score+=.20*scale
            reasons.append("Expected cutter movement in can suit late leg-side contact.")
        elif cutter=="away" and shot in ("Flick","Slog"):
            score-=.25*scale
            reasons.append("Hitting across expected cutter movement away can expose the edge.")
    delta,note=_pitch_fit(pitch,spin,variation,family,shot)
    score=max(-3.0,min(3.0,score+delta))
    if note:
        reasons.append(note)
    if variation=="Surprise":
        score=0.0
    elif score:
        reasons.append(SHOT_NOTE[shot])
    return dict(version=VERSION,score=round(score,3),
                quality="favourable" if score>=.75 else "risky" if score<=-.75 else "mixed",
                pitch=pitch,variation=variation,length=length,shot=shot,
                expected_spin_turn=turn,reasons=reasons)


def apply(probs, *, shot, variation, length, pitch, bowl_style, bowl_hand, bat_hand,
          free_hit=False):
    """Reshape normalized in-play probabilities, keeping extras mass identical.

    No random draws, no forced outcomes, no global score boosts. Ratings and
    existing free-hit rules stay owned by the base engine. Keep W mass exactly
    on a free hit so the shot layer cannot manufacture legal dismissal risk.
    """
    info=evaluate(shot=shot,variation=variation,length=length,pitch=pitch,
                  bowl_style=bowl_style,bowl_hand=bowl_hand,bat_hand=bat_hand)
    if info is None:
        return None
    score=info["score"]
    before={k:float(probs[k]) for k in ALL_OUTCOMES}
    keys=[k for k in SCORING if not (free_hit and k=="W")]
    # Defend is a survival choice, not a way to receive more boundary weight.
    # Transfer wicket mass to blocks/rotation and back; a free-hit block has
    # no extra dismissal benefit. Preserve the existing boundary weights.
    if shot=="Defend" and not free_hit:
        if score>=0:
            move=before["W"]*.085*score
            probs["W"]-=move
            probs["dot"]+=move*.70
            probs["1"]+=move*.30
        else:
            move=(before["dot"]+before["1"])*.025*(-score)
            denom=before["dot"]+before["1"]
            if denom:
                probs["dot"]-=move*before["dot"]/denom
                probs["1"]-=move*before["1"]/denom
                probs["W"]+=move
    elif shot!="Defend" and score:
        if shot=="Flick":
            slopes={"dot":-.060,"1":.045,"2":.045,"3":0,"4":.045,"6":.035,"W":-.085}
        elif shot in ("Loft","Slog"):
            slopes={"dot":-.065,"1":.005,"2":.015,"3":0,"4":.070,"6":.085,"W":-.085}
        else:
            slopes={"dot":-.065,"1":.020,"2":.035,"3":0,"4":.075,"6":.075,"W":-.085}
        total=sum(before[k] for k in keys)
        for k in keys:
            probs[k]=before[k]*(1+slopes[k]*score)
        after=sum(probs[k] for k in keys)
        if after>0:
            for k in keys:
                probs[k]*=total/after
    info["pre"]={k:round(before[k],5) for k in ALL_OUTCOMES}
    info["post"]={k:round(float(probs[k]),5) for k in ALL_OUTCOMES}
    return info
