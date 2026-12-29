"""A whole competition, or one season of it, down to its scorecards.

What the main bot's ``/cricinfo`` website shows, for the Mini App and the chat:
matches of every season, the stats explorer, grounds, head-to-heads, the record
book, trades and downloads. The figures come from the same shared readers
(``services.cricket_portal_*``, ``league_records``). Two things are added here:
draft and cancelled seasons stay out, and the parsed scorecards are kept, since
opening every one of them again for each question is slow.
"""
import re
from types import SimpleNamespace

from services import scorecard_lines
from services.stats_hub import book as B, dbcache, feats, records, room, seasons
from services.stats_hub.book import norm, num, rate

_GAMES = dbcache.Kept(24, seconds=600)
_FILES = dbcache.Kept(4, seconds=300)
_BOOKS = dbcache.Kept(8, seconds=600)
LONG = 80  # characters of a name or filter worth reading
PAGE = 25


class Shown:
    """A competition as the shared readers see it: only its public seasons."""

    def __init__(self, session, series, entries):
        self._series, self.entries = series, entries
        self.shown_seasons = [e["season"] for e in entries]
        self.where = {e["id"]: (str(e["no"]), e["tour"].id if e["tour"] else None) for e in entries}

    def __getattr__(self, name):
        return getattr(self._series, name)

    def held_games(self, session, season=None):
        """Every scorecard, without the ball-by-ball rows it was worked out from."""
        from services import league_records as R
        games = []
        for item in ([season] if season is not None else self.shown_seasons):
            games += _GAMES.get((str(session.get_bind().url), self._series.id, item.id), lambda one=item: self._read(session, one))
        return sorted((dict(game) for game in games), key=R.game_order)

    def _read(self, session, season):
        from services import cricket_portal_export as E, cricket_portal_statistics as S

        def slim(game):
            """What the deliveries add up to is worked out now, and they go before the next match is read."""
            detail = next((line["record_detail"] for line in game.get("lines") or () if isinstance(line.get("record_detail"), dict)), {})
            game["ball_format"] = game.get("ball_format") or detail.get("ball_format")
            E._prepare_games([game])
            game["_prepared"] = True
            game["analytics"] = {k: v for k, v in (game.get("analytics") or {}).items() if k != "deliveries"}
            duels = next((line["player_duels"] for line in game["lines"] if isinstance(line.get("player_duels"), list) and line["player_duels"]), None)
            for line in game["lines"]:
                line.pop("record_detail", None)
                line.pop("player_duels", None)
            if duels and game["lines"]:
                game["lines"][0]["player_duels"] = duels
            for key in ("lines", "analytics"):
                game[key] = scorecard_lines.shared(game[key])
        with room.heavy:
            return S._games(session, self._series, season, each=slim)


def forget_matches():
    with _GAMES.lock:
        _GAMES.items.clear()


def clear():
    for kept in (_GAMES, _FILES, _BOOKS):
        kept.clear()


def _open(session, scope, ref="all"):
    """``(competition, season or None)``; ``None`` for anything not public.

    ``("t", "12")`` is one tournament that need not be a season of a league.
    """
    if scope == "t":
        return _alone(session, int(ref)) if ref.isdigit() else None
    if not (scope[:1] == "s" and scope[1:].isdigit() and seasons._known(session, scope)):
        return None
    from services import league_season_service as LS
    entries = [m for m in records.members(session, int(scope[1:])) if not m["hidden"]]
    shown = Shown(session, LS.get_series(session, int(scope[1:])), entries)
    if ref == "all":
        return shown, None
    season = next((e["season"] for e in entries if str(e["no"]) == ref), None)
    return (shown, season) if season is not None else None


def _faces(session, scope):
    """The way from a name to the player's page and photo."""
    found = seasons.people(session, scope) or dict(players=[])
    return {norm(p["name"]): dict(id=p["id"], pid=p["pid"], face=p["face"]) for p in found["players"]}


def _text(given, key):
    return " ".join(str(given.get(key) or "").split())[:LONG]


def _page(given):
    value = str(given.get("page") or "")
    return max(1, int(value)) if value.isdigit() and len(value) < 6 else 1


# ── Matches ──────────────────────────────────────────────────────────

def _score(runs, wickets):
    return None if runs is None else f"{runs}/{wickets}" if wickets is not None else str(runs)


