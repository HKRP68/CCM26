"""Event Studio's on/off switches, set on the website.

A switch nobody has saved yet follows its old deployment setting
(``EVENT_STUDIO_<KEY>``), so a server set up that way keeps working.
"""

import logging
import os
from time import monotonic

from sqlalchemy.exc import SQLAlchemyError

from models_events import StudioSwitch

logger = logging.getLogger(__name__)

#: key, name, what it does
SWITCHES = (
    ("PUBLISH", "Event Studio", "Publish events and let players join. Turn this off to stop everything new."),
    ("LIVE", "Tournaments", "Live Events such as a Real Series."),
    ("T20", "T20 matches", "Events played in T20."),
    ("ODI", "ODI matches", "Events played over 50 overs."),
    ("MULTIPLAYER", "Play with friends", "Players invite friends to take the other teams."),
    ("MULTIPLAYER_ODI", "Play with friends in ODI", "The same for ODI events. An ODI is long for two players."),
    ("MOMENTS", "Moments", "Short challenges from a famous match."),
    ("BOSSES", "Boss challenges", "One hard opponent for everyone."),
    ("HARD_PLUS", "Hard++ AI", "The hardest AI. Still being tuned."),
    ("AI_PERSONALITIES", "AI managers", "AI teams with their own style of play."),
)
NAMES = {key: name for key, name, _ in SWITCHES}
TTL = 5.0  # The bot runs beside the website, so it has to look again now and then.
_cache = {"at": None, "saved": {}}


def _default(key):
    return os.getenv(f"EVENT_STUDIO_{key}", "").strip().lower() in ("1", "true", "yes")


def _saved():
    now = monotonic()
    if _cache["at"] is None or now - _cache["at"] >= TTL:
        try:
            from database import get_session
            with get_session() as db:
                _cache["saved"] = {row.key: row.enabled for row in db.query(StudioSwitch)}
        except SQLAlchemyError:
            # Keep the last known switches: a short outage must not close events.
            logger.debug("Event Studio switches could not be read", exc_info=True)
        _cache["at"] = now
    return _cache["saved"]


def on(key):
    saved = _saved().get(key)
    return _default(key) if saved is None else saved


def rows():
    return [{"key": key, "name": name, "about": about, "on": on(key)} for key, name, about in SWITCHES]


def save(db, chosen, actor, now):
    """Store every switch of the form. The caller commits, then calls ``reload``."""
    for key in NAMES:
        row = db.get(StudioSwitch, key)
        if row is None:
            row = StudioSwitch(key=key)
            db.add(row)
        elif row.enabled == (key in chosen):
            continue
        row.enabled, row.changed_by, row.changed_at = key in chosen, str(actor)[:100], now


def reload():
    _cache["at"] = None


def turned_off(keys, *, operator=False):
    """How to say that these are off, or None when they are all on."""
    keys = list(keys)
    if not keys:
        return None
    text = f"Turned off: {', '.join(NAMES.get(key, key) for key in keys)}."
    if operator and all(key in NAMES for key in keys):
        text += " Open Settings on the Event Studio page to turn it on."
    return text
