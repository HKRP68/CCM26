"""The ISPL street-cricket ladder — ``/isplrank``.

A street T10 is a different game: ten overs, two an over, a 50-50 over to call
against a bowler of your choosing, a tape ball to place, and a power-play to
time. Being good at it is a separate skill from being good at a T20, so it gets
a ladder of its own rather than a column on the all-formats one.

**An ISPL match moves both ladders.** It is a real PvP match, so it rates on the
all-formats ladder in ``services/ranked_service.py`` exactly as before; this
module *additionally* rates it here. Nothing in the main ladder changed.

**The mathematics is not duplicated.** Elo, the placement K, the division
bands, the 400-point gap rule and the soft reset are all imported from
``ranked_service``, so the two ladders behave identically and a change to the
rating algorithm lands on both. What is here is the street ladder's own rows,
its own eligibility rules, and the street figures a captain is actually
measured on — nines hit, 50-50 overs called and won.

**Eligibility** (stricter than the main ladder in one way, looser in none):

* Human vs human. A bot match, a sim and a spectated match never rate.
* The match must be ISPL — ``/ispl``, ``/cispl``, or an ISPL tournament
  fixture. A T20 does not touch this ladder however it was played.
* Played to completion, and counted for stats (``count_result``).
* The same anti-boosting pair cap as the main ladder, read from the main
  ladder's own history, so a pair cannot farm one ladder by exhausting the
  other.

Everything here takes a session and never commits — callers own the
transaction, the same contract as ``ranked_service`` and ``match_rewards``.
"""

import logging

from services import ranked_service as RS

logger = logging.getLogger(__name__)

#: Street cricket's divisions. Named for the game, on the same bands as the
#: main ladder so a captain who knows one reads the other at a glance.
#: ``(floor, name, emoji)``, high → low.
DIVISIONS = (
    (1450, "Street Legend", "👑"),
    (1350, "Gully Master", "🎾"),
    (1250, "Tape Ball Pro", "🔷"),
    (1150, "Street Smart", "🥇"),
    (1050, "Gully Regular", "🥈"),
    (0, "Street Rookie", "🥉"),
)

START_RATING = RS.START_RATING
MIN_RATING = RS.MIN_RATING
#: Ranked street matches needed before the ladder shows a captain publicly.
MIN_GAMES_FOR_BOARD = 3


def division_for(rating):
    """``(name, emoji)`` for a street rating."""
    for floor, name, emoji in DIVISIONS:
        if rating >= floor:
            return name, emoji
    return DIVISIONS[-1][1], DIVISIONS[-1][2]


def next_division(rating):
    """``(name, emoji, points needed)`` for the next rung, or None at the top."""
    above = [row for row in DIVISIONS if row[0] > rating]
    if not above:
        return None
    floor, name, emoji = min(above, key=lambda row: row[0])
    return name, emoji, floor - rating


def is_street_match(match, state=None):
    """True when this finished match was played under the ISPL rules.

    Read from the match state's own ``ispl`` flag rather than from the over
    count: a ten-over T20 is not street cricket, and a mode that forgot to set
    the flag did not play by these rules whatever it was called.
    """
    from services import ispl_rules
    if isinstance(state, dict) and (state.get("ispl") or ispl_rules.is_ispl(state)):
        return True
    # The state is the authority. A Match row only records ``ball_format``,
    # which an ISPL match deliberately leaves as "T20" — the street rules ride
    # on the state, not on the engine's ball format — so this fallback catches
    # only a future row that names ISPL outright, never a plain T20.
    return ispl_rules.is_ispl(getattr(match, "ball_format", None))


def unrated_reason(match, state, count_result=True):
    """Why this match does not rate on the street ladder — None when it does."""
    state = state or {}
    if not count_result:
        return "this match does not count for stats"
    if not is_street_match(match, state):
        return "not an ISPL match"
    if (state.get("unranked") or state.get("stats_disabled")
            or state.get("is_spectator")):
        return "unranked match mode"
    if (state.get("is_vsbot") or state.get("is_bot_match")
            or state.get("is_bot_vs_bot")):
        return "bot matches are practice — they never rate"
    user1, user2 = getattr(match, "user1_id", None), getattr(match, "user2_id", None)
    if not user1 or not user2 or user1 == user2:
        return "not a two-captain match"
    from services.match_outcome import END_COMPLETED, derive_end_reason
    try:
        if derive_end_reason(match)[0] != END_COMPLETED:
            return "match was not played to completion"
    except Exception:
        logger.exception("isplrank: could not read how match %s ended",
                         getattr(match, "id", "?"))
        return "match end could not be read"
    return None


