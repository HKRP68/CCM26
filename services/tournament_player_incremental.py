"""Incremental, reversible aggregates over immutable fixture contributions.

The first rebuild creates an index. Subsequent ordinary match completions
fold only affected players' indexed contributions, in fixture ID order (not
completion order). This preserves historic owner/name precedence and unknown
POTM/hattrick evidence. Every correction/removal still rebuilds from source.
"""
import json

_SUM_FIELDS = ("matches", "bat_innings", "bat_runs", "bat_balls", "bat_fours",
               "bat_sixes", "bat_outs", "bowl_innings", "bowl_wickets",
               "bowl_runs", "bowl_balls", "fifties", "hundreds", "ducks",
               "three_fers", "five_fers")
_UNKNOWN_FIELDS = ("potm", "hattricks")


def identity_key(identity):
    return json.dumps(identity, ensure_ascii=False, separators=(",", ":"))


def merge_contribution(left, right):
    """Equivalent to folding the later fixture's player lines into left."""
    if left is None:
        return dict(right)
    from services.tournament_service import _better_figure
    for field in _SUM_FIELDS:
        left[field] += right[field]
    for field in _UNKNOWN_FIELDS:
        left[field] = (None if left[field] is None or right[field] is None
                       else left[field] + right[field])
    for field in ("user_id", "player_id", "roster_id"):
        if left.get(field) is None:
            left[field] = right.get(field)
    for field in ("name", "team_name"):
        if right.get(field):
            left[field] = right[field]
    if right["highest_score"] > left["highest_score"]:
        left["highest_score"] = right["highest_score"]
        left["highest_score_not_out"] = right["highest_score_not_out"]
    elif right["highest_score"] == left["highest_score"]:
        left["highest_score_not_out"] = bool(left["highest_score_not_out"] or right["highest_score_not_out"])
    if right["best_bowl_runs"] >= 0 and _better_figure(
            right["best_bowl_wickets"], right["best_bowl_runs"],
            left["best_bowl_wickets"], left["best_bowl_runs"]):
        left["best_bowl_wickets"] = right["best_bowl_wickets"]
        left["best_bowl_runs"] = right["best_bowl_runs"]
    return left


def _contributions(match):
    from services.tournament_service import _aggregate_player_stats, _scorecard_player_lines
    return {identity_key(k): v for k,v in
            _aggregate_player_stats(_scorecard_player_lines([match])).items()}


def _source_count(session, tid):
    from models import TournamentMatch
    return session.query(TournamentMatch.id).filter(
        TournamentMatch.tournament_id==tid, TournamentMatch.scorecard_json.isnot(None)).count()


def rebuild_index(session, tid, matches):
    from models import TournamentPlayerContribution as Entry, TournamentPlayerContributionRevision as Revision
    # Also flushes pending aggregate rows before any subsequent recomputation
    # in the same caller-owned transaction.
    session.flush()
    session.query(Entry).filter_by(tournament_id=tid).delete(synchronize_session="fetch")
    count = 0
    for match in matches:
        if match.scorecard_json is not None:
            count += 1
        for key, acc in _contributions(match).items():
            session.add(Entry(fixture_id=match.id, tournament_id=tid,
                              identity_key=key, aggregate_json=json.dumps(acc, default=str)))
    revision = session.get(Revision, tid)
    if revision is None:
        revision = Revision(tournament_id=tid)
        session.add(revision)
    revision.source_count = count
    session.flush()


def append_player_stats(session, tid, match):
    from models import TournamentPlayerContribution as Entry, TournamentPlayerContributionRevision as Revision
    from models import TournamentPlayerStats as Stats
    from services.tournament_service import player_identity
    revision = session.get(Revision, tid)
    if (revision is None or match.tournament_id != tid or match.status != "completed"
            or match.scorecard_json is None or _source_count(session, tid) != revision.source_count+1
            or session.query(Entry.fixture_id).filter_by(fixture_id=match.id).first() is not None):
        return False
    # Detached master-only legacy rows have no stable FK for matching the index.
    if session.query(Stats.id).filter_by(tournament_id=tid, player_id=None, roster_id=None).first():
        return False
    additions = _contributions(match)
    keys = set(additions)
    # Detect ambiguous legacy rows and fall back before modifying the index.
    old = {}
    if keys:
        for row in session.query(Stats).filter_by(tournament_id=tid):
            key = identity_key(player_identity({f: getattr(row, f) for f in ("roster_id", "player_id", "name")}))
            if key not in keys:
                continue
            if key in old:
                return False
            old[key] = row
    for key, acc in additions.items():
        session.add(Entry(fixture_id=match.id, tournament_id=tid,
                          identity_key=key, aggregate_json=json.dumps(acc, default=str)))
    session.flush()
    if keys:
        aggregate = {}
        for row in (session.query(Entry).filter(Entry.tournament_id==tid, Entry.identity_key.in_(keys))
                    .order_by(Entry.fixture_id, Entry.identity_key)):
            key = row.identity_key
            aggregate[key] = merge_contribution(aggregate.get(key), json.loads(row.aggregate_json))
        from services.player_stats_service import existing_player_ids
        valid_ids = existing_player_ids(session, [a.get("player_id") for a in aggregate.values()])
        from models import Player
        names = dict(session.query(Player.id, Player.name).filter(Player.id.in_(valid_ids)).all()) if valid_ids else {}
        # Master-only identities cannot be reconstructed from a detached aggregate
        # row; use a full rebuild on later appends to avoid duplicate rows.
        for key, acc in aggregate.items():
            if acc.get("player_id") is not None and int(acc["player_id"]) not in valid_ids:
                acc = dict(acc, player_id=None)
            elif acc.get("player_id") is not None:
                acc = dict(acc, name=names[int(acc["player_id"])])
            existing = old.get(key)
            if acc.get("user_id") is None:
                if existing:
                    session.delete(existing)
                continue
            if existing is None:
                session.add(Stats(tournament_id=tid, **acc))
            else:
                for field, value in acc.items():
                    setattr(existing, field, value)
    revision.source_count += 1
    return True
