"""Words for a five-day Test: who caught it, how it got through, what it meant.

Everything here reads the match and returns text, or picks the fielder a chance
goes to. Nothing changes the state, so wording can be edited without touching
the cricket. Players are never called he or she: cards don't say.
"""

from services import cipl_match as cm
from services import fiveday_rules as D
from services import mtest_match as M

#: Where runs go on a wagon wheel.
ZONES = ("fine leg", "square leg", "midwicket", "long on", "long off", "cover", "point",
         "third man")

# ── the field ────────────────────────────────────────────────────────

_CORDON = {"keeper": 36, "first slip": 17, "second slip": 13, "third slip": 5, "gully": 9}
_ROUND_THE_BAT = {"slip": 26, "keeper": 14, "short leg": 18, "silly point": 10, "leg slip": 5}
_SHORT_BALL = {"keeper": 20, "short leg": 18, "gully": 14, "leg gully": 9, "first slip": 6}
_RING = {"point": 5, "cover": 6, "mid-off": 4, "mid-on": 4, "midwicket": 6, "square leg": 3}
_DEEP = {"long-on": 7, "deep midwicket": 7, "deep square leg": 7, "long-off": 6, "fine leg": 6,
         "deep cover": 4, "third man": 3}

#: Shares of close, ring and deep catches for quicks and spinners under each plan.
_SHARES = {
    "attack": ((82, 16, 2), (74, 18, 8)),
    "balanced": ((66, 26, 8), (54, 26, 20)),
    "contain": ((44, 32, 24), (32, 28, 40)),
    "bouncers": ((62, 10, 28), (54, 26, 20)),
}
#: A batter going after the bowling finds the ring and the rope more often.
_LOFTED = {"dig": (1.2, 0.6, 0.1), "steady": (1, 1, 1), "positive": (0.9, 1.3, 1.8),
           "attack": (0.7, 1.5, 4.0)}

#: Chance that a safe pair of hands (70) puts one down there.
_HARD = {"keeper": 0.05, "first slip": 0.18, "slip": 0.18, "second slip": 0.20,
         "third slip": 0.24, "gully": 0.22, "short leg": 0.32, "silly point": 0.32,
         "leg slip": 0.28, "leg gully": 0.28, "point": 0.14, "bowler": 0.26}
_RING_DROP, _DEEP_DROP = 0.10, 0.12

#: Who stands where, 0 being the side's best batter: the best hands go to slip,
#: the quicks rest on the rope.
_SPOT = {"first slip": 0, "slip": 0, "second slip": 1, "leg slip": 1, "third slip": 2,
         "silly point": 2, "leg gully": 2, "gully": 3, "cover": 3, "deep cover": 3,
         "short leg": 4, "point": 5, "midwicket": 5, "deep midwicket": 5, "square leg": 6,
         "mid-on": 6, "long-on": 6, "mid-off": 7, "long-off": 7, "fine leg": 8,
         "third man": 8, "deep square leg": 8}


def _id(player):
    return str(player["roster_id"])


def _bat(player):
    return float(player.get("bat_rating") or player.get("rating") or 50)


def keeper(view):
    """The fielding side's wicketkeeper: a named one, or its best batter."""
    xi = view["bowl_xi"]
    named = [p for p in xi if "keep" in str(p.get("category") or "").lower()]
    return max(named or xi, key=_bat)


def _fielder(view, post, rid):
    if post == "keeper":
        return keeper(view)
    if post == "bowler":
        return next(p for p in view["bowl_xi"] if _id(p) == rid)
    behind = _id(keeper(view))
    rest = sorted((p for p in view["bowl_xi"] if _id(p) not in (behind, rid)),
                  key=_bat, reverse=True)
    return rest[_SPOT[post] % len(rest)]


def catch(view, rid, spin, plan, tempo, rng):
    """``(position, fielder)`` for a chance off this bowler."""
    close = _ROUND_THE_BAT if spin else _SHORT_BALL if plan == "bouncers" else _CORDON
    table = {"bowler": 4.0}
    for group, share, lofted in zip((close, _RING, _DEEP), _SHARES[plan][bool(spin)],
                                    _LOFTED[tempo]):
        size = sum(group.values())
        for post, weight in group.items():
            table[post] = table.get(post, 0.0) + share * lofted * weight / size
    post = rng.weighted(table)
    return post, _fielder(view, post, rid)


