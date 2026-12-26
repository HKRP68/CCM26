"""Money, ratings, Impact Players, gender, injuries, fair play and the race."""
from bisect import bisect_left
from collections import Counter, defaultdict
import json

from services.stats_hub import facts as F, guru as G, investment
from services.stats_hub.book import norm, num, rate
from services.stats_hub.reports import ESTIMATE, ROWS, asked, game, heat, lines, mean, player, scatter, table, team, told, top

FEW = 3   # matches a player needs before their value is judged


def points(line):
    """The tournament's own MVP points for batting and bowling, no win bonus."""
    from services import tournament_mvp as M
    return ((M.bat_impact(line.r, line.b, line.s4, line.s6) if line.batted else 0) + (M.bowl_impact(line.w, line.rc, line.bb) if line.bowled else 0))


# ── Auction and draft ────────────────────────────────────────────────
PRICE = ("Original contract prices from the linked auction or draft, never base prices or later values. A traded player's price was agreed with another team, so it is left out of value rankings. "
         "Performance is the tournament's MVP points for batting and bowling, for the team that signed the player.")


def _ratios(price, ls):
    """What a run, wicket or award cost, from the matches the page's filters leave."""
    out = {}
    if price is None or len(ls) < investment.MIN_MATCHES:
        return out
    runs, wickets, awards = sum(l.r for l in ls), sum(l.w for l in ls), sum(bool(l.potm) for l in ls)
    if runs and sum(l.b for l in ls) >= investment.MIN_BAT_BALLS:
        out["run"] = price / runs
    if wickets and sum(l.bb for l in ls) >= investment.MIN_BOWL_BALLS:
        out["wicket"] = price / wickets
    if awards and all(l.potm is not None for l in ls):
        out["potm"] = price / awards
    return out


def money(c):
    """Contract rows with what each player then did, or ``None`` without a link."""
    kept = getattr(c, "_money", None)
    if kept is not None:
        return kept
    if c.team is not None:  # value is a place among the whole season's signings
        rows, currency, purses = money(c.whole)
        c._money = (rows and [r for r in rows if c.mine(r["squad"])], currency, [p for p in purses if c.mine(p["name"])])
        return c._money
    held = defaultdict(list)
    for l in c.lines:
        if l.pid:
            held[l.side.book.id, norm(l.side.team["name"]), l.pid].append(l)
    rows, found, currency, purses = [], False, None, []
    for tour in c.tours:
        data = investment.held(c.session, tour)
        if data is None:
            continue
        found, currency = True, data["currency"]
        purses += [dict(p, season=data["season"]) for p in data["purses"]]
        for r in data["rows"]:
            ls = held.get((tour.id, r["squad"], r["pid"]), []) if r["alone"] else []
            price = None if r["moved"] or r["mismatch"] else r["price"]
            # Every pick is one kind of signing; its number is shown with the draft.
            kind = "Trade" if r["moved"] else "Draft pick" if r["overall"] else r["acquisition"]
            r = dict(r, ratios=_ratios(price, ls))
            rows.append(dict(r, kind=kind, lines=ls, matches=len(ls), points=sum(points(l) for l in ls), runs=sum(l.r for l in ls), wickets=sum(l.w for l in ls),
                             potm=sum(bool(l.potm) for l in ls), fair=price, tour=tour.id, cell=player(ls[-1]) if ls else r["name"]))
    ranked = [r for r in rows if r["fair"] is not None and r["matches"] >= FEW]
    if len(ranked) >= 4:  # where a player stands among the others, by price and by performance
        prices, each = sorted(r["fair"] for r in ranked), sorted(r["points"] / r["matches"] for r in ranked)
        place = lambda pool, v: 100 * bisect_left(pool, v) / (len(pool) - 1)
        for r in ranked:
            r["pricep"], r["perfp"] = min(100, place(prices, r["fair"])), min(100, place(each, r["points"] / r["matches"]))
            r["gap"] = r["perfp"] - r["pricep"]
    c._money = (rows if found else None, currency, purses)
    return c._money


NOLINK = "No finished auction or draft is linked to this tournament, so nothing is shown. An administrator links it on the league season's page."
HEAD = ["Player", "Team", "How", "Rating"]


def _missing(title):
    return [table(title, HEAD, [], NOLINK)]


def _deal(r, *more):
    return [r["cell"], r["team"], r["kind"], r["rating"], *more]


