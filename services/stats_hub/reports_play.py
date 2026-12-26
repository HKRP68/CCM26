"""Batting, bowling, fielding and pressure reports."""
from collections import Counter, defaultdict, deque
import statistics

from services.stats_hub import guru as G
from services.stats_hub.book import num, overs, rate
from services.stats_hub.reports import (CLOSE, ESTIMATE, RES, ROWS, answered, asked, game, heat, mean, pct, player, rival, table, told, top)
from services.stats_hub.reports_teams import level

LATER = "Only matches recorded ball by ball can answer this."

# ── Batting ──────────────────────────────────────────────────────────
asked("batting", "runs", "Most runs", "Every run on the scorecards, with averages, strike rates, boundaries and ducks.",
      ("Most runs", dict(sort="r")), ("Best averages", dict(sort="avg")), ("Best strike rates", dict(sort="sr")))
asked("batting", "innings", "Best single innings", "One innings at a time. A strike rate needs ten balls.",
      ("Highest scores", dict(view="innings", sort="r")), ("Fastest innings by strike rate", dict(view="innings", sort="sr")),
      ("Highest scores in a defeat", dict(view="innings", sort="r", result="lost")))
asked("batting", "boundaries", "Boundaries", "Fours and sixes from the scorecards.",
      ("Most boundaries", dict(sort="bnd")), ("Most sixes", dict(sort="s6")), ("Most fours", dict(sort="s4")))
asked("batting", "dots", "Dot balls faced", "Balls faced without a run off the bat.", ("Most dot balls", dict(sort="dots")), ("Smallest share of dot balls", dict(sort="dotp")))
asked("batting", "ducks", "Ducks", "Out for nought. A golden duck is out to the first ball faced.", ("Most ducks", dict(sort="dk")), ("Most golden ducks", dict(sort="gdk")))
asked("batting", "teamshare", "Share of the team's runs", "A player's runs as a part of every run their team made in the innings they batted.",
      ("Largest share of team runs", dict(sort="share")))
asked("batting", "batopp", "Runs against each team", "Every batter's record against each opponent.",
      ("Best against each team", dict(by="opponent,player", sort="r", per=5)), ("Most runs against one team", dict(by="player,opponent", sort="r")))
asked("batting", "batbowler", "Runs against each bowler", "From the ball-by-ball record.",
      ("Most runs off one bowler", dict(by="player,bowler", sort="r")), ("Most often out to one bowler", dict(by="player,bowler", sort="out")))
asked("batting", "battype", "Batting against pace and spin", "From the ball-by-ball record, by the bowler's recorded style.",
      ("Most runs against each type", dict(by="bowling,player", sort="r", per=5)), ("Best strike rates against each type", dict(by="bowling,player", sort="sr", per=5)),
      ("Most often out to one type", dict(by="player,bowling", sort="out")))
asked("batting", "batground", "Batting at each stadium and pitch", "The ground and pitch each match was played on.",
      ("Best at each stadium", dict(by="stadium,player", sort="r", per=3)), ("Best on each pitch", dict(by="pitch,player", sort="r", per=5)))
asked("batting", "batposition", "Batting positions", "The position each player really batted in.",
      ("Best at each position", dict(by="position,player", sort="r", per=3)), ("Each team at each position", dict(by="position,team", sort="r", per=4)))
asked("batting", "batovers", "Runs in each over", "Runs off the bat in the over they were scored.",
      ("Best in each over", dict(by="over,player", sort="r", per=3)), ("Most runs in the first over", dict(by="player", over="over1", sort="r")))
asked("batting", "batphases", "Runs in each phase", "Powerplay, middle overs and death overs.",
      ("Most runs in each phase", dict(by="phase,player", sort="r", per=5)), ("Best strike rates in each phase", dict(by="phase,player", sort="sr", per=5)))
asked("batting", "chasing", "Batting first and chasing", "The same players in the two halves of a match.",
      ("Most runs chasing", dict(innings="chasing", sort="r")), ("Most runs batting first", dict(innings="battingfirst", sort="r")))
asked("batting", "batknockouts", "Batting in knockouts", "Matches after the league stage.", ("Most knockout runs", dict(stage="knockouts", sort="r")))


