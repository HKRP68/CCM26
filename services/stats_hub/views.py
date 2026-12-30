"""What each Mini App screen shows, as plain JSON.

Every function here takes a session and returns facts that are safe to publish:
names, scores and figures. User ids, chat ids and roster ids of private squads
are left out at the source, not filtered later.
"""
from collections import defaultdict
import logging
import time

from services.stats_hub import book as B, feats
from services.stats_hub.book import norm, num, overs, rate

logger = logging.getLogger(__name__)


# ── Small shapes ─────────────────────────────────────────────────────

def _side(team, label=None):
    if team is None:
        return dict(id=None, name=label or "To be decided", short="TBD", colour=None, logo=None)
    return {k: team[k] for k in ("id", "name", "short", "colour", "logo")}


def _score(runs, wickets, balls):
    if runs is None:
        return None
    return dict(r=num(runs), w=num(wickets), o=overs(balls) if balls else None)


def _result(match):
    """One finished match as a row in a list."""
    return dict(id=match.id, match_id=match.match_id, no=match.no, round=match.round, stage=match.stage, stage_label=stage(match.stage),
                status="completed", date=match.date, t1=_side(match.t1), t2=_side(match.t2),
                s1=_score(match.r1, match.w1, match.b1), s2=_score(match.r2, match.w2, match.b2),
                winner=match.winner, kind=match.kind, result=match.result, venue=match.venue,
                pitch=match.pitch, simulated=match.simulated, card=bool(match.lines or match.match_id))


def stage(key):
    from services.tournament_webapp import STAGE_LABEL
    return STAGE_LABEL.get(key, str(key or "").replace("_", " ").title())


def _player(row):
    return {k: row.get(k) for k in ("key", "name", "team", "tid", "pid", "face", "role")}


def _brief(tour, counts=None, champion=None):
    from services import tournament_service as TS
    from services.tournament_webapp import KIND_LABEL
    kind = TS.tournament_kind(tour)
    counts = counts or {}
    return dict(id=tour.id, name=tour.name, kind=kind, kind_label=KIND_LABEL.get(kind, ""),
                league=tour.league_name, league_id=tour.league_id, status=tour.status, live=bool(tour.is_active and tour.status == "active"),
                overs=tour.overs, played=counts.get("completed", 0), total=sum(counts.values()),
                champion=champion, ended=tour.completed_at.isoformat() if tour.completed_at else None)


# ── Lists ────────────────────────────────────────────────────────────

def tournaments(session):
    """Every tournament that may be shown, running ones first."""
    from sqlalchemy import func
    from models import Tournament, TournamentMatch
    from services import tournament_service as TS
    rows = B.visible_query(session).order_by(
        Tournament.is_active.desc(), Tournament.activated_at.desc().nullslast(), Tournament.id.desc()).all()
    counts = defaultdict(dict)
    for tid, status, total in (session.query(TournamentMatch.tournament_id, TournamentMatch.status,
                                             func.count(TournamentMatch.id))
                               .filter(TournamentMatch.tournament_id.in_([t.id for t in rows]))
                               .group_by(TournamentMatch.tournament_id, TournamentMatch.status)):
        counts[tid][status] = total
    order = {"active": 0, "paused": 1, "completed": 2}
    out = []
    for tour in sorted(rows, key=lambda t: (not (t.is_active and t.status == "active"), order.get(t.status, 3))):
        champion = None
        if tour.status == "completed":
            team = TS.tournament_champion(session, tour.id)
            champion = dict(id=team.id, name=team.name, logo=f"/media/team/{team.id}.png") if team else None
        out.append(_brief(tour, counts[tour.id], champion))
    return out


def live(session, tournament_ids=None):
    from services import live_records
    if tournament_ids is None:
        from models import Tournament
        tournament_ids = [row.id for row in B.visible_query(session).with_entities(Tournament.id)]
    data = live_records.live_tournament_matches(session, tournament_ids)
    from models import TournamentMatch as F
    ids = [row["id"] for row in data["matches"]]
    pages = dict(session.query(F.match_id, F.id).filter(F.match_id.in_(ids))) if ids else {}
    for row in data["matches"]:
        row.pop("url", None)
        row["fixture"] = pages.get(row["id"])
    return data


def news(session, limit=30):
    from models import NewsArticle
    rows = (session.query(NewsArticle).filter_by(status="published")
            .order_by(NewsArticle.is_pinned.desc(), NewsArticle.published_at.desc(), NewsArticle.id.desc()).limit(limit))
    return [dict(id=a.id, title=a.headline, intro=(a.body or "")[:220], pinned=bool(a.is_pinned), kind=a.kind,
                 date=(a.published_at or a.created_at).isoformat() if (a.published_at or a.created_at) else None,
                 image=f"/media/news/{a.id}.jpg" if a.image_key else None) for a in rows]


def article(session, article_id):
    from models import NewsArticle
    a = session.query(NewsArticle).filter_by(id=article_id, status="published").first()
    if a is None:
        return None
    return dict(id=a.id, title=a.headline, body=a.body, author=a.author_name,
                date=a.published_at.isoformat() if a.published_at else None,
                image=f"/media/news/{a.id}.jpg" if a.image_key else None)