@told("money", "prices", "Prices", PRICE)
def _prices(c):
    rows, currency, _p = money(c)
    if rows is None:
        return _missing("Most expensive")
    known = [r for r in rows if r["fair"] is not None]
    heads = [*HEAD, f"Price ({currency})", "Matches", "Runs", "Wickets"]
    row = lambda r: _deal(r, r["fair"], r["matches"], r["runs"], r["wickets"])
    paid = [r for r in known if r["fair"] > 0]
    return [table("Most expensive", heads, map(row, top(known, lambda r: r["fair"]))), table("Cheapest", heads, map(row, top(paid, lambda r: (r["fair"], -r["points"]), down=False))),
            table("Most expensive without an appearance", heads, map(row, top([r for r in paid if not r["matches"] and r["alone"] and r["pid"]], lambda r: r["fair"]))),
            table("Lowest cost for each run", [*HEAD, f"Price ({currency})", "Runs", "Cost a run"], (_deal(r, r["fair"], r["runs"], round(r["ratios"]["run"], 2)) for r in top([r for r in paid if "run" in r["ratios"]], lambda r: r["ratios"]["run"], down=False))),
            table("Lowest cost for each wicket", [*HEAD, f"Price ({currency})", "Wickets", "Cost a wicket"], (_deal(r, r["fair"], r["wickets"], round(r["ratios"]["wicket"], 2)) for r in top([r for r in paid if "wicket" in r["ratios"]], lambda r: r["ratios"]["wicket"], down=False))),
            table("Lowest cost for each Player of the Match award", [*HEAD, f"Price ({currency})", "Awards", "Cost an award"], (_deal(r, r["fair"], r["potm"], round(r["ratios"]["potm"], 2)) for r in top([r for r in paid if "potm" in r["ratios"]], lambda r: r["ratios"]["potm"], down=False)))]


@told("money", "value", "Steals and poor returns", PRICE + " Each player is placed from 0 to 100 among the season's signings, once by price and once by points a match. Value is the second minus the first. At least three matches.")
def _value(c):
    rows, currency, _p = money(c)
    if rows is None:
        return _missing("Best steals")
    judged = [r for r in rows if "gap" in r]
    heads = [*HEAD, f"Price ({currency})", "Matches", "Points a match", "Value"]
    row = lambda r: _deal(r, r["fair"], r["matches"], round(r["points"] / r["matches"], 1), f"{r['gap']:+.0f}")
    cheap, dear = [r for r in judged if r["pricep"] <= 33], [r for r in judged if r["pricep"] >= 67]
    each = lambda r: r["points"] / r["matches"]
    return [table("Best steals", heads, map(row, top([r for r in judged if r["gap"] > 0], lambda r: r["gap"]))), table("Poorest returns", heads, map(row, top([r for r in judged if r["gap"] < 0], lambda r: r["gap"], down=False))),
            table("Best from the cheapest third", heads, map(row, top(cheap, each))), table("Best from the dearest third", heads, map(row, top(dear, each))), table("Flops from the dearest third", heads, map(row, top(dear, each, down=False))),
            scatter("Price against performance", f"Price ({currency})", "Points a match", [dict(name=r["name"], x=r["fair"], y=round(each(r), 1), p=r["lines"][-1].key, t=r["tour"], note=r["team"]) for r in judged])]


@told("money", "sources", "Auction, draft, retention and trades", PRICE)
def _sources(c):
    rows, currency, _p = money(c)
    if rows is None:
        return _missing("How players joined")
    groups = defaultdict(list)
    for r in rows:
        groups[r["kind"]].append(r)
    heads = [*HEAD, f"Price ({currency})", "Matches", "Points", "Points a match"]
    row = lambda r: _deal(r, r["fair"], r["matches"], round(r["points"]), round(r["points"] / r["matches"], 1))
    kept = [r for r in rows if r["channel"] == "retained" and not r["moved"] and r["matches"]]
    traded = [r for r in rows if r["moved"] and r["matches"]]
    each = lambda r: (r["matches"] >= FEW, r["points"] / r["matches"])
    out = [table("How players joined", ["How", "Players", f"Spent ({currency})", "Points", "Points a match"],
                 top([[k, len(v), sum(r["fair"] or 0 for r in v), round(sum(r["points"] for r in v)), round(sum(r["points"] for r in v) / max(1, sum(r["matches"] for r in v)), 1)] for k, v in groups.items()], lambda r: r[1])),
           table("Best retained players", heads, map(row, top(kept, each))), table("Poorest retained players", heads, map(row, top([r for r in kept if r["matches"] >= FEW], lambda r: r["points"] / r["matches"], down=False))),
           table("Best players gained by trade", heads, map(row, top(traded, each)), "Figures are for the team the player moved to. Cash in a trade is never treated as one player's price.")]
    return out


@told("money", "draft", "Draft picks", PRICE + " Expected order is the pick number; a positive figure means the player ranked higher by points than they were picked.")
def _draft(c):
    rows, currency, _p = money(c)
    picks = [r for r in rows or () if r["overall"]]
    if not picks:
        return [table("Best pick in each round", HEAD, [], NOLINK if rows is None else "This season had no draft picks.")]
    rounds = defaultdict(list)
    for r in picks:
        if r["round"]:
            rounds[r["round"]].append(r)
    heads = ["Round", "Pick", "Player", "Team", "Rating", "Matches", "Points"]
    row = lambda r: [r["round"], r["overall"], r["cell"], r["team"], r["rating"], r["matches"], round(r["points"])]
    played = sorted((r for r in picks if r["matches"]), key=lambda r: -r["points"])
    # A place in the draft is among every team's picks, also when one team is chosen.
    order = sorted((r for r in money(c.whole)[0] or () if r["overall"] and r["matches"]), key=lambda r: -r["points"])
    place = {r["overall"]: i for i, r in enumerate(order, 1)}
    moved = [(r, r["overall"] - place[r["overall"]]) for r in played] if len(c.tours) == 1 else []
    return [table("Best pick in each round", heads, (row(max(v, key=lambda r: r["points"])) for _k, v in sorted(rounds.items())), "" if rounds else "The round of each pick was not recorded."),
            table("Best for their place in the draft", [*heads, "Places gained"], ([*row(r), f"{n:+d}"] for r, n in top([x for x in moved if x[1] > 0], lambda x: x[1]))),
            table("Early picks who returned least", [*heads, "Places lost"], ([*row(r), f"{n:+d}"] for r, n in top([x for x in moved if x[1] < 0], lambda x: x[1], down=False))),
            table("What each round returned", ["Round", "Picks", "Points a pick"], ([k, len(v), round(sum(r["points"] for r in v) / len(v), 1)] for k, v in sorted(rounds.items())))]


