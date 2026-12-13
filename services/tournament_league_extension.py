"""Append-only round robin extensions for active Studio league stages."""
from collections import Counter
from itertools import combinations

from services import league_schedule_service as scheduler
from services.partial_round_robin import build_schedule


def extension_rounds(ids, fixtures, target, *, min_spacing=1, neutral=False):
    """Plan new rounds against existing unordered pair counts.

    Preserve every fixture, including unplayed ones. 1.5 RR starts from a
    complete single RR; double RR can also complete an existing repeat phase.
    """
    ids = list(ids)
    if target not in ("partial", "double"):
        raise ValueError("Choose 1.5 or double round robin.")
    valid = {frozenset(pair) for pair in combinations(ids, 2)}
    counts, homes, latest, seen = Counter(), {}, {}, set()
    for fx in fixtures:
        pair = frozenset((fx.team1_id, fx.team2_id))
        if pair not in valid or not fx.round_no or any(
                (fx.round_no, team) in seen for team in pair):
            raise ValueError("Existing fixtures are not a valid combined round robin.")
        seen.update((fx.round_no, team) for team in pair)
        counts[pair] += 1
        homes.setdefault(pair, fx.home_team_id)
        latest[pair] = max(latest.get(pair, 0), fx.round_no)
    if set(counts) != valid or any(n > 2 for n in counts.values()):
        raise ValueError("Extension requires every pair to meet once or twice already.")
    if target == "partial":
        if any(n != 1 for n in counts.values()):
            raise ValueError("1.5 RR requires a single RR. To extend an existing repeat phase choose double RR.")
        source = [r["pairs"] for r in build_schedule(ids)["rounds"] if r["phase"] == 2]
    else:
        source = [[(a,b) for a,b in pairs if counts[frozenset((a,b))] == 1]
                  for pairs in scheduler.round_robin_rounds(ids)]
    pending = []
    for pairs in source:
        round_pairs = []
        for a,b in pairs:
            pair = frozenset((a,b))
            # The original batting slots can have swapped during settlement.
            # Only the stored home team identifies the original home leg.
            if not neutral and homes[pair] == a:
                a,b = b,a
            round_pairs.append((a,b))
        if round_pairs:
            pending.append(round_pairs)
    # Choose only rounds respecting the existing minimum rematch spacing.
    # Do not silently relax the requirement or insert empty rounds.
    out = []
    next_round = max(latest.values(), default=0) + 1
    while pending:
        i = next((i for i, pairs in enumerate(pending) if all(
            next_round - latest[frozenset(pair)] >= min_spacing for pair in pairs)), None)
        if i is None:
            raise ValueError("Cannot append these rounds with the existing minimum rematch spacing. No fixtures changed.")
        out.append(pending.pop(i))
        next_round += 1
    final_games = Counter(team for pair, n in counts.items() for team in pair for _ in range(n))
    final_games.update(t for pairs in out for pair in pairs for t in pair)
    if max(final_games.values()) - min(final_games.values()) > 1:
        raise ValueError("Extension would unbalance the number of matches per team.")
    return out


def extend(session, tid, position, target, *, expected_revision, actor=None):
    from models import TournamentMatch
    from services import tournament_studio as studio, knockout_service
    from sqlalchemy.orm import defer

    tour = studio._lock(session, tid)
    stage = studio.active_stage(session, tid)
    if (not stage or stage.position != position or tour.status not in ("active", "paused")
            or stage.config["format"] not in ("single", "partial", "double", "pbrr", "two_group_partial")
            or stage.config.get("group_schedule", "all") != "all"):
        raise ValueError("Choose an active combined league stage before qualification is published.")
    if stage.source_revision != expected_revision:
        raise ValueError("The stage changed. Reload before extending.")
    if any(s.position > position and s.state not in ("locked", "draft") for s in studio.stages(session, tid)):
        raise ValueError("A later stage has already started qualification or publication.")
    rows = (studio.match_query(session, stage).options(defer(TournamentMatch.scorecard_json))
            .order_by(TournamentMatch.round_no, TournamentMatch.match_no).all())
    ids = [m.team_id for m in studio._members(session, stage)]
    if not rows or len(ids) < 2:
        raise ValueError("No existing league schedule to extend.")
    if any(f.stage not in scheduler.LEAGUE_STAGES for f in rows):
        raise ValueError("Knockout fixtures cannot be extended.")
    config = dict(stage.config)
    neutral = bool(config.get("neutral", False))
    rounds = extension_rounds(ids, rows, target, min_spacing=config.get("min_spacing", 1),
                             neutral=neutral)
    if not rounds:
        return 0
    base_round = max(f.round_no for f in rows)
    number = knockout_service._max_match_no(session, tid)
    fixtures = []
    for offset, pairs in enumerate(rounds, 1):
        for a,b in pairs:
            number += 1
            fixtures.append(TournamentMatch(tournament_id=tid, tournament_stage_id=stage.id,
                status="scheduled", stage="league", team1_id=a, team2_id=b,
                home_team_id=None if neutral else a, round_no=base_round+offset,
                match_no=number, league_phase=2))
    session.add_all(fixtures)
    session.flush()
    # Do not reassign existing pitches, venues, release state, deadlines or IDs.
    studio._assign_conditions(session, tour, stage, fixtures, extending=True)
    # Changing to full coverage supersedes repeat-pot quotas, not team membership
    # or standings/qualification rules. Keep the prior configuration in the audit.
    before = dict(config)
    config["format"] = target
    config["target"] = 2*(len(ids)-1) if target == "double" else 1.5*(len(ids)-1)
    stage.config = config
    stage.source_revision += 1
    studio._event(session, stage, "league extended", actor=actor, previous=before,
                  target=target, added=len(fixtures), preserved=len(rows),
                  first_new_round=base_round+1, last_new_round=base_round+len(rounds))
    from services import tournament_channels
    if tournament_channels.channels(tour):
        caption = (f"{tour.name} · {stage.name}\nLeague extended to "
                   f"{'double' if target == 'double' else '1.5'} round robin\n"
                   f"{len(fixtures)} new fixtures · {len(rows)} existing fixtures preserved\n"
                   f"Rounds {base_round+1}–{base_round+len(rounds)}")
        tournament_channels.queue(session, tour, f"studio:{stage.id}:{stage.source_revision}:extension",
                                  "stage", caption, None)
    session.flush()
    return len(fixtures)
