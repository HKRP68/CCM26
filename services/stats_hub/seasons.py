"""Every season side by side, and any list narrowed the way /statstour is."""
from collections import defaultdict
from types import SimpleNamespace

from services.stats_hub import book as B, records
from services.stats_hub.book import norm, num, rate

AWARDS = ("champion", "runner_up", "orange_cap", "purple_cap", "mvp")
#: Books are cached, but a first look at a very long history must still end.
MAX_SEASONS = 12
#: What a season that isn't being played yet is waiting for, in fans' words.
STAGES = dict(scheduled="Starting soon", ready="Squads are ready", window="Teams are choosing who to keep", pool="Auction coming up",
              publish="Squads coming soon", cancelled="Cancelled", empty="Not started", completed="Finished", playing="Being played now")


# ── All seasons ──────────────────────────────────────────────────────

def index(session, scope=None, tournament_id=None):
    """Each competition's seasons: honours, totals and top three players.

    Without a scope it is the competition the given tournament belongs to, or
    the first one there is.
    """
    available = records.scopes(session)
    tour = B.visible(session, tournament_id) if tournament_id else None
    if not scope and tour is not None:
        scope = home_scope(session, tour, available)
    chosen = next((s for s in available if s["key"] == scope), available[0] if available else None)
    if chosen is None:
        return dict(scopes=[], scope=None, seasons=[], titles=[])
    key = chosen["key"]
    return dict(records._cached(session, ("seasons", key), lambda: _index(session, key)), scopes=available, scope=key, label=chosen["label"],
                series=bool(chosen.get("series")))


def home_scope(session, tour, available=None):
    """Which league to open from a tournament: its own, else the first competition there is."""
    available = records.scopes(session) if available is None else available
    scope = records.scope_for(session, tour, available)
    if scope in ("challenge", "letsplay") and available[0].get("series"):
        return available[0]["key"]
    return scope


def _honours(session, filed, tour, given):
    """The awards on record; a finished tournament nobody has filed yet is read directly."""
    from services import league_season_service as LS
    prizes = {**filed, **given}
    if tour is not None and tour.status == "completed" and not (prizes.get("champion") or {}).get("team"):
        prizes = {**LS._computed_honours(session, tour), **prizes}
    return prizes


def _entries(session, scope):
    """Newest first: which season, its tournament or saved copy, and its rows."""
    from models import LeagueSeason, StatsSeason
    from services import league_season_service as LS
    rows = defaultdict(list)
    named = {}
    for season, row in records.scoped_rows(session, scope):
        rows[season["order"]].append(row)
        named[season["order"]] = season
    if scope[0] == "s" and scope[1:].isdigit():
        for m in reversed(records.members(session, int(scope[1:]))):
            stage = LS.season_stage(session, m["season"])
            ended = None if m["hidden"] else m["season"].completed_at or (m["tour"] or m["saved"] or SimpleNamespace(completed_at=None)).completed_at
            title = m["title"] if m["title"] != f"Season {m['no']}" else m["tour"].name if m["tour"] else ""
            yield dict(ref=str(m["no"]), filed=m["honours"], tour=m["tour"], no=m["no"], name=title, ended=ended, live=stage["key"] == "playing",
                       stage=STAGES.get(stage["key"], stage["label"]), done=stage["key"] == "completed", rows=rows[(m["no"], m["id"])])
        return
    links = session.query(LeagueSeason).all()
    by_tour = {x.tournament_id: x for x in links if x.tournament_id}
    by_saved = {x.stats_season_id: x for x in links if x.stats_season_id}
    dates = dict(session.query(StatsSeason.id, StatsSeason.completed_at))
    for order in sorted(rows, reverse=True):
        season = named[order]
        tour = B.visible(session, season["ref"]) if season["ref"] else None
        live = bool(tour and tour.status != "completed")
        link = (by_tour if order[0] else by_saved).get(order[1])
        yield dict(ref=ref_of(scope, order), filed=LS.honours(link) if link else {}, tour=tour, no=None, name=season["name"], live=live, done=not live,
                   ended=tour.completed_at if tour else dates.get(order[1]), stage=STAGES["playing" if live else "completed"], rows=rows[order])


