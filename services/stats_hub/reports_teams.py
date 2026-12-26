"""Team, selection, toss and manager reports."""
from collections import Counter, defaultdict

from services.stats_hub import facts as F
from services.stats_hub.book import num, overs, rate
from services.stats_hub.reports import ESTIMATE, RES, ROWS, asked, game, manager, heat, mean, pct, player, rival, score, table, team, told, top


def full(side):
    """Legal balls in a full innings of this match."""
    return num(side.book.overs) * (5 if side.match.ball_format == "The100" else 6)


def level(side):
    """The scores finished equal, so any winner came from a Super Over."""
    return side.r is not None and side.r == side.other.r


def margin(side):
    """``(words, runs won by, wickets left, balls left)`` for the winner.

    A win with the scores level has words but no margin.
    """
    if side.res != "W" or side.r is None or side.other.r is None:
        return None
    if level(side):
        return "Super Over" if "super over" in str(side.match.result or "").lower() else "Scores level", None, None, None
    if side.first:
        won = side.r - side.other.r
        return f"{won} run{'' if won == 1 else 's'}", won, None, None
    left, spare = 10 - num(side.w), max(0, full(side) - num(side.b))
    return f"{left} wicket{'' if left == 1 else 's'} ({spare} balls left)", None, left, spare


def close(side):
    """A match decided by ten runs or fewer, in the last over, or after the scores were level."""
    m = margin(side) or margin(side.other)
    return bool(m) and (level(side) or (m[1] <= 10 if m[1] is not None else m[3] <= 6))


def phases(side):
    """``{phase: [runs, wickets, legal balls]}`` of one recorded innings."""
    out = {k: [0, 0, 0] for k in ("pp", "mid", "dth")}
    for b in side.balls:
        if b.phase in out:
            out[b.phase][0] += b.total
            out[b.phase][1] += b.wicket
            out[b.phase][2] += b.legal
    return out


def covered(side):
    """The innings was recorded from its first ball, so nothing seen means nothing happened."""
    balls = side.balls
    if not balls or any(b.phase is None for b in balls):
        return False
    return balls[0].b0 is not None or (sum(b.total for b in balls), sum(bool(b.wicket) for b in balls), sum(b.legal for b in balls)) == (num(side.r), num(side.w), num(side.b))


def record(sides):
    return Counter(s.res for s in sides)


def wl(sides):
    r = record(sides)
    return f"{r['W']}-{r['L']}" + (f"-{r['T']}" if r["T"] else "")


asked("teams", "teamrecord", "Team records", "Matches with a result.",
      ("Overall", dict(kind="team", sort="wp")), ("Batting first and chasing", dict(kind="team", by="innings,team", sort="won", per=20)))
asked("teams", "teamground", "Best teams at each stadium, pitch and against each opponent", "Matches with a result.",
      ("At each stadium", dict(kind="team", by="stadium,team", sort="won", per=3)), ("On each pitch", dict(kind="team", by="pitch,team", sort="won", per=4)),
      ("Against each opponent", dict(kind="team", by="team,opponent", sort="won", rows=40)))


@told("teams", "totals", "Highest and lowest totals", "A low total counts only when the innings was finished: all out, all its overs bowled, or a chase that was lost.")
def _totals(c):
    heads = ["Team", "Total", "Overs", "Against", "Match", "Result"]
    row = lambda s: [team(s), score(s), overs(num(s.b)), rival(s), game(s), RES.get(s.res)]
    made = [s for s in c.sides if s.r is not None]
    done = [s for s in made if s.w >= 10 or num(s.b) >= full(s) or (not s.first and s.res == "L")]
    chased = [s for s in made if not s.first and s.res == "W" and not level(s)]
    kept = [s for s in made if s.first and s.res == "W" and not level(s)]
    return [table("Highest totals", heads, map(row, top(made, lambda s: (s.r, -num(s.b)), most=10))), table("Lowest five totals", heads, map(row, top(done, lambda s: (s.r, num(s.b)), down=False, most=5))),
            table("Highest successful chases", heads, map(row, top(chased, lambda s: s.r, most=10))), table("Lowest totals defended", heads, map(row, top(kept, lambda s: s.r, down=False, most=10)))]


