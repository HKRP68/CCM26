"""Opt-in stage plans, standings, publication and qualification."""

from collections import Counter
from copy import deepcopy
from types import SimpleNamespace

from sqlalchemy import update

from services import knockout_service, league_schedule_service as scheduler, standings
from services.pot_round_robin import _balanced_orientation, build_schedule, fairness_report


PRESET_NAME = "Three-Pot Championship — Super 8 + IPL Playoffs"
LEAGUE_FORMATS = {"single", "double", "partial", "two_group_partial", "pbrr", "manual"}
BRACKET_FORMATS = {"ipl", "elimination", "custom"}


def preset():
    return [
        dict(name="Initial League", teams=15, format="pbrr", pot_sizes=[5, 5, 5],
             repeat_quotas=[[2, 3, 3], [3, 2, 3], [3, 3, 2]], target=22,
             seed=0, min_spacing=8, qualification={"overall": 8}),
        dict(name="Super 8", teams=8, format="single", qualification={"overall": 4},
             carry={"mode": "rank", "bonuses": [4, 3, 2, 2, 1, 1, 0, 0]}),
        dict(name="IPL Playoffs", teams=4, format="ipl"),
    ]


def stages(session, tid):
    from models import TournamentStage

    return session.query(TournamentStage).filter_by(tournament_id=tid).order_by(
        TournamentStage.position).all()


def active_stage(session, tid):
    from models import TournamentStage

    return session.query(TournamentStage).filter_by(tournament_id=tid, state="active").one_or_none()


def is_enabled(session, tid):
    from models import TournamentStage

    return session.query(TournamentStage.id).filter_by(tournament_id=tid).first() is not None


def _lock(session, tid):
    # A write lock also serializes SQLite, which ignores SELECT FOR UPDATE.
    from models import Tournament

    session.flush()
    session.execute(update(Tournament).where(Tournament.id == tid).values(id=Tournament.id))
    tour = session.get(Tournament, tid, populate_existing=True)
    if tour is None:
        raise ValueError("Tournament not found.")
    return tour


def _event(session, stage, action, **details):
    from models import TournamentStageTransition

    # PostgreSQL enforces VARCHAR length, unlike SQLite. Reject an invalid
    # audit label before issuing SQL; the admin action can roll back cleanly.
    limit = TournamentStageTransition.__table__.c.action.type.length
    if not isinstance(action, str) or not action or len(action) > limit:
        raise ValueError(f"Stage transition action must contain 1–{limit} characters.")
    session.add(TournamentStageTransition(stage_id=stage.id, action=action, details=details))


def _team_ids(session, tid):
    from models import TournamentTeam

    return [team.id for team in session.query(TournamentTeam).filter_by(
        tournament_id=tid).order_by(TournamentTeam.id)]


def _validate_config(config, team_count):
    if not isinstance(config, list) or not config:
        raise ValueError("Add at least one stage.")
    for i, stage in enumerate(config):
        if not isinstance(stage, dict):
            raise ValueError("Each stage must be an object.")
        count = stage.get("teams")
        groups = stage.get("groups", 1)
        fmt = stage.get("format")
        if not isinstance(stage.get("name"), str) or not stage["name"].strip() or len(stage["name"]) > 120:
            raise ValueError("Every stage needs a name of at most 120 characters.")
        if type(count) is not int or count < 2 or type(groups) is not int or not 1 <= groups <= count:
            raise ValueError(f"{stage['name']} has an invalid team or group count.")
        if fmt not in LEAGUE_FORMATS | BRACKET_FORMATS:
            raise ValueError(f"Unknown fixture format for {stage['name']}.")
        if fmt == "ipl" and count != 4:
            raise ValueError("IPL playoffs require exactly four teams.")
        if fmt in BRACKET_FORMATS and i != len(config) - 1:
            raise ValueError("A knockout bracket must be the final stage.")
        if fmt == "pbrr" and not stage.get("pots"):
            sizes = stage.get("pot_sizes", [])
            if not sizes or any(type(n) is not int or n < 1 for n in sizes) or sum(sizes) != count:
                raise ValueError("Pot sizes must be positive and cover the stage's teams.")
        if i == 0 and count != team_count:
            raise ValueError(f"The first stage requires {count} teams. This tournament has {team_count}.")
        if i and count > config[i - 1]["teams"]:
            raise ValueError("A later stage cannot qualify more teams than its predecessor contains.")
        for key in ("qualification", "points", "carry", "strengths"):
            if key in stage and not isinstance(stage[key], dict):
                raise ValueError(f"{key} must be a configuration object.")
        if any(type(value) is not int for value in stage.get("points", {}).values()):
            raise ValueError("The stage points system uses whole numbers.")
        if "deadline_hours" in stage and stage["deadline_hours"] is not None:
            from services.tournament_watch import MAX_ROUND_HOURS
            hours = stage["deadline_hours"]
            if type(hours) is not int or not 1 <= hours <= MAX_ROUND_HOURS:
                raise ValueError(f"Set a stage deadline from 1 to {MAX_ROUND_HOURS} hours.")
        for key, maximum in (("batch_size", 1000), ("batch_hours", 1440)):
            if key in stage and (type(stage[key]) is not int or not 1 <= stage[key] <= maximum):
                raise ValueError(f"{key} must be a whole number between 1 and {maximum}.")
        if stage.get("pitch_mode", "host") not in scheduler.PITCH_MODES:
            raise ValueError("Choose a supported tournament pitch mode.")
        if stage.get("pitch") and stage["pitch"] not in scheduler.FIXTURE_PITCHES:
            raise ValueError("Choose a supported fixture pitch.")
        if stage.get("venue"):
            from services.tournament_stadiums import resolve
            if not resolve(stage["venue"]):
                raise ValueError("Choose a venue from Stadium Data.")
        if stage.get("release_mode", "rolling") not in {"rolling", "batch", "manual", "scheduled", "all"}:
            raise ValueError("Invalid fixture release mode.")
        if stage.get("tiebreak", "nrr_wins_h2h") not in standings.TIEBREAKS + ("percentage",):
            raise ValueError("Invalid standings tiebreaker.")
        if stage.get("carry", {}).get("nrr_mode", "reset") not in (
                "reset", "full", "selected_results", "percentage"):
            raise ValueError("Invalid NRR carry-over mode.")
        rules = stage.get("tiebreak_order", [])
        if not isinstance(rules, list) or set(rules) - RANKING_RULES or len(set(rules)) != len(rules):
            raise ValueError("Choose distinct supported standings tiebreakers.")
        if stage.get("group_schedule", "all") not in {"all", "intra", "cross"}:
            raise ValueError("Choose all, intra or cross for group scheduling.")


