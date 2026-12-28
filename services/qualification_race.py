"""Read-only, stage-scoped qualification race. Never modifies tournament data.

Unknown future scorecards are adversarial ties, not zero-NRR predictions.
Points-only proofs are valid only when points is the first ranking criterion.
"""
from collections import Counter
from hashlib import sha256
import json
from datetime import datetime, timezone
from itertools import product
from types import SimpleNamespace
from functools import lru_cache

from services import double_chance, standings

OUTCOMES = ("team1", "team2", "tie", "no_result")
EXACT_LIMIT = 7
SECOND_CHANCE = "Top 4, may lose once"


def awards(points):
    w, t, l, n = points
    return ((w, l), (l, w), (t, t), (n, n))


@lru_cache(maxsize=512)
def _solve(base, fixtures, points, selected, cutoff, fixed=(), scope=()):
    """Return conservative best/worst rank and guaranteed win count.

    Each fixture is one joint outcome; equal points are unresolved. Cache
    immutable input values, including corrections and points adjustments.
    """
    totals = dict(base)
    choices = dict(fixed)
    deltas = awards(points)
    options = [(fid, a, b, (choices[fid],) if fid in choices else range(4))
               for fid, a, b in fixtures]
    if len(options) <= EXACT_LIMIT:
        best, worst = len(totals), 1
        by_wins = {}
        for combination in product(*(o[3] for o in options)):
            p = totals.copy()
            wins = 0
            for (_, a, b, _), result in zip(options, combination):
                da, db = deltas[result]
                p[a] += da
                p[b] += db
                wins += (result == 0 and a == selected) or (result == 1 and b == selected)
            lo = 1 + sum(v > p[selected] for k, v in p.items() if k != selected)
            hi = 1 + sum(v >= p[selected] for k, v in p.items() if k != selected)
            best, worst = min(best, lo), max(worst, hi)
            by_wins[wins] = max(by_wins.get(wins, 0), hi)
        guaranteed = next((w for w in sorted(by_wins)
                           if all(r <= cutoff for n, r in by_wins.items() if n >= w)), None)
        return best, worst, guaranteed, "enumerated points"
    low, high = totals.copy(), totals.copy()
    own = 0
    for _, a, b, results in options:
        for i, t in enumerate((a, b)):
            low[t] += min(deltas[r][i] for r in results)
            high[t] += max(deltas[r][i] for r in results)
        own += selected in (a, b)
    best = 1 + sum(v > high[selected] for k, v in low.items() if k != selected)
    worst = 1 + sum(v >= low[selected] for k, v in high.items() if k != selected)
    guaranteed = None
    if not fixed and points[0] >= max(points):
        # Even with all rivals taking their independent maximum, and the
        # remaining own matches paying the minimum, this many wins suffice.
        minimum = min(points)
        for w in range(own + 1):
            p = totals[selected] + w * points[0] + (own - w) * minimum
            if 1 + sum(v >= p for k, v in high.items() if k != selected) <= cutoff:
                guaranteed = w
                break
    return best, worst, guaranteed, "safe point bounds"


def _conditional_bounds(base, fixtures, points, selected):
    """Fast large-schedule bounds, adjusting both sides of one fixture."""
    low, high = dict(base), dict(base)
    delta = awards(points)
    mins = tuple(min(row[i] for row in delta) for i in range(2))
    maxs = tuple(max(row[i] for row in delta) for i in range(2))
    for _, a, b in fixtures:
        for i, t in enumerate((a,b)):
            low[t] += mins[i]
            high[t] += maxs[i]
    out = {}
    for fid, a, b in fixtures:
        result = []
        for award in delta:
            lo, hi = low.copy(), high.copy()
            for i, t in enumerate((a,b)):
                lo[t] += award[i] - mins[i]
                hi[t] += award[i] - maxs[i]
            result.append((1 + sum(v > hi[selected] for t,v in lo.items() if t != selected),
                           1 + sum(v >= lo[selected] for t,v in hi.items() if t != selected)))
        out[fid] = result
    return out