@told("teams", "margins", "Biggest and closest wins", "Winning margins from the scorecards.")
def _margins(c):
    won = [(s, margin(s)) for s in c.sides if margin(s)]
    heads = ["Winner", "Won by", "Against", "Match"]
    row = lambda x: [team(x[0]), x[1][0], rival(x[0]), game(x[0])]
    return [table("Biggest wins by runs", heads, map(row, top([x for x in won if x[1][1] is not None], lambda x: x[1][1], most=10))),
            table("Biggest wins by wickets", heads, map(row, top([x for x in won if x[1][2] is not None], lambda x: (x[1][2], x[1][3]), most=10))),
            table("Closest wins", heads, map(row, top([x for x in won if close(x[0]) and not level(x[0])], lambda x: x[1][1] if x[1][1] is not None else x[1][3], down=False, most=10)), "Won by ten runs or fewer, or in the last over.")]


@told("teams", "teamphases", "Powerplay and death overs", "Each team's batting and bowling in the first six and last five overs, from matches recorded ball by ball.")
def _team_phases(c):
    held = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))
    seen = {}
    for s in c.sides:
        if not s.balls and not s.against:
            continue
        seen[s.team["name"]] = s
        for part, source in (("bat", phases(s)), ("bowl", phases(s.other))):
            for phase, values in source.items():
                for i, v in enumerate(values):
                    held[s.team["name"]][part, phase][i] += v
    def board(title, part, phase, down):
        rows = [[team(seen[name]), v[part, phase][0], v[part, phase][1], overs(v[part, phase][2]), rate(v[part, phase][0], v[part, phase][2], 6)] for name, v in held.items() if v[part, phase][2]]
        return table(title, ["Team", "Runs", "Wickets", "Overs", "Run rate"], top(rows, lambda r: r[4], down=down))
    return [board("Best powerplay batting", "bat", "pp", True), board("Best death batting", "bat", "dth", True), board("Best powerplay bowling", "bowl", "pp", False), board("Best death bowling", "bowl", "dth", False)]


@told("teams", "starts", "Starts and collapses", "Wickets lost in the first two overs and the powerplay, and runs from the first over. From the ball-by-ball record.")
def _starts(c):
    known = [s for s in c.sides if s.balls and s.balls[0].b0 is not None]
    early = {id(s): sum(b.wicket for b in s.balls if b.over in (1, 2)) for s in known}
    first = {id(s): sum(b.total for b in s.balls if b.over == 1) for s in known}
    pp = {id(s): phases(s)["pp"] for s in known}
    held = defaultdict(list)
    for s in known:
        held[s.team["name"]].append(s)
    return [table("Most wickets lost in the first two overs", ["Team", "Wickets", "Innings", "Average"],
                  top([[team(ss[-1]), sum(early[id(s)] for s in ss), len(ss), round(mean(early[id(s)] for s in ss), 2)] for ss in held.values()], lambda r: r[1])),
            table("Worst powerplay collapses", ["Team", "Powerplay", "Final total", "Against", "Match", "Result"],
                  ([team(s), f"{pp[id(s)][0]}/{pp[id(s)][1]}", score(s), rival(s), game(s), RES.get(s.res)] for s in top([s for s in known if pp[id(s)][1] >= 3], lambda s: (pp[id(s)][1], -pp[id(s)][0]), most=10)), "Three or more wickets down."),
            table("Best first overs", ["Team", "Runs", "Against", "Match"], ([team(s), first[id(s)], rival(s), game(s)] for s in top(known, lambda s: first[id(s)], most=10))),
            table("First-over runs", ["Team", "Runs", "Innings", "Average"], top([[team(ss[-1]), sum(first[id(s)] for s in ss), len(ss), round(mean(first[id(s)] for s in ss), 1)] for ss in held.values()], lambda r: r[3]))]


@told("teams", "turnarounds", "Comebacks and heartbreaks", "The lowest and highest estimated chance of winning a team had at any point. " + ESTIMATE)
def _turnarounds(c):
    known = [s for s in c.sides if s.low is not None]
    row = lambda s, value: [team(s), pct(value), score(s), score(s.other), rival(s), game(s)]
    won = [s for s in known if s.res == "W"]
    lost = [s for s in known if s.res == "L"]
    heads = ["Team", "Lowest chance", "Scored", "Conceded", "Against", "Match"]
    return [table("Unlikeliest chases", heads, (row(s, s.low) for s in top([s for s in won if not s.first], lambda s: s.low, down=False, most=10))),
            table("Unlikeliest defences", heads, (row(s, s.low) for s in top([s for s in won if s.first], lambda s: s.low, down=False, most=10))),
            table("Heartbreaks", ["Team", "Highest chance", *heads[2:]], (row(s, s.high) for s in top(lost, lambda s: s.high, most=10)), "Lost after being this close to winning."),
            table("One-sided defeats", ["Team", "Highest chance", *heads[2:]], (row(s, s.high) for s in top(lost, lambda s: s.high, down=False, most=10)), "Never had more than this chance of winning.")]


