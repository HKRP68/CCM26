"""Opt-in Challenge League workload policy, derived from official scorecards.

All times are UTC. The history is read-only: replaying or deleting a fixture
changes future profiles automatically. No invented appearances, no global card
fatigue and no new statistics counters. Numbers are game balancing parameters.
"""
from dataclasses import dataclass
from datetime import timedelta
import json
import math


def number(value):
    try:
        return max(0, int(value or 0))
    except (ValueError, TypeError, OverflowError):
        return 0


def load(line):
    batting = number(line.get("bat_balls"))
    bowling = number(line.get("bowl_balls"))
    return batting + 2 * bowling


def exertion(line):
    """Energy cost from verified activity, with a higher bowling cost."""
    return min(45, 4 + .20 * number(line.get("bat_balls"))
               + .65 * number(line.get("bowl_balls")))


@dataclass(frozen=True)
class Profile:
    fitness: int = 100
    energy: int = 100
    sharpness: int = 75
    load_1h: int = 0
    load_24h: int = 0
    load_72h: int = 0
    load_7d: int = 0
    rest_hours: float = math.inf

    @property
    def multiplier(self):
        h = self.rest_hours
        rest = (3.5 if h < .5 else 3 if h < 1 else 2 if h < 2 else
                1.5 if h < 4 else 1.2 if h < 8 else 1)
        condition = (1.8 if self.fitness < 50 else 1.5 if self.fitness < 65
                     else 1.2 if self.fitness < 80 else 1)
        return rest * condition

    @property
    def rating_penalty(self):
        f = self.fitness
        return 0 if f >= 80 else 1 if f >= 70 else 2 if f >= 60 else 3 if f >= 50 else 5


def profile(events, now):
    """events: one (completion datetime, scorecard line) per actual fixture."""
    windows = [0, 0, 0, 0]
    acute = chronic = recent = 0.0
    rest = math.inf
    for at, line in events:
        if at is None or at > now:
            continue
        hours = (now - at).total_seconds() / 3600
        if hours > 168:
            continue
        rest = min(rest, hours)
        cost = exertion(line)
        for i, limit in enumerate((1, 24, 72, 168)):
            if hours <= limit:
                windows[i] += load(line)
        acute += cost * max(0, 1 - hours / 12)
        chronic += cost * .25 * max(0, 1 - hours / 72)
        recent += max(0, 1 - hours / 168)
    energy = round(max(0, 100 - acute))
    fitness = round(max(0, 100 - acute - chronic))
    sharpness = min(100, round(75 + 7 * recent))
    return Profile(fitness, energy, sharpness, *windows, rest)


def weighted_load(line, profiles):
    return load(line) * profiles.get(number(line.get("roster_id")), Profile()).multiplier


def adjusted_chance(base, lines, profiles):
    """One team roll, weighted only by players doing work in this fixture.

    A fresh XI has base risk. The cap bounds increases without reducing an
    administrator's explicitly configured base chance (including 100%).
    """
    base = max(0, min(100, int(base)))
    total = sum(load(line) for line in lines)
    if not total:
        return base
    multiplier = sum(weighted_load(line, profiles) for line in lines) / total
    return min(max(45, base), math.ceil(base * multiplier))


def previous_profiles(session, tour, team, current):
    """Read verified historical appearances before current match creation.

    Match creation is the available conservative proxy for launch. If missing,
    no multiplier is applied. Use roster membership and the controlling DB
    user id, not a mutable captain name or master catalogue id.
    """
    from sqlalchemy import or_
    from models import ChallengePlayer, Match, TournamentMatch

    if not current.match_id or not team.challenge_team_id:
        return {}
    match = session.get(Match, current.match_id)
    now = match.created_at if match is not None else None
    if now is None:
        return {}
    return team_profiles(session, tour, team, now,
                         exclude_fixture_id=current.id, exclude_match_id=current.match_id)


def team_profiles(session, tour, team, now, *, exclude_fixture_id=None, exclude_match_id=None):
    """Current workload projection for a squad, scoped to this tournament."""
    from sqlalchemy import or_
    from models import ChallengePlayer, TournamentMatch

    if not team.challenge_team_id:
        return {}
    roster = {row[0] for row in session.query(ChallengePlayer.id)
              .filter_by(team_id=team.challenge_team_id).all()}
    rows = (session.query(TournamentMatch)
            .filter(TournamentMatch.tournament_id == tour.id,
                    TournamentMatch.id != exclude_fixture_id,
                    TournamentMatch.status == "completed",
                    TournamentMatch.is_simulated.is_(False),
                    TournamentMatch.match_id.isnot(None),
                    TournamentMatch.completed_at >= now - timedelta(days=7),
                    TournamentMatch.completed_at <= now,
                    or_(TournamentMatch.team1_id == team.id,
                        TournamentMatch.team2_id == team.id))
            .order_by(TournamentMatch.completed_at, TournamentMatch.id).all())
    events = {}
    seen_matches = set()
    for fixture in rows:
        if fixture.match_id == exclude_match_id or fixture.match_id in seen_matches:
            continue
        uid = (fixture.host_user_id if fixture.team1_id == team.id
               else fixture.target_user_id)
        if uid is None:
            continue
        try:
            lines = json.loads(fixture.scorecard_json or "[]")
        except (ValueError, TypeError):
            continue
        if not isinstance(lines, list):
            continue
        seen_matches.add(fixture.match_id)
        seen = set()
        for line in lines:
            if not isinstance(line, dict):
                continue
            rid = number(line.get("roster_id"))
            if rid not in roster or rid in seen or number(line.get("user_id")) != uid:
                continue
            # Zero balls in both disciplines can be a DNB or unused reserve.
            # Do not infer fielding load from ambiguous legacy scorecards.
            if not load(line):
                continue
            seen.add(rid)
            events.setdefault(rid, []).append((fixture.completed_at, line))
    return {rid: profile(history, now) for rid, history in events.items()}
