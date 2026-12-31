"""A World Tour match, with no Telegram and no database.

A match is one JSON-safe dict. The cricket is never invented here: limited overs
is ``services.cipl_match``, the engine of /letsplay, and a Test is
``services.fiveday_match``, the engine of /test. The other captain is the one of
/lpbot (``services.bot_captain``, ``services.fiveday_captain``).

What this module adds is one captain at a time. Every button is a
:func:`play` move, and one move can bowl one over, five, or as many as it takes
until something happens. :func:`turn` says what is asked, :func:`facts` what the
stars are judged on, and :func:`result_card` has the shape of every simulated
match (``engine.sim.report``), so the drawn summary cards work as they are.
"""
from contextlib import contextmanager
from types import SimpleNamespace
import random
import re

from engine import pitch_registry
from engine.approach_modifiers import BATTING_KEYS, BOWLING_KEYS
from engine.sim import report as sim_report
from services import bot_captain as bot, cipl_match as cm
from services import fiveday_captain, fiveday_match as fd, fiveday_rules as D, mtest_match as M
from services.world_tour import habits, heritage, teams as T

ME, FOE = 1, 2
#: Overs one tap can bowl: a single ball, one, a block, or until a wicket falls.
PACES = {"b": 1, "1": 1, "5": 5, "w": 50}
TEST_PACES = ("1", "d")                 # a spell, or to the close of play
SUPER_WICKETS = 2
SHOUTS = 6


class RuleError(ValueError):
    """A safe refusal the player can read."""


# ════════════════════════════════════════════════════════════════════
# Starting
# ════════════════════════════════════════════════════════════════════

def new_match(stage, level, name, xi, rng=None):
    """A tour match up to the toss. ``xi`` is the captain's own eleven, in order."""
    rng = rng or random.SystemRandom()
    if stage.fmt == "odi":
        from services.odi_approach import valid_xi
        if not valid_xi(xi):
            raise RuleError("An ODI needs 50 overs of bowling. Put at least five bowlers "
                            "or all-rounders in your XI.")
    g = _blank(stage.fmt, name, xi, stage.name, T.build_xi(stage, level), stage.pitch,
               stage.ground, rng)
    g.update(kind="heritage" if stage.heritage else "tour", stage=stage.id, level=level, persona=stage.persona,
             difficulty="hard" if level >= 2 else stage.difficulty)
    return g


def _blank(fmt, name, xi, foe_name, foe_xi, pitch, ground, rng):
    from services.pitch_report import generate_conditions
    name = " ".join(str(name).split())[:28] or "My XI"
    if name.casefold() == foe_name.casefold():
        name = f"My {name}"             # the scorecards tell two sides apart by name
    return dict(
        fmt=fmt, names=[name, foe_name], xis=[xi, foe_xi], pitch=pitch, ground=ground,
        # JSON-safe and seeded, so a reopened match is the same match.
        conditions=generate_conditions(pitch, random.Random(rng.getrandbits(60))),
        phase="toss", toss=None, pace="1", last=[], shouts=[], innings=[], super=0,
        result=None)


def new_chase(chase, title):
    """The daily chase: a given side, a given target, no toss and no squad."""
    mine, foe = T.BY_ID[chase["bat"]], T.BY_ID[chase["bowl"]]
    g = _blank("t20", mine.name, T.build_xi(mine, base_id=800_000, target=chase["level"]),
               foe.name, T.build_xi(foe, target=chase["level"]), chase["pitch"], foe.ground,
               random.Random(title))
    g.update(kind="daily", persona=foe.persona, difficulty="hard", chase=chase,
             toss={"winner": "foe", "call": "bat"})
    # The best bowlers of the other side bowl the last overs, so the order in the
    # middle is theirs, and the chase starts with the openers.
    _open(g, ME, FOE, chase["overs"], chase["wickets"])
    g["live"].update(innings=2, target=chase["target"], inn1_runs=chase["target"] - 1,
                     inn1_bat_team=foe.name)
    _level(g)
    return g


def _level(g):
    """Every captain gets the same match: no luck of the day, no change of weather,
    and their best bowler first. Only the balls themselves are anybody's guess."""
    s = g["live"]
    s["innings_variance"] = 1.0
    s["conditions"] = dict(s["conditions"], timeline=[])
    if s["bowl_team_id"] == FOE:
        s["current_bowler"] = max(cm.eligible_bowlers(s),
                                  key=lambda p: (p["bowl_rating"], -p["roster_id"]))


