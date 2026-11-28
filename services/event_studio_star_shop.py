"""An event's Star Shop: claimed stars spent on rewards the admin stocks.

Stars are never taken back. ``StudioParticipant.claimed_stars`` stays the historical
total the Event Pass unlocks against and the leaderboard ranks by; what a player spends
is recorded as purchases, and the balance they can spend is the difference. So buying
from the shop cannot cost anyone a milestone they had already reached or a place on the
board.

A purchase is bounded three ways, all checked under the event row lock that the caller
already holds: the player's own balance, a per-player limit on each entry, and the
entry's total stock across everyone. The reward itself is an ordinary competition
reward row, so packs, cards and wallet assets are granted, receipted and capacity
checked by exactly the same code the Event Pass uses.
"""

from sqlalchemy import func, select

from models import Player
from models_events import StudioParticipant, StudioStarPurchase
from services import event_studio_items as inventory
from services.event_studio_rules import ASSETS, TIERS, integer

KEY_LIMIT = 40
MAX_ENTRIES = 40
MAX_COST = 10_000
MAX_AMOUNT = 1_000_000
MAX_STOCK = 1_000_000
# What a shop entry may hand over. Wallet kinds pay an amount; the rest resolve to
# the same frozen pack and card items the Event Pass grants.
WALLET_KINDS = tuple(ASSETS)
ITEM_KINDS = ("pack", "player", "random_player")
KINDS = (*WALLET_KINDS, *ITEM_KINDS)
# The filters a random card may be drawn by, beyond the rating range.
FILTERS = ("version", "country", "category", "gender")


def enabled(config):
    return bool((config.get("competition") or {}).get("star_shop")) and bool(entries(config))


def entries(config):
    rows = config.get("star_shop")
    return rows if isinstance(rows, list) else []


def source(entry_id, sequence):
    return f"shop:{entry_id}:{sequence}"


def bundle_id(entry_id):
    """The key this entry's frozen items are pinned under."""
    return f"shop:{entry_id}"


def _item(entry):
    """The pack or card an entry hands over, in the Event Pass item shape."""
    kind = entry["kind"]
    if kind == "pack":
        return {"kind": "pack", "pack_id": entry["pack_id"]}
    if kind == "player":
        return {"kind": "player", "player_id": entry["player_id"]}
    item = {"kind": "random_player", "min_rating": entry["min_rating"],
            "max_rating": entry["max_rating"], "version": entry.get("version")}
    return item


def validate(config):
    rows = config.get("star_shop")
    if rows is None:
        return
    if not isinstance(rows, list) or len(rows) > MAX_ENTRIES:
        raise ValueError(f"Add up to {MAX_ENTRIES} Star Shop rewards.")
    seen = set()
    for entry in rows:
        if not isinstance(entry, dict):
            raise ValueError("Each Star Shop reward must be an object.")
        key = entry.get("id")
        if not isinstance(key, str) or not key or len(key) > KEY_LIMIT or key in seen:
            raise ValueError("Give each Star Shop reward a unique ID.")
        seen.add(key)
        name = entry.get("name", "")
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise ValueError(f"{key}: name the Star Shop reward.")
        integer(entry.get("cost"), f"{key} star cost", 1, MAX_COST)
        integer(entry.get("per_user", 1), f"{key} purchases per player", 1, 1000)
        stock = entry.get("stock", 0)
        integer(stock, f"{key} total stock", 0, MAX_STOCK)
        tier = entry.get("tier", "")
        if tier not in ("", *TIERS):
            raise ValueError(f"{key}: choose Free, Diamond, or leave the reward open to both.")
        kind = entry.get("kind")
        if kind in WALLET_KINDS:
            fields = {"id", "name", "cost", "per_user", "stock", "tier", "kind", "amount"}
            integer(entry.get("amount"), f"{key} amount", 1, MAX_AMOUNT)
        elif kind == "pack":
            fields = {"id", "name", "cost", "per_user", "stock", "tier", "kind", "pack_id"}
            integer(entry.get("pack_id"), f"{key} pack", 1, 2_147_483_647)
        elif kind == "player":
            fields = {"id", "name", "cost", "per_user", "stock", "tier", "kind", "player_id"}
            integer(entry.get("player_id"), f"{key} card", 1, 2_147_483_647)
        elif kind == "random_player":
            fields = {"id", "name", "cost", "per_user", "stock", "tier", "kind",
                      "min_rating", "max_rating", *FILTERS}
            minimum = integer(entry.get("min_rating"), f"{key} minimum rating", 1, 200)
            integer(entry.get("max_rating"), f"{key} maximum rating", minimum, 200)
            for field in FILTERS:
                value = entry.get(field)
                if value is not None and (not isinstance(value, str) or not value.strip()
                                          or len(value) > 60):
                    raise ValueError(f"{key}: enter a valid {field} filter, or leave it out.")
        else:
            raise ValueError(f"{key}: choose a supported Star Shop reward type.")
        if entry.keys() - fields:
            raise ValueError(f"{key}: unsupported Star Shop reward field.")
    if not rows:
        return
    settings = config.get("competition") or {}
    if config.get("kind") != "live" or config.get("objective_scope") != "tournament":
        raise ValueError("The Star Shop requires a Live Event with tournament objectives.")
    if not settings.get("star_shop"):
        raise ValueError("Enable the Star Shop before stocking it.")


