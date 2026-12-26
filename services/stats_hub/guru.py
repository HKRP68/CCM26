"""Statsguru: any question about the recorded matches, asked with filters.

``ask`` reads one kind of figure (batting, bowling, fielding or team results),
keeps what the filters allow, adds it up by up to two things and ranks it. The
named reports in ``reports`` are questions saved in this form, so a figure has
one calculation however it is reached.

Two rules hold everywhere. Something that was not recorded is left out and
counted as unknown, never read as a zero. A question about single balls (an
over, a phase, one bowler) uses only matches recorded ball by ball.
"""
from collections import OrderedDict, defaultdict
import re

from services.stats_hub import book as B, facts as F
from services.stats_hub.book import norm, num, rate
from services.stats_hub.chances import CLOSE

KINDS = OrderedDict([("bat", "Batting"), ("bowl", "Bowling"), ("field", "Fielding"), ("team", "Team results")])
BRACKETS = ((95, 200, "95 and above"), (90, 94, "90 to 94"), (85, 89, "85 to 89"), (80, 84, "80 to 84"), (75, 79, "75 to 79"), (0, 74, "74 and below"))
PHASE = dict(pp="Powerplay", mid="Middle overs", dth="Death overs")
RESULT = dict(W="Won", L="Lost", T="Tied")
PAGE, MOST = 25, 100
PEOPLE = ("bat", "bowl", "field")
BALLS = ("bat", "bowl")


def bracket(value):
    return next((name for low, high, name in BRACKETS if value is not None and low <= value <= high), None)


def tier(price, bounds):
    """A price against the season's own prices: thirds, not fixed amounts."""
    if price is None or not bounds:
        return None
    return "Lower third of prices" if price <= bounds[0] else "Middle third of prices" if price <= bounds[1] else "Top third of prices"


def batting_role(first):
    return None if first is None else "Batting first" if first else "Chasing"


# name: (label, kinds it applies to, needs balls, value(side, line, ball, deal))
# A value is the text shown, or None when it was not recorded.
DIMS = OrderedDict([
    ("player", ("Player", PEOPLE, False, lambda s, l, b, d: l.name)),
    ("team", ("Team", tuple(KINDS), False, lambda s, l, b, d: s.team["name"])),
    ("opponent", ("Opponent", tuple(KINDS), False, lambda s, l, b, d: s.opp["name"])),
    ("manager", ("Manager", tuple(KINDS), False, lambda s, l, b, d: s.manager)),
    ("rival", ("Opposing manager", tuple(KINDS), False, lambda s, l, b, d: s.other.manager)),
    ("season", ("Season", tuple(KINDS), False, lambda s, l, b, d: s.book.name)),
    ("stadium", ("Stadium", tuple(KINDS), False, lambda s, l, b, d: s.match.venue or None)),
    ("pitch", ("Pitch", tuple(KINDS), False, lambda s, l, b, d: s.match.pitch or None)),
    ("stage", ("Stage", tuple(KINDS), False, lambda s, l, b, d: "Knockouts" if F.KNOCKOUT(s.match.stage) else "League stage")),
    ("result", ("Result", tuple(KINDS), False, lambda s, l, b, d: RESULT.get(s.res))),
    ("innings", ("Batting first or chasing", tuple(KINDS), False, lambda s, l, b, d: batting_role(s.first))),
    ("toss", ("Toss", tuple(KINDS), False, lambda s, l, b, d: None if s.toss is None else "Won the toss" if s.toss else "Lost the toss")),
    ("position", ("Batting position", ("bat",), False, lambda s, l, b, d: f"No. {l.pos}" if l.pos else None)),
    ("rating", ("Rating bracket", PEOPLE, False, lambda s, l, b, d: bracket(l.rating))),
    ("role", ("Player role", PEOPLE, False, lambda s, l, b, d: l.role)),
    ("gender", ("Recorded gender", PEOPLE, False, lambda s, l, b, d: l.gender)),
    ("hand", ("Batting hand", ("bat",), False, lambda s, l, b, d: l.hand and f"{l.hand}-handed")),
    ("style", ("Bowling type", ("bowl",), False, lambda s, l, b, d: l.style)),
    ("impact", ("Impact Player", PEOPLE, False, lambda s, l, b, d: None if l.impact is None else "Impact Player" if l.impact else "Playing XI")),
    ("captain", ("Captain", PEOPLE, False, lambda s, l, b, d: "Captain" if l.captain else "Not captain")),
    ("acquisition", ("How acquired", PEOPLE, False, lambda s, l, b, d: d and d["label"])),
    ("price", ("Price", PEOPLE, False, lambda s, l, b, d: d and d["tier"])),
    ("round", ("Draft round", PEOPLE, False, lambda s, l, b, d: d and d["round"] and f"Round {d['round']}")),
    ("phase", ("Phase", BALLS, True, lambda s, l, b, d: PHASE.get(b.phase))),
    ("over", ("Over", BALLS, True, lambda s, l, b, d: f"Over {b.over}" if b.over else None)),
    ("ball", ("Ball of the over", BALLS, True, lambda s, l, b, d: f"Ball {b.nth}" if b.nth else None)),
    ("bowler", ("Bowler faced", ("bat",), True, lambda s, l, b, d: b.wl and b.wl.name)),
    ("bowling", ("Bowling type faced", ("bat",), True, lambda s, l, b, d: b.wl and b.wl.style)),
    ("batter", ("Batter bowled to", ("bowl",), True, lambda s, l, b, d: b.bl and b.bl.name)),
    ("batterhand", ("Batter's hand", ("bowl",), True, lambda s, l, b, d: b.bl and b.bl.hand and f"{b.bl.hand}-handed")),
    ("pressure", ("Pressure", BALLS, True, lambda s, l, b, d: None if b.press is None else "Under pressure" if b.press >= CLOSE else "Not under pressure")),
    ("uphill", ("Opponent's rating", BALLS, True, lambda s, l, b, d: _uphill(l, b))),
])
#: Narrow with a number instead of a name.
RANGES = OrderedDict([
    ("minrating", "Lowest rating"), ("maxrating", "Highest rating"), ("minprice", "Lowest price (lakh)"), ("maxprice", "Highest price (lakh)"),
    ("minm", "Fewest matches"), ("minb", "Fewest balls"), ("from", "From date"), ("to", "To date")])

