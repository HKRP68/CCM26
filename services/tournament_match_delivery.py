"""Transactional outbox for committed CIPL tournament results.

One leased row per artifact. No gameplay or accounting writes. Telegram has
no idempotency key for sends: a crash after a successful send but before
acknowledgement can duplicate that artifact, never the official result.
"""
import asyncio
import json
import logging
import time
from datetime import datetime, timedelta
from io import BytesIO
from uuid import uuid4

from database import get_session

logger = logging.getLogger(__name__)
KINDS = ("result", "summary", "txt", "html", "archive_txt", "archive_html", "archive_records",
         "highlights", "records", "extras")
MAX_ATTEMPTS = 8
LEASE_SECONDS = 600


def enqueue(session, mid, chat_id, prize=None, news=""):
    from models import TournamentMatchDelivery as Job
    from services import tg_storage_service as storage
    data = json.dumps({"prize": prize, "news": news}, default=str)
    pending = {(r.match_id, r.kind) for r in session.new if isinstance(r, Job)}
    for kind in KINDS:
        if kind.startswith("archive_") and not storage.is_configured():
            continue
        if (mid, kind) not in pending and session.get(Job, (mid, kind)) is None:
            session.add(Job(match_id=mid, kind=kind, chat_id=chat_id,
                            status="pending", attempts=0,
                            due_at=datetime.utcnow(), metadata_json=data))


def _claim(kinds=None):
    from models import TournamentMatchDelivery as Job
    from sqlalchemy import case
    now = datetime.utcnow()
    session = get_session()
    try:
        # Atomic lease prevents multiple pollers taking the same artifact.
        due = session.query(Job).filter(Job.status.in_(("pending", "sending")), Job.due_at <= now)
        if kinds:
            due = due.filter(Job.kind.in_(kinds))
        due.filter(Job.attempts >= MAX_ATTEMPTS).update(
                {"status": "failed", "claim_token": None,
                 "last_error": "Retry limit reached after expired lease"}, synchronize_session=False)
        query = due.filter(Job.attempts < MAX_ATTEMPTS)
        row = (query.order_by(
                    case((Job.kind == "result", 0), (Job.kind == "summary", 1),
                         (Job.kind.in_(("txt", "html")), 2), else_=3),
                    Job.due_at, Job.match_id).with_for_update(skip_locked=True).first())
        if row is None:
            session.commit()
            return None
        row.attempts += 1
        row.status = "sending"
        row.claim_token = uuid4().hex
        row.due_at = now + timedelta(seconds=LEASE_SECONDS)
        job = (row.match_id, row.kind, row.chat_id, row.claim_token,
               row.attempts, json.loads(row.metadata_json or "{}"))
        session.commit()
        return job
    finally:
        session.close()


def _finish(job, error=None, message_id=None, archive_file_id=None):
    from models import TournamentMatchDelivery as Job
    mid, kind, _, token, attempt, _ = job
    session = get_session()
    try:
        row = session.get(Job, (mid, kind), with_for_update=True)
        if not row or row.claim_token != token:
            return
        row.claim_token = None
        row.last_error = str(error)[:500] if error else None
        row.sent_message_id = message_id
        if error:
            row.status = "failed" if attempt >= MAX_ATTEMPTS else "pending"
            row.due_at = datetime.utcnow() + timedelta(seconds=min(900, 5*2**attempt))
        else:
            row.status = "sent"
            if archive_file_id and kind in ("archive_txt", "archive_html", "archive_records"):
                from models import MatchEvidenceArchive
                receipt = session.get(MatchEvidenceArchive, (mid, kind))
                if receipt is None:
                    receipt = MatchEvidenceArchive(match_id=mid, kind=kind, file_id=archive_file_id)
                    session.add(receipt)
                else:
                    receipt.file_id = archive_file_id
                    receipt.recorded_at = datetime.utcnow()
        session.commit()
    finally:
        session.close()


