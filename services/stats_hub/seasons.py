"""Every season side by side, and any list narrowed the way /statstour is."""
from collections import defaultdict
from types import SimpleNamespace

from services.stats_hub import book as B, records
from services.stats_hub.book import norm, num, rate

AWARDS = ("champion", "runner_up", "orange_cap", "purple_cap", "mvp")
#: Books are cached, but a first look at a very long history must still end.
MAX_SEASONS = 12


# ── All seasons ──────────────────────────────────────────────────────

def index(session, scope=None, tournament_id=None):
    """Each competition's seasons: honours, totals and top three players.

    Without a scope it is the competition the given tournament belongs to.
    """
    from services.tournament_service import tournament_kind
    available = records.scopes(session)
    tour = B.visible(session, tournament_id) if tournament_id else None
    wanted = [scope] if scope else [f"l{tour.league_id}", tournament_kind(tour)] if tour is not None else []
    chosen = next((s for key in wanted for s in available if s["key"] == key), available[0] if available else None)
    if chosen is None:
        return dict(scopes=[], scope=None, seasons=[], titles=[])
    key = chosen["key"]
    return dict(records._cached(session, ("seasons", key), lambda: _index(session, key)), scopes=available, scope=key)


def _index(session, scope):
    from models import LeagueSeason, StatsSeason, Tournament, TournamentHonour
    from services.league_season_service import honours as saved_honours
    league = int(scope[1:]) if scope[1:].isdigit() and scope.startswith("l") else None
    groups = {}
    for season, row in records._rows(session, None if league else scope, league):
        entry = groups.setdefault(season["order"], dict(ref=season["ref"], name=season["name"], rows=[]))
        entry["rows"].append(row)
    links = session.query(LeagueSeason).all()
    by_tour = {x.tournament_id: x for x in links if x.tournament_id}
    by_saved = {x.stats_season_id: x for x in links if x.stats_season_id}
    tours = {t.id: t for t in B.visible_query(session).filter(Tournament.id.in_([g["ref"] for g in groups.values() if g["ref"]] or [0]))}
    given = defaultdict(dict)
    for row in session.query(TournamentHonour).filter(TournamentHonour.tournament_id.in_(list(tours) or [0])):
        given[row.tournament_id][row.award] = dict(team=row.team_name, player=row.player_name, value=row.value)
    dates = dict(session.query(StatsSeason.id, StatsSeason.completed_at))
    seasons = []
    for (kind, number), entry in groups.items():
        link = (by_tour if kind else by_saved).get(number)
        tour = tours.get(entry["ref"])
        prizes = {**(saved_honours(link) if link else {}), **given.get(number, {})} if kind else (saved_honours(link) if link else {})
        rows = [dict(B.base_figures(r), name=r.name, team=r.team_name, key=B.player_key(vars(r)) if entry["ref"] else None) for r in entry["rows"]]
        total = lambda k: sum(num(r[k]) for r in rows)
        top = lambda k, tie: [dict(name=r["name"], team=r["team"], key=r["key"], v=r[k]) for r in sorted((r for r in rows if r[k]), key=lambda r: (-r[k], tie(r)))[:3]]
        ended = tour.completed_at if tour else dates.get(number)
        seasons.append(dict(
            t=entry["ref"], name=entry["name"], no=link.season_no if link else None, live=bool(tour and tour.status != "completed"),
            ended=ended.isoformat() if ended else None, **{a: prizes.get(a) for a in AWARDS}, players=len(rows),
            r=total("r"), w=total("w"), s6=total("s6"), s4=total("s4"), f50=total("f50"), f100=total("f100"),
            sr=rate(total("r"), total("b"), 100), econ=rate(total("rc"), total("bb"), 6), hs=max((num(r["hs"]) for r in rows), default=None),
            runs=top("r", lambda r: -r["s6"]), wickets=top("w", lambda r: r["rc"]), sixes=top("s6", lambda r: -r["r"]), order=[kind, link.season_no if link else 0, number]))
    # Season numbers decide where they exist; otherwise newest first.
    seasons.sort(key=lambda s: (s["no"] or 0, s["order"]) if all(x["no"] for x in seasons) else (0, s["order"]), reverse=True)
    wins = defaultdict(list)
    for s in seasons:
        if s["champion"] and s["champion"].get("team"):
            wins[norm(s["champion"]["team"])].append((s["champion"]["team"], f"S{s['no']}" if s["no"] else s["name"]))
        del s["order"]
    titles = sorted((dict(team=v[0][0], n=len(v), seasons=[name for _t, name in v]) for v in wins.values()), key=lambda x: (-x["n"], x["team"]))
    return dict(seasons=seasons, titles=titles)


# ── Any list, narrowed ───────────────────────────────────────────────

FILTERS = dict(span=("this", "all"), result=("won", "lost"), side=("home", "away"), role=("first", "chase"), stage=("league", "playoffs"),
               phase=("pp", "mid", "dth"), style=("Pace", "Spin"), last=("3", "5", "10"))


