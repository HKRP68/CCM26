"""Deterministic full-coverage round robin with reciprocal pot repeat quotas."""

from collections import Counter, defaultdict
from itertools import combinations, groupby
from random import Random
import math


def _validate_config(pots, quotas, target, min_spacing, base_coverage, min_meetings, max_meetings):
    size = len(pots)
    if not size or any(not pot for pot in pots):
        raise ValueError("Provide at least one nonempty scheduling pot.")
    teams = [team for pot in pots for team in pot]
    if len(teams) < 2 or None in teams or len(set(teams)) != len(teams):
        raise ValueError("Place each of at least two distinct teams in exactly one pot.")
    if len(quotas) != size or any(len(row) != size for row in quotas):
        raise ValueError("The repeat matrix needs one row and column per pot.")
    if type(min_spacing) is not int or min_spacing < 1:
        raise ValueError("Minimum rematch spacing must be a positive number of rounds.")
    if base_coverage not in {"all", "quota_only"}:
        raise ValueError("Choose either all opponents or quota-only coverage.")
    base = int(base_coverage == "all")
    if type(min_meetings) is not int or type(max_meetings) is not int or not (
        0 <= min_meetings <= max_meetings <= 2 and max_meetings >= 1
    ):
        raise ValueError("Supported pair limits are between zero and two meetings.")
    if not base and min_meetings > 0:
        raise ValueError("Quota-only coverage requires a zero minimum for all opponent pairs.")
    for i, pot in enumerate(pots):
        for j, other in enumerate(pots):
            degree = quotas[i][j]
            limit = len(other) - (i == j)
            if type(degree) is not int or not 0 <= degree <= limit:
                raise ValueError(f"Pot {i + 1} → {j + 1} requires an integer quota from 0 to {limit}.")
            if degree and base + 1 > max_meetings:
                raise ValueError("The matrix adds meetings above the maximum. Use zero repeats or raise the limit.")
            if min_meetings > base and degree != limit:
                raise ValueError("A two-meeting minimum requires the full repeat quota against every pot.")
            if i == j and len(pot) * degree % 2:
                raise ValueError(f"Pot {i + 1} needs an even total of internal repeat slots. "
                                 "Use an even repeat quota or an even pot size.")
    for i, pot in enumerate(pots):
        for j in range(i + 1, size):
            if len(pot) * quotas[i][j] != len(pots[j]) * quotas[j][i]:
                raise ValueError(f"Pots {i + 1} and {j + 1} must allocate the same number "
                                 "of reciprocal slots. Adjust the quotas or pot sizes.")
    targets = {base * (len(teams) - 1) + sum(row) for row in quotas}
    if len(targets) != 1 or 0 in targets or (target is not None and targets != {target}):
        raise ValueError(f"The repeat matrix implies match totals {sorted(targets)}. "
                         "Set a common row sum and use the resulting match target.")
    return teams, targets.pop()


