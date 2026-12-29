"""What a team's match says about how it was run: the numbers behind "Last review".

Every finding is worth a number of runs, good or bad, against what is normal for
that part of a match, so a spell, a stand and a dropped catch can be compared and
the biggest ones are the ones told. A finding names players and figures, and a bad
one ends with what to try next time.

Pure: the same scorecard always gives the same review. Nothing here writes, rolls
a die or touches a result.
"""
from collections import defaultdict
from dataclasses import dataclass
import math

WICKET = 6.0                 # what a wicket is worth, in runs
FULL = 62.0                  # a net gain of this many runs is a very good night: 87 of 100
# Runs an over and wickets an over that are normal.
NORMAL = {"powerplay": (8.0, .27), "middle": (7.9, .27), "death": (10.3, .5)}


@dataclass
class Point:
    key: str
    title: str
    runs: float              # what it was worth: + helped, - hurt
    text: str
    tip: str = ""


def overs(balls):
    return f"{balls // 6}.{balls % 6}" if balls % 6 else str(balls // 6)


def _n(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def _cap(value, most):
    return max(-most, min(most, value))


def _sum(balls):
    legal = sum(1 for b in balls if b.get("legal"))
    return legal, sum(int(b.get("team_runs") or 0) for b in balls), sum(1 for b in balls if b.get("wicket"))


def _bowlers(balls):
    """``{name: [balls, runs, wickets]}`` in the order they came on."""
    out = {}
    for b in balls:
        row = out.setdefault(b.get("bowler") or "The bowler", [0, 0, 0])
        row[0] += int(bool(b.get("legal")))
        row[1] += int(b.get("conceded") or 0)
        row[2] += int(bool(b.get("bowler_wicket")))
    return out


def _batters(balls):
    out = {}
    for b in balls:
        row = out.setdefault(b.get("batter") or "The batter", [0, 0])
        row[0] += int(b.get("bat_runs") or 0)
        row[1] += int(b.get("faced") or 0)
    return out


def _normal(phase, match, t20):
    """Half what is normal anywhere, half what this pitch gave both teams."""
    legal, runs, _ = _sum([b for b in match if b.get("phase") == phase])
    here = runs * 6 / legal if legal else None
    if not t20:
        return here or 0, .25
    usual, wickets = NORMAL[phase]
    return usual + (0 if here is None else _cap(here - usual, 4) / 2), wickets


def _phases(balls, match, t20, batting):
    for phase in NORMAL:
        part = [b for b in balls if b.get("phase") == phase]
        legal, runs, wickets = _sum(part)
        if legal < 9:
            continue
        rate, falls = _normal(phase, match, t20)
        gain = runs - rate * legal / 6 - WICKET * (wickets - falls * legal / 6)
        title = {"powerplay": "Powerplay", "middle": "Middle-overs", "death": "Death-overs"}[phase]
        figures, when = f"{runs}/{wickets}", {"powerplay": f"the powerplay ({overs(legal)} overs)", "middle": f"{overs(legal)} middle overs", "death": f"the last {overs(legal)} overs"}[phase]
        if batting:
            top = max(_batters(part).items(), key=lambda r: (r[1][0], -r[1][1]))
            lead = f", {top[0]} {top[1][0]} off {top[1][1]}" if top[1][0] >= 12 else ""
            yield Point(f"bat_{phase}", f"{title} batting", _cap(gain * .8, 22), f"{figures} in {when}{lead}" if gain > 0 else f"only {figures} in {when}",
                        {"powerplay": "Send in batters who use the first six overs", "middle": "Keep turning the strike over", "death": "Keep a hitter and wickets for the end"}[phase]
                        if wickets < 3 else "Slow down for an over after a wicket")
        else:
            who = _bowlers(part)
            best = max(who.items(), key=lambda r: (r[1][2] * WICKET + rate * r[1][0] / 6 - r[1][1]))
            worst = max(who.items(), key=lambda r: r[1][1] - rate * r[1][0] / 6 - r[1][2] * WICKET)
            lead = f", {best[0]} {best[1][2]}/{best[1][1]}" if best[1][2] else f", {best[0]} {best[1][1]} off {_n(best[1][0], 'ball')}"
            bad = f", {worst[0]} went for {worst[1][1]} off {_n(worst[1][0], 'ball')}" if worst[1][1] >= 12 else ""
            yield Point(f"bowl_{phase}", f"{title} bowling", _cap(-gain * .8, 22), f"kept them to {figures} in {when}{lead}" if gain < 0 else f"gave {figures} in {when}{bad}",
                        {"powerplay": "Open with your best new-ball pair", "middle": "Bring a wicket-taker back in the middle", "death": "Keep two overs of your best bowler for the end"}[phase])


def _spells(balls, rate):
    """The bowler who made the difference, the one who got too few overs, and the changes that worked."""
    who = _bowlers(balls)
    if len(who) < 3:
        return
    worth = {name: rate * b / 6 - r + w * WICKET for name, (b, r, w) in who.items()}
    name = max(worth, key=worth.get)
    b, r, w = who[name]
    if w >= 2 or worth[name] >= 16:
        yield Point("spell", "The key spell", _cap(worth[name] * .6, 18), f"{name} took {w}/{r} in {overs(b)} overs" if w else f"{name} gave only {r} in {overs(b)} overs")
    # Someone cheap was left out while someone costly bowled on.
    cheap = [n for n, (b, r, w) in who.items() if 6 <= b <= 12 and r * 6 / b <= rate - 2]
    dear = [n for n, (b, r, w) in who.items() if b >= 18 and r * 6 / b >= rate + 2.5 and w <= 1]
    if cheap and dear:
        low, high = min(cheap, key=lambda n: who[n][1] / who[n][0]), max(dear, key=lambda n: who[n][1])
        cost = (who[high][1] / who[high][0] - who[low][1] / who[low][0]) * 6
        yield Point("use", "Use of bowlers", -_cap(cost, 12), f"{high} went for {who[high][1]} in {overs(who[high][0])} overs while {low} ({who[low][2]}/{who[low][1]}) got only {overs(who[low][0])}",
                    f"Give {low} the full overs")
    # A new spell that struck in its first over.
    last, starts, struck = {}, 0, []
    seen = []
    for b in balls:
        if not seen or seen[-1][0] != b.get("over"):
            seen.append((b.get("over"), b.get("bowler"), []))
        seen[-1][2].append(b)
    for i, (over, bowler, part) in enumerate(seen):
        if i > 1 and last.get(bowler) != (over or 0) - 2:
            starts += 1
            if any(b.get("bowler_wicket") for b in part):
                struck.append(bowler)
        last[bowler] = over or 0
    if starts >= 3 and len(struck) >= 2:
        yield Point("changes", "Bowling changes", _cap(len(struck) * 4.5 - starts * .8, 14), f"{len(struck)} of {starts} bowling changes took a wicket in their first over")
    elif starts >= 5 and not struck:
        yield Point("changes", "Bowling changes", -6, f"none of {starts} bowling changes brought a wicket at once", "Change the bowler as soon as a stand settles")
    for over, bowler, part in seen:
        cost = sum(int(b.get("team_runs") or 0) for b in part)
        if cost >= 21:
            yield Point("big_over", "One bad over", -_cap(cost - rate, 14), f"over {over} by {bowler} cost {cost}", "Set a defensive field when an over starts badly")
            break


def _types(balls, rate):
    """Pace against spin on this pitch."""
    from services.stats_hub.book import pace_or_spin
    kinds = defaultdict(lambda: [0, 0, 0])
    for b in balls:
        kind = pace_or_spin(b.get("bowler_style"))
        if kind:
            kinds[kind][0] += int(bool(b.get("legal")))
            kinds[kind][1] += int(b.get("conceded") or 0)
            kinds[kind][2] += int(bool(b.get("bowler_wicket")))
    if len(kinds) < 2 or min(k[0] for k in kinds.values()) < 12:
        return
    econ = {k: (v[1] - WICKET * v[2]) * 6 / v[0] for k, v in kinds.items()}
    good, bad = sorted(econ, key=econ.get)
    gap = econ[bad] - econ[good]
    b, r, w = kinds[good]
    if gap < 4:
        return
    if b >= kinds[bad][0]:
        yield Point("types", "Reading the pitch", _cap(gap * .9, 9), f"leaned on {good}: {w}/{r} in {overs(b)} overs")
    else:
        yield Point("types", "Reading the pitch", -_cap(gap * .9, 9), f"{good} worked ({w}/{r} in {overs(b)} overs), but {bad} bowled more ({_figures(kinds[bad])})", f"Bowl more {good} when it is working")


def _figures(row):
    return f"{row[2]}/{row[1]} in {overs(row[0])}"


def _stands(match, ours):
    """The biggest stand of one side, as (runs, balls, two names)."""
    stands = [s for s in match.stands if (s.get("team") == ours) and len(s.get("names") or ()) == 2]
    return max(stands, key=lambda s: s.get("runs") or 0) if stands else None


def _collapse(balls):
    """Most wickets inside 15 balls, and the runs that came with them."""
    falls, runs = [], 0
    for i, b in enumerate(balls):
        runs += int(b.get("team_runs") or 0)
        if b.get("wicket"):
            falls.append((i, runs))
    best = (0, 0)
    for i in range(len(falls)):
        for j in range(i, len(falls)):
            if falls[j][0] - falls[i][0] <= 18:
                best = max(best, (j - i + 1, -(falls[j][1] - falls[i][1])))
    return best[0], -best[1]


def _batting(match, balls, rate):
    legal, runs, wickets = _sum(balls)
    if legal < 30:
        return
    dots = sum(1 for b in balls if b.get("legal") and not b.get("team_runs"))
    share = dots * 100 / legal
    if share >= 44:
        yield Point("dots", "Dot balls", -_cap((share - 36) * .8, 13), f"{dots} dot balls in {overs(legal)} overs", "Take the single: rotate more in the middle")
    elif share <= 30:
        yield Point("dots", "Running and rotating", _cap((36 - share) * .8, 10), f"only {dots} dot balls in {overs(legal)} overs")
    sixes = sum(1 for b in balls if int(b.get("bat_runs") or 0) == 6)
    if sixes >= 9:
        yield Point("sixes", "Six hitting", _cap((sixes - 6) * 1.5, 12), f"{sixes} sixes")
    stand = _stands(match, balls[0].get("team"))
    if stand and stand["runs"] >= 55:
        a, b = stand["names"]
        yield Point("stand", "The big stand", _cap(stand["runs"] * .14 + (stand["runs"] - rate * stand["balls"] / 6) * .25, 18), f"{a} and {b} put on {stand['runs']} off {stand['balls']}")
    lost, cost = _collapse(balls)
    if lost >= 3 and cost <= 14:
        yield Point("collapse", "The collapse", -_cap(6 * lost - 5, 22), f"{lost} wickets fell for {_n(cost, 'run')}", "After a wicket, play one quiet over")
    elif runs >= 100 and wickets <= 3:
        yield Point("hands", "Wickets in hand", 6, f"lost only {_n(wickets, 'wicket')}")


def _fielding(match, team, balls):
    dropped = [b for b in balls if b.get("dropped_catch")]
    if len(dropped) >= 2:
        who = dropped[0].get("batter")
        yield Point("drops", "Catching", -_cap(4.5 * len(dropped), 14), f"{len(dropped)} catches went down" + (f", one off {who}" if who else ""), "Put your best fielders where the catches go")
    direct = sum(int(r.get("direct_runouts") or 0) + int(r.get("assisted_runouts") or 0) + int(r.get("unclassified_runouts") or 0)
                 for r in match.fielding if r.get("team") == team)
    if direct >= 2:
        yield Point("runouts", "Fielding", 4 * direct, f"{direct} run-outs")
    wide = sum(1 for b in balls if not b.get("legal"))
    if wide >= 8:
        yield Point("extras", "Wides and no-balls", -_cap(wide * 1.1, 14), f"{wide} wides and no-balls gave away more than an over", "Use steadier bowlers when the ball is wet or old")


def _chase(chasing, won, legal, runs, wickets, target, total):
    if chasing:
        left = total - legal
        if won:
            yield Point("chase", "The chase", _cap(4 + left * .35 + (target - 165) * .12, 16), f"chased {target} with {_n(left, 'ball')} left" if left else f"chased {target} off the last ball")
        elif won is False and wickets <= 5 and target - runs > 1:
            yield Point("chase", "The chase", -_cap(16 - 2 * wickets, 14), f"lost by {target - 1 - runs} with {10 - wickets} wickets still in hand", "Attack earlier when the rate goes above ten")
        elif won is False and target - 1 - runs <= 8:
            yield Point("chase", "The chase", 3, f"took it close: lost by {_n(target - 1 - runs, 'run')}")
    elif won and target <= 166:
        yield Point("defend", "Defending the total", _cap(6 + (166 - target) * .25, 16), f"defended only {target - 1}")


def _impact(match, team_name):
    from services.stats_hub.book import norm
    context = next((l["match_evidence"] for l in match.lines if isinstance(l.get("match_evidence"), dict)), {})
    ours = {str(l.get("user_id")) for l in match.lines if norm(l.get("team_name")) == norm(team_name)}
    for used in context.get("impact_players") or []:
        if str(used.get("user_id")) not in ours or not used.get("in_roster_id"):
            continue
        line = next((l for l in match.lines if str(l.get("roster_id")) == str(used["in_roster_id"]) and str(l.get("user_id")) == str(used.get("user_id"))), None)
        if not line:
            continue
        runs, wickets, spent = (int(line.get(k) or 0) for k in ("bat_runs", "bowl_wickets", "bowl_runs"))
        name = line.get("name") or "The Impact Player"
        if runs >= 25 or wickets >= 2:
            said = f"{runs} off {int(line.get('bat_balls') or 0)}" if runs >= 25 else f"{wickets}/{spent}"
            yield Point("impact", "The Impact Player", _cap(4 + max(runs * .15, wickets * 3), 14), f"{name} came in and made it count: {said}")
        elif not line.get("batted") and not line.get("bowled"):
            yield Point("impact", "The Impact Player", -5, f"{name} came in but neither batted nor bowled", "Bring the Impact Player on while there is work left")


def points(match, team_name, won, log_points=()):
    """Every finding about one side, the most telling first. ``won`` is True, False or None (tie, no result)."""
    from services.stats_hub.book import norm
    balls = list(match.balls or ())
    bat = [b for b in balls if norm(b.get("team")) == norm(team_name)]
    bowl = [b for b in balls if norm(b.get("opponent")) == norm(team_name)]
    if len(bat) < 12 or len(bowl) < 12:
        return []
    total = next((int(l["record_detail"].get("overs") or 20) for l in match.lines if isinstance(l.get("record_detail"), dict)), 20) * 6
    t20 = total == 120 and (match.ball_format or "T20") == "T20"
    legal, runs, _ = _sum(balls)
    rate = max(4.0, runs * 6 / legal) if legal else 8.0
    if t20:
        rate = (rate + 8.4) / 2
    found = [*_phases(bat, balls, t20, True), *_phases(bowl, balls, t20, False), *_spells(bowl, rate), *_types(bowl, rate),
             *_batting(match, bat, rate), *_fielding(match, bowl[0].get("opponent"), bowl), *_impact(match, team_name)]
    stand = _stands(match, bowl[0].get("team"))
    if stand and stand["runs"] >= 65:
        a, b = stand["names"]
        found.append(Point("broke", "Breaking stands", -_cap(stand["runs"] * .16, 15), f"{a} and {b} were allowed to add {stand['runs']} off {stand['balls']}", "Change ends or pace once a stand passes 30"))
    elif stand and stand["runs"] <= 32 and _sum(bowl)[2] >= 7:
        found.append(Point("broke", "Breaking stands", 9, f"no stand was allowed past {stand['runs']}"))
    chasing = bat[0].get("innings") == 2
    first, second = (bowl, bat) if chasing else (bat, bowl)
    if t20:
        l2, r2, w2 = _sum(second)
        found += _chase(chasing, won, l2, r2, w2, _sum(first)[1] + 1, total)
    found += log_points
    return sorted((p for p in found if abs(p.runs) >= 2.5), key=lambda p: (-abs(p.runs), p.key))


def score(found, won):
    """0-100: the findings together, with a little for the result. Two sides of one match share about 110."""
    # The parts of a match overlap with the stories inside them, so many findings count for less each.
    net = sum(p.runs for p in found) / (1 + .09 * len(found)) + (6 if won else -6 if won is False else 0)
    return int(round(max(5, min(98, 54 + 44 * math.tanh(net / FULL)))))


def _pick(found, good, before, most=3):
    """The strongest of one kind. What led last time steps back when another is nearly as strong."""
    rows = [p for p in found if (p.runs > 0) == good]
    if len(rows) > 1 and rows[0].key in before and abs(rows[1].runs) >= .6 * abs(rows[0].runs):
        rows[0], rows[1] = rows[1], rows[0]
    return rows[:most]


def _lead(value, won):
    if won:
        return "A complete performance" if value >= 80 else "Won well" if value >= 62 else "Won, with things to fix"
    if won is False:
        return "Lost, but a lot went right" if value >= 58 else "Close to it, but short" if value >= 42 else "A hard match"
    return "Nothing between the teams"


def _first(text):
    return text[:1].upper() + text[1:]


def review(match, team_name, won, log_points=(), last_best=(), last_improve=()):
    """``{score, best, improve, summary}`` or None without ball-by-ball figures. ``last_*`` are the keys told last time."""
    found = points(match, team_name, won, log_points)
    if not found:
        return None
    value = score(found, won)
    best, improve = _pick(found, True, last_best), _pick(found, False, ())
    again = lambda p: ", again" if p.key in last_improve else ""
    said = f"{_lead(value, won)}: {value}/100."
    if best:
        said += f" Best: {best[0].text}."
    if improve:
        said += f" To work on: {improve[0].text}{again(improve[0])}."
    row = lambda p, bad=False: dict(key=p.key, title=p.title, detail=_first(p.text) + (again(p) if bad else "") + "." + (f" {p.tip}." if bad and p.tip else ""), runs=round(p.runs))
    return dict(score=value, best=[row(p) for p in best], improve=[row(p, True) for p in improve], summary=said)
