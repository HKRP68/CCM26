"""The five-day Test match engine, with no Telegram and no database.

A match shares its shape with the Mini Test (``services.mtest_match``): the same
state, the same archive of finished innings and the same form meters, so one
championship, one turn clock and one set of scorecards serve both. The cricket
inside an innings is its own. Every ball is drawn from the Conditions Engine
(``engine.sim``): swing under cloud, a ball that goes soft and then reverses, a
pitch that breaks up by day five, all against this batter and this bowler.

Captains decide a **spell** at a time. The fielding side names two bowlers and a
plan (:func:`set_field`), the batting side answers with a tempo, and
:func:`play_spell` bowls until the captains are next needed: a break in play, two
quick wickets, the new ball, rain, or the end of the innings. It returns a report
of what happened.

Everything in the state is plain JSON, and every over draws from its own seeded
stream, so the same seed and the same choices always give the same match.
"""

import math
from dataclasses import asdict
from types import SimpleNamespace

from engine.sim import ball_aging, commentary, factors, outcome, stadium as stadium_mod, weather
from engine.sim.config import get_config
from engine.sim.models import BallState, Conditions, MatchTime, Weather
from engine.sim.player_adapter import is_spinner, to_batter, to_bowler
from engine.sim.rng import SimRng
from engine.sim.situation import SituationMods
from services import cipl_match as cm
from services import fiveday_rules as D
from services import fiveday_story as story
from services import mtest_form as F
from services import mtest_match as M
from services import mtest_rules as R
from services.match_state_store import A_PICK_BAT_APPROACH, A_PICK_CIPL_BOWLER

#: Ball odds may move this far from the format's own, all effects together.
BOUNDS = (0.04, 14.0)
ENGINE_VERSION = "fiveday-1"


def is_state(state):
    return M.MODE == (state or {}).get("mode") and D.is_fiveday(state.get("fmt"))


def _id(player):
    return str(player["roster_id"])


def _rng(state, *parts):
    return SimRng("/".join(str(p) for p in (state["rng_seed"], *parts)))


# ════════════════════════════════════════════════════════════════════
# Setting up
# ════════════════════════════════════════════════════════════════════

def build_state(match_id, fmt, teams, chat_id, *, pitch_type="Even", stadium=None,
                is_private=False, rng_seed=None, day_night=None, sky=None, today=None,
                grass=None):
    """``teams`` is ``[batting first, bowling first]``, after the toss.

    The weather comes from the ground's climate unless ``today`` fixes it for
    day one (the toss was held under it) or ``sky`` for every day. ``grass``
    overrides what is left on the pitch.
    """
    if not D.is_fiveday(fmt):
        raise ValueError(f"{fmt!r} is not a five-day format.")
    state = M.build_state(match_id, fmt, teams, chat_id, pitch_type=pitch_type,
                          stadium=stadium, is_private=is_private, rng_seed=rng_seed)
    ground, rng = _ground(state), _rng(state, "sky")
    if day_night is None:
        day_night = rng.chance(D.DAY_NIGHT_CHANCE)
    state.update(
        engine_version=ENGINE_VERSION, night=bool(day_night), grass=grass,
        clock={"day": 1, "pos": 0}, lost=0, hot=0, rained=0,
        # What the forecast says for each day. The captains can see it.
        sky=[asdict(sky or (today if day == 1 else None)
                    or weather.from_climate(dict(ground.climate), rng.derive(day)))
             for day in range(1, D.DAYS + 1)],
        form=[{}, {}], session=_blank_session(), sessions=[], today=_blank_day())
    _wake(state)
    return state


def opening_day(conditions):
    """:func:`build_state` options that match a Pitch Report the captains have
    already seen, or none when they haven't seen one."""
    if not conditions:
        return {}
    from engine.sim.hook import weather_from
    return {"today": weather_from(conditions),
            "day_night": conditions.get("day_night") == "Night"}


def _ground(state):
    return (stadium_mod.find(state["stadium"]) if state.get("stadium") else None
            ) or stadium_mod.neutral(get_config())


def _blank_session():
    return {"runs": [0, 0], "wickets": [0, 0], "overs": 0}


def _blank_day():
    """Runs by batter and ``[wickets, runs]`` by bowler since the morning."""
    return {"bat": {}, "bowl": {}}


def _wake(state):
    """Morning: today's weather, and the stoppages nobody knows about yet."""
    day, n = state["clock"]["day"], per_day(state)
    today, rng = state["sky"][day - 1], _rng(state, "day", day)
    state["weather"], state["stops"] = dict(today), []
    if rng.chance(today["rain_chance"] / 100 * D.RAIN_SHARE):
        state["stops"].append({"kind": "rain", "at": rng.randint(0, n - 1),
                               "lose": max(1, round(n * rng.uniform(*D.RAIN_LOST)))})
    if (not state["night"] and today["cloud_cover"] > D.BAD_LIGHT_CLOUD
            and rng.chance(D.BAD_LIGHT_CHANCE)):
        lose = max(1, round(n * rng.uniform(*D.BAD_LIGHT_LOST)))
        state["stops"].append({"kind": "light", "at": n - lose, "lose": lose})


