"""Paid entry and membership gating for a Live Event.

An event is free to enter by default. When a fee is set, it is charged in the same
transaction that reserves the entry, with a conditional update that is the final
affordability check: a wallet that cannot cover the whole fee never pays part of it
and never gets an entry. A membership requirement is checked against the active tier,
so an expired subscription does not admit anyone.

One entry per user per event revision is enforced by the database, through the unique
constraints on ``studio_participants`` and ``studio_event_enrollments``, rather than
by a configurable limit here.
"""

from sqlalchemy import select, update

from models import User
from models_events import StudioEntryReceipt
from services.activity_service import log_activity
from services.economy_transactions import lock_user_for_update
from services.event_studio_rules import integer
from services.subscription_service import VALID_TIERS, get_tier, tier_label, tier_rank

# The wallet assets an entry fee may be charged in, and the User column each lives on.
ASSETS = {"coins": "total_coins", "gems": "total_gems"}
MAX_FEE = 2_000_000_000


def fee(config):
    """The entry fee as ``{asset: amount}``, empty when the event is free."""
    settings = config.get("entry") or {}
    return {asset: settings.get(asset, 0) for asset in ASSETS if settings.get(asset, 0)}


def membership(config):
    """The subscription tier an entrant needs, or an empty string for any."""
    return (config.get("entry") or {}).get("membership", "") or ""


def paid(config):
    return bool(fee(config))


def validate(config):
    settings = config.get("entry") or {}
    if not isinstance(settings, dict) or set(settings) - {*ASSETS, "membership", "refund_policy"}:
        raise ValueError("Unsupported entry fields.")
    for asset in ASSETS:
        integer(settings.get(asset, 0), f"{asset} entry fee", 0, MAX_FEE)
    tier = settings.get("membership", "")
    if not isinstance(tier, str) or (tier and tier not in VALID_TIERS):
        raise ValueError("Choose a membership tier an entrant must hold, or leave it empty.")
    if settings.get("refund_policy", "none") not in ("none", "full"):
        raise ValueError("Choose full or no refund on cancellation.")
    if config.get("kind") != "live" and (paid(config) or tier):
        raise ValueError("Entry fees and membership requirements apply to Live Events only.")


def describe(config):
    """One line for the player-facing browser, or an empty string when free and open."""
    parts = []
    charge = fee(config)
    if charge:
        parts.append(" and ".join(f"{amount:,} {asset}" for asset, amount in charge.items()))
    tier = membership(config)
    if tier:
        parts.append(f"{tier_label(tier)} membership")
    return " · ".join(parts)


def eligible(user, config):
    """``None`` when this account may enter, or the reason it may not."""
    tier = membership(config)
    if tier and tier_rank(get_tier(user)) < tier_rank(tier):
        return f"This event is open to {tier_label(tier)} members and above."
    return None


def admit(db, user, config, event_id, now):
    """Check membership and charge the entry fee, inside the caller's transaction.

    Returns the activity ledger ID for a paid entry, or ``None`` when the event is
    free. Raises before anything is written when the entrant is not eligible or
    cannot cover the fee, so the caller's entry row is never created for a
    half-paid entry.
    """
    refusal = eligible(user, config)
    if refusal:
        raise ValueError(refusal)
    charge = fee(config)
    if not charge:
        return None
    account = lock_user_for_update(db, user)
    existing = db.scalar(select(StudioEntryReceipt.ledger_id).where(
        StudioEntryReceipt.event_id == event_id, StudioEntryReceipt.user_id == account.id,
        StudioEntryReceipt.refunded_at.is_(None)).limit(1))
    if existing is not None:
        return existing
    # One conditional update per asset, each its own final affordability check. The
    # caller's transaction covers them together, so a later failure refunds both.
    for asset, amount in charge.items():
        column = getattr(User, ASSETS[asset])
        changed = db.execute(update(User).where(User.id == account.id, column >= amount)
                             .values({ASSETS[asset]: column - amount})
                             .execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            raise ValueError("You do not have enough "
                             + " and ".join(f"{value:,} {name}" for name, value in charge.items())
                             + " to enter this event.")
    db.refresh(account)
    receipt = log_activity(db, account.id, "event_entry_fee",
                           f"Live Event {event_id} entry fee",
                           coins_change=-charge.get("coins", 0), gems_change=-charge.get("gems", 0))
    db.flush()
    db.add(StudioEntryReceipt(ledger_id=receipt.id, event_id=event_id, user_id=account.id,
                              assets=charge, refund_on_cancel=int(config["entry"].get("refund_policy") == "full")))
    return receipt.id
