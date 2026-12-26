"""Everything the Draft Room Mini App shows, in one read.

The pool of a season is a few hundred cards, so the page receives all of it
and filters on the phone. Rules, prices and permissions come from the same
draft services as Telegram and the website; nothing is decided here.
"""
from collections import defaultdict

from models import AuctionEvent, AuctionLot, AuctionTarget, FranchiseDraftPick, Player
from services import auction_service as A, franchise_draft as D
from services import franchise_draft_alerts as alerts, franchise_draft_preseason as PS, franchise_draft_pricing as P
from services import draft_room_trades as trades, franchise_draft_queue as Q

UPCOMING = 30


def _own_team(db, season, actor):
    return next((t for t in A.franchises(db, season.id) if actor in D.owner_ids(t)), None)


def version(db, season, actor):
    """Changes whenever anything on this person's page can have changed."""
    team = _own_team(db, season, actor)
    listed = '-'.join(str(lot.id) for lot in Q.ranked(db, season.id, team.id)) if team else ''
    last = db.query(AuctionEvent.id).filter_by(season_id=season.id).order_by(AuctionEvent.id.desc()).limit(1).scalar()
    return f'{season.id}.{D.get_draft(db, season).revision}.{season.status}.{last or 0}.{int(bool(season.published_at))}.{int(alerts.reaches(db, actor))}.{listed}.{trades.mark(db, season)}'


def _price(db, season, lot, ratings, custom):
    """``D.price_for`` without parsing both price tables once per player."""
    value = custom.get(str(lot.id), ratings.get(str(lot.rating)))
    return int(value) if value is not None and str(value).isdigit() else None


def _look(team):
    """Logo and colour: what the website has, or the Season 7 brand kit's."""
    from services.s7 import brand
    side = brand.franchise(team.name)
    logo = team.logo_url or ''
    if not logo.startswith(('https://', '/static/')):
        logo = f'/static/images/draft_room/{side.code.lower()}.webp' if side else ''
    return dict(logo=logo, colour='#%02x%02x%02x' % side.colour if side else '')


def _former_holders(db, season, policy):
    """``{player_id: franchise_id}``: the previous squads, traded rights included."""
    if policy:
        return {int(player_id): holder for player_id, holder in policy['rights'].items()}
    return {player_id: team.id for player_id, team in A.previous_squad_map(db, season, include_trades=False).items()}