def streaks(groups, good):
    """The longest run of matches in a row for each group of sides."""
    out = []
    for sides in groups.values():
        run, best = [], []
        for s in sides:
            run = [*run, s] if good(s) else []
            if run and len(run) >= len(best):
                best = run
        if len(best) >= 2:
            out.append((best, bool(run) and len(run) == len(best)))
    return top(out, lambda x: len(x[0]))


@told("teams", "streaks", "Winning and losing streaks", "Matches in a row, in the order they were played.")
def _streaks(c):
    groups = defaultdict(list)
    for s in c.ordered():
        groups[s.team["name"]].append(s)
    heads = ["Team", "Matches", "From", "To", "Still going"]
    row = lambda x: [team(x[0][-1]), len(x[0]), game(x[0][0]), game(x[0][-1]), "Yes" if x[1] else "No"]
    return [table("Longest winning streaks", heads, map(row, streaks(groups, lambda s: s.res == "W"))), table("Longest losing streaks", heads, map(row, streaks(groups, lambda s: s.res == "L")))]


@told("teams", "balance", "Dependence and balance", "How much of a team's runs and wickets came from its leading players.")
def _balance(c):
    held = defaultdict(lambda: dict(r=Counter(), w=Counter(), side=None, name={}))
    for l in c.lines:
        row = held[l.side.team["name"]]
        row["side"] = l.side
        row["name"][c.who(l)] = l
        row["r"][c.who(l)] += l.r if l.batted else 0
        row["w"][c.who(l)] += l.w if l.bowled else 0
    rows = []
    for row in held.values():
        r, w = sum(row["r"].values()), sum(row["w"].values())
        if not r:
            continue
        best, bowler = row["r"].most_common(3), row["w"].most_common(3)
        need, count = 0.8 * r, 0
        for _k, v in row["r"].most_common():
            need, count = need - v, count + 1
            if need <= 0:
                break
        rows.append([team(row["side"]), player(row["name"][best[0][0]]), rate(best[0][1], r, 100, 1), rate(sum(v for _k, v in best), r, 100, 1), count,
                     player(row["name"][bowler[0][0]]) if w else None, rate(bowler[0][1], w, 100, 1) if w else None, rate(sum(v for _k, v in bowler), w, 100, 1) if w else None])
    heads = ["Team", "Leading batter", "% of runs", "Top three %", "Players for 80% of runs", "Leading bowler", "% of wickets", "Top three % of wickets"]
    return [table("Most dependent on one batter", heads, top(rows, lambda r: r[2])), table("Best balanced", heads, top(rows, lambda r: r[3], down=False))]


# ── Selection and toss ───────────────────────────────────────────────

def selection(sides):
    """What changed from match to match in one team's (or manager's) line-ups."""
    elevens = [frozenset(l.key for l in s.lines) for s in sides]
    orders = [{l.key: l.pos for l in s.lines if l.pos} for s in sides]
    xi = [len(b - a) for a, b in zip(elevens, elevens[1:])]
    order = []
    for a, b in zip(orders, orders[1:]):
        both = [k for k in a if k in b]
        if both:
            order.append(sum(a[k] != b[k] for k in both))
    tried = defaultdict(set)
    for o in orders:
        for k, pos in o.items():
            tried[pos].add(k)
    return dict(used=len(frozenset().union(*elevens)) if elevens else 0, different=len(set(elevens)), same=max(Counter(elevens).values(), default=0),
                xi=mean(xi), order=mean(order), tried=tried)


@told("selection", "selection", "Changing and settled teams", "A change is a player who was not in the previous match's team. Order changes count players who batted in both matches but in a different position.")
def _selection(c):
    from services.stats_hub import investment
    groups = defaultdict(list)
    for s in c.ordered():
        groups[s.book.id, s.team["id"]].append(s)
    squads = Counter()
    for t in c.tours:
        for r in (investment.held(c.session, t) or {}).get("rows", ()):
            if r["squad"]:
                squads[t.id, r["squad"]] += 1
    rows, tried = [], []
    for (tid, _team), sides in groups.items():
        x = selection(sides)
        size = squads.get((tid, sides[0].team["name"].strip().casefold()))
        rows.append([team(sides[-1]), len(sides), x["used"], None if x["xi"] is None else round(x["xi"], 1), None if x["order"] is None else round(x["order"], 1), x["different"], x["same"],
                     f"{min(100, 100 * x['used'] / size):.0f}%" if size else None])
        tried.append([team(sides[-1]), *(len(x["tried"].get(p, ())) or None for p in range(1, 12))])
    heads = ["Team", "Matches", "Players used", "Changes a match", "Order changes a match", "Different teams", "Most matches unchanged", "Squad used"]
    changed = [r for r in rows if r[3] is not None]
    return [table("Most changed", heads, top([r for r in changed if r[3]], lambda r: (r[3], r[2]))), table("Most settled", heads, top(changed, lambda r: (r[3], r[2]), down=False), "Squad used needs a linked auction or draft."),
            table("Players tried at each batting position", ["Team", *range(1, 12)], top(tried, lambda r: sum(v or 0 for v in r[1:])))]