def _status(best, worst, wins, cutoff):
    if worst <= cutoff:
        return "Qualified"
    if best > cutoff:
        return "Eliminated"
    if wins is not None:
        return "Controls own fate"
    return "Still open"


def _cutoffs(session, tour, stage):
    from services import qualification, tournament_studio as studio
    if stage is None:
        spots = qualification.spots_for(tour)
        result = [("Playoffs", spots)] if spots else []
        if tour.knockout_type == "ipl_playoffs":
            result.append(("Qualifier 1", 2))
        if tour.knockout_type == double_chance.TYPE:
            result.append((SECOND_CHANCE, double_chance.TWICE))
        return result
    successor = next((s for s in studio.stages(session, tour.id)
                      if s.position == stage.position + 1), None)
    if successor is None:
        return []
    q = stage.config.get("qualification", {})
    if any(key in q for key in ("per_group", "best_runners_up", "wildcards", "best_remaining")):
        return []
    spots = q.get("overall", successor.config["teams"])
    if type(spots) is not int or spots != successor.config["teams"] or spots <= 0:
        return []
    result = [(successor.name, spots)]
    if successor.config["format"] == "ipl":
        result.append(("Qualifier 1", 2))
    return result


def snapshot(session, tour):
    """Read official rows, all confirmed league fixtures (including locked rounds)."""
    from models import TournamentMatch
    from services import tournament_service as ts, tournament_studio as studio
    stage = studio.current_table_stage(session, tour.id)
    if stage is None and studio.is_enabled(session, tour.id):
        return {"available": False, "reason": "No published standings stage."}
    rows = ts.points_table(session, tour.id, stage=stage)
    cutoffs = _cutoffs(session, tour, stage)
    if stage is not None:
        query = studio.match_query(session, stage)
        points = studio._points(stage)
        rules = stage.config.get("tiebreak_order") or []
        kind = stage.config.get("tiebreak", "nrr_wins_h2h")
        supported = (not rules or rules[0] == "points") and (bool(rules) or kind != "percentage")
    else:
        query = session.query(TournamentMatch).filter_by(tournament_id=tour.id)
        points = tuple(int(v or 0) for v in (tour.points_win, tour.points_tie,
                                            tour.points_loss, tour.points_no_result))
        supported = bool(tour.schedule_generated) and tour.knockout_type not in (
            "groups_top2_sf", "groups_top4_qf", "custom", "pure_knockout")
        supported = supported and not ts.uses_separate_group_tables(tour)
    matches = query.filter(TournamentMatch.stage.in_(("league", "group"))).order_by(
        TournamentMatch.match_no, TournamentMatch.id).all()
    ids = {r.id for r in rows}
    pending = [f for f in matches if f.status != "completed"]
    valid = all(f.team1_id in ids and f.team2_id in ids and f.team1_id != f.team2_id
                and f.status in ("scheduled", "live") for f in pending)
    supported = supported and valid and bool(matches) and bool(cutoffs)
    remaining = Counter(t for f in pending for t in (f.team1_id, f.team2_id))
    base = tuple(sorted((r.id, r.points or 0) for r in rows))
    fixtures = tuple((f.id, f.team1_id, f.team2_id) for f in pending)
    table = [dict(id=r.id, name=r.name, short_name=r.short_name or r.name,
                  rank=i, played=r.played or 0, won=r.won or 0, lost=r.lost or 0,
                  tied=r.tied or 0, no_result=r.no_result or 0, points=r.points or 0,
                  nrr=standings.nrr(r), remaining=remaining[r.id],
                  max_points=(r.points or 0) + remaining[r.id] * max(points) if valid else None)
             for i, r in enumerate(rows, 1)]
    # Published seeds, rather than a prediction, settle the receiving stage.
    published = {}
    if stage is not None:
        successor = next((s for s in studio.stages(session, tour.id)
                          if s.position == stage.position + 1), None)
        if successor and successor.state in ("active", "completed", "archived"):
            members = studio._members(session, successor)
            if members:
                published[successor.name] = {m.team_id for m in members}
                if successor.config["format"] == "ipl":
                    published["Qualifier 1"] = {m.team_id for m in members if m.seed <= 2}
    elif tour.knockout_generated:
        # Use the actual published bracket, not a guessed seed order.
        bracket = session.query(TournamentMatch).filter_by(tournament_id=tour.id).filter(
            TournamentMatch.stage.notin_(("league", "group"))).all()
        entrants = {tid for f in bracket for tid in (f.team1_id, f.team2_id) if tid in ids}
        if cutoffs and entrants:
            published[cutoffs[0][0]] = entrants
        q1 = {tid for f in bracket if f.stage == "qualifier1"
              for tid in (f.team1_id, f.team2_id) if tid in ids}
        if len(q1) == 2:
            published["Qualifier 1"] = q1
        two = {tid for f in bracket if f.stage in ("qualifier_1", "qualifier_2")
               for tid in (f.team1_id, f.team2_id) if tid in ids}
        if len(two) == double_chance.TWICE:
            published[SECOND_CHANCE] = two
        supported = False
    # Reconstruct the state just before the latest recorded result, not a
    # historical probability log. Do not invent ordering for imported results.
    records = tuple(sorted((r["id"],r["won"],r["lost"],r["tied"],r["no_result"]) for r in table))
    completed = [f for f in matches if f.status == "completed"]
    previous = None
    if supported and completed and all(f.completed_at is not None for f in completed):
        ordered = sorted(completed, key=lambda f:f.completed_at, reverse=True)
        last = ordered[0]
        if (len(ordered)==1 or last.completed_at != ordered[1].completed_at) and {
                last.team1_id,last.team2_id} <= ids:
            delta = standings.tally([(r["id"],r["name"],0) for r in table], [last],
                                    *points, quota=int(tour.overs or 0) * 6)
            previous = dict(match_no=last.match_no,
                base=tuple((tid,v-delta[tid].points) for tid,v in base),
                fixtures=tuple(sorted((*fixtures,(last.id,last.team1_id,last.team2_id)))),
                records=tuple((tid,w-delta[tid].won,l-delta[tid].lost,
                               t-delta[tid].tied,n-delta[tid].no_result)
                              for tid,w,l,t,n in records))
    revision = sha256(json.dumps([
        tour.id, stage.id if stage else None, stage.source_revision if stage else None,
        stage.config if stage else getattr(tour, "tiebreak", None), points,
        [(r.id, r.points, r.won, r.runs_for, r.balls_for, r.runs_against, r.balls_against)
         for r in rows],
        [(f.id, f.team1_id, f.team2_id, "open" if f.status != "completed" else "completed",
          f.winner_team_id, f.result_type, f.inn1_runs, f.inn1_balls, f.inn2_runs, f.inn2_balls,
          getattr(f, "inn1_wickets", None), getattr(f, "inn2_wickets", None))
         for f in matches]
    ], sort_keys=True, default=str).encode()).hexdigest()
    return dict(available=True, supported=supported, tournament_id=tour.id,
                revision=revision,
                name=tour.name, stage_id=stage.id if stage else None,
                stage=stage.name if stage else "League", cutoffs=cutoffs, table=table,
                quota=int(tour.overs or 0) * 6,
                base=base, fixtures=fixtures, points=points, published=published,
                forecast_records=records, forecast_previous=previous,
                fixture_rows=[dict(id=f.id, team1=f.team1_id, team2=f.team2_id,
                                   match_no=f.match_no, status=f.status) for f in pending],
                updated=datetime.now(timezone.utc).isoformat(),
                reason=None if supported else "Unpublished schedule, unresolved pairings or unsupported ranking/cutoff; no mathematical claim.")