def start_innings(state):
    """Open the next innings. Returns its view."""
    n = state["innings_no"]
    if state["view"] is not None or state["next_action"] != M.A_BREAK or n > R.INNINGS:
        raise ValueError("The next innings can't start now.")
    bat_i, bowl_i = M.batting_idx(state), M.bowling_idx(state)
    order, attack = list(M.team(state, bat_i)["xi"]), list(M.team(state, bowl_i)["xi"])
    view = {
        "mtest": {"fmt": state["fmt"], "innings": n, "draw": False,
                  "bat_before": M.balls_faced(state, bat_i)},
        "batting_order": order, "bowl_xi": attack, "wicket_limit": 10,
        "bat_stats": {_id(p): {"runs": 0, "balls": 0, "fours": 0, "sixes": 0, "dots": 0,
                               "out": False} for p in order},
        "bowl_stats": {_id(p): {"balls": 0, "runs": 0, "wickets": 0, "maidens": 0, "dots": 0}
                       for p in attack},
        "total_runs": 0, "total_wickets": 0, "extras_total": 0,
        "current_over": 1, "current_ball": 0, "overs": overs_left(state),
        "striker_idx": 0, "non_striker_idx": 1, "next_batsman_idx": 2,
        "partnership_runs": 0, "partnership_balls": 0, "partnership_history": [],
        "fow": [], "over_runs": [], "over_wkts": [],
        "target": M.target(state) if n == R.INNINGS else None,
        "ball": asdict(ball_aging.new_ball("Pink" if state["night"] else "Red")),
        "ball_kept": False, "last_bowler": None, "pair": [], "field": None,
        "reviews": D.REVIEWS, "streak": {}, "watched": 0,
    }
    F.open_innings(state, view, bat_i, bowl_i)
    state["view"], state["next_action"] = view, A_PICK_CIPL_BOWLER
    return view


# ════════════════════════════════════════════════════════════════════
# Reading the match
# ════════════════════════════════════════════════════════════════════

def per_day(state):
    return D.per_day(state["fmt"])


def overs_left(state):
    """Overs the match still has, if no more are lost to the weather."""
    clock = state["clock"]
    return max(0, (D.DAYS - clock["day"] + 1) * per_day(state) - clock["pos"])


def spell_index(state):
    marks = D.marks(per_day(state), state["clock"]["day"])
    return next((i for i, end in enumerate(marks) if end > state["clock"]["pos"]), len(marks) - 1)


def spell_left(state):
    """Overs until the next break in play."""
    marks = D.marks(per_day(state), state["clock"]["day"])
    return marks[spell_index(state)] - state["clock"]["pos"]


def next_break(state):
    return D.break_name(state["clock"]["day"], spell_index(state), state["night"])


def session_index(state):
    return next((i for i, end in enumerate(D.session_marks(per_day(state)))
                 if end > state["clock"]["pos"]), 2)


def session_name(state):
    return D.session_name(session_index(state), state["night"])


def last_spell_of_day(state):
    return next_break(state) == "Stumps"


def opening_of_spell(state):
    """True when a spell would start from a break, not from the middle of one."""
    return state["clock"]["pos"] in (0, *D.marks(per_day(state), state["clock"]["day"]))


def innings_done(view):
    """All out, or the target reached. Only the clock can end one otherwise."""
    return view["total_wickets"] >= 10 or bool(
        view["target"] and view["total_runs"] >= view["target"])


def bowling_options(view, limit=8):
    """Everyone who would really bowl, best first. At least five names."""
    def key(p):
        regular = str(p.get("category") or "").lower() in ("bowler", "all-rounder", "allrounder")
        return (regular, float(p.get("bowl_rating") or 0))
    gloves = story.keeper(view)
    ranked = sorted((p for p in view["bowl_xi"] if p is not gloves), key=key, reverse=True)
    return ranked[:max(5, min(limit, sum(key(p)[0] for p in ranked)))]


def is_spin(player):
    return is_spinner(player.get("bowl_style"), get_config())


def ball_overs(view):
    """Overs bowled with the ball in use, as the scoreboard counts them."""
    return round(view["ball"]["overs_old"] / D.real_overs(D.per_day(view["mtest"]["fmt"])))


def new_ball_due(view):
    return ball_overs(view) >= D.new_ball_due(D.per_day(view["mtest"]["fmt"]))


def ball_label(view):
    old = view["ball"]["overs_old"]
    return ("New ball" if old < 10 else "Shiny ball" if old < 25 else
            "Soft ball" if old < 55 else "Old ball")