def save_plan(session, tid, config):
    """Create or replace a plan while every stage is still a draft."""
    from models import TournamentMatch, TournamentStage

    tour = _lock(session, tid)
    if tour.status in {"completed", "cancelled"} or session.query(TournamentMatch.id).filter_by(
        tournament_id=tid
    ).first():
        raise ValueError("Tournament Studio requires a tournament with no existing fixtures.")
    previous = stages(session, tid)
    if any(stage.state != "draft" for stage in previous):
        raise ValueError("Published stage plans are locked.")
    ids = _team_ids(session, tid)
    _validate_config(config, len(ids))
    config = deepcopy(config)
    for spec in config:
        if spec["format"] == "pbrr":
            _snapshot_seeding(session, tour, spec)
    # Validate later scheduling configurations on placeholder seeds as well.
    for i, spec in enumerate(config):
        depends_on_team_ids = (spec.get("pots") or spec.get("group_assignments") or
                               spec.get("strengths") or spec.get("protected") or spec["format"] == "manual")
        if spec["format"] in LEAGUE_FORMATS and (i == 0 or not depends_on_team_ids):
            fixture_plan(spec, ids if i == 0 else list(range(1, spec["teams"] + 1)))
    for stage in previous:
        session.delete(stage)
    session.flush()
    for i, spec in enumerate(config, 1):
        session.add(TournamentStage(tournament_id=tid, position=i, name=spec["name"],
                                    config=deepcopy(spec), state="draft"))
    session.flush()


def _snapshot_seeding(session, tour, spec):
    from models import ChallengePlayer, Tournament, TournamentTeam
    from services import tournament_service, xi_rules

    method = spec.get("seeding", "random")
    if method not in {"previous_standings", "squad_strength"}:
        return
    teams = session.query(TournamentTeam).filter_by(tournament_id=tour.id).all()
    if method == "squad_strength":
        from statistics import mean

        strengths = {}
        for team in teams:
            ratings = [xi_rules.challenge_rating_or_none(player) for player in session.query(
                ChallengePlayer).filter_by(team_id=team.challenge_team_id)] if team.challenge_team_id else []
            ratings = sorted((rating for rating in ratings if rating is not None), reverse=True)[:11]
            if not ratings:
                raise ValueError(f"{team.name} has no rated challenge squad. Use a manual rating or pot assignment.")
            strengths[str(team.id)] = mean(ratings)
        spec["seeding_basis"] = "Mean overall rating of the 11 highest-rated available squad cards"
    else:
        source_id = spec.get("source_tournament_id")
        if type(source_id) is not int:
            raise ValueError("Enter a completed source tournament ID for standings seeding.")
        source = session.get(Tournament, source_id)
        if not source or source.status != "completed" or source.id == tour.id:
            raise ValueError("Choose a completed previous tournament for standings seeding.")
        rows = tournament_service.points_table(session, source.id)
        def identity(team):
            return ("franchise", team.challenge_team_id) if team.challenge_team_id else ("user", team.user_tg_id)
        ranks = {identity(team): rank for rank, team in enumerate(rows, 1)}
        strengths = {}
        for team in teams:
            rank = ranks.get(identity(team))
            if rank is None:
                raise ValueError(f"{team.name} has no stable team match in the previous standings.")
            strengths[str(team.id)] = len(rows) + 1 - rank
        spec["seeding_basis"] = f"{source.name} final table · field size + 1 − rank"
    spec["strengths"] = strengths


def _pots(config, ids):
    if config.get("pots"):
        pots = config["pots"]
        if sorted(team for pot in pots for team in pot) != sorted(ids):
            raise ValueError("Manual pot assignments must include every stage team exactly once.")
        return pots
    from random import Random

    ordered = list(ids)
    if config.get("seeding", "random") == "random":
        Random(config.get("seed", 0)).shuffle(ordered)
    elif config["seeding"] in {"ratings", "squad_strength", "previous_standings"}:
        scores = config.get("strengths", {})
        if any(str(team) not in scores for team in ids):
            raise ValueError("Supply the saved seeding score and basis for every participant.")
        ordered.sort(key=lambda team: (-float(scores[str(team)]), team))
    elif config["seeding"] != "qualification":
        raise ValueError("Choose random, qualification order, rated seeding, or explicit pot assignments.")
    pots, offset = [], 0
    for size in config["pot_sizes"]:
        pots.append(ordered[offset:offset + size])
        offset += size
    return pots