# key: (label, better, floor). A floor is the sample a rate needs before it is ranked.
FIGURES = dict(
    bat=OrderedDict(m=("Mat", 0, None), i=("Inns", 0, None), r=("Runs", 1, None), b=("Balls", 1, None), hs=("Best", 1, None), avg=("Avg", 1, "out"), sr=("SR", 1, "b"),
                    s4=("4s", 1, None), s6=("6s", 1, None), bnd=("Boundaries", 1, None), f30=("30+", 1, None), f50=("50s", 1, None), f100=("100s", 1, None),
                    dots=("Dots", 1, None), dotp=("Dot %", -1, "b"), out=("Outs", 1, None), dk=("Ducks", 1, None), gdk=("Golden ducks", 1, None),
                    share=("% of team runs", 1, "b"), won=("Won", 1, None), potm=("POTM", 1, None), wpa=("Win % added", 1, None)),
    bowl=OrderedDict(m=("Mat", 0, None), i=("Inns", 0, None), o=("Overs", 0, None), rc=("Runs", 1, None), w=("Wkts", 1, None), bf=("Best", 1, None), econ=("Econ", -1, "b"),
                     avg=("Avg", -1, "w"), sr=("SR", -1, "w"), dots=("Dots", 1, None), dotp=("Dot %", 1, "b"), mdn=("Maidens", 1, None), w3=("3w", 1, None), w5=("5w", 1, None),
                     c4=("4s hit", 1, None), c6=("6s hit", 1, None), cb=("Boundaries hit", 1, None), ex=("Extras", 1, None), nil=("Wicketless", 1, None),
                     won=("Won", 1, None), potm=("POTM", 1, None), wpa=("Win % added", 1, None)),
    field=OrderedDict(m=("Mat", 0, None), dis=("Dismissals", 1, None), ct=("Catches", 1, None), st=("Stumpings", 1, None), ro=("Run-outs", 1, None), drop=("Drops", 1, None),
                      cp=("Catch %", 1, "chances"), won=("Won", 1, None), potm=("POTM", 1, None)),
    team=OrderedDict(m=("Mat", 0, None), won=("Won", 1, None), lost=("Lost", 1, None), tied=("Tied", 0, None), wp=("Win %", 1, "m"), hs=("Highest", 1, None), low=("Lowest", -1, None),
                     r=("Runs", 1, None), rr=("Run rate", 1, None), wl=("Wkts lost", 1, None), rc=("Conceded", 1, None), econ=("Rate against", -1, None), w=("Wkts taken", 1, None)))