@told("batting", "winsandlosses", "Runs in wins and losses", "The same player's batting average when the team won and when it lost.")
def _wins_losses(c):
    held = defaultdict(lambda: dict(line=None, W=[0, 0, 0], L=[0, 0, 0]))
    for line in c.lines:
        if line.batted and line.side.res in "WL":
            row = held[c.who(line)]
            row["line"] = line
            for i, v in enumerate((1, line.r, int(line.out))):
                row[line.side.res][i] += v
    rows = [(player(r["line"]), r["W"][0], r["W"][1], rate(r["W"][1], r["W"][2]), r["L"][0], r["L"][1], rate(r["L"][1], r["L"][2]), r["L"][1] - r["W"][1]) for r in held.values()]
    heads = ["Player", "Inns won", "Runs won", "Avg won", "Inns lost", "Runs lost", "Avg lost", "Lost minus won"]
    return [answered(c, "Most runs in wins", dict(result="won", sort="r")), answered(c, "Most runs in defeats", dict(result="lost", sort="r")),
            table("More runs in defeats than in wins", heads, top([r for r in rows if r[7] > 0 and r[1] and r[4]], lambda r: r[7]),
                  "Only players who batted in at least one win and one defeat.")]


@told("batting", "fastest", "Fastest 30, 50 and 100", "Balls taken to reach each mark. " + LATER)
def _fastest(c):
    out = []
    for mark, field in ((30, "to30"), (50, "to50"), (100, "to100")):
        found = [l for l in c.lines if l.batted and isinstance(getattr(l, field), int) and l.r >= mark]
        out.append(table(f"Fastest {mark}s", ["Player", "Balls", "Final score", "Match", "Against", "Result"],
                         ([player(l), getattr(l, field), f"{l.r}{'' if l.out else '*'} ({l.b})", game(l.side), rival(l.side), RES.get(l.side.res)]
                          for l in top(found, lambda l: (getattr(l, field), -l.r), down=False, most=10))))
    return out


@told("batting", "firstsix", "Runs from the first six balls", "What a batter makes of the first six balls they face in an innings. " + LATER)
def _first_six(c):
    held = defaultdict(list)
    for line in c.lines:
        if line.six is not None and line.b:
            held[c.who(line)].append(line)
    rows = [(player(ls[-1]), len(ls), sum(l.six for l in ls), rate(sum(l.six for l in ls), sum(min(6, l.b) for l in ls), 100), max(l.six for l in ls)) for ls in held.values()]
    heads = ["Player", "Innings", "Runs", "SR", "Best start"]
    return [table("Fastest starters", heads, top([r for r in rows if r[1] >= 3], lambda r: (r[3], r[2])), "At least three innings."),
            table("Best single starts", ["Player", "Runs from first six", "Final score", "Match", "Against"],
                  ([player(l), l.six, f"{l.r}{'' if l.out else '*'}", game(l.side), rival(l.side)] for l in top([x for ls in held.values() for x in ls], lambda l: (l.six, l.r), most=10)))]


@told("batting", "finishers", "Finishers", "Chases in which a batter faced at least six balls in the last five overs. A finish is successful when the team won. " + LATER)
def _finishers(c):
    held = defaultdict(list)
    for side in c.sides:
        if side.first or side.res not in "WL" or level(side):  # a Super Over: the chase itself was tied
            continue
        late = defaultdict(lambda: [0, 0])
        for b in side.balls:
            if b.phase == "dth" and b.bl:
                late[b.bl.key][0] += b.runs
                late[b.bl.key][1] += b.faced
        for line in side.lines:
            r, b = late.get(line.key, (0, 0))
            if b >= 6:
                held[c.who(line)].append((line, r, b))
    rows = []
    for tries in held.values():
        won = sum(l.side.res == "W" for l, _r, _b in tries)
        stayed = sum(l.side.res == "W" and not l.out for l, _r, _b in tries)
        rows.append([player(tries[-1][0]), len(tries), won, len(tries) - won, stayed, sum(r for _l, r, _b in tries), rate(sum(r for _l, r, _b in tries), sum(b for _l, _r, b in tries), 100)])
    heads = ["Player", "Chances", "Finished", "Not finished", "Not out in a win", "Runs in the last five", "SR"]
    return [table("Most successful finishers", heads, top([r for r in rows if r[2]], lambda r: (r[2], r[4], r[5]))),
            table("Chases left unfinished", heads, top([r for r in rows if r[3]], lambda r: (r[3], -r[2], -(r[6] or 0))))]