@told("money", "franchises", "Team recruitment and budgets", PRICE)
def _franchises(c):
    rows, currency, purses = money(c)
    if rows is None:
        return _missing("Recruitment")
    held = defaultdict(list)
    for r in rows:
        held[r["team"]].append(r)
    out, split = [], []
    kinds = list(dict.fromkeys(r["kind"] for r in rows))
    for name, rs in held.items():
        spent, got = sum(r["fair"] or 0 for r in rs), sum(r["points"] for r in rs)
        judged = [r["gap"] for r in rs if "gap" in r]
        out.append([name, len(rs), sum(bool(r["matches"]) for r in rs), spent, round(got), rate(got, spent, 100, 1), f"{mean(judged):+.0f}" if judged else None, mean(judged) if judged else -999])
        split.append([name, *(sum((r["fair"] or 0) for r in rs if (r["kind"]) == k) for k in kinds)])
    heads = ["Team", "Players", "Used", f"Spent ({currency})", "Points", "Points for each 100 lakh", "Average value"]
    judged = [r for r in out if r[7] != -999]
    return [table("Best recruitment", heads, (r[:-1] for r in top(judged, lambda r: r[7])), "Ranked by the average value of the players who had enough matches."),
            table("Poorest recruitment", heads, (r[:-1] for r in top(judged, lambda r: r[7], down=False, most=5))),
            table("Where the money went", ["Team", *kinds], split, f"In {currency}. Trades have no price of their own."),
            table("Use of the budget", ["Team", f"Budget ({currency})", "Left", "Used %"], ([p["name"], p["total"], p["left"], rate(num(p["total"]) - num(p["left"]), num(p["total"]), 100, 1)] for p in purses if p["total"] is not None and p["left"] is not None))]


@told("money", "moneyrole", "Value by role and rating", PRICE)
def _money_role(c):
    rows, currency, _p = money(c)
    if rows is None:
        return _missing("By role")
    def by(title, label, key):
        held = defaultdict(list)
        for r in rows:
            if key(r) is not None:
                held[key(r)].append(r)
        out = [[k, len(v), round(mean(r["fair"] for r in v), 1) if any(r["fair"] is not None for r in v) else None, round(sum(r["points"] for r in v) / max(1, sum(r["matches"] for r in v)), 1), round(mean([r["gap"] for r in v if "gap" in r]), 1) if any("gap" in r for r in v) else None] for k, v in held.items()]
        return table(title, [label, "Players", f"Average price ({currency})", "Points a match", "Average value"], sorted(out, key=lambda r: str(r[0]), reverse=label != "Role"))
    return [by("By role", "Role", lambda r: r["role"]), by("By rating at the signing", "Rating", lambda r: G.bracket(r["rating"])), by("By source", "How", lambda r: r["kind"])]


# ── Ratings ──────────────────────────────────────────────────────────
RATED = "Ratings are the ones on the scorecard, as they were on the day of the match. Performance is the tournament's MVP points for batting and bowling. "


def by_player(c, need=1):
    held = defaultdict(list)
    for l in c.lines:
        if l.batted or l.bowled:
            held[c.who(l)].append(l)
    return {k: v for k, v in held.items() if len(v) >= need}


@told("rating", "expected", "Performance against rating", RATED + "Expected points come from the straight line that best fits rating against points a match for everyone with at least three matches.")
def _expected(c):
    rows = []
    for ls in by_player(c.whole, FEW).values():  # everyone sets the line, also for one team
        rated = [l for l in ls if l.rating is not None]
        if len(rated) >= FEW:
            rows.append((rated[-1], len(rated), mean(l.rating for l in rated), mean(points(l) for l in rated)))
    if len(rows) < 8:
        return [table("Playing above their rating", ["Player", "Rating", "Matches", "Points a match"], [], "Needs eight players with three matches and a recorded rating each.")]
    mx, my = mean(r[2] for r in rows), mean(r[3] for r in rows)
    spread = sum((r[2] - mx) ** 2 for r in rows)
    slope = sum((r[2] - mx) * (r[3] - my) for r in rows) / spread if spread else 0
    rows = [(*r, my + slope * (r[2] - mx)) for r in rows if c.mine(r[0].side.team["name"])]
    heads = ["Player", "Rating", "Matches", "Points a match", "Expected", "Difference"]
    row = lambda r: [player(r[0]), round(r[2]), r[1], round(r[3], 1), round(r[4], 1), f"{r[3] - r[4]:+.1f}"]
    diff = lambda r: r[3] - r[4]
    low, high = [r for r in rows if r[2] <= 85], [r for r in rows if r[2] >= 90]
    return [table("Playing above their rating", heads, map(row, top([r for r in rows if diff(r) > 0], diff))), table("Playing below their rating", heads, map(row, top([r for r in rows if diff(r) < 0], diff, down=False))),
            table("Best rated 85 or lower", heads, map(row, top(low, lambda r: r[3]))), table("Best rated 80 or lower", heads, map(row, top([r for r in rows if r[2] <= 80], lambda r: r[3]))),
            table("Rated 90 or higher and returning least", heads, map(row, top(high, lambda r: r[3], down=False))),
            scatter("Rating against performance", "Rating", "Points a match", [dict(name=r[0].name, x=round(r[2], 1), y=round(r[3], 1), p=r[0].key, t=r[0].side.book.id, note=r[0].side.team["name"]) for r in rows])]