def _index(session, scope):
    from models import TournamentHonour
    from services.league_season_service import AWARD_KEYS
    from services.tournament_awards import AWARD_LABEL
    entries = list(_entries(session, scope))
    given = defaultdict(dict)
    for row in session.query(TournamentHonour).filter(TournamentHonour.tournament_id.in_([e["tour"].id for e in entries if e["tour"]] or [0])):
        given[row.tournament_id][row.award] = dict(team=row.team_name, player=row.player_name, value=row.value)
    seasons, wins = [], defaultdict(list)
    for e in entries:
        tour = e["tour"]
        prizes = _honours(session, e["filed"], tour, given.get(tour.id, {}) if tour else {})
        rows = [dict(B.base_figures(r), name=r.name, team=r.team_name, key=B.player_key(vars(r)) if tour else None) for r in e["rows"]]
        total = lambda k: sum(num(r[k]) for r in rows)
        top = lambda k, tie: [dict(name=r["name"], team=r["team"], key=r["key"], v=r[k]) for r in sorted((r for r in rows if r[k]), key=lambda r: (-r[k], tie(r)))[:5]]
        shown = {a: _prize(prizes.get(a)) for a in AWARDS}
        seasons.append(dict(
            shown, ref=e["ref"], min_bat=num(tour.min_balls_for_sr) if tour else 20, min_bowl=num(tour.min_balls_for_econ) if tour else 12, t=tour.id if tour else None, name=e["name"], no=e["no"], live=e["live"], done=e["done"], stage=e["stage"],
            ended=e["ended"].isoformat() if e["ended"] else None, players=len(rows),
            others=[dict(p, label=AWARD_LABEL.get(a, "").partition(" ")[2] or a.replace("_", " ").capitalize())
                    for a in AWARD_KEYS if a not in AWARDS for p in [_prize(prizes.get(a))] if p],
            xi=[str(n) for n in (prizes.get("best_xi") or {}).get("players") or []][:12],
            r=total("r"), w=total("w"), s6=total("s6"), s4=total("s4"), f50=total("f50"), f100=total("f100"),
            sr=rate(total("r"), total("b"), 100), econ=rate(total("rc"), total("bb"), 6), hs=max((num(r["hs"]) for r in rows), default=None),
            runs=top("r", lambda r: -r["s6"]), wickets=top("w", lambda r: r["rc"]), sixes=top("s6", lambda r: -r["r"])))
        if shown["champion"] and shown["champion"]["team"]:
            wins[norm(shown["champion"]["team"])].append((shown["champion"]["team"], f"S{e['no']}" if e["no"] else e["name"]))
    titles = sorted((dict(team=v[0][0], n=len(v), seasons=[name for _t, name in v]) for v in wins.values()), key=lambda x: (-x["n"], x["team"]))
    return dict(seasons=seasons, titles=titles)


def _prize(value):
    if not isinstance(value, dict) or not (value.get("player") or value.get("team")):
        return None
    return dict(team=value.get("team"), player=value.get("player"), value=str(value["value"]) if value.get("value") not in (None, "") else None)


def ref_of(scope, order):
    """How an address names a season: its number, or the tournament or saved copy it is."""
    if scope[0] == "s" and scope[1:].isdigit():
        return str(order[0])
    return f"{'t' if order[0] else 'v'}{order[1]}"


def leagues(session, tours):
    """What the opening screen lists: each league and its seasons, newest first.

    ``tours`` are ``views.tournaments`` rows, which already know who won.
    """
    from models import TournamentHonour
    from services import league_season_service as LS
    known = {t["id"]: t for t in tours}
    winners = dict(session.query(TournamentHonour.tournament_id, TournamentHonour.team_name).filter(
        TournamentHonour.award == "champion", TournamentHonour.tournament_id.in_(list(known) or [0])))

    def line(ref, no, name, t, champion, stage, live):
        return dict(ref=ref, no=no, name=name, t=t, champion=champion, stage=stage, live=live)
    out = []
    for scope in records.scopes(session):
        key, rows = scope["key"], []
        if scope.get("series"):
            for m in reversed(records.members(session, int(key[1:]))):
                stage = LS.season_stage(session, m["season"])
                tour = known.get(m["tour"].id) if m["tour"] else None
                champion = (m["honours"].get("champion") or {}).get("team") or (tour and (winners.get(tour["id"]) or (tour["champion"] or {}).get("name")))
                rows.append(line(str(m["no"]), m["no"], m["title"], tour and tour["id"], champion if stage["done"] else None,
                                 STAGES.get(stage["key"], stage["label"]), stage["key"] == "playing"))
        else:
            for tour in sorted((t for t in tours if key in (t["kind"], f"l{t['league_id']}")), key=lambda t: -t["id"]):
                live = tour["status"] != "completed"
                rows.append(line(f"t{tour['id']}", None, tour["name"], tour["id"], winners.get(tour["id"]) or (tour["champion"] or {}).get("name"),
                                 STAGES["playing" if live else "completed"], live))
        out.append(dict(key=key, label=scope["label"], series=bool(scope.get("series")), seasons=rows))
    return out


def _known(session, scope):
    return scope if any(s["key"] == scope for s in records.scopes(session)) else None