@told("batting", "consistency", "Consistent and inconsistent batters", "Spread is the standard deviation of a player's scores divided by their mean score: lower is steadier. At least four innings and 15 runs an innings.")
def _consistency(c):
    held = defaultdict(list)
    for line in c.lines:
        if line.batted:
            held[c.who(line)].append(line)
    rows = []
    for ls in held.values():
        scores = [l.r for l in ls]
        if len(scores) >= 4 and sum(scores) / len(scores) >= 15:
            rows.append([player(ls[-1]), len(scores), round(statistics.mean(scores), 1), min(scores), max(scores), f"{100 * sum(s >= 20 for s in scores) / len(scores):.0f}%",
                         round(statistics.pstdev(scores) / statistics.mean(scores), 2)])
    heads = ["Player", "Innings", "Runs an innings", "Lowest", "Highest", "Scores of 20+", "Spread"]
    return [table("Most consistent", heads, top(rows, lambda r: (r[6], -r[2]), down=False)), table("Most up and down", heads, top(rows, lambda r: r[6]))]


@told("batting", "afterdrop", "Runs after being dropped", "The final score minus the score when first dropped. Later drops in the same innings are not added again. " + LATER)
def _after_drop(c):
    first, chances = {}, Counter()
    for b in c.balls:
        if b.drop and b.bl:
            chances[id(b.bl)] += 1
            first.setdefault(id(b.bl), b)
    found = [(b.bl, b.batr, b.bl.r - b.batr, b) for b in first.values() if b.batr is not None and b.r0 is not None]
    held = defaultdict(list)
    for item in found:
        held[c.who(item[0])].append(item)
    unknown = sum(any(b.drop is None for b in s.balls) for s in c.sides)
    note = f"{unknown} innings were recorded before dropped catches were, so they can't be counted." if unknown else ""
    return [table("Most runs after a reprieve", ["Player", "Dropped on", "Final score", "Runs after", "Bowler", "Fielder", "Match"],
                  ([player(l), on, f"{l.r}{'' if l.out else '*'}", after, player(b.wl) if b.wl else "Not recorded", player(b.dropper) if b.dropper else "Not named", game(l.side)]
                   for l, on, after, b in top(found, lambda x: x[2])), note),
            table("Most runs after reprieves, all innings", ["Player", "Innings with a drop", "Times dropped", "Runs after"],
                  top([[player(x[-1][0]), len(x), sum(chances[id(i[0])] for i in x), sum(i[2] for i in x)] for x in held.values()], lambda r: r[3]))]


@told("batting", "batheat", "Batting heat maps", "The twelve highest run scorers, by position, phase and opponent.")
def _bat_heat(c):
    return _heats(c, "bat", "r", (("position", "Runs at each position"), ("phase", "Runs in each phase"), ("opponent", "Runs against each team")))


def _heats(c, kind, field, grids):
    _g, best = c.ask(kind=kind, sort=field)
    chosen = [r["names"][0] for r in best["all"][:12]]
    out = []
    for name, title in grids:
        _g, found = c.ask(kind=kind, by=f"player,{name}", sort=field, dir="desc")
        cells, across = {}, set()
        for row in found["all"]:
            if row["names"][0] in chosen:
                cells[tuple(row["names"])] = row["value"][field]
                across.add(row["names"][1])
        order = [G.PHASE[p] for p in ("pp", "mid", "dth")] if name == "phase" else sorted(across, key=G._natural)
        if across:
            out.append(heat(title, order, chosen, [[cells.get((who, x)) for x in order] for who in chosen], "A blank square means the player has no innings there.",
                            "runs" if field == "r" else "wickets"))
    return out


