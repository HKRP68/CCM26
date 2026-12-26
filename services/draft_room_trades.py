"""Trades of signed players in the Draft Room, from a draft's first turn on.

The rules, the money and the approval are ``services/auction_trade_service.py``,
the engine behind ``/atrade``. This module says what one person may see of it,
and applies a whole offer in one request: the page builds it before sending.
"""
from html import escape
import json
import zlib

from sqlalchemy import func, or_

from models import AuctionTrade, AuctionTradeBlock
from services import auction_service as A, auction_trade_service as T, franchise_draft as D
from services.auction_webapp import AccessError, integer, boolean, plain, stamp

LOG = 30


def mark(db, season):
    """Changes with every trade, rule and trade block entry of the season."""
    last, count = db.query(func.max(AuctionTrade.updated_at), func.count(AuctionTrade.id)).filter_by(season_id=season.id).one()
    block, listed = db.query(func.max(AuctionTradeBlock.id), func.count(AuctionTradeBlock.id)).filter_by(season_id=season.id).one()
    rules = zlib.crc32(f'{season.trade_rules_json}{season.trade_deadline_at}{season.trade_deadline_matches}'.encode())
    return f'{stamp(last)}-{count}-{block or 0}-{listed}-{season.trades_open}-{rules}'


def _snap(trade):
    try:
        return json.loads(trade.snapshot_json or '{}') or {}
    except (TypeError, ValueError):
        return {}


def payload(db, season, own, *, manage=False):
    """None before the draft starts: previous-squad rights have their own window."""
    if season.status == A.STATUS_SETUP:
        return None
    rules = T.trade_rules(season)
    try:
        phase, closed = T.require_window(db, season), None
    except A.AuctionError as exc:
        phase, closed = None, plain(str(exc))
    offers = []
    live = db.query(AuctionTrade).filter(AuctionTrade.season_id == season.id,
                                         AuctionTrade.status.in_((T.STATUS_OFFERED, T.STATUS_PENDING)))
    for trade in live.order_by(AuctionTrade.id.desc()):
        a_mine, b_mine = trade.team_a_id in own, trade.team_b_id in own
        if T.is_expired(trade) or not (a_mine or b_mine or manage):
            continue
        waiting = trade.status == T.STATUS_OFFERED
        offers.append(dict(id=trade.id, version=stamp(trade.updated_at), status=trade.status, a=trade.team_a_id, b=trade.team_b_id,
                           give=T.selection(trade, 'a'), get=T.selection(trade, 'b'), cash=trade.cash_lakh or 0, note=trade.note or '',
                           expires=stamp(trade.expires_at), counter=trade.parent_trade_id,
                           can_answer=waiting and b_mine, can_cancel=waiting and a_mine, can_approve=not waiting and manage))
    log = []
    for trade in T.completed_trades(db, season, limit=LOG):
        snap = _snap(trade)
        log.append(dict(id=trade.id, version=stamp(trade.updated_at), a=trade.team_a_id, b=trade.team_b_id, cash=snap.get('cash') or 0,
                        give=[row['name'] for row in snap.get('a', [])], get=[row['name'] for row in snap.get('b', [])],
                        at=stamp(trade.completed_at), undone=trade.status == T.STATUS_REVERSED, can_undo=manage and trade.status == T.STATUS_COMPLETED))
    moved = sorted(T.traded_lot_ids(db, season.id, phase)) if phase else []
    block = [dict(lot=row.lot_id, note=row.asking_note or '') for row, _lot, _team in T.block_list(db, season)]
    return dict(open=phase is not None, label=T.phase_label(season, phase) if phase else '', closed=closed, moved=moved,
                players=rules['max_players_per_side'], cash=rules['allow_cash'], max_cash=rules['max_cash_lakh'],
                approval=rules['require_approval'], offers=offers, log=log, block=block)


def _locked(db, season, data):
    """The trade as it is now. Two answers at once must never both count."""
    number = integer(data.get('trade_id'), 'Trade', 1)
    db.query(AuctionTrade).filter_by(id=number, season_id=season.id).update(
        {AuctionTrade.updated_at: AuctionTrade.updated_at}, synchronize_session=False)
    db.expire_all()
    trade = db.get(AuctionTrade, number)
    if trade is None or trade.season_id != season.id:
        raise A.AuctionError('That trade is not in this draft.')
    if data.get('version') != stamp(trade.updated_at):
        raise A.AuctionError('This trade has changed. Read it again before you answer.')
    return trade


def _mine(db, season, actor, team_id=None):
    team = next((t for t in A.franchises(db, season.id) if T.may_trade_for(season, t, actor) and team_id in (None, t.id)), None)
    if team is None:
        raise AccessError('Only the owner or a co-owner can trade for this franchise.')
    return team


def _tell(db, season, trade, kind, html, actor):
    """The draft group hears of it, with buttons while the offer waits."""
    D._event(db, season, kind, html, by_tg_id=actor, metadata={'atrade_id': trade.id})


def _ids(data, key):
    raw = data.get(key) or []
    if not isinstance(raw, list) or len(raw) > 6:
        raise A.AuctionError('A side may put in at most 6 players.')
    return list(dict.fromkeys(integer(value, 'Player', 1) for value in raw))