def search(session, query, limit=30):
    """Players, teams and tournaments by part of a name, newest first."""
    from sqlalchemy import func
    from models import TournamentPlayerStats as P, TournamentTeam as T
    text = " ".join(str(query or "").split())[:60]
    if len(text) < 2:
        return dict(players=[], teams=[], tournaments=[])
    like = "%" + text.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    names = {t.id: t.name for t in B.visible_query(session)}
    if not names:
        return dict(players=[], teams=[], tournaments=[])
    people, seen = [], set()
    for row in (session.query(P).filter(P.tournament_id.in_(names), func.lower(P.name).like(like, escape="\\"))
                .order_by(P.tournament_id.desc(), P.bat_runs.desc()).limit(120)):
        identity = (norm(row.name), norm(row.team_name))
        if identity in seen:
            continue
        seen.add(identity)
        people.append(dict(key=B.player_key(dict(roster_id=row.roster_id, player_id=row.player_id, name=row.name)),
                           name=row.name, team=row.team_name, pid=row.player_id, t=row.tournament_id,
                           tournament=names[row.tournament_id], r=num(row.bat_runs), w=num(row.bowl_wickets),
                           m=num(row.matches)))
    teams, seen = [], set()
    for row in (session.query(T).filter(T.tournament_id.in_(names), func.lower(T.name).like(like, escape="\\"))
                .order_by(T.tournament_id.desc(), T.id).limit(60)):
        if norm(row.name) in seen:
            continue
        seen.add(norm(row.name))
        teams.append(dict(id=row.id, name=row.name, t=row.tournament_id, tournament=names[row.tournament_id],
                          logo=f"/media/team/{row.id}.png"))
    tours = [dict(id=i, name=n) for i, n in sorted(names.items(), reverse=True) if text.lower() in n.lower()]
    # A name that starts with the search beats one that only contains it.
    starts = lambda r: not norm(r["name"]).startswith(text.lower())
    return dict(players=sorted(people, key=starts)[:limit], teams=sorted(teams, key=starts)[:12], tournaments=tours[:12])


def my_teams(session, telegram_id):
    """The teams a signed-in viewer owns, co-owns or plays as."""
    from sqlalchemy import or_
    from models import TournamentTeam as T
    from services.tournament_webapp import _represents_team
    ids = {t.id: t.name for t in B.visible_query(session)}
    if not ids:
        return []
    rows = (session.query(T).filter(T.tournament_id.in_(ids), or_(
        T.user_tg_id == telegram_id, T.owner_tg_id == telegram_id,
        T.co_owner_ids_json.contains(str(telegram_id)))).order_by(T.tournament_id.desc()))
    return [dict(t=r.tournament_id, id=r.id, name=r.name) for r in rows if _represents_team(r, telegram_id)]


# ── One tournament ───────────────────────────────────────────────────

def overview(session, tour):
    """Tables, fixtures and bracket (as the main Mini App has them) plus what
    the book adds: the race, trends, honours and the stories worth telling."""
    from services import tournament_webapp as tw
    book = B.read(session, tour)
    base = tw.tournament_payload(session, tour)
    for row in base["fixtures"] + [f for s in base.get("competition_stages") or [] for f in s["bracket_fixtures"]]:
        for side in ("team1", "team2"):
            if row.get(side):
                row[side] = _side(book.teams.get(row[side]["id"]), row[side]["name"])
    for table in ([base["table"]] + [g["rows"] for g in base["group_tables"]]
                  + [s["table"] for s in base.get("competition_stages") or []]):
        for row in table:
            team = book.teams.get(row.get("team_id"), {})
            row.update(logo=team.get("logo"), colour=team.get("colour"), short=team.get("short"))
            for private in ("owner_name", "logo_url", "is_mine"):
                row.pop(private, None)
    base["teams"] = [dict(_side(book.teams.get(row["id"], None), row["name"]), id=row["id"],
                          manager=book.teams.get(row["id"], {}).get("manager"), stadium=row.get("stadium"),
                          played=row["played"], won=row["won"], points=row["points"]) for row in base["teams"]]
    base.pop("my_team_ids", None)
    head = base["tournament"]
    head["live"] = bool(tour.is_active and tour.status == "active")
    head["season"] = tour.league_name
    from models import TournamentTeam
    from services.stats_hub import club
    from services import club_coaches, home_ground
    base["coaches"], base["pitches"] = club_coaches.on(session, tour), bool(home_ground.on(tour) and home_ground.drafted(session, tour))
    base["rooms"] = club.rooms(session, tour, session.query(TournamentTeam).filter_by(tournament_id=tour.id).all())
    from services import warmups
    base["warmups"] = [dict(w, **{side: dict(_side(book.teams.get(w[side]["id"]), w[side]["name"]), id=w[side]["id"]) for side in ("team1", "team2")}) for w in warmups.listing(session, tour)]
    base.update(race=race(tour, book), trends=trends(book), honours=honours(session, tour),
                stories=stories(book, head), leaders=leaders(book), updated=int(book.built))
    return base


def race(tour, book):
    """Each team's place after every round, for a single-table league."""
    from services import standings, tournament_service as TS
    if TS.uses_separate_group_tables(tour) or any(m.fixture.tournament_stage_id for m in book.matches):
        return None
    games = [m for m in book.matches if m.stage in B.LEAGUE_STAGES]
    rounds = sorted({m.round for m in games if m.round})
    if len(rounds) < 2 or len(book.teams) < 3:
        return None
    teams = [(t["id"], t["name"], 0) for t in book.teams.values()]
    places = {t["id"]: [] for t in book.teams.values()}
    for limit in rounds:
        so_far = [m.fixture for m in games if m.round and m.round <= limit]
        table = standings.tally(teams, so_far, num(tour.points_win), num(tour.points_tie), num(tour.points_loss),
                                num(tour.points_no_result), quota=num(tour.overs) * 6)
        ranked = standings.order(table.values(), tour.tiebreak, so_far, num(tour.points_win),
                                 num(tour.points_tie), num(tour.points_no_result))
        for place, row in enumerate(ranked, 1):
            places[row.id].append(dict(pos=place, pts=row.points, nrr=row._nrr))
    return dict(rounds=rounds, teams=[dict(_side(book.teams[i]), places=p) for i, p in places.items()])


