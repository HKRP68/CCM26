"""The ISPL street-cricket engine: how one ball of a ten-over match is decided.

ISPL used to be bowled by the shared T20 engine with the special overs added on
top. That made it a T20 innings cut in half: about three wickets fell in ten
overs, nobody was ever bowled out, and the tape ball, the 50-50 over and the
power play barely changed how an over was played. This module is ISPL's own
model, built for sixty balls, and no other format uses it.

What decides a ball, in order:

1. the phase and the surface, for pace or spin;
2. the batter against the bowler;
3. both captains' approaches, what each does to the other, and how readable a
   side has become by repeating itself;
4. the batter's own innings: new at the crease, settled, or tiring;
5. the special over: tape ball, batting power play, 50-50;
6. the match situation. A side that needs runs takes more risk, which brings
   more boundaries AND more wickets. A side that is cruising takes less. The
   field answers as well, going back when a side is being hit and coming in when
   it is not, whichever side that is.

Nothing here knows who ought to win. Every situational effect is a trade
between runs and wickets, applied to whichever side is batting, and the result
is whatever the balls add up to.

The same model answers two more questions, so they can never disagree with the
match being played: :func:`chase_win_probability` (the chance on the cards) and
:func:`payoffs` (what the AI captain weighs an over on).

Everything is pure. Callers pass a :class:`Ball`; the random stream is theirs.
"""

import functools
import math
import random as _random
from dataclasses import dataclass, replace

from services import impact_player
from services import ispl_rules as R

#: Stored on the match when it is created. A match without it was started on
#: the shared engine and is finished there, so an update never changes a match
#: half-way through.
VERSION = "street-1"

OUTCOMES = ("Dot", "Single", "Double", "Three", "Four", "Six", "Wicket", "Extras")
RUNS = {"Dot": 0, "Single": 1, "Double": 2, "Three": 3, "Four": 4, "Six": 6,
        "Wicket": 0, "Extras": 1}

BAT_KEYS = ("defensive", "rotate", "balanced", "aggressive", "ultra")
BOWL_KEYS = ("defensive", "balanced", "mixed", "variation", "aggressive")

# ── 1. A normal ball between equal players, by phase ──────────────────────
BASE = {
    "powerplay": {"Dot": .300, "Single": .290, "Double": .055, "Three": .005,
                  "Four": .158, "Six": .078, "Wicket": .056, "Extras": .050},
    "middle": {"Dot": .262, "Single": .340, "Double": .070, "Three": .005,
               "Four": .122, "Six": .088, "Wicket": .056, "Extras": .048},
    "death": {"Dot": .245, "Single": .290, "Double": .075, "Three": .005,
              "Four": .125, "Six": .118, "Wicket": .078, "Extras": .045},
}

#: Surface: (scoring, wickets for pace, wickets for spin).
PITCHES = {
    "Even": (1.00, 1.00, 1.00), "Hard": (1.05, 1.00, .94),
    "Flat": (1.10, .90, .90), "Dead": (1.06, .88, .92),
    "Green": (.93, 1.20, .92), "Bouncy": (1.00, 1.12, .92),
    "Dusty": (.92, .92, 1.22), "Dry": (.95, .96, 1.14),
}

# ── 2. Batter against bowler (per 20 rating points) ───────────────────────
SKILL_BOUNDARY = .20
SKILL_WICKET = .27
SKILL_DOT = .12
SKILL_LIMIT = 2.2
PART_TIMER = {"Four": 1.12, "Six": 1.15, "Wicket": .85, "Extras": 1.2}

