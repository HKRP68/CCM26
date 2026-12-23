"""Captains for a five-day Test: who bowls, how to bat, when to declare.

They play both sides of ``/sim Test`` and suggest an attack to a real captain.
They see only what a captain could see: the score, the clock, the forecast, the
meters. Neither is told what the other has just chosen.
"""

from engine.sim import factors, outcome
from engine.sim.models import BallState
from services import fiveday_match as T
from services import fiveday_rules as D
from services import mtest_form as F
from services import mtest_match as M

#: How much of a fresh bowler's value a captain sees in one with nothing left,
#: before counting what tiredness does to the bowling: legs are needed tomorrow.
KEEP_LEGS = 0.55
#: A new ball is for the quicks: how a captain rates a spinner until it is
#: ``NEW_BALL_OVERS`` of a 90-over day old.
SPIN_WITH_THE_NEW_BALL, NEW_BALL_OVERS = 0.85, 10
#: The shakier batter's confidence, as the fielding captain reads it.
NEW_AT_THE_CREASE, WELL_SET = 38.0, 60.0


def _rng(state, *parts):
    clock = state["clock"]
    return T._rng(state, "captain", clock["day"], clock["pos"], state["innings_no"], *parts)


def _pace(state):
    return D.PACE[T.per_day(state)]


def overs_to_bowl_out(state, wickets=10):
    """Overs it usually takes to get this many wickets."""
    return wickets * _pace(state)["par"] / _pace(state)["rate"]


# ── in the field ─────────────────────────────────────────────────────

def bowler_scores(state):
    """``{roster id: how good a choice they are right now}``, best first.

    Threat over cost in these conditions against these two batters, discounted
    for tired legs. Around 1 is an average bowler.
    """
    view, x = state["view"], T.setting(state)
    where = T.conditions(state, x)
    ball = BallState(**view["ball"])
    if T.new_ball_due(view):
        ball = BallState(color=ball.color)
    pair = [x.bat[rid] for rid in T._pair_ids(view)]
    scores = {}
    for player in T.bowling_options(view):
        rid = T._id(player)
        bowler = x.bowl[rid]
        fs = factors.compose(where, ball, x.cfg, bowler=bowler)
        threat = 0.0
        for batter in pair:
            odds = outcome.bucket_multipliers(batter, bowler, fs, x.cfg, None, 1.0, "Test")
            threat += odds["Wicket"] * x.pitch[bowler.is_spin] / odds["Four"] ** 0.5 / 2
        legs = F.stamina(view, rid)
        for table, strength in F.tired_tables(state["fmt"], legs):
            threat *= 1 + (table["Wicket"] - 1) * strength
            threat /= (1 + (table["Four"] - 1) * strength) ** 0.5
        threat *= KEEP_LEGS + (1 - KEEP_LEGS) * legs / F.FULL
        threat *= 1 + (F.rhythm(view, rid) - F.NEUTRAL) / 400
        if bowler.is_spin and ball.overs_old < NEW_BALL_OVERS:
            threat *= SPIN_WITH_THE_NEW_BALL
        scores[rid] = threat
    return dict(sorted(scores.items(), key=lambda kv: -kv[1]))


def suggest_bowlers(state):
    """The two the captain should reach for, as roster ids."""
    scores, rng = bowler_scores(state), _rng(state, "bowlers")
    ranked = sorted(scores, key=lambda rid: -scores[rid] * rng.uniform(0.92, 1.08))
    return ranked[:2]


def bowling_plan(state, bowlers):
    """Slips in for a new batter, men back for two who are set."""
    view, x = state["view"], T.setting(state)
    nerves = min(F.confidence(view, rid) for rid in T._pair_ids(view))
    down, need = view["total_wickets"], _needed(state)
    legs = min(F.stamina(view, rid) for rid in bowlers)
    quick = all(not x.bowl[rid].is_spin for rid in bowlers)
    old = view["ball"]["overs_old"]
    if need is not None and need <= 4 * _pace(state)["par"] and down < 7:
        return "contain"
    if quick and legs > 75 and 20 < old < 60 and _rng(state, "plan").chance(0.35):
        return "bouncers"
    if nerves < NEW_AT_THE_CREASE or down >= 7:
        return "attack"
    if need is not None and T.overs_left(state) < overs_to_bowl_out(state, 10 - down):
        return "attack"                         # the draw is the enemy now
    if state["innings_no"] == 3 and M.lead(state) > 6 * _pace(state)["par"]:
        return "contain"                        # they are batting us out of it
    if nerves > WELL_SET or legs < 40:
        return "contain"
    return "attack" if old < 10 or T.new_ball_due(view) else "balanced"