def _phase_totals(matches, accept=lambda ball: True):
    out = {k: dict(r=0, b=0, w=0) for k in B.SHORT.values()}
    for match in matches:
        for ball in match.balls:
            phase = B.SHORT.get(ball.get("phase"))
            if phase and accept(ball):
                out[phase]["r"] += num(ball.get("team_runs"))
                out[phase]["b"] += int(bool(ball.get("legal")))
                out[phase]["w"] += int(bool(ball.get("wicket")))
    for row in out.values():
        row["rr"] = rate(row["r"], row["b"], 6)
    return out if any(row["b"] for row in out.values()) else None


def _group(matches, field):
    groups = defaultdict(list)
    for match in matches:
        if getattr(match, field):
            groups[getattr(match, field)].append(match)
    rows = []
    for name, games in groups.items():
        first = [num(m.r1) for m in games if m.r1 is not None]
        second = [num(m.r2) for m in games if m.r2 is not None]
        decided = [m for m in games if m.winner and m.t1 and m.t2]
        rows.append(dict(name=name, m=len(games), first=rate(sum(first), len(first), 1, 0),
                         second=rate(sum(second), len(second), 1, 0), high=max(first + second, default=None),
                         bat_first=sum(m.winner == m.t1["id"] for m in decided), decided=len(decided),
                         wickets=sum(num(m.w1) + num(m.w2) for m in games)))
    return sorted(rows, key=lambda r: (-r["m"], r["name"]))


def trends(book):
    games = [m for m in book.matches if m.r1 is not None and m.kind != "no_result"]
    if not games:
        return None
    runs = sum(num(m.r1) + num(m.r2) for m in games)
    balls = sum(num(m.b1) + num(m.b2) for m in games)
    wickets = sum(num(m.w1) + num(m.w2) for m in games)
    decided = [m for m in games if m.winner and m.t1 and m.t2]
    by_round = []
    for number in sorted({m.round for m in games if m.round and m.stage in B.LEAGUE_STAGES}):
        rows = [m for m in games if m.round == number and m.stage in B.LEAGUE_STAGES]
        by_round.append(dict(round=number, m=len(rows), rr=rate(sum(num(m.r1) + num(m.r2) for m in rows),
                                                              sum(num(m.b1) + num(m.b2) for m in rows), 6),
                             first=rate(sum(num(m.r1) for m in rows), len(rows), 1, 0)))
    return dict(
        m=len(games), runs=runs, wickets=wickets, rr=rate(runs, balls, 6), rpw=rate(runs, wickets, 1, 1),
        sixes=sum(p["s6"] for p in book.players.values()), fours=sum(p["s4"] for p in book.players.values()),
        fifties=sum(num(p["f50"]) for p in book.players.values()),
        hundreds=sum(num(p["f100"]) for p in book.players.values()),
        first=rate(sum(num(m.r1) for m in games), len(games), 1, 0),
        bat_first=sum(m.winner == m.t1["id"] for m in decided), decided=len(decided),
        rounds=by_round, phases=_phase_totals(games), recorded=sum(bool(m.balls) for m in games),
        venues=_group(games, "venue"), pitches=_group(games, "pitch"))


def honours(session, tour):
    from models import TournamentHonour
    from services.tournament_awards import AWARDS, AWARD_LABEL
    order = {key: i for i, key in enumerate(AWARDS)}
    rows = session.query(TournamentHonour).filter_by(tournament_id=tour.id).all()
    return [dict(award=r.award, label=AWARD_LABEL.get(r.award, r.award).partition(" ")[2] or r.award,
                 team=r.team_name, tid=r.tournament_team_id, player=r.player_name, value=r.value)
            for r in sorted(rows, key=lambda r: order.get(r.award, 99))]


def leaders(book):
    """The headline board: who leads each of the races people ask about."""
    out = []
    people = list(book.players.values())
    for key, label, unit, reverse, ready in (
            ("r", "Most runs", "runs", True, lambda p: p["r"]),
            ("w", "Most wickets", "wkts", True, lambda p: p["w"]),
            ("mvp", "MVP race", "pts", True, lambda p: p["mvp"]),
            ("s6", "Most sixes", "sixes", True, lambda p: p["s6"]),
            ("sr", "Best strike rate", "SR", True, lambda p: p["sr"] and p["b"] >= max(1, book.min_bat)),
            ("econ", "Best economy", "econ", False, lambda p: p["bb"] and p["bb"] >= max(1, book.min_bowl))):
        pool = sorted((p for p in people if ready(p)), key=lambda p: p[key], reverse=reverse)[:3]
        if pool:
            out.append(dict(key=key, label=label, unit=unit, rows=[dict(_player(p), v=p[key]) for p in pool]))
    return out


# ── Stories: the findings the home screen opens with ─────────────────