@told("selection", "lineups", "Line-ups match by match", "Each player's batting position in each match. “XI” played without batting, “IP” came in as the Impact Player. Choose a team above; without one, this shows the first.")
def _lineups(c):
    sides = c.ordered()
    if not sides:
        return []
    if c.team is None:
        first = min(sides, key=lambda s: s.team["name"].casefold())
        sides = [s for s in sides if s.team["id"] == first.team["id"] and s.book is first.book]
    sides = sides[-20:]
    held, last, spots = defaultdict(dict), {}, defaultdict(Counter)
    for i, s in enumerate(sides):
        for l in s.lines:
            last[l.key] = l
            held[l.key][i] = l.pos or ("IP" if l.impact else "XI")
            if l.pos:
                spots[l.key][l.pos] += 1
    names = sorted(held, key=lambda k: (-len(held[k]), last[k].name))
    name = sides[0].team["name"]
    order = sorted(spots, key=lambda k: min(p for p, n in spots[k].items() if n == max(spots[k].values())))
    changes = [[game(s), rival(s), RES.get(s.res), ", ".join(sorted(l.name for l in s.lines if l.key not in was)) or "None", ", ".join(sorted(last[k].name for k in was - {l.key for l in s.lines})) or "None"]
               for s, was in zip(sides[1:], [{l.key for l in p.lines} for p in sides])]
    return [table(f"{name}: positions", ["Player", *(game(s)["v"] for s in sides), "Matches"], ([player(last[k]), *(held[k].get(i) for i in range(len(sides))), len(held[k])] for k in names),
                  "The last 20 matches at most." if len(sides) == 20 else ""),
            heat(f"{name}: how often each player batted in each position", range(1, 12), [last[k].name for k in order], [[spots[k].get(p) for p in range(1, 12)] for k in order], unit="innings"),
            table(f"{name}: changes", ["Match", "Against", "Result", "In", "Out"], changes)]


@told("selection", "toss", "Tosses", "Only matches whose toss was recorded.")
def _toss(c):
    known = [s for s in c.sides if s.toss is not None]
    def board(title, label, groups, cell):
        rows = []
        for sides in groups.values():
            won, lost = [s for s in sides if s.toss], [s for s in sides if not s.toss]
            win = lambda x: rate(record(x)["W"], len(x), 100, 1) if x else None
            rows.append([cell(sides[-1]), len(sides), len(won), len(lost), win(won), win(lost), sum(s.first for s in won), sum(not s.first for s in won)])
        return table(title, [label, "Matches", "Tosses won", "Tosses lost", "Win % after winning", "Win % after losing", "Won it and batted", "Won it and chased"], top(rows, lambda r: (r[2], r[4] or 0)))
    teams, people, choice = defaultdict(list), defaultdict(list), defaultdict(list)
    for s in known:
        teams[s.team["name"]].append(s)
        if s.manager:
            people[s.manager_key].append(s)
        if s.toss:
            choice[s.first].append(s)
    n = len({(s.book.id, s.match.id) for s in known})
    return [dict(board("By team", "Team", teams, team), note=f"{n} of {c.finished} finished matches recorded the toss."), board("By manager", "Manager", people, lambda s: s.manager),
            table("What the toss winner did", ["Choice", "Matches", "Won the match", "Win %"], ([("Batted first" if k else "Chased"), len(v), record(v)["W"], rate(record(v)["W"], len(v), 100, 1)] for k, v in sorted(choice.items(), reverse=True)))]


# ── Managers ─────────────────────────────────────────────────────────
WHO = ("A manager is the person who played the match, not the owner of the team. Matches simulated by the bot, or handed to someone else part way through, belong to nobody.")


def managers(c):
    held = defaultdict(list)
    for s in c.ordered():
        if s.manager:
            held[s.manager_key].append(s)
    return held


