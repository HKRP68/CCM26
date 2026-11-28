"""Capture canonical CIPL presentation and deliver it from an Events outbox."""

import asyncio
from datetime import datetime, timedelta
from html import escape
import logging
from types import SimpleNamespace

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import aliased
from telegram.error import BadRequest, Forbidden, RetryAfter

from database import get_session
from models_events import StudioMatchBroadcast
from services import cipl_match, event_rich as E, milestones, rich_message as R, score_projection

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=2)
MEDIA_COOLDOWNS = {}


def _capture(state, source, **payload):
    if payload.get("text") and "blocks" not in payload:
        payload["blocks"] = E.from_html(payload["text"])
    state.setdefault("_event_broadcasts", []).append((source, payload))


def introduction(state):
    sides = [(state["bat_team_id"], state["bat_team_name"], state["bat_xi"]),
             (state["bowl_team_id"], state["bowl_team_name"], state["bowl_xi"])]
    winner = next(label for key, label, _ in sides if key == state["toss_winner"])
    lines = [f'<b>{escape(sides[0][1])} v {escape(sides[1][1])}</b>',
             f'{escape(cipl_match.format_label(state))} · {escape(state["pitch_type"])} pitch',
             f'🪙 <b>Toss</b> · {escape(winner)} chose to {escape(state["toss_decision"])}.']
    for _, name, xi in sides:
        lines += ["", f'<b>{escape(name)} Playing XI</b>']
        lines += [f'{index}. {escape(player["name"])}' for index, player in enumerate(xi, 1)]
    _capture(state, "intro", text="\n".join(lines))


def over(state, summary, before):
    from handlers import cipl_play as cipl
    from services.crickidex_arena import _ball_rows

    innings, number = state["innings"], summary["over_no"]
    key = f"{innings}-{number}"
    commentary_rows = [row for row in state.get("last_over_commentary", ()) if "runs" in row]
    balls = _ball_rows(commentary_rows)
    projection = score_projection.project_first_innings(state)
    state["event_last_over"] = {
        "key": key, "innings": innings, "overNo": number, "timeline": list(summary["over_timeline"]),
        "balls": balls, "runs": summary["over_runs"], "wickets": summary["over_wickets"],
        "bowler": summary["bowler"]["name"], "bowlerFigures": summary["bowler_figures"],
        "batting": state["bat_team_name"], "score": cipl_match.format_score(state),
        "batters": [cipl_match._bat_card_for(state, state["batting_order"][state[key]])
                    for key in ("striker_idx", "non_striker_idx")],
        "overs": cipl_match.format_overs(state), "currentRunRate": cipl_match.current_run_rate(state),
        "projected": projection.get("expected") if projection and not projection.get("complete") else None,
        "projectionApproximate": bool(projection and projection.get("approximate")),
        "chase": cipl_match.chase(state), "comparison": score_projection.compare_innings(state),
    }
    text = cipl._render_over_summary(state, summary)
    lines = [text, cipl._rate_line_html(state)]
    comparison = cipl._comparison_collapsible_html(state)
    if comparison:
        lines.append(comparison)
    commentary = cipl._commentary_block(state)
    if commentary:
        # A legal over can contain many extras. Leave room for the actual card.
        if len(commentary) > 1800:
            commentary = commentary[:1700].rsplit("\n", 1)[0] + '…"\n</blockquote>'
        lines.append(commentary)
    _capture(state, f"over:{key}", text="\n".join(lines))
    common = milestones.match_context(state)
    for index, ball in enumerate(balls):
        event = "wicket" if ball["isWicket"] else ball.get("eventKey")
        if event in ("four", "six", "wicket"):
            fields = {**common, "player": commentary_rows[index].get("name", ""),
                      "bowler": summary["bowler"]["name"], "runs": ball["runs"],
                      "commentary": ball["text"], "score": state["event_last_over"]["score"],
                      "overs": ball.get("over")}
            _capture(state, f"media:{key}:{index}", media=event, fields=fields)
    for index, (event, fields) in enumerate(milestones.detect(state, before, summary)):
        _capture(state, f"milestone:{key}:{index}", media=event, fields=fields)


