"""Each franchise's private pick list: the players it wants, best first.

When the pick timer runs out, the draft signs the first player on the list the
team can still take under every normal rule. Only then does the season's
timeout policy apply. Nobody but the franchise ever sees its list.
"""
from models import AuctionLot, FranchiseDraftQueue
from services import auction_service as A

LIMIT = 40


def ranked(db, season_id, team_id):
    """The listed players that are still available, best first."""
    return (db.query(AuctionLot).join(FranchiseDraftQueue, FranchiseDraftQueue.lot_id == AuctionLot.id)
            .filter(FranchiseDraftQueue.season_id == season_id, FranchiseDraftQueue.franchise_id == team_id,
                    AuctionLot.season_id == season_id, AuctionLot.status == A.LOT_QUEUED)
            .order_by(FranchiseDraftQueue.rank, AuctionLot.id).all())


def save(db, season, team, lot_ids):
    """Replace the list. Players who have been signed meanwhile drop out."""
    lot_ids = list(dict.fromkeys(lot_ids))
    if len(lot_ids) > LIMIT:
        raise A.AuctionError(f'A pick list holds up to {LIMIT} players.')
    known = {lot.id: lot for lot in db.query(AuctionLot).filter(AuctionLot.season_id == season.id, AuctionLot.id.in_(lot_ids))}
    if set(known) != set(lot_ids):
        raise A.AuctionError('That player is not in this draft.')
    db.query(FranchiseDraftQueue).filter_by(season_id=season.id, franchise_id=team.id).delete(synchronize_session='fetch')
    keep = [lot_id for lot_id in lot_ids if known[lot_id].status == A.LOT_QUEUED]
    db.add_all([FranchiseDraftQueue(season_id=season.id, franchise_id=team.id, lot_id=lot_id, rank=index)
                for index, lot_id in enumerate(keep)])
    db.flush()
    return keep
