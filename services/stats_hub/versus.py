"""Any two players, teams or managers side by side, and the matches between them."""
from collections import Counter

from services.stats_hub import facts as F, feats, guru as G
from services.stats_hub.reports import RES, game, rival, score, table, team
from services.stats_hub.reports_teams import margin

KINDS = dict(player=("Players", ("bat", "bowl", "field")), team=("Teams", ("team", "bat", "bowl", "field")), manager=("Managers", ("team",)))

#: Figures where one side is simply better, and which way. The rest is only shown.
BETTER = dict(
    bat={"Runs": 1, "Best": 1, "Avg": 1, "SR": 1, "4s": 1, "6s": 1, "Boundaries": 1, "30+": 1, "50s": 1, "100s": 1, "Dot %": -1, "Ducks": -1, "Golden ducks": -1, "% of team runs": 1, "Won": 1, "POTM": 1, "Win % added": 1},
    bowl={"Wkts": 1, "Best": 1, "Econ": -1, "Avg": -1, "SR": -1, "Dots": 1, "Dot %": 1, "Maidens": 1, "3w": 1, "5w": 1, "Wicketless": -1, "Won": 1, "POTM": 1, "Win % added": 1},
    field={"Dismissals": 1, "Catches": 1, "Stumpings": 1, "Run-outs": 1, "Drops": -1, "Catch %": 1, "Won": 1, "POTM": 1},
    team={"Won": 1, "Lost": -1, "Win %": 1, "Highest": 1, "Lowest": 1, "Run rate": 1, "Rate against": -1, "Wkts lost": -1, "Wkts taken": 1, "Conceded": -1})


def _figures(session, tour, what, slugs, span):
    out = []
    for kind in KINDS[what][1]:
        found = G.ask(session, tour, G.parse(dict(kind=kind, by=what, span=span, size="100", dir="desc", sort="m", **{what: ",".join(slugs)})))
        # Two people can share a name: the one with more matches is meant.
        sides = [next((r for r in found["all"] if G._slug(r["names"][0]) == slug), None) for slug in slugs]
        if not any(sides):
            continue
        rows = [[label, *(r["value"].get(key) if r else None for r in sides)] for key, (label, *_rest) in G.FIGURES[kind].items()]
        names = [next((r["names"][0] for r in found["all"] if G._slug(r["names"][0]) == slug), None) for slug in slugs]
        out.append((G.KINDS[kind], names, [r for r in rows if any(v is not None for v in r[1:])], kind))
    return out


def _craft(data, slug, figures, side):
    """A batter, a bowler or both: the role saved with the latest match, else by the balls."""
    role = next((l.role for d in reversed(data) for l in reversed(d.lines) if l.role and G._slug(l.name) == slug), None)
    held = lambda kind, label: next((r[side] for _t, _n, rows, k in figures if k == kind for r in rows if r[0] == label), None) or 0
    return feats.craft(role, held("bat", "Balls"), 6 * float(held("bowl", "Overs")))


def report(session, tour, what, a, b, span="this"):
    """``None`` when either side has no finished match here."""
    if what not in KINDS or span not in ("this", "all") or a == b:
        raise G.Wrong("Choose two different players, teams or managers.")
    figures = _figures(session, tour, what, (a, b), span)
    names = [next((n[i] for _t, n, _r, _k in figures if n[i]), None) for i in (0, 1)]
    if None in names:
        return None
    data = [F.read(session, t) for t in G.seasons_of(session, tour, span)]
    on = "both"
    if what == "player":
        on = feats.compared(*(_craft(data, slug, figures, i) for i, slug in enumerate((a, b), 1)))
        figures = [f for f in figures if on == "both" or f[3] == on] or figures
    parts = [table(title, ["", *names], rows, better=[BETTER[kind].get(r[0], 0) for r in rows]) for title, _n, rows, kind in figures]
    if what == "player" and on != "both":
        pass        # two bowlers or two batters: nobody bats against the other here
    elif what == "player":
        for one, two in ((a, b), (b, a)):
            found = G.ask(session, tour, G.parse(dict(by="player,bowler", player=one, bowler=two, span=span)))
            for r in found["all"][:1]:
                v = r["value"]
                parts.append(table(f"{r['names'][0]} facing {r['names'][1]}", ["Runs", "Balls", "SR", "Dots", "4s", "6s", "Outs"], [[v[k] for k in ("r", "b", "sr", "dots", "s4", "s6", "out")]], " ".join(G.notes(found))))
    else:
        mine = (lambda s: s.manager) if what == "manager" else (lambda s: s.team["name"])
        met = sorted((s for d in data for s in d.sides if G._slug(mine(s)) == a and G._slug(mine(s.other)) == b), key=lambda s: (s.match.date or "", s.match.id), reverse=True)
        r = Counter(s.res for s in met)
        run = 0
        for s in met:
            if s.res != met[0].res:
                break
            run += 1
        note = f"{names[0]} won {r['W']}, {names[1]} won {r['L']}" + (f", {r['T']} tied" if r["T"] else "") + "."
        if run > 1 and met[0].res in "WL":
            note += f" {names[0] if met[0].res == 'W' else names[1]} won the last {run}."
        head = lambda s: s.match.stage and F.KNOCKOUT(s.match.stage)
        parts.append(table("Matches between them", ["Match", names[0], "", names[1], "", "Result", "Won by", "Stadium", "Stage"],
                           ([game(s), team(s) if what == "manager" else None, score(s), rival(s) if what == "manager" else None, score(s.other), RES.get(s.res), (margin(s) or margin(s.other) or ("",))[0], s.match.venue, "Knockout" if head(s) else "League"] for s in met),
                           note if met else "They have not played each other here."))
        if what == "team" and met:
            part = parts[-1]
            part["columns"] = ["Match", names[0], names[1], *part["columns"][5:]]
            part["rows"] = [[row[0], row[2], row[4], *row[5:]] for row in part["rows"]]
    return dict(what=what, names=names, a=a, b=b, span=span, parts=parts, notes=[])


