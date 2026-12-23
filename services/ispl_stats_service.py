"""ISPL street statistics — what the boards behind ``/isplstats`` read.

Two things live here:

1. **The writer.** ``record_match`` turns one finished ISPL match state into
   ``IsplPlayerStat`` rows, one per cricketer who batted or bowled. Called from
   ``services/post_match.py`` beside the street ladder.
2. **The boards.** The nine-run, 50-50 and tape-ball leaderboards, plus one
   cricketer's own street card.

**Why a table and not a recount.** The street figures cannot be recovered from
a finished scorecard: a nine is not a six and is stored separately, and
``tape_overs`` on the match state records which over numbers carried the tape
ball with no record of whose overs they were. They are recorded as the over is
bowled (``services/cipl_match._new_bowl_stat``) and persisted here, or they are
gone.

Everything here takes a session and never commits — callers own the
transaction, the same contract as ``ranked_service`` and ``match_rewards``.
"""

import logging

logger = logging.getLogger(__name__)

#: Rows a board returns by default. There is no minimum-matches gate: every
#: board ranks on a TOTAL, not on a rate, so a cricketer who leads it after one
#: match genuinely has hit the most nines — unlike a percentage, which one
#: lucky over can put on 100%.

BOARD_SIZE = 10


# ── the writer ────────────────────────────────────────────────────────────

def _figures(stats_map, lookup, rid_key):
    """``{player_id: (user_id, stat dict)}`` for one innings' stat map."""
    out = {}
    for roster_id, stat in (stats_map or {}).items():
        found = lookup.get(rid_key(roster_id))
        if not found or not isinstance(stat, dict):
            continue
        player_id, user_id = found
        if player_id is None or user_id is None:
            continue
        out[int(player_id)] = (int(user_id), stat)
    return out


def _int(stat, key):
    try:
        return int((stat or {}).get(key) or 0)
    except (TypeError, ValueError):
        return 0


def collect(session, state):
    """``{player_id: row dict}`` — the street figures of a finished match.

    Pure apart from the id check: it reads the state, maps roster ids to real
    ``Player`` ids with the same lookup the career-stats writer uses, and sums
    both innings. A cricketer with nothing to report (no nines, no tape over,
    no 50-50) is left out, so an ordinary ISPL match writes a handful of rows
    rather than twenty-two.
    """
    from services.player_stats_service import (
        _build_lookup, _rid_key, valid_stat_lookups)

    state = state or {}
    bat1 = _build_lookup(state.get("inn1_bat_xi", []), state.get("inn1_bat_team_id"))
    bowl1 = _build_lookup(state.get("inn1_bowl_xi", []), state.get("inn1_bowl_team_id"))
    if state.get("innings", 1) >= 2:
        bat2 = _build_lookup(state.get("bat_xi", []), state.get("bat_team_id"))
        bowl2 = _build_lookup(state.get("bowl_xi", []), state.get("bowl_team_id"))
    else:
        bat2 = bowl2 = {}
    bat1, bowl1, bat2, bowl2 = valid_stat_lookups(
        session, state, bat1, bowl1, bat2, bowl2)

    rows = {}

    def _row(player_id, user_id):
        return rows.setdefault(player_id, {
            "player_id": player_id, "user_id": user_id,
            "nines": 0, "bat_runs": 0, "bat_balls": 0, "bat_fours": 0,
            "bat_sixes": 0, "tape_overs": 0, "tape_runs": 0, "tape_wickets": 0,
            "fifty50_bowled": 0, "fifty50_defended": 0})

    for stats_map, lookup in ((state.get("inn1_bat_stats"), bat1),
                              (state.get("bat_stats") if state.get("innings", 1) >= 2
                               else None, bat2)):
        for player_id, (user_id, stat) in _figures(stats_map, lookup, _rid_key).items():
            row = _row(player_id, user_id)
            for key in ("nines",):
                row[key] += _int(stat, key)
            row["bat_runs"] += _int(stat, "runs")
            row["bat_balls"] += _int(stat, "balls")
            row["bat_fours"] += _int(stat, "fours")
            row["bat_sixes"] += _int(stat, "sixes")

    for stats_map, lookup in ((state.get("inn1_bowl_stats"), bowl1),
                              (state.get("bowl_stats") if state.get("innings", 1) >= 2
                               else None, bowl2)):
        for player_id, (user_id, stat) in _figures(stats_map, lookup, _rid_key).items():
            row = _row(player_id, user_id)
            for key in ("tape_overs", "tape_runs", "tape_wickets",
                        "fifty50_bowled", "fifty50_defended"):
                row[key] += _int(stat, key)

    # Drop anyone with no street figure at all. Their ordinary batting and
    # bowling is already in the scorecard and in their career stats; a row here
    # would say nothing and would make every board's match count wrong.
    return {pid: row for pid, row in rows.items()
            if row["nines"] or row["tape_overs"] or row["fifty50_bowled"]}