def _fixture(shown, f):
    from services.stats_hub import views
    ref, tour = shown.where[f["season_id"]]
    return dict(id=f["id"] if tour else None, t=tour, ref=ref, no=f.get("match_no"), stage=f["stage"], stage_label=views.stage(f["stage"]), status=f["status"], date=f.get("date"),
                t1=f.get("team1") or "To be decided", t2=f.get("team2") or "To be decided", s1=_score(f.get("runs1"), f.get("wickets1")), s2=_score(f.get("runs2"), f.get("wickets2")),
                winner=f.get("winner"), result=f.get("result"), venue=f.get("venue"), pitch=f.get("pitch"), simulated=bool(f.get("simulated")))


def matches(session, scope, ref):
    """Every fixture on record, deleted tournaments' saved results included."""
    found = _open(session, scope, ref)
    if found is None:
        return None
    from services.cricket_portal_competitions import _fixture_context
    shown, season = found
    _seasons, fixtures, _teams = _fixture_context(session, shown, season)
    rows = [_fixture(shown, f) for f in fixtures]
    live = [r for r in rows if r["status"] == "live"]
    left = [r for r in rows if r["status"] not in ("live", "completed", "cancelled")]
    done = [r for r in rows if r["status"] == "completed"]
    done.sort(key=lambda r: (int(r["ref"]), r["date"] or "", r["id"] or 0), reverse=True)
    return dict(live=live, upcoming=left, results=done, teams=sorted({r[k] for r in rows for k in ("t1", "t2") if r[k] != "To be decided"}, key=str.casefold))


# ── The explorer ─────────────────────────────────────────────────────

ASK = ("player", "team", "opponent", "pitch", "venue", "stage")


def _dots(s):
    """Dot balls bowled as a share of all, or None where a season didn't save them."""
    return rate(s["bowl_dots"], s["bowled"], 100, 1) if s.get("bowl_dots") is not None and s["bowled"] else None


def _figures(s, legacy=False):
    return dict(m=s["matches"], inn=s["innings"], r=s["runs"], b=s["balls"], out=s["outs"], avg=s["average"], sr=s["sr"], hs=s["highest_score"], s4=s["fours"], s6=s["sixes"],
                f50=s["fifties"], f100=s["hundreds"], bdp=s["dot_percentage"], wi=s["bowling_innings"], w=s["wickets"], rc=s["conceded"], bb=s["bowled"], econ=s["economy"],
                bavg=s["bowling_average"], bsr=s["bowling_strike_rate"], bf=s["best_bowling"], w3=s["three_fers"], w5=s["five_fers"], wdp=_dots(s), potm=s["potm"])


def explore(session, scope, ref, given):
    """Players' totals from only the matches asked for, over the whole league."""
    found = _open(session, scope, ref)
    if found is None:
        return None
    from services import cricket_portal_statistics as S
    from services.stats_hub import views
    shown, season = found
    ask = {k: _text(given, k) for k in ASK if _text(given, k)}
    by = "bowling" if given.get("by") == "bowl" else "batting"
    data = S.explorer(session, shown, season, dict(ask, discipline=by, page=_page(given), limit=PAGE))
    faces, options = _faces(session, scope), data["filters"]
    rows = [dict(_figures(r), name=r["name"], team=r["team"], ovr=r["ovr"], **faces.get(norm(r["name"]), {})) for r in data["rows"]]
    return dict(rows=rows, total=data["total"], page=data["page"], size=PAGE, matches=data["summary"]["scorecard_matches"], saved=data["coverage"]["aggregate_only_seasons"],
                teams=options["teams"], opponents=options["opponents"], pitches=options["pitches"], venues=options["venues"], stages=[[k, views.stage(k)] for k in options["stages"]])


# ── Grounds ──────────────────────────────────────────────────────────

def grounds(session, scope, ref):
    found = _open(session, scope, ref)
    if found is None:
        return None
    rows, pitches = {}, {}
    for game in found[0].held_games(session, found[1]):
        for pool, name in ((rows, game.get("venue")), (pitches, game.get("pitch"))):
            if not name:
                continue
            row = pool.setdefault(norm(name), dict(name=name, m=0, first=[], second=[], decided=0, chased=0, wickets=0, known=0))
            row["m"] += 1
            one, two, winner = game.get("runs1"), game.get("runs2"), norm(game.get("winner"))
            if one is not None:
                row["first"].append(num(one))
            if two is not None:
                row["second"].append(num(two))
            if winner and winner in (norm(game.get("team1")), norm(game.get("team2"))):
                row["decided"] += 1
                row["chased"] += winner == norm(game.get("team2"))
            if game.get("inn1_wickets") is not None and game.get("inn2_wickets") is not None:
                row["known"] += 1
                row["wickets"] += num(game["inn1_wickets"]) + num(game["inn2_wickets"])

    def line(row):
        mean = lambda scores: round(sum(scores) / len(scores)) if scores else None
        return dict(name=row["name"], m=row["m"], first=mean(row["first"]), second=mean(row["second"]), high=max(row["first"] + row["second"], default=None),
                    decided=row["decided"], chased=row["chased"], wickets=rate(row["wickets"], row["known"], 1, 1))
    ordered = lambda pool: sorted(map(line, pool.values()), key=lambda r: (-r["m"], r["name"]))
    return dict(venues=ordered(rows), pitches=ordered(pitches))


