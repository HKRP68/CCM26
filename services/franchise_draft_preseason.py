"""Single opt-in trade/retention window for performance-priced franchise drafts.

Rights are season-local and separate from sold lots. Only owners/co-owners can
exchange unsigned rights, and the receiving owner must accept. Every mutation
takes the same revision lock used by draft turns. Historical squads never move.
"""
from datetime import datetime, timedelta
from html import escape
import secrets

from services import franchise_draft_pricing as P

BANDS = ((93,96,2),(90,92,2),(86,89,2),(0,85,1))
KEY = 'preseason_v1'
OFFER_DAYS = 2
REMIND_HOURS = (24,6,1)


def settings(db, season):
    from services import franchise_draft as D
    row = D.get_draft(db,season)
    return D._loads(row.settings_json,{}).get(KEY) if row else None


def active(db,season):
    from services import franchise_draft as D
    cfg=settings(db,season)
    if not cfg or not cfg.get('open') or D.started(db,season):return False
    end=closes_at(cfg)
    # The clock decides, even before anything has settled the closing.
    return end is None or datetime.utcnow()<end


def closes_at(cfg):
    """The UTC closing time of the window, or None when it closes by hand."""
    value=(cfg or {}).get('closes_at')
    return datetime.fromisoformat(value) if value else None


def swaps(cfg):
    """Whether an unused paid place can go to a lower-rated player."""
    return (cfg or {}).get('spare_top',True) is not False


def paid_bands(cfg):
    """The bands that share their places; the free one stands alone."""
    return [band for band in cfg['bands'] if band[1]>85]


def places(cfg,ratings):
    """How many players each band may hold, given the ``ratings`` already retained.

    Paid places only move down: an unused 93–96 place may hold a 90–92 or an
    86–89 player, an unused 90–92 place an 86–89 player. So the players of a
    band and all bands above it never outnumber the places of those bands.
    """
    limits=[band[2] for band in cfg['bands']]
    paid=paid_bands(cfg)
    if not swaps(cfg):return limits
    held=[sum(lo<=r<=hi for r in ratings) for lo,hi,_most in paid]
    for i in range(len(paid)):
        limits[i]=max(0,min(sum(limit[2] for limit in paid[:j+1])-sum(held[:j+1])+held[i] for j in range(i,len(paid))))
    return limits


def set_swaps(db,season,on,*,actor=None):
    """The organiser's switch. Players already retained stay retained."""
    from services import auction_service as A,franchise_draft as D
    cfg=settings(db,season)
    if not cfg:raise A.AuctionError('Prepare Trade & Retain first.')
    if D.started(db,season):raise A.AuctionError('The draft has started; retention rules cannot change.')
    cfg['spare_top']=bool(on)
    _write(db,season,cfg)
    D._event(db,season,'fd_retention_rule','📌 <b>Retention rule changed</b>\n'
        +('A team can use an empty higher place for a lower-rated player: '
          +'; '.join(f'{lo}–{hi} for '+' or '.join(f'{a}–{b}' for a,b,_n in paid_bands(cfg)[i+1:]) for i,(lo,hi,_most) in enumerate(paid_bands(cfg)[:-1]))+'.' if on
          else 'An empty place can no longer be used for a lower-rated player. Players already retained stay.'),by_tg_id=actor)


def _write(db,season,cfg):
    from services import franchise_draft as D
    draft=D.get_draft(db,season)
    options=D._loads(draft.settings_json,{})
    options[KEY]=cfg
    options['retention_max']=sum(x[2] for x in cfg['bands'])
    draft.settings_json=D._dump(options)


def _require(db,season):
    from services import auction_service as A
    if not active(db,season):
        raise A.AuctionError('Trade and retention are closed for this draft.')
    return settings(db,season)


def _team(db,season,actor,team_id):
    from services import auction_service as A, franchise_draft as D
    from models import AuctionFranchise
    team=db.get(AuctionFranchise,int(team_id))
    if team is None or team.season_id!=season.id or actor not in D.owner_ids(team):
        raise A.AuctionError('Choose a franchise you own or co-own in this draft.')
    return team