asked("rating", "brackets", "Best in each rating bracket", RATED,
      ("Most runs in each bracket", dict(by="rating,player", sort="r", per=5)), ("Most wickets in each bracket", dict(kind="bowl", by="rating,player", sort="w", per=5)))
asked("rating", "uphill", "Against higher-rated opponents", RATED + "Only balls where the other player's card was rated higher.",
      ("Most runs off higher-rated bowlers", dict(uphill="ratedhigherthantheplayer", sort="r")), ("Most wickets of higher-rated batters", dict(kind="bowl", uphill="ratedhigherthantheplayer", sort="w")))


@told("rating", "progress", "Rating from season to season", RATED + "Choose all seasons above to compare them.")
def _progress(c):
    order = [t.name for t in reversed(c.tours)]
    held = defaultdict(lambda: defaultdict(list))
    for l in c.lines:
        if l.rating is not None:
            held[c.who(l)][l.side.book.name].append(l)
    rows = []
    for seasons in held.values():
        seen = [(n, mean(l.rating for l in seasons[n]), mean(points(l) for l in seasons[n])) for n in order if n in seasons]
        if len(seen) > 1:
            line = seasons[seen[-1][0]][-1]
            rows.append([player(line), len(seen), round(seen[0][1]), round(seen[-1][1]), f"{seen[-1][1] - seen[0][1]:+.0f}", round(seen[0][2], 1), round(seen[-1][2], 1), seen[-1][1] - seen[0][1]])
    heads = ["Player", "Seasons", "First rating", "Latest rating", "Change", "First points a match", "Latest points a match"]
    note = "" if rows else "Needs players with recorded ratings in two seasons."
    return [table("Biggest rises", heads, (r[:-1] for r in top([r for r in rows if r[7] > 0], lambda r: r[7])), note), table("Biggest falls", heads, (r[:-1] for r in top([r for r in rows if r[7] < 0], lambda r: r[7], down=False)))]


# ── Impact Players ───────────────────────────────────────────────────
SUBS = "Only players recorded as coming in as the Impact Player. Ordinary members of the playing XI are not counted. "
asked("impact", "impactbat", "Impact Players: batting and bowling", SUBS,
      ("Most runs", dict(impact="impactplayer", sort="r")), ("Best strike rates", dict(impact="impactplayer", sort="sr")), ("Most wickets", dict(kind="bowl", impact="impactplayer", sort="w")), ("Best economy", dict(kind="bowl", impact="impactplayer", sort="econ")))


@told("impact", "impactuse", "Impact Players: use and results", SUBS + ESTIMATE)
def _impact(c):
    from services.stats_hub.reports_play import total_wpa
    known = [s for s in c.sides if s.impact_known or s.impact]
    used = [l for s in known for l in s.impact]
    def board(title, label, key, cell, note=""):
        held = defaultdict(list)
        for l in used:
            if key(l) is not None:
                held[key(l)].append(l)
        rows = []
        for ls in held.values():
            wpa = [total_wpa(l) for l in ls if total_wpa(l) is not None]
            rows.append([cell(ls[-1]), len(ls), sum(l.side.res == "W" for l in ls), rate(sum(l.side.res == "W" for l in ls), len(ls), 100, 1), sum(l.r for l in ls if l.batted), sum(l.w for l in ls if l.bowled),
                         sum(bool(l.potm) for l in ls), round(mean(points(l) for l in ls), 1), round(100 * sum(wpa), 1) if wpa else None])
        return table(title, [label, "Times used", "Won", "Win %", "Runs", "Wickets", "POTM", "Points each time", "Win % added"], top(rows, lambda r: (r[1], r[7])), note)
    best = top([l for l in used if l.side.res == "W"], points, most=10)
    n = len({(s.book.id, s.match.id) for s in known})
    return [board("Most used", "Player", c.who, player, f"{n} of {c.finished} finished matches recorded Impact Players."), board("By team", "Team", lambda l: l.side.team["name"], lambda l: team(l.side)),
            board("By manager", "Manager", lambda l: l.side.manager_key, lambda l: l.side.manager),
            table("Best Impact Player performances in a win", ["Player", "Batting", "Bowling", "Points", "Match", "Against"],
                  ([player(l), f"{l.r}{'' if l.out else '*'} ({l.b})" if l.batted else None, f"{l.w}/{l.rc}" if l.bowled else None, round(points(l), 1), game(l.side), l.side.opp["name"]] for l in best))]


