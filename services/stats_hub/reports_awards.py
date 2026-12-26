"""Awards, head to head and the Hall of Fame."""
from collections import Counter, defaultdict

from services.stats_hub.book import norm, num, rate
from services.stats_hub.reports import CATALOGUE, ESTIMATE, RES, answered, asked, game, manager, mean, pct, player, score, table, team, told, top
from services.stats_hub.reports_teams import close, managers, margin, record, selection, streaks, wl


def _first(c, key, heading, column=None):
    """The leader of a report's table: ``(who, figure)``. Ties share it."""
    from services.stats_hub import reports
    cache = c.__dict__.setdefault("_reports", {})
    if key not in cache:
        cache[key] = [p for p in CATALOGUE[key]["fn"](c) if p]
    part = next((p for p in cache[key] if p["title"] == heading), None)
    if not part or not part["rows"]:
        return None
    at = part["columns"].index(column) if column else part.get("sort")
    lead = part["rows"][0]
    who = next(i for i, name in enumerate(part["columns"]) if name in ("Player", "Manager", "Fielder", "Batter", "Bowler", "Team"))
    plain = lambda cell: cell["v"] if isinstance(cell, dict) else cell
    level = [r[who] for r in part["rows"] if plain(r[at]) == plain(lead[at])]
    unit = part["columns"][at]
    return level[:3] + ([f"and {len(level) - 3} more"] if len(level) > 3 else []), f"{unit}: {plain(lead[at])}", reports.CATALOGUE[key]["key"]


def _mvp(c, want):
    """Points a match for players who fit: used for the all-rounder and opener."""
    from services.stats_hub.reports_people import by_player, points
    rows = []
    for ls in by_player(c, 3).values():
        value = want(ls, points)
        if value:
            rows.append((ls[-1], value))
    best = top(rows, lambda r: r[1], most=1)
    return [player(best[0][0])] if best else None, best[0][1] if best else None


def best_impact(c):
    """``(player, points each time)`` among everyone who came on at least twice."""
    from services.stats_hub.reports_people import points
    held = defaultdict(list)
    for l in c.lines:
        if l.impact:
            held[c.who(l)].append(l)
    best = top([(ls[-1], round(mean(points(l) for l in ls), 1)) for ls in held.values() if len(ls) >= 2], lambda r: r[1], most=1)
    return (player(best[0][0]), best[0][1]) if best else None


SERIOUS = (
    ("Orange Cap", "runs", "Most runs", "Runs", "Most runs"), ("Purple Cap", "wickets", "Most wickets", "Wkts", "Most wickets"),
    ("Finisher of the Tournament", "finishers", "Most successful finishers", "Finished", "Most chases finished: at least six balls faced in the last five overs, and the team won"),
    ("Best Fielder", "catches", "Most dismissals", "Dismissals", "Most catches, stumpings and run-outs"),
    ("Best Wicketkeeper", "keepers", "Best wicketkeepers", "Dismissals", "Most dismissals by a recorded wicketkeeper"),
    ("Powerplay King", "batphases", "Most runs in each phase", "Runs", "Most runs in the powerplay"),
    ("Clutch Player", "pressure", "Best win chance added with the bat", "Win % added", "Most win chance added with the bat under pressure"),
    ("Best Impact Player", "impactuse", "Most used", "Points each time", "Most MVP points each time used, from two uses"),
    ("Auction Buy of the Season", "value", "Best steals", "Value", "Best performance for the price among auction signings"),
    ("Best Budget Player", "value", "Best from the cheapest third", "Points a match", "Most MVP points a match among the cheapest third of signings"),
    ("Draft Pick of the Season", "draft", "Best for their place in the draft", "Places gained", "Most places gained between pick order and points"),
    ("Best Low-Rated Player", "expected", "Best rated 85 or lower", "Points a match", "Most MVP points a match with a rating of 85 or lower"),
    ("Best Recruitment", "franchises", "Best recruitment", "Average value", "Best average value from signings"),
    ("Manager of the Tournament", "managers", "Best win percentage", "Win %", "Best win percentage from at least three matches"),
)