def _lot(db,season,cfg,team,lot_id,*,retained=False):
    from services import auction_service as A
    from models import AuctionLot
    lot=db.get(AuctionLot,int(lot_id))
    if lot is None or lot.season_id!=season.id or cfg['rights'].get(str(lot.player_id))!=team.id:
        raise A.AuctionError('This previous-squad right does not belong to this franchise.')
    if retained:
        if lot.status!=A.LOT_SOLD or lot.sold_to_id!=team.id or lot.acquisition!=A.ACQ_RETAINED:
            raise A.AuctionError('This player is not retained by your franchise.')
    elif lot.status!=A.LOT_QUEUED:
        raise A.AuctionError('Only unretained previous-squad rights are available.')
    return lot


def configure(db,season,*,recent_id,overall_ids,extra_ids=(),actor=None):
    """Import only linked previous squads and explicitly selected catalogue cards.
    All prices are frozen in existing custom price storage; no catalogue writes.
    """
    from services import auction_service as A, franchise_draft as D
    from models import Player,AuctionLot,Tournament,TournamentPlayerStats
    draft=D.get_draft(db,season)
    if D.started(db,season) or settings(db,season):
        raise A.AuctionError('Configure this preset only once on an unstarted draft.')
    if not season.previous_league_id or not season.previous_season_id:
        raise A.AuctionError('Link a completed previous season and its league first.')
    teams=A.franchises(db,season.id)
    if any(t.squad_size or t.purse_remaining_lakh!=t.purse_total_lakh for t in teams):
        raise A.AuctionError('The preset requires untouched opening purses and empty squads.')
    prev=A.previous_squad_map(db,season,include_trades=False)
    if not prev or len({t.id for t in prev.values()})!=len(teams):
        raise A.AuctionError('Every franchise needs a linked previous-season squad.')
    ids=sorted(set(int(x) for x in overall_ids)|{int(recent_id)})
    tournaments=db.query(Tournament).filter(Tournament.id.in_(ids)).all()
    if len(tournaments)!=len(ids) or any(t.status!='completed' for t in tournaments):
        raise A.AuctionError('Use completed tournament IDs only.')
    recent=next(t for t in tournaments if t.id==int(recent_id))
    if recent.league_id!=season.previous_league_id:
        raise A.AuctionError('The recent tournament must belong to the linked previous league.')
    extra_ids=set(int(v) for v in extra_ids)
    allowed_ids=set(prev)|extra_ids
    existing=A.lots(db,season.id)
    if any(lot.player_id not in allowed_ids and lot.status==A.LOT_QUEUED for lot in existing):
        raise A.AuctionError("Withdraw other pool cards or explicitly select them as additions before preparing preseason.")
    eligible=db.query(Player).filter(Player.id.in_(allowed_ids),Player.is_active.is_(True),Player.is_career.is_not(True)).all()
    if not set(prev)<={p.id for p in eligible}:
        raise A.AuctionError('A previous-squad card is missing or inactive. Resolve it before import.')
    if not extra_ids<={p.id for p in eligible}:
        raise A.AuctionError('A requested addition is missing, inactive or a career card.')
    for lot in existing:
        if lot.player_id in allowed_ids and lot.status==A.LOT_UNSOLD:lot.status=A.LOT_QUEUED
    A.add_players_to_pool(db,season,eligible)
    if not season.role_minimums_json:
        A.set_role_rules(db,season,{'Batsman':4,'Bowler':4,'All-rounder':2,'Wicket Keeper':2},A.role_maximums(season))
    if not season.rating_rules_json:
        A.set_rating_rules(db,season,[{'max_rating':83,'min_players':4}])
    db.flush()
    lots=A.lots(db,season.id)
    if any(l.status not in (A.LOT_QUEUED,A.LOT_UNSOLD) for l in lots):
        raise A.AuctionError('All imported cards must still be unsigned.')
    cfg=dict(open=True,bands=[list(x) for x in BANDS],rights={str(k):v.id for k,v in prev.items()},
             recent_id=int(recent_id),overall_ids=ids)
    _write(db,season,cfg)
    price_pool(db,season,actor=actor)
    D._event(db,season,'fd_preseason_setup','Trade and retention window prepared; previous squads imported as rights, not signings.',by_tg_id=actor)