SHOWN = dict(bat=("m", "i", "r", "b", "hs", "avg", "sr", "s4", "s6", "f50", "f100"), bowl=("m", "i", "o", "w", "rc", "bf", "econ", "avg", "sr", "dotp"),
             field=("m", "dis", "ct", "st", "ro", "drop", "cp"), team=("m", "won", "lost", "tied", "wp", "hs", "low", "rr", "econ"))
FIRST = dict(bat="r", bowl="w", field="dis", team="won")
WORDS = dict(b="balls", out="dismissals", w="wickets", m="matches", chances="chances")


class Wrong(ValueError):
    """A question that can't be asked, with words for the person asking."""


def _uphill(line, ball):
    """How the other player's card compares, both as rated on the day."""
    mine, theirs = (ball.brat, ball.wrat) if ball.bl is line else (ball.wrat, ball.brat)
    if mine is None or theirs is None:
        return None
    return "Rated higher than the player" if theirs > mine else "Not rated higher"


# ── What is being asked ──────────────────────────────────────────────

def parse(given):
    """A question from an address: ``{name: text}``, or a list of them."""
    get = lambda k, default="": str(given.get(k) or default).strip()[:200]
    kind = get("kind", "bat")
    if kind not in KINDS:
        raise Wrong("Choose batting, bowling, fielding or team results.")
    by = [x for x in get("by", "team" if kind == "team" else "player").split(",") if x]
    if not 1 <= len(by) <= 2 or len(set(by)) != len(by) or any(x not in DIMS or kind not in DIMS[x][1] for x in by):
        raise Wrong("Group by one or two of the things on the list.")
    want = {name: {F.slug(v) for v in get(name).split(",") if v.strip()} for name in DIMS if get(name)}
    if any(kind not in DIMS[name][1] for name in want):
        raise Wrong("One of those filters doesn't apply to these figures.")
    limits = {}
    for name in RANGES:
        text = get(name)
        if not text:
            continue
        if name in ("from", "to"):
            text = re.sub(r"[^0-9]", "", text)
            if len(text) != 8:
                raise Wrong("Dates look like 2027-01-31.")
            limits[name] = f"{text[:4]}-{text[4:6]}-{text[6:]}"
        elif not text.isdigit() or len(text) > 7:
            raise Wrong(f"{RANGES[name]} must be a whole number.")
        else:
            limits[name] = int(text)
    figures = FIGURES[kind]
    sort = get("sort", FIRST[kind])
    if sort not in figures:
        raise Wrong("That figure isn't one of these.")
    if get("span", "this") not in ("this", "all"):
        raise Wrong("Choose this tournament or all seasons.")
    number = lambda k, default, top: min(top, max(1, int(get(k)))) if get(k).isdigit() else default
    return dict(kind=kind, by=by, want=want, limits=limits, sort=sort, single=get("view") == "innings", span="all" if get("span") == "all" else "this",
                way=get("dir") if get("dir") in ("asc", "desc") else None, page=number("page", 1, 10000), size=number("size", PAGE, MOST),
                per=number("per", 0, 20), sims=get("sims") if get("sims") in ("real", "sim") else "")


def _deals(session, tour):
    from services.stats_hub import investment
    return investment.deals(session, tour)


def seasons_of(session, tour, span):
    if span not in ("this", "all"):
        raise Wrong("Choose this tournament or all seasons.")
    if span == "this":
        return [tour]
    from services.stats_hub import seasons
    return seasons.like(session, tour)


# ── Adding up ────────────────────────────────────────────────────────

ZERO = dict(bat=dict(r=0, b=0, s4=0, s6=0, out=0, dots=0, seen=0, f30=0, f50=0, f100=0, dk=0, gdk=0, team=0, share=0, won=0, potm=0, wpa=0.0, known=0),
            bowl=dict(rc=0, b=0, w=0, dots=0, seen=0, mdn=0, w3=0, w5=0, c4=0, c6=0, ex=0, nil=0, won=0, potm=0, wpa=0.0, known=0),
            field=dict(ct=0, st=0, ro=0, drop=0, caught=0, chances=0, won=0, potm=0, known=0),
            team=dict(won=0, lost=0, tied=0, r=0, b=0, wl=0, rc=0, bb=0, w=0))