def ground(session, scope, ref, name):
    """One ground: scoring, who does well there, and what each pitch gives."""
    found = _open(session, scope, ref)
    if found is None:
        return None
    from services import cricket_portal_statistics as S
    data = S.venue_profile(session, *found, name[:LONG])
    if data is None:
        return None
    faces = _faces(session, scope)
    line = lambda r: dict(_figures(r), name=r["name"], team=r["team"], **faces.get(norm(r["name"]), {}))
    pairs = S._pairs([g for g in found[0].held_games(session, found[1]) if norm(g.get("venue")) == norm(name)])
    people = S._rows(session, pairs)
    best = lambda key, tie: [line(r) for r in sorted((r for r in people if r[key]), key=lambda r: (-r[key], tie(r), r["name"]))[:5]]
    total = data["summary"]
    second = next((r["second"] for r in grounds(session, scope, ref)["venues"] if norm(r["name"]) == norm(name)), None)
    return dict(name=data["name"], m=total["matches"], first=total["average_first_innings"], second=second, high=total["highest_total"], chases=total["successful_chases"],
                teams=sorted(data["teams"], key=lambda t: (-t["wins"], -t["matches"], t["name"])), pitches=sorted(data["pitches"], key=lambda p: -p["matches"]),
                bat=best("runs", lambda r: num(r["balls"])), bowl=best("wickets", lambda r: num(r["conceded"])), phases=_phases(data["phases"]))


def _phases(rows):
    return [dict(side=p["side"], phase=p["phase"], r=p["runs"], b=p["balls"], w=p["wickets"], sr=p["sr"], econ=p["economy"]) for p in rows]


# ── One player, closer ───────────────────────────────────────────────

def _recent(shown, games):
    """Match pages for rows that only know their match number."""
    out = {}
    for game in games:
        ref, tour = shown.where.get(game.get("season_id"), (None, None))
        if game.get("match_id"):
            out[game["match_id"]] = dict(t=tour, id=game.get("fixture_id") if tour else None, ref=ref)
    return out


def person(session, scope, ref, name):
    """Last matches, form, and splits by opponent, pitch, ground and phase."""
    found = _open(session, scope, ref)
    if found is None or norm(name) not in _faces(session, scope):
        return None
    from services import cricket_portal_statistics as S
    shown, season = found
    data = S.player_profile(session, shown, season, name[:LONG])
    if data is None:
        return None
    links = _recent(shown, shown.held_games(session))
    who = data["identity"]
    recent = [dict(date=r["date"], v=r["opponent"], venue=r["venue"], pitch=r["pitch"], r=r["runs"], b=r["balls"], w=r["wickets"], rc=r["conceded"], bat=r["batted"], bowl=r["bowled"],
                   **links.get(r["match_id"], {})) for r in data["recent"]]
    return dict(name=data["name"], recent=recent, form=dict(m=data["form"]["matches"], r=data["form"]["recent_runs"], w=data["form"]["recent_wickets"]),
                card=None if who.get("ambiguous") or not who.get("ovr") else dict(ovr=who["ovr"], bat=who["bat"], bowl=who["bowl"], role=who["role"], country=who["country"]),
                splits={k: [dict(_figures(row["stats"]), name=row["name"]) for row in sorted(rows, key=lambda row: -num(row["stats"]["matches"]))] for k, rows in data["splits"].items()},
                phases=_phases(data["phases"]), saved=data["coverage"]["aggregate_only_seasons"])


# ── Head to head ─────────────────────────────────────────────────────