# ── 3. The captains ───────────────────────────────────────────────────────
BAT_APPROACH = {
    "defensive": {"Dot": 1.25, "Single": 1.20, "Four": .66, "Six": .35, "Wicket": .52},
    "rotate": {"Dot": .84, "Single": 1.28, "Double": 1.35, "Three": 1.2,
               "Four": .84, "Six": .55, "Wicket": .74},
    "balanced": {},
    "aggressive": {"Single": .88, "Double": .92, "Four": 1.13, "Six": 1.24,
                   "Wicket": 1.24},
    "ultra": {"Dot": 1.03, "Single": .70, "Double": .75, "Four": 1.20,
              "Six": 1.52, "Wicket": 1.58},
}
BOWL_APPROACH = {
    "defensive": {"Dot": 1.02, "Single": 1.14, "Four": .84, "Six": .82, "Wicket": .80},
    "balanced": {},
    "mixed": {"Dot": 1.05, "Four": .95, "Six": .90, "Wicket": .95},
    "variation": {"Dot": 1.08, "Four": .97, "Six": .94, "Wicket": 1.04, "Extras": 1.35},
    "aggressive": {"Dot": 1.10, "Single": .88, "Four": 1.14, "Six": 1.10, "Wicket": 1.30},
}
#: Who has out-thought whom, from the batting side's view (-1 to 1).
MATCHUP = {
    #               defensive balanced mixed variation aggressive
    "defensive": (-.4, .0, -.2, .3, .7),
    "rotate": (.0, .0, .8, .4, -.6),
    "balanced": (.0, .0, -.2, .4, .0),
    "aggressive": (.3, .1, -.4, -.5, .5),
    "ultra": (.7, .2, -.4, -.9, .0),
}
MATCHUP_BOUNDARY = .16
MATCHUP_WICKET = .24
#: Each over beyond the second with the same plan gives this much away.
READABLE_STEP = .30
READABLE_LIMIT = .90

# ── 5. The special overs ──────────────────────────────────────────────────
#: The tape ball hurries off the pitch. In a pace bowler's hand that is a real
#: weapon; a spinner only makes it easier to hit.
TAPE = {
    "pace": {"Dot": 1.12, "Single": .90, "Double": .85, "Six": 1.10,
             "Wicket": 1.32, "Extras": 1.30},
    "spin": {"Single": .92, "Four": 1.10, "Six": 1.22, "Wicket": 1.05, "Extras": 1.15},
}
BATTING_PP = {"Dot": .95, "Single": .90, "Four": 1.32, "Six": 1.14, "Wicket": 1.08}
#: The street is watching: both sides go for it in a 50-50 over.
FIFTY50 = {"Dot": .88, "Four": 1.34, "Six": 1.55, "Wicket": 1.18}

# ── 6. The match situation ────────────────────────────────────────────────
#: One unit of risk, in either direction.
RISK = {"Dot": .06, "Single": -.34, "Double": -.30, "Four": .28, "Six": .52, "Wicket": .60}
RISK_LIMIT = 1.0
RISK_FLOOR = -.90
#: Runs a ball a side can score without pushing.
COMFORT = 1.72
#: The field answers the last twelve balls: it goes back when a side is being
#: hit and comes in when it is not. Either way the next over is a fresh contest.
FIELD = {"Four": -.32, "Six": -.32, "Single": .10, "Wicket": .20}

WICKET_FLOOR, WICKET_CAP = .012, .26

# ── Nine street runs ──────────────────────────────────────────────────────
NINE_BASE = .05
NINE_POWER = .06
NINE_INTENT = {"aggressive": .02, "ultra": .05}
NINE_TAPE = .03
NINE_CAP = .18


@dataclass(frozen=True)
class Ball:
    """One delivery, as the engine sees it. Ratings already carry the
    tennis-ball adjustment of ``ispl_rules.apply_street_ratings``."""
    bat: float = 80.0
    bowl: float = 80.0
    family: str = "pace"            # "pace", "spin" or "" when unknown
    part_timer: bool = False
    bat_app: str = "balanced"
    bowl_app: str = "balanced"
    bat_repeat: int = 1             # overs in a row on this plan, this one included
    bowl_repeat: int = 1
    bowled: int = 0                 # legal balls gone in the innings
    balls: int = 60                 # legal balls in the innings
    wickets: int = 0
    wicket_limit: int = 10
    faced: int = 0                  # balls this batter has faced
    need: int = None                # runs still required, chasing only
    pitch: str = "Even"
    tape: bool = False
    batting_pp: bool = False
    f50_need: int = None            # runs still wanted in a 50-50 over
    f50_left: int = 6
    free_hit: bool = False
    fielding: float = None
    heat: float = 0.0               # last twelve balls against par, -1 to 1

    @property
    def left(self):
        return max(0, self.balls - self.bowled)

    @property
    def phase(self):
        over = self.bowled // 6 + 1
        if over <= R.BOWLING_PP_OVERS[1]:
            return "powerplay"
        return "death" if self.left <= 12 else "middle"


