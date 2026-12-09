"""Admin recovery of decided Approach tournament matches, on the original ID.

No replay, replacement fixture, or second award. Completed matches regenerate
presentation from durable evidence; legacy missing tournament accounting is
repaired only when the original reserved fixture is still bound to this match.
"""
import asyncio
import logging
from io import BytesIO

from database import get_session
from models import Match, MatchState, TournamentMatch
from services.match_outcome import END_COMPLETED
from services.match_state_store import _deserialize, get_match_lock
from services import cipl_match

logger = logging.getLogger(__name__)


class RecoveryError(Exception):
    pass


def has_final_card(mid):
    from services.match_webapp_service import load_final_scorecard
    session = get_session()
    try:
        return bool(load_final_scorecard(session, mid))
    finally:
        session.close()


def validate_terminal(mid, state):
    from handlers.cipl_play import _innings_quota_used, is_cipl_state
    if (not is_cipl_state(state) or not state.get("tournament_id")
            or str(state.get("match_id")) != str(mid)):
        raise RecoveryError("No matching tournament checkpoint survives.")
    if state.get("innings") != 2 or not _innings_quota_used(state):
        raise RecoveryError("Checkpoint is not a finished chase. Use /rcl or /continue.")
    result = cipl_match.compute_result(state)
    if result["tie"]:
        raise RecoveryError("Tied regulation scores require Super Over recovery; use /rcl.")
    return result


def _fixture(session, mid, state, *, allow_completed):
    # Never use the pair search: a different leg may already be underway.
    fixture_id = state.get("reserved_fixture_id")
    if not fixture_id:
        raise RecoveryError("No exact reserved fixture ID; manual reconciliation required.")
    fx = session.get(TournamentMatch, int(fixture_id), with_for_update=True)
    if (not fx or fx.match_id != mid
            or str(fx.tournament_id) != str(state["tournament_id"])
            or fx.is_simulated or fx.status not in
            (("live", "completed") if allow_completed else ("live",))):
        raise RecoveryError("Original fixture is no longer bound to this match. No changes made.")
    return fx


def _check_recorded_result(match, state, result):
    winner = state["bat_team_id"] if result["margin_type"] == "wickets" else state["bowl_team_id"]
    loser = state["bowl_team_id"] if result["margin_type"] == "wickets" else state["bat_team_id"]
    if (match.end_reason != END_COMPLETED or match.winner_id != winner
            or match.loser_id != loser or match.margin_type != result["margin_type"]
            or match.margin_value != result["margin"]
            or (match.inn1_runs, match.inn1_wickets, match.inn2_runs, match.inn2_wickets)
            != (state.get("inn1_runs"), state.get("inn1_wickets"),
                state.get("total_runs"), state.get("total_wickets"))):
        raise RecoveryError("Saved score conflicts with official result. Manual review required.")


def _inspect(mid):
    from services.match_webapp_service import load_final_scorecard
    session = get_session()
    try:
        match = session.get(Match, mid)
        if not match:
            raise RecoveryError("Match ID not found.")
        card = load_final_scorecard(session, mid)
        row = session.query(MatchState).filter_by(match_id=mid).first()
        state = (card or {}).get("arena_state") or (_deserialize(row.state_json) if row else None)
        return match.status, state
    finally:
        session.close()


def _validate_live_fixture(mid, state):
    session = get_session()
    try:
        match = session.get(Match, mid, with_for_update=True)
        if not match or match.status not in ("active", "playing", "in_progress"):
            raise RecoveryError("Match is no longer active.")
        _fixture(session, mid, state, allow_completed=False)
    finally:
        session.close()