def _quotes(db,cfg,cards):
    """``{player_id: (quote, has played)}`` for ``(player_id, rating, role)`` cards."""
    from models import TournamentPlayerStats as T
    totals={};recent={}
    ids=[player_id for player_id,_rating,_role in cards]
    if ids:
        for row in db.query(T).filter(T.tournament_id.in_(cfg['overall_ids']),T.player_id.in_(ids)).all():
            totals.setdefault(row.player_id,[]).append(row)
            if row.tournament_id==cfg['recent_id']:
                recent.setdefault(row.player_id,[]).append(row)
    return {player_id:(P.quote(rating,role,P.aggregate(recent.get(player_id,[])),P.aggregate(totals.get(player_id,[]))),
                       player_id in totals) for player_id,rating,role in cards}


def _quote_lots(db,season,cfg,lots):
    from services import franchise_draft as D
    draft=D.get_draft(db,season)
    custom=D._loads(draft.custom_prices_json,{})
    details=dict(cfg.get('valuations',{}))
    quotes=_quotes(db,cfg,[(lot.player_id,lot.rating,lot.category) for lot in lots])
    for lot in lots:
        quote,played=quotes[lot.player_id]
        # Without any match on record the rating price applies unchanged.
        if played:custom[str(lot.id)]=quote['price_lakh']
        else:custom.pop(str(lot.id),None)
        details[str(lot.id)]=quote
    draft.custom_prices_json=D._dump(custom)
    cfg['valuations']=details
    _write(db,season,cfg)


def price_cards(db,season,lots):
    """Performance-price cards that joined the pool after the window was set up."""
    cfg=settings(db,season)
    if cfg and lots:_quote_lots(db,season,cfg,lots)
    db.flush()


def card_prices(db,season,cards):
    """What ``(player_id, rating, role)`` cards would cost in this draft."""
    from services import franchise_draft as D
    ratings=D._loads(D.get_draft(db,season).rating_prices_json,{})
    cfg=settings(db,season)
    quotes=_quotes(db,cfg,cards) if cfg else {}
    result={}
    for player_id,rating,_role in cards:
        quote,played=quotes.get(player_id,(None,False))
        price=quote['price_lakh'] if played else ratings.get(str(rating))
        result[player_id]=int(price) if price is not None else None
    return result


def price_pool(db,season,*,actor=None):
    """Re-price only queued cards against the preset's completed seasons."""
    from services import auction_service as A, franchise_draft as D
    cfg=_require(db,season)
    draft=D.get_draft(db,season)
    lots=A.lots(db,season.id)
    _quote_lots(db,season,cfg,[lot for lot in lots if lot.status==A.LOT_QUEUED])
    draft.rating_prices_json=D._dump({str(r):P.base_price(r) for r in sorted(set(range(1,101))|{lot.rating for lot in lots})})
    db.flush()
    D._event(db,season,'fd_perf_prices','Performance prices updated for unsigned cards (70% previous season, 30% overall).',by_tg_id=actor)


def retention_quote(db,season,team,lot):
    from services import auction_service as A,franchise_draft as D
    cfg=_require(db,season)
    _lot(db,season,cfg,team,lot.id)
    index=next((i for i,x in enumerate(cfg['bands']) if x[0]<=lot.rating<=x[1]),None)
    if index is None:
        raise A.AuctionError('This rating is not eligible for retention.')
    band=cfg['bands'][index]
    ratings=[p.rating for p in A.retained(db,team.id)]
    limit=places(cfg,ratings)[index]
    if len(ratings)>=sum(x[2] for x in cfg['bands']) or sum(band[0]<=r<=band[1] for r in ratings)>=limit:
        if limit<band[2]:
            raise A.AuctionError(f'Places for {band[0]}–{band[1]} players are used by lower-rated players. Release one of those first.')
        raise A.AuctionError('This retention rating band is full.')
    return 0 if band[1]<=85 else D.price_for(db,season,lot)


