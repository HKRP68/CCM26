"""Read-only qualification bounds using the tournament's configured points."""

from itertools import product

from models import TournamentMatch
from services import qualification, tournament_intelligence as intel, tournament_service as ts, tournament_studio

# At most 4**7 score-independent scenarios per request. Larger schedules use
# independent best/worst point bounds, which deliberately overstate uncertainty.
EXACT_LIMIT = 7
GROUP_BRACKETS = ("groups_top2_sf", "groups_top4_qf")


def _outcomes(tour):
    win, loss, tie, nr = (int(value or 0) for value in
                          (tour.points_win, tour.points_loss, tour.points_tie, tour.points_no_result))
    return {"home": (win, loss), "away": (loss, win), "tie": (tie, tie), "no_result": (nr, nr)}


def _fixtures_payload(rows, team_id):
    rows = sorted(rows, key=lambda row: (team_id not in (row.team1_id, row.team2_id), row.match_no, row.id))
    return [{"id": row.id, "match_no": row.match_no, "team1_id": row.team1_id, "team2_id": row.team2_id}
            for row in rows]


def _bounds(points, choices, team_id, spots):
    low, high = points.copy(), points.copy()
    for a, b, results in choices:
        for index, team in enumerate((a, b)):
            if team in points:
                low[team] += min(row[0][index] for row in results)
                high[team] += max(row[0][index] for row in results)
    best = 1 + sum(value > high[team_id] for team, value in low.items() if team != team_id)
    worst = 1 + sum(value >= low[team_id] for team, value in high.items() if team != team_id)
    return best, worst, 0 if worst <= spots else None


def _exact(points, choices, team_id, spots):
    best, worst = len(points), 1
    fails, seen = set(), set()
    for results in product(*(outcomes for _, _, outcomes in choices)):
        totals = points.copy()
        wins = 0
        for (a, b, _), (delta, winner) in zip(choices, results):
            for team, value in zip((a, b), delta):
                if team in totals:
                    totals[team] += value
            wins += winner == team_id
        rivals = [value for team, value in totals.items() if team != team_id]
        p = totals[team_id]
        best = min(best, 1 + sum(value > p for value in rivals))
        rank = 1 + sum(value >= p for value in rivals)
        worst = max(worst, rank)
        seen.add(wins)
        if rank > spots:
            fails.add(wins)
    guaranteed = min((n for n in seen if not any(failed >= n for failed in fails)), default=None)
    return best, worst, guaranteed


def calculate(session, tour, team, *, top=None, fixture_id=None, outcome=None):
    """Report certain results only when every possible tiebreak agrees."""
    if team.tournament_id != tour.id:
        raise ValueError("This team is outside the tournament.")
    if tournament_studio.is_enabled(session, tour.id):
        return {"status": "uncertain",
                "reason": "Tournament Studio uses stage-specific ranking and qualification rules. Open the published stage table for the official standings."}
    spots = qualification.spots_for(tour) if top is None else top
    if (not tour.schedule_generated or not spots or
            tour.knockout_type in ("custom", "pure_knockout")):
        return {"status": "uncertain", "reason": "A supported league qualification schedule is unavailable."}
    group = team.group_id if tour.knockout_type in GROUP_BRACKETS else None
    if tour.knockout_type in GROUP_BRACKETS and group is None:
        return {"status": "uncertain", "reason": "This team has no assigned qualifying group."}
    table = ts.points_table(session, tour.id, group)
    if spots > len(table):
        return {"status": "uncertain", "reason": "The ranking cutoff exceeds the available teams."}
    points = {row.id: int(row.points or 0) for row in table}
    league = intel.fixtures_query(session, tour).filter(TournamentMatch.stage.in_(intel.LEAGUE_STAGES))
    if not league.first():
        return {"status": "uncertain", "reason": "No league fixtures have been generated."}
    if tour.knockout_generated and top is None and fixture_id is None:
        playoff = intel.fixtures_query(session, tour).filter(
            TournamentMatch.stage.notin_(intel.LEAGUE_STAGES)).all()
        seeds = {tid for row in playoff for tid in (row.team1_id, row.team2_id) if tid}
        if seeds:
            return {"status": "qualified" if team.id in seeds else "eliminated", "method": "seeded_bracket",
                    "reason": "The tournament has published its playoff bracket."}
    fixtures = [row for row in league.filter(TournamentMatch.status != "completed")
                if group is None or row.group_id == group or row.team1_id in points or row.team2_id in points]
    if any(not intel.confirmed(row) or row.team1_id == row.team2_id or
           row.status not in ("scheduled", "live") for row in fixtures):
        return {"status": "uncertain", "reason": "At least one remaining league pairing is unresolved."}
    awards = _outcomes(tour)
    if fixture_id is not None and (outcome not in awards or not any(row.id == fixture_id for row in fixtures)):
        raise ValueError("Select an unfinished fixture in this table and home, away, tie or no_result.")
    if not fixtures:
        rank = next(i for i, row in enumerate(table, 1) if row.id == team.id)
        return {"status": "qualified" if rank <= spots else "eliminated", "method": "final_table",
                "spots": spots, "best_rank": rank, "worst_rank": rank,
                "wins_to_guarantee": 0 if rank <= spots else None, "fixtures": []}
    choices = [(row.team1_id, row.team2_id,
                [(delta, row.team1_id if kind == "home" else row.team2_id if kind == "away" else None)
                 for kind, delta in awards.items() if row.id != fixture_id or kind == outcome])
               for row in fixtures]
    exact = len(choices) <= EXACT_LIMIT
    best, worst, wins = (_exact if exact else _bounds)(points, choices, team.id, spots)
    return {"status": "qualified" if worst <= spots else "eliminated" if best > spots else "in_contention",
            "method": "enumerated_points" if exact else "point_bounds",
            "reason": "Equal points leave the configured tiebreakers unresolved. Future penalties and result corrections are excluded.",
            "spots": spots, "best_rank": best, "worst_rank": worst,
            "wins_to_guarantee": wins, "fixtures": _fixtures_payload(fixtures, team.id)}