def movement(state, new_ball=False):
    """``{"swing", "seam", "turn"}``: 0 to 3, what the next over offers."""
    x, ball = setting(state), BallState(**state["view"]["ball"])
    if new_ball:
        ball = ball_aging.new_ball(ball.color, ball.number + 1)
    fs = factors.compose(conditions(state, x), ball, x.cfg)
    return {name: sum(fs[channel] >= level for level in D.MOVEMENT)
            for name, channel in (("swing", "swing"), ("seam", "seam"), ("turn", "spin"))}


def pitch_label(state):
    wear = ((state["clock"]["day"] - 1) * 3 + session_index(state)) / (D.DAYS * 3)
    return ("Fresh" if wear < 0.2 else "Settled" if wear < 0.45 else
            "Wearing" if wear < 0.7 else "Breaking up")


def follow_on_saved_at(state):
    """The score that saves the follow-on, or ``None`` when it isn't in play."""
    if state["innings_no"] != 2:
        return None
    need = state["archive"][0]["runs"] - R.spec(state["fmt"])["follow_on"] + 1
    return need if need > 0 else None


# ════════════════════════════════════════════════════════════════════
# Conditions
# ════════════════════════════════════════════════════════════════════

def setting(state):
    """Players, ground and sky as the Conditions Engine wants them."""
    cfg, view = get_config(), state["view"]
    return SimpleNamespace(
        cfg=cfg, ground=_ground(state), sky=Weather(**state["weather"]),
        time=MatchTime(session="Afternoon" if state["night"] else "Morning",
                       is_day_night=state["night"],
                       ball_color="Pink" if state["night"] else "Red",
                       start_hour=14.0 if state["night"] else 10.5),
        base=D.base_odds(per_day(state)),
        pitch=[D.surface(state["pitch_type"], state["clock"]["day"], spin) for spin in (0, 1)],
        bat={_id(p): to_batter(p, cfg) for p in view["batting_order"]},
        bowl={_id(p): to_bowler(p, cfg) for p in view["bowl_xi"]})


def conditions(state, x, end="A"):
    """The environment of the next over."""
    clock, s, n = state["clock"], session_index(state), per_day(state)
    hours = x.cfg["timeOfDay"]["sessionHours"]["TestDN" if state["night"] else "Test"][s]
    into = clock["pos"] - ([0] + D.session_marks(n))[s]
    hour = hours["start"] + into * D.real_overs(n) * x.cfg["timeOfDay"]["minutesPerOver"]["Test"] / 60
    names = D.NIGHT_SESSIONS if state["night"] else D.DAY_SESSIONS
    worn = lambda sessions: round(sessions * D.WEAR)
    return Conditions(
        pitch=state["pitch_type"], weather=x.sky, time=x.time, stadium=x.ground, fmt="Test",
        hour=hour, innings=state["innings_no"], over=state["view"]["current_over"] - 1,
        test_day=clock["day"], test_session=worn((clock["day"] - 1) * 3 + s),
        afternoon_sessions=worn(clock["day"] - 1 + (names.index("Afternoon") < s)),
        hot_sessions=worn(state["hot"]), bowling_end=end,
        grass=state["grass"] or D.grass(state["pitch_type"], clock["day"]),
        rained=bool(state["rained"]) and clock["day"] - state["rained"] <= 1)


def _tail(batter):
    """How much of a shot a tailender has: 1 for a batter, ``TAIL`` for a rabbit."""
    short = min(1.0, max(0.0, (D.TAIL_FROM - batter.technique) / D.TAIL_SPAN))
    return 1 - (1 - D.TAIL) * short


def odds(x, fs, batter, bowler, plan, tempo, calm=D.NERVE_AT):
    """``(multipliers, shot quality)`` of one batter facing one bowler this over.

    ``calm`` is the batter's confidence.
    """
    sit, rabbit = SituationMods(shot_quality=_tail(batter)), _tail(batter) < 0.8
    out = outcome.bucket_multipliers(batter, bowler, fs, x.cfg, sit, 1.0, "Test")
    out["Wicket"] *= x.pitch[bowler.is_spin]
    quality = outcome.edges(batter, bowler, fs, sit, x.cfg, 1.0, "Test")[1]
    tables = [D.TEMPOS[tempo]["odds"], D.PLANS[plan]["odds"], D.CLASH.get((tempo, plan), {})]
    if plan == "bouncers":
        # Pace off a good length finds out rabbits and anyone who can't hook.
        weak = max(0.0, (80 - batter.vs_pace) / 100) + (0.25 if rabbit else 0.0)
        tables.append({"Wicket": 1 + weak * bowler.pace / 85})
    nerve = max(0.3, 1 + (D.NERVE_AT - calm) * D.NERVE)
    for table in tables:
        for bucket, value in table.items():
            out[bucket] *= 1 + (value - 1) * nerve if bucket == "Wicket" else value
    return out, quality


