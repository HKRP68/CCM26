"""Prepare an orphaned tournament checkpoint for the existing saved-match flow.

No gameplay or settlement here. The exact latest evidence is revalidated in a
transaction on confirmation. We never replace live rows or an existing save.
"""
from datetime import datetime, timedelta

from services.match_black_box import _decode, _rank, _score
from services.match_outcome import END_AUTO, END_PAUSED, END_CLEARED_BY_USER, mark_end

ORPHAN_GRACE = timedelta(minutes=10)
STOPPED = ("paused", "abandoned", "cancelled")
ORPHAN = ("active", "playing", "in_progress")


class RestoreError(ValueError):
    pass


def _latest(session, mid):
    from models import MatchBlackBoxCheckpoint as Box
    rows = (session.query(Box).filter_by(match_id=mid)
           .order_by(Box.captured_at.desc(), Box.state_version.desc(), Box.digest.desc()).limit(8).all())
    if not rows:
        raise RestoreError("No Black Box checkpoint survives. Use /matchtxt or /matcharchive for evidence.")
    row = rows[0]
    state = _decode(row, mid)
    if state is None:
        raise RestoreError("Latest checkpoint is corrupt; refusing to roll back to an older checkpoint.")
    stream = state.get("record_deliveries") or []
    for older in rows[1:]:
        previous = _decode(older, mid)
        if previous is None:
            continue
        if _rank(previous) > _rank(state):
            raise RestoreError("An older checkpoint contains later gameplay progress. Manual review required.")
        prior = previous.get("record_deliveries") or []
        if prior and stream[:len(prior)] != prior:
            raise RestoreError("Recorded delivery histories conflict. Manual review required.")
    return row, state


def resolve_fixture(tid, number):
    from database import get_session
    from models import Match, TournamentMatch, MatchBlackBoxCheckpoint as Box
    from sqlalchemy import func
    session = get_session()
    try:
        fixtures = session.query(TournamentMatch).filter_by(tournament_id=tid, match_no=number).all()
        if len(fixtures) != 1:
            raise RestoreError("Fixture missing or ambiguous.")
        fx = fixtures[0]
        if fx.match_id:
            return fx.match_id
        # Only the newest checkpoint of each match in this exact tournament.
        # Bounded scan for legacy unlinked fixtures; never guess by team name.
        ranked = (session.query(Box.match_id.label("mid"), Box.digest.label("digest"),
                  func.row_number().over(partition_by=Box.match_id,
                    order_by=(Box.captured_at.desc(), Box.state_version.desc(), Box.digest.desc())).label("rank"))
                  .join(Match, Match.id==Box.match_id).filter(Match.tournament_id==tid).subquery())
        rows = (session.query(Box).join(ranked, (Box.match_id==ranked.c.mid) &
                  (Box.digest==ranked.c.digest)).filter(ranked.c.rank==1).limit(501).all())
        if len(rows)>500:
            raise RestoreError("Too many candidate matches; use the internal Match ID.")
        candidates = set()
        for row in rows:
            state = _decode(row, row.match_id)
            if (state and str(state.get("reserved_fixture_id"))==str(fx.id)
                    and str(state.get("tournament_id"))==str(tid)):
                candidates.add(row.match_id)
        if len(candidates)!=1:
            raise RestoreError("No unique original checkpoint for this fixture. Use its internal Match ID.")
        return candidates.pop()
    finally:
        session.close()


