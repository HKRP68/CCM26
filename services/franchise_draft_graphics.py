"""Posting the retention graphics on request, and saying what became of them.

Stats HQ is a bot of its own that only reads the draft's journal. A request is
therefore a silent line in that journal; Stats HQ finds it within seconds and
posts the pictures again, however long ago Trade & Retain closed. What it notes
about each post, also why Telegram refused one, is read back here.
"""
from datetime import datetime, timedelta

from services import auction_service as A, franchise_draft as D
from services.stats_hub.draft_posts import ASKED, FAILED, SENT, WINDOW, enabled, retention_call

PICKED_UP = timedelta(minutes=2)    # Stats HQ looks every 15 seconds
PAUSE = timedelta(minutes=2)        # between two requests, so a double tap posts once


def _keepers(db, season):
    return {lot.sold_to_id for lot in A.lots(db, season.id) if lot.status == A.LOT_SOLD and lot.acquisition == A.ACQ_RETAINED}


def _obstacle(db, season, keepers):
    if season.status == A.STATUS_CANCELLED:
        return 'This draft was cancelled.'
    if not season.chat_id:
        return 'The draft has no Telegram group yet, so it counts as a test. Send /dbind in the group first.'
    if not enabled(D.get_draft(db, season)):
        return 'Main Channel Graphics is Off. Turn it on in Draft Settings on the website.'
    if not keepers:
        return 'No team has retained a player.'
    return None


def _reason(error):
    text = str(error or '')
    low = text.casefold()
    if 'chat not found' in low:
        return 'Telegram does not find the channel for the Stats HQ bot. Add it as an admin there, and check STATS_DRAFT_CHAT.'
    if any(words in low for words in ('forbidden', 'not enough rights', 'administrator rights', 'not a member', 'kicked')):
        return 'The Stats HQ bot may not post in the channel. Make it an admin there with the right to post messages.'
    return 'Telegram answered: ' + (text or 'no reason given')


def status(db, season, now=None):
    """``dict(state, text, can_post)`` for the website and the bot."""
    from models import AuctionEvent, FranchiseDraftPost
    now, keepers = now or datetime.utcnow(), _keepers(db, season)
    said = lambda state, text, can_post=True: dict(state=state, text=text, can_post=can_post)
    obstacle = _obstacle(db, season, keepers)
    if obstacle:
        return said('blocked', obstacle, False)
    events = (db.query(AuctionEvent).filter(AuctionEvent.season_id == season.id, AuctionEvent.kind.in_(('fd_started', 'fd_preseason_closed', ASKED)))
              .order_by(AuctionEvent.id).all())
    event, suffix = retention_call(season, D.get_draft(db, season), events)
    if event is None:
        return said('open', 'Trade & Retain is still open. The graphics are posted about a minute after it closes. You can post them now as well.')
    keys = [f'retained{suffix}', *(f'kept:{team}{suffix}' for team in keepers)]
    rows = db.query(FranchiseDraftPost).filter(FranchiseDraftPost.season_id == season.id, FranchiseDraftPost.event_key.in_(keys)).all()
    age = now - event.created_at
    failed = [row for row in rows if row.status == FAILED]
    if failed:
        return said('failed', f'Not posted. {_reason(failed[-1].last_error)}'
                    + (' Stats HQ keeps trying.' if age < WINDOW else ' Fix this, then post them again.'))
    sent = [row for row in rows if row.status == SENT]
    # Later nothing more is sent; a trade can have changed who holds a retained player.
    if sent and len(sent) == len(rows) and (len(sent) >= len(keys) or age > WINDOW):
        # Without a message number Telegram never confirmed the upload.
        unsure = sum(row.message_id is None for row in sent)
        if unsure:
            return said('unsure', f'Sent, but Telegram did not confirm {unsure} of {len(sent)} pictures. If they are missing in the channel, post them again.')
        return said('posted', f'Posted: {len(sent)} {"picture" if len(sent) == 1 else "pictures"} in the main channel.')
    if age > WINDOW:
        return said('missed', 'Not posted: Stats HQ was not running, or not updated, within three hours.')
    if age > PICKED_UP and not rows:
        return said('waiting', 'Stats HQ has not picked this up yet. Check that the Stats HQ bot is running and has the latest version.')
    return said('sending', 'Stats HQ is posting the pictures. This takes about a minute.')


def request(db, season, *, by_tg_id, now=None):
    """Ask Stats HQ for the pictures. The caller has checked the Draft Admin and owns the transaction."""
    from models import AuctionEvent
    now = now or datetime.utcnow()
    obstacle = _obstacle(db, season, _keepers(db, season))
    if obstacle:
        raise A.AuctionError(obstacle)
    last = db.query(AuctionEvent).filter_by(season_id=season.id, kind=ASKED).order_by(AuctionEvent.id.desc()).first()
    if last is not None and now - last.created_at < PAUSE:
        raise A.AuctionError('Asked a moment ago. ' + status(db, season, now)['text'])
    D._event(db, season, ASKED, '📣 <b>Retention graphics requested</b>\nStats HQ posts them in the main channel.', by_tg_id=by_tg_id, metadata={'silent': True})