# ════════════════════════════════════════════════════════════════════
# A spell
# ════════════════════════════════════════════════════════════════════

def set_field(state, bowlers, plan="balanced", new_ball=False):
    """The fielding captain's choice for the next spell: two bowlers, one for
    each end, and a plan. The batting captain moves next."""
    view = state["view"]
    if view is None:
        raise ValueError("No innings is being played.")
    if plan not in D.PLANS:
        raise ValueError(f"Unknown plan {plan!r}.")
    pair = [str(b) for b in bowlers]
    if len(set(pair)) != 2 or not set(pair) <= {_id(p) for p in bowling_options(view)}:
        raise ValueError("Pick two different bowlers.")
    if pair[0] == view["last_bowler"]:
        pair.reverse()                          # nobody bowls two overs running
    view["field"] = {"bowlers": pair, "plan": plan,
                     "new_ball": bool(new_ball) and new_ball_due(view)}
    state["next_action"] = A_PICK_BAT_APPROACH


def play_spell(state, tempo="steady", *, night_watch=False, log=None):
    """The batting captain answers the field, and the spell is bowled. Returns
    the report.

    ``night_watch`` sends in a nightwatchman if a batter falls. ``log`` collects
    what ``/sim`` prints: the condition effects, the wagon wheel, and a line a
    ball unless ``lines`` is ``None``.
    """
    view = state["view"]
    if view is None or not view["field"]:
        raise ValueError("The field isn't set.")
    if tempo not in D.TEMPOS:
        raise ValueError(f"Unknown tempo {tempo!r}.")
    pair, plan, new_ball = (view["field"][k] for k in ("bowlers", "plan", "new_ball"))
    view["field"] = None
    report = _open_report(state, pair, plan, tempo)
    if new_ball:
        _take_new_ball(state, report, log)
    elif new_ball_due(view):
        view["ball_kept"] = True
    view["pair"] = pair
    F.before_over(view)
    _drift(state)
    x, over = setting(state), 0
    while True:
        _over(state, x, pair[over % 2], plan, tempo, night_watch, report, log)
        over += 1
        if _move_on(state, report):
            break
        if _regroup(state, report):
            break
    _weather_stops(state, report)
    if state["view"] is not None:
        state["next_action"] = A_PICK_CIPL_BOWLER
    return _close_report(state, report)


def _open_report(state, pair, plan, tempo):
    view = state["view"]
    return {
        "innings": state["innings_no"], "bat": M.batting_idx(state),
        "day": state["clock"]["day"], "session": session_name(state),
        "from_over": view["current_over"], "score": [view["total_runs"], view["total_wickets"]],
        "bowlers": pair, "plan": plan, "tempo": tempo, "overs": [], "events": [],
        "stop": None, "lost": [], "sessions": [], "days": [], "innings_end": None}


def _close_report(state, report):
    report["runs"] = sum(o[0] for o in report["overs"])
    report["wickets"] = sum(o[1] for o in report["overs"])
    report["to_over"] = report["from_over"] + len(report["overs"]) - 1
    return report


def _take_new_ball(state, report, log):
    view = state["view"]
    number = view["ball"]["number"] + 1
    view["ball"] = asdict(ball_aging.new_ball(view["ball"]["color"], number))
    view["ball_kept"] = False
    report["events"].append(story.event(view, "ball", story.new_ball(number)))
    if log and log.lines is not None:
        log.lines.append(f"{cm.format_overs(view)} New ball taken")


def _drift(state):
    """The sky moves a little during every spell, as much as in 15 real overs."""
    cfg, sky = get_config(), Weather(**state["weather"])
    rng = _rng(state, "wind", state["clock"]["day"], state["clock"]["pos"], state["innings_no"])
    for _ in range(15):
        sky = weather.drift(sky, rng, cfg)
    state["weather"] = asdict(sky)


def _move_on(state, report):
    """An over is done: close the innings, the session or the day. True to stop."""
    view, n = state["view"], per_day(state)
    if innings_done(view):
        report["innings_end"] = "all out" if view["total_wickets"] >= 10 else "won"
        _end_innings(state, view)
        overs = 1 if M.is_completed(state) else 1 + D.scaled(n, D.CHANGEOVER)
        report["stop"] = "innings"
        _tick(state, overs, report, bowled=1)
        return True
    report["stop"] = _tick(state, 1, report, bowled=1)
    if M.is_completed(state):
        report["innings_end"] = "time"
    return bool(report["stop"])


def _end_innings(state, view, **how):
    """File the innings. The side that batted has rested its bowlers meanwhile."""
    real = cm.balls_bowled(view) / 6 * D.real_overs(per_day(state))
    M.close_innings(state, rest=1 - math.exp(-real / D.BATTING_REST), **how)