def _repair_completed(mid):
    from handlers.cipl_play import _cipl_calc_potm
    from services.match_webapp_service import load_final_scorecard, save_final_scorecard
    from services.tournament_service import record_tournament_match
    session = get_session()
    try:
        match = session.get(Match, mid, with_for_update=True)
        if not match or match.status != "completed":
            raise RecoveryError("Match has not been officially completed.")
        card = load_final_scorecard(session, mid)
        row = session.query(MatchState).filter_by(match_id=mid).first()
        state = (card or {}).get("arena_state") or (_deserialize(row.state_json) if row else None)
        result = validate_terminal(mid, state)
        _check_recorded_result(match, state, result)
        fx = _fixture(session, mid, state, allow_completed=True)
        repaired = False
        if fx.status != "completed":
            # Career/reward accounting already belongs to the completed Match.
            # Only fill its original tournament fixture; never run it again.
            recorded = record_tournament_match(session, state)
            if not recorded or recorded.id != fx.id:
                raise RecoveryError("Tournament accounting could not be reconciled.")
            repaired = True
        potm = _cipl_calc_potm(state, result["winner"])
        result_text = f"{result['winner']} beat {result['loser']} by {result['margin']} {result['margin_type']}"
        if not card:
            if not save_final_scorecard(session, mid, result_text=result_text,
                                        arena_state=state, potm=potm, archive=False):
                raise RecoveryError("Could not rebuild the final scorecard.")
            session.flush()
            card = load_final_scorecard(session, mid)
        if not card or not card.get("innings"):
            raise RecoveryError("Final scorecard has no verified innings.")
        session.commit()
        return state, result, card, potm, repaired, match.chat_id or state.get("chat_id")
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _render_files(mid, state, result, card, potm):
    from services.match_webapp_service import _build_text_scorecard
    from services.match_analysis import analysis_filename, build_match_analysis_html
    text = _build_text_scorecard(mid, card["innings"], card.get("result_text"),
                                 card.get("super_over"), state=state, potm=potm)
    html = build_match_analysis_html(state, result, card, potm)
    return [(f"MatchNo{mid}.txt", text), (analysis_filename(mid), html)]


async def recovermatch_handler(update, context):
    from services.admin_ids import is_bot_admin
    from handlers.cipl_play import _gs, _complete_match, _super_over_active
    from services import tg_storage_service
    msg, user = update.effective_message, update.effective_user
    if msg is None or user is None:
        return
    if not is_bot_admin(user.id):
        await msg.reply_text("Only bot admins can recover official tournament matches.")
        return
    args = getattr(context, "args", None) or []
    token = args[0].removeprefix("#") if len(args) == 1 else ""
    if not (token.isascii() and token.isdigit() and len(token) <= 10
            and 0 < int(token) <= 2147483647):
        await msg.reply_text("Usage: /recovermatch #123")
        return
    mid = int(token)
    try:
        async with get_match_lock(mid):
            status, state = await asyncio.to_thread(_inspect, mid)
            if status in ("active", "playing", "in_progress"):
                if _super_over_active(context, mid):
                    raise RecoveryError("Super Over is active. Use /rcl.")
                state = await _gs(context, mid)
                validate_terminal(mid, state)
                await asyncio.to_thread(_validate_live_fixture, mid, state)
                await _complete_match(context, mid, state, recovery=True)
                # Explicit recovery delivers both files and reports their
                # individual outcomes rather than relying on best-effort sends.
                state, result, card, potm, repaired, chat_id = await asyncio.to_thread(
                    _repair_completed, mid)
                files = await asyncio.to_thread(_render_files, mid, state, result, card, potm)
            elif status == "completed":
                state, result, card, potm, repaired, chat_id = await asyncio.to_thread(
                    _repair_completed, mid)
                files = await asyncio.to_thread(_render_files, mid, state, result, card, potm)
            else:
                raise RecoveryError("Match is not active or completed. Use the existing saved-match tools.")
    except RecoveryError as exc:
        await msg.reply_text(str(exc))
        return
    except Exception:
        logger.exception("Tournament recovery failed: match %s admin %s", mid, user.id)
        await msg.reply_text(f"Match #{mid}: recovery incomplete. Check server logs and retry with the same ID.")
        return

    lines = [f"Match #{mid} — recovery", "Official fixture and final scorecard: verified",
             "Tournament accounting: " + ("repaired" if repaired else "recorded"),
             "Original match ID preserved; no duplicate reward awarded."]
    for name, content in files:
        if not content or not chat_id:
            lines.append(f"{name}: not delivered")
            continue
        try:
            doc = BytesIO(content.encode("utf-8"))
            doc.name = name
            await context.bot.send_document(chat_id, document=doc, filename=name)
            lines.append(f"{name}: sent to original chat")
        except Exception:
            logger.exception("Recovery chat delivery failed %s %s", mid, name)
            lines.append(f"{name}: chat delivery failed")
        if tg_storage_service.is_configured():
            try:
                archived = await tg_storage_service.upload_text_async(content, name)
                lines.append(f"{name}: " + ("archived" if archived else "archive failed"))
            except Exception:
                logger.exception("Recovery archive failed %s %s", mid, name)
                lines.append(f"{name}: archive failed")
    logger.info("Tournament recovery match %s by admin %s: %s", mid, user.id, lines)
    await msg.reply_text("\n".join(lines))