def innings_break(state, scorecard):
    from handlers.cipl_play import innings_break_card

    blocks, text = innings_break_card(state, scorecard)
    _capture(state, "innings:1", text=text, blocks=blocks)


def result(state):
    from handlers.cipl_play import _completion_text, match_result_line

    final = cipl_match.compute_result(state)
    text = _completion_text(state, final, match_result_line(final))
    _capture(state, "result", text=text)


def enqueue(db, match_kind, match_id, state, destinations, now):
    pending = state.pop("_event_broadcasts", ())
    for source, payload in pending:
        for chat in set(filter(None, destinations)):
            db.add(StudioMatchBroadcast(match_kind=match_kind, match_id=match_id, source=source,
                                       chat_id=chat, payload=payload, due_at=now))


def _reserve(match_kind=None, match_id=None, *, cards_only=False):
    from services.event_studio import lock

    now = datetime.utcnow()
    item = StudioMatchBroadcast
    earlier = aliased(item)
    previous = exists().where(earlier.match_kind == item.match_kind, earlier.match_id == item.match_id,
                              earlier.chat_id == item.chat_id, earlier.id < item.id,
                              earlier.delivered_at.is_(None), earlier.failure.is_(None))
    if cards_only:
        previous = previous.where(earlier.payload["text"].as_string().is_not(None))
    query = (select(item.id).where(item.delivered_at.is_(None), item.failure.is_(None), item.due_at <= now,
                                   or_(item.leased_until.is_(None), item.leased_until <= now),
                                   ~previous)
             .order_by(item.id).limit(1))
    if cards_only:
        query = query.where(item.payload["text"].as_string().is_not(None))
    if match_kind:
        query = query.where(item.match_kind == match_kind, item.match_id == match_id)
    with get_session() as db:
        key = db.scalar(query)
        row = lock(db, item, key, skip_locked=True) if key else None
        if not row or row.delivered_at or row.failure or row.due_at > now or row.leased_until and row.leased_until > now:
            return None
        row.leased_until = now + LEASE
        row.attempts += 1
        output = row.id, row.chat_id, row.payload, row.attempts
        db.commit()
        return output


def _record(key, attempt, message_id=None, *, retry=None, failure=None):
    now = datetime.utcnow()
    with get_session() as db:
        row = db.get(StudioMatchBroadcast, key)
        if row and row.attempts == attempt:
            row.leased_until = None
            if retry is not None and attempt < 8:
                row.due_at = now + retry
            elif failure or retry is not None:
                row.failure = failure or "retry_limit"
            else:
                row.message_id, row.delivered_at = message_id, now
            db.commit()


async def send_due(bot, match_kind=None, match_id=None, *, limit=24, cards_only=False):
    from services.event_media_service import fire_event_media

    for _ in range(limit):
        item = await asyncio.to_thread(_reserve, match_kind, match_id, cards_only=cards_only)
        if not item:
            return
        key, chat, payload, attempt = item
        try:
            if "media" in payload:
                await fire_event_media(SimpleNamespace(bot=bot, bot_data=MEDIA_COOLDOWNS), chat, payload["media"],
                                       fields=payload["fields"], cooldown=payload["media"] in ("four", "six", "wicket"))
                message_id = None
            else:
                message = await R.send_rich_message(bot, chat, payload.get("blocks") or E.from_html(payload["text"]),
                                                    payload["text"], strict_transport=True)
                message_id = message.message_id
        except RetryAfter as exc:
            delay = exc.retry_after if isinstance(exc.retry_after, timedelta) else timedelta(seconds=exc.retry_after)
            await asyncio.to_thread(_record, key, attempt, retry=delay)
        except (BadRequest, Forbidden) as exc:
            logger.warning("Live Event card %s could not be sent: %s", key, exc)
            await asyncio.to_thread(_record, key, attempt, failure=type(exc).__name__)
        except Exception:
            logger.exception("Live Event card %s has an unconfirmed Telegram delivery", key)
            await asyncio.to_thread(_record, key, attempt, failure="unconfirmed_delivery")
        else:
            await asyncio.to_thread(_record, key, attempt, message_id)
