"""Explicit administrator recovery of verified T20 totals, not invented stats.

Use only when the original match has stopped and the full checkpoint cannot
be recovered. The original fixture and match ID remain linked. No player
statistics, rewards or ball-by-ball data are fabricated.
"""
import asyncio
import logging
import re
from datetime import datetime

from database import get_session
from models import (AdminLog, Match, MatchState, MatchScorecard, MatchRewardSettlement,
                    SavedMatch, Tournament, TournamentMatch, TournamentTeam)
from services.match_outcome import END_AUTO, END_PAUSED, END_COMPLETED, mark_end
from services.match_state_store import (A_COMPLETED, _deserialize, get_match_lock,
                                        cleanup_state)
from handlers.tournament_recovery import RecoveryError, STOPPED_STATUSES, _checkpoint, validate_terminal

logger = logging.getLogger(__name__)


def parse_scores(args):
    if len(args) != 8 or args[-1] != "CONFIRM":
        raise RecoveryError("Usage: /recoverresult <TournamentID> <FixtureNo> <FirstTeamShortName> "
                            "<Runs/Wkts> <Overs> <Runs/Wkts> <Overs> CONFIRM")
    if any(not re.fullmatch(r"[1-9][0-9]{0,9}", token) for token in args[:2]):
        raise RecoveryError("Invalid tournament or fixture number.")
    def innings(score, overs):
        m = re.fullmatch(r"([0-9]{1,3})/([0-9]{1,2})", score)
        o = re.fullmatch(r"([0-9]{1,2})(?:\.([0-5]))?", overs)
        if not m or not o:
            raise RecoveryError("Use score 81/9 and cricket overs 20.0 or 11.5.")
        runs, wickets = map(int, m.groups())
        balls = int(o[1]) * 6 + int(o[2] or 0)
        if wickets > 10 or not 1 <= balls <= 120:
            raise RecoveryError("Invalid T20 innings totals.")
        return runs, wickets, balls
    first, second = innings(args[3], args[4]), innings(args[5], args[6])
    if first[2] != 120 and first[1] != 10:
        raise RecoveryError("First innings has not finished.")
    if second[0] == first[0]:
        raise RecoveryError("Ties and Super Overs need full evidence.")
    if second[0] < first[0] and second[2] != 120 and second[1] != 10:
        raise RecoveryError("Second innings has not finished.")
    if second[0] > first[0] and second[1] == 10:
        raise RecoveryError("Winning chase cannot finish all out.")
    return int(args[0]), int(args[1]), args[2], first, second


def _lookup(tid, number):
    session = get_session()
    try:
        rows = session.query(TournamentMatch).filter_by(tournament_id=tid, match_no=number).all()
        if len(rows) != 1 or not rows[0].match_id:
            raise RecoveryError("Fixture must have exactly one original linked match. No changes made.")
        return rows[0].id, rows[0].match_id
    finally:
        session.close()


def _check_old_state(state, first, second, first_name, second_name):
    if not state:
        return
    if state.get("innings") == 2:
        if (state.get("inn1_runs"), state.get("inn1_wickets")) != first[:2]:
            raise RecoveryError("First innings conflicts with surviving checkpoint.")
        if (state.get("total_runs", 0) > second[0]
                or state.get("total_wickets", 0) > second[1]):
            raise RecoveryError("Checkpoint is ahead of the submitted final score.")
        if state.get("inn1_bat_team") and state["inn1_bat_team"].casefold() != first_name.casefold():
            raise RecoveryError("Batting order conflicts with checkpoint.")
        if state.get("bat_team_name") and state["bat_team_name"].casefold() != second_name.casefold():
            raise RecoveryError("Chasing team conflicts with checkpoint.")