def _regroup(state, report):
    """Both captains need a word: two quick wickets, or a new ball on offer."""
    if spell_left(state) < D.REGROUP_LEFT:
        return False
    if sum(o[1] for o in report["overs"]) >= D.REGROUP_WICKETS:
        report["stop"] = "wickets"
    elif new_ball_due(state["view"]) and not state["view"]["ball_kept"]:
        report["stop"] = "new ball"
    return bool(report["stop"])


def _weather_stops(state, report):
    """Rain or bad light, if it is due before another ball could be bowled."""
    while not M.is_completed(state):
        due = next((s for s in state["stops"] if s["at"] <= state["clock"]["pos"]), None)
        if due is None:
            return
        state["stops"].remove(due)
        lose = min(due["lose"], per_day(state) - state["clock"]["pos"])
        if lose <= 0:
            continue
        state["lost"] += lose
        if due["kind"] == "rain":
            state["rained"] = state["clock"]["day"]
        report["lost"].append({"kind": due["kind"], "overs": lose, "day": state["clock"]["day"]})
        report["stop"] = due["kind"]
        _tick(state, lose, report)


# ── the clock ────────────────────────────────────────────────────────

def _tick(state, overs, report, bowled=0):
    """Move the clock on. Returns the break it reached, or ``None``."""
    clock, n = state["clock"], per_day(state)
    marks, before = D.marks(n, clock["day"]), clock["pos"]
    state["session"]["overs"] += bowled
    clock["pos"] = min(n, before + overs)
    if overs > bowled and clock["pos"] + 1 in marks:
        clock["pos"] += 1                       # not worth coming out for one over
    crossed = [i for i, end in enumerate(marks) if before < end <= clock["pos"]]
    if not crossed:
        return None
    name = D.break_name(clock["day"], crossed[-1], state["night"])
    for s, end in enumerate(D.session_marks(n)):
        if before < end <= clock["pos"]:
            _close_session(state, s, report)
    if clock["pos"] >= n and not M.is_completed(state):
        _close_day(state, report)
    return name


def session_score(state, tally):
    """Who had the better of a session, in runs: above zero is side 0's.

    A wicket is worth what one usually costs in this format, so 60 for 1 in an
    hour is the batting side's and 40 for 3 is not.
    """
    par = D.PACE[per_day(state)]["par"]
    ahead = [tally["runs"][i] - par * tally["wickets"][i] for i in (0, 1)]
    return ahead[0] - ahead[1]


def _close_session(state, s, report):
    tally, n = state["session"], per_day(state)
    lead, par = session_score(state, tally), D.PACE[n]["par"]
    washed = tally["overs"] < n / 12
    winner = None if washed or abs(lead) < 0.6 * par else 0 if lead > 0 else 1
    done = {"day": state["clock"]["day"], "name": D.session_name(s, state["night"]),
            "winner": winner, "washed": washed, **tally}
    state["sessions"].append(done)
    report["sessions"].append(done)
    state["session"] = _blank_session()
    if weather.is_hot(Weather(**state["weather"]), get_config()):
        state["hot"] += 1
    if state["view"] is not None and s < 2:
        F.overnight(state["view"], rest=D.BREAK_REST, lost=D.BREAK_FOCUS)


def _stars(state):
    """``[[name, side, runs], [name, side, wickets, runs]]``: the best of the day
    with bat and ball, ``None`` for nobody."""
    who = {_id(p): (p["name"], side) for side, team in enumerate(state["teams"])
           for p in team["xi"]}
    bat = max(state["today"]["bat"].items(), key=lambda kv: kv[1], default=(None, 0))
    bowl = max(state["today"]["bowl"].items(), key=lambda kv: (kv[1][0], -kv[1][1]),
               default=(None, [0, 0]))
    return [[*who[bat[0]], bat[1]] if bat[1] else None,
            [*who[bowl[0]], *bowl[1]] if bowl[1][0] else None]


def _close_day(state, report):
    """Stumps. After the last one the match is drawn."""
    clock, view = state["clock"], state["view"]
    last = None if view else state["archive"][-1]
    idx = M.batting_idx(state) if view else last["bat"]
    day = {"day": clock["day"], "code": M.team(state, idx)["code"], "bat": idx,
           "innings": state["innings_no"] if view else last["n"],
           "runs": view["total_runs"] if view else last["runs"],
           "wickets": view["total_wickets"] if view else last["wickets"],
           "all_out": bool(last and last["all_out"]), "declared": bool(last and last["declared"]),
           "overs": cm.format_overs(view) if view else last["overs"],
           "situation": M.situation(state), "stars": _stars(state)}
    state["days"].append(day)
    report["days"].append(day)
    state["today"] = _blank_day()
    if clock["day"] >= D.DAYS:
        _time_up(state)
        return
    if view:
        F.overnight(view, rest=D.NIGHT_REST)
        F.rest_side(state, idx, D.NIGHT_REST)
    else:
        for side in (0, 1):
            F.rest_side(state, side, D.NIGHT_REST)
    state["clock"] = {"day": clock["day"] + 1, "pos": 0}
    _wake(state)


