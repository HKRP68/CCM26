"""Any two players, teams or managers side by side, and the matches between them."""
from collections import Counter

from services.stats_hub import facts as F, guru as G
from services.stats_hub.reports import RES, game, rival, score, table, team
from services.stats_hub.reports_teams import margin

KINDS = dict(player=("Players", ("bat", "bowl", "field")), team=("Teams", ("team", "bat", "bowl", "field")), manager=("Managers", ("team",)))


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


def report(session, tour, what, a, b, span="this"):
    """``None`` when either side has no finished match here."""
    if what not in KINDS or span not in ("this", "all") or a == b:
        raise G.Wrong("Choose two different players, teams or managers.")
    figures = _figures(session, tour, what, (a, b), span)
    names = [next((n[i] for _t, n, _r, _k in figures if n[i]), None) for i in (0, 1)]
    if None in names:
        return None
    better = {kind: {f[0]: f[1] for f in values.values()} for kind, values in G.FIGURES.items()}
    parts = [table(title, ["", *names], rows, better=[better[kind].get(r[0], 0) for r in rows]) for title, _n, rows, kind in figures]
    data = [F.read(session, t) for t in G.seasons_of(session, tour, span)]
    if what == "player":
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