# ── Bowling ──────────────────────────────────────────────────────────
asked("bowling", "wickets", "Most wickets", "Every wicket credited to a bowler on the scorecards.",
      ("Most wickets", dict(kind="bowl", sort="w")), ("Best economy", dict(kind="bowl", sort="econ")), ("Best averages", dict(kind="bowl", sort="avg")), ("Best strike rates", dict(kind="bowl", sort="sr")))
asked("bowling", "spells", "Best and most expensive spells", "One match's bowling at a time.",
      ("Best figures", dict(kind="bowl", view="innings", sort="w")), ("Most runs conceded", dict(kind="bowl", view="innings", sort="rc")),
      ("Best economy in a spell", dict(kind="bowl", view="innings", sort="econ")))
asked("bowling", "bowldots", "Dot balls and maidens", "A maiden is six legal balls by one bowler in one over with nothing conceded. " + LATER,
      ("Most dot balls", dict(kind="bowl", sort="dots")), ("Largest share of dot balls", dict(kind="bowl", sort="dotp")), ("Most maidens", dict(kind="bowl", sort="mdn")))
asked("bowling", "bowlovers", "Wickets in each over", "The over of the innings a wicket fell in. " + LATER,
      ("Best in each over", dict(kind="bowl", by="over,player", sort="w", per=3)))
asked("bowling", "bowlphases", "Bowling in each phase", LATER,
      ("Most wickets in each phase", dict(kind="bowl", by="phase,player", sort="w", per=5)), ("Best economy in each phase", dict(kind="bowl", by="phase,player", sort="econ", per=5)))
asked("bowling", "hands", "Bowling to right- and left-handers", "The batter's recorded hand. " + LATER,
      ("Most wickets against each hand", dict(kind="bowl", by="batterhand,player", sort="w", per=8)), ("Best economy against each hand", dict(kind="bowl", by="batterhand,player", sort="econ", per=8)))
asked("bowling", "bowlopp", "Wickets against each team", "Every bowler's record against each opponent.",
      ("Best against each team", dict(kind="bowl", by="opponent,player", sort="w", per=5)), ("Most wickets against one team", dict(kind="bowl", by="player,opponent", sort="w")))
asked("bowling", "bowlbatter", "Bowling to each batter", "Who gets whom out, and who pays for it. " + LATER,
      ("Most wickets against one batter", dict(kind="bowl", by="player,batter", sort="w")), ("Most runs conceded to one batter", dict(kind="bowl", by="player,batter", sort="rc")))
asked("bowling", "conceded", "Boundaries and extras conceded", "Extras are wides and no-balls charged to the bowler. " + LATER,
      ("Most sixes conceded", dict(kind="bowl", sort="c6")), ("Most fours conceded", dict(kind="bowl", sort="c4")), ("Most extras conceded", dict(kind="bowl", sort="ex")))
asked("bowling", "bowllosing", "Best bowling in defeats", "Wickets taken in matches the team lost.",
      ("Most wickets in defeats", dict(kind="bowl", result="lost", sort="w")), ("Best figures in a defeat", dict(kind="bowl", result="lost", view="innings", sort="w")))
asked("bowling", "bowlground", "Bowling at each stadium and pitch", "The ground and pitch each match was played on.",
      ("Best at each stadium", dict(kind="bowl", by="stadium,player", sort="w", per=3)), ("Best on each pitch", dict(kind="bowl", by="pitch,player", sort="w", per=5)))


@told("bowling", "firstball", "Wickets with the first ball", "The first legal ball of a match, and the first legal ball of a bowler's own spell. " + LATER)
def _first_ball(c):
    opening = [b for b in c.bowled if b.opener]
    took = [b for b in opening if b.credited and b.wl]
    spells = defaultdict(list)
    known = 0
    for b in c.bowled:
        if b.spell is None or b.wl is None:
            continue
        known += 1
        if b.spell:
            spells[c.who(b.wl)].append(b)
    rows = [[player(bs[-1].wl), sum(b.credited for b in bs), len(bs)] for bs in spells.values()]
    return [table("Wicket with the first ball of the match", ["Bowler", "Batter", "Match", "Against"],
                  ([player(b.wl), player(b.victim) if b.victim else "Not named", game(b.wl.side), rival(b.wl.side)] for b in took),
                  f"{len(opening)} matches have their first legal ball recorded."),
            table("Wicket with the first ball of a spell", ["Bowler", "Wickets", "Spells"], top([r for r in rows if r[1]], lambda r: (r[1], -r[2])),
                  "" if known else "No match here has the start of each spell recorded.")]


