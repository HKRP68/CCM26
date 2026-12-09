"""Propagate master-card edits without rewriting match or transaction history."""
import json
import logging
from sqlalchemy import inspect

logger = logging.getLogger(__name__)
FIELDS = ("name", "version", "country", "gender", "category", "rating",
          "bat_rating", "bowl_rating", "bat_hand", "bowl_hand", "bowl_style",
          "image_url", "is_active", "restricted_from_buypl")
CARD_FIELDS = FIELDS + ("career_face",)


def refresh_assignment(cp, player, *, country_changed=False, league=None):
    """Preserve roster identity and competition metadata such as auction cost."""
    from services.player_query import challenge_details_json
    try:
        extra = json.loads(cp.details_json or "{}")
        if not isinstance(extra, dict):
            raise ValueError("not a JSON object")
    except (ValueError, TypeError):
        raise ValueError(f"Invalid Challenge Data for assignment {cp.id}; repair it before editing the master card.")
    if country_changed and league is not None:
        home = (league.home_country or "").strip().casefold()
        cp.is_overseas = bool(home and (player.country or "").strip().casefold() != home)
    master = json.loads(challenge_details_json(player, bool(cp.is_overseas),
                                               source_player_id=player.id))
    master.update(image_url=player.image_url, is_active=bool(player.is_active),
                  restricted_from_buypl=bool(player.restricted_from_buypl))
    extra.update(master)
    cp.name = player.name
    cp.details_json = json.dumps(extra, separators=(",", ":"), ensure_ascii=False)


def sync_player(session, player, *, country_changed=False):
    from models import ChallengePlayer, AuctionTarget, AuctionLot, AuctionSeason, DraftPlayer, PlayerDraft
    rows = session.query(ChallengePlayer).filter_by(source_player_id=player.id).all()
    for cp in rows:
        if cp in session.deleted:
            continue
        league = cp.team.league if country_changed and cp.team else None
        refresh_assignment(cp, player, country_changed=country_changed, league=league)
    for target in session.query(AuctionTarget).filter_by(player_id=player.id):
        if target not in session.deleted:
            target.player_name = player.name
    # Unstarted competition pools can follow the master card. Once bidding or
    # drafting begins, the lot/pick snapshot remains the contractual evidence.
    fields = ("name", "country", "category", "rating", "bat_rating", "bowl_rating",
              "bat_hand", "bowl_hand", "bowl_style")
    for lot in (session.query(AuctionLot).join(AuctionSeason, AuctionLot.season_id == AuctionSeason.id)
                .filter(AuctionLot.player_id == player.id, AuctionSeason.status == "setup",
                        AuctionLot.status == "queued")):
        for field in fields + ("version",):
            value = getattr(player, field)
            if value is not None:
                setattr(lot, field, value)
    for pick in (session.query(DraftPlayer).join(PlayerDraft, DraftPlayer.draft_id == PlayerDraft.id)
                 .filter(DraftPlayer.source_player_id == player.id, PlayerDraft.status == "setup",
                         DraftPlayer.picked_by_team_id.is_(None))):
        for field in fields + ("gender",):
            value = getattr(player, field)
            if value is not None or field == "gender":
                setattr(pick, field, value)
    return len(rows)


def before_flush(session, flush_context, instances):
    from models import Player
    for player in tuple(session.dirty):
        if not isinstance(player, Player) or player in session.deleted:
            continue
        state = inspect(player)
        changes = {field for field in CARD_FIELDS if state.attrs[field].history.has_changes()}
        if not changes:
            continue
        if changes.intersection(FIELDS):
            sync_player(session, player, country_changed="country" in changes)
        player.gen_card_file_id = None
        # A manually pinned picture may contain the old printed stats too.
        if changes.intersection(FIELDS):
            player.card_file_id = None
        session.info.setdefault("catalogue_changed_ids", set()).add(player.id)
    for player in tuple(session.deleted):
        if isinstance(player, Player):
            session.info.setdefault("catalogue_changed_ids", set()).add(player.id)


def after_commit(session):
    if session.in_nested_transaction():
        return
    ids = session.info.pop("catalogue_changed_ids", set())
    if not ids:
        return
    try:
        from services.player_cache import invalidate
        from services.card_generator import drop_cached_cards
        invalidate()
        for pid in ids:
            drop_cached_cards(pid)
    except Exception:
        logger.exception("Catalogue local cache invalidation failed")


def after_rollback(session):
    # Extra invalidation after a nested rollback is harmless, but never lose
    # the outer transaction's accumulated change IDs here.
    if not session.in_nested_transaction():
        session.info.pop("catalogue_changed_ids", None)


def assignment_key(master_id, name):
    """Names are display labels, never identities for linked cards."""
    return ("id", int(master_id)) if master_id is not None else ("name", (name or "").strip().casefold())


def refresh_published_assignment(session, cp):
    """Publishing an older acquisition must not roll back a current master edit."""
    from models import Player
    if cp.source_player_id is None:
        return
    player = session.get(Player, cp.source_player_id)
    if player is not None:
        refresh_assignment(cp, player)