def new_short(kind, name, xi, foe, foe_xi, overs, title):
    """You bat first for ``overs``, then they chase. For a boss or a challenge."""
    g = _blank("t20", name, xi, foe.name, foe_xi, foe.pitch, foe.ground, random.Random(title))
    g.update(kind=kind, stage=foe.id, level=0, persona=foe.persona, difficulty="hard",
             fair=True, overs=overs, toss={"winner": "foe", "call": "bowl"})
    _open(g, ME, FOE, overs)
    _level(g)
    return g


def new_moment(m, rng=None):
    """The end of a match that has been going on for hours."""
    you, them = T.BY_ID[m.you], T.BY_ID[m.them]
    g = _blank(you.fmt, you.name, T.build_xi(you, base_id=800_000, target=m.levels[0]),
               them.name, T.build_xi(them, target=m.levels[1]), you.pitch, you.ground,
               rng or random.SystemRandom())
    g.update(kind="moment", moment=m.id, persona=them.persona, difficulty="hard",
             pace="b" if m.balls <= 12 else "1",
             toss={"winner": "foe" if m.chase else "me", "call": "bat"})
    bat, bowl = (ME, FOE) if m.chase else (FOE, ME)
    _open(g, bat, bowl, T.FORMATS[you.fmt]["overs"])
    s = g["live"]
    pair = [next(p for p in s["bat_xi"] if p["name"] == name) for name in m.pair]
    rest = [p for p in s["bat_xi"] if p not in pair]
    gone = s["overs"] - m.balls // 6
    s.update(
        innings=2, target=m.target, inn1_runs=m.target - 1, inn1_bat_team=g["names"][_side(bowl)],
        batting_order=rest[:m.wickets] + pair + rest[m.wickets:], total_runs=m.score,
        total_wickets=m.wickets, striker_idx=m.wickets, non_striker_idx=m.wickets + 1,
        next_batsman_idx=m.wickets + 2, current_over=gone + 1, innings_variance=1.0,
        # The engine wants a line for each over gone. Nothing on a card reads these.
        over_runs=_spread(m.score, gone), over_wkts=_spread(m.wickets, gone))
    _prepare(g)
    return g


