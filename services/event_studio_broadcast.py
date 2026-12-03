"""Capture canonical CIPL presentation and deliver it from an Events outbox."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from io import BytesIO
import logging
from types import SimpleNamespace
from weakref import WeakKeyDictionary

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import aliased
from telegram.error import BadRequest, Forbidden, RetryAfter

from database import get_session
from models_events import (StudioCompetition, StudioEnrollment, StudioEvent, StudioFixture, StudioGame,
                           StudioMatchBroadcast, StudioMatchPicker)
from services import cipl_match, event_rich as E, milestones, rich_message as R, score_projection
from services.match_state_store import A_PICK_BAT_APPROACH

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=2)
MEDIA_COOLDOWNS = {}
OVER_CARD_SECONDS = 2
#: Ceiling on a card's own ``delay``. The value is written by this process, but
#: a row outlives the code that wrote it, so a replay cannot stall the outbox.
FINAL_BALL_MAX_DELAY = 5.0
_picker_locks = WeakKeyDictionary()


@dataclass(frozen=True)
class MatchPicker:
    kind: str
    match_id: int
    version: int
    over_key: str | None
    finished: bool
    bot_bowler: tuple[str, list] | None = None

    @classmethod
    def from_state(cls, kind, match_id, version, state, finished):
        from handlers import cipl_play as cipl

        announce_bowler = (not finished and state.get("play_mode") == "chat" and not state.get("event_paused")
                           and state.get("event_next_action") == A_PICK_BAT_APPROACH and state.get("current_bowler")
                           and cipl._bot_bowls(state))
        lead = cipl.bot_bowler_card(state) if announce_bowler else None
        return cls(kind, match_id, version, (state.get("event_last_over") or {}).get("key"), finished, lead)


def _capture(state, source, **payload):
    # ``legacy`` keeps a card on plain HTML instead of promoting it to native
    # rich blocks. The over recap is built that way on purpose: cipl_play's
    # _post_tracked sends it inside R.legacy_delivery() so end-of-over reports
    # "keep their original HTML layout even when the bot-wide transport would
    # otherwise promote send_message to rich text". Auto-converting it was what
    # made the same words look different in the two competitions.
    if payload.get("text") and "blocks" not in payload and not payload.get("legacy"):
        payload["blocks"] = E.from_html(payload["text"])
    if state.get("match_id") and (payload.get("text") or "summary" in payload):
        payload["watch_match"] = state.get("event_match_key") or f"event-{state['match_id']}"
    if state.get("event_super_over_round") and not source.startswith("over:"):
        source += f':so-{state["event_super_over_round"]}'
    state.setdefault("_event_broadcasts", []).append((source, payload))


def introduction(state, tournament_name):
    from handlers.cipl_play import match_start_card
    from services.match_rich import playing_xi_blocks

    sides = [(state["bat_team_id"], state["bat_team_name"], state["bat_xi"]),
             (state["bowl_team_id"], state["bowl_team_name"], state["bowl_xi"])]
    winner = next(label for key, label, _ in sides if key == state["toss_winner"])
    blocks, text = match_start_card({**state, "tournament_name": tournament_name})
    teams = [E.label("🪙 Toss", f'{winner} chose to {state["toss_decision"]}.')]
    for key, name, xi in sides:
        captain = state.get("event_captains", {}).get(key)
        teams.extend(playing_xi_blocks(name, xi, name_of=lambda player: player["name"] +
                                      (" (C)" if player["roster_id"] == captain else ""),
                                      detail_of=lambda player: player.get("category", "")) or [])
    _capture(state, "intro", text=f"{text}\n\n{E.compatibility_html(teams)}",
             blocks=[*(blocks or E.from_html(text)), R.details("Toss and Playing XIs", teams)])


def over(state, summary, before):
    from handlers import cipl_play as cipl
    from services.crickidex_arena import _ball_rows

    innings, number = state["innings"], summary["over_no"]
    key = f"{innings}-{number}"
    prefix = ""
    if state.get("event_super_over_round"):
        key = f'so{state["event_super_over_round"]}-{key}'
        prefix = "<b>Super Over</b>\n"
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
    _capture(state, f"over:{key}", text=prefix + cipl.completed_over_card(state, summary),
             legacy=True)
    common = milestones.match_context(state)
    for index, ball in enumerate(balls):
        event = "wicket" if ball["isWicket"] else ball.get("eventKey")
        if event in ("four", "six", "wicket"):
            fields = {**common, "player": commentary_rows[index].get("name", ""),
                      "bowler": summary["bowler"]["name"], "runs": ball["runs"],
                      "commentary": ball["text"], "score": state["event_last_over"]["score"],
                      "overs": ball.get("over")}
            _capture(state, f"media:{key}:{index}", media=event, fields=fields)
    from services.event_media_service import default_milestone_message
    milestone_events = milestones.detect(state, before, summary)
    for index, (event, fields) in enumerate(milestone_events):
        # Carry the built-in text under a side key (not ``text``, which would move
        # the payload into the cards_only bucket): send_due falls back to it when
        # fire_event_media returns falsy, so a milestone never silently vanishes.
        # A successful or deliberately suppressed send keeps fire_event_media
        # truthy, so the fallback never double-posts.
        _capture(state, f"milestone:{key}:{index}", media=event, fields=fields,
                 fallback_text=default_milestone_message(event, fields) or None)
    _capture_drama(state, summary, key, milestone_events, common)


def _capture_drama(state, summary, key, milestone_events, common):
    """The cards cipl_play._announce_drama_async posts after the over recap.

    Without this a dropped catch never happens as far as the players can see,
    and a fifty earned after a life loses its "made them pay" line. Sledging
    needs nothing: cipl_match disables it for an official event, so
    ``summary["sledges"]`` is always empty here.
    """
    from handlers import cipl_play as cipl

    score, overs = cipl_match.format_score(state), cipl_match.format_overs(state)
    for index, drop in enumerate(summary.get("drops") or ()):
        fields = {**common, "player": drop.get("batter", ""),
                  "dropped_on": drop.get("batter_runs", 0),
                  "fielder": drop.get("fielder", ""),
                  "bowler": drop.get("bowler", ""),
                  "runs": drop.get("batter_runs", 0),
                  "team": drop.get("team", ""),
                  "opponent": drop.get("fielding_team", ""),
                  "score": drop.get("score") or score,
                  "overs": drop.get("over") or overs}
        # Both halves, as _announce_drama_async does it: the configured clip
        # when an admin set one, else the built-in card.
        _capture(state, f"drop:{key}:{index}", media="dropped_catch", fields=fields,
                 text=cipl._drop_card(state, drop), legacy=True)
    paid = cipl._paid_for_drop_lines(state, milestone_events)
    if paid:
        _capture(state, f"paid:{key}", text="\n".join(paid), legacy=True)


def final_ball(state, summary):
    """One delivery of the final over of a live chase.

    cipl_play reveals these one at a time with FINAL_OVER_BALL_DELAY between
    them. The outbox carries that spacing as the card's own ``delay`` so the
    drama survives being delivered from a queue rather than inline.
    """
    from handlers import cipl_play as cipl

    text = cipl._final_ball_text(state, summary)
    if not text:
        return
    balls = state.get("event_final_balls", 0) + 1
    state["event_final_balls"] = balls
    key = f'{state["innings"]}-{summary.get("over_no") or state.get("current_over")}'
    _capture(state, f"ball:{key}:{balls}", text=text, legacy=True,
             delay=cipl.FINAL_OVER_BALL_DELAY)


def innings_break(state, scorecard):
    from handlers.cipl_play import innings_break_card

    blocks, text = innings_break_card(state, scorecard)
    _capture(state, "innings:1", text=text, blocks=blocks)


def super_over_intro(state):
    number = state["event_super_over_round"]
    title = "Match tied · Super Over" if number == 1 else f"Super Over tied · Round {number}"
    from html import escape

    _capture(state, "super-over", text=f'<b>{title}</b>\n{escape(state["bat_team_name"])} bats first. '
                                      'Six legal balls or two wickets per innings.')


def result(state):
    from handlers.cipl_play import _completion_text, _summary_caption, cipl_summary_payload, match_result_line
    from services.event_studio_cricket import presentation_result

    final = presentation_result(state)
    line = match_result_line(final)
    _capture(state, "result", text=_completion_text(state, final, line))
    try:
        summary = cipl_summary_payload(dict(state), final)
        _capture(state, "summary", summary=summary, caption=_summary_caption(state, line))
    except Exception:
        logger.exception("Could not build Live Event scorecard graphic for match %s", state.get("match_id"))


def _render_summary(payload):
    from services.scorecard_delivery import CARD_SUMMARY, render_card
    from services.tg_storage_service import local_assets_only

    with local_assets_only():
        return render_card(CARD_SUMMARY, payload)


def enqueue(db, match_kind, match_id, state, destinations, now):
    pending = state.pop("_event_broadcasts", ())
    for source, payload in pending:
        for chat in set(filter(None, destinations)):
            db.add(StudioMatchBroadcast(match_kind=match_kind, match_id=match_id, source=source,
                                       chat_id=chat, payload=payload, due_at=now))


def _reserve(match_kind=None, match_id=None, *, cards_only=False, media_only=False,
             chat_id=None, before_break=False):
    from services.event_studio import lock

    now = datetime.utcnow()
    item = StudioMatchBroadcast
    earlier = aliased(item)
    previous = exists().where(earlier.match_kind == item.match_kind, earlier.match_id == item.match_id,
                              earlier.chat_id == item.chat_id, earlier.id < item.id,
                              earlier.delivered_at.is_(None), earlier.failure.is_(None))
    if cards_only:
        previous = previous.where(or_(earlier.payload["text"].as_string().is_not(None), earlier.source == "summary"))
    if media_only:
        previous = previous.where(earlier.payload["text"].as_string().is_(None),
                                  earlier.source != "summary")
    query = (select(item.id).where(item.delivered_at.is_(None), item.failure.is_(None), item.due_at <= now,
                                   or_(item.leased_until.is_(None), item.leased_until <= now),
                                   ~previous)
             .order_by(item.id).limit(1))
    if cards_only:
        query = query.where(or_(item.payload["text"].as_string().is_not(None), item.source == "summary"))
    if media_only:
        query = query.where(item.payload["text"].as_string().is_(None),
                            item.source != "summary")
    if before_break:
        # Ball cards belong to the over they precede, so they ride with it
        # rather than waiting for the pass that runs after the recap is retired.
        query = query.where(or_(item.source == "intro", item.source.startswith("over:"),
                                item.source.startswith("ball:")))
    if match_kind:
        query = query.where(item.match_kind == match_kind, item.match_id == match_id)
    if chat_id is not None:
        query = query.where(item.chat_id == chat_id)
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


async def send_due(bot, match_kind=None, match_id=None, *, limit=24, cards_only=False,
                   media_only=False, chat_id=None, before_break=False):
    from services.event_media_service import fire_event_media
    from services.match_broadcast import play_match_keyboard

    for _ in range(limit):
        item = await asyncio.to_thread(_reserve, match_kind, match_id, cards_only=cards_only,
                                       media_only=media_only, chat_id=chat_id,
                                       before_break=before_break)
        if not item:
            return
        key, chat, payload, attempt = item
        try:
            delay = payload.get("delay")
            if delay:
                # The final over's suspense: spacing carried by the card.
                await asyncio.sleep(min(float(delay), FINAL_BALL_MAX_DELAY))
            route = payload.get("watch_match")
            markup = play_match_keyboard(route, chat_id=chat, is_private=chat > 0, label="📺 Watch Match") if route else None
            if "media" in payload:
                sent = await fire_event_media(
                    SimpleNamespace(bot=bot, bot_data=MEDIA_COOLDOWNS), chat, payload["media"],
                    fields=payload["fields"], cooldown=payload["media"] in ("four", "six", "wicket"))
                message_id = None
                fallback = payload.get("text") or payload.get("fallback_text")
                if not sent and fallback:
                    # A card that carries both takes the built-in text when no
                    # admin clip is configured, exactly as
                    # cipl_play._announce_drama_async falls back for a drop.
                    # Milestones keep their text in ``fallback_text`` so they stay
                    # in the media pass; borrow it here only when nothing was sent.
                    card = payload if payload.get("text") else {**payload, "text": fallback}
                    message = await _send_card(bot, chat, card, markup)
                    message_id = message.message_id
            elif "summary" in payload:
                png = await asyncio.to_thread(_render_summary, payload["summary"])
                if not png:
                    await asyncio.to_thread(_record, key, attempt, failure="summary_render_failed")
                    continue
                photo = BytesIO(png)
                photo.name = "match-summary.png"
                message = await bot.send_photo(chat, photo, caption=payload["caption"], parse_mode="HTML",
                                               reply_markup=markup)
                message_id = message.message_id
            else:
                message = await _send_card(bot, chat, payload, markup)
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


async def _send_card(bot, chat, payload, markup):
    """Send one captured card on the transport it was captured for."""
    if payload.get("legacy"):
        # Pinned HTML: the recap and the drama cards keep the layout
        # cipl_play._post_tracked gives them, rather than a block conversion.
        with R.legacy_delivery():
            return await bot.send_message(chat, payload["text"], parse_mode="HTML",
                                          reply_markup=markup,
                                          disable_web_page_preview=True)
    return await R.send_rich_message(bot, chat, payload.get("blocks") or E.from_html(payload["text"]),
                                      payload["text"], strict_transport=True, reply_markup=markup)


def _picker_receipts(picker, chat_id):
    with get_session() as db:
        current = db.get(StudioMatchPicker, (picker.kind, picker.match_id, chat_id))
        sources = ["result"] if picker.finished else []
        if picker.over_key and (current is None or current.over_key != picker.over_key or picker.finished):
            sources.append(f"over:{picker.over_key}")
        receipts = db.scalars(select(StudioMatchBroadcast).filter_by(
            match_kind=picker.kind, match_id=picker.match_id, chat_id=chat_id
        ).where(StudioMatchBroadcast.source.in_(sources))).all() if sources else []
        return (current.version, current.message_id, current.over_key) if current else (-1, None, None), {
            row.source: (row.message_id, row.delivered_at) for row in receipts if row.delivered_at and row.message_id
        }


def _save_picker(picker, chat_id, message_id):
    from services.event_studio import lock

    with get_session() as db:
        if picker.kind == "campaign":
            event_id = db.scalar(select(StudioEnrollment.event_id).join(StudioGame).where(StudioGame.id == picker.match_id))
        else:
            event_id = db.scalar(select(StudioCompetition.event_id).join(StudioFixture).where(StudioFixture.id == picker.match_id))
        event = lock(db, StudioEvent, event_id) if event_id is not None else None
        if not event or event.status == "deleted":
            return
        key = (picker.kind, picker.match_id, chat_id)
        current = db.get(StudioMatchPicker, key, with_for_update=True)
        if current is None:
            db.add(StudioMatchPicker(match_kind=picker.kind, match_id=picker.match_id, chat_id=chat_id,
                                    version=picker.version, message_id=message_id, over_key=picker.over_key))
        elif current.version <= picker.version:
            current.version, current.message_id, current.over_key = picker.version, message_id, picker.over_key
        db.commit()


async def _delete_card(bot, chat_id, message_id):
    try:
        await bot.delete_message(chat_id, message_id)
    except BadRequest as exc:
        if "not found" not in str(exc).lower():
            logger.warning("Could not remove Live Event card %s: %s", message_id, exc)
    except Exception:
        logger.warning("Could not remove Live Event card %s", message_id, exc_info=True)


async def present_picker(bot, chat_id, picker, text, buttons, blocks, *, source_id=None, replace_source=False):
    """Edit within an over and rotate the Telegram messages when that over is played."""
    from telegram import InlineKeyboardMarkup

    key = (picker.kind, picker.match_id, chat_id)
    loop = asyncio.get_running_loop()
    locks = _picker_locks.get(loop)
    if locks is None:
        locks = _picker_locks[loop] = tuple(asyncio.Lock() for _ in range(64))
    async with locks[hash(key) % len(locks)]:
        scope = {"cards_only": True, "chat_id": chat_id}
        await send_due(bot, picker.kind, picker.match_id, before_break=True, **scope)
        # Boundary, wicket and milestone media, in the same turn as the over they
        # belong to. Leaving them to the background worker meant they arrived
        # 20+ seconds late, behind a global queue and replayed as a burst that
        # fire_event_media's anti-spam window then swallowed. CIPL fires them
        # inline right after the recap (cipl_play._fire_milestones_async), so
        # this is where they go. `limit` is generous because one over can hold
        # six boundaries plus several milestones; the worker's own sweep stays
        # as the retry path for anything this could not deliver.
        await send_due(bot, picker.kind, picker.match_id, media_only=True,
                       chat_id=chat_id, limit=64)
        (version, tracked, last_over), receipts = await asyncio.to_thread(_picker_receipts, picker, chat_id)
        if version > picker.version or picker.finished and version == picker.version and tracked is None:
            return
        current = tracked or source_id
        if replace_source and not tracked and source_id:
            await _delete_card(bot, chat_id, source_id)
            current = None
        if picker.kind == "competition" and (picker.finished or picker.over_key != last_over):
            # Official tournament recaps stay in chat. Only the interactive
            # prompt is rotated when the next over is ready.
            if current:
                await _delete_card(bot, chat_id, current)
            current = None
        elif picker.finished or picker.over_key != last_over:
            over = receipts.get(f"over:{picker.over_key}")
            if over:
                _, delivered_at = over
                delay = OVER_CARD_SECONDS - max(0, (datetime.utcnow() - delivered_at).total_seconds())
                if delay > 0:
                    await asyncio.sleep(delay)
            for message_id in dict.fromkeys(filter(None, (current, over[0] if over else None))):
                await _delete_card(bot, chat_id, message_id)
            current = None
        await send_due(bot, picker.kind, picker.match_id, **scope)

        if picker.finished:
            _, receipts = await asyncio.to_thread(_picker_receipts, picker, chat_id)
            if "result" in receipts:
                await asyncio.to_thread(_save_picker, picker, chat_id, None)
                return

        markup = InlineKeyboardMarkup(buttons) if buttons else None
        if current is None and buttons and picker.bot_bowler:
            from handlers.cipl_play import BOT_THINK_DELAY

            lead_text, lead_blocks = picker.bot_bowler
            lead = await R.send_rich_message(bot, chat_id, lead_blocks, lead_text)
            current = lead.message_id
            await asyncio.to_thread(_save_picker, picker, chat_id, current)
            await asyncio.sleep(BOT_THINK_DELAY)
        if current:
            if not await R.edit_rich_message(bot, chat_id, current, blocks, reply_markup=markup, fallback_text=text):
                try:
                    with R.legacy_delivery():
                        await bot.edit_message_text(text, chat_id=chat_id, message_id=current,
                                                    parse_mode="HTML", reply_markup=markup)
                except BadRequest as exc:
                    if "not modified" not in str(exc).lower():
                        await _delete_card(bot, chat_id, current)
                        current = None
        if current is None:
            sent = await R.send_rich_message(bot, chat_id, blocks, text, reply_markup=markup)
            current = sent.message_id
        await asyncio.to_thread(_save_picker, picker, chat_id, current)