def fixture_plan(config, ids):
    fmt = config["format"]
    pots = _pots(config, ids) if fmt == "pbrr" else []
    groups = {team: i % config.get("groups", 1) + 1 for i, team in enumerate(ids)}
    assignments = config.get("group_assignments")
    if assignments:
        groups = {int(team): int(group) for team, group in assignments.items()}
        if set(groups) != set(ids) or set(groups.values()) != set(range(1, config.get("groups", 1) + 1)):
            raise ValueError("Assign each team to exactly one configured group.")
    policy = config.get("group_schedule", "all")
    phases = {}
    if fmt == "pbrr":
        if policy != "all":
            raise ValueError("Full-coverage pot scheduling requires all opponents.")
        rounds = build_schedule(pots, config.get("repeat_quotas", []),
                                target=config.get("target"), seed=config.get("seed", 0),
                                min_spacing=config.get("min_spacing", 1),
                                base_coverage=config.get("base_coverage", "all"),
                                min_meetings=config.get("min_meetings"),
                                max_meetings=config.get("max_meetings", 2),
                                protected=config.get("protected", []))
        if config.get("base_coverage", "all") == "all":
            first_rounds = len(ids) if len(ids) % 2 else len(ids) - 1
            phases = {round_no: 1 if round_no <= first_rounds else 2
                      for round_no in range(1, len(rounds) + 1)}
    elif fmt == "partial":
        from services.partial_round_robin import build_schedule as partial_schedule
        if policy != "all":
            raise ValueError("Partial schedules currently require combined opponent coverage.")
        rows = partial_schedule(ids, config.get("target"))["rounds"]
        rounds = [row["pairs"] for row in rows]
        phases = {row["round_no"]: row["phase"] for row in rows}
    elif fmt == "two_group_partial":
        from services.cross_group_schedule import build_schedule as cross_schedule
        if config.get("groups", 1) != 2 or policy != "all":
            raise ValueError("Two-group 1.5 RR requires two equally sized groups and combined coverage.")
        rows = cross_schedule([team for team in ids if groups[team] == 1],
                              [team for team in ids if groups[team] == 2])["rounds"]
        rounds = [row["pairs"] for row in rows]
        phases = {row["round_no"]: row["phase"] for row in rows}
    elif fmt == "manual":
        rounds = config.get("rounds", [])
        if any(len(pair) != 2 or pair[0] == pair[1] or set(pair) - set(ids)
               for pairs in rounds for pair in pairs):
            raise ValueError("Manual fixtures require two distinct participating teams.")
    else:
        rounds = scheduler.round_robin_rounds(ids)
        if policy != "all":
            same = policy == "intra"
            rounds = [[(a, b) for a, b in pairs if (groups[a] == groups[b]) == same]
                      for pairs in rounds]
            rounds = [pairs for pairs in rounds if pairs]
        if fmt == "double":
            rounds += [[(b, a) for a, b in pairs] for pairs in rounds]
        else:
            directions = _balanced_orientation(ids, [pair for pairs in rounds for pair in pairs])
            rounds = [[directions[frozenset(pair)] for pair in pairs] for pairs in rounds]
    if fmt != "manual":
        from services import home_order
        rounds = home_order.spread(rounds)
    if not rounds or any(not pairs for pairs in rounds):
        raise ValueError("The stage must contain fixtures in every scheduled round.")
    for rno, pairs in enumerate(rounds, 1):
        participants = [team for pair in pairs for team in pair]
        if len(set(participants)) != len(participants):
            raise ValueError(f"A team appears more than once in round {rno}.")
    scheduled = {team for pairs in rounds for pair in pairs for team in pair}
    if set(ids) != scheduled:
        raise ValueError("Every participating team needs at least one fixture. Check group sizes and coverage.")
    strengths = {int(team): float(value) for team, value in config.get("strengths", {}).items()}
    report = fairness_report(ids, rounds, pots=pots, strengths=strengths)
    report["pot_by_team"] = {team: i for i, pot in enumerate(pots, 1) for team in pot}
    report["phases"] = phases
    report["seeding_basis"] = config.get("seeding_basis", "Explicit assignments" if config.get("pots")
                                        else config.get("seeding", "random")) if pots else None
    report["neutral_venues"] = bool(config.get("neutral", False))
    if report["neutral_venues"]:
        report["violations"] = [message for message in report["violations"]
                                if "home and away" not in message]
        for row in report["teams"].values():
            row.update(home=0, away=0, neutral=row["matches"], longest_home_run=0, longest_away_run=0)
    return rounds, pots, groups, report


def _members(session, stage):
    from models import TournamentStageMembership

    return session.query(TournamentStageMembership).filter_by(stage_id=stage.id).order_by(
        TournamentStageMembership.seed).all()


def match_query(session, stage):
    from models import TournamentMatch

    return session.query(TournamentMatch).filter_by(tournament_stage_id=stage.id)


def _points(stage):
    configured = stage.config.get("points", {})
    return tuple(int(configured.get(key, default)) for key, default in
                 (("win", 2), ("tie", 1), ("loss", 0), ("no_result", 1)))


def _carry_nrr(session, stage, ids, quota):
    """Carry raw NRR totals, never a rounded or averaged NRR.

    By default full/selected-results points carry the corresponding NRR
    evidence. Reset, rank and manual point bonuses carry no NRR. Percentage
    carry can opt into proportionally weighted totals via nrr_mode.
    """
    from models import TournamentStage, TournamentMatch
    carry = stage.config.get("carry", {})
    points_mode = carry.get("mode", "reset")
    mode = carry.get("nrr_mode", points_mode if points_mode in ("full", "selected_results") else "reset")
    if mode == "reset" or stage.position <= 1:
        return {}
    if mode not in ("full", "selected_results", "percentage"):
        raise ValueError("Invalid NRR carry-over mode.")
    source = session.query(TournamentStage).filter_by(
        tournament_id=stage.tournament_id, position=stage.position - 1).one_or_none()
    if source is None:
        return {}
    members = [(m.team_id, "", 0) for m in _members(session, source)]
    matches = match_query(session, source).filter_by(status="completed").filter(
        TournamentMatch.stage.in_(scheduler.LEAGUE_STAGES)).all()
    if mode == "selected_results":
        eligible = set(carry.get("opponents", ids)) & set(ids)
        matches = [m for m in matches if {m.team1_id, m.team2_id} <= eligible]
    totals = standings.tally(members, matches, *_points(source), quota=quota)
    if mode in ("full", "percentage"):
        previous = _carry_nrr(session, source, [x[0] for x in members], quota)
        for tid, fields in previous.items():
            if tid in totals:
                for key, value in fields.items():
                    setattr(totals[tid], key, getattr(totals[tid], key) + value)
    weight = float(carry.get("percent", 0)) / 100 if mode == "percentage" else 1
    if not 0 <= weight <= 1:
        raise ValueError("NRR carry-over percentage must be between 0 and 100.")
    return {tid: {field: getattr(totals[tid], field) * weight
                  for field in standings.NRR_FIELDS} for tid in ids if tid in totals}


def stage_table(session, stage, *, through_round=None):
    from models import Tournament, TournamentMatch, TournamentTeam
    from sqlalchemy.orm import defer

    if stage.final_table is not None and through_round is None:
        return stage.final_table
    members = _members(session, stage)
    teams = {team.id: team for team in session.query(TournamentTeam).filter_by(
        tournament_id=stage.tournament_id)}
    query = match_query(session, stage).options(defer(TournamentMatch.scorecard_json)).filter_by(status="completed").filter(
        TournamentMatch.stage.in_(scheduler.LEAGUE_STAGES))
    if through_round is not None:
        query = query.filter(TournamentMatch.round_no <= through_round)
    matches = query.all()
    points = _points(stage)
    tour = session.get(Tournament, stage.tournament_id)
    quota = int(tour.overs or 0) * 6 if tour else None
    rows = standings.tally([(m.team_id, teams[m.team_id].name, 0) for m in members],
                          matches, *points, quota=quota)
    carried = _carry_nrr(session, stage, list(rows), quota)
    for tid, fields in carried.items():
        for key, value in fields.items():
            setattr(rows[tid], key, getattr(rows[tid], key) + value)
    kind = stage.config.get("tiebreak", "nrr_wins_h2h")
    for m in members:
        row = rows[m.team_id]
        row.match_points = row.points
        row.points += m.adjustment + m.starting_points
        row.sort_order = teams[m.team_id].sort_order
        row.group_no, row.pot_no = m.group_no, m.pot_no
        row.starting_points, row.adjustment = m.starting_points, m.adjustment
        row.points_adjust_note = m.adjustment_note
        maximum = row.played * max(points)
        row.points_percentage = row.match_points / maximum if maximum else 0
    rules = stage.config.get("tiebreak_order")
    if rules:
        ordered = _rank_by_rules(list(rows.values()), rules, matches, points)
    else:
        ordered = standings.order(rows.values(), kind, matches, points[0], points[1], points[3])
        if kind == "percentage":
            ordered.sort(key=lambda row: row.points_percentage, reverse=True)
    ranks = {}
    table = []
    for rank, row in enumerate(ordered, 1):
        ranks[row.group_no] = ranks.get(row.group_no, 0) + 1
        table.append(dict(vars(row), rank=rank, group_rank=ranks[row.group_no], nrr=row._nrr))
    return table


