"""The CMU Test Championship: points table, Elo, player stats, Grand Final.

Every Test between two captains is settled once, by :func:`settle`, inside the
match-end transaction. The table is worked out from the settled matches and
ranked by percentage of points won, so playing more never beats playing better.

A month closes in :func:`roll`: the top two get a Grand Final, and a final that
is drawn, tied or never played leaves the Mace with the table leader.

Nothing here commits; callers own the transaction.
"""

import logging
from datetime import datetime, timedelta

from services import mtc_honours, mtest_rules as R, ranked_service as RS

logger = logging.getLogger(__name__)

WIN, TIE, DRAW, LOSS = 12, 6, 4, 0
MIN_MATCHES = 5
FINAL_DAYS = 7
#: A final under way at the deadline is allowed to finish, up to this long.
FINAL_GRACE = timedelta(hours=24)

DIVISIONS = (
    (1450, "Test Immortal", "👑"),
    (1350, "Hall of Famer", "🏛️"),
    (1250, "Match Winner", "🔷"),
    (1150, "Opening Pair", "🥇"),
    (1050, "Middle Order", "🥈"),
    (0, "Nightwatchman", "🥉"),
)


def division_for(rating):
    return next((name, emoji) for floor, name, emoji in DIVISIONS if rating >= floor)


def next_division(rating):
    above = [d for d in DIVISIONS if d[0] > rating]
    return (above[-1][1], above[-1][2], above[-1][0] - rating) if above else None


# ── seasons ──────────────────────────────────────────────────────────

def live_key():
    from services.season_service import current_season_key
    return current_season_key()


