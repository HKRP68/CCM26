"""The launch post of an event in the Official GC.

The website only queues a post: the bot worker sends it, so a slow Telegram never holds
up a publication. A delivery that can not be confirmed is never repeated by itself,
because the group could see the same post twice; an operator decides.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from html import escape
import logging
from zoneinfo import ZoneInfo

from sqlalchemy import select
from telegram import InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden, RetryAfter

from database import get_session
from models_events import StudioAnnouncement, StudioAudit, StudioEvent
from services import event_studio as studio, event_studio_entry as entry, event_studio_seats as seats
from services.event_rich import assets
from services.event_studio_schedule import utc_instant
from services.gc_gate import official_group_id
from services.miniapp_buttons import miniapp_button

logger = logging.getLogger(__name__)

WHEN = {"no": "Do not post", "open": "Post when the event opens", "now": "Post right after publishing"}
MAX_ATTEMPTS = 5
LEASE = timedelta(minutes=3)
POSTABLE = ("scheduled", "live", "paused")
FAILURES = {
    "no_group": "No Official GC is set. Add its chat ID on the Branding page.",
    "forbidden": "The bot can not post in the Official GC. Check that it is a member and may send messages.",
    "rejected": "Telegram refused the post. Check the banner and the group settings.",
    "retry_limit": "Telegram kept asking the bot to wait.",
    "unconfirmed": "Telegram did not confirm the post. Look in the group first: it may be there already.",
}


def _stamp(value, zone):
    return value.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone)).strftime("%d %b %Y, %H:%M %Z")


def _dates(event, config):
    """Opening and closing in naive UTC; a draft that has none yet gives None."""
    if event.published_number:
        return event.opens_at, event.closes_at
    found = []
    for key in ("opens_at", "closes_at"):
        try:
            found.append(utc_instant(config[key], config["timezone"]))
        except ValueError:
            found.append(None)
    return tuple(found)


def _prize(row, config):
    """What one reward row pays at most, in words."""
    from services.event_studio_rules import ASSETS
    tiers = [row.get("free") or {}, row.get("diamond") or {}]
    best = {asset: max(tier.get(asset, 0) for tier in tiers) for asset in ASSETS}
    extras = []
    if row.get("free_items") or row.get("diamond_items"):
        extras = ["packs or cards"]
    return assets(best, extras) if any(best.values()) or extras else None


def _rewards(config):
    from services.event_studio_awards import configured
    lines = []
    champion = configured(config).get("champion")
    if champion and (prize := _prize(champion, config)):
        lines.append(f"Champion: up to {prize}")
    milestones = [row for row in config["milestones"] if _prize(row, config)]
    if milestones:
        top = max(milestones, key=lambda row: row["stars"])
        lines.append(f'{top["stars"]} stars: up to {_prize(top, config)}')
    if not lines:
        bundles = [_prize({"free": bundle}, config) for bundle in (config.get("rewards") or {}).values()
                   if isinstance(bundle, dict) and all(type(value) is int for value in bundle.values())]
        lines.extend(list(dict.fromkeys(filter(None, bundles)))[:2])
    return lines


def compose(event, config):
    """The post as players will see it: text in Telegram HTML, banner and button."""
    zone = config["timezone"]
    opens, closes = _dates(event, config)
    limit = seats.limit(config)
    lines = [f"🏆 <b>{escape(event.name)}</b>"]
    about = " ".join((config.get("description") or "").split())
    if about:
        lines += ["", escape(about if len(about) <= 300 else about[:299].rstrip() + "…")]
    lines.append("")
    if opens and closes:
        lines += [f"<b>Starts</b> · {_stamp(opens, zone)}", f"<b>Ends</b> · {_stamp(closes, zone)}"]
    size = f'{len(config["teams"])} teams · ' if config["kind"] == "live" else ""
    lines += [f'<b>Format</b> · {size}{escape(config["format"])}',
              f"<b>Entry</b> · {escape(entry.describe(config) or 'Free')}"]
    if limit:
        lines.append(f"<b>Places</b> · {limit:,}")
    prizes = _rewards(config)
    if prizes:
        lines += ["", "<b>Top rewards</b>", *(f"• {escape(row)}" for row in prizes)]
    lines += ["", f"Join with /event_{event.command_id.lower()}" if event.command_id else "Join with /events"]
    button = miniapp_button("Join", f"events_{event.id}", is_private=False)
    return {"text": "\n".join(lines), "photo": config.get("banner_url") or None,
            "button": button.url if button else None, "markup": InlineKeyboardMarkup([[button]]) if button else None}


def view(db, event, config):
    """What the operator sees: the post itself, where it goes and how it went."""
    row = db.get(StudioAnnouncement, event.id)
    post = compose(event, config)
    return {"text": post["text"], "photo": post["photo"], "button": post["button"],
            "group": official_group_id() is not None, "status": row.status if row else None,
            "at_open": bool(row and row.at_open), "sent_at": row.sent_at if row else None,
            "failure": FAILURES.get(row.failure, row.failure) if row and row.failure else None}


def require_group():
    if official_group_id() is None:
        raise ValueError(FAILURES["no_group"])


def queue(db, event, when, actor, now):
    """Ask the bot for the post. The caller holds the event's row lock and has called
    ``require_group`` before its first write, because that reads through its own session."""
    if when not in ("now", "open"):
        raise ValueError("Choose when to post the launch announcement.")
    if not event.published_number or event.status not in POSTABLE:
        raise ValueError("Only a published event that has not ended can be announced.")
    row = db.get(StudioAnnouncement, event.id, with_for_update=True, populate_existing=True)
    if row and row.status == "sent":
        raise ValueError("This event was already announced in the Official GC.")
    if row and row.status == "sending":
        raise ValueError("The bot is sending this post now. Reload the page in a moment.")
    if row is None:
        row = StudioAnnouncement(event_id=event.id, created_at=now)
        db.add(row)
    row.status, row.at_open, row.requested_by = "queued", int(when == "open"), actor
    row.due_at = max(now, event.opens_at) if when == "open" else now
    row.attempts, row.failure, row.leased_until = 0, None, None
    db.add(StudioAudit(event_id=event.id, actor=actor, action="announcement",
                       detail={"when": when}, created_at=now))
    return row


def cancel(db, event, actor, now):
    row = db.get(StudioAnnouncement, event.id, with_for_update=True, populate_existing=True)
    if not row or row.status != "queued":
        raise ValueError("There is no waiting launch post to cancel.")
    row.status = "cancelled"
    db.add(StudioAudit(event_id=event.id, actor=actor, action="announcement",
                       detail={"when": "cancelled"}, created_at=now))


def _reserve(now):
    group = official_group_id()
    with get_session() as db:
        # A bot that stopped halfway may have posted already, so this is not sent again.
        for row in db.scalars(select(StudioAnnouncement).where(
                StudioAnnouncement.status == "sending", StudioAnnouncement.leased_until <= now)).all():
            row.status, row.failure, row.leased_until = "failed", "unconfirmed", None
        key = db.scalar(select(StudioAnnouncement.event_id).where(
            StudioAnnouncement.status == "queued", StudioAnnouncement.due_at <= now)
            .order_by(StudioAnnouncement.due_at, StudioAnnouncement.event_id).limit(1))
        event = studio.lock(db, StudioEvent, key, skip_locked=True) if key else None
        row = db.get(StudioAnnouncement, key, with_for_update=True, populate_existing=True) if event else None
        if not row or row.status != "queued" or row.due_at > now:
            db.commit()
            return None
        packet = None
        if event.status not in POSTABLE or event.closes_at <= now:
            row.status = "cancelled"
        elif event.status == "paused":
            row.due_at = now + timedelta(minutes=5)
        elif row.at_open and event.opens_at > now:
            row.due_at = event.opens_at  # The event was moved.
        elif group is None:
            row.status, row.failure = "failed", "no_group"
        else:
            from services import event_studio_operations as operations
            config = operations.public_config(db, event, studio.revision(db, event, published=True).config)
            post = compose(event, seats.current(db, event, config))
            row.status, row.leased_until, row.chat_id = "sending", now + LEASE, group
            row.attempts += 1
            packet = event.id, row.attempts, group, post
        db.commit()
        return packet or ()


def _record(key, attempt, *, message_id=None, retry=None, failure=None):
    now = datetime.utcnow()
    with get_session() as db:
        row = db.get(StudioAnnouncement, key, with_for_update=True)
        if not row or row.status != "sending" or row.attempts != attempt:
            return
        row.leased_until = None
        if retry is not None and attempt < MAX_ATTEMPTS:
            row.status, row.due_at = "queued", now + retry
        elif failure or retry is not None:
            row.status, row.failure = "failed", failure or "retry_limit"
        else:
            row.status, row.message_id, row.sent_at, row.failure = "sent", message_id, now, None
        db.commit()


async def _post(bot, chat, post):
    if post["photo"]:
        try:
            return await bot.send_photo(chat, post["photo"], caption=post["text"], parse_mode="HTML",
                                        reply_markup=post["markup"])
        except Forbidden:
            raise
        except BadRequest as exc:
            # A banner Telegram can not fetch must not cost the event its announcement.
            logger.warning("Launch banner was refused, posting text only: %s", exc)
    return await bot.send_message(chat, post["text"], parse_mode="HTML", reply_markup=post["markup"],
                                  disable_web_page_preview=True)


async def send_due(bot, *, now=None, limit=3):
    for _ in range(limit):
        packet = await asyncio.to_thread(_reserve, now or datetime.utcnow())
        if packet is None:
            return
        if not packet:
            continue
        key, attempt, chat, post = packet
        try:
            sent = await _post(bot, chat, post)
        except RetryAfter as exc:
            delay = exc.retry_after if isinstance(exc.retry_after, timedelta) else timedelta(seconds=exc.retry_after)
            outcome = {"retry": delay}
        except Forbidden:
            outcome = {"failure": "forbidden"}
        except BadRequest as exc:
            logger.warning("Launch post for event %s was refused: %s", key, exc)
            outcome = {"failure": "rejected"}
        except Exception:
            logger.exception("Launch post for event %s could not be confirmed", key)
            outcome = {"failure": "unconfirmed"}
        else:
            outcome = {"message_id": sent.message_id}
        await asyncio.to_thread(_record, key, attempt, **outcome)
