"""Bring a previous season's unsold players into a draft pool.

A player nobody bought last season has no previous squad, so the Trade &
Retain import leaves them out. The organiser picks from that list here; the
cards join the pool as ordinary available players, never as anyone's right.
"""
from html import escape

from models import AuctionLot, AuctionSeason, Player
from services import auction_service as A, franchise_draft as D, franchise_draft_preseason as PS

MAX_AT_ONCE = 500


def _left_over(db, season_ids):
    """Cards that finished those seasons with no team: called or never called."""
    return db.query(AuctionLot).filter(
        AuctionLot.season_id.in_(season_ids), AuctionLot.player_id.isnot(None),
        AuctionLot.sold_to_id.is_(None), AuctionLot.status.in_((A.LOT_UNSOLD, A.LOT_QUEUED)))


def sources(db, season):
    """Finished seasons with unsold players, the linked previous season first."""
    rows = db.query(AuctionSeason).filter(AuctionSeason.id != season.id).order_by(AuctionSeason.id.desc()).all()
    rows = [row for row in rows if row.id == season.previous_season_id or row.status == A.STATUS_COMPLETED]
    have = {sid for sid, in _left_over(db, [row.id for row in rows]).with_entities(AuctionLot.season_id).distinct()} if rows else set()
    rows = [row for row in rows if row.id in have]
    return sorted(rows, key=lambda row: (row.id != season.previous_season_id, -row.id))


def _source(db, season, source_id):
    rows = sources(db, season)
    if not source_id:
        return next(iter(rows), None)
    source = next((row for row in rows if row.id == int(source_id)), None)
    if source is None:
        raise A.AuctionError('Choose a finished season that has unsold players.')
    return source


def listing(db, season, source_id=None):
    """Every unsold card of that season, with its price and place in this draft."""
    source = _source(db, season, source_id)
    result = dict(source_id=source.id if source else None, source_name=source.name if source else '',
                  sources=[dict(id=row.id, name=row.name) for row in sources(db, season)], players=[])
    if source is None:
        return result
    from services.player_query import master_player_query
    old = {lot.player_id: lot for lot in _left_over(db, [source.id])}
    cards = master_player_query(db).filter(Player.id.in_(list(old))).all()
    here = A.lots(db, season.id)
    mine = {lot.player_id: lot for lot in here}
    names = {}
    for lot in here:
        if lot.status in (A.LOT_QUEUED, A.LOT_SOLD):
            names.setdefault(lot.name.strip().casefold(), lot)
    prices = PS.card_prices(db, season, [(card.id, card.rating or 0, card.category) for card in cards])
    for card in sorted(cards, key=lambda row: (-(row.rating or 0), row.name)):
        lot = mine.get(card.id)
        twin = names.get((card.name or '').strip().casefold())
        result['players'].append(dict(
            id=card.id, name=card.name, version=card.version or 'Base', rating=card.rating, role=card.category,
            country=card.country, price_lakh=prices.get(card.id), called=old[card.id].status == A.LOT_UNSOLD,
            status='signed' if lot is not None and lot.status == A.LOT_SOLD
                   else 'pool' if lot is not None and lot.status == A.LOT_QUEUED else 'add',
            twin=f'{twin.version or "Base"} · {twin.rating}' if twin is not None and twin.player_id != card.id else None))
    return result


def add(db, season, source_id, player_ids, *, actor=None):
    """Put the chosen cards into the pool, priced like every other card."""
    source = _source(db, season, source_id)
    ids = list(dict.fromkeys(int(value) for value in player_ids))
    if source is None or not ids:
        raise A.AuctionError('Choose at least one unsold player.')
    if len(ids) > MAX_AT_ONCE:
        raise A.AuctionError(f'Add at most {MAX_AT_ONCE} players at once.')
    if {row['id'] for row in listing(db, season, source.id)['players'] if row['status'] == 'add'} & set(ids) != set(ids):
        raise A.AuctionError('One of those players is already in this draft, or is not on that unsold list. Refresh the list.')
    for lot in A.lots(db, season.id):
        if lot.player_id in ids:
            lot.status = A.LOT_QUEUED
    A.add_players_to_pool(db, season, db.query(Player).filter(Player.id.in_(ids)).order_by(Player.id).all())
    db.flush()
    lots = [lot for lot in A.lots(db, season.id) if lot.player_id in ids]
    PS.price_cards(db, season, lots)
    lots.sort(key=lambda lot: (-lot.rating, lot.name))
    names = ', '.join(f'{escape(lot.name)} ({lot.rating})' for lot in lots[:12])
    if len(lots) > 12:
        names += f' and {len(lots) - 12} more'
    D._event(db, season, 'fd_pool_added',
             f'➕ <b>{len(lots)} {"player" if len(lots) == 1 else "players"} added to the draft pool</b>\n'
             f'Unsold in {escape(source.name)}: {names}.', by_tg_id=actor)
    return lots
