"""Records of one innings, one partnership or one match, for a tournament's Records page and a league's record book.

Both hand their finished matches over in one shape (``game``) and get full,
ranked lists back. What a list needs and a match doesn't have is left out:
partnerships need a ball-by-ball record, an all-out total needs its wickets.
"""
from collections import defaultdict
import re
from types import SimpleNamespace

from services.stats_hub.book import norm, num, overs

FACED, BOWLED = 15, 12      # balls an innings or a spell needs before its rate is a record
PAIRS = 3                   # stands together before two players are a pair worth ranking
#: key: (group, kind, label, unit, more is better, note under the title)
BOARDS = dict(
    srinn=("Batting", "player", "Highest strike rate in an innings", "SR", True, f"Innings of {FACED} balls or more."),
    foursinn=("Batting", "player", "Most fours in an innings", "fours", True, None),
    sixinn=("Batting", "player", "Most sixes in an innings", "sixes", True, None),
    spell=("Bowling", "player", "Most economical spells", "econ", False, f"Spells of {BOWLED} balls or more."),
    costly=("Bowling", "player", "Most runs conceded in a match", "runs", True, None),
    bywicket=("Partnerships", "pair", "Highest partnership for each wicket", "runs", True, None),
    pairruns=("Partnerships", "pair", "Most runs together", "runs", True, f"Pairs who batted together {PAIRS} times or more."),
    pair50=("Partnerships", "pair", "Most fifty partnerships", "50+", True, None),
    p50=("Partnerships", "pair", "Fastest fifty partnerships", "balls", False, None),
    p100=("Partnerships", "pair", "Fastest hundred partnerships", "balls", False, None),
    low=("Teams", "team", "Lowest all-out totals", "", False, None),
    defended=("Teams", "team", "Lowest totals defended", "", False, "The side batting first still won."),
    aggregate=("Teams", "team", "Most runs in a match", "runs", True, "Both teams together."),
    bigruns=("Teams", "team", "Biggest wins by runs", "runs", True, None),
    bigwkts=("Teams", "team", "Biggest wins by wickets", "wickets", True, None),
    closeruns=("Teams", "team", "Closest wins by runs", "runs", False, None),
    teamsixes=("Teams", "team", "Most sixes by a team in a match", "sixes", True, None))


def craft(role, faced=0, bowled=0):
    """What a player is compared on: ``bat``, ``bowl`` or ``both``. Without a known role the balls tell it."""
    word = str(role or "").casefold()
    if "all" in word:
        return "both"
    if "bowl" in word:
        return "bowl"
    if "bat" in word or "keep" in word:
        return "bat"
    faced, bowled = num(faced), num(bowled)
    return "both" if faced == bowled == 0 or max(faced, bowled) < 3 * min(faced, bowled) else "bowl" if bowled > faced else "bat"


def compared(one, two):
    """Two bowlers on bowling, two batters on batting, and anybody else on both."""
    return one if one == two else "both"


def game(source, t1, t2, r1, r2, winner, result, lines, stands, w1=None, w2=None):
    """One finished match. Wickets that nobody saved are counted from the scorecard."""
    lines = [l for l in lines or () if isinstance(l, dict)]
    out = lambda team: sum(bool(l.get("bat_out")) for l in lines if norm(l.get("team_name")) == norm(team))
    return SimpleNamespace(source=source, t1=t1, t2=t2, r1=r1, r2=r2, w1=out(t1) if w1 is None else num(w1), w2=out(t2) if w2 is None else num(w2), winner=norm(winner) if winner else None,
                           result=str(result or ""), lines=lines, stands=[s for s in stands or () if s.get("complete", True) and num(s.get("runs")) and len(s.get("names") or ()) == 2])


def ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def boards(games, skip=()):
    """``[{key, group, kind, label, unit, note, rows}]`` with ``rows``: rank, name, team, foe, v, note, source.

    ``skip``: lists the caller has already. ``source`` is None for what took more than one match."""
    found, pairs, best = defaultdict(list), {}, {}

    def add(key, value, name, team, source, v=None, note=None, foe=None, tie=0):
        found[key].append((value, tie, dict(name=name, team=team, foe=foe, v=str(value) if v is None else v, note=note, source=source)))

    for g in games:
        other = {norm(g.t1): g.t2, norm(g.t2): g.t1}
        sixes = defaultdict(int)
        for l in g.lines:
            name, team = l.get("name"), l.get("team_name")
            foe, about = other.get(norm(team)), None
            if not name:
                continue
            if l.get("batted"):
                r, b, s4, s6 = (num(l.get(k)) for k in ("bat_runs", "bat_balls", "bat_fours", "bat_sixes"))
                about = f"{r}{'' if l.get('bat_out') else '*'} off {b}"
                sixes[team] += s6
                if b >= FACED and r:
                    add("srinn", 100 * r / b, name, team, g.source, f"{100 * r / b:.1f}", about, foe, r)
                if s4:
                    add("foursinn", s4, name, team, g.source, None, about, foe, r)
                if s6:
                    add("sixinn", s6, name, team, g.source, None, about, foe, r)
            if l.get("bowled") and num(l.get("bowl_balls")):
                w, rc, b = (num(l.get(k)) for k in ("bowl_wickets", "bowl_runs", "bowl_balls"))
                about = f"{w}/{rc} in {overs(b)} overs"
                if b >= BOWLED:
                    add("spell", 6 * rc / b, name, team, g.source, f"{6 * rc / b:.2f}", about, foe, -w)
                add("costly", rc, name, team, g.source, None, about, foe, -b)
        for team, n in sixes.items():
            if n and norm(team) in other:
                add("teamsixes", n, team, None, g.source, foe=other[norm(team)])
        for s in g.stands:
            names, team, r, b, foe = tuple(s["names"]), s.get("team"), num(s["runs"]), num(s.get("balls")), other.get(norm(s.get("team")))
            wicket, about = num(s.get("wicket")), f"{r}{'' if s.get('closed') else '*'} off {b}"
            if wicket and (wicket not in best or (r, -b) > best[wicket][0]):
                best[wicket] = (r, -b), dict(name=" & ".join(names), team=team, foe=foe, v=str(r), note=f"{ordinal(wicket)} wicket, {about}", source=g.source)
            for mark in (50, 100):
                balls = (s.get("milestones") or {}).get(str(mark))
                if balls:
                    add(f"p{mark}", num(balls), " & ".join(names), team, g.source, None, about, foe, -r)
            p = pairs.setdefault(tuple(norm(n) for n in names), dict(names=names, n=0, r=0, b=0, fifty=0, high=0))
            p.update(team=team, n=p["n"] + 1, r=p["r"] + r, b=p["b"] + b, fifty=p["fifty"] + (r >= 50), high=max(p["high"], r))
        if g.r1 is None or g.r2 is None:
            continue
        r1, r2 = num(g.r1), num(g.r2)
        for team, r, w, foe in ((g.t1, r1, g.w1, g.t2), (g.t2, r2, g.w2, g.t1)):
            if team and w >= 10:
                add("low", r, team, None, g.source, foe=foe)
        if g.t1 and g.t2:
            add("aggregate", r1 + r2, f"{g.t1} v {g.t2}", None, g.source, note=f"{r1} and {r2}")
        if g.winner and g.winner == norm(g.t1) and r1 > r2:
            for key in ("bigruns", "closeruns"):
                add(key, r1 - r2, g.t1, None, g.source, foe=g.t2)
            add("defended", r1, g.t1, None, g.source, foe=g.t2, note=f"won by {r1 - r2}")
        elif g.winner and g.winner == norm(g.t2) and r2 > r1:
            said = re.search(r"by (\d+) wicket", g.result, re.I)
            left = int(said[1]) if said else 10 - g.w2
            if 0 < left <= 10:
                add("bigwkts", left, g.t2, None, g.source, foe=g.t1)
    for p in pairs.values():
        name, about = " & ".join(p["names"]), f"{p['n']} together, best {p['high']}"
        if p["n"] >= PAIRS:
            add("pairruns", p["r"], name, p["team"], None, note=about, tie=-p["n"])
        if p["fifty"]:
            add("pair50", p["fifty"], name, p["team"], None, note=f"{p['r']} runs, {about}", tie=p["r"])
    out = []
    for key, (group, kind, label, unit, more, note) in BOARDS.items():
        if key in skip:
            continue
        if key == "bywicket":
            rows = [dict(best[n][1], rank=n) for n in sorted(best)]
        else:
            rows, last, rank = [], None, 0
            for i, (value, _tie, row) in enumerate(sorted(found[key], key=lambda x: (-x[0] if more else x[0], -x[1], x[2]["name"])), 1):
                rank = rank if value == last else i
                last = value
                rows.append(dict(row, rank=rank))
        if rows:
            out.append(dict(key=key, group=group, kind=kind, label=label, unit=unit, note=note, rows=rows))
    return out