def _validate(session, mid):
    from models import (Match, MatchState, MatchScorecard, MatchRewardSettlement,
                        MatchPostResult, MatchScorecardImage, SavedMatch, TournamentMatch,
                        Tournament, TournamentTeam, User)
    from services import cipl_match as cm, saved_match_service as svc, tournament_studio as studio
    from services.match_state_store import (NA_KEY, A_PICK_CIPL_BOWLER, A_PICK_BOWL_APPROACH,
                                            A_PICK_BAT_APPROACH, A_PICK_CIPL_NEW_BATSMAN,
                                            A_INNINGS_BREAK, A_PICK_CONCUSSION,
                                            A_PICK_F50_OVER, A_PICK_F50_BOWLER,
                                            A_PICK_TAPE_OVER, A_PICK_BATTING_PP)
    from services.tournament_service import tournament_team_for_challenge_team
    match = session.get(Match, mid, with_for_update=True)
    if not match or not match.tournament_id or not match.chat_id:
        raise RestoreError("Original tournament match or chat is missing.")
    if match.status not in STOPPED + ORPHAN:
        raise RestoreError("Match is not an eligible interrupted match. Completed games require result/artifact recovery.")
    if match.end_reason not in (None, END_AUTO, END_PAUSED, END_CLEARED_BY_USER):
        raise RestoreError("Explicit termination or forfeiture requires manual review.")
    if (match.winner_id is not None or match.loser_id is not None or match.margin_type
            or match.margin_value is not None or session.get(MatchRewardSettlement, mid)
            or session.query(MatchPostResult).filter_by(match_id=mid).first()
            or session.query(MatchScorecard).filter_by(match_id=mid).first()
            or session.query(MatchScorecardImage).filter_by(match_id=mid, card_type="summary").first()
            or session.query(TournamentMatch).filter_by(match_id=mid,status="completed").first()):
        raise RestoreError("Result, final summary or settlement evidence exists. Use /recovermatch or /retrydelivery, not gameplay restore.")
    # Do not overwrite any surviving live state, including a terminal pointer.
    if session.query(MatchState).filter_by(match_id=mid).first():
        raise RestoreError("A live state row survives. Use /rcl or the existing saved-match tools.")
    saved = session.query(SavedMatch).filter_by(match_id=mid).with_for_update().first()
    if saved:
        if saved.status == svc.ST_SAVED and saved.reason != svc.REASON_FORFEIT:
            raise RestoreError("A resumable save already exists. Use /continue #"+str(mid))
        raise RestoreError("Existing saved-match history is not safely replaceable. Manual review required.")
    row, state = _latest(session, mid)
    if match.status in ORPHAN and datetime.utcnow()-row.captured_at < ORPHAN_GRACE:
        raise RestoreError("Orphan checkpoint is recent. Do not restore while another worker may still be playing; retry after 10 minutes of inactivity.")
    if (str(state.get("tournament_id")) != str(match.tournament_id)
            or str(state.get("chat_id")) != str(match.chat_id)
            or not state.get("reserved_fixture_id")
            or state.get("official_event") or state.get("t20_championship")
            or state.get("cl_tour_match_id") or state.get("forfeit_super_over")
            or state.get("result_finalized")):
        raise RestoreError("Checkpoint identity or match type is unsupported.")
    if {state.get("bat_team_id"),state.get("bowl_team_id")} != {match.user1_id,match.user2_id}:
        raise RestoreError("Original match participants do not match checkpoint.")
    tour = session.get(Tournament, match.tournament_id, with_for_update=True)
    if not tour or tour.status != "active":
        raise RestoreError("Tournament is not active.")
    if studio.is_enabled(session, tour.id):
        studio._lock(session, tour.id)
    fx = session.get(TournamentMatch, int(state["reserved_fixture_id"]), with_for_update=True)
    if (not fx or fx.tournament_id != tour.id or fx.is_simulated or fx.scorecard_json
            or fx.winner_team_id is not None or fx.result_type is not None
            or not ((fx.status=="live" and fx.match_id==mid)
                    or (fx.status=="scheduled" and fx.match_id is None))):
        raise RestoreError("Original fixture has changed, been claimed or already settled.")
    if studio.is_enabled(session, tour.id):
        stage=studio.active_stage(session,tour.id)
        if not stage or stage.id!=fx.tournament_stage_id:
            raise RestoreError("Original fixture is not in the active stage.")
    direct=state.get("tournament_tteam_by_user") or {}
    challenge=state.get("tournament_team_by_user") or {}
    sides=set()
    for uid in (state["bat_team_id"],state["bowl_team_id"]):
        if direct:
            team_id=direct.get(str(uid),direct.get(uid))
            team=session.get(TournamentTeam,team_id) if team_id else None
        else:
            cid=challenge.get(str(uid),challenge.get(uid))
            team=tournament_team_for_challenge_team(session,tour.id,cid) if cid else None
        if not team or team.tournament_id!=tour.id:
            raise RestoreError("Original team identities cannot be verified.")
        sides.add(team.id)
    if sides!={fx.team1_id,fx.team2_id}:
        raise RestoreError("Checkpoint is from a different fixture.")
    required=("bat_xi","bowl_xi","bat_stats","bowl_stats","batting_order",
              "current_over","current_ball","total_runs","total_wickets","striker_idx",
              "non_striker_idx","overs")
    if any(k not in state for k in required) or not state["bat_xi"] or not state["bowl_xi"]:
        raise RestoreError("Incomplete gameplay state. Export available records instead.")
    if state["innings"]==2 and any(k not in state for k in (
            "inn1_runs","inn1_wickets","inn1_bat_stats","inn1_bowl_stats","target")):
        raise RestoreError("First innings evidence is incomplete.")
    if state["innings"]==2 and cm.is_innings_over(state):
        raise RestoreError("Final innings already finished. Use /recovermatch #"+str(mid)+" (Super Over ties require existing recovery).")
    balls=cm.balls_bowled(state)
    if not 0<=balls<=cm.total_balls(state) or state["total_runs"]<0 or state["total_wickets"]<0:
        raise RestoreError("Invalid recorded score/ball count.")
    action=state.get(NA_KEY)
    allowed={A_PICK_CIPL_BOWLER,A_PICK_BOWL_APPROACH,A_PICK_BAT_APPROACH,A_PICK_CIPL_NEW_BATSMAN,A_INNINGS_BREAK,A_PICK_CONCUSSION,
             A_PICK_F50_OVER,A_PICK_F50_BOWLER,A_PICK_TAPE_OVER,A_PICK_BATTING_PP}
    if action not in allowed:
        raise RestoreError("No supported saved resume pointer. Manual review required.")
    if action in (A_PICK_BOWL_APPROACH,A_PICK_BAT_APPROACH,A_PICK_CIPL_NEW_BATSMAN,
                  A_PICK_TAPE_OVER,A_PICK_BATTING_PP) and not state.get("current_bowler") and not cm.is_innings_over(state):
        raise RestoreError("Pending turn is missing its original bowler.")
    if action == A_PICK_CONCUSSION:
        from services import concussion_substitute
        if not concussion_substitute.pending(state):
            raise RestoreError("Medical resume pointer has no pending assessment.")
    if action==A_INNINGS_BREAK and not cm.is_innings_over(state):
        raise RestoreError("Innings-break pointer conflicts with recorded progress.")
    for uid in svc.human_user_ids(state):
        if not session.get(User,uid):
            raise RestoreError("Original captain is unavailable.")
    # Do not replace newer partial evidence in the Match row.
    observed=(match.inn1_runs,match.inn1_wickets,match.inn2_runs,match.inn2_wickets)
    for recorded, checkpoint in zip(observed,_score(state)):
        if recorded is not None and (checkpoint is None or recorded>checkpoint):
            raise RestoreError("Match row contains newer score evidence than this checkpoint.")
    return match,fx,row,state,action