def drop_chance(post, player):
    base = _HARD.get(post, _DEEP_DROP if post in _DEEP else _RING_DROP)
    hands = float(player.get("field_rating") or player.get("fielding_rating")
                  or 62 + 0.12 * _bat(player))
    return base * max(0.4, 1.7 - hands / 100)


# ── events ───────────────────────────────────────────────────────────

#: What each kind of event looks like, and how much it matters on a short card.
EVENTS = {
    "hat": ("🎩", 100), "wicket": ("🔴", 60), "hundred": ("💯", 90), "five": ("🖐️", 85),
    "lead": ("📈", 70), "safe": ("🛟", 70), "drop": ("🫳", 55), "review": ("📺", 40),
    "stand": ("🤝", 45), "fifty": ("⭐", 50), "ball": ("🔴", 35), "night": ("🌙", 30),
}


def event(view, kind, text, label=None, who=None, size=0, brief=None):
    """``size`` is how big a thing it was, in runs or wickets. ``who`` did it.
    ``brief`` is the text without the colour, for a day's highlights."""
    return {"k": kind, "at": label or cm.format_overs(view), "text": text, "who": who, "size": size,
            "brief": brief or text, "score": f"{view['total_runs']}/{view['total_wickets']}"}


def emoji(kind):
    return EVENTS[kind][0]


def weight(entry):
    return EVENTS[entry["k"]][1]


def biggest(events, limit):
    """The ``limit`` events that matter most, in the order they happened."""
    top = sorted(range(len(events)), key=lambda i: (-weight(events[i]), -i))[:limit]
    return [events[i] for i in sorted(top)]


def highlights(events, limit):
    """``🔴 Imran Ali b Shah 84 (201)``: the biggest events, a line each."""
    return [f"{emoji(e['k'])} {e.get('brief') or e['text']}" for e in biggest(events, limit)]


def new_ball(number):
    return "The new ball is taken" if number == 2 else "Another new ball is taken"


def _where(post):
    return {"keeper": "behind the stumps", "bowler": "off their own bowling"}.get(post, f"at {post}")


def dropped(who, runs, post, player, bowler):
    if post == "bowler":
        return f"Dropped! {who} on {runs}, a return catch {bowler} can't hold"
    return f"Dropped! {who} on {runs}, put down by {player['name']} {_where(post)} off {bowler}"


def overturned(rng, who, kind):
    how, why = (("lbw", ("missing leg stump", "pitched outside leg", "going over the top",
                         "an inside edge onto the pad")) if kind == "LBW" else
                ("caught behind", ("no edge on it", "it brushed the pad, not the bat")))
    return f"{who} is given out {how} and reviews: {rng.choice(why)}. Not out!"


def upheld(rng, who, left):
    seen = rng.choice(("Three reds", "It stays out", "No reprieve"))
    return f"{who} reviews. {seen}. {left} review{'' if left == 1 else 's'} left"


# ── how a wicket fell ────────────────────────────────────────────────

_BOWLED = ("through the gate", "off stump knocked back", "middle stump out of the ground",
           "a big gap between bat and pad", "chopped on")
_LBW = ("plumb in front", "trapped on the crease", "hit on the knee roll", "beaten on the inside edge")
_STUMPED = ("beaten in the flight, a long way down", "drawn forward and past the bat",
            "the back foot dragged out")
_RUN_OUT = ("a mix-up, sent back too late", "a direct hit, short of the crease",
            "a second run that was never there")


def _movement(rng, fs, bowler, away=False):
    """What the ball did, as a sentence opener. It leaves the bat (``away``) to
    find an edge, and comes in to hit pad or stumps."""
    if bowler.is_spin:
        if fs["spin"] >= 1.5:
            return rng.choice(("Sharp turn", "It ripped out of the rough", "Big turn and bounce"))
        return rng.choice(("The arm ball", "Drift, then a little turn", "Slower through the air"))
    if fs.reverse:
        return rng.choice(("Late reverse swing", "It reversed away late" if away else "It reversed in late"))
    if fs["swing"] >= 1.35:
        return rng.choice(("It swung away late", "A hooping outswinger", "Late swing") if away else
                          ("It swung back in late", "A hooping inswinger", "Late swing"))
    if fs["seam"] >= 1.25:
        return rng.choice(("It nipped away off the seam", "Seam movement", "It jagged away") if away else
                          ("It nipped back off the seam", "Seam movement", "It jagged back in"))
    if bowler.pace >= 84:
        return rng.choice(("Too quick", "Sheer pace", "It climbed off a length" if away else "Quick and full"))
    return rng.choice(("A nagging length", "Just a hint of movement", "Tempted outside off") if away else
                      ("A nagging length", "It kept a little low", "Full and straight"))