@told("awards", "awards", "Tournament awards", "The bots' official awards when the tournament has given them, then the leader for each other award from the reports on these pages. Until the final is played these are the leaders so far, not winners.")
def _awards(c):
    from models import TournamentHonour
    from services.stats_hub.reports_people import money
    from services.tournament_awards import AWARD_LABEL
    out = []
    for t in c.tours[:1] if not c.many else c.tours:
        given = c.session.query(TournamentHonour).filter_by(tournament_id=t.id).order_by(TournamentHonour.id).all()
        rows = [[AWARD_LABEL.get(h.award, h.award).split(" ", 1)[-1], (h.team_name if h.award in ("champion", "runner_up") else h.player_name), h.team_name, h.value] for h in given if h.player_name or h.team_name]
        if rows:
            out.append(table(f"Given by the tournament{': ' + t.name if c.many else ''}", ["Award", "Winner", "Team", "For"], rows))
    rows = []

    def add(name, found, how, value=None):
        who, figure = (found[0], found[1]) if found else (None, None)
        rows.append([name, *(who[:1] if who else ["Not enough recorded yet"]), ", ".join(x["v"] if isinstance(x, dict) else x for x in who[1:]) if who and len(who) > 1 else None, value or figure, how])
    for name, key, heading, column, how in SERIOUS:
        if key == "impactuse":
            good = best_impact(c)
            add(name, ([good[0]], good[1]) if good else None, how, f"{good[1]} points each time" if good else None)
        elif key == "batphases":
            part = answered(c, "", dict(by="player", phase="powerplay", sort="r"))
            add(name, ([part["rows"][0][0]], part["rows"][0][1]) if part["rows"] else None, how, f"{part['rows'][0][1]} runs" if part["rows"] else None)
        elif heading == "Best steals":  # among auction signings only, however far down the full list
            good = top([r for r in money(c)[0] or () if r.get("gap", 0) > 0 and r["kind"] in ("Auction", "RTM", "Right to match")], lambda r: r["gap"], most=1)
            add(name, ([good[0]["cell"]], f"{good[0]['gap']:+.0f}") if good else None, how)
        else:
            add(name, _first(c, key, heading, column), how)
    death = answered(c, "", dict(kind="bowl", by="player", phase="deathovers", sort="w"))["rows"]
    add("Death Bowler of the Tournament", ([death[0][0]], None) if death else None, "Most wickets in the last five overs", f"{death[0][1]} wickets" if death else None)
    who, value = _mvp(c, lambda ls, p: _both(ls, p))
    add("Best All-Rounder", (who, None) if who else None, "Most MVP points a match, with at least 60 balls faced or 30 runs and 5 overs bowled or 3 wickets", f"{value} points a match" if who else None)
    who, value = _mvp(c, lambda ls, p: sum(l.r for l in ls if l.pos in (1, 2)))
    add("Best Opener", (who, None) if who else None, "Most runs batting first or second in the order", f"{value} runs" if who else None)
    potm = answered(c, "", dict(kind="field", by="player", sort="potm"))["rows"]
    add("Most Player of the Match awards", ([potm[0][0]], None) if potm else None, "Player of the Match awards in finished matches", f"{potm[0][1]} award{'' if potm[0][1] == 1 else 's'}" if potm else None)
    from services.tournament_mvp import mvp_table
    if not c.many and not c.stage and c.team is None:
        best = mvp_table(c.session, c.tour.id, limit=1)
        line = next((l for l in reversed(c.lines) if best and l.name == best[0].name and l.side.team["name"] == best[0].team_name), None)
        rows.insert(2, ["Most Valuable Player", player(line) if line else best[0].name if best else "Not enough recorded yet", None, f"{best[0].points:g} points" if best else None, "The tournament's own MVP table"])
    from services.stats_hub.reports_people import fairplay
    if not c.many:
        rules, fair, known = fairplay(c)
        lead = top([r for r in fair if r[2] >= rules["days"]] if any(r[2] for r in fair) else fair, lambda r: r[1], most=1) if known and rules["approved"] else []
        rows.append(["Fair Play Award", lead[0][0] if lead else "Waiting for the administrator's approval" if known else "Not enough recorded yet", None, f"{lead[0][1]} points" if lead else None, "The tournament administrator's own scoring"])
    out.append(table("Leaders for each award", ["Award", "Leader", "Level with", "Figure", "How it is decided"], rows))
    return out