# ── Men and women ────────────────────────────────────────────────────
SEX = "Uses the gender recorded on the player's card and never guesses from a name. Players without one are left out."
asked("gender", "gender", "Men and women compared", SEX,
      ("Batting", dict(by="gender", sort="r")), ("Bowling", dict(kind="bowl", by="gender", sort="w")), ("Fielding", dict(kind="field", by="gender", sort="dis")))
asked("gender", "gendersplits", "By role, rating and phase", SEX,
      ("Batting by role", dict(by="role,gender", sort="r", per=2)), ("Bowling by role", dict(kind="bowl", by="role,gender", sort="w", per=2)),
      ("Batting by rating", dict(by="rating,gender", sort="r", per=2)), ("Batting by phase", dict(by="phase,gender", sort="r", per=2)), ("Bowling by phase", dict(kind="bowl", by="phase,gender", sort="w", per=2)))
asked("gender", "genderbest", "Best women and men", SEX,
      ("Most runs", dict(by="gender,player", sort="r", per=10)), ("Most wickets", dict(kind="bowl", by="gender,player", sort="w", per=10)))


@told("gender", "genderrates", "For each appearance", SEX + " Totals depend on how many of each were picked, so these are for each appearance.")
def _gender_rates(c):
    held = defaultdict(list)
    for l in c.lines:
        if l.gender:
            held[l.gender].append(l)
    unknown = sum(not l.gender for l in c.lines)
    rows = [[k, len({c.who(l) for l in v}), len(v), rate(sum(l.r for l in v), len(v)), rate(sum(l.w for l in v), len(v)), rate(sum(l.ct or 0 for l in v), sum(l.ct is not None for l in v)), sum(bool(l.potm) for l in v), rate(sum(bool(l.potm) for l in v), len(v), 100, 1), round(mean(points(l) for l in v), 1)] for k, v in sorted(held.items())]
    return [table("For each appearance", ["Gender", "Players", "Appearances", "Runs", "Wickets", "Catches", "POTM awards", "POTM in 100 appearances", "Points"], rows, f"{unknown} of {len(c.lines)} appearances have no recorded gender." if unknown else "")]


# ── Injuries and workload ────────────────────────────────────────────

@told("injuries", "injuries", "Injuries", "Injuries the tournament recorded after a match, and how long each player was ruled out.")
def _injuries(c):
    from models import TournamentInjury
    known = c.session.query(TournamentInjury).filter(TournamentInjury.tournament_id.in_([t.id for t in c.tours])).order_by(TournamentInjury.id).all()
    if c.team is not None:
        known = [i for i in known if i.tournament_team_id in c.squads]
    teams = {(d.book.id, i): t["name"] for d in c.data for i, t in d.book.teams.items()}
    games = {(s.book.id, s.match.id): s for s in c.sides}
    apps = Counter((l.side.book.id, l.side.team["id"], norm(l.name)) for l in c.lines)
    people, clubs, kinds = defaultdict(list), defaultdict(list), defaultdict(list)
    for i in known:
        # The same name in another team is another entry: injuries follow the squad place.
        people[i.tournament_id, i.tournament_team_id, i.roster_id].append(i)
        clubs[i.tournament_id, i.tournament_team_id].append(i)
        kinds[i.injury_type].append(i)
    missed = lambda i: max(0, num(i.matches_out) - num(i.matches_remaining))
    where = lambda i: teams.get((i.tournament_id, i.tournament_team_id), "Team")
    at = lambda i: game(games[i.tournament_id, i.tournament_match_id]) if (i.tournament_id, i.tournament_match_id) in games else None
    out = [i for i in known if num(i.matches_remaining) > 0]
    name = lambda i: i.player_name or "Player"
    return [table("Unavailable now", ["Player", "Team", "Injury", "Severity", "Matches left"], ([name(i), where(i), i.injury_type, i.severity, i.matches_remaining] for i in top(out, lambda i: i.matches_remaining, most=40)), "Everyone else in the squads is free of injury."),
            table("Most injured players", ["Player", "Team", "Injuries", "Matches missed", "Appearances", "Injuries in 10 appearances"],
                  top([[name(v[-1]), where(v[-1]), len(v), sum(map(missed, v)), apps.get((k[0], k[1], norm(name(v[-1])))), rate(len(v), apps.get((k[0], k[1], norm(name(v[-1]))), 0), 10, 1)] for k, v in people.items()], lambda r: (r[2], r[3]))),
            table("Teams with most injuries", ["Team", "Injuries", "Players", "Matches missed"], top([[where(v[0]), len(v), len({i.roster_id for i in v}), sum(map(missed, v))] for v in clubs.values()], lambda r: (r[1], r[3]))),
            table("Longest absences", ["Player", "Team", "Injury", "Ruled out for", "Hurt in"], ([name(i), where(i), i.injury_type, i.matches_out, at(i)] for i in top(known, lambda i: num(i.matches_out), most=10))),
            table("Kinds of injury", ["Injury", "Times", "Average matches out"], top([[k, len(v), round(mean(num(i.matches_out) for i in v), 1)] for k, v in kinds.items()], lambda r: r[1])),
            table("Every injury", ["Player", "Team", "Injury", "Severity", "How", "Hurt in", "Matches missed", "Back"],
                  ([name(i), where(i), i.injury_type, i.severity, i.how, at(i), missed(i), i.recovered_at.strftime("%d %b %Y") if i.recovered_at else "Not yet" if num(i.matches_remaining) else "Yes"] for i in reversed(known[-60:])))]