def wicket_words(rng, kind, post, fs, bowler):
    """How it happened, from what the ball and the pitch were doing."""
    if kind == "Stumped":
        return rng.choice(_STUMPED).capitalize()
    if kind == "Run Out":
        return rng.choice(_RUN_OUT).capitalize()
    if kind == "Hit Wicket":
        return "Back onto the stumps"
    if kind != "Caught":
        return f"{_movement(rng, fs, bowler)}, {rng.choice(_BOWLED if kind == 'Bowled' else _LBW)}"
    if post == "bowler":
        return "Driven straight back, held in the follow-through"
    if post == "keeper":
        return (f"{_movement(rng, fs, bowler, away=True)}, "
                f"{rng.choice(('a thin edge behind', 'feathered through to the keeper'))}")
    if "slip" in post:
        return f"{_movement(rng, fs, bowler, away=True)}, edged to {post}"
    if post in ("gully", "leg gully"):
        return f"{rng.choice(('Squared up', 'Fending at it'))}, taken at {post}"
    if post in ("short leg", "silly point"):
        return f"Bat and pad, {post} dives for it"
    if post in _DEEP:
        return f"{rng.choice(('Holed out', 'A top edge', 'Miscued, straight'))} to {post}"
    return f"{rng.choice(('Chipped', 'Driven in the air', 'A leading edge'))} to {post}"


# ── landmarks ────────────────────────────────────────────────────────

_RUNS = {50: "Fifty for", 100: "HUNDRED for", 150: "150 for", 200: "DOUBLE HUNDRED for",
         250: "250 for", 300: "TRIPLE HUNDRED for", 400: "400 for"}
_STANDS = (50, 100, 150, 200, 300)


def _passed(marks, was, now):
    return next((m for m in marks if was < m <= now), None)


def _name(players, rid):
    return next(p["name"] for p in players if _id(p) == rid)


def milestones(state, view, sid, rid, was, label):
    """Events this ball brought up. ``was`` is (batter, stand, total, wickets)."""
    out, order = [], view["batting_order"]
    bat, bowl = view["bat_stats"][sid], view["bowl_stats"][rid]
    mark = _passed(_RUNS, was[0], bat["runs"])
    if mark:
        out.append(event(view, "fifty" if mark == 50 else "hundred",
                         f"{_RUNS[mark]} {_name(order, sid)}, {bat['runs']} from {bat['balls']} balls",
                         label, sid, mark))
    mark = _passed(_STANDS, was[1], view["partnership_runs"])
    if mark:
        pair = [order[view[k]]["name"] for k in ("striker_idx", "non_striker_idx")]
        out.append(event(view, "stand", f"{mark} stand between {pair[0]} and {pair[1]}", label,
                         size=mark))
    if view["total_runs"] != was[2]:
        out += _team_landmarks(state, view, was[2], label)
    if bowl["wickets"] != was[3]:
        out += _bowling_landmarks(state, view, rid, bowl, label)
    return out


def _team_landmarks(state, view, was, label):
    n, side = state["innings_no"], M.batting_idx(state)
    if n == 1:
        return []
    code, out = M.team(state, side)["code"], []
    lead = M.lead(state, side)
    before = lead - (view["total_runs"] - was)
    if n == 2:
        safe = D.FORMATS[state["fmt"]]["follow_on"]
        if before <= -safe < lead:
            out.append(event(view, "safe", f"{code} save the follow-on", label))
        if before <= 0 < lead:
            out.append(event(view, "lead", f"{code} take a first-innings lead", label))
    elif n == 3 and before <= 0 < lead:
        out.append(event(view, "lead", f"{code} wipe off the deficit and go ahead", label))
    return out


def _bowling_landmarks(state, view, rid, bowl, label):
    name, out = _name(view["bowl_xi"], rid), []
    if view["streak"].get(rid) == 3:
        out.append(event(view, "hat", f"HAT-TRICK for {name}!", label, rid, 3))
    before = sum(inn["bowl_stats"].get(rid, {}).get("wickets", 0) for inn in state["archive"]
                 if inn["bowl"] == M.bowling_idx(state))
    figures = f"{bowl['wickets']} for {bowl['runs']}"
    if before + bowl["wickets"] == 10 and before:
        out.append(event(view, "five", f"TEN in the match for {name}, {figures} this innings",
                         label, rid, 10))
    elif bowl["wickets"] == 5:
        out.append(event(view, "five", f"FIVE-FOR for {name}, {figures}", label, rid, 5))
    return out