def _both(ls, points):
    runs, balls = sum(l.r for l in ls if l.batted), sum(l.b for l in ls if l.batted)
    wickets, bowled = sum(l.w for l in ls if l.bowled), sum(l.bb for l in ls if l.bowled)
    return round(mean(points(l) for l in ls), 1) if (balls >= 60 or runs >= 30) and (bowled >= 30 or wickets >= 3) else None


FUN = (
    ("Scammer of the Tournament", "value", "Poorest returns", "Value", "Cost the most for what came back"), ("Duck King", "ducks", "Most ducks", "Ducks", "Most scores of nought"),
    ("Catch Drop King", "drops", "Most drops", "Drops", "Most catches dropped"), ("Expensive Spell King", "spells", "Most runs conceded", "Runs", "Most runs conceded in one match"),
    ("Unlucky Bowler", "costlydrops", "Unluckiest bowlers", "Catches dropped", "Most catches dropped off their bowling"), ("Lucky Batter", "costlydrops", "Luckiest batters", "Times dropped", "Dropped most often"),
    ("Collapse Kings", "starts", "Worst powerplay collapses", "Powerplay", "Most powerplay wickets lost in one innings"), ("Choke of the Tournament", "turnarounds", "Heartbreaks", "Highest chance", "Lost from the strongest position"),
    ("Unstable XI", "selection", "Most changed", "Changes a match", "Most changes from match to match"),
    ("Bench Warmer", "prices", "Most expensive without an appearance", None, "The biggest price without a match"),
)


@told("awards", "fun", "Just for fun", "Playful awards about the simulated cricket, not about the people playing. " + ESTIMATE)
def _fun(c):
    rows = []
    def add(name, who, figure, how):
        rows.append([name, who if who is not None else "Nobody yet", figure, how])
    for name, key, heading, column, how in FUN:
        if column is None:
            part = next((p for p in CATALOGUE[key]["fn"](c) if p["title"] == heading), None)
            lead = part["rows"][0] if part and part["rows"] else None
            add(name, lead and lead[0], lead and f"{part['columns'][4]}: {lead[4]}", how)
            continue
        found = _first(c, key, heading, column)
        add(name, found and found[0][0], found and found[1], how)
    won = [s for s in c.sides if s.res == "W" and s.low is not None]
    back = top(won, lambda s: s.low, down=False, most=1)
    add("Biggest Comeback", team(back[0]) if back else None, f"{pct(back[0].low)} at the lowest" if back else None, "Won from the least likely position")
    upset = []
    for s in c.sides:
        mine, theirs = mean(l.rating for l in s.lines), mean(l.rating for l in s.other.lines)
        if s.res == "W" and mine is not None and theirs is not None and theirs > mine:
            upset.append((theirs - mine, s))
    best = top(upset, lambda x: x[0], most=1)
    add("Biggest Upset", team(best[0][1]) if best else None, f"{best[0][0]:.1f} rating points below {best[0][1].opp['name']}" if best else None, "Beat the team rated furthest above them, by average rating on the day")
    tries = []
    for s in c.sides:
        for l in s.lines:
            if l.impact and s.res == "L" and (l.batted or l.bowled):
                from services.stats_hub.reports_people import points
                tries.append((points(l), l))
    worst = top(tries, lambda x: x[0], down=False, most=1)
    add("Unsuccessful Experiment", player(worst[0][1]) if worst else None, f"{worst[0][0]:.0f} points" if worst else None, "The Impact Player who added least in a defeat")
    return [table("Just for fun", ["Award", "Goes to", "Figure", "Why"], rows)]


# ── Head to head ─────────────────────────────────────────────────────

def _pairs(c, key):
    """Every meeting of two teams or managers, told once and always from the same one.

    A chosen team's page holds only that team's side of a match, so a meeting
    is known by its match, not by which side is here.
    """
    held, seen = defaultdict(list), set()
    for s in c.ordered():
        a, b, at = key(s), key(s.other), (s.book.id, s.match.id)
        if not a or not b or a == b or at in seen:
            continue
        seen.add(at)
        turned = (b, a) in held if c.team is not None else b < a
        held[(b, a) if turned else (a, b)].append(s.other if turned else s)
    return held