RANKING_RULES = {"points", "nrr", "wins", "head_to_head", "points_percentage", "priority"}


def _rank_by_rules(rows, rules, matches, points):
    from itertools import groupby

    for row in rows:
        row._nrr_sort = standings.nrr(row)
        row._nrr = round(row._nrr_sort, 3)
    groups = [sorted(rows, key=lambda row: (row.sort_order or 0, row.id))]
    for rule in rules:
        refined = []
        for group in groups:
            if rule == "head_to_head":
                ids = {row.id for row in group}
                meetings = [m for m in matches if m.team1_id in ids and m.team2_id in ids]
                mini = standings.tally([(row.id, row.name, 0) for row in group], meetings, *points)
                values = {row.id: mini[row.id].points for row in group}
            else:
                attribute = {"nrr": "_nrr_sort", "wins": "won", "priority": "sort_order"}.get(rule, rule)
                values = {row.id: (getattr(row, attribute) or 0) for row in group}
            ordered = sorted(group, key=lambda row: values[row.id], reverse=rule != "priority")
            refined.extend(list(tied) for _, tied in groupby(ordered, key=lambda row: values[row.id]))
        groups = refined
    return [row for group in groups for row in group]


def _qualification(stage, table, count, manual_ids=None):
    config = stage.config.get("qualification", {})
    if manual_ids is not None:
        ids = list(manual_ids)
    else:
        ids = []
        groups = config.get("per_group", {})
        if isinstance(groups, int):
            groups = {str(row["group_no"]): groups for row in table}
        for group, limit in groups.items():
            selected = [row["id"] for row in table
                        if row["group_no"] == int(group) and row["group_rank"] <= limit]
            if type(limit) is not int or limit < 0 or len(selected) != limit:
                raise ValueError(f"Group {group} cannot supply {limit} qualifiers.")
            ids.extend(selected)
        runners_up = config.get("best_runners_up", 0)
        runners = [row["id"] for row in table if row["group_rank"] == 2 and row["id"] not in ids]
        if type(runners_up) is not int or not 0 <= runners_up <= len(runners):
            raise ValueError("There are too few eligible group runners-up.")
        ids.extend(runners[:runners_up])
        ids.extend(config.get("wildcards", []))
        remaining = config.get("best_remaining", config.get("overall", count if not groups and not ids else 0))
        for row in table:
            if remaining and row["id"] not in ids:
                ids.append(row["id"])
                remaining -= 1
    if len(ids) != count or len(set(ids)) != count or set(ids) - {row["id"] for row in table}:
        raise ValueError(f"Qualification must select exactly {count} distinct stage teams.")
    return ids


def _bonuses(session, source, target, ids, table):
    carry = target.config.get("carry", {})
    mode = carry.get("mode", "reset")
    rows = {row["id"]: row for row in table}
    if mode == "reset":
        return {}
    if mode == "rank":
        values = carry.get("bonuses", [])
        return {team: values[rows[team]["rank"] - 1]
                for team in ids if rows[team]["rank"] <= len(values)}
    if mode == "manual":
        return {team: float(carry.get("points", {}).get(str(team), 0)) for team in ids}
    if mode in {"full", "percentage"}:
        rate = 1 if mode == "full" else float(carry.get("percent", 0)) / 100
        if not 0 <= rate <= 1:
            raise ValueError("Carry-over percentage must be between 0 and 100.")
        return {team: rows[team]["points"] * rate for team in ids}
    if mode == "selected_results":
        eligible = set(carry.get("opponents", ids)) & set(ids)
        matches = [m for m in match_query(session, source).filter_by(status="completed")
                   if {m.team1_id, m.team2_id} <= eligible]
        return {team: row.points for team, row in standings.tally(
            [(team, "", 0) for team in ids], matches, *_points(source)).items()}
    raise ValueError("Unknown points carry-over mode.")


def preview(session, stage, *, manual_ids=None):
    from models import TournamentStage

    source = session.query(TournamentStage).filter_by(
        tournament_id=stage.tournament_id, position=stage.position - 1).one_or_none()
    if source is None:
        ids, bonuses = _team_ids(session, stage.tournament_id), {}
    else:
        if source.state not in {"completed", "archived"}:
            raise ValueError("Finish the previous stage before qualifying teams.")
        table = stage_table(session, source)
        ids = _qualification(source, table, stage.config["teams"], manual_ids)
        bonuses = _bonuses(session, source, stage, ids, table)
    from math import isfinite
    if any(not isfinite(value) for value in bonuses.values()):
        raise ValueError("Starting points must be finite numbers.")
    if len(ids) != stage.config["teams"]:
        raise ValueError("The stage field has changed. Save the stage plan again.")
    if stage.config["format"] in BRACKET_FORMATS:
        return ids, bonuses, None
    return ids, bonuses, fixture_plan(stage.config, ids)