def _time_up(state):
    """Five days are gone and nobody has won, whoever was in front."""
    if state["view"] is not None:
        _end_innings(state, state["view"], drew=True)
    M.finish(state, M.DRAW)


# ════════════════════════════════════════════════════════════════════
# An over
# ════════════════════════════════════════════════════════════════════

def _over(state, x, rid, plan, tempo, night_watch, report, log):
    view, bowler = state["view"], x.bowl[rid]
    if plan == "bouncers" and bowler.is_spin:
        plan = "balanced"
    rng = _rng(state, "over", state["innings_no"], view["current_over"])
    ball = BallState(**view["ball"])
    where = conditions(state, x, "A" if view["current_over"] % 2 else "B")
    fs = factors.compose(where, ball, x.cfg, bowler=bowler)
    style = F.SPIN_COST if bowler.is_spin else 1 + (bowler.pace - 74) * 0.0125
    cost = F.PACE[state["fmt"]]["over"] * style * D.PLANS[plan]["legs"] * fs["stamina_drain"]
    before, faced = (view["total_runs"], view["total_wickets"]), {}
    stat = view["bowl_stats"][rid]
    conceded = stat["runs"]
    while view["current_ball"] < 6 and not innings_done(view):
        sid, pid = _pair_ids(view)
        if sid not in faced:
            faced[sid] = odds(x, fs, x.bat[sid], bowler, plan, tempo, F.confidence(view, sid))
        table, quality = faced[sid]
        table = _with_traits(state, x, _with_form(view, dict(table), sid, rid), sid, rid, report)
        res = outcome.resolve(x.base, table, rng, x.cfg,
                              bowler=bowler, fs=fs, shot_quality=quality, bounds=BOUNDS)
        if (res.wicket_type == "Run Out" and tempo == "dig" and not res.extra_type
                and rng.chance(D.NO_QUICK_SINGLE)):
            res = outcome.BallResult("Wicket", wicket_type="Bowled")
        label = f"{view['current_over'] - 1}.{view['current_ball'] + 1}"
        out = _dismissal(state, x, res, rid, plan, tempo, fs, rng, label, report) if res.is_wicket else None
        if res.is_wicket and out is None:       # dropped, or saved by a review
            res = outcome.BallResult("Dot", dropped=view.pop("spilled", False))
        told = len(report["events"])
        _score_ball(state, sid, pid, rid, res, out, label, tempo, cost, night_watch, rng, report)
        if log:
            _write_log(log, x, fs, bowler, sid, res, label,
                       rng.derive("log", label, view["extras_total"]), report["events"][told:])
    legal = view["current_ball"]
    runs, wickets = view["total_runs"] - before[0], view["total_wickets"] - before[1]
    maiden = legal == 6 and stat["runs"] == conceded
    stat["maidens"] += maiden
    view["over_runs"].append(runs)
    view["over_wkts"].append(wickets)
    report["overs"].append([runs, wickets, bool(maiden)])
    if legal == 6:
        view["current_over"], view["current_ball"] = view["current_over"] + 1, 0
        view["striker_idx"], view["non_striker_idx"] = view["non_striker_idx"], view["striker_idx"]
    view["last_bowler"] = rid
    view["ball"] = asdict(ball_aging.advance(ball, where.pitch, x.cfg, D.real_overs(per_day(state))))
    F.after_over(view, rid)
    _cool_off(view, rid)


def _pair_ids(view):
    order = view["batting_order"]
    return _id(order[view["striker_idx"]]), _id(order[view["non_striker_idx"]])


def _with_form(view, table, sid, rid):
    """The over's odds, moved by how these two are feeling right now."""
    worn = R.batter_tiredness(view, sid)
    for effect, strength in (*F.tables(view, sid, rid), (R.BAT_FATIGUE, worn)):
        if strength:
            for bucket, value in effect.items():
                table[bucket] *= 1 + (value - 1) * strength
    return table


def _with_traits(state, x, table, sid, rid, report):
    """The odds, moved by any traits these two carry (own rosters only).

    An innings has no powerplay or death overs, but each ball has a beginning
    and an end: new-ball traits work for its first three overs, and death and
    yorker traits for the last three before the next one is due.
    """
    view, need = state["view"], None
    batter = next(p for p in view["batting_order"] if _id(p) == sid)
    bowler = next(p for p in view["bowl_xi"] if _id(p) == rid)
    if not (batter.get("traits") or bowler.get("traits")):
        return table
    n, left = per_day(state), overs_left(state)
    if view["target"]:
        need = 6 * (view["target"] - view["total_runs"]) / max(1, 6 * left - view["current_ball"])
    ctx = cm._trait_ctx({**view, "current_over": ball_overs(view) + 1}, batter, bowler,
                        view["bat_stats"][sid], view["bowl_stats"][rid], None, D.new_ball_due(n),
                        state["innings_no"], need or 0, 6 * left, view["target"],
                        state["pitch_type"])
    fired = report.setdefault("traits", {"bat": [], "bowl": []})
    seen = {side: set(names) for side, names in fired.items()}
    odds = {bucket: x.base[bucket] * value for bucket, value in table.items()}
    moved = cm._apply_trait_weights(odds, batter.get("traits"), bowler.get("traits"), ctx, seen)
    for side in fired:
        fired[side] = sorted(seen[side])
    return {bucket: value * moved[bucket] / odds[bucket] if odds[bucket] else value
            for bucket, value in table.items()}