def _upcoming(db, season, draft):
    if D.started(db, season) and season.status not in (A.STATUS_LIVE, A.STATUS_PAUSED):
        return []
    per_round = max(1, len(D.schedule(db, season)) // max(1, draft.rounds))
    number = D._next_number(db, FranchiseDraftPick, FranchiseDraftPick.overall_no, season)
    rows = [dict(no=number + ahead, round=index // per_round + 1, team=team.id)
            for ahead, (index, team) in enumerate(D.coming_turns(db, season)[:UPCOMING])]
    return rows


def snapshot(db, season, actor, *, manage=False):
    from services.franchise_draft_web import _state
    draft = D.get_draft(db, season)
    policy = PS.settings(db, season)
    window = PS.active(db, season)
    teams = A.franchises(db, season.id)
    own = [team.id for team in teams if actor in D.owner_ids(team)]
    lots = A.lots(db, season.id)
    ratings, custom = D._loads(draft.rating_prices_json, {}), D._loads(draft.custom_prices_json, {})
    holders = _former_holders(db, season, policy)
    quotes = (policy or {}).get('valuations', {})
    photos = {pid for pid, in db.query(Player.id).filter(
        Player.id.in_([lot.player_id for lot in lots if lot.player_id]), Player.image_url.isnot(None), Player.image_url != '')}
    bands = (policy or {}).get('bands', [])

    players, squads = [], defaultdict(list)
    for lot in lots:
        signed = lot.status == A.LOT_SOLD
        if signed:
            squads[lot.sold_to_id].append(lot)
        row = dict(id=lot.id, pid=lot.player_id, name=lot.name, version=lot.version or 'Base', rating=lot.rating,
                   bat=lot.bat_rating, bowl=lot.bowl_rating, role=lot.category, country=lot.country,
                   hand=lot.bat_hand, bowl_style=f'{lot.bowl_hand} arm {lot.bowl_style}',
                   photo=lot.player_id in photos, price=_price(db, season, lot, ratings, custom),
                   status='signed' if signed else 'pool' if lot.status == A.LOT_QUEUED else 'out',
                   team=lot.sold_to_id if signed else None, paid=lot.sold_price_lakh if signed else None,
                   retained=signed and lot.acquisition == A.ACQ_RETAINED, prev=holders.get(lot.player_id))
        if window and not signed and row['prev']:
            band = next((b for b in bands if b[0] <= lot.rating <= b[1]), None)
            row['keep'] = None if band is None else 0 if band[1] <= 85 else row['price']
        quote = quotes.get(str(lot.id))
        if quote:
            row['quote'] = {key: quote.get(key) for key in
                            ('base_lakh', 'recent_score', 'recent_matches', 'overall_score', 'overall_matches')}
            # What each part did to the price, weighted as in ``P.quote``.
            row['quote'].update(recent_lakh=round(.7 * P.swing(quote.get('recent_score') or 0, quote.get('recent_matches'), lot.rating)),
                                overall_lakh=round(.3 * P.swing(quote.get('overall_score') or 0, quote.get('overall_matches'), lot.rating)))
        players.append(row)

    field = []
    started = D.started(db, season)
    for team in teams:
        signed = squads[team.id]
        field.append(dict(id=team.id, name=team.name, short=team.short_name or '', **_look(team),
                          mine=team.id in own, owner=team.owner_name or '', purse=team.purse_remaining_lakh,
                          opening=team.purse_total_lakh, size=len(signed),
                          done=started and not D.is_drafting(db, season, team), left=started and D.has_left(db, season, team),
                          may_leave=team.id in own and D.may_leave(db, season, team),
                          retained=sum(lot.acquisition == A.ACQ_RETAINED for lot in signed)))

    picks = [dict(no=pick.overall_no, team=pick.franchise_id, lot=pick.lot_id, price=pick.price_lakh)
             for pick in db.query(FranchiseDraftPick).filter_by(season_id=season.id).order_by(FranchiseDraftPick.overall_no)]
    offers = []
    if window:
        for row, data in PS.pending_offers(db, season):
            if data['a'] in own or data['b'] in own or manage:
                offers.append(dict(token=row.token, a=data['a'], b=data['b'], out=data['out'], inc=data['incoming'],
                                   can_accept=data['b'] in own and actor != row.actor_tg_id,
                                   can_cancel=data['a'] in own or data['b'] in own))
    closing = PS.closes_at(policy) if window else None
    state = _state(db, season, actor, False)
    # Roles and rating rules are public (/drules), and the page draws every
    # squad's progress against them.
    state.update(minimums=A.role_minimums(season), maximums=A.role_maximums(season),
                 rating_rules=A.rating_rules(season))
    starred = [pid for pid, in db.query(AuctionTarget.player_id).filter(
        AuctionTarget.season_id == season.id, AuctionTarget.franchise_id.in_(own))] if own else []
    current = D.turn(db, season)
    return dict(version=version(db, season, actor), season=dict(id=season.id, name=season.name, status=season.status),
                state=state, clock_team=current.id if current else None, teams=field, players=players, picks=picks,
                skipped=len(D.skipped_turns(db, season)), upcoming=_upcoming(db, season, draft), starred=starred,
                queue=[lot.id for lot in Q.ranked(db, season.id, own[0])] if own else [],
                alerts=dict(on=alerts.reaches(db, actor), link=alerts.bot_link(season.id)) if own else None,
                trades=trades.payload(db, season, own, manage=manage),
                preseason=dict(enabled=bool(policy), open=window, bands=bands, spare_top=PS.swaps(policy), offers=offers,
                               closes_at=closing.isoformat() + 'Z' if closing else None))


def star(db, season, actor, lot_id, on):
    """The owner's private shortlist. Never read by the draft engine."""
    team = _own_team(db, season, actor)
    if team is None:
        raise A.AuctionError('Only franchise owners and co-owners keep a shortlist.')
    lot = db.get(AuctionLot, lot_id)
    if lot is None or lot.season_id != season.id or not lot.player_id:
        raise A.AuctionError('That player is not in this draft.')
    query = db.query(AuctionTarget).filter_by(season_id=season.id, franchise_id=team.id, player_id=lot.player_id)
    if not on:
        query.delete(synchronize_session=False)
    elif query.first() is None:
        db.add(AuctionTarget(season_id=season.id, franchise_id=team.id, player_id=lot.player_id, player_name=lot.name))
    db.flush()
    return dict(message='Added to your shortlist.' if on else 'Removed from your shortlist.')


def queue(db, season, actor, lot_ids):
    """The owner's private pick list, in order; signed from when time runs out."""
    team = _own_team(db, season, actor)
    if team is None:
        raise A.AuctionError('Only franchise owners and co-owners keep a pick list.')
    kept = Q.save(db, season, team, lot_ids)
    return dict(message='Pick list saved.', queue=kept)