def ask(session, tour, question):
    """Rank the answer. ``question`` is what ``parse`` returns."""
    q, kind = question, question["kind"]
    names = [*q["by"], *(n for n in q["want"] if n not in q["by"])]
    balls = any(DIMS[n][2] for n in names)
    facing = kind == "bat" and any(n in ("bowler", "bowling") for n in names)
    trade = any(n in ("acquisition", "price", "round") for n in names) or "minprice" in q["limits"] or "maxprice" in q["limits"]
    tours = seasons_of(session, tour, q["span"])
    many, groups = len(tours) > 1, {}
    used, unknown, eligible, recorded, options = set(), set(), 0, 0, defaultdict(dict)
    for one in tours:
        data = F.read(session, one)
        deals = _deals(session, one) if trade else {}
        eligible += data.total
        recorded += len(data.with_balls)
        for side, line, ball_rows in _rows(data, kind, balls, facing):
            if q["sims"] and (q["sims"] == "sim") == side.real:
                continue
            day = (side.match.date or "")[:10]
            if q["limits"].get("from", "") > day or ("to" in q["limits"] and day > q["limits"]["to"]):
                continue
            deal = deals.get((norm(side.team["name"]), line.pid)) if trade and line is not None and line.pid else None
            verdict = _within(q["limits"], line, deal)
            if verdict is not True:
                if verdict is None:
                    unknown.add((one.id, side.match.id))
                continue
            for ball in ball_rows:
                values, keep = [], True
                for name in names:
                    value = DIMS[name][3](side, line, ball, deal)
                    if value is None:
                        if name != "round" or deal is None:  # an auction signing has no round to be missing
                            unknown.add((one.id, side.match.id))
                        keep = False
                        break
                    if name in q["want"] and _slug(value) not in q["want"][name]:
                        keep = False
                        break
                    values.append(value)
                if not keep:
                    continue
                # An award stands without fielding records; catches don't.
                (unknown if kind == "field" and line.ct is None and q["sort"] != "potm" else used).add((one.id, side.match.id))
                _put(groups, q, kind, one, side, line, ball, values, many, balls, facing)
    rows = [_finish(kind, g, balls) for g in groups.values()]
    return _ranked(q, kind, rows, tour, dict(matches=eligible, used=len(used), unknown=len(unknown - used), partly=len(unknown & used), recorded=recorded, balls=balls, facing=facing, seasons=len(tours)))


_SLUGS = {}


def _slug(value):
    found = _SLUGS.get(value)
    if found is None:
        if len(_SLUGS) > 20000:
            _SLUGS.clear()
        found = _SLUGS[value] = F.slug(value)
    return found


def _rows(data, kind, balls, facing):
    """``(side, player's line, the balls or [None])`` for one kind of figure.

    ``facing``: the question is about who bowled, so only their own wickets count.
    """
    if kind == "team":
        yield from ((side, None, (None,)) for side in data.sides)
    elif kind == "field":
        yield from ((line.side, line, (None,)) for line in data.lines)
    elif not balls:
        yield from ((line.side, line, (None,)) for line in data.lines if (line.batted if kind == "bat" else line.bowled))
    else:
        for ball in data.balls:
            line = ball.bl if kind == "bat" else ball.wl
            if line is not None:
                yield line.side, line, (ball,)
            # Being run out at the other end is still a dismissal.
            if kind == "bat" and not facing and ball.victim is not None and ball.victim is not line:
                yield ball.victim.side, ball.victim, (_Out(ball),)


class _Out:
    """A dismissal seen from the batter who wasn't facing."""
    __slots__ = ("ball",)

    def __init__(self, ball):
        self.ball = ball

    def __getattr__(self, name):
        if name in ("runs", "faced"):
            return 0
        return getattr(self.ball, name)


def _within(limits, line, deal):
    for low, high, value in (("minrating", "maxrating", line.rating if line is not None else None), ("minprice", "maxprice", deal and deal["price"])):
        if low in limits or high in limits:
            if value is None:
                return None
            if value < limits.get(low, 0) or value > limits.get(high, 10 ** 9):
                return False
    return True