@told("injuries", "workload", "Workload", "Matches played in a row and balls bowled. The game does not save a fatigue figure, so nobody is called tired here: these are counts only.")
def _workload(c):
    order = defaultdict(list)
    for s in c.ordered():
        order[s.book.id, s.team["id"]].append(s)
    rows = []
    for sides in order.values():
        run, best, last, total, bowled, faced = Counter(), Counter(), {}, Counter(), Counter(), Counter()
        for s in sides:
            here = {l.key for l in s.lines}
            for l in s.lines:
                run[l.key] += 1
                best[l.key] = max(best[l.key], run[l.key])
                last[l.key] = l
                total[l.key] += 1
                bowled[l.key] += l.bb if l.bowled else 0
                faced[l.key] += l.b if l.batted else 0
            for k in list(run):
                if k not in here:
                    run[k] = 0
        rows += [[player(last[k]), sides[0].team["name"], total[k], len(sides), best[k], run[k], bowled[k], rate(bowled[k], total[k], 1, 1), faced[k]] for k in total]
    heads = ["Player", "Team", "Matches", "Team's matches", "Longest run", "In a row now", "Balls bowled", "Balls bowled a match", "Balls faced"]
    return [table("Most balls bowled", heads, top(rows, lambda r: r[6])), table("Longest runs of matches", heads, top(rows, lambda r: (r[4], r[6]))), table("Most balls faced", heads, top(rows, lambda r: r[8]))]


@told("injuries", "aroundinjury", "Before and after an injury", "MVP points a match in the matches before a player's first recorded injury and after their return. At least two matches each side.")
def _around(c):
    from models import TournamentInjury
    first = {}
    for i in c.session.query(TournamentInjury).filter(TournamentInjury.tournament_id.in_([t.id for t in c.tours])).order_by(TournamentInjury.id):
        first.setdefault((i.tournament_id, i.tournament_team_id, norm(i.player_name)), i)
    games = {(s.book.id, s.match.id): (s.match.date or "", s.match.id) for s in c.sides}
    held = defaultdict(lambda: ([], []))
    for l in c.lines:
        k = (l.side.book.id, l.side.team["id"], norm(l.name))
        i = first.get(k)
        at = games.get((i.tournament_id, i.tournament_match_id)) if i else None
        if at and (l.batted or l.bowled):
            held[k][games[l.side.book.id, l.side.match.id] > at].append(l)
    rows = [[player(a[-1]), a[-1].side.team["name"], len(b), round(mean(map(points, b)), 1), len(a), round(mean(map(points, a)), 1), round(mean(map(points, a)) - mean(map(points, b)), 1)] for b, a in held.values() if len(b) >= 2 and len(a) >= 2]
    return [table("Points a match", ["Player", "Team", "Matches before", "Before", "Matches after", "After", "Change"], top(rows, lambda r: r[6], most=40), "The match of the injury counts as before.")]


# ── Fair play ────────────────────────────────────────────────────────
#: What an administrator can give or take for each thing that is recorded.
RUBRIC = dict(start=(100, "Points each team starts with"), completed=(2, "Added for a match day completed on time"), missed=(-15, "For each missed day a tournament admin confirmed"),
              excused=(0, "For each day an admin excused"), exchange=(0, "For each heated exchange between two players in the simulated match"))


def rubric(session, tour):
    """The scoring this tournament's admin set, and whether the award is approved."""
    from models import TournamentIntelligenceSettings
    row = session.get(TournamentIntelligenceSettings, tour.id)
    try:
        given = (json.loads(row.options_json or "{}") if row and row.tournament_created_at == tour.created_at else {}).get("fair_play") or {}
    except (ValueError, TypeError, AttributeError):
        given = {}
    if not isinstance(given, dict):
        given = {}
    weights = {k: int(given[k]) if isinstance(given.get(k), int) else value for k, (value, _label) in RUBRIC.items()}
    return dict(weights=weights, approved=given.get("approved") is True, saved=bool(given), days=max(1, given["days"]) if isinstance(given.get("days"), int) else 1)


def exchanges(c):
    """Heated exchanges the match engine recorded, by team, player and match.

    With a team chosen, its matches are listed whole but only it is counted.
    """
    teams, people, rows, covered, seen = Counter(), Counter(), [], 0, set()
    for s in c.sides:
        if (s.book.id, s.match.id) in seen or s.match.simulated:
            continue
        seen.add((s.book.id, s.match.id))
        context = next((l["match_evidence"] for l in s.match.lines if isinstance(l.get("match_evidence"), dict)), {})
        covered += bool(context.get("sledging_covered"))
        for e in context.get("sledges") or ():
            if not isinstance(e, dict) or not e.get("escalated"):
                continue
            pair = ((e.get("batter"), e.get("batting_team")), (e.get("bowler"), e.get("bowling_team")))
            for who, side in pair:
                if who and side and (c.team is None or norm(side) == norm(c.squad)):
                    teams[side] += 1
                    people[who, side] += 1
            rows.append([game(s), *(f"{who} ({side})" for who, side in pair)])
    return teams, people, rows, covered