def stories(book, head):
    out = []
    people = list(book.players.values())
    games = [m for m in book.matches if m.r1 is not None and m.r2 is not None and m.kind != "no_result"]

    def add(kind, title, value, unit, note, **link):
        out.append(dict(kind=kind, title=title, value=str(value), unit=unit, note=note, **link))

    champion = head.get("champion")
    if champion:
        add("champion", f"{champion['name']} are champions", "1st", "place", head["name"], team=champion["id"])
    runs = sorted((p for p in people if p["r"]), key=lambda p: -p["r"])
    if runs:
        top, gap = runs[0], runs[0]["r"] - (runs[1]["r"] if len(runs) > 1 else 0)
        rest = f"{gap} clear of {runs[1]['name']}." if len(runs) > 1 and gap else (
            f"Level with {runs[1]['name']}." if len(runs) > 1 else "")
        add("runs", f"{top['name']} leads the run-scorers", top["r"], "runs",
            f"{top['bi']} innings at a strike rate of {top['sr'] or 0:g}. {rest}".strip(), player=_player(top))
    wickets = sorted((p for p in people if p["w"]), key=lambda p: (-p["w"], p["rc"]))
    if wickets:
        top = wickets[0]
        add("wickets", f"{top['name']} has the most wickets", top["w"], "wickets",
            f"One every {top['bsr']:g} balls, going at {top['econ']:g} an over.", player=_player(top))
    knocks = [i for rows in book.bat_log.values() for i in rows]
    if knocks:
        best = max(knocks, key=lambda i: (i["r"], not i["out"], -i["b"]))
        add("knock", f"The highest score belongs to {best['name']}", f"{best['r']}{'' if best['out'] else '*'}",
            f"off {best['b']}", f"Against {best['opp']['name']}." if best["opp"] else "",
            match=best["match"].id, player=_player(book.players.get(best["key"], best)))
    stand = max(((s, m) for m in book.matches for s in m.stands if len(s.get("names") or ()) == 2), key=lambda x: (num(x[0].get("runs")), -num(x[0].get("balls"))), default=None)
    if stand and num(stand[0]["runs"]) >= 50:
        s, m = stand
        add("stand", f"{' and '.join(s['names'])} have the highest partnership", f"{num(s['runs'])}{'' if s.get('closed') else '*'}", f"off {num(s.get('balls'))}",
            f"For {s['team']}." if s.get("team") else "", match=m.id)
    chases = [m for m in games if m.winner and m.t2 and m.winner == m.t2["id"] and num(m.r2) > num(m.r1)]
    if chases:
        best = max(chases, key=lambda m: num(m.r2))
        add("chase", f"{best.t2['name']} pulled off the biggest chase",
            f"{num(best.r2)}/{num(best.w2)}", "chasing", best.result or "", match=best.id)
    defended = [m for m in games if m.winner and m.t1 and m.winner == m.t1["id"] and num(m.r1) > num(m.r2)]
    if defended:
        close = min(defended, key=lambda m: num(m.r1) - num(m.r2))
        margin = num(close.r1) - num(close.r2)
        if margin <= 10:
            add("close", f"{close.t1['name']} held on by {margin} run{'s' if margin != 1 else ''}", margin,
                "run" if margin == 1 else "runs", f"Against {close.t2['name']}." if close.t2 else "", match=close.id)
    streak = _streak(book)
    if streak and streak[1] >= 3:
        team = book.teams[streak[0]]
        add("streak", f"{team['name']} won {streak[1]} in a row", streak[1], "wins", "The longest winning run so far.",
            team=team["id"])
    sixes = sorted((p for p in people if p["s6"]), key=lambda p: -p["s6"])
    if sixes:
        top = sixes[0]
        add("sixes", f"{top['name']} clears the rope most often", top["s6"], "sixes",
            f"One every {rate(top['b'], top['s6'], 1, 1) or 0:g} balls faced.", player=_player(top))
    return out


def _streak(book):
    best, running = None, defaultdict(int)
    for match in book.matches:
        for team in (match.t1, match.t2):
            if not team:
                continue
            running[team["id"]] = running[team["id"]] + 1 if B.outcome(match, team) == "W" else 0
            if best is None or running[team["id"]] > best[1]:
                best = (team["id"], running[team["id"]])
    return best


# ── Player figures ───────────────────────────────────────────────────

def players(session, tour):
    """Every player with every metric. The app ranks, filters and plots these
    itself, so changing a board never waits for the network."""
    book = B.read(session, tour)
    return dict(metrics=B.metric_list(), min_bat=book.min_bat, min_bowl=book.min_bowl, min_phase=12,
                recorded=sum(bool(m.balls) for m in book.matches), matches=len(book.matches),
                players=[dict(p, craft=feats.craft(p.get("role"), p["b"], p["bb"])) for p in book.players.values()], innings=innings_boards(book), updated=int(book.built))


def _entry(row, **more):
    match = row["match"]
    return dict(key=row["key"], name=row["name"], team=row["team"], tid=row["tid"],
                opp=row["opp"]["short"] if row["opp"] else None, match=match.id, date=match.date,
                stage=stage(match.stage), **more)