def publish(session, tid, position, *, actor=None, manual_ids=None, expected_revision=None):
    """Atomically qualify and generate one stage. Retries reuse published rows."""
    from models import TournamentMatch, TournamentStage, TournamentStageMembership

    tour = _lock(session, tid)
    stage = session.query(TournamentStage).filter_by(tournament_id=tid, position=position).one_or_none()
    if stage is None:
        raise ValueError("Stage not found.")
    if stage.state in {"active", "completed", "archived"}:
        return 0
    if tour.status in {"completed", "cancelled"}:
        raise ValueError("This tournament has ended.")
    if expected_revision is not None and stage.source_revision != expected_revision:
        raise ValueError("The qualification preview changed. Reload it before publishing.")
    if active_stage(session, tid):
        raise ValueError("Complete the active stage before publishing another.")
    if stage.state not in {"draft", "ready", "awaiting qualification"} or (position > 1 and stage.state == "draft"):
        raise ValueError("This stage is not ready to publish.")
    ids, bonuses, plan = preview(session, stage, manual_ids=manual_ids)
    fmt = stage.config["format"]
    if plan:
        rounds, pots, groups, report = plan
    else:
        groups, pots = dict.fromkeys(ids, 1), []
    pot_map = {team: i for i, pot in enumerate(pots, 1) for team in pot}
    for seed, team in enumerate(ids, 1):
        session.add(TournamentStageMembership(stage_id=stage.id, team_id=team, seed=seed,
                   group_no=groups[team], pot_no=pot_map.get(team), starting_points=bonuses.get(team, 0)))
    if plan:
        number = knockout_service._max_match_no(session, tid)
        fixtures = []
        for rno, pairs in enumerate(rounds, 1):
            for home, away in pairs:
                number += 1
                fixtures.append(TournamentMatch(
                    tournament_id=tid, tournament_stage_id=stage.id, status="scheduled",
                    stage="league", round_no=rno, league_phase=report["phases"].get(rno),
                    match_no=number, team1_id=home, team2_id=away,
                    home_team_id=None if stage.config.get("neutral") else home,
                    pitch_type=stage.config.get("pitch"), venue=stage.config.get("venue")))
        session.add_all(fixtures)
    elif fmt == "ipl":
        fixtures = knockout_service._build_ipl_playoffs(session, tid, [SimpleNamespace(id=team) for team in ids])
    elif fmt == "custom":
        import json
        fixtures = knockout_service._build_custom(session, tid, json.dumps(stage.config.get("bracket", {})),
                                                  seed_ids=ids)
    else:
        fixtures = knockout_service._build_single_elim(session, tid, ids)
    for fixture in fixtures:
        fixture.tournament_stage_id = stage.id
    if not fixtures:
        raise ValueError("The stage generated no fixtures.")
    _assign_conditions(session, tour, stage, fixtures)
    # Snapshot inherited points/tiebreak rules at publication; do not change
    # already published stages or their historical standings.
    inherited_points = dict(win=tour.points_win, tie=tour.points_tie,
                            loss=tour.points_loss, no_result=tour.points_no_result)
    inherited_points.update(stage.config.get("points", {}))
    stage.config = dict(stage.config, points=inherited_points,
                        tiebreak=stage.config.get("tiebreak") or tour.tiebreak or "nrr_wins_h2h")
    stage.state = "active"
    from services import match_days
    by_day = match_days.enabled(tour)  # the calendar simply goes on into this stage
    if not by_day:
        scheduler.clear_phased_release(tour)
        tour.round_deadline_at = None
    tour.schedule_generated = True
    tour.knockout_generated = fmt in BRACKET_FORMATS
    tour.fixture_open_through = 0
    tour.fixture_next_release_at = None
    tour.fixtures_all_at_once = False
    tour.fixture_release_mode = scheduler.MATCHDAY if by_day else "rolling"
    tour.round_tracked = 0
    tour.recap_round = 0
    session.flush()
    if by_day:
        match_days.sync(session, tour)
    else:
        scheduler.configure_release(session, tour, stage.config.get("release_mode", "rolling"),
                                    stage.config.get("batch_size", 1), stage.config.get("batch_hours", 48))
        from services import tournament_watch
        tournament_watch.set_round_hours(session, tour, stage.config.get("deadline_hours"))
    _event(session, stage, "published", qualified=ids, starting_points=bonuses, actor=actor,
           manual=manual_ids is not None, revision=stage.source_revision)
    for future in stages(session, tid):
        if future.position > position and future.state == "draft":
            future.state = "locked"
    session.flush()
    _announce_publication(session, tour, stage, ids, bonuses, pots, fixtures)
    return len(fixtures)


def _assign_conditions(session, tour, stage, fixtures, *, extending=False):
    """Apply stage overrides, otherwise inherit current tournament conditions.

    Existing fixtures are history for quota and rotation planning, not targets
    for writes. Playoff-specific configured surfaces take precedence.
    """
    from random import Random
    from models import TournamentMatch, TournamentTeam
    from sqlalchemy.orm import defer
    from services import tournament_stadiums
    from services.tournament_match_settings import playoff_settings, is_playoff

    config = stage.config
    rng = Random(f"{config.get('pitch_seed', config.get('seed', 0))}:{fixtures[0].match_no if fixtures else 0}")
    mode = config.get("pitch_mode") or ("fixture" if config.get("pitch") else
                                        tour.pitch_mode or scheduler.PITCH_MODE_HOST)
    if not extending:
        tour.pitch_mode = mode
    shared = {}
    home_pitches = scheduler._home_pitch_map(session, tour.id) if mode == "home" else {}
    ground = tournament_stadiums.resolve(config["venue"]) if config.get("venue") else None
    teams = session.query(TournamentTeam).filter_by(tournament_id=tour.id).all()
    stadiums = {team.id: team.home_stadium for team in teams if team.home_stadium}
    playoff = playoff_settings(tour)
    new = {id(f) for f in fixtures}
    history = [f for f in session.query(TournamentMatch).options(defer(TournamentMatch.scorecard_json))
               .filter_by(tournament_id=tour.id).all() if id(f) not in new]
    round_usage = Counter()
    seen_rounds = set()
    for f in history:
        if f.tournament_stage_id != stage.id:
            continue
        key = (f.tournament_stage_id, f.round_no)
        if f.pitch_type in scheduler.FIXTURE_PITCHES and key not in seen_rounds:
            seen_rounds.add(key)
            round_usage[f.pitch_type] += 1
    preferred = []
    for fixture in fixtures:
        if is_playoff(fixture) and playoff.get("pitches"):
            fixture.pitch_type = rng.choice(playoff["pitches"])
        elif config.get("pitch"):
            fixture.pitch_type = config["pitch"]
        elif mode == "round":
            if fixture.round_no not in shared:
                low = min(round_usage[p] for p in scheduler.FIXTURE_PITCHES)
                shared[fixture.round_no] = rng.choice([p for p in scheduler.FIXTURE_PITCHES
                                                        if round_usage[p] == low])
                round_usage[shared[fixture.round_no]] += 1
            fixture.pitch_type = shared[fixture.round_no]
        elif mode == "ground" and is_playoff(fixture):
            fixture.pitch_type = scheduler.pick_pitch("fixture", rng=rng)
        elif mode in {"fixture", "home", "ground"}:
            fixture.pitch_type = scheduler.pick_pitch(mode, fixture.home_team_id, home_pitches, rng)
        elif mode in scheduler.PREFERRED_MODES:
            preferred.append(fixture)
        fixture.venue = (tournament_stadiums.venue_for(fixture, tour, stadiums, rng)
                         if is_playoff(fixture) and playoff.get("stadiums") else
                         ground or tournament_stadiums.venue_for(fixture, tour, stadiums, rng))
    if preferred:
        tour_list = scheduler.tour_preferred_pitches(tour)
        team_lists = {t.id: scheduler.team_preferred_pitches(t, scheduler.preferred_limit(tour))
                      for t in teams}
        slots = []
        for f in history + preferred:
            if is_playoff(f) and playoff.get("pitches"):
                continue
            if id(f) not in new and not f.pitch_type:
                continue
            decider, pool = scheduler._preferred_slot(mode, f, tour_list, team_lists)
            slots.append(dict(id=id(f), decider=decider, pool=pool,
                              pitch=None if id(f) in new else f.pitch_type))
        pitches = scheduler.plan_preferred_pitches(slots, scheduler.preferred_pct(tour), rng=rng)
        for f in preferred:
            f.pitch_type = pitches[id(f)]