def versus(session, scope, ref, given):
    """Two teams or two players over the seasons, or who there is to pick from."""
    found = _open(session, scope, ref)
    if found is None:
        return None
    from services import cricket_portal_history as H
    shown, season = found
    a, b = _text(given, "a"), _text(given, "b")
    players = given.get("kind") == "players"
    if not (a and b):
        listed = matches(session, scope, ref)["teams"] if not players else [p["name"] for p in seasons.people(session, scope)["players"]]
        return dict(names=listed)
    try:
        if not players:
            return _teams(shown, H.team_comparison(session, shown, season, a, b))
        # Only names with figures to show: the shared reader also knows the squads of seasons that aren't public.
        faces = _faces(session, scope)
        if norm(a) not in faces or norm(b) not in faces:
            raise ValueError("Choose two players from this league.")
        data = H.player_comparison(session, shown, season, a, b)
    except ValueError as exc:
        return dict(message=str(exc))
    side = lambda p, met: dict(_figures(p["selected"]), name=p["name"], met=_figures(met), **faces.get(norm(p["name"]), {}))
    return dict(a=side(data["left"], data["shared_left"]), b=side(data["right"], data["shared_right"]), met=data["shared_matches"],
                on=feats.compared(*(_craft(session, data[k]) for k in ("left", "right"))),
                duels=[dict(bat=d["batter"], bowl=d["bowler"], r=d["runs"], b=d["balls"], dots=d["dots"], s4=d["fours"], s6=d["sixes"], out=d["dismissals"], sr=d["sr"]) for d in data["duels"]])


def _craft(session, person):
    """A batter, a bowler or both: by the card, by every card of that name if they agree, else by the balls of the whole career."""
    from sqlalchemy import func
    from models import Player
    role = person["identity"].get("role")
    if not role:
        roles = {r for (r,) in session.query(Player.category).filter(func.lower(func.trim(Player.name)) == norm(person["name"])) if r}
        role = roles.pop() if len(roles) == 1 else None
    return feats.craft(role, person["career"]["balls"], person["career"]["bowled"])


def _teams(shown, data):
    side = lambda t: dict(name=t["name"], won=t["stats"]["won"], high=t["stats"]["highest_score"], avg=t["stats"]["average_score"])
    return dict(a=side(data["left"]), b=side(data["right"]), met=data["matches"], tied=data["tied"], nr=data["no_result"] + data["unknown_result"],
                seasons=[dict(ref=shown.where[s["id"]][0], m=s["matches"], a=s["left"]["won"], b=s["right"]["won"]) for s in data["seasons"]],
                games=[_fixture(shown, f) for f in data["recent"]])


# ── The record book ──────────────────────────────────────────────────

GROUPS = (("Batting", "runs hs f50 f100 f150 sr avg fours sixes fifties hundreds srinn foursinn sixinn"), ("Bowling", "wkts fig econ bavg bsr three five spell costly"),
          ("Partnerships", "partnership bywicket pairruns pair50 p50 p100"), ("Teams", "total chase low defended aggregate bigruns bigwkts closeruns teamsixes"), ("Fielding", "catches keeping runouts"),
          ("Powerplay, middle and death", "powerplay_runs powerplay_wkts middle_runs middle_wkts death_runs death_wkts"))
#: The best of these is on a league's front page, below its highest score and best bowling.
FIRST = dict(partnership="Highest partnership", total="Highest total", chase="Highest chase", low="Lowest all-out total", bigruns="Biggest win by runs",
             bigwkts="Biggest win by wickets", f50="Fastest fifty", f100="Fastest hundred", sixinn="Most sixes in an innings", pairruns="Most runs as a pair")


def _record_book(session, shown, season):
    from services import league_records as R

    def build():
        if not shown.shown_seasons:
            return {}
        read = lambda db, item: shown.held_games(db, item)
        data, out = R.boards(session, shown, season, source=read), {}
        least = {**dict.fromkeys(("sr", "avg"), ("balls faced", data["config"].min_bat_balls)), **dict.fromkeys(("econ", "bavg", "bsr"), ("balls bowled", data["config"].min_bowl_balls))}
        def place(game):
            at, tour = shown.where.get(game.get("season_id"), (None, None))
            return dict(ref=at, t=tour, m=game.get("fixture_id") if tour else None, date=game.get("date"), venue=game.get("venue"))
        for board in data["boards"]:
            rows = []
            for entry in board["entries"]:
                rows.append(dict(rank=entry["rank"], name=entry["name"], team=entry.get("team"), v=str(entry["display"]), **place(entry.get("source") or {})))
            if rows:
                need = least.get(board["key"])
                out[board["key"]] = dict(key=board["key"], label=board["label"], unit=board["unit"], rows=rows, need=f"Minimum {need[1]} {need[0]}." if need else None,
                                         kind="team" if board["key"] in ("total", "chase") else "pair" if board["key"] in ("partnership", "p50", "p100") else "player")
        games = [feats.game(g, g.get("team1"), g.get("team2"), g.get("runs1"), g.get("runs2"), g.get("winner"), g.get("result"), g.get("lines"), (g.get("analytics") or {}).get("partnerships")) for g in data["matches"]]
        for board in feats.boards(games, skip=out):
            out[board["key"]] = dict(key=board["key"], label=board["label"], unit=board["unit"], need=board["note"], kind=board["kind"], rows=[
                dict({k: r[k] for k in ("rank", "name", "team", "v")}, note=", ".join(filter(None, (r["note"], r["foe"] and f"v {r['foe']}"))) or None, **place(r["source"] or {})) for r in board["rows"]])
        return out
    return _BOOKS.get((str(session.get_bind().url), shown.id, season.id if season else None), build)