def retain(db,season,team,lot,*,actor):
    from services import auction_service as A,franchise_draft as D
    from models import Player
    draft=D.get_draft(db,season)
    price=retention_quote(db,season,team,lot)
    minimum=D._validate_pick(db,season,team,lot,price)
    D._invariants(season,draft)
    season.min_base_price_lakh=minimum
    drop_impossible_offers(db,season,moved=(lot.id,))
    signed=A._sign_before_auction(db,season,team,db.get(Player,lot.player_id),price,
        kind=A.ACQ_RETAINED,counter='retained_count',ledger_kind=A.LEDGER_RETENTION,
        verb='retain',note='Performance-priced draft retention',event_kind='fd_retained',
        mark='🔒',word='retained',by_tg_id=actor,quiet=True)
    team.draft_picks_total=draft.rounds-team.retained_count
    D._event(db,season,'fd_retained',f'{escape(team.name)} retained {escape(signed.name)} · {D._money(season,price)}.',by_tg_id=actor,lot=signed,franchise=team)
    return signed


def keep_plan(db,season,actor,team_id,lot_ids):
    """Retain a whole plan together: every player signs, or none does.

    Each signing runs the same checks as a single retention, in rating order,
    so the purse, squad and band rules see the players before it.
    """
    from services import auction_service as A,franchise_draft as D
    from models import AuctionLot
    team=_team(db,season,actor,team_id)
    lots=[_lot(db,season,_require(db,season),team,lot_id) for lot_id in dict.fromkeys(lot_ids)]
    if not lots:raise A.AuctionError('Choose at least one player to retain.')
    signed=[]
    for lot in sorted(lots,key=lambda row:(-int(row.rating or 0),row.id)):
        name=lot.name
        try:signed.append(retain(db,season,team,db.get(AuctionLot,lot.id),actor=actor))
        except A.AuctionError as exc:raise A.AuctionError(f'{name}: {exc}') from exc
    return team,signed


def release(db,season,team,lot,*,actor):
    from services import auction_service as A,franchise_draft as D
    _lot(db,season,_require(db,season),team,lot.id,retained=True)
    amount=int(lot.sold_price_lakh)
    team.purse_remaining_lakh+=amount
    team.squad_size-=1;team.retained_count-=1
    team.draft_picks_total=D.get_draft(db,season).rounds-team.retained_count
    A._ledger(db,team,A.LEDGER_REFUND,amount,lot=lot,note='Reversed draft retention',by_tg_id=actor)
    lot.status=A.LOT_QUEUED;lot.acquisition=A.ACQ_AUCTION
    lot.sold_to_id=lot.sold_price_lakh=lot.sold_at=None
    db.flush()
    D._event(db,season,'fd_unretained',f'{escape(team.name)} released {escape(lot.name)} · {D._money(season,amount)} refunded.',by_tg_id=actor,lot=lot,franchise=team)


def close(db,season,*,actor,automatic=False,quiet=False):
    from services import auction_service as A,franchise_draft as D
    cfg=settings(db,season) if automatic else _require(db,season)
    cfg['open']=False
    _write(db,season,cfg)
    for row,_data in pending_offers(db,season):row.status='cancelled'
    D._event(db,season,'fd_preseason_closed','🔒 <b>Trade &amp; Retain is closed</b>\n'
        +('The closing time has passed. ' if automatic else '')
        +'All unsigned players are now in the draft pool.',by_tg_id=actor,metadata={'silent':True} if quiet else None)


def ist(moment):
    from utils.tournament_time import format_ist
    return format_ist(moment,'%a %d %b, %I:%M %p')