def _load(mid):
    from models import Match, TournamentMatch
    from services.match_webapp_service import load_final_scorecard
    from services import cipl_match
    session = get_session()
    try:
        match = session.get(Match, mid)
        fixture = session.query(TournamentMatch).filter_by(match_id=mid, status="completed").first()
        card = load_final_scorecard(session, mid)
        if not match or match.status != "completed" or not fixture or not card:
            raise RuntimeError("Official result or final scorecard unavailable")
        state = card.get("arena_state")
        if not isinstance(state, dict) or state.get("mode") != "cipl_approach":
            raise RuntimeError("Verified Approach state unavailable")
        if (str(state.get("match_id")) != str(mid)
                or str(state.get("tournament_id")) != str(fixture.tournament_id)
                or (state.get("reserved_fixture_id") and
                    str(state["reserved_fixture_id"]) != str(fixture.id))
                or state.get("innings") != 2 or not cipl_match.is_innings_over(state)
                or card.get("super_over")):
            raise RuntimeError("Checkpoint does not identify a finished regulation match")
        recorded = (fixture.inn1_runs, fixture.inn1_wickets, fixture.inn2_runs, fixture.inn2_wickets)
        actual = (state.get("inn1_runs"), state.get("inn1_wickets"),
                  state.get("total_runs"), state.get("total_wickets"))
        if recorded != actual:
            raise RuntimeError("Final scorecard conflicts with current official fixture")
        result = cipl_match.compute_result(state)
        return state, result, card
    finally:
        session.close()


def _file(mid, kind, state, result, card):
    if kind == "archive_records":
        from services.match_black_box import inspect
        report = inspect(mid, 0, 0, admin=True)
        return f"MatchNo{mid}_records.txt", report["text"]
    from handlers.cipl_play import _cipl_calc_potm
    from services.match_webapp_service import _build_text_scorecard
    from services.match_analysis import analysis_filename, build_match_analysis_html
    potm = _cipl_calc_potm(state, None if result["tie"] else result.get("winner"))
    if kind.endswith("txt"):
        return (f"MatchNo{mid}.txt", _build_text_scorecard(mid, card["innings"],
            card.get("result_text"), card.get("super_over"), state=state, potm=potm))
    return analysis_filename(mid), build_match_analysis_html(state, result, card, potm)


