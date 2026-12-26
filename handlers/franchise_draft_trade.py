"""``/atrade`` inside a Franchise Draft's Trade & Retain window.

A draft has no signed squads before it starts, so the auction trade engine
(``services/auction_trade_service.py``) takes over from the first turn. What owners swap here
are unsigned previous-squad rights, one for one, with the draft price shown on
both. ``services/franchise_draft_preseason.py`` owns every rule; this module
only draws the picker and reads the buttons.

Buttons (all under the shared ``fd_`` prefix, checked on every press):

* ``fd_t_v_<actor>_<season>_<other>_<side>_<out>_<in>_<page>``: the picker.
  Nothing is stored until the offer is sent, so the button carries the choice.
* ``fd_t_s_<actor>_<season>_<other>_<out>_<in>``: send the offer.
* ``fd_t_y_<token>`` / ``fd_t_n_<token>``: the other side's answer.
"""
import html
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from models import AuctionLot, FranchiseDraftAction
from services import auction_service as A, franchise_draft as D
from services import franchise_draft_preseason as PS

PREFIX = 'fd_t_'
PAGE = 8


def _e(value):
    return html.escape(str(value if value is not None else ''))


def _short(name, limit=17):
    return name if len(name) <= limit else name[:limit - 1] + '…'


def handles(db, season):
    """A draft that has not started trades here. From its first turn the signed
    squads trade through the full engine: cash, several players, approval."""
    return (season is not None and season.status == A.STATUS_SETUP and D.get_draft(db, season) is not None
            and not D.started(db, season))


def closed_reason(db, season):
    if D.started(db, season):
        return ('The draft has started, so previous-squad trades are over. '
                'Trade signed players with /atrade and the franchise.')
    if PS.settings(db, season) is None:
        return ('Trade & Retain has not been set up for this draft yet. A Draft Admin opens it in '
                'Franchise Draft → Trade & Retain → Prepare performance-priced draft. '
                '/atradewindow does not control draft trades.')
    return ('Trade & Retain is closed for this draft. Unsigned players are now in the draft pool.')


def open_line(db, season):
    end = PS.closes_at(PS.settings(db, season))
    return '🔓 Trade &amp; Retain is open' + (f' until {PS.ist(end)}.' if end else '.')


def _require_open(db, season):
    if not PS.active(db, season):
        raise A.AuctionError(closed_reason(db, season))


def _mine(db, season, actor, *, not_team=None):
    own = [t for t in A.franchises(db, season.id) if actor in D.owner_ids(t) and t.id != not_team]
    if not own and not_team and any(actor in D.owner_ids(t) for t in A.franchises(db, season.id) if t.id == not_team):
        raise A.AuctionError('That is your own franchise. Send /atrade with the other franchise, or just /atrade to choose one.')
    if not own:
        raise A.AuctionError('Only a franchise owner or co-owner can trade in this draft.')
    return own[0]


def _packet(season, text, rows=None):
    return dict(text=text, markup=InlineKeyboardMarkup(rows) if rows else None, sid=season.id)


def _view(actor, season, other, side='a', out=0, inc=0, page=0):
    return f'{PREFIX}v_{actor}_{season.id}_{other}_{side}_{out}_{inc}_{page}'


def answer_keyboard(token):
    return InlineKeyboardMarkup([[InlineKeyboardButton('✅ Accept trade', callback_data=f'{PREFIX}y_{token}'),
                                  InlineKeyboardButton('❌ Decline / withdraw', callback_data=f'{PREFIX}n_{token}')]])


def overview(db, season, actor):
    """Bare ``/atrade``: your previous squad with prices, and who to trade with."""
    _require_open(db, season)
    team = _mine(db, season, actor)
    lines = [f'🔁 <b>{_e(team.name)}: your previous squad</b>',
             f'💰 Purse {D._money(season, team.purse_remaining_lakh)} · 🔓 Trade &amp; Retain is open', '']
    rights = PS.rights_lots(db, season, team.id)
    for lot in rights:
        mark = '🔒' if lot.status == A.LOT_SOLD else '▫️' if lot.status == A.LOT_QUEUED else '🚫'
        lines.append(f'{mark} {PS.card_text(db, season, lot)}')
    if not rights:
        lines.append('<i>No previous-squad rights are left here.</i>')
    lines += ['', '🔒 retained · ▫️ can be traded or retained',
              '<i>Swaps are one player for one player. Prices stay with the players; no trade cash is charged.</i>',
              '<b>Choose a franchise to trade with</b>']
    buttons = [InlineKeyboardButton(_short(other.name, 22), callback_data=_view(actor, season, other.id))
               for other in A.franchises(db, season.id) if other.id != team.id]
    return _packet(season, '\n'.join(lines), [buttons[i:i + 2] for i in range(0, len(buttons), 2)])


