"""Mini Test cricket: every rule and every tunable number, in one place.

A CMU Test is two innings a side, played over by over with the Approach game.
What makes it a Test rather than two short T20s is here:

* **Time is shared.** Innings one to three are capped. The last innings gets
  every over left in the match, so a declaration or a quick bowling-out buys
  time to win.
* **The ball and the pitch age** across the whole match, not per innings.
* **People tire.** Long stays and first-innings bowling both cost something.
* **A draw is earned.** Falling short loses, unless the batting captain gave up
  the chase in time and then survived.

Pure functions and constants only. The match itself is ``services.mtest_match``,
the ball loop ``services.cipl_match``. Weights are measured with
``python -m tools.calibrate_mtest``; re-run it after changing any of them.
"""

MODE = "mtest"
INNINGS = 4
DAYS = 5

#: ``draw_from`` is the fewest overs that must remain to play for the draw.
#: ``wicket_cap`` is the ceiling on one ball's dismissal chance. T20s stop at
#: 12%, which leaves a side bowled out in five overs almost impossible.
FORMATS = {
    "mini": {
        "label": "Mini Test", "overs": 5, "wickets": 5, "follow_on": 25,
        "quota": 2, "draw_from": 2, "wicket": 2.3, "wicket_cap": 0.30,
        "draw_wicket": 1.8, "bat_tired": 24, "bowl_tired": 12,
        "honour_runs": 40, "honour_wickets": 4,
    },
    "classic": {
        "label": "Classic Test", "overs": 10, "wickets": 7, "follow_on": 50,
        "quota": 3, "draw_from": 4, "wicket": 1.4, "wicket_cap": 0.26,
        "draw_wicket": 1.25, "bat_tired": 45, "bowl_tired": 24,
        "honour_runs": 75, "honour_wickets": 4,
    },
    "grand": {
        "label": "Grand Test", "overs": 20, "wickets": 10, "follow_on": 90,
        "quota": 5, "draw_from": 8, "wicket": 0.95, "wicket_cap": 0.22,
        "draw_wicket": 0.85, "bat_tired": 80, "bowl_tired": 48,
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
BOWL_FATIGUE = {"Wicket": 0.80, "Four": 1.12, "Six": 1.12}

#: Shutting up shop: only these approaches may be picked.
DRAW_APPROACHES = ("defensive", "rotate")


def format_for_overs(overs):
    """Format key for an innings length, or ``None`` when there isn't one."""
    return next((k for k, f in FORMATS.items() if f["overs"] == overs), None)


def spec(fmt):
    return FORMATS[fmt]


def match_overs(fmt):
    return FORMATS[fmt]["overs"] * INNINGS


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


def bowler_tiredness(view, rid):
    mt = view["mtest"]
    bowled = (view["bowl_stats"].get(str(rid)) or {}).get("balls", 0)
    return _tired(bowled + int(mt["bowl_before"].get(str(rid), 0)),
                  spec(mt["fmt"])["bowl_tired"])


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
    add(BOWL_FATIGUE, bowler_tiredness(view, bowler["roster_id"]))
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