def detail(data, team_id):
    """One selected team; rivals' results are evaluated as joint fixture branches."""
    team = next((r for r in data["table"] if r["id"] == team_id), None)
    if team is None:
        raise ValueError("Team not in this stage.")
    answer = dict(team=team, cutoffs=[], fixtures=[], rivals=[])
    names = {r["id"]: r["short_name"] for r in data["table"]}
    fixtures = data["fixtures"]
    own = [f for f in data["fixture_rows"] if team_id in (f["team1"], f["team2"])]
    answer["fixtures"] = own
    scope = (data["tournament_id"], data["stage_id"], data["revision"])
    for label, cutoff in data["cutoffs"]:
        row = dict(label=label, cutoff=cutoff, status="Still open", wins=None)
        if label in data["published"]:
            row.update(status="Qualified" if team_id in data["published"][label] else "Eliminated",
                       method="published seeds")
        elif data["supported"] and not fixtures:
            # Final table rank is already resolved by the complete official ranking.
            row.update(status="Qualified" if team["rank"] <= cutoff else "Eliminated",
                       method="official final table rank")
        elif data["supported"]:
            best, worst, wins, method = _solve(data["base"], fixtures, data["points"], team_id, cutoff, scope=scope)
            row.update(status=_status(best, worst, wins, cutoff), best=best, worst=worst,
                       wins=wins, method=method)
            if len(fixtures) <= EXACT_LIMIT:
                proof = _paths(data["base"], fixtures, data["points"], team_id, cutoff, scope)
                row["paths"] = proof["paths"]
                if row["status"] == "Still open" and proof["controls"]:
                    row["status"] = "Controls own fate"
                elif row["status"] == "Still open" and proof["needs_help"]:
                    row["status"] = "Needs other results"
            # On long schedules individual conditional bounds are safe, not exact.
            # Skip settled cutoffs, except for the team's own fixtures.
            large = _conditional_bounds(data["base"], fixtures, data["points"], team_id) if len(fixtures) > EXACT_LIMIT else None
            if row["status"] not in ("Qualified", "Eliminated") or own:
                for fid, a, b in fixtures:
                    if row["status"] in ("Qualified", "Eliminated") and team_id not in (a, b):
                        continue
                    cases = []
                    for index, outcome in enumerate(OUTCOMES):
                        if large is None:
                            lo, hi, _, _ = _solve(data["base"], fixtures, data["points"], team_id, cutoff,
                                                   ((fid, index),), scope)
                        else:
                            lo, hi = large[fid][index]
                        cases.append(dict(outcome=outcome, best=lo, worst=hi,
                                          status=_status(lo, hi, None, cutoff)))
                    if team_id in (a, b) or len({(c["best"], c["worst"]) for c in cases}) > 1:
                        score = min((c["worst"], c["best"]) for c in cases)
                        helpful = [c["outcome"] for c in cases if (c["worst"], c["best"]) == score]
                        answer["rivals"].append(dict(fixture_id=fid, cutoff=label,
                            fixture=f"{names[a]} v {names[b]}", cases=cases, helpful=helpful,
                            reason="These outcomes give the strongest conservative rank bounds; they are not a forecast."))
        answer["cutoffs"].append(row)
    answer["rivals"].sort(key=lambda r: (r["fixture_id"] not in {f["id"] for f in own},
        -max(c["worst"] for c in r["cases"])+min(c["worst"] for c in r["cases"]),
        r["fixture_id"]))
    return answer


