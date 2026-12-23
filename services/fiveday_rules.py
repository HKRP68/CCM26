"""Five-day Test cricket: the clock, and every tunable number.

A Classic Test is the full game: two innings each, ten wickets, five days. The
captains choose how long a day is (30, 40, 50 or 60 overs, and ``/sim Test``
also plays a real 90), and each day is six spells split by Drinks, Lunch, Tea
and Stumps.

Shorter days have to be faster cricket. At the odds of a 90-over day, every
match of 30 overs a day is drawn. So each length has its own scoring and wicket
rate (``PACE``), and whatever runs by the clock in a real Test (the ball, tired
legs) ages by ``real_overs``: 90 / overs a day for each over bowled.

Constants and pure functions only. The match is ``services.fiveday_match``.
Re-run ``python -m tools.calibrate_fiveday`` after changing a number here.
"""

import random

from engine.sim.config import get_config

DAYS = 5
FULL_DAY = 90
#: What two captains can choose. ``FULL_DAY`` is for ``/sim`` only.
PER_DAY = (30, 40, 50, 60)
DEFAULT_PER_DAY = 40

#: ``wicket`` and ``runs`` scale the 90-over odds of a dismissal and a boundary.
#: ``par`` is what a wicket then costs in runs, ``rate`` the runs an over.
PACE = {
    30: {"wicket": 3.75, "runs": 1.47, "par": 17, "rate": 4.6},
    40: {"wicket": 2.64, "runs": 1.30, "par": 22, "rate": 4.3},
    50: {"wicket": 2.04, "runs": 1.16, "par": 26, "rate": 4.1},
    60: {"wicket": 1.67, "runs": 1.06, "par": 30, "rate": 3.9},
    90: {"wicket": 1.12, "runs": 0.87, "par": 38, "rate": 3.5},
}
FOLLOW_ON = {30: 100, 40: 125, 50: 150, 60: 175, 90: 200}

#: Every length as a Test format, in the shape ``mtest_rules.FORMATS`` uses, so
#: the championship, scorecards and cards read both. ``reward_overs`` pays a
#: Classic Test like a T20, which takes the captains about as many taps.
FORMATS = {
    f"day{n}": {
        "label": "Classic Test", "per_day": n, "wickets": 10, "follow_on": FOLLOW_ON[n],
        "match_overs": DAYS * n, "reward_overs": 20, "wicket_worth": PACE[n]["par"],
        "bat_tired": round(200 * n / FULL_DAY), "honour_runs": 100, "honour_wickets": 5,
    } for n in (*PER_DAY, FULL_DAY)
}

# ── the day ──────────────────────────────────────────────────────────

DAY_SESSIONS = ("Morning", "Afternoon", "Evening")
NIGHT_SESSIONS = ("Afternoon", "Evening", "Night")
_BREAKS = ("Drinks", "Lunch", "Drinks", "Tea", "Drinks", "Stumps")
_NIGHT_BREAKS = ("Drinks", "Tea", "Drinks", "Dinner", "Drinks", "Stumps")
#: The last evening is played in shorter spells: that is where Tests are saved.
_LAST_EVENING = ("Drinks", "The last hour", "Last drinks", "Stumps")

#: Overs of a 90-over day a change of innings takes out of the match.
CHANGEOVER = 2.5
#: Wickets in one spell that send both captains back to their plans.
REGROUP_WICKETS = 2
#: A spell is never cut short for fewer overs than this.
REGROUP_LEFT = 2
#: A Test is played under lights with a pink ball this often.
DAY_NIGHT_CHANCE = 0.15

#: Share of a day's forecast rain chance that stops play, how much of the day it
#: takes, and how often a gloomy evening ends early.
RAIN_SHARE, RAIN_LOST = 0.55, (0.15, 0.90)
BAD_LIGHT_CLOUD, BAD_LIGHT_CHANCE, BAD_LIGHT_LOST = 65, 0.30, (0.04, 0.14)

# ── the pitch ────────────────────────────────────────────────────────