def fairplay(c):
    """``[[team, score, ...]]`` under the tournament's own scoring.

    Once any team has recorded match days, only teams with enough of them are judged.
    """
    from services.stats_hub import evidence
    rules, (teams, _people, _rows, covered) = rubric(c.session, c.tour), exchanges(c)
    w, days = rules["weights"], dict(evidence.fairplay_rows(c.session, c.tour))
    out = []
    for t in c.data[0].book.teams.values():
        d = days.get(t["name"], Counter())
        value = w["start"] + w["completed"] * d["completed"] + w["missed"] * d["confirmed"] + w["excused"] * d["excused"] + w["exchange"] * teams[t["name"]]
        out.append([dict(v=t["name"], team=t["id"], t=c.tour.id), value, d["recorded"], d["completed"], d["confirmed"], d["excused"], d["other"], teams[t["name"]] if covered else None])
    if any(r[2] for r in out):
        out = [r for r in out if r[2] >= rules["days"]]
    return rules, [r for r in out if c.mine(r[0]["v"])], bool(days) or bool(covered)


@told("fairplay", "fairplay", "Fair Play Award", "Scores what was recorded with the points the tournament's administrator set. It becomes an award only when the administrator approves it.")
def _fair(c):
    c = c if len(c.tours) == 1 else type(c)(c.session, c.tour, "this", c.stage, c.team)
    rules, rows, known = fairplay(c)
    if not known:
        return [table("Fair play table", ["Team", "Points"], [], "Neither match days nor player exchanges were recorded for this tournament, so there is nothing to score.")]
    status = "Approved by the tournament's administrator." if rules["approved"] else "Provisional: the tournament's administrator has not approved this award." + ("" if rules["saved"] else " These are the suggested points, not a policy anyone has set.")
    return [table("Fair play table", ["Team", "Points", "Days recorded", "Completed", "Missed (confirmed)", "Excused", "Undecided", "Exchanges"], top(rows, lambda r: (r[1], -r[4]), most=60), status),
            table("How points are given", ["For", "Points"], [[label, rules["weights"][k]] for k, (_v, label) in RUBRIC.items()])]


@told("fairplay", "attendance", "Match days and punctuality", "Daily match obligations the tournament tracked. A day counts as missed only after an administrator confirmed it; undecided days are not held against anyone.")
def _attendance(c):
    from services.stats_hub import evidence
    held = defaultdict(Counter)
    for t in c.tours:
        for name, counts in evidence.fairplay_rows(c.session, t):
            if c.mine(name):
                held[name].update(counts)
    rows = [[k, v["recorded"], v["completed"], rate(v["completed"], v["recorded"], 100, 1), v["confirmed"], v["excused"], v["other"]] for k, v in held.items()]
    heads = ["Team", "Days recorded", "Completed", "Completed %", "Missed (confirmed)", "Excused", "Undecided"]
    return [table("Most punctual", heads, top(rows, lambda r: (r[3] or 0, r[1])), "" if rows else "No match days were tracked here."), table("Most confirmed missed days", heads, top([r for r in rows if r[4]], lambda r: r[4]))]


@told("fairplay", "exchanges", "Player exchanges", "Heated exchanges the match engine wrote into a simulated match. They are part of the game's story and say nothing about real people.")
def _exchanges(c):
    teams, people, rows, covered = exchanges(c)
    note = f"{covered} matches recorded these." if covered else "No match here recorded these."
    return [table("By player", ["Player", "Team", "Exchanges"], ([*k, n] for k, n in people.most_common(ROWS)), note), table("By team", ["Team", "Exchanges"], teams.most_common(ROWS)), table("Every exchange", ["Match", "Batter", "Bowler"], rows[-60:])]


# ── The race to qualify ──────────────────────────────────────────────
FORECAST = "Uses the forecasts saved after each result, as they stood that day. They are estimates; only the published next stage shows who qualified. Nothing is worked out backwards from the final result."


def forecasts(c, model="neutral"):
    """``{stage: dict(label, order, chance {team: [..]}, names, qualified)}``"""
    from models import TournamentQualificationSnapshot as Snapshot
    from services import qualification_history as Q
    out, waiting = {}, 0
    for row in c.session.query(Snapshot.stage_id, Snapshot.fixture_no, Snapshot.fixture_id, Snapshot.forecast_json).filter_by(tournament_id=c.tour.id).order_by(Snapshot.id):
        try:
            data = json.loads(row.forecast_json or "{}")
            forecast = data["models"][model]
        except (ValueError, KeyError, TypeError):
            waiting += 1
            continue
        s = out.setdefault((row.stage_id, forecast["primary"]), dict(stage=data["stage"], label=forecast["primary"], after=[], chance=defaultdict(list), names={}))
        s["after"].append(row.fixture_no or row.fixture_id)
        for t in forecast["teams"]:
            value = next((e["chance"] for e in t["cutoffs"] if e["label"] == forecast["primary"]), None)
            s["names"][t["id"]] = data["teams"].get(str(t["id"]), "Team")
            s["chance"][t["id"]] += [None] * (len(s["after"]) - 1 - len(s["chance"][t["id"]])) + [value]
    for (stage_id, label), s in out.items():
        s["qualified"] = Q.published_qualifiers(c.session, c.tour, stage_id, label)
    return list(out.values()), waiting