def _put(groups, q, kind, tour, side, line, ball, values, many, balls, facing):
    shown = tuple(values[:len(q["by"])])
    who = shown
    if "player" in q["by"]:  # two people may share a name
        at = q["by"].index("player")
        mark = (norm(line.name),) if many else (line.key,)
        who = shown[:at] + mark + shown[at + 1:]
    elif "manager" in q["by"]:
        at = q["by"].index("manager")
        who = shown[:at] + (side.manager_key,) + shown[at + 1:]
    unit = (tour.id, side.match.id, side.team["id"], line.key if line is not None else "")
    if q["single"]:
        who = (*who, unit)
    group = groups.get(who)
    if group is None:
        group = groups[who] = dict(names=shown, links=[None] * len(shown), units={}, single=q["single"], awards=q["sort"] == "potm")
        for i, name in enumerate(q["by"]):
            if name == "player":
                group["links"][i] = dict(p=line.key, t=tour.id)
            elif name == "bowler" and ball.wl:
                group["links"][i] = dict(p=ball.wl.key, t=tour.id)
            elif name == "batter" and ball.bl:
                group["links"][i] = dict(p=ball.bl.key, t=tour.id)
            elif name == "team":
                group["links"][i] = dict(team=side.team["id"], t=tour.id)
            elif name == "opponent":
                group["links"][i] = dict(team=side.opp["id"], t=tour.id)
            elif name in ("manager", "rival") and shown[i]:
                group["links"][i] = dict(u=_slug(shown[i]), t=tour.id)
    cell = group["units"].get(unit)
    if cell is None:
        cell = group["units"][unit] = dict(side=side, line=line, r=0, b=0, s4=0, s6=0, out=0, dots=0, w=0, rc=0, c4=0, c6=0, ex=0, wpa=0.0, est=False)
    if not balls or ball is None:
        return
    change = ball.p1 - ball.p0 if ball.p1 is not None else None
    cell["est"] = cell["est"] or change is not None
    run_out = ball.wicket and ball.how == "Run out"
    if kind == "bat":
        cell["r"] += ball.runs
        cell["b"] += ball.faced
        cell["s4"] += ball.runs == 4
        cell["s6"] += ball.runs == 6
        cell["dots"] += bool(ball.faced and not ball.runs)
        cell["out"] += bool(ball.wicket and ball.victim is line and (ball.credited or not facing))
        if change is not None and (ball.victim if run_out else ball.bl) is line and (ball.wicket or ball.extra != "wide"):
            cell["wpa"] += change
    else:
        cell["rc"] += ball.conceded
        cell["b"] += ball.legal
        cell["w"] += ball.credited
        cell["dots"] += bool(ball.legal and not ball.conceded)
        cell["c4"] += ball.runs == 4
        cell["c6"] += ball.runs == 6
        cell["ex"] += max(0, ball.conceded - ball.runs)
        if change is not None and not run_out:
            cell["wpa"] -= change


