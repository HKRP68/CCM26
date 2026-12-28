"""What every coach has done: matches in charge, results, the department, and the cost.

Nothing is stored. ``club_coaches.fold`` knows who was in the staff at each
match, and the figures of a department come from the scorecards in ``book``:
the runs for a Batting Coach, the wickets of the fast bowlers for a Pace Coach.
A match counts for a coach when he was in the staff as it was finished.
"""
from types import SimpleNamespace

from services import club_coaches as C
from services.stats_hub import book as B
from services.stats_hub.book import num, rate

LEFT = {"go": "let go", "angry": "left unpaid", "replaced": "replaced", "taken": "went to another club"}
KINDS = [dict(key=key, name=name) for key, (name, _about) in C.KINDS.items()]


def _jobs(w):
    """``{coach id: [(club, his work there)]}``, the first club first. A signing a taken back result undid is no job."""
    out = {}
    for club in w.clubs.values():
        for coach_id, job in club.work.items():
            if job.games or job.left is None:
                out.setdefault(coach_id, []).append((club, job))
    for jobs in out.values():
        jobs.sort(key=lambda j: j[1].since)
    return out


def _record(games):
    won, lost, none = (sum(test(g) for g in games) for test in (lambda g: g.res > 0, lambda g: g.res < 0, lambda g: getattr(g, "nr", False)))
    home = [g for g in games if g.home]
    return dict(m=len(games), w=won, l=lost, t=len(games) - won - lost - none, nr=none, pct=rate(won, len(games) - none, 100, 0),
                home_w=sum(g.res > 0 for g in home), home_m=len(home), playoff_w=sum(g.res > 0 for g in games if g.playoff), titles=sum(g.final and g.res > 0 for g in games))


def _streak(games):
    best = now = 0
    for g in games:
        now = now + 1 if g.res > 0 else 0
        best = max(best, now)
    return best


def _many(n, one, many=None):
    return f"{n} {one if n == 1 else many or one + 's'}"


# ── His department ───────────────────────────────────────────────────

def _spinners(session, book):
    """The squad players a Spin Coach helps: the same test as in the match."""
    from engine.approach_modifiers import is_spin
    from models import ChallengePlayer
    from services.cipl_match import approach_bowling_type
    from services.xi_rules import challenge_player_details
    ids = {line.get("roster_id") for m in book.matches for line in m.lines if line.get("bowled")} - {None}
    return {p.id for p in session.query(ChallengePlayer).filter(ChallengePlayer.id.in_(ids or {0})) if is_spin(approach_bowling_type(challenge_player_details(p)))}


def _match_figures(book, spinners):
    """``{(match id, team id): runs, balls, and wickets, runs, balls of each kind of bowler, catches}``."""
    out = {}
    for m in book.matches:
        if m.kind == "no_result" or m.r1 is None:
            continue
        for side, runs, balls in ((m.t1, m.r1, m.b1), (m.t2, m.r2, m.b2)):
            if side is None:
                continue
            row = dict(r=runs, b=num(balls), pace=[0, 0, 0], spin=[0, 0, 0], bowled=False, ct=None)
            for line in m.lines:
                if line.get("bowled") and B.norm(line.get("team_name")) == B.norm(side["name"]):
                    kind, row["bowled"] = row["spin" if line.get("roster_id") in spinners else "pace"], True
                    for n, key in enumerate(("bowl_wickets", "bowl_runs", "bowl_balls")):
                        kind[n] += num(line.get(key))
            if m.balls:
                row["ct"] = sum(num(c.get(k)) for c in m.fielding if B.norm(c.get("team")) == B.norm(side["name"])
                                for k in ("catches", "keeper_catches", "stumpings", "direct_runouts", "assisted_runouts", "unclassified_runouts"))
            out[m.id, side["id"]] = row
    return out


def _department(kind, played, figures):
    """``{value, unit, line, sort}`` for his own kind of work, or None without the figures. ``played``: ``[(team id, game)]``."""
    games = [g for _team, g in played]
    rows = [figures[g.id, team] for team, g in played if (g.id, team) in figures]
    if kind == "head":
        best, r = _streak(games), _record(games)
        return dict(value=best, unit="Best run", line=f"Won {r['w']} of {r['m']}, {best} in a row at best", sort=r["w"] + (r["pct"] or 0) / 1000) if games else None
    if kind == "mental":
        after = [b for a, b in zip(games, games[1:]) if a.res < 0]
        back = sum(g.res > 0 for g in after)
        return dict(value=f"{back}/{len(after)}", unit="After a loss", line=f"Won {back} of the {len(after)} matches after a defeat", sort=back / len(after)) if after else None
    if kind == "bat":
        rows = [r for r in rows if r["r"] is not None and r["b"]]
        if not rows:
            return None
        total, average = rate(sum(r["r"] for r in rows), sum(r["b"] for r in rows), 6), rate(sum(r["r"] for r in rows), len(rows), 1, 0)
        return dict(value=f"{total:.2f}", unit="Run rate", line=f"{average:g} runs a match, {total:.2f} an over", sort=total)
    if kind == "field":
        rows = [r["ct"] for r in rows if r["ct"] is not None]
        if not rows:
            return None
        each = rate(sum(rows), len(rows), 1, 1)
        return dict(value=each, unit="A match", line=f"{_many(sum(rows), 'catch, stumping or run out', 'catches, stumpings and run outs')}, {each:g} a match", sort=each)
    rows = [r[kind] for r in rows if r["bowled"]]
    wickets, runs, balls = (sum(r[n] for r in rows) for n in range(3))
    if not balls:
        return None
    who = "the spinners" if kind == "spin" else "the fast bowlers"
    return dict(value=wickets, unit="Wkts", line=f"{_many(wickets, 'wicket')} by {who}, {rate(runs, balls, 6):.2f} runs an over", sort=wickets / len(rows))