def _cool_off(view, rid):
    """Rhythm fades for a bowler who isn't bowling."""
    rhythm = view["mtest"].setdefault("rhythm", {})
    for other, value in rhythm.items():
        if other != rid and other not in view["pair"]:
            rhythm[other] = round(value + (F.NEUTRAL - value) * 0.06, 3)


def _write_log(log, x, fs, bowler, sid, res, label, rng, events):
    if log.lines is not None:
        log.lines.append(commentary.line(label, bowler.name, x.bat[sid].name, res, rng,
                                         fs=fs, bowler=bowler))
        log.lines.extend(f"{label} {e['text']}" for e in events)
    if res.runs and res.extra_type in (None, "No Ball"):
        zone = rng.derive("zone").choice(story.ZONES)
        log.wagon[zone] = log.wagon.get(zone, 0) + res.runs
    wrong = {"spin", "spin_wkt"} if not bowler.is_spin else {
        "swing", "seam", "pace", "pace_wkt", "bounce"}
    log.effects.extend(e for e in fs.effects if e.channel not in wrong
                       and not (e.key == "reverse_swing" and bowler.is_spin))


# ── getting out ──────────────────────────────────────────────────────

def _dismissal(state, x, res, rid, plan, tempo, fs, rng, label, report):
    """``{out, how, credit, words}``, or ``None`` when the batter survives."""
    view, kind = state["view"], res.wicket_type
    sid, pid = _pair_ids(view)
    bowler, stat = x.bowl[rid], view["bat_stats"][sid]
    who = x.bat[sid].name
    post = catcher = None
    if kind == "Caught":
        post, catcher = story.catch(view, rid, bowler.is_spin, plan, tempo, rng)
        if rng.chance(story.drop_chance(post, catcher)):
            view["spilled"] = True
            report["events"].append(story.event(
                view, "drop", story.dropped(who, stat["runs"], post, catcher, bowler.name), label,
                sid, stat["runs"]))
            return None
    if kind == "LBW" or post == "keeper" and not bowler.is_spin:
        roll = rng.random()
        if view["reviews"] and roll < D.OVERTURNED:
            report["events"].append(story.event(
                view, "review", story.overturned(rng, who, kind), label, sid, stat["runs"]))
            return None
        if view["reviews"] and roll < D.OVERTURNED + D.UPHELD:
            view["reviews"] -= 1
            report["events"].append(story.event(
                view, "review", story.upheld(rng, who, view["reviews"]), label))
    out = pid if kind == "Run Out" and rng.chance(0.35) else sid
    keeper = story.keeper(view)
    how = {"Bowled": f"b {bowler.name}", "LBW": f"lbw b {bowler.name}",
           "Stumped": f"st {keeper['name']} b {bowler.name}",
           "Hit Wicket": f"hit wicket b {bowler.name}"}.get(kind)
    if kind == "Caught":
        how = (f"c & b {bowler.name}" if _id(catcher) == rid
               else f"c {catcher['name']} b {bowler.name}")
    elif kind == "Run Out":
        fielder = rng.choice([p for p in view["bowl_xi"] if _id(p) != rid])
        how = f"run out ({fielder['name']})"
    return {"out": out, "how": how or "out", "credit": kind != "Run Out",
            "words": story.wicket_words(rng, kind, post, fs, bowler)}


