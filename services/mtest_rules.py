"""Mini Test cricket: every rule and every tunable number, in one place.

A CMU Test is two innings a side, played over by over with the Approach game.
What makes it a Test rather than two short T20s is here:

* **Time is shared.** Innings one to three are capped. The last innings gets
  every over left in the match, so a declaration or a quick bowling-out buys
  time to win.
* **The ball and the pitch age** across the whole match, not per innings.
* **People feel it.** Batters gain and lose confidence, bowlers find rhythm and
  run out of stamina (``services.mtest_form``), and long stays wear batters down.
* **A draw is earned.** Falling short loses, unless the batting captain gave up
  the chase in time and then survived.

Pure functions and constants only. The match itself is ``services.mtest_match``,
the ball loop ``services.cipl_match``. Weights are measured with
``python -m tools.calibrate_mtest``; re-run it after changing any of them.
"""

from services import fiveday_rules, mtest_form

MODE = "mtest"
INNINGS = 4
DAYS = 5

#: ``wicket_worth`` is what a wicket counts in runs for player of the match.
#: ``draw_from`` is the fewest overs that must remain to play for the draw.
#: ``wicket_cap`` is the ceiling on one ball's dismissal chance. T20s stop at
#: 12%, which leaves a side bowled out in five overs almost impossible.
FORMATS = {
    "mini": {
        "label": "Mini Test", "overs": 5, "wickets": 5, "follow_on": 25,
        "quota": 2, "draw_from": 2, "wicket": 2.4, "wicket_cap": 0.30,
        "draw_wicket": 1.45, "bat_tired": 24, "wicket_worth": 12,
        "honour_runs": 40, "honour_wickets": 4,
    },
    "classic": {
        "label": "Major Test", "overs": 10, "wickets": 7, "follow_on": 50,
        "quota": 3, "draw_from": 4, "wicket": 1.46, "wicket_cap": 0.26,
        "draw_wicket": 1.12, "bat_tired": 45, "wicket_worth": 16,
        "honour_runs": 75, "honour_wickets": 4,
    },
    "grand": {
        "label": "Grand Test", "overs": 20, "wickets": 10, "follow_on": 90,
        "quota": 5, "draw_from": 8, "wicket": 1.0, "wicket_cap": 0.22,
        "draw_wicket": 0.52, "bat_tired": 80, "wicket_worth": 22,
        "honour_runs": 100, "honour_wickets": 5,
    },
}
DEFAULT_FORMAT = "mini"

#: The engine is asked for a plain middle-overs ball. A Test has no powerplay
#: and no death, and its last innings can outlast the 20 overs the T20 tables
#: cover, so the phase never moves; ball age and wear supply the shape instead.
NEUTRAL_OVER = 8
NEUTRAL_BALLS = 120

#: Overs a ball must have done before the fielding captain may take a new one.
NEW_BALL_AFTER = 15
#: Share of a normal innings the ball stays new, and when it starts to reverse.
NEW_UNTIL, OLD_FROM = 0.2, 0.7

#: Test batting: more leaves and blocks, fewer balls sent into the stand.
BASE = {"Dot": 1.12, "Four": 0.90, "Six": 0.60}

BALL_LABELS = {"new": "New ball", "soft": "Soft ball", "old": "Old ball"}
_BALL = {
    ("new", False): {"Wicket": 1.22, "Four": 1.06, "Single": 0.94},
    ("new", True): {"Wicket": 0.86, "Four": 1.04},
    ("soft", False): {"Wicket": 0.92, "Single": 1.05},
    ("soft", True): {"Wicket": 1.00, "Single": 1.03},
    ("old", False): {"Wicket": 1.10, "Four": 0.94, "Six": 0.92},
    ("old", True): {"Wicket": 1.16, "Four": 0.94, "Six": 0.90},
}

#: A last-day pitch, at full wear. Builds from the halfway point of the match,
#: and offsets the edge of batting last with every spare over in hand.
WORN = {"Wicket": 1.22, "Four": 0.92, "Six": 0.90}

#: The most tiredness can do, reached at twice the tiring point.
BAT_FATIGUE = {"Wicket": 1.30, "Four": 0.90, "Six": 0.85}

#: Shutting up shop: only these approaches may be picked.
DRAW_APPROACHES = ("defensive", "rotate")


def format_for_overs(overs):
    """Format key for an innings length, or ``None`` when there isn't one."""
    return next((k for k, f in FORMATS.items() if f["overs"] == overs), None)


def spec(fmt):
    """The numbers of any CMU Test, the five-day Classic Test included."""
    return FORMATS.get(fmt) or fiveday_rules.FORMATS[fmt]


def known(fmt):
    return fmt in FORMATS or fiveday_rules.is_fiveday(fmt)


def labels():
    """What the CMU Tests are called."""
    return {f["label"] for f in (*FORMATS.values(), *fiveday_rules.FORMATS.values())}


def describe(fmt):
    """The format in one line, for invitations and pitch reports."""
    f = spec(fmt)
    if fiveday_rules.is_fiveday(fmt):
        return f"{f['label']} · 5 days, {f['per_day']} overs a day"
    return f"{f['label']} · 2 × {f['overs']} overs, {f['wickets']} wickets"