def month_end(season_key):
    """Midnight UTC after the month's last day."""
    year, month = map(int, season_key.split("-"))
    return datetime(year + month // 12, month % 12 + 1, 1)


def get_season(session, season_key, create=False, lock=False):
    from models import MtcSeason
    query = session.query(MtcSeason).filter(MtcSeason.season_key == season_key)
    row = (query.populate_existing().with_for_update() if lock else query).first()
    if row is None and create:
        from sqlalchemy.exc import IntegrityError
        try:
            with session.begin_nested():
                row = MtcSeason(season_key=season_key, status="live")
                session.add(row)
        except IntegrityError:           # the other match got there first
            row = query.first()
    return row


def table(session, season_key):
    """The month's table, best first: a list of dicts, unqualified captains last."""
    from models import MtcMatch
    rows = {}
    for m in session.query(MtcMatch).filter(MtcMatch.season_key == season_key,
                                            MtcMatch.rated.is_(True),
                                            MtcMatch.is_final.is_(False)):
        for uid, points in ((m.user1_id, m.points1), (m.user2_id, m.points2)):
            if points is None:
                continue
            r = rows.setdefault(uid, dict(user_id=uid, played=0, won=0, lost=0, tied=0,
                                          drawn=0, points=0))
            r["played"] += 1
            r["points"] += points
            r["won" if m.winner_id == uid else "lost" if m.winner_id else
              "tied" if m.kind == "tie" else "drawn"] += 1
    for r in rows.values():
        r["pct"] = round(100 * r["points"] / (WIN * r["played"]), 1)
        r["qualified"] = r["played"] >= MIN_MATCHES
    return sorted(rows.values(), key=lambda r: (
        not r["qualified"], -r["pct"], -r["won"], -r["played"], r["user_id"]))


def _match_live(session, match_id):
    from models import Match
    match = session.get(Match, match_id) if match_id else None
    return bool(match and match.status in ("active", "playing", "in_progress"))


def _crown(session, season, champion_id, decided_by):
    from models import User
    season.champion_id, season.decided_by, season.status = champion_id, decided_by, "done"
    name = _name(session.get(User, champion_id))
    how = ("won the Grand Final" if decided_by == "final" else
           "finished top of the table and keeps the Mace")
    _news(session, f"{name} wins the Test Mace",
          f"{name} {how} in the {season.season_key} CMU Test Championship. "
          "See every champion with /mtctable champions.")
    logger.info("mtc: %s champion is user %s by %s", season.season_key, champion_id, decided_by)


def _name(user):
    return (user and (user.team_name or user.first_name or user.username)) or "A captain"


def _news(session, headline, body):
    try:
        from services import news_service
        with session.begin_nested():
            news_service.create_admin_article(session, headline=headline, body=body,
                                              admin_name="Test Championship")
    except Exception:
        logger.exception("mtc: could not publish news")


def roll(session, now=None):
    """Close finished months and expired finals. Safe to call at any time.

    Returns the seasons whose final was set by this call.
    """
    from models import MtcSeason, User
    now = now or datetime.utcnow()
    current, new_finals = now.strftime("%Y-%m"), []
    for season in (session.query(MtcSeason).filter(MtcSeason.status != "done")
                   .order_by(MtcSeason.season_key).with_for_update().all()):
        if season.status == "live" and season.season_key < current:
            top = [r for r in table(session, season.season_key) if r["qualified"]][:2]
            if not top:
                season.status = "done"
                continue
            season.leader_id, season.leader_pct = top[0]["user_id"], top[0]["pct"]
            if len(top) == 1:
                _crown(session, season, season.leader_id, "table")
                continue
            season.runner_up_id = top[1]["user_id"]
            season.status = "final"
            # From now, not from month end: a bot that was down can't eat the week.
            season.final_deadline = max(now, month_end(season.season_key)) + timedelta(days=FINAL_DAYS)
            one, two = (_name(session.get(User, uid)) for uid in (season.leader_id, season.runner_up_id))
            _news(session, f"Test Grand Final: {one} v {two}",
                  f"{one} and {two} finished top of the {season.season_key} table. They have "
                  f"{FINAL_DAYS} days to play the final with /mtest final. If it is drawn or not "
                  f"played, {one} keeps the Mace.")
            new_finals.append(season)
        if season.status == "final" and now >= season.final_deadline:
            if _match_live(session, season.final_match_id) and now < season.final_deadline + FINAL_GRACE:
                continue
            _crown(session, season, season.leader_id, "table")
    session.flush()
    return new_finals


def unannounced_finals(session):
    """Finals whose captains haven't been told yet. Marks them told."""
    from models import MtcSeason
    rows = (session.query(MtcSeason)
            .filter(MtcSeason.status == "final", MtcSeason.notified.is_(False))
            .with_for_update().all())
    for season in rows:
        season.notified = True
    return rows


def pending_final(session, user_id, now=None):
    """The final this captain still has to play, or ``None``."""
    from models import MtcSeason
    query = session.query(MtcSeason).filter(
        MtcSeason.status == "final", MtcSeason.final_deadline > (now or datetime.utcnow()),
        (MtcSeason.leader_id == user_id) | (MtcSeason.runner_up_id == user_id))
    return query.order_by(MtcSeason.season_key).first()


def bind_final(session, season_key, match):
    """Tie the saved Match to its final. Raises when it can no longer be played."""
    season = get_season(session, season_key, lock=True)
    if (season is None or season.status != "final" or season.final_deadline <= datetime.utcnow()
            or {match.user1_id, match.user2_id} != {season.leader_id, season.runner_up_id}):
        raise ValueError("That Grand Final can no longer be played.")
    if _match_live(session, season.final_match_id):
        raise ValueError("The Grand Final is already being played.")
    season.final_match_id = match.id


def champions(session, limit=12):
    from models import MtcSeason
    return (session.query(MtcSeason).filter(MtcSeason.champion_id.isnot(None))
            .order_by(MtcSeason.season_key.desc()).limit(limit).all())


# ── ladder ───────────────────────────────────────────────────────────

def ladder_row(session, user_id, season_key, create=False):
    from models import MtcLadder
    row = session.query(MtcLadder).filter(MtcLadder.user_id == user_id).first()
    if row is None:
        if not create:
            return None
        row = MtcLadder(user_id=user_id, season_key=season_key, rating=RS.START_RATING,
                        peak_rating=RS.START_RATING, career_peak=RS.START_RATING, played=0)
        session.add(row)
        session.flush()
    elif row.season_key < season_key:
        row.rating = max(RS.MIN_RATING, RS.soft_reset(row.rating))
        row.peak_rating, row.played, row.season_key = row.rating, 0, season_key
    return row


def leaderboard(session, season_key, limit=10):
    from models import MtcLadder
    return (session.query(MtcLadder)
            .filter(MtcLadder.season_key == season_key, MtcLadder.played > 0)
            .order_by(MtcLadder.rating.desc(), MtcLadder.played.desc(), MtcLadder.user_id)
            .limit(limit).all())


def _pair_games(session, one, two, now):
    """Rated Tests between these two in the last 24 hours."""
    from models import MtcMatch
    return (session.query(MtcMatch.id).filter(
        MtcMatch.rated.is_(True), MtcMatch.completed_at > now - timedelta(hours=24),
        MtcMatch.user1_id.in_((one, two)), MtcMatch.user2_id.in_((one, two))).count())


# ── settlement ───────────────────────────────────────────────────────

def settle(session, match, state, now=None):
    """Record one finished Test. Returns the summary the result card prints."""
    from models import MtcMatch
    now = now or datetime.utcnow()
    result, ids = state["result"], [t["user_id"] for t in state["teams"]]
    winner = None if result["winner"] is None else ids[result["winner"]]
    season_key = state.get("mtc_final") or now.strftime("%Y-%m")
    final = bool(state.get("mtc_final"))
    forfeit = result["kind"] == "forfeit"
    pair = _pair_games(session, *ids, now)
    reason = (state.get("unranked_reason") or
              ("these two captains have played their "
               f"{RS.PAIR_DAILY_CAP} rated Tests for today"
               if pair >= RS.PAIR_DAILY_CAP and not final else None))
    out = {"rated": reason is None, "reason": reason, "players": {}, "honours": []}
    points = [None, None]
    if reason is None:
        # Quitting always costs the quitter. It only pays the other side once an
        # innings is complete, so instant concessions can't be traded for points.
        idle_win = forfeit and not state["archive"]
        for i, uid in enumerate(ids):
            points[i] = (WIN if uid == winner else LOSS if winner else
                         TIE if result["kind"] == "tie" else DRAW)
            if idle_win and uid == winner:
                points[i] = None
        rows = [ladder_row(session, uid, live_key(), create=True) for uid in ids]
        before = [row.rating for row in rows]
        for i, (uid, row) in enumerate(zip(ids, rows)):
            if points[i] is None:
                delta = 0
            else:
                score = 0.5 if winner is None else float(uid == winner)
                delta = RS.rating_delta(before[i], before[1 - i], score, row.played, pair)
                row.rating = max(RS.MIN_RATING, before[i] + delta)
                row.peak_rating = max(row.peak_rating, row.rating)
                row.career_peak = max(row.career_peak, row.rating)
                row.played += 1
            out["players"][str(uid)] = {
                "points": points[i] or 0, "before": before[i], "after": row.rating,
                "delta": row.rating - before[i], "division": division_for(row.rating)[0]}
        if not final:
            get_season(session, season_key, create=True)
    session.add(MtcMatch(
        match_id=match.id, season_key=season_key, fmt=state["fmt"], is_final=final,
        rated=reason is None, user1_id=ids[0], user2_id=ids[1], winner_id=winner,
        kind=result["kind"], points1=points[0], points2=points[1], completed_at=now))
    session.flush()
    if reason is None and not forfeit:
        _record_players(session, match.id, state, season_key)
        out["honours"] = mtc_honours.record(session, match.id, state)
    if final:
        out["mace"] = _settle_final(session, season_key, match.id, winner)
    out["rewards"] = _rewards(session, match, state, winner, ids)
    return out


def _settle_final(session, season_key, match_id, winner):
    from models import User
    season = get_season(session, season_key, lock=True)
    if season is None or season.status != "final" or season.final_match_id != match_id:
        return None
    _crown(session, season, winner or season.leader_id, "final" if winner else "table")
    name = _name(session.get(User, season.champion_id))
    return (f"{name} wins the {season_key} Test Mace!" if winner else
            f"No winner, so table leader {name} keeps the {season_key} Test Mace.")


def _rewards(session, match, state, winner, ids):
    """Coins for a decided Test, on the same terms as every other match."""
    from services import match_rewards
    if state["result"]["kind"] == "forfeit" or state.get("stats_disabled"):
        return None
    if winner is None:
        match_rewards.record_match_result_stats(session, None, None, tie_user_ids=ids)
        return None
    loser = ids[1] if winner == ids[0] else ids[0]
    paid = match_rewards.award_match_rewards_core(session, winner, loser, match.overs,
                                                  match_id=match.id)
    return dict(zip(("w_coins", "w_gems", "l_coins", "l_gems"), paid))


# ── player stats ─────────────────────────────────────────────────────

def collect_players(state):
    """``{(user id, player name): figures}`` for both innings together. Pure."""
    out = {}

    def row(uid, player):
        return out.setdefault((uid, str(player["name"])[:150]), dict(
            innings=0, not_outs=0, runs=0, balls=0, fifties=0, hundreds=0, high_score=0,
            high_not_out=False, bowl_balls=0, conceded=0, wickets=0, five_fors=0,
            best_wickets=0, best_conceded=0))

    for inn in state["archive"]:
        bat, bowl = (state["teams"][inn[k]]["user_id"] for k in ("bat", "bowl"))
        for p in inn["batting_order"]:
            s = inn["bat_stats"].get(str(p["roster_id"])) or {}
            if not s.get("balls") and not s.get("out"):
                continue
            r, runs, unbeaten = row(bat, p), int(s["runs"]), not s.get("out")
            r["innings"] += 1
            r["not_outs"] += unbeaten
            r["runs"] += runs
            r["balls"] += int(s["balls"])
            r["hundreds"] += runs >= 100
            r["fifties"] += 50 <= runs < 100
            if (runs, unbeaten) >= (r["high_score"], r["high_not_out"]):
                r["high_score"], r["high_not_out"] = runs, unbeaten
        for p in inn["bowl_xi"]:
            s = inn["bowl_stats"].get(str(p["roster_id"])) or {}
            if not s.get("balls") and not s.get("runs"):
                continue
            r, wickets, runs = row(bowl, p), int(s["wickets"]), int(s["runs"])
            first = not r["bowl_balls"]
            r["bowl_balls"] += int(s["balls"])
            r["conceded"] += runs
            r["wickets"] += wickets
            r["five_fors"] += wickets >= 5
            if first or (wickets, -runs) > (r["best_wickets"], -r["best_conceded"]):
                r["best_wickets"], r["best_conceded"] = wickets, runs
    return out


def _record_players(session, match_id, state, season_key):
    from models import MtcPlayerStat
    for (uid, name), figures in collect_players(state).items():
        session.add(MtcPlayerStat(match_id=match_id, user_id=uid, player_name=name,
                                  season_key=season_key, fmt=state["fmt"], **figures))
    session.flush()


_SUMS = ("innings", "not_outs", "runs", "balls", "fifties", "hundreds", "bowl_balls",
         "conceded", "wickets", "five_fors")


def player_career(session, name):
    """Totals for the best match to ``name``, or ``None``."""
    from sqlalchemy import func
    from models import MtcPlayerStat as P
    want = name.strip().lower()
    found = (session.query(P.player_name).filter(func.lower(P.player_name) == want).first()
             or session.query(P.player_name)
             .filter(func.lower(P.player_name).contains(want, autoescape=True))
             .group_by(P.player_name).order_by(func.count(P.id).desc()).first())
    if not found:
        return None
    rows = session.query(P).filter(P.player_name == found[0]).all()
    out = {key: sum(getattr(r, key) for r in rows) for key in _SUMS}
    top = max(rows, key=lambda r: (r.high_score, r.high_not_out))
    spells = [r for r in rows if r.bowl_balls]
    best = max(spells, key=lambda r: (r.best_wickets, -r.best_conceded), default=None)
    game = max(spells, key=lambda r: (r.wickets, -r.conceded), default=None)
    out.update(name=found[0], matches=len({r.match_id for r in rows}),
               high=f"{top.high_score}{'*' if top.high_not_out else ''}",
               best=f"{best.best_wickets}/{best.best_conceded}" if best else None,
               match_best=f"{game.wickets}/{game.conceded}" if game else None)
    outs = out["innings"] - out["not_outs"]
    out["average"] = round(out["runs"] / outs, 1) if outs else None
    out["strike_rate"] = round(100 * out["runs"] / out["balls"], 1) if out["balls"] else None
    out["bowl_average"] = round(out["conceded"] / out["wickets"], 1) if out["wickets"] else None
    out["economy"] = round(6 * out["conceded"] / out["bowl_balls"], 2) if out["bowl_balls"] else None
    return out


def leaders(session, key, season_key=None, limit=5):
    """``[(name, total)]`` for ``runs`` or ``wickets``."""
    from sqlalchemy import func
    from models import MtcPlayerStat as P
    total = func.sum(getattr(P, key))
    query = session.query(P.player_name, total)
    if season_key:
        query = query.filter(P.season_key == season_key)
    return [(n, int(t)) for n, t in query.group_by(P.player_name).having(total > 0)
            .order_by(total.desc(), P.player_name).limit(limit)]