def _finish(kind, group, balls):
    """One group's figures from its players' matches."""
    t = dict(ZERO[kind], m=0)
    best, matches, innings, last = None, set(), 0, None
    wins, fielded, totals = set(), set(), set()  # a match is won once, however many of its players are here
    for unit, cell in group["units"].items():
        side, line = cell["side"], cell["line"]
        matches.add(unit[:3] if kind == "team" else unit[:2])
        innings += 1
        last = side if last is None or (side.match.date or "", side.match.id) >= (last.match.date or "", last.match.id) else last
        won = side.res == "W"
        if kind == "bat":
            if balls:
                r, b, s4, s6, out, dots, seen = (cell[k] for k in ("r", "b", "s4", "s6", "out", "dots", "b"))
                wpa, est = cell["wpa"], cell["est"]
            else:
                r, b, s4, s6, out = line.r, line.b, line.s4, line.s6, int(line.out)
                dots, seen = (line.dots, line.b) if line.dots is not None else (0, 0)
                wpa, est = line.wpa_bat or 0.0, line.wpa_bat is not None
                t["dk"] += r == 0 and out
                t["gdk"] += r == 0 and out and b == 1
            for k, v in (("r", r), ("b", b), ("s4", s4), ("s6", s6), ("out", out), ("dots", dots), ("seen", seen), ("f30", r >= 30), ("f50", 50 <= r < 100), ("f100", r >= 100)):
                t[k] += v
            if side.r is not None:
                t["share"] += r
                if unit[:3] not in totals:  # a team's total counts once, however many of its batters are here
                    totals.add(unit[:3])
                    t["team"] += side.r
            better = (r, not out, -b)
            shown = (r, f"{r}{'' if out or balls else '*'}")  # part of an innings is never "not out"
        elif kind == "bowl":
            if balls:
                w, rc, b, dots, seen, c4, c6, ex = (cell[k] for k in ("w", "rc", "b", "dots", "b", "c4", "c6", "ex"))
                wpa, est = cell["wpa"], cell["est"]
            else:
                w, rc, b = line.w, line.rc, line.bb
                known = line.wdots is not None
                dots, seen, c4, c6, ex = (line.wdots, line.bb, line.c4, line.c6, line.extras) if known else (0, 0, 0, 0, 0)
                wpa, est = line.wpa_bowl or 0.0, line.wpa_bowl is not None
                t["mdn"] += line.maidens or 0
            for k, v in (("w", w), ("rc", rc), ("b", b), ("dots", dots), ("seen", seen), ("c4", c4), ("c6", c6), ("ex", ex),
                         ("w3", 3 <= w < 5), ("w5", w >= 5), ("nil", w == 0)):
                t[k] += v
            better, shown = (w, -rc, b), (w * 1000 - rc, f"{w}/{rc}")
        elif kind == "field":  # every appearance, batted or not
            t["potm"] += bool(line.potm)
            if line.ct is not None:
                fielded.add(unit[:2])
            for k, v in (("ct", line.ct), ("st", line.st), ("ro", line.ro)):
                t[k] += v or 0
            if line.drops is not None:
                t["drop"] += line.drops
                t["caught"] += line.ct
                t["chances"] += line.ct + line.drops
                t["known"] += 1
            better = shown = None
        else:
            other = side.other
            t["won"] += won
            t["lost"] += side.res == "L"
            t["tied"] += side.res == "T"
            for k, v in (("r", side.r), ("b", side.b), ("wl", side.w), ("rc", other.r), ("bb", other.b), ("w", other.w)):
                t[k] += num(v)
            better = shown = None
            if side.r is not None:
                t.setdefault("scores", []).append(side.r)
        if kind != "team" and won:
            wins.add(unit[:2])
        if kind in BALLS:
            t["potm"] += bool(line.potm)
            t["known"] += est
            t["wpa"] += wpa
            if best is None or better > best[0]:
                best = (better, shown, side)
    t["m"], t["i"] = len(matches), innings
    if kind == "field" and not group["awards"]:
        t["m"], wins = len(fielded), wins & fielded
    if kind != "team":
        t["won"] = len(wins)
    row = dict(names=list(group["names"]), links=group["links"], value={})
    v = row["value"]
    if kind == "bat":
        v.update({k: t[k] for k in ("m", "i", "r", "b", "s4", "s6", "f30", "f50", "f100", "out", "won", "potm")}, bnd=t["s4"] + t["s6"], hs=best[1][1], hsv=best[1][0],
                 avg=rate(t["r"], t["out"]), sr=rate(t["r"], t["b"], 100), dots=t["dots"] if t["seen"] else None, dotp=rate(t["dots"], t["seen"], 100, 1),
                 dk=None if balls else t["dk"], gdk=None if balls else t["gdk"], share=rate(t["share"], t["team"], 100, 1), wpa=round(100 * t["wpa"], 1) if t["known"] else None)
    elif kind == "bowl":
        seen = t["seen"] > 0
        v.update({k: t[k] for k in ("m", "i", "rc", "w", "b", "w3", "w5", "nil", "won", "potm")}, o=B.overs(t["b"]), bf=best[1][1], bfv=best[1][0], econ=rate(t["rc"], t["b"], 6),
                 avg=rate(t["rc"], t["w"]), sr=rate(t["b"], t["w"], 1, 1), dots=t["dots"] if seen else None, dotp=rate(t["dots"], t["seen"], 100, 1),
                 mdn=None if balls or not seen else t["mdn"], c4=t["c4"] if seen else None, c6=t["c6"] if seen else None, cb=t["c4"] + t["c6"] if seen else None,
                 ex=t["ex"] if seen else None, wpa=round(100 * t["wpa"], 1) if t["known"] else None)
    elif kind == "field":
        seen = bool(fielded)
        v.update(m=t["m"], ct=t["ct"] if seen else None, st=t["st"] if seen else None, ro=t["ro"] if seen else None, dis=t["ct"] + t["st"] + t["ro"] if seen else None, drop=t["drop"] if t["known"] else None, chances=t["chances"],
                 cp=rate(t["caught"], t["chances"], 100, 1), won=t["won"], potm=t["potm"])
    else:
        scores = t.get("scores") or []
        v.update({k: t[k] for k in ("m", "won", "lost", "tied", "r", "wl", "rc", "w")}, wp=rate(t["won"], t["m"], 100, 1), hs=max(scores, default=None), low=min(scores, default=None),
                 rr=rate(t["r"], t["b"], 6), econ=rate(t["rc"], t["bb"], 6))
    if group["single"]:
        row["match"] = _match(last)
    elif best is not None:
        row["best"] = _match(best[2])
    return row