def regenerate_round_pitches(session, tid, position, *, expected_revision, actor=None, rng=None):
    """Randomize one surface per unstarted round in the selected league stage.

    A started round retains its historical surface. No fixture is deleted,
    rescheduled, or re-qualified; membership and release state stay intact.
    """
    from random import SystemRandom
    from models import TournamentMatch
    from sqlalchemy.orm import defer

    tour = _lock(session, tid)
    stage = next((s for s in stages(session, tid) if s.position == position), None)
    if (not stage or stage.config.get("format") not in LEAGUE_FORMATS
            or tour.status in {"completed", "cancelled"}):
        raise ValueError("Choose a league stage in an ongoing tournament.")
    if stage.source_revision != expected_revision:
        raise ValueError("The stage has changed. Reload before regenerating pitches.")
    config = dict(stage.config)
    previous_mode = config.get("pitch_mode") or tour.pitch_mode
    previous_pitch = config.pop("pitch", None)
    config["pitch_mode"] = scheduler.PITCH_MODE_ROUND
    rng = rng or SystemRandom()
    config["pitch_seed"] = rng.randrange(2**63)
    if stage.state in {"draft", "locked", "ready", "awaiting qualification"}:
        # Upcoming stages have no fixtures yet; publication will use this mode.
        stage.config = config
        stage.source_revision += 1
        _event(session, stage, "round pitch policy set", actor=actor,
               previous_mode=previous_mode, previous_pitch=previous_pitch)
        session.flush()
        return None
    if stage.state != "active":
        raise ValueError("Completed or archived stages cannot be changed.")
    rows = (match_query(session, stage).options(defer(TournamentMatch.scorecard_json))
            .order_by(TournamentMatch.round_no, TournamentMatch.match_no, TournamentMatch.id)
            .populate_existing().with_for_update().all())
    rounds = {}
    for fx in rows:
        if fx.stage not in scheduler.LEAGUE_STAGES or not fx.round_no:
            raise ValueError("Every fixture must belong to a numbered league round.")
        rounds.setdefault(fx.round_no, []).append(fx)
    if not rounds:
        raise ValueError("No published fixtures to regenerate.")
    usage = Counter()
    frozen, todo = {}, []
    for no, fixtures in rounds.items():
        started = [f for f in fixtures if f.status != "scheduled" or f.match_id is not None]
        if started:
            pitches = {f.pitch_type for f in fixtures}
            if len(pitches) != 1 or not pitches.issubset(scheduler.FIXTURE_PITCHES):
                raise ValueError(f"Round {no} has started without a shared valid pitch. "
                                 "Cannot change its historical conditions.")
            pitch = next(iter(pitches))
            frozen[no] = pitch
            usage[pitch] += 1
        else:
            todo.append(no)
    if not todo:
        raise ValueError("Every round has started; there are no pitches to regenerate.")
    plan = {}
    for no in todo:
        least = min(usage[p] for p in scheduler.FIXTURE_PITCHES)
        pitch = rng.choice([p for p in scheduler.FIXTURE_PITCHES if usage[p] == least])
        plan[no] = pitch
        usage[pitch] += 1
    # Ensure a complete reroll is visibly new when possible, while keeping
    # the balanced pitch counts unchanged.
    if len(todo) > 1 and all(all(f.pitch_type == plan[no] for f in rounds[no]) for no in todo):
        first = todo[0]
        other = next((no for no in todo[1:] if plan[no] != plan[first]), None)
        if other is not None:
            plan[first], plan[other] = plan[other], plan[first]
    old = {str(no): sorted({f.pitch_type or "Unassigned" for f in rounds[no]}) for no in todo}
    for no, pitch in plan.items():
        for fx in rounds[no]:
            fx.pitch_type = pitch
    stage.config = config
    tour.pitch_mode = scheduler.PITCH_MODE_ROUND
    stage.source_revision += 1
    _event(session, stage, "round pitches redrawn", actor=actor,
           previous_mode=previous_mode, previous_pitch=previous_pitch,
           previous=old, pitches={str(no): p for no, p in plan.items()},
           locked_rounds={str(no): p for no, p in frozen.items()})
    session.flush()
    return dict(pitches=plan, locked_rounds=frozen,
                fixtures=sum(len(rounds[no]) for no in plan))


def advance(session, tid):
    """Freeze the final table and prepare the next stage after all results exist."""
    from models import TournamentMatch, TournamentStage

    _lock(session, tid)
    stage = active_stage(session, tid)
    if stage is None or match_query(session, stage).filter(
        TournamentMatch.status != "completed"
    ).first():
        return 0
    if stage.config["format"] in BRACKET_FORMATS and not match_query(session, stage).filter_by(
        stage="final", status="completed"
    ).filter(TournamentMatch.winner_team_id.is_not(None)).first():
        return 0
    stage.final_table = stage_table(session, stage)
    stage.state = "completed"
    _event(session, stage, "completed", table=stage.final_table)
    session.flush()
    following = session.query(TournamentStage).filter_by(tournament_id=tid, position=stage.position + 1).one_or_none()
    if not following:
        from services.tournament_service import set_status
        set_status(session, tid, "completed")
        return 0
    following.state = "awaiting qualification"
    following.source_revision += 1
    try:
        ids, bonuses, plan = preview(session, following)
        following.state = "ready"
        _event(session, following, "qualification preview", revision=following.source_revision,
               qualified=ids, starting_points=bonuses, fixtures=plan[3]["total_fixtures"] if plan else None)
    except (ValueError, KeyError, TypeError) as exc:
        _event(session, following, "qualification blocked", revision=following.source_revision,
               reason=str(exc))
        return 0
    if following.config.get("automatic") and not following.config.get("require_revalidation"):
        try:
            with session.begin_nested():
                return publish(session, tid, following.position, actor="automatic")
        except (ValueError, KeyError, TypeError) as exc:
            _event(session, following, "publication blocked", reason=str(exc))
    return 0