def people(session, scope):
    """Every player's totals over all seasons, and each season behind them."""
    if not _known(session, scope):
        return None

    def build():
        from models import Player
        by_name = scope[0] == "s" and scope[1:].isdigit()
        groups = defaultdict(list)
        for season, row in records._snapshot(records.scoped_rows(session, scope)):
            groups[("n", norm(row.name)) if by_name else records._identity(row)].append((season, row))
        out = []
        keep = ("m", "bi", "r", "b", "out", "avg", "sr", "hs", "hsn", "f50", "f100", "dk", "s4", "s6", "wi", "w", "rc", "bb", "econ", "bavg", "bsr", "bf", "bfv", "w3", "w5", "ht", "potm")
        for (kind, value), entries in groups.items():
            entries.sort(key=lambda p: p[0]["order"])
            lines = [dict({k: v for k, v in B.base_figures(r).items() if k in keep}, ref=ref_of(scope, s["order"]), no=s["order"][0] if by_name else None, name=s["name"], team=r.team_name,
                          t=s["ref"], key=B.player_key(vars(r)) if s["ref"] else None) for s, r in entries]
            total = {k: v for k, v in records._total([r for _s, r in entries]).items() if k in keep}
            pid = next((r.player_id for _s, r in reversed(entries) if r.player_id), None)
            out.append(dict(total, id=f"{kind}{value}", pid=pid, name=entries[-1][1].name, team=entries[-1][1].team_name, seasons=lines))
        from services.player_art import with_face
        faced = with_face(session)
        faces = {i for i, url, name in session.query(Player.id, Player.image_url, Player.name).filter(Player.id.in_({p["pid"] for p in out if p["pid"]})) if faced(i, name, url)}
        for person in out:
            person["face"] = person["pid"] in faces
        out.sort(key=lambda p: (-num(p["r"]), -num(p["w"]), p["name"] or ""))
        return dict(players=out)
    return records._cached(session, ("people", scope), build, 300)


def history(session, scope):
    """Teams and captains across a competition, from the main bot's own reader."""
    if not (_known(session, scope) and scope[0] == "s" and scope[1:].isdigit()):
        return None

    def build():
        from services import league_history as LH, league_season_service as LS
        series = LS.get_series(session, int(scope[1:]))
        shown = {m["id"] for m in records.members(session, series.id) if m["tour"] or not m["season"].tournament_id}
        manifest = [m for m in LH.manifests(session, series) if m["season"].id in shown]
        names = {}
        for entry in manifest:
            for team in entry["teams"]:
                if team.get("name"):
                    names[norm(team["name"])] = team["name"]
        teams = []
        for name in names.values():
            try:
                row = LH.franchise_history(session, manifest, name)
            except ValueError:  # two teams it can't tell apart
                continue
            best = lambda found: dict(name=found[0][0], v=found[0][1]) if found else None
            teams.append(dict(name=row["name"], n=row["seasons"], titles=row["titles"], finals=row["finals"], playoffs=row["qualified"], played=row["played"],
                              won=row["wins"], lost=row["losses"], rate=rate(row["wins"], row["played"], 100, 1), streak=row["streak"],
                              runs=best(row["runs"]), wickets=best(row["wickets"]),
                              seasons=[dict(no=s["season"], pos=s["rank"], won=s["wins"], lost=s["losses"], title=s["title"], final=s["final"], playoff=s["playoff"])
                                       for s in reversed(row["history"])]))
        unique = {norm(t["name"]): t for t in teams}
        ranked = sorted(unique.values(), key=lambda t: (-t["titles"], -t["finals"], -(t["rate"] or 0), t["name"]))
        captains = [dict(name=n, m=p, w=w, rate=rate(w, p, 100, 1)) for n, p, w in LH.captains(session, series, only=shown)[:50]]
        return dict(teams=ranked, captains=captains)
    return records._cached(session, ("history", scope), build, 600)


# ── Any list, narrowed ───────────────────────────────────────────────

FILTERS = dict(span=("this", "all"), result=("won", "lost"), side=("home", "away"), role=("first", "chase"), stage=("league", "playoffs"),
               phase=("pp", "mid", "dth"), style=("Pace", "Spin"), last=("3", "5", "10"))


def like(session, tour):
    """This tournament and the others of its competition, newest first."""
    from models import Tournament
    from services.tournament_service import tournament_kind
    series = records.series_for(session, tour.id)
    if series:
        return [m["tour"] for m in reversed(records.members(session, int(series[1:]))) if m["tour"]][:MAX_SEASONS]
    rows = B.visible_query(session).order_by(Tournament.id.desc()).all()
    return [t for t in rows if tournament_kind(t) == tournament_kind(tour) and (t.league_id == tour.league_id or t.id == tour.id)][:MAX_SEASONS]


def explore(session, tour, given):
    """Every player's figures from only the matches and balls asked for."""
    want = {k: given.get(k) for k, allowed in FILTERS.items() if given.get(k) in allowed}
    pitch, opponent = norm(given.get("pitch"))[:40], norm(given.get("opp"))[:80]
    tours = like(session, tour) if want.get("span") == "all" else [tour]
    found, used, recorded = {}, set(), set()
    pitches, teams = {}, {}
    for one in tours:  # newest first, so names and teams are the latest ones
        book = B.read(session, one)
        for match in book.matches:
            if match.pitch:
                pitches.setdefault(norm(match.pitch), match.pitch)
        for team in book.teams.values():
            teams.setdefault(norm(team["name"]), team["name"])
        _fold(book, want, pitch, opponent, found, used, recorded, one.id == tour.id, len(tours) > 1)
    last = int(want.get("last", 0))
    out = []
    for person in found.values():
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


def _fold(book, want, pitch, opponent, people, used, recorded, current, by_name):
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
        who = ("p", row["pid"]) if row["pid"] and not by_name else ("n", norm(row["name"]))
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