def _match(side):
    m = side.match
    return dict(t=side.book.id, id=m.id, no=m.no, game=m.match_id, against=side.opp["name"], res=side.res, date=(m.date or "")[:10], season=side.book.name)


FIELD = dict(hs="hsv", bf="bfv")


def floors(q, book):
    """The smallest sample a rate is ranked on, from the tournament's own limits."""
    kind, few = q["kind"], q["single"] or any(DIMS[n][2] for n in [*q["by"], *q["want"]]) or len(q["by"]) > 1 or q["want"]
    low = dict(bat=book.min_bat, bowl=book.min_bowl).get(kind, 0)
    if q["single"]:
        balls = 10 if kind == "bat" else 12
    else:
        balls = max(6, low // 3) if few else max(1, low)
    return dict(b=balls, out=1 if q["single"] else 2, w=1 if q["single"] or few else 3, chances=1 if q["by"] == ["team"] else 5, m=1 if few else 2)


def _ranked(q, kind, rows, tour, coverage):
    label, better, need = FIGURES[kind][q["sort"]]
    asked, least = q["limits"], floors(q, _limits(tour))
    if "minb" in asked:
        least["b"] = asked["minb"]
    floor = least.get(need, 0) if need else 0
    field = FIELD.get(q["sort"], q["sort"])
    pool, noughts = [], 0
    for row in rows:
        v = row["value"]
        if v.get(field) is None or v["m"] < asked.get("minm", 0) or ("minb" in asked and v.get("b", asked["minb"]) < asked["minb"]):
            continue
        if need and (v.get(need) or 0) < floor:
            continue
        if not need and better > 0 and kind != "team" and field != "wpa" and not v[field] and q["way"] is None:
            noughts += 1  # a "most" list stops where the noughts begin, and says so
            continue
        pool.append(row)
    down = q["way"] == "desc" or (q["way"] is None and better >= 0)
    if kind == "bowl" and q["sort"] == "o":
        field = "b"
    tie = {"bat": lambda v: v["b"], "bowl": lambda v: v["rc"], "field": lambda v: v["m"], "team": lambda v: -(v["wp"] or 0)}[kind]
    pool.sort(key=lambda r: ((-1 if down else 1) * r["value"][field], tie(r["value"]), r["names"]))
    if q["per"] and len(q["by"]) == 2:  # the first few of each: over 1's best three, over 2's ...
        held, split = defaultdict(list), OrderedDict()
        for row in pool:
            held[row["names"][0]].append(row)
        for name in sorted(held, key=_natural):
            split[name] = held[name][:q["per"]]
        pool = [row for part in split.values() for row in part]
    elif q["per"] and "player" not in q["by"]:
        pool = pool[:q["per"]]
    at, last = 0, None
    for i, row in enumerate(pool, 1):
        if row["value"][field] != last:
            at, last = i, row["value"][field]
        row["rank"] = at
    columns = list(dict.fromkeys([q["sort"], *SHOWN[kind]]))  # what it is ranked by comes first
    if any(DIMS[n][2] for n in [*q["by"], *q["want"]]):
        columns = [c for c in columns if c not in ("dk", "gdk", "mdn", "f50", "f100") or c == q["sort"]]
    if q["single"]:
        columns = [c for c in columns if c == q["sort"] or c not in ("m", "i", "hs", "bf", "avg", "f50", "f100", "w3", "w5")]
    start = (q["page"] - 1) * q["size"]
    need_note = f"Needs at least {floor} {WORDS[need]}." if need and floor > 1 else None
    return dict(kind=kind, by=[[n, DIMS[n][0]] for n in q["by"]], columns=[[c, FIGURES[kind][c][0]] for c in columns], sort=q["sort"], sorted_by=label, down=down,
                rows=pool[start:start + q["size"]], total=len(pool), page=q["page"], size=q["size"], single=q["single"], coverage=coverage, floor=need_note, noughts=noughts, all=pool)


_ORDER = {name: i for i, name in enumerate([*PHASE.values(), *(b[2] for b in BRACKETS)])}


def _natural(text):
    if text in _ORDER:
        return [_ORDER[text]]
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", str(text))]


def _limits(tour):
    from types import SimpleNamespace
    return SimpleNamespace(min_bat=num(tour.min_balls_for_sr), min_bowl=num(tour.min_balls_for_econ))


# ── For the page and the file ────────────────────────────────────────

def notes(answer):
    """What a reader must know about where the figures come from."""
    c, out = answer["coverage"], []
    if answer["floor"]:
        out.append(answer["floor"])
    if answer["noughts"]:
        out.append(f"{answer['noughts']} more with 0 {'is' if answer['noughts'] == 1 else 'are'} not listed.")
    if c["balls"]:
        out.append(f"Needs ball-by-ball records, which {c['recorded']} of {c['matches']} finished matches have.")
    if c["facing"]:
        out.append("Only the bowler's own wickets count as dismissals here, not run-outs.")
    if c["unknown"]:
        out.append(f"{c['unknown']} {'match is' if c['unknown'] == 1 else 'matches are'} left out because this wasn't recorded for {'it' if c['unknown'] == 1 else 'them'}.")
    if c["partly"]:
        out.append(f"In {c['partly']} {'match' if c['partly'] == 1 else 'matches'} it was recorded for only some players; the others are left out.")
    return out


def public(answer):
    out = {k: v for k, v in answer.items() if k not in ("all", "floor")}
    return dict(out, notes=notes(answer))


def answer(session, tour, given):
    return public(ask(session, tour, parse(given)))


def choices(session, tour, span="this"):
    """Every filter and the values the recorded matches have for it."""
    seen = {name: {} for name in DIMS}
    for one in seasons_of(session, tour, span):
        data, deals = F.read(session, one), _deals(session, one)
        for line in data.lines:
            deal = deals.get((norm(line.side.team["name"]), line.pid))
            for name, (_label, kinds, balls, value) in DIMS.items():
                if not balls and kinds != ("team",):
                    found = value(line.side, line, None, deal)
                    if found is not None:
                        seen[name][_slug(found)] = found
        for ball in data.balls:
            if ball.phase:
                seen["phase"][_slug(PHASE[ball.phase])] = PHASE[ball.phase]
            if ball.over:
                seen["over"][f"over{ball.over}"] = f"Over {ball.over}"
            if ball.nth:
                seen["ball"][f"ball{ball.nth}"] = f"Ball {ball.nth}"
            for name, line in (("bowler", ball.wl), ("batter", ball.bl)):
                if line:
                    seen[name][_slug(line.name)] = line.name
            if ball.wl and ball.wl.style:
                seen["bowling"][_slug(ball.wl.style)] = ball.wl.style
            if ball.bl and ball.bl.hand:
                seen["batterhand"][_slug(ball.bl.hand + "-handed")] = ball.bl.hand + "-handed"
            if ball.press is not None:
                seen["pressure"].update(underpressure="Under pressure", notunderpressure="Not under pressure")
            if ball.brat is not None and ball.wrat is not None:
                seen["uphill"].update(ratedhigherthantheplayer="Rated higher than the player", notratedhigher="Not rated higher")
    return dict(kinds=list(KINDS.items()),
                dims=[dict(key=name, label=label, kinds=list(kinds), balls=balls, values=sorted(seen[name].items(), key=lambda kv: _natural(kv[1].casefold())))
                      for name, (label, kinds, balls, _v) in DIMS.items()],
                ranges=list(RANGES.items()), figures={k: [[key, f[0]] for key, f in v.items()] for k, v in FIGURES.items()})


def sheet(session, tour, given):
    """The whole answer as CSV rows, first row the headings."""
    question = dict(parse(given), page=1, size=5000)
    found = ask(session, tour, question)
    heads = ["Rank", *(label for _k, label in found["by"]), *(label for _k, label in found["columns"])]
    if found["single"]:
        heads += ["Match", "Game ID", "Against", "Date", "Season"]
    rows = [heads]
    for row in found["all"][:5000]:
        line = [row["rank"], *row["names"], *(row["value"].get(k) for k, _l in found["columns"])]
        if found["single"]:
            m = row["match"]
            line += [m["no"], m["game"], m["against"], m["date"], m["season"]]
        rows.append(line)
    return rows