def payload(session, tour, team_id=None, forecast_model="neutral"):
    """Shared JSON-safe read model."""
    data = snapshot(session, tour)
    result = public_payload(data, team_id, forecast_model)
    if data["available"]:
        result["live"] = live_scores(session, tour, data)
    return result


@lru_cache(maxsize=128)
def _paths(base, fixtures, points, selected, cutoff, scope=()):
    """Verified sufficient conjunctions and genuine other-results dependence.

    A points tie is never taken as a win or loss. Paths are illustrative,
    not exhaustive: each displayed conjunction is independently verified.
    """
    totals = dict(base)
    deltas = awards(points)
    own = [i for i, (_, a, b) in enumerate(fixtures) if selected in (a, b)]
    patterns = {}
    bad, good = [], []
    for combination in product(range(4), repeat=len(fixtures)):
        p = totals.copy()
        for (_, a, b), result in zip(fixtures, combination):
            da, db = deltas[result]
            p[a] += da
            p[b] += db
        lo = 1 + sum(v > p[selected] for k, v in p.items() if k != selected)
        hi = 1 + sum(v >= p[selected] for k, v in p.items() if k != selected)
        key = tuple(combination[i] for i in own)
        old = patterns.get(key, (0, False))
        patterns[key] = (max(old[0], hi), old[1] or lo > cutoff)
        if hi <= cutoff:
            good.append(combination)
        else:
            bad.append(combination)
    controls = any(hi <= cutoff for hi, _ in patterns.values())
    needs_help = bool(good) and all(fail for _, fail in patterns.values())
    # Prefer the fewest constraints, using own results first in the explanation.
    paths = []
    for key, (hi, _) in patterns.items():
        if hi <= cutoff:
            paths.append(tuple(zip(own, key)))
            if len(paths) == 3:
                break
    if not paths:
        for combination in good:
            if any(all(combination[i] == outcome for i, outcome in path) for path in paths):
                continue
            path = list(enumerate(combination))
            for i, _ in list(path):
                relaxed = [(j, outcome) for j, outcome in path if j != i]
                if not any(all(other[j] == outcome for j, outcome in relaxed) for other in bad):
                    path = relaxed
            paths.append(tuple(path))
            if len(paths) >= 3:
                break
    return dict(controls=controls, needs_help=needs_help,
                paths=[[dict(fixture_id=fixtures[i][0], outcome=OUTCOMES[result])
                        for i, result in path] for path in paths])