def innings_boards(book, limit=25):
    """Boards that rank a single innings, spell, stand or team total."""
    knocks = [i for rows in book.bat_log.values() for i in rows]
    spells = [i for rows in book.bowl_log.values() for i in rows]
    bat = lambda i: _entry(i, r=i["r"], b=i["b"], no=not i["out"], s4=i["s4"], s6=i["s6"])
    out = [
        dict(key="scores", label="Highest scores", type="bat", rows=[bat(i) | dict(v=f"{i['r']}{'' if i['out'] else '*'}")
             for i in sorted(knocks, key=lambda i: (-i["r"], i["out"], i["b"]))[:limit] if i["r"]]),
        dict(key="figures", label="Best bowling figures", type="bowl", rows=[
            _entry(i, v=f"{i['w']}/{i['rc']}", w=i["w"], rc=i["rc"], o=overs(i["b"]))
            for i in sorted(spells, key=lambda i: (-i["w"], i["rc"]))[:limit] if i["w"]])]
    for mark, word in ((50, "fifties"), (100, "hundreds")):
        quick = sorted((i for i in knocks if type(i[f"to{mark}"]) is int and i[f"to{mark}"] > 0),
                       key=lambda i: (i[f"to{mark}"], -i["r"]))[:limit]
        out.append(dict(key=f"fast{mark}", label=f"Fastest {word}", type="bat",
                        rows=[bat(i) | dict(v=i[f"to{mark}"], unit="balls") for i in quick]))
    out.append(dict(key="sixes", label="Most sixes in an innings", type="bat", rows=[
        bat(i) | dict(v=i["s6"], unit="sixes") for i in sorted(knocks, key=lambda i: (-i["s6"], -i["r"]))[:limit] if i["s6"]]))
    out.append(dict(key="miserly", label="Most economical spells", type="bowl",
                    note="Spells of 12 balls or more.", rows=[
        _entry(i, v=f"{i['rc'] * 6 / i['b']:.2f}", unit="econ", w=i["w"], rc=i["rc"], o=overs(i["b"]))
        for i in sorted((i for i in spells if i["b"] >= 12), key=lambda i: (i["rc"] / i["b"], -i["w"]))[:limit]]))
    stands = [(s, m) for m in book.matches for s in m.stands if num(s.get("runs"))]
    stands.sort(key=lambda p: -num(p[0]["runs"]))
    out.append(dict(key="stands", label="Highest partnerships", type="stand", rows=[
        dict(v=num(s["runs"]), unit="runs", name=" & ".join(s.get("names") or []), team=s.get("team"),
             tid=(B.side_of(m, s.get("team")) or {}).get("id"), b=num(s.get("balls")), wicket=s.get("wicket"),
             no=not s.get("closed"), match=m.id, date=m.date, stage=stage(m.stage),
             opp=(B.other(m, B.side_of(m, s.get("team"))) or {}).get("short")) for s, m in stands[:limit]]))
    totals = []
    for m in book.matches:
        if m.kind == "no_result":
            continue
        for team, runs, wkts, balls, foe in ((m.t1, m.r1, m.w1, m.b1, m.t2), (m.t2, m.r2, m.w2, m.b2, m.t1)):
            if team and runs is not None:
                totals.append(dict(v=f"{num(runs)}/{num(wkts)}", r=num(runs), w=num(wkts), o=overs(balls) if balls else None,
                                   name=team["name"], team=None, tid=team["id"], opp=foe["short"] if foe else None,
                                   match=m.id, date=m.date, stage=stage(m.stage), won=m.winner == team["id"],
                                   chased=team is m.t2 and m.winner == team["id"]))
    out.append(dict(key="totals", label="Highest team totals", type="team", rows=sorted(totals, key=lambda t: -t["r"])[:limit]))
    out.append(dict(key="low", label="Lowest all-out totals", type="team",
                    rows=sorted((t for t in totals if t["w"] >= 10), key=lambda t: t["r"])[:limit]))
    out.append(dict(key="chases", label="Highest successful chases", type="team",
                    rows=sorted((t for t in totals if t["chased"]), key=lambda t: -t["r"])[:limit]))
    margins = []
    for m in book.matches:
        if not m.winner or not m.t1 or not m.t2 or m.r1 is None or m.r2 is None:
            continue
        first = m.winner == m.t1["id"]
        gap = num(m.r1) - num(m.r2)
        if first and gap > 0:
            winner, loser = m.t1, m.t2
            margins.append(dict(v=gap, unit="runs", name=winner["name"], team=None, tid=winner["id"], opp=loser["short"],
                                match=m.id, date=m.date, stage=stage(m.stage)))
    out.append(dict(key="margins", label="Biggest wins by runs", type="team", rows=sorted(margins, key=lambda t: -t["v"])[:limit]))
    out.append(dict(key="closest", label="Closest wins by runs", type="team", rows=sorted(margins, key=lambda t: t["v"])[:limit]))
    games, by_id = [], {m.id: m for m in book.matches}
    for m in book.matches:
        if m.kind != "no_result" and m.t1 and m.t2:
            games.append(feats.game(m.id, m.t1["name"], m.t2["name"], m.r1, m.r2, (book.teams.get(m.winner) or {}).get("name"), m.result, m.lines, m.stands, m.w1, m.w2))

    def row(r, unit):
        m = by_id.get(r["source"])
        side = m and B.side_of(m, r["team"] or r["name"])
        return dict(v=r["v"], unit=unit, name=r["name"], team=r["team"], tid=(side or {}).get("id"), opp=(B.other(m, side) or {}).get("short") if side else None,
                    note=r["note"], rank=r["rank"], match=r["source"], date=m.date if m else None, stage=stage(m.stage) if m else None)
    # What the lists above have already.
    for b in feats.boards(games, skip=("sixinn", "spell", "low", "bigruns", "closeruns")):
        out.append(dict(key=b["key"], label=b["label"], type=b["kind"], note=b["note"], group=b["group"], rows=[row(r, b["unit"]) for r in b["rows"][:limit]]))
    for b in out:
        b.setdefault("group", dict(bat="Batting", bowl="Bowling", stand="Partnerships").get(b["type"], "Teams"))
    order = ("Batting", "Bowling", "Partnerships", "Teams")
    return sorted((b for b in out if b["rows"]), key=lambda b: order.index(b["group"]))


def _log(row, kind):
    match = row["match"]
    out = dict(match=match.id, date=match.date, round=match.round, stage=stage(match.stage), res=row["res"],
               opp=_side(row["opp"]) if row["opp"] else None, venue=match.venue, pitch=match.pitch)
    if kind == "bat":
        out.update(r=row["r"], b=row["b"], s4=row["s4"], s6=row["s6"], out=row["out"])
    else:
        out.update(w=row["w"], rc=row["rc"], b=row["b"])
    return out