def _offer(db, season, actor, data):
    from services.franchise_draft_preseason import owner_tags
    give, get = _ids(data, 'give'), _ids(data, 'get')
    cash, note = integer(data.get('cash_lakh') or 0, 'Cash', -10_000_000, 10_000_000), str(data.get('note') or '')[:200]
    if data.get('trade_id'):
        answered = _locked(db, season, data)
        me = _mine(db, season, actor, answered.team_b_id)
        _free(db, season, me)
        trade = T.counter(db, answered, by_tg_id=actor)
    else:
        other_id = integer(data.get('other_id'), 'Franchise', 1)
        other = next((t for t in A.franchises(db, season.id) if t.id == other_id), None)
        if other is None:
            raise A.AuctionError('That franchise is not in this draft.')
        me = _mine(db, season, actor, integer(data['team_id'], 'Franchise', 1) if data.get('team_id') else None)
        _free(db, season, me)
        trade = T.open_trade(db, season, me, other, by_tg_id=actor, chat_id=season.chat_id)
    T.set_selection(trade, 'a', [])
    T.set_selection(trade, 'b', [])
    T.set_cash(db, trade, cash)
    T.set_note(db, trade, note)
    for side, chosen in (('a', give), ('b', get)):
        for lot_id in chosen:
            if T.toggle_lot(db, trade, lot_id)[0] != side:
                raise A.AuctionError('A player in this offer has changed squads. Choose again.')
    T.send_offer(db, trade, by_tg_id=actor)
    other = T.team_on(db, trade, 'b')
    _tell(db, season, trade, 'fd_trade_offer', f'📨 {owner_tags(db, other)}\n<b>{escape(me.name)}</b> sent <b>{escape(other.name)}</b> '
          f'a {"counter-offer" if trade.parent_trade_id else "trade offer"}.\n\n' + T.render_offer(db, season, trade), actor)
    return dict(message=f'Offer sent to {other.name}.')


def _free(db, season, team):
    """A half-built Telegram offer gives way to the one sent from here."""
    for trade in db.query(AuctionTrade).filter_by(season_id=season.id, team_a_id=team.id, status=T.STATUS_BUILDING).all():
        T.cancel(db, trade)


def _answer(db, season, actor, data):
    trade, answer = _locked(db, season, data), data.get('answer')
    if answer not in ('accept', 'reject', 'cancel'):
        raise A.AuctionError('Choose an answer to this trade.')
    me = _mine(db, season, actor, trade.team_a_id if answer == 'cancel' else trade.team_b_id)
    if answer == 'accept':
        T.accept(db, trade, by_tg_id=actor)
        return dict(message='Accepted. A Draft Admin approves it next.' if trade.status == T.STATUS_PENDING else 'Trade completed.')
    if answer == 'cancel' and trade.status != T.STATUS_OFFERED:
        raise A.AuctionError('Both sides agreed this trade. Only a Draft Admin can stop it now.')
    (T.reject if answer == 'reject' else T.cancel)(db, trade, by_tg_id=actor)
    other = T.team_on(db, trade, 'a' if answer == 'reject' else 'b')
    _tell(db, season, trade, 'fd_trade_answer', f'❌ <b>{escape(me.name)}</b> {"rejected" if answer == "reject" else "withdrew"} trade #{trade.id} '
          f'{"from" if answer == "reject" else "to"} <b>{escape(other.name)}</b>.', actor)
    return dict(message='Offer rejected.' if answer == 'reject' else 'Offer withdrawn.')


def _decide(db, season, actor, data):
    if not T.is_trade_manager(db, actor, season):
        raise AccessError('Only a Draft Admin can decide this.')
    trade, answer = _locked(db, season, data), data.get('answer')
    if answer == 'approve':
        T.approve(db, trade, by_tg_id=actor)
        return dict(message=f'Trade #{trade.id} approved and done.')
    if answer == 'veto':
        T.veto(db, trade, by_tg_id=actor, reason=str(data.get('note') or ''))
        return dict(message=f'Trade #{trade.id} vetoed.')
    if answer == 'undo':
        T.reverse(db, trade, by_tg_id=actor)
        return dict(message=f'Trade #{trade.id} undone. Players and money are back.')
    raise A.AuctionError('Choose what to do with this trade.')


def _block(db, season, actor, data):
    from models import AuctionLot
    lot = db.get(AuctionLot, integer(data.get('lot_id'), 'Player', 1))
    if lot is None or lot.season_id != season.id or not lot.sold_to_id:
        raise A.AuctionError('That player is not on a squad.')
    team = _mine(db, season, actor, lot.sold_to_id)
    if boolean(data.get('on'), 'Trade block'):
        T.block_add(db, season, team, lot, note=str(data.get('note') or ''), by_tg_id=actor)
        return dict(message=f'{lot.name} is on the trade block. Every team can see it.')
    T.block_remove(db, season, team, lot)
    return dict(message=f'{lot.name} is off the trade block.')


ACTIONS = {'trade_offer': _offer, 'trade_answer': _answer, 'trade_decide': _decide, 'trade_block': _block}


def perform(db, season, actor, data):
    if season.status == A.STATUS_SETUP:
        raise A.AuctionError(T.DRAFT_NOT_STARTED)
    return ACTIONS[data['action']](db, season, actor, data)