#: Share of the Conditions Engine's cracking a CMU pitch goes through. At full
#: strength a dry one is unplayable by day four, and the toss decides the match.
WEAR = 0.5
#: Wickets for pace and for spin on day one and day five, times what the engine
#: gives them. Left alone it makes a spinner on a dust bowl six times the bowler
#: a quick is, and on a green top a third of one: the toss and one good spinner
#: would settle every match. This brings that down to about twice, and a half. A
#: green top bites early and flattens out.
SURFACE = {
    "Green": ((1.36, 0.98), (1.70, 1.45)), "Hard": ((1.17, 1.20), (1.17, 1.20)),
    "Flat": ((1.18, 1.23), (1.18, 1.23)), "Dead": ((1.05, 1.05), (1.05, 1.05)),
    "Bouncy": ((1.10, 1.02), (1.10, 1.02)), "Even": ((1.02, 0.94), (1.02, 0.88)),
    "Dry": ((1.22, 1.04), (0.97, 0.89)), "Dusty": ((1.25, 1.12), (0.75, 0.72)),
}
#: How much of the engine's doubled spin on days four and five of a dry pitch is
#: kept. What is left still says the pitch has broken up.
BROKEN_UP = 0.62
#: How much swing, seam or turn earns one, two and three dots on a card.
MOVEMENT = (0.8, 1.2, 1.9)
#: Grass left on a green top each morning. The seamers have two days.
GRASS = ("Heavy", "Medium", "Little")
#: What each pitch does over five days, for the captain who picks one.
PITCH_HINTS = {
    "Dusty": "turns from day one, a minefield by day four",
    "Green": "seam and swing early, easier later",
    "Dry": "low scores, and it turns more every day",
    "Bouncy": "pace and carry for the quicks",
    "Even": "a bit for everyone, often a draw",
    "Hard": "true bounce, holds together to the end",
    "Flat": "runs for days, hard to force a win",
}
#: The better call at the toss, and why. In 2,800 simulated Tests between equal
#: sides it won 54 to 59% of the decided ones: a help, never the match.
_LASTS = "so bat last and know what you need"
TOSS = {
    "Dusty": ("bat", "it turns more every day, so nobody wants to bat last"),
    "Dry": ("bat", "the cracks widen, so get your runs before it breaks up"),
    "Green": ("bowl", "your quicks get the grass and the new ball"),
    "Bouncy": ("bowl", f"it keeps its bounce, {_LASTS}"),
    "Even": ("bowl", f"it plays much the same all match, {_LASTS}"),
    "Hard": ("bowl", "little in it, but the pitch lasts and the chase stays on"),
    "Flat": ("bowl", f"it never breaks up, {_LASTS}"),
}

# ── what the captains choose ─────────────────────────────────────────

TEMPOS = {
    "dig": {"label": "Dig in", "emoji": "🛡️", "hint": "survive, few runs",
            "odds": {"Wicket": 0.66, "Dot": 1.10, "Single": 0.80, "Double": 0.70,
                     "Four": 0.45, "Six": 0.10}},
    "steady": {"label": "Steady", "emoji": "🧱", "hint": "normal Test batting", "odds": {}},
    "positive": {"label": "Positive", "emoji": "🎯", "hint": "look to score",
                 "odds": {"Wicket": 1.34, "Dot": 0.90, "Single": 1.10, "Double": 1.15,
                          "Four": 1.36, "Six": 2.2}},
    "attack": {"label": "Attack", "emoji": "⚔️", "hint": "fast runs, big risk",
               "odds": {"Wicket": 2.05, "Dot": 0.76, "Single": 1.12, "Double": 1.25,
                        "Four": 1.88, "Six": 5.5}},
}
PLANS = {
    "attack": {"label": "Attack", "emoji": "🗡️", "hint": "slips in, gaps for the batters",
               "legs": 1.10, "odds": {"Wicket": 1.20, "Single": 0.95, "Four": 1.26}},
    "balanced": {"label": "Balanced", "emoji": "⚖️", "hint": "a bit of both",
                 "legs": 1.0, "odds": {}},
    "contain": {"label": "Contain", "emoji": "🧤", "hint": "men back, dry up the runs",
                "legs": 0.85, "odds": {"Wicket": 0.82, "Dot": 1.04, "Single": 1.06,
                                       "Four": 0.66, "Six": 0.80}},
    "bouncers": {"label": "Bouncers", "emoji": "💥", "hint": "quicks only, hard on the legs",
                 "legs": 1.55, "odds": {"Wicket": 1.20, "Four": 1.14, "Six": 1.7}},
}
#: What an over takes out of a spinner, where a medium pacer's is 1 and an express
#: quick's about 1.2. At the Mini Test's 0.65 one spinner had an end to himself for
#: a whole match on a turning pitch, and ten wickets in two of every three.
SPIN_LEGS = 0.95
#: Where one choice answers the other. (tempo, plan) -> extra odds.
CLASH = {
    ("attack", "contain"): {"Wicket": 1.24, "Four": 0.92},      # holing out in the deep
    ("positive", "contain"): {"Wicket": 1.08},
    ("positive", "attack"): {"Four": 1.12, "Wicket": 0.96},     # gaps everywhere
    ("attack", "attack"): {"Four": 1.15},                       # nobody on the rope
    ("dig", "attack"): {"Wicket": 1.12},                        # round the bat
    ("dig", "contain"): {"Wicket": 0.90},
    ("attack", "bouncers"): {"Wicket": 1.10},
}
#: What a choice does to the wicket odds counts fully for a batter whose
#: confidence is ``NERVE_AT``, and ``NERVE`` more or less for each point under or
#: over. So dig in with a nervy pair and score with a settled one; put the slips
#: in for a new batter and spread the field for two who are well set.
NERVE_AT, NERVE = 45.0, 0.018

