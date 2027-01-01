"""How many players an event may hold, and who decides when it is full.

``max_users`` is the number the reward budget is multiplied by. With
``unlimited_players`` off it is also a hard limit on entries, so the maximum payout
shown to the operator is the real maximum. With it on, joining never fills up and the
payout is an estimate for that many players.

A revision published before the setting existed has no ``unlimited_players`` key. It
keeps the rule it was published under: a shared tournament stops at ``max_users`` and a
personal campaign, Moment or Boss Battle does not.
"""

from sqlalchemy import func, select

from models_events import StudioAudit, StudioEnrollment, StudioParticipant
from services import event_studio as studio, event_studio_rules as rules

FIELDS = ("max_users", "unlimited_players")


def limit(config):
    """The most players this event accepts, or ``None`` when it never fills up."""
    unlimited = config.get("unlimited_players")
    if unlimited is None:
        unlimited = config.get("objective_scope") != "tournament"
    return None if unlimited else config["max_users"]


def taken(db, event):
    campaigns = db.scalar(select(func.count(StudioEnrollment.id)).where(StudioEnrollment.event_id == event.id))
    rooms = db.scalar(select(func.count(StudioParticipant.id)).where(
        StudioParticipant.event_id == event.id, StudioParticipant.user_id.is_not(None)))
    return (campaigns or 0) + (rooms or 0)


def current(db, event, config):
    """The pinned rules with any later change to the player limit applied."""
    from services.event_studio_operations import state

    saved = state(db, event)
    changed = {key: value for key, value in ((saved.presentation or {}) if saved else {}).items() if key in FIELDS}
    return {**config, **changed} if changed else config


def view(db, event, config):
    """What a player sees: the limit and the places left, or ``None`` without a limit."""
    top = limit(current(db, event, config))
    if top is None:
        return None
    left = max(0, top - taken(db, event))
    return {"limit": top, "left": left, "full": left == 0}


def full_message(places):
    return f'All {places["limit"]:,} places in this event are taken.'


def check(db, event, config):
    """Refuse an entry once the event is full. The caller holds the event row lock."""
    places = view(db, event, config)
    if places and places["full"]:
        raise ValueError("This event has reached its participant capacity. " + full_message(places))


def validate(config):
    """Packs and cards have event-wide caps, which only hold when entries are limited."""
    if limit(config) is not None:
        return
    rows = [*config["milestones"], *((config.get("awards") or {}).values())]
    items = any(row.get(tier + "_items") for row in rows if isinstance(row, dict) for tier in rules.TIERS)
    shop = config["competition"].get("star_shop") and any(
        entry.get("kind") in ("pack", "player", "random_player") and not entry.get("stock")
        for entry in config.get("star_shop") or [])
    if items or shop:
        raise ValueError("Pack and card rewards need a player limit. Turn off unlimited players, or remove those "
                         "rewards (in the Star Shop, a total stock is enough).")


def change(db, event, expected, max_users, unlimited, actor, reason, now, *, confirmed=False):
    """Move a published event's player limit without touching anyone's pinned rules."""
    from services import event_studio_operations as operations

    if not event.published_number or expected != event.draft_number:
        raise studio.Conflict("The event changed. Reload it before changing the player limit.")
    if event.status not in ("scheduled", "live", "paused"):
        raise ValueError("The player limit can change while the event is scheduled, running or paused.")
    reason = (reason or "").strip()
    if not reason or len(reason) > 500:
        raise ValueError("Enter an operations reason of up to 500 characters.")
    rules.integer(max_users, "Player limit", 1, 5000)
    joined = taken(db, event)
    if max_users < joined and not unlimited:
        raise ValueError(f"{joined:,} players have already joined. Choose a limit of {joined:,} or more.")
    published = studio.revision(db, event, published=True).config
    before = current(db, event, published)
    after = {**published, "max_users": max_users, "unlimited_players": bool(unlimited)}
    validate(after)
    over = [f"{cost:,} {asset.replace('_', ' ')} (budget {published['budget'].get(asset, 0):,})"
            for asset, cost in rules.liability(after).items() if cost > published["budget"].get(asset, 0)]
    from services.event_studio_items import liability as items
    over.extend(f"{count:,} {asset} (cap {published['pass_inventory'].get(asset, 0):,})"
                for asset, count in items(after).items()
                if count > published.get("pass_inventory", {}).get(asset, 0))
    if (over or unlimited) and not confirmed:
        raise ValueError(("Without a limit there is no maximum payout. " if unlimited else
                          "With this limit the event could pay out up to " + ", ".join(over) + ". ")
                         + "Tick the confirmation to allow it.")
    saved = operations.state(db, event, create=True)
    saved.presentation = {**(saved.presentation or {}), "max_users": max_users, "unlimited_players": bool(unlimited)}
    previous = studio.revision(db, event).config
    event.draft_number += 1
    studio._record(db, event, actor, "player_limit", previous)
    db.add(StudioAudit(event_id=event.id, actor=actor, action="player_limit", detail={
        "reason": reason, "before": {"limit": limit(before)}, "after": {"limit": limit(after)},
        "joined": joined, "over_budget": over}, created_at=now))