@told("managers", "managers", "Manager records", WHO)
def _managers(c):
    held = managers(c)
    rows, more = [], []
    for sides in held.values():
        r = record(sides)
        late = [s for s in sides if F.KNOCKOUT(s.match.stage)]
        tosses = [s for s in sides if s.toss is not None]
        rows.append([manager(sides[-1]), ", ".join(dict.fromkeys(s.team["name"] for s in reversed(sides))), len(sides), r["W"], r["L"], r["T"], rate(r["W"], len(sides), 100, 1),
                     sum(num(s.r) for s in sides), sum(num(s.other.w) for s in sides)])
        more.append([manager(sides[-1]), wl([s for s in sides if not s.first]), wl([s for s in sides if s.first]), wl(late), wl([s for s in sides if close(s)]),
                     rate(sum(s.toss for s in tosses), len(tosses), 100, 1) if tosses else None, len(sides)])
    heads = ["Manager", "Teams", "Matches", "Won", "Lost", "Tied", "Win %", "Runs", "Wickets"]
    enough = [r for r in rows if r[2] >= 3]
    return [table("Best win percentage", heads, top(enough, lambda r: (r[6], r[2])), "At least three matches."), table("Most wins", heads, top(rows, lambda r: (r[3], r[6]))),
            table("Lowest win percentage", heads, top(enough, lambda r: (r[6], -r[2]), down=False), "At least three matches."),
            table("Chasing, defending, knockouts and close matches", ["Manager", "Chasing", "Batting first", "Knockouts", "Close matches", "Tosses won %"], (r[:-1] for r in top(more, lambda r: r[-1], most=40)),
                  "Won-lost, and tied where there were any. A close match was decided by ten runs or fewer, or in the last over.")]


@told("managers", "managergames", "Managers' best and worst matches", WHO)
def _manager_games(c):
    sides = [s for s in c.sides if s.manager and s.r is not None and s.other.r is not None]
    heads = ["Manager", "Team", "Scored", "Conceded", "Against", "Match"]
    row = lambda s: [manager(s), team(s), score(s), score(s.other), rival(s), game(s)]
    won = [s for s in sides if margin(s) and margin(s)[1] is not None]
    lost = [s for s in sides if margin(s.other) and margin(s.other)[1] is not None]
    known = [s for s in sides if s.res == "W" and s.low is not None]
    return [table("Biggest wins", heads, map(row, top(won, lambda s: margin(s)[1], most=10)), "Wins batting first, by runs."), table("Heaviest defeats", heads, map(row, top(lost, lambda s: margin(s.other)[1], most=10)), "Defeats while chasing, by runs."),
            table("Unlikeliest wins", ["Manager", "Lowest chance", *heads[1:]], ([manager(s), pct(s.low), *row(s)[1:]] for s in top(known, lambda s: s.low, down=False, most=10)), ESTIMATE)]


@told("managers", "decisions", "Managers' decisions", WHO + " Impact Players, batting orders and bowlers used in the matches they managed.")
def _decisions(c):
    from services.stats_hub.reports_people import points
    rows = []
    for sides in managers(c).values():
        x = selection(sides)
        known = [s for s in sides if s.impact_known]
        used = [l for s in known for l in s.impact]
        bowlers = mean(sum(l.bowled for l in s.lines) for s in sides)
        rows.append([manager(sides[-1]), len(sides), len({s.match.id for s in known if s.impact}) if known else None, round(mean(points(l) for l in used), 1) if used else None,
                     rate(sum(s.res == "W" for s in known if s.impact), sum(bool(s.impact) for s in known), 100, 1) if used else None,
                     None if x["xi"] is None else round(x["xi"], 1), None if x["order"] is None else round(x["order"], 1), round(bowlers, 1)])
    heads = ["Manager", "Matches", "Impact Players used", "Points from each", "Win % when used", "Changes a match", "Order changes a match", "Bowlers a match"]
    return [table("Decisions", heads, top(rows, lambda r: r[1], most=40), "Points are the tournament's MVP points for batting and bowling. A blank means it was not recorded.")]


asked("managers", "manageropp", "Managers against each other", WHO, ("Head to head", dict(kind="team", by="manager,rival", sort="won", rows=40)))
asked("managers", "managerplayers", "Players under each manager", WHO,
      ("Most runs under a manager", dict(by="manager,player", sort="r", per=5)), ("Most wickets under a manager", dict(kind="bowl", by="manager,player", sort="w", per=5)))
asked("managers", "managerground", "Managers by stadium, pitch and stage", WHO,
      ("At each stadium", dict(kind="team", by="stadium,manager", sort="won", per=3)), ("On each pitch", dict(kind="team", by="pitch,manager", sort="won", per=5)), ("In each stage", dict(kind="team", by="stage,manager", sort="won", per=10)))