def guard_legacy_schedule(session, tid):
    if is_enabled(session, tid):
        raise ValueError("Manage this tournament's schedule through Tournament Studio.")


def current_table_stage(session, tid):
    from models import TournamentStage

    eligible = session.query(TournamentStage).filter(
        TournamentStage.tournament_id == tid,
        TournamentStage.state.in_(("active", "completed", "archived"))
    ).order_by(TournamentStage.position.desc()).all()
    return next((stage for stage in eligible if stage.config["format"] in LEAGUE_FORMATS), None)


def rollback(session, tid, position, *, actor=None):
    """Withdraw a published stage only while every fixture is untouched."""
    tour = _lock(session, tid)
    stage = active_stage(session, tid)
    if stage is None or stage.position != position:
        raise ValueError("Only the active stage can be withdrawn.")
    _withdraw(session, stage, actor)
    tour.knockout_generated = False
    tour.schedule_generated = position > 1


def archive(session, tid, position, *, actor=None):
    from models import TournamentStage

    tour = _lock(session, tid)
    stage = session.query(TournamentStage).filter_by(tournament_id=tid, position=position).one_or_none()
    if stage and stage.state == "archived":
        return
    if tour.status != "completed" or not stage or stage.state != "completed":
        raise ValueError("Archive a completed stage after the tournament ends.")
    stage.state = "archived"
    _event(session, stage, "archived", actor=actor)


def _withdraw(session, stage, actor):
    from models import TournamentMatch, TournamentStageMembership

    fixtures = match_query(session, stage)
    if fixtures.filter((TournamentMatch.status != "scheduled") |
                       TournamentMatch.match_id.is_not(None)).first():
        raise ValueError("The downstream stage has started. Resolve it explicitly before "
                         "changing qualification.")
    from models import TournamentChannelPost
    session.query(TournamentChannelPost).filter(
        TournamentChannelPost.tournament_id == stage.tournament_id,
        TournamentChannelPost.event_key.like(f"studio:{stage.id}:{stage.source_revision}:%"),
        TournamentChannelPost.status.in_(("pending", "failed")),
    ).update({TournamentChannelPost.status: "cancelled"}, synchronize_session="fetch")
    fixtures.delete(synchronize_session="fetch")
    session.query(TournamentStageMembership).filter_by(stage_id=stage.id).delete(
        synchronize_session="fetch")
    stage.state = "awaiting qualification" if stage.position > 1 else "ready"
    stage.source_revision += 1
    _event(session, stage, "withdrawn", actor=actor, revision=stage.source_revision)
    session.flush()


def prepare_result_reset(session, fixture):
    """Invalidate a qualification preview before a previous result is reset."""
    from models import TournamentMatch, TournamentStage

    tour = _lock(session, fixture.tournament_id)
    session.refresh(fixture)
    stage = session.get(TournamentStage, fixture.tournament_stage_id)
    if stage.state == "archived":
        raise ValueError("Archived stage results are locked.")
    if fixture.stage == "final" and tour.awards_given_at:
        raise ValueError("This final has settled awards. Resolve payouts before resetting it.")
    for next_id in (fixture.feeds_winner_to_id, fixture.feeds_loser_to_id):
        dependent = session.get(TournamentMatch, next_id) if next_id else None
        if dependent and dependent.status != "scheduled":
            raise ValueError("A dependent bracket fixture has started.")
    if stage.state != "completed":
        return
    following = session.query(TournamentStage).filter_by(
        tournament_id=tour.id, position=stage.position + 1).one_or_none()
    if following:
        if following.state == "active":
            _withdraw(session, following, "result reset")
        if following.state in {"completed", "archived"}:
            raise ValueError("A downstream stage is complete. Resolve qualification explicitly.")
        following.state = "locked"
        following.config = dict(following.config, require_revalidation=True)
        following.source_revision += 1
        _event(session, following, "preview invalidated", revision=following.source_revision,
               fixture_id=fixture.id)
    stage.state = "active"
    stage.final_table = None
    if tour.status == "completed":
        tour.status = "active"
        tour.completed_at = None
    tour.knockout_generated = stage.config["format"] in BRACKET_FORMATS
    tour.fixture_open_through = fixture.round_no
    tour.fixture_next_release_at = None
    if tour.fixture_release_mode != "matchday":
        tour.fixtures_all_at_once = stage.config.get("release_mode") == "all"
        tour.fixture_release_mode = stage.config.get("release_mode", "rolling")
        tour.fixture_round_window = stage.config.get("batch_size", 1)
    _event(session, stage, "result reset", fixture_id=fixture.id)


def amend_next_stage(session, tid, position, carry, *, actor=None):
    from models import TournamentStage

    _lock(session, tid)
    stage = session.query(TournamentStage).filter_by(tournament_id=tid, position=position).one_or_none()
    if not stage or stage.state not in {"awaiting qualification", "locked", "draft", "ready"}:
        raise ValueError("Starting points are locked once the stage is active.")
    stage.config = dict(stage.config, carry=carry)
    if stage.state in {"awaiting qualification", "ready"}:
        preview(session, stage)
    stage.source_revision += 1
    _event(session, stage, "carry updated", actor=actor, carry=carry)


def set_adjustment(session, tid, stage_id, team_id, adjustment, *, reason, actor=None):
    from models import TournamentStage, TournamentStageMembership

    _lock(session, tid)
    stage = session.get(TournamentStage, stage_id)
    member = session.get(TournamentStageMembership, (stage_id, team_id))
    if (not stage or stage.tournament_id != tid or stage.state != "active" or not member
            or stage.config["format"] not in LEAGUE_FORMATS):
        raise ValueError("Adjustments require an active stage participant.")
    if not reason.strip():
        raise ValueError("Enter a reason for the points adjustment.")
    from services.tournament_service import MAX_POINTS_ADJUST
    value = int(adjustment)
    if abs(value) > MAX_POINTS_ADJUST:
        raise ValueError(f"Points adjustment must be between −{MAX_POINTS_ADJUST} and +{MAX_POINTS_ADJUST}.")
    previous = member.adjustment
    member.adjustment = value
    member.adjustment_note = reason.strip()[:200] if value else None
    _event(session, stage, "points adjustment", team_id=team_id, previous=previous,
           adjustment=member.adjustment, reason=reason, actor=actor)
    session.flush()