def field(state):
    """``(bowlers, plan, new_ball)`` for the next spell."""
    pair = suggest_bowlers(state)
    return pair, bowling_plan(state, pair), T.new_ball_due(state["view"])


def enforce_follow_on(state):
    """Go again if the attack still has legs, or there is no time to waste."""
    leader = state["archive"][0]["bat"]
    legs = state["form"][leader].get("stamina") or {}
    regulars = sorted(legs.values())[:4] or [F.FULL]
    short = T.overs_left(state) < 2.2 * overs_to_bowl_out(state)
    return short or sum(regulars) / len(regulars) >= 42


# ── at the crease ────────────────────────────────────────────────────

def _needed(state):
    """Runs the last innings still needs, or ``None`` before it."""
    if state["innings_no"] != M.R.INNINGS:
        return None
    return max(0, M.target(state) - state["view"]["total_runs"])


def _lead_needed(state):
    """The lead that makes a declaration safe, for the time that is left."""
    pace, left = _pace(state), T.overs_left(state) - D.scaled(T.per_day(state), D.CHANGEOVER)
    return min(12.5 * pace["par"], max(5.5 * pace["par"], 0.96 * left * pace["rate"]))


def should_declare(state):
    if not T.can_declare(state) or not T.opening_of_spell(state):
        return False
    pace, view, left = _pace(state), state["view"], T.overs_left(state)
    if state["innings_no"] == 3:
        return (M.lead(state) >= _lead_needed(state)
                and left >= 0.6 * overs_to_bowl_out(state))
    if view["total_wickets"] < 5 and view["total_runs"] < 19 * pace["par"]:
        return False
    # Enough runs that more of them only waste the time needed to bowl twice.
    return M.lead(state) >= 16.5 * pace["par"] and left <= 3.8 * overs_to_bowl_out(state)


def tempo(state):
    view, pace = state["view"], _pace(state)
    down, need = view["total_wickets"], _needed(state)
    pair = T._pair_ids(view)
    calm = min(F.confidence(view, rid) for rid in pair)
    tail = T.setting(state).bat[pair[0]].technique < D.TAIL_FROM
    if need is not None:
        left = T.overs_left(state)
        rate = need / max(1, left)
        if rate <= 0.8 * pace["rate"]:
            return "steady"
        if down <= 5 and rate <= 1.30 * pace["rate"]:
            return "positive"
        if down <= 4 and rate <= 1.9 * pace["rate"]:
            return "attack"
        return "dig"                            # out of reach: bat for the draw
    if state["innings_no"] == 3 and M.lead(state) > 0:
        gap = _lead_needed(state) - M.lead(state)
        if gap <= 3 * pace["par"] or T.overs_left(state) < 1.7 * overs_to_bowl_out(state):
            return "attack" if down < 8 and gap < 1.5 * pace["par"] else "positive"
    if T.last_spell_of_day(state) and calm < 42:
        return "dig"
    if tail and down >= 8:
        return "positive"
    if view["ball"]["overs_old"] > 20 and calm >= (46 if _attack_is_tired(view) else 54):
        return "positive"
    return "steady"


def _attack_is_tired(view):
    legs = [F.stamina(view, rid) for rid in view["pair"]]
    return bool(legs) and min(legs) < F.TIRES_BELOW


def night_watch(state):
    return T.last_spell_of_day(state) and T.night_watchman(state["view"]) is not None


# ── a whole match ────────────────────────────────────────────────────

def step(state, log=None):
    """Whatever the match is waiting for, decided and played. Its report, if any."""
    if state["next_action"] == M.A_FOLLOW_ON:
        M.choose_follow_on(state, enforce_follow_on(state))
        return None
    if state["next_action"] == M.A_BREAK:
        T.start_innings(state)
        return None
    if should_declare(state):
        return T.declare(state)
    T.set_field(state, *field(state))
    return T.play_spell(state, tempo(state), night_watch=night_watch(state), log=log)


def play_out(state, log=None):
    """Play to a result. Yields every report on the way."""
    while not M.is_completed(state):
        report = step(state, log)
        if report:
            yield report