# ── the day ──────────────────────────────────────────────────────────

def sky_icon(sky):
    rain, cloud = sky["rain_chance"], sky["cloud_cover"]
    return ("🌧️" if rain >= 45 else "🌦️" if rain >= 25 else
            "☁️" if cloud >= 60 else "⛅" if cloud >= 25 else "☀️")


def sky_words(sky):
    look = "overcast" if sky["cloud_cover"] >= 60 else "some cloud" if sky["cloud_cover"] >= 25 else "clear"
    return f"{round(sky['temperature_c'])}°C, {look}, rain {round(sky['rain_chance'])}%"


def sky_line(sky):
    return f"{sky_icon(sky)} {sky_words(sky)}"


def lost_line(stop):
    overs = f"{stop['overs']} over{'' if stop['overs'] == 1 else 's'} lost"
    return f"🌧️ Rain stops play, {overs}" if stop["kind"] == "rain" else f"🌥️ Bad light, {overs}"


def session_parts(state, done):
    """``(["ALP 84/2"], "ALP's session")``: what each side did, and whose it was."""
    codes = [t["code"] for t in state["teams"]]
    played = [f"{codes[i]} {done['runs'][i]}/{done['wickets'][i]}" for i in (0, 1)
              if done["runs"][i] or done["wickets"][i]]
    if done["washed"]:
        return played, "Hardly any play" if done["overs"] else "No play"
    return played, ("Honours even" if done["winner"] is None else
                    f"{codes[done['winner']]}'s session")


def session_line(state, done):
    """``Morning: ALP 84/2 in 10 overs. ALP's session``"""
    played, verdict = session_parts(state, done)
    if done["washed"]:
        return f"{done['name']}: {verdict.lower()}"
    return f"{done['name']}: {', '.join(played) or 'no runs'} in {done['overs']} overs. {verdict}"


def day_line(state, number):
    """``LIO's day, 2 sessions to 1``"""
    played = [s["winner"] for s in state["sessions"] if s["day"] == number and not s["washed"]]
    if not played:
        return "The weather won the day"
    best = max((0, 1), key=played.count)
    more, less = played.count(best), played.count(1 - best)
    if more == less:
        return "An even day"
    return f"{state['teams'][best]['code']}'s day, {count(more, 'session')} to {less}"


def not_out(view):
    """``Imran Ali 52* · Samir Rao 8*``, or an empty string before the first ball."""
    pair = [view["batting_order"][i] for i in
            dict.fromkeys((view["striker_idx"], view["non_striker_idx"]))]
    if not cm.balls_bowled(view):
        return ""
    return " · ".join(f"{p['name']} {view['bat_stats'][_id(p)]['runs']}*" for p in pair)


def close_line(day):
    """``Stumps, Day 2: ALP 284/6 (ALP lead by 41)``"""
    score = (f"{day['runs']} all out" if day["all_out"] else
             f"{day['runs']}/{day['wickets']}" + (" dec" if day["declared"] else ""))
    return f"Stumps, Day {day['day']}: {day['code']} {score} ({day['situation']})"


def count(n, thing):
    """``1 over``, ``2 overs``"""
    return f"{n} {thing}{'' if n == 1 else 's'}"


def finish_line(state):
    """How close it was, to go under the result. Empty after a forfeit."""
    result, clock = state["result"], state["clock"]
    if result["kind"] not in (M.RUNS, M.WICKETS, M.INNINGS_WIN, M.DRAW, M.TIE):
        return ""
    last = state["archive"][-1]
    left = D.per_day(state["fmt"]) * (D.DAYS + 1 - clock["day"]) - clock["pos"]
    code = M.team(state, last["bat"])["code"]
    if result["kind"] == M.DRAW:
        if last["n"] == M.R.INNINGS:
            short, standing = M.target(state) - last["runs"], 10 - last["wickets"]
            line = (f"Nine down, and {code}'s last pair hold out, {short} short" if standing == 1 else
                    f"{code} hang on with {standing} wickets left, {short} short" if standing <= 3 else
                    f"{code} finish {short} short with {standing} wickets left")
        else:
            gap = M.lead(state, last["bat"])
            line = (f"{code} were {abs(gap)} {'ahead' if gap > 0 else 'behind'} when time ran out"
                    if gap else "Scores were level when time ran out")
        return line + (f". Hands shaken with {count(state['shaken'], 'over')} to go"
                       if state.get("shaken") else "")
    if result["kind"] == M.TIE:
        return "Four innings, five days, and nothing between them"
    if state["follow_on"] and result["winner"] == state["order"][2]:
        return "They followed on, and won! Test cricket hardly ever sees it"
    if (result["kind"], result["margin"]) == (M.WICKETS, 1) or (
            result["kind"] == M.RUNS and result["margin"] <= 10):
        return "It does not get closer than that"
    if left <= D.per_day(state["fmt"]) // 6:
        return (f"Won with {count(left, 'over')} left in the match" if left else
                "Won in the last over of the match")
    if clock["day"] <= 3:
        return f"All over inside {('two', 'three')[max(0, clock['day'] - 2)]} days"
    return f"Won on day {clock['day']}, with {count(left, 'over')} to spare"


