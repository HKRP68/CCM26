"""Read-only scorecard and result scenarios for Qualification Race.

All aggregate arithmetic is delegated to the official standings module.
Raw scorecards keep actual legal balls. The shared NRR calculator applies
the allocated quota to all-out innings, exactly like the official table.
"""
from types import SimpleNamespace
from services import qualification_race as race, standings

FIELDS = ("played", "won", "lost", "tied", "no_result", "points",
          "runs_for", "balls_for", "runs_against", "balls_against")


def integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be a whole number from {low} to {high}.")
    return value


def scenario_match(fixture, spec, quota):
    """Validate an ordinary equal-quota limited-overs scorecard.

    The first batting team is explicit. A level regulation score can have a
    declared Super Over winner. No-result innings do not count for NRR.
    """
    sides = (fixture.team1_id, fixture.team2_id)
    outcome = spec.get("outcome")
    if outcome not in race.OUTCOMES:
        raise ValueError("Choose team1, team2, tie or no_result.")
    winner = sides[race.OUTCOMES.index(outcome)] if outcome in race.OUTCOMES[:2] else None
    score = spec.get("scorecard")
    first = sides[0]
    values = [0, 0, 0, 0]
    w1 = w2 = None
    known = outcome == "no_result"
    if score is not None:
        if not isinstance(score, dict) or outcome == "no_result":
            raise ValueError("No-result fixtures cannot enter an NRR scorecard.")
        first = score.get("batting_first")
        if first not in sides:
            raise ValueError("Batting-first team must belong to this fixture.")
        second = sides[1] if first == sides[0] else sides[0]
        r1 = integer(score.get("runs1"), 0, 1000, "First innings runs")
        r2 = integer(score.get("runs2"), 0, 1000, "Second innings runs")
        b1 = integer(score.get("balls1"), 1, quota, "First innings legal balls")
        b2 = integer(score.get("balls2"), 1, quota, "Second innings legal balls")
        w1 = integer(score.get("wickets1"), 0, 10, "First innings wickets")
        w2 = integer(score.get("wickets2"), 0, 10, "Second innings wickets")
        if b1 < quota and w1 != 10:
            raise ValueError("First innings must use its quota or be all out.")
        if r2 <= r1 and b2 < quota and w2 != 10:
            raise ValueError("An unsuccessful chase must use its quota or be all out.")
        if r2 > r1:
            if w2 == 10 or r2 > r1 + 6:
                raise ValueError("Invalid winning chase or unsupported winning-delivery overshoot.")
            expected = second
        elif r1 > r2:
            expected = first
        else:
            expected = None
        super_over = score.get("super_over") is True
        if super_over:
            if expected is not None or winner is None:
                raise ValueError("Super Over requires level regulation scores and a winner.")
        elif expected != winner:
            raise ValueError("The scorecard does not match the selected outcome.")
        values = [r1, b1, r2, b2]
        known = True
    second = sides[1] if first == sides[0] else sides[0]
    return SimpleNamespace(team1_id=first, team2_id=second, winner_team_id=winner,
                           result_type="no_result" if outcome == "no_result" else
                           "tie" if outcome == "tie" else "win",
                           inn1_runs=values[0], inn1_balls=values[1],
                           inn2_runs=values[2], inn2_balls=values[3],
                           inn1_wickets=w1, inn2_wickets=w2, nrr_quota=quota), known