@told("bowling", "wicketless", "Expensive spells without a wicket", "At least two overs, no wicket.")
def _wicketless(c):
    found = [l for l in c.lines if l.bowled and l.bb >= 12 and not l.w]
    held = Counter(c.who(l) for l in found)
    last = {c.who(l): l for l in found}
    return [table("Most expensive spells without a wicket", ["Bowler", "Overs", "Runs", "Economy", "Match", "Against", "Result"],
                  ([player(l), overs(l.bb), l.rc, rate(l.rc, l.bb, 6), game(l.side), rival(l.side), RES.get(l.side.res)] for l in top(found, lambda l: (l.rc, -l.bb)))),
            table("Most wicketless spells", ["Bowler", "Spells"], ([player(last[k]), n] for k, n in held.most_common(ROWS)))]


@told("bowling", "bowlstreaks", "Wicket streaks", "Matches in a row in which a player bowled, in the order they were played. A match without bowling neither adds nor breaks.")
def _bowl_streaks(c):
    held = defaultdict(list)
    for side in c.ordered():
        for line in side.lines:
            if line.bowled:
                held[c.who(line)].append(line)
    def longest(good):
        rows = []
        for ls in held.values():
            run, best, now = [], [], False
            for line in ls:
                run = [*run, line] if good(line) else []
                if len(run) >= len(best) and run:
                    best = run
            now = bool(run) and len(run) == len(best)
            if len(best) >= 2:
                rows.append([player(best[-1]), len(best), sum(l.w for l in best), game(best[0].side), game(best[-1].side), "Yes" if now else "No"])
        return top(rows, lambda r: (r[1], r[2]))
    heads = ["Bowler", "Matches", "Wickets", "From", "To", "Still going"]
    return [table("Longest runs with a wicket in every match", heads, longest(lambda l: l.w > 0)), table("Longest runs without a wicket", heads, longest(lambda l: l.w == 0))]


@told("bowling", "finalover", "Final-over bowling", "The last over of a chase: what was needed and what was scored. Runs conceded leave out byes and leg byes. " + LATER)
def _final_over(c):
    found = []
    for side in c.sides:
        chase = side.other
        if not side.first or side.r is None:
            continue
        over = num(side.book.overs)
        balls = [b for b in chase.balls if b.over == over and b.r0 is not None]
        if balls and balls[0].wl:
            found.append((balls[0].wl, side.r + 1 - balls[0].r0, sum(b.total for b in balls), sum(b.credited for b in balls), side, sum(b.legal for b in balls), sum(b.conceded for b in balls)))
    heads = ["Bowler", "Needed", "Scored", "Wickets", "Match", "Against", "Result"]
    row = lambda x: [player(x[0]), x[1], x[2], x[3], game(x[4]), rival(x[4]), RES.get(x[4].res)]
    held = defaultdict(list)
    for x in found:
        held[c.who(x[0])].append(x)
    return [table("Fewest runs defended", heads, map(row, top([x for x in found if x[4].res == "W" and not level(x[4]) and 0 < x[1] <= 36], lambda x: x[1], down=False)), "Only targets that six sixes could have reached."),
            table("Most final overs of a chase", ["Bowler", "Final overs", "Matches won", "Runs conceded", "Economy"],
                  top([[player(xs[-1][0]), len(xs), sum(x[4].res == "W" for x in xs), sum(x[6] for x in xs), rate(sum(x[6] for x in xs), sum(x[5] for x in xs), 6)] for xs in held.values()], lambda r: (r[2], r[1], -(r[4] or 0)))),
            table("Final overs that were not enough", heads, map(row, top([x for x in found if x[4].res == "L" and x[1] > 0], lambda x: x[1])))]