async def _deliver(context, job):
    from handlers import cipl_play as cp
    from services import scorecard_delivery as sd
    from telegram import InlineKeyboardMarkup
    mid, kind, chat_id, _, _, meta = job
    state, result, card = await asyncio.to_thread(_load, mid)
    # Rebuild display state only from the committed snapshot.
    # Optional UI must not block summary or either file lane.
    markup = None
    if kind in ("result", "summary", "txt", "html"):
        try:
            row = cp._miniapp_row(state)
            markup = InlineKeyboardMarkup(row) if row else None
        except Exception:
            logger.warning("Match %s delivery keyboard unavailable", mid, exc_info=True)
    if kind in ("result", "summary"):
        try:
            mentions = cp._team_user_mentions(state)
        except Exception:
            mentions = {}
        line = cp.match_result_line(result, mentions)
    if kind == "result":
        text = cp._completion_text(state, result, line, meta.get("prize"), meta.get("news") or "")
        if state.get("result_msg_id"):
            try:
                return await context.bot.edit_message_text(text, chat_id=chat_id,
                    message_id=state["result_msg_id"], parse_mode="HTML", reply_markup=markup)
            except Exception as exc:
                from telegram.error import BadRequest
                if isinstance(exc, BadRequest) and "not modified" in str(exc).lower():
                    from types import SimpleNamespace
                    return SimpleNamespace(message_id=state["result_msg_id"])
                if not isinstance(exc, BadRequest) or "not found" not in str(exc).lower():
                    raise
        return await context.bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=markup)
    if kind == "summary":
        # Persist the replay payload even if rendering or the upload fails.
        def render():
            best = cp._cipl_potm_select(state, None if result["tie"] else result.get("winner"))
            if best:
                state["potm_player_id"], state["potm_roster_id"] = best.get("player_id"), best.get("rid")
            return cp._build_cipl_summary_image(state, result)
        img = await asyncio.to_thread(render)
        if not img:
            payload = state.get("_summary_payload") or await asyncio.to_thread(cp.cipl_summary_payload, state, result)
            await asyncio.to_thread(sd.record_cards, mid, chat_id, [{
                "card_type": sd.CARD_SUMMARY, "innings": sd.WHOLE_MATCH,
                "caption": cp._summary_caption(state, line), "payload": payload}])
            raise RuntimeError("Summary renderer produced no image")
        msg = await sd.send_summary_card(context.bot, chat_id, mid, img,
            payload=state.get("_summary_payload"), caption=cp._summary_caption(state, line),
            cache_file_id=False, reply_markup=markup)
        if msg is None:
            raise RuntimeError("Summary delivery not acknowledged")
        return msg
    if kind in ("txt", "html", "archive_txt", "archive_html", "archive_records"):
        name, content = await asyncio.to_thread(_file, mid, kind, state, result, card)
        if not content:
            raise RuntimeError("Empty final artifact")
        if kind.startswith("archive_"):
            from services import tg_storage_service
            file_id = await tg_storage_service.upload_text_async(content, name)
            if not file_id:
                raise RuntimeError("Storage upload not acknowledged")
            return file_id
        return await context.bot.send_document(chat_id, document=BytesIO(content.encode("utf-8")),
                                                filename=name, reply_markup=markup)
    if kind == "highlights":
        from services import highlights
        highlights.mark_winning_hit(state, result)
        title = f"{state.get('bowl_team_name', '')} vs {state.get('bat_team_name', '')}"
        text = highlights.render_reel(state, title_teams=title)
        if text:
            # Existing rich delivery can fall back to HTML.
            from handlers.cipl_play import R
            blocks = highlights.reel_blocks(state, title_teams=title)
            sent = await R.send_rich_message(context.bot, chat_id, blocks, text)
            if sent is None:
                raise RuntimeError("Highlights delivery not acknowledged")
            from services.tournament_director_delivery import schedule_review
            moments, _ = highlights.build_reel(state, size=12)
            schedule_review(context, state, sent, moments, text, blocks)
            return sent
        return None
    if kind == "records":
        from services.league_record_publications import reconcile
        from services import league_records
        def rebuild_publications():
            from models import TournamentMatch
            session = get_session()
            try:
                fixture = session.query(TournamentMatch).filter_by(match_id=mid, status="completed").first()
                if not fixture:
                    raise RuntimeError("Missing official fixture")
                reconcile(session, fixture.tournament_id, appended_match=fixture)
                session.commit()
            finally:
                session.close()
        await asyncio.to_thread(rebuild_publications)
        await league_records.announce(context, state, final=True)
        return None
    if kind == "extras":
        # Best-effort ancillary presentation; separate from primary artifacts.
        from services import live_match_centre as centre, league_records
        from services.post_match import announce
        from services.tournament_channels import publish_match
        from services.match_coaching import send_post_match_coaching
        async def optional(coro):
            try:
                await coro
            except Exception:
                logger.warning("Ancillary match delivery failed %s", mid, exc_info=True)
        from services.s7 import award, season
        try:
            best = cp._cipl_potm_select(state, None if result["tie"] else result.get("winner"))
        except Exception:
            best = None
            logger.warning("Player of the match unavailable %s", mid, exc_info=True)
        # A Season 7 match shows its award and scorecards right under the summary.
        awarded = await award.after_match(context.bot, chat_id, state, result, best)
        await optional(announce(context.bot, chat_id, mid))
        await optional(season.announce(context.bot, chat_id, mid))
        await optional(send_post_match_coaching(context.bot, chat_id, state))
        await optional(cp._delete_prev_over(context, state))
        if centre.eligible(state):
            label = "Match tied" if result["tie"] else f"{result['winner']} won by {result['margin']} {result['margin_type']}"
            await optional(centre.finish(context, state, label))
            centre.refresh_rivals(context, state["tournament_id"], mid)
        if state.get("pinned_msg_id"):
            await optional(context.bot.unpin_chat_message(chat_id, state["pinned_msg_id"]))
        if not result["tie"]:
            try:
                key, fields = cp.milestones.match_won_event(state,
                    result_line=f"{result['winner']} beat {result['loser']}",
                    winner_name=result["winner"], margin=f"{result['margin']} {result['margin_type']}")
                fields["opponent"] = result["loser"]
                cp._fire_milestones_async(context, chat_id, [(key, fields)])
            except Exception:
                logger.debug("Win celebration failed", exc_info=True)
        # POTM and channel graphics remain best effort; core files have
        # independent durable retries above.
        try:
            if best and not awarded:
                await optional(sd.send_potm_card(context.bot, chat_id,
                    player_id=best.get("player_id"), name=best.get("name"), team=best.get("team")))
        except Exception:
            logger.debug("POTM artwork failed", exc_info=True)
        # The channel publisher checks its configuration before rendering.
        await optional(publish_match(context, state, result, photo=None))
        return None
    raise RuntimeError("Unknown delivery kind")