def _score_ball(state, sid, pid, rid, res, out, label, tempo, cost, night_watch, rng, report):
    """Put one ball in the book and move the match on."""
    view = state["view"]
    bat, bowl, side = view["bat_stats"][sid], view["bowl_stats"][rid], M.batting_idx(state)
    was = (bat["runs"], view["partnership_runs"], view["total_runs"], bowl["wickets"])
    total, off_bat = res.total_runs, res.extra_type in (None, "No Ball")
    view["total_runs"] += total
    view["partnership_runs"] += total
    view["extras_total"] += res.extra_runs
    state["session"]["runs"][side] += total
    bat["runs"] += res.runs
    today = state["today"]
    today["bat"][sid] = today["bat"].get(sid, 0) + res.runs
    figures = today["bowl"].setdefault(rid, [0, 0])
    if res.extra_type not in ("Leg Bye", "Bye"):
        bowl["runs"] += total
        figures[1] += total
    if off_bat and res.runs in (4, 6):
        bat["fours" if res.runs == 4 else "sixes"] += 1
    if res.extra_type != "Wide":
        bat["balls"] += 1
        bat["dots"] += not res.runs
        bat["batted"] = True
    if res.legal:
        view["current_ball"] += 1
        view["partnership_balls"] += 1
        bowl["balls"] += 1
        bowl["dots"] += total == 0
        F.after_ball(view, sid, pid, rid, runs=res.runs, out_rid=out and out["out"],
                     bowlers_wicket=bool(out and out["credit"]), off_bat=off_bat,
                     dropped=res.dropped, approach=tempo, cost=cost)
        view["streak"][rid] = view["streak"].get(rid, 0) + 1 if out and out["credit"] else 0
    ran = res.runs + (res.extra_runs if res.extra_type in ("Leg Bye", "Bye") else
                      res.extra_runs - 1 if res.extra_type == "Wide" else 0)
    if ran % 2 and not out:
        view["striker_idx"], view["non_striker_idx"] = view["non_striker_idx"], view["striker_idx"]
    if out:
        _fall(state, sid, rid, out, label, night_watch, report)
    report["events"] += story.milestones(state, view, sid, rid, was, label)


def _fall(state, sid, rid, out, label, night_watch, report):
    view, side = state["view"], M.batting_idx(state)
    order, stat = view["batting_order"], view["bat_stats"][out["out"]]
    name = next(p["name"] for p in order if _id(p) == out["out"])
    stat.update(out=True, dismissal=out["how"])
    view["total_wickets"] += 1
    state["session"]["wickets"][side] += 1
    if out["credit"]:
        view["bowl_stats"][rid]["wickets"] += 1
        state["today"]["bowl"][rid][0] += 1
    view["fow"].append([view["total_runs"], view["total_wickets"], name, label])
    view["partnership_history"].append({
        "wicket": view["total_wickets"], "runs": view["partnership_runs"],
        "balls": view["partnership_balls"],
        "batsman1": order[view["striker_idx"]]["name"],
        "batsman2": order[view["non_striker_idx"]]["name"]})
    brief = f"{name} {out['how']} {stat['runs']} ({stat['balls']})"
    report["events"].append(story.event(
        view, "wicket", f"{brief}. {out['words']}", label, out["out"], stat["runs"], brief))
    view.update(partnership_runs=0, partnership_balls=0)
    if view["total_wickets"] >= 10:
        return
    if night_watch and view["watched"] != state["clock"]["day"]:
        watchman = send_night_watchman(view)
        if watchman:
            view["watched"] = state["clock"]["day"]
            report["events"].append(story.event(
                view, "night", f"{watchman['name']} comes in as nightwatchman", label,
                _id(watchman)))
    gone = "striker_idx" if out["out"] == sid else "non_striker_idx"
    view[gone] = view["next_batsman_idx"]
    view["next_batsman_idx"] += 1


def night_watchman(view):
    """Who would go in to protect the next batter overnight, or ``None``."""
    i, order = view["next_batsman_idx"], view["batting_order"]
    rating = lambda p: float(p.get("bat_rating") or 0)
    if i >= len(order) - 2 or rating(order[i]) < D.PROTECTED_FROM:
        return None
    return max((p for p in order[i + 1:] if rating(p) < D.NIGHTWATCH_BELOW), key=rating, default=None)


def send_night_watchman(view):
    player = night_watchman(view)
    if player is not None:
        order = view["batting_order"]
        order.remove(player)
        order.insert(view["next_batsman_idx"], player)
    return player


# ════════════════════════════════════════════════════════════════════
# Captains' decisions
# ════════════════════════════════════════════════════════════════════

def can_declare(state):
    return M.can_declare(state)


def declare(state):
    """Close the innings. Returns a report, since it can also end the session."""
    if not can_declare(state):
        raise ValueError("You can declare between spells, once your innings has started, "
                         "in any innings but the last.")
    view = state["view"]
    report = _open_report(state, [], None, None)
    state["declared"].append(state["innings_no"])
    _end_innings(state, view, declared=True)
    report.update(stop="innings", innings_end="declared")
    _tick(state, D.scaled(per_day(state), D.CHANGEOVER), report)
    _weather_stops(state, report)
    return _close_report(state, report)


def can_shake(state):
    """A draw may be agreed once the last session of the match has started."""
    return (state["view"] is not None and not M.is_completed(state)
            and state["clock"]["day"] == D.DAYS and session_index(state) == 2)


def shake_hands(state):
    if not can_shake(state):
        raise ValueError("A draw can only be agreed in the last session of day five.")
    state["shaken"] = overs_left(state)
    _time_up(state)