class Projection:
    def __init__(self, session, tour, snapshot=None):
        from services import tournament_service as ts, tournament_studio as studio
        from models import TournamentMatch
        self.data = snapshot or race.snapshot(session, tour)
        if not self.data.get("available") or not self.data.get("supported"):
            raise ValueError("No supported published qualification stage.")
        self.stage = studio.current_table_stage(session, tour.id)
        self.rows = ts.points_table(session, tour.id, stage=self.stage)
        query = (studio.match_query(session, self.stage) if self.stage is not None else
                 session.query(TournamentMatch).filter_by(tournament_id=tour.id))
        matches = query.filter(TournamentMatch.stage.in_(("league", "group"))).all()
        self.completed = [m for m in matches if m.status == "completed"]
        self.fixtures = {m.id: m for m in matches if m.status in ("scheduled", "live")}
        self.points = self.data["points"]
        self.quota = int(tour.overs or 0) * 6
        if not 1 <= self.quota <= 600:
            raise ValueError("Unsupported innings quota.")
        self.kind = (self.stage.config.get("tiebreak", "nrr_wins_h2h")
                     if self.stage is not None else tour.tiebreak or "nrr")
        self.rules = self.stage.config.get("tiebreak_order") if self.stage is not None else None

    def project(self, specs):
        from services import tournament_studio as studio
        if not isinstance(specs, list) or len(specs) > len(self.fixtures):
            raise ValueError("Select distinct unfinished fixtures.")
        used, unknown, matches = set(), set(), []
        for spec in specs:
            if not isinstance(spec, dict):
                raise ValueError("Invalid fixture scenario.")
            fid = spec.get("fixture_id")
            if type(fid) is not int or fid in used or fid not in self.fixtures:
                raise ValueError("Fixture is duplicated, completed or outside this stage.")
            used.add(fid)
            match, known = scenario_match(self.fixtures[fid], spec, self.quota)
            matches.append(match)
            if not known:
                unknown.update((match.team1_id, match.team2_id))
        delta = standings.tally([(r.id, r.name, 0) for r in self.rows], matches,
                                *self.points, quota=self.quota)
        projected = []
        for r in self.rows:
            fields = {k: (getattr(r, k, 0) or 0) + getattr(delta[r.id], k) for k in FIELDS}
            match_points = getattr(r, "match_points", r.points) + delta[r.id].points
            maximum = fields["played"] * max(self.points)
            projected.append(SimpleNamespace(id=r.id, name=r.name,
                sort_order=r.sort_order, match_points=match_points,
                points_percentage=match_points / maximum if maximum else 0, **fields))
        if not unknown:
            if self.rules:
                ordered = studio._rank_by_rules(projected, self.rules, self.completed + matches, self.points)
            else:
                ordered = standings.order(projected, self.kind, self.completed + matches,
                                          self.points[0], self.points[1], self.points[3])
            # This is the table after just the entered results, not a guarantee.
            ranks = {r.id: i for i, r in enumerate(ordered, 1)}
        else:
            ranks = {}
            ordered = sorted(projected, key=lambda r: r.points, reverse=True)
        return dict(mode="What If", unknown_nrr=sorted(unknown), unplayed=len(self.fixtures)-len(used),
                    table=[dict(id=r.id, name=r.name, points=r.points,
                                nrr=None if r.id in unknown else standings.nrr(r),
                                rank=ranks.get(r.id),
                                best=1+sum(o.points > r.points for o in projected if o.id != r.id),
                                worst=1+sum(o.points >= r.points for o in projected if o.id != r.id))
                           for r in ordered])

    def target(self, team_id, fixture_id, cutoff, runs, mode, specs=(), overshoot=0):
        """Conditional rank target after other supplied scenarios.

        Defend: full allocated innings. Chase: target runs+1 with explicit
        legal winning-score overshoot (0–5). No unknown result-only rival
        scorecard is treated as an exact NRR threshold.
        """
        runs = integer(runs, 1, 1000, "First innings score")
        overshoot = integer(overshoot, 0, 5, "Winning-score overshoot")
        if mode not in ("defend", "chase"):
            raise ValueError("Choose defend or chase.")
        if type(cutoff) is not int or cutoff not in {n for _, n in self.data["cutoffs"]}:
            raise ValueError("Choose a configured cutoff.")
        if type(fixture_id) is not int or fixture_id not in self.fixtures:
            raise ValueError("Select an unfinished fixture.")
        f = self.fixtures[fixture_id]
        if team_id not in (f.team1_id, f.team2_id):
            raise ValueError("The selected team does not play this fixture.")
        other = f.team2_id if team_id == f.team1_id else f.team1_id
        if any(not isinstance(s, dict) for s in specs):
            raise ValueError("Invalid fixture scenario.")
        if any(s.get("fixture_id") == fixture_id for s in specs):
            raise ValueError("Remove this fixture from the existing scenarios first.")
        base = self.project(list(specs))
        if base["unknown_nrr"]:
            return dict(available=False, reason="Enter scorecards for the result-only scenarios first.")
        outcome = "team1" if team_id == f.team1_id else "team2"
        valid = []
        candidates = range(runs) if mode == "defend" else range(1, self.quota+1)
        for value in candidates:
            score = dict(batting_first=team_id if mode == "defend" else other,
                         runs1=runs, balls1=self.quota, wickets1=0,
                         runs2=value if mode == "defend" else runs+1+overshoot,
                         balls2=self.quota if mode == "defend" else value, wickets2=0)
            if score["runs2"] > 1000:
                raise ValueError("Winning score exceeds supported scorecard range.")
            projected = self.project([*specs, dict(fixture_id=fixture_id, outcome=outcome, scorecard=score)])
            row = next(r for r in projected["table"] if r["id"] == team_id)
            if row["rank"] is not None and row["rank"] <= cutoff:
                valid.append(value)
        # Expose all accepted values as ranges; never assume rank monotonicity.
        ranges = []
        for value in valid:
            if ranges and ranges[-1][1] == value-1:
                ranges[-1][1] = value
            else:
                ranges.append([value, value])
        return dict(available=bool(valid), mode=mode, cutoff=cutoff,
                    max_value=max(valid) if valid else None, ranges=ranges,
                    conditional=base["unplayed"] > 1, remaining_other=base["unplayed"]-1,
                    assumption="Equal full innings quotas; official eligible legal balls; "
                    "defending opponent uses full quota, successful chase uses entered legal balls. "
                    "Other unentered fixtures are excluded. This is a projected table, not a clinch proof.")
