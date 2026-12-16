"""Admin recovery of decided Approach tournament matches, on the original ID.

No replay, replacement fixture, or second award. Completed matches regenerate
presentation from durable evidence; legacy missing tournament accounting is
repaired only when the original reserved fixture is still bound to this match.
"""
import asyncio
import hashlib
import logging
from io import BytesIO

from database import get_session
from models import Match, MatchState, SavedMatch, TournamentMatch, MatchRewardSettlement
from datetime import datetime
from services.match_outcome import END_COMPLETED, END_AUTO, END_PAUSED, mark_end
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
    if (not isinstance(state, dict) or not is_cipl_state(state) or not state.get("tournament_id")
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


STOPPED_STATUSES = ("paused", "abandoned", "cancelled")
FINAL_CHECKPOINT = "final_checkpoint"


def preserve_final_checkpoint(mid, state):
    """Independent durable evidence, even if tournament accounting rolls back.

    Reuse SavedMatch storage, but mark it non-playable so /continue cannot
    bowl another ball. Never change a real forfeit's saved position.
    """
    from services.saved_match_service import save_snapshot
    from services.match_state_store import A_COMPLETED
    validate_terminal(mid, state)
    session = get_session()
    try:
        match = session.get(Match, mid, with_for_update=True)
        if not match or match.status not in ("active", "playing", "in_progress"):
            raise RecoveryError("Final checkpoint: match no longer active.")
        saved = session.query(SavedMatch).filter_by(match_id=mid).with_for_update().first()
        if saved and (saved.reason == "forfeited" or saved.status == "resuming"):
            raise RecoveryError("Final checkpoint conflicts with an existing save.")
        if saved and saved.reason == FINAL_CHECKPOINT:
            previous = _deserialize(saved.state_json)
            if _terminal_signature(previous) != _terminal_signature(state):
                raise RecoveryError("Conflicting final checkpoints.")
        save_snapshot(mid, state, A_COMPLETED, FINAL_CHECKPOINT,
                      prev_status=match.status, session=session)
        saved = session.query(SavedMatch).filter_by(match_id=mid).first()
        saved.status = "void"
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _terminal_signature(state):
    return tuple(state.get(k) for k in (
        "tournament_id", "reserved_fixture_id", "inn1_bat_team_id",
        "bat_team_id", "inn1_runs", "inn1_wickets", "total_runs",
        "total_wickets", "target"))


def _decode_recovery_state(raw, source):
    if not raw:
        return None
    try:
        state = _deserialize(raw)
        if not isinstance(state, dict):
            raise ValueError("Non-object checkpoint")
        return state
    except Exception as exc:
        # A corrupt source might contain newer evidence. Never silently
        # substitute an older checkpoint for official accounting.
        logger.warning("Unreadable %s during recovery", source, exc_info=True)
        raise RecoveryError(f"{source} is unreadable ({type(exc).__name__}). "
                            "Use /matchtxt for surviving evidence; manual reconciliation required.") from exc


def _checkpoint(session, mid, card=None):
    """Prefer a verified terminal snapshot; an older pause is not a final result."""
    row = session.query(MatchState).filter_by(match_id=mid).first()
    saved = session.query(SavedMatch).filter_by(match_id=mid).first()
    candidates = [
        ("final scorecard", (card or {}).get("arena_state")),
        ("live checkpoint", _decode_recovery_state(row.state_json, "Live checkpoint") if row else None),
        ("saved match", _decode_recovery_state(saved.state_json, "Saved match") if saved and
         saved.reason != "forfeited" and saved.status != "resuming" else None),
    ]
    # The Black Box is an additional evidence source, never an authorization
    # to overwrite a fixture or to bypass existing settlement checks.
    from services.match_black_box import latest_states
    candidates.extend(("black box", state) for state in latest_states(session, mid))
    terminal = []
    for source, state in candidates:
        try:
            validate_terminal(mid, state)
        except RecoveryError:
            continue
        terminal.append((source, state))
    if terminal:
        # Never choose between conflicting terminal scores.
        if any(_terminal_signature(state) != _terminal_signature(terminal[0][1])
               for _, state in terminal):
            raise RecoveryError("Conflicting final checkpoints; manual review required.")
        return terminal[0][1], terminal[0][0], saved
    for source, state in candidates:
        if state:
            return state, source, saved
    return None, "none", saved


def _inspect(mid):
    from services.match_webapp_service import load_final_scorecard
    session = get_session()
    try:
        match = session.get(Match, mid)
        if not match:
            raise RecoveryError("Match ID not found.")
        card = load_final_scorecard(session, mid)
        state, source, _ = _checkpoint(session, mid, card)
        return match.status, state, match.end_reason, source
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


def fixture_revision(fx):
    """Fingerprint the exact displayed result, including the scorecard."""
    values = tuple(getattr(fx, field) for field in (
        "id", "tournament_id", "tournament_stage_id", "match_no",
        "status", "match_id", "is_simulated", "team1_id", "team2_id",
        "winner_team_id", "result_text", "completed_at", "inn1_runs",
        "inn1_wickets", "inn1_balls", "inn2_runs", "inn2_wickets",
        "inn2_balls", "scorecard_json", "result_type"))
    return hashlib.sha256(repr(values).encode()).hexdigest()


def evidence_revision(state):
    return hashlib.sha256(repr(state).encode()).hexdigest()


def inspect_fixture_evidence(session, fx, mid):
    """Read-only inspection; never associate a match merely by its teams."""
    from services.match_webapp_service import load_final_scorecard
    from services.tournament_service import _collect_player_lines
    from handlers.cipl_play import _cipl_potm_select
    match = session.get(Match, mid)
    if not match or match.tournament_id != fx.tournament_id:
        raise RecoveryError("Match does not belong to this tournament.")
    state, source, saved = _checkpoint(session, mid, load_final_scorecard(session, mid))
    result = validate_terminal(mid, state)
    if str(state.get("reserved_fixture_id")) != str(fx.id):
        raise RecoveryError("The checkpoint belongs to a different fixture.")
    lines = _collect_player_lines(state)
    if not lines:
        raise RecoveryError("No player scorecard evidence survives.")
    potm = _cipl_potm_select(state, result["winner"])
    can_replace = (fx.status == "completed" and fx.is_simulated
                   and fx.match_id is None and not fx.scorecard_json
                   and match.status in STOPPED_STATUSES
                   and match.end_reason in (None, END_AUTO, END_PAUSED)
                   and match.winner_id is None and match.loser_id is None
                   and not match.margin_type
                   and not session.get(MatchRewardSettlement, mid)
                   and not (saved and saved.status == "resuming"))
    return dict(mid=mid, source=source, status=match.status, result=result,
                inn1_team=state.get("inn1_bat_team"), inn2_team=state.get("bat_team_name"),
                inn1_runs=state["inn1_runs"], inn1_wickets=state["inn1_wickets"],
                inn2_runs=state["total_runs"], inn2_wickets=state["total_wickets"],
                deliveries=len(state.get("record_deliveries") or []),
                lines=lines, potm=potm, can_replace=can_replace,
                revision=evidence_revision(state))


def _repair_stopped(mid, *, missing_live=False, replacement=None, db=None):
    """Finalize a falsely stopped match's tournament records in one transaction.

    Do not repeat career totals, wallet payouts or penalties for legacy rows:
    they lack a universal per-effect receipt. The tournament is rebuilt from
    its exact official fixture, not from career aggregates.
    """
    from handlers.cipl_play import _cipl_calc_potm
    from services.match_webapp_service import load_final_scorecard, save_final_scorecard
    from services.tournament_service import record_tournament_match
    session = db if db is not None else get_session()
    try:
        if replacement is not None:
            from services.tournament_studio import _lock
            _lock(session, replacement[0])
        match = session.get(Match, mid, with_for_update=True)
        allowed = ("active", "playing", "in_progress") if missing_live else STOPPED_STATUSES
        if not match or match.status not in allowed:
            raise RecoveryError("Match status changed; retry recovery.")
        if missing_live and session.query(MatchState).filter_by(match_id=mid).first():
            raise RecoveryError("Live state reappeared; retry normal recovery.")
        if match.end_reason not in (None, END_AUTO, END_PAUSED):
            raise RecoveryError("Explicit admin/player termination cannot be overwritten automatically.")
        if (match.winner_id is not None or match.loser_id is not None
                or match.margin_type or session.get(MatchRewardSettlement, mid)):
            raise RecoveryError("Existing settlement/result detected; manual review required.")
        if replacement is not None:
            session.query(SavedMatch).filter_by(match_id=mid).with_for_update().first()
        card = load_final_scorecard(session, mid)
        state, source, saved = _checkpoint(session, mid, card)
        result = validate_terminal(mid, state)
        if saved and saved.status == "resuming":
            raise RecoveryError("A resume is already in progress; retry after it finishes.")
        if not state.get("reserved_fixture_id") or str(match.tournament_id) != str(state["tournament_id"]):
            raise RecoveryError("Original tournament identity could not be verified.")
        fx = session.get(TournamentMatch, int(state["reserved_fixture_id"]), with_for_update=True)
        if not fx or str(fx.tournament_id) != str(state["tournament_id"]):
            raise RecoveryError("Original fixture has changed; no changes made.")
        if replacement is not None:
            tid, fid, expected_fixture, expected_evidence = replacement
            if (fx.tournament_id != tid or fx.id != fid
                    or fixture_revision(fx) != expected_fixture
                    or evidence_revision(state) != expected_evidence
                    or not fx.match_no or fx.status != "completed"
                    or not fx.is_simulated or fx.match_id is not None
                    or fx.scorecard_json):
                raise RecoveryError("Result or evidence changed, or is not a score-only simulation. Inspect again.")
            from services.tournament_service import _collect_player_lines
            if not _collect_player_lines(state):
                raise RecoveryError("No player scorecard evidence survives.")
        elif fx.is_simulated or not (
                (fx.status == "live" and fx.match_id == mid) or
                (fx.status == "scheduled" and fx.match_id is None)):
            raise RecoveryError("Original fixture has changed or already been played; no changes made.")
        # Validate exact sides before calling the legacy pair-searching recorder.
        from services.tournament_service import tournament_team_for_challenge_team
        from models import TournamentTeam
        sides = []
        direct = state.get("tournament_tteam_by_user") or {}
        challenge = state.get("tournament_team_by_user") or {}
        for uid in (state.get("inn1_bat_team_id"), state.get("bat_team_id")):
            if direct:
                team = session.get(TournamentTeam, direct.get(str(uid), direct.get(uid)))
            else:
                team = tournament_team_for_challenge_team(
                    session, int(state["tournament_id"]), challenge.get(str(uid), challenge.get(uid)))
            if not team or team.tournament_id != fx.tournament_id:
                raise RecoveryError("Original team identities could not be verified.")
            sides.append(team.id)
        if set(sides) != {fx.team1_id, fx.team2_id}:
            raise RecoveryError("Original fixture teams changed; no changes made.")
        if replacement is not None:
            from services.tournament_service import delete_tournament_match
            # Existing reset checks protect downstream stages and settled finals.
            # Reset and recovery share a single transaction: failure rolls both back.
            delete_tournament_match(session, fx.id)
            if fx.status != "scheduled" or fx.match_id is not None:
                raise RecoveryError("Fixture reset did not preserve the scheduled match.")
        fx.status, fx.match_id = "live", mid
        winner = state["bat_team_id"] if result["margin_type"] == "wickets" else state["bowl_team_id"]
        loser = state["bowl_team_id"] if result["margin_type"] == "wickets" else state["bat_team_id"]
        result_text = f"{result['winner']} beat {result['loser']} by {result['margin']} {result['margin_type']}"
        recorded = record_tournament_match(session, state, winner_user_id=winner, result_text=result_text)
        if not recorded or recorded.id != fx.id:
            raise RecoveryError("Exact fixture accounting failed; no changes made.")
        match.status = "completed"
        match.completed_at = datetime.utcnow()
        match.winner_id, match.loser_id = winner, loser
        match.margin_type, match.margin_value = result["margin_type"], result["margin"]
        match.inn1_runs, match.inn1_wickets = state["inn1_runs"], state["inn1_wickets"]
        match.inn2_runs, match.inn2_wickets = state["total_runs"], state["total_wickets"]
        mark_end(match, END_COMPLETED)
        potm = _cipl_calc_potm(state, result["winner"])
        if not card:
            if not save_final_scorecard(session, mid, result_text=result_text,
                                        arena_state=state, potm=potm, archive=False):
                raise RecoveryError("Could not save final scorecard.")
            session.flush()
            card = load_final_scorecard(session, mid)
        if not card or not card.get("innings"):
            raise RecoveryError("No verified final innings.")
        if saved and saved.status == "saved":
            saved.status = "void"
        chat_id = match.chat_id or state.get("chat_id")
        if db is None:
            session.commit()
        return state, result, card, potm, True, chat_id
    except Exception:
        session.rollback()
        raise
    finally:
        if db is None:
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
        state, source, saved = _checkpoint(session, mid, card)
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
    files = []
    try:
        text = _build_text_scorecard(mid, card["innings"], card.get("result_text"),
                                     card.get("super_over"), state=state, potm=potm)
        files.append((f"MatchNo{mid}.txt", text))
    except Exception:
        logger.exception("Recovery TXT rendering failed match %s", mid)
        files.append((f"MatchNo{mid}.txt", None))
    try:
        name = analysis_filename(mid)
        html = build_match_analysis_html(state, result, card, potm)
        files.append((name, html))
    except Exception:
        logger.exception("Recovery HTML rendering failed match %s", mid)
        files.append((f"MatchNo{mid}_analysis.html", None))
    return files


def _fixture_match_id(tid, number):
    session = get_session()
    try:
        rows = session.query(TournamentMatch).filter_by(
            tournament_id=tid, match_no=number).all()
        if len(rows) != 1:
            raise RecoveryError("Fixture number is missing or ambiguous in this tournament.")
        fx = rows[0]
        if fx.match_id:
            return fx.match_id
        # A stale-fixture repair may already have released the link. Look only
        # at archived summaries carrying this exact tournament and fixture ID.
        from models import MatchScorecardImage
        from services.scorecard_delivery import load_cards
        candidates = set()
        matches = session.query(Match.id).filter_by(tournament_id=tid).all()
        mids = [row[0] for row in matches]
        if mids:
            archived = session.query(MatchScorecardImage.match_id).filter(
                MatchScorecardImage.match_id.in_(mids),
                MatchScorecardImage.card_type == "summary").distinct().all()
            for (mid,) in archived:
                for card in load_cards(mid, session=session):
                    payload = card["payload"]
                    if (card["card_type"] == "summary" and
                            str(payload.get("tournament_id")) == str(tid) and
                            str(payload.get("fixture_id")) == str(fx.id)):
                        candidates.add(mid)
        if len(candidates) > 1:
            raise RecoveryError("Multiple archived matches for this fixture. Manual review required.")
        if candidates:
            return candidates.pop()
        # If the summary archive is empty, the intact checkpoint can establish
        # exact fixture identity. Recovery still validates settlement separately.
        from services.blackbox_restore import resolve_fixture, RestoreError
        try:
            return resolve_fixture(tid, number)
        except RestoreError as exc:
            raise RecoveryError(str(exc)) from exc
    finally:
        session.close()


def _summary_diagnostic(mid):
    from services.scorecard_delivery import load_cards
    for card in load_cards(mid):
        if card["card_type"] != "summary":
            continue
        p = card["payload"]
        if not p.get("tournament_id") or not p.get("fixture_id"):
            continue
        return (f"Archived summary found for match #{mid} (fixture ID {p['fixture_id']}).\n"
                f"{p.get('inn1_team')}: {p.get('inn1_runs')}/{p.get('inn1_wickets')} "
                f"({p.get('inn1_overs')})\n"
                f"{p.get('inn2_team')}: {p.get('inn2_runs')}/{p.get('inn2_wickets')} "
                f"({p.get('inn2_overs')})\n"
                f"{p.get('winner_name')} — {p.get('win_margin_text')}\n"
                "Summary contains only top performers, not full player or ball data. "
                "Use verified full scorecard import or a database backup for exact recovery. "
                "No official stats were invented or changed.")
    return ("No archived tournament summary found for this internal match ID. "
            "If you have the original summary image, /recoverresult can record "
            "verified innings totals and standings only; missing player data remains unavailable.")


async def recoverfixture_handler(update, context):
    from services.admin_ids import is_bot_admin
    msg, user = update.effective_message, update.effective_user
    if not msg or not user:
        return
    if not is_bot_admin(user.id):
        await msg.reply_text("Only bot admins can recover tournament fixtures.")
        return
    args = getattr(context, "args", None) or []
    if len(args) != 2 or any(not x.isascii() or not x.isdigit() or len(x) > 10
                             or not 0 < int(x) <= 2147483647 for x in args):
        await msg.reply_text("Usage: /recoverfixture <TournamentID> <FixtureNumber>")
        return
    try:
        mid = await asyncio.to_thread(_fixture_match_id, *map(int, args))
    except RecoveryError as exc:
        await msg.reply_text(str(exc))
        return
    except Exception:
        logger.exception("Fixture recovery lookup failed")
        await msg.reply_text("Fixture lookup failed; check server logs.")
        return
    await recovermatch_handler(update, context, resolved_mid=mid)


async def recovermatch_handler(update, context, *, resolved_mid=None):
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
    token = str(resolved_mid) if resolved_mid is not None else (args[0].removeprefix("#") if len(args) == 1 else "")
    if not (token.isascii() and token.isdigit() and len(token) <= 10
            and 0 < int(token) <= 2147483647):
        await msg.reply_text("Usage: /recovermatch #123")
        return
    mid = int(token)
    partial_accounting = False
    phase = "checkpoint lookup"
    try:
        async with get_match_lock(mid):
            status, state, end_reason, source = await asyncio.to_thread(_inspect, mid)
            phase = "validate recorded match and fixture"
            if not state:
                raise RecoveryError(f"Match #{mid}: status={status}, end reason={end_reason or 'unknown'}. "
                                    "No surviving final scorecard, live checkpoint or saved match. "
                                    "Exact recovery requires a database backup or original scorecard evidence.\n"
                                    + await asyncio.to_thread(_summary_diagnostic, mid))
            if status in ("active", "playing", "in_progress"):
                if _super_over_active(context, mid):
                    raise RecoveryError("Super Over is active. Use /rcl.")
                phase = "read live state"
                live_state = await _gs(context, mid)
                if not live_state:
                    # Only a verified terminal backup, with no live row and no
                    # existing settlement, can use this non-gameplay path.
                    validate_terminal(mid, state)
                    phase = "repair missing live state accounting"
                    state, result, card, potm, repaired, chat_id = await asyncio.to_thread(
                        _repair_stopped, mid, missing_live=True)
                    partial_accounting = True
                else:
                    state = live_state
                    validate_terminal(mid, state)
                    await asyncio.to_thread(_validate_live_fixture, mid, state)
                    phase = "finalize active match"
                    await _complete_match(context, mid, state, recovery=True)
                    phase = "verify completed accounting"
                    state, result, card, potm, repaired, chat_id = await asyncio.to_thread(
                        _repair_completed, mid)
                phase = "render recovered artifacts"
                files = await asyncio.to_thread(_render_files, mid, state, result, card, potm)
            elif status == "completed":
                phase = "verify or repair completed accounting"
                state, result, card, potm, repaired, chat_id = await asyncio.to_thread(
                    _repair_completed, mid)
                phase = "render recovered artifacts"
                files = await asyncio.to_thread(_render_files, mid, state, result, card, potm)
            elif status in STOPPED_STATUSES:
                validate_terminal(mid, state)
                phase = "repair stopped match accounting"
                state, result, card, potm, repaired, chat_id = await asyncio.to_thread(
                    _repair_stopped, mid)
                phase = "render recovered artifacts"
                files = await asyncio.to_thread(_render_files, mid, state, result, card, potm)
            else:
                raise RecoveryError(f"Match #{mid}: status={status}, end reason={end_reason or 'unknown'}, "
                                    f"checkpoint={source}. Not eligible for automatic recovery.")
    except RecoveryError as exc:
        try:
            diagnostic = await asyncio.to_thread(_summary_diagnostic, mid)
        except Exception:
            diagnostic = "Archived summary lookup failed."
        message = str(exc)
        if diagnostic not in message:
            message += "\n\n" + diagnostic
        await msg.reply_text(message)
        return
    except Exception as exc:
        # Do not expose raw database exceptions, SQL or secrets in Telegram.
        logger.exception("Tournament recovery failed: match %s admin %s stage %s",
                         mid, user.id, phase)
        await msg.reply_text(
            f"Match #{mid}: recovery incomplete.\n"
            f"Stage: {phase}\nError type: {type(exc).__name__}\n"
            "Official settlement may already have committed; do not clear or replay the match.\n"
            f"Use /matchdebug {mid} and /matchtxt {mid} for surviving evidence. "
            f"Check server logs for 'Tournament recovery failed: match {mid}'.")
        return

    lines = [f"Match #{mid} — recovery", "Official fixture and final scorecard: verified",
             "Tournament accounting: " + ("repaired" if repaired else "recorded"),
             "Original match ID preserved; no duplicate reward awarded."]
    if status in STOPPED_STATUSES or partial_accounting:
        lines.append("Recovered from " + source + " (previous status: " + status + ").")
        lines.append("Career totals, wallet rewards and penalties were not replayed; review separately.")
    for name, content in files:
        if not content or not chat_id:
            lines.append(f"{name}: rendering unavailable or original chat missing; use /matchtxt {mid} for evidence")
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