def get_row(session, user_id, create=False, live_key=None):
    """The captain's street-ladder row for the live season, or None.

    Soft-reset into the live season on first touch, by the same rule as the
    main ladder — including its refusal to reset a row whose previous season
    has not been paid out, which would lose that payout for good.
    """
    from models import IsplLadder
    live_key = live_key or RS._live_key(session)
    row = (session.query(IsplLadder)
           .filter(IsplLadder.user_id == user_id).first())
    if row is None:
        if not create:
            return None
        row = IsplLadder(user_id=user_id, season_key=live_key,
                         rating=START_RATING, peak_rating=START_RATING,
                         career_peak=START_RATING, played=0, wins=0, losses=0,
                         draws=0, nines=0, fifty50_called=0, fifty50_won=0)
        session.add(row)
        session.flush()
        return row
    if row.season_key != live_key:
        # Archive the month BEFORE resetting it. The reset halves the rating
        # back and zeroes the season's played, wins, nines and 50-50 record, so
        # without this the Monthly Street Cricket Championship would lose its
        # champion the first time anybody touched their row in the new month.
        finalize_season(session, row.season_key)
        row.rating = max(MIN_RATING, RS.soft_reset(row.rating or START_RATING))
        row.peak_rating = row.rating
        row.played = row.wins = row.losses = row.draws = 0
        row.nines = row.fifty50_called = row.fifty50_won = 0
        row.season_key = live_key
    return row


# ── The Monthly Street Cricket Championship ───────────────────────────────
#
# The championship IS the monthly street ladder: whoever tops it when the month
# ends is that month's street champion. All this needs on top of the ladder is a
# record of each finished month, because the ladder itself is reset into the
# next one.

#: Captains archived per month. Deep enough that a close finish is preserved,
#: shallow enough that the table stays readable years in.
CHAMPIONSHIP_DEPTH = 10


def finalize_season(session, season_key):
    """Archive one finished month of the championship. Idempotent, never raises.

    Returns how many captains were recorded (0 if the month was already
    archived, or nobody reached the board). Called from ``get_row`` the first
    time a stale row is touched, so the archive is written before the reset
    that would destroy it — the same lazy trigger the all-formats ladder uses.
    """
    from models import IsplChampion, IsplLadder
    if not season_key:
        return 0
    try:
        already = (session.query(IsplChampion.id)
                   .filter(IsplChampion.season_key == season_key).first())
        if already:
            return 0
        rows = (session.query(IsplLadder)
                .filter(IsplLadder.season_key == season_key,
                        IsplLadder.played >= MIN_GAMES_FOR_BOARD)
                .order_by(IsplLadder.rating.desc(), IsplLadder.wins.desc(),
                          IsplLadder.played.asc(), IsplLadder.user_id.asc())
                .limit(CHAMPIONSHIP_DEPTH).all())
        for place, row in enumerate(rows, start=1):
            division, _emoji = division_for(row.rating)
            session.add(IsplChampion(
                season_key=season_key, user_id=row.user_id, rank=place,
                rating=row.rating, division=division,
                played=row.played or 0, wins=row.wins or 0,
                nines=row.nines or 0,
                fifty50_called=row.fifty50_called or 0,
                fifty50_won=row.fifty50_won or 0))
        if rows:
            session.flush()
            logger.info("ispl: archived %d champions for %s", len(rows), season_key)
        return len(rows)
    except Exception:
        logger.exception("ispl: archiving the %s championship failed", season_key)
        return 0


def champions(session, limit=12):
    """The winner of each finished month, most recent first.

    ``limit`` counts MONTHS, not rows. Returns ``[(season_key, IsplChampion)]``.
    """
    from models import IsplChampion
    rows = (session.query(IsplChampion)
            .filter(IsplChampion.rank == 1)
            .order_by(IsplChampion.season_key.desc())
            .limit(max(1, int(limit))).all())
    return [(row.season_key, row) for row in rows]


def season_podium(session, season_key, limit=CHAMPIONSHIP_DEPTH):
    """One finished month's archived table, best first."""
    from models import IsplChampion
    return (session.query(IsplChampion)
            .filter(IsplChampion.season_key == season_key)
            .order_by(IsplChampion.rank.asc())
            .limit(max(1, int(limit))).all())


def street_figures(state, user_id):
    """``(nines, fifty50_called, fifty50_won)`` for one captain's batting.

    Keyed on the captain's user id rather than on a side, because the engine
    swaps ``bat_team_id`` and ``bowl_team_id`` at the innings break: in a
    finished state "the batting side" is whoever chased. ``inn1_bat_team_id``
    is the one stable record of who batted first.

    A **forced** 50-50 is not counted as called. Over 8 is compulsory when the
    captain declines, so counting it would credit a captain for a decision the
    rulebook made for them — and would make the success rate meaningless.
    """
    state = state or {}
    nines = called = won = 0
    for stats, fifty50, batted in (
            (state.get("inn1_bat_stats"), state.get("inn1_fifty50"),
             state.get("inn1_bat_team_id") == user_id),
            (state.get("bat_stats"), state.get("fifty50"),
             state.get("innings") == 2 and state.get("bat_team_id") == user_id)):
        if not batted:
            continue
        for stat in (stats or {}).values():
            try:
                nines += int((stat or {}).get("nines") or 0)
            except (TypeError, ValueError):
                continue
        fifty50 = fifty50 or {}
        if fifty50.get("over") and not fifty50.get("forced"):
            called += 1
            if fifty50.get("met"):
                won += 1
    return nines, called, won