def public_payload(data, team_id=None, forecast_model="neutral"):
    if not data["available"]:
        return data
    result = {k: v for k, v in data.items() if k not in ("base", "fixtures", "published", "forecast_records", "forecast_previous")}
    if team_id is not None:
        result["detail"] = detail(data, team_id)
    from services.qualification_forecast import forecast
    try:
        result["forecast"] = forecast(data, team_id, forecast_model)
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Qualification forecast failed; preserving mathematical view")
        result["forecast"] = dict(available=False, reason="Forecast temporarily unavailable.")
    return result


def live_scores(session, tour, data, user_id=None):
    """Read existing live scorecard state. Never run scenarios in delivery hooks."""
    from services import tournament_webapp as webapp
    result = []
    for fixture in data["fixture_rows"]:
        if fixture["status"] != "live":
            continue
        card = webapp.fixture_scorecard(session, tour, fixture["id"], user_id)
        if not card.get("ok") or not card.get("innings") or card.get("completed"):
            continue
        inning = card["innings"][-1]
        overs = str(inning.get("overs", ""))
        remaining = None
        quota = card.get("total_overs") or tour.overs
        if card.get("ball_format") in ("The100", "100B", "Hundred"):
            try:
                remaining = max(0, 100 - int(overs))
            except (TypeError, ValueError):
                pass
        elif quota:
            try:
                parts = overs.split(".")
                balls = int(parts[0]) * 6 + (int(parts[1]) if len(parts) == 2 else 0)
                if len(parts) <= 2 and (len(parts) == 1 or 0 <= int(parts[1]) < 6):
                    remaining = max(0, int(quota) * 6 - balls)
            except (TypeError, ValueError):
                pass
        result.append(dict(fixture_id=fixture["id"], team1=fixture["team1"],
                           team2=fixture["team2"], match_no=fixture["match_no"],
                           batting=inning.get("bat_team"), runs=inning.get("runs"),
                           wickets=inning.get("wickets"), overs=overs,
                           legal_balls_remaining=remaining, target=card.get("target"),
                           innings=card.get("current_innings")))
    return result