@told("race", "odds", "Qualification chances", FORECAST)
def _odds(c):
    stages, waiting = forecasts(c)
    if not stages:
        return [table("Chances after each match", ["Team"], [], f"{waiting} saved forecasts are waiting to be worked out." if waiting else "No forecast was saved for this tournament. Earlier chances are never made up afterwards.")]
    out = []
    for s in stages:
        x, series = [f"M{n}" for n in s["after"]], []
        for tid, values in s["chance"].items():
            if c.team in (None, tid):
                series.append(dict(name=s["names"][tid], values=values))
        out.append(lines(f"{s['stage']}: chance of reaching {s['label']}", x, series, unit="%"))
        rows = []
        for tid, values in s["chance"].items():
            seen = [(v, i) for i, v in enumerate(values) if v is not None]
            if not seen or c.team not in (None, tid):
                continue
            low, high = min(seen), max(seen)
            climb = max((b[0] - a[0] for i, a in enumerate(seen) for b in seen[i:]), default=0)
            fall = max((a[0] - b[0] for i, a in enumerate(seen) for b in seen[i:]), default=0)
            rows.append(dict(team=s["names"][tid], low=low, high=high, climb=climb, fall=fall, through=tid in s["qualified"]))
        at = lambda e: f"{e[0]:g}% (after {x[e[1]]})"
        if s["qualified"]:
            out += [table("Lowest chance that still qualified", ["Team", "Lowest chance", "Biggest rise"], ([r["team"], at(r["low"]), f"{r['climb']:+g}"] for r in top([r for r in rows if r["through"]], lambda r: r["low"][0], down=False))),
                    table("Highest chance that did not", ["Team", "Highest chance", "Biggest fall"], ([r["team"], at(r["high"]), f"{-r['fall']:+g}"] for r in top([r for r in rows if not r["through"]], lambda r: r["high"][0])))]
        moves = []
        for i in range(1, len(x)):
            change = [(abs(v[i] - v[i - 1]), s["names"][t], v[i] - v[i - 1]) for t, v in s["chance"].items() if len(v) > i and v[i] is not None and v[i - 1] is not None]
            if change:
                most = max(change)
                moves.append([x[i], round(sum(z[0] for z in change), 1), most[1], f"{most[2]:+g}"])
        out.append(table("Matches that changed the race most", ["Match", "Total change", "Most affected", "Change"], top(moves, lambda r: r[1], most=10), "Total change adds up how far every team's chance moved."))
    return out


@told("race", "tablemoves", "Table and net run rate, round by round", "Rebuilt from the results of each round with the tournament's own points and tiebreak rules. For tournaments with one league table.")
def _table_moves(c):
    from services.stats_hub import views
    data = views.race(c.tour, c.data[0].book)
    if data is None:
        return [table("Places", ["Team"], [], "Needs a single league table and at least two rounds.")]
    x = [f"R{r}" for r in data["rounds"]]
    teams = [t for t in data["teams"] if t["places"] and c.team in (None, t["id"])]
    rows = []
    for t in teams:
        places = [p["pos"] for p in t["places"]]
        rows.append([t["name"], places[0], min(places), max(places), places[-1], max(places) - places[-1], places[-1] - min(places)])
    heads = ["Team", "First", "Best", "Worst", "Latest"]
    return [table("Biggest climbs", [*heads, "Places gained from the worst"], (r[:6] for r in top([r for r in rows if r[5]], lambda r: r[5]))), table("Biggest falls", [*heads, "Places lost from the best"], ([*r[:5], r[6]] for r in top([r for r in rows if r[6]], lambda r: r[6]))),
            heat("Place after each round", x, [t["name"] for t in teams], [[p["pos"] for p in t["places"]] for t in teams], low=True),
            lines("Net run rate after each round", x, [dict(name=t["name"], values=[p["nrr"] for p in t["places"]]) for t in teams])]


@told("race", "playoffs", "Knockout timeline", "Knockout matches in the order they were played. No chance of winning the title is saved by the bots, so none is shown.")
def _playoffs(c):
    late = {(s.book.id, s.match.id): s if s.first else s.other for s in c.ordered() if F.KNOCKOUT(s.match.stage)}.values()
    names = {}
    for d in c.data:
        for m in d.book.matches:
            names[d.book.id, m.id] = str(m.stage or "").replace("_", " ").title()
    from services.stats_hub.reports import score
    return [table("Knockout matches", ["Stage", "Match", "Batted first", "", "Chased", "", "Winner"],
                  ([names[s.book.id, s.match.id], game(s), team(s), score(s), team(s.other), score(s.other), s.team["name"] if s.res == "W" else s.other.team["name"] if s.res == "L" else "Tied"] for s in late), "" if late else "No knockout match has finished.")]