def picker(db, season, actor, other, side='a', out=0, inc=0, page=0):
    _require_open(db, season)
    team = _mine(db, season, actor, not_team=other.id)
    out_lots, in_lots = PS.tradeable(db, season, team.id), PS.tradeable(db, season, other.id)
    outgoing = next((lot for lot in out_lots if lot.id == out), None)
    incoming = next((lot for lot in in_lots if lot.id == inc), None)
    out, inc = (outgoing.id if outgoing else 0), (incoming.id if incoming else 0)
    line = lambda lot: PS.card_text(db, season, lot) if lot else '<i>not chosen yet</i>'
    text = (f'🔁 <b>{_e(team.name)} ⇄ {_e(other.name)}</b>\n'
            f'📤 You send: {line(outgoing)}\n📥 You get: {line(incoming)}\n\n')
    if outgoing and incoming:
        gap = D.price_for(db, season, incoming) - D.price_for(db, season, outgoing)
        text += (f'⚖️ You get the {"higher" if gap > 0 else "lower"}-priced player, by {D._money(season, abs(gap))}.\n'
                 if gap else '⚖️ Both players have the same price.\n')
        text += 'Tap <b>Send offer</b> and their owner is asked in the draft group.'
    else:
        text += f'Pick from <b>{_e((team if side == "a" else other).name)}</b> below. Each button shows rating and price.'
    lots = out_lots if side == 'a' else in_lots
    pages = max(1, (len(lots) + PAGE - 1) // PAGE)
    page = max(0, min(int(page), pages - 1))
    rows, chosen = [], out if side == 'a' else inc
    for lot in lots[page * PAGE:(page + 1) * PAGE]:
        price = D._money(season, D.price_for(db, season, lot))
        # Choosing your own player moves on to their squad, and back if needed.
        target = (_view(actor, season, other.id, 'b' if not inc else 'a', lot.id, inc, 0 if not inc else page)
                  if side == 'a' else
                  _view(actor, season, other.id, 'a' if not out else 'b', out, lot.id, 0 if not out else page))
        rows.append([InlineKeyboardButton(f'{"✅ " if lot.id == chosen else ""}{_short(lot.name, 22)} · {lot.rating} · {price}',
                                          callback_data=target)])
    if not lots:
        rows.append([InlineKeyboardButton('No unsigned players here', callback_data=_view(actor, season, other.id, side, out, inc))])
    if pages > 1:
        rows.append([InlineKeyboardButton('◀', callback_data=_view(actor, season, other.id, side, out, inc, (page - 1) % pages)),
                     InlineKeyboardButton(f'Page {page + 1}/{pages}', callback_data=_view(actor, season, other.id, side, out, inc, page)),
                     InlineKeyboardButton('▶', callback_data=_view(actor, season, other.id, side, out, inc, (page + 1) % pages))])
    rows.append([InlineKeyboardButton(('👉 ' if side == 'a' else '') + '📤 My players', callback_data=_view(actor, season, other.id, 'a', out, inc)),
                 InlineKeyboardButton(('👉 ' if side == 'b' else '') + '📥 Their players', callback_data=_view(actor, season, other.id, 'b', out, inc))])
    if out and inc:
        rows.append([InlineKeyboardButton('✅ Send offer', callback_data=f'{PREFIX}s_{actor}_{season.id}_{other.id}_{out}_{inc}')])
    return _packet(season, text, rows)


def log(db, season):
    """``/atrades`` for a draft: the window and the offers still waiting."""
    lines = [f'🔁 <b>Trades: {_e(season.name)}</b>',
             open_line(db, season) if PS.active(db, season) else '🔒 ' + _e(closed_reason(db, season)), '']
    waiting = PS.pending_offers(db, season) if PS.active(db, season) else []
    lines.append(f'<b>Waiting for an answer: {len(waiting)}</b>')
    for _row, data in waiting[:8]:
        lines += [PS.offer_html(db, season, data), '']
    from models import AuctionEvent
    done = (db.query(AuctionEvent).filter_by(season_id=season.id, kind='fd_rights_trade')
            .order_by(AuctionEvent.id.desc()).limit(10).all())
    lines.append('<b>Completed</b>')
    lines += [_e(event.headline) for event in done] or ['<i>No trades yet.</i>']
    return _packet(season, '\n'.join(lines))


def cancel(db, season, actor):
    """``/atradecancel``: withdraw your offers, and decline those made to you."""
    _require_open(db, season)
    team = _mine(db, season, actor)
    mine = [row for row, data in PS.pending_offers(db, season) if team.id == data['a']]
    if not mine:
        return _packet(season, 'You have no trade offer waiting. To decline one made to you, use its Decline button.')
    D._claim(db, season)
    for row in mine:
        PS.answer_trade(db, season, actor, row.token, False)
    return _packet(season, f'✖️ {len(mine)} trade offer{"s" if len(mine) != 1 else ""} withdrawn.')


def callback(db, actor, chat_id, selected_sid, data):
    """Every ``fd_t_`` press, inside the draft handler's transaction."""
    from handlers.franchise_draft import _resolve
    parts = data[len(PREFIX):].split('_')
    if parts[0] in ('y', 'n') and len(parts) == 2 and re.fullmatch(r'[0-9a-f]{24}', parts[1]):
        row = db.get(FranchiseDraftAction, parts[1])
        if row is None or row.kind != 'fd_rights_trade':
            raise A.AuctionError('This trade offer no longer exists.')
        season = _resolve(db, actor, chat_id, selected_sid, expected_sid=row.season_id)
        if row.status != 'pending':
            raise A.AuctionError('This trade offer was already answered or withdrawn. See /atrades.')
        text = PS.offer_html(db, season, D._loads(row.payload_json, {}))
        D._claim(db, season)
        PS.answer_trade(db, season, actor, row.token, parts[0] == 'y')
        title = '🤝 <b>Trade completed</b>' if parts[0] == 'y' else '❌ <b>Trade offer closed</b>'
        note = 'The rights have moved. Each player can now be retained by the new franchise.' if parts[0] == 'y' else 'Nothing has moved.'
        return _packet(season, f'{title}\n\n{text}\n\n<i>{note}</i>')
    sizes = {'v': 8, 's': 6}
    if parts[0] not in sizes or len(parts) != sizes[parts[0]]:
        raise A.AuctionError('Open a new trade with /atrade <franchise>.')
    numbers = [value for index, value in enumerate(parts[1:], 1) if not (parts[0] == 'v' and index == 4)]
    if any(not re.fullmatch(r'[0-9]{1,16}', value) for value in numbers):
        raise A.AuctionError('Open a new trade with /atrade <franchise>.')
    if int(parts[1]) != actor:
        raise A.AuctionError('This trade belongs to whoever opened it. Send /atrade <franchise> for your own.')
    season = _resolve(db, actor, chat_id, selected_sid, expected_sid=int(parts[2]))
    other = next((t for t in A.franchises(db, season.id) if t.id == int(parts[3])), None)
    if other is None:
        raise A.AuctionError('That franchise is no longer in this draft.')
    if parts[0] == 'v':
        side = 'b' if parts[4] == 'b' else 'a'
        return picker(db, season, actor, other, side, int(parts[5]), int(parts[6]), int(parts[7]))
    _require_open(db, season)
    team = _mine(db, season, actor, not_team=other.id)
    D._claim(db, season)
    PS.offer(db, season, actor, team.id, other.id, int(parts[4]), int(parts[5]))
    out, inc = db.get(AuctionLot, int(parts[4])), db.get(AuctionLot, int(parts[5]))
    return _packet(season, f'📨 <b>Offer sent to {_e(other.name)}</b>\n{_e(out.name)} ⇄ {_e(inc.name)}\n\n'
                           + ('Their owner is asked in the draft group.' if season.chat_id else
                              'This draft has no Telegram group yet, so ask their owner to open the Draft Room or website.')
                           + ' /atradecancel withdraws it.')