def set_deadline(db,season,moment,*,actor=None,now=None):
    """Set, move or clear the closing time. A new time reopens a closed window."""
    from services import auction_service as A,franchise_draft as D
    now=now or datetime.utcnow()
    cfg=settings(db,season)
    if not cfg:raise A.AuctionError('Prepare Trade & Retain first, then set its closing time.')
    if D.started(db,season):raise A.AuctionError('The draft has started, so Trade & Retain stays closed.')
    from services.franchise_draft_launch import refuse_while_counting
    refuse_while_counting(db,season)
    was_open=active(db,season)
    if moment is None:
        if not was_open:raise A.AuctionError('Trade & Retain is already closed. Choose a new closing time to open it again.')
        if not cfg.get('closes_at'):raise A.AuctionError('No closing time is set.')
        cfg.pop('closes_at');cfg.pop('reminders',None)
        _write(db,season,cfg)
        D._event(db,season,'fd_preseason_deadline','⏰ <b>The Trade &amp; Retain closing time was removed</b>\n'
            'It stays open until the organiser closes it.',by_tg_id=actor)
        return
    if not timedelta(minutes=10)<=moment-now<=timedelta(days=60):
        raise A.AuctionError('Choose a closing time from 10 minutes to 60 days from now. Times are in IST.')
    cfg['open']=True
    cfg['closes_at']=moment.isoformat()
    # A reminder that would follow this very announcement is not sent.
    cfg['reminders']={str(h):'' for h in REMIND_HOURS if moment-now<timedelta(hours=h,minutes=30)}
    _write(db,season,cfg)
    title='Trade &amp; Retain closes' if was_open else 'Trade &amp; Retain is open again. It closes'
    D._event(db,season,'fd_preseason_deadline',f'⏰ <b>{title} {ist(moment)}</b>\n'
        'Retain and trade before then. It closes by itself, and every unsigned player goes to the draft pool.',by_tg_id=actor)


def without_retentions(db,season):
    """Teams that hold previous players and have not retained any of them."""
    from services import auction_service as A
    cfg=settings(db,season) or {}
    holders=set(cfg.get('rights',{}).values())
    return [t for t in A.franchises(db,season.id) if t.id in holders and not t.retained_count]


def settle(db,season,now=None):
    """Close the window when its time comes, and remind before that.

    Driven by the bot's clock and by every page visit, so the window closes on
    time even while the bot is restarting. Each reminder is stored once.
    """
    from services import auction_service as A,franchise_draft as D
    now=now or datetime.utcnow()
    def due():
        cfg=settings(db,season)
        end=closes_at(cfg)
        if end is None or not cfg.get('open') or D.started(db,season):return None,None,[]
        missed=[h for h in REMIND_HOURS if end-now<=timedelta(hours=h) and str(h) not in cfg.get('reminders',{})]
        return cfg,end,missed
    cfg,end,missed=due()
    if cfg is None or (now<end and not missed):return
    try:D._claim(db,season)
    except A.AuctionError:return  # Somebody else changed the draft; the next look settles it.
    cfg,end,missed=due()
    if cfg is None:return
    if now>=end:return close(db,season,actor=None,automatic=True)
    if not missed:return
    hours=min(missed)
    # After a long outage only the latest reminder still says something true.
    cfg['reminders']={**cfg.get('reminders',{}),**{str(h):now.isoformat() if h==hours else '' for h in missed}}
    _write(db,season,cfg)
    waiting=without_retentions(db,season)
    if waiting:
        lines='\n'.join(f'• <b>{escape(t.name)}</b> {owner_tags(db,t)}' for t in waiting)
        D._event(db,season,'fd_preseason_reminder',
            f'⏰ <b>Trade &amp; Retain closes in {hours} {"hour" if hours==1 else "hours"}</b>\n{ist(end)}\n\n'
            f'These teams have not retained anyone yet:\n{lines}\n\n'
            'If you want nobody back, you do not need to do anything.')


def rights_lots(db,season,team_id=None):
    """Previous-squad cards by their current right holder, best rated first."""
    from services import auction_service as A
    cfg=settings(db,season)
    if not cfg:return []
    rows=[(cfg['rights'].get(str(lot.player_id)),lot) for lot in A.lots(db,season.id)]
    rows=[(holder,lot) for holder,lot in rows if holder is not None and (team_id is None or holder==team_id)]
    return [lot for _,lot in sorted(rows,key=lambda row:(-int(row[1].rating or 0),row[1].name))]


def tradeable(db,season,team_id):
    """The rights this franchise can still exchange: not signed or withdrawn."""
    from services import auction_service as A
    return [lot for lot in rights_lots(db,season,team_id) if lot.status==A.LOT_QUEUED]


