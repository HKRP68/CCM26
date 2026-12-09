"""Propagate master-card edits without rewriting match or transaction history."""
import json
import logging
import threading
import time
from sqlalchemy import inspect

logger = logging.getLogger(__name__)
FIELDS = ("name", "version", "country", "gender", "category", "rating",
          "bat_rating", "bowl_rating", "bat_hand", "bowl_hand", "bowl_style",
          "image_url", "is_active", "restricted_from_buypl")
CARD_FIELDS = FIELDS + ("career_face", "parent_player_id", "non_tradable", "bat_avg",
                        "strike_rate", "runs", "centuries", "bowl_avg", "economy", "wickets")
_revision_lock = threading.Lock()
_revision_checked = float("-inf")
_revision_value = None


def _bump_revision(session):
    from models import PlayerCatalogueRevision as Revision
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    insert = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(Revision).values(id=1, revision=1)
    session.connection().execute(statement.on_conflict_do_update(
        index_elements=[Revision.id], set_={"revision": Revision.revision + 1}))


def poll_revision():
    """Read one small shared value at most every 30 seconds in each process."""
    global _revision_checked, _revision_value
    with _revision_lock:
        now = time.monotonic()
        if now - _revision_checked < 30:
            return _revision_value
        _revision_checked = now
        try:
            from database import SessionLocal
            from models import PlayerCatalogueRevision as Revision
            with SessionLocal() as db:
                row = db.query(Revision.revision).filter_by(id=1).first()
                _revision_value = row[0] if row else 0
        except Exception:
            logger.debug("Catalogue revision lookup unavailable", exc_info=True)
        return _revision_value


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
    from models import ChallengePlayer, AuctionTarget, AuctionLot, AuctionSeason, DraftPlayer, PlayerDraft, TournamentPlayerStats, TournamentInjury
    rows = session.query(ChallengePlayer).filter_by(source_player_id=player.id).all()
    for cp in rows:
        if cp in session.deleted:
            continue
        league = cp.team.league if country_changed and cp.team else None
        refresh_assignment(cp, player, country_changed=country_changed, league=league)
    # These are current derived labels, not immutable match/season snapshots.
    for row in session.query(TournamentPlayerStats).filter_by(player_id=player.id):
        if row not in session.deleted:
            row.name = player.name
    for injury in session.query(TournamentInjury).filter_by(player_id=player.id):
        if injury not in session.deleted and injury.matches_remaining > 0:
            injury.player_name = player.name
    for target in session.query(AuctionTarget).filter_by(player_id=player.id):
        if target not in session.deleted:
            target.player_name = player.name
    # Unstarted competition pools can follow the master card. Once bidding or
    # drafting begins, the lot/pick snapshot remains the contractual evidence.
    fields = ("name", "country", "category", "rating", "bat_rating", "bowl_rating",
              "bat_hand", "bowl_hand", "bowl_style")
    for lot, season in (session.query(AuctionLot, AuctionSeason).join(AuctionSeason, AuctionLot.season_id == AuctionSeason.id)
                .filter(AuctionLot.player_id == player.id, AuctionSeason.status == "setup",
                        AuctionLot.status == "queued")):
        for field in fields + ("version",):
            value = getattr(player, field)
            if value is not None:
                setattr(lot, field, value)
        if country_changed:
            home = (season.home_country or "").strip().casefold()
            lot.is_overseas = bool(home and (player.country or "").strip().casefold() != home)
    for pick, draft in (session.query(DraftPlayer, PlayerDraft).join(PlayerDraft, DraftPlayer.draft_id == PlayerDraft.id)
                 .filter(DraftPlayer.source_player_id == player.id, PlayerDraft.status == "setup",
                         DraftPlayer.picked_by_team_id.is_(None))):
        for field in fields + ("gender",):
            value = getattr(player, field)
            if value is not None or field == "gender":
                setattr(pick, field, value)
        if country_changed:
            from services.draft_service import is_home_country
            home = is_home_country(player.country, draft.home_country)
            if home is not None:
                pick.is_indian = home
    return len(rows)


def before_flush(session, flush_context, instances):
    from models import Player
    catalogue_changed = any(isinstance(p, Player) and not p.is_career for p in session.new)
    for player in tuple(session.dirty):
        if not isinstance(player, Player) or player in session.deleted:
            continue
        state = inspect(player)
        changes = {field for field in CARD_FIELDS if state.attrs[field].history.has_changes()}
        if not changes:
            continue
        if changes.intersection(FIELDS):
            sync_player(session, player, country_changed="country" in changes)
        catalogue_changed |= not bool(player.is_career)
        player.gen_card_file_id = None
        # A manually pinned picture may contain the old printed stats too.
        if changes.intersection(CARD_FIELDS):
            player.card_file_id = None
        session.info.setdefault("catalogue_changed_ids", set()).add(player.id)
    for player in tuple(session.deleted):
        if isinstance(player, Player):
            catalogue_changed |= not bool(player.is_career)
            session.info.setdefault("catalogue_changed_ids", set()).add(player.id)
    if catalogue_changed:
        _bump_revision(session)
        session.info["catalogue_revision_changed"] = True


def after_commit(session):
    global _revision_checked
    if session.in_nested_transaction():
        return
    ids = session.info.pop("catalogue_changed_ids", set())
    revision_changed = session.info.pop("catalogue_revision_changed", False)
    if revision_changed:
        with _revision_lock:
            _revision_checked = float("-inf")
    if not ids and not revision_changed:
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
        session.info.pop("catalogue_revision_changed", None)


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
