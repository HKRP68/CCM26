"""An event as a player will see it, before it is published.

The draft is published inside the caller's transaction, read through the same views the
Mini App uses, and rolled back. So the preview can not drift from the real screen, and
nothing of it is ever saved.
"""

from datetime import timedelta
from types import SimpleNamespace

from services import event_studio as studio, event_studio_commands as commands
from services import event_studio_competition as competitions
from services import event_studio_objectives as goals, event_studio_play as play, event_studio_seats as seats
from services.event_studio_schedule import utc_text

# Nobody: an account that joined nothing, so every reader gives the newcomer's view.
VISITOR = SimpleNamespace(id=0, telegram_id=0, is_banned=False, needs_debut=False)


def build(db, event, now):
    """What the Mini App would receive. The session is always rolled back."""
    try:
        if event.status == "draft":
            config = studio.revision(db, event).config
            frozen, opens, closes, _ = studio.validate_publish(db, config, now)
            if event.command_id is None and config["kind"] == "live":
                # Publishing takes the ID in a savepoint. SQLite keeps a savepoint that is the
                # first write of a transaction, so this ordinary write has to come before it.
                event.command_id = next(commands.free_ids(db, event), None)
                db.flush()
            studio._publish_revision(db, event, frozen, opens, closes, "preview", now)
            # Show it just after it opens, when joining is possible.
            now = max(now, opens + timedelta(minutes=1))
            event.status = "live"
            db.flush()
        event, config = play._published(db, event.id)
        card = play.event_summary(event, config, False, now, places=seats.view(db, event, config))
        page = ({"competition": competitions.dashboard(db, VISITOR, event.id, now)} if goals.tournament(config)
                else {"event": play.detail(db, VISITOR, event.id, now)})
        return {"list": {"events": [card], "trophies": []}, "page": page, "server_time": utc_text(now),
                "name": event.name, "id": event.id}
    finally:
        db.rollback()
