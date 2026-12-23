"""Figures that span tournaments: careers, the all-time book, rivalries.

These read the stored one-row-per-player totals, so they never open a
scorecard. A tournament deleted with its stats kept (``StatsSeason``) still
counts here, labelled by its saved name.
"""
from collections import defaultdict
import threading
import time

from services.stats_hub import book as B
from services.stats_hub.book import norm, num, rate

_LOCK = threading.Lock()
_CACHE = {}
TTL = 60

SUMMED = ("matches", "bat_innings", "bat_runs", "bat_balls", "bat_fours", "bat_sixes", "bat_outs",
          "fifties", "hundreds", "ducks", "three_fers", "five_fers", "hattricks", "potm",
          "bowl_innings", "bowl_wickets", "bowl_runs", "bowl_balls")
# Shorter lists than a tournament's, and higher bars: these are career rates.
MIN_BALLS = 100


def _series_rows(session, series_id):
    """The same for one League Seasons competition, whichever squads each season used."""
    from models import StatsSeasonPlayer, TournamentPlayerStats
    out = []
    for season in members(session, series_id):
        tour, saved = season["tour"], season["saved"]
        ref = dict(ref=tour.id if tour else None, name=season["title"], order=(season["no"], season["id"]))
        rows = (session.query(TournamentPlayerStats).filter(TournamentPlayerStats.tournament_id == tour.id) if tour else
                session.query(StatsSeasonPlayer).filter(StatsSeasonPlayer.season_id == saved.id) if saved else ())
        out += [(ref, row) for row in rows]
    return out


def members(session, series_id):
    """A competition's seasons, first one first, with only what may be shown.

    A season whose tournament is a draft or cancelled keeps its place in the
    list, but nothing from the tournament is given: not the name or the awards
    either, which the website copies onto the season.
    """
    from services import league_season_service as LS
    series = LS.get_series(session, series_id)
    if series is None:
        return []
    out = []
    for season in LS.seasons(session, series):
        linked = LS.season_tournament(session, season)
        tour = B.visible(session, linked.id) if linked else None
        hidden = linked is not None and tour is None
        out.append(dict(id=season.id, no=season.season_no, season=season, tour=tour, hidden=hidden,
                        title=f"Season {season.season_no}" if hidden else LS.season_title(season),
                        honours={} if hidden else LS.honours(season),
                        saved=None if linked else LS.season_saved(session, season)))
    return out


def series_for(session, tournament_id):
    """The key of the competition a tournament is a season of, or ``None``."""
    from services import league_season_service as LS
    season = LS.season_for_tournament(session, tournament_id)
    return f"s{season.series_id}" if season is not None else None


def scope_for(session, tour, available=None):
    """The book a tournament belongs in: its competition, its league, then its kind."""
    from services.tournament_service import tournament_kind
    keys = [s["key"] for s in (scopes(session) if available is None else available)]
    return next((k for k in (series_for(session, tour.id), f"l{tour.league_id}", tournament_kind(tour)) if k in keys), keys[0] if keys else None)


def scoped_rows(session, scope):
    if scope[1:].isdigit():
        return _series_rows(session, int(scope[1:])) if scope[0] == "s" else _rows(session, None, int(scope[1:]))
    return _rows(session, scope)


def _rows(session, kind=None, league_id=None):
    """``[(season dict, stat row)]`` for shown tournaments and saved seasons."""
    from models import StatsSeason, StatsSeasonPlayer, TournamentPlayerStats
    from services.tournament_service import tournament_kind
    tours = {t.id: t for t in B.visible_query(session)
             if (kind is None or tournament_kind(t) == kind) and (league_id is None or t.league_id == league_id)}
    out = []
    if tours:
        for row in session.query(TournamentPlayerStats).filter(TournamentPlayerStats.tournament_id.in_(tours)):
            tour = tours[row.tournament_id]
            out.append((dict(ref=tour.id, name=tour.name, order=(1, tour.id)), row))
    saved = {s.id: s for s in session.query(StatsSeason).with_entities(
        StatsSeason.id, StatsSeason.name, StatsSeason.kind, StatsSeason.league_id)
        if (kind is None or (s.kind or "challenge") == kind) and (league_id is None or s.league_id == league_id)}
    if saved:
        for row in session.query(StatsSeasonPlayer).filter(StatsSeasonPlayer.season_id.in_(saved)):
            season = saved[row.season_id]
            out.append((dict(ref=None, name=season.name, order=(0, season.id)), row))
    return out