def is_live(state):
    """Is this match bowled by the street engine?"""
    return bool(R.is_ispl(state) and (state or {}).get("street_engine")
                and not state.get("official_event"))


# ── The model ─────────────────────────────────────────────────────────────

def _scale(weights, factors, power=1.0):
    for key, factor in factors.items():
        weights[key] *= factor if power == 1.0 else factor ** power


def matchup(ball):
    """How far the batting captain has out-thought the bowling captain."""
    row = MATCHUP.get(ball.bat_app, MATCHUP["balanced"])
    column = BOWL_KEYS.index(ball.bowl_app) if ball.bowl_app in BOWL_KEYS else 1

    def readable(repeat):
        return min(READABLE_LIMIT, READABLE_STEP * max(0, int(repeat or 0) - 2))

    return row[column] - readable(ball.bat_repeat) + readable(ball.bowl_repeat)


def risk(ball):
    """How hard the situation makes this side swing, -0.9 to 1.0.

    Setting a total, it follows the wickets left against the balls left: a side
    with batting to spare late on goes for it, and one that has lost early
    wickets rebuilds. Chasing, it follows the rate needed. In a 50-50 over the
    batters also push for the target until they have it.
    """
    left = max(1, ball.left)
    hand = max(0, ball.wicket_limit - ball.wickets)
    spare = hand / 10.0 - .28 - .72 * left / 60.0
    if ball.need is None:
        push = 1.45 * spare
    else:
        rate = max(0.0, ball.need) / left
        push = 1.30 * (rate - COMFORT) + .45 * spare
        if hand <= 2 and rate < 2.0:
            push -= .25
    if ball.f50_need is not None and ball.f50_need > 0:
        rate = ball.f50_need / max(1, ball.f50_left)
        # A target already gone is not worth a wicket.
        push += .0 if rate > 7 else max(0.0, min(.55, .30 * (rate - 1.6)))
    return max(RISK_FLOOR, min(RISK_LIMIT, push))


def weights(ball, hooks=()):
    """The chance of each outcome for this ball, adding up to one.

    ``hooks`` are the shared per-ball layers that still apply to a street match
    (player traits, weather, tournament captaincy, sledges). Each takes and
    returns a dict of weights.
    """
    w = dict(BASE[ball.phase])
    scoring, pace, spin = PITCHES.get(ball.pitch, PITCHES["Even"])
    w["Four"] *= scoring
    w["Six"] *= scoring
    w["Wicket"] *= spin if ball.family == "spin" else pace

    skill = max(-SKILL_LIMIT, min(SKILL_LIMIT, (ball.bat - ball.bowl) / 20.0))
    boundary, wicket = math.exp(SKILL_BOUNDARY * skill), math.exp(-SKILL_WICKET * skill)
    w["Four"] *= boundary
    w["Six"] *= boundary
    w["Wicket"] *= wicket
    w["Dot"] *= math.exp(-SKILL_DOT * skill)
    if ball.part_timer:
        _scale(w, PART_TIMER)

    _scale(w, BAT_APPROACH.get(ball.bat_app, {}))
    _scale(w, BOWL_APPROACH.get(ball.bowl_app, {}))
    edge = matchup(ball)
    w["Four"] *= math.exp(MATCHUP_BOUNDARY * edge)
    w["Six"] *= math.exp(MATCHUP_BOUNDARY * edge)
    w["Wicket"] *= math.exp(-MATCHUP_WICKET * edge)

    if ball.faced < 3:              # new at the crease
        _scale(w, {"Dot": 1.12, "Four": .82, "Six": .72, "Wicket": 1.18})
    elif 10 <= ball.faced < 28:     # seeing it well
        _scale(w, {"Dot": .94, "Four": 1.06, "Six": 1.08, "Wicket": .93})
    elif ball.faced >= 28:          # tired arms: half the innings on their own
        _scale(w, {"Single": 1.05, "Six": .96, "Wicket": 1.18})

    if ball.tape:
        _scale(w, TAPE["spin" if ball.family == "spin" else "pace"])
    if ball.batting_pp:
        _scale(w, BATTING_PP)
    if ball.f50_need is not None:
        _scale(w, FIFTY50)

    push = risk(ball)
    for key, slope in RISK.items():
        w[key] *= math.exp(slope * push)
    for key, slope in FIELD.items():
        w[key] *= math.exp(slope * ball.heat)

    for hook in hooks:
        if hook is not None:
            w = hook(dict(w)) or w

    if ball.free_hit:               # only a run out can dismiss
        _scale(w, {"Four": 1.15, "Six": 1.20, "Wicket": .08})
        total = sum(w.values())
        return {k: v / total for k, v in w.items()}
    # Hooks and extreme match-ups stay inside what a real over can hold.
    total = sum(w.values())
    out = max(WICKET_FLOOR, min(WICKET_CAP, w["Wicket"] / total))
    rest = total - w["Wicket"]
    return {k: (out if k == "Wicket" else v / rest * (1.0 - out)) for k, v in w.items()}