def explore(session, tour, given):
    """Every player's figures from only the matches and balls asked for."""
    from models import Tournament
    from services.tournament_service import tournament_kind
    want = {k: given.get(k) for k, allowed in FILTERS.items() if given.get(k) in allowed}
    pitch, opponent = norm(given.get("pitch"))[:40], norm(given.get("opp"))[:80]
    tours = [tour]
    if want.get("span") == "all":
        rows = B.visible_query(session).order_by(Tournament.id.desc()).all()
        tours = [t for t in rows if tournament_kind(t) == tournament_kind(tour) and (t.league_id == tour.league_id or t.id == tour.id)][:MAX_SEASONS]
    people, used, recorded = {}, set(), set()
    pitches, teams = {}, {}
    for one in tours:  # newest first, so names and teams are the latest ones
        book = B.read(session, one)
        for match in book.matches:
            if match.pitch:
                pitches.setdefault(norm(match.pitch), match.pitch)
        for team in book.teams.values():
            teams.setdefault(norm(team["name"]), team["name"])
        _fold(book, want, pitch, opponent, people, used, recorded, one.id == tour.id)
    last = int(want.get("last", 0))
    out = []
    for person in people.values():
        games = sorted(person.pop("games").values(), key=lambda g: g["at"], reverse=True)
        games = games[:last] if last else games
        add = lambda k: sum(g[k] for g in games)
        r, b, outs, w, rc, bb = (add(k) for k in ("r", "b", "out", "w", "rc", "bb"))
        out.append(dict(person, m=len(games), r=r, b=b, out=outs, w=w, rc=rc, bb=bb, s4=add("s4"), s6=add("s6"),
                        hs=max((g["r"] for g in games if g["b"] or g["r"]), default=None), avg=rate(r, outs), sr=rate(r, b, 100),
                        econ=rate(rc, bb, 6), bavg=rate(rc, w), wins=add("won")))
    balls = bool(want.get("phase") or want.get("style"))
    return dict(players=out, matches=len(recorded if balls else used), of=len(used), balls=balls, seasons=len(tours),
                pitches=sorted(pitches.values()), teams=sorted(teams.values(), key=str.casefold),
                min_bat=max(6, num(tour.min_balls_for_sr) // (3 if balls else 1)), min_bowl=max(6, num(tour.min_balls_for_econ) // (3 if balls else 1)))


def _batting_first(match):
    side = next((b.get("team") for b in match.balls if b.get("innings") == 1), None)
    return B.side_of(match, side)


def _fold(book, want, pitch, opponent, people, used, recorded, current):
    allowed = {}  # (match, team) -> whether that side's figures count

    def counts(match, team):
        key = (match.id, team["id"])
        if key not in allowed:
            other = B.other(match, team)
            first = _batting_first(match) if "role" in want else None
            allowed[key] = not (
                "result" in want and B.outcome(match, team) != dict(won="W", lost="L")[want["result"]]
                or "side" in want and (not match.home or (match.home == team["id"]) != (want["side"] == "home"))
                or "role" in want and (first is None or (first["id"] == team["id"]) != (want["role"] == "first"))
                or "stage" in want and (match.stage in ("league", "group", "super")) != (want["stage"] == "league")
                or pitch and norm(match.pitch) != pitch or opponent and (not other or norm(other["name"]) != opponent))
        return allowed[key]

    def game(key, match, team):
        """This player's running line for one match, or ``None`` if left out."""
        if team is None or not counts(match, team):
            return None
        row = book.players.get(key)
        if row is None:
            return None
        who = ("p", row["pid"]) if row["pid"] else ("n", norm(row["name"]))
        person = people.setdefault(who, dict(key=key if current else None, t=book.id, name=row["name"], team=row["team"], tid=row["tid"] if current else None,
                                             pid=row["pid"], face=row["face"], role=row.get("role"), link=key, games={}))
        used.add(match.id)
        return person["games"].setdefault(match.id, dict(at=(match.date or "", match.id), r=0, b=0, out=0, w=0, rc=0, bb=0, s4=0, s6=0,
                                                         won=int(B.outcome(match, team) == "W")))
    if not (want.get("phase") or want.get("style")):
        for log, names in ((book.bat_log, dict(r="r", b="b", out="out", s4="s4", s6="s6")), (book.bowl_log, dict(w="w", rc="rc", bb="b"))):
            for key, rows in log.items():
                for row in rows:
                    line = game(key, row["match"], B.side_of(row["match"], row["team"]))
                    if line:
                        for field, source in names.items():
                            line[field] += int(row[source])
        return
    for match in book.matches:
        for team in (match.t1, match.t2):
            if team and counts(match, team):
                used.add(match.id)
        if not match.balls:
            continue
        find = B.finder(match)
        for ball in match.balls:
            if want.get("phase") and B.SHORT.get(ball.get("phase")) != want["phase"]:
                continue
            style = B.pace_or_spin(ball.get("bowler_style"))
            if want.get("style") and style != want["style"]:
                continue
            batter = find(ball.get("rid"), ball.get("batter"), ball.get("team"))
            bowler = find(ball.get("bid"), ball.get("bowler"), ball.get("opponent"))
            line = game(batter, match, B.side_of(match, ball.get("team"))) if batter else None
            if line:
                recorded.add(match.id)
                runs = num(ball.get("bat_runs"))
                line["r"] += runs
                line["b"] += num(ball.get("faced"))
                line["s4"] += runs == 4
                line["s6"] += runs == 6
            if ball.get("wicket"):
                victim = find(ball.get("dismissed_rid"), ball["dismissed_batter"], ball.get("team")) if ball.get("dismissed_batter") else batter
                line = game(victim, match, B.side_of(match, ball.get("team"))) if victim else None
                if line:
                    line["out"] += 1
            line = game(bowler, match, B.side_of(match, ball.get("opponent"))) if bowler else None
            if line:
                recorded.add(match.id)
                line["w"] += bool(ball.get("bowler_wicket"))
                line["rc"] += num(ball.get("conceded"))
                line["bb"] += bool(ball.get("legal"))