def _identity(row):
    return ("p", row.player_id) if row.player_id else ("n", norm(row.name))


def _total(rows):
    """Add stat rows up. A figure one season never recorded stays unknown."""
    from types import SimpleNamespace
    from services.tournament_service import CareerStats
    total = CareerStats()
    for row in rows:
        total.add(row)
    return B.base_figures(SimpleNamespace(**{k: getattr(total, k) for k in (
        *SUMMED, "highest_score", "highest_score_not_out", "best_bowl_wickets", "best_bowl_runs")}))


def career(session, tour, player):
    """One player's line in every tournament of the same kind."""
    from services.tournament_service import tournament_kind
    kind = tournament_kind(tour)
    wanted = ("p", player["pid"]) if player.get("pid") else ("n", norm(player["name"]))
    name = norm(player["name"])
    found = []
    for season, row in _cached(session, ("rows", kind), lambda: _snapshot(_rows(session, kind))):
        # A new card edition gives a cricketer a new id, so other seasons also match by name.
        if _identity(row) == wanted or norm(row.name) == name and (not row.player_id or season["ref"] != tour.id):
            found.append((season, row))
    found.sort(key=lambda p: p[0]["order"])
    if not found:
        return None
    seasons = [dict(t=s["ref"], name=s["name"], team=r.team_name,
                    key=B.player_key(vars(r)) if s["ref"] else None, **B.base_figures(r)) for s, r in found]
    return dict(seasons=seasons, total=_total([r for _, r in found]),
                tournaments=len({s["order"] for s, _ in found}))


def _snapshot(rows):
    """Plain copies, so a cached list never touches a closed session."""
    from types import SimpleNamespace
    fields = (*SUMMED, "highest_score", "highest_score_not_out", "best_bowl_wickets", "best_bowl_runs",
              "player_id", "name", "team_name")
    return [(season, SimpleNamespace(roster_id=getattr(row, "roster_id", None), **{f: getattr(row, f) for f in fields}))
            for season, row in rows]


def _shown_now(session):
    """Changes when a tournament is hidden or shown, or a season is linked anew."""
    from models import LeagueSeason, Tournament
    tours = tuple(t for t, in B.visible_query(session).with_entities(Tournament.id).order_by(Tournament.id))
    links = tuple(tuple(x) for x in session.query(LeagueSeason.id, LeagueSeason.series_id, LeagueSeason.season_no, LeagueSeason.tournament_id,
                                                  LeagueSeason.stats_season_id).order_by(LeagueSeason.id))
    return hash((tours, links))


def _cached(session, key, build, ttl=TTL):
    """Figures may be a little old, but never from something hidden since: the
    website is another process, so its changes are looked up, not signalled."""
    key = (str(session.get_bind().url), _shown_now(session), *key)
    with _LOCK:
        held = _CACHE.get(key)
    if held and time.monotonic() - held[0] < ttl:
        return held[1]
    value = build()
    with _LOCK:
        _CACHE[key] = (time.monotonic(), value)
        while len(_CACHE) > 40:
            _CACHE.pop(next(iter(_CACHE)))
    return value


def clear():
    with _LOCK:
        _CACHE.clear()