def record_match(session, match, state):
    """Write one finished ISPL match's street rows. Returns how many.

    Idempotent on ``(match_id, player_id)``: a replayed completion updates the
    existing rows rather than doubling them, which matters because post-match
    processing can be retried.
    """
    from models import IsplPlayerStat
    from services import ispl_rank_service

    if not ispl_rank_service.is_street_match(match, state):
        return 0
    match_id = getattr(match, "id", None)
    if not match_id:
        return 0
    try:
        collected = collect(session, state)
    except Exception:
        logger.exception("ispl stats: could not read match %s", match_id)
        return 0
    if not collected:
        return 0

    existing = {row.player_id: row for row in
                session.query(IsplPlayerStat)
                .filter(IsplPlayerStat.match_id == match_id).all()}
    written = 0
    for player_id, values in collected.items():
        row = existing.get(player_id)
        if row is None:
            row = IsplPlayerStat(match_id=match_id, player_id=player_id,
                                 user_id=values["user_id"])
            session.add(row)
        for key, value in values.items():
            if key not in ("player_id", "user_id"):
                setattr(row, key, value)
        written += 1
    session.flush()
    return written


# ── the boards ────────────────────────────────────────────────────────────

BOARDS = {
    "nines": "Street runs",
    "fifty50": "50-50 overs defended",
    "tape": "Tape-ball specialists",
}


def _base(session):
    from sqlalchemy import func
    from models import IsplPlayerStat, Player
    return (session.query(
        Player.id, Player.name,
        func.count(IsplPlayerStat.id).label("matches"),
        func.sum(IsplPlayerStat.nines).label("nines"),
        func.sum(IsplPlayerStat.bat_runs).label("bat_runs"),
        func.sum(IsplPlayerStat.tape_overs).label("tape_overs"),
        func.sum(IsplPlayerStat.tape_runs).label("tape_runs"),
        func.sum(IsplPlayerStat.tape_wickets).label("tape_wickets"),
        func.sum(IsplPlayerStat.fifty50_bowled).label("fifty50_bowled"),
        func.sum(IsplPlayerStat.fifty50_defended).label("fifty50_defended"))
        .join(Player, Player.id == IsplPlayerStat.player_id)
        .group_by(Player.id, Player.name))


def board(session, kind="nines", limit=BOARD_SIZE, user_id=None):
    """One leaderboard, best first. ``kind`` is a key of ``BOARDS``.

    ``user_id`` narrows it to one captain's own squads. Rows are returned as
    plain dicts so the handler never touches the ORM.
    """
    from sqlalchemy import func
    from models import IsplPlayerStat

    kind = kind if kind in BOARDS else "nines"
    query = _base(session)
    if user_id:
        query = query.filter(IsplPlayerStat.user_id == user_id)

    if kind == "nines":
        query = (query.having(func.sum(IsplPlayerStat.nines) > 0)
                 .order_by(func.sum(IsplPlayerStat.nines).desc(),
                           func.count(IsplPlayerStat.id).asc(),
                           func.sum(IsplPlayerStat.bat_runs).desc()))
    elif kind == "fifty50":
        # Ranked on overs DEFENDED, not on a percentage: a bowler who defended
        # their only 50-50 is on 100% and has not proved anything. Having done
        # it more often is the achievement.
        query = (query.having(func.sum(IsplPlayerStat.fifty50_bowled) > 0)
                 .order_by(func.sum(IsplPlayerStat.fifty50_defended).desc(),
                           func.sum(IsplPlayerStat.fifty50_bowled).asc()))
    else:
        query = (query.having(func.sum(IsplPlayerStat.tape_overs) > 0)
                 .order_by(func.sum(IsplPlayerStat.tape_wickets).desc(),
                           func.sum(IsplPlayerStat.tape_runs).asc(),
                           func.sum(IsplPlayerStat.tape_overs).desc()))
    return [_as_dict(row) for row in query.limit(max(1, int(limit))).all()]


def player_card(session, player_id):
    """One cricketer's street totals, or None when they have no ISPL record."""
    from models import IsplPlayerStat
    rows = _base(session).filter(IsplPlayerStat.player_id == player_id).all()
    return _as_dict(rows[0]) if rows else None


def _as_dict(row):
    def _n(value):
        return int(value or 0)
    return {
        "player_id": row[0], "name": row[1], "matches": _n(row[2]),
        "nines": _n(row[3]), "bat_runs": _n(row[4]),
        "tape_overs": _n(row[5]), "tape_runs": _n(row[6]),
        "tape_wickets": _n(row[7]),
        "fifty50_bowled": _n(row[8]), "fifty50_defended": _n(row[9]),
    }


def tape_economy(row):
    """Runs per tape-ball over, or None when they have bowled none."""
    overs = (row or {}).get("tape_overs") or 0
    if not overs:
        return None
    return round((row.get("tape_runs") or 0) / float(overs), 2)


def fifty50_rate(row):
    """Share of 50-50 overs defended as a percentage, or None when none bowled."""
    bowled = (row or {}).get("fifty50_bowled") or 0
    if not bowled:
        return None
    return round(100.0 * (row.get("fifty50_defended") or 0) / bowled)