def _due_kinds():
    from models import TournamentMatchDelivery as Job
    session = get_session()
    try:
        return {kind for (kind,) in session.query(Job.kind).filter(
            Job.status.in_(("pending", "sending")), Job.due_at <= datetime.utcnow()).distinct()}
    finally:
        session.close()


async def delivery_job(context):
    # Separate slots prevent slow files, archival or historical record
    # reconciliation from starving the next match's result announcement.
    slots = context.bot_data.setdefault("tournament_delivery_slots", {})
    lanes = {
        "result": ("result",),
        "summary": ("summary",),
        "files": ("txt", "html"),
        "archive": ("archive_txt", "archive_html", "archive_records"),
        "extra": ("highlights", "extras"),
        "records": ("records",),
    }
    async def once(kinds):
        try:
            job = await asyncio.to_thread(_claim, kinds)
            if not job:
                return
            try:
                msg = await asyncio.wait_for(_deliver(context, job), timeout=180)
            except Exception as exc:
                logger.exception("Match delivery failed mid=%s kind=%s", job[0], job[1])
                await asyncio.to_thread(_finish, job, error=f"{type(exc).__name__}: {exc}")
            else:
                await asyncio.to_thread(_finish, job, message_id=getattr(msg, "message_id", None),
                    archive_file_id=msg if isinstance(msg, str) and job[1].startswith("archive_") else None)
        except Exception:
            logger.exception("Tournament delivery lane failed")
    available = [(slot, kinds) for slot, kinds in lanes.items()
                 if slots.get(slot) is None or slots[slot].done()]
    if not available:
        return
    try:
        due = await asyncio.to_thread(_due_kinds)
    except Exception:
        logger.exception("Tournament delivery polling failed")
        return
    for slot, kinds in available:
        if due.intersection(kinds):
            slots[slot] = context.application.create_task(once(kinds))


def _health():
    from models import TournamentMatchDelivery as Job, Match, MatchState, SavedMatch
    from sqlalchemy import func
    session = get_session()
    start = time.monotonic()
    try:
        from sqlalchemy import text
        session.execute(text("SELECT 1"))
        latency = (time.monotonic()-start)*1000
        counts = dict(session.query(Job.status, func.count()).group_by(Job.status).all())
        pending = (session.query(Match.id).join(SavedMatch, SavedMatch.match_id==Match.id)
                   .filter(SavedMatch.reason=="final_checkpoint",
                           Match.status.in_(("active","playing","in_progress"))).count())
        errors = session.query(Job).filter(Job.last_error.isnot(None)).order_by(Job.due_at.desc()).limit(5).all()
        return latency, counts, pending, [(r.match_id,r.kind,r.last_error) for r in errors]
    finally:
        session.close()