BOARDS = (
    ("r", "Most runs", "runs", 1, None), ("w", "Most wickets", "wkts", 1, None),
    ("s6", "Most sixes", "sixes", 1, None), ("s4", "Most fours", "fours", 1, None),
    ("hs", "Highest score", "", 1, None), ("bfv", "Best bowling figures", "", 1, None),
    ("f50", "Most fifties", "50s", 1, None), ("f100", "Most hundreds", "100s", 1, None),
    ("avg", "Best batting average", "avg", 1, "bat"), ("sr", "Best strike rate", "SR", 1, "bat"),
    ("econ", "Best economy", "econ", -1, "bowl"), ("bavg", "Best bowling average", "avg", -1, "bowl"),
    ("w5", "Most five-wicket hauls", "5w", 1, None), ("ht", "Most hat-tricks", "", 1, None),
    ("potm", "Most Player of the Match awards", "awards", 1, None), ("m", "Most matches", "matches", 1, None))


def scopes(session):
    """Which books there are: each League Seasons competition, each kind, then
    each league with two tournaments that no competition already covers."""
    from models import LeagueSeason
    from services import league_season_service as LS
    from services.tournament_service import tournament_kind
    leagues, kinds = defaultdict(list), set()
    for tour in B.visible_query(session):
        kinds.add(tournament_kind(tour))
        if tour.league_id:
            leagues[tour.league_id].append(tour)
    taken = {t for t, in session.query(LeagueSeason.tournament_id).filter(LeagueSeason.tournament_id.isnot(None))}
    filled = {s for s, in session.query(LeagueSeason.series_id).distinct()}
    out = [dict(key=f"s{s.id}", label=s.name, series=True) for s in LS.series_list(session, active_only=True) if s.id in filled]
    if "challenge" in kinds:
        out.append(dict(key="challenge", label="Every Challenge League tournament" if out else "Challenge League"))
    if "letsplay" in kinds:
        out.append(dict(key="letsplay", label="Let's Play"))
    for league_id, tours in leagues.items():
        if len(tours) > 1 and not all(t.id in taken for t in tours):
            newest = max(tours, key=lambda t: t.id)
            out.append(dict(key=f"l{league_id}", label=newest.league_name or newest.name))
    return out


def all_time(session, scope=None, limit=25):
    available = scopes(session)
    chosen = next((s for s in available if s["key"] == scope), available[0] if available else None)
    if chosen is None:
        return dict(scopes=[], scope=None, boards=[], champions=[], min_balls=MIN_BALLS)
    key = chosen["key"]
    return dict(_cached(session, ("all_time", key, limit), lambda: _all_time(session, key, limit)),
                scopes=available, scope=key)