def defending_margin(session, tour, team, fixture_id, runs, balls):
    """Minimum runs to defend in the last relevant fixture under fixed ball counts."""
    from types import SimpleNamespace
    from services import standings

    outcome = calculate(session, tour, team)
    if outcome.get("method") not in ("enumerated_points", "point_bounds"):
        raise ValueError("A remaining league qualification fixture is required.")
    fixtures = outcome["fixtures"]
    if len(fixtures) != 1 or fixtures[0]["id"] != fixture_id:
        raise ValueError("A margin is available when only one fixture affecting this table remains.")
    fx = fixtures[0]
    if team.id not in (fx["team1_id"], fx["team2_id"]):
        raise ValueError("This fixture must include the defending team.")
    if type(runs) is not int or type(balls) is not int or not 1 <= runs <= 1000 or not 1 <= balls <= 600:
        raise ValueError("Provide 1–1,000 runs and 1–600 legal deliveries per innings.")
    group = team.group_id if tour.knockout_type in GROUP_BRACKETS else None
    authoritative = ts.points_table(session, tour.id, group)
    matches = ts.completed_league_matches(session, tour.id)
    pw, pl, pt, pn = (value or 0 for value in (tour.points_win, tour.points_loss,
                                              tour.points_tie, tour.points_no_result))
    fields = ("points", "won", "runs_for", "balls_for", "runs_against", "balls_against")
    initial = standings.tally([(row.id, row.name, row.points_adjust) for row in tour.teams],
                              matches, pw, pt, pl, pn, quota=int(tour.overs or 0) * 6)
    if any((getattr(row, field) or 0) != getattr(initial[row.id], field)
           for row in authoritative for field in fields):
        return {"available": False, "reason": "The stored table differs from its fixture records. Ask an admin to reconcile it."}
    projected_match = SimpleNamespace(team1_id=team.id,
                                      team2_id=fx["team2_id"] if fx["team1_id"] == team.id else fx["team1_id"],
                                      winner_team_id=team.id, result_type="win", inn1_runs=runs,
                                      inn1_balls=balls, inn2_balls=balls)
    for margin in range(1, runs + 1):
        projected_match.inn2_runs = runs - margin
        delta = standings.tally([(row.id, row.name, 0) for row in authoritative], [projected_match], pw, pt, pl, pn)
        projected = [SimpleNamespace(id=row.id, name=row.name, sort_order=row.sort_order,
                                     **{field: getattr(initial[row.id], field) + getattr(delta[row.id], field)
                                        for field in fields}) for row in authoritative]
        ordered = standings.order(projected, tour.tiebreak, [*matches, projected_match], pw, pt, pn)
        for rank, row in enumerate(ordered, 1):
            if row.id == team.id and rank <= outcome["spots"]:
                return {"available": True, "margin": margin, "nrr": row._nrr,
                        "rank": rank, "runs": runs, "legal_balls_per_innings": balls,
                        "assumption": "Both innings use the supplied legal-ball count and the team bats first."}
    return {"available": False, "reason": "No winning margin qualifies the team in this scoreline scenario."}