def _announce_publication(session, tour, stage, ids, bonuses, pots, fixtures):
    from models import TournamentStage, TournamentTeam
    from services import tournament_channels as channels

    if not channels.channels(tour):
        return
    names = {team.id: team.name for team in session.query(TournamentTeam).filter_by(
        tournament_id=tour.id)}
    announcements = {}
    if stage.position == 1:
        announcements["format"] = " → ".join(s.name for s in stages(session, tour.id))
    else:
        announcements["qualified"] = "\n".join(
            f"{seed}. {names[team]}" + (f" ({bonuses[team]:+g} starting points)" if bonuses.get(team) else "")
            for seed, team in enumerate(ids, 1))
        previous = session.query(TournamentStage).filter_by(
            tournament_id=tour.id, position=stage.position - 1).one()
        eliminated = [names[member.team_id] for member in _members(session, previous)
                      if member.team_id not in ids]
        if eliminated:
            announcements["eliminated"] = "\n".join(eliminated)
    if pots:
        announcements["pots"] = "\n".join(
            f"Pot {i}: " + ", ".join(names[team] for team in pot)
            for i, pot in enumerate(pots, 1))
    first = [f"{names.get(f.team1_id, f.slot1_label)} vs {names.get(f.team2_id, f.slot2_label)}"
             for f in fixtures if f.round_no == 1 or stage.config["format"] in BRACKET_FORMATS]
    from services.tournament_watch import _fixtures_cmd

    announcements["fixtures"] = f"{len(fixtures)} fixtures\n" + "\n".join(first) + f"\nSee {_fixtures_cmd(tour)}."
    bracket = None
    if stage.config["format"] in BRACKET_FORMATS:
        from services import bracket_image
        bracket = bracket_image.render(session, tour)
    for kind, body in announcements.items():
        caption = f"{tour.name} · {stage.name}\n{kind.title()}\n{body}"
        channels.queue(session, tour, f"studio:{stage.id}:{stage.source_revision}:{kind}",
                       "stage", caption, bracket if kind == "fixtures" else None, parse_mode=None)


def published_fairness(session, stage):
    """Report the saved fixture orientation, including matches played batting first away."""
    from models import TournamentMatch
    from sqlalchemy.orm import defer
    members = _members(session, stage)
    fixtures = (match_query(session, stage).options(defer(TournamentMatch.scorecard_json))
                .order_by("round_no", "match_no").all())
    pots = {}
    for member in members:
        if member.pot_no:
            pots.setdefault(member.pot_no, []).append(member.team_id)
    rounds = [[] for _ in range(max((f.round_no for f in fixtures), default=0))]
    neutral = Counter()
    for fixture in fixtures:
        if fixture.home_team_id is None:
            neutral.update((fixture.team1_id, fixture.team2_id))
        pair = (fixture.team1_id, fixture.team2_id)
        if fixture.home_team_id == fixture.team2_id:
            pair = pair[::-1]
        rounds[fixture.round_no - 1].append(pair)
    strengths = {int(team): float(value) for team, value in stage.config.get("strengths", {}).items()}
    report = fairness_report([member.team_id for member in members], rounds,
                             pots=[pots[key] for key in sorted(pots)], strengths=strengths)
    report["pot_by_team"] = {member.team_id: member.pot_no for member in members if member.pot_no}
    report["neutral_venues"] = stage.config.get("neutral", False)
    report["seeding_basis"] = stage.config.get("seeding_basis", stage.config.get("seeding"))
    if report["neutral_venues"]:
        report["violations"] = [message for message in report["violations"]
                                if "home and away" not in message]
        for team, row in report["teams"].items():
            row.update(home=0, away=0, neutral=neutral[team], longest_home_run=0, longest_away_run=0)
    return report


def queue_finalists(session, fixture):
    """Use the same publication ledger for the known final pairing."""
    from models import Tournament, TournamentMatch, TournamentStage, TournamentTeam
    from services import tournament_channels as channels

    tour = session.get(Tournament, fixture.tournament_id)
    if not tour or not channels.channels(tour):
        return
    stage = session.get(TournamentStage, fixture.tournament_stage_id)
    final = match_query(session, stage).filter(
        TournamentMatch.stage == "final", TournamentMatch.status == "scheduled",
        TournamentMatch.team1_id.is_not(None), TournamentMatch.team2_id.is_not(None)
    ).first()
    if final is None:
        return
    first = session.get(TournamentTeam, final.team1_id)
    second = session.get(TournamentTeam, final.team2_id)
    caption = f"{tour.name} · {stage.name}\nFinalists\n{first.name} vs {second.name}"
    channels.queue(session, tour, f"studio:{stage.id}:{stage.source_revision}:finalists",
                   "stage", caption, None)


def amend_unpublished_stage(session, tid, position, spec, *, expected_revision, actor=None):
    """Update an upcoming stage after the field is known and revalidate the preview."""
    tour = _lock(session, tid)
    plan = stages(session, tid)
    stage = next((item for item in plan if item.position == position), None)
    if stage is None or stage.state not in {"locked", "ready", "awaiting qualification"}:
        raise ValueError("Choose an unpublished stage after the opening stage starts.")
    if stage.source_revision != expected_revision:
        raise ValueError("The stage preview changed. Reload it before editing.")
    _validate_config([spec if item.id == stage.id else item.config for item in plan],
                     len(_team_ids(session, tid)))
    before = stage.config
    stage.config = deepcopy(spec)
    stage.name = spec["name"]
    if spec["format"] == "pbrr":
        _snapshot_seeding(session, tour, stage.config)
    if stage.state != "locked":
        preview(session, stage)
        stage.state = "ready"
    stage.source_revision += 1
    _event(session, stage, "configuration changed", actor=actor, previous=before, config=stage.config)


def record_result_resolution(session, tid, position, fixture_id, note, *, actor=None):
    """Record the administrator's decision to retain a contested result and field."""
    from models import TournamentMatch

    _lock(session, tid)
    stage = next((item for item in stages(session, tid) if item.position == position), None)
    fixture = session.get(TournamentMatch, fixture_id)
    if not stage or not fixture or fixture.tournament_stage_id != stage.id or fixture.status != "completed":
        raise ValueError("Enter a completed fixture belonging to this stage.")
    if not note.strip():
        raise ValueError("Record the reason for retaining the official result.")
    _event(session, stage, "result resolution", fixture_id=fixture.id, match_no=fixture.match_no,
           decision="retain recorded result and any published qualification", note=note.strip(), actor=actor)