def _splits(book, key, choose):
    cells = {}
    for kind, log in (("bat", book.bat_log), ("bowl", book.bowl_log)):
        for row in log.get(key, ()):
            name = choose(row)
            if not name:
                continue
            cell = cells.setdefault(name, dict(name=name, ids=set(), r=0, b=0, out=0, hs=None, w=0, rc=0, bb=0))
            cell["ids"].add(row["match"].id)
            if kind == "bat":
                cell["r"] += row["r"]
                cell["b"] += row["b"]
                cell["out"] += row["out"]
                cell["hs"] = max(cell["hs"] or 0, row["r"])
            else:
                cell["w"] += row["w"]
                cell["rc"] += row["rc"]
                cell["bb"] += row["b"]
    for cell in cells.values():
        cell["m"] = len(cell.pop("ids"))
        cell.update(avg=rate(cell["r"], cell["out"]), sr=rate(cell["r"], cell["b"], 100),
                    econ=rate(cell["rc"], cell["bb"], 6))
    return sorted(cells.values(), key=lambda c: (-c["m"], c["name"]))


def _duels(book, key, side, limit=12):
    rows = []
    for (batter, bowler), duel in book.duels.items():
        if (batter if side == "bat" else bowler) != key or not duel["b"]:
            continue
        rival = book.players.get(bowler if side == "bat" else batter)
        if rival:
            rows.append(dict(duel, sr=rate(duel["r"], duel["b"], 100), rival=_player(rival)))
    return sorted(rows, key=lambda d: (-d["b"], -d["r"]))[:limit]


def player(session, tour, key):
    book = B.read(session, tour)
    row = book.players.get(key)
    if row is None:
        return None
    count = lambda table: sorted((dict(name=k, n=v) for k, v in table.get(key, {}).items()), key=lambda r: -r["n"])
    styles = [dict(name=name, r=c[0], b=c[1], out=c[2], sr=rate(c[0], c[1], 100), avg=rate(c[0], c[2]),
                   dots=rate(c[3], c[1], 100, 1)) for name, c in sorted(book.styles.get(key, {}).items())]
    from services.stats_hub import records
    from services.stats_hub.facts import slug
    return dict(
        slug=slug(row["name"]),
        player=row, bat=[_log(i, "bat") for i in book.bat_log.get(key, ())],
        bowl=[_log(i, "bowl") for i in book.bowl_log.get(key, ())],
        exits=count(book.exits), takes=count(book.takes), styles=styles,
        faced=_duels(book, key, "bat"), bowled=_duels(book, key, "bowl"),
        opponents=_splits(book, key, lambda r: r["opp"] and r["opp"]["name"]),
        venues=_splits(book, key, lambda r: r["match"].venue),
        pitches=_splits(book, key, lambda r: r["match"].pitch),
        results=_splits(book, key, lambda r: {"W": "In wins", "L": "In defeats"}.get(r["res"])),
        career=records.career(session, tour, row))


def duel(session, tour, left, right):
    """What two players have done to each other, both ways round."""
    book = B.read(session, tour)
    if left not in book.players or right not in book.players:
        return None
    out = []
    for batter, bowler in ((left, right), (right, left)):
        found = book.duels.get((batter, bowler))
        if found and found["b"]:
            out.append(dict(found, sr=rate(found["r"], found["b"], 100), batter=batter, bowler=bowler))
    return dict(duels=out, recorded=any(m.balls for m in book.matches))


# ── Team ─────────────────────────────────────────────────────────────

def _record(games, team):
    marks = [B.outcome(m, team) for m in games]
    return dict(m=len(games), w=marks.count("W"), l=marks.count("L"), t=marks.count("T"), nr=marks.count("NR"))


def team(session, tour, team_id):
    from services import tournament_webapp as tw
    book = B.read(session, tour)
    side = book.teams.get(team_id)
    if side is None:
        return None
    games = [m for m in book.matches if side in (m.t1, m.t2)]
    played = [m for m in games if m.kind != "no_result" and m.r1 is not None]
    first, second = [m for m in played if m.t1 is side], [m for m in played if m.t2 is side]
    scored = [(num(m.r1), num(m.b1)) for m in first] + [(num(m.r2), num(m.b2)) for m in second if m.r2 is not None]
    allowed = [(num(m.r2), num(m.b2)) for m in first if m.r2 is not None] + [(num(m.r1), num(m.b1)) for m in second]
    runs, given = [r for r, _ in scored], [r for r, _ in allowed]
    average = lambda values: rate(sum(values), len(values), 1, 0)
    rivals = []
    for foe in book.teams.values():
        met = [m for m in games if foe in (m.t1, m.t2) and foe is not side]
        if met:
            rivals.append(dict(_side(foe), **_record(met, side)))
    squad = tw.team_roster(session, tour, team_id) or []
    mine = [p for p in book.players.values() if p["tid"] == team_id]
    known = {norm(p["name"]): p for p in mine}
    roster = []
    for person in squad:
        seen = known.get(norm(person["name"]), {})
        roster.append(dict(name=person["name"], role=person["role"], ovr=person["rating"],
                           overseas=bool(person["overseas"]), key=seen.get("key"), pid=seen.get("pid"),
                           face=seen.get("face", False), m=seen.get("m", 0), r=seen.get("r", 0), w=seen.get("w", 0)))
    if not roster:
        roster = [dict(_player(p), ovr=p.get("ovr"), overseas=False, m=p["m"], r=p["r"], w=p["w"])
                  for p in sorted(mine, key=lambda p: -p["mvp"])]
    name = norm(side["name"])
    from models import TournamentTeam
    from services import club_coaches, home_ground
    from services.stats_hub import club
    entry = session.get(TournamentTeam, team_id)
    stands = club.progress(session, tour, entry)
    return dict(
        room=club.room(session, tour, entry), ground=home_ground.view(session, tour, entry), staff=club_coaches.staff(session, tour, entry), stands={k: stands[k] for k in ("place", "of", "group", "points", "need", "mark", "left")},
        team=dict(_side(side), manager=side["manager"], stadium=side["stadium"]),
        record=_record(games, side), batting_first=_record(first, side), chasing=_record(second, side),
        form=[dict(res=B.outcome(m, side), match=m.id) for m in games[-8:]],
        scoring=dict(avg=average(runs), high=max(runs, default=None), low=min(runs, default=None),
                     against=average(given), rr=rate(sum(runs), sum(b for _, b in scored), 6),
                     conceded=rate(sum(given), sum(b for _, b in allowed), 6), first=average([num(m.r1) for m in first])),
        phases=dict(bat=_phase_totals(played, lambda b: norm(b.get("team")) == name),
                    bowl=_phase_totals([m for m in played if side in (m.t1, m.t2)], lambda b: norm(b.get("opponent")) == name)),
        batters=[dict(_player(p), v=p["r"], sr=p["sr"], avg=p["avg"]) for p in sorted(mine, key=lambda p: -p["r"]) if p["r"]][:6],
        bowlers=[dict(_player(p), v=p["w"], econ=p["econ"], bf=p["bf"]) for p in sorted(mine, key=lambda p: (-p["w"], p["rc"])) if p["w"]][:6],
        rivals=sorted(rivals, key=lambda r: (-r["m"], r["name"])), venues=_team_places(games, side),
        roster=roster, results=[_result(m) for m in reversed(games)])