def people(session, tour, span="this"):
    """Who can be compared: ``{what: [(slug, name)]}``."""
    out = {k: {} for k in KINDS}
    for t in G.seasons_of(session, tour, span):
        data = F.read(session, t)
        for l in data.lines:
            out["player"][G._slug(l.name)] = l.name
        for s in data.sides:
            out["team"][G._slug(s.team["name"])] = s.team["name"]
            if s.manager:
                out["manager"][G._slug(s.manager)] = s.manager
    return {k: sorted(v.items(), key=lambda kv: kv[1].casefold()) for k, v in out.items()}


def manager(session, tour, slug, span="all"):
    """One manager's page: only matches this person is recorded as having played."""
    from services.stats_hub.reports import mean
    if span not in ("this", "all"):
        raise G.Wrong("Choose this tournament or all seasons.")
    seasons = G.seasons_of(session, tour, span)
    # A name can change hands between seasons; the person is followed, not the name.
    here = [(t, F.read(session, t)) for t in seasons]
    who = next((s.manager_key for t, d in sorted(here, key=lambda x: (x[0].id != tour.id, -x[0].id)) for s in d.sides if s.manager and G._slug(s.manager) == slug), None)
    if who is None:
        return None
    mine = sorted((s for _t, d in here for s in d.sides if s.manager_key == who), key=lambda s: (s.match.date or "", s.match.id), reverse=True)
    heads = ["Matches", "Won", "Lost", "Tied", "Win %"]

    def split(title, first, name, cell=None):
        groups = {}
        for s in mine:
            if name(s) is not None:
                groups.setdefault(name(s), []).append(s)
        rows = [[(cell or name)(ss[0]), *line(ss)] for ss in groups.values()]
        return table(title, [first, *heads], sorted(rows, key=lambda r: (-r[1], -r[2])))

    def line(ss):
        r = Counter(s.res for s in ss)
        return [len(ss), r["W"], r["L"], r["T"], round(100 * r["W"] / len(ss), 1)]
    from services.stats_hub.reports import manager as person
    recorded = {id(s.match) for _t, d in here for s in d.sides if s.manager}
    total = sum(d.total for _t, d in here)
    parts = [
        split("By season", "Season", lambda s: s.book.name), split("By team", "Team", lambda s: s.team["name"], team),
        split("Against each manager", "Manager", lambda s: s.other.manager_key, lambda s: person(s.other)),
        split("Batting first and chasing", "", lambda s: "Batted first" if s.first else "Chased"),
        split("Toss", "", lambda s: None if s.toss is None else "Won the toss" if s.toss else "Lost the toss"),
        split("League and knockouts", "", lambda s: "Knockouts" if F.KNOCKOUT(s.match.stage) else "League stage"),
        table("Matches", ["Match", "Team", "Score", "Against", "", "Result", "Won by"],
              ([game(s), team(s), score(s), rival(s), score(s.other), RES.get(s.res), (margin(s) or margin(s.other) or ("",))[0]] for s in mine)),
    ]
    now = line(mine)
    runs = [s.r for s in mine if s.r is not None]
    return dict(name=mine[0].manager, slug=slug, span=span, parts=[p for p in parts if p["rows"]], tiles=[["Matches", now[0]], ["Won", now[1]], ["Win %", now[4]], ["Average score", round(mean(runs), 1) if runs else None], ["Highest score", max(runs, default=None)]],
                form="".join(s.res for s in mine[:5]), notes=[f"Who played was recorded for {len(recorded)} of {total} finished matches. Matches a franchise owner did not play themselves are not counted for them."])