# ── people ───────────────────────────────────────────────────────────

#: A batter this good is no rabbit; one ``TAIL_SPAN`` worse plays at ``TAIL``.
TAIL_FROM, TAIL_SPAN, TAIL = 62.0, 25.0, 0.55
#: Someone a captain would send in to protect a batter overnight.
NIGHTWATCH_BELOW, PROTECTED_FROM = 58.0, 66.0
REVIEWS = 3
#: Share of leg-before and caught-behind decisions a review overturns or upholds.
OVERTURNED, UPHELD = 0.12, 0.20
#: Nobody runs a quick single with a match to save: this share of a dug-in side's
#: run outs are balls that beat the bat instead.
NO_QUICK_SINGLE = 0.85

#: Rest: share of what a bowler is missing that a night gives back, and the overs
#: of a 90-over day spent batting that give back about two thirds.
NIGHT_REST, BATTING_REST = 0.45, 60.0
#: Lunch and Tea give an attack a breather and break a batter's concentration.
BREAK_REST, BREAK_FOCUS = 0.10, 0.10


def key_for(per_day):
    """Format key for a day length, or ``None`` when it isn't one."""
    return f"day{per_day}" if per_day in PACE else None


def is_fiveday(fmt):
    return fmt in FORMATS


def day_or_night(fmt):
    """``"Day"`` or ``"Night"`` for a new Classic Test, ``None`` for anything else."""
    if not is_fiveday(fmt):
        return None
    return "Night" if random.random() < DAY_NIGHT_CHANCE else "Day"


def per_day(fmt):
    return FORMATS[fmt]["per_day"]


def real_overs(n):
    """Overs of a 90-over day that one over of an ``n``-over day stands for."""
    return FULL_DAY / n


def scaled(n, overs):
    """``overs`` of a 90-over day in an ``n``-over one, never less than one."""
    return max(1, round(overs * n / FULL_DAY))


def base_odds(n):
    """Outcome odds of a plain ball in an ``n``-over day."""
    odds, pace = dict(get_config()["outcome"]["base"]["Test"]), PACE[n]
    odds["Wicket"] *= pace["wicket"]
    for bucket, power in (("Single", 0.5), ("Double", 0.5), ("Three", 0.5), ("Four", 1), ("Six", 1)):
        odds[bucket] *= pace["runs"] ** power
    return odds


def new_ball_due(n):
    """Overs a ball must do before the fielding side may take another."""
    return round(get_config()["ballAging"]["newBall"]["testEvery"] * n / FULL_DAY)


def surface(pitch, day, spin):
    """What this pitch does to a quick's or a spinner's wickets that day."""
    first, last = SURFACE.get(pitch, ((1.0, 1.0), (1.0, 1.0)))[bool(spin)]
    broken = get_config()["timeOfDay"]["test"]
    minefield = spin and day in broken["minefieldDays"] and pitch in broken["minefieldPitches"]
    return (first + (last - first) * (day - 1) / (DAYS - 1)) * (BROKEN_UP if minefield else 1.0)


def grass(pitch, day):
    return GRASS[min(day, len(GRASS)) - 1] if pitch == "Green" else None


def _halves(overs):
    return [overs - overs // 2, overs // 2]


def marks(n, day):
    """Overs into the day at which each spell ends."""
    sizes = []
    for s in range(3):
        session = n // 3 + (s < n % 3)
        for half in _halves(session):
            sizes += _halves(half) if day == DAYS and s == 2 else [half]
    out, total = [], 0
    for size in sizes:
        total += size
        out.append(total)
    return out


def session_marks(n):
    return [sum(n // 3 + (s < n % 3) for s in range(k + 1)) for k in range(3)]


def break_name(day, index, night=False):
    """What the end of spell ``index`` of that day is called."""
    if day == DAYS and index >= 4:
        return _LAST_EVENING[index - 4]
    return (_NIGHT_BREAKS if night else _BREAKS)[index]


def session_name(index, night=False):
    return (NIGHT_SESSIONS if night else DAY_SESSIONS)[index]
