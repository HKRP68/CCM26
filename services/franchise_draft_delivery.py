"""Restart-safe draft announcements and the draft's one pinned status board.

Picks commit before this module talks to Telegram. The durable event cursor
advances only after a successful announcement, including the final pick when
the season is already completed.
"""
import html
import json
import logging

from services import franchise_draft_rich as DR
from services.franchise_draft_rich import blocks_for_html

logger = logging.getLogger(__name__)


async def drain_events(bot, session, season, *, limit=5):
    """Deliver committed draft events in order; retry failed sends next tick."""
    from services import auction_scheduler as S, auction_service as A
    from handlers.franchise_draft_v2 import public_keyboard

    if not season.chat_id:
        return 0
    spoken = 0
    silent_progress = False
    for event in A.pending_events(session, season, limit=max(1, limit) * 20):
        if str(event.kind or '').startswith('fd_'):
            if spoken >= limit:
                break
            try:
                detail = json.loads(event.detail_json or '{}')
            except (ValueError, TypeError):
                detail = {}
            if isinstance(detail,dict) and detail.get('silent'):
                # Batch picks remain individual audit events; the durable
                # completion summary announces the batch once to the group.
                season.announced_event_id=event.id
                silent_progress=True
                continue
            text = detail.get('html') if isinstance(detail, dict) else None
            text = text or html.escape(event.headline or 'Draft updated.')
            blocks = detail.get('blocks') if isinstance(detail, dict) else None
            if not isinstance(blocks, list) or not blocks:
                blocks = blocks_for_html(text)
            token = detail.get('trade_token') if isinstance(detail, dict) else None
            if token:
                from handlers.franchise_draft_trade import answer_keyboard
                markup = answer_keyboard(token)
            else:
                markup = _offer_buttons(session, detail) or public_keyboard(season)
            sent = await S._send_rich(bot, season.chat_id, blocks, text,reply_markup=markup)
            if sent is None:
                break
            spoken += 1
        # Auction setup changes are reflected on the board. They must not be
        # replayed as auction announcements in a draft room.
        season.announced_event_id = event.id
        session.commit()
        silent_progress=False
    if silent_progress:session.commit()
    return spoken


def _offer_buttons(session, detail):
    """Accept, Reject and Counter under an offer sent from the Draft Room."""
    from models import AuctionTrade
    from services import auction_trade_service as T
    number = detail.get('atrade_id') if isinstance(detail, dict) else None
    trade = session.get(AuctionTrade, number) if number else None
    if trade is None or trade.status != T.STATUS_OFFERED:
        return None
    from handlers.auction_trade import offer_keyboard
    return offer_keyboard(trade)


async def refresh_board(bot, session, season, *, force=False):
    """Edit the saved board, replacing it if deleted or no longer editable."""
    from services import auction_scheduler as S, auction_rich as AR
    from services import franchise_draft as D
    from handlers.franchise_draft_v2 import public_keyboard

    draft = D.get_draft(session, season)
    if draft is None or not season.chat_id:
        return None
    revision = int(draft.revision or 0)
    if (not force and season.board_message_id
            and int(season.board_rendered_bid_count or 0) == revision):
        return season.board_message_id
    blocks, text = DR.board(session, season)
    previous_id = season.board_message_id
    if previous_id:
        # Rich and HTML edits share the same content. "Not modified" is a
        # successful retry in both paths.
        ok = await AR.edit(bot, season.chat_id, previous_id, blocks,
                           html_text=text,reply_markup=public_keyboard(season))
        if ok:
            season.board_rendered_bid_count = revision
            return previous_id
    sent = await S._send_rich(bot, season.chat_id, blocks, text,reply_markup=public_keyboard(season))
    if sent is None:
        return None
    season.board_message_id = sent.message_id
    season.board_lot_id = None
    season.board_rendered_bid_count = revision
    await S.pin_board(bot, session, season, sent, previous_id=previous_id)
    return season.board_message_id


_hears_group = {}


async def warn_if_deaf(bot, session, season):
    """Say once per season that commands without @bot may never arrive.

    With group privacy on, Telegram hands a plain ``/atrade`` to a bot that is
    not an admin only if it was the last bot to speak. In a group shared with
    the main bot that looks like a command nobody answers.
    """
    from models import AuctionEvent
    from services import auction_service as A, franchise_draft as D

    if (season.status not in (A.STATUS_SETUP, A.STATUS_LIVE, A.STATUS_PAUSED)
            or season.chat_id in _hears_group):
        return
    try:
        if getattr(bot, 'can_read_all_group_messages', None) is not False:
            return
        member = await bot.get_chat_member(season.chat_id, bot.id)
    except Exception:
        logger.debug('could not check the bot membership in the draft group', exc_info=True)
        return
    _hears_group[season.chat_id] = member.status == 'administrator'
    if _hears_group[season.chat_id] or session.query(AuctionEvent.id).filter_by(
            season_id=season.id, kind='fd_not_admin').first():
        return
    name = html.escape('@' + (bot.username or 'thisbot'))
    D._event(session, season, 'fd_not_admin',
             '⚠️ <b>Make this bot a group admin</b>\n'
             'Telegram does not pass every command to a bot that is not an admin, so /atrade or /dpick can go '
             f'unanswered here. Until then, add the bot name: <code>/atrade{name} Team</code>')
    session.commit()


async def tick(bot, session, season):
    """Drain every lifecycle state and bring the public board up to date."""
    from services import franchise_draft as D
    await warn_if_deaf(bot, session, season)
    D.resolve_timeout(session, season)
    session.commit()
    cursor = int(season.announced_event_id or 0)
    await drain_events(bot, session, season)
    await refresh_board(bot, session, season,
                        force=int(season.announced_event_id or 0) != cursor)
    session.commit()
    try:
        from services import franchise_draft_alerts as alerts
        from services import franchise_draft_launch as L
        await alerts.send_due(bot, session, season)
        await L.send_calls(bot, session, season)
        await alerts.check_reach(bot, session, season)
    except Exception as exc:
        # The group and the clock never wait for a private message.
        session.rollback()
        logger.warning('private draft alerts for #%s failed (%s)', season.id, type(exc).__name__)


async def sweep(context, session):
    """Include paused/completed drafts, so the last signing is never lost."""
    from models import AuctionSeason, FranchiseDraft
    from services import auction_scheduler as S

    rows = (session.query(AuctionSeason)
            .join(FranchiseDraft, FranchiseDraft.season_id == AuctionSeason.id)
            .filter(AuctionSeason.chat_id.isnot(None)).all())
    for season in rows:
        try:
            async with S._lock():
                await tick(context.bot, session, season)
        except Exception:
            session.rollback()
            logger.exception('franchise draft #%s delivery failed', season.id)