def _recovery_health():
    import json
    from models import Match, MatchState
    session = get_session()
    try:
        rows = (session.query(MatchState.match_id, MatchState.state_json, Match.status)
                .outerjoin(Match, Match.id == MatchState.match_id).all())
        quarantine, obsolete = [], 0
        for mid, raw, status in rows:
            if status not in ("active", "playing", "in_progress"):
                obsolete += 1
            try:
                state = json.loads(raw or "{}")
                if isinstance(state, dict) and state.get("recovery_quarantine"):
                    quarantine.append(mid)
            except (TypeError, ValueError):
                continue
        return sorted(quarantine), obsolete
    finally:
        session.close()


async def bothealth_handler(update, context):
    from services.admin_ids import is_bot_admin
    if not update.effective_user or not is_bot_admin(update.effective_user.id):
        return
    try:
        latency, counts, pending, errors = await asyncio.to_thread(_health)
        lines = [f"CMU Bot Health", f"DB round trip: {latency:.0f} ms",
                 f"Pending finalizations: {pending}",
                 "Delivery queue: " + (", ".join(f"{k}={v}" for k,v in sorted(counts.items())) or "empty")]
        quarantine, obsolete = await asyncio.to_thread(_recovery_health)
        lines.append(f"Quarantined matches: {len(quarantine)}")
        lines.extend(f"#{mid}: chat unreachable; checkpoint retained" for mid in quarantine[:20])
        lines.append(f"Obsolete live-state rows (not automatically resumed): {obsolete}")
        lines += [f"#{m} {k}: {str(err)[:160]}" for m,k,err in errors]
        await update.effective_message.reply_text("\n".join(lines))
    except Exception:
        logger.exception("Bot health query failed")
        await update.effective_message.reply_text("Health query failed. Check database/server logs.")


def _retry(mid, rebuild=False):
    from models import TournamentMatchDelivery as Job, Match
    from services import tg_storage_service as storage
    session = get_session()
    try:
        if rebuild:
            # Explicitly reconstruct only primary artifacts from a verified,
            # already committed ordinary match. Never redo accounting.
            state, result, card = _load(mid)
            if card.get("super_over") or result.get("tie"):
                raise ValueError("Use the existing Super Over recovery tools.")
            match = session.get(Match, mid, with_for_update=True)
            if not match or match.status != "completed" or not match.chat_id:
                raise ValueError("Committed match or original chat unavailable.")
            count = 0
            for kind in ("summary", "txt", "html", "archive_txt", "archive_html", "archive_records"):
                if kind.startswith("archive_") and not storage.is_configured():
                    continue
                job = session.get(Job, (mid, kind), with_for_update=True)
                if job is None:
                    session.add(Job(match_id=mid, kind=kind, chat_id=match.chat_id,
                                    status="pending", attempts=0, due_at=datetime.utcnow(),
                                    metadata_json="{}"))
                    count += 1
                elif job.status == "failed":
                    job.status, job.attempts, job.due_at = "pending", 0, datetime.utcnow()
                    job.claim_token = None
                    count += 1
            session.commit()
            return count
        rows = session.query(Job).filter_by(match_id=mid,status="failed").with_for_update().all()
        for row in rows:
            row.status, row.attempts, row.due_at = "pending", 0, datetime.utcnow()
            row.claim_token = None
        session.commit()
        return len(rows)
    finally:
        session.close()


async def retrydelivery_handler(update, context):
    from services.admin_ids import is_bot_admin
    if not update.effective_user or not is_bot_admin(update.effective_user.id):
        return
    args = getattr(context,"args",[]) or []
    if (len(args) not in (1, 2) or not args[0].lstrip("#").isdigit()
            or (len(args) == 2 and args[1] != "REBUILD")):
        await update.effective_message.reply_text("Usage: /retrydelivery #MatchID [REBUILD]")
        return
    try:
        count = await asyncio.to_thread(_retry, int(args[0].lstrip("#")), len(args) == 2)
    except Exception:
        logger.exception("Artifact recovery refused")
        await update.effective_message.reply_text("No verified final scorecard available, or unsupported match. Use /recovermatch.")
        return
    await update.effective_message.reply_text(
        f"{count} artifact(s) queued. Official results and rewards unchanged."
        + (" Older deliveries may be duplicated if they were not previously tracked." if len(args) == 2 else ""))