def heat(runs, balls):
    """How hot the batting has been: ``runs`` off the last ``balls`` balls."""
    return max(-1.0, min(1.0, (runs - 1.8 * balls) / 12.0)) if balls else 0.0


def nine_chance(ball):
    """The chance that a six clears the fence and lands in the crowd (§59c)."""
    power = max(0.0, min(1.0, (ball.bat - 60.0) / 30.0))
    return min(NINE_CAP, NINE_BASE + NINE_POWER * power
               + NINE_INTENT.get(ball.bat_app, 0.0) + (NINE_TAPE if ball.tape else 0.0))


# ── Bowling the ball ──────────────────────────────────────────────────────

_LINES = {
    "Dot": ("Beaten! Too quick off the deck.", "Straight to the fielder.",
            "Nothing doing off that one."),
    "Single": ("Tapped into the gap for one.", "Quick single, good running."),
    "Double": ("Pushed hard and they come back for two.",),
    "Three": ("Pulled up just short of the rope, three taken.",),
    "Four": ("Races away through the gap!", "Cracked to the fence!"),
    "Six": ("Launched over the rope!", "That is a massive hit!"),
    "Nine": ("INTO THE CROWD! Nine street runs!", "Gone! The crowd has it. NINE!"),
    "Wicket": ("Out! The street goes wild!", "Gone! Big wicket."),
}


def bowl(ball, rng=None, *, hooks=(), bowling_type=""):
    """Bowl one ball. Returns the same outcome dict as the shared engine
    (``engine.ball_outcome.calculate_outcome``), plus ``nine_run``."""
    rng = rng if rng is not None else _random
    table = weights(ball, hooks)
    chosen = rng.choices(list(table), weights=list(table.values()))[0]
    result = {"type": "run", "runs": RUNS[chosen], "description": "",
              "wicket_type": None, "is_extra": False, "batter_out": False,
              "extra_type": "", "engine": VERSION}
    if chosen == "Extras":
        return _extra(result, ball, rng)
    if chosen == "Wicket":
        return _wicket(result, ball, rng, bowling_type)
    line = chosen
    if chosen == "Six" and rng.random() < nine_chance(ball):
        result.update(runs=R.NINE_RUNS, nine_run=True)
        line = "Nine"
    result["description"] = rng.choice(_LINES[line])
    if chosen in ("Dot", "Single") and ball.fielding is not None:
        if rng.random() < max(.01, .10 - .09 * ball.fielding / 100.0):
            result["runs"] += 1
            result["misfield"] = True
            result["description"] += " Misfield, they steal an extra!"
    return result


def _extra(result, ball, rng):
    from engine.delivery_extras import additional_runs
    split = (.62, .14, .15, .09) if ball.tape else (.48, .20, .19, .13)
    kind = rng.choices(("Wide", "No Ball", "Leg Bye", "Byes"), weights=split)[0]
    if kind in ("Wide", "No Ball"):
        runs = additional_runs(kind, rng)
    else:
        runs = rng.choices((1, 2), weights=(.85, .15))[0]
    result.update(type="extra", is_extra=True, extra_type=kind, runs=runs,
                  description=f"{kind}.")
    return result