def _team_places(games, side):
    groups = defaultdict(list)
    for match in games:
        if match.venue:
            groups[match.venue].append(match)
    return sorted((dict(name=n, **_record(rows, side)) for n, rows in groups.items()), key=lambda r: (-r["m"], r["name"]))


# ── Match ────────────────────────────────────────────────────────────

BAT_FIELDS = ("name", "runs", "balls", "fours", "sixes", "out", "how_out", "sr", "impact")
BOWL_FIELDS = ("name", "overs", "maidens", "runs", "wickets", "econ", "impact")


def _progress(match):
    """Runs, wickets and balls after each over of each innings."""
    unit = 5 if match.ball_format == "The100" else 6
    out = []
    for number in sorted({num(b.get("innings")) for b in match.balls}):
        total = wickets = legal = 0
        ends, falls = [], []
        balls = [b for b in match.balls if num(b.get("innings")) == number]
        for ball in balls:
            place = legal // unit
            while len(ends) <= place:
                ends.append(dict(r=0, w=0, t=total, wt=wickets))
            total += num(ball.get("team_runs"))
            legal += int(bool(ball.get("legal")))
            ends[place]["r"] += num(ball.get("team_runs"))
            if ball.get("wicket"):
                wickets += 1
                ends[place]["w"] += 1
                falls.append(dict(n=wickets, r=total, o=f"{legal // unit}.{legal % unit}",
                                  who=ball.get("dismissed_batter") or ball.get("batter"),
                                  how=B.dismissal(ball.get("how")), bowler=ball.get("bowler") if ball.get("bowler_wicket") else None,
                                  fielder=ball.get("fielder")))
            ends[place].update(t=total, wt=wickets)
        stands = [dict(names=s.get("names") or [], r=num(s.get("runs")), b=num(s.get("balls")), wicket=s.get("wicket"),
                       parts=s.get("contributions") or {}, no=not s.get("closed"))
                  for s in match.stands if num(s.get("innings")) == number]
        out.append(dict(number=number, team=balls[0].get("team"), overs=ends, falls=falls, stands=stands))
    return dict(unit=unit, innings=out) if out else None


def _chance(session, tour, fixture_id):
    """The estimated win chance of the side batting first, before the match and after each over."""
    from services.stats_hub import facts
    first = next((s for s in facts.read(session, tour).sides if s.match.id == fixture_id and s.first), None)
    balls = [b for b in (first.balls + first.other.balls if first else ()) if b.p1 is not None and b.over is not None]
    if not balls:
        return None
    ends = {}
    for b in balls:
        ends[b.innings, b.over] = 100 * (b.p1 if b.side is first else 1 - b.p1)
    return dict(team=first.team["name"], other=first.opp["name"], points=[["Start", round(100 * balls[0].p0)], *([f"{'1st' if i == 1 else '2nd'} inns, over {o}", round(v)] for (i, o), v in ends.items())])