def _spread(total, overs):
    return [total * (i + 1) // overs - total * i // overs for i in range(overs)]


def _side(uid):
    return 0 if uid == ME else 1


def _open(g, bat, bowl, overs, wickets=10):
    """A fresh limited-overs state with ``bat`` at the crease."""
    fmt = "ODI" if g["fmt"] == "odi" and overs == 50 else "T20"
    a, b = _side(bat), _side(bowl)
    xis = g["xis"]
    if g["super"]:
        # Six balls: the best three with the bat, the whole side in the field.
        best = sorted(xis[a], key=lambda p: -p["bat_rating"])
        xis = {a: best, b: xis[b]}
    s = cm.build_cipl_state(
        0, overs, bat, bowl, bat, bowl, xis[a], xis[b], g["names"][a], g["names"][b], 0,
        pitch_type=g["pitch"], stadium=g["ground"], conditions=g["conditions"], ball_format=fmt)
    s.update(is_bot_match=True, bot_user_id=FOE, wicket_limit=wickets)
    bot.assign_persona(s, g["persona"])
    bot.assign_difficulty(s, g["difficulty"])
    g.update(live=s, phase="live")


def _begin(g, me_first):
    if g["fmt"] == "test":
        # The Test engine and its report key their books by a text id.
        g["xis"] = [[dict(p, roster_id=str(p["roster_id"])) for p in xi] for xi in g["xis"]]
        order = (0, 1) if me_first else (1, 0)
        g["me"] = order.index(0)
        sides = [M.build_team(i + 1, i + 1, i + 1, g["names"][i], g["xis"][i],
                              code=g["names"][i]) for i in order]
        g["live"] = fd.build_state(0, D.key_for(T.FORMATS["test"]["overs"]), sides, 0,
                                   pitch_type=g["pitch"], stadium=g["ground"],
                                   **fd.opening_day(g["conditions"]))
        g["phase"] = "live"
        _foe_moves(g)
        return
    _open(g, ME if me_first else FOE, FOE if me_first else ME, T.FORMATS[g["fmt"]]["overs"])
    _prepare(g)


def _toss(g, call, rng):
    landed = rng.choice(("heads", "tails"))
    won = call == landed
    g["toss"] = {"winner": "me" if won else "foe", "landed": landed, "call": None}
    if won:
        g["phase"] = "choose"
        return
    if g["fmt"] == "test":
        decision = D.TOSS[pitch_registry.normalise(g["pitch"])][0]
    else:
        decision = pitch_registry.toss_call(g["pitch"], g["conditions"].get("day_night"))
    g["toss"]["call"] = decision
    _begin(g, me_first=decision == "bowl")


# ════════════════════════════════════════════════════════════════════
# What is asked
# ════════════════════════════════════════════════════════════════════

def turn(g):
    """``toss``, ``choose``, ``bat``, ``bowl``, ``follow_on`` or ``done``."""
    if g["phase"] != "live":
        return g["phase"]
    s = g["live"]
    if g["fmt"] != "test":
        return "bat" if s["bat_team_id"] == ME else "bowl"
    if s["next_action"] == M.A_FOLLOW_ON:
        return "follow_on"
    return "bat" if M.batting_idx(s) == g["me"] else "bowl"


def bowlers(g):
    """Who can bowl next, best first. The daily and the ordinary match alike."""
    s = g["live"]
    if g["fmt"] == "test":
        return fd.bowling_options(s["view"])
    return cm.eligible_bowlers(s)


def paces(g):
    return TEST_PACES if g["fmt"] == "test" else tuple(PACES)


def play(g, move, rng=None):
    """One tap. Raises :class:`RuleError` and changes nothing when it is not legal."""
    rng = rng or random.SystemRandom()
    kind, _, arg = str(move).partition(".")
    asked = turn(g)
    if asked == "done":
        raise RuleError("This match is over.")
    if asked == "toss":
        if kind != "toss" or arg not in ("heads", "tails"):
            raise RuleError("Call the toss first.")
        _toss(g, arg, rng)
    elif asked == "choose":
        if kind != "elect" or arg not in ("bat", "bowl"):
            raise RuleError("Choose to bat or bowl.")
        g["toss"]["call"] = arg
        _begin(g, me_first=arg == "bat")
    elif kind == "pace" and arg in paces(g):
        g["pace"] = arg
    elif g["fmt"] == "test":
        _test_move(g, asked, kind, arg)
    else:
        _over_move(g, asked, kind, arg)


def _wrong():
    raise RuleError("That button belongs to an earlier moment of the match.")


# ════════════════════════════════════════════════════════════════════
# Limited overs
# ════════════════════════════════════════════════════════════════════

_CAPTAIN = ("bot_user_id", "bot_memory", "bot_persona", "bot_difficulty", "bot_read_note")


@contextmanager
def _coach(s):
    """The same captain, sitting in your dugout, with a memory of its own."""
    theirs = {k: s.pop(k) for k in _CAPTAIN if k in s}
    s.update(bot_user_id=ME, bot_memory=s.pop("coach_memory", {}), bot_persona="tactician",
             bot_difficulty="normal")
    try:
        yield
    finally:
        s["coach_memory"] = s["bot_memory"]
        for key in _CAPTAIN:
            s.pop(key, None)
        s.update(theirs)


def _prepare(g):
    """Name the next bowler. Yours is the coach's suggestion until you change it."""
    s = g["live"]
    g.pop("chose", None)
    if s["bowl_team_id"] == ME:
        with _coach(s):
            s["current_bowler"] = bot.pick_bowler(s)
    else:
        s["current_bowler"] = habits.bowler(g.get("habits"), s, bot.pick_bowler(s))


def _over_move(g, asked, kind, arg):
    s = g["live"]
    if kind == "bowler" and asked == "bowl":
        if s.get("over_in_progress"):
            raise RuleError("He has to finish this over.")
        options = bowlers(g)
        if not arg.isdecimal() or int(arg) >= len(options):
            _wrong()
        s["current_bowler"], g["chose"] = options[int(arg)], True
        return
    if kind == "coach":
        pick = None
    elif (kind, asked) in (("bat", "bat"), ("bowl", "bowl")) and arg in (
            BATTING_KEYS if asked == "bat" else BOWLING_KEYS):
        pick = arg
    else:
        _wrong()
    g["last"], g["shouts"] = [], []
    side, number = s["bat_team_id"], (g["super"], s["innings"])
    lost = 0
    for _ in range(PACES[g["pace"]]):
        lost += _one_over(g, asked, pick)
        s = g.get("live")
        if s is None or (s["bat_team_id"], (g["super"], s["innings"])) != (side, number):
            break
        if g["pace"] in "5w" and _look_up(g, s, lost):
            break


def _look_up(g, s, lost):
    """A long block hands the match back when a captain would want it."""
    if lost >= (1 if g["pace"] == "w" else 2):
        return True
    left = s["overs"] - s["current_over"] + 1
    return left == cm.DEATH_UNITS or (s.get("target") and left <= 2)


def _one_over(g, asked, pick):
    s = g["live"]
    before, odds = _figures(s), my_chance(s)
    # In the middle of an over the other captain stays with the plan of the over.
    theirs = s.get("over_in_progress") and s[
        "bowling_approach" if asked == "bat" else "batting_approach"]
    if not s.get("over_in_progress"):
        habits.note(g, s, asked, pick)
    if asked == "bat":
        s["bowling_approach"] = theirs or habits.plan(g.get("habits"), "bowl", s, bot.pick_bowling_approach(s))
        with _coach(s):
            s["batting_approach"] = pick or bot.pick_batting_approach(s)
    else:
        s["batting_approach"] = None
        with _coach(s):
            mine = pick or bot.pick_bowling_approach(s)
        # The other captain answers the bowler, never the plan you locked in.
        s["bowling_approach"] = None
        s["batting_approach"] = theirs or habits.plan(g.get("habits"), "bat", s, bot.pick_batting_approach(s))
        s["bowling_approach"] = mine
    bowler = s["current_bowler"]["name"]
    summary = cm.simulate_over(s, pause_after_delivery=g["pace"] == "b")
    going = bool(summary.get("delivery_paused"))
    if not going:
        bot.observe_over(s, summary)
        with _coach(s):
            bot.observe_over(s, summary)
    g["last"] = (g["last"] + [dict(
        over=summary["over_no"], bowler=bowler, runs=summary["over_runs"],
        wickets=summary["over_wickets"], balls=[re.sub(r"[\[\]]| (?=🅽)", "", str(b)).strip() for b in summary["over_timeline"]],
        bat=summary.get("batting_approach"), bowl=summary.get("bowling_approach"), going=going)])[-5:]
    _shout(g, before, s)
    if going:
        return summary["over_wickets"]
    _swing(g, odds, s, f"over {summary['over_no']}, {summary['over_runs']} runs"
           + (f" and {_count(summary['over_wickets'], 'wicket')}" if summary["over_wickets"] else "")
           + f" off {bowler}")
    note = bot.take_read_note(s)
    if note:
        g["read"] = note
    # Three things the engine writes for the website and nothing here reads.
    # They are nine tenths of what a saved match weighs.
    s["record_deliveries"], s["highlight_log"] = [], []
    s["commentary_log"] = s["commentary_log"][-12:]
    if cm.is_innings_over(s):
        _innings_over(g)
    else:
        _prepare(g)
    return summary["over_wickets"]


def _count(n, thing):
    return f"{n} {thing}{'' if n == 1 else 's'}"


def my_chance(s):
    """Your chance in a chase, 0 to 100, or ``None`` before there is a target."""
    if s.get("innings") != 2 or not s.get("target"):
        return None
    if s["total_runs"] >= s["target"] or cm.is_innings_over(s):
        won = (s["total_runs"] >= s["target"]) == (s["bat_team_id"] == ME)
        return 100 if won else 0
    chance = _chase(s)
    if chance is None:
        return None
    chance = max(1, min(99, round(chance)))     # nothing is certain while there are balls left
    return chance if s["bat_team_id"] == ME else 100 - chance


def _chase(s):
    """The batting side's chance. The model reads the bowler in hand as the one who
    bowls every over that is left, so until the last over it is given their average."""
    from engine import chase_model
    left = cm.total_balls(s) - cm.balls_bowled(s)
    known = cm.chase_chance_now(s)
    if not known or left <= 6 or known.get("source") != "chase_model":
        return known and known["chasing_chance"]
    best = sorted((p["bowl_rating"] for p in s["bowl_xi"]), reverse=True)[:5]
    inputs = dict(cm._chase_inputs(dict(s, current_bowler={})), bowler_rating=round(sum(best) / 5), bowler_traits=None,
                  bowler_spell_unit=1, part_time_bowler=False)
    return max(1, min(99, round(chase_model.target_probabilities(**inputs)["win"])))


def _swing(g, was, s, what):
    """Remember the moment that moved the match most."""
    now = my_chance(s) if g["fmt"] != "test" else my_odds(g)
    if was is None or now is None or g["super"]:
        return
    g["low"] = min(g.get("low", 100), was, now)
    if abs(now - was) > (g.get("swing") or {"by": 9})["by"]:
        g["swing"] = {"by": abs(now - was), "what": what, "was": round(was), "now": round(now)}


def my_odds(g):
    """Your chance to win a Test, 0 to 100."""
    from services import mtest_forecast
    s = g["live"]
    if M.is_completed(s):
        winner = s["result"]["winner"]
        return 100 if winner == g["me"] else 0
    odds = mtest_forecast.forecast(s) if s.get("view") else None
    return odds and odds["bat" if M.batting_idx(s) == g["me"] else "bowl"]


def _innings_over(g):
    s = g["live"]
    g["innings"].append(_file(g, s))
    if s["innings"] == 1:
        cm.end_first_innings(s)
        if g.get("fair"):
            s["innings_variance"] = 1.0
        done = g["innings"][-1]
        score = f"{done['runs']}" + ("" if done["all_out"] else f"/{done['wickets']}")
        g["shouts"] = (g["shouts"] + [
            f"🔚 {done['team']} finish on {score}. {done['bowling_team']} need {s['target']}."])[-SHOUTS:]
        _prepare(g)
        return
    res = cm.compute_result(s)
    if res["tie"]:
        if g["kind"] == "daily":
            _finish(g, "lost", f"{g['names'][0]} finish one short")
            return
        if g.get("fair"):
            _finish(g, "drawn", f"The match is tied on {s['total_runs']}")
            return
        # A tie is settled the way it is on television. The side that batted
        # second goes first, and it goes on until somebody wins.
        first, second = s["bat_team_id"], s["bowl_team_id"]
        g["super"] += 1
        g["shouts"].append("🤯 It's a tie! Super Over: six balls and two wickets each.")
        g["pace"] = "1"
        _open(g, first, second, 1, SUPER_WICKETS)
        _prepare(g)
        return
    won = res["winner"] == g["names"][0]
    if g["super"]:
        text = f"{res['winner']} win the Super Over"
    else:
        n, unit = res["margin"], res["margin_type"]
        text = f"{res['winner']} win by {n} {unit if n != 1 else unit[:-1]}"
        g["margin"] = {unit: n}
    _finish(g, "won" if won else "lost", text)


# ════════════════════════════════════════════════════════════════════
# Test cricket
# ════════════════════════════════════════════════════════════════════

def suggested_pair(g):
    """The two bowlers for the next spell: yours if you named them, else the coach's."""
    s = g["live"]
    pair = [r for r in g.get("pair") or []
            if r in {str(p["roster_id"]) for p in fd.bowling_options(s["view"])}]
    return pair if len(pair) == 2 else fiveday_captain.suggest_bowlers(s)


def _test_move(g, asked, kind, arg):
    s = g["live"]
    if asked == "follow_on":
        if kind != "follow":
            _wrong()
        M.choose_follow_on(s, arg == "yes")
        g["last"], g["shouts"] = [], []
        _foe_moves(g)
        return
    if kind == "bowler" and asked == "bowl":
        options = [str(p["roster_id"]) for p in fd.bowling_options(s["view"])]
        if not arg.isdecimal() or int(arg) >= len(options):
            _wrong()
        rid, pair = options[int(arg)], suggested_pair(g)
        # A tap brings somebody on in place of the bowler who has been on longer.
        g["pair"] = pair if rid in pair else [pair[1], rid]
        return
    if kind == "declare" and asked == "bat" and fd.can_declare(s):
        g["last"], g["shouts"] = [], []
        _told(g, fd.declare(s))
        _foe_moves(g)
        return
    if kind == "draw" and fd.can_shake(s):
        fd.shake_hands(s)
        _foe_moves(g)
        return
    if kind == "coach":
        pick = None
    elif kind == "bat" and asked == "bat" and arg in D.TEMPOS:
        pick = arg
    elif kind == "bowl" and asked == "bowl" and arg in D.PLANS:
        pick = arg
    else:
        _wrong()
    g["last"], g["shouts"] = [], []
    day, innings, lost = s["clock"]["day"], s["innings_no"], 0
    while True:
        lost += _spell(g, asked, pick)
        _foe_moves(g)
        if g["phase"] == "done" or g["pace"] == "1" or turn(g) != asked:
            return
        if s["clock"]["day"] != day or s["innings_no"] != innings or lost >= 3:
            return


def _spell(g, asked, pick):
    s = g["live"]
    odds = my_odds(g)
    if asked == "bowl":
        pair = suggested_pair(g)
        fd.set_field(s, pair, pick or fiveday_captain.bowling_plan(s, pair),
                     fd.new_ball_due(s["view"]))
        report = fd.play_spell(s, fiveday_captain.tempo(s),
                               night_watch=fiveday_captain.night_watch(s))
        g["pair"] = None                # the next suggestion knows who is tired
    else:
        report = fd.play_spell(s, pick or fiveday_captain.tempo(s))
    _told(g, report)
    _swing(g, odds, s, f"day {report['day']}, {report['session'].lower()}: {report['runs']} runs"
           + (f" and {_count(report['wickets'], 'wicket')}" if report["wickets"] else "")
           + f" in {_count(len(report['overs']), 'over')}")
    return report["wickets"]


def _foe_moves(g):
    """Everything up to your next decision."""
    s = g["live"]
    while not M.is_completed(s):
        action = s["next_action"]
        if action == M.A_BREAK:
            fd.start_innings(s)
        elif action == M.A_FOLLOW_ON:
            if M.actor_idx(s) == g["me"]:
                return
            M.choose_follow_on(s, fiveday_captain.enforce_follow_on(s))
        elif M.batting_idx(s) != g["me"]:
            if not fiveday_captain.should_declare(s):
                return                  # you set the field
            _told(g, fd.declare(s))
        elif s["view"]["field"]:
            return                      # the field is set, you bat
        else:
            fd.set_field(s, *fiveday_captain.field(s))
    res = s["result"]
    outcome = "drawn" if res["winner"] is None else "won" if res["winner"] == g["me"] else "lost"
    if outcome != "drawn":
        g["margin"] = {res["kind"]: res["margin"]}
    _finish(g, outcome, res["text"])


def _told(g, report):
    """The part of a spell report the card shows."""
    from services import fiveday_story as story
    if report["overs"]:
        names = {str(p["roster_id"]): p["name"] for side in g["xis"] for p in side}
        g["last"] = (g["last"] + [dict(
            day=report["day"], session=report["session"], overs=len(report["overs"]),
            runs=report["runs"], wickets=report["wickets"], bat=report["tempo"],
            bowl=report["plan"], bowlers=[names.get(b, "") for b in report["bowlers"]])])[-6:]
    lines = story.highlights(report["events"], 4)
    lines += [story.lost_line(stop) for stop in report["lost"]]
    lines += [f"🌇 Stumps, day {d['day']}. {story.close_line(d)}" for d in report["days"]]
    if report["innings_end"] == "declared":
        done = g["live"]["archive"][-1]
        lines.append(f"✋ Declared at {done['runs']}/{done['wickets']}")
    g["shouts"] = (g["shouts"] + lines)[-SHOUTS:]


# ════════════════════════════════════════════════════════════════════
# The record of a match
# ════════════════════════════════════════════════════════════════════

def _figures(s):
    return ({k: v["runs"] for k, v in s["bat_stats"].items()},
            {k: v["wickets"] for k, v in s["bowl_stats"].items()}, s["total_runs"])


def _shout(g, before, s):
    """The landmarks of an over: fifties, hundreds, hauls and team hundreds."""
    names = {str(p["roster_id"]): p["name"] for side in g["xis"] for p in side}
    runs, wickets, total = before
    lines = []
    for rid, stat in s["bat_stats"].items():
        for mark, word in ((200, "🌟 200"), (150, "🌟 150"), (100, "💯 Hundred"), (50, "🏏 Fifty")):
            if runs[rid] < mark <= stat["runs"]:
                lines.append(f"{word} for {names[rid]}: {stat['runs']} off {stat['balls']}")
                break
    for rid, stat in s["bowl_stats"].items():
        if wickets[rid] < stat["wickets"] and stat["wickets"] >= 3:
            lines.append(f"🔥 {names[rid]} has {stat['wickets']} for {stat['runs']}")
    if s["total_runs"] // 100 > total // 100:
        lines.append(f"📈 {s['total_runs'] // 100 * 100} up for {s['bat_team_name']}")
    g["shouts"] = (g["shouts"] + lines)[-SHOUTS:]


def _books(s):
    """Batting and bowling, from the state of an innings of either engine."""
    return {
        "batting": [
            {"name": p["name"], "runs": b["runs"], "balls": b["balls"], "fours": b["fours"],
             "sixes": b["sixes"], "position": i + 1,
             "out": (b.get("how_out") or b.get("dismissal") or "out") if b["out"] else None}
            for i, p in enumerate(s["batting_order"]) for b in [s["bat_stats"][str(p["roster_id"])]]],
        "bowling": [
            {"name": p["name"], "balls": w["balls"], "runs": w["runs"], "wkts": w["wickets"],
             "maidens": w["maidens"], "dots": w["dots"],
             "overs": f"{w['balls'] // 6}.{w['balls'] % 6}",
             "kind": "spin" if "Spin" in p["bowl_style"] or "Slow" in p["bowl_style"] else "pace"}
            for p in s["bowl_xi"] for w in [s["bowl_stats"][str(p["roster_id"])]] if w["balls"]]}


def _file(g, s):
    """A finished innings in the shape of ``engine.sim.report``."""
    overs = lambda balls: f"{balls // 6}.{balls % 6}"
    balls = cm.balls_bowled(s)
    return {
        "number": len(g["innings"]) + 1, "team": s["bat_team_name"],
        "bowling_team": s["bowl_team_name"], "mine": s["bat_team_id"] == ME,
        "super": bool(g["super"]), "runs": s["total_runs"], "wickets": s["total_wickets"],
        "overs": overs(balls), "legal_balls": balls, "extras": s["extras_total"],
        "declared": False, "all_out": s["total_wickets"] >= s["wicket_limit"],
        "target": s["target"], "max_overs": s["overs"],
        **_books(s), "over_runs": s["over_runs"], "over_wkts": s["over_wkts"],
    }


def _finish(g, outcome, text):
    if g["fmt"] == "test":
        g["test"] = _test_card(g)
        g["innings"] = [dict(i, mine=i["team"] == g["names"][0], super=False)
                        for i in g["test"]["innings"]]
    g["phase"] = "done"
    card = result_card(g, outcome, text)
    from services.sim_long import player_of_the_match
    star, side = player_of_the_match(card)
    g["result"] = {"outcome": outcome, "text": text, "potm": star, "potm_team": side}
    g.pop("live", None)
    g.pop("test", None)
    g.pop("pair", None)


def _test_card(g):
    from services import fiveday_sim
    names = g["names"]
    toss = (names[0 if g["toss"]["winner"] == "me" else 1], g["toss"]["call"])
    books = {n: ([], {}) for n in range(1, M.R.INNINGS + 1)}
    order = [side["name"] for side in g["live"]["teams"]]
    res = fiveday_sim._result(g["live"], [], books, [], toss, order)
    for inn in res["innings"]:
        for key in ("commentary", "wagon", "fow", "partnerships"):
            inn.pop(key, None)
    g["days"] = res["days_played"]
    g["extra"] = {k: res[k] for k in ("stumps", "time", "final_weather", "stadium")}
    return res


def result_card(g, outcome=None, text=None):
    """The match as ``services.sim_long`` reads one. ``None`` before it is over."""
    if g["phase"] != "done":
        return None
    outcome = outcome or g["result"]["outcome"]
    text = text or g["result"]["text"]
    me, foe = g["names"]
    main = [i for i in g["innings"] if not i["super"]]
    winner = {"won": me, "lost": foe}.get(outcome)
    fmt = {"t20": "T20", "odi": "ODI", "test": "Test"}[g["fmt"]]
    extra = g.get("extra") or {}
    cond = g["conditions"]
    margin = text.split(" win by ", 1)[1] if " win by " in text else text
    return {
        "format": fmt, "pitch": g["pitch"], "teams": g["names"], "innings": main,
        "result": {"winner": winner,
                   "margin": margin if winner else "tie" if "tied" in text.lower() else "draw",
                   "text": f"{winner} won by {margin}" if " win by " in text and winner else text},
        "toss": {"winner": me if g["toss"]["winner"] == "me" else foe,
                 "decision": g["toss"]["call"]},
        "stadium": extra.get("stadium") or {"name": g["ground"]},
        "time": extra.get("time") or {"day_night": cond.get("day_night") == "Night",
                                      "ball": "White"},
        "final_weather": extra.get("final_weather") or {
            "temperatureC": cond.get("temperature"),
            "cloudCover": 85 if cond.get("weather") == "Overcast" else 40},
        "stumps": extra.get("stumps") or [], "days_played": g.get("days"),
        "rain": [], "impact": sim_report.impact_ratings(main, fmt),
        "potm": (g.get("result") or {}).get("potm"),
        "potm_team": (g.get("result") or {}).get("potm_team"),
    }


def _so_far(g):
    """Every innings of a match in progress, the one being played included."""
    s = g["live"]
    if g["fmt"] != "test":
        return g["innings"] + [_file(g, s)]
    out = []
    view = s["view"]                    # nobody is batting while the follow-on is asked
    for inn in s["archive"] + ([view] if view and view.get("batting_order") else []):
        out.append(dict(_books(inn), mine=inn.get("bat", M.batting_idx(s)) == g["me"], super=False,
                        runs=inn["total_runs"], wickets=inn["total_wickets"],
                        legal_balls=inn.get("balls") if isinstance(inn.get("balls"), int)
                        else cm.balls_bowled(inn), all_out=inn["total_wickets"] >= 10))
    return out


def facts_now(g):
    """:func:`facts` of a match in progress, and how many wickets are still to take."""
    out = facts(dict(g, innings=_so_far(g),
                     days=g["live"]["clock"]["day"] if g["fmt"] == "test" else 1))
    each = 2 if g["fmt"] == "test" else 1
    out.update(taken=sum(w["wickets"] for w in out["bowl"]), to_take=10 * each)
    return out


def facts(g):
    """What happened, from your side. The stars, the records and the board read this."""
    main = [i for i in g["innings"] if not i["super"]]
    mine = [i for i in main if i["mine"]]
    theirs = [i for i in main if not i["mine"]]
    bats, bowls = {}, {}
    for inn in mine:
        for b in inn["batting"]:
            if b["balls"] or b["out"]:
                bats.setdefault(b["name"], []).append(b)
    for inn in theirs:
        for w in inn["bowling"]:
            total = bowls.setdefault(w["name"], [0, 0])
            total[0] += w["wkts"]
            total[1] += w["runs"]
    top = max((b for each in bats.values() for b in each),
              key=lambda b: (b["runs"], -b["balls"]), default=None)
    best = max(bowls.items(), key=lambda kv: (kv[1][0], -kv[1][1]), default=None)
    margin = g.get("margin") or {}
    return dict(
        mine=sum(i["runs"] for i in mine), theirs=sum(i["runs"] for i in theirs),
        wickets_lost=sum(i["wickets"] for i in mine),
        balls=sum(i["legal_balls"] for i in mine),
        fours=sum(b["fours"] for i in mine for b in i["batting"]),
        sixes=sum(b["sixes"] for i in mine for b in i["batting"]),
        bowled_out=bool(theirs) and all(i["all_out"] for i in theirs),
        by_runs=margin.get("runs", 0), by_wickets=margin.get("wickets", 0),
        by_innings="innings" in margin, days=g.get("days") or 1,
        top_name=top["name"] if top else None, top_runs=top["runs"] if top else 0,
        top_balls=top["balls"] if top else 0,
        top_not_out=bool(top and not top["out"]),
        best_name=best[0] if best else None, top_wickets=best[1][0] if best else 0,
        best_runs=best[1][1] if best else 0,
        bat=[dict(name=n, runs=sum(b["runs"] for b in rows), best=max(b["runs"] for b in rows),
                  sixes=sum(b["sixes"] for b in rows)) for n, rows in bats.items()],
        bowl=[dict(name=n, wickets=w, runs=r) for n, (w, r) in bowls.items()])


def stage_of(g):
    """The side of a match that has stars to win, or ``None``."""
    if g["kind"] == "heritage":
        return heritage.BY_ID[g["stage"]].stage
    return T.BY_ID[g["stage"]] if g["kind"] == "tour" else None


def stars(g):
    """``[won, second, third]``. The two goals only count in a match you win."""
    stage = stage_of(g)
    if stage is None or g["phase"] != "done" or g["result"]["outcome"] != "won":
        return [False, False, False]
    seen = facts(g)
    return [True] + [T.goal_met(goal, seen) for goal in stage.stars]