def _apply(mid, fixture_id, tid, short, first, second, admin_tg):
    from services.tournament_service import record_manual_result
    from services.saved_match_service import save_snapshot
    session = get_session()
    try:
        match = session.get(Match, mid, with_for_update=True)
        if not match or match.status not in STOPPED_STATUSES:
            raise RecoveryError("Original match is not stopped. Do not overwrite an active match; "
                                "have an admin inspect and stop the stale match safely first.")
        if match.end_reason not in (None, END_AUTO, END_PAUSED):
            raise RecoveryError("Explicit termination requires manual review.")
        if (str(match.tournament_id) != str(tid) or match.winner_id is not None
                or match.loser_id is not None or match.margin_type
                or session.get(MatchRewardSettlement, mid)):
            raise RecoveryError("Existing result/settlement or tournament mismatch.")
        tour = session.get(Tournament, tid)
        if not tour or tour.overs != 20:
            raise RecoveryError("Result-only recovery is limited to 20-over tournaments.")
        fx = session.get(TournamentMatch, fixture_id, with_for_update=True)
        if (not fx or fx.tournament_id != tid or fx.match_id != mid
                or fx.status != "live" or fx.is_simulated or fx.stage not in ("league", "group")):
            raise RecoveryError("Fixture changed, is already completed, or is not a league fixture.")
        teams = [session.get(TournamentTeam, x) for x in (fx.team1_id, fx.team2_id)]
        if any(t is None for t in teams):
            raise RecoveryError("Fixture team missing.")
        selected = [t for t in teams if (t.short_name or "").casefold() == short.casefold()]
        if len(selected) != 1:
            raise RecoveryError("First batting team's short name must match the fixture.")
        batting = selected[0]
        chasing = next(t for t in teams if t.id != batting.id)
        state, source, saved = _checkpoint(session, mid)
        if state:
            try:
                validate_terminal(mid, state)
            except RecoveryError:
                pass
            else:
                raise RecoveryError("Full terminal checkpoint exists. Use /recovermatch instead.")
            if (str(state.get("tournament_id")) != str(tid)
                    or str(state.get("reserved_fixture_id")) != str(fixture_id)):
                raise RecoveryError("Checkpoint identity does not match the fixture.")
        if saved and (saved.reason == "forfeited" or saved.status == "resuming"):
            raise RecoveryError("Forfeit/resume conflict. No changes made.")
        if session.query(MatchScorecard).filter_by(match_id=mid).first():
            raise RecoveryError("A final scorecard already exists; use full recovery.")
        _check_old_state(state, first, second, batting.name, chasing.name)
        # Preserve evidence before clearing stale live state. Never overwrite an
        # existing saved snapshot with a less informative one.
        if state and not saved:
            save_snapshot(mid, state, A_COMPLETED, "cleared",
                          prev_status=match.status, session=session)
            saved = session.query(SavedMatch).filter_by(match_id=mid).first()
        if saved and saved.status == "saved":
            saved.status = "void"
        # Restore batting orientation, then invoke the existing manual-result
        # path in the same transaction. No other session sees scheduled.
        fx.team1_id, fx.team2_id = batting.id, chasing.id
        fx.status = "scheduled"
        session.flush()
        overs = lambda n: f"{n // 6}.{n % 6}"
        recorded = record_manual_result(session, fixture_id, inn1_runs=first[0],
            inn1_wickets=first[1], inn1_overs=overs(first[2]), inn2_runs=second[0],
            inn2_wickets=second[1], inn2_overs=overs(second[2]), simulated=False)
        recorded.match_id = mid
        winner = chasing if second[0] > first[0] else batting
        margin = 10-second[1] if winner.id == chasing.id else first[0]-second[0]
        kind = "wickets" if winner.id == chasing.id else "runs"
        recorded.result_text = f"{winner.name} won by {margin} {kind} (verified summary; stats incomplete)"
        # Set the official Match row without assuming franchise owner == captain.
        # Only set user winner when the surviving state provides that identity.
        if state and state.get("innings") == 2:
            match.winner_id = state.get("bat_team_id" if winner.id == chasing.id else "bowl_team_id")
            match.loser_id = state.get("bowl_team_id" if winner.id == chasing.id else "bat_team_id")
        match.status = "completed"
        match.completed_at = datetime.utcnow()
        match.inn1_runs, match.inn1_wickets = first[:2]
        match.inn2_runs, match.inn2_wickets = second[:2]
        match.margin_type, match.margin_value = kind, margin
        mark_end(match, END_COMPLETED)
        row = session.query(MatchState).filter_by(match_id=mid).first()
        if row:
            row.next_action = A_COMPLETED
        session.add(AdminLog(action="recover_summary_result", target_type="match",
            target_id=mid, target_name=f"{batting.name} vs {chasing.name}"[:150],
            detail=f"Admin TG {admin_tg}; fixture {fixture_id}; {first} {second}; result-only; checkpoint={source}"))
        chat_id = match.chat_id
        text = (f"Match #{mid} | Fixture {fx.match_no}\n"
                f"{batting.name}: {first[0]}/{first[1]} ({overs(first[2])})\n"
                f"{chasing.name}: {second[0]}/{second[1]} ({overs(second[2])})\n"
                f"{recorded.result_text}\n"
                "Source: administrator-confirmed summary image. Full batting, bowling, "
                "POTM, and delivery data unavailable; no individual statistics or rewards replayed.")
        session.commit()
        return text, chat_id
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


async def recoverresult_handler(update, context):
    from services.admin_ids import is_bot_admin
    from handlers.cipl_play import _cancel_timer
    from io import BytesIO
    msg, user = update.effective_message, update.effective_user
    if not msg or not user:
        return
    if not is_bot_admin(user.id):
        await msg.reply_text("Only bot admins can recover verified results.")
        return
    try:
        tid, number, short, first, second = parse_scores(getattr(context, "args", []) or [])
        fixture_id, mid = await asyncio.to_thread(_lookup, tid, number)
        async with get_match_lock(mid):
            text, chat_id = await asyncio.to_thread(_apply, mid, fixture_id, tid, short, first, second, user.id)
            _cancel_timer(context, mid)
            await asyncio.to_thread(cleanup_state, context, mid)
    except RecoveryError as exc:
        await msg.reply_text(str(exc))
        return
    except Exception:
        logger.exception("Result-only recovery failed")
        await msg.reply_text("Recovery could not be verified. Check server logs.")
        return
    await msg.reply_text(text)
    if chat_id:
        try:
            await context.bot.send_document(chat_id, document=BytesIO(text.encode("utf-8")),
                                            filename=f"MatchNo{mid}-partial.txt")
        except Exception:
            logger.exception("Partial result receipt delivery failed for %s", mid)