@told("rivals", "rivalries", "Team rivalries", "Every pair of teams that has met. Choose all seasons above for the full history.")
def _rivalries(c):
    held = _pairs(c, lambda s: norm(s.team["name"]))
    rows, one = [], []
    for ss in held.values():
        r, last = record(ss), ss[-5:]
        rows.append([team(ss[-1]), team(ss[-1].other), len(ss), r["W"], r["L"], r["T"], "".join(s.res for s in last), sum(close(s) for s in ss)])
    for ss in held.values():
        for group in (ss, [s.other for s in ss]):
            one += [(run, now) for run, now in streaks({0: group}, lambda s: s.res == "W")]
    heads = ["Team", "Opponent", "Matches", "Won", "Lost", "Tied", "Last five", "Close matches"]
    grounds = defaultdict(list)
    for s in c.sides:
        if s.match.venue:
            grounds[s.team["name"], s.match.venue].append(s)
    fort = [[team(v[-1]), v[-1].match.venue, len(v), record(v)["W"], rate(record(v)["W"], len(v), 100, 1)] for v in grounds.values() if len(v) >= 3]
    big = [(s, margin(s)) for s in c.sides if margin(s) and margin(s)[1] is not None]
    return [table("Most played", heads, top(rows, lambda r: r[2], most=40)), table("Closest rivalries", heads, top([r for r in rows if r[2] >= 2], lambda r: (-abs(r[3] - r[4]), r[2], r[7]))),
            table("Longest hold over one opponent", ["Team", "Opponent", "Wins in a row", "From", "To", "Still going"], ([team(x[0][-1]), team(x[0][-1].other), len(x[0]), game(x[0][0]), game(x[0][-1]), "Yes" if x[1] else "No"] for x in top(one, lambda x: len(x[0])))),
            table("Biggest wins over a rival", ["Team", "Opponent", "Won by", "Match"], ([team(s), team(s.other), m[0], game(s)] for s, m in top(big, lambda x: x[1][1], most=10)), "Wins batting first."),
            table("Strongholds", ["Team", "Stadium", "Matches", "Won", "Win %"], top(fort, lambda r: (r[4], r[2])), "At least three matches at the ground.")]


@told("rivals", "managerrivals", "Manager rivalries", "Every pair of managers who have played each other. A manager is the person who played the match.")
def _manager_rivals(c):
    held = _pairs(c, lambda s: s.manager_key)
    rows, one = [], []
    for ss in held.values():
        r = record(ss)
        rows.append([manager(ss[-1]), manager(ss[-1].other), len(ss), r["W"], r["L"], r["T"], "".join(s.res for s in ss[-5:])])
        for group in (ss, [s.other for s in ss]):
            one += [(run, now) for run, now in streaks({0: group}, lambda s: s.res == "W")]
    return [table("Most played", ["Manager", "Opponent", "Matches", "Won", "Lost", "Tied", "Last five"], top(rows, lambda r: r[2], most=40)),
            table("Longest hold over one opponent", ["Manager", "Opponent", "Wins in a row", "From", "To"], ([manager(x[0][-1]), manager(x[0][-1].other), len(x[0]), game(x[0][0]), game(x[0][-1])] for x in top(one, lambda x: len(x[0]))))]


asked("rivals", "duels", "Batter against bowler", "From the ball-by-ball record. Compare any two players with the filters in Statsguru.",
      ("Most runs", dict(by="player,bowler", sort="r")), ("Most balls faced", dict(by="player,bowler", sort="b")), ("Most dismissals", dict(by="player,bowler", sort="out")), ("Best strike rates", dict(by="player,bowler", sort="sr", minb=12)))


@told("rivals", "form", "Recent form", "The last five matches of every team, newest last.")
def _form(c):
    groups = defaultdict(list)
    for s in c.ordered():
        groups[s.team["name"]].append(s)
    return [table("Last five matches", ["Team", "Form", "Won", "Run rate", "Rate against"],
                  top([[team(ss[-1]), "".join(s.res for s in ss[-5:]), record(ss[-5:])["W"], rate(sum(num(s.r) for s in ss[-5:]), sum(num(s.b) for s in ss[-5:]), 6), rate(sum(num(s.other.r) for s in ss[-5:]), sum(num(s.other.b) for s in ss[-5:]), 6)] for ss in groups.values()], lambda r: (r[2], r[3] or 0), most=60))]