def _all_time(session, scope, limit):
    from models import Tournament, TournamentHonour
    from services.tournament_awards import AWARD_LABEL
    from services.tournament_service import tournament_kind
    rows = _snapshot(scoped_rows(session, scope))
    by_name = scope[0] == "s" and scope[1:].isdigit()
    groups = defaultdict(list)
    for season, row in rows:
        groups[("n", norm(row.name)) if by_name else _identity(row)].append((season, row))
    people = []
    for (kind, value), entries in groups.items():
        entries.sort(key=lambda p: p[0]["order"])
        last = entries[-1]
        shown = [(s, r) for s, r in entries if s["ref"]]
        link = shown[-1] if shown else None
        people.append(dict(_total([r for _, r in entries]), name=last[1].name, team=last[1].team_name,
                           pid=value if kind == "p" else last[1].player_id, seasons=len({s["order"] for s, _ in entries}),
                           t=link[0]["ref"] if link else None, key=B.player_key(vars(link[1])) if link else None))
    boards = []
    for key, label, unit, better, needs in BOARDS:
        pool = [p for p in people if p.get(key) and (needs is None or p["b" if needs == "bat" else "bb"] >= MIN_BALLS)]
        pool.sort(key=lambda p: (-better * p[key], -p["m"]))
        table = [dict({k: p[k] for k in ("name", "team", "pid", "t", "key", "m", "seasons", "r", "b", "w", "rc", "sr", "econ")},
                      v=p["bf"] if key == "bfv" else f"{p['hs']}{'*' if p['hsn'] else ''}" if key == "hs" else p[key])
                 for p in pool[:limit]]
        if table:
            boards.append(dict(key=key, label=label, unit=unit, needs=needs, rows=table))
    from models import Player
    seen = {row["pid"] for board in boards for row in board["rows"] if row["pid"]}
    faces = {pid for pid, url in session.query(Player.id, Player.image_url).filter(Player.id.in_(seen)) if (url or "").strip()}
    for board in boards:
        for row in board["rows"]:
            row["face"] = row["pid"] in faces
    if by_name:
        ids = {m["tour"].id for m in members(session, int(scope[1:])) if m["tour"]}
    else:
        ids = {t.id for t in B.visible_query(session) if (f"l{t.league_id}" == scope or tournament_kind(t) == scope)}
    honours = defaultdict(dict)
    if ids:
        query = (session.query(TournamentHonour, Tournament).join(Tournament, Tournament.id == TournamentHonour.tournament_id)
                 .filter(TournamentHonour.tournament_id.in_(ids)).order_by(Tournament.id.desc()))
        for row, tour in query:
            entry = honours[tour.id]
            entry.update(t=tour.id, name=tour.name)
            entry[row.award] = dict(label=AWARD_LABEL.get(row.award, row.award).partition(" ")[2],
                                    team=row.team_name, player=row.player_name, value=row.value, tid=row.tournament_team_id)
    return dict(boards=boards, champions=list(honours.values()), min_balls=MIN_BALLS, players=len(people))


def rivalry(session, tour, left_id, right_id):
    """Every meeting of two teams, by name, across tournaments of this kind."""
    from sqlalchemy import func
    from models import TournamentMatch as M, TournamentTeam as T
    from services.tournament_service import tournament_kind
    left, right = (session.query(T).filter_by(id=i, tournament_id=tour.id).first() for i in (left_id, right_id))
    if left is None or right is None or left.id == right.id:
        return None
    kind = tournament_kind(tour)
    names = {t.id: t.name for t in B.visible_query(session) if tournament_kind(t) == kind}
    wanted = {"l": norm(left.name), "r": norm(right.name)}
    sides = {t.id: "l" if norm(t.name) == wanted["l"] else "r" for t in
             session.query(T).filter(T.tournament_id.in_(names), func.lower(func.trim(T.name)).in_(
                 [str(left.name or "").strip().lower(), str(right.name or "").strip().lower()]))}
    if not sides:
        return None
    meetings = []
    tally = dict(l=0, r=0, other=0)
    for m in (session.query(M).filter(M.tournament_id.in_(names), M.status == "completed",
                                      M.team1_id.in_(sides), M.team2_id.in_(sides))
              .order_by(M.completed_at.desc().nullslast(), M.id.desc())):
        a, b = sides[m.team1_id], sides[m.team2_id]
        if a == b:
            continue
        winner = sides.get(m.winner_team_id)
        tally[winner or "other"] += 1
        scores = {a: (m.inn1_runs, m.inn1_wickets), b: (m.inn2_runs, m.inn2_wickets)}
        meetings.append(dict(t=m.tournament_id, tournament=names[m.tournament_id], match=m.id, winner=winner,
                             result=m.result_text, first=a, date=m.completed_at.isoformat() if m.completed_at else None,
                             **{side: f"{num(r)}/{num(w)}" if r is not None else None for side, (r, w) in scores.items()}))
    totals = {side: [int(m[side].split("/")[0]) for m in meetings if m[side]] for side in ("l", "r")}
    return dict(tally=tally, meetings=meetings[:40], total=len(meetings),
                average={s: rate(sum(v), len(v), 1, 0) for s, v in totals.items()},
                high={s: max(v, default=None) for s, v in totals.items()})