def match(session, tour, fixture_id):
    from models import TournamentMatch
    from services import tournament_webapp as tw
    book = B.read(session, tour)
    found = next((m for m in book.matches if m.id == fixture_id), None)
    if found is None:
        fx = session.get(TournamentMatch, fixture_id)
        if fx is None or fx.tournament_id != tour.id:
            return None
        from services import league_schedule_service as schedule
        locked = not schedule.split_open_round(session, tour.id, [fx])[0]
        head = dict(tw._fixture(fx, {}, None, locked), t1=_side(book.teams.get(fx.team1_id), fx.slot1_label),
                    t2=_side(book.teams.get(fx.team2_id), fx.slot2_label))
        for key in ("team1", "team2", "slot1_label", "slot2_label"):
            head.pop(key, None)
        running = [m for m in live(session, [tour.id])["matches"] if fx.match_id and m["id"] == fx.match_id]
        meetings = [m for m in book.matches if {t["id"] for t in (m.t1, m.t2) if t} == {fx.team1_id, fx.team2_id}]
        return dict(head=head, live=running[0] if running else None, innings=[], progress=None,
                    meetings=[_result(m) for m in reversed(meetings)])
    card = tw.fixture_scorecard(session, tour, fixture_id)
    keys = {(norm(l.get("name")), norm(l.get("team_name"))): B.player_key(l) for l in found.lines}
    innings = []
    for inn in card.get("innings") or []:
        batting_team, fielding = norm(inn.get("bat_team")), None
        for side in (found.t1, found.t2):
            if side and norm(side["name"]) != batting_team:
                fielding = norm(side["name"])
        link = lambda row, team_name: keys.get((norm(row.get("name")), team_name))
        innings.append(dict(
            number=inn.get("number"), team=inn.get("bat_team"), runs=inn.get("runs"), wickets=inn.get("wickets"),
            overs=inn.get("overs"), extras=inn.get("extras"),
            batting=[dict({k: r.get(k) for k in BAT_FIELDS}, key=link(r, batting_team)) for r in inn.get("batting") or []],
            bowling=[dict({k: r.get(k) for k in BOWL_FIELDS}, key=link(r, fielding)) for r in inn.get("bowling") or []]))
    from services.stats_hub import media
    return dict(head=_result(found), innings=innings, summary_only=bool(card.get("summary_only")),
                potm=dict(name=found.potm.get("name"), team=found.potm.get("team")) if found.potm else None,
                progress=_progress(found), chance=_chance(session, tour, found.id), phases=dict(
                    first=_phase_totals([found], lambda b: num(b.get("innings")) == 1),
                    second=_phase_totals([found], lambda b: num(b.get("innings")) == 2)),
                cards=media.match_cards(session, found.match_id), live=None)


# ── Guide ────────────────────────────────────────────────────────────

def guide(session, tour):
    """How this tournament works, read from its own settings."""
    from services import double_chance, qualification, standings, tournament_mvp, tournament_service as TS
    overseas = TS.tournament_overseas_rule(session, tour) if TS.tournament_kind(tour) == TS.KIND_CHALLENGE else None
    knockouts = {
        "top4_sf": "The top four play two semi-finals: 1st v 4th and 2nd v 3rd. The winners meet in the final.",
        "ipl_playoffs": "1st and 2nd meet in Qualifier 1, and the winner goes straight to the final. 3rd and 4th play the "
                        "Eliminator. Its winner plays the loser of Qualifier 1 in Qualifier 2 for the other place.",
        double_chance.TYPE: double_chance.WORDS,
        "groups_top2_sf": "The top two of each group reach the semi-finals.",
        "groups_top4_qf": "The top four of each group reach the quarter-finals."}
    layouts = {"single_rr": "Every team plays every other team once.",
               "double_rr": "Every team plays every other team twice, home and away.",
               "one_half_rr": "Every team plays every other team once, then part of a second round.",
               "cross_group_rr": "Two groups: once against your own group, twice against the other.",
               "groups": "Teams are split into groups and play everyone in their group."}
    commands = []
    try:
        base = TS.start_command(session, tour) if TS.tournament_kind(tour) == TS.KIND_CHALLENGE else "lptour"
        if base:
            commands.append(dict(cmd=f"/{base}", text="Start your tournament match"))
        if TS.tournament_kind(tour) == TS.KIND_CHALLENGE:
            commands += [dict(cmd=cmd, text=label) for _view, cmd, label in TS.view_commands(session, tour)]
    except Exception:
        logger.exception("commands for tournament %s are unavailable", tour.id)
    spots = qualification.spots_for(tour)
    return dict(
        name=tour.name, overs=tour.overs, layout=layouts.get(tour.league_format or "single_rr"),
        points=dict(win=num(tour.points_win), tie=num(tour.points_tie), loss=num(tour.points_loss), nr=num(tour.points_no_result)),
        tiebreak=standings.TIEBREAK_LABEL.get(tour.tiebreak or "nrr"), spots=spots,
        knockout=knockouts.get(tour.knockout_type or "") or (f"The top {spots} reach the knockouts." if spots else None),
        squad=[line for line in (overseas.description if overseas else None, TS.rating_rule_line(tour)) if line],
        injuries=bool(tour.injuries_enabled), min_bat=num(tour.min_balls_for_sr), min_bowl=num(tour.min_balls_for_econ),
        mvp=dict(four=tournament_mvp.FOUR_POINTS, six=tournament_mvp.SIX_POINTS, wicket=tournament_mvp.WICKET_POINTS,
                 fifty=tournament_mvp.FIFTY_BONUS, hundred=tournament_mvp.HUNDRED_BONUS,
                 three=tournament_mvp.THREE_FOR_BONUS, five=tournament_mvp.FIVE_FOR_BONUS,
                 win=tournament_mvp.WIN_BONUS, tie=tournament_mvp.TIE_BONUS, potm=tournament_mvp.POTM_BONUS,
                 economy=tournament_mvp.ECONOMY_BASELINE, sr=[tournament_mvp.SR_BONUS_GOOD, tournament_mvp.SR_BONUS_HIGH]),
        commands=commands)


def home(session):
    """The opening screen: what is on, what just happened, and the news."""
    from services import player_art
    from services.stats_hub import seasons
    tours, art = tournaments(session), player_art.index(session)
    return dict(tournaments=tours, art_credit=art.credit if art else "", leagues=seasons.leagues(session, tours), live=dict(matches=live(session, [t["id"] for t in tours if t["status"] != "completed"])["matches"]),
                news=news(session, 6), now=int(time.time()))