@told("bowling", "lowtargets", "Defending low totals", "Bowlers in wins where the total defended was below par. Par is the usual first-innings total on that pitch, from the pitch and the tournament's earlier matches.")
def _low_targets(c):
    held, known = defaultdict(list), 0
    for side in c.sides:
        if side.first and side.par and side.r is not None:
            known += 1
            if side.res == "W" and not level(side) and side.r < side.par:
                for line in side.lines:
                    if line.bowled:
                        held[c.who(line)].append(line)
    rows = [[player(ls[-1]), len(ls), sum(l.w for l in ls), rate(sum(l.rc for l in ls), sum(l.bb for l in ls), 6), min(l.side.r for l in ls)] for ls in held.values()]
    return [table("Most wickets defending a total below par", ["Bowler", "Matches", "Wickets", "Economy", "Lowest total defended"], top(rows, lambda r: (r[2], -(r[3] or 0))),
                  f"{known} matches have a par total.")]


@told("bowling", "bowlheat", "Bowling heat maps", "The twelve leading wicket takers, by phase and opponent.")
def _bowl_heat(c):
    return _heats(c, "bowl", "w", (("phase", "Wickets in each phase"), ("over", "Wickets in each over"), ("opponent", "Wickets against each team")))


# ── Fielding ─────────────────────────────────────────────────────────
FIELD = "Catches, stumpings and run-outs are credited only where the fielder was recorded. "
asked("fielding", "catches", "Catches and dismissals", FIELD, ("Most dismissals", dict(kind="field", sort="dis")), ("Most catches", dict(kind="field", sort="ct")),
      ("Most run-outs", dict(kind="field", sort="ro")), ("Most stumpings", dict(kind="field", sort="st")))
asked("fielding", "drops", "Dropped catches", FIELD + "A catch rate needs five recorded chances.", ("Most drops", dict(kind="field", sort="drop")),
      ("Best catch rates", dict(kind="field", sort="cp")), ("Worst catch rates", dict(kind="field", sort="cp", dir="asc")))
asked("fielding", "teamfielding", "Team fielding", FIELD, ("Best catching teams", dict(kind="field", by="team", sort="cp")), ("Most drops by a team", dict(kind="field", by="team", sort="drop")),
      ("Most run-outs by a team", dict(kind="field", by="team", sort="ro")))


@told("fielding", "keepers", "Wicketkeepers", "Players whose recorded role is wicketkeeper.")
def _keepers(c):
    held = defaultdict(list)
    for line in c.lines:
        if line.keeper and line.ct is not None:
            held[c.who(line)].append(line)
    rows = [[player(ls[-1]), len(ls), sum(l.ct + l.st + l.ro for l in ls), sum(l.ct for l in ls), sum(l.st for l in ls), sum(l.ro for l in ls),
             sum(l.drops or 0 for l in ls) if any(l.drops is not None for l in ls) else None, sum(l.r for l in ls)] for ls in held.values()]
    return [table("Best wicketkeepers", ["Player", "Matches", "Dismissals", "Catches", "Stumpings", "Run-outs", "Drops", "Runs"], top(rows, lambda r: (r[2], r[7])))]


@told("fielding", "costlydrops", "Costly drops, luck and bad luck",
      "What a drop cost is the batter's final score minus their score before that ball. When one batter is dropped more than once, each drop is listed by itself and the costs are never added together.")
def _costly(c):
    from services import statstour_advanced as A, statstour_fielding as S
    out = []
    boards, coverage = S.leaderboards(c.session, c.tour, A.Query(), ((), (), ()), "")
    names = dict(costly=("Costliest drops", ["Fielder", "Team", "Runs it cost", "Batter", "Dropped on", "Final score"], ("batter", "on", "final")),
                 lucky=("Luckiest batters", ["Batter", "Team", "Times dropped"], ()), unlucky=("Unluckiest bowlers", ["Bowler", "Team", "Catches dropped"], ()))
    for key, (title, heads, extra) in names.items():
        out.append(table(title, heads, ([r["name"], r["team"], r["value"], *(r[k] for k in extra)] for r in [r for r in boards[key] if c.mine(r["team"])][:ROWS])))
    out[0]["note"] = f"Drops are recorded in {coverage['drops']} of {coverage['matches']} matches. These three lists always cover all of this tournament and no other season."
    return out