def liability(config):
    """The most the shop can ever hand out, bounded by stock and by the stars that exist."""
    total = dict.fromkeys((*ASSETS, "packs", "cards"), 0)
    for entry in entries(config):
        reach = _reach(config, entry)
        if entry["kind"] in WALLET_KINDS:
            total[entry["kind"]] += reach * entry["amount"]
        else:
            total["packs" if entry["kind"] == "pack" else "cards"] += reach
    return total


def _reach(config, entry):
    """How many of one entry could be bought in the worst case."""
    affordable = config["max_users"] * (_max_stars(config) // entry["cost"]) if entry["cost"] else 0
    capped = min(affordable, config["max_users"] * entry.get("per_user", 1))
    stock = entry.get("stock", 0)
    return min(capped, stock) if stock else capped


def _max_stars(config):
    from services import event_studio_objectives as goals
    return goals.max_stars(config)


def player_query(entry):
    """The card pool a random-card entry draws from."""
    query = select(Player).where(Player.is_active.is_(True), Player.is_career.is_(False),
                                 Player.rating.between(entry["min_rating"], entry["max_rating"]))
    if entry.get("version"):
        query = query.where(func.lower(func.coalesce(Player.version, "Base"))
                            == entry["version"].strip().lower())
    for field in ("country", "category", "gender"):
        if entry.get(field):
            query = query.where(func.lower(getattr(Player, field)) == entry[field].strip().lower())
    return query


def freeze(db, config):
    """Pin each random-card pool and each item's label at publication.

    Returns the same ``{"items": ..., "salt": ...}`` shape the Event Pass freezes into,
    merged by the caller, so a published shop draws from a fixed pool for the life of
    the event however the card catalogue changes afterwards.
    """
    from secrets import token_hex
    from models import Pack
    from services import pack_service
    frozen = {}
    for entry in entries(config):
        kind = entry["kind"]
        if kind in WALLET_KINDS:
            continue
        for tier in TIERS:
            key = f'{bundle_id(entry["id"])}:{tier}:0'
            if kind == "pack":
                pack = db.get(Pack, entry["pack_id"])
                if not pack or not pack.is_active or pack_service.count_main_pool(db, pack) < 1:
                    raise ValueError(f'{entry["name"]}: choose an active pack with an available main card.')
                frozen[key] = {"kind": "pack", "pack_id": pack.id, "label": pack.name}
            elif kind == "player":
                card = db.scalar(select(Player).where(Player.id == entry["player_id"],
                                                      Player.is_active.is_(True),
                                                      Player.is_career.is_(False)))
                if not card:
                    raise ValueError(f'{entry["name"]}: choose an active collectible card.')
                frozen[key] = {"kind": "player", "player_id": card.id,
                               "label": f'{card.name} · {card.version or "Base"}'}
            else:
                pool = db.scalars(player_query(entry).with_only_columns(Player.id)
                                  .order_by(Player.id).limit(5001)).all()
                if not 0 < len(pool) <= 5000:
                    raise ValueError(f'{entry["name"]}: a random card reward must match '
                                     "between 1 and 5,000 active cards.")
                parts = [f'{entry["min_rating"]}–{entry["max_rating"]} OVR']
                parts += [entry[field] for field in FILTERS if entry.get(field)]
                frozen[key] = {"kind": "random_player", "pool": pool, "label": " · ".join(parts)}
    return {"items": frozen, "salt": token_hex(32)} if frozen else {}


def spent(db, participant_id):
    return db.scalar(select(func.coalesce(func.sum(StudioStarPurchase.stars), 0))
                     .where(StudioStarPurchase.participant_id == participant_id)) or 0


def sold(db, event_id, entry_id):
    """How many of an entry the whole event has bought, for its stock limit."""
    return db.scalar(select(func.count(StudioStarPurchase.id)).where(
        StudioStarPurchase.event_id == event_id, StudioStarPurchase.entry_id == entry_id)) or 0


def bought(db, participant_id, entry_id):
    return db.scalar(select(func.count(StudioStarPurchase.id)).where(
        StudioStarPurchase.participant_id == participant_id,
        StudioStarPurchase.entry_id == entry_id)) or 0


def balance(db, entrant):
    """Earned, claimed, spent and available, shown separately as the specification asks."""
    used = spent(db, entrant.id)
    return {"claimed": entrant.claimed_stars, "spent": used,
            "available": max(0, entrant.claimed_stars - used)}


def find(config, entry_id):
    return next((entry for entry in entries(config) if entry["id"] == entry_id), None)


def eligible(entry, tier):
    """Whether a membership tier may buy this entry."""
    return not entry.get("tier") or entry["tier"] == tier


def view(db, config, entrant, tier):
    """The shop as a player sees it, with their own balance and what is left."""
    if not enabled(config):
        return None
    state = balance(db, entrant)
    frozen = (config.get("inventory_snapshot") or {}).get("items", {})
    rows = []
    for entry in entries(config):
        stock = entry.get("stock", 0)
        taken = sold(db, entrant.event_id, entry["id"]) if stock else 0
        mine = bought(db, entrant.id, entry["id"])
        remaining = max(0, stock - taken) if stock else None
        allowed = eligible(entry, tier)
        rows.append({
            "id": entry["id"], "name": entry["name"], "cost": entry["cost"],
            "kind": entry["kind"], "tier": entry.get("tier", ""),
            "amount": entry.get("amount"),
            "label": frozen.get(f'{bundle_id(entry["id"])}:{tier}:0', {}).get("label"),
            "purchased": mine, "per_user": entry.get("per_user", 1),
            "remaining": remaining, "eligible": allowed,
            "affordable": state["available"] >= entry["cost"],
            "available": (allowed and state["available"] >= entry["cost"]
                          and mine < entry.get("per_user", 1) and (remaining is None or remaining > 0)),
        })
    return {**state, "entries": rows}


def purchase(db, config, entrant, entry_id, tier, now, *, grant):
    """Spend stars on one entry. ``grant(source, assets, tier)`` records the reward.

    The caller holds the event row lock, so the stock and balance read here cannot be
    overtaken between the check and the write. Returns the purchase row.
    """
    if not enabled(config):
        raise ValueError("This event has no Star Shop.")
    entry = find(config, entry_id)
    if entry is None:
        raise ValueError("That Star Shop reward is unavailable.")
    if not eligible(entry, tier):
        label = "Diamond members" if entry["tier"] == "diamond" else "free players"
        raise ValueError(f"This reward is for {label}.")
    mine = bought(db, entrant.id, entry_id)
    if mine >= entry.get("per_user", 1):
        raise ValueError("You have already bought this reward as many times as allowed.")
    stock = entry.get("stock", 0)
    if stock and sold(db, entrant.event_id, entry_id) >= stock:
        raise ValueError("This reward is out of stock.")
    state = balance(db, entrant)
    if state["available"] < entry["cost"]:
        raise ValueError(f'This reward costs {entry["cost"]} stars and you have '
                         f'{state["available"]} to spend.')
    assets = ({entry["kind"]: entry["amount"]} if entry["kind"] in WALLET_KINDS
              else inventory.bundle_for(config, entrant, bundle_id(entry_id),
                                        {tier + "_items": [_item(entry)]}, tier))
    name = source(entry_id, mine + 1)
    grant(name, assets, tier)
    row = StudioStarPurchase(participant_id=entrant.id, event_id=entrant.event_id,
                             entry_id=entry_id, sequence=mine + 1, stars=entry["cost"],
                             created_at=now)
    db.add(row)
    db.flush()
    return row