def _repeat_graph(pots, quotas):
    edges = set()
    for i, pot in enumerate(pots):
        degree = quotas[i][i]
        for offset in range(1, degree // 2 + 1):
            edges.update(frozenset((team, pot[(k + offset) % len(pot)]))
                         for k, team in enumerate(pot))
        if degree % 2:
            half = len(pot) // 2
            edges.update(frozenset((a, b)) for a, b in zip(pot[:half], pot[half:]))
        for j in range(i + 1, len(pots)):
            other = pots[j]
            quota = quotas[i][j]
            edges.update(frozenset((team, other[(k * quota + offset) % len(other)]))
                         for k, team in enumerate(pot) for offset in range(quota))
    return edges


def _balanced_orientation(teams, singles):
    """Orient an Eulerian augmentation, then discard the temporary edges."""
    adjacency = defaultdict(list)
    hub = object()
    degree = Counter(t for edge in singles for t in edge)
    edges = singles + [(team, hub) for team in teams if degree[team] % 2]
    for index, (a, b) in enumerate(edges):
        adjacency[a].append((index, b))
        adjacency[b].append((index, a))
    used, directions = set(), {}
    for team in teams:
        current = team
        while adjacency[current]:
            index, other = adjacency[current].pop()
            if index in used:
                continue
            used.add(index)
            if index < len(singles):
                directions[frozenset((current, other))] = (current, other)
            current = other
    return directions


def build_schedule(pots, quotas, *, target=None, seed=0, min_spacing=1,
                   base_coverage="all", min_meetings=None, max_meetings=2, protected=()):
    """Return ordered rounds of (home, away) fixtures with up to two meetings.

    The matrix supplies additional fixtures. With quota-only coverage it is
    the whole opponent allocation and each pair plays at most once.
    """
    from services.league_schedule_service import round_robin_rounds

    full = base_coverage == "all"
    if min_meetings is None:
        min_meetings = int(full)
    teams, target = _validate_config(pots, quotas, target, min_spacing, base_coverage,
                                     min_meetings, max_meetings)
    rng = Random(seed)
    potential = set(map(frozenset, combinations(teams, 2)))
    protected = set(map(frozenset, protected))
    if protected - potential:
        raise ValueError("Protected fixtures require two distinct teams in the stage.")
    for _ in range(256 if protected and not full else 1):
        shuffled_pots = [sorted(pot) for pot in pots]
        for pot in shuffled_pots:
            rng.shuffle(pot)
        selected = _repeat_graph(shuffled_pots, quotas)
        if full or protected <= selected:
            break
    else:
        raise ValueError("The seeded construction did not satisfy protected fixtures. "
                         "Try a different seed or use full opponent coverage.")
    pot_by_team = {team: i for i, pot in enumerate(pots) for team in pot}
    quotas_by_team = Counter()
    for a, b in selected:
        quotas_by_team[a, pot_by_team[b]] += 1
        quotas_by_team[b, pot_by_team[a]] += 1
    if any(quotas_by_team[team, j] != quotas[pot_by_team[team]][j]
           for team in teams for j in range(len(pots))):
        raise ValueError("Generated opponent graph does not satisfy reciprocal quotas.")

    teams = sorted(teams)
    singles = [(a, b) for a, b in combinations(teams, 2)
               if (frozenset((a, b)) not in selected) == full]
    directions = _balanced_orientation(teams, singles)
    rng.shuffle(teams)
    first, second = [], []
    for pairs in round_robin_rounds(teams):
        opening, returning = [], []
        for a, b in pairs:
            key = frozenset((a, b))
            if full or key in selected:
                opening.append(directions.get(key, (a, b)))
            if full and key in selected:
                returning.append((b, a))
        if opening:
            first.append(opening)
        if returning:
            second.append(returning)
    rounds = first + second
    report = fairness_report(teams, rounds, pots=pots)
    if report["violations"]:
        raise ValueError("; ".join(report["violations"]))
    if report["minimum_rematch_spacing"] is not None and report["minimum_rematch_spacing"] < min_spacing:
        raise ValueError(f"The generated schedule has {report['minimum_rematch_spacing']} rounds "
                         f"between rematches. Try a different seed or a lower spacing requirement.")
    if report["total_fixtures"] * 2 != len(teams) * target or any(
        row["matches"] != target for row in report["teams"].values()
    ):
        raise ValueError("Generated schedule does not meet the match target.")
    if any(not min_meetings <= report["opponent_matrix"][a][b] <= max_meetings
           for a, b in combinations(teams, 2)):
        raise ValueError("Generated schedule does not meet the limits for opponent meetings.")
    if any(report["opponent_matrix"][a][b] == 0 for a, b in protected):
        raise ValueError("Generated schedule is missing a protected fixture.")
    return rounds


def fairness_report(teams, rounds, *, pots=(), strengths=None):
    """Measure the supplied fixtures. Team IDs index both axes of the matrix."""
    strengths = strengths or {}
    if any(not math.isfinite(value) for value in strengths.values()):
        raise ValueError("Opponent strength values must be finite numbers.")
    teams = sorted(teams)
    matrix = {team: dict.fromkeys(teams, 0) for team in teams}
    home, away = Counter(), Counter()
    histories = defaultdict(list)
    meetings = defaultdict(list)
    violations = []
    for number, pairs in enumerate(rounds, 1):
        seen = set()
        for a, b in pairs:
            if a == b or a not in matrix or b not in matrix or a in seen or b in seen:
                violations.append(f"Invalid team or repeated team in round {number}.")
                continue
            seen.update((a, b))
            matrix[a][b] += 1
            matrix[b][a] += 1
            home[a] += 1
            away[b] += 1
            histories[a].append("H")
            histories[b].append("A")
            meetings[min(a, b), max(a, b)].append((number, a))
    gaps = []
    for pair, fixtures in meetings.items():
        gaps.extend(b[0] - a[0] for a, b in zip(fixtures, fixtures[1:]))
        if len(fixtures) > 2 or (len(fixtures) == 2 and fixtures[0][1] == fixtures[1][1]):
            violations.append(f"Invalid repeat fixture allocation for {pair}.")
    rows = {}
    for team, opponents in matrix.items():
        games = home[team] + away[team]
        if abs(home[team] - away[team]) > 1:
            violations.append(f"Team {team} has an unbalanced home and away allocation.")
        rated_games = sum(count for other, count in opponents.items() if other in strengths)
        weighted = sum(count * strengths[other] for other, count in opponents.items()
                       if other in strengths)
        streaks = {"H": 0, "A": 0}
        for side, run in groupby(histories[team]):
            streaks[side] = max(streaks[side], sum(1 for _ in run))
        rows[team] = dict(matches=games, home=home[team], away=away[team],
                          byes=len(rounds) - games,
                          unique_opponents=sum(count > 0 for count in opponents.values()),
                          repeat_opponents=sum(count > 1 for count in opponents.values()),
                          matches_by_pot=[sum(opponents[other] for other in pot) for pot in pots],
                          unique_by_pot=[sum(opponents[other] > 0 for other in pot) for pot in pots],
                          repeats_by_pot=[sum(opponents[other] > 1 for other in pot) for pot in pots],
                          average_opponent_strength=weighted / rated_games if rated_games else None,
                          rated_matches=rated_games, longest_home_run=streaks["H"],
                          longest_away_run=streaks["A"])
    return dict(total_fixtures=sum(map(len, rounds)), teams=rows, opponent_matrix=matrix,
                minimum_rematch_spacing=min(gaps, default=None), violations=violations)