@told("fielding", "pressurefielding", "Catching under pressure", f"Chances off balls with at least {CLOSE} times as much riding on them as the first ball of a match. " + ESTIMATE)
def _pressure_fielding(c):
    held, last = defaultdict(lambda: [0, 0]), {}
    for b in c.bowled:
        if b.press is None or b.press < CLOSE:
            continue
        for line, i in ((b.catcher if (b.how or "").startswith("Caught") else None, 0), (b.dropper, 1)):
            if line:
                held[c.who(line)][i] += 1
                last[c.who(line)] = line
    rows = [[player(last[k]), *v, rate(v[0], sum(v), 100, 1)] for k, v in held.items()]
    heads = ["Fielder", "Caught", "Dropped", "Catch %"]
    return [table("Catches under pressure", heads, top([r for r in rows if r[1]], lambda r: (r[1], -r[2]))), table("Drops under pressure", heads, top([r for r in rows if r[2]], lambda r: r[2])),
            _wpa(c, "wpa_field", "Win chance added by fielding", "Run-outs only: a catch is credited to the bowler, and a drop has no certain value.")]


# ── Pressure and clutch ──────────────────────────────────────────────
def _wpa(c, field, title, note="", rows=ROWS, down=True):
    held = defaultdict(list)
    for line in c.lines:
        value = getattr(line, field)
        if value:
            held[c.who(line)].append((line, value))
    return table(title, ["Player", "Matches", "Win % added"], top([[player(x[-1][0]), len(x), round(100 * sum(v for _l, v in x), 1)] for x in held.values()], lambda r: r[2], down=down, most=rows), note)


def total_wpa(line):
    parts = [v for v in (line.wpa_bat, line.wpa_bowl, line.wpa_field) if v is not None]
    return sum(parts) if parts else None


@told("clutch", "winadded", "Win chance added", "Each ball moves the estimated chance of winning. The batter gets the change on balls faced and the bowler the opposite; a wide is the bowler's alone, and a run-out belongs to the batter out and the named fielder. " + ESTIMATE)
def _win_added(c):
    return [_wpa(c, "wpa_bat", "With the bat"), _wpa(c, "wpa_bowl", "With the ball"), _wpa(c, "wpa_field", "In the field", "Run-outs only."),
            _wpa(c, "wpa_bat", "Most win chance lost with the bat", down=False)]


@told("clutch", "decisive", "Match-winning and match-losing contributions", "One player's win chance added in one match, batting, bowling and run-outs together. " + ESTIMATE)
def _decisive(c):
    found = [(l, total_wpa(l)) for l in c.lines]
    found = [x for x in found if x[1] is not None]
    def did(l):
        return " and ".join(x for x in (f"{l.r}{'' if l.out else '*'} ({l.b})" if l.batted else "", f"{l.w}/{l.rc}" if l.bowled else "") if x)
    row = lambda x: [player(x[0]), round(100 * x[1], 1), did(x[0]), game(x[0].side), rival(x[0].side)]
    heads = ["Player", "Win % added", "Scorecard", "Match", "Against"]
    return [table("Biggest match-winning contributions", heads, map(row, top([x for x in found if x[0].side.res == "W"], lambda x: x[1]))),
            table("Best efforts in a defeat", heads, map(row, top([x for x in found if x[0].side.res == "L"], lambda x: x[1], most=8))),
            table("Costliest matches in a defeat", heads, map(row, top([x for x in found if x[0].side.res == "L"], lambda x: x[1], down=False, most=8)))]