#: Ways to sum up a spell. Each list is used in turn, so the same kind of spell
#: doesn't read the same twice running.
_SAID = {
    "collapse": ("{bat} are collapsing", "{bowl} run through {bat}", "Wickets tumble for {bat}"),
    "quick": ("Two quick wickets for {bowl}", "{bowl} strike twice in a hurry",
              "A double blow, and {bat} are rocking"),
    "two": ("{bowl} strike twice", "Two wickets, and it's {bowl}'s spell", "A double blow for {bat}"),
    "one": ("{bowl} strike", "A breakthrough for {bowl}", "{bowl} get the wicket they wanted"),
    "runs": ("A wicket, but the runs keep coming", "{bowl} strike, {bat} hit back"),
    "drop": ("A let-off that could cost plenty", "A chance goes down"),
    "last": ("The last pair hang on", "The last pair won't go away"),
    "fast": ("{bat} cut loose", "{bat} take on the bowling", "Runs everywhere for {bat}"),
    "slow": ("Hard, patient Test cricket", "{bowl} give nothing away", "Every run has to be earned"),
    "build": ("{bat} dig in and build", "Solid work from {bat}", "{bat} see off the spell"),
    "top": ("{bat} on top", "{bat} keep the board moving", "{bat} look at home"),
}
#: A hat-trick, a hundred or a five-for is the story of any spell it comes in.
_FEAT = 85


def _spells_so_far(state):
    """How many of the match's set spells are over."""
    clock = state["clock"]
    return 6 * clock["day"] + sum(end <= clock["pos"] for end in
                                  D.marks(D.per_day(state["fmt"]), clock["day"]))


def headline(state, view, report):
    """The spell in one sentence. ``view`` is the innings it was bowled in."""
    codes = [t["code"] for t in state["teams"]]
    bat, bowl = codes[report["bat"]], codes[1 - report["bat"]]
    overs, wickets, down = len(report["overs"]), report["wickets"], view["total_wickets"]
    if report["innings_end"] == "declared":
        return f"{bat} declare"
    if not overs:
        return "No play"
    if report["innings_end"] == "all out":
        return f"{bat} are {'skittled' if view['total_runs'] < 100 else 'bowled out'} for {view['total_runs']}"
    if report["innings_end"] == "won":
        return f"{bat} {'scramble' if down >= 8 else 'stroll' if down <= 3 else 'get'} home"
    feats = [e for e in report["events"] if weight(e) >= _FEAT]
    if feats:
        return max(feats, key=weight)["text"].split(",")[0]
    if wickets in (1, 2):
        gone = max((e for e in report["events"] if e["k"] == "wicket"), key=lambda e: e["size"])
        if gone["size"] >= 50:
            name = _name(view["batting_order"], gone["who"])
            return (f"The big one! {name} is out for {gone['size']}" if wickets == 1 else
                    f"Two wickets, {name} among them")
    rate, par = report["runs"] / overs, D.PACE[D.per_day(state["fmt"])]["rate"]
    if wickets:
        kind = ("collapse" if wickets > 2 else ("quick" if overs <= 3 else "two") if wickets == 2 else
                "runs" if rate > 1.25 * par else "one")
        turn = down // wickets
    else:
        kind = ("drop" if any(e["k"] == "drop" for e in report["events"]) else "last" if down == 9 else
                "fast" if rate >= 1.4 * par else "slow" if rate <= 0.6 * par else
                "build" if rate < par else "top")
        turn = _spells_so_far(state)
    return _SAID[kind][turn % len(_SAID[kind])].format(bat=bat, bowl=bowl)