def apply_result(session, match, state, winner_id=None, tie=False,
                 count_result=True, now=None):
    """Rate one finished ISPL match on the street ladder. Never commits.

    Returns ``{"rated": bool, "reason": str|None, "players": {uid: {...}}}``,
    the same shape the main ladder returns, so the chat card renders either.
    """
    out = {"rated": False, "reason": None, "players": {}}
    reason = unrated_reason(match, state, count_result=count_result)
    if reason:
        out["reason"] = reason
        return out

    user1, user2 = match.user1_id, match.user2_id
    if not tie and winner_id not in (user1, user2):
        out["reason"] = "no winner"
        return out

    pair_games = RS._pair_games_recent(session, user1, user2,
                                       exclude_match_id=match.id, now=now)
    if pair_games >= RS.PAIR_DAILY_CAP:
        out["reason"] = (f"daily cap — this pair has already played "
                         f"{RS.PAIR_DAILY_CAP} rated matches in the last 24 hours")
        return out
    out["pair_game"] = pair_games + 1
    out["gain_multiplier"] = RS.pair_gain_multiplier(pair_games)

    live_key = RS._live_key(session)
    row1 = get_row(session, user1, create=True, live_key=live_key)
    row2 = get_row(session, user2, create=True, live_key=live_key)
    before1, before2 = row1.rating, row2.rating
    if tie:
        score1 = score2 = 0.5
    else:
        score1 = 1.0 if winner_id == user1 else 0.0
        score2 = 1.0 - score1

    for row, score, before, opponent, uid in (
            (row1, score1, before1, before2, user1),
            (row2, score2, before2, before1, user2)):
        delta = RS.rating_delta(before, opponent, score, row.played, pair_games)
        out["players"][uid] = _apply_change(row, delta, score)
        nines, called, won = street_figures(state, uid)
        row.nines = (row.nines or 0) + nines
        row.fifty50_called = (row.fifty50_called or 0) + called
        row.fifty50_won = (row.fifty50_won or 0) + won
        out["players"][uid].update(
            {"nines": nines, "fifty50_called": called, "fifty50_won": won})
    out["rated"] = True
    return out


def _apply_change(row, delta, score):
    """Move one ladder row once, and report what the captain sees."""
    before = row.rating
    old_div, _ = division_for(before)
    row.rating = max(MIN_RATING, before + delta)
    row.peak_rating = max(row.peak_rating or before, row.rating)
    row.career_peak = max(row.career_peak or before, row.rating)
    row.played = (row.played or 0) + 1
    if score == 1:
        row.wins = (row.wins or 0) + 1
    elif score == 0:
        row.losses = (row.losses or 0) + 1
    else:
        row.draws = (row.draws or 0) + 1
    new_div, emoji = division_for(row.rating)
    return {
        "before": before, "after": row.rating, "delta": row.rating - before,
        "division": new_div, "emoji": emoji,
        "promoted": new_div != old_div and row.rating > before,
        "relegated": new_div != old_div and row.rating < before,
    }


def leaderboard(session, limit=10):
    """The live season's street ladder, best first.

    Captains under ``MIN_GAMES_FOR_BOARD`` are left off: one lucky win should
    not top a ladder, and a board of one-match captains tells a reader nothing.
    """
    from models import IsplLadder
    live_key = RS._live_key(session)
    return (session.query(IsplLadder)
            .filter(IsplLadder.season_key == live_key,
                    IsplLadder.played >= MIN_GAMES_FOR_BOARD)
            .order_by(IsplLadder.rating.desc(), IsplLadder.wins.desc(),
                      IsplLadder.played.asc(), IsplLadder.user_id.asc())
            .limit(max(1, int(limit))).all())


def rank_of(session, row):
    """``row``'s place on the live board, or None when it is not on it."""
    from models import IsplLadder
    if row is None or (row.played or 0) < MIN_GAMES_FOR_BOARD:
        return None
    live_key = RS._live_key(session)
    ahead = (session.query(IsplLadder)
             .filter(IsplLadder.season_key == live_key,
                     IsplLadder.played >= MIN_GAMES_FOR_BOARD,
                     IsplLadder.rating > row.rating)
             .count())
    return ahead + 1
