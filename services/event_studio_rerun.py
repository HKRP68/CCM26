"""Run a published event again: the same event as a new draft on new dates."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo

from sqlalchemy import select

from models_events import StudioAudit, StudioEvent
from services import event_studio as studio
from services.event_studio_schedule import utc_instant, utc_text

STAMPS = ("opens_at", "deadline")


def _wall(value, zone):
    """A saved timestamp as the clock on the wall where the event is set."""
    return (utc_instant(value, zone).replace(tzinfo=timezone.utc)
            .astimezone(ZoneInfo(zone)).replace(tzinfo=None))


def _instant(wall, zone):
    """UTC for a wall time. A time that a clock change skips or repeats takes the first reading."""
    return wall.replace(tzinfo=ZoneInfo(zone), fold=0).astimezone(timezone.utc).replace(tzinfo=None)


def shifted(config, start):
    """Move every date by the same amount on the event's own clock.

    A match at 18:00 stays at 18:00, also when daylight saving starts in between.
    """
    zone = config["timezone"]
    opens, closes = _wall(config["opens_at"], zone), _wall(config["closes_at"], zone)
    delta = datetime.fromisoformat(start) - opens
    authored = deepcopy(config)

    def moved(value):
        return _instant(_wall(value, zone) + delta, zone)

    authored["opens_at"] = (opens + delta).strftime("%Y-%m-%dT%H:%M")
    authored["closes_at"] = (closes + delta).strftime("%Y-%m-%dT%H:%M")
    plan = authored["schedule"]
    for row in [*authored["fixtures"], *plan["json_fixtures"], *plan["custom_playoffs"]]:
        for key in STAMPS:
            if row.get(key):
                row[key] = utc_text(moved(row[key]))
    # A holiday is a calendar day, so only the ones still ahead mean anything.
    plan["blackouts"] = [day for day in plan["blackouts"] if day >= authored["opens_at"][:10]]
    return authored


def next_name(name):
    """Summer Cup becomes Summer Cup 2, and Summer Cup 2 becomes Summer Cup 3."""
    match = re.fullmatch(r"(.*\D)(\d{1,3})", name)
    return (f"{match[1]}{int(match[2]) + 1}" if match else f"{name[:116]} 2")[:120]


def _slug(db, name):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:34].strip("-") or "event"
    taken = set(db.scalars(select(StudioEvent.slug).where(StudioEvent.slug.startswith(base))))
    return next(slug for slug in (base, *(f"{base}-{n}" for n in range(2, 10_000))) if slug not in taken)


def run_again(db, source, name, start, actor, now):
    """Make the draft. Nothing is published, and players and results stay with the old event."""
    from services import event_studio_operations as operations

    if source is None or not source.published_number or source.status == "deleted":
        raise ValueError("Only a published event can be run again.")
    try:
        opens = datetime.fromisoformat(start or "")
    except ValueError as exc:
        raise ValueError("Choose the new start date and time.") from exc
    published = studio.revision(db, source, published=True).config
    zone = published["timezone"]
    if opens.tzinfo is not None or _instant(opens, zone) <= now:
        raise ValueError("Choose a start in the future.")
    public = operations.public_config(db, source, published)
    authored = {key: value for key, value in public.items() if key in studio.defaults()}
    old = studio.normalize(authored)
    config = shifted(old, start)
    if config["schedule"]["template"] in ("dynasty", "champions") or config["schedule"]["previous_event_id"]:
        config["schedule"]["previous_event_id"] = source.id
    config = studio.normalize(config)
    # What was up to date stays up to date: only the dates moved.
    outdated = studio.stale(old)
    config["generation"] = {key: row if key in outdated else {**row, "input": studio._inputs(config, key)}
                            for key, row in config["generation"].items()}
    event = studio.create(db, name, _slug(db, name or ""), actor, config)
    db.add(StudioAudit(event_id=event.id, actor=actor, action="run_again", created_at=now,
                       detail={"source": source.id, "revision": source.published_number}))
    return event


def suggestion(event, config, now):
    """A start to offer: the same weekday and time, in the first week that is still ahead."""
    zone = config["timezone"]
    wall = _wall(config["opens_at"], zone)
    after = max(now + timedelta(days=1), event.closes_at)
    weeks = max(0, -(-(after - _instant(wall, zone)) // timedelta(weeks=1)))
    return {"name": next_name(event.name), "start": (wall + timedelta(weeks=weeks)).strftime("%Y-%m-%dT%H:%M"),
            "timezone": zone}