def record_book(session, scope, ref, given):
    found = _open(session, scope, ref)
    if found is None:
        return None
    boards = _record_book(session, *found)
    if given.get("key") == "first":
        tops = [dict(boards[k]["rows"][0], key=k, label=label, unit=boards[k]["unit"], kind=boards[k]["kind"], level=sum(r["rank"] == 1 for r in boards[k]["rows"])) for k, label in FIRST.items() if k in boards]
        faces = _faces(session, scope) if tops else {}
        return dict(first=[dict(r, **(faces.get(norm(r["name"]), {}) if r["kind"] == "player" else {})) for r in tops])
    labels = [[group, [[key, boards[key]["label"]] for key in keys.split() if key in boards]] for group, keys in GROUPS]
    board = boards.get(given.get("key")) or next(iter(boards.values()), None)
    if board is None:
        return dict(boards=[], rows=[], total=0)
    word, page = norm(_text(given, "q")), _page(given)
    rows = [r for r in board["rows"] if not word or word in norm(f"{r['name']} {r['team'] or ''} {r['venue'] or ''}")]
    faces = _faces(session, scope) if board["kind"] == "player" else {}
    return dict(boards=[g for g in labels if g[1]], key=board["key"], label=board["label"], unit=board["unit"], need=board["need"], kind=board["kind"], total=len(rows), page=page, size=PAGE,
                rows=[dict(r, **faces.get(norm(r["name"]), {})) for r in rows[(page - 1) * PAGE:page * PAGE]])


# ── Trades ───────────────────────────────────────────────────────────

def trades(session, scope, ref="all"):
    found = _open(session, scope, ref)
    if found is None:
        return None
    from services.cricket_portal_news import transfer_stories
    shown, season = found
    return dict(trades=[dict(title=s["title"], body=s["body"], date=s["date"]) for s in transfer_stories(session, [season] if season is not None else shown.shown_seasons)])


# ── Downloads ────────────────────────────────────────────────────────

KINDS = dict(xlsx="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", csv="text/csv; charset=utf-8")


def _alone(session, tid):
    """A tournament that is no season of a league, as a league of one."""
    from services.tournament_service import tournament_kind
    tour = B.visible(session, tid)
    if tour is None or tournament_kind(tour) != "challenge":
        return None
    season = SimpleNamespace(id=-tour.id, tournament_id=tour.id, stats_season_id=None, auction_season_id=None, league_id=tour.league_id, season_no=1, name=tour.name)
    return Shown(session, SimpleNamespace(id=-tour.id, name=tour.name, short_name=None), [dict(id=season.id, no=1, season=season, tour=tour)]), season


def download(session, scope, ref, kind, layout="totals"):
    """``(bytes, file name)`` with every player's figures, as on the website."""
    if kind not in KINDS or layout not in ("totals", "seasons"):
        return None
    found = _open(session, scope, ref)
    if found is None:
        return None
    from services import cricket_portal_export as E
    shown, season = found

    def build():
        data = E.snapshot(session, shown, season)
        return E.xlsx_bytes(data) if kind == "xlsx" else E.csv_bytes(data, layout)
    body = _FILES.get((str(session.get_bind().url), scope, ref, kind, layout if kind == "csv" else ""), build)
    name = re.sub(r"[^a-z0-9]+", "-", (shown.short_name or shown.name or "").lower()).strip("-")[:60] or "league"
    part = "" if scope == "t" else f"-season-{season.season_no}" if season is not None else "-all-seasons"
    return body, f"{name}{part}-player-stats{'-by-season' if kind == 'csv' and layout == 'seasons' else ''}.{kind}"