def pending_offers(db,season):
    """``[(row, payload)]`` for every unanswered, unexpired rights offer."""
    from services import franchise_draft as D
    from models import FranchiseDraftAction
    fresh=datetime.utcnow()-timedelta(days=OFFER_DAYS)
    rows=(db.query(FranchiseDraftAction).filter(FranchiseDraftAction.season_id==season.id,
            FranchiseDraftAction.kind=='fd_rights_trade',FranchiseDraftAction.status=='pending',
            FranchiseDraftAction.created_at>=fresh).order_by(FranchiseDraftAction.created_at,FranchiseDraftAction.token).all())
    return [(row,D._loads(row.payload_json,{})) for row in rows]


def drop_impossible_offers(db,season,*,moved,keep=None):
    """Withdraw waiting offers for a card that was just retained or traded."""
    moved=set(moved);dropped=0
    for row,data in pending_offers(db,season):
        if row.token!=keep and moved&{data.get('out'),data.get('incoming')}:
            row.status='cancelled';dropped+=1
    db.flush()
    return dropped


def owner_tags(db,team):
    from services import auction_service as A, franchise_draft as D
    owner=int(team.owner_tg_id or 0)
    return ' '.join(A.person_tag(db,uid,(team.owner_name or team.name) if uid==owner else 'co-owner')
                    for uid in D.owner_ids(team) if uid>0)


def card_text(db,season,lot):
    from services import franchise_draft as D
    return f'<b>{escape(lot.name)}</b> · {lot.rating} OVR · {escape(lot.category)} · {D._money(season,D.price_for(db,season,lot))}'


def offer_html(db,season,data):
    """What moves, both prices and the difference. No trade cash is charged."""
    from services import franchise_draft as D
    from models import AuctionLot,AuctionFranchise
    a,b=(db.get(AuctionFranchise,data[key]) for key in ('a','b'))
    out,inc=(db.get(AuctionLot,data[key]) for key in ('out','incoming'))
    if None in (a,b,out,inc):return 'One side of this offer is no longer in the draft.'
    gap=D.price_for(db,season,inc)-D.price_for(db,season,out)
    line=('Both players have the same price.' if not gap else
          f'{escape((b if gap>0 else a).name)} give up the higher-priced player, by {D._money(season,abs(gap))}.')
    return (f'📤 <b>{escape(a.name)}</b> send\n{card_text(db,season,out)}\n\n'
            f'📥 <b>{escape(b.name)}</b> send\n{card_text(db,season,inc)}\n\n⚖️ {line}')


def offer(db,season,actor,team_id,other_id,out_id,in_id):
    from services import auction_service as A,franchise_draft as D
    from models import FranchiseDraftAction,AuctionFranchise
    cfg=_require(db,season)
    team=_team(db,season,actor,team_id)
    other=db.get(AuctionFranchise,int(other_id))
    if other is None or other.season_id!=season.id or other.id==team.id:
        raise A.AuctionError('Choose another franchise in this draft.')
    outgoing=_lot(db,season,cfg,team,out_id);incoming=_lot(db,season,cfg,other,in_id)
    for _row,data in pending_offers(db,season):
        if {data['out'],data['incoming']}=={outgoing.id,incoming.id}:
            raise A.AuctionError('This exact swap is already waiting for an answer.')
    data=dict(a=team.id,b=other.id,out=outgoing.id,incoming=incoming.id)
    row=FranchiseDraftAction(token=secrets.token_hex(12),season_id=season.id,actor_tg_id=actor,
        revision=D.get_draft(db,season).revision,kind='fd_rights_trade',status='pending',
        payload_json=D._dump(data),
        preview_json='{}',created_at=datetime.utcnow())
    db.add(row);db.flush()
    # The durable event queue tells the other side in the draft group, whether
    # the offer came from Telegram, the Draft Room or the website.
    D._event(db,season,'fd_rights_offer',
        f'🔁 <b>{escape(team.name)} offer {escape(other.name)} a trade</b>\n{owner_tags(db,other)}\n\n{offer_html(db,season,data)}\n\n'
        f'<i>Only {escape(other.name)} can accept. Open for {OFFER_DAYS} days, or until Trade &amp; Retain closes.</i>',
        by_tg_id=actor,franchise=team,metadata={'trade_token':row.token})
    return row