def preview(mid):
    from database import get_session
    from services.saved_match_service import describe
    session=get_session()
    try:
        match,fx,row,state,action=_validate(session,mid)
        return dict(mid=mid,digest=row.digest,chat_id=match.chat_id,fixture=fx.match_no,
                    tournament=fx.tournament_id,description=describe(state),
                    timestamp=row.captured_at.isoformat()+"Z",deliveries=len(state.get("record_deliveries") or []),
                    action=action,orphan=match.status in ORPHAN)
    finally:
        session.rollback()
        session.close()


def prepare(mid, digest, admin_tg):
    from database import get_session
    from models import AdminLog
    from services.saved_match_service import save_snapshot
    session=get_session()
    try:
        if session.get_bind().dialect.name=="sqlite":
            from sqlalchemy import text
            session.execute(text("BEGIN IMMEDIATE"))
        match,fx,row,state,action=_validate(session,mid)
        if row.digest!=digest:
            raise RestoreError("Checkpoint changed since preview. Open a new preview.")
        # Reserve the exact original fixture while the match awaits both captains.
        # No new Match row, no replay, no official statistics or wallet mutation.
        fx.status,fx.match_id="live",mid
        old_status=match.status
        saved=save_snapshot(mid,state,action,"blackbox_restore",prev_status=old_status,session=session)
        match.status="paused"
        match.completed_at=datetime.utcnow()
        mark_end(match,END_PAUSED)
        session.add(AdminLog(action="blackbox_restore",target_type="match",target_id=mid,
                    detail=f"Admin TG {admin_tg}; checkpoint {digest}; fixture {fx.id}; from {old_status}"))
        session.commit()
        return saved
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