#: What each pitch does in a Mini Test, checked against 5,250 simulated ones. A
#: five-day pitch changes far more, so it has its own list.
PITCH_HINTS = {
    "Dusty": "half the wickets go to spin, runs are hard to find",
    "Green": "four wickets in five go to the quicks",
    "Dry": "low scores, and plenty for the spinners",
    "Bouncy": "pace and carry for the quicks",
    "Even": "a bit for everyone",
    "Hard": "true bounce, good for batting",
    "Flat": "runs everywhere, hard to force a win",
}


def pitch_hints(fmt):
    """``{pitch: what it does}`` in a Test of this length."""
    return fiveday_rules.PITCH_HINTS if fiveday_rules.is_fiveday(fmt) else PITCH_HINTS


def match_overs(fmt):
    f = spec(fmt)
    return f.get("match_overs") or f["overs"] * INNINGS


def side_overs(fmt):
    """Overs a side to store on the match row, which is what rewards scale with."""
    f = spec(fmt)
    return f.get("reward_overs") or 2 * f["overs"]


def is_test(view):
    """True for an innings view that belongs to a CMU Test."""
    return bool((view or {}).get("mtest"))


def quota(view):
    """Overs one bowler may bowl this innings; longer last innings allow more."""
    f = spec(view["mtest"]["fmt"])
    return max(f["quota"], -(-f["quota"] * int(view["overs"]) // f["overs"]))


# ── ball, pitch, legs ────────────────────────────────────────────────

def _balls(view):
    return (view["current_over"] - 1) * 6 + view["current_ball"]


def ball_age(view):
    """Legal balls bowled with the ball in use."""
    return max(0, _balls(view) - int(view["mtest"].get("new_ball_at") or 0))


def ball_state(view):
    """``new`` / ``soft`` / ``old``, scaled to the format's innings length."""
    age = ball_age(view) / (spec(view["mtest"]["fmt"])["overs"] * 6)
    return "new" if age < NEW_UNTIL else "old" if age >= OLD_FROM else "soft"


def can_take_new_ball(view):
    return ball_age(view) >= NEW_BALL_AFTER * 6 and view["current_ball"] == 0


def wear(view):
    """How worn the pitch is, 0 to 1, over the whole match."""
    mt = view["mtest"]
    return min(1.0, (int(mt["balls_before"]) + _balls(view)) / (match_overs(mt["fmt"]) * 6))


def pitch_label(value):
    for limit, label in ((0.25, "Fresh"), (0.5, "Settled"), (0.75, "Wearing")):
        if value < limit:
            return label
    return "Breaking up"


def _tired(balls, limit):
    """0 at the tiring point, 1 at twice it."""
    return max(0.0, min(1.0, (balls - limit) / limit))


def batter_tiredness(view, rid):
    mt = view["mtest"]
    faced = (view["bat_stats"].get(str(rid)) or {}).get("balls", 0)
    return _tired(faced + int(mt["bat_before"].get(str(rid), 0)),
                  spec(mt["fmt"])["bat_tired"])


def multipliers(view, striker, bowler, is_spin):
    """Outcome multipliers for one ball of a Test."""
    mt = view["mtest"]
    f = spec(mt["fmt"])
    out = dict(BASE, Wicket=f["wicket"])

    def add(table, strength=1.0):
        for key, value in table.items():
            out[key] = out.get(key, 1.0) * (1 + (value - 1) * strength)

    add(_BALL[(ball_state(view), bool(is_spin))])
    add(WORN, max(0.0, wear(view) * 2 - 1))
    add(BAT_FATIGUE, batter_tiredness(view, striker["roster_id"]))
    for table, strength in mtest_form.tables(view, striker["roster_id"], bowler["roster_id"]):
        add(table, strength)
    if mt.get("draw"):
        # Every fielder is round the bat and nobody is on the rope.
        add({"Wicket": f["draw_wicket"]})
    return out


def wicket_cap(view):
    return spec(view["mtest"]["fmt"])["wicket_cap"]


# ── captains' decisions ──────────────────────────────────────────────

def overs_left(view):
    """Whole overs still to be bowled in this innings."""
    return max(0, int(view["overs"]) - (int(view["current_over"]) - 1))


def between_overs(view):
    return view["current_ball"] == 0 and not view.get("over_in_progress")


def can_declare(view):
    return (view["mtest"]["innings"] < INNINGS and view["current_over"] > 1
            and between_overs(view))


def can_play_for_draw(view):
    """Only while there is still something to survive."""
    mt = view["mtest"]
    return (mt["innings"] == INNINGS and not mt.get("draw") and between_overs(view)
            and overs_left(view) >= spec(mt["fmt"])["draw_from"])


def follow_on_due(fmt, lead):
    return lead >= spec(fmt)["follow_on"]


def days_done(fmt, overs_bowled):
    """Days completed after ``overs_bowled`` match overs."""
    return min(DAYS, int(overs_bowled * DAYS // match_overs(fmt)))