def answer_trade(db,season,actor,token,accept):
    from services import auction_service as A,franchise_draft as D
    from models import FranchiseDraftAction,AuctionFranchise
    cfg=_require(db,season)
    row=db.get(FranchiseDraftAction,token)
    if row is None or row.season_id!=season.id or row.kind!='fd_rights_trade' or row.status!='pending':
        raise A.AuctionError('Trade offer no longer exists.')
    data=D._loads(row.payload_json,{})
    if not accept and actor==row.actor_tg_id:
        _team(db,season,actor,data['a'])
    else:
        _team(db,season,actor,data['b'])
        if actor==row.actor_tg_id:
            raise A.AuctionError('A different receiving owner/co-owner must approve the trade.')
    if datetime.utcnow()-row.created_at>timedelta(days=OFFER_DAYS):
        raise A.AuctionError('Trade expired; create a fresh offer.')
    ta=db.get(AuctionFranchise,data['a']);tb=db.get(AuctionFranchise,data['b'])
    if accept:
        _team(db,season,row.actor_tg_id,data['a'])
        out=_lot(db,season,cfg,ta,data['out'])
        inc=_lot(db,season,cfg,tb,data['incoming'])
        cfg['rights'][str(out.player_id)]=tb.id;cfg['rights'][str(inc.player_id)]=ta.id
        # Preserve the original S6 holder in previous_franchise_id; rights in
        # settings are authoritative for this draft only.
        _write(db,season,cfg)
        drop_impossible_offers(db,season,moved=(out.id,inc.id),keep=row.token)
        D._event(db,season,'fd_rights_trade',f'🤝 {escape(ta.name)} and {escape(tb.name)} exchanged {escape(out.name)} ↔ {escape(inc.name)}.',by_tg_id=actor,
                 metadata={'trade':dict(a=ta.id,b=tb.id,out=out.id,incoming=inc.id)})
    else:
        by=ta if actor in D.owner_ids(ta) else tb
        D._event(db,season,'fd_rights_declined',f'❌ {escape(by.name)} {"withdrew" if by is ta else "declined"} the trade offer between {escape(ta.name)} and {escape(tb.name)}.',by_tg_id=actor,franchise=by)
    row.status='applied' if accept else 'cancelled'
    db.flush()
    return row


def view(db,season,actor,manage=False):
    from services import auction_service as A,franchise_draft as D
    cfg=settings(db,season)
    if not cfg:return None
    teams=A.franchises(db,season.id)
    own=[t.id for t in teams if actor in D.owner_ids(t)]
    rows=[]
    for lot in A.lots(db,season.id):
        holder=cfg['rights'].get(str(lot.player_id))
        if holder is None:continue
        row=dict(id=lot.id,name=lot.name,rating=lot.rating,role=lot.category,version=lot.version,
                 team_id=holder,status=lot.status,retained=lot.acquisition==A.ACQ_RETAINED and lot.status==A.LOT_SOLD,
                 price_lakh=D.price_for(db,season,lot),
                 retention_lakh=0 if lot.rating<=85 else D.price_for(db,season,lot))
        rows.append(row)
    offers=[]
    if active(db,season):
        for row,v in pending_offers(db,season):
            if v['a'] in own or v['b'] in own or manage:
                offers.append(dict(token=row.token,**v,can_accept=v['b'] in own and actor!=row.actor_tg_id,
                                   can_cancel=v['a'] in own or v['b'] in own))
    available=D._available(db,season)
    required=sum(D._required_slots(db,season,t) for t in teams)
    low_prices=sorted(D.price_for(db,season,p) for p in available)
    window=active(db,season)
    end=closes_at(cfg)
    return dict(open=window,closes_at=end.isoformat()+'Z' if end and window else None,can_set_closing=not D.started(db,season),
                waiting=[t.id for t in without_retentions(db,season)],bands=cfg['bands'],spare_top=swaps(cfg),own=own,
                budget=dict(required=required,available=len(low_prices),minimum_lakh=sum(low_prices[:required]) if len(low_prices)>=required else None,purse_lakh=sum(t.purse_remaining_lakh for t in teams)),
                players=rows,offers=offers,valuations=cfg.get('valuations',{}),
                purses={str(t.id):t.purse_remaining_lakh for t in teams})