# ── Hall of Fame ─────────────────────────────────────────────────────

@told("hall", "champions", "Champions and award winners", "Every award the bots gave, for this tournament or for all its seasons.")
def _champions(c):
    from models import TournamentHonour
    from services.tournament_awards import AWARD_LABEL
    names = {t.id: t.name for t in c.tours}
    given = c.session.query(TournamentHonour).filter(TournamentHonour.tournament_id.in_(names)).order_by(TournamentHonour.id.desc()).all()
    by = defaultdict(dict)
    for h in given:
        by[h.tournament_id].setdefault(h.award, h)
    titles = Counter(v["champion"].team_name for v in by.values() if v.get("champion") and v["champion"].team_name)
    label = lambda a: AWARD_LABEL.get(a, a).split(" ", 1)[-1]
    who = lambda h: (h.player_name or h.team_name) if h else None
    return [table("Champions", ["Season", "Champion", "Runner-up", "Orange Cap", "Purple Cap", "MVP"], ([names[t], *(who(by[t].get(a)) for a in ("champion", "runner_up", "orange_cap", "purple_cap", "mvp"))] for t in names if t in by), "" if by else "No season here has given its awards yet."),
            table("Most titles", ["Team", "Titles"], titles.most_common(15)),
            table("Every award", ["Season", "Award", "Winner", "Team", "For"], ([names[h.tournament_id], label(h.award), who(h), h.team_name, h.value] for h in given[:150] if who(h)))]


asked("hall", "allplayers", "Player records", "Choose all seasons above for career figures. Players are matched by name across seasons.",
      ("Most runs", dict(sort="r")), ("Most wickets", dict(kind="bowl", sort="w")), ("Highest scores", dict(view="innings", sort="r")), ("Best figures", dict(kind="bowl", view="innings", sort="w")), ("Most Player of the Match awards", dict(kind="field", sort="potm")))
asked("hall", "allteams", "Team and manager records", "Choose all seasons above for the full history.",
      ("Best teams", dict(kind="team", sort="won", rows=40)), ("Team by season", dict(kind="team", by="team,season", sort="won", rows=60)), ("Most successful managers", dict(kind="team", by="manager", sort="won", rows=40)))


@told("hall", "movement", "Players on the move", "Teams each player has appeared for, season by season. Choose all seasons above.")
def _movement(c):
    held = defaultdict(dict)
    for s in c.ordered():
        for l in s.lines:
            held[c.who(l)][s.book.name, s.team["name"]] = l
    rows = [[player(list(v.values())[-1]), len({t for _s, t in v}), len({x for x, _t in v}), " → ".join(dict.fromkeys(f"{t}" for _s, t in v))] for v in held.values() if len({t for _s, t in v}) > 1]
    return [table("Most teams", ["Player", "Teams", "Seasons", "In order"], top(rows, lambda r: (r[1], r[2]), most=40), "" if rows else "Nobody has played for two teams here.")]


@told("hall", "marketrecords", "Auction and draft records", "Original contract prices. Seasons may have different budgets, so compare prices across seasons with care.")
def _market(c):
    from services.stats_hub.reports_people import money, _missing
    rows, currency, _p = money(c)
    if rows is None:
        return _missing("Highest prices")
    names = {t.id: t.name for t in c.tours}
    known = [r for r in rows if r["fair"]]
    row = lambda r: [names[r["tour"]], r["cell"], r["team"], r["kind"], r["fair"], r["matches"], round(r["points"])]
    heads = ["Season", "Player", "Team", "How", f"Price ({currency})", "Matches", "Points"]
    return [table("Highest prices", heads, map(row, top(known, lambda r: r["fair"], most=20))), table("Best first picks", ["Season", "Player", "Team", "Pick", "Matches", "Points"], ([names[r["tour"]], r["cell"], r["team"], r["overall"], r["matches"], round(r["points"])] for r in top([r for r in rows if r["overall"] and r["overall"] <= 10 and r["matches"]], lambda r: r["points"], most=10)), "Players taken in the first ten picks.")]