def _wicket(result, ball, rng, bowling_type):
    # How a batter gets out is not an ISPL rule: the shared table is used.
    from engine.ball_outcome import _get_wicket_type_by_bowling
    types, odds = _get_wicket_type_by_bowling(
        bowling_type, phase=ball.phase, batting_approach=ball.bat_app, run_out_scale=.75)
    kind = "Run Out" if ball.free_hit else rng.choices(types, weights=odds)[0]
    if kind in ("Caught", "Stumped") and ball.fielding is not None:
        if rng.random() < max(.02, .18 - .15 * ball.fielding / 100.0):
            result.update(runs=rng.choices((0, 1, 2, 4), weights=(30, 35, 20, 15))[0],
                          dropped_catch=True, description="DROPPED! What a let-off!")
            return result
    result.update(type="wicket", batter_out=True, wicket_type=kind,
                  runs=1 if kind == "Run Out" else 0,
                  description=rng.choice(_LINES["Wicket"]))
    return result


# ── What a position is worth ──────────────────────────────────────────────
# Solved backwards from the last ball with the model above and average players,
# so the forecast and the AI captain see the same game the match is played in.

#: Batting falls away down the order; by wickets lost.
_ORDER = (0, 0, 0, -1, -2, -4, -8, -16, -24, -30)
_MAX_NEED = 260
#: The tables cover a full innings. A shortened one reads the same tables from
#: the balls it has left.
INNINGS = 60


#: The tables leave out what they cannot know in advance: the power play, the
#: 50-50, settled batters and a captain's good call. Together they are worth this
#: many rating points to the batting side (fitted to finished matches).
_UNSEEN = 11.0


def _typical(edge, left, wickets, need=None):
    return Ball(bat=80.0 + _UNSEEN + edge + _ORDER[min(9, wickets)], bowl=80.0,
                bowled=INNINGS - left, wickets=wickets, need=need, faced=6)


def _table_step(table, nine):
    """Outcome table as (runs, chance, legal ball) with the wicket kept apart."""
    six = table["Six"]
    steps = [(0, table["Dot"], 1), (1, table["Single"], 1), (2, table["Double"], 1),
             (3, table["Three"], 1), (4, table["Four"], 1), (6, six * (1 - nine), 1),
             (R.NINE_RUNS, six * nine, 1),
             (1, table["Extras"] * .30, 1), (1, table["Extras"] * .70, 0)]
    return steps, table["Wicket"]


@functools.lru_cache(maxsize=32)
def _setting(edge):
    """``value[balls left][wickets lost]``: runs still to come, batting first."""
    value = [[0.0] * 11]
    for left in range(1, INNINGS + 1):
        row = [0.0] * 11
        for lost in range(9, -1, -1):
            ball = _typical(edge, left, lost)
            steps, out = _table_step(weights(ball), nine_chance(ball))
            total, again = out * value[left - 1][lost + 1], 0.0
            for runs, chance, legal in steps:
                total += chance * runs
                if legal:
                    total += chance * value[left - 1][lost]
                else:
                    again += chance
            row[lost] = total / (1.0 - again)
        value.append(row)
    return value


#: Rates (runs a ball) the chase table is solved on. Outside them the risk a
#: side takes no longer changes, so the end buckets stand for everything beyond.
_RATES = tuple(.8 + .2 * step for step in range(11))


@functools.lru_cache(maxsize=1)
def _chasing():
    """``win[balls left][wickets lost][runs needed]`` for even sides."""
    import numpy as np
    need = np.arange(_MAX_NEED + 1)
    lost_it = np.where(need <= 0, 1.0, 0.0)
    after = {runs: np.maximum(0, need - runs) for runs in range(R.NINE_RUNS + 1)}
    table = [[lost_it] * 11]
    for left in range(1, INNINGS + 1):
        bucket = np.clip(np.rint((need / left - _RATES[0]) / .2), 0, len(_RATES) - 1).astype(int)
        row = [None] * 10 + [lost_it]
        for lost in range(9, -1, -1):
            solved = []
            for rate in _RATES:
                ball = _typical(0, left, lost, need=max(1, round(rate * left)))
                steps, out = _table_step(weights(ball), nine_chance(ball))
                solved.append([out] + [chance for _runs, chance, _legal in steps])
            odds = np.array(solved)[bucket].T
            total, again = odds[0] * table[left - 1][lost + 1], 0.0
            for (runs, _chance, legal), chance in zip(steps, odds[1:]):
                if legal:
                    total = total + chance * table[left - 1][lost][after[runs]]
                else:           # a wide costs no ball
                    again = again + chance
            total = total / (1.0 - again)
            total[0] = 1.0
            row[lost] = total
        table.append(row)
    return table