@told("clutch", "bigballs", "The balls that mattered most", "The biggest single changes in the estimated chance of winning. " + ESTIMATE)
def _big_balls(c):
    found = top([b for b in c.balls if b.p1 is not None], lambda b: abs(b.p1 - b.p0))
    what = lambda b: f"Wicket, {(b.how or 'out').lower()}" if b.wicket else f"{b.runs} off the bat" if b.runs else f"{b.total} extra" if b.total else "Dot ball"
    return [table("Biggest swings", ["Match", "Innings", "Over", "Batter", "Bowler", "What happened", "Before", "After"],
                  ([game(b.side), "First" if b.innings == 1 else "Chase", f"{b.over}.{b.nth}" if b.over and b.nth else b.over, player(b.bl) if b.bl else None, player(b.wl) if b.wl else None, what(b), pct(b.p0), pct(b.p1)]
                   for b in found), "Before and after are the batting team's chance.")]


asked("clutch", "pressure", "Performing under pressure", f"Balls with at least {CLOSE} times as much riding on them as the first ball of a match: the pressure index is how far a six and a wicket would move the win chance apart. " + ESTIMATE,
      ("Most runs under pressure", dict(pressure="underpressure", sort="r")), ("Best win chance added with the bat", dict(pressure="underpressure", sort="wpa")),
      ("Most wickets under pressure", dict(kind="bowl", pressure="underpressure", sort="w")), ("Best economy under pressure", dict(kind="bowl", pressure="underpressure", sort="econ")))
asked("clutch", "knockouts", "Knockout specialists", "Matches after the league stage.",
      ("Knockout batting", dict(stage="knockouts", sort="r")), ("Knockout bowling", dict(kind="bowl", stage="knockouts", sort="w")), ("Win chance added in knockouts", dict(stage="knockouts", sort="wpa")))


@told("clutch", "climbs", "Steep chases and collapses", "Batting when 12 or more an over was needed, and batting after three wickets had fallen in the last five overs. " + LATER)
def _climbs(c):
    steep, after = defaultdict(lambda: [None, 0, 0, 0, set()]), defaultdict(lambda: [None, 0, 0, 0, set()])
    def put(store, b):
        row = store[c.who(b.bl)]
        row[0] = b.bl
        row[1] += b.runs
        row[2] += b.faced
        row[3] += bool(b.wicket and b.victim is b.bl)
        row[4].add((b.side.book.id, b.side.match.id))
    for side in c.sides:
        fell = deque()
        for b in side.balls:
            if b.r0 is None:
                continue
            while fell and fell[0] <= b.b0 - 30:
                fell.popleft()
            if b.bl and len(fell) >= 3:
                put(after, b)
            if b.bl and b.innings == 2 and side.other.r is not None and b.left > 0 and (side.other.r + 1 - b.r0) * 6 / b.left >= 12:
                put(steep, b)
            if b.wicket:
                fell.append(b.b0)
    heads = ["Player", "Matches", "Runs", "Balls", "SR", "Outs"]
    make = lambda store: top([[player(v[0]), len(v[4]), v[1], v[2], rate(v[1], v[2], 100), v[3]] for v in store.values() if v[2] >= 6], lambda r: r[2])
    return [table("Most runs with 12 or more an over needed", heads, make(steep), "At least six balls."), table("Most runs after a collapse", heads, make(after), "At least six balls.")]


@told("clutch", "matchimpact", "Match impact score", "Performance points (the tournament's own MVP points for batting and bowling) plus one point for every 1% of win chance added. The two parts are shown separately. " + ESTIMATE)
def _match_impact(c):
    from services.stats_hub.reports_people import points
    held = defaultdict(list)
    for line in c.lines:
        if line.batted or line.bowled:
            held[c.who(line)].append((line, points(line), 100 * (total_wpa(line) or 0)))
    everyone = [x for xs in held.values() for x in xs]
    return [table("Best single matches", ["Player", "Impact", "Performance points", "Win % added", "Match", "Against", "Result"],
                  ([player(l), round(p + w, 1), round(p, 1), round(w, 1), game(l.side), rival(l.side), RES.get(l.side.res)] for l, p, w in top(everyone, lambda x: x[1] + x[2]))),
            table("Best average impact", ["Player", "Matches", "Impact a match"],
                  top([[player(xs[-1][0]), len(xs), round(mean(p + w for _l, p, w in xs), 1)] for xs in held.values() if len(xs) >= 3], lambda r: r[2]), "At least three matches batted or bowled in.")]