# ── The pages ────────────────────────────────────────────────────────

def _row(coach, jobs, figures):
    games = sorted(((club.team.id, g) for club, job in jobs for g in job.games), key=lambda x: (x[1].at, x[1].id))
    now = next((club.team.id for club, job in jobs if job.left is None), None)
    price, fees = (sum(getattr(job, k) for _club, job in jobs) for k in ("price", "fees"))
    record = _record([g for _team, g in games])
    return dict(id=coach.id, name=coach.name, kind=coach.kind, about=C.KINDS[coach.kind][0], stars=coach.stars, team=now, clubs=[club.team.id for club, _job in jobs],
                **record, form=["W" if g.res > 0 else "L" if g.res < 0 else "N" if getattr(g, "nr", False) else "T" for _team, g in games[-5:]],
                price=price, fees=fees, a_win=round((price + fees) / record["w"]) if record["w"] else None, did=_department(coach.kind, games, figures))


def _order(r):
    return -r["w"], -(r["pct"] or 0), -r["titles"], r["name"]


def _figures(session, tour):
    book = B.read(session, tour)
    return _match_figures(book, _spinners(session, book))


def table(session, tour):
    """Every coach who has had a club here, most wins first, or None where clubs have no coaches."""
    w = C.world(session, tour.id) if tour is not None else None
    if w is None:
        return None
    figures = _figures(session, tour)
    rows = sorted((_row(w.coaches[i], jobs, figures) for i, jobs in _jobs(w).items()), key=_order)
    return dict(kinds=KINDS, coaches=rows, ever=_ever(session, tour))


def _seasons(session, tour):
    """The league's tournaments that may be shown, the latest first; only this one when it isn't in a league."""
    from models import LeagueSeason, Tournament
    from services import league_season_service as seasons
    season = seasons.season_for_tournament(session, tour.id)
    if season is None:
        return [tour]
    ids = [s.tournament_id for s in session.query(LeagueSeason).filter_by(series_id=season.series_id).order_by(LeagueSeason.season_no.desc()) if s.tournament_id]
    shown = {t.id: t for t in B.visible_query(session).filter(Tournament.id.in_(ids))}
    return [shown[i] for i in ids if i in shown]


def _worlds(session, tour):
    return [(t, w) for t in _seasons(session, tour) if (w := C.world(session, t.id)) is not None]


def _ever(session, tour):
    """The same coaches over every season of the league, by name; None when only one season had coaches."""
    worlds, men = _worlds(session, tour), {}
    if len(worlds) < 2:
        return None
    for t, w in worlds:
        for i, jobs in _jobs(w).items():
            coach = w.coaches[i]
            man = men.setdefault((coach.name, coach.kind), SimpleNamespace(coach=coach, games=[], seasons=0, here=None))
            man.games += [g for _club, job in jobs for g in job.games]
            man.seasons += 1
            man.here = coach.id if t.id == tour.id else man.here
    return sorted((dict(id=m.here, name=m.coach.name, kind=m.coach.kind, about=C.KINDS[m.coach.kind][0], stars=m.coach.stars, seasons=m.seasons, **_record(m.games)) for m in men.values()), key=_order)


def one(session, tour, coach_id):
    """One coach: his figures, each club, the club without him, his matches and his other seasons."""
    w = C.world(session, tour.id) if tour is not None else None
    coach = w.coaches.get(int(coach_id)) if w else None
    if coach is None:
        return None
    jobs = _jobs(w).get(coach.id, [])
    book = B.read(session, tour)
    games = {m.id: m for m in book.matches}
    out = _row(coach, jobs, _match_figures(book, _spinners(session, book)))
    out["spells"], matches = [], []
    for club, job in jobs:
        his = {g.id for g in job.games}
        rest = [g for g in club.played if g.id not in his]
        out["spells"].append(dict(team=club.team.id, **_record(job.games), price=job.price, fees=job.fees, left=LEFT.get(job.left), without=_record(rest) if rest else None))
        for g in job.games:
            m = games.get(g.id)
            foe = B.other(m, book.teams.get(club.team.id)) if m else None
            matches.append((g.at, g.id, dict(match=g.id, team=club.team.id, home=g.home, res="W" if g.res > 0 else "L" if g.res < 0 else "N" if getattr(g, "nr", False) else "T",
                                no=m.no if m else None, vs=foe["name"] if foe else None, result=m.result if m else None)))
    out["matches"], out["seasons"] = [row for _at, _id, row in sorted(matches, key=lambda x: x[:2], reverse=True)], []
    for t, then in _worlds(session, tour):
        same = next((c for c in then.coaches.values() if (c.name, c.kind) == (coach.name, coach.kind)), None)
        was = _jobs(then).get(same.id, []) if same else []
        if was:
            out["seasons"].append(dict(tid=t.id, id=same.id, name=t.name, clubs=[club.team.name for club, _job in was], **_record([g for _club, job in was for g in job.games])))
    return out