def _edge_step(edge):
    """Edges are rounded to four points so the tables are shared and few."""
    return int(max(-24, min(24, 4 * round(float(edge or 0.0) / 4.0))))


def _place(balls_left, wickets):
    return max(0, min(INNINGS, int(balls_left))), max(0, min(10, int(wickets)))


def expected_runs(balls_left, wickets, edge=0.0):
    """Runs a side can expect from here, batting first."""
    left, lost = _place(balls_left, wickets)
    return _setting(_edge_step(edge))[left][lost]


def _even_need(need, balls_left, wickets, edge):
    """The need that is as hard for even sides as ``need`` is for these."""
    ours = expected_runs(balls_left, wickets, edge)
    return need if ours <= 0 else need * expected_runs(balls_left, wickets) / ours


def chase_win_probability(need, balls_left, wickets, edge=0.0):
    """The chasing side's chance of winning from here, 0 to 1.

    ``edge`` is how much better the batting is than the bowling, in rating
    points.
    """
    if need <= 0:
        return 1.0
    left, lost = _place(balls_left, wickets)
    if left <= 0 or lost >= 10:
        return 0.0
    exact = min(_MAX_NEED - 1.0, _even_need(need, left, lost, edge))
    row, low = _chasing()[left][lost], int(exact)
    if low < 1:
        return float(row[1])
    return float(row[low] + (exact - low) * (row[low + 1] - row[low]))


def payoffs(ball, hooks=(), edge=0.0):
    """What the coming over is worth to the batting side, for all 25 pairs of
    approaches: ``matrix[bat][bowl]`` in :data:`BAT_KEYS` × :data:`BOWL_KEYS`
    order. Runs when setting a total, chance of winning when chasing."""
    left, lost = max(1, ball.left), min(9, ball.wickets)

    @functools.lru_cache(maxsize=None)
    def worth(runs, legal, out):
        after = left - 1 if legal else left
        if ball.need is None:
            return runs + expected_runs(after, lost + out, edge)
        return chase_win_probability(ball.need - runs, after, lost + out, edge)

    # The 50-50 pays half as much again for passing and takes half for failing,
    # so inside it a run is worth more and a wasted ball costs more.
    bonus = .5 if ball.f50_need is not None and ball.need is None else 0.0
    here = worth(0, 0, 0)
    matrix = []
    for bat in BAT_KEYS:
        row = []
        for bowl_key in BOWL_KEYS:
            this = replace(ball, bat_app=bat, bowl_app=bowl_key,
                           bat_repeat=ball.bat_repeat if bat == ball.bat_app else 1,
                           bowl_repeat=ball.bowl_repeat if bowl_key == ball.bowl_app else 1)
            steps, out = _table_step(weights(this, hooks), nine_chance(this))
            value = out * worth(0, 1, 1)
            for runs, chance, legal in steps:
                value += chance * (worth(runs, legal, 0) + bonus * runs)
            row.append(6.0 * (value - here))
        matrix.append(row)
    return matrix


def pick_approaches(ball, rng=None, edge=0.0):
    """Both AI captains' plans for an over nobody is at the controls of
    (``/sim ISPL``): the equilibrium of :func:`payoffs`, sampled."""
    from services.bot_tactics import solve_zero_sum
    rng = rng if rng is not None else _random
    bat_mix, bowl_mix, _value = solve_zero_sum(payoffs(ball, edge=edge), iters=150)
    return (rng.choices(BAT_KEYS, weights=bat_mix)[0],
            rng.choices(BOWL_KEYS, weights=bowl_mix)[0])


# ── Reading a live match ──────────────────────────────────────────────────

def _number(player, *keys, default=50.0):
    for key in keys:
        try:
            if (player or {}).get(key) is not None:
                return float(player[key])
        except (TypeError, ValueError):
            continue
    return default


def repeat_count(state, side, pick):
    """Overs in a row on ``pick`` for this side, counting the coming one."""
    if pick and pick == (state or {}).get(f"last_{side}_approach"):
        return int(state.get(f"{side}_repeat") or 0) + 1
    return 1


def batting_edge(state):
    """The batting order against the attack, in rating points."""
    # The whole order, out or not: the wickets column of the tables already
    # knows that a side eight down has its weaker batters in.
    return team_edge((state or {}).get("batting_order"),
                     impact_player.active_players((state or {}).get("bowl_xi")))


def team_edge(batters, bowlers):
    bats = sorted((_number(p, "bat_rating", "batting_rating") for p in batters or []),
                  reverse=True)[:6]
    attack = sorted((_number(p, "bowl_rating", "bowling_rating") for p in bowlers or []),
                    reverse=True)[:5]
    if not bats or not attack:
        return 0.0
    return sum(bats) / len(bats) - sum(attack) / len(attack)


def from_state(state, *, bowler=None, striker=None, over_runs=None, balls_this_over=None,
               free_hit=False, fielding=None, bat_app=None, bowl_app=None):
    """The next ball of a live over-by-over match."""
    from services import cipl_match as cm
    bowler = bowler if bowler is not None else (state.get("current_bowler") or {})
    if striker is None:
        order = state.get("batting_order") or []
        index = state.get("striker_idx", 0) or 0
        striker = order[index] if 0 <= index < len(order) else {}
    faced = ((state.get("bat_stats") or {}).get(str(striker.get("roster_id"))) or {}).get("balls", 0)
    over = int(state.get("current_over") or 1)
    this_over = int(state.get("current_ball") or 0) if balls_this_over is None else balls_this_over
    f50 = state.get("fifty50") or {}
    in_f50 = f50.get("over") == over and not f50.get("resolved")
    if over_runs is None:
        over_runs = (state["total_runs"] - f50.get("runs_before", state["total_runs"])
                     if in_f50 else 0)
    bat_app = bat_app or state.get("batting_approach") or "balanced"
    bowl_app = bowl_app or state.get("bowling_approach") or "balanced"
    return Ball(
        bat=_number(striker, "bat_rating", "batting_rating"),
        bowl=_number(bowler, "bowl_rating", "bowling_rating"),
        family=R.bowling_family(bowler), part_timer=bool(bowler) and cm.is_part_time_bowler(bowler),
        bat_app=bat_app, bowl_app=bowl_app,
        bat_repeat=repeat_count(state, "bat", bat_app),
        bowl_repeat=repeat_count(state, "bowl", bowl_app),
        bowled=cm.balls_bowled(state), balls=cm.total_balls(state),
        wickets=int(state.get("total_wickets") or 0),
        wicket_limit=int(state.get("wicket_limit") or 10), faced=int(faced or 0),
        need=R.state_runs_required(state) if state.get("target") else None,
        pitch=state.get("pitch_type") or "Even",
        tape=R.is_tape_over(state), batting_pp=state.get("batting_pp") == over,
        f50_need=(R.normalize_fifty50_target(f50.get("target")) - over_runs) if in_f50 else None,
        f50_left=max(1, 6 - this_over), free_hit=bool(free_hit), fielding=fielding,
        heat=heat(_last_over_runs(state, over) + over_runs, (6 if over > 1 else 0) + this_over))


def _last_over_runs(state, over):
    """Runs actually scored in the over before, without a 50-50 swing."""
    f50 = state.get("fifty50") or {}
    if f50.get("resolved") and f50.get("over") == over - 1:
        return int(f50.get("over_runs") or 0)
    return int((state.get("over_runs") or [0])[-1])


def state_payoffs(state, bowler=None):
    """:func:`payoffs` for the coming over of a live match."""
    ball = from_state(state, bowler=bowler,
                      bat_app=state.get("last_bat_approach"),
                      bowl_app=state.get("last_bowl_approach"))
    return payoffs(ball, edge=batting_edge(state))


def state_chase_chance(state):
    """The chasing side's chance in a live match, 0 to 1, or None."""
    from services import cipl_match as cm
    if state.get("innings") != 2 or not state.get("target"):
        return None
    return chase_win_probability(
        R.state_runs_required(state), cm.total_balls(state) - cm.balls_bowled(state),
        10 - max(0, int(state.get("wicket_limit") or 10) - int(state.get("total_wickets") or 0)),
        batting_edge(state))
